# 35 · REST vs gRPC

> Encode the same orders as JSON and as Protocol Buffers, change the schema under an old reader, and send 100 calls over HTTP/1.1 and HTTP/2. The real differences are the encoding, the contract and the connection, and each has a cost.

![The same field as JSON, quote total_cents quote colon 12345, takes 19 bytes; as a protobuf-style binary field, field 3 then 12345, it takes 3 bytes. An average order was 119.4 bytes as JSON and 59.9 as binary; compressed in bulk, 14,081 against 12,886 bytes for 1,000 orders. When a newer writer changes the schema, an old reader asking for total_cents gets: after adding a field, the right value both ways; after a rename, JSON finds it missing and binary gets the right value; after reusing a field number, JSON finds it missing and binary gets a wrong value with no error; after changing its type, JSON gets a wrong type and binary refuses. A page making 100 calls with a 50 millisecond round trip finished in 1.19 seconds over 6 HTTP/1.1 connections and 0.08 seconds over one HTTP/2 connection; when the first call took 1 second, 1.35 and 1.05 seconds](../assets/35-rest-vs-grpc.svg)

## The problem

"Should our services talk REST or gRPC?" usually gets answered with "gRPC is faster". Faster at what, and by how much? And what do you give up?

REST and gRPC aren't one decision. They bundle three separate choices:

1. **How a message is encoded:** JSON text, or a compact binary format.
2. **How both sides agree on its shape:** a field name in every message, or a shared schema with numbered fields.
3. **How calls travel:** HTTP/1.1, where a connection carries one call at a time, or HTTP/2, where one connection carries many at once.

This chapter measures each one separately, so you can say which one actually matters for your system.

## How it works

**REST** here means the common style: resources at URLs, JSON bodies, usually over HTTP/1.1. JSON is text, and every message repeats its field names: `"total_cents":12345` is 19 bytes.

**gRPC** sends **Protocol Buffers** over HTTP/2. A protobuf message has a **schema**, a `.proto` file both sides compile in, that gives every field a number. On the wire, each value is preceded by a **tag**: the field number and a **wire type** packed into one byte or so. Whole numbers are **varints**: 7 bits per byte, with the top bit meaning "more follows", so small numbers take one byte. The same total is 3 bytes: `18 b9 60`.

Numbers instead of names change what's safe. You can rename a field freely, since the name never travels. But a reader decodes field 3 as whatever *its* schema says field 3 is. If someone deletes a field and later reuses its number for something else, old readers read the new value with the old meaning, and nothing errors.

**HTTP/1.1** carries one request at a time per connection, so a client opens a pool of connections and queues calls for the next free one. A slow call blocks everything queued behind it on its connection: **head-of-line blocking**. **HTTP/2** gives each call its own **stream** on one connection, all in flight at once: **multiplexing**.

None of these are tied together. You can send JSON over HTTP/2, or protobuf over HTTP/1.1. The demo measures each choice on its own.

## The code

All in [wire.py](wire.py):

