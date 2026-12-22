"""Demo: a name lookup walking the DNS tree, what a TTL costs when a server dies, and leases.

SIMULATION: name servers, resolvers, clients and servers are objects in one process, driven
by a simulated clock that jumps forward instead of sleeping. Request times come from a seeded
random generator, so every run prints the same numbers. Every number is computed by
discovery.py and the loops below.
"""

from __future__ import annotations

import random

from discovery import NameServer, Registry, Resolver

NAME = "api.shop.com"
REFERRAL_TTL = 172_800  # 2 days: who serves com and shop.com changes rarely
RESOLVERS = 50  # each resolver's clients send it one request a second
SECONDS = 1_800  # 30 simulated minutes
DIES_AT = 600  # a server dies 10 minutes in
DETECT = 30  # seconds before a health check notices and the DNS record is changed
TTLS = (5, 60, 300, 3_600)
LEASE = 15  # registry: an instance that stops renewing drops out after this long
HEARTBEAT = 5  # registry: seconds between renewals
INSTANCES = ("10.0.0.1", "10.0.0.2", "10.0.0.3")
DEAD = "10.0.0.2"


class SimulatedClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def build_tree(addresses: tuple[str, ...], ttl: float) -> tuple[NameServer, ...]:
    root, com, shop = NameServer("root"), NameServer("com"), NameServer("shop.com")
    root.delegate("com", com, REFERRAL_TTL)
    com.delegate("shop.com", shop, REFERRAL_TTL)
    shop.set(NAME, addresses, ttl)
    return root, com, shop


def walk_once() -> None:
    clock = SimulatedClock()
    tree = build_tree(("10.0.0.1",), ttl=60)
    resolver = Resolver(tree[0], clock)
    for now, why in ((0, "empty cache"), (1, "1 s later"), (61, "61 s later, TTL is 60")):
        before = [server.queries for server in tree]
        clock.now = now
        address = resolver.resolve(NAME)[0]
        asked = [s.label for s, b in zip(tree, before) if s.queries > b]
        print(f"      {why:<22} asked: {', '.join(asked) or 'nobody, from cache':<22}"
              f" {len(asked)} {'query' if len(asked) == 1 else 'queries'}, got {address}")


def dns_failover(ttl: float, addresses: tuple[str, ...], dead: str,
                 replacement: tuple[str, ...] = ()) -> dict[str, float]:
    """A server dies; DETECT seconds later the record drops it and adds any replacement."""
    rng = random.Random(32)
    clock = SimulatedClock()
    root, _, shop = build_tree(addresses, ttl)
    resolvers = [(Resolver(root, clock), rng.random()) for _ in range(RESOLVERS)]
    for resolver, _ in resolvers:  # caches were filled at different moments before we watch
        clock.now = -rng.random() * ttl
        resolver.resolve(NAME)
    failed, last_failure = 0, 0.0
    for second in range(SECONDS):
        if second == DIES_AT + DETECT:
            shop.set(NAME, [a for a in addresses if a != dead] + list(replacement), ttl)
        for resolver, offset in resolvers:
            clock.now = second + offset
            address = rng.choice(resolver.resolve(NAME))  # clients pick one of the addresses
            if address == dead and clock.now >= DIES_AT:
                failed, last_failure = failed + 1, clock.now
    return {"failed": failed, "stale_for": last_failure - DIES_AT if failed else 0,
            "root": root.queries, "shop": shop.queries}


def registry_failover(clean_shutdown: bool) -> dict[str, float]:
    rng = random.Random(32)
    clock = SimulatedClock()
    registry = Registry(LEASE, clock)
    leases = {address: registry.register("api", address) for address in INSTANCES}
    beats = {address: rng.random() * HEARTBEAT for address in INSTANCES}  # spread out renewals
    clients = [rng.random() for _ in range(RESOLVERS)]
    failed, last_failure = 0, 0.0
    for second in range(SECONDS):
        for address in INSTANCES:
            clock.now = second + beats[address]
            if address == DEAD and clock.now >= DIES_AT:
                if clean_shutdown and leases[address] is not None:
                    registry.deregister(leases[address])
                leases[address] = None  # a dead instance sends nothing more
            elif leases[address] is not None and int(clock.now) % HEARTBEAT == 0:
                leases[address] = registry.heartbeat(leases[address])
        for offset in clients:
            clock.now = second + offset
            address = rng.choice(registry.lookup("api"))
            if address == DEAD and clock.now >= DIES_AT:
                failed, last_failure = failed + 1, clock.now
    return {"failed": failed, "stale_for": last_failure - DIES_AT if failed else 0,
            "lookups": registry.lookups}


def main() -> None:
    after = RESOLVERS * (SECONDS - DIES_AT)
    print("SIMULATION: name servers, resolvers and servers in one process, on a simulated "
          "clock\n")
    print(f"[1/3] One resolver looks up {NAME} (record TTL 60 s, referrals 2 days)")
    walk_once()

    print(f"\n[2/3] The only server dies at {DIES_AT} s; {DETECT} s later the record points to"
          " a new one")
    print(f"      {RESOLVERS} resolvers, 1 request each per second, {SECONDS:,} s.")
    print("        TTL     failed requests    stale for   queries to shop.com   to root")
    moved = {}
    for ttl in TTLS:
        moved[ttl] = row = dns_failover(ttl, ("10.0.0.1",), "10.0.0.1", ("10.0.0.9",))
        stale = "to the end" if row["stale_for"] >= SECONDS - DIES_AT - 1 else \
            f"{row['stale_for']:,.0f} s"
        print(f"      {ttl:>5,} s  {row['failed']:>8,} = {row['failed'] / after:>4.0%}"
              f"  {stale:>10}  {row['shop']:>19,}  {row['root']:>8,}")

    print(f"\n[3/3] One of 3 servers dies at {DIES_AT} s: DNS against a registry with leases")
    dns = dns_failover(60, INSTANCES, DEAD)
    crash = registry_failover(clean_shutdown=False)
    clean = registry_failover(clean_shutdown=True)
    for label, row, load in (("DNS, TTL 60 s, health check", dns, f"{dns['shop']:,} queries"),
                             (f"registry, {LEASE} s lease, crash", crash,
                              f"{crash['lookups']:,} lookups"),
                             ("registry, clean shutdown", clean, f"{clean['lookups']:,} lookups")):
        print(f"      {label:<30} {row['failed']:>5,} failed, stale for {row['stale_for']:>4.0f}"
              f" s, {load}")

    longest = moved[TTLS[-1]]
    shortest = moved[TTLS[0]]
    print(f"\nRESULT: a {TTLS[0]} s TTL failed {shortest['failed']:,} requests and sent"
          f" {shortest['shop']:,} queries to shop.com's server;")
    print(f"        a {TTLS[-1]:,} s TTL failed {longest['failed']:,} and sent"
          f" {longest['shop']:,}. A crashed instance stayed in the registry")
    print(f"        for {crash['stale_for']:.0f} s; a clean shutdown failed {clean['failed']}"
          " requests.")


if __name__ == "__main__":
    main()
