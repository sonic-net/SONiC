# High frequency telemetry - End-to-end solution with ClickHouse <!-- omit in toc -->

## Table of Content <!-- omit in toc -->

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions/Abbreviations](#3-definitionsabbreviations)
- [4. Overview](#4-overview)
- [5. Requirements / Constraints](#5-requirements--constraints)
- [6. Architecture Design](#6-architecture-design)
- [7. High-Level Design](#7-high-level-design)
  - [7.1. Data path on the switch](#71-data-path-on-the-switch)
  - [7.2. Sending logic of countersyncd](#72-sending-logic-of-countersyncd)
    - [7.2.1. Collect](#721-collect)
    - [7.2.2. Encode](#722-encode)
    - [7.2.3. Register the counter names](#723-register-the-counter-names)
    - [7.2.4. Send](#724-send)
    - [7.2.5. Overload](#725-overload)
    - [7.2.6. Failures](#726-failures)
    - [7.2.7. Shutdown](#727-shutdown)
    - [7.2.8. Loss accounting](#728-loss-accounting)
    - [7.2.9. Options](#729-options)
  - [7.3. Tables in ClickHouse](#73-tables-in-clickhouse)
    - [7.3.1. Data model](#731-data-model)
    - [7.3.2. Definition](#732-definition)
    - [7.3.3. Design decisions](#733-design-decisions)
    - [7.3.4. Retention](#734-retention)
  - [7.4. Queries](#74-queries)
  - [7.5. Server requirements](#75-server-requirements)
    - [7.5.1. One fully loaded switch](#751-one-fully-loaded-switch)
    - [7.5.2. Other loads](#752-other-loads)
    - [7.5.3. Retention and disk space](#753-retention-and-disk-space)
    - [7.5.4. Network of the switch](#754-network-of-the-switch)
  - [7.6. Alternatives considered](#76-alternatives-considered)
- [8. SAI API](#8-sai-api)
- [9. Configuration and management](#9-configuration-and-management)
  - [9.1. Manifest (if the feature is an Application Extension)](#91-manifest-if-the-feature-is-an-application-extension)
  - [9.2. Server](#92-server)
  - [9.3. Switch](#93-switch)
  - [9.4. CLI/YANG model Enhancements](#94-cliyang-model-enhancements)
  - [9.5. Config DB Enhancements](#95-config-db-enhancements)
- [10. Warmboot and Fastboot Design Impact](#10-warmboot-and-fastboot-design-impact)
- [11. Memory Consumption](#11-memory-consumption)
- [12. Security](#12-security)
- [13. Restrictions/Limitations](#13-restrictionslimitations)
- [14. Testing Requirements/Design](#14-testing-requirementsdesign)
  - [14.1. Unit Test cases](#141-unit-test-cases)
  - [14.2. System Test cases](#142-system-test-cases)
  - [14.3. Results at the design load](#143-results-at-the-design-load)
- [15. Open/Action items](#15-openaction-items)
- [16. References](#16-references)

## 1. Revision

| Rev | Date       | Author | Change Description |
| --- | ---------- | ------ | ------------------ |
| 0.1 | 2026-12-24 | Ze Gan | Initial version    |

## 2. Scope

The [high frequency telemetry (HFT) HLD](high-frequency-telemetry-hld.md) describes how counters get from the ASIC to `countersyncd`. This document describes the complete system around it: how `countersyncd` sends every value of every counter to a ClickHouse server, how the server stores the values, how users query them, and what hardware the server needs.

The path from the ASIC to `countersyncd`, the SAI API and the Redis schemas do not change. Dashboards, alerts and ClickHouse clusters are out of scope.

## 3. Definitions/Abbreviations

| Term     | Description |
| -------- | ----------- |
| HFT      | High frequency telemetry |
| Counter  | One statistic of one SAI object, for example `SAI_PORT_STAT_IF_IN_OCTETS` of `Ethernet0` |
| Value    | One counter at one sampling time, an unsigned 64-bit number |
| Template | The IPFIX template of a stream. It lists the counters that are sampled at the same time |
| Layout   | The list of counters in a template, as the database stores it |
| Record   | The values of all counters of a template at one sampling time |
| Block    | The records of one template in one INSERT, about 300 of them at full load |
| RTT      | Round-trip time between the switch and the server |

## 4. Overview

HFT can sample thousands of counters every 100 µs. The existing outputs of `countersyncd` are not made to keep all of these values:

- `COUNTERS_DB` only has the latest value of each counter.
- OpenTelemetry sends every value as a data point with its own time and attributes. That fits existing monitoring systems, but takes about [140 bytes per value](https://github.com/sonic-net/sonic-swss/pull/4883) before compression, which would be 157 Gbit/s for a fully loaded switch.
- Local storage keeps every value, but on the switch and only up to a size limit. It is made for short captures.

Short events such as microbursts are often noticed hours or days later. To analyze them, users need every value of many counters around that time. This design keeps them on a server:

- `countersyncd` collects all values of up to 100 ms, compresses them to 1.4 to 2.2 bytes each, and sends them over HTTPS.
- ClickHouse stores them sorted by counter, at about 0.6 bytes per value. Every value is available for 3 days, and a summary of every block (30 to 100 ms) for 10 days.
- Users query them with SQL while more counters arrive.

The design load is one fully loaded switch: 14,000 counters every 100 µs, or 140 million values per second. This is what it takes:

|                  | Per fully loaded switch |
| ---------------- | ----------------------- |
| Switch           | 3 to 4 CPU cores, 0.6 GiB of memory, 1.7 Gbit/s |
| Server           | 24 CPU cores, 128 GB of memory, 30 TB on SATA SSDs, 10 GbE |
| Typical query    | Every value of 64 counters for 1 s: 0.3 s, while counters arrive |

The query time was measured at a third of the design load, on about a third of such a server.

## 5. Requirements / Constraints

Functional requirements:

- Store every value exactly as it was reported, with the sampling time of its own template.
- Return the values of several objects in a range of time, while more counters arrive.
- Report how many values were stored and how many were dropped.
- Do nothing unless it is enabled, and keep the other outputs of `countersyncd` working.

Performance requirements:

- Export 140 million values per second from one switch without loss, to a server with an RTT of up to 200 ms.
- Answer common queries within a few seconds.

Constraints:

- Memory bandwidth and CPU time are scarce on a switch. The export has to touch the data as few times as possible.
- The server uses standard hardware. NVMe disks are not required.
- The account that the switch uses can add data, but not read or change it.

Not required: an INSERT that fails is not repeated, so its values can be lost.

## 6. Architecture Design

```mermaid
flowchart TB
    subgraph switch ["Switch"]
        direction LR
        asic["ASIC and driver"] -- "IPFIX records" --> socket["Netlink socket"] --> countersyncd("countersyncd<br/>in the hft container")
        countersyncd -. "optional" .-> others["COUNTERS_DB, OpenTelemetry,<br/>local storage"]
    end
    subgraph server ["ClickHouse server"]
        direction LR
        samples[/"samples<br/>receives the values"/] --> times[("times")] --> series{{"series<br/>every value"}}
        samples --> curves[("curves")] --> series
        curves --> summaries[("summaries")] --> overview{{"overview<br/>one row per step"}}
        layouts[("layouts<br/>names of the counters")] --> series
        layouts --> overview
    end
    users(["Users and dashboards"])
    switch == "HTTPS: compressed values" ==> server
    server == "SQL" ==> users
```

| Component | Role | Change |
| --------- | ---- | ------ |
| Orchagent, syncd, ASIC driver | Configure the streams and deliver IPFIX records | None |
| `countersyncd` (sonic-swss) | Decodes the records and exports the values | New output for ClickHouse |
| `hft` container (sonic-buildimage) | Runs `countersyncd`. Its settings file selects the outputs | None |
| ClickHouse server | Stores the values and answers queries | New tables and views |

ClickHouse was chosen for these reasons:

- It accepts compressed binary columns over plain HTTPS. The switch only needs an HTTP client and Zstd, and no agent or message broker in between.
- Materialized views rearrange the data while the server receives it. The switch does not spend CPU time on that.
- Column codecs store a value in about 0.6 bytes, and a query only reads the counters that it asks for.
- It is open source, runs on one server, and speaks SQL.

## 7. High-Level Design

### 7.1. Data path on the switch

`countersyncd` consists of actors that are connected by bounded queues. The export is one more recipient of the IPFIX actor.

```mermaid
flowchart LR
    socket["Netlink socket<br/>256 MiB"] --> netlink("Netlink actor")
    netlink -- "1,024 messages" --> ipfix("IPFIX actor")
    swss("SWSS actor") -- "templates" --> ipfix
    ipfix -- "64 batches" --> clickhouse("ClickHouse actor")
    ipfix --> others("Other outputs")
    clickhouse --> workers("Worker threads:<br/>encode and send")
    workers == "up to 128 INSERTs" ==> server[("ClickHouse")]
```

The IPFIX actor decodes the records into batches of about 8,192 values. All recipients share the same batch in memory. Two changes to the existing actors reduce the CPU time and memory traffic of every output:

- The kernel writes a message straight into the buffer that the decoder reads.
- The positions of the counters are determined once per template. Consecutive 64-bit counters are then decoded with vector instructions, and any other mix of 1 to 8 byte counters with one load and two shifts each.

### 7.2. Sending logic of countersyncd

```mermaid
sequenceDiagram
    autonumber
    participant I as IPFIX actor
    participant C as ClickHouse actor
    participant W as Worker threads
    participant S as ClickHouse server

    loop Until 32 MiB of values, or 100 ms
        I->>C: Batch of values, by reference
    end
    C->>W: All batches of this window
    Note over C: Collects the next window at once
    W->>W: Encode and compress one block per template
    opt The window has a new template
        W->>S: INSERT INTO layouts
        S-->>W: Committed
    end
    W->>S: INSERT INTO samples
    S->>S: Fill times, curves and summaries
    S-->>W: Committed
    W-->>C: Number of stored values
```

#### 7.2.1. Collect

The ClickHouse actor only keeps references to the batches. It closes a window when the window has 32 MiB of values, or 100 ms after its first batch. Every window becomes one INSERT. At the design load, 32 MiB are 4.2 million values or 30 ms, so there are 33 INSERTs per second. With fewer counters, a window ends after 100 ms.

Large INSERTs matter for the server: each one creates new files, which ClickHouse has to merge later.

#### 7.2.2. Encode

Four worker threads encode the windows, and four more encrypt and send them, so receiving and decoding never wait for that. All records of one template become one block, which is one row of the table `samples`:

| Column | Type | Content |
| ------ | ---- | ------- |
| `source` | String | The switch, by default its host name |
| `run_id` | String | A new UUID for every start of `countersyncd` |
| `block_no` | UInt64 | Number of the block. It increases with every INSERT |
| `layout_id` | UInt64 | The template, see [Register the counter names](#723-register-the-counter-names) |
| `timestamps_ns` | Array(UInt64) | The sampling time of every record |
| `origins` | Array(UInt64) | One number per counter: its first value in the block, minus 2^28 |
| `offsets32` | Array(Array(UInt32)) | One row per record, one number per counter: value minus origin |

- **Exact values.** The server adds the origin and the offset again. A counter can fall by 2^28 or rise by almost 2^32 within a block. If a value is out of this range, the block ends before its record, and the next block starts with new origins. So 32 bits are enough to send 64-bit values without loss, and there is only one format.
- **One sampling time per record.** A block belongs to one template. Counters of different templates never share sampling times.
- **Little memory traffic.** The offsets are written in steps of 128 KiB, which fit into the cache of a core, and go straight into Zstd. The uncompressed block never exists as a whole. Zstd uses its fast level −14. Port counters take 1.4 to 2.2 bytes per value on the network.

#### 7.2.3. Register the counter names

The names of the counters are only sent once per template. `countersyncd` gives every new template an ID and inserts its list of counters into `layouts`. The first values that refer to this ID wait until the server has confirmed it. The IDs start at 1 in every run, so `run_id` and `layout_id` together identify a layout.

#### 7.2.4. Send

Every INSERT is an HTTPS POST in ClickHouse's `Native` format. The parameters `async_insert=0` and `wait_end_of_query=1` make the server reply only after all tables have the data. Status 200 with an empty body therefore means that the values are stored. The body is sent in parts of 64 KiB, which halves the memory that the HTTP client needs.

Up to 128 INSERTs are in flight at the same time, each on its own connection. The number that is really needed is the number of INSERTs per second times the time until the reply:

- With a near server, about 10 INSERTs are in flight.
- With an RTT of 200 ms, new connections need seconds to become fast. Up to 107 INSERTs were in flight in the first seconds, and about 30 later. A limit of 96 lost 0.17% of the values during one start.

INSERTs can finish in any order. The tables are sorted by time, so this does not matter.

#### 7.2.5. Overload

If the server is slower than the counters, the values wait in these places, in this order:

| Place | Size | Time at the design load |
| ----- | ---- | ----------------------- |
| INSERTs in flight | 128 windows of 32 MiB | 3.8 s |
| Netlink socket | 256 MiB | 0.2 s |

When all INSERTs are in flight, the ClickHouse actor takes no more batches. The queues before it and then the netlink socket fill up, and finally the kernel drops messages. `countersyncd` logs this as "Netlink receive buffer full". While the ClickHouse actor blocks, the other outputs get no batches either.

In a test, a server that stopped for 3 s caused no loss, and `countersyncd` needed 1.3 GiB of memory. It never needed more than 1.7 GiB, because the waiting values are compressed.

#### 7.2.6. Failures

An INSERT that fails is counted, but never repeated. After a timeout, it is unknown whether the server has stored it, and sending it again could store the values twice.

| Error | Policy `stop` (default) | Policy `drop-and-reconnect` |
| ----- | ----------------------- | --------------------------- |
| The server cannot be reached, does not reply within 45 s, or is overloaded (HTTP 408, 429, 502, 503, 504, too many queries, too many parts, out of memory, shutdown) | `countersyncd` ends with an error | Drop and count all values, and try again later |
| The server rejects the INSERT, for example because of a wrong password or a missing table | `countersyncd` ends with an error | `countersyncd` ends with an error |

With `drop-and-reconnect`, `countersyncd` tries again after 0.5 s to 1 s. This delay doubles with every attempt, up to 30 s. A part of it is random, so that many switches do not return to a server at the same moment. All layouts are then registered again under new IDs, because it is unknown whether the server has the old ones.

Use `drop-and-reconnect` for permanent operation. With `stop`, the `hft` container restarts together with `countersyncd`, and systemd gives up after 3 starts within 20 minutes.

#### 7.2.7. Shutdown

On SIGTERM or SIGINT, `countersyncd` stops receiving, sends what it has collected, and waits up to 4 s for the replies.

#### 7.2.8. Loss accounting

Every 60 s, `countersyncd` logs how many INSERTs, records and values are stored, how many are in flight, and how many were discarded. Values can only be lost in three places, and each of them is visible in the log:

| Place | Message |
| ----- | ------- |
| The kernel drops messages because the socket buffer is full | `Netlink receive buffer full (ENOBUFS)` |
| The policy `drop-and-reconnect` drops values while the server is unavailable | `discarded_points` |
| An INSERT fails | An error, and `unacked_points` does not return to 0 |

#### 7.2.9. Options

Only the first two are required.

| Option | Default | Meaning |
| ------ | ------- | ------- |
| `--enable-clickhouse` | off | Start the export |
| `--clickhouse-endpoint` | | HTTPS URL of the server |
| `--clickhouse-user` | `default` | Account |
| `--clickhouse-password-file` | | File that contains the password |
| `--clickhouse-password` | | The password itself, instead of a file. It can also come from the environment variable `CLICKHOUSE_PASSWORD`. See [Security](#12-security) |
| `--clickhouse-ca-file` | | Additional CA certificate to trust |
| `--clickhouse-connect-addr` | | Connect to this address instead of resolving the host name |
| `--clickhouse-source` | host name | Name of the switch in the tables |
| `--clickhouse-database`, `--clickhouse-table`, `--clickhouse-layout-table` | `hft`, `samples`, `layouts` | Where to insert |
| `--clickhouse-batch-bytes` | 32 MiB | Values per INSERT, 8 bytes each |
| `--clickhouse-flush-ms` | 100 | Longest time to collect values |
| `--clickhouse-in-flight` | 128 | Limit of concurrent INSERTs |
| `--clickhouse-zstd-level` | −14 | Compression level |
| `--clickhouse-transport-error-policy` | `stop` | See [Failures](#726-failures) |
| `--clickhouse-request-timeout-seconds` | 45 | Timeout of an INSERT |
| `--clickhouse-report-seconds` | 60 | Interval of the log message |
| `--netlink-rcvbuf` | 128 MiB | Buffer of the netlink socket, for all outputs. Linux doubles it |

### 7.3. Tables in ClickHouse

#### 7.3.1. Data model

`countersyncd` only writes to `layouts` and `samples`. `samples` uses the table engine `Null`: it stores nothing itself, but passes every block on to materialized views. These transpose the block, so that the values of one counter are next to each other.

For example, a template has two counters, and a block has three records. `layouts` has the names of the counters (shortened):

| `layout_id` | `fields` |
| ----------- | -------- |
| 1 | (Ethernet0, SAI_PORT_STAT_IF_IN_OCTETS), (Ethernet8, SAI_PORT_STAT_IF_IN_OCTETS) |

`samples` receives one row for the block. The server has added the origins again, so `counters` has the values, one list per record:

| `block_no` | `layout_id` | `timestamps_ns` | `counters` |
| ---------- | ----------- | --------------- | ---------- |
| 7 | 1 | [100, 200, 300] | [[10, 5], [30, 5], [35, 6]] |

From this, the server makes one row in `times`:

| `block_no` | `layout_id` | `first_ns` | `last_ns` | `timestamps_ns` |
| ---------- | ----------- | ---------- | --------- | --------------- |
| 7 | 1 | 100 | 300 | [100, 200, 300] |

one row per counter in `curves`:

| `layout_id` | `field_position` | `block_no` | `first_ns` | `last_ns` | `values` |
| ----------- | ---------------- | ---------- | ---------- | --------- | -------- |
| 1 | 1 | 7 | 100 | 300 | [10, 30, 35] |
| 1 | 2 | 7 | 100 | 300 | [5, 5, 6] |

and one row per counter in `summaries`, with the same `first_ns` and `last_ns`:

| `layout_id` | `field_position` | `first_value` | `last_value` | `largest_increase` | `highest_value` |
| ----------- | ---------------- | ------------- | ------------ | ------------------ | --------------- |
| 1 | 1 | 10 | 35 | 20 | 35 |
| 1 | 2 | 5 | 6 | 1 | 6 |

All tables also have the columns `source` and `run_id`. Together with `layout_id`, they identify the layout. `block_no` connects a row of `curves` with its sampling times.

| Table | One row is | Kept for | Bytes per value |
| ----- | ---------- | -------- | --------------: |
| `layouts` | A template: the names of its counters | always | negligible |
| `samples` | A block as it arrives | not stored | 0 |
| `times` | The sampling times of a block | 10 days | 0.001 |
| `curves` | The values of one counter in a block | 3 days | 0.56 |
| `summaries` | The first, last and highest value and the largest increase of one counter in a block | 10 days | 0.025 |

A value of 8 bytes takes 0.56 bytes, about 14:1. These sizes were measured with recordings of port counters.

#### 7.3.2. Definition

```sql
CREATE TABLE layouts
(
    source String,
    run_id String,
    layout_id UInt64,
    fields Array(Tuple(object_name String, type_name String, stat_name String, type_id UInt32, stat_id UInt32))
)
ENGINE = MergeTree
ORDER BY (source, run_id, layout_id);

CREATE TABLE times
(
    source String,
    run_id String,
    layout_id UInt64,
    block_no UInt64 CODEC(Delta(8), ZSTD(1)),
    first_ns UInt64 CODEC(Delta(8), ZSTD(1)),
    last_ns UInt64 CODEC(Delta(8), ZSTD(1)),
    timestamps_ns Array(UInt64) CODEC(Delta(8), ZSTD(1)),
    received DateTime DEFAULT now()
)
ENGINE = MergeTree
PARTITION BY toStartOfHour(toDateTime(intDiv(last_ns, 1000000000), 'UTC'))
ORDER BY (source, run_id, layout_id, first_ns)
TTL received + INTERVAL 10 DAY
SETTINGS ttl_only_drop_parts = 1, merge_with_ttl_timeout = 600, min_bytes_for_wide_part = 536870912,
    index_granularity_bytes = 1048576, use_primary_key_cache = 1, auto_statistics_types = '';

CREATE TABLE curves
(
    source String,
    run_id String,
    layout_id UInt64,
    field_position UInt32,
    block_no UInt64 CODEC(Delta(8), ZSTD(1)),
    first_ns UInt64 CODEC(Delta(8), ZSTD(1)),
    last_ns UInt64 CODEC(Delta(8), ZSTD(1)),
    values Array(UInt64) CODEC(Delta(8), ZSTD(1)),
    received DateTime DEFAULT now()
)
ENGINE = MergeTree
PARTITION BY toStartOfHour(toDateTime(intDiv(first_ns, 1000000000), 'UTC'))
ORDER BY (source, run_id, layout_id, field_position, first_ns)
TTL received + INTERVAL 3 DAY
SETTINGS
    ttl_only_drop_parts = 1, merge_with_ttl_timeout = 600,
    merge_selector_base = 12, max_bytes_to_merge_at_max_space_in_pool = 4294967296, min_bytes_for_wide_part = 536870912,
    index_granularity_bytes = 1048576, use_primary_key_cache = 1,
    auto_statistics_types = '';

CREATE TABLE summaries
(
    source String,
    run_id String,
    layout_id UInt64,
    field_position UInt32,
    first_ns UInt64 CODEC(Delta(8), ZSTD(1)),
    last_ns UInt64 CODEC(Delta(8), ZSTD(1)),
    first_value UInt64 CODEC(Delta(8), ZSTD(1)),
    last_value UInt64 CODEC(Delta(8), ZSTD(1)),
    largest_increase Int64 CODEC(ZSTD(1)),
    highest_value UInt64 CODEC(Delta(8), ZSTD(1)),
    received DateTime
)
ENGINE = MergeTree
PARTITION BY toStartOfHour(toDateTime(intDiv(first_ns, 1000000000), 'UTC'))
ORDER BY (source, run_id, layout_id, field_position, first_ns)
TTL received + INTERVAL 10 DAY
SETTINGS ttl_only_drop_parts = 1, merge_with_ttl_timeout = 600, merge_selector_base = 12,
    max_bytes_to_merge_at_max_space_in_pool = 4294967296, min_bytes_for_wide_part = 536870912,
    use_primary_key_cache = 1, auto_statistics_types = '';

CREATE TABLE samples
(
    source String,
    run_id String,
    block_no UInt64,
    layout_id UInt64,
    timestamps_ns Array(UInt64),
    origins Array(UInt64) EPHEMERAL,
    offsets32 Array(Array(UInt32)) EPHEMERAL,
    counters Array(Array(UInt64)) DEFAULT arrayMap(row -> arrayMap((o, d) -> o + d, origins, row), offsets32)
)
ENGINE = Null;

CREATE MATERIALIZED VIEW samples_to_times TO times
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT source, run_id, layout_id, block_no, timestamps_ns[1] AS first_ns, timestamps_ns[-1] AS last_ns, timestamps_ns
FROM samples;

CREATE MATERIALIZED VIEW samples_to_curves TO curves
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT
    source, run_id, layout_id, position AS field_position, block_no,
    timestamps_ns[1] AS first_ns, timestamps_ns[-1] AS last_ns, curve AS values
FROM samples
ARRAY JOIN arrayTranspose(counters) AS curve, arrayEnumerate(counters[1]) AS position;

CREATE MATERIALIZED VIEW curves_to_summaries TO summaries
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT
    source, run_id, layout_id, field_position, first_ns, last_ns, values[1] AS first_value, values[-1] AS last_value,
    arrayMax(arrayDifference(values)) AS largest_increase, arrayMax(values) AS highest_value, received
FROM curves;
```

The [views for queries](#74-queries) complete this file. It belongs to the source of `countersyncd`, as `crates/countersyncd/src/actor/clickhouse/tables.sql`.

#### 7.3.3. Design decisions

| Decision | Reason |
| -------- | ------ |
| One row per counter and block instead of one row per block | A query only reads the counters that it asks for. An overview of 64 counters for 10 s reads 14 MB instead of 2.7 GB. The values take 0.6 instead of 2.0 bytes, because similar numbers are next to each other |
| Sampling times in their own table | All counters of a template have the same sampling times, but templates differ from each other. One copy per template and block is exact and takes almost no space. One copy per counter would take 1.7 bytes per value |
| Summaries in their own table | They remain when the values are deleted, and queries for long ranges only read them. They cost 3.5% more CPU time and 1% more disk writes |
| One partition per hour | The server deletes whole files instead of rewriting them. Queries skip hours outside their range |
| Delete by the time of arrival (`received`) | A switch with a wrong clock cannot cause early deletion, or data that is never deleted |
| `index_granularity_bytes` = 1 MiB | The default of 10 MiB reads 4 to 11 times as much for a short range |
| `use_primary_key_cache` | Limits the memory of the index, which would otherwise grow to an estimated tens of GB |
| `merge_selector_base` = 12, files of at most 4 GiB | Fewer rounds of merging. Every value is written about 4 times in total |
| `auto_statistics_types` = '' | Otherwise, a query with a JOIN first reads the statistics of all files. That took 2 s with 17,000 files |
| Views run with the rights of their creator (`SQL SECURITY DEFINER`) | The account of the switch only needs INSERT on `layouts` and `samples` |
| No `fsync`, as usual for ClickHouse | A power failure of the server can lose the last seconds. With a protected write cache, `fsync_after_insert` and `fsync_part_directory` prevent that |

#### 7.3.4. Retention

- Every value is kept for 3 days, and the summaries for 10 days. The TTL of `curves` and `summaries` sets this. `times` has to stay as long as both.
- The server looks for expired files every 10 minutes. Because a file has up to one hour of data, a value can stay about one hour longer.
- In a test with minutes instead of days, 24 deletions took at most 6 ms each, the INSERTs kept their rate, and the tables stopped growing when the first values expired.

### 7.4. Queries

Two views hide the tables. Both take the switch, a list of objects, a list of statistics and a range of time. The counters can belong to different templates.

| View | Result | Available for |
| ---- | ------ | ------------- |
| `series` | Every value: `object_name`, `stat_name`, `timestamp_ns`, `value` | 3 days |
| `overview` | One row per counter and time step: `object_name`, `stat_name`, `step_start_ns`, `per_second`, `largest_increase`, `highest_value` | 10 days |

```sql
-- Every value of two ports for one second
SELECT * FROM hft.series(
    src = 'switch-1', objects = ['Ethernet0', 'Ethernet8'], stats = ['SAI_PORT_STAT_IF_IN_OCTETS'],
    from_ns = 1798070400000000000, to_ns = 1798070401000000000);

-- The same ports for ten minutes, in steps of one second
SELECT * FROM hft.overview(
    src = 'switch-1', objects = ['Ethernet0', 'Ethernet8'], stats = ['SAI_PORT_STAT_IF_IN_OCTETS'],
    from_ns = 1798070400000000000, to_ns = 1798071000000000000, step_ns = 1000000000);
```

`per_second` is the average increase in the step. `largest_increase` is the largest one from a sample to the next, so it still shows bursts that the average hides. A usual way to work is to find the interesting time with `overview`, and then to read every value around it with `series`.

<details>
<summary>Definition of both views</summary>

```sql
CREATE VIEW series AS
WITH
    wanted AS
    (
        SELECT run_id, layout_id, toUInt32(position) AS field_position,
            field.object_name AS object_name, field.stat_name AS stat_name
        FROM layouts
        ARRAY JOIN fields AS field, arrayEnumerate(fields) AS position
        WHERE source = {src:String} AND field.object_name IN {objects:Array(String)}
            AND field.stat_name IN {stats:Array(String)}
    ),
    blocks AS
    (
        SELECT run_id, layout_id, block_no, first_ns, timestamps_ns
        FROM times
        WHERE source = {src:String} AND (run_id, layout_id) IN (SELECT run_id, layout_id FROM wanted)
            AND first_ns <= {to_ns:UInt64} AND last_ns >= {from_ns:UInt64}
    )
SELECT object_name, stat_name, timestamp_ns, value
FROM
(
    SELECT run_id, layout_id, field_position, block_no, values
    FROM curves
    WHERE source = {src:String}
        AND (run_id, layout_id, field_position) IN (SELECT run_id, layout_id, field_position FROM wanted)
        -- The first of these blocks may start before the range. Without this, ClickHouse would read all older ones.
        AND first_ns >= (SELECT if(count() > 0, min(first_ns), {to_ns:UInt64} + 1) FROM blocks)
        AND first_ns <= {to_ns:UInt64} AND last_ns >= {from_ns:UInt64}
) AS curve
INNER JOIN blocks USING (run_id, layout_id, block_no)
INNER JOIN wanted USING (run_id, layout_id, field_position)
ARRAY JOIN timestamps_ns AS timestamp_ns, values AS value
WHERE timestamp_ns BETWEEN {from_ns:UInt64} AND {to_ns:UInt64};

CREATE VIEW overview AS
WITH wanted AS
(
    SELECT run_id, layout_id, toUInt32(position) AS field_position,
        field.object_name AS object_name, field.stat_name AS stat_name
    FROM layouts
    ARRAY JOIN fields AS field, arrayEnumerate(fields) AS position
    WHERE source = {src:String} AND field.object_name IN {objects:Array(String)}
        AND field.stat_name IN {stats:Array(String)}
)
SELECT object_name, stat_name, step_start_ns, per_second, largest_increase, highest_value
FROM
(
    SELECT run_id, layout_id, field_position,
        intDiv(first_ns, {step_ns:UInt64}) * {step_ns:UInt64} AS step_start_ns,
        toInt64(argMax(last_value, last_ns) - argMin(first_value, first_ns)) * 1e9
            / (max(last_ns) - min(first_ns)) AS per_second,
        max(summaries.largest_increase) AS largest_increase,
        max(summaries.highest_value) AS highest_value
    FROM summaries
    WHERE source = {src:String}
        -- Comparing names and numbers separately is faster. It can also match counters of another run with the same
        -- layout_id, which the JOIN below removes.
        AND run_id IN (SELECT run_id FROM wanted)
        AND (layout_id, field_position) IN (SELECT layout_id, field_position FROM wanted)
        AND first_ns >=
        (
            SELECT if(count() > 0, min(first_ns), {to_ns:UInt64} + 1)
            FROM times
            WHERE source = {src:String} AND (run_id, layout_id) IN (SELECT run_id, layout_id FROM wanted)
                AND first_ns <= {to_ns:UInt64} AND last_ns >= {from_ns:UInt64}
        )
        AND first_ns <= {to_ns:UInt64} AND last_ns >= {from_ns:UInt64}
    GROUP BY run_id, layout_id, field_position, step_start_ns
) AS steps
INNER JOIN wanted USING (run_id, layout_id, field_position);
```

</details>

**Query times while counters arrive.** Recordings of about 15,000 port counters in ten templates were replayed at a third of the design load. The server had 15 CPU threads, 32 GiB of memory and a disk that could write 167 MB/s, about a third of the [recommended server](#75-server-requirements). One client queried random counters all the time. Medians for the latest values, in seconds:

| Range  | Result      | 8 counters | 64 counters | 512 counters |
| ------ | ----------- | ---------: | ----------: | -----------: |
| 10 ms  | every value |       0.07 |        0.11 |         0.14 |
| 1 s    | every value |       0.12 |        0.27 |         0.65 |
| 10 s   | every value |       0.20 |        0.74 |   not tested |
| 10 s   | overview    |       0.07 |        0.11 |         0.18 |
| 1 min  | overview    |       0.08 |        0.15 |         0.37 |

- With four such clients, the medians rose to at most 1.5 s. The INSERTs kept their rate in both cases.
- With as many files as 3 and 10 days have, queries did not take longer. An overview of 64 counters from 5 days ago took 0.26 s for one hour and 3.2 s for one day. Both were tested without INSERTs, and most of the data was in memory.

### 7.5. Server requirements

#### 7.5.1. One fully loaded switch

"Typical" is a mix of bytes received, bytes sent and drops of all ports, where 22% of the values differ from the one before. "Worst case" is only bytes received on busy ports, where 46% differ and the values compress less.

Load on the server:

|                                         | Typical                  | Worst case               |
| --------------------------------------- | ------------------------ | ------------------------ |
| CPU to store                            | 16 threads               | 24 threads               |
| CPU for four users who query all the time | 8 threads              | 8 threads (assumed)      |
| Memory in use                           | About 32 GB              | About 32 GB (assumed)    |
| Disk space                              | 24 TB                    | 47 TB                    |
| Disk writes                             | 350 MB/s, 30 TB per day  | 670 MB/s, 58 TB per day  |
| Network, average and peak               | 1.7 and 2.4 Gbit/s       | 2.7 and 3.7 Gbit/s       |

Recommended server:

|                       | Typical                                    | Worst case                |
| --------------------- | ------------------------------------------ | ------------------------- |
| CPU                   | 24 cores, 48 threads                       | 32 cores, 64 threads      |
| CPU speed and cache   | 3.4 GHz or more on all cores, L3 cache of 60 MB or more | Same         |
| Memory                | 128 GB, on all memory channels             | Same                      |
| Usable disk space     | 30 TB                                      | 59 TB                     |
| Disk speed            | 500 MB/s sustained writes, 1 GB/s reads    | 800 MB/s sustained writes, 1 GB/s reads |
| Example of disks      | 8 SATA SSDs of 7.68 TB with 1 drive write per day, RAID 6 | 12 of them, RAID 6 |
| Network               | 10 GbE                                     | 10 GbE                    |

- **CPU.** A value takes about 113 ns of CPU time (169 ns in the worst case) at 3.4 GHz. Receiving and writing take a third of that, and merging the files in the background the rest. For slower cores, use more of them: cores times GHz should be about 80 or more (110 in the worst case). Current server CPUs of this size are, for example, AMD EPYC 9254 and Intel Xeon Gold 6542Y.
- **Cache and memory channels.** When other programs filled the L3 cache, ClickHouse needed 37% more CPU time. When they used up the memory bandwidth, it needed 28% more. Do not share the server with other heavy loads.
- **Memory.** The rest of the memory caches about the last 20 minutes, so queries for recent values rarely read from disk.
- **Disks.** NVMe is not needed. Merges mostly read from memory, and even an overview of 64 counters for a whole day reads only about 1.2 GB. Hard disks are not recommended: this write load would use up their rated workload, and large queries need thousands of random reads. The disk space assumes that disks are at most 80% full. The examples have more disks than the space needs, because each disk may only be written once per day: with these, it is 0.65 times (0.75 in the worst case).

The numbers per value were measured with replayed recordings at a third of the design load, and then scaled up. See [Restrictions/Limitations](#13-restrictionslimitations) for what was not measured.

#### 7.5.2. Other loads

Everything except the memory grows in proportion to the number of values per second. For every 1,000 counters at 100 µs:

|                                | Typical     | Worst case  |
| ------------------------------ | ----------- | ----------- |
| CPU to store                   | 1.1 threads | 1.7 threads |
| Disk space, 3 days and 10 days | 1.7 TB      | 3.4 TB      |
| Disk writes                    | 25 MB/s     | 48 MB/s     |
| Network                        | 0.12 Gbit/s | 0.19 Gbit/s |

Add up all switches that share a server. For many distant switches, `max_concurrent_queries` of the server (1,000 by default) should allow 128 INSERTs per switch.

#### 7.5.3. Retention and disk space

How long every value is kept decides the disk space. The summaries only take 0.3 TB per day (0.5 TB in the worst case). Used space for a fully loaded switch, with summaries for 10 days:

| Every value for   | Typical | Worst case |
| ----------------- | ------: | ---------: |
| 1 day             |   10 TB |      19 TB |
| 3 days (default)  |   24 TB |      47 TB |
| 10 days           |   72 TB |     145 TB |

#### 7.5.4. Network of the switch

A fully loaded switch needs more bandwidth than a management port with 1 Gbit/s has. It has to reach the server through a front panel port. Up to about 1,500 counters, 0.2 to 0.3 Gbit/s are enough, which a management port can carry.

### 7.6. Alternatives considered

| Alternative | Result |
| ----------- | ------ |
| Send all values with OpenTelemetry | About 140 bytes per value before compression, instead of 1.4 to 2.2. It remains the way to feed selected counters into existing monitoring systems |
| One row per block, without transposing it | 2.0 bytes per value on disk, 8 bytes written per value, and every query reads all counters |
| Store the sampling times with every counter | 2.2 bytes per value on disk, 4.3 bytes written per value |
| Stronger compression on the server: Zstd level 3 or 6 instead of 1 | 7% or 11% less space, for more CPU time |
| LZ4 instead of Zstd for files below 1 GB | 15% less CPU time, but 33% more disk writes |
| INSERTs of three times the size | 3% less CPU time, but values arrive after 0.6 s instead of 0.15 s |
| Keep every value for 10 days | 72 TB instead of 24 TB |
| Let the TTL of a column delete the values, and keep summaries in the same row | The server would have to rewrite large files. Together with `ttl_only_drop_parts`, ClickHouse 26.8 did not do this in the background at all |

## 8. SAI API

No change.

## 9. Configuration and management

### 9.1. Manifest (if the feature is an Application Extension)

N/A

### 9.2. Server

This was tested with ClickHouse 26.8. The server needs an HTTPS port (`https_port`) with a certificate that the switch trusts.

```sh
clickhouse-client --query "CREATE DATABASE hft"
clickhouse-client --database hft --queries-file tables.sql
clickhouse-client --query "CREATE USER countersyncd IDENTIFIED BY '<password>'"
clickhouse-client --query "GRANT INSERT ON hft.layouts TO countersyncd"
clickhouse-client --query "GRANT INSERT ON hft.samples TO countersyncd"
```

### 9.3. Switch

1. Configure the streams in CONFIG_DB as described in the [HFT HLD](high-frequency-telemetry-hld.md#74-config-db), for example:

    ```json
    {
        "HIGH_FREQUENCY_TELEMETRY_PROFILE": {
            "ports": {
                "stream_state": "enabled",
                "poll_interval": "100"
            }
        },
        "HIGH_FREQUENCY_TELEMETRY_GROUP": {
            "ports|PORT": {
                "object_names": ["Ethernet0", "Ethernet8"],
                "object_counters": ["IF_IN_OCTETS", "IF_OUT_OCTETS"]
            }
        }
    }
    ```

2. Save the password of the account in a file that only root can read. Its name has to end in `.key`, see [Security](#12-security):

    ```sh
    sudo install -D -m 600 /dev/null /etc/sonic/hft/clickhouse.key
    sudo vi /etc/sonic/hft/clickhouse.key
    ```

3. Select the output in `/etc/sonic/hft/hft.env`. Every option of `countersyncd` can be set this way:

    ```sh
    COUNTERSYNCD_ENABLE_CLICKHOUSE=true
    COUNTERSYNCD_CLICKHOUSE_ENDPOINT=https://clickhouse.example:8443
    COUNTERSYNCD_CLICKHOUSE_USER=countersyncd
    COUNTERSYNCD_CLICKHOUSE_PASSWORD_FILE=/etc/sonic/hft/clickhouse.key
    COUNTERSYNCD_CLICKHOUSE_TRANSPORT_ERROR_POLICY=drop-and-reconnect
    ```

4. Start the `hft` container, which is disabled by default:

    ```sh
    sudo config feature state hft enabled
    ```

### 9.4. CLI/YANG model Enhancements

No change.

### 9.5. Config DB Enhancements

No change. The output is a setting of `countersyncd`, like the other outputs.

## 10. Warmboot and Fastboot Design Impact

No impact on the data plane. `countersyncd` restarts with the `hft` container, and no values are stored in the meantime. The new process has a new `run_id`. Queries cover all runs of a switch, so a restart only appears as a gap.

## 11. Memory Consumption

| Situation at the design load | Memory of `countersyncd` |
| ---------------------------- | ------------------------ |
| Export disabled | No change |
| Near server | 0.6 GiB |
| Server with an RTT of 200 ms | 1.2 GiB |
| Server that does not reply | Up to 1.7 GiB |

The buffer of the netlink socket comes on top. It only takes memory while messages wait, and at most 256 MiB.

## 12. Security

- The export only accepts HTTPS endpoints, and checks the certificate of the server. The switch opens no port.
- The account of the switch can only insert into two tables. It cannot read, change or delete data.
- The password has its own file, which only root can read. `show techsupport` collects `/etc` and the process list, but no files with a name like `*.key`. Do not put the password into the [settings file](#93-switch). It would become a command-line option there, so every user of the switch could see it in the process list, and the archive of `show techsupport` would contain it.

## 13. Restrictions/Limitations

- Values are lost if an INSERT fails, or if the server is slower than the counters for longer than the [buffers](#725-overload) last.
- An output that cannot keep up also holds up the other outputs of `countersyncd`.
- Do not restrict `countersyncd` to a part of the CPUs. In a test with such a limit, only 126 million values per second were possible, and 0.04% of them were lost.
- `overview` assigns a block to the step in which it starts, so steps should be 1 s or longer. A step in which `countersyncd` restarts or the template changes has one row for each layout. The increase between the last sample of a block and the first of the next one is not part of `largest_increase`.
- Comparing several switches needs synchronized clocks, because the sampling times come from the switches.
- On multi-ASIC switches, every ASIC has its own `countersyncd`, and all of them use the host name as `source`. Objects with the same name on several ASICs need different values of `--clickhouse-source`.
- Not measured yet: a server with physical disks at the full design load, queue and buffer counters, and queries during the worst case load.

## 14. Testing Requirements/Design

### 14.1. Unit Test cases

- Values outside the 32-bit range, wrapping counters and new templates are stored exactly.
- A layout is registered once, before the first values that refer to it, and again after a reconnection.
- Both error policies, retry delays, limits of concurrent INSERTs, and shutdown with an unavailable server.
- Invalid options are rejected.

### 14.2. System Test cases

- `countersyncd` with netlink, Redis and an HTTPS ClickHouse server: every stored value equals an independent model of the sender, for 64-bit and for mixed widths.
- `tables.sql`: both views equal the recorded values, several templates have different sampling times, clocks of a switch are wrong, and the account of the switch cannot read.
- Expired values are deleted while counters arrive, and `overview` still returns their summaries.
- Stop, pause and restart the server under load, and compare the logged numbers with the stored values.
- Run the existing HFT tests of sonic-mgmt with the export enabled.

### 14.3. Results at the design load

A generator on the switch sent IPFIX messages through netlink. This covers everything from the kernel to ClickHouse, but not the ASIC. Each run had about 14,000 counters and 84 billion values, which took more than 9 minutes, with default options. The server stored the values in memory, in an earlier version of the tables that takes the same INSERTs.

| Counter widths | Added RTT | Sent, million values/s | Stored, million values/s | Lost | CPU cores | Memory |
| -------------- | --------: | ---------------------: | -----------------------: | ---: | --------: | -----: |
| 64 bits | 0 | 150.5 | 150.5 | 0 | 3.4 | 0.6 GiB |
| Mix of 64, 32, 48 and 24 bits | 0 | 150.5 | 150.5 | 0 | 3.1 | 0.7 GiB |
| 64 bits | 200 ms | 149.6 | 149.4 | 0 | 4.2 | 1.2 GiB |

"Stored" includes the time until the last INSERT was confirmed. The number, the sum and the time-weighted sum of the values of every counter were equal to those of the generator.

## 15. Open/Action items

- Run a server with physical disks at the full design load for at least one hour.
- Measure the size of queue and buffer counters.
- Replication, backup, and more than one server.

## 16. References

| Repository | Pull request | Content |
| ---------- | ------------ | ------- |
| sonic-swss | [#5284](https://github.com/sonic-net/sonic-swss/pull/5284) | Export to ClickHouse, `tables.sql`, and faster receiving and decoding |
| sonic-swss | [#4873](https://github.com/sonic-net/sonic-swss/pull/4873) | Local storage |
| sonic-buildimage | [#30211](https://github.com/sonic-net/sonic-buildimage/pull/30211) | The `hft` container |

- [High frequency telemetry HLD](high-frequency-telemetry-hld.md)
- [ClickHouse: HTTP interface](https://clickhouse.com/docs/interfaces/http)
- [ClickHouse: MergeTree tables](https://clickhouse.com/docs/engines/table-engines/mergetree-family/mergetree)
- [ClickHouse: materialized and parameterized views](https://clickhouse.com/docs/sql-reference/statements/create/view)
