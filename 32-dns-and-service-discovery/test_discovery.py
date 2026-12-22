from __future__ import annotations

import math
import unittest
from pathlib import Path

from discovery import NameServer, Registry, Resolver, check_ttl, in_zone


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def tree(ttl: float = 60, referral_ttl: float = 1_000) -> tuple[NameServer, ...]:
    root, com, shop = NameServer("root"), NameServer("com"), NameServer("shop.com")
    root.delegate("com", com, referral_ttl)
    com.delegate("shop.com", shop, referral_ttl)
    shop.set("api.shop.com", ["10.0.0.1"], ttl)
    return root, com, shop


class NameServerTest(unittest.TestCase):
    def test_zones_match_whole_labels_only(self) -> None:
        self.assertTrue(in_zone("api.shop.com", "shop.com"))
        self.assertTrue(in_zone("shop.com", "shop.com"))
        self.assertFalse(in_zone("evilshop.com", "shop.com"))

    def test_answers_its_own_records_and_refers_the_rest(self) -> None:
        root, com, shop = tree()
        self.assertEqual(shop.ask("api.shop.com").addresses, ("10.0.0.1",))
        self.assertIs(root.ask("api.shop.com").referral, com)
        self.assertIs(com.ask("api.shop.com").referral, shop)

    def test_the_most_specific_delegation_wins(self) -> None:
        com, shop, eu = NameServer("com"), NameServer("shop.com"), NameServer("eu.shop.com")
        com.delegate("shop.com", shop, 10)
        com.delegate("eu.shop.com", eu, 10)
        self.assertIs(com.ask("api.eu.shop.com").referral, eu)

    def test_unknown_names_and_bad_records_are_refused(self) -> None:
        root, _, shop = tree()
        with self.assertRaises(LookupError):
            root.ask("api.shop.org")
        with self.assertRaises(ValueError):
            shop.set("empty.shop.com", [], 60)
        for ttl in (-1, math.inf, math.nan, True):
            with self.assertRaises(ValueError):
                check_ttl(ttl)


class ResolverTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.root, self.com, self.shop = tree(ttl=60, referral_ttl=1_000)
        self.resolver = Resolver(self.root, self.clock)

    def counts(self) -> tuple[int, int, int]:
        return self.root.queries, self.com.queries, self.shop.queries

    def test_first_lookup_walks_the_tree_then_the_cache_answers(self) -> None:
        self.assertEqual(self.resolver.resolve("api.shop.com"), ("10.0.0.1",))
        self.assertEqual(self.counts(), (1, 1, 1))
        self.clock.now = 59.9
        self.resolver.resolve("api.shop.com")
        self.assertEqual(self.counts(), (1, 1, 1))

    def test_an_expired_answer_asks_only_the_deepest_cached_server(self) -> None:
        self.resolver.resolve("api.shop.com")
        self.clock.now = 60
        self.resolver.resolve("api.shop.com")
        self.assertEqual(self.counts(), (1, 1, 2))
        self.clock.now = 1_000  # now the referrals have expired too
        self.resolver.resolve("api.shop.com")
        self.assertEqual(self.counts(), (2, 2, 3))
        self.assertEqual(self.resolver.upstream, 7)

    def test_a_changed_record_is_seen_exactly_when_the_ttl_runs_out(self) -> None:
        self.resolver.resolve("api.shop.com")
        self.shop.set("api.shop.com", ["10.0.0.9"], 60)
        self.clock.now = 59.9
        self.assertEqual(self.resolver.resolve("api.shop.com"), ("10.0.0.1",))
        self.clock.now = 60
        self.assertEqual(self.resolver.resolve("api.shop.com"), ("10.0.0.9",))

    def test_ttl_zero_is_never_reused(self) -> None:
        self.shop.set("api.shop.com", ["10.0.0.1"], 0)
        self.resolver.resolve("api.shop.com")
        self.resolver.resolve("api.shop.com")
        self.assertEqual(self.shop.queries, 2)

    def test_a_referral_loop_is_refused_instead_of_hanging(self) -> None:
        one, two = NameServer("one"), NameServer("two")
        one.delegate("com", two, 60)
        two.delegate("com", one, 60)
        with self.assertRaises(LookupError):
            Resolver(one, self.clock).resolve("api.com")


class RegistryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.registry = Registry(lease=15, clock=self.clock)

    def test_heartbeats_keep_an_instance_listed(self) -> None:
        lease = self.registry.register("api", "10.0.0.1")
        for now in (5, 10, 15, 20):
            self.clock.now = now
            lease = self.registry.heartbeat(lease)
            self.assertIsNotNone(lease)
        self.assertEqual(self.registry.lookup("api"), ["10.0.0.1"])

    def test_a_silent_instance_drops_out_when_its_lease_runs_out(self) -> None:
        lease = self.registry.register("api", "10.0.0.1")
        self.registry.register("api", "10.0.0.2")
        self.clock.now = 10
        self.registry.heartbeat(lease)
        self.clock.now = 14.9
        self.assertEqual(self.registry.lookup("api"), ["10.0.0.1", "10.0.0.2"])
        self.clock.now = 15
        self.assertEqual(self.registry.lookup("api"), ["10.0.0.1"])

    def test_a_dropped_instance_must_register_again(self) -> None:
        lease = self.registry.register("api", "10.0.0.1")
        self.clock.now = 15
        self.assertIsNone(self.registry.heartbeat(lease))
        self.registry.register("api", "10.0.0.1")
        self.assertEqual(self.registry.lookup("api"), ["10.0.0.1"])

    def test_a_clean_shutdown_leaves_at_once(self) -> None:
        lease = self.registry.register("api", "10.0.0.1")
        self.assertTrue(self.registry.deregister(lease))
        self.assertEqual(self.registry.lookup("api"), [])
        self.assertEqual(self.registry.lookups, 1)

    def test_mistakes_are_refused(self) -> None:
        self.registry.register("api", "10.0.0.1")
        with self.assertRaises(ValueError):
            self.registry.register("api", "10.0.0.1")
        with self.assertRaises(ValueError):
            self.registry.register("a/b", "10.0.0.1")
        for lease in (0, -1, math.inf, math.nan):
            with self.assertRaises(ValueError):
                Registry(lease, self.clock)
        self.assertEqual(self.registry.lookup("unknown"), [])


class StyleTest(unittest.TestCase):
    def test_lines_are_100_characters_or_less(self) -> None:
        for path in Path(__file__).parent.glob("*.py"):
            for number, line in enumerate(path.read_text().splitlines(), 1):
                self.assertLessEqual(len(line), 100, f"{path.name}:{number}")


if __name__ == "__main__":
    unittest.main()
