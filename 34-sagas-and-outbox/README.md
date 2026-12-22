# 34 · Sagas & the Outbox

> Keep several services consistent with no transaction across them: write the event in the same local transaction as the data, and undo a half-finished checkout step by step. Then see what a saga still can't give you.

![Saving an order and telling shipping, with a crash between two separate writes 1% of the time over 5,000 orders: committing then publishing left 47 orders never shipped; publishing then committing shipped 47 orders that were never saved; an outbox, written in the same local transaction as the order and published by a relay, lost 0 and sent 49 repeats that shipping ignored. A checkout saga runs create order, reserve stock, charge card and confirm, each with an undo. Without undo, 258 lamps vanished and 758 orders stayed pending; with undo, 0 and 0. With 50 checkouts at once, 6 customers who could pay were refused while 6 lamps ended up unsold](../assets/34-sagas-and-outbox.svg)

## The problem

A checkout touches three services: orders, stock and payments. Each owns its own database, and that's the point of splitting them. But it means no single transaction covers "take a lamp, charge the card, confirm the order". If the card is declined after the lamp was taken, who puts the lamp back?

Even one service has the problem. The order service saves an order, then publishes "order placed" so shipping hears about it. Those are two writes to two systems. If the process crashes between them, you either have an order nobody ships or a shipment for an order that doesn't exist.

Two patterns solve these: the **outbox** for the second problem, the **saga** for the first.

## How it works

**The dual write.** Writing to a database and to a queue, with no transaction across both, is a **dual write**. Whichever you do first, a crash between them keeps one and loses the other. No ordering fixes it.

**The outbox** turns two writes into one. The service writes the order and the event into its *own* database, in the *same* local transaction: the event goes into an **outbox** table. Either both are saved or neither is. A separate **relay** then reads the outbox, publishes each event to the queue, and deletes it.

The relay can crash after publishing but before deleting, so it will sometimes publish an event twice. That's fine as long as the consumer is **idempotent**: it remembers which events it has handled, and a repeat does nothing. The outbox trades "lost or invented" for "occasionally repeated", and repeats are easy to ignore.

**The saga** replaces one big transaction with a sequence of local ones. Each step commits in its own service, and each has a **compensation**: a new step that undoes its effect. A refund undoes a charge, putting the lamp back undoes a reservation. If a step fails, the saga runs the compensations of the finished steps, newest first.

A compensation is not a rollback: the charge really happened, and the refund is a second, visible event. And a saga has no **isolation**. Between a step and its compensation, everyone else can see the half-finished state.

## The code

All in [saga.py](saga.py):

