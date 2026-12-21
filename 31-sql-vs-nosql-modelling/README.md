# 31 · SQL vs NoSQL data modelling

> Store one shop as tables and as documents, run the same work on both, and count every read and write. Each model is cheap exactly where the other is expensive.

![The same shop two ways. As tables, showing an order joins 4 tables and reads 8 rows; as a document it reads 1. Renaming a customer is 1 write as tables and 23.1 as documents, one per order holding a copy of the name. A question nobody planned for, who bought product 7, reads 610 rows through an index as tables and scans 21,000 documents](../assets/31-sql-vs-nosql-modelling.svg)

## The problem

You're building a shop: customers, products and orders. Someone on the team says "let's use a NoSQL database, it scales". Someone else says "we need SQL, our data is relational". Both are thinking of a product, and both miss the real question.

The real question is how you lay out the data, which is called **data modelling**. Lay it out one way and showing an order is one read; lay it out the other way and renaming a customer is one write. You can't have both for free. And the question you didn't think of on day one, such as "which customers bought this product?", may cost almost nothing or a read of every order you've ever taken.

This chapter builds both layouts on the same counter, so you can see the bill for each.

## How it works

**The relational model** (what SQL databases are built for) stores each fact once. A customer's name lives in one row of a `customers` table, and a product's name in one row of `products`. An order refers to them by ID. Storing each fact once is called **normalized** data.

To show an order, the database **joins** tables at query time: it finds the order, then its customer, its order lines, and the product on each line. Here that's 4 tables. In return, any change is one write, and you can ask new questions later: add an **index** (a lookup from a value to the rows that have it) and the question is cheap.

**The document model** (MongoDB, DynamoDB and other NoSQL stores) stores what one screen needs together. An order document holds the customer's name and each product's name and price, copied in. Copying facts to where they're read is called **denormalized** data.

Showing an order is one read. But every copy is a promise: when the customer changes their name, every order holding it must be rewritten. And a question the layout wasn't built for has no shortcut.

**Access patterns** are the questions an application asks: "show order 42", "list Ada's orders". The relational model lets you design the tables first and the questions later. The document model asks you to list the questions first and design the layout around them.

Neither model is tied to one product. PostgreSQL can store JSON documents, and DynamoDB can hold normalized items. The choice is about the layout, not the label.

## The code

All in [modelling.py](modelling.py):

