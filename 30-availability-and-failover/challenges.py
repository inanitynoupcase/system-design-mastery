"""Challenges for chapter 30. Run with:  python challenges.py

These tests fail until you build the features they describe. Edit availability.py.
Hints are in the README's "Challenges" section.

Challenge 1 - False alarms.
    Add Setup.false_alarms_per_year (default 0): times when the health check wrongly decides a
    healthy primary is dead. Each one switches to a standby for nothing and costs failover_s,
    counted under a new cause, "false alarms", which simulate always reports (0 when off). An
    alarm while the primary is already down, or with no standby up, does nothing.

Challenge 2 - Active-active.
    Add Setup.active_active (default False). Then every server takes an equal share of the
    traffic, so when one fails while k servers were serving, only 1/k of requests fail, for
    failover_s, while the load balancer notices. That counts under "failover gaps" as
    failover_s / k (unless it was the last one serving). Failures of any server count, not
    only the primary's. Time with every server down still counts in full, as before.
"""

from __future__ import annotations

import random
import unittest

from availability import HOURS_PER_YEAR, Setup, serve, simulate

NEVER = random.Random(0)


def gaps(setup: Setup, own: list[list[tuple[float, float]]]) -> dict[str, float]:
    return {cause: round(hours, 6) for cause, hours in serve(setup, own, [], 100, NEVER).items()}


class Challenge1FalseAlarms(unittest.TestCase):
    def test_each_false_alarm_costs_one_failover(self) -> None:
        setup = Setup(servers=2, mtbf_h=10 * HOURS_PER_YEAR, failover_s=3_600,
                      false_alarms_per_year=12)
        result = simulate(setup, 200, 1)
        self.assertAlmostEqual(result["false alarms"], 12, delta=1.5)  # 12 one-hour failovers

    def test_they_are_reported_as_zero_when_off(self) -> None:
        self.assertEqual(simulate(Setup(servers=2, failover_s=60), 50, 1)["false alarms"], 0)

    def test_with_no_standby_an_alarm_does_nothing(self) -> None:
        setup = Setup(servers=1, failover_s=3_600, false_alarms_per_year=12)
        self.assertEqual(simulate(setup, 50, 1)["false alarms"], 0)


class Challenge2ActiveActive(unittest.TestCase):
    def test_one_of_two_failing_loses_half_the_requests_while_it_is_noticed(self) -> None:
        setup = Setup(servers=2, failover_s=36, active_active=True)  # 36 s = 0.01 hours
        self.assertEqual(gaps(setup, [[(10, 14)], []])["failover gaps"], 0.005)

    def test_any_server_failing_counts_not_only_the_first(self) -> None:
        setup = Setup(servers=4, failover_s=36, active_active=True)
        self.assertEqual(gaps(setup, [[], [], [(10, 14)], [(50, 51)]])["failover gaps"], 0.005)
        passive = Setup(servers=4, failover_s=36)
        self.assertEqual(gaps(passive, [[], [], [(10, 14)], [(50, 51)]])["failover gaps"], 0)

    def test_fewer_servers_serving_means_a_bigger_share_lost(self) -> None:
        setup = Setup(servers=3, failover_s=36, active_active=True)
        # Server 0 fails with 3 serving (1/3), then server 1 with 2 serving (1/2).
        result = gaps(setup, [[(10, 20)], [(12, 13)], []])
        self.assertAlmostEqual(result["failover gaps"], 0.01 / 3 + 0.01 / 2, places=6)

    def test_every_server_down_still_counts_in_full(self) -> None:
        setup = Setup(servers=2, failover_s=36, active_active=True)
        result = gaps(setup, [[(10, 14)], [(12, 13)]])
        self.assertEqual(result["every copy down"], 1)


if __name__ == "__main__":
    unittest.main()
