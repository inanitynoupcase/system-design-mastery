"""Demo: losing events to crashes, the outbox that stops it, and sagas with and without undo.

SIMULATION: every service, database and queue lives in one process. Crashes are simulated by
raising an exception at named points, chosen by a seeded random generator, so every run
prints the same numbers. Every number is computed by saga.py and the loops below.
"""

from __future__ import annotations

import random
from collections.abc import Generator

from saga import Crash, Orders, Queue, Shipping, Shop, Write, checkout, saga

ORDERS = 5_000
CRASH = 0.01  # each crash point kills the process 1% of the time
EVERY = 100  # orders between relay runs, and between shipping reading its queue
CUSTOMERS = 2_000
UNITS = 1_500  # lamps in stock
PRICE = 100
BROKE = 0.2  # share of customers whose card is declined
IN_FLIGHT = 50  # part 3: checkouts running at the same time
BANK_WAIT = 10  # turns a checkout waits for the bank before its card is charged or declined
SEED = 34


def dual_write(write: Write) -> tuple[int, int, int, int]:
    rng = random.Random(SEED)
    queue = Queue("events", visibility_timeout=30, clock=lambda: 0.0)
    orders = Orders(queue, write, crash_at=lambda point: rng.random() < CRASH)
    shipping = Shipping(queue)
    for number in range(ORDERS):
        try:
            orders.place(f"o{number}")
        except Crash:
            pass  # the process restarts; the client may try again, but here it doesn't
        if number % EVERY == EVERY - 1:
            try:
                if write is Write.OUTBOX:
                    orders.relay()
            except Crash:
                pass  # the relay restarts, and the next run carries on where it stopped
            shipping.drain()
    while orders.outbox():  # a restarted relay carries on until nothing is left
        try:
            orders.relay()
        except Crash:
            pass
    shipping.drain()
    saved = orders.saved()
    return (len(saved), len(saved - shipping.shipped), len(shipping.shipped - saved),
            shipping.repeats)


def customers(rng: random.Random) -> list[int]:
    return [PRICE // 2 if rng.random() < BROKE else PRICE * 5 for _ in range(CUSTOMERS)]


def run_checkouts(compensate: bool, in_flight: int, units: int) -> dict[str, int]:
    """Run every customer's checkout saga, `in_flight` at a time, stepping a random one."""
    rng = random.Random(SEED)
    balances = customers(rng)
    shop = Shop({"lamp": units}, {f"c{i}": cash for i, cash in enumerate(balances)})
    waiting = list(range(CUSTOMERS))
    active: dict[int, tuple[Generator[str, None, bool], list[str]]] = {}
    result = {"confirmed": 0, "no stock": 0, "declined": 0, "refused, could pay": 0}
    while waiting or active:
        while waiting and len(active) < in_flight:
            who = waiting.pop(0)
            steps = checkout(shop, f"o{who}", f"c{who}", "lamp", PRICE, BANK_WAIT)
            active[who] = (saga(steps, compensate), [])
        who = rng.choice(list(active))
        run, done = active[who]
        try:
            done.append(next(run))
        except StopIteration as stop:  # the saga finished; its return value says how
            del active[who]
            if stop.value:
                result["confirmed"] += 1
            elif "reserve stock" in done:
                result["declined"] += 1
            else:
                result["no stock"] += 1
                result["refused, could pay"] += balances[who] >= PRICE
    state = {**shop.stock.state(), **shop.orders.state()}
    result["unsold"] = state["stock/lamp"]
    result["units lost"] = units - state["stock/lamp"] - result["confirmed"]
    result["stuck pending"] = sum(1 for value in state.values() if value == "pending")
    return result


def main() -> None:
    print(f"SIMULATION: services, databases and a queue in one process; crashes are simulated\n")
    print(f"[1/3] {ORDERS:,} orders saved and announced to shipping; each crash point kills"
          f" the process {CRASH:.0%}")
    print("      of the time")
    print("                              orders saved   never shipped   shipped, no order"
          "   repeats ignored")
    rows = {}
    for write in Write:
        rows[write] = saved, lost, phantom, repeats = dual_write(write)
        print(f"      {write.value:<24}{saved:>12,}{lost:>16,}{phantom:>20,}{repeats:>18,}")

    print(f"\n[2/3] {CUSTOMERS:,} checkouts for {UNITS:,} lamps, one at a time; {BROKE:.0%} of"
          " cards are declined")
    print("                      confirmed   no stock   declined   units lost   stuck pending")
    undo, no_undo = (run_checkouts(c, 1, UNITS) for c in (True, False))
    for label, row in (("with undo", undo), ("without undo", no_undo)):
        print(f"      {label:<14}{row['confirmed']:>11,}{row['no stock']:>11,}"
              f"{row['declined']:>11,}{row['units lost']:>13,}{row['stuck pending']:>16,}")

    payers = sum(1 for cash in customers(random.Random(SEED)) if cash >= PRICE)
    print(f"\n[3/3] {payers:,} lamps: exactly one for every customer who can pay. The bank"
          f" takes {BANK_WAIT} turns to answer")
    for label, in_flight in (("one at a time", 1), (f"{IN_FLIGHT} at once", IN_FLIGHT)):
        row = run_checkouts(True, in_flight, payers)  # the last row, at once, is used below
        print(f"      {label:<14} sold {row['confirmed']:>5,}, unsold {row['unsold']:>3,},"
              f" customers who could pay but were refused {row['refused, could pay']:>3,}")
    lost = rows[Write.COMMIT_THEN_PUBLISH][1]
    print(f"\nRESULT: committing then publishing lost {lost:,} orders to a crash; the outbox lost"
          f" {rows[Write.OUTBOX][1]:,}.")
    print(f"        Without undo, {no_undo['units lost']:,} lamps vanished and"
          f" {no_undo['stuck pending']:,} orders stayed pending; with undo,"
          f" {undo['units lost']} and {undo['stuck pending']}.")
    print(f"        Running at once, {row['refused, could pay']} customers who could pay were"
          f" told no while {row['unsold']} lamps ended up unsold.")


if __name__ == "__main__":
    main()
