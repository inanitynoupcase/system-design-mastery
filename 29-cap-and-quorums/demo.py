"""Demo: when a read can miss a write, what a network split costs, and what quorums cost in time.

SIMULATION: replicas are objects in one process, time is a number of milliseconds, and every
network delay and outage comes from a seeded generator. Every number is computed by quorum.py.
"""

from __future__ import annotations

import random

from quorum import Delays, QuorumStore, Unavailable, count_stale

N = 3
SETTINGS = ((1, 1), (2, 2), (1, 3), (3, 1))  # (R, W) pairs for part 3
REQUESTS = 20_000
WRITE_SHARE = 0.3
KEYS = 10
GAP_MS = 2.0  # average time between two requests
TYPICAL_MS = 4.0  # average delay to a healthy replica
SLOW_CHANCE = 0.05  # a replica is busy for this request: 50 to 200 ms
DOWN_CHANCE = 0.02  # the replica can't be reached at all for this request


def split_brain(r: int, w: int) -> list[str]:
    """Client A reaches replica 0 only, client B reaches all the others."""
    store = QuorumStore(N, r, w)
    store.write("cart", "empty", 0, [0] * N)
    sides: dict[str, Delays] = {"A": [1] + [None] * (N - 1), "B": [None] + [1] * (N - 1)}
    lines: list[str] = []
    acknowledged: list[str] = []
    for client, item in (("A", "book"), ("B", "lamp")):
        try:
            store.write("cart", item, 10, sides[client])
            acknowledged.append(item)
            result = "ok, saved"
        except Unavailable as refused:
            result = f"refused: {refused}"
        lines.append(f"{f'{client} saves cart={item}':<26}{result}")
    for client, side in sides.items():
        try:
            result = str(store.read("cart", 20, side).version.value)
        except Unavailable as refused:
            result = f"refused: {refused}"
        lines.append(f"{f'{client} reads the cart':<26}{result}")
    store.sync(30)  # the split heals and anti-entropy runs
    healed = store.read("cart", 40, [1] * N).version.value
    lines.append(f"{'split heals, all read':<26}{healed}")
    lines += [f"{'':<26}{item} is gone, though its client was told it was saved"
              for item in acknowledged if item != healed]
    return lines


def traffic(rng: random.Random) -> list[tuple[float, bool, str, list[float | None]]]:
    """(start time, is it a write, key, delay to each replica): the same for every setting."""
    requests, now = [], 0.0
    for _ in range(REQUESTS):
        now += rng.expovariate(1 / GAP_MS)
        delays: list[float | None] = []
        for _ in range(N):
            if rng.random() < DOWN_CHANCE:
                delays.append(None)
            elif rng.random() < SLOW_CHANCE:
                delays.append(rng.uniform(50, 200))
            else:
                delays.append(rng.expovariate(1 / TYPICAL_MS))
        requests.append((now, rng.random() < WRITE_SHARE, f"key{rng.randrange(KEYS)}", delays))
    return requests


def p99(times: list[float]) -> float:
    return sorted(times)[round(0.99 * (len(times) - 1))]


def replay(r: int, w: int, requests) -> tuple[int, int, int, float, float]:
    """(refused, stale reads, reads answered, read p99 ms, write p99 ms)."""
    store = QuorumStore(N, r, w)
    promised: dict[str, int] = {}  # key: highest stamp acknowledged so far
    in_flight: dict[str, list[tuple[float, int]]] = {}  # key: (acknowledged at, stamp)
    refused = stale = 0
    read_ms: list[float] = []
    write_ms: list[float] = []
    for now, is_write, key, delays in requests:
        try:
            if is_write:
                outcome = store.write(key, "v", now, delays)
            else:
                outcome = store.read(key, now, delays)
        except Unavailable:
            refused += 1
            continue
        if is_write:
            in_flight.setdefault(key, []).append((outcome.at, outcome.version.stamp))
            write_ms.append(outcome.at - now)
            continue
        read_ms.append(outcome.at - now)
        # A write counts as saved from the moment it was acknowledged, not when it started.
        done = [entry for entry in in_flight.get(key, []) if entry[0] <= now]
        promised[key] = max([promised.get(key, 0)] + [stamp for _, stamp in done])
        in_flight[key] = [entry for entry in in_flight.get(key, []) if entry[0] > now]
        stale += (outcome.version.stamp if outcome.version else 0) < promised[key]
    return refused, stale, len(read_ms), p99(read_ms), p99(write_ms)


def main() -> None:
    print(f"SIMULATION: {N} replicas in one process; time and network delays are seeded\n")

    print(f"[1/3] A write reaches W of {N} replicas, then a read asks R. Every choice of "
          "replicas:\n      how many reads miss the write?")
    print("      " + "".join(f"{f'R={r}':>10}" for r in range(1, N + 1)))
    for w in range(1, N + 1):
        cells = [count_stale(N, r, w) for r in range(1, N + 1)]
        print(f"      W={w}" + "".join(f"{f'{bad} of {total}':>10}" for bad, total in cells))
    print()

    print(f"[2/3] Network split: client A reaches replica 0, client B the other {N - 1}")
    for r, w in ((1, 1), (2, 2)):
        print(f"      R={r} W={w}, so R + W {'>' if r + w > N else '<='} N")
        for line in split_brain(r, w):
            print(f"        {line}")
    print()

    requests = traffic(random.Random(29))
    print(f"[3/3] {REQUESTS:,} requests, {WRITE_SHARE:.0%} writes. Each replica is slow "
          f"{SLOW_CHANCE:.0%} and\n      unreachable {DOWN_CHANCE:.0%} of the time")
    print(f"      {'':<10}{'refused':>9}{'stale reads':>13}{'read p99':>10}{'write p99':>11}")
    results = {}
    for r, w in SETTINGS:
        refused, stale, _, read_p99, write_p99 = results[r, w] = replay(r, w, requests)
        print(f"      R={r} W={w}{refused:>11,}{stale:>13,}{read_p99:>8.0f} ms{write_p99:>8.0f} ms")
    print()

    fast, safe = results[1, 1], results[2, 2]
    print(f"RESULT: R=1 W=1 refused {fast[0]} requests, and {fast[1]:,} of {fast[2]:,} reads "
          f"({fast[1] / fast[2]:.1%}) missed a saved write.")
    print(f"        R=2 W=2 had {safe[1]} stale reads, for {safe[0]} refusals and a p99 read of "
          f"{safe[3]:.0f} ms instead of {fast[3]:.0f}.")
    print("        Consistency costs availability during a split, and latency the rest of "
          "the time.")


if __name__ == "__main__":
    main()
