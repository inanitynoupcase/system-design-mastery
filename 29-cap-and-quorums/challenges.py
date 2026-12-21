"""Challenges for chapter 29. Run with:  python challenges.py

These tests fail until you build the features they describe. Edit quorum.py.
Hints are in the README's "Challenges" section.

Challenge 1 - Read repair.
    Add a `repair` argument to QuorumStore.read, False by default. When it's True, every replica
    among the R that answered with an older version, or with nothing, is sent the newest one. It
    arrives when the read finishes (the Outcome's `at`). Replicas that didn't answer are left
    alone, and the read returns what it returned before.

Challenge 2 - Read your own writes.
    Add an `at_least` argument to QuorumStore.read, 0 by default. If the newest of the first R
    answers has a lower stamp, keep taking the next answers, soonest first, until one has a stamp
    of at least `at_least`, and return that version at that answer's time. If no reachable
    replica has one, raise Unavailable. A client passes the stamp of its own last write, so it
    never sees its change disappear, even at R=1 W=1.
"""

from __future__ import annotations

import unittest

from quorum import QuorumStore, Unavailable, Version

OLD, NEW = Version(1, "old"), Version(2, "new")


def store_with_one_stale_replica(r: int, w: int) -> QuorumStore:
    """Replicas 0 and 1 have NEW; replica 2 missed it and still has OLD."""
    store = QuorumStore(3, r, w)
    store.write("a", "old", 0, [0, 0, 0])
    store.write("a", "new", 10, [0, 0, None])
    return store


class Challenge1ReadRepair(unittest.TestCase):
    def test_a_stale_replica_that_answered_is_repaired(self) -> None:
        store = store_with_one_stale_replica(2, 2)
        outcome = store.read("a", 20, [None, 3, 5], repair=True)
        self.assertEqual(outcome, (NEW, 25))
        self.assertEqual(store.replicas[2].get("a", 24), OLD)  # the repair arrives at 25
        self.assertEqual(store.replicas[2].get("a", 25), NEW)

    def test_without_repair_nothing_changes(self) -> None:
        for kwargs in ({}, {"repair": False}):
            with self.subTest(kwargs=kwargs):
                store = store_with_one_stale_replica(2, 2)
                self.assertEqual(store.read("a", 20, [None, 3, 5], **kwargs), (NEW, 25))
                self.assertEqual(store.replicas[2].get("a", 100), OLD)

    def test_only_replicas_that_answered_are_repaired(self) -> None:
        store = QuorumStore(3, 2, 1)
        store.write("a", "new", 0, [0, None, None])
        self.assertEqual(store.read("a", 10, [1, 2, 50], repair=True).version.value, "new")
        self.assertEqual([replica.get("a", 1_000) for replica in store.replicas],
                         [Version(1, "new"), Version(1, "new"), None])


class Challenge2ReadYourWrites(unittest.TestCase):
    def test_a_stale_first_answer_is_skipped(self) -> None:
        store = store_with_one_stale_replica(1, 1)
        self.assertEqual(store.read("a", 20, [9, 30, 2]), (OLD, 22))
        self.assertEqual(store.read("a", 20, [9, 30, 2], at_least=2), (NEW, 29))

    def test_a_fresh_enough_first_answer_is_used_at_once(self) -> None:
        store = store_with_one_stale_replica(1, 1)
        self.assertEqual(store.read("a", 20, [9, 30, 2], at_least=1), (OLD, 22))
        self.assertEqual(store.read("a", 20, [9, 30, 2], at_least=0), (OLD, 22))

    def test_it_refuses_when_no_reachable_replica_is_fresh_enough(self) -> None:
        store = store_with_one_stale_replica(1, 1)
        self.assertRaises(Unavailable, store.read, "a", 20, [None, None, 2], at_least=2)
        self.assertRaises(Unavailable, store.read, "a", 20, [9, 30, 2], at_least=3)


if __name__ == "__main__":
    unittest.main()
