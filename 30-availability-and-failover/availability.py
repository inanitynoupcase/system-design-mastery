"""Availability and failover: what a spare server really saves, measured instead of multiplied.

The textbook says two servers that are each up 99.6% of the time give 1 - 0.004^2, about
99.998%. That assumes three things: switching to the spare is instant, the two never fail for
the same reason, and the switch always works. This file simulates years of failures without
those assumptions and says where every minute of downtime came from.

Reading order:
    1. Setup          - the servers and how they fail.
    2. down_periods   - a random history of failures and repairs; three helpers look things
                        up in it (merge, down_until, next_failure).
    3. simulate       - builds one history per server, plus shared failures, over many years.
    4. serve          - a primary serves, a standby takes over; downtime is added up by cause.
    5. formula        - the textbook number, to compare against.

Terms used below:
    availability   - the share of time the service answers: up / (up + down).
    MTBF           - mean time between failures of one server.
    MTTR           - mean time to repair it.
    failover       - noticing the primary is down and switching traffic to the standby.
    shared failure - one cause that takes down every server at once: a bad deploy, a power cut.
"""

from __future__ import annotations

import bisect
import math
import random
from dataclasses import dataclass, fields

HOURS_PER_YEAR = 24 * 365
CAUSES = ("every copy down", "failover gaps", "failed failovers", "shared failures")
Periods = list[tuple[float, float]]  # sorted (start, end) hours when something is down


@dataclass(frozen=True)
class Setup:
    servers: int = 1
    mtbf_h: float = 1_000.0  # one server fails about every 6 weeks
    mttr_h: float = 4.0  # and takes 4 hours to repair
    failover_s: float = 0.0  # seconds to notice the primary died and switch to a standby
    failover_fails: float = 0.0  # chance the switch doesn't work and a person must step in
    manual_h: float = 1.0  # hours for that person to fix it by hand
    shared_per_year: float = 0.0  # failures that hit every server at once
    shared_mttr_h: float = 1.0

    def __post_init__(self) -> None:
        if isinstance(self.servers, bool) or not isinstance(self.servers, int) or self.servers < 1:
            raise ValueError(f"servers must be a whole number of at least 1, got {self.servers!r}")
        for field in fields(self)[1:]:
            value = getattr(self, field.name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or not math.isfinite(value) or value < 0:
                raise ValueError(f"{field.name} must be a finite number >= 0, got {value!r}")
        if self.mtbf_h == 0 or self.mttr_h == 0 or self.failover_fails > 1:
            raise ValueError("mtbf_h and mttr_h must be above 0, and failover_fails at most 1")


def down_periods(rng: random.Random, mean_up_h: float, mean_down_h: float, horizon_h: float,
                 ) -> Periods:
    """Alternate random up and down times. Exponential times mean failures don't wear out
    or come due: the next one is as likely in any hour as in any other."""
    periods, now = [], 0.0
    while True:
        now += rng.expovariate(1 / mean_up_h)
        if now >= horizon_h:
            return periods
        repair = rng.expovariate(1 / mean_down_h) if mean_down_h else 0.0
        periods.append((now, min(now + repair, horizon_h)))
        now += repair


def merge(periods: Periods) -> Periods:
    merged: Periods = []
    for start, end in sorted(periods):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def down_until(periods: Periods, t: float) -> float | None:
    """When a server that is down at time t comes back, or None if it's up at t."""
    i = bisect.bisect_right(periods, (t, math.inf)) - 1
    return periods[i][1] if i >= 0 and periods[i][0] <= t < periods[i][1] else None


def next_failure(periods: Periods, t: float) -> float:
    """The first moment at or after t when this server is down."""
    if down_until(periods, t) is not None:  # e.g. the new primary died during the failover
        return t
    i = bisect.bisect_right(periods, (t, math.inf))
    return periods[i][0] if i < len(periods) else math.inf


def simulate(setup: Setup, years: int, seed: int) -> dict[str, float]:
    """Hours of downtime per year, by cause. Each server has its own random stream, so adding
    a server or changing the failover leaves the other servers' failures exactly as they were."""
    if isinstance(years, bool) or not isinstance(years, int) or years < 1:
        raise ValueError(f"years must be a whole number of at least 1, got {years!r}")
    horizon = years * HOURS_PER_YEAR
    shared = down_periods(random.Random(f"{seed}-shared"), HOURS_PER_YEAR / setup.shared_per_year,
                          setup.shared_mttr_h, horizon) if setup.shared_per_year else []
    own = [down_periods(random.Random(f"{seed}-server-{i}"), setup.mtbf_h, setup.mttr_h, horizon)
           for i in range(setup.servers)]
    lost = serve(setup, own, shared, horizon, random.Random(f"{seed}-failover"))
    return {cause: hours / years for cause, hours in lost.items()}


def serve(setup: Setup, own: list[Periods], shared: Periods, horizon: float,
          coin: random.Random) -> dict[str, float]:
    """A primary serves until it fails, then a standby takes over. Hours lost, by cause."""
    down = [merge(periods + shared) for periods in own]  # a server is down for either reason
    lost = dict.fromkeys(CAUSES, 0.0)
    primary, now = 0, 0.0
    while (now := next_failure(down[primary], now)) < horizon:
        back = {server: down_until(periods, now) for server, periods in enumerate(down)}
        standbys = [server for server, until in back.items() if until is None]
        if not standbys:  # nobody left to switch to: down until the first server returns
            restart = min(until for until in back.values() if until is not None)
            cause = "shared failures" if down_until(shared, now) else "every copy down"
            lost[cause] += restart - now
            primary, now = min(back, key=lambda server: back[server] or 0.0), restart
        elif coin.random() < setup.failover_fails:  # the switch itself broke
            # A person steps in. Whichever comes first: they switch by hand, or the primary
            # is repaired and simply carries on.
            switched, repaired = now + setup.manual_h, back[primary] or now
            lost["failed failovers"] += min(switched, repaired) - now
            primary = standbys[0] if switched < repaired else primary
            now = min(switched, repaired)
        else:
            gap = min(setup.failover_s / 3600, horizon - now)
            lost["failover gaps"] += gap
            primary, now = standbys[0], now + gap
    return lost


def formula(setup: Setup) -> float:
    """The textbook: availability of one server, and of N where any one is enough."""
    one = setup.mtbf_h / (setup.mtbf_h + setup.mttr_h)
    return 1 - (1 - one) ** setup.servers
