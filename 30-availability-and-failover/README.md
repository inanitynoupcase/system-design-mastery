# 30 · Availability and failover

> The textbook says a spare server cuts downtime from 35 hours a year to 8 minutes. Simulate a thousand years of failures and see what it really cuts it to, and where the rest comes from.

![The formula promises 8.3 minutes down a year with two servers. Adding real failover time, shared failures and broken failovers raises it to 218.2 minutes, of which 178.2 come from failures that hit both servers at once. Below, what one change saves: a third server 9.5 minutes, faster switching 6.9, tested failovers 17.4, half as many shared failures 84.9](../assets/30-availability-and-failover.svg)

## The problem

Your service runs on one server. It fails about every six weeks, and each time it takes 4 hours to fix, so you're down about 35 hours a year. Your manager asks for "four nines", 99.99%, which allows 52.6 minutes.

You've seen the formula: if one server is up 99.6% of the time, two of them are both down only 0.4% of 0.4% of the time, about 8 minutes a year. So you buy a second server and promise four nines.

Then you miss the target. Nothing in your design was wrong, but the formula made three promises your system can't keep. This chapter breaks the formula into those three promises and measures each one.

## How it works

**Availability** is the share of time a service answers: time up divided by total time. It comes from two numbers:

- **MTBF** (mean time between failures): how long a server runs, on average, before it breaks.
- **MTTR** (mean time to repair): how long it takes, on average, to get it back.

Availability of one server is MTBF / (MTBF + MTTR). For 1,000 hours and 4 hours, that's 99.60%.

**A spare.** Run two servers. One, the **primary**, serves traffic. The other, the **standby**, waits. When the primary fails, you **fail over**: notice the failure and send traffic to the standby. The service is only down if both servers are down at once. If one server is down 0.4% of the time, both are down 0.4% of 0.4% of the time, and that's the formula: 1 - (1 - 0.996)^2.

**The formula's three promises:**

1. **Failover is instant.** In reality, someone has to notice. Health checks run on a timer and wait for several failures in a row ([chapter 04](../04-load-balancer/)), an election runs ([chapter 10](../10-leader-election/)), and clients reconnect. Every failure of the primary costs that time.
2. **The servers fail independently.** Many failures hit both servers at once: a bad deploy pushed to every server, a config change, a power cut, an expired certificate. These are **shared failures**, and a spare doesn't help against them at all.
3. **Failover always works.** It's the code path you run least often, so it's the one most likely to be broken when you need it: a standby that's out of date, a script that's never been run, a switch that needs a password nobody has.

The simulation keeps the formula's numbers and drops its promises one at a time, then adds up every minute of downtime by its cause.

## The code

All in [availability.py](availability.py):

