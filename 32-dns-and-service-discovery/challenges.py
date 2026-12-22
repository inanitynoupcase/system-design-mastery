"""Challenges for chapter 32. Run with:  python challenges.py

These tests fail until you build the features they describe. Edit discovery.py.
Hints are in the README's "Challenges" section.

Challenge 1 - Remember "no such name".
    Give NameServer a `negative_ttl` argument, 0 by default. When a name doesn't exist, the
    resolver should remember that for negative_ttl seconds and raise LookupError straight from
    its cache, without asking anyone. This is negative caching: without it, a client retrying
    a typo sends every retry all the way to the authoritative server.

Challenge 2 - Serve stale.
    Give Resolver a `serve_stale` argument, False by default. When it's True and a server
    can't be reached (asking it raises ConnectionError), return the expired answer the
    resolver still holds instead of failing. With no expired answer to fall back on, the
    ConnectionError still goes up to the caller.
"""

from __future__ import annotations

import unittest

from discovery import NameServer, Resolver


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def down(name: str) -> None:
    raise ConnectionError(f"shop.com's server can't be reached (asked for {name})")


def tree(**shop_options: float) -> tuple[NameServer, NameServer]:
    root, com = NameServer("root"), NameServer("com")
    shop = NameServer("shop.com", **shop_options)
    root.delegate("com", com, 1_000)
    com.delegate("shop.com", shop, 1_000)
    shop.set("api.shop.com", ["10.0.0.1"], 60)
    return root, shop


class Challenge1NegativeCaching(unittest.TestCase):
    def test_a_missing_name_is_remembered_for_negative_ttl(self) -> None:
        clock = FakeClock()
        root, shop = tree(negative_ttl=30)
        resolver = Resolver(root, clock)
        with self.assertRaises(LookupError):
            resolver.resolve("typo.shop.com")
        clock.now = 29.9
        with self.assertRaises(LookupError):
            resolver.resolve("typo.shop.com")
        self.assertEqual(shop.queries, 1)
        clock.now = 30
        with self.assertRaises(LookupError):
            resolver.resolve("typo.shop.com")
        self.assertEqual(shop.queries, 2)

    def test_names_that_exist_are_unaffected(self) -> None:
        root, _ = tree(negative_ttl=30)
        self.assertEqual(Resolver(root, FakeClock()).resolve("api.shop.com"), ("10.0.0.1",))

    def test_zero_means_ask_every_time(self) -> None:
        root, shop = tree(negative_ttl=0)
        resolver = Resolver(root, FakeClock())
        for _ in range(3):
            with self.assertRaises(LookupError):
                resolver.resolve("typo.shop.com")
        self.assertEqual(shop.queries, 3)


class Challenge2ServeStale(unittest.TestCase):
    def test_an_expired_answer_beats_no_answer(self) -> None:
        clock = FakeClock()
        root, shop = tree()
        resolver = Resolver(root, clock, serve_stale=True)
        resolver.resolve("api.shop.com")
        shop.ask = down  # type: ignore[method-assign]
        clock.now = 100
        self.assertEqual(resolver.resolve("api.shop.com"), ("10.0.0.1",))

    def test_with_nothing_cached_the_error_goes_up(self) -> None:
        root, shop = tree()
        shop.ask = down  # type: ignore[method-assign]
        with self.assertRaises(ConnectionError):
            Resolver(root, FakeClock(), serve_stale=True).resolve("api.shop.com")

    def test_without_the_option_the_error_goes_up(self) -> None:
        clock = FakeClock()
        root, shop = tree()
        resolver = Resolver(root, clock)
        resolver.resolve("api.shop.com")
        shop.ask = down  # type: ignore[method-assign]
        clock.now = 100
        with self.assertRaises(ConnectionError):
            resolver.resolve("api.shop.com")


if __name__ == "__main__":
    unittest.main()
