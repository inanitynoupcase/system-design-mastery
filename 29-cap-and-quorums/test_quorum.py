"""Tests for quorum.py. Run with:  python -m unittest"""

from __future__ import annotations

import math
import random
import unittest

from quorum import QuorumStore, Unavailable, Version, count_stale

ALL = [0, 0, 0]


class SettingsTest(unittest.TestCase):
    def test_bad_sizes_are_refused(self) -> None:
        for n, r, w in ((0, 1, 1), (3, 0, 1), (3, 1, 0), (3, 4, 1), (3, 1, 4), (3.0, 1, 1),
                        (True, 1, 1), (3, True, 1), (3, 1, "2"), (-1, 1, 1)):
            with self.subTest(n=n, r=r, w=w):
                self.assertRaises(ValueError, QuorumStore, n, r, w)

    def test_one_replica_is_allowed(self) -> None:
        store = QuorumStore(1, 1, 1)
        store.write("a", 1, 0, [0])
        self.assertEqual(store.read("a", 0, [0]).version, Version(1, 1))

    def test_bad_delays_and_times_are_refused(self) -> None:
        store = QuorumStore(3, 2, 2)
        for delays in ([0, 0], [0, 0, 0, 0], [0, 0, -1], [0, 0, math.nan], [0, 0, math.inf],
                       [0, 0, True], [0, 0, "1"]):
            with self.subTest(delays=delays):
                self.assertRaises(ValueError, store.write, "a", 1, 0, delays)
                self.assertRaises(ValueError, store.read, "a", 0, delays)
        for now in (math.nan, math.inf, True, "0"):
            with self.subTest(now=now):
                self.assertRaises(ValueError, store.write, "a", 1, now, ALL)


class WriteAndReadTest(unittest.TestCase):
    def test_a_write_is_acknowledged_when_the_wth_copy_arrives(self) -> None:
        for w, expected in ((1, 102), (2, 105), (3, 140)):
            with self.subTest(w=w):
                outcome = QuorumStore(3, 1, w).write("a", "x", 100, [40, 2, 5])
                self.assertEqual((outcome.version, outcome.at), (Version(1, "x"), expected))

    def test_a_read_returns_after_the_rth_answer(self) -> None:
        for r, expected in ((1, 3), (2, 7), (3, 9)):
            with self.subTest(r=r):
                store = QuorumStore(3, r, 1)
                store.write("a", "x", 0, ALL)
                self.assertEqual(store.read("a", 1, [8, 2, 6]).at, expected)

    def test_every_reachable_replica_gets_the_write_not_only_the_first_w(self) -> None:
        store = QuorumStore(3, 1, 1)
        store.write("a", "x", 0, [1, 50, None])
        self.assertEqual([replica.get("a", 100) for replica in store.replicas],
                         [Version(1, "x"), Version(1, "x"), None])

    def test_a_copy_still_on_its_way_is_not_seen(self) -> None:
        store = QuorumStore(3, 1, 1)
        store.write("a", "old", 0, ALL)
        store.write("a", "new", 10, [1, 100, 100])
        self.assertEqual(store.read("a", 20, [None, 0, 0]).version.value, "old")
        self.assertEqual(store.read("a", 200, [None, 0, 0]).version.value, "new")

    def test_the_highest_stamp_wins_even_if_it_arrived_first(self) -> None:
        store = QuorumStore(1, 1, 1)
        store.write("a", "first", 0, [50])  # overtaken on the network
        store.write("a", "second", 1, [1])
        self.assertEqual(store.read("a", 10, [0]).version, Version(2, "second"))
        self.assertEqual(store.read("a", 100, [0]).version, Version(2, "second"))

    def test_the_newest_of_the_r_answers_wins(self) -> None:
        store = QuorumStore(3, 2, 1)
        store.write("a", "old", 0, ALL)
        store.write("a", "new", 1, [None, None, 0])
        self.assertEqual(store.read("a", 2, [0, 5, 3]).version.value, "new")
        self.assertEqual(store.read("a", 2, [0, 3, 5]).version.value, "old")

    def test_a_missing_key_reads_as_none(self) -> None:
        self.assertIsNone(QuorumStore(3, 2, 2).read("nope", 0, ALL).version)

    def test_keys_are_independent(self) -> None:
        store = QuorumStore(3, 2, 2)
        store.write("a", 1, 0, ALL)
        store.write("b", 2, 0, ALL)
        self.assertEqual([store.read(key, 1, ALL).version.value for key in "ab"], [1, 2])


