"""Tests for modelling.py. Run with:  python -m unittest"""

from __future__ import annotations

import random
import unittest

from modelling import DocumentShop, Meter, RelationalShop, Table

SHOPS = (RelationalShop, DocumentShop)


def small_shop(kind: type, orders: int = 60, seed: int = 1):
    """A shop with 5 customers, 8 products and random orders, plus the orders it was given."""
    rng = random.Random(seed)
    shop = kind()
    for customer in range(5):
        shop.add_customer(customer, f"c{customer}")
    for product in range(8):
        shop.add_product(product, f"p{product}", 10 + product)
    placed = []
    for order_id in range(orders):
        products = rng.sample(range(8), rng.randint(1, 4))
        lines = [(product, rng.randint(1, 3)) for product in products]
        customer = rng.randrange(5)
        shop.place_order(order_id, customer, lines)
        placed.append((customer, lines))
    return shop, placed


def cost(shop, work) -> tuple[int, int]:
    reads, writes = shop.meter.reads, shop.meter.writes
    work()
    return shop.meter.reads - reads, shop.meter.writes - writes


class TableTest(unittest.TestCase):
    def test_every_read_and_write_is_counted_including_index_entries(self) -> None:
        meter = Meter()
        table = Table(meter, indexed=["colour", "size"])
        table.insert(1, {"colour": "red", "size": 3})
        table.insert(2, {"colour": "red", "size": 4})
        self.assertEqual(meter.writes, 6)  # 2 rows, each with 2 index entries
        self.assertEqual(len(table.find("colour", "red")), 2)
        table.get(1)
        self.assertEqual(meter.reads, 3)
        table.update(1, note="x")
        self.assertEqual((meter.writes, table.rows[1]["note"]), (7, "x"))

    def test_find_reads_only_matching_rows_and_scan_reads_all(self) -> None:
        meter = Meter()
        table = Table(meter, indexed=["colour"])
        for key in range(10):
            table.insert(key, {"colour": "red" if key < 3 else "blue"})
        self.assertEqual(len(table.find("colour", "red")), 3)
        self.assertEqual(table.find("colour", "green"), [])
        self.assertEqual(meter.reads, 3)
        self.assertEqual(len(table.scan()), 10)
        self.assertEqual(meter.reads, 13)

    def test_mistakes_are_refused(self) -> None:
        table = Table(Meter(), indexed=["colour"])
        table.insert(1, {"colour": "red"})
        self.assertRaises(KeyError, table.insert, 1, {"colour": "blue"})
        self.assertRaises(KeyError, table.find, "size", 3)  # no index on size
        self.assertRaises(KeyError, table.get, 99)
        self.assertRaises(ValueError, table.update, 1, colour="blue")


class SameAnswersTest(unittest.TestCase):
    def test_both_shops_answer_every_question_the_same(self) -> None:
        tables, _ = small_shop(RelationalShop)
        documents, _ = small_shop(DocumentShop)
        for order_id in range(60):
            with self.subTest(order=order_id):
                self.assertEqual(tables.order_page(order_id), documents.order_page(order_id))
        for customer in range(5):
            self.assertEqual(tables.customer_orders(customer), documents.customer_orders(customer))
        for product in range(8):
            self.assertEqual(tables.buyers_of(product), documents.buyers_of(product))

    def test_a_rename_shows_on_every_order_in_both(self) -> None:
        for kind in SHOPS:
            with self.subTest(kind=kind.__name__):
                shop, placed = small_shop(kind)
                shop.rename_customer(2, "renamed")
                for order_id, (customer, _) in enumerate(placed):
                    if customer == 2:
                        self.assertEqual(shop.order_page(order_id)["customer"], "renamed")

    def test_unknown_customers_products_and_orders_raise_key_error(self) -> None:
        for kind in SHOPS:
            with self.subTest(kind=kind.__name__):
                shop, placed = small_shop(kind, orders=1)
                self.assertRaises(KeyError, shop.place_order, 100, 99, [(0, 1)])
                self.assertRaises(KeyError, shop.place_order, 101, 0, [(99, 1)])
                self.assertRaises(KeyError, shop.order_page, 99)
                self.assertRaises(KeyError, shop.place_order, 0, 1, [(2, 1)])  # order 0 exists
                self.assertEqual(shop.order_page(0)["customer"], f"c{placed[0][0]}")


class CostTest(unittest.TestCase):
    def test_showing_an_order_joins_as_tables_and_is_one_read_as_a_document(self) -> None:
        tables, placed = small_shop(RelationalShop)
        documents, _ = small_shop(DocumentShop)
        for order_id, (_, lines) in enumerate(placed):
            # The order, its customer, and each line plus its product.
            self.assertEqual(cost(tables, lambda: tables.order_page(order_id)),
                             (2 + 2 * len(lines), 0))
            self.assertEqual(cost(documents, lambda: documents.order_page(order_id)), (1, 0))

    def test_placing_an_order_writes_each_line_and_index_as_tables(self) -> None:
        lines = [(0, 1), (3, 2), (5, 1)]
        tables, _ = small_shop(RelationalShop, orders=0)
        documents, _ = small_shop(DocumentShop, orders=0)
        # Order row + its index, then each line + its two indexes; the document is 1 + 1.
        self.assertEqual(cost(tables, lambda: tables.place_order(0, 1, lines)), (4, 2 + 3 * 3))
        self.assertEqual(cost(documents, lambda: documents.place_order(0, 1, lines)), (4, 2))

    def test_a_rename_is_one_write_as_tables_and_one_per_order_as_documents(self) -> None:
        tables, placed = small_shop(RelationalShop)
        documents, _ = small_shop(DocumentShop)
        orders = sum(customer == 3 for customer, _ in placed)
        self.assertGreater(orders, 5)
        self.assertEqual(cost(tables, lambda: tables.rename_customer(3, "x")), (0, 1))
        self.assertEqual(cost(documents, lambda: documents.rename_customer(3, "x")),
                         (orders, orders + 1))

    def test_an_unplanned_question_uses_an_index_as_tables_and_scans_documents(self) -> None:
        tables, placed = small_shop(RelationalShop)
        documents, _ = small_shop(DocumentShop)
        lines = sum(product == 4 for _, order in placed for product, _ in order)
        self.assertEqual(cost(tables, lambda: tables.buyers_of(4)), (2 * lines, 0))
        self.assertEqual(cost(documents, lambda: documents.buyers_of(4)), (60, 0))

    def test_listing_orders_costs_the_same_with_an_index_in_both(self) -> None:
        for kind in SHOPS:
            with self.subTest(kind=kind.__name__):
                shop, placed = small_shop(kind)
                orders = sum(customer == 0 for customer, _ in placed)
                self.assertEqual(cost(shop, lambda: shop.customer_orders(0)), (orders, 0))


if __name__ == "__main__":
    unittest.main()
