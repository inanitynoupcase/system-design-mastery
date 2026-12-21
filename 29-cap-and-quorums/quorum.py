"""Quorum replication: keep N copies, wait for W on a write and R on a read.

There is no leader. A client sends each write to every replica and calls it saved once W have
it, and sends each read to every replica and uses the first R answers. Choose R + W > N and every
read overlaps every saved write in at least one replica, so it can't miss it. The price shows up
when the network splits: a side with fewer than R or W replicas must refuse requests. That is
the CAP theorem in one line: during a split you keep consistency or availability, not both.

Reading order:
    1. Version, Outcome - what a replica stores, and what a read or write returns.
    2. Replica          - receives versions after a network delay; answers with the newest.
    3. QuorumStore      - write waits for W replicas, read for R; sync heals a split.
    4. count_stale      - every choice of written and read replicas: how many reads miss?

Terms used below:
    N, R, W     - replicas holding a copy; how many a read must hear from; how many a write must
                  reach before the client is told "saved".
    quorum      - a group of replicas big enough that any read group and write group overlap.
    stamp       - an increasing number on each write. When copies disagree, the higher stamp
                  wins, which is called "last write wins".
    partition   - a network split: some replicas can't be reached from some clients.
    stale read  - a read that misses a write the store had already acknowledged when it began.
    anti-entropy - a background job that copies the newest version to replicas that missed it.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from itertools import combinations, count
from typing import NamedTuple

# Per replica: milliseconds for a message from this client to arrive, or None if the network
# can't reach it. SIMPLIFICATION: replies arrive instantly, so a delay is the whole round trip.
Delays = Sequence[float | None]


class Unavailable(Exception):
    """Fewer replicas are reachable than the quorum needs. The request was refused, not run."""


class Version(NamedTuple):
    stamp: int
    value: object


class Outcome(NamedTuple):
    version: Version | None  # what was written, or the newest a read found (None: no such key)
    at: float  # when the W-th copy arrived, or the R-th answer did: the client waits until then


class Replica:
    def __init__(self) -> None:
        self._arrivals: dict[str, list[tuple[float, Version]]] = {}

    def receive(self, key: str, version: Version, at: float) -> None:
        # Kept in stamp order, not arrival order: messages can overtake each other.
        bisect.insort(self._arrivals.setdefault(key, []), (at, version),
                      key=lambda pair: pair[1].stamp)

    def get(self, key: str, at: float) -> Version | None:
        """The newest version this replica holds at time `at`."""
        # Walk back from the highest stamp. The first copy that has arrived is the answer, and
        # it's nearly always the last one, so a read doesn't slow down as history grows.
        for arrived, version in reversed(self._arrivals.get(key, [])):
            if arrived <= at:
                return version
        return None

    def keys(self) -> set[str]:
        return set(self._arrivals)


class QuorumStore:
    def __init__(self, n: int, r: int, w: int) -> None:
        for name, size in (("n", n), ("r", r), ("w", w)):
            if isinstance(size, bool) or not isinstance(size, int) or size < 1:
                raise ValueError(f"{name} must be a whole number of at least 1, got {size!r}")
        if r > n or w > n:
            raise ValueError(f"r and w can't be more than n={n}, got r={r}, w={w}")
        self.n, self.r, self.w = n, r, w
        self.replicas = [Replica() for _ in range(n)]
        # SIMPLIFICATION: one shared counter hands out stamps. Real stores use each client's
        # clock (Cassandra) or version vectors (Dynamo); clocks can disagree, a counter can't.
        self._stamps = count(1)

    def write(self, key: str, value: object, now: float, delays: Delays) -> Outcome:
        arrivals = self._arrivals(now, delays, self.w)
        version = Version(next(self._stamps), value)
        for replica, at in arrivals:  # every reachable replica gets it, not only the first W
            self.replicas[replica].receive(key, version, at)
        return Outcome(version, arrivals[self.w - 1][1])

    def read(self, key: str, now: float, delays: Delays) -> Outcome:
        # Ask every reachable replica and use the first R answers: waiting for the R fastest,
        # not R chosen in advance, is what keeps a slow replica from slowing every read.
        answered = self._arrivals(now, delays, self.r)[: self.r]
        found = [self.replicas[replica].get(key, at) for replica, at in answered]
        newest = max((v for v in found if v is not None), key=lambda v: v.stamp, default=None)
        return Outcome(newest, answered[-1][1])

    def sync(self, now: float) -> int:
        """Anti-entropy after a split heals: give every replica the newest version of every key.

        Returns how many copies it fixed. Last write wins, so if both sides of a split accepted a
        write, the lower stamp is overwritten here, even though its client was told "saved".
        """
        fixed = 0
        for key in set().union(*(replica.keys() for replica in self.replicas)):
            held = [replica.get(key, now) for replica in self.replicas]
            newest = max((v for v in held if v is not None), key=lambda v: v.stamp, default=None)
            if newest is None:  # every copy of this key is still on its way
                continue
            for replica, version in zip(self.replicas, held):
                if version != newest:
                    replica.receive(key, newest, now)
                    fixed += 1
        return fixed

    def _arrivals(self, now: float, delays: Delays, needed: int) -> list[tuple[int, float]]:
        """(replica, arrival time) for each reachable replica, soonest first."""
        if isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now):
            raise ValueError(f"now must be a finite number, got {now!r}")
        if len(delays) != self.n:
            raise ValueError(f"need one delay per replica ({self.n}), got {len(delays)}")
        for delay in delays:
            if delay is not None and (isinstance(delay, bool)
                                      or not isinstance(delay, (int, float))
                                      or not math.isfinite(delay) or delay < 0):
                raise ValueError(f"each delay must be None or a finite number >= 0, got {delay!r}")
        reachable = [(replica, now + delay) for replica, delay in enumerate(delays)
                     if delay is not None]
        if len(reachable) < needed:
            # Refuse before sending anything, so a refused write leaves no copy behind.
            raise Unavailable(f"{len(reachable)} of {self.n} replicas reachable, needs {needed}")
        return sorted(reachable, key=lambda pair: pair[1])  # stable: ties go to the lower index


def count_stale(n: int, r: int, w: int) -> tuple[int, int]:
    """Write to every possible group of W replicas, read from every group of R. (stale, reads)

    No timing and no luck: a read is stale exactly when its group shares no replica with the
    write's, which can only happen when R + W <= N.
    """
    stale = reads = 0
    for written in combinations(range(n), w):
        for asked in combinations(range(n), r):
            store = QuorumStore(n, r, w)
            store.write("x", "old", 0, [0] * n)
            store.write("x", "new", 1, [0 if i in written else None for i in range(n)])
            seen = store.read("x", 2, [0 if i in asked else None for i in range(n)]).version
            stale += seen is None or seen.value != "new"
            reads += 1
    return stale, reads