- [`Table`](modelling.py#L39-L73) keeps rows by key, plus optional indexes, and counts everything. [`insert`](modelling.py#L46-L52) charges one write for the row and one more for each index ([line 52](modelling.py#L52)), because a database must update every index on every write. [`find`](modelling.py#L58-L62) reads only the matching rows; [`scan`](modelling.py#L64-L67) reads all of them.
- [`RelationalShop`](modelling.py#L76-L117) has four tables. [`order_page`](modelling.py#L99-L107) is the join: the order, its lines through an index, each line's product, and the customer.
- [`DocumentShop`](modelling.py#L120-L160) has one document per order. [`place_order`](modelling.py#L133-L141) copies in the names and prices ([line 137](modelling.py#L137)). [`rename_customer`](modelling.py#L150-L155) pays for that, rewriting every copy ([line 152](modelling.py#L152)), and [`buyers_of`](modelling.py#L157-L160) has no index to use ([line 158](modelling.py#L158)).
- Both shops have the same methods and must give the same answers, which the tests check.

## Run it

```bash
python demo.py
python -m unittest
```

The demo is a simulation: both "databases" are dictionaries in one process, filled from a seeded random generator. They count rows read and written instead of measuring time, so every run prints the same numbers. Real output:

![Animated recording of python demo.py](../assets/demos/31-sql-vs-nosql-modelling.svg)

The same output as text:

<!-- demo-output:start -->
```text
SIMULATION: one shop stored two ways in memory; rows read and written are counted

[1/3] The same data: 1,000 customers, 200 products, 20,000 orders
      relational: 20,000 orders and 60,251 order lines, each product name stored once
      document:   20,000 order documents, with 60,251 copies of product names

[2/3] The questions the app was designed for, averaged over 1,000 calls
                                        relational          document
                                    reads   writes    reads   writes
      place an order                  4.0     10.9      4.0      2.0
      show one order                  8.0      0.0      1.0      0.0
      list a customer's orders       22.1      0.0     22.1      0.0
      rename a customer               0.0      1.0     22.1     23.1

[3/3] A question nobody planned for: which customers bought product 7?
      relational       610 reads, through an index on order lines
      document      21,000 reads, no index: a scan
      both found the same 259 customers: True

RESULT: showing an order took 8.0 reads as tables and 1.0 as a document. Renaming
        a customer took 1.0 writes as tables and 23.1 as documents. The unplanned
        question read 610 rows as tables and 21,000 documents.
```
<!-- demo-output:end -->

What to notice:

- **Part 1: the document store keeps 60,251 copies of product names; the tables keep each of the 200 once.** That's what denormalized means, measured.
- **Part 2: each model wins a different row.** Showing an order: 8.0 reads against 1.0. Renaming a customer: 1.0 write against 23.1, plus 22.1 reads to find the copies. Listing a customer's orders costs the same in both, because both have an index on the customer.
- **Indexes cost writes in both models.** Placing an order wrote 10.9 times as tables: each order line updates two indexes. The document wrote 2.0.
- **Part 3: the unplanned question read 610 rows as tables and 21,000 documents.** The tables already had an index on the product in each order line. The documents had to be read one by one. A real document store would let you add an index (challenge 1), and then every new order would pay for it in writes.

## Predict, then run

Change one line in [demo.py](demo.py), write down what you expect, then run it. Each answer quotes the real output, and CI re-runs every experiment, so the answers can't go stale.

1. **`MOST_LINES = 20`**: orders with up to 20 products instead of 5. What happens to showing an order?
   <details><summary>Answer</summary>

   <!-- predict: MOST_LINES = 5 => MOST_LINES = 20 -->
   ```text
   place an order                 11.8     34.3     11.8      2.0
   show one order                 23.3      0.0      1.0      0.0
   ```
   The join grows with the order: 23.3 reads, two per line. The document is still 1 read, however many lines it holds. Placing an order now writes 34.3 times as tables, against 2.0. The bigger the thing you always read together, the more embedding pays.
   </details>

2. **`CUSTOMERS = 50`**: the same 20,000 orders from only 50 customers, so each has about 400 orders. What does a rename cost now?
   <details><summary>Answer</summary>

   <!-- predict: CUSTOMERS = 1_000 => CUSTOMERS = 50 -->
   ```text
   list a customer's orders      421.7      0.0    421.7      0.0
   rename a customer               0.0      1.0    421.7    422.7
   ```
   422.7 writes as documents, still 1 as tables. A copy costs one write per document that holds it, so copying a fact that's shared by many documents, or that changes often, gets expensive fast. Copy what rarely changes, and refer to what often does.
   </details>

3. **`PRODUCTS = 20`**: only 20 products, so product 7 is in far more orders. Does the index still help?
   <details><summary>Answer</summary>

   <!-- predict: PRODUCTS = 200 => PRODUCTS = 20 -->
   ```text
   relational     6,370 reads, through an index on order lines
   both found the same 955 customers: True
   ```
   Less: 6,370 reads instead of 610, still below the 21,000 of a scan. An index reads only the matching rows, so it helps most when few rows match. When most rows match, reading them all costs about the same, and a real database may decide to scan anyway.
   </details>

## Trade-offs

| | Relational (normalized) | Document (denormalized) |
|---|---|---|
| **Reading what one screen shows** | A join across tables: more reads | One read |
| **Changing a fact** | One write | One write per copy |
| **A question you didn't plan** | Add an index or just run it | A scan, or a new index and a migration |
| **Staying consistent** | Each fact in one place | Copies can disagree if an update stops halfway |
| **Scaling across machines** | Joins across machines are hard | Each document lives on one machine, so it shards easily |

**Pick by access patterns, not by fashion.** If you know your questions and they're few and stable, and each fits in one document, a document model is fast and spreads easily across machines ([chapter 12](../12-database-sharding/)). If you expect new questions, or the same facts appear on many screens and change often, normalized tables cost less over time. Most real systems mix: normalized data as the source of truth, and copies or caches ([chapter 20](../20-caching-strategies/)) shaped for the hottest screens.

**What this chapter leaves out:** how an index is stored on disk ([chapter 27](../27-database-indexes/)), transactions across several rows ([chapter 28](../28-transactions-and-isolation/)), and keeping copies in step through events instead of rewriting them in place ([chapter 14](../14-event-sourcing/)).

## How it's done in production

- **Amazon DynamoDB's** design guide states the rule directly: "you shouldn't start designing your schema for DynamoDB until you know the questions it will need to answer." It contrasts relational databases: "For an RDBMS, you can go ahead and create a normalized data model without thinking about access patterns."
- **DynamoDB's secondary indexes cost writes**, as this chapter's indexes do. Each one "consumes provisioned write capacity units", and "A table with many global secondary indexes incurs higher costs for write activity than tables with fewer indexes." They're also updated "asynchronously, using an eventually consistent model", so an index can briefly lag the table.
- **MongoDB's** docs describe both sides. Embedding lets applications "retrieve related data in a single database operation". But "When you embed related data in a single document, you may duplicate data between two collections", and "frequently updating duplicate data can cause heavy workloads and performance issues."
- **MongoDB's multikey indexes** are challenge 1: for an array field, "MongoDB creates a separate entry in the index" for each distinct value in the array.
- **PostgreSQL** blurs the line from the other side: it stores JSON documents in a `jsonb` column, and "jsonb also supports indexing, which can be a significant advantage." A relational database can hold a document where one fits.

## Interview angle

1. "SQL or NoSQL for this system?" Say it depends on the access patterns, then list them: what's read together, what changes, what you'll need to search by. *Likely follow-up:* and for a shop? Normalized tables for orders, payments and stock, where correctness matters; a document or cache shaped for the product page if it's read millions of times.
2. "What is denormalization, and what does it cost?" Copying facts to where they're read, so reads are cheaper. Every change must update every copy: here a rename went from 1 write to 23.1. *Likely follow-up:* what if the update fails halfway? Some copies show the old value. Update them from a queue that retries ([chapter 06](../06-message-queue/)), or accept that copies are briefly stale.
3. "How do you design a DynamoDB or Cassandra table?" Start from the queries, not the entities. Choose keys so each common query reads one partition, and copy data so each answer is in one place. *Likely follow-up:* what if a new query arrives? A secondary index, which costs writes on every insert, or a second copy of the data shaped for it.
4. "Why do joins get hard at scale?" When tables are sharded across machines, a join may have to fetch rows from many of them. Documents keep what's read together on one machine. *Likely follow-up:* how do large relational systems cope? Shard by a key that keeps related rows together, such as the customer, so most joins stay on one machine.
5. "Should an order show the product's current name and price?" No: it should show what was bought. Copy the name and price into the order line when it's placed. That's denormalization on purpose, because the copy is a historical fact, not a stale one (challenge 2). *Likely follow-up:* what else works like that? Invoices, addresses on shipped parcels, anything legal or financial.
6. "When does an index stop helping?" When the value matches a large share of rows: with only 20 products, product 7's index read 6,370 rows instead of 610. *Likely follow-up:* what does the database do then? Its query planner may choose a full scan because it reads the data in order.
7. "What does an index cost?" Space, and a write on every insert and on every update to the indexed column. Placing an order wrote 10.9 times as tables, mostly index entries. *Likely follow-up:* how do you choose indexes? Index what your frequent queries filter on, and drop indexes nobody uses.
8. "Can you use both?" Yes, and most large systems do: a relational database as the source of truth, and documents, caches or search indexes ([chapter 22](../22-search-inverted-index/)) built from it for specific screens. *Likely follow-up:* how do you keep them in step? Publish each change as an event and rebuild the copies from it.

## Red flags

- **"NoSQL because it scales"** without naming the access patterns. Scaling comes from the layout and the keys, not the label.
- **Embedding data that changes often and is shared widely.** With 50 customers, one rename cost 422.7 writes.
- **Choosing a document model and then adding a scan for every new question.** 21,000 reads for one answer.
- **Showing current prices on old orders.** Normalizing a historical fact is a bug, not good design.

## Challenges

Build these yourself in the chapter's code, then run `python challenges.py`. Its tests fail until each challenge works, and pass when you've got it.

1. **Index a list:** let `Table` index a column holding a list, one entry per element, and give `DocumentShop(index_products=True)` an index on `product_ids`, so `buyers_of` reads only matching orders. *Hint:* in `insert`, if the value is a list, add the key under each element and charge a write for each entry.
2. **Prices change:** add `change_product` to both shops, and `RelationalShop(copy_lines=True)`, so old orders keep the name and price they were bought at. *Hint:* in `place_order` you already read each product; put its name and price into the order line, then read them from the line in `order_page`.

## Go further

- Amazon DynamoDB, [NoSQL design](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/bp-general-nosql-design.html) and [global secondary indexes](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/GSI.html).
- MongoDB, [Embedded data](https://www.mongodb.com/docs/manual/data-modeling/embedding/), [Best practices for data modeling](https://www.mongodb.com/docs/manual/data-modeling/concepts/embedding-vs-references/) and [Multikey indexes](https://www.mongodb.com/docs/manual/core/indexes/index-types/index-multikey/).
- PostgreSQL, [JSON types](https://www.postgresql.org/docs/current/datatype-json.html).