class PartitionTest(unittest.TestCase):
    def test_too_few_reachable_replicas_refuses_and_leaves_no_copy(self) -> None:
        store = QuorumStore(3, 2, 2)
        with self.assertRaisesRegex(Unavailable, "1 of 3 replicas reachable, needs 2"):
            store.write("a", "x", 0, [0, None, None])
        self.assertEqual([replica.get("a", 100) for replica in store.replicas], [None] * 3)
        self.assertRaises(Unavailable, store.read, "a", 0, [0, None, None])

    def test_with_quorums_only_the_majority_side_answers(self) -> None:
        store = QuorumStore(3, 2, 2)
        self.assertRaises(Unavailable, store.write, "a", "minority", 0, [0, None, None])
        store.write("a", "majority", 0, [None, 0, 0])
        self.assertEqual(store.read("a", 1, [None, 0, 0]).version.value, "majority")

    def test_with_r1_w1_both_sides_answer_and_one_write_is_lost_after_sync(self) -> None:
        store = QuorumStore(3, 1, 1)
        store.write("a", "left", 0, [0, None, None])
        store.write("a", "right", 0, [None, 0, 0])
        self.assertEqual(store.read("a", 1, [0, None, None]).version.value, "left")
        self.assertEqual(store.sync(2), 1)
        self.assertEqual({replica.get("a", 2) for replica in store.replicas},
                         {Version(2, "right")})

    def test_sync_ignores_copies_that_have_not_arrived_and_fixes_nothing_twice(self) -> None:
        store = QuorumStore(3, 1, 1)
        store.write("a", "x", 0, [100, 100, 100])
        self.assertEqual(store.sync(1), 0)
        self.assertEqual(store.sync(200), 0)
        store.write("a", "y", 300, [0, None, None])
        self.assertEqual((store.sync(400), store.sync(500)), (2, 0))


class OverlapTest(unittest.TestCase):
    def test_reads_miss_a_write_only_when_r_plus_w_is_at_most_n(self) -> None:
        for n in range(1, 6):
            for r in range(1, n + 1):
                for w in range(1, n + 1):
                    with self.subTest(n=n, r=r, w=w):
                        stale, reads = count_stale(n, r, w)
                        self.assertEqual(reads, math.comb(n, r) * math.comb(n, w))
                        # A read misses when all R asked replicas are among the N - W not written.
                        self.assertEqual(stale, math.comb(n, w) * math.comb(n - w, r))
                        self.assertEqual(stale == 0, r + w > n)

    def stale_reads(self, seed: int, overlap: bool) -> tuple[int, tuple[int, int, int]]:
        """Random traffic with outages and slow replicas: (stale reads, (n, r, w))."""
        rng = random.Random(seed)
        n = rng.randint(1, 5) if overlap else rng.randint(2, 5)
        r = rng.randint(1, n if overlap else n - 1)
        w = rng.randint(n - r + 1, n) if overlap else rng.randint(1, n - r)
        store, promised, now, stale = QuorumStore(n, r, w), {}, 0.0, 0
        for _ in range(300):
            now += rng.random() * 3
            delays = [None if rng.random() < 0.1 else rng.random() * 50 for _ in range(n)]
            key = rng.choice("ab")
            try:
                if rng.random() < 0.4:
                    promised.setdefault(key, []).append(store.write(key, now, now, delays))
                    continue
                seen = store.read(key, now, delays).version
            except Unavailable:
                continue
            acked = [done.version.stamp for done in promised.get(key, []) if done.at <= now]
            stale += (seen.stamp if seen else 0) < max(acked, default=0)
            if rng.random() < 0.05:
                store.sync(now)
        return stale, (n, r, w)

    def test_random_traffic_never_reads_stale_when_quorums_overlap(self) -> None:
        for seed in range(20):
            stale, sizes = self.stale_reads(seed, overlap=True)
            with self.subTest(seed=seed, n_r_w=sizes):
                self.assertEqual(stale, 0)

    def test_the_same_traffic_reads_stale_when_they_do_not(self) -> None:
        # Shows the check above can fail. Without the overlap, staleness depends on timing, so
        # a single short run may get lucky; across 20 runs it shows up in most of them.
        runs = [self.stale_reads(seed, overlap=False)[0] for seed in range(20)]
        self.assertGreaterEqual(sum(stale > 0 for stale in runs), 15)

if __name__ == "__main__":
    unittest.main()
