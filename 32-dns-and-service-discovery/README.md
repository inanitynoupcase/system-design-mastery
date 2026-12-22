# 32 · DNS & Service Discovery

> Turn a name into an address through a tree of servers, cache every answer for its TTL, and watch what that cache costs when the server behind the name dies. Then keep a live list of instances with leases instead.

![A resolver finds api.shop.com by asking root, then com, then shop.com: 3 queries the first time, 0 from its cache for the next 60 seconds, then 1 query to shop.com only. When the server dies and the record changes 30 seconds later, 50 resolvers over 30 minutes failed 1,595 requests with a 5 second TTL, 3,002 with 60, 10,064 with 300 and 51,447 with 3,600, while queries to shop.com fell from 18,030 to 1,549, 349 and 75. A registry with 15 second leases dropped a crashed server after 9 seconds, 177 failed requests; a clean shutdown failed 0; DNS with a 60 second TTL failed 1,019](../assets/32-dns-and-service-discovery.svg)

## The problem

Your code calls `api.shop.com`. The network needs an address like `10.0.0.1`. Something has to turn one into the other, for every connection, from millions of clients, and it can't be one server everyone asks every time.

So the answer is cached everywhere: in resolvers, in operating systems, in the client. Caching makes lookups nearly free. But on the day the server behind the name dies and you point the name somewhere else, every one of those caches keeps sending traffic to the dead address until its copy runs out.

How long is that? It's a number you chose, maybe without knowing it: the TTL.

## How it works

**DNS** (the Domain Name System) splits the name tree into **zones**, and each zone is served by its own **authoritative** servers. The root servers don't know `api.shop.com`, but they know who serves `com`. The `com` servers know who serves `shop.com`. Those answers are **referrals**: "I don't know, ask that server". The `shop.com` server holds the **record**: the name and its addresses.

A **resolver** does the walking for you. Your ISP runs one, or you use a public one. It starts at the root, follows the referrals down, and caches everything it learns.

Every answer carries a **TTL** (time to live): how many seconds it may be reused before asking again. Referrals change rarely, so they get long TTLs, and a resolver almost never asks the root. Records get whatever TTL the owner picks, and that's the trade-off:

- A **short TTL** means a changed record reaches everyone fast, but every resolver asks your server again and again.
- A **long TTL** means your server is barely asked, but a dead address lives in caches for that long.

**Service discovery** replaces the cached answer with a live list. Each instance of a service registers itself in a **registry** and holds a **lease**: a registration that expires on its own unless renewed. The instance renews it with a **heartbeat** every few seconds. If it crashes, the heartbeats stop and the lease runs out. If it shuts down cleanly, it **deregisters** and leaves at once. Clients ask the registry which instances are alive.

The lease is the registry's TTL. It's just much shorter, because the registry hears from every instance every few seconds, so it can afford to be.

## The code

All in [discovery.py](discovery.py):

