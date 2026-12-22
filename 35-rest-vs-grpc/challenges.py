"""Challenges for chapter 35. Run with:  python challenges.py

These tests fail until you build the features they describe. Edit wire.py.
Hints are in the README's "Challenges" section.

Challenge 1 - Small negative numbers.
    A plain varint writes -1 as 10 bytes, because it's 64-bit two's complement. Add a field
    type "sint" that uses ZigZag encoding first: 0, -1, 1, -2, 2 ... become 0, 1, 2, 3, 4 ...
    so numbers near zero, negative or not, stay small. It uses the varint wire type.

Challenge 2 - A limit on streams.
    An HTTP/2 server tells clients how many streams one connection may have open at once.
    Give page_load a `max_streams` argument, None by default (no limit). When multiplexed
    with a limit, at most that many calls are in flight; the rest wait for one to finish.
"""

from __future__ import annotations

import unittest

from wire import decode, encode, page_load

SCHEMA = {"change": (1, "sint")}


class Challenge1ZigZag(unittest.TestCase):
    def test_small_negatives_take_one_byte(self) -> None:
        self.assertEqual(encode({"change": -1}, SCHEMA), b"\x08\x01")
        self.assertEqual(encode({"change": 1}, SCHEMA), b"\x08\x02")
        self.assertEqual(encode({"change": -64}, SCHEMA), b"\x08\x7f")

    def test_round_trip(self) -> None:
        for value in (0, -1, 1, -2, 2, 12_345, -12_345, 2**62, -(2**62)):
            record = {"change": value}
            self.assertEqual(decode(encode(record, SCHEMA), SCHEMA), (record, 0))


class Challenge2MaxStreams(unittest.TestCase):
    def test_one_stream_is_like_one_plain_connection(self) -> None:
        work = [0.1, 0.3, 0.2]
        self.assertEqual(page_load(work, 0.05, 1, True, max_streams=1),
                         page_load(work, 0.05, 1, False))

    def test_a_limit_queues_the_extra_calls(self) -> None:
        self.assertEqual(page_load([1.0, 1.0, 1.0], 0.0, 1, True, max_streams=2),
                         [1.0, 1.0, 2.0])

    def test_a_high_limit_changes_nothing(self) -> None:
        work = [0.01 * n for n in range(20)]
        self.assertEqual(page_load(work, 0.05, 1, True, max_streams=100),
                         page_load(work, 0.05, 1, True))


if __name__ == "__main__":
    unittest.main()
