"""Sagas and the outbox: keeping several services consistent without one big transaction.

Each service owns its database, so no one transaction can cover "save the order and tell
shipping" or "take the stock, charge the card, confirm". The outbox puts the event in the
same local transaction as the data, and a relay publishes it afterwards. A saga runs one
local transaction per step, and when a step fails it undoes the finished ones.

Reading order:
    1. Orders, Shipping  - the dual-write problem, and the outbox that fixes it.
    2. Step, saga        - steps with compensations, run in order and undone in reverse.
    3. Shop, checkout    - three services (orders, stock, payments) and a checkout saga.

Terms used below:
    dual write    - writing to two systems (a database and a queue) with no transaction across
                    them. A crash between the writes keeps one and loses the other.
    outbox        - a table in the service's own database holding events not yet published.
    relay         - the process that publishes outbox rows to the queue, then deletes them.
    compensation  - a step that semantically undoes an earlier one: a refund undoes a charge.
                    It is a new action, not a rollback: the charge did happen.
    idempotent    - safe to repeat: handling the same event twice has the effect of once.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Generator
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

# Reuse chapter 28's local transactions and chapter 06's at-least-once queue by importing them.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "28-transactions-and-isolation"))
sys.path.insert(0, str(ROOT / "06-message-queue"))
from message_queue import Queue  # noqa: E402
from transactions import Database, Isolation, Transaction  # noqa: E402

CrashAt = Callable[[str], bool]  # asked at each crash point; True means the process dies there
# Snapshot isolation is enough: each transaction touches one key or one order, and snapshot
# still refuses two concurrent writes to the same key (a lost update on a stock counter).
LEVEL = Isolation.SNAPSHOT


class Crash(Exception):
    """A simulated process crash. Whatever wasn't committed or sent yet is gone."""


class Write(Enum):
    COMMIT_THEN_PUBLISH = "commit, then publish"
    PUBLISH_THEN_COMMIT = "publish, then commit"
    OUTBOX = "outbox"


def write_one(db: Database, key: str, value: object) -> None:
    """A local transaction of one write: all a saga step needs here."""
    txn = db.begin(LEVEL)
    txn.put(key, value)
    txn.commit()


class Orders:
    """Saves an order and announces it with an event, one of three ways."""

    def __init__(self, queue: Queue, write: Write, crash_at: CrashAt | None = None) -> None:
        self.db, self.queue, self.write = Database({}), queue, write
        self.crash_at = crash_at or (lambda point: False)  # by default, nothing crashes

    def crash_point(self, point: str, open_txn: Transaction | None = None) -> None:
        if self.crash_at(point):
            if open_txn is not None:
                open_txn.rollback()  # the database drops a dead client's open transaction
            raise Crash(point)

    def place(self, order_id: str) -> None:
        txn = self.db.begin(LEVEL)
        txn.put(f"order/{order_id}", "placed")
        if self.write is Write.OUTBOX:
            txn.put(f"outbox/{order_id}", order_id)  # same transaction: both happen, or neither
            txn.commit()
        elif self.write is Write.PUBLISH_THEN_COMMIT:
            self.queue.send(order_id)
            self.crash_point("between the writes", txn)  # an event for an order never saved
            txn.commit()
        else:
            txn.commit()
            self.crash_point("between the writes")  # a saved order nobody hears about
            self.queue.send(order_id)

    def relay(self) -> None:
        """Publish each outbox row, then delete it. A crash in between publishes it again."""
        for key, order_id in self.outbox().items():
            self.queue.send(order_id)
            self.crash_point("after publishing")
            write_one(self.db, key, None)  # None deletes it: chapter 28's scan skips it

    def outbox(self) -> dict[str, str]:
        reader = self.db.begin(LEVEL)
        pending = reader.scan("outbox/")
        reader.rollback()  # it only read
        return pending

    def saved(self) -> set[str]:
        return {key.split("/")[1] for key in self.db.state() if key.startswith("order/")}


class Shipping:
    """Consumes order events at least once, and ignores repeats, so a duplicate ships nothing."""

    def __init__(self, queue: Queue) -> None:
        self.queue = queue
        self.shipped: set[str] = set()
        self.repeats = 0

    def drain(self) -> None:
        while (message := self.queue.receive()) is not None:
            if message.body in self.shipped:
                self.repeats += 1  # seen before: doing nothing is what makes this idempotent
            else:
                self.shipped.add(message.body)
            self.queue.delete(message.receipt)  # ack only after handling it


class StepFailed(Exception):
    """A step refused, for a business reason (no stock, card declined)."""


@dataclass(frozen=True)
class Step:
    name: str
    action: Callable[[], None]  # one local transaction; raises StepFailed to refuse
    compensate: Callable[[], None]  # undoes action; must not fail, or a human gets paged
    wait: int = 0  # turns spent waiting for a slow remote call (a bank) before it acts


def saga(steps: list[Step], compensate: bool = True) -> Generator[str, None, bool]:
    """Run steps in order, yielding after each one so other sagas can run in between.

    If a step fails, undo every finished step, newest first. Returns True if all steps ran.
    """
    done: list[Step] = []
    for step in steps:
        for _ in range(step.wait):
            yield f"waiting: {step.name}"  # other sagas run meanwhile, and see what we hold
        try:
            step.action()
        except StepFailed:
            for finished in reversed(done if compensate else []):
                finished.compensate()
                yield f"undo {finished.name}"
            return False
        done.append(step)
        yield step.name
    return True


class Shop:
    """Three services, each with its own database: orders, stock and payments."""

    def __init__(self, stock: dict[str, int], balances: dict[str, int]) -> None:
        self.orders = Database({})
        self.stock = Database({f"stock/{item}": units for item, units in stock.items()})
        self.payments = Database({f"balance/{who}": cash for who, cash in balances.items()})

    def change(self, db: Database, key: str, by: int, refuse: str = "") -> None:
        txn = db.begin(LEVEL)
        value = txn.get(key) + by
        if value < 0:
            txn.rollback()
            raise StepFailed(refuse or f"{key} would go below 0")
        txn.put(key, value)
        txn.commit()


def checkout(shop: Shop, order: str, customer: str, item: str, price: int,
             bank_wait: int = 0) -> list[Step]:
    status = f"order/{order}"
    return [
        Step("create order", lambda: write_one(shop.orders, status, "pending"),
             lambda: write_one(shop.orders, status, "cancelled")),
        Step("reserve stock", lambda: shop.change(shop.stock, f"stock/{item}", -1, "no stock"),
             lambda: shop.change(shop.stock, f"stock/{item}", +1)),
        Step("charge card", lambda: shop.change(shop.payments, f"balance/{customer}", -price,
                                                "declined"),
             lambda: shop.change(shop.payments, f"balance/{customer}", +price), bank_wait),
        Step("confirm order", lambda: write_one(shop.orders, status, "confirmed"),
             lambda: None),  # the last step can't fail, so it never needs undoing
    ]