- [`encode_varint`](wire.py#L36-L44) writes 7 bits per byte. Negative numbers become 64-bit two's complement ([line 38](wire.py#L38)), so they always take 10 bytes; challenge 1 fixes that.
- [`encode`](wire.py#L60-L71) writes a tag and a value per field. No field name is ever sent ([line 65](wire.py#L65)).
- [`decode`](wire.py#L74-L103) reads tags and values. A field number it doesn't know is skipped, because the wire type says how long it is ([line 92](wire.py#L92)). A known number with the wrong wire type is refused ([line 95](wire.py#L95)), but a known number with the *right* type is accepted whatever it means.
- [`from_json`](wire.py#L110-L112) matches fields by name instead ([line 112](wire.py#L112)).
- [`page_load`](wire.py#L115-L133) times many calls. Multiplexed, every call takes one round trip plus its work ([line 126](wire.py#L126)); on a pool, each call waits for the first connection to come free ([line 130](wire.py#L130)).

## Run it

```bash
python demo.py
python -m unittest
```

The demo is a simulation: orders and timings come from a seeded random generator, so every run prints the same numbers. Sizes are real byte counts. Times come from `page_load`'s model of connections, not from a real network, and the model leaves out connection setup, bandwidth and packet loss. Real output:

![Animated recording of python demo.py](../assets/demos/35-rest-vs-grpc.svg)

The same output as text:

<!-- demo-output:start -->
```text
SIMULATION: generated orders and a model of connections; sizes are real byte counts

[1/3] 1,000 orders, the same data encoded two ways
               bytes each    zlib, each    all, bytes     all, zlib
      JSON          119.4         108.2       119,421        14,081
      binary         59.9          67.1        59,854        12,886

[2/3] A newer writer changes the schema. What does an old reader get for total_cents?
      change                          JSON (by name)                binary (by number)
      add a field                     right value                   right value
      rename a field                  missing: reader can tell      right value
      delete one, reuse its number    missing: reader can tell      WRONG VALUE, no error
      change a field's type           wrong type: reader can tell   error: reader refuses

[3/3] A page makes 100 calls; round trip 50 ms, 10 to 30 ms of work each
                                       page done   median call
      all calls fast
        HTTP/1.1, 6 connections          1.19 s        0.63 s
        HTTP/2, 1 connection             0.08 s        0.07 s
      first call takes 1 s
        HTTP/1.1, 6 connections          1.35 s        0.74 s
        HTTP/2, 1 connection             1.05 s        0.07 s

RESULT: binary orders were 50% the size of JSON. Reusing a field number gave the
        binary reader a wrong value with no error. 100 calls took 1.19 s over 6 connections
        and 0.08 s multiplexed.
```
<!-- demo-output:end -->

What to notice:

- **Part 1: binary is half the size, until you compress.** An order was 119.4 bytes as JSON and 59.9 as binary. Compressed one by one, JSON fell to 108.2 and binary *grew* to 67.1: compression adds a few bytes of overhead that tiny messages can't win back. Compressed as one batch, it was 14,081 against 12,886, much closer. Field names repeat, and compression is good at repeats.
- **Part 2: each format fails differently.** Renaming a field breaks JSON readers but not binary ones. Reusing a field number gives the binary reader a wrong value and no error, the worst outcome on the table, while JSON just reports the field missing.
- **Part 3: the connection matters more than the encoding.** 100 calls took 1.19 s over 6 one-at-a-time connections and 0.08 s multiplexed. That gap comes from queueing for connections, not from bytes.
- **A slow call hurts both, differently.** With one 1 s call, the page took 1.35 s and 1.05 s. But the median call stayed at 0.07 s multiplexed and grew to 0.74 s on the pool, where calls queued behind it.

## Predict, then run

Change one line in [demo.py](demo.py), write down what you expect, then run it. Each answer quotes the real output, and CI re-runs every experiment, so the answers can't go stale.

1. **`CONNECTIONS = 50`**: a much bigger HTTP/1.1 pool. Does it catch up with HTTP/2?
   <details><summary>Answer</summary>

   <!-- predict: CONNECTIONS = 6 => CONNECTIONS = 50 -->
   ```text
   HTTP/1.1, 50 connections         0.16 s        0.10 s
   HTTP/2, 1 connection             0.08 s        0.07 s
   ```
   Mostly: 0.16 s against 0.08 s. Enough connections remove most of the queueing. But every real connection costs a handshake, memory on both ends and a share of the server's limits, which this model leaves out. Multiplexing gets the same effect from one.
   </details>

2. **`RTT = 0.005`**: both ends in one data center, 5 ms apart. Does HTTP/2 still matter?
   <details><summary>Answer</summary>

   <!-- predict: RTT = 0.050 => RTT = 0.005 -->
   ```text
   HTTP/1.1, 6 connections          0.42 s        0.23 s
   HTTP/2, 1 connection             0.03 s        0.02 s
   ```
   Yes, still 0.42 s against 0.03 s, because the pool now waits on the work itself: 100 calls of 10 to 30 ms, 6 at a time. Short round trips shrink the cost of each wait, not the number of waits.
   </details>

3. **`SLOW = 3.0`**: the slow call takes 3 s. Which protocol does it hurt more?
   <details><summary>Answer</summary>

   <!-- predict: SLOW = 1.0 => SLOW = 3.0 -->
   ```text
   HTTP/1.1, 6 connections          3.05 s        0.74 s
   HTTP/2, 1 connection             3.05 s        0.07 s
   ```
   The page waits 3.05 s either way, since it needs every call. But on HTTP/2 the other 99 calls finish as if nothing happened (median 0.07 s), while on the pool they queue behind it (0.74 s). If your page can show partial results, that difference is what users see.
   </details>

## Trade-offs

| | REST (JSON over HTTP/1.1, typically) | gRPC (protobuf over HTTP/2) |
|---|---|---|
| **Message size** | Field names in every message: 119.4 bytes | Numbers and varints: 59.9 bytes |
| **Readable by a human** | Yes: curl it, read it | No: needs the schema to decode |
| **Contract** | Optional (OpenAPI), often by convention | Required: a `.proto` file both sides compile |
| **Renaming a field** | Breaks old readers | Safe: names never travel |
| **Reusing a field number** | Not applicable | Silent wrong values unless numbers are reserved |
| **Many calls at once** | Pool of connections, head-of-line blocking | Streams on one connection |
| **Streaming** | Request and response; streaming needs extra conventions | Client, server and two-way streams built in |
| **Generic HTTP tools** | curl, browser tools and HTTP caches read it as is | Need the schema to show what's inside |

**A common split:** REST for public APIs, where readability, browsers and HTTP caching ([chapter 21](../21-cdn-edge-caching/)) matter. gRPC between your own services, where both sides share the schema, calls are many, and streaming helps.

**What this chapter leaves out:** connection setup and TLS handshakes; HTTP/3; deadlines and cancellation, which gRPC builds in ([chapter 33](../33-overload-and-load-shedding/)); GraphQL; and that real protobuf keeps unknown fields when it parses, where this decoder just skips them.

## How it's done in production

- **gRPC's** introduction: "By default, gRPC uses Protocol Buffers, Google's mature open source mechanism for serializing structured data". Its protocol document describes "an implementation of gRPC carried over HTTP2 framing".
- **gRPC streams.** It lets you "define four kinds of service method": unary, server streaming, client streaming and "Bidirectional streaming RPCs where both sides send a sequence of messages using a read-write stream."
- **The protobuf encoding guide** builds each tag "via the formula `(field_number << 3) | wire_type`", as `encode` does. Its worked example is a field 1 holding 150, which encodes as `08 96 01`; the tests check that exact output. For negative `intN` values, "all ten bytes must be used", and "`sintN` uses the "ZigZag" encoding instead of two's complement to encode negative integers." That's challenge 1.
- **The proto3 guide** says field numbers "cannot be changed once your message type is in use", and when you delete a field, "you must reserve the deleted field number". Its reason is part 2: "Reusing a field number makes decoding wire-format messages ambiguous", which can lead to "Data corruption".
- **HTTP/2's RFC 9113** explains the motivation: "HTTP/1.0 and HTTP/1.1 clients use multiple connections to a server to make concurrent requests", and HTTP/1.1 pipelining "still suffers from application-layer head-of-line blocking". HTTP/2 "allows interleaving of messages on the same connection". A server limits streams with `SETTINGS_MAX_CONCURRENT_STREAMS`: "the maximum number of concurrent streams that the sender will allow." That's challenge 2.

## Interview angle

1. "REST or gRPC for communication between our services?" Separate the three choices: encoding, contract, transport. Between your own services, gRPC's schema and multiplexing usually win; for a public API, REST's readability and HTTP tooling usually win. *Likely follow-up:* how much smaller is protobuf? Here 59.9 bytes against 119.4, but much closer once compressed in batches: 12,886 against 14,081.
2. "Why is protobuf smaller than JSON?" Fields are numbers in a one-byte tag, not names repeated in every message, and whole numbers are varints. *Likely follow-up:* when doesn't it matter? When messages are big and compressed, or when time goes to queueing and work rather than bytes.
3. "How do you change a protobuf schema safely?" Add fields with new numbers; old readers skip them. Never change or reuse a number; reserve deleted ones. *Likely follow-up:* what goes wrong if you reuse one? Old readers decode the new value with the old meaning, with no error: in the demo, a discount was read as the order total.
4. "How do you evolve a JSON API safely?" Add fields, never rename or remove them in place; readers must ignore fields they don't know. For bigger changes, version the API. *Likely follow-up:* why is renaming worse in JSON than protobuf? JSON matches by name, so the old reader finds the field missing; protobuf matches by number.
5. "What does HTTP/2 change for an API client?" One connection carries many calls at once, each on its own stream, so calls stop queueing for connections. *Likely follow-up:* numbers? 100 calls took 1.19 s over 6 HTTP/1.1 connections and 0.08 s multiplexed.
6. "What is head-of-line blocking?" Calls queued behind a slow one on the same connection have to wait for it. With one 3 s call, the median call took 0.74 s on the pool and 0.07 s multiplexed. *Likely follow-up:* does HTTP/2 remove it completely? Between calls, yes. But its streams still share one TCP connection, which this chapter's model leaves out, so trouble on that connection reaches every stream.
7. "When would you choose streaming RPCs?" When one side sends a sequence over time: live updates, uploads in chunks, a chat. One long stream replaces repeated polling. *Likely follow-up:* what's the catch? Long-lived streams pin a client to one server, which complicates load balancing ([chapter 04](../04-load-balancer/)).
8. "When would you still pick JSON between your own services?" When call rates are modest, debugging by reading messages matters, or teams don't share a build step for schemas. The size gap mostly closes with batch compression: 14,081 against 12,886 bytes for 1,000 orders. *Likely follow-up:* what would change your mind? Many small calls, a need for streaming, or contracts between teams that must not break silently, where a compiled schema catches mistakes early.

## Red flags

- **"gRPC is faster" with no numbers.** Here the encoding halved the bytes, but the connection model changed the time 15-fold.
- **Reusing a protobuf field number.** The old reader got a wrong value with no error.
- **Renaming a JSON field in place.** Every old reader finds it missing.
- **One HTTP/1.1 connection per service, called in a loop.** Each call waits for the one before it.

## Challenges

Build these yourself in the chapter's code, then run `python challenges.py`. Its tests fail until each challenge works, and pass when you've got it.

1. **Small negative numbers:** add a `"sint"` field type that uses ZigZag encoding, so -1 takes 1 byte instead of 10. *Hint:* map `n` to `2 * n` when it's 0 or more and to `-2 * n - 1` when it's negative, then write that as a varint; decoding reverses it, depending on whether the number is even.
2. **A limit on streams:** give `page_load` a `max_streams` argument. Multiplexed with a limit, at most that many calls are in flight, and the rest wait. *Hint:* streams under a limit behave exactly like the pool of connections the function already models.

## Go further

- Protocol Buffers, [Encoding](https://protobuf.dev/programming-guides/encoding/) and the [proto3 language guide](https://protobuf.dev/programming-guides/proto3/).
- gRPC, [Introduction](https://grpc.io/docs/what-is-grpc/introduction/), [Core concepts](https://grpc.io/docs/what-is-grpc/core-concepts/) and [gRPC over HTTP2](https://github.com/grpc/grpc/blob/master/doc/PROTOCOL-HTTP2.md).
- [RFC 9113](https://www.rfc-editor.org/rfc/rfc9113): HTTP/2.
