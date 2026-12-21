"""SQL against NoSQL data modelling: one shop stored two ways, every read and write counted.

A relational model stores each fact once, in its own table, and joins tables when you ask a
question. A document model stores what one screen needs together, copying facts into every
document that shows them. Neither is faster in general: each makes some operations cheap and
others expensive, and this file counts exactly which.

Reading order:
    1. Meter, Table      - rows by key, optional indexes, and a count of every read and write.
    2. RelationalShop    - customers, products, orders and order lines, each in its own table.
    3. DocumentShop      - one document per order, with names and prices copied in.
    Both shops have the same five methods, so the demo can run the same work on each.

Terms used below:
    normalized    - each fact stored once (a customer's name lives only in `customers`).
    join          - combining rows from several tables by matching keys, at query time.
    denormalized  - facts copied to where they're read (every order holds the customer's name).
    index         - a lookup from a column's value to the rows that have it. Each index must be
                    updated on every write, so it costs a write too.
    access pattern - a question the application asks, such as "show order 42".
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

Row = dict[str, object]
Lines = list[tuple[int, int]]  # (product id, quantity) in an order


@dataclass
class Meter:
    reads: int = 0  # rows or documents read
    writes: int = 0  # rows or documents written, plus each index entry updated


class Table:
    def __init__(self, meter: Meter, indexed: Iterable[str] = ()) -> None:
        self.meter = meter
        self.rows: dict[int, Row] = {}
        self.indexes: dict[str, defaultdict[object, list[int]]] = {
            column: defaultdict(list) for column in indexed}

    def insert(self, key: int, row: Row) -> None:
        if key in self.rows:
            raise KeyError(f"key {key} already exists")
        self.rows[key] = row
        for column, index in self.indexes.items():
            index[row[column]].append(key)
        self.meter.writes += 1 + len(self.indexes)  # the row, and one entry per index

    def get(self, key: int) -> Row:
        self.meter.reads += 1
        return self.rows[key]

    def find(self, column: str, value: object) -> list[Row]:
        """Every row whose column equals value, through the index: reads only those rows."""
        keys = self.indexes[column].get(value, [])  # KeyError if the column has no index
        self.meter.reads += len(keys)
        return [self.rows[key] for key in keys]

    def scan(self) -> list[Row]:
        """No index to help: read every row."""
        self.meter.reads += len(self.rows)
        return list(self.rows.values())

    def update(self, key: int, **changes: object) -> None:
        if any(column in self.indexes for column in changes):
            raise ValueError("updating an indexed column isn't supported here")
        self.rows[key].update(changes)
        self.meter.writes += 1


class RelationalShop:
    def __init__(self) -> None:
        self.meter = Meter()
        self.customers = Table(self.meter)
        self.products = Table(self.meter)
        self.orders = Table(self.meter, indexed=["customer_id"])
        self.lines = Table(self.meter, indexed=["order_id", "product_id"])

    def add_customer(self, customer_id: int, name: str) -> None:
        self.customers.insert(customer_id, {"name": name})

    def add_product(self, product_id: int, name: str, price: int) -> None:
        self.products.insert(product_id, {"name": name, "price": price})

    def place_order(self, order_id: int, customer_id: int, lines: Lines) -> None:
        self.customers.get(customer_id)  # a foreign key check: the customer must exist
        prices = {product: self.products.get(product)["price"] for product, _ in lines}
        total = sum(prices[product] * quantity for product, quantity in lines)
        self.orders.insert(order_id, {"customer_id": customer_id, "total": total})
        for product, quantity in lines:
            self.lines.insert(len(self.lines.rows), {"order_id": order_id, "product_id": product,
                                                     "quantity": quantity})

    def order_page(self, order_id: int) -> Row:
        """Join four tables: the order, its customer, its lines, and each line's product."""
        order = self.orders.get(order_id)
        items = []
        for line in self.lines.find("order_id", order_id):
            product = self.products.get(line["product_id"])
            items.append((product["name"], line["quantity"], product["price"]))
        return {"customer": self.customers.get(order["customer_id"])["name"], "items": items,
                "total": order["total"]}

    def customer_orders(self, customer_id: int) -> list[int]:
        return [order["total"] for order in self.orders.find("customer_id", customer_id)]

    def rename_customer(self, customer_id: int, name: str) -> None:
        self.customers.update(customer_id, name=name)  # one row: every page reads it from here

    def buyers_of(self, product_id: int) -> set[int]:
        return {self.orders.get(line["order_id"])["customer_id"]
                for line in self.lines.find("product_id", product_id)}


class DocumentShop:
    def __init__(self) -> None:
        self.meter = Meter()
        self.customers = Table(self.meter)
        self.products = Table(self.meter)
        self.orders = Table(self.meter, indexed=["customer_id"])  # e.g. a partition key

    def add_customer(self, customer_id: int, name: str) -> None:
        self.customers.insert(customer_id, {"name": name})

    def add_product(self, product_id: int, name: str, price: int) -> None:
        self.products.insert(product_id, {"name": name, "price": price})

    def place_order(self, order_id: int, customer_id: int, lines: Lines) -> None:
        name = self.customers.get(customer_id)["name"]
        items = [(product["name"], quantity, product["price"]) for product, quantity
                 in ((self.products.get(product_id), quantity) for product_id, quantity in lines)]
        # Copy everything the order page shows into the one document, so showing it is one read.
        self.orders.insert(order_id, {
            "customer_id": customer_id, "customer": name, "items": items,
            "product_ids": [product_id for product_id, _ in lines],
            "total": sum(quantity * price for _, quantity, price in items)})

    def order_page(self, order_id: int) -> Row:
        order = self.orders.get(order_id)
        return {"customer": order["customer"], "items": order["items"], "total": order["total"]}

    def customer_orders(self, customer_id: int) -> list[int]:
        return [order["total"] for order in self.orders.find("customer_id", customer_id)]

    def rename_customer(self, customer_id: int, name: str) -> None:
        self.customers.update(customer_id, name=name)
        # The name was copied into every order, so every copy must change too.
        for order_id in self.orders.indexes["customer_id"][customer_id]:
            self.orders.get(order_id)
            self.orders.update(order_id, customer=name)

    def buyers_of(self, product_id: int) -> set[int]:
        # Nobody planned this question, so no index answers it: read every order.
        return {order["customer_id"] for order in self.orders.scan()
                if product_id in order["product_ids"]}
