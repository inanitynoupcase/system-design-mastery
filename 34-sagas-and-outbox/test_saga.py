from __future__ import annotations

import random
import unittest
from pathlib import Path

from saga import (Crash, Orders, Queue, Shipping, Shop, Step, StepFailed, Write, checkout,
                  saga)


def queue() -> Queue:
    return Queue("events", visibility_timeout=30, clock=lambda: 0.0)


def crash_once(at: str):
    """Crash the first time `at` is reached, then never again."""
    fired = []

    def crash_at(point: str) -> bool:
        if point == at and not fired:
            fired.append(point)
            return True
        return False
    return crash_at


def finish(run) -> tuple[list[str], bool]:
    steps = []
    while True:
        try:
            steps.append(next(run))
        except StopIteration as stop:
            return steps, stop.value


class OutboxTest(unittest.TestCase):
    def test_without_crashes_every_way_ships_each_order_once(self) -> None:
        for write in Write:
            events = queue()
            orders, shipping = Orders(events, write), Shipping(events)
            for number in range(5):
                orders.place(f"o{number}")
            orders.relay()
            shipping.drain()
            self.assertEqual(shipping.shipped, orders.saved(), write)
            self.assertEqual(shipping.repeats, 0)

    def test_commit_then_publish_loses_the_event(self) -> None:
        events = queue()
        orders = Orders(events, Write.COMMIT_THEN_PUBLISH, crash_once("between the writes"))
        with self.assertRaises(Crash):
            orders.place("o1")
        Shipping(events).drain()
        self.assertEqual((orders.saved(), len(events)), ({"o1"}, 0))

    def test_publish_then_commit_announces_an_order_that_was_never_saved(self) -> None:
        events = queue()
        orders = Orders(events, Write.PUBLISH_THEN_COMMIT, crash_once("between the writes"))
        with self.assertRaises(Crash):
            orders.place("o1")
        shipping = Shipping(events)
        shipping.drain()
        self.assertEqual((orders.saved(), shipping.shipped), (set(), {"o1"}))
        self.assertEqual(orders.db.active, [])  # the crashed transaction was dropped

    def test_a_relay_crash_sends_twice_and_shipping_ships_once(self) -> None:
        events = queue()
        orders = Orders(events, Write.OUTBOX, crash_once("after publishing"))
        shipping = Shipping(events)
        orders.place("o1")
        with self.assertRaises(Crash):
            orders.relay()
        orders.relay()
        self.assertEqual(orders.outbox(), {})
        shipping.drain()
        self.assertEqual((shipping.shipped, shipping.repeats), ({"o1"}, 1))


class SagaTest(unittest.TestCase):
    def steps(self, log: list[str], fail_at: str = "") -> list[Step]:
        def action(name: str):
            def run() -> None:
                if name == fail_at:
                    raise StepFailed(name)
                log.append(name)
            return run
        return [Step(name, action(name), lambda name=name: log.append(f"undo {name}"))
                for name in ("a", "b", "c")]

    def test_all_steps_run_in_order(self) -> None:
        log: list[str] = []
        self.assertEqual(finish(saga(self.steps(log))), (["a", "b", "c"], True))

    def test_a_failure_undoes_finished_steps_newest_first(self) -> None:
        log: list[str] = []
        finish(saga(self.steps(log, fail_at="c")))
        self.assertEqual(log, ["a", "b", "undo b", "undo a"])

    def test_without_compensation_nothing_is_undone(self) -> None:
        log: list[str] = []
        self.assertEqual(finish(saga(self.steps(log, fail_at="c"), compensate=False)),
                         (["a", "b"], False))
        self.assertEqual(log, ["a", "b"])

    def test_a_slow_step_lets_others_run_first(self) -> None:
        steps = [Step("slow", lambda: None, lambda: None, wait=3)]
        self.assertEqual(finish(saga(steps))[0], ["waiting: slow"] * 3 + ["slow"])


class CheckoutTest(unittest.TestCase):
    def state(self, shop: Shop) -> dict[str, object]:
        return {**shop.orders.state(), **shop.stock.state(), **shop.payments.state()}

    def test_a_declined_card_returns_the_stock_and_cancels(self) -> None:
        shop = Shop({"lamp": 1}, {"ann": 50})
        self.assertFalse(finish(saga(checkout(shop, "o1", "ann", "lamp", 100)))[1])
        self.assertEqual(self.state(shop),
                         {"order/o1": "cancelled", "stock/lamp": 1, "balance/ann": 50})

    def test_no_stock_charges_nothing(self) -> None:
        shop = Shop({"lamp": 0}, {"ann": 500})
        finish(saga(checkout(shop, "o1", "ann", "lamp", 100)))
        self.assertEqual(self.state(shop),
                         {"order/o1": "cancelled", "stock/lamp": 0, "balance/ann": 500})

    def test_interleaved_checkouts_never_lose_stock_or_money(self) -> None:
        rng = random.Random(7)
        balances = {f"c{i}": rng.choice([50, 500]) for i in range(60)}
        shop = Shop({"lamp": 40}, balances)
        runs = {who: saga(checkout(shop, f"o{who}", who, "lamp", 100, bank_wait=2))
                for who in balances}
        while runs:
            who = rng.choice(list(runs))
            try:
                next(runs[who])
            except StopIteration:
                del runs[who]
        state = self.state(shop)
        sold = sum(1 for value in state.values() if value == "confirmed")
        paid = sum(balances.values()) - sum(state[f"balance/{who}"] for who in balances)
        self.assertEqual(sold + state["stock/lamp"], 40)
        self.assertEqual(paid, 100 * sold)
        self.assertNotIn("pending", state.values())

    def test_stock_never_goes_below_zero(self) -> None:
        shop = Shop({"lamp": 0}, {})
        with self.assertRaises(StepFailed):
            shop.change(shop.stock, "stock/lamp", -1)
        self.assertEqual(shop.stock.state(), {"stock/lamp": 0})


class StyleTest(unittest.TestCase):
    def test_lines_are_100_characters_or_less(self) -> None:
        for path in Path(__file__).parent.glob("*.py"):
            for number, line in enumerate(path.read_text().splitlines(), 1):
                self.assertLessEqual(len(line), 100, f"{path.name}:{number}")


if __name__ == "__main__":
    unittest.main()
