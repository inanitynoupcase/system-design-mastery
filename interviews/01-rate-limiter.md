# Mock Interview 1 · Design a Rate Limiter

> "Design a rate limiter for our public API."

## 1. Clarify (5 min)

Ask before drawing anything:

- **Limit by what?** Per API key, per user, per IP? *Assume per API key, with a looser per-IP limit for unauthenticated traffic.*
- **What limits?** *Assume 100 requests per second per key, short bursts allowed.*
- **Where does it run?** Inside each service, or at the gateway? *Assume a gateway in front of many API servers.*
- **One region or many?** *Assume three regions.*
- **What happens over the limit?** *Reject with HTTP 429 and a `Retry-After` header.*

## 2. Estimate (5 min)

- **Clients:** assume 1 million active API keys.
- **State per key:** a token bucket is 2 numbers (tokens, last refill time) plus the key, roughly 64 bytes. 1 million × 64 bytes = **64 MB**, which fits comfortably in memory on one cache node.
- **Traffic:** assume 50,000 requests per second at peak. Every request does one limiter check, so the limiter must handle 50,000 checks per second with sub-millisecond latency.

The numbers say this is a *latency* problem, not a storage problem.

## 3. API and data (5 min)

- Internal call: `allow(key, cost=1) -> (allowed: bool, retry_after_seconds: float)`
- Stored per key: `{tokens, last_refill}`, with a TTL so idle keys disappear.
- Response headers on rejection: `429 Too Many Requests` and `Retry-After: <seconds>`.

## 4. High-level design (10 min)

```
clients -> load balancer -> API gateway --(allow?)--> limiter store (Redis)
                                 |
                                 +--> API servers (only if allowed)
```

The gateway checks every request against a shared store before forwarding it. A shared store matters: with 50 gateway servers each keeping their own counters, a client gets 50 times its limit.

## 5. Deep dives (15 min)

**Which algorithm?** ([chapter 01](../01-rate-limiter/))
Token bucket, because the requirements allow bursts. Know the difference: in the chapter 01 demo, both algorithms cut a 30-request burst to 10, but in the next half second the token bucket allowed 9 more requests and the sliding window allowed 0. Pick based on whether bursts are acceptable.

**Atomicity across gateways.**
"Read tokens, decide, write tokens" must happen as one step, or two gateways spend the same token. In Redis, run the refill-and-take logic in a single Lua script: Redis runs scripts atomically. Read the time inside the script, so gateway clock skew can't add or remove tokens.

**Multiple regions.**
A central counter adds a cross-region round trip to every request. Instead, give each region a share of the budget (about 33 per second each) and rebalance shares every few seconds based on demand. Accept a brief overshoot in exchange for latency.

**What if the limiter store is down?**
Decide explicitly: **fail open** (allow everything: protects availability, risks overload) or **fail closed** (reject everything: protects backends, causes an outage). Most APIs fail open with a local in-memory fallback limit.

**Clients that retry on 429.**
Tell them how long to wait (`Retry-After`) and expect exponential backoff with jitter ([chapter 13](../13-idempotency-and-retries/)). Without jitter, rejected clients come back in synchronized waves: in the chapter 13 demo, 1,000 clients landed in the same 10 ms.

**Per-client limits don't protect the server from everyone at once.** ([chapter 33](../33-overload-and-load-shedding/))
Every client can stay under its limit while all of them together exceed what the servers can do. So the servers also need their own protection: a short queue that refuses the rest with a fast 503. In the chapter 33 simulation, a server at 120% of its capacity with no queue limit delivered 7.5 answers a second in time out of a possible 80, because everything it finished was too late; with a limit of 40 it delivered 80.3. After a 20 s spike, the unlimited server stayed at 0.0 for 120 s, kept down by retries, while the limited one recovered within 20 s.

## 6. Follow-ups you'll get

1. **"Limit expensive endpoints differently?"** Give each request a cost: search costs 5 tokens, a status check costs 1.
2. **"How do you limit users who aren't logged in?"** By IP, but IPs are weak keys: many users share one behind NAT, and one IPv6 user controls a whole /64, so limit by prefix.
3. **"How do you test it?"** Inject a fake clock, as chapter 01 does, so tests check exact timing without sleeping.
4. **"What about the load balancer itself?"** It must not be a single point of failure ([chapter 04](../04-load-balancer/)).

## 7. Red flags interviewers notice

- A per-server in-memory limiter with no mention of the shared-state problem.
- "Read the counter, then increment it" with no atomicity.
- No answer for what happens when the limiter store fails.
- Choosing an algorithm without asking whether bursts are allowed.
