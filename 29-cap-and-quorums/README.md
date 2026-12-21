# 29 · CAP and quorums

> Keep three copies with no leader. See when a read misses a write, what a network split forces you to give up, and what consistency costs when nothing is broken.

![Left: three replicas; a write reached replicas 0 and 1, a read asked 1 and 2, and replica 1 is in both. Right: a network split. With R = 1 and W = 1 both sides answer and one acknowledged write is lost when it heals; with R = 2 and W = 2 the small side refuses and nothing is lost. Below, 20,000 requests: R=1 W=1 had 1,160 stale reads; R=2 W=2 had 0, refused 22 and took 58 ms at p99 instead of 7](../assets/29-cap-and-quorums.svg)

## The problem

Your shop keeps every shopping cart on 3 servers, so losing one server loses nothing. There's no leader: any server can take a write. One afternoon the network between them breaks for 90 seconds. Ada is connected to one side and adds a book. Her partner Ben, on the other side, adds a lamp to the same shared cart.

What should the servers do? If both sides accept the change, the two copies now disagree, and when the network heals one change will win and the other will vanish. If a side refuses, a customer gets an error while every server is running fine.

There's no third option. That's the **CAP theorem**, and this chapter makes you choose on purpose. It also shows a cost that's easy to miss: even when the network is healthy, the safe choice makes requests wait longer.

## How it works

Each key is stored on **N** servers, called **replicas**. A write is sent to all of them, and the client is told "saved" once **W** have it. A read is sent to all of them too, and returns once **R** have answered, using the newest version among those answers. Each write carries a **stamp**, a number that grows with every write, so "newest" means the highest stamp. This rule is called **last write wins**.

**The overlap rule.** If **R + W > N**, any group of R replicas and any group of W replicas share at least one replica. So every read reaches at least one replica that has the latest saved write. A group that large is called a **quorum**. With N = 3, the usual choice is R = 2 and W = 2: a **majority** each time.

If R + W is N or less, a read can ask only replicas the write never reached. It then returns old data, called a **stale read**. Nothing fails or reports an error: it's just an old answer.

**CAP.** A **partition** is a network split: some replicas can't reach others, or can't be reached by some clients. During one, a system can be:

- **Consistent (C):** every read sees the latest saved write. The side of the split with fewer than R or W replicas must refuse requests.
- **Available (A):** every request to a working replica gets an answer. Both sides keep accepting writes, so they drift apart.

The **P** isn't a choice: networks do split. So the real question is which of C or A you keep while it lasts.

**PACELC** adds the rest of the time. In the words of its author: *if there is a partition (P), how does the system trade off availability and consistency (A and C); else (E), when the system is running normally, how does it trade off latency (L) and consistency (C)?* A read that must hear from 2 replicas waits for the second-fastest one. A read that needs only 1 waits for the fastest.

**Catching up.** A replica that was unreachable misses writes. A background job called **anti-entropy** later copies the newest version to every replica. Here that's one method. Real systems compare hashes to find the differences, which is [chapter 17](../17-merkle-trees/).

## The code

All in [quorum.py](quorum.py):

