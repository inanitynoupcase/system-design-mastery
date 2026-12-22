"""Demo: a server pushed past its capacity, with and without load shedding.

SIMULATION: clients, a queue and 8 workers are simulated event by event on a virtual clock.
Arrival times and work per request are drawn from a seeded random generator, so every run
prints the same numbers. Every number is computed by overload.py.
"""

from __future__ import annotations

import random

from overload import Policy, Setup, Stats, simulate

LOADS = (0.5, 0.9, 1.2, 2.0)  # new requests per second, as a share of capacity
LIMIT = 40  # requests allowed to wait: a full queue of 40 at 80 a second is about 0.5 s
TIMEOUT = 1.0  # seconds a client waits before giving up
RETRIES = 3
SPIKE = 2.0  # the spike's load, as a share of capacity
SPIKE_SECONDS = 20
CALM = 0.8  # load before and after the spike
WINDOW = 20  # seconds per column in part 3
SEED = 33


def p99(stats: Stats) -> float:
    waits = sorted(stats.waits)
    return waits[int(0.99 * (len(waits) - 1))] if waits else 0.0


def main() -> None:
    setup = Setup(timeout=TIMEOUT, retries=RETRIES)
    capacity = setup.capacity
    policies = {"no limit": Policy(), "drop expired": Policy(drop_expired=True),
                f"queue limit {LIMIT}": Policy(limit=LIMIT)}
    print(f"SIMULATION: {setup.workers} workers, {setup.service_time} s of work per request;"
          f" clients give up after {TIMEOUT} s,")
    print(f"            then retry up to {RETRIES} times\n")

    print(f"[1/3] Goodput (answers delivered in time, per second) as load rises. Capacity:"
          f" {capacity:.0f}/s")
    print("        load" + "".join(f"{name:>18}" for name in policies))
    for load in LOADS:
        cells = [simulate([(60, load * capacity)], policy, setup, random.Random(SEED))[0]
                 for policy in policies.values()]
        print(f"      {load:>6.0%}" + "".join(f"{cell.goodput:>18.1f}" for cell in cells))

    over = LOADS[2]
    print(f"\n[2/3] Where the work went at {over:.0%} load, over 60 s")
    print("                       in time   too late       shed    dropped    retries"
          "   p99 wait")
    rows = {}
    for name, policy in policies.items():
        rows[name] = row = simulate([(60, over * capacity)], policy, setup,
                                    random.Random(SEED))[0]
        print(f"      {name:<15}{row.good:>8,}{row.late:>11,}{row.shed:>11,}{row.dropped:>11,}"
              f"{row.retries:>11,}{p99(row):>9.2f} s")

    after = 120 // WINDOW
    phases = [(60, CALM * capacity), (SPIKE_SECONDS, SPIKE * capacity)]
    phases += [(WINDOW, CALM * capacity)] * after
    print(f"\n[3/3] {CALM:.0%} load, a {SPIKE_SECONDS} s spike to {SPIKE:.0%}, then {CALM:.0%}"
          f" again. Goodput per second,")
    print(f"      in {WINDOW} s steps after the spike")
    print("                               before   spike" +
          "".join(f"{f'+{WINDOW * (i + 1)} s':>7}" for i in range(after)))
    timelines = {}
    for name, policy, retries in (("no limit, retries", Policy(), RETRIES),
                                  ("no limit, no retries", Policy(), 0),
                                  (f"queue limit {LIMIT}, retries", Policy(limit=LIMIT),
                                   RETRIES)):
        run = simulate(phases, policy, Setup(timeout=TIMEOUT, retries=retries),
                       random.Random(SEED))
        timelines[name] = run
        print(f"      {name:<24}" + "".join(f"{stats.goodput:>8.1f}" for stats in run[:2])
              + "".join(f"{stats.goodput:>7.1f}" for stats in run[2:]))

    stuck, limited = timelines["no limit, retries"][-1], timelines[f"queue limit {LIMIT}, retries"]
    print(f"\nRESULT: at {over:.0%} load, no limit delivered {rows['no limit'].goodput:.1f}"
          f" answers a second in time, and a queue limit")
    print(f"        of {LIMIT} delivered {rows[f'queue limit {LIMIT}'].goodput:.1f}. Back at"
          f" {CALM:.0%} after a {SPIKE_SECONDS} s spike, no limit was still at"
          f" {stuck.goodput:.1f}")
    print(f"        {WINDOW * after} s later; with the limit it was at {limited[2].goodput:.1f}"
          f" {WINDOW} s after.")


if __name__ == "__main__":
    main()
