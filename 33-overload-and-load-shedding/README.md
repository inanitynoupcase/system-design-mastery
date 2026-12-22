# 33 · Overload & Load Shedding

> Push a server past its capacity and watch it do more work while delivering almost nothing, then stay broken after the load drops. A short queue that refuses the rest at once keeps it at full speed.

![A simulated server with 8 workers and a capacity of 80 requests a second, whose clients give up after 1 second and retry. Answers delivered in time per second: at 50% load 41.0 with no limit and with a queue limit of 40; at 90% 72.0 for both; at 120% 7.5 with no limit against 80.3 with the limit; at 200% 2.4 against 77.8. After a 20 second spike to 200% and a return to 80% load, the server with no limit and retries delivered 0.0 a second for the next 120 seconds; without retries it recovered after about 100 seconds; with the queue limit it delivered 63.6 in the first 20 seconds](../assets/33-overload-and-load-shedding.svg)

## The problem

Your server handles 80 requests a second. One day it gets 96. You might expect it to answer 80 and make 16 wait. It answers 7.5.

Here's why. The extra 16 a second wait in a queue, and the queue grows every second. Soon every request waits longer than its client is willing to. The client gives up, but the server isn't told, so it keeps working on requests nobody is waiting for. The client sends a retry, which joins the back of the same queue. The server is 100% busy and almost all of its work is wasted.

Then the traffic drops back to normal, and the server stays broken.

## How it works

**Capacity** is how many requests a second the workers can finish: here 8 workers at 0.1 s each, so 80. **Throughput** is all the work done. **Goodput** is the part that was useful: answers that reached the client before it gave up. Under overload the two split apart.

Every client has a **timeout**: how long it waits before giving up. Past capacity, a queue with no limit grows without end, so the wait grows without end, until it passes the timeout for everyone. From then on, everything the server finishes is too late.

**Load shedding** refuses work early, with a fast "no" (an HTTP 503), instead of accepting it and failing it later. The simplest form is a **queue limit**: when that many requests are already waiting, the next one is refused at once. Pick the limit so a full queue still clears well inside the timeout: 40 requests at 80 a second is about 0.5 s. The server then works only on requests it can finish in time, and the refused clients find out at once instead of after a second.

Two more ideas help:

- **Dropping expired work**: before starting a request, check whether its client has already given up (its **deadline** has passed). If it has, skip it.
- **Retries need limits.** A retry is extra load sent exactly when the server is overloaded. When every request fails, every client retries, and the load multiplies. That's what keeps the server down after the spike: a **metastable failure**, a bad state that sustains itself after its trigger is gone.

## The code

All in [overload.py](overload.py):

