"""Demo: message sizes, schema changes, and calls over connections, the REST and gRPC way.

SIMULATION: records, schemas and network timings are generated from a seeded random
generator, so every run prints the same numbers. Sizes are real byte counts from encoding;
times come from page_load's model of connections, not from a real network. Every number is
computed by wire.py.
"""

from __future__ import annotations

import random
import statistics
import zlib

from wire import Record, Schema, decode, encode, from_json, page_load, to_json

RECORDS = 1_000
PRODUCTS = ("desk lamp", "oak desk", "office chair", "coffee mug", "wool rug", "bookshelf")
CALLS = 100  # API calls one page needs
RTT = 0.050  # seconds for a request to reach the server and its reply to come back
CONNECTIONS = 6  # connections in an HTTP/1.1 client's pool
SLOW = 1.0  # seconds of work for the one slow call in part 3
SEED = 35

V1: Schema = {"id": (1, "int"), "customer": (2, "str"), "total_cents": (3, "int"),
              "items": (4, "strs"), "status": (5, "str")}
CHANGES: dict[str, Schema] = {  # what a newer writer sends; the reader still uses V1
    "add a field": {**V1, "coupon": (6, "str")},
    "rename a field": {k: v for k, v in V1.items() if k != "total_cents"}
    | {"amount_cents": (3, "int")},
    "delete one, reuse its number": {k: v for k, v in V1.items() if k != "total_cents"}
    | {"discount_cents": (3, "int")},
    "change a field's type": {**V1, "total_cents": (3, "str")},
}


def orders(rng: random.Random) -> list[Record]:
    return [{"id": 100_000 + n, "customer": f"customer-{rng.randrange(50_000)}",
             "total_cents": rng.randrange(500, 50_000),
             "items": rng.sample(PRODUCTS, rng.randint(1, 4)),
             "status": rng.choice(("paid", "shipped", "delivered"))} for n in range(RECORDS)]


def sizes(records: list[Record]) -> None:
    for label, blobs in (("JSON", [to_json(r) for r in records]),
                         ("binary", [encode(r, V1) for r in records])):
        each = sum(map(len, blobs)) / len(blobs)
        squeezed = sum(len(zlib.compress(blob)) for blob in blobs) / len(blobs)
        batch = len(zlib.compress(b"".join(blobs)))
        print(f"      {label:<8}{each:>11.1f}{squeezed:>14.1f}{sum(map(len, blobs)):>14,}"
              f"{batch:>14,}")


def outcome(seen: object, meant: object) -> str:
    """How an old reader fares: `meant` is the writer's total, or None if it no longer sends one."""
    if seen is None:
        return "missing: reader can tell"
    if seen == meant:
        return "right value"
    if type(seen) is not type(meant) and meant is not None:
        return "wrong type: reader can tell"
    return "WRONG VALUE, no error"


def evolve(record: Record) -> list[tuple[str, str, str]]:
    rows = []
    for change, writer in CHANGES.items():
        sent = {name: record.get(name, "SAVE10") for name in writer}  # coupon is new
        if "total_cents" in writer and writer["total_cents"][1] == "str":
            sent["total_cents"] = f"{record['total_cents'] / 100:.2f}"  # "123.45"
        if "amount_cents" in writer:
            sent["amount_cents"] = record["total_cents"]  # same meaning, new name
        if "discount_cents" in writer:
            sent["discount_cents"] = 250  # a new meaning on the old number
        meant = record["total_cents"] if "discount_cents" not in writer else None
        results = []
        for read in (lambda: from_json(to_json(sent), V1).get("total_cents"),
                     lambda: decode(encode(sent, writer), V1)[0].get("total_cents")):
            try:
                results.append(outcome(read(), meant))
            except ValueError:
                results.append("error: reader refuses")
        rows.append((change, results[0], results[1]))
    return rows


def main() -> None:
    rng = random.Random(SEED)
    records = orders(rng)
    print("SIMULATION: generated orders and a model of connections; sizes are real byte"
          " counts\n")
    print(f"[1/3] {RECORDS:,} orders, the same data encoded two ways")
    print("               bytes each    zlib, each    all, bytes     all, zlib")
    sizes(records)

    print("\n[2/3] A newer writer changes the schema. What does an old reader get for"
          " total_cents?")
    print("      change                          JSON (by name)                "
          "binary (by number)")
    for change, by_name, by_number in evolve(records[0]):
        print(f"      {change:<32}{by_name:<30}{by_number}")

    work = [rng.uniform(0.010, 0.030) for _ in range(CALLS)]
    print(f"\n[3/3] A page makes {CALLS} calls; round trip {RTT * 1000:.0f} ms, 10 to 30 ms"
          f" of work each")
    print("                                       page done   median call")
    for label, slow in (("all calls fast", work), (f"first call takes {SLOW:.0f} s",
                                                    [SLOW] + work[1:])):
        print(f"      {label}")
        for name, connections, multiplexed in ((f"HTTP/1.1, {CONNECTIONS} connections",
                                                CONNECTIONS, False),
                                               ("HTTP/2, 1 connection", 1, True)):
            done = page_load(slow, RTT, connections, multiplexed)
            print(f"        {name:<28}{max(done):>9.2f} s{statistics.median(done):>12.2f} s")

    json_each = sum(len(to_json(r)) for r in records) / RECORDS
    binary_each = sum(len(encode(r, V1)) for r in records) / RECORDS
    plain = page_load(work, RTT, CONNECTIONS, False)
    streams = page_load(work, RTT, 1, True)
    print(f"\nRESULT: binary orders were {binary_each / json_each:.0%} the size of JSON. Reusing"
          " a field number gave the")
    print(f"        binary reader a wrong value with no error. {CALLS} calls took"
          f" {max(plain):.2f} s over {CONNECTIONS} connections")
    print(f"        and {max(streams):.2f} s multiplexed.")


if __name__ == "__main__":
    main()
