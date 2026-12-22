from __future__ import annotations

import random
import unittest
from pathlib import Path

from overload import Policy, Setup, simulate

SETUP = Setup()  # 8 workers, 0.1 s each: capacity 80 a second
CAPACITY = SETUP.capacity


def run(load: float, policy: Policy, seconds: float = 20, setup: Setup = SETUP):
    return simulate([(seconds, load * CAPACITY)], policy, setup, random.Random(1))[0]


class UnderCapacityTest(unittest.TestCase):
    def test_light_load_answers_everything_in_time(self) -> None:
        for policy in (Policy(), Policy(limit=40), Policy(drop_expired=True)):
            stats = run(0.25, policy)
            self.assertEqual((stats.late, stats.shed, stats.dropped, stats.retries), (0, 0, 0, 0))
            self.assertAlmostEqual(stats.goodput, 0.25 * CAPACITY, delta=0.1 * 0.25 * CAPACITY)

    def test_good_answers_never_waited_past_the_timeout(self) -> None:
        stats = run(1.5, Policy())
        self.assertTrue(stats.waits)
        self.assertLess(max(stats.waits), SETUP.timeout)
        self.assertEqual(len(stats.waits), stats.good)


class OverloadTest(unittest.TestCase):
    def test_an_unbounded_queue_collapses_and_a_limit_holds_capacity(self) -> None:
        unbounded, limited = run(1.5, Policy()), run(1.5, Policy(limit=40))
        self.assertLess(unbounded.goodput, 0.5 * CAPACITY)
        self.assertGreater(limited.goodput, 0.9 * CAPACITY)
        self.assertGreater(unbounded.late, 10 * limited.late)  # the collapse is wasted work

    def test_a_queue_longer_than_the_timeout_collapses_too(self) -> None:
        # 400 waiting requests take about 5 s to clear, and clients give up after 1 s.
        self.assertLess(run(1.5, Policy(limit=400)).goodput, 0.5 * CAPACITY)

    def test_shed_requests_cost_no_work(self) -> None:
        stats = run(1.0, Policy(limit=0))
        self.assertEqual((stats.good, stats.late), (0, 0))
        self.assertGreater(stats.shed, 0)

    def test_dropping_expired_work_skips_requests_nobody_waits_for(self) -> None:
        plain, dropping = run(2.0, Policy()), run(2.0, Policy(drop_expired=True))
        self.assertGreater(dropping.dropped, 0)
        self.assertEqual(plain.dropped, 0)
        self.assertLess(dropping.late, plain.late)

    def test_retries_add_load_only_when_allowed(self) -> None:
        self.assertEqual(run(1.5, Policy(), setup=Setup(retries=0)).retries, 0)
        self.assertGreater(run(1.5, Policy()).retries, 0)


class RecoveryTest(unittest.TestCase):
    def spike(self, policy: Policy) -> list[float]:
        phases = [(10, 0.8 * CAPACITY), (10, 2.0 * CAPACITY), (30, 0.8 * CAPACITY)]
        return [s.goodput for s in simulate(phases, policy, SETUP, random.Random(1))]

    def test_without_a_limit_retries_keep_the_server_down_after_the_spike(self) -> None:
        self.assertLess(self.spike(Policy())[-1], 0.1 * CAPACITY)

    def test_with_a_limit_it_recovers(self) -> None:
        self.assertGreater(self.spike(Policy(limit=40))[-1], 0.7 * CAPACITY)


class InputTest(unittest.TestCase):
    def test_same_seed_same_result(self) -> None:
        self.assertEqual(run(1.2, Policy(limit=40)), run(1.2, Policy(limit=40)))

    def test_bad_inputs_are_refused(self) -> None:
        for bad in (lambda: Policy(limit=-1), lambda: Policy(limit=True),
                    lambda: Setup(workers=0), lambda: Setup(service_time=0),
                    lambda: Setup(timeout=0), lambda: run(1.0, Policy(), seconds=0),
                    lambda: simulate([], Policy(), SETUP, random.Random(1)),
                    lambda: run(1.0, Policy(), setup=Setup(retries=-1))):
            with self.assertRaises(ValueError):
                bad()


class StyleTest(unittest.TestCase):
    def test_lines_are_100_characters_or_less(self) -> None:
        for path in Path(__file__).parent.glob("*.py"):
            for number, line in enumerate(path.read_text().splitlines(), 1):
                self.assertLessEqual(len(line), 100, f"{path.name}:{number}")


if __name__ == "__main__":
    unittest.main()
