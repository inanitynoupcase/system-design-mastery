"""REST against gRPC: what actually differs on the wire.

REST APIs usually send JSON over HTTP/1.1: every message carries its field names as text, and
each connection carries one call at a time. gRPC sends Protocol Buffers over HTTP/2: fields
are identified by numbers in a compact binary encoding, and one connection carries many calls
at once. This file builds a small version of each half, so the differences can be measured.

Reading order:
    1. encode_varint, decode_varint - whole numbers in as few bytes as they need.
    2. encode, decode                - a protobuf-style message: field numbers, not names.
                                       decode skips fields it doesn't know.
    3. to_json, from_json            - the same record as compact JSON.
    4. page_load                     - many calls over a pool of connections that carry one
                                       call at a time (HTTP/1.1), or over streams (HTTP/2).

Terms used below:
    schema        - the agreed list of fields: here name, field number and type.
    varint        - a whole number written 7 bits per byte; the top bit says "more follows".
    tag           - field number and wire type packed into one varint before each value.
    wire type     - how to read what follows the tag: a varint, or a length then bytes.
    multiplexing  - many requests in flight on one connection at once, each on its own stream.
    round trip    - the time for a message to reach the server and a reply to come back (RTT).
"""

from __future__ import annotations

import heapq
import json

Record = dict[str, object]
Schema = dict[str, tuple[int, str]]  # field name: (field number, "int", "str" or "strs")
VARINT, LEN = 0, 2  # wire types: a varint follows, or a length and then that many bytes
TYPES = {"int": VARINT, "str": LEN, "strs": LEN}


def encode_varint(value: int) -> bytes:
    if value < 0:
        value += 1 << 64  # negative numbers as 64-bit two's complement, as protobuf does
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)  # low 7 bits, and the "more follows" bit
        value >>= 7
    out.append(value)
    return bytes(out)


def decode_varint(data: bytes, pos: int) -> tuple[int, int]:
    """The number starting at pos, and the position just after it."""
    value = shift = 0
    while True:
        if pos >= len(data) or shift >= 70:  # 10 bytes hold any 64-bit number
            raise ValueError("truncated or overlong varint")
        byte = data[pos]
        value |= (byte & 0x7F) << shift
        pos, shift = pos + 1, shift + 7
        if not byte & 0x80:
            return value, pos


def encode(record: Record, schema: Schema) -> bytes:
    out = bytearray()
    for name, value in record.items():
        number, kind = schema[name]  # a KeyError: the field isn't in this schema
        for item in value if kind == "strs" else [value]:  # a list repeats the same tag
            out += encode_varint(number << 3 | TYPES[kind])  # no field name is ever sent
            if kind == "int":
                out += encode_varint(item)
            else:
                raw = str(item).encode()
                out += encode_varint(len(raw)) + raw
    return bytes(out)


def decode(data: bytes, schema: Schema) -> tuple[Record, int]:
    """The record, and how many fields were skipped because this schema doesn't know them."""
    by_number = {number: (name, kind) for name, (number, kind) in schema.items()}
    record: Record = {}
    skipped, pos = 0, 0
    while pos < len(data):
        tag, pos = decode_varint(data, pos)
        number, wire = tag >> 3, tag & 7
        if wire == VARINT:
            value, pos = decode_varint(data, pos)
        elif wire == LEN:
            size, pos = decode_varint(data, pos)
            if pos + size > len(data):
                raise ValueError("truncated field")
            value, pos = data[pos:pos + size], pos + size
        else:
            raise ValueError(f"unsupported wire type {wire}")
        if number not in by_number:
            skipped += 1  # a newer writer's field: the length or varint tells us how to skip it
            continue
        name, kind = by_number[number]
        if wire != TYPES[kind]:
            raise ValueError(f"field {number} ({name}) has wire type {wire}, expected a {kind}")
        if kind == "int":
            record[name] = value - (1 << 64) if value >= 1 << 63 else value
        elif kind == "str":
            record[name] = value.decode()
        else:
            record.setdefault(name, []).append(value.decode())
    return record, skipped


def to_json(record: Record) -> bytes:
    return json.dumps(record, separators=(",", ":")).encode()  # no spaces: the smallest JSON


def from_json(data: bytes, schema: Schema) -> Record:
    parsed = json.loads(data)
    return {name: parsed[name] for name in schema if name in parsed}  # match by name


def page_load(work: list[float], rtt: float, connections: int,
              multiplexed: bool) -> list[float]:
    """When each call finishes, if all start at time 0.

    Without multiplexing, each connection carries one call at a time (HTTP/1.1 without
    pipelining), so calls queue for a free connection. With it, one connection carries every
    call at once, each on its own stream (HTTP/2).
    """
    if connections < 1 or rtt < 0 or any(seconds < 0 for seconds in work):
        raise ValueError("need connections >= 1, rtt >= 0 and work >= 0")
    if multiplexed:
        return [rtt + seconds for seconds in work]
    free_at = [0.0] * connections  # a heap: when each connection is next free
    finished = []
    for seconds in work:  # in order, each call takes the first connection to come free
        start = heapq.heappop(free_at)
        heapq.heappush(free_at, start + rtt + seconds)
        finished.append(start + rtt + seconds)
    return finished
