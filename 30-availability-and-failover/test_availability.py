"""Tests for availability.py. Run with:  python -m unittest"""

from __future__ import annotations

import math
import random
import unittest

from availability import (HOURS_PER_YEAR, Setup, down_periods, down_until, formula, merge,
                          next_failure, serve, simulate)

NEVER = random.Random(0)  # a coin for setups whose failovers never fail
FOUR = ("every copy down", "failover gaps", "failed failovers", "shared failures")


class AlwaysFails(random.Random):
    def random(self) -> float:
        return 0.0  # below any failover_fails > 0


def lost(setup: Setup, own, shared=(), horizon: float = 100.0, coin=NEVER) -> dict[str, float]:
    return {cause: round(hours, 6) for cause, hours
            in serve(setup, [list(p) for p in own], list(shared), horizon, coin).items()}


class SetupTest(unittest.TestCase):
    def test_bad_settings_are_refused(self) -> None:
        bad = [{"servers": 0}, {"servers": True}, {"servers": 2.0}, {"mtbf_h": 0},
               {"mttr_h": 0}, {"mttr_h": -1}, {"failover_s": math.nan},
               {"failover_s": math.inf}, {"failover_fails": 1.5}, {"manual_h": True},
               {"shared_per_year": "3"}]
        for kwargs in bad:
            with self.subTest(**kwargs):
                self.assertRaises(ValueError, Setup, **kwargs)

    def test_bad_years_are_refused(self) -> None:
        for years in (0, -1, 1.5, True):
            with self.subTest(years=years):
                self.assertRaises(ValueError, simulate, Setup(), years, 1)


class PeriodsTest(unittest.TestCase):
    def test_down_periods_are_sorted_separate_and_inside_the_horizon(self) -> None:
        periods = down_periods(random.Random(1), 100, 5, 50_000)
        self.assertGreater(len(periods), 300)
        for (start, end), (next_start, _) in zip(periods, periods[1:]):
            self.assertLess(start, end)
            self.assertLess(end, next_start)
        self.assertLessEqual(periods[-1][1], 50_000)

    def test_down_periods_average_out_to_the_means(self) -> None:
        periods = down_periods(random.Random(2), 100, 5, 2_000_000)
        down = sum(end - start for start, end in periods)
        self.assertAlmostEqual(down / len(periods), 5, delta=0.25)
        self.assertAlmostEqual((2_000_000 - down) / len(periods), 100, delta=5)

    def test_merge_joins_overlapping_and_touching_periods(self) -> None:
        self.assertEqual(merge([(5, 6), (1, 3), (2, 4), (4, 4.5), (8, 9)]),
                         [(1, 4.5), (5, 6), (8, 9)])
        self.assertEqual(merge([]), [])

    def test_down_until_and_next_failure(self) -> None:
        periods = [(10.0, 14.0), (20.0, 21.0)]
        self.assertEqual([down_until(periods, t) for t in (5, 10, 13.9, 14, 20.5)],
                         [None, 14.0, 14.0, None, 21.0])
        self.assertEqual([next_failure(periods, t) for t in (0, 12, 14, 21)],
                         [10.0, 12, 20.0, math.inf])