- [`Orders.place`](saga.py#L74-L87) saves an order three ways. With the outbox, the event is written in the same transaction ([line 78](saga.py#L78)). The two dual writes each have a crash point between the writes: publishing first can announce an order that's never saved ([line 82](saga.py#L82)); committing first can save one nobody hears about ([line 86](saga.py#L86)).
- [`Orders.relay`](saga.py#L89-L94) publishes each outbox row, then deletes it. A crash between the two ([line 93](saga.py#L93)) publishes it again next time, and [`Shipping.drain`](saga.py#L114-L120) ignores the repeat ([line 117](saga.py#L117)).
- [`saga`](saga.py#L135-L153) runs steps in order and, on a failure, compensates the finished ones in reverse ([line 147](saga.py#L147)). It yields after every step, so many sagas can run interleaved, and a slow step waits several turns ([line 143](saga.py#L143)) while others see what it holds.
- [`checkout`](saga.py#L174-L187) builds the four steps, each with its undo. Every service's database is [chapter 28](../28-transactions-and-isolation/)'s, and the queue is [chapter 06](../06-message-queue/)'s, both imported rather than copied.

## Run it

```bash
python demo.py
python -m unittest
```

The demo is a simulation: every service, database and queue lives in one process. Crashes are simulated by raising an exception at named points, chosen by a seeded random generator, so every run prints the same numbers. Real output:

![Animated recording of python demo.py](../assets/demos/34-sagas-and-outbox.svg)

The same output as text:

<!-- demo-output:start -->
```text
SIMULATION: services, databases and a queue in one process; crashes are simulated

[1/3] 5,000 orders saved and announced to shipping; each crash point kills the process 1%
      of the time
                              orders saved   never shipped   shipped, no order   repeats ignored
      commit, then publish           5,000              47                   0                 0
      publish, then commit           4,953               0                  47                 0
      outbox                         5,000               0                   0                49

[2/3] 2,000 checkouts for 1,500 lamps, one at a time; 20% of cards are declined
                      confirmed   no stock   declined   units lost   stuck pending
      with undo           1,500        185        315            0               0
      without undo        1,242        500        258          258             758

[3/3] 1,649 lamps: exactly one for every customer who can pay. The bank takes 10 turns to answer
      one at a time  sold 1,649, unsold   0, customers who could pay but were refused   0
      50 at once     sold 1,643, unsold   6, customers who could pay but were refused   6

RESULT: committing then publishing lost 47 orders to a crash; the outbox lost 0.
        Without undo, 258 lamps vanished and 758 orders stayed pending; with undo, 0 and 0.
        Running at once, 6 customers who could pay were told no while 6 lamps ended up unsold.
```
<!-- demo-output:end -->

What to notice:

- **Part 1: the two dual writes fail in opposite ways.** Committing first left 47 orders that shipping never heard about. Publishing first sent shipping 47 orders that were never saved. Same crash rate, same count, opposite damage.
- **The outbox lost nothing and invented nothing.** It did publish 49 events twice, when the relay crashed after publishing, and shipping ignored all 49 repeats.
- **Part 2: without undo, every failure leaves a mess.** 258 lamps were reserved by checkouts whose card was declined and never released, so the shop turned away 500 customers for lack of stock, against 185 with undo. 758 orders stayed pending forever. With undo, the books balance: 0 and 0.
- **Part 3: a saga is not a transaction.** With exactly one lamp per customer who can pay, running checkouts one at a time sold all 1,649. Running 50 at once, while the bank took its time, 6 paying customers were told "sold out" because lamps were held by checkouts that were about to be declined. Those lamps came back too late to sell, and 6 went unsold.

## Predict, then run

Change one line in [demo.py](demo.py), write down what you expect, then run it. Each answer quotes the real output, and CI re-runs every experiment, so the answers can't go stale.

1. **`CRASH = 0.05`**: crashes five times as often. Does the outbox start losing orders?
   <details><summary>Answer</summary>

   <!-- predict: CRASH = 0.01 => CRASH = 0.05 -->
   ```text
   commit, then publish           5,000             259                   0                 0
   outbox                         5,000               0                   0               277
   ```
   No. The dual write lost 259, and the outbox still lost 0. More crashes only mean more repeats (277), which an idempotent consumer ignores. The outbox's guarantee doesn't depend on how often you crash.
   </details>

2. **`BROKE = 0.5`**: half the cards are declined. What does skipping compensation cost now?
   <details><summary>Answer</summary>

   <!-- predict: BROKE = 0.2 => BROKE = 0.5 -->
   ```text
   without undo          772        500        728          728           1,228
   50 at once     sold 1,009, unsold  13, customers who could pay but were refused  13
   ```
   728 lamps vanished, one for every declined card that had already reserved one. And part 3's anomaly doubled to 13: more doomed checkouts means more lamps held by someone who won't keep them.
   </details>

3. **`BANK_WAIT = 0`**: the bank answers at once. What happens to part 3?
   <details><summary>Answer</summary>

   <!-- predict: BANK_WAIT = 10 => BANK_WAIT = 0 -->
   ```text
   50 at once     sold 1,648, unsold   1, customers who could pay but were refused   1
   ```
   Down to 1. The damage from missing isolation grows with how long a saga holds something it might give back. Short sagas, and putting the step most likely to fail first, keep that window small.
   </details>

## Trade-offs

| | Dual write | Outbox and relay |
|---|---|---|
| **After a crash** | Lost events or invented ones | Neither; some events published twice |
| **Consumers** | Can be naive, and still get wrong data | Must be idempotent |
| **Delay** | Event sent at once | Event sent when the relay next runs |
| **Extra parts** | None | An outbox table and a relay process |

| | One database transaction | Saga |
|---|---|---|
| **Scope** | One database | Many services, each with its own |
| **On failure** | Rollback: nothing ever happened | Compensations: a refund after a charge |
| **Isolation** | Others never see half-done work | Others see every step as it commits |
| **What you write** | Nothing extra | An undo for every step, and code that copes with half-done states |

**Use them only when you must.** If the data can live in one database, one transaction is simpler and stronger. Sagas and outboxes are what you pay for splitting data across services.

**What this chapter leaves out:** choreography, where each service reacts to the previous one's events instead of a coordinator calling them all; making the coordinator itself survive a crash (challenge 2); reading the outbox from the database's change log instead of polling it, which is what Debezium does; and countermeasures for missing isolation, such as marking records as pending so other sagas treat them carefully.

## How it's done in production

- **microservices.io** describes the saga as "a reliably coordinated sequence of local transactions", where "the changes made by the completed steps are undone by compensating transactions." It names two styles: in **choreography** "each local transaction publishes domain events that trigger local transactions in other services"; in **orchestration** "an orchestrator (object) tells the participants what local transactions to execute". This chapter's `saga` function is an orchestrator.
- **The same site's outbox pattern** says to "store the message in the database as part of the transaction that updates the business entities", and warns: "The Message relay might publish a message more than once." So "a message consumer must be idempotent, perhaps by tracking the IDs of the messages that it has already processed", which is what `Shipping` does.
- **AWS's prescriptive guidance** says the outbox "resolves the dual write operations issue that occurs in distributed systems", where "A failure in one of these operations might result in inconsistent data."
- **Microsoft's Azure architecture guide** is blunt about isolation: "there's no built-in isolation across services." It lists the anomalies, such as **dirty reads**, "When a saga or transaction reads data that another saga has modified". Part 3 is one. It suggests countermeasures like a **semantic lock**, and a **pivot transaction**, "the point of no return in the saga", after which steps only retry and never undo.
- **Debezium** implements the outbox with change data capture: it captures changes to the outbox table and its event router works "by routing change events from an outbox table" to the topics consumers read, instead of a relay that polls the table.

## Interview angle

1. "An order service writes to its database and publishes to Kafka. What can go wrong?" A crash between the two keeps one write and loses the other: in the demo, committing first lost 47 of 5,000 orders at a 1% crash rate. *Likely follow-up:* what about publishing first? Then you announce orders that were never saved: 47 again, the opposite mistake.
2. "What's the transactional outbox?" Write the event into an outbox table in the same local transaction as the data, then let a relay publish it. *Likely follow-up:* what does it cost? Consumers see some events twice (49 in the demo) and must be idempotent, and events arrive a little later.
3. "How do you make a consumer idempotent?" Record each handled event's ID, ideally in the same transaction as the effect, and skip IDs you've seen. *Likely follow-up:* why the same transaction? Otherwise a crash between the effect and the record makes the next delivery repeat the effect.
4. "What's a saga?" A sequence of local transactions, one per service, each with a compensation that undoes it if a later step fails. *Likely follow-up:* is a compensation a rollback? No: the charge happened and the customer may see it; the refund is a new event.
5. "Orchestration or choreography?" Orchestration puts the steps in one coordinator, easy to follow and change. Choreography has each service react to the previous one's events, with no central piece, but the flow is spread across services. *Likely follow-up:* which for checkout? Orchestration: it has a clear order and compensations that must run in reverse.
6. "What can go wrong with a saga that can't with a transaction?" Others see half-finished state. In the demo, 6 paying customers were refused while lamps were held by checkouts about to be declined, and 6 lamps went unsold. *Likely follow-up:* how do you limit it? Keep sagas short, put the step most likely to fail early, and mark held items as pending so readers can treat them differently.
7. "A compensation fails. Now what?" Retry it, since it must succeed eventually; that's why compensations should be idempotent. If it keeps failing, alert a human. *Likely follow-up:* how do you avoid needing it? Order steps so the ones that can't be undone, like sending an email or shipping, come after the last step that can fail.
8. "Why not a distributed transaction across all services?" Two-phase commit makes every participant hold its changes until all agree, so one slow or failed participant blocks the others, and every database and queue involved has to support it. *Likely follow-up:* when is it worth it? Inside one system that supports it, with few participants; across independent services, sagas are the usual choice.

## Red flags

- **"Save to the database, then publish the event"** with nothing in between. A crash loses the event, here 47 of 5,000.
- **A consumer that assumes each event arrives once.** The outbox sent 49 repeats; a naive consumer ships 49 lamps twice.
- **A saga step with no compensation.** Without undo, 258 lamps vanished and 758 orders stayed pending.
- **Treating a saga like a transaction.** Its steps are visible as they happen: 6 paying customers were refused for stock that came back.

## Challenges

Build these yourself in the chapter's code, then run `python challenges.py`. Its tests fail until each challenge works, and pass when you've got it.

1. **Retry before giving up:** give `saga` a `retries` argument. A step that raises `ConnectionError`, a network blip rather than a business refusal, runs again up to that many times, and only then is the saga undone. *Hint:* wrap `step.action()` in a loop; when retries run out, raise `StepFailed` so the existing undo code takes over.
2. **Recover after the coordinator crashes:** give `saga` a `log` list that records each finished step, and write `recover(steps, log)` to undo the logged steps newest first. *Hint:* append to the log right after a step succeeds; `recover` looks each name up in the steps and calls its `compensate`.

## Go further

- Chris Richardson, [Saga pattern](https://microservices.io/patterns/data/saga.html) and [Transactional outbox](https://microservices.io/patterns/data/transactional-outbox.html).
- Microsoft, [Saga distributed transactions pattern](https://learn.microsoft.com/en-us/azure/architecture/patterns/saga).
- AWS Prescriptive Guidance, [Transactional outbox pattern](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html).
- Debezium, [Outbox event router](https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html).
