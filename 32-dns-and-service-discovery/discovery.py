"""DNS and service discovery: how a name becomes an address, and how long a stale one lives.

Programs find each other by name (api.shop.com), but connect by address (10.0.0.1). DNS turns
one into the other through a tree of servers, and every answer comes with a TTL that says how
long it may be reused. Reuse is what makes DNS cheap, and it is also why a dead address keeps
getting traffic after you change the record. Service discovery keeps the list of live
instances in a registry instead, where an instance that stops renewing its lease drops out.

Reading order:
    1. NameServer  - answers for its own zone, or refers you to the server one level down.
    2. Resolver    - walks root, then com, then shop.com, and caches each step until its TTL.
    3. Registry    - instances hold leases (chapter 09's lock service) and keep renewing them.

Terms used below:
    zone          - the part of the name tree one server answers for, such as shop.com.
    record        - an answer stored in a zone: here a name and its addresses (an A record).
    referral      - "I don't know, ask that server": how a parent zone hands down a child zone.
    TTL           - time to live: how many seconds an answer may be reused before asking again.
    resolver      - the server that walks the tree for you, and caches what it learns.
    authoritative - the server that holds a zone's records, rather than a cached copy.
    lease         - a registration that expires on its own unless renewed (chapter 09).
    heartbeat     - a renewal sent on a timer. It proves the instance is still alive.
"""

from __future__ import annotations

import math
import sys
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

# Reuse chapter 09's leases by importing them, not copying them.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "09-distributed-lock"))
from distributed_lock import Lease, LockService  # noqa: E402

Clock = Callable[[], float]
Addresses = tuple[str, ...]
MAX_REFERRALS = 16  # a loop of referrals between broken servers must not hang the resolver


def check_ttl(ttl: float) -> None:
    # 0 is allowed and means "don't reuse this"; negative, infinite or NaN would break expiry.
    if isinstance(ttl, bool) or not math.isfinite(ttl) or ttl < 0:
        raise ValueError(f"ttl must be a finite number >= 0, got {ttl}")


def in_zone(name: str, zone: str) -> bool:
    # Compare whole labels: "evilshop.com" must not count as inside "shop.com".
    return name == zone or name.endswith("." + zone)


@dataclass(frozen=True)
class Answer:
    zone: str  # the name answered, or the zone a referral is for
    ttl: float
    addresses: Addresses = ()  # set for a final answer...
    referral: NameServer | None = None  # ...or the server to ask next


class NameServer:
    """One authoritative server. It counts the queries it receives: that's its load."""

    def __init__(self, label: str) -> None:
        self.label = label
        self.records: dict[str, tuple[Addresses, float]] = {}
        self.delegations: dict[str, tuple[NameServer, float]] = {}
        self.queries = 0

    def set(self, name: str, addresses: Iterable[str], ttl: float) -> None:
        check_ttl(ttl)
        addresses = tuple(addresses)
        if not addresses:
            raise ValueError(f"{name} needs at least one address")
        self.records[name] = (addresses, ttl)

    def delegate(self, zone: str, server: NameServer, ttl: float) -> None:
        check_ttl(ttl)
        self.delegations[zone] = (server, ttl)

    def ask(self, name: str) -> Answer:
        self.queries += 1
        if name in self.records:
            addresses, ttl = self.records[name]
            return Answer(name, ttl, addresses=addresses)
        zones = [zone for zone in self.delegations if in_zone(name, zone)]
        if not zones:
            raise LookupError(f"{self.label}: no such name {name!r}")  # DNS calls this NXDOMAIN
        zone = max(zones, key=len)  # the most specific delegation wins
        server, ttl = self.delegations[zone]
        return Answer(zone, ttl, referral=server)


class Resolver:
    """A caching resolver. It keeps answers and referrals, each until its own TTL runs out."""

    def __init__(self, root: NameServer, clock: Clock = time.monotonic) -> None:
        self.root = root
        self.clock = clock
        self.answers: dict[str, tuple[Addresses, float]] = {}  # name: (addresses, expires at)
        self.referrals: dict[str, tuple[NameServer, float]] = {}  # zone: (server, expires at)
        self.upstream = 0  # queries this resolver has sent to name servers

    def resolve(self, name: str) -> Addresses:
        now = self.clock()
        cached = self.answers.get(name)
        if cached is not None and cached[1] > now:
            return cached[0]  # still fresh: no server is asked at all
        server = self.closest(name, now)
        for _ in range(MAX_REFERRALS):
            answer = server.ask(name)
            self.upstream += 1
            if answer.referral is None:
                self.answers[name] = (answer.addresses, now + answer.ttl)
                return answer.addresses
            self.referrals[answer.zone] = (answer.referral, now + answer.ttl)
            server = answer.referral
        raise LookupError(f"more than {MAX_REFERRALS} referrals for {name!r}")

    def closest(self, name: str, now: float) -> NameServer:
        """The deepest server still cached for this name, so the levels above it are skipped."""
        labels = name.split(".")
        for start in range(len(labels)):  # api.shop.com, then shop.com, then com
            cached = self.referrals.get(".".join(labels[start:]))
            if cached is not None and cached[1] > now:
                return cached[0]
        return self.root  # every resolver ships with the root servers' addresses built in


class Registry:
    """Service discovery: a list of live instances, kept honest by leases."""

    def __init__(self, lease: float, clock: Clock = time.monotonic) -> None:
        if isinstance(lease, bool) or not math.isfinite(lease) or lease <= 0:
            raise ValueError(f"lease must be > 0, got {lease}")
        self.lease = lease
        self.locks = LockService(clock)  # one lease per instance, named "service/address"
        self.members: dict[str, set[str]] = {}
        self.lookups = 0

    def register(self, service: str, address: str) -> Lease:
        if "/" in service:  # "a/b" + "c" and "a" + "b/c" would share one lease name
            raise ValueError(f"service names can't contain '/': {service!r}")
        lease = self.locks.acquire(f"{service}/{address}", address, self.lease)
        if lease is None:
            raise ValueError(f"{address} is already registered for {service}")
        self.members.setdefault(service, set()).add(address)
        return lease

    def heartbeat(self, lease: Lease) -> Lease | None:
        """Renew. None means the lease already ran out: you were dropped, so register again."""
        return self.locks.renew(lease, self.lease)

    def deregister(self, lease: Lease) -> bool:
        """A clean shutdown: leave now, instead of waiting for the lease to run out."""
        return self.locks.release(lease)

    def lookup(self, service: str) -> list[str]:
        self.lookups += 1
        held = self.members.get(service, set())
        live = {addr for addr in held if self.locks.holder(f"{service}/{addr}") is not None}
        self.members[service] = live  # forget instances whose lease has run out
        return sorted(live)