- [`NameServer.ask`](discovery.py#L83-L93) answers from its own records or returns a referral. The most specific delegation wins ([line 91](discovery.py#L91)), and [`in_zone`](discovery.py#L50-L52) compares whole labels, so `evilshop.com` isn't inside `shop.com`.
- [`Resolver.resolve`](discovery.py#L106-L120) returns a fresh cached answer without asking anyone ([line 110](discovery.py#L110)). Otherwise it starts from [`closest`](discovery.py#L122-L129), the deepest server it still remembers, falling back to the root ([line 129](discovery.py#L129)). It follows referrals down and caches each one with its own TTL.
- [`Registry`](discovery.py#L132-L165) is built on [chapter 09](../09-distributed-lock/)'s lock service. Each instance holds one lease, named after the service and its address. [`heartbeat`](discovery.py#L152-L154) renews it, and [`lookup`](discovery.py#L160-L165) lists only the instances whose lease is still held, forgetting the rest ([line 164](discovery.py#L164)).

## Run it

```bash
python demo.py
python -m unittest
```

The demo is a simulation: name servers, resolvers, clients and servers are objects in one process, on a simulated clock that jumps forward instead of sleeping. Request times come from a seeded random generator, so every run prints the same numbers. Real output:

![Animated recording of python demo.py](../assets/demos/32-dns-and-service-discovery.svg)

The same output as text:

<!-- demo-output:start -->
```text
SIMULATION: name servers, resolvers and servers in one process, on a simulated clock

[1/3] One resolver looks up api.shop.com (record TTL 60 s, referrals 2 days)
      empty cache            asked: root, com, shop.com    3 queries, got 10.0.0.1
      1 s later              asked: nobody, from cache     0 queries, got 10.0.0.1
      61 s later, TTL is 60  asked: shop.com               1 query, got 10.0.0.1

[2/3] The only server dies at 600 s; 30 s later the record points to a new one
      50 resolvers, 1 request each per second, 1,800 s.
        TTL     failed requests    stale for   queries to shop.com   to root
          5 s     1,595 =   3%        33 s               18,030        50
         60 s     3,002 =   5%        89 s                1,549        50
        300 s    10,064 =  17%       323 s                  349        50
      3,600 s    51,447 =  86%  to the end                   75        50

[3/3] One of 3 servers dies at 600 s: DNS against a registry with leases
      DNS, TTL 60 s, health check    1,019 failed, stale for   89 s, 1,549 queries
      registry, 15 s lease, crash      177 failed, stale for    9 s, 90,000 lookups
      registry, clean shutdown           0 failed, stale for    0 s, 90,000 lookups

RESULT: a 5 s TTL failed 1,595 requests and sent 18,030 queries to shop.com's server;
        a 3,600 s TTL failed 51,447 and sent 75. A crashed instance stayed in the registry
        for 9 s; a clean shutdown failed 0 requests.
```
<!-- demo-output:end -->

What to notice:

- **Part 1: the root is asked once.** The first lookup walks 3 servers. For 60 s after that the cache answers. When the record expires, only `shop.com` is asked, because the resolver still remembers who serves it.
- **Part 2: no TTL is free.** 5 s failed 1,595 requests and sent 18,030 queries to `shop.com`'s server. 3,600 s sent only 75 queries, but 86% of requests after the crash failed, and some resolvers were still sending traffic to the dead address when the run ended.
- **Even a 5 s TTL was stale for 33 s.** The record only changed after the health check noticed, 30 s in. Detection time adds to the TTL.
- **The root took 50 queries in every row**, one per resolver: referrals last 2 days, so the top of the tree is almost never asked.
- **Part 3: a lease is a short TTL that nobody has to wait out.** The crashed instance left the registry after 9 s and 177 requests failed, against 1,019 for DNS with a 60 s TTL. A clean shutdown that deregistered failed 0.
- **The registry paid for it: 90,000 lookups,** one per request, against 1,549 DNS queries. Real clients cache the list or ask to be told when it changes.

## Predict, then run

Change one line in [demo.py](demo.py), write down what you expect, then run it. Each answer quotes the real output, and CI re-runs every experiment, so the answers can't go stale.

1. **`DETECT = 300`**: the health check takes 5 minutes to notice. Does a 5 s TTL save you?
   <details><summary>Answer</summary>

   <!-- predict: DETECT = 30 => DETECT = 300 -->
   ```text
   5 s    15,095 =  25%       303 s               18,030        50
   DNS, TTL 60 s, health check    5,536 failed, stale for  358 s, 1,549 queries
   ```
   No: 15,095 failed, nearly ten times as many. A short TTL only helps once the record has changed. Downtime is detection time plus the TTL, so lowering the TTL below your detection time buys almost nothing.
   </details>

2. **`LEASE = 90`**: a registry whose instances drop out after 90 s instead of 15. Is it still better than DNS?
   <details><summary>Answer</summary>

   <!-- predict: LEASE = 15 => LEASE = 90 -->
   ```text
   registry, 90 s lease, crash    1,448 failed, stale for   84 s, 90,000 lookups
   ```
   Worse than DNS with a 60 s TTL (1,019). A registry isn't faster by magic: a crashed instance stays listed for up to one lease, the same way a dead address stays cached for up to one TTL. The registry wins only when its lease is shorter.
   </details>

3. **`SECONDS = 7_200`**: watch for 2 hours instead of 30 minutes. When does the 3,600 s TTL recover?
   <details><summary>Answer</summary>

   <!-- predict: SECONDS = 1_800 => SECONDS = 7_200 -->
   ```text
   3,600 s    97,774 =  30%     3,540 s                  150        50
   ```
   After 3,540 s: almost an hour of a dead address for some clients. The worst case is the detection time plus the whole TTL, because a resolver may have refreshed its cache just before the record changed.
   </details>

## Trade-offs

| | Short TTL or lease | Long TTL |
|---|---|---|
| **After a failure** | Clients move fast | Clients keep the dead address for up to one TTL |
| **Load on the name system** | High: asked again and again | Low: asked rarely |
| **If the name system itself is down** | Caches empty fast, lookups fail soon | Caches keep answering for a long time |

| | DNS | Registry with leases |
|---|---|---|
| **Who can use it** | Every program on every OS, with no code | Clients that speak the registry's API, or a proxy in front of them |
| **How fresh** | Up to one TTL, plus every cache on the way | Up to one lease; 0 after a clean shutdown |
| **Load** | Spread over caches | Every instance heartbeats, every client asks or watches |
| **Ports, health, metadata** | Names to addresses, in this chapter | Whatever the registry stores |

**Choose by how fast things change.** Public names for websites change rarely and are read by everyone, so DNS with minutes of TTL is right. Instances inside a cluster come and go every deploy, so they need a registry, often with DNS answers generated from it for clients that can't speak anything else.

**What this chapter leaves out:** the clients that cache longer than the TTL says (connection pools that never reconnect, programs that resolve once at startup); spreading load across addresses ([chapter 04](../04-load-balancer/)); and keeping the registry itself available, which is a consensus problem ([chapter 18](../18-raft-consensus/)).

## How it's done in production

- **DNS's TTL** is defined in RFC 1035 as "the time interval that the resource record may be cached before the source of the information should again be consulted". A TTL of 0 means the record "can only be used for the transaction in progress, and should not be cached", which is what the chapter's resolver does.
- **Missing names are cached too.** RFC 2308 defines negative caching: the TTL of a "no such name" answer "is taken from the minimum of the SOA.MINIMUM field and SOA's TTL". That's challenge 1.
- **Resolvers may serve stale answers.** RFC 8767 lets a resolver use expired data "to avoid outages when authoritative nameservers cannot be reached to refresh expired data", and suggests serving stale for "between 1 and 3 days". That's challenge 2.
- **Netflix's Eureka** is a registry with leases: "Eureka client needs to renew the lease by sending heartbeats every 30 seconds", and "If the server hasn't seen a renewal for 90 seconds, it removes the instance out of its registry." Clients cache the registry locally, so "it may take up to 2 mins for changes to propagate to all Eureka clients." Experiment 2 shows what a 90 s lease costs.
- **HashiCorp Consul** offers TTL health checks: "If the check does not receive an update before the specified `ttl` duration, the check logs the service as `critical`."

## Interview angle

1. "What happens when you type a URL into a browser, up to the first packet?" Caches on your own machine are checked first, then a resolver is asked. The resolver walks root, then the top-level domain, then the domain's own servers, following referrals, and caches every answer for its TTL. *Likely follow-up:* why isn't the root overloaded? Referrals to the top-level domains are cached for days: in the demo the root got 50 queries in every row, one per resolver.
2. "How would you fail over a service using DNS?" A health check notices, then the record is changed to a healthy address. Downtime is detection time plus up to one TTL. *Likely follow-up:* so why not TTL 1? Every resolver then asks your servers every second: 5 s already meant 18,030 queries against 1,549 for 60 s. And a short TTL doesn't help if detection is slow (5 minutes of detection: 15,095 failed even at 5 s).
3. "What's a sensible TTL?" Minutes for names that rarely change, tens of seconds for names you fail over. Lower it ahead of a planned migration, and wait one old TTL before you move. *Likely follow-up:* why wait? Caches still hold the old answer with the old TTL until it runs out.
4. "Why do microservices use a registry instead of DNS?" Instances come and go every deploy, and a registry hears from each one every few seconds. A crashed instance drops out after one lease, and a clean shutdown leaves at once. *Likely follow-up:* what does it cost? Every instance heartbeats, and clients ask on every request (90,000 lookups in the demo) unless they cache the list or watch for changes.
5. "How does an instance get out of the registry when it crashes?" It doesn't: it stops renewing its lease, and the registry drops it when the lease runs out. *Likely follow-up:* how do you pick the lease? Several heartbeat intervals long, so one lost heartbeat doesn't drop a healthy instance, but short enough that a crash is noticed fast.
6. "Client-side or server-side discovery?" Client-side: the client asks the registry and picks an instance itself. Server-side: the client calls a load balancer that does it. *Likely follow-up:* trade-off? Client-side saves a hop but puts discovery logic in every client and language; server-side keeps clients simple but adds a component that must itself be found and kept available.
7. "Your registry is down. What happens?" Clients that cached the list keep using it, which is why they should. New instances can't register and dead ones aren't dropped. *Likely follow-up:* how do you keep it up? Replicate it across machines with consensus ([chapter 18](../18-raft-consensus/)), so losing one server loses nothing.
8. "Users still hit the old server an hour after you changed DNS. Why?" Something cached longer than the TTL you set now: the old record's TTL, a client that resolves once at startup, or a connection pool that never reconnects. *Likely follow-up:* how do you find it? Check the TTL the old record had, and look at the clients still connecting to the old address.

## Red flags

- **"We'll fail over with DNS" without naming the TTL or the detection time.** Downtime is both added together.
- **A TTL of hours on a name you might need to move.** With 3,600 s, 86% of requests after the crash failed.
- **Instances that just exit on deploy, without deregistering.** Each one keeps getting traffic until its lease runs out.
- **A client that looks up a name once at startup and never again.** It ignores every TTL and every change.

## Challenges

Build these yourself in the chapter's code, then run `python challenges.py`. Its tests fail until each challenge works, and pass when you've got it.

1. **Remember "no such name":** give `NameServer` a `negative_ttl`, and make the resolver remember a missing name for that long instead of asking again. *Hint:* raise a subclass of `LookupError` that carries the TTL; the resolver catches it, stores when it expires, and checks that store before asking anyone.
2. **Serve stale:** give `Resolver` a `serve_stale` option. When a server raises `ConnectionError`, return the expired answer the resolver still holds. *Hint:* `resolve` already looked up the cached entry before deciding it was stale; keep it, and fall back to it in an `except ConnectionError`.

## Go further

- [RFC 1034](https://www.rfc-editor.org/rfc/rfc1034) and [RFC 1035](https://www.rfc-editor.org/rfc/rfc1035): the original DNS concepts and protocol.
- [RFC 2308](https://www.rfc-editor.org/rfc/rfc2308): negative caching. [RFC 8767](https://www.rfc-editor.org/rfc/rfc8767): serving stale data.
- Netflix Eureka, [Understanding Eureka client-server communication](https://github.com/Netflix/eureka/wiki/Understanding-eureka-client-server-communication).
- HashiCorp Consul, [health checks](https://developer.hashicorp.com/consul/docs/services/usage/checks).
