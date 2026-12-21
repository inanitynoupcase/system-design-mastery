# Mock Interview 4 · Design a Key-Value Store

> "Design a distributed key-value store, like Dynamo or Cassandra."

Want to see the strongly consistent version run? [Design 05: a key-value store you can't break](../designs/05-kv-store/) shards keys with a hash ring, replicates each shard with Raft, and runs it through 50 seeded runs of crashes and partitions. A linearizability checker then proves every answer could have come from one plain dict, and catches two classic bugs: stale reads from an old leader, and retried appends applied twice.

## 1. Clarify (5 min)

- **Operations?** *`get(key)` and `put(key, value)`. No transactions across keys.*
- **Size?** *Assume 10 TB of data, values up to 1 MB.*
- **Durability?** *An acknowledged write must survive machine failures.*
- **Consistency or availability?** *Ask. Assume the business prefers "always writable", with eventual consistency, but some keys need strong consistency.*

## 2. Estimate (5 min)

- **Storage:** 10 TB × 3 replicas = **30 TB**. At 2 TB of usable disk per node, about **15 nodes**, before growth headroom.
- **Traffic:** assume 100,000 reads and 20,000 writes per second at peak. Over 15 nodes that's comfortable, if keys spread evenly.

## 3. API and data (5 min)

- `get(key) -> value(s)`, `put(key, value)`
- On each node: a write-ahead log, an in-memory sorted buffer, and immutable sorted files on disk, each with a Bloom filter.

## 4. High-level design (10 min)

```
client -> any node (coordinator) -> the N replicas that own the key on the hash ring
each replica: write-ahead log -> memory table -> sorted files (+ Bloom filter per file)
background: gossip (membership), Merkle-tree repair (anti-entropy)
```

## 5. Deep dives (15 min)

**Partitioning and replication.** ([chapter 03](../03-consistent-hashing/))
Consistent hashing with virtual nodes. For replicas, walk the ring and skip positions owned by a node you already picked, so the 3 copies land on 3 different machines, just as Dynamo describes.

**Durable writes.** ([chapter 11](../11-write-ahead-log/))
Append the write to a log and fsync it before acknowledging. On a crash, replay the log. Know the torn-write case: in the chapter 11 demo, a half-written last record was cut off safely, while damage mid-log stopped start-up instead of deleting 6 good records.

**The storage engine on each node.** ([chapter 27](../27-database-indexes/))
Memory table plus sorted files is an LSM tree. Say why you chose it over a B-tree: keys arrive in random order, and a B-tree must read and rewrite the one page each key belongs to. In the chapter 27 demo, 50,000 random inserts cost a B-tree 34,106 page writes and an LSM tree 1,460. The price is background merging (compaction), slower range scans, and several files to check per read, which is the next point.

**Fast reads that miss.** ([chapter 08](../08-bloom-filter/))
A read may have to check several files on disk. A Bloom filter per file answers "definitely not here" for most of them: in the chapter 08 demo, 23.4 KB ruled out 99% of missing keys with zero false negatives.

**Failure detection.** ([chapter 15](../15-gossip-protocol/))
Gossip heartbeats spread membership through thousands of nodes in a few rounds: 10,000 nodes in 11 rounds in the chapter 15 demo.

**Repairing replicas.** ([chapter 17](../17-merkle-trees/))
Replicas drift after outages. Merkle trees over key ranges find exactly the ranges that differ by exchanging a few dozen hashes.

**Consistency per key.** ([chapter 29](../29-cap-and-quorums/))
Explain read/write quorums: with N replicas, reading from R and writing to W with R + W > N guarantees a read overlaps every write acknowledged before it began. In the chapter 29 demo, 20,000 requests to 3 replicas gave 1,160 stale reads at R=1 W=1 and 0 at R=2 W=2, which paid with 22 refused requests and a p99 read of 58 ms instead of 7. Say that trade-off out loud: it's PACELC, the cost of consistency when nothing is broken. Without the overlap, a read can land on a replica that hasn't caught up, just as with a leader ([chapter 19](../19-database-replication/)): in the chapter 19 demo, 101 of 200 users who reloaded 50 ms after saving saw their old data on a replica. For keys that need a single agreed value (a config, a lock), use a consensus group ([chapter 18](../18-raft-consensus/)).

## 6. Follow-ups you'll get

1. **"Two clients write the same key at the same time on different replicas."** Resolve with last-write-wins (simple, can lose a write) or keep both versions and let the client merge (Dynamo's shopping-cart approach). In the chapter 29 demo, both sides of a network split accepted a write to one cart, and when it healed, last-write-wins dropped one that its client had been told was saved.
2. **"A node is down during a write."** Write to the next healthy node with a hint to hand the data back later, and let Merkle repair catch anything missed.
3. **"How do you add capacity?"** Add nodes to the ring; only about 1/N of keys move, and they stream from many peers at once thanks to virtual nodes.
4. **"Why not Raft for everything?"** Every write would need a majority round trip and a single leader per group. Great for small critical data, expensive for 10 TB of user data.

## 7. Red flags interviewers notice

- No replication, or replicas that can land on the same machine.
- Acknowledging writes before they're durable.
- "Strongly consistent and always available" during partitions, without any trade-off.
- No plan for replicas that drift apart.
