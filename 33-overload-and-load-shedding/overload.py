"""Overload and load shedding: what a server does with more work than it can finish.

A server with 8 workers finishes about 80 requests a second. Send it 120, and 40 a second
pile up in its queue. Every request then waits longer, until clients give up before their
answer arrives. The server doesn't know they gave up, so it keeps working on requests nobody
is waiting for, while the clients send retries on top. Doing more work and delivering less is
how overload turns into an outage. Load shedding refuses work early, so the work that is
accepted finishes in time.

Reading order:
    1. Policy    - how the server's queue behaves: unbounded, bounded, or dropping expired work.
    2. simulate  - an event-by-event simulation of clients, retries, a queue and workers.

Terms used below:
    capacity  - requests per second the workers can finish: workers / service time.
    goodput   - answers delivered before the client gave up. Throughput counts all work done;
                goodput counts only work that was useful.
    timeout   - how long a client waits before it gives up. Its deadline is send time + timeout.
    shedding  - refusing a request at once (an HTTP 503), instead of queueing it to fail later.
    retry     - sending the request again after a failure, here after chapter 13's backoff.
"""

from __future__ import annotations

import heapq
import math
import random
import sys
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass, field
from itertools import accumulate, count
from pathlib import Path

# Reuse chapter 13's retry waits (exponential backoff with full jitter) by importing them.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "13-idempotency-and-retries"))
from idempotency import backoff_delays  # noqa: E402


@dataclass(frozen=True)
class Policy:
    limit: int | None = None  # most requests allowed to wait; None means no limit
    drop_expired: bool = False  # skip a request whose client already gave up, without working

    def __post_init__(self) -> None:
        if self.limit is not None and (isinstance(self.limit, bool) or self.limit < 0):
            raise ValueError(f"limit must be None or a whole number >= 0, got {self.limit!r}")


@dataclass
class Request:
    deadline: float  # when the client gives up waiting
    attempt: int  # 0 for the first send, then 1, 2, ... for retries
    waits: list[float]  # the client's backoff before each retry
    answered: bool = False  # the client got a reply (an answer, or a fast refusal)
    queued: float = 0.0  # when it joined the server's queue
    waited: float = 0.0  # how long it sat in the queue before a worker took it


@dataclass
class Stats:
    seconds: float
    good: int = 0  # answered before the deadline
    late: int = 0  # finished after the client gave up: wasted work
    shed: int = 0  # refused at once because the queue was full
    dropped: int = 0  # skipped by the server because the client had already given up
    retries: int = 0  # extra sends by clients
    waits: list[float] = field(default_factory=list)  # queue wait of each good answer

    @property
    def goodput(self) -> float:
        return self.good / self.seconds


@dataclass(frozen=True)
class Setup:
    workers: int = 8
    service_time: float = 0.1  # average seconds of work per request
    timeout: float = 1.0
    retries: int = 3
    backoff: float = 0.1  # first retry waits up to this long, then up to double, ...
    backoff_cap: float = 2.0

    def __post_init__(self) -> None:
        if self.workers < 1 or self.retries < 0 or not (self.service_time > 0
                                                        and self.timeout > 0):
            raise ValueError("need workers >= 1, retries >= 0, service_time and timeout > 0")

    @property
    def capacity(self) -> float:
        return self.workers / self.service_time


def simulate(phases: list[tuple[float, float]], policy: Policy, setup: Setup,
             rng: random.Random) -> list[Stats]:
    """Run phases of (seconds, new requests per second); return what happened in each."""
    # "not (x > 0)" is also true for NaN, which would otherwise slip through.
    if not phases or any(not (0 < seconds < math.inf and 0 <= rate < math.inf)
                         for seconds, rate in phases):
        raise ValueError("need at least one phase, each with seconds > 0 and rate >= 0")
    ends = list(accumulate(seconds for seconds, _ in phases))
    stats = [Stats(seconds) for seconds, _ in phases]
    events: list[tuple[float, int, str, Request]] = []
    order = count()  # breaks ties between events at the same moment, in the order queued

    def at(when: float, kind: str, request: Request) -> None:
        heapq.heappush(events, (when, next(order), kind, request))

    def send(when: float, attempt: int, waits: list[float]) -> None:
        at(when, "arrive", Request(when + setup.timeout, attempt, waits))

    def retry_later(now: float, request: Request) -> None:
        if request.attempt < setup.retries:
            stats[phase(now)].retries += 1
            send(now + request.waits[request.attempt], request.attempt + 1, request.waits)

    def phase(now: float) -> int:
        return min(bisect_right(ends, now), len(ends) - 1)

    start = 0.0
    for (seconds, rate), end in zip(phases, ends):  # new requests arrive at random moments
        now = start + rng.expovariate(rate) if rate else end
        while now < end:
            waits = backoff_delays(setup.retries, setup.backoff, setup.backoff_cap, True, rng)
            send(now, 0, waits)
            now += rng.expovariate(rate)
        start = end

    queue: deque[Request] = deque()
    idle = setup.workers
    while events and events[0][0] < ends[-1]:
        now, _, kind, request = heapq.heappop(events)
        if kind == "arrive":
            if policy.limit is not None and len(queue) >= policy.limit:
                stats[phase(now)].shed += 1
                request.answered = True  # a fast "no": the client knows at once
                retry_later(now, request)
                continue
            request.queued = now
            queue.append(request)
            at(request.deadline, "timeout", request)
        elif kind == "timeout":
            if not request.answered:  # the client gives up; the server isn't told
                retry_later(now, request)
            continue
        else:  # "done": a worker finished
            idle += 1
            if now <= request.deadline:
                request.answered = True
                stats[phase(now)].good += 1
                stats[phase(now)].waits.append(request.waited)
            else:
                stats[phase(now)].late += 1
        while idle and queue:  # start the waiting work, oldest first
            waiting = queue.popleft()
            if policy.drop_expired and now >= waiting.deadline:
                stats[phase(now)].dropped += 1
                continue
            idle -= 1
            waiting.waited = now - waiting.queued
            at(now + rng.expovariate(1 / setup.service_time), "done", waiting)
    return stats
