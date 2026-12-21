"""Challenges for chapter 31. Run with:  python challenges.py

These tests fail until you build the features they describe. Edit modelling.py.
Hints are in the README's "Challenges" section.

Challenge 1 - Index a list.
    Let Table index a column whose value is a list, with one index entry per element (MongoDB
    calls this a multikey index). Each entry costs a write. Then give DocumentShop an
    `index_products` argument, False by default. When it's True, index "product_ids" and answer
    buyers_of through that index instead of a scan.

Challenge 2 - Prices change.
    Add change_product(product_id, name, price) to both shops: one write each. DocumentShop
    already copied the name and price into each order, so its old orders keep showing what was
    bought. Give RelationalShop a `copy_lines` argument, False by default. When it's True, store
    the name and price on each order line when the order is placed, so old orders keep them
    too, and order_page no longer reads the products table at all.
"""

from __future__ import annotations

import unittest

from modelling import DocumentShop, Meter, RelationalShop, Table


def shop_with_orders(kind: type, **options: bool):
    shop = kind(**options)
    for customer in range(3):
        shop.add_customer(customer, f"c{customer}")
    for product in range(5):
        shop.add_product(product, f"p{product}", 10 + product)
    shop.place_order(0, 0, [(1, 2), (3, 1)])
    shop.place_order(1, 1, [(1, 1)])
    shop.place_order(2, 2, [(2, 1), (4, 1)])
    return shop


def cost(shop, work) -> tuple[int, int]:
    reads, writes = shop.meter.reads, shop.meter.writes
    work()
    return shop.meter.reads - reads, shop.meter.writes - writes


class Challenge1IndexAList(unittest.TestCase):
    def test_a_table_indexes_every_element_of_a_list(self) -> None:
        meter = Meter()
        table = Table(meter, indexed=["tags"])
        table.insert(1, {"tags": ["red", "big"]})
        table.insert(2, {"tags": ["red"]})
        self.assertEqual(meter.writes, 2 + 3)  # 2 rows, 3 index entries
        self.assertEqual(len(table.find("tags", "red")), 2)
        self.assertEqual(len(table.find("tags", "big")), 1)

    def test_buyers_of_reads_only_orders_with_the_product(self) -> None:
        shop = shop_with_orders(DocumentShop, index_products=True)
        self.assertEqual(cost(shop, lambda: shop.buyers_of(1)), (2, 0))
        self.assertEqual(shop.buyers_of(1), {0, 1})
        self.assertEqual(shop.buyers_of(0), set())

    def test_each_order_now_writes_one_index_entry_per_product(self) -> None:
        shop = shop_with_orders(DocumentShop, index_products=True)
        # the document, its customer index entry, and 3 product index entries
        self.assertEqual(cost(shop, lambda: shop.place_order(3, 0, [(0, 1), (1, 1), (2, 1)]))[1],
                         5)


class Challenge2PricesChange(unittest.TestCase):
    def test_old_orders_keep_what_was_bought(self) -> None:
        for kind, options in ((RelationalShop, {"copy_lines": True}), (DocumentShop, {})):
            with self.subTest(kind=kind.__name__):
                shop = shop_with_orders(kind, **options)
                self.assertEqual(cost(shop, lambda: shop.change_product(1, "p1-new", 99))[1], 1)
                self.assertEqual(shop.order_page(0)["items"], [("p1", 2, 11), ("p3", 1, 13)])
                shop.place_order(3, 0, [(1, 1)])
                self.assertEqual(shop.order_page(3), {"customer": "c0",
                                                      "items": [("p1-new", 1, 99)], "total": 99})

    def test_the_relational_order_page_no_longer_reads_products(self) -> None:
        shop = shop_with_orders(RelationalShop, copy_lines=True)
        # the order, its customer and its 2 lines
        self.assertEqual(cost(shop, lambda: shop.order_page(0)), (2 + 2, 0))

    def test_without_the_option_nothing_changes(self) -> None:
        shop = shop_with_orders(RelationalShop)
        self.assertEqual(cost(shop, lambda: shop.order_page(0)), (2 + 2 * 2, 0))


if __name__ == "__main__":
    unittest.main()