- [`Setup`](availability.py#L37-L57) holds every number the simulation uses, with the defaults the demo starts from.
- [`down_periods`](availability.py#L59-L70) draws a random history: up for a random time, down for a random time, repeated. The times are **exponential**, which means a failure is as likely in any hour as in any other; servers don't wear out or come due.
- [`simulate`](availability.py#L97-L108) gives each server, and the shared failures, their own random stream. So when the demo adds a third server, the first two fail at exactly the same moments as before, and the difference you see is caused by the change alone.
- [`serve`](availability.py#L111-L136) walks through the failures of whichever server is primary. When it fails, there are three possibilities:
  - no standby is up ([line 120](availability.py#L120)): down until the first server is repaired;
  - the switch itself breaks ([line 125](availability.py#L125)): down until a person switches by hand or the primary is repaired;
  - otherwise ([line 132](availability.py#L132)): down for the failover time, then the standby takes over.
- [`next_failure`](availability.py#L89-L95) also handles a standby that dies during the failover, which happens in real systems too.
- [`formula`](availability.py#L139-L142) is the textbook number, for comparison.

## Run it

```bash
python demo.py
python -m unittest
```

The demo is a simulation: servers are lists of times in one process, and 1,000 years of failures come from a seeded random generator, so every run prints the same numbers. Real output:

![Animated recording of python demo.py](../assets/demos/30-availability-and-failover.svg)

The same output as text:

<!-- demo-output:start -->
```text
SIMULATION: 1,000 years of seeded failures and repairs, in one process

[1/3] One server: fails about every 1,000 hours, 4 hours to repair
                                          down a year  available
      formula: 1,000 / (1,000 + 4)        2,094.0 min   99.6016%
      simulated, 1,000 years              2,060.8 min   99.6079%

[2/3] Add a standby, then what the formula leaves out, one change at a time
      formula: 1 - (1 - one)^2                8.3 min   99.9984%
      2 servers, instant failover             9.6 min   99.9982%
      + 60 s to notice and switch            18.4 min   99.9965%
      + 3 shared failures a year            196.4 min   99.9626%
      + 5% of failovers fail                218.2 min   99.9585%
      where the last row's minutes came from:
        every copy down                       9.6 min
        failover gaps                         8.3 min
        failed failovers                     22.2 min
        shared failures                     178.2 min

[3/3] From the last row, which single change saves the most?
      add a third server                saves    9.5 min a year
      notice and switch in 10 s         saves    6.9 min a year
      test failovers, so 1% fail        saves   17.4 min a year
      half as many shared failures      saves   84.9 min a year

RESULT: the formula promised 8.3 minutes down a year with a spare. With failover time,
        shared failures and broken failovers it was 218.2, 26x as much. Shared failures
        alone cost 178.2. A third server saved 9.5; the best change was
        "half as many shared failures", saving 84.9.
```
<!-- demo-output:end -->

What to notice:

- **Part 1: the formula is right about one server.** 1,000 simulated years came within 2% of it. The formula isn't wrong; its promises are.
- **Part 2: a spare with instant failover is nearly as good as promised:** 9.6 minutes against 8.3. A 60-second failover doubles that. Three shared failures a year then multiply it by ten.
- **The last row is 99.9585%: not four nines, and not even close.** Of its 218.2 minutes, 178.2 came from failures that hit both servers at once.
- **Part 3: buying a third server saved 9.5 minutes,** because it only helps with "every copy down", which was already the smallest cause. Halving the shared failures saved 84.9. In practice, that means deploying to one server first and checking it before the rest (a **canary** deploy), and keeping servers in separate failure zones.

## Predict, then run

Change one line in [demo.py](demo.py), write down what you expect, then run it. Each answer quotes the real output, and CI re-runs every experiment, so the answers can't go stale.

1. **`SHARED_PER_YEAR = 0`**: no failure ever hits both servers. Which change is best now?
   <details><summary>Answer</summary>

   <!-- predict: SHARED_PER_YEAR = 3 => SHARED_PER_YEAR = 0 -->
   ```text
   + 5% of failovers fail                 40.5 min   99.9923%
   test failovers, so 1% fail        saves   17.5 min a year
   ```
   Testing your failovers. With no shared failures, broken failovers become the biggest cause, and the system still misses four nines with 40.5 minutes. That's why teams switch over on purpose, on a schedule, instead of waiting for a real failure to find out the switch is broken.
   </details>

2. **`FAILOVER_S = 600`**: failover takes 10 minutes, as it can when you change a DNS record and wait for caches to expire, or when a person has to do it. What changes?
   <details><summary>Answer</summary>

   <!-- predict: FAILOVER_S = 60 => FAILOVER_S = 600 -->
   ```text
   + 600 s to notice and switch           97.6 min   99.9814%
   notice and switch in 10 s         saves   81.4 min a year
   half as many shared failures      saves   84.8 min a year
   ```
   The failover gaps alone now cost almost 100 minutes a year, more than the formula's whole budget for two servers ten times over. Faster switching is now worth nearly as much as fewer shared failures. That's why automatic failover matters: a person can't be paged, wake up and switch in seconds.
   </details>

3. **`ONE = Setup(mtbf_h=1_000, mttr_h=24)`**: a repair takes a day instead of 4 hours, for example because spare parts have to be shipped. Which change is best now?
   <details><summary>Answer</summary>

   <!-- predict: ONE = Setup(mtbf_h=1_000, mttr_h=4) => ONE = Setup(mtbf_h=1_000, mttr_h=24) -->
   ```text
   formula: 1 - (1 - one)^2              288.7 min   99.9451%
   add a third server                saves  284.3 min a year
   ```
   The third server, by far. A repair takes six times as long, so the second server is much more likely to fail while the first is still broken. Time with every copy down grows with the square of the repair time, so the formula itself jumps from 8.3 minutes to 288.7. The same question had three different answers in three experiments: spend on whatever your downtime is actually made of.
   </details>

## Trade-offs

| | One server | Primary and standby | Active-active (both serve) |
|---|---|---|---|
| **Down when** | Every failure, for the whole repair | Both down, plus each failover's gap | All down; a failure costs only that server's share while it's noticed |
| **Spare capacity** | None | The standby sits idle | Each server must handle the others' traffic when one fails |
| **Complexity** | Lowest | A switch that must work on the worst day | Shared state, sessions and writes must work from any server |
| **Shared failures** | Down | Down | Down |

Every column has the same last row. Redundancy is protection against independent failures only. Against shared ones, the protection comes from elsewhere:

- **Separate failure zones:** servers in different racks, buildings or cloud availability zones, so one power cut or network fault can't reach both.
- **Gradual changes:** deploy to one server, watch it, then the rest. Most shared failures are changes people made.
- **Practised failovers:** switch on purpose, regularly, so the switch is known to work.

**What this chapter leaves out:** failures that make a server slow or wrong instead of dead (partial failures, which health checks often miss); flapping, where a too-eager health check fails over back and forth (challenge 1 adds false alarms); and data lost in a failover, which is [chapter 19](../19-database-replication/).

## How it's done in production

- **Amazon RDS** keeps "a synchronous standby replica in a different Availability Zone", and its FAQ says failovers, "as defined by the interval between the detection of the failure on the primary" and the standby taking over, "typically complete within one to two minutes." That's the demo's failover gap, with a measured size.
- **GitHub, October 2018.** A network fault lasting 43 seconds "led to 24 hours and 11 minutes of service degradation." Automatic failover worked as designed and started "failing over clusters to direct writes to the US West Coast data center", but the applications were "unable to cope with the additional latency introduced by a cross-country round trip". A failover that succeeds technically can still fail the service.
- **Cloudflare, July 2019.** "a single WAF rule that contained a poorly written regular expression" was pushed to every server, and it "caused CPUs to become exhausted on every CPU core that handles HTTP/HTTPS traffic on the Cloudflare network worldwide." The service was down for 27 minutes. Every server was redundant with every other, and all of them failed together: a shared failure.
- **Netflix's Chaos Monkey** "randomly terminates virtual machine instances and containers that run inside of your production environment", because "Exposing engineers to failures more frequently incentivizes them to build resilient services." It's the habit of testing failovers, run continuously.
- **Google's SRE book** argues that "100% is probably never the right reliability target", partly because it's "more reliability than a service's users want or notice." Instead, teams agree on a target, and the downtime it allows becomes an **error budget**, "a clear, objective metric that determines how unreliable the service is allowed to be". The [nines table](../NUMBERS.md#what-a-nine-is-worth) shows how big each budget is.

## Interview angle

1. "How do you make this service highly available?" Remove single points of failure with redundancy, detect failures automatically, and fail over without a person. Then name the limit: shared failures. *Likely follow-up:* what's a single point of failure here? Anything every request needs that has no spare: the database primary, the load balancer, DNS, one config service.
2. "Two servers at 99.9% each. What's the availability together?" The formula says 99.9999%, if failures are independent and failover is instant and reliable. In the demo, those promises turned 8.3 minutes into 218.2. *Likely follow-up:* so what number would you quote? A range, and the biggest cause; here, shared failures at 178.2 minutes.
3. "What's the difference between MTBF and MTTR, and which would you improve?" Time between failures, and time to repair. Downtime is roughly failures times repair time, so halving either halves it. *Likely follow-up:* which is easier? Usually MTTR: faster detection, automatic failover, quick rollbacks. Failures keep happening, but recovering faster is in your hands.
4. "Your SLA is 99.99%. What does that allow?" 52.6 minutes a year, 4.32 a month. A person can't be paged and fix anything in that time, so recovery must be automatic. *Likely follow-up:* what if your dependencies are each 99.99%? Needing all of them multiplies their availabilities, so with several you're already below your own target.
5. "What's the difference between active-passive and active-active?" Active-passive keeps an idle standby and has a gap on failover. Active-active serves from all servers, so a failure costs only part of the traffic, but each must cope with the extra load, and state must be shared. *Likely follow-up:* with two active servers at 70% load each, what happens when one fails? The survivor gets 140%: active-active needs spare capacity on every server.
6. "Where does most real downtime come from?" Often from changes people make: deploys and config changes, which hit every server at once. That's why the demo's best change was halving shared failures, which saved 84.9 minutes. *Likely follow-up:* how do you reduce them? Canary deploys, gradual rollouts, quick rollback, and separate failure zones.
7. "How fast should failover be?" Faster cuts each gap, but a very short timeout fails over during a brief blip or a garbage-collection pause, which is a false alarm. *Likely follow-up:* what does a false failover cost? A gap you didn't need, and in a database, possibly two primaries ([chapter 10](../10-leader-election/)) or lost writes ([chapter 19](../19-database-replication/)).
8. "How do you know your failover works?" Run it on purpose, regularly, in production: planned switchovers, and tools like Chaos Monkey that kill servers at random. *Likely follow-up:* why in production? Staging rarely has the same data size, traffic and permissions, which is exactly where failovers break.

## Red flags

- **Quoting 1 - (1 - a)^n as the answer** without saying it assumes independent failures and instant, reliable failover.
- **Adding servers to fix downtime** without asking where the downtime comes from. In part 3 a third server saved 9.5 minutes of 218.2.
- **Failover by a person at 3 a.m.** for a target with a few minutes a month of budget.
- **A standby that has never taken traffic.** It's a guess, not a spare.

## Challenges

Build these yourself in the chapter's code, then run `python challenges.py`. Its tests fail until each challenge works, and pass when you've got it.

1. **False alarms:** add `false_alarms_per_year`, health checks that wrongly declare a healthy primary dead and cause a needless failover. Count their cost as a new cause. *Hint:* draw the alarm times with `down_periods` from their own random stream, and in `serve`, before each real failure, handle any alarm that comes first: if the primary is up and a standby is up, switch and add the gap.
2. **Active-active:** add `active_active`, where every server takes an equal share of the traffic, so a failure while k servers serve costs only 1/k of the failover time. *Hint:* this needs every server's failures, not just the primary's. Sort all failure times together, and for each one, count how many other servers are up at that moment.

## Go further

- Google, [Site Reliability Engineering: Embracing Risk](https://sre.google/sre-book/embracing-risk/) and the [availability table](https://sre.google/sre-book/availability-table/).
- Amazon, [RDS Multi-AZ](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.MultiAZSingleStandby.html) and its [FAQ on failover time](https://aws.amazon.com/rds/features/multi-az/).
- GitHub, [October 21 post-incident analysis](https://github.blog/news-insights/company-news/oct21-post-incident-analysis/), 2018.
- Cloudflare, [Details of the Cloudflare outage on July 2, 2019](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/).
- Netflix, [Chaos Monkey](https://github.com/Netflix/chaosmonkey).
