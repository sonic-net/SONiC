# High frequency telemetry - End-to-end solution with ClickHouse <!-- omit in toc -->

## Table of Content <!-- omit in toc -->

- [1. Requirements](#1-requirements)
- [2. Architecture](#2-architecture)
  - [2.1. Control plane](#21-control-plane)
    - [2.1.1. Deployment](#211-deployment)
    - [2.1.2. Data security](#212-data-security)
    - [2.1.3. Updates](#213-updates)
  - [2.2. Data plane](#22-data-plane)
    - [2.2.1. No loss](#221-no-loss)
    - [2.2.2. Always enabled](#222-always-enabled)
- [3. Tables in ClickHouse](#3-tables-in-clickhouse)
  - [3.1. Data model](#31-data-model)
  - [3.2. Definition](#32-definition)
  - [3.3. Queries](#33-queries)
- [4. Configuration options](#4-configuration-options)
  - [4.1. countersyncd](#41-countersyncd)
  - [4.2. ClickHouse](#42-clickhouse)
- [5. Performance report](#5-performance-report)
  - [5.1. Summary](#51-summary)
  - [5.2. Switch at full load](#52-switch-at-full-load)
  - [5.3. Server with INSERTs and queries](#53-server-with-inserts-and-queries)
  - [5.4. Query times](#54-query-times)
  - [5.5. History and disk space](#55-history-and-disk-space)
  - [5.6. Server hardware](#56-server-hardware)
- [6. Test plan](#6-test-plan)
  - [6.1. Test architecture](#61-test-architecture)
  - [6.2. Parameters](#62-parameters)
  - [6.3. Procedure](#63-procedure)
  - [6.4. Functional tests](#64-functional-tests)
  - [6.5. Performance tests](#65-performance-tests)
  - [6.6. Not tested yet](#66-not-tested-yet)

## Revision <!-- omit in toc -->

| Rev | Date       | Author | Change Description |
| --- | ---------- | ------ | ------------------ |
| 0.1 | 2026-12-24 | Ze Gan | Initial version    |
| 0.2 | 2026-12-26 | Ze Gan | New structure. Added the control plane, results with concurrent queries, and the test plan |

## Definitions/Abbreviations <!-- omit in toc -->

| Term     | Description |
| -------- | ----------- |
| HFT      | High frequency telemetry |
| Counter  | One statistic of one SAI object, for example `SAI_PORT_STAT_IF_IN_OCTETS` of `Ethernet0` |
| Value    | One counter at one sampling time, an unsigned 64-bit number |
| Template | The IPFIX template of a stream. It lists the counters that the ASIC samples at the same time |
| Sample   | The values of all counters of a template at one sampling time |
| Layout   | The list of counters in a template, as the database stores it |
| Block    | The samples of one template in one INSERT, about 300 of them at full load |
| RTT      | Round-trip time between the switch and the server |
| PTF      | Packet Test Framework. In a testbed of sonic-mgmt, its container is connected to the ports of the switch |

The [HFT HLD](high-frequency-telemetry-hld.md) describes how counters get from the ASIC to `countersyncd`. This document describes the complete system around it: how the export is deployed, how `countersyncd` sends every value to a ClickHouse server, and how the server stores the values and answers queries. The SAI API, CONFIG_DB, the YANG models and the CLI do not change.

## 1. Requirements

One switch with 512 ports samples its counters every 100 µs. How many counters an ASIC can deliver is not considered here.

| No. | Requirement |
| --- | ----------- |
| R1  | **Performance.** Export 140 million values per second from one switch |
| R2  | **No loss.** Store every value exactly as the ASIC reported it, with its sampling time |
| R3  | **Insert and query in parallel.** Users query old and new values while more of them arrive |
| R4  | **History.** Every value of at least the last 24 hours is available. A longer history only needs larger disks |
| R5  | **Always enabled.** The export runs all the time, and queries do not slow it down |
| R6  | **Security.** Protect the credentials of the export, and the values on the network and on the server |

**Counters per port.** 140 million values per second are 14,000 values in every interval of 100 µs. Divided by 512 ports, this is 27.3 counters per port:

| Counters per port | Values per 100 µs | Values per second |
| ----------------: | ----------------: | ----------------: |
|                27 |            13,824 |     138.2 million |
|                28 |            14,336 |     143.4 million |
|                29 |            14,848 |     148.5 million |

So the requirement is about 27 counters of every port at every sampling time. For example, these are 11 counters of the port and 2 counters of each of its 8 queues. The export reached 150.5 million values per second in the [tests](#5-performance-report), which is enough for 29 counters per port.

## 2. Architecture

The control plane deploys the export and configures it. The data plane moves the values from the ASIC to the database.

```mermaid
flowchart TB
    subgraph control ["Control plane: Kubernetes"]
        direction LR
        daemonset["DaemonSet<br/>hft container"] ~~~ configmap["ConfigMap<br/>address of the server, options"] ~~~ secret["Secret<br/>CA certificate, username, password"]
    end
    subgraph data ["Data plane"]
        direction LR
        subgraph switch ["Switch"]
            direction LR
            asic["ASIC"] --> module["Kernel module"] == "netlink<br/>socket" ==> countersyncd("countersyncd<br/>in the hft container")
        end
        subgraph server ["Server"]
            clickhouse[("ClickHouse")]
        end
        switch == "HTTPS" ==> server
    end
    control -. "deploys and configures countersyncd" .-> data
    data == "SQL" ==> users(["Users and dashboards"])
```

### 2.1. Control plane

Kubernetes starts the `hft` container on the switches, and gives it the address, the CA certificate, the username and the password of the server. The counters and the polling interval are still configured in CONFIG_DB, as described in the [HFT HLD](high-frequency-telemetry-hld.md#74-config-db).

| Object | Content |
| ------ | ------- |
| DaemonSet `hft` | The image, the permissions and the resources of the container, and which switches run it |
| ConfigMap `hft-options-1` | The address of the server and other [options](#4-configuration-options). Nothing here is secret |
| Secret `hft-credentials-1` | `ca.crt`, `username` and `password.key` |

The ConfigMap and the Secret are immutable. A change gets a new object with the next number, so Kubernetes rolls it out like a new image, one switch after the other. The switch also keeps immutable objects in memory, so the container can restart while the cluster cannot be reached.

#### 2.1.1. Deployment

1. On the server, enable [HTTPS](#42-clickhouse), and create the [tables](#32-definition) and an account for the switches:

    ```sql
    CREATE USER countersyncd IDENTIFIED BY '<password>' HOST IP '<network of the switches>';
    GRANT INSERT ON hft.layouts TO countersyncd;
    GRANT INSERT ON hft.samples TO countersyncd;
    ```

2. In the cluster, create the Secret from two files: `password.key` with the password of this account, and `ca.crt` with the certificate of the CA. Enter the address of the server, the image and the HwSKU of the switches in the manifest below, and apply it:

    ```sh
    kubectl create namespace sonic
    kubectl -n sonic create secret generic hft-credentials-1 \
        --from-literal=username=countersyncd --from-file=password.key --from-file=ca.crt
    kubectl -n sonic patch secret hft-credentials-1 -p '{"immutable":true}'
    kubectl apply -f hft.yaml
    ```

3. Every switch joins the cluster once. This needs a SONiC image that was built with `INCLUDE_KUBERNETES=y`, see [Kubernetes support](../kubernetes/Kubernetes-support.md):

    ```sh
    sudo config kube server ip <address of the cluster>
    sudo config kube server disable off
    sudo config save -y
    ```

    SONiC joins with [its certificate](#212-data-security), and adds its HwSKU as a label to its node. Kubernetes then starts the container on all switches with the HwSKU of the manifest.

<details>
<summary>Manifest hft.yaml</summary>

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: hft-options-1
  namespace: sonic
immutable: true
data:
  COUNTERSYNCD_ENABLE_CLICKHOUSE: "true"
  COUNTERSYNCD_CLICKHOUSE_ENDPOINT: https://clickhouse.example:8443
  COUNTERSYNCD_CLICKHOUSE_CA_FILE: /run/hft-clickhouse/ca.crt
  COUNTERSYNCD_CLICKHOUSE_PASSWORD_FILE: /run/hft-clickhouse/password.key
  COUNTERSYNCD_CLICKHOUSE_TRANSPORT_ERROR_POLICY: drop-and-reconnect
---
apiVersion: apps/v1
kind: DaemonSet
metadata:
  name: hft
  namespace: sonic
spec:
  selector:
    matchLabels: {app: hft}
  updateStrategy:
    rollingUpdate: {maxUnavailable: 1}
  template:
    metadata:
      labels: {app: hft}
    spec:
      nodeSelector: {hwsku: <HwSKU of the switches>}
      hostNetwork: true
      dnsPolicy: Default
      automountServiceAccountToken: false
      enableServiceLinks: false
      securityContext:
        supplementalGroups: [400]  # The group redis of SONiC
      containers:
      - name: hft
        image: <registry>/docker-hft:<version>
        envFrom:
        - configMapRef: {name: hft-options-1}
        env:
        - name: COUNTERSYNCD_CLICKHOUSE_USER
          valueFrom:
            secretKeyRef: {name: hft-credentials-1, key: username}
        securityContext:
          allowPrivilegeEscalation: false
          capabilities: {drop: [ALL], add: [NET_ADMIN]}
        resources:
          requests: {cpu: "4", memory: 1Gi}
          limits: {memory: 3Gi}
        readinessProbe:
          exec: {command: [bash, /usr/bin/readiness_probe.sh]}
        volumeMounts:
        - {name: clickhouse, mountPath: /run/hft-clickhouse, readOnly: true}
        - {name: redis, mountPath: /var/run/redis}
        - {name: sonic, mountPath: /etc/sonic, readOnly: true}
      volumes:
      - name: clickhouse
        secret: {secretName: hft-credentials-1, defaultMode: 0400}
      - name: redis
        hostPath: {path: /var/run/redis}
      - name: sonic
        hostPath: {path: /etc/sonic}
```

</details>

- **Choice of the switches.** SONiC adds the labels `hwsku`, `deployment_type` and `sonic_version` every time it joins. A label that is added by hand gets lost when the switch restarts, because SONiC then deletes its node and joins again. To choose a single switch, use `kubernetes.io/hostname`.
- **Feature `hft` of SONiC.** It has to stay disabled, which is its default. Otherwise SONiC also starts the container of its own image. This also happens with `config feature owner hft kube`.
- **Group 400.** This is the group `redis` of SONiC, which `countersyncd` needs to read STATE_DB. Older images have another number. On the switch, `stat -c %g /var/run/redis/redis.sock` shows it.
- **CPU.** There is no limit, because `countersyncd` lost values in a test in which it could only use a part of the CPUs. The requests are for the full 140 million values per second. Lower them for a switch with fewer counters.

#### 2.1.2. Data security

| What | Protection |
| ---- | ---------- |
| Values on the network | `countersyncd` only accepts HTTPS. It checks the certificate of the server with the CA certificate, and sends nothing if the check fails |
| Values on the server | The account of the switches can add values, but not read, change or delete them. It can only log in from the network of the switches. Users have [their own account](#42-clickhouse), which can only read |
| Password on the switch | A file that only root can read, in memory and not on a disk. The password is not in the command line, the environment or the log of the container, and not in the archive of `show techsupport` |
| Password in the cluster | [Encrypt Secrets at rest](https://kubernetes.io/docs/tasks/administer-cluster/encrypt-data/). Without this, they are readable in the files of etcd. Only administrators may read the Secrets of this namespace |
| Certificate of a switch | A switch joins the cluster with the certificate `/etc/sonic/credentials/restapiserver.crt`. It should only have the rights below, and not those of an administrator. Then root on a switch can only read the Secret of its own container |
| Container | It only has the capability `NET_ADMIN`, which the netlink socket needs. It gets no Kubernetes token and opens no port |

All switches use the same account. If someone steals its password from a switch, it can only be used to add values, and only from the network of the switches.

<details>
<summary>Rights of a switch in the cluster</summary>

The certificate needs the organizations `system:bootstrappers:kubeadm:default-node-token` and `sonic:switches`:

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata: {name: sonic-switch}
rules:
- {apiGroups: [""], resources: [nodes], verbs: [get, list, patch, delete]}
- {apiGroups: [""], resources: [pods], verbs: [get, list]}
- {apiGroups: [""], resources: [pods/eviction], verbs: [create]}
- {apiGroups: [apps], resources: [daemonsets], verbs: [get]}
- {apiGroups: [""], resources: [configmaps], resourceNames: [kube-root-ca.crt], verbs: [get]}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata: {name: sonic-switch}
roleRef: {apiGroup: rbac.authorization.k8s.io, kind: ClusterRole, name: sonic-switch}
subjects:
- {apiGroup: rbac.authorization.k8s.io, kind: Group, name: "sonic:switches"}
```

</details>

#### 2.1.3. Updates

**New password.** The server accepts the old and the new password during the update, so no INSERT fails:

1. `ALTER USER countersyncd ADD IDENTIFIED BY '<new password>'`
2. Create the Secret `hft-credentials-2`, enter this name in the manifest, and apply it.
3. When `kubectl -n sonic rollout status daemonset/hft` reports success: `ALTER USER countersyncd RESET AUTHENTICATION METHODS TO NEW`

**New image.** Enter it in the manifest, and apply it.

**New options.** Enter them in the manifest, give the ConfigMap the new name `hft-options-2` in both places, and apply it.

**New certificate.** If the same CA has signed the new certificate of the server, nothing changes on the switches. ClickHouse uses it after `SYSTEM RELOAD CONFIG`. A new CA needs a new Secret, like a new password. Replace the certificate of the server during this update: each container only trusts the old or the new CA, and drops its values until the server has the right certificate.

Every change of the manifest restarts the container. No values are stored during this time, which was 11 s in the test.

### 2.2. Data plane

```mermaid
flowchart LR
    module["Kernel module"] -- "IPFIX" --> socket["Netlink socket<br/>256 MiB"]
    subgraph countersyncd ["countersyncd"]
        direction LR
        decode("Receive<br/>and decode") --> collect("Collect<br/>32 MiB or 100 ms") --> encode("Encode and<br/>compress") --> send("Send<br/>up to 128 at once")
    end
    socket --> decode
    send == "HTTPS" ==> server[("ClickHouse")]
```

1. **Kernel module.** The module of the ASIC vendor receives the samples as IPFIX records, and sends them through a generic netlink socket. It is part of the HFT HLD.
2. **Receive and decode.** `countersyncd` reads the messages, and decodes each counter to a 64-bit number.
3. **Collect.** It collects 32 MiB of values, or the values of 100 ms if these are less. At 140 million values per second, this takes 30 ms and results in 33 INSERTs per second.
4. **Encode and compress.** All samples of a template become one block. It has the sampling time of each sample, a base for each counter, and a 32-bit offset for each value. The server adds both numbers again, so the values stay exact. If an offset does not fit into 32 bits, a new block starts. Zstd compresses the blocks.
5. **Send.** Each INSERT is one HTTPS request. The server replies when all tables have the data. Up to 128 INSERTs are in flight at the same time, which is enough for an RTT of 200 ms.

`countersyncd` only sends the names of the counters once per template, before its first values. The existing outputs, such as COUNTERS_DB and OpenTelemetry, work as before.

#### 2.2.1. No loss

While the server is slow, the values wait in memory. At 140 million values per second, this is enough for about 4 s:

| Place | Size | Time |
| ----- | ---- | ---- |
| INSERTs in flight, compressed | 128 times 32 MiB of values | 3.8 s |
| Netlink socket | 256 MiB | 0.2 s |

In a test, a server that stopped for 3 s caused no loss. `countersyncd` never needed more than 1.7 GiB of memory.

Values are only lost in these cases, and the log shows each of them:

| Case | Log |
| ---- | --- |
| The server is slow for a longer time, and the kernel drops messages | `Netlink receive buffer full (ENOBUFS)` |
| The server cannot be reached | The number of dropped values, `discarded_points` |
| An INSERT fails, for example after the timeout of 45 s. It is not repeated, because the server may already have stored it | An error, and `unacked_points` does not return to 0 |
| `countersyncd` crashes, or does not run, for example during an update | A new `run_id` |

A power failure of the server can also lose the last seconds, unless `fsync` is enabled, see [ClickHouse](#42-clickhouse).

#### 2.2.2. Always enabled

- **`countersyncd` ends.** The container ends with it, and Kubernetes starts it again. This took 12 s in the test. If this happens several times, Kubernetes waits longer before each start, up to 5 minutes.
- **The server cannot be reached.** With the policy `drop-and-reconnect`, `countersyncd` keeps running. It tries again after up to 1 s, and doubles this delay with every attempt, up to 30 s.
- **The cluster cannot be reached.** The container keeps running, and can also restart.
- **The switch restarts.** The container starts when the switch has joined the cluster again. By default, SONiC waits 5 minutes before it joins. For an earlier start, reduce `join_latency_on_boot_seconds` in `/etc/sonic/remote_ctr.config.json`.
- **Users run many queries.** Queries only run on the server, and never on the switch. The server limits their CPU threads, memory and number, so that enough remains for the INSERTs, see [ClickHouse](#42-clickhouse). INSERTs have no such limit.

## 3. Tables in ClickHouse

### 3.1. Data model

`countersyncd` only writes to `layouts` and `samples`. `samples` does not store anything itself. It passes every block on to materialized views, which rearrange it: the values of one counter are next to each other in `curves`, the sampling times of a template are in `times`, and a summary of each counter is in `summaries`.

| Table | One row is | Kept for | Bytes per value |
| ----- | ---------- | -------- | --------------: |
| `layouts` | A template: the names of its counters | always | negligible |
| `samples` | A block as it arrives | not stored | 0 |
| `curves` | The values of one counter in a block | 3 days | 0.56 |
| `times` | The sampling times of a block | 10 days | 0.001 |
| `summaries` | The first, last and highest value and the largest increase of one counter in a block | 10 days | 0.025 |

For example, a template has two counters, and a block has three samples. `layouts` has the names of the counters (shortened):

| `layout_id` | `fields` |
| ----------- | -------- |
| 1 | (Ethernet0, SAI_PORT_STAT_IF_IN_OCTETS), (Ethernet8, SAI_PORT_STAT_IF_IN_OCTETS) |

`samples` receives one row for the block. The server has added the bases and offsets, so `counters` has the values, one list per sample:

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

All tables also have the columns `source`, which is the switch, and `run_id`, which is new for every start of `countersyncd`. Together with `layout_id`, they identify the layout.

### 3.2. Definition

These statements and the [views for queries](#33-queries) are the file `crates/countersyncd/src/actor/clickhouse/tables.sql` of sonic-swss. It was tested with ClickHouse 26.8:

```sh
clickhouse-client --query "CREATE DATABASE hft"
clickhouse-client --database hft --queries-file tables.sql
```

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

| Decision | Reason |
| -------- | ------ |
| One row per counter and block | A query only reads the counters that it asks for. An overview of 64 counters for 10 s reads 14 MB instead of 2.7 GB. The values take 0.6 instead of 2.0 bytes, because similar numbers are next to each other |
| Sampling times in their own table | All counters of a template have the same sampling times, but each template has its own. One copy per block is exact and takes almost no space |
| Summaries in their own table | They remain when the values are deleted, and queries for long ranges only read them |
| One partition per hour | The server deletes whole files, and queries skip the hours outside their range |
| Delete by the time of arrival (`received`) | A wrong clock of a switch cannot delete values too early or keep them forever |
| `index_granularity_bytes`, `use_primary_key_cache` | Read less for a short range, and limit the memory of the index |
| `merge_selector_base`, files of at most 4 GiB | Fewer rounds of merging. Every value is written about 4 times in total |
| `auto_statistics_types` = '' | A query with a JOIN does not read the statistics of all files first |
| Views run with the rights of their creator | The account of the switches only needs INSERT on `layouts` and `samples` |

### 3.3. Queries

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

`per_second` is the average increase in the step. `largest_increase` is the largest one from a sample to the next, so it still shows bursts that the average hides. Steps should be 1 s or longer. A usual way to work is to find the interesting time with `overview`, and then to read every value around it with `series`.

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

## 4. Configuration options

### 4.1. countersyncd

Only the first two options are required. All of them can be set in the ConfigMap: `--clickhouse-batch-bytes` is `COUNTERSYNCD_CLICKHOUSE_BATCH_BYTES`, for example.

| Option | Default | Range | Meaning |
| ------ | ------- | ----- | ------- |
| `--enable-clickhouse` | off | | Start the export |
| `--clickhouse-endpoint` | | HTTPS URL | **Host** and port of the server |
| `--clickhouse-connect-addr` | | IP:port | Connect to this address instead of resolving the host name |
| `--clickhouse-user` | `default` | | **Username** |
| `--clickhouse-password-file` | | | File with the **password** |
| `--clickhouse-ca-file` | | PEM file | **CA certificate**, in addition to those of the system |
| `--clickhouse-batch-bytes` | 32 MiB | 1 to 256 MiB | **Batch size**: values per INSERT, 8 bytes each |
| `--clickhouse-flush-ms` | 100 | 1 to 5,000 | Longest time in ms to collect a batch |
| `--clickhouse-in-flight` | 128 | 1 to 256 | **Parallel connections**: limit of INSERTs at the same time, each on its own connection. A near server only gets about 10 |
| `--clickhouse-zstd-level` | −14 | −131,072 to 22 | **Compression level** of Zstd, which is the only method. Lower is faster, higher is smaller |
| `--clickhouse-request-timeout-seconds` | 45 | 1 to 900 | Timeout of an INSERT |
| `--clickhouse-transport-error-policy` | `stop` | `stop`, `drop-and-reconnect` | What to do when the server cannot be reached or is overloaded: end, or drop values and try again. Use `drop-and-reconnect` for permanent operation |
| `--clickhouse-source` | host name | | Name of the switch in the tables. With several ASICs, each `countersyncd` needs its own |
| `--clickhouse-database`, `--clickhouse-table`, `--clickhouse-layout-table` | `hft`, `samples`, `layouts` | | Where to insert |
| `--clickhouse-report-seconds` | 60 | 1 to 3,600 | Interval of the log message with the numbers of stored and dropped values |
| `--netlink-rcvbuf` | 128 MiB | | Buffer of the netlink socket, for all outputs. Linux doubles it |

`--clickhouse-password` and the environment variable `CLICKHOUSE_PASSWORD` take the password itself. Use the file instead: every user of the switch can see the option in the process list, and `show techsupport` collects it.

**Without Kubernetes**, the same variables are set in `/etc/sonic/hft/hft.env`, and `sudo config feature state hft enabled` starts the container of the SONiC image. The password is in a file that only root can read. Its name has to end in `.key`, because `show techsupport` leaves these files out:

```sh
COUNTERSYNCD_ENABLE_CLICKHOUSE=true
COUNTERSYNCD_CLICKHOUSE_ENDPOINT=https://clickhouse.example:8443
COUNTERSYNCD_CLICKHOUSE_CA_FILE=/etc/sonic/hft/ca.crt
COUNTERSYNCD_CLICKHOUSE_USER=countersyncd
COUNTERSYNCD_CLICKHOUSE_PASSWORD_FILE=/etc/sonic/hft/clickhouse.key
COUNTERSYNCD_CLICKHOUSE_TRANSPORT_ERROR_POLICY=drop-and-reconnect
```

### 4.2. ClickHouse

**HTTPS.** Only this port is open to the network. The other ports of ClickHouse only accept connections from the server itself, as long as `listen_host` is not set. Keep the certificate in the section `openSSL`. ClickHouse 26.8 accepted connections without encryption when it was in `protocols` instead:

```xml
<clickhouse>
    <openSSL>
        <server>
            <certificateFile>/etc/clickhouse-server/server.crt</certificateFile>
            <privateKeyFile>/etc/clickhouse-server/server.key</privateKeyFile>
        </server>
    </openSSL>
    <protocols>
        <plain_http>
            <type>http</type>
        </plain_http>
        <https>
            <type>tls</type>
            <impl>plain_http</impl>
            <host>0.0.0.0</host>
            <port>8443</port>
        </https>
    </protocols>
</clickhouse>
```

**Limits for queries.** Users get an account that can only read. Its queries together use at most a third of the CPU threads and 48 GB of memory, so that enough remains for the INSERTs. These numbers are for a server with 48 threads and 128 GB of memory. At most 24 queries run at the same time, and the others wait:

```sql
CREATE RESOURCE cpu (MASTER THREAD, WORKER THREAD);
CREATE RESOURCE query_slots (QUERY);
CREATE WORKLOAD all;
CREATE WORKLOAD queries IN all SETTINGS max_cpus = 16, max_concurrent_queries = 24;

CREATE SETTINGS PROFILE hft_reader SETTINGS
    workload = 'queries' CONST, use_concurrency_control = 1 CONST, max_memory_usage = 2000000000 CONST;
CREATE USER reader IDENTIFIED BY '<password>' SETTINGS PROFILE hft_reader;
GRANT SELECT ON hft.* TO reader;
```

**History and compression.** Change these in `tables.sql` before you create the tables:

| Setting | Default | Meaning |
| ------- | ------- | ------- |
| `TTL` of `curves` | 3 days | **History** of every value, at least 1 day. It decides the [disk space](#55-history-and-disk-space) |
| `TTL` of `times` and `summaries` | 10 days | History of the summaries. `times` has to stay as long as both other tables |
| `CODEC` of `values` | `Delta, ZSTD(1)` | **Compression on disk.** `ZSTD(3)` takes 7% less space and `ZSTD(6)` 11% less, for more CPU time |
| `fsync_after_insert`, `fsync_part_directory` | off | A power failure of the server can lose the last seconds, as usual for ClickHouse. Set both to 1 if the disks have a protected write cache |

If distant switches share a server, its setting `max_concurrent_queries` (1,000 by default) should allow 128 INSERTs for each of them.

## 5. Performance report

All results are with the default parameters. The switch at full load and the server with queries were tested separately, see [Test plan](#6-test-plan).

### 5.1. Summary

No value was lost at full load, and queries did not slow down the export:

| Requirement | Result |
| ----------- | ------ |
| 140 million values per second without loss | 150.5 million values per second. All of the 84 billion values were stored |
| Insert and query in parallel | 140 million values and 17 queries per second at the same time. This is scaled up from a test with a third of both |
| Every value for at least 24 hours | 7.1 TB for 24 hours. The default of 3 days needs a disk of 30 TB |

This takes:

|                 | Switch | Server |
| --------------- | ------ | ------ |
| CPU             | 3.4 of 16 threads (21%) | 37 of 48 threads: 17 for the INSERTs, and 20 more with queries |
| Memory          | 0.6 GiB, or 1.2 GiB with an RTT of 200 ms | 16 GB. The rest of the 128 GB caches files |
| Network         | Sends 1.7 Gbit/s | Receives 1.7 Gbit/s, and sends 3.9 Gbit/s of query results |
| Disk writes     | None | 350 MB/s |
| Disk reads      | None | 100 MB/s |
| Compression     | 5.7:1 on the network | 14:1 on the disk |
| Disk space      | None | 0.30 TB for 1 hour |

The CPU and the memory of the switch were measured at 150.5 million values per second. The numbers of the server are three times the results of a test with a third of the load, a third of the hardware, and 4 users who query all the time. At full load, this corresponds to 12 such users. The network (including the overhead of the protocols), the compression and the disk space are for recorded port counters.

### 5.2. Switch at full load

In setup A, a generator on the switch took the place of the ASIC, and ClickHouse kept the values in the memory of the test server. Each test had 84 billion values and took more than 9 minutes:

|                                          | 64-bit counters | Mixed widths  | 64-bit counters, 200 ms more RTT |
| ---------------------------------------- | --------------: | ------------: | -------------------------------: |
| Values sent per second                   |   150.5 million | 150.5 million |                    149.6 million |
| Values stored per second                 |   150.5 million | 150.5 million |                    149.4 million |
| Values lost                              |               0 |             0 |                                0 |
| CPU of `countersyncd`, of 16 threads     |       3.4 (21%) |     3.1 (20%) |                        4.2 (26%) |
| Memory of `countersyncd`, highest        |         0.6 GiB |       0.7 GiB |                          1.2 GiB |
| Memory bandwidth of the switch           |       12.6 GB/s |     11.3 GB/s |                        14.9 GB/s |
| Network                                  |      2.9 Gbit/s |    2.9 Gbit/s |                       2.9 Gbit/s |
| Compression on the network               |           3.4:1 |         3.4:1 |                            3.4:1 |
| INSERT confirmed after, median and 99%   | 0.19 and 0.29 s | 0.19 and 0.27 s |                  0.60 and 1.46 s |

- **Disk.** `countersyncd` does not write the values to the disk of the switch.
- **Network.** The generated values compress less than recorded ones. With recorded port counters, a full switch needs 1.7 Gbit/s on average and 2.4 Gbit/s at peak. This is more than a management port with 1 Gbit/s can carry, so the switch has to reach the server through a front panel port.

### 5.3. Server with INSERTs and queries

In setup B, the server had about a third of the recommended hardware and got a third of the full load. Every user sends the next query as soon as the last one has ended. All queries together may use a third of the CPU threads, see [ClickHouse](#42-clickhouse):

|                                        |      No queries |          1 user |         4 users |        16 users |
| -------------------------------------- | --------------: | --------------: | --------------: | --------------: |
| Values stored per second               |    46.7 million |    46.7 million |    46.7 million |    46.7 million |
| INSERT confirmed after, median and 99% | 0.16 and 1.5 s  | 0.19 and 1.7 s  | 0.24 and 1.1 s  | 0.26 and 1.1 s  |
| Queries per second                     |               0 |             3.7 |             5.6 |             6.8 |
| Rows returned per second               |               0 |     3.4 million |     5.3 million |     6.5 million |
| CPU, of 15 threads                     |             5.7 |             9.2 |            12.4 |            13.0 |
| Memory of ClickHouse, highest          |          4.1 GB |          5.5 GB |          5.3 GB |          6.0 GB |
| Disk writes                            |        125 MB/s |        107 MB/s |        108 MB/s |        107 MB/s |
| Disk reads                             |         24 MB/s |         29 MB/s |         33 MB/s |         38 MB/s |
| Network, received                      |     0.52 Gbit/s |     0.52 Gbit/s |     0.52 Gbit/s |     0.53 Gbit/s |
| Network, sent                          |               0 |     0.85 Gbit/s |     1.29 Gbit/s |    not measured |

- **Queries do not slow down the export.** The server stores all values at the rate at which they arrive, and confirms them within about the same time.
- **The limit for queries is necessary.** Every INSERT creates new files, which the server merges in the background. With the limit, there were 70 to 140 files at any time, with and without queries. Without it, 16 users slowed down the merges, and there were 500 files after 6 minutes. ClickHouse delays INSERTs when there are 1,000.
- **Disk writes.** Large files are only merged every few minutes, so the numbers of short tests differ. Over a longer time, the server writes 2.5 bytes per value, which is 350 MB/s at full load.
- **Full load.** A full server is like three of these, so the [summary](#51-summary) has three times the numbers for 4 users.

### 5.4. Query times

Setup B again, while values arrive. The queries ask for the latest values of random ports. Median and 95%, in seconds:

| Range | Result      | Counters |      1 user |     4 users |  16 users |
| ----- | ----------- | -------: | ----------: | ----------: | --------: |
| 10 ms | every value |        8 | 0.07 / 0.10 | 0.11 / 0.39 | 1.3 / 2.3 |
| 10 ms | every value |       64 | 0.11 / 0.14 | 0.16 / 0.46 | 1.4 / 2.4 |
| 10 ms | every value |      512 | 0.13 / 0.18 | 0.22 / 0.57 | 1.4 / 2.8 |
| 1 s   | every value |        8 | 0.12 / 0.17 | 0.30 / 0.88 | 1.6 / 2.4 |
| 1 s   | every value |       64 | 0.27 / 0.35 | 0.46 / 1.4  | 1.8 / 2.9 |
| 1 s   | every value |      512 | 0.62 / 0.77 | 1.0 / 1.8   | 2.7 / 4.7 |
| 10 s  | every value |        8 | 0.19 / 0.24 | 0.52 / 1.2  | 1.9 / 3.1 |
| 10 s  | every value |       64 | 0.72 / 0.90 | 1.3 / 2.3   | 2.6 / 3.6 |
| 10 s  | overview    |        8 | 0.06 / 0.11 | 0.14 / 0.50 | 1.3 / 2.1 |
| 10 s  | overview    |       64 | 0.10 / 0.13 | 0.32 / 0.93 | 1.6 / 3.0 |
| 10 s  | overview    |      512 | 0.18 / 0.22 | 0.73 / 1.9  | 2.8 / 4.2 |
| 1 min | overview    |        8 | 0.08 / 0.11 | 0.19 / 0.58 | 1.5 / 2.9 |
| 1 min | overview    |       64 | 0.16 / 0.23 | 0.60 / 1.6  | 2.5 / 4.2 |
| 1 min | overview    |      512 | 0.41 / 0.57 | 2.6 / 3.8   | 6.2 / 9.8 |

- **16 users.** The server of this test ran at most 8 queries at the same time. The others waited, and this time is included.
- **Earlier values.** They come from the disk. With 4 users, the medians were 0.1 to 1.6 s, and 95% of the queries took less than 4.2 s.
- **Large results.** Every value of 512 counters took 3.4 s for 10 s (50 million values), and 19 s for 1 minute (298 million values). These queries needed less than 1 GB of memory, because the server sends the values while it reads them.
- **Long history.** Queries are not slower with as many files as 3 days of values and 10 days of summaries have. An overview of 64 counters from five days ago took 0.3 s for one hour and 3.2 s for one day. This was tested without INSERTs, and most of the files were in memory.

### 5.5. History and disk space

On the disk, a value takes about 0.6 bytes instead of 8, together with its sampling time and its summary. It takes more when the counters change more often, so two recordings of ports were measured. "Typical" has the bytes received, the bytes sent and the drops, and 22% of the values differ from the one before. "Worst case" only has the bytes received on busy ports, and 46% of the values differ.

|                                         |  Typical | Worst case |
| --------------------------------------- | -------: | ---------: |
| Compression on the disk                 |     14:1 |        7:1 |
| Compression on the network              |    5.7:1 |      3.6:1 |
| Disk space for 1 hour                   |  0.30 TB |    0.60 TB |
| Disk space for 24 hours                 |   7.1 TB |      14 TB |

The history decides the size of the disk. It should be at most 80% full:

| Every value for | Summaries for | Used, typical | Disk, typical | Used, worst case | Disk, worst case |
| --------------- | ------------- | ------------: | ------------: | ---------------: | ---------------: |
| 1 day           | 10 days       |         10 TB |         13 TB |            19 TB |            24 TB |
| 3 days (default) | 10 days      |         24 TB |         30 TB |            47 TB |            59 TB |
| 10 days         | 10 days       |         72 TB |         90 TB |           145 TB |           181 TB |

The server deletes a file when all of its values have expired. A file has values of up to one hour, so they remain up to about one hour longer.

### 5.6. Server hardware

One switch at full load needs this server:

|                     | Typical | Worst case |
| ------------------- | ------- | ---------- |
| CPU                 | 24 cores, 48 threads. 3.4 GHz or more on all cores, or more cores if they are slower. An L3 cache of 60 MB or more | 32 cores, 64 threads. Same speed and cache |
| Memory              | 128 GB on all memory channels | Same |
| Disks               | SSDs that can write 500 MB/s all the time. NVMe is not needed | 800 MB/s |
| Writes per day      | 30 TB | 58 TB |
| Network             | 10 GbE | 10 GbE |

- **Several switches.** Everything except the memory grows with the number of values per second. For every 1,000 counters of 100 µs, a server needs 1.2 CPU threads for the INSERTs, 1.7 TB for the default history, 25 MB/s of disk writes, and 0.12 Gbit/s.
- **Other programs.** Do not share the server with other heavy loads. ClickHouse needed 37% more CPU time when another program filled the L3 cache, and 28% more when it used up the memory bandwidth.

## 6. Test plan

### 6.1. Test architecture

```mermaid
flowchart TB
    subgraph a ["Setup A: testbed of sonic-mgmt"]
        direction LR
        subgraph dut ["Switch, virtual or real"]
            direction LR
            source["ASIC, or a generator<br/>in its place"] == "netlink<br/>socket" ==> countersyncd("countersyncd<br/>in the hft container")
        end
        subgraph host ["Test server"]
            direction TB
            minikube["minikube<br/>Kubernetes master"]
            subgraph ptf ["PTF container"]
                cha[("ClickHouse")]
            end
        end
        minikube -. "deploys and configures" .-> countersyncd
        countersyncd == "HTTPS" ==> cha
    end
    subgraph b ["Setup B: database server"]
        direction LR
        replay["Recorded counters"] == "INSERTs" ==> chb[("ClickHouse")]
        clients["Users"] == "SELECT" ==> chb
    end
    a ~~~ b
```

| Setup | System under test | Used for |
| ----- | ----------------- | -------- |
| A. Testbed | The export of one switch, from the deployment to the stored values | Functional tests, and the performance of the export |
| B. Database server | ClickHouse with `tables.sql` on a disk | The performance of INSERTs and queries at the same time, compression, disks, and the functional tests F6 and F7 |

**Setup A** is a standard testbed of sonic-mgmt, with a virtual or a real switch. Everything else runs on its test server:

- **Kubernetes.** minikube is the master of the cluster, and the switch joins it, as in the existing [KubeSonic test](https://github.com/sonic-net/sonic-mgmt/tree/master/tests/kubesonic).
- **ClickHouse.** It runs in the PTF container, as InfluxDB does in the existing [HFT tests](https://github.com/sonic-net/sonic-mgmt/tree/master/tests/high_frequency_telemetry). The switch reaches it through the management network, or through a front panel port for high rates.
- **Source of the values.** An ASIC that supports HFT, or a generator on the switch. The generator takes the place of the ASIC, its kernel module and orchagent: it writes the templates to STATE_DB, and sends IPFIX messages through a netlink socket. With it, the tests also run on a virtual switch, and their rate does not depend on the ASIC. It is `crates/countersyncd/benches/ipfix_sender.cpp` in sonic-swss, and needs a `countersyncd` that was built with the Cargo feature `benchmark`.

Only the tests use minikube and the PTF container. The manifest, the commands, the accounts and the tables are the same as in a real [deployment](#211-deployment).

**Setup B** needs a machine of its own, because the test server of setup A also runs the neighbors of the switch. It replays recorded port counters as INSERTs, at the times at which a switch would send them.

### 6.2. Parameters

| Parameter | A. Functional tests | A. Performance | B. Performance |
| --------- | ------------------- | -------------- | -------------- |
| Switch | Virtual, with 6 CPU threads and 8 GB of memory | P1 to P3: real, with 16 CPU threads. P4: a development machine. P5: virtual | None |
| ClickHouse | In the PTF container | P1 to P3: on the test server, with the values in memory. P4 and P5: in the PTF container | On a disk that writes at most 167 MB/s, with 15 CPU threads at 3.4 GHz and 32 GiB of memory. This is about a third of the recommended server |
| Tables | `tables.sql` | P1 to P3: an earlier version, which takes the same INSERTs. P4 and P5: only the number and the sums of each counter | `tables.sql` |
| Options | Defaults, and those of the manifest | Defaults | INSERTs of 4.5 million values, about the same size as with the defaults |
| Counters | 14,004 in 4 templates | 14,004 in 4 templates | 15,072 in 10 templates |
| Values per second | 7 million | P1 to P4: up to 150.5 million, which is 7% above the requirement. P5: 56 million | 46.7 million, a third of the requirement |
| Values in total | 1.8 to 910 million | P1 to P4: 84 billion in more than 9 minutes. P5: 30 billion in 9 minutes | 17.9 billion in more than 6 minutes, and twice as many with 16 users |
| Width of the counters | 64 bits | 64 bits, or 64, 32, 48 and 24 bits in turn | 64 bits |
| Values that differ from the one before | 41% | 41% | 22% |
| RTT | Local | Local, or 200 ms more | Local |
| Users | None | None | 0, 1, 4 or 16. Each sends the next query as soon as the last one has ended |
| Queries | None | None | Random ports of all templates: 8 to 512 counters, 10 ms to 1 min, every value or overview, latest or earlier values |
| Limit for queries | None | None | 5 CPU threads, 8 queries at the same time, and 2 GiB of memory for each |

### 6.3. Procedure

Setup A, once:

1. Deploy the testbed as usual, with a SONiC image that was built with `INCLUDE_KUBERNETES=y`. The public images do not include Kubernetes.
2. Start minikube with Kubernetes 1.22.2, the version of SONiC, and let the switch join.
3. Copy the program `clickhouse` into the PTF container, or add it to the PTF image, as for InfluxDB. It is one file of 800 MB. Start it with HTTPS and the certificate of a test CA, and create the tables and the accounts.
4. Load the image of the `hft` container into the switch, and deploy it with the [commands](#211-deployment) of this document.

Functional tests:

1. The generator or the ASIC sends samples. Meanwhile, change, stop or break one part of the system.
2. Compare every stored value with the model of the generator. In longer tests, compare the number of stored values with the numbers of the generator and of the log.
3. Repair this part, and check that the export works again.

Performance of the export:

1. Start with empty tables and the default options. The memory of the PTF container is too small for all values of this test. Replace the materialized views by one that only keeps the number, the sum and the time-weighted sum of each counter. Then ClickHouse only needs 4 CPU threads and 3 GB of memory.
2. The generator sends all counters at a fixed rate for 9 minutes, and counts the messages that the kernel does not accept.
3. Wait until the server has confirmed the last INSERT. This time counts for the rate of stored values.
4. For each counter, compare the number, the sum and the time-weighted sum with an independent model of the generator.
5. Record CPU, memory and network of the switch and of the server every second.

Setup B:

1. Fill the tables with four minutes of values, so that there is a history.
2. Send the INSERTs on their schedule, while the users query all the time.
3. Measure how long after its scheduled time each INSERT is confirmed, and how long each query takes.
4. Record CPU, memory, disk and network of the server every second, and what the merges write until they are finished.
5. In a separate run, compare the results of queries with the recording.

### 6.4. Functional tests

F6 and F7 are from setup B. The other results are from setup A with a virtual switch and the generator, unless the test names something else. The switch ran a public image, to which the packages and files of `INCLUDE_KUBERNETES=y` were added.

**Values:**

| No. | Requirement | Test | Result |
| --- | ----------- | ---- | ------ |
| F1  | R2 | Compare each of 1.8 million stored values with the model of the generator | All equal |
| F2  | R2 | The same for mixed widths, on a development machine | All equal |
| F3  | R2 | The [HFT tests](https://github.com/sonic-net/sonic-mgmt/blob/master/docs/testplan/HFT-test-plan.md) of sonic-mgmt with a real ASIC and the export enabled | 10 of 10 passed, with an earlier version of the export |
| F4  | R2 | Stop the server for 3 s at 140 million values per second, on a development machine | No loss |
| F5  | R2 | Unit tests: values that do not fit into a 32-bit offset, new templates, unavailable server, both error policies, limits, shutdown | Passed |
| F6  | R2, R3 | Compare the results of both views with a recording of ten templates that have different sampling times | 24 million values and 57,810 rows are equal |
| F7  | R4 | Keep values for minutes instead of days, while more of them arrive | Expired values disappear, their summaries remain, and the tables stop growing |

**Operation:**

| No. | Requirement | Test | Result |
| --- | ----------- | ---- | ------ |
| F8  | R5 | Deploy with the manifest | `countersyncd` runs after 7 s, and Kubernetes reports the container as ready after 21 s |
| F9  | R5 | Delete the DaemonSet while values arrive | `countersyncd` first sends what it has collected, and ends within 5 s. All of the 42 million values that it received are stored |
| F10 | R5 | Kill `countersyncd` twice | It runs again after 12 s. The second time, Kubernetes waits longer, and it takes about 30 s |
| F11 | R2, R5 | Restart the server, and later stop it for 20 s, while values arrive | `countersyncd` keeps running and reconnects by itself. Its log accounts for all of the 702 million values: stored, dropped or not confirmed |
| F12 | R5 | Roll out a new image and a new option, and take the option back with `kubectl rollout undo` | The new image and the new option each take about 26 s. The values that are sent after each of the three steps are stored |
| F13 | R5 | Disconnect the switch from the cluster for 7 minutes. Then kill `countersyncd` | All of the 910 million values are stored. The container also starts again without the cluster, after 10 s |
| F14 | R5 | Restart the switch | The container starts by itself, and is ready 408 s later. With `join_latency_on_boot_seconds` = 30 instead of 300, this takes 134 s |
| F15 | R5 | `config reload` on the switch | The container keeps running, and exports again as soon as the templates are in STATE_DB |
| F16 | R5 | The switch leaves the cluster, and joins again | The container ends as in F9. It is ready again within 40 s after the switch has joined |
| F17 | R5 | Send the values through a front panel port | All 70 million values are stored, and all of this traffic uses the port |
| F18 | R5 | Export without Kubernetes, with `hft.env` | All values are stored |

**Security:**

| No. | Requirement | Test | Result |
| --- | ----------- | ---- | ------ |
| F19 | R5, R6 | Change the password while values arrive, then go back to the previous Secret with `kubectl rollout undo` | No INSERT fails. No values are received for 11 s, while the container restarts |
| F20 | R6 | Search for the password in the process list, the environment of all processes, the container runtime, the databases, the logs, the disk of the switch, and the archive of `show techsupport` | Only in the file in memory |
| F21 | R6 | Read, change and delete values with the account of the switches, and log in from another network | All refused |
| F22 | R6 | Use a server whose certificate comes from another CA | No connection, and nothing is stored |
| F23 | R6 | Use a wrong password, then roll out the right one | `countersyncd` ends with an error, then works again |
| F24 | R6 | From the switch, connect to the HTTPS port without encryption, and to the other ports of the server | Refused |
| F25 | R6 | On the switch, read the Secrets of the cluster as root, with the certificates of SONiC and of the kubelet | With the [rights](#212-data-security) in this document, only the Secret of its own container is readable |
| F26 | R5, R6 | Replace the certificate of the server while values arrive. Then use one of a new CA, with a new Secret | Same CA: all of the 210 million values are stored. New CA: the values that are sent after the update are stored |

### 6.5. Performance tests

| No. | Requirement | Test | Result |
| --- | ----------- | ---- | ------ |
| P1  | R1, R2 | Setup A with a real switch, 64-bit counters | 150.5 million values per second, no loss |
| P2  | R1, R2 | The same with mixed widths | 150.5 million values per second, no loss |
| P3  | R1, R2 | The same with 64-bit counters and 200 ms more RTT, and 12 more starts with this RTT | 149.4 million values per second, no loss in any of them |
| P4  | R1, R2 | Setup A with ClickHouse in the PTF container, and a development machine in place of the switch. 9 minutes each with 64-bit counters and with mixed widths | 150.5 and 146.5 million values per second, no loss |
| P5  | R1, R2 | Setup A with a virtual switch. 9 minutes with 64-bit counters | 56 million values per second, no loss. At higher rates, its emulated network card is too slow |
| P6  | R3, R5 | Setup B with 0, 1, 4 and 16 users | The same INSERT rate in all cases, and 3.7 to 6.8 queries per second. The number of files does not grow |
| P7  | R5 | Setup B with 16 users, without the limit for queries | The same INSERT rate for 6 minutes, but the merges fall behind |
| P8  | R3, R4 | Queries with as many files as 3 days of values and 10 days of summaries have, without INSERTs | Not slower than with a few minutes |

### 6.6. Not tested yet

- A server with physical disks at the full load, with queries, for at least 24 hours. Its numbers in this document are scaled up from a third of the load. Without queries, an earlier version with other options stored the full load on physical disks for 10 minutes without loss.
- Kubernetes and ClickHouse in the PTF container together with a real switch. The functional tests used a virtual switch. In the tests with a real one, `countersyncd` was started by hand, and ClickHouse ran on the test server itself.
- Queue and buffer counters. The recordings only have port counters, so the size of others on disk is unknown.
- An RTT of more than 200 ms, connections that lose packets, and several switches with one server.

The tests ran with separate scripts. They still have to be added to sonic-mgmt.

## References <!-- omit in toc -->

| Repository | Pull request | Content |
| ---------- | ------------ | ------- |
| sonic-swss | [#5284](https://github.com/sonic-net/sonic-swss/pull/5284) | Export to ClickHouse, `tables.sql`, and faster receiving and decoding |
| sonic-buildimage | [#30211](https://github.com/sonic-net/sonic-buildimage/pull/30211) | The `hft` container |

- [High frequency telemetry HLD](high-frequency-telemetry-hld.md)
- [Kubernetes support in SONiC](../kubernetes/Kubernetes-support.md)
- [ClickHouse: HTTP interface](https://clickhouse.com/docs/interfaces/http)
- [ClickHouse: MergeTree tables](https://clickhouse.com/docs/engines/table-engines/mergetree-family/mergetree)
- [ClickHouse: workload scheduling](https://clickhouse.com/docs/operations/workload-scheduling)
