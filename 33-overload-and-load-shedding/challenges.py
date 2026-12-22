"""Challenges for chapter 33. Run with:  python challenges.py

These tests fail until you build the features they describe. Edit overload.py.
Hints are in the README's "Challenges" section.

Challenge 1 - Adaptive LIFO.
    Give Policy a `lifo_after` field, None by default. When more than lifo_after requests are
    waiting, a free worker takes the newest request instead of the oldest. Under overload the
    oldest requests are the ones whose clients are about to give up; the newest still have
    their whole timeout left. With no queue limit at all, this alone keeps goodput up.

Challenge 2 - A retry budget.
    Give Setup a `retry_budget` field, None by default. When it's set (say 0.1), clients send
    a retry only while the retries sent so far stay within that share of the first sends so
    far. Retries help when failures are rare and hurt when everything is failing; a budget
    lets them do the first without the second.
"""

from __future__ import annotations

import random
import unittest

from overload import Policy, Setup, simulate

CAPACITY = Setup().capacity  # 80 a second


def run(load: float, policy: Policy, setup: Setup, seconds: float = 20):
    return simulate([(seconds, load * CAPACITY)], policy, setup, random.Random(1))


class Challenge1AdaptiveLifo(unittest.TestCase):
    def test_lifo_keeps_goodput_up_without_a_queue_limit(self) -> None:
        stats = run(1.5, Policy(lifo_after=20), Setup())[0]
        self.assertGreater(stats.goodput, 0.9 * CAPACITY)

    def test_lifo_recovers_after_a_spike(self) -> None:
        phases = [(10, 0.8 * CAPACITY), (10, 2.0 * CAPACITY), (30, 0.8 * CAPACITY)]
        last = simulate(phases, Policy(lifo_after=20), Setup(), random.Random(1))[-1]
        self.assertGreater(last.goodput, 0.7 * CAPACITY)

    def test_a_short_queue_stays_first_come_first_served(self) -> None:
        light = run(0.25, Policy(lifo_after=20), Setup())[0]
        plain = run(0.25, Policy(), Setup())[0]
        self.assertEqual(light, plain)


class Challenge2RetryBudget(unittest.TestCase):
    def test_retries_stay_within_the_budget(self) -> None:
        stats = run(1.5, Policy(limit=40), Setup(retry_budget=0.1))[0]
        first_sends = 1.5 * CAPACITY * 20  # on average; the margin below covers the variation
        self.assertLessEqual(stats.retries, 0.1 * first_sends * 1.1)

    def test_fewer_retries_same_goodput(self) -> None:
        plain = run(1.5, Policy(limit=40), Setup())[0]
        budget = run(1.5, Policy(limit=40), Setup(retry_budget=0.1))[0]
        self.assertLess(budget.retries, plain.retries / 5)
        self.assertGreater(budget.goodput, 0.9 * CAPACITY)

    def test_without_a_budget_nothing_changes(self) -> None:
        self.assertEqual(run(1.5, Policy(limit=40), Setup())[0].retries,
                         run(1.5, Policy(limit=40), Setup(retries=3))[0].retries)


if __name__ == "__main__":
    unittest.main()