class ServeTest(unittest.TestCase):
    def test_one_server_is_down_for_every_repair(self) -> None:
        self.assertEqual(lost(Setup(), [[(10, 14), (50, 51)]])["every copy down"], 5)

    def test_a_standby_turns_a_repair_into_a_failover_gap(self) -> None:
        setup = Setup(servers=2, failover_s=36)  # 0.01 hours
        result = lost(setup, [[(10, 14)], []])
        self.assertEqual([result[cause] for cause in FOUR], [0, 0.01, 0, 0])

    def test_the_standby_carries_on_after_the_old_primary_is_repaired(self) -> None:
        # Server 0 fails at 10 and server 1 takes over. Server 1 fails at 30, after 0 is back,
        # so that's a second failover, not an outage.
        self.assertEqual(lost(Setup(servers=2, failover_s=36), [[(10, 14)], [(30, 31)]])
                         ["failover gaps"], 0.02)

    def test_a_standby_that_is_down_too_means_waiting_for_a_repair(self) -> None:
        result = lost(Setup(servers=2), [[(10, 14)], [(8, 12)]])
        self.assertEqual((result["every copy down"], result["failover gaps"]), (2, 0))

    def test_a_shared_failure_counts_as_shared(self) -> None:
        result = lost(Setup(servers=3), [[], [], []], shared=[(40, 41.5)])
        self.assertEqual((result["shared failures"], result["every copy down"]), (1.5, 0))

    def test_a_new_primary_that_dies_during_the_failover_is_noticed(self) -> None:
        # Failover takes 0.5 hours; server 1 dies 0.1 hours in, server 2 must take over.
        result = lost(Setup(servers=3, failover_s=1_800), [[(10, 20)], [(10.1, 30)], []])
        self.assertEqual(result["failover gaps"], 1.0)

    def test_a_failed_failover_waits_for_a_person_or_the_repair(self) -> None:
        setup = Setup(servers=2, failover_fails=0.5, manual_h=1)
        for repair, expected in ((14, 1), (10.25, 0.25)):
            with self.subTest(repair=repair):
                self.assertEqual(lost(setup, [[(10, repair)], []], coin=AlwaysFails())
                                 ["failed failovers"], expected)


class SimulateTest(unittest.TestCase):
    def test_one_server_matches_the_formula(self) -> None:
        setup = Setup(mtbf_h=500, mttr_h=10)
        simulated = sum(simulate(setup, 400, 7).values())
        self.assertAlmostEqual(simulated, (1 - formula(setup)) * HOURS_PER_YEAR, delta=4)

    def test_a_spare_with_instant_failover_is_close_to_the_formula(self) -> None:
        setup = Setup(servers=2, mtbf_h=500, mttr_h=50)  # long repairs, so overlaps are common
        simulated = sum(simulate(setup, 400, 7).values())
        expected = (1 - formula(setup)) * HOURS_PER_YEAR
        self.assertLess(abs(simulated - expected) / expected, 0.1)

    def test_the_same_seed_gives_the_same_years(self) -> None:
        setup = Setup(servers=2, failover_s=60, failover_fails=0.1, shared_per_year=2)
        self.assertEqual(simulate(setup, 50, 3), simulate(setup, 50, 3))
        self.assertNotEqual(simulate(setup, 50, 3), simulate(setup, 50, 4))

    def test_each_cause_appears_only_when_it_is_switched_on(self) -> None:
        quiet = simulate(Setup(servers=2), 200, 5)
        self.assertEqual((quiet["failover gaps"], quiet["failed failovers"],
                          quiet["shared failures"]), (0, 0, 0))
        noisy = simulate(Setup(servers=2, failover_s=60, failover_fails=0.1,
                               shared_per_year=2), 200, 5)
        self.assertTrue(all(noisy[cause] > 0 for cause in FOUR))

    def test_a_third_server_cannot_help_with_shared_failures(self) -> None:
        two = Setup(servers=2, failover_s=60, shared_per_year=3)
        three = Setup(servers=3, failover_s=60, shared_per_year=3)
        a, b = simulate(two, 300, 9), simulate(three, 300, 9)
        self.assertEqual(a["shared failures"], b["shared failures"])
        self.assertLess(b["every copy down"], a["every copy down"])

    def test_failover_gaps_grow_with_the_failover_time(self) -> None:
        short = simulate(Setup(servers=2, failover_s=10), 300, 11)["failover gaps"]
        long = simulate(Setup(servers=2, failover_s=20), 300, 11)["failover gaps"]
        self.assertAlmostEqual(long / short, 2, delta=0.01)


if __name__ == "__main__":
    unittest.main()
