"""Demo: what a spare server really saves, and where the rest of the downtime comes from.

SIMULATION: servers are numbers in one process. Failures and repairs over 1,000 years come
from a seeded random generator, so every run is the same. Every number is computed by
availability.py.
"""

from __future__ import annotations

from dataclasses import replace

from availability import CAUSES, HOURS_PER_YEAR, Setup, formula, simulate

YEARS = 1_000
SEED = 30
ONE = Setup(mtbf_h=1_000, mttr_h=4)  # fails about every 6 weeks, 4 hours to repair
FAILOVER_S = 60  # seconds to notice the primary died and switch
SHARED_PER_YEAR = 3  # bad deploys, power cuts: both servers at once, about an hour each
FAILOVER_FAILS = 0.05  # the switch itself breaks and a person must step in


def minutes_down(setup: Setup) -> tuple[float, dict[str, float]]:
    by_cause = simulate(setup, YEARS, SEED)
    return sum(by_cause.values()) * 60, by_cause


def row(label: str, minutes: float) -> str:
    return f"      {label:<34}{minutes:>9,.1f} min{1 - minutes / 60 / HOURS_PER_YEAR:>11.4%}"


def main() -> None:
    print(f"SIMULATION: {YEARS:,} years of seeded failures and repairs, in one process\n")

    print(f"[1/3] One server: fails about every {ONE.mtbf_h:,.0f} hours, "
          f"{ONE.mttr_h:.0f} hours to repair")
    single, _ = minutes_down(ONE)
    print(f"      {'':<34}{'down a year':>13}{'available':>11}")
    print(row(f"formula: {ONE.mtbf_h:,.0f} / ({ONE.mtbf_h:,.0f} + {ONE.mttr_h:.0f})",
              (1 - formula(ONE)) * HOURS_PER_YEAR * 60))
    print(row(f"simulated, {YEARS:,} years", single))
    print()

    print("[2/3] Add a standby, then what the formula leaves out, one change at a time")
    two = replace(ONE, servers=2)
    timed = replace(two, failover_s=FAILOVER_S)
    shared = replace(timed, shared_per_year=SHARED_PER_YEAR)
    baseline = replace(shared, failover_fails=FAILOVER_FAILS)  # each step keeps the last
    steps = {"2 servers, instant failover": two,
             f"+ {FAILOVER_S} s to notice and switch": timed,
             f"+ {SHARED_PER_YEAR} shared failures a year": shared,
             f"+ {FAILOVER_FAILS:.0%} of failovers fail": baseline}
    promised = (1 - formula(two)) * HOURS_PER_YEAR * 60
    print(row("formula: 1 - (1 - one)^2", promised))
    for label, setup in steps.items():
        print(row(label, minutes_down(setup)[0]))
    actual, by_cause = minutes_down(baseline)
    print("      where the last row's minutes came from:")
    for cause in CAUSES:
        print(f"        {cause:<32}{by_cause[cause] * 60:>9,.1f} min")
    print()

    print("[3/3] From the last row, which single change saves the most?")
    changes = {"add a third server": replace(baseline, servers=3),
               "notice and switch in 10 s": replace(baseline, failover_s=10),
               "test failovers, so 1% fail": replace(baseline, failover_fails=0.01),
               "half as many shared failures": replace(baseline,
                                                       shared_per_year=SHARED_PER_YEAR / 2)}
    saved = {label: actual - minutes_down(setup)[0] for label, setup in changes.items()}
    for label, minutes in saved.items():
        print(f"      {label:<34}saves {minutes:>6,.1f} min a year")
    print()

    best = max(saved, key=saved.__getitem__)
    print(f"RESULT: the formula promised {promised:.1f} minutes down a year with a spare. "
          f"With failover time,")
    print(f"        shared failures and broken failovers it was {actual:,.1f}, "
          f"{actual / promised:.0f}x as much. Shared failures")
    print(f"        alone cost {by_cause['shared failures'] * 60:,.1f}. A third server "
          f"saved {saved['add a third server']:.1f}; the best change was")
    print(f"        \"{best}\", saving {saved[best]:,.1f}.")


if __name__ == "__main__":
    main()
