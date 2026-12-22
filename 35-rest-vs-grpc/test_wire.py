from __future__ import annotations

import random
import unittest
from itertools import accumulate
from pathlib import Path

from wire import (decode, decode_varint, encode, encode_varint, from_json, page_load,
                  to_json)

SCHEMA = {"id": (1, "int"), "name": (2, "str"), "tags": (3, "strs")}


class VarintTest(unittest.TestCase):
    def test_small_numbers_take_one_byte_and_bigger_ones_more(self) -> None:
        self.assertEqual(encode_varint(0), b"\x00")
        self.assertEqual(encode_varint(127), b"\x7f")
        self.assertEqual(encode_varint(128), b"\x80\x01")
        self.assertEqual(encode_varint(150), b"\x96\x01")  # protobuf's encoding guide example
        self.assertEqual(encode_varint(300), b"\xac\x02")

    def test_negative_numbers_take_ten_bytes(self) -> None:
        self.assertEqual(len(encode_varint(-1)), 10)

    def test_round_trip(self) -> None:
        rng = random.Random(1)
        for value in [0, 1, -1, 2**63 - 1, -(2**63)] + [rng.randrange(-2**40, 2**40)
                                                       for _ in range(200)]:
            data = encode_varint(value)
            raw, end = decode_varint(data, 0)
            self.assertEqual(raw - (1 << 64) if raw >= 1 << 63 else raw, value)
            self.assertEqual(end, len(data))

    def test_truncated_or_overlong_input_is_refused(self) -> None:
        for data in (b"\x80", b"", b"\xff" * 11):
            with self.assertRaises(ValueError):
                decode_varint(data, 0)


class MessageTest(unittest.TestCase):
    def test_field_one_holding_150_is_three_bytes(self) -> None:
        self.assertEqual(encode({"id": 150}, SCHEMA), b"\x08\x96\x01")  # the guide's example

    def test_round_trip_with_a_repeated_field(self) -> None:
        record = {"id": -5, "name": "Ada", "tags": ["a", "bb", ""]}
        self.assertEqual(decode(encode(record, SCHEMA), SCHEMA), (record, 0))
        self.assertEqual(encode({"tags": []}, SCHEMA), b"")

    def test_an_old_reader_skips_fields_it_does_not_know(self) -> None:
        newer = {**SCHEMA, "coupon": (9, "str"), "points": (10, "int")}
        data = encode({"id": 1, "coupon": "SAVE10", "points": 7, "name": "x"}, newer)
        self.assertEqual(decode(data, SCHEMA), ({"id": 1, "name": "x"}, 2))

    def test_a_reused_number_is_read_with_the_old_meaning(self) -> None:
        reused = {"discount": (1, "int")}
        self.assertEqual(decode(encode({"discount": 250}, reused), SCHEMA)[0], {"id": 250})

    def test_mismatched_or_broken_data_is_refused(self) -> None:
        with self.assertRaises(ValueError):  # a string where an int is expected
            decode(encode({"id": "7"}, {"id": (1, "str")}), SCHEMA)
        with self.assertRaises(ValueError):  # the length says more bytes than there are
            decode(b"\x12\x05ab", SCHEMA)
        with self.assertRaises(ValueError):  # wire type 5 (fixed 32-bit) isn't supported
            decode(b"\x0d\x00\x00\x00\x00", SCHEMA)
        with self.assertRaises(KeyError):
            encode({"unknown": 1}, SCHEMA)


class JsonTest(unittest.TestCase):
    def test_json_matches_by_name_and_keeps_only_known_fields(self) -> None:
        data = to_json({"id": 1, "extra": True, "tags": ["a"]})
        self.assertEqual(data, b'{"id":1,"extra":true,"tags":["a"]}')
        self.assertEqual(from_json(data, SCHEMA), {"id": 1, "tags": ["a"]})

    def test_the_binary_form_is_smaller_for_a_typical_record(self) -> None:
        record = {"id": 123_456, "name": "customer-42", "tags": ["desk lamp", "oak desk"]}
        self.assertLess(len(encode(record, SCHEMA)), len(to_json(record)))


class PageLoadTest(unittest.TestCase):
    def test_multiplexed_calls_all_take_one_round_trip(self) -> None:
        self.assertEqual(page_load([0.1, 0.2], 0.05, 1, True), [0.1 + 0.05, 0.2 + 0.05])

    def test_one_connection_runs_calls_one_after_another(self) -> None:
        work = [0.1, 0.2, 0.3]
        self.assertEqual(page_load(work, 0.05, 1, False), list(accumulate(w + 0.05
                                                                         for w in work)))

    def test_enough_connections_match_multiplexing(self) -> None:
        work = [0.01 * n for n in range(10)]
        self.assertEqual(page_load(work, 0.05, 10, False), page_load(work, 0.05, 1, True))

    def test_a_slow_call_holds_up_the_calls_behind_it_on_its_connection(self) -> None:
        done = page_load([1.0, 0.1, 0.1], 0.0, 2, False)
        self.assertEqual(done, [1.0, 0.1, 0.2])  # the third waits for the second, not the first
        self.assertEqual(page_load([1.0, 0.1], 0.0, 1, False), [1.0, 1.1])

    def test_bad_inputs_are_refused(self) -> None:
        for args in (([0.1], 0.05, 0, False), ([0.1], -1, 1, False), ([-0.1], 0.05, 1, True)):
            with self.assertRaises(ValueError):
                page_load(*args)


class StyleTest(unittest.TestCase):
    def test_lines_are_100_characters_or_less(self) -> None:
        for path in Path(__file__).parent.glob("*.py"):
            for number, line in enumerate(path.read_text().splitlines(), 1):
                self.assertLessEqual(len(line), 100, f"{path.name}:{number}")


if __name__ == "__main__":
    unittest.main()