- [`Replica.receive`](quorum.py#L57-L60) keeps every version in stamp order, with its arrival time. [`Replica.get`](quorum.py#L62-L69) walks back from the highest stamp and returns the first copy that has arrived by then ([line 66](quorum.py#L66)). Copies can overtake each other on the network, so the highest stamp wins, not the last arrival.
- [`QuorumStore.write`](quorum.py#L88-L93) sends the write to every reachable replica, not just W of them ([line 91](quorum.py#L91)). The client is told "saved" when the W-th copy arrives ([line 93](quorum.py#L93)).
- [`QuorumStore.read`](quorum.py#L95-L101) uses the first R answers to arrive ([line 98](quorum.py#L98)). Waiting for the R fastest, not R chosen in advance, is what keeps one slow replica from slowing every read.
- [`_arrivals`](quorum.py#L121-L137) refuses the request before anything is sent if fewer than R or W replicas are reachable ([line 136](quorum.py#L136)). That refusal is the C in CAP.
- [`sync`](quorum.py#L103-L119) is anti-entropy. When the two sides of a split both accepted writes, it's where the lower stamp is overwritten.
- [`count_stale`](quorum.py#L140-L155) writes to every possible group of W replicas and reads from every group of R. It counts the reads that miss, with no timing or luck involved.

## Run it

```bash
python demo.py
python -m unittest
```

The demo is a simulation: replicas are objects in one process, time is a number of milliseconds, and each network delay and outage comes from a seeded random generator. Real output:

![Animated recording of python demo.py](../assets/demos/29-cap-and-quorums.svg)

The same output as text:

<!-- demo-output:start -->
```text
SIMULATION: 3 replicas in one process; time and network delays are seeded

[1/3] A write reaches W of 3 replicas, then a read asks R. Every choice of replicas:
      how many reads miss the write?
             R=1       R=2       R=3
      W=1    6 of 9    3 of 9    0 of 3
      W=2    3 of 9    0 of 9    0 of 3
      W=3    0 of 3    0 of 3    0 of 1

[2/3] Network split: client A reaches replica 0, client B the other 2
      R=1 W=1, so R + W <= N
        A saves cart=book         ok, saved
        B saves cart=lamp         ok, saved
        A reads the cart          book
        B reads the cart          lamp
        split heals, all read     lamp
                                  book is gone, though its client was told it was saved
      R=2 W=2, so R + W > N
        A saves cart=book         refused: 1 of 3 replicas reachable, needs 2
        B saves cart=lamp         ok, saved
        A reads the cart          refused: 1 of 3 replicas reachable, needs 2
        B reads the cart          lamp
        split heals, all read     lamp

[3/3] 20,000 requests, 30% writes. Each replica is slow 5% and
      unreachable 2% of the time
                  refused  stale reads  read p99  write p99
      R=1 W=1          0        1,160       7 ms       8 ms
      R=2 W=2         22            0      58 ms      55 ms
      R=1 W=3        364            0       7 ms     191 ms
      R=3 W=1        848            0     190 ms       8 ms

RESULT: R=1 W=1 refused 0 requests, and 1,160 of 14,039 reads (8.3%) missed a saved write.
        R=2 W=2 had 0 stale reads, for 22 refusals and a p99 read of 58 ms instead of 7.
        Consistency costs availability during a split, and latency the rest of the time.
```
<!-- demo-output:end -->

What to notice:

- **Part 1: the zeros are exactly the cells where R + W > 3.** With W = 1 and R = 1, 6 of the 9 ways to choose replicas miss the write. One more replica on either side, and the count drops to 0. This isn't luck or timing. Any 2 of 3 replicas overlap any other 2.
- **Part 2: R=1 W=1 answered every request, and still lost one.** Ada and Ben were both told "saved". After the split healed, the higher stamp won and the book disappeared without an error anywhere. R=2 W=2 refused Ada outright, so nothing anyone was promised was lost.
- **Part 3: stale reads happen with no split at all.** R=1 W=1 returned 1,160 stale reads out of 14,039 just because copies arrive at different times. Every setting with R + W > 3 returned 0.
- **The safe settings pay in two currencies.** R=1 W=3 has fast reads, but one unreachable replica blocks a write: it refused 364 times. R=3 W=1 refused 848 reads and took 190 ms at p99 (the time 99% of requests beat), waiting for the slowest replica. R=2 W=2 is the middle ground: 22 refused, and 58 ms at p99 against 7. That's PACELC: you pay for consistency in latency even when nothing is broken.

## Predict, then run

Change one line in [demo.py](demo.py), write down what you expect, then run it. Each answer quotes the real output, and CI re-runs every experiment, so the answers can't go stale.

1. **`SLOW_CHANCE = 0.0`**: no replica is ever busy. What happens to R=2 W=2's p99 read, and to R=1 W=1's stale reads?
   <details><summary>Answer</summary>

   <!-- predict: SLOW_CHANCE = 0.05 => SLOW_CHANCE = 0.0 -->
   ```text
   R=1 W=1          0          695       6 ms       6 ms
   R=2 W=2         22            0      13 ms      12 ms
   ```
   The p99 read for R=2 W=2 drops from 58 ms to 13. A quorum's latency cost lives in the slow tail: it waits for the second-fastest replica, and that's often a busy one. The stale reads for R=1 W=1 only fall from 1,160 to 695, because copies still arrive a few milliseconds apart.
   </details>

2. **`DOWN_CHANCE = 0.10`**: each replica is unreachable for 10% of requests instead of 2%. Which setting suffers most?
   <details><summary>Answer</summary>

   <!-- predict: DOWN_CHANCE = 0.02 => DOWN_CHANCE = 0.10 -->
   ```text
   R=1 W=1         26        2,098      10 ms      10 ms
   R=2 W=2        560            0     141 ms     154 ms
   R=1 W=3      1,612            0      10 ms     190 ms
   R=3 W=1      3,923            0     190 ms      10 ms
   ```
   R=3 W=1 refused 3,923 reads: needing all 3 replicas means any one outage blocks you. R=2 W=2 can lose any one replica, so it refused 560. R=1 W=1 almost never refuses, but its stale reads nearly doubled to 2,098. Outages push each setting harder in the direction it already leaned.
   </details>

3. **`N = 5`**: two more replicas, and the same R and W. Is the data safer?
   <details><summary>Answer</summary>

   <!-- predict: N = 3 => N = 5 -->
   ```text
   W=2  30 of 50 30 of 100 10 of 100   0 of 50   0 of 10
         R=1 W=1          0        1,274       4 ms       4 ms
         R=2 W=2          0          130       7 ms       7 ms
         R=1 W=3          0          939       4 ms      14 ms
         R=3 W=1          1           36      13 ms       4 ms
   ```
   Safer against losing data, and less consistent. With N = 5, none of these settings has R + W > N any more, so every one of them served stale reads. R=2 W=2 went from 0 to 130. A majority of 5 is 3, so the overlapping choice is now R=3 W=3. Whenever you add replicas, recompute R and W.
   </details>

## Trade-offs

| | R=1 W=1 | R=2 W=2 (majority) | R=1 W=N | R=N W=1 |
|---|---|---|---|---|
| **Stale reads** | Yes, even without a split | Never | Never | Never |
| **During a split** | Both sides answer, then a saved write is lost | The majority side answers, the minority refuses | Writes refused on both sides | Reads refused on both sides |
| **Latency** | Fastest replica | Second-fastest | Slowest replica for writes | Slowest replica for reads |
| **One replica down** | Fine | Fine | Every write refused | Every read refused |
| **Good fit** | Data where old is fine: view counts, recommendations | Most data that must be right | Read-heavy data that rarely changes | Rarely, since writes are usually the cheaper side to slow |

**R + W > N is not the same as "always correct".** It guarantees a read sees writes that were already acknowledged before it began. It doesn't decide between two writes running at the same time: last write wins just keeps the higher stamp. A write that timed out may still have reached some replicas and turn up later. And real clocks disagree, so a stamp from a clock running fast can beat a newer write. When every operation must appear to happen in one order, you need consensus, which is [chapter 18](../18-raft-consensus/) and [Design 05](../designs/05-kv-store/).

**What this chapter leaves out:** sloppy quorums and hinted handoff (writing to a stand-in replica while the right one is down), keeping both versions of a conflict instead of choosing one, real clocks, and replicas in several data centres. For replication with a leader, see [chapter 19](../19-database-replication/).

## How it's done in production

- **Amazon's Dynamo** (2007) is where this design comes from. The paper: "Setting R and W such that R + W > N yields a quorum-like system", and "The common (N,R,W) configuration used by several instances of Dynamo is (3,2,2)." It chose availability: it was built for "an 'always writeable' data store", because "the shopping cart application requires that an 'Add to Cart' operation can never be forgotten or rejected." So it doesn't use last write wins for the cart. It keeps the conflicting versions, tracked with vector clocks, and the application merges them into "a single unified shopping cart".
- **Dynamo bends the overlap rule on purpose.** It uses a "sloppy quorum": "all read and write operations are performed on the first N healthy nodes", which may not be the key's usual replicas. Writes keep working during failures, but R + W > N no longer guarantees overlap.
- **Apache Cassandra** lets you choose per request: ONE ("Only a single replica must respond"), QUORUM ("A majority (n/2 + 1) of the replicas must respond") or ALL. Its docs recommend levels where "W + R > RF", which "guarantees that the quorums will overlap and the write will be visible to the read." Conflicts follow "last write wins", with every write timestamped.
- **Amazon DynamoDB** reads are eventually consistent by default and "might not reflect the results of a recently completed write operation". Set `ConsistentRead` to true for "the most up-to-date data". The price is spelled out: "Eventually consistent reads are half the cost of strongly consistent reads", and global secondary indexes only offer eventually consistent reads.
- **How stale is "eventually"?** Bailis and others measured it in 2012 and found that eventually consistent systems "frequently return consistent data within tens of milliseconds while offering significant latency benefits". That's part 3 of the demo: only some reads were stale, and those that were had usually just missed a fresh write.
- **CAP's own author** later wrote that "The '2 of 3' formulation was always misleading", and that "because partitions are rare, there is little reason to forfeit C or A when the system is not partitioned."

## Interview angle

1. "What does R + W > N give you?" Every read group overlaps every write group in at least one replica, so a read sees any write that was acknowledged before it began. In part 1 the stale count was 0 in exactly those cells. *Likely follow-up:* is that linearizable? Not by itself. Concurrent writes, writes that time out after landing on some replicas, and clock skew all break it.
2. "Explain the CAP theorem." When the network splits, a replicated system must either refuse some requests (keep consistency) or answer them and risk disagreeing (keep availability). *Likely follow-up:* why not pick C and A? Partitions aren't optional. "CA" only describes a system that never splits, such as one machine.
3. "Your cart service must never lose an add-to-cart. What do you choose during a partition?" Availability, but not with last write wins: in part 2 that lost Ada's book. Keep both versions and merge them, as Dynamo does. *Likely follow-up:* what about removing an item? A plain merge of two carts can bring a deleted item back, so removes have to be recorded as well.
4. "What is PACELC?" CAP only covers partitions. Without one, you still trade latency against consistency. In part 3, R=2 W=2 took 58 ms at p99 against 7 for R=1 W=1. *Likely follow-up:* where does that latency come from? Waiting for the second-fastest replica, which is often a slow one: with no slow replicas, it fell to 13 ms.
5. "A read-heavy service: how would you set R and W?" R = 1, W = N gives the fastest reads and still overlaps. *Likely follow-up:* what's the catch? One unreachable replica blocks every write: it refused 364 in the demo. A majority for both is usually safer.
6. "You add two replicas to go from 3 to 5. What else must change?" R and W: with R=2 W=2 and N=5 they no longer overlap, and stale reads went from 0 to 130. *Likely follow-up:* what's the majority now? 3, so R=3 W=3, which survives 2 replicas down.
7. "How does a replica that missed writes catch up?" Read repair (a read that sees an old copy sends the new one back), hinted handoff (another node keeps the write and passes it on later), and anti-entropy in the background, often with Merkle trees ([chapter 17](../17-merkle-trees/)). *Likely follow-up:* which of these fixes data that's never read? Only anti-entropy.
8. "How is this different from a leader with replicas, or from Raft?" No leader means no failover and no single bottleneck, but also nobody to put concurrent writes in order. Raft ([chapter 18](../18-raft-consensus/)) uses majorities too, and puts every write in one log first. *Likely follow-up:* when do you need that? When two writers can race on the same key and both outcomes can't be right, like a username or a balance.

## Red flags

- **"We'll pick consistency and availability, and skip partition tolerance."** A network that never splits doesn't exist. Say what the system does when it does.
- **Calling R + W > N "strong consistency" with no caveats.** Mention concurrent writes, clock skew and sloppy quorums, or an interviewer will.
- **Last write wins for data where every write counts:** carts, counters, account balances. In part 2 a saved write vanished without any error.
- **W = N "for safety".** One replica down and every write fails. Majorities survive a failure and still overlap.

## Challenges

Build these yourself in the chapter's code, then run `python challenges.py`. Its tests fail until each challenge works, and pass when you've got it.

1. **Read repair:** add `repair=True` to `read`, so a replica among the R that answered with an old version gets the newest one. *Hint:* keep the list of answers next to the replicas they came from. Send the newest version to the ones that are older, arriving at the read's finish time.
2. **Read your own writes:** add `at_least=stamp` to `read`, so a client never sees its own write disappear, even at R=1 W=1. *Hint:* if the first R answers are too old, keep taking answers in arrival order. Return the first that's new enough, at its arrival time, and raise `Unavailable` if none is. [Chapter 19](../19-database-replication/) does the same with a primary and an LSN.

## Go further

- DeCandia and others, [Dynamo: Amazon's Highly Available Key-value Store](https://www.allthingsdistributed.com/files/amazon-dynamo-sosp2007.pdf), 2007: N, R and W, sloppy quorums and the shopping cart.
- Apache Cassandra, [Dynamo](https://cassandra.apache.org/doc/latest/cassandra/architecture/dynamo.html): tunable consistency levels, and why W + R > RF.
- Amazon DynamoDB, [Read consistency](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/HowItWorks.ReadConsistency.html).
- Eric Brewer, [CAP Twelve Years Later: How the "Rules" Have Changed](https://www.infoq.com/articles/cap-twelve-years-later-how-the-rules-have-changed/), 2012.
- Daniel Abadi, [Consistency Tradeoffs in Modern Distributed Database System Design](https://www.cs.umd.edu/~abadi/papers/abadi-pacelc.pdf), 2012: PACELC.
- Bailis and others, [Probabilistically Bounded Staleness for Practical Partial Quorums](https://arxiv.org/abs/1204.6082), 2012.