- [`Policy`](overload.py#L41-L47) is the server's queue: no limit, a limit, and whether to drop expired work.
- [`simulate`](overload.py#L94-L162) runs clients, a queue and workers event by event. A full queue refuses at once ([line 134](overload.py#L134)), and that refusal counts as an answer, so the client knows immediately ([line 136](overload.py#L136)). A client whose deadline passes gives up and retries, but the server isn't told ([line 143](overload.py#L143)), which is the whole problem. Free workers take the oldest waiting request ([line 154](overload.py#L154)), skipping expired ones if the policy says so ([line 156](overload.py#L156)).
- [`retry_later`](overload.py#L112-L115) waits as long as [chapter 13](../13-idempotency-and-retries/)'s backoff with full jitter says, imported rather than copied.

## Run it

```bash
python demo.py
python -m unittest
```

The demo is a simulation: clients, a queue and 8 workers are simulated event by event on a virtual clock. Arrival times and the work per request are drawn from a seeded random generator, so every run prints the same numbers. Real output:

![Animated recording of python demo.py](../assets/demos/33-overload-and-load-shedding.svg)

The same output as text:

<!-- demo-output:start -->
```text
SIMULATION: 8 workers, 0.1 s of work per request; clients give up after 1.0 s,
            then retry up to 3 times

[1/3] Goodput (answers delivered in time, per second) as load rises. Capacity: 80/s
        load          no limit      drop expired    queue limit 40
         50%              41.0              41.0              41.0
         90%              72.0              72.0              72.0
        120%               7.5              10.3              80.3
        200%               2.4               3.7              77.8

[2/3] Where the work went at 120% load, over 60 s
                       in time   too late       shed    dropped    retries   p99 wait
      no limit            448      4,405          0          0     15,378     0.93 s
      drop expired        618      4,235          0     15,555     15,080     1.00 s
      queue limit 40    4,820         33      7,525          0      6,654     0.69 s

[3/3] 80% load, a 20 s spike to 200%, then 80% again. Goodput per second,
      in 20 s steps after the spike
                               before   spike  +20 s  +40 s  +60 s  +80 s +100 s +120 s
      no limit, retries           63.8    11.0    0.0    0.0    0.0    0.0    0.0    0.0
      no limit, no retries        63.8     5.8    0.0    0.0    0.0    0.0   29.6   63.0
      queue limit 40, retries     63.8    80.1   63.6   65.5   65.4   61.8   62.0   65.2

RESULT: at 120% load, no limit delivered 7.5 answers a second in time, and a queue limit
        of 40 delivered 80.3. Back at 80% after a 20 s spike, no limit was still at 0.0
        120 s later; with the limit it was at 63.6 20 s after.
```
<!-- demo-output:end -->

What to notice:

- **Part 1: below capacity, the policy makes no difference.** At 50% and 90% load, all three servers deliver the same. The difference only appears past capacity, which is why it surprises people in production.
- **Past capacity, the server with no limit collapses**: 7.5 answers a second at 120% load and 2.4 at 200%, from workers that never stop working. The limited server delivers 80.3 and 77.8, about its capacity.
- **Part 2: where the work went.** With no limit, 4,405 requests were finished after their client gave up, against 448 in time. With a limit, 7,525 were refused at once and 4,820 were answered in time.
- **Dropping expired work alone barely helped** (10.3 instead of 7.5). It skipped 15,555 dead requests, but the server still served the oldest live ones first, and those were nearly dead too.
- **Part 3: after the spike, the server with no limit stayed at 0.0** for the whole 120 s, at a load it normally handles. Without retries it started recovering about 100 s after the spike, once the backlog had drained. With a queue limit, it was back to 63.6 a second within 20 s.

## Predict, then run

Change one line in [demo.py](demo.py), write down what you expect, then run it. Each answer quotes the real output, and CI re-runs every experiment, so the answers can't go stale.

1. **`LIMIT = 200`**: a bigger queue, so fewer requests are refused. Better or worse?
   <details><summary>Answer</summary>

   <!-- predict: LIMIT = 40 => LIMIT = 200 -->
   ```text
   120%               7.5              10.3               7.5
   queue limit 200     448      4,405     16,543          0     15,859     0.93 s
   ```
   As bad as no limit at all. 200 waiting requests take about 2.5 s to clear, and clients give up after 1 s, so every accepted request is still too late. A queue limit only helps if a full queue clears inside the timeout.
   </details>

2. **`TIMEOUT = 5.0`**: patient clients that wait 5 s. Does that fix overload?
   <details><summary>Answer</summary>

   <!-- predict: TIMEOUT = 1.0 => TIMEOUT = 5.0 -->
   ```text
   120%              41.5              46.2              80.9
   no limit          2,488      2,365          0          0      6,933     4.84 s
   ```
   It helps, but the server with no limit still delivers only about half its capacity, and its answers took up to 4.84 s. Past capacity the queue grows without end, so any timeout is passed eventually. The limit still delivers 80.9.
   </details>

3. **`CALM = 0.5`**: after the spike, the load drops to half capacity. Surely that's enough to recover?
   <details><summary>Answer</summary>

   <!-- predict: CALM = 0.8 => CALM = 0.5 -->
   ```text
   no limit, retries           41.1     7.3    0.0    0.0    0.0    0.0    0.0    0.0
   no limit, no retries        39.8     6.5    0.0    0.0   43.0   41.5   40.9   41.8
   ```
   No. At half capacity the server with retries still delivered 0.0 for 120 s. Every request times out, so every client sends up to 3 retries, and that alone fills the server. Without retries it was back by 60 s after the spike. Retries, not the original spike, are what keep it down.
   </details>

## Trade-offs

| | No limit | Queue limit (load shedding) | Drop expired work |
|---|---|---|---|
| **Below capacity** | Fine | Fine | Fine |
| **Past capacity** | Collapses: 7.5/s at 120% | Holds capacity: 80.3/s | Barely helps on its own: 10.3/s |
| **What clients see** | Slow failures, after the timeout | Fast refusals for some, fast answers for the rest | Slow failures |
| **After a spike** | Can stay down | Recovers within seconds | Depends on the queue |
| **What you have to choose** | Nothing | The limit: small enough to clear inside the timeout | Nothing, if deadlines are passed along |

**Refusing work is how you keep doing work.** A server that says no to 7,525 requests and answers 4,820 is far better than one that says yes to all of them and answers 448. Shed as early as you can, before any work is done, and tell the client so it can back off.

**What this chapter leaves out:** limiting each client separately ([chapter 01](../01-rate-limiter/)), so one noisy client can't take everyone's capacity; stopping calls to a struggling dependency ([chapter 07](../07-circuit-breaker/)); shedding low-priority traffic first; adding servers ([chapter 26](../26-capacity-estimation/)), which helps but takes time to start, while a queue fills in seconds.

## How it's done in production

- **Google's SRE book** describes the queue problem directly: "Usually, if the queue is full, the server will reject new requests." It recommends "small queue lengths relative to the thread pool size (e.g., 50% or less)". This chapter's limit of 40 for 8 workers is far more than that, and works here because a full queue still clears in about 0.5 s, half the timeout.
- **It also says not to work on expired requests**: it "would be unwise for the server to attempt to handle this request, because it would be doing work for which no credit will be granted". It recommends **deadline propagation**, so every call a request triggers shares its deadline: "The tree of RPCs emanating from an initial request will all have the same absolute deadline."
- **Google limits retries twice.** Per request: "we implement a per-request retry budget of up to three attempts". Per client: "A request will only be retried as long as this ratio is below 10%." That's challenge 2.
- **Google marks requests by criticality** (from `CRITICAL_PLUS` down to `SHEDDABLE`), so the least important traffic is shed first.
- **Amazon's Builders' Library** defines goodput as "the subset of the throughput that is handled without errors", and describes the wasted work: "the server keeps working on the request, and its late reply is like a tree falling in the forest." It also bounds time on the queue, not just its length: a request that waited too long is thrown out.
- **gRPC deadlines** let a client state how long it will wait: "A deadline is used to specify a point in time past which a client is unwilling to wait for a response from a server."
- **The metastable failures paper** (Bronson et al., HotOS 2021) names part 3's pattern: a trigger "causes the system to enter a bad state that persists even when the trigger is removed". It adds: "One of the most common failure-sustaining mechanisms is request retries."

## Interview angle

1. "What happens to a server at 120% of its capacity?" The queue grows without end, waits pass the client timeout, and the server spends its time on requests nobody is waiting for. In the demo, goodput fell to 7.5 a second from a capacity of 80. *Likely follow-up:* why not just 80? Because everything it finishes is late: 4,405 too late against 448 in time.
2. "What is load shedding?" Refusing some requests immediately, before doing any work, so the accepted ones finish in time. *Likely follow-up:* how is it different from rate limiting? A rate limit caps each client; shedding protects the server from everyone together, whatever each client is doing.
3. "How do you size a queue?" So a full queue clears well inside the client's timeout: here 40 at 80 a second is about 0.5 s. *Likely follow-up:* what if it's too big? A limit of 200 took about 2.5 s to clear, longer than the 1 s timeout, and collapsed just like no limit.
4. "Should a server work on a request whose client has already timed out?" No: check the deadline before starting, and pass it to every downstream call. *Likely follow-up:* is that enough? Not alone: it lifted goodput only from 7.5 to 10.3, because the oldest live requests are nearly dead too. Pair it with a queue limit.
5. "Load spiked for 20 s, then returned to normal, but the service stayed down. Why?" A metastable failure: every request timed out, so every client retried, and the retries alone kept the server full. *Likely follow-up:* how do you get out? Shed load or cut retries hard. In the demo, without retries the server recovered once the backlog drained.
6. "How should clients retry?" Back off exponentially with jitter ([chapter 13](../13-idempotency-and-retries/)), cap the number of attempts, and keep a retry budget so retries stay a small share of requests. *Likely follow-up:* why a budget if you already back off? Backoff spaces out one client's retries; a budget stops them from multiplying the load when everything is failing.
7. "Why return 503 quickly instead of letting the request wait?" A fast refusal costs the server almost nothing and tells the client at once, so it can back off or try another server. A slow failure costs a full timeout and the server's work. *Likely follow-up:* what should the client do with a 503? Back off, honour any `Retry-After`, and don't retry instantly.
8. "Which requests do you shed first?" The least important: background jobs and prefetches before user-facing requests, and retries before first attempts. Google marks every request with a criticality for this. *Likely follow-up:* where do you shed? As early as possible: at the load balancer or the front of the server, before any expensive work.

## Red flags

- **An unbounded queue in front of a server.** Past capacity it turns a slowdown into an outage: 7.5 answers a second from a capacity of 80.
- **A queue that takes longer to clear than the client waits.** A limit of 200 failed exactly like no limit.
- **Retries with no cap or budget.** After a 20 s spike, they kept the server at 0.0 for 120 s at a load it normally handles.
- **"We'll add servers when it gets busy."** New servers take time to start, and an unbounded queue fills in seconds. Shed first, scale second.

## Challenges

Build these yourself in the chapter's code, then run `python challenges.py`. Its tests fail until each challenge works, and pass when you've got it.

1. **Serve the newest first:** give `Policy` a `lifo_after` field. When more than that many requests are waiting, a free worker takes the newest instead of the oldest. Under overload, the newest requests still have most of their timeout left. *Hint:* the queue is a `deque`; you already call `popleft()` for the oldest, and `pop()` takes the newest.
2. **A retry budget:** give `Setup` a `retry_budget` field. Clients may retry only while retries so far stay within that share of first sends so far, as Google's SRE book describes. *Hint:* count first sends when an arrival has `attempt == 0`, count retries in `retry_later`, and return early when one more retry would break the budget.

## Go further

- Google SRE book, [Handling Overload](https://sre.google/sre-book/handling-overload/) and [Addressing Cascading Failures](https://sre.google/sre-book/addressing-cascading-failures/).
- Amazon Builders' Library, [Using load shedding to avoid overload](https://builder.aws.com/content/3Eun1EEyX6p2e3VYNyRLSJzLuMV/using-load-shedding-to-avoid-overload).
- gRPC, [Deadlines](https://grpc.io/docs/guides/deadlines/).
- Bronson, Aghayev, Charapko and Zhu, [Metastable Failures in Distributed Systems](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf) (HotOS 2021).
