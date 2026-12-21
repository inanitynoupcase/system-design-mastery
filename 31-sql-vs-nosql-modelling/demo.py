"""Demo: the same shop stored as tables and as documents, with every read and write counted.

SIMULATION: both "databases" are dictionaries in one process, filled from a seeded random
generator. They count rows read and written instead of timing anything, so every run prints
the same numbers. Every number is computed by modelling.py.
"""

from __future__ import annotations

import random
from collections.abc import Callable

from modelling import DocumentShop, Lines, Meter, RelationalShop

CUSTOMERS = 1_000
PRODUCTS = 200
ORDERS = 20_000
MOST_LINES = 5  # an order has 1 to 5 different products
SAMPLES = 1_000  # calls of each operation to average over


def cost(meter: Meter, work: Callable[[], object], calls: int = 1) -> tuple[float, float]:
    """Average (reads, writes) per call of work."""
    reads, writes = meter.reads, meter.writes
    for _ in range(calls):
        work()
    return (meter.reads - reads) / calls, (meter.writes - writes) / calls


def fill(shop: RelationalShop | DocumentShop, orders: list[tuple[int, Lines]]) -> None:
    for customer in range(CUSTOMERS):
        shop.add_customer(customer, f"customer-{customer}")
    for product in range(PRODUCTS):
        shop.add_product(product, f"product-{product}", 100 + product)
    for order_id, (customer, lines) in enumerate(orders):
        shop.place_order(order_id, customer, lines)


def main() -> None:
    print("SIMULATION: one shop stored two ways in memory; rows read and written are counted\n")
    rng = random.Random(31)
    orders = [(rng.randrange(CUSTOMERS),
               [(product, rng.randint(1, 3)) for product
                in rng.sample(range(PRODUCTS), rng.randint(1, MOST_LINES))])
              for _ in range(ORDERS)]
    shops = {"relational": RelationalShop(), "document": DocumentShop()}
    for shop in shops.values():
        fill(shop, orders)
    tables, documents = shops["relational"], shops["document"]

    print(f"[1/3] The same data: {CUSTOMERS:,} customers, {PRODUCTS} products, "
          f"{ORDERS:,} orders")
    print(f"      relational: {len(tables.orders.rows):,} orders and "
          f"{len(tables.lines.rows):,} order lines, each product name stored once")
    copies = sum(len(order["items"]) for order in documents.orders.rows.values())
    print(f"      document:   {len(documents.orders.rows):,} order documents, with "
          f"{copies:,} copies of product names")
    print()

    picks = random.Random(7)
    order_ids = [picks.randrange(ORDERS) for _ in range(SAMPLES)]
    customer_ids = [picks.randrange(CUSTOMERS) for _ in range(SAMPLES)]
    new_lines = [orders[picks.randrange(ORDERS)][1] for _ in range(SAMPLES)]
    work = {
        "place an order": lambda shop, i: shop.place_order(ORDERS + i, customer_ids[i],
                                                           new_lines[i]),
        "show one order": lambda shop, i: shop.order_page(order_ids[i]),
        "list a customer's orders": lambda shop, i: shop.customer_orders(customer_ids[i]),
        "rename a customer": lambda shop, i: shop.rename_customer(customer_ids[i], f"new-{i}"),
    }
    print(f"[2/3] The questions the app was designed for, averaged over {SAMPLES:,} calls")
    print(f"      {'':<26}{'relational':>18}{'document':>18}")
    print(f"      {'':<26}{'reads':>9}{'writes':>9}{'reads':>9}{'writes':>9}")
    measured = {}
    for label, operation in work.items():
        row = []
        for shop in shops.values():
            calls = iter(range(SAMPLES))
            row += cost(shop.meter, lambda: operation(shop, next(calls)), SAMPLES)
        measured[label] = row
        print(f"      {label:<26}" + "".join(f"{value:>9.1f}" for value in row))
    print()

    print("[3/3] A question nobody planned for: which customers bought product 7?")
    answers, scanned = {}, {}
    for name, shop in shops.items():
        scanned[name], _ = cost(shop.meter, lambda: answers.setdefault(name, shop.buyers_of(7)))
        how = "through an index on order lines" if name == "relational" else "no index: a scan"
        print(f"      {name:<12}{scanned[name]:>8,.0f} reads, {how}")
    print(f"      both found the same {len(answers['relational'])} customers: "
          f"{answers['relational'] == answers['document']}")
    print()

    show, rename = measured["show one order"], measured["rename a customer"]
    print(f"RESULT: showing an order took {show[0]:.1f} reads as tables and {show[2]:.1f} as a "
          "document. Renaming")
    print(f"        a customer took {rename[1]:.1f} writes as tables and {rename[3]:.1f} as "
          "documents. The unplanned")
    print(f"        question read {scanned['relational']:,.0f} rows as tables and "
          f"{scanned['document']:,.0f} documents.")


if __name__ == "__main__":
    main()
