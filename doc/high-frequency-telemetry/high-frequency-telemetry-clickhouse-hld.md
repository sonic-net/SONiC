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
    - [3.1.1. Blocks](#311-blocks)
    - [3.1.2. Tables](#312-tables)
    - [3.1.3. Example](#313-example)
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
  - [5.7. Several switches on one server](#57-several-switches-on-one-server)
  - [5.8. Interruptions](#58-interruptions)
  - [5.9. Test conditions](#59-test-conditions)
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

## Definitions/Abbreviations <!-- omit in toc -->

| Term     | Description |
| -------- | ----------- |
| HFT      | High frequency telemetry |
| Counter  | One statistic of one SAI object, for example `SAI_PORT_STAT_IF_IN_OCTETS` of `Ethernet0` |
| Value    | One counter at one sampling time, an unsigned 64-bit number |
| Template | The IPFIX template of a stream. It lists the counters that the ASIC samples at the same time |
| Sample   | The values of all counters of a template at one sampling time |
| Layout   | The list of counters in a template, as the database stores it |
| Batch    | The samples that `countersyncd` collects for one INSERT, from one or more templates |
| Block    | A group of samples of one template in a batch, see [Blocks](#311-blocks) |
| Run      | One start of `countersyncd`. The tables have its ID, `run_id` |
| Part     | Files in which ClickHouse stores some rows of a table. Every INSERT creates new parts, and the server merges small ones into larger ones in the background |
| RTT      | Round-trip time between the switch and the server |
| PTF      | Packet Test Framework. In a testbed of sonic-mgmt, its container is connected to the ports of the switch |

The [HFT HLD](high-frequency-telemetry-hld.md) describes how counters get from the ASIC to `countersyncd`. This document describes the complete system around it: how the export is deployed, how `countersyncd` sends every value to a ClickHouse server, and how the server stores the values and answers queries. The SAI API, CONFIG_DB, the YANG models and the CLI do not change.

## 1. Requirements

One switch with 512 ports samples its counters every 100 µs. How many counters an ASIC can deliver is not considered here.

| No. | Requirement |
| --- | ----------- |
| R1  | **Performance.** Export 140 million values per second from one switch. The rest of this document calls this full load |
| R2  | **No loss.** Store every value exactly as the ASIC reported it, with its sampling time |
| R3  | **Insert and query in parallel.** Users query old and new values while more of them arrive |
| R4  | **History.** Every value of the last 72 hours is available, compressed without loss. The server deletes older ones by itself |
| R5  | **Always enabled.** The export runs all the time, and queries do not slow it down |
| R6  | **Security.** Protect the credentials of the export, and the values on the network and on the server |
| R7  | **Several switches.** One database can have the values of many switches. Users can list these switches, and select values by their names |

**Counters per port.** 140 million values per second are 14,000 values in every interval of 100 µs. Divided by 512 ports, this is 27.3 counters per port:

| Counters per port | Values per 100 µs | Values per second |
| ----------------: | ----------------: | ----------------: |
|                27 |            13,824 |     138.2 million |
|                28 |            14,336 |     143.4 million |
|                29 |            14,848 |     148.5 million |

So the requirement is about 27 counters of every port at every sampling time. For example, these are 11 counters of the port and 2 counters of each of its 8 queues. The export reached 150.5 million values per second in the [tests](#5-performance-report), which is enough for 29 counters per port.

## 2. Architecture

The control plane deploys the export and configures it. The data plane moves the values from the ASIC to the database. A switch at full load needs a whole server. Switches with fewer counters can share one, see [Several switches](#57-several-switches-on-one-server). The servers have no replicas. If one does not work for more than a moment, its switches lose new values. If its disks are lost, its history is lost too.

```mermaid
flowchart TB
    subgraph control ["Control plane: Kubernetes"]
        direction LR
        daemonset["DaemonSet<br/>hft container, address of the server"] ~~~ configmap["ConfigMap<br/>options"] ~~~ secret["Secret<br/>CA certificate, username, password"]
    end
    subgraph data ["Data plane"]
        direction LR
        subgraph switch ["Switch"]
            direction LR
            asic["ASIC"] --> module["Kernel module"] == "netlink<br/>socket" ==> countersyncd("countersyncd<br/>in the hft container")
        end
        subgraph server ["Server of one or more switches"]
            clickhouse[("ClickHouse")]
        end
        switch == "HTTPS" ==> server
    end
    control -. "deploys and configures countersyncd" .-> data
    data == "SQL" ==> users(["Users and dashboards"])
```

### 2.1. Control plane

Kubernetes starts the `hft` container on the switches, and gives it the address, the CA certificate, the username and the password of its server. The counters and the polling interval are still configured in CONFIG_DB, as described in the [HFT HLD](high-frequency-telemetry-hld.md#74-config-db).

| Object | Content |
| ------ | ------- |
| DaemonSet `hft` | The image, the permissions and the resources of the container, which switches run it, and the address of their servers |
| ConfigMap `hft-options-1` | The other [options](#4-configuration-options). Nothing here is secret |
| Secret `hft-credentials-1` | `ca.crt`, `username` and `password.key` |

The ConfigMap and the Secret are immutable. A change gets a new object with the next number, so Kubernetes rolls it out like a new image, one switch after the other. The switch also keeps immutable objects in memory, so the container can restart while the cluster cannot be reached.

#### 2.1.1. Deployment

1. Set up the servers. In the DNS, every switch has a name for its server, for example `switch-1.clickhouse.example`. If switches share a server, their names have the same address. First only allow the account `default` on the server itself, and then enable HTTPS with a certificate for all names of the server, see [ClickHouse](#42-clickhouse). Create the [tables](#32-definition), and an account that can only log in from the switches of this server:

    ```sql
    CREATE USER countersyncd IDENTIFIED BY '<password>' HOST IP '<address or network of the switches>';
    GRANT INSERT ON hft.layouts TO countersyncd;
    GRANT INSERT ON hft.samples TO countersyncd;
    ```

2. In the cluster, create the Secret from two files: `password.key` with the password of this account, and `ca.crt` with the certificate of the CA. All servers use the same password and the same CA. Enter the domain of the servers, the image and the HwSKU of the switches in the manifest below. Apply it together with the [rights of the switches](#212-data-security):

    ```sh
    kubectl create namespace sonic
    kubectl -n sonic create secret generic hft-credentials-1 \
        --from-literal=username=countersyncd --from-file=password.key --from-file=ca.crt
    kubectl -n sonic patch secret hft-credentials-1 -p '{"immutable":true}'
    kubectl apply -f switch-rights.yaml -f hft.yaml
    ```

3. Every switch joins the cluster once. This needs:

    - A SONiC image that was built with `INCLUDE_KUBERNETES=y`, see [Kubernetes support](../kubernetes/Kubernetes-support.md). Its feature `hft` has to be disabled, see below.
    - The [certificate and the key of the switch](#212-data-security).
    - The certificate of the CA of the cluster, as `cluster-ca.crt`. With kubeadm, it is `/etc/kubernetes/pki/ca.crt` on the master. The first commands give it to `ctrmgrd`, the program of SONiC that joins the cluster.

    ```sh
    sudo cp cluster-ca.crt /etc/sonic/credentials/
    sudo mkdir -p /etc/systemd/system/ctrmgrd.service.d
    printf '[Service]\nEnvironment=REQUESTS_CA_BUNDLE=/etc/sonic/credentials/cluster-ca.crt\n' |
        sudo tee /etc/systemd/system/ctrmgrd.service.d/ca.conf
    sudo systemctl daemon-reload
    sudo systemctl restart ctrmgrd
    sudo config kube server insecure off &&
        sudo config kube server ip <address of the cluster> &&
        sudo config kube server disable off &&
        sudo config save -y
    ```

    The commands only set the address after they have turned on the check of the [certificate of the cluster](#212-data-security). YANG validation has to be off for them, which is the default. Otherwise, `insecure off` fails on a new switch.

    SONiC adds its HwSKU as a label to its node. Kubernetes then starts the container on all switches with the HwSKU of the manifest.

    An update of the SONiC image deletes `ca.conf`, and then the switch cannot join any more. Repeat the commands from `sudo mkdir` to `sudo systemctl restart ctrmgrd`.

4. Check that the values arrive. A stream has to be enabled in [CONFIG_DB](high-frequency-telemetry-hld.md#74-config-db). Then `SELECT * FROM hft.switches` on the server shows every switch with the time of its newest value. Kubernetes only reports that `countersyncd` runs, and not whether it can export.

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
  HFT_CONFIG_FILE: /dev/null  # Ignore old options in /etc/sonic/hft/hft.env of a switch
  COUNTERSYNCD_ENABLE_CLICKHOUSE: "true"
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
        - name: SWITCH
          valueFrom:
            fieldRef: {fieldPath: spec.nodeName}
        - name: COUNTERSYNCD_CLICKHOUSE_ENDPOINT
          value: https://$(SWITCH).clickhouse.example:8443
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

- **Address of the server.** Kubernetes replaces `$(SWITCH)` in the manifest with the name of the node, which is the host name of the switch in lower case. A new switch only needs a server and the name in the DNS. A wrong entry in the DNS cannot send values to another server, because its certificate does not have the name of this switch. A certificate for `*.clickhouse.example` is easier to manage, but does not protect from this.
- **Name of the switch.** The tables have the host name. SONiC first calls every switch `sonic`, so `countersyncd` adds the MAC address to this name, for example `sonic-525400abcdef`. In a cluster, all host names are different anyway. If switches of several clusters share a server, their names also have to be different.
- **Choice of the switches.** SONiC adds the labels `hwsku`, `deployment_type` and `sonic_version` every time it joins. A label that is added by hand gets lost when the switch restarts, because SONiC then deletes its node and joins again. To choose a single switch, use `kubernetes.io/hostname`.
- **Feature `hft` of SONiC.** It has to stay disabled, which is its default. Otherwise SONiC also starts the container of its own image. This also happens with `config feature owner hft kube`, see [sonic-buildimage#31965](https://github.com/sonic-net/sonic-buildimage/issues/31965). If the feature has been enabled since the last restart of the switch, disable it, and run `sonic-db-cli STATE_DB HDEL "FEATURE|hft" system_state` before the deployment. With this field, a container of Kubernetes never starts `countersyncd`.
- **Image.** It needs a `countersyncd` with the export. The Cargo build of sonic-swss has it, the Bazel build does not have it yet. Without it, the container runs, but does not export anything.
- **Several ASICs.** The manifest is for switches with one ASIC. With several, SONiC runs one `hft` container for each ASIC, which needs the databases and the network namespace of this ASIC.
- **Version of Kubernetes.** The kubelet of SONiC has version 1.22, so the cluster needs version 1.22 to 1.24, see the [version skew policy](https://kubernetes.io/releases/version-skew-policy/). The tests used 1.22. These versions do not get security fixes any more.
- **Group 400.** This is the group `redis` of SONiC, which `countersyncd` needs to read STATE_DB. Older images have another number. On the switch, `stat -c %g /var/run/redis/redis.sock` shows it.
- **CPU.** There is no limit, because `countersyncd` lost values in a test in which it could only use a part of the CPUs. The requests are for a switch at full load. Lower them for a switch with fewer counters.

#### 2.1.2. Data security

| What | Protection |
| ---- | ---------- |
| Values on the network | `countersyncd` only accepts HTTPS. It checks the certificate of the server with the CA certificate, and sends nothing if the check fails |
| Values on the server | The account of the switch can add values, but not read, change or delete them. It can only log in from the addresses of the switches. Users have [their own account](#42-clickhouse), which can only read. The account `default`, which can do everything, can only log in on the server itself |
| Password on the switch | A file that only root can read, in memory and not on a disk. The password is not in the command line, the environment or the log of the container, and not in the archive of `show techsupport` |
| Password in the cluster | [Encrypt Secrets at rest](https://kubernetes.io/docs/tasks/administer-cluster/encrypt-data/). Without this, they are readable in the files of etcd. Only administrators may read Secrets or create Pods in this namespace |
| Certificate of a switch | A switch joins the cluster with the certificate `/etc/sonic/credentials/restapiserver.crt` and its key `restapiserver.key`. It should only have the rights below, and not those of an administrator. Then root on a switch can only read the Secrets of the Pods on this switch |
| Certificate of the cluster | The cluster decides which containers run on the switch. By default, `config kube` turns off the check of its certificate, and then every machine with its address could control the switch. The commands in [Deployment](#211-deployment) turn it on |
| Container | It only has the capability `NET_ADMIN`, which the netlink socket needs. It gets no Kubernetes token and opens no port |

If someone steals the password from a switch, it can only be used to add values, and only from the address of a switch to its own server. Switches that share a server also share the account, and every switch sends its name itself. So root on one of them could add values under the name of another one. If this matters, give them different servers.

The rights below are valid for all nodes of the cluster. So root on a switch could also remove other nodes, or stop their Pods. Only use this cluster for the switches.

<details>
<summary>Rights of the switches in the cluster, switch-rights.yaml</summary>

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

1. On every server: `ALTER USER countersyncd ADD IDENTIFIED BY '<new password>'`
2. Create the Secret `hft-credentials-2`, enter this name in the manifest, and apply it.
3. Wait until `kubectl -n sonic rollout status daemonset/hft` reports success, and check that new values of every switch arrive, as after the [deployment](#211-deployment). Until then, `kubectl -n sonic rollout undo daemonset/hft` goes back to the old password.
4. On every server: `ALTER USER countersyncd RESET AUTHENTICATION METHODS TO NEW`

**New image.** First compare its [`tables.sql`](#32-definition) with the one of the old image. If the tables are the same, enter the new image in the manifest, and apply it.

**New tables.** Otherwise, create the new tables in a second database, and give both accounts the same rights there. Put `COUNTERSYNCD_CLICKHOUSE_DATABASE` into a new ConfigMap, as for new options, and apply it together with the new image. The old history stays in the old database until it expires.

**New options.** Enter them in the manifest, give the ConfigMap the new name `hft-options-2` in both places, and apply it.

**New certificate.** If the same CA has signed the new certificate of the server, nothing changes on the switches. ClickHouse uses it after `SYSTEM RELOAD CONFIG`. A new CA needs a new Secret, like a new password. Replace the certificates of the servers during this update: each container only has the old or the new CA, and drops its values until the server has the right certificate.

All these updates restart the container, except a new certificate of the same CA. No values are stored during this time, see [Interruptions](#58-interruptions).

### 2.2. Data plane

```mermaid
flowchart TB
    subgraph switch ["Switch"]
        direction LR
        module["Kernel module"] -- "IPFIX" --> socket["Netlink<br/>socket"] --> countersyncd
        subgraph countersyncd ["countersyncd"]
            direction LR
            decode("Receive<br/>and decode") --> collect("Collect<br/>a batch") --> encode("Encode and<br/>compress") --> send("Send several<br/>at once")
        end
    end
    switch == "HTTPS" ==> server[("ClickHouse")]
```

1. **Kernel module.** The module of the ASIC vendor receives the samples as IPFIX records, and sends them through a generic netlink socket. It is part of the HFT HLD.
2. **Receive and decode.** `countersyncd` reads the messages, and decodes each counter to a 64-bit number. The templates for this are in STATE_DB.
3. **Collect.** It collects the samples of all templates in a batch, because a few large INSERTs cost the server much less than many small ones. A batch is sent when it is full. With few counters, it takes long to fill, so it is sent after a maximum time at the latest.
4. **Encode and compress.** The samples of each template in the batch become one or more [blocks](#311-blocks). A block has the sampling time of each sample, a base for each counter, and a 32-bit offset for each value. The server adds both numbers again, so the values stay exact. Zstd compresses the blocks.
5. **Send.** Each INSERT is one HTTPS request. The server replies when all tables have the data. Several INSERTs are in flight at the same time, which keeps the rate high if the server is far away.

`countersyncd` only sends the names of the switch and of the counters once per template, before its first values. It repeats them if the template is removed and loaded again, or if the export continues after an error. The existing outputs, such as COUNTERS_DB and OpenTelemetry, can run at the same time. All outputs share the receiving and decoding, so a slow server also delays the others.

#### 2.2.1. No loss

While the server is slow, or stops for a moment, the values wait in memory: first in the INSERTs that are in flight, and then in the buffer of the netlink socket. [Switch at full load](#52-switch-at-full-load) shows for how long this is enough.

Values can be lost in these cases:

| Case | Log |
| ---- | --- |
| The server is slow for a longer time, and the kernel drops messages | `Netlink receive buffer full (ENOBUFS)` |
| The server cannot be reached, or its disk is full | The number of dropped values, `discarded_points` |
| An INSERT fails, for example after a timeout. It is not repeated, because the server may already have stored all or a part of it | An error. Its values stay in `unacked_points`, which otherwise only has those in flight |
| The template of the values is not in STATE_DB, for example during `config reload` | `Dropping HFT data Sets without a live template` |
| An IPFIX message is not valid | `Dropping invalid HFT IPFIX message` |
| `countersyncd` does not run, for example during an update. When it is stopped, it first tries to send what it has collected, but only waits some seconds for the server. After a crash, these values are lost too | A new `run_id` |

A power failure of the server can also lose the newest values, unless `fsync` is enabled, see [ClickHouse](#42-clickhouse).

**Monitoring.** `countersyncd` regularly logs these numbers. `points` counts the values that the server has confirmed, and has to grow while a stream is enabled. `inserts`, `blocks` and `records` count the INSERTs, blocks and samples of these values. On the server, the view [`switches`](#33-queries) shows the time of the newest value of every switch that has values there, and so also which switches have stopped.

#### 2.2.2. Always enabled

- **`countersyncd` ends.** The container ends with it, and Kubernetes starts it again. If this happens several times, Kubernetes waits longer before each start. An error that does not go away by itself, such as a wrong password, also ends `countersyncd`.
- **The server cannot be reached, or its disk is full.** With the policy `drop-and-reconnect`, `countersyncd` keeps running. It tries again, and waits longer after every failed attempt, up to 30 s.
- **The cluster cannot be reached.** The container keeps running, and can also restart.
- **The switch restarts.** The container starts when the switch has joined the cluster again. By default, SONiC waits for some minutes before it joins. For an earlier start, reduce `join_latency_on_boot_seconds` in `/etc/sonic/remote_ctr.config.json`. In the tests with a virtual switch, this also worked after a warm and a fast reboot.
- **Users run many queries.** Queries only run on the server, and never on the switch. The server limits the CPU time of all queries together, the memory of each query, and how many run at the same time, see [ClickHouse](#42-clickhouse). The INSERTs have no such limits. In the [tests](#53-server-with-inserts-and-queries), the queries did not slow down the export.

[Interruptions](#58-interruptions) shows how long it took in the tests until values arrived again.

## 3. Tables in ClickHouse

### 3.1. Data model

#### 3.1.1. Blocks

The ASIC delivers one sample after the other. For example, a template has two counters, the received bytes of two ports. These are three of its samples:

| Time | Ethernet0 | Ethernet8 |
| ---: | --------: | --------: |
|  100 |        10 |         5 |
|  200 |        30 |         5 |
|  300 |        35 |         6 |

There are three ways to store these six values in a table:

| One row for  | Rows | First row               | Result |
| ------------ | ---: | ----------------------- | ------ |
| Each value   |    6 | 100, Ethernet0, 10      | Every value needs its own time and counter. This takes the most disk space, and the most CPU time for the INSERTs |
| Each sample  |    3 | 100, [10, 5]            | A query for Ethernet0 also has to read Ethernet8, and all other counters of the template. A column for each counter would avoid this, but then the columns of the table depend on the configured counters |
| Each counter |    2 | Ethernet0, [10, 30, 35] | A query can skip almost all other counters. The times are stored once, and similar values are next to each other, so this takes the least disk space |

The tables use the last way. [History and disk space](#55-history-and-disk-space) compares the three with numbers.

New samples arrive all the time. But an INSERT always creates new rows, and never adds values to a row that is already stored. So the history of a counter consists of many rows, and each of them has the values of a short time. For this, `countersyncd` divides the samples into **blocks**. A block is a group of samples of one template, in the order in which they arrive. Samples of other templates can arrive in between. Each block becomes one row for every counter of the template, and one list of times for all of them.

`countersyncd` collects the samples of all templates for a [short time](#41-countersyncd), and sends this **batch** with one INSERT. A new block starts in these cases:

| A new block starts | Reason |
| ------------------ | ------ |
| In every INSERT | The server stores the values of an INSERT in new rows |
| For every template | It has its own counters, and can have its own sampling times |
| Before a value that differs too much from the first one of its counter in the block | The switch sends 32-bit offsets instead of 64-bit values, so it has less to compress and to send. Within a block, a counter can increase by about 4 billion, or decrease by 268 million |
| Before a sample that is older than the last one | Queries find a block by its first and its last time. A sample is older if the clock of the switch was set back |

The second INSERT of the [example](#313-example) shows all four cases.

#### 3.1.2. Tables

`countersyncd` only writes to two tables. The names of a template go to `layouts`, before its first block. The blocks go to `samples`, which does not store anything itself. Materialized views, which are queries that the server runs for every INSERT, rearrange each block and write it to the other three tables. So the switch sends every value only once, and the server does the work to rearrange them.

```mermaid
flowchart LR
    countersyncd -- "Names of<br/>a template" --> layouts[("layouts")]
    countersyncd -- "Blocks" --> samples["samples<br/>(not stored)"]
    samples -- "Sampling<br/>times" --> times[("times")]
    samples -- "Values of<br/>each counter" --> curves[("curves")]
    curves -- "Summary of<br/>each counter" --> summaries[("summaries")]
```

| Table | One row is | Kept |
| ----- | ---------- | ---- |
| `layouts` | A template: the names of its switch and of its counters | Always |
| `samples` | A block as it arrives | Not stored |
| `times` | The sampling times of a block | For the whole history |
| `curves` | The values of one counter in a block | For the whole history |
| `summaries` | The first, last and highest value and the largest increase of one counter in a block | For the whole history |

With typical values, almost all of the disk space is for `curves`. If the blocks only have a few samples, `summaries` also needs much space. The history is a [setting](#42-clickhouse) of the tables.

#### 3.1.3. Example

The first INSERT of `switch-1` into `samples` has two blocks. Block 0 has the three samples from [above](#311-blocks). Block 1 has three samples of a second template with one counter, the bytes that wait in a queue. To keep the example short, the times are small numbers, each counter in `fields` only has its object and its statistic, and some columns are not shown.

**`layouts`** has the names. The other tables only have numbers instead: `layout_id` is the number of the template, and `field_position` is the position of the counter in `fields`, beginning with 1. For example, Ethernet8 is counter 2 of layout 1:

| `source` | `layout_id` | `fields` |
| -------- | ----------- | -------- |
| switch-1 | 1 | [(Ethernet0, SAI_PORT_STAT_IF_IN_OCTETS), (Ethernet8, SAI_PORT_STAT_IF_IN_OCTETS)] |
| switch-1 | 2 | [(Ethernet0\|3, SAI_QUEUE_STAT_CURR_OCCUPANCY_BYTES)] |

**`samples`** receives each block as one row. `counters` has one list per sample, in the order of the times. The server calculates it from the bases and offsets that `countersyncd` [sends](#22-data-plane):

| `block_no` | `layout_id` | `timestamps_ns` | `counters` |
| ---------- | ----------- | --------------- | ---------- |
| 0 | 1 | [100, 200, 300] | [[10, 5], [30, 5], [35, 6]] |
| 1 | 2 | [130, 230, 330] | [[0], [90], [10]] |

**`times`** has the sampling times of each block:

| `block_no` | `layout_id` | `first_ns` | `last_ns` | `timestamps_ns` |
| ---------- | ----------- | ---------- | --------- | --------------- |
| 0 | 1 | 100 | 300 | [100, 200, 300] |
| 1 | 2 | 130 | 330 | [130, 230, 330] |

**`curves`** has one row per counter and block. `values` has one value for each time of the block, in the same order:

| `block_no` | `layout_id` | `field_position` | `first_ns` | `last_ns` | `values` |
| ---------- | ----------- | ---------------- | ---------- | --------- | -------- |
| 0 | 1 | 1 | 100 | 300 | [10, 30, 35] |
| 0 | 1 | 2 | 100 | 300 | [5, 5, 6] |
| 1 | 2 | 1 | 130 | 330 | [0, 90, 10] |

For example, this is how to find the value of Ethernet8 at 300:

1. `layouts`: Ethernet8 is counter 2 of layout 1.
2. `times`: 300 is the third time of block 0, which belongs to layout 1.
3. `curves`: in block 0, the third value of counter 2 is 6.

The view [`series`](#33-queries) does this for the users.

**`summaries`** has four numbers instead of all values of a row in `curves`, so queries for a long time have much less to read:

| `layout_id` | `field_position` | `first_ns` | `last_ns` | `first_value` | `last_value` | `largest_increase` | `highest_value` |
| ----------- | ---------------- | ---------- | --------- | ------------- | ------------ | ------------------ | --------------- |
| 1 | 1 | 100 | 300 | 10 | 35 | 20 | 35 |
| 1 | 2 | 100 | 300 | 5 | 6 | 1 | 6 |
| 2 | 1 | 130 | 330 | 0 | 10 | 90 | 90 |

For a counter that only increases, the first and the last value and their times give the average rate. The other two show what happened in between: the queue was almost empty at both times, but 90 bytes waited in it for a moment.

**More blocks.** The second INSERT has a block for each of the four [cases](#311-blocks). Between 400 and 500, Ethernet0 receives 5 billion bytes. After 530, the clock of the switch is set back:

| `block_no` | `layout_id` | `timestamps_ns` | `counters` | Reason for a new block |
| ---------- | ----------- | --------------- | ---------- | ---------------------- |
| 4294967296 | 1 | [400] | [[40, 6]] | New INSERT |
| 4294967297 | 1 | [500, 600] | [[5000000040, 7], [5000000060, 7]] | Ethernet0 has increased by 5 billion |
| 4294967298 | 2 | [430, 530] | [[0], [20]] | Other template |
| 4294967299 | 2 | [480] | [[5]] | 480 is older than 530 |

- **Number of a block.** The upper 32 bits of `block_no` are the number of the INSERT, and the lower 32 bits are the number of the block in it. Both begin with 0, so the second INSERT begins with 2^32 = 4294967296. First come all blocks of one template, then those of the next one.
- **Bases and offsets.** They are the columns `origins` and `offsets32` in the [definition](#32-definition). The base of a counter is its first value in the block minus 2^28, so that later values can also be smaller. In block 4294967297, the base of Ethernet0 is 5000000040 - 268435456 = 4731564584, and its offsets are 268435456 and 268435476. For a first value below 2^28, the base wraps around at 2^64, as usual for unsigned 64-bit numbers. The server adds in the same way, so the values stay exact.
- **Rows.** As for the first INSERT, each block has one row in `times`, and one row per counter in `curves` and `summaries`. So the six values of Ethernet0 from both INSERTs are in three rows of `curves`: [10, 30, 35], [40] and [5000000040, 5000000060].

These columns are in several tables:

| Column | Meaning |
| ------ | ------- |
| `run_id` | The start of `countersyncd` that sent the block, not shown above. The numbers of the templates and blocks begin again with every start, so they are only unique together with it |
| `layout_id` | The number of the template. `countersyncd` assigns it, so it is not the ID in the IPFIX messages. A template gets a new number if it is removed and loaded again, for example by `config reload`, or if the export continues after an error. Its counters are then in several layouts, and the views combine them |
| `block_no` | The number of the block. It connects the values in `curves` with their times in `times` |
| `first_ns`, `last_ns` | The first and the last sampling time of the block, in ns since 1970. Queries use them to find the blocks in their range |
| `received` | When the server received the block, not shown above. The server deletes old blocks by this time |

Only `layouts` has the name of the switch, so it is not sent and stored with every value. This is how to select a switch without the [views](#33-queries):

```sql
SELECT count() FROM hft.curves WHERE run_id IN (SELECT run_id FROM hft.layouts WHERE source = 'switch-1');
```

### 3.2. Definition

These statements and the [views for queries](#33-queries) are the file `crates/countersyncd/clickhouse/tables.sql` of sonic-swss. The image of the `hft` container also has it. Take it from the image in the manifest, so that the tables match its `countersyncd`:

```sh
docker run --rm --entrypoint cat <registry>/docker-hft:<version> /usr/share/swss/clickhouse/tables.sql > tables.sql
```

On the server, these commands create the tables. They were tested with ClickHouse 26.8:

```sh
clickhouse-client --query "CREATE DATABASE hft"
clickhouse-client --database hft --queries-file tables.sql
```

```sql
CREATE TABLE layouts
(
    source String,
    run_id UUID,
    layout_id UInt64,
    fields Array(Tuple(object_name String, type_name String, stat_name String, type_id UInt32, stat_id UInt32))
)
ENGINE = MergeTree
ORDER BY (source, run_id, layout_id);

CREATE TABLE times
(
    run_id UUID,
    layout_id UInt64,
    block_no UInt64 CODEC(Delta(8), ZSTD(1)),
    first_ns UInt64 CODEC(Delta(8), ZSTD(1)),
    last_ns UInt64 CODEC(Delta(8), ZSTD(1)),
    timestamps_ns Array(UInt64) CODEC(Delta(8), ZSTD(1)),
    received DateTime DEFAULT now()
)
ENGINE = MergeTree
PARTITION BY toStartOfHour(toDateTime(intDiv(last_ns, 1000000000), 'UTC'))
ORDER BY (run_id, layout_id, first_ns)
TTL received + INTERVAL 3 DAY
SETTINGS ttl_only_drop_parts = 1, merge_with_ttl_timeout = 600, min_free_disk_bytes_to_perform_insert = 10737418240,
    min_bytes_for_wide_part = 536870912, index_granularity_bytes = 1048576, use_primary_key_cache = 1,
    auto_statistics_types = '';

CREATE TABLE curves
(
    run_id UUID,
    layout_id UInt64,
    field_position UInt32,
    block_no UInt64 CODEC(Delta(8), ZSTD(1)),
    first_ns UInt64 CODEC(Delta(8), ZSTD(1)),
    last_ns UInt64 CODEC(Delta(8), ZSTD(1)),
    values Array(UInt64) CODEC(Delta(8), T64, ZSTD(1)),
    received DateTime DEFAULT now()
)
ENGINE = MergeTree
PARTITION BY toStartOfHour(toDateTime(intDiv(first_ns, 1000000000), 'UTC'))
ORDER BY (run_id, layout_id, field_position, first_ns)
TTL received + INTERVAL 3 DAY
SETTINGS
    ttl_only_drop_parts = 1, merge_with_ttl_timeout = 600,
    min_free_disk_bytes_to_perform_insert = 10737418240,
    merge_selector_base = 12, max_bytes_to_merge_at_max_space_in_pool = 4294967296, min_bytes_for_wide_part = 536870912,
    index_granularity_bytes = 1048576, use_primary_key_cache = 1,
    auto_statistics_types = '';

CREATE TABLE summaries
(
    run_id UUID,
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
ORDER BY (run_id, layout_id, field_position, first_ns)
TTL received + INTERVAL 3 DAY
SETTINGS ttl_only_drop_parts = 1, merge_with_ttl_timeout = 600, min_free_disk_bytes_to_perform_insert = 10737418240,
    merge_selector_base = 12, max_bytes_to_merge_at_max_space_in_pool = 4294967296,
    min_bytes_for_wide_part = 536870912, use_primary_key_cache = 1, auto_statistics_types = '';

CREATE TABLE samples
(
    run_id UUID,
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
SELECT run_id, layout_id, block_no, timestamps_ns[1] AS first_ns, timestamps_ns[-1] AS last_ns, timestamps_ns
FROM samples;

CREATE MATERIALIZED VIEW samples_to_curves TO curves
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT
    run_id, layout_id, position AS field_position, block_no,
    timestamps_ns[1] AS first_ns, timestamps_ns[-1] AS last_ns, curve AS values
FROM samples
ARRAY JOIN arrayTranspose(counters) AS curve, arrayEnumerate(counters[1]) AS position;

CREATE MATERIALIZED VIEW curves_to_summaries TO summaries
DEFINER = CURRENT_USER SQL SECURITY DEFINER AS
SELECT
    run_id, layout_id, field_position, first_ns, last_ns, values[1] AS first_value, values[-1] AS last_value,
    arrayMax(arrayDifference(values)) AS largest_increase, arrayMax(values) AS highest_value, received
FROM curves;
```

| Decision | Reason |
| -------- | ------ |
| One row per counter and block | See [Blocks](#311-blocks) |
| Names of the switch and of the counters in their own table | They are not repeated with every value. A query first finds its counters there, and can then skip almost all other rows, whether its counters are from one or from many switches |
| Sampling times in their own table | All counters of a template have the same sampling times, but each template has its own. So one exact copy per block is enough |
| `Delta`, `T64` and `ZSTD(1)` for the values | Neighboring values of a counter are similar. `Delta` stores the differences between them, and `T64` cuts the high bits that these do not use. This saves disk space, and also CPU time for the INSERTs |
| Summaries in their own table | For a long range, `overview` reads them instead of the values. They can also be kept longer than the values, together with `times` |
| One partition per hour | The server deletes whole parts, and queries skip the hours outside their range. `times` uses the hour in which a block ends, so a query can skip there all hours before its range. The other tables use the hour in which a block starts |
| Delete by the time of arrival (`received`) | A wrong clock of a switch cannot delete values too early or keep them forever |
| `index_granularity_bytes`, `use_primary_key_cache` | ClickHouse always reads groups of rows. Smaller groups mean less to read for a short range. The cache limits the memory of the index |
| `merge_selector_base`, limited size of the parts | Fewer rounds of merging, so the server writes every value less often |
| `min_free_disk_bytes_to_perform_insert` | The server refuses new values before the disk is completely full. Without this reserve, it could not even delete a partition |
| `auto_statistics_types` = '' | A query with a JOIN does not read the statistics of all parts first |
| Views run with the rights of their creator | The account of the switches only needs INSERT on `layouts` and `samples` |

### 3.3. Queries

Three views hide the tables. `switches` lists the switches. The other two take a list of switches, a list of objects, a list of statistics and a range of time, which includes both ends. The counters can belong to different switches and templates.

| View | Result |
| ---- | ------ |
| `switches` | One row per switch: `source`, which is its name, and the times of the `oldest` and `newest` value of all its templates |
| `series` | Every value: `source`, `object_name`, `stat_name`, `timestamp_ns`, `value` |
| `overview` | One row per counter and time step: `source`, `object_name`, `stat_name`, `step_start_ns`, `per_second`, `largest_increase`, `highest_value` |

```sql
-- All switches of this server
SELECT * FROM hft.switches;

-- Every value of two ports for one second
SELECT * FROM hft.series(
    sources = ['switch-1'], objects = ['Ethernet0', 'Ethernet8'], stats = ['SAI_PORT_STAT_IF_IN_OCTETS'],
    from_ns = 1798070400000000000, to_ns = 1798070401000000000);

-- The same ports of two switches for ten minutes, in steps of ten seconds
SELECT * FROM hft.overview(
    sources = ['switch-1', 'switch-2'], objects = ['Ethernet0', 'Ethernet8'], stats = ['SAI_PORT_STAT_IF_IN_OCTETS'],
    from_ns = 1798070400000000000, to_ns = 1798071000000000000, step_ns = 10000000000);
```

To query all switches at once, use `sources = (SELECT groupArray(source) FROM hft.switches)`.

A usual way to work is to find the interesting time with `overview`, and then to read every value around it with `series`.

- **`per_second`** is the average increase per second in the step. It is only useful for counters that increase, and can be wrong if the counter started again from 0 in this step.
- **`largest_increase`** is the largest one from a sample to the next, so it still shows bursts that the average hides. It does not include the increase between two blocks. In the [example](#313-example), it is 20 for Ethernet0, because the increase of 5 billion starts a new block.
- **Steps.** `overview` uses all blocks that overlap the range, and each of them as a whole. A block counts for the step in which it starts, so the first step can start before `from_ns`, and a step in which no block starts has no row. A step should be much longer than a block, otherwise its rate is not exact. A switch with few counters has longer blocks than one at full load, and needs longer steps, see [Query times](#54-query-times).
- **Latest values.** The times and the values of a block can appear at different moments. So a query for the latest values can find nothing or only a part of them, although `newest` already has their time. Repeat such a query a moment later.

<details>
<summary>Definition of the views</summary>

```sql
CREATE VIEW switches AS
SELECT source, fromUnixTimestamp64Nano(toInt64(min(oldest_ns)), 'UTC') AS oldest,
    fromUnixTimestamp64Nano(toInt64(max(newest_ns)), 'UTC') AS newest
FROM
(
    SELECT run_id, min(first_ns) AS oldest_ns, max(last_ns) AS newest_ns
    FROM times
    GROUP BY run_id
) AS runs
INNER JOIN (SELECT DISTINCT source, run_id FROM layouts) AS names USING (run_id)
GROUP BY source
ORDER BY source;

CREATE VIEW series AS
WITH
    wanted AS
    (
        SELECT source, run_id, layout_id, toUInt32(position) AS field_position,
            field.object_name AS object_name, field.stat_name AS stat_name
        FROM layouts
        ARRAY JOIN fields AS field, arrayEnumerate(fields) AS position
        -- IN would fail for an empty list, because `source` is a column of the key.
        WHERE has({sources:Array(String)}, source) AND field.object_name IN {objects:Array(String)}
            AND field.stat_name IN {stats:Array(String)}
    ),
    blocks AS
    (
        SELECT run_id, layout_id, block_no, first_ns, timestamps_ns
        FROM times
        WHERE (run_id, layout_id) IN (SELECT run_id, layout_id FROM wanted)
            AND first_ns <= {to_ns:UInt64} AND last_ns >= {from_ns:UInt64}
    )
SELECT source, object_name, stat_name, timestamp_ns, value
FROM
(
    SELECT run_id, layout_id, field_position, block_no, values
    FROM curves
    WHERE (run_id, layout_id, field_position) IN (SELECT run_id, layout_id, field_position FROM wanted)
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
    SELECT source, run_id, layout_id, toUInt32(position) AS field_position,
        field.object_name AS object_name, field.stat_name AS stat_name
    FROM layouts
    ARRAY JOIN fields AS field, arrayEnumerate(fields) AS position
    WHERE has({sources:Array(String)}, source) AND field.object_name IN {objects:Array(String)}
        AND field.stat_name IN {stats:Array(String)}
)
SELECT source, object_name, stat_name, step_start_ns, sum(increase) * 1e9 / sum(duration_ns) AS per_second,
    max(steps.largest_increase) AS largest_increase, max(steps.highest_value) AS highest_value
FROM
(
    SELECT run_id, layout_id, field_position,
        intDiv(first_ns, {step_ns:UInt64}) * {step_ns:UInt64} AS step_start_ns,
        toInt64(argMax(last_value, last_ns) - argMin(first_value, first_ns)) AS increase,
        max(last_ns) - min(first_ns) AS duration_ns,
        max(summaries.largest_increase) AS largest_increase,
        max(summaries.highest_value) AS highest_value
    FROM summaries
    WHERE
        -- Comparing the run and the numbers separately is faster. It can also match counters of another run with the
        -- same layout_id, which the JOIN below removes.
        run_id IN (SELECT run_id FROM wanted)
        AND (layout_id, field_position) IN (SELECT layout_id, field_position FROM wanted)
        AND first_ns >=
        (
            SELECT if(count() > 0, min(first_ns), {to_ns:UInt64} + 1)
            FROM times
            WHERE (run_id, layout_id) IN (SELECT run_id, layout_id FROM wanted)
                AND first_ns <= {to_ns:UInt64} AND last_ns >= {from_ns:UInt64}
        )
        AND first_ns <= {to_ns:UInt64} AND last_ns >= {from_ns:UInt64}
    GROUP BY run_id, layout_id, field_position, step_start_ns
) AS steps
INNER JOIN wanted USING (run_id, layout_id, field_position)
GROUP BY source, object_name, stat_name, step_start_ns;
```

</details>

## 4. Configuration options

### 4.1. countersyncd

Only the first two options are required. In the manifest, the address is in the DaemonSet, and the username in the Secret. All other options can be set in the ConfigMap: `--clickhouse-batch-bytes` is `COUNTERSYNCD_CLICKHOUSE_BATCH_BYTES`, for example. Sizes are set in bytes.

| Option | Default | Range | Meaning |
| ------ | ------- | ----- | ------- |
| `--enable-clickhouse` | off | | Start the export |
| `--clickhouse-endpoint` | | HTTPS URL | **Host** and port of the server, without username, password or parameters |
| `--clickhouse-connect-addr` | | IP:port | Connect to this address instead of resolving the host name |
| `--clickhouse-user` | `default` | | **Username** |
| `--clickhouse-password-file` | | | File with the **password** |
| `--clickhouse-ca-file` | | PEM file | **CA certificate**, in addition to those of the system |
| `--clickhouse-batch-bytes` | 32 MiB | 1 to 256 MiB | **Batch size**: a batch is sent when its values have this size, 8 bytes each. It can be slightly larger |
| `--clickhouse-flush-ms` | 1,000 | 1 to 5,000 | Longest time in ms to collect a batch. A server for [several switches](#57-several-switches-on-one-server) needs a long time, because small INSERTs cost almost as much as large ones |
| `--clickhouse-in-flight` | 128 | 1 to 256 | **Parallel connections**: limit of INSERTs at the same time, each on its own connection. The farther away the server is, the more of them are in use. The limit is lower if so many full batches would have more than 4 GiB |
| `--clickhouse-zstd-level` | -14 | -131,072 to 22 | **Compression level** of Zstd, which is the only method. Lower is faster, higher is smaller |
| `--clickhouse-request-timeout-seconds` | 45 | 1 to 900 | Timeout of an INSERT |
| `--clickhouse-transport-error-policy` | `stop` | `stop`, `drop-and-reconnect` | What to do when the server cannot be reached, is overloaded or has a full disk: end, or drop values and try again. Use `drop-and-reconnect` for permanent operation |
| `--clickhouse-source` | host name | | Name of the switch in `layouts`. The MAC address is added to `sonic`, the first host name of every switch. With several ASICs, each `countersyncd` needs its own name |
| `--clickhouse-database`, `--clickhouse-table`, `--clickhouse-layout-table` | `hft`, `samples`, `layouts` | | Where to insert |
| `--clickhouse-report-seconds` | 60 | 1 to 3,600 | Interval of the log message with the numbers of stored and dropped values |
| `--netlink-rcvbuf` | 128 MiB | | Receive buffer of the netlink socket, for all outputs. Linux doubles it. 0 keeps the default of the system |

`--clickhouse-password` and the environment variable `CLICKHOUSE_PASSWORD` take the password itself. Use the file instead: every user of the switch can see the option in the process list, and `show techsupport` collects it.

**Without Kubernetes**, the same variables are set in `/etc/sonic/hft/hft.env`, and `sudo config feature state hft enabled` starts the container of the SONiC image. The password is in a file that only root can read. Its name has to end in `.key`, because `show techsupport` leaves these files out:

```sh
COUNTERSYNCD_ENABLE_CLICKHOUSE=true
COUNTERSYNCD_CLICKHOUSE_ENDPOINT=https://switch-1.clickhouse.example:8443
COUNTERSYNCD_CLICKHOUSE_CA_FILE=/etc/sonic/hft/ca.crt
COUNTERSYNCD_CLICKHOUSE_USER=countersyncd
COUNTERSYNCD_CLICKHOUSE_PASSWORD_FILE=/etc/sonic/hft/clickhouse.key
COUNTERSYNCD_CLICKHOUSE_TRANSPORT_ERROR_POLICY=drop-and-reconnect
```

### 4.2. ClickHouse

**Account `default`**, in `/etc/clickhouse-server/users.d/default.xml`. This account of ClickHouse has all rights, and may have no password. So it should only accept connections from the server itself:

```xml
<clickhouse>
    <users>
        <default>
            <networks replace="replace">
                <ip>127.0.0.1</ip>
                <ip>::1</ip>
            </networks>
        </default>
    </users>
</clickhouse>
```

**HTTPS**, in `/etc/clickhouse-server/config.d/https.xml`. Only this port is open to the network. The other ports of ClickHouse only accept connections from the server itself, as long as `listen_host` is not set. The container image of ClickHouse sets it in `config.d/docker_related_config.xml`, so replace the content of this file with `<clickhouse/>` there. Keep the certificate in the section `openSSL`. ClickHouse 26.8 accepted connections without encryption when it was in `protocols` instead:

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

**Limits for queries.** Users get an account that can only read, with another password than `countersyncd`. On average, all queries together get at most the CPU time of `max_cpus` threads. Each query gets at most the memory of `max_memory_usage`. If more than `max_concurrent_queries` arrive at the same time, the others wait. Reading from the disks has no limit. The settings below are for the [server](#56-server-hardware) of a switch at full load:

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
| `TTL` of `curves` | 3 days | **History** of every value. It decides the [disk space](#55-history-and-disk-space) |
| `TTL` of `times` and `summaries` | 3 days | History of the summaries. `times` has to stay as long as both other tables |
| `CODEC` of `values` | `Delta, T64, ZSTD(1)` | **Compression on disk.** Higher levels of Zstd save little space, but take much more CPU time to merge parts |
| `min_free_disk_bytes_to_perform_insert` | 10 GiB | The server refuses new values when less than this is free, see [Full disk](#55-history-and-disk-space) |
| `fsync_after_insert`, `fsync_part_directory` | off | A power failure of the server can lose the newest values, as usual for ClickHouse. Set both to 1 if the disks have a protected write cache |

The history can also be changed later, for example to 10 days. This is also valid for the values that are still stored:

```sql
ALTER TABLE hft.times MODIFY TTL received + INTERVAL 10 DAY;
ALTER TABLE hft.curves MODIFY TTL received + INTERVAL 10 DAY;
ALTER TABLE hft.summaries MODIFY TTL received + INTERVAL 10 DAY;
```

**Free space.** To get space before the values expire, delete the oldest partition of `curves`. It has the blocks of all switches of this database that start in the oldest hour:

```sql
SELECT min(toUInt64(partition_id)) FROM system.parts WHERE active AND database = 'hft' AND table = 'curves';
ALTER TABLE hft.curves DROP PARTITION ID '<partition_id>' SETTINGS max_partition_size_to_drop = 0;
```

Without the setting, ClickHouse refuses to delete more than 50 GB. `overview` still shows the deleted blocks, but `series` does not.

**Time.** The values have the time of the switch, and expire by the time of the server. So synchronize the clocks of both. Set the time zone of the server to UTC: in a time zone with summer time, 3 days can be 71 hours.

## 5. Performance report

The switch at full load and the server with queries were tested separately, see [Test conditions](#59-test-conditions).

### 5.1. Summary

No value was lost at full load, and queries did not slow down the export:

| Requirement | Result |
| ----------- | ------ |
| 140 million values per second without loss | 150.5 million values per second. All of the 84 billion values were stored |
| Insert and query in parallel | 140 million values and 20 queries per second at the same time. This is scaled up from a test with a third of both |
| Every value for 72 hours | 20 TB, compressed 15:1. The disk should have 25 TB |

This takes:

|                 | Switch | Server |
| --------------- | ------ | ------ |
| CPU             | 3.4 of 16 threads (21%) | 36 of 48 threads: 16 for the INSERTs, and 20 more with queries |
| Memory          | 0.6 GiB, or 1.2 GiB with an RTT of 200 ms | 17 GB. The rest of the 128 GB caches files |
| Network         | Sends 1.7 Gbit/s | Receives 1.7 Gbit/s, and sends 4.7 Gbit/s of query results |
| Disk writes     | None | 340 MB/s |
| Disk reads      | None | 70 MB/s |
| Compression     | 5.7:1 on the network | 15:1 on the disk |
| Disk space      | None | 0.27 TB for 1 hour |

The CPU and the memory of the switch were measured at about 150 million values per second. The server was tested with a third of the load, a third of the hardware, and 4 users who query all the time. Its CPU, its memory, the disk reads and the query results are three times the numbers of this test, so they are for 12 such users. The disk writes are calculated from the [bytes that are written for each value](#53-server-with-inserts-and-queries). The network for the INSERTs (including the overhead of the protocols), the compression and the disk space are for the typical [recordings](#55-history-and-disk-space) of port counters.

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
- **Network.** The generated values compress less than the recordings of port counters. With the typical recordings, a full switch would send 1.7 Gbit/s on average, and about 2.4 Gbit/s in the busiest second. Other counters can need more. This is more than a management port with 1 Gbit/s can carry, so the switch has to reach the server through a front panel port.
- **Slow server.** The INSERTs in flight hold up to 128 times 32 MiB of values, and the netlink socket holds 256 MiB. At 140 million values per second, this is enough for about 4 s if both are empty before. In a test on a development machine, a server that stopped for 3 s caused no loss, and `countersyncd` needed 1.3 GiB of memory. This server only confirmed the INSERTs, and did not store them.
- **Long RTT.** `countersyncd` was started 12 more times with 200 ms more RTT, and did not lose a value either.
- **Other machines.** With a development machine in place of the switch, 146 and 150 million values per second were stored without loss, with the two kinds of counters. A test of the final version also had no loss. A virtual switch reached 56 million without loss. With more, its kernel dropped messages, probably because the emulated network card is too slow.

### 5.3. Server with INSERTs and queries

In setup B, the server had about a third of the recommended hardware and got a third of the full load. Every user sends the next query as soon as the last one has ended. All queries together get the CPU time of a third of the threads, see [ClickHouse](#42-clickhouse):

|                                        |      No queries |          1 user |         4 users |        16 users |
| -------------------------------------- | --------------: | --------------: | --------------: | --------------: |
| Values stored per second               |    46.7 million |    46.7 million |    46.7 million |    46.7 million |
| INSERT confirmed after, median and 99% | 0.16 and 0.89 s | 0.18 and 0.85 s | 0.23 and 0.82 s |  0.24 and 1.2 s |
| Queries per second                     |               0 |             3.9 |             6.7 |             7.6 |
| Result rows per second                 |               0 |     3.7 million |     6.3 million |     7.1 million |
| CPU, of 15 threads                     |             5.3 |             8.9 |            11.9 |            12.6 |
| Memory of ClickHouse, highest          |          3.2 GB |          4.2 GB |          5.5 GB |          7.1 GB |
| Disk writes                            |        115 MB/s |         98 MB/s |         95 MB/s |         96 MB/s |
| Disk reads                             |         16 MB/s |         27 MB/s |         22 MB/s |         31 MB/s |
| Network, received                      |     0.52 Gbit/s |     0.52 Gbit/s |     0.52 Gbit/s |     0.52 Gbit/s |
| Network, sent                          |               0 |     0.90 Gbit/s |     1.55 Gbit/s |       discarded |

- **Queries do not slow down the export.** The server stores all values at the rate at which they arrive, and confirms 99% of the INSERTs within about 1.2 s.
- **The limit for queries is necessary.** Every INSERT creates new parts, which the server has to merge. With the limit, at most 113 parts of `curves` were counted, with and without queries. Without it, 16 users slowed down the merges. After 6 minutes, `curves` had 530 parts, and their number still grew. By default, ClickHouse can delay INSERTs when a partition has 1,000.
- **Disk writes.** Large parts are only merged every few minutes, so the numbers of short tests differ. In total, the server wrote 2.1 to 2.6 bytes per value, so every value is written 4 to 5 times. This document calculates with 2.4, which is 340 MB/s at full load.

### 5.4. Query times

Setup B again, while values arrive. The queries ask for the latest values of random ports. Median and 95%, in seconds:

| Range | Result      | Counters |      1 user |     4 users |  16 users |
| ----- | ----------- | -------: | ----------: | ----------: | --------: |
| 10 ms | every value |        8 | 0.07 / 0.09 | 0.11 / 0.26 | 1.2 / 2.2 |
| 10 ms | every value |       64 | 0.10 / 0.14 | 0.15 / 0.36 | 1.2 / 2.3 |
| 10 ms | every value |      512 | 0.12 / 0.16 | 0.19 / 0.57 | 1.2 / 2.3 |
| 1 s   | every value |        8 | 0.11 / 0.15 | 0.25 / 0.84 | 1.4 / 2.2 |
| 1 s   | every value |       64 | 0.25 / 0.31 | 0.42 / 0.89 | 1.7 / 2.6 |
| 1 s   | every value |      512 | 0.57 / 0.74 | 0.95 / 1.6  | 2.5 / 4.2 |
| 10 s  | every value |        8 | 0.19 / 0.24 | 0.46 / 0.95 | 1.8 / 2.6 |
| 10 s  | every value |       64 | 0.68 / 0.84 | 1.2 / 2.2   | 2.5 / 3.3 |
| 10 s  | overview    |        8 | 0.07 / 0.09 | 0.15 / 0.41 | 1.2 / 2.2 |
| 10 s  | overview    |       64 | 0.10 / 0.13 | 0.29 / 0.98 | 1.6 / 2.6 |
| 10 s  | overview    |      512 | 0.17 / 0.23 | 0.69 / 1.4  | 2.8 / 3.8 |
| 1 min | overview    |        8 | 0.08 / 0.11 | 0.19 / 0.58 | 1.3 / 2.3 |
| 1 min | overview    |       64 | 0.17 / 0.26 | 0.58 / 1.2  | 2.2 / 3.5 |
| 1 min | overview    |      512 | 0.49 / 0.64 | 2.4 / 3.7   | 6.0 / 8.3 |

- **Latest values.** Of the queries for 10 ms, 5% with 1 user and 8% with 4 users found nothing, see [Queries](#33-queries). In a separate test with generated values, this happened to 166 of 673 queries. After the last INSERT, all 673 queries were repeated, and each returned the expected number of rows.
- **16 users.** The server of this test ran at most 8 queries at the same time. The others waited, and this time is included. The server discarded the results, so the time to send them is not included.
- **Earlier values.** Most of these queries also read from the disk. With 4 users, the medians were 0.1 to 1.2 s, and 95% of the queries took less than 2.3 s.
- **Large results.** Every value of 512 counters took 3 s for 10 s (50 million values), and 11 to 17 s for 1 minute (298 million values), without sending them to the user. Sending can take much longer: in a separate test with 4 CPU threads and without INSERTs, the result for 1 minute took 4 s without sending, and 28 s with all columns over HTTPS (20 GB). So it helps to select only the necessary columns. All these queries needed less than 1 GB of memory.
- **Full history.** Queries are not slower with as many parts as 3 days of values and 10 days of summaries have, which is more than the default history. An overview of 64 counters took 0.3 s for one hour and 3.2 s for one day. This was tested before `T64` was added, without INSERTs, and most of the data was in memory.
- **Steps of `overview`.** With the default options, a block at full load has the values of about 30 ms or less, so steps can be as short as 1 s. If a switch sends one INSERT per second, a block can have the values of a whole second, so use steps of 10 s or more. In a test with such blocks, the rate then differed by at most 1.4% from the exact one, and by up to 19% with steps of 1 s.

### 5.5. History and disk space

On the disk, a value takes about 0.5 bytes instead of 8: 0.50 in `curves`, 0.025 in `summaries` and 0.001 in `times`. It takes more when the counters change more often, so two sets of recordings of ports were measured. "Typical" has the bytes received, the bytes sent and the drops, and 22% of the values differ from the one before. "Busy ports" only has the bytes received on busy ports, and 46% of the values differ. Other counters can take even more.

|                                         |  Typical | Busy ports |
| --------------------------------------- | -------: | ---------: |
| Compression on the disk                 |     15:1 |      7.5:1 |
| Compression on the network              |    5.7:1 |      3.6:1 |
| Disk space for 1 hour                   |  0.27 TB |    0.54 TB |
| Disk space for 24 hours                 |   6.4 TB |      13 TB |

The history decides the size of the disk. It should be at most 80% full:

| Every value for | Summaries for | Used, typical | Disk, typical | Used, busy ports | Disk, busy ports |
| --------------- | ------------- | ------------: | ------------: | ---------------: | ---------------: |
| 1 day           | 3 days        |        7.3 TB |         10 TB |          14.4 TB |            19 TB |
| 3 days (default) | 3 days       |         20 TB |         25 TB |            40 TB |            50 TB |
| 10 days         | 10 days       |         64 TB |         81 TB |           130 TB |           163 TB |

- **Deletion.** The server deletes a part when all of its values have expired. A part has values of up to one hour, so some of them can remain about one hour longer. A test had a history of 10 minutes, partitions of 20 s, and `merge_with_ttl_timeout` = 60. The tables stopped growing after 10 minutes. The age of the oldest values was checked every minute, and was always less than 11 minutes.
- **Compression.** The server compresses all values when they arrive, so the last 24 hours take as little space as older ones. `T64` saves 11% of the space, and 6% of the CPU time for the INSERTs. `ZSTD(6)` and `ZSTD(9)` would only save another 3%, but take two and three times the CPU time to merge parts.
- **Full disk.** When less than 10 GiB are free, the server refuses new values, and `countersyncd` drops them. All stored values can still be read. In a test, the export continued by itself about 8 minutes after the oldest values had expired, because ClickHouse keeps deleted parts for some time. To continue earlier, delete the oldest partition, see [ClickHouse](#42-clickhouse). In a test without the reserve of 10 GiB, the disk was completely full, and this was not possible.
- **Other counters.** The recordings only have port counters. Generated values show the range: a watermark with a new value every 5 ms took 0.14 bytes per value, and the occupancy of a queue that changes with every sample took 1.1 bytes.

**One row per counter and block.** [Blocks](#311-blocks) explains why the tables use this way. For these numbers, the same 77 million values were stored in three ways, each with suitable codecs. They are recordings of 7,536 port counters, and 25% of the values differ from the one before. The test combined them into one template, which cannot have many more counters, because an IPFIX message has at most 64 KB. The query asks for every value of 4 counters for 0.6 s. It reads more than that, because ClickHouse always reads groups of rows:

| One row per       |         Rows | Disk space per value | CPU time per value, INSERTs | Read by the query |
| ----------------- | -----------: | -------------------: | --------------------------: | ----------------: |
| Value             |   77 million |            2.4 bytes |                       66 ns |            2.2 MB |
| Sample            |       10,200 |            1.0 bytes |                       19 ns |            384 MB |
| Counter and block |  0.5 million |            0.6 bytes |                       28 ns |            3.6 MB |

With one row per sample, the query reads less if the template has fewer counters. The last line includes `times` and `summaries`. `summaries` has as many rows as `curves`. The CPU time is without the merges.

### 5.6. Server hardware

A switch at full load needs this server for itself:

|                     | Typical | Busy ports |
| ------------------- | ------- | ---------- |
| CPU                 | 24 cores, 48 threads. 3.4 GHz or more on all cores, or more cores if they are slower. An L3 cache of 60 MB or more | 32 cores, 64 threads. Same speed and cache |
| Memory              | 128 GB on all memory channels | Same |
| Disk space          | 25 TB, for example 8 SSDs of 7.68 TB in a RAID 6 | 50 TB, for example 12 SSDs of 7.68 TB in a RAID 6 |
| Disk speed          | Writes 500 MB/s all the time. NVMe is not needed | Writes 800 MB/s all the time |
| Disk endurance      | 29 TB per day. With the RAID 6 of the example, each SSD is written 0.63 times per day | 54 TB per day, or 0.70 times |
| Network             | 10 GbE | 10 GbE |

- **RAID.** The export continues when a disk fails. The examples have more space than necessary, so that each SSD is written less often. A RAID does not replace a replica: if it is lost, the history is lost too.
- **Fewer counters.** Everything except the memory grows with the number of values per second. For every 1,000 counters of 100 µs, with typical values, the server needs 1.1 CPU threads for the INSERTs, 1.4 TB for 72 hours, 24 MB/s of disk writes, and 0.12 Gbit/s. With longer intervals, every value needs more, see [Several switches](#57-several-switches-on-one-server).
- **Other programs.** Do not share the server with other heavy loads. ClickHouse needed 37% more CPU time when another program filled the L3 cache, and 28% more when it used up the memory bandwidth.

### 5.7. Several switches on one server

Switches with fewer counters can share a server. For the INSERTs of all these switches together, it needs about:

|                                    | CPU          | Disk writes |
| ---------------------------------- | -----------: | ----------: |
| For each million values per second | 0.11 threads |    2.4 MB/s |
| For each INSERT per second         | 0.03 threads |    0.6 MB/s |

With the default options, a switch with less than 4 million values per second sends about one INSERT per second. The server of setup B stored the generated values of 30 and of 100 switches:

|                                        |       30 switches |       100 switches |
| -------------------------------------- | ----------------: | -----------------: |
| Counters of each switch                | 1,536, every 1 ms | 1,536, every 10 ms |
| Values stored per second, together     |      45.6 million |       15.2 million |
| INSERTs per second, together           |                30 |                 99 |
| INSERT confirmed after, median and 99% |   0.07 and 0.13 s |    0.02 and 0.05 s |
| CPU, of 15 threads                     |               5.7 |                4.6 |
| Memory of ClickHouse, highest          |            2.2 GB |             1.6 GB |
| Disk writes                            |           98 MB/s |            88 MB/s |
| Network, received                      |       0.74 Gbit/s |        0.25 Gbit/s |

- **Few INSERTs.** Every INSERT creates new parts that the server has to merge, even if it only has a few values. So `countersyncd` collects the values of up to 1 s. When each of the 30 switches sent ten INSERTs per second instead, the merges fell behind. After 90 s, `summaries` had 3,000 parts, and the server refused 6% of the INSERTs.
- **Disk space and network.** A value takes more space if its counter is sampled less often, because it then differs more often from the one before. With an interval of 10 ms, a row also has fewer values. To measure this, only the first sample of every 1 ms or 10 ms of the [recordings](#55-history-and-disk-space) was kept. The disk space is per value, and the network for each million values per second:

    | Sampling interval | Disk, typical | Disk, busy ports | Network, typical | Network, busy ports |
    | ----------------- | ------------: | ---------------: | ---------------: | ------------------: |
    | 100 µs            |    0.53 bytes |       1.07 bytes |        12 Mbit/s |           19 Mbit/s |
    | 1 ms              |    0.81 bytes |       1.55 bytes |        15 Mbit/s |           22 Mbit/s |
    | 10 ms             |    1.27 bytes |       2.19 bytes |        21 Mbit/s |           26 Mbit/s |

- **Fast ports.** A port with 800 Gbit/s leaves the range of the 32-bit offsets after about 40 ms, and then needs a new [block](#311-blocks). In a test with generated values for such ports, the values of 1 s became 25 blocks. A value took 2.5 bytes at 1 ms and 5.2 bytes at 10 ms. At 10 ms, this was twice the disk space, and 2.5 times the CPU time of the server, of a single block with 64-bit values. In the recordings, the ports had up to 97 Gbit/s, and the values of 1 s became 1.1 to 1.5 blocks on average.
- **Queries.** One query for ten of the 30 switches was faster than ten queries one after the other. With `overview`, it took 0.05 to 0.1 s instead of 0.4 to 0.6 s. With `series`, this was 0.1 to 5.2 s instead of 0.5 to 5.7 s, for results of 5 MB to 3.4 GB. These are medians, for 8 to 512 counters of each switch. `switches` took 1.0 s with 259 million blocks. This is as much as 100 switches send in three days, with ten templates each and one block per template and second. These tests used 4 to 6 CPU threads, and no INSERTs arrived at the same time.
- **Shared history.** All switches of a database keep their values for the same time. If they need different times, use one database for each, with `--clickhouse-database`.
- **Shared failures.** If the server fails or its disk is full, this affects all of its switches.

### 5.8. Interruptions

These times are from a virtual switch with Kubernetes. Values that arrive while `countersyncd` does not run are lost:

| Event | Result |
| ----- | ------ |
| First deployment | `countersyncd` runs after 7 s, and Kubernetes reports the container as ready after 21 s |
| New password | No values for 11 s |
| New image, or new option | The rollout takes 26 s |
| `countersyncd` crashes | It runs again after 12 s. If it soon crashes again, this takes about 30 s |
| `countersyncd` crashes while the cluster cannot be reached | It runs again after 10 s |
| The switch restarts | The container is ready after 408 s. With `join_latency_on_boot_seconds` = 30 instead of 300, this takes 134 s |
| Warm or fast reboot of the switch | Values arrive again after 390 s, with the default latency of 300 s |
| The switch leaves the cluster, and joins again | The container is ready within 40 s after the switch has joined |
| The server accepts INSERTs again, after it has refused them as with a full disk | Values arrive again after 17 s |

### 5.9. Test conditions

The [test plan](#6-test-plan) describes both setups. [Several switches](#57-several-switches-on-one-server) has its own numbers.

| | Setup A: switch | Setup B: server |
| --------- | -------------- | -------------- |
| Machine | A real switch with 16 CPU threads | 15 CPU threads at 3.4 GHz and 32 GiB of memory. This is about a third of the recommended server |
| ClickHouse | On the test server, with the values in memory. In the tests with other machines, it only kept the number and the sums of each counter | On a disk that writes at most 167 MB/s |
| Tables | An earlier version | `tables.sql` before the change for several switches |
| Connection | HTTPS | HTTP on the same machine, so without the CPU time for TLS |
| Options | Defaults | INSERTs of 4.5 million values, about the same size as with the defaults |
| Blocks | From `countersyncd` | From a script, which chooses the bases and the ends of the blocks in another way. In a test with parts of the recordings, the total size of the INSERTs differed by less than 1% |
| Counters | 14,004 in 4 templates | 15,072 in 10 templates |
| Sampling interval | 100 µs, but sent every 93 µs | About 100 µs, but replayed 3.2 times slower |
| Values per second | Up to 150.5 million, which is 7% above the requirement | 46.7 million, a third of the requirement |
| Values in total | 84 billion in more than 9 minutes | 17.9 billion in more than 6 minutes, and twice as many with 16 users |
| Width of the counters | 64 bits, or 64, 32, 48 and 24 bits in turn | 64 bits |
| Values that differ from the one before | 41% | 22% |
| RTT | Local, or 200 ms more | Local |
| Users | None | 0, 1, 4 or 16. Each sends the next query as soon as the last one has ended |
| Queries | None | Random ports of all templates: 8 to 512 counters, 10 ms to 1 min, every value or overview, latest or earlier values |
| Results of the queries | None | Sent to the users. For `series`, these were the object, the time and the value. With 16 users, and for the large results, the server discarded them |
| Limit for queries | None | The CPU time of 5 threads, 8 queries at the same time with 16 users, and 2 GB of memory for each, or 8 GiB for the large results |

Most tests ran before several switches could share a server. The tables then had the name of the switch in every row, and `--clickhouse-flush-ms` was 100 by default. The results still apply: at more than 42 million values per second, a batch is full before 100 ms have passed. With the same generated values, the tables now take about the same space, and the INSERTs about the same CPU time. The tested queries for one switch took at most 15% longer (median), without INSERTs at the same time. The tests F29, F30, P9 and P10 used the final version.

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
        replay["Recordings"] == "INSERTs" ==> chb[("ClickHouse")]
        clients["Users"] == "SELECT" ==> chb
    end
    a ~~~ b
```

| Setup | System under test | Used for |
| ----- | ----------------- | -------- |
| A. Testbed | The export of one switch, from the deployment to the stored values | Functional tests, and the performance of the export |
| B. Database server | ClickHouse with `tables.sql` on a disk | The performance of INSERTs and queries at the same time, several switches, compression, disks, and the functional tests F6 to F8 and F30 |

**Setup A** is a standard testbed of sonic-mgmt, with a virtual or a real switch. Everything else runs on its test server:

- **Kubernetes.** minikube is the master of the cluster, and the switch joins it, as in the existing [KubeSonic test](https://github.com/sonic-net/sonic-mgmt/tree/master/tests/kubesonic).
- **ClickHouse.** It runs in the PTF container, as InfluxDB does in the existing [HFT tests](https://github.com/sonic-net/sonic-mgmt/tree/master/tests/high_frequency_telemetry). The switch reaches it through the management network, or through a front panel port for high rates.
- **Source of the values.** An ASIC that supports HFT, or a generator on the switch. The generator takes the place of the ASIC, its kernel module and orchagent: it writes the templates to STATE_DB, and sends IPFIX messages through a netlink socket. With it, the tests also run on a virtual switch, and their rate does not depend on the ASIC. The results below come from `crates/countersyncd/benches/ipfix_sender.cpp` in sonic-swss, which needs a `countersyncd` that was built with the Cargo feature `benchmark`. The cases in sonic-mgmt have a small generator in Python, which does not need this feature.

Only the tests use minikube and the PTF container. The tables and the rights of the accounts are the same as in a real [deployment](#211-deployment). The manifest has the same structure, with the image, the address and the resources of the testbed.

**Setup B** needs a machine of its own, because the test server of setup A also runs the neighbors of the switch. It replays recordings of port counters as INSERTs, at the times at which a switch would send them.

### 6.2. Parameters

| Parameter | Values |
| --------- | ------ |
| Deployment | Kubernetes, or SONiC itself |
| Switch | Virtual, real, or a development machine in its place |
| Source of the values | The ASIC, the generator, or recordings of port counters |
| Rate | Low in most functional tests, and above the [requirement](#1-requirements) in the performance tests of the export, except with a virtual switch. Setup B gets the same share of the full load as it has of the recommended hardware |
| Width of the counters | 64 bits, or mixed |
| RTT | Local, or long |
| Switches that share a server | One, or many |
| Users | None, one, or several. Each sends the next query as soon as the last one has ended |
| Queries | Few or many counters, short or long ranges, every value or an overview, latest or earlier values |

The numbers and the options of the performance tests are in [Test conditions](#59-test-conditions).

### 6.3. Procedure

Setup A, once:

1. Deploy the testbed as usual, with a SONiC image that was built with `INCLUDE_KUBERNETES=y`. The public images do not include Kubernetes.
2. Start minikube with Kubernetes 1.22.2, the version of SONiC, and let the switch join.
3. Copy the program `clickhouse` into the PTF container, or add it to the PTF image, as for InfluxDB. Start it with HTTPS and the certificate of a test CA, and create the tables and the accounts.
4. Load the image of the `hft` container into the switch, and deploy it with the [commands](#211-deployment) of this document.

Functional tests:

1. The generator or the ASIC sends samples. Meanwhile, change, stop or break one part of the system.
2. Compare every stored value with the model of the generator. In longer tests, compare the number of stored values with the numbers of the generator and of the log. With an ASIC, check the number of the samples, and that the counters do not decrease.
3. Repair this part, and check that the export works again.

Performance of the export:

1. Start with empty tables and the default options. The memory of the PTF container is too small for all values of this test. Replace the materialized views with one that only keeps the number, the sum and the time-weighted sum of each counter.
2. The generator sends all counters at a fixed rate for several minutes, and counts the messages that the kernel does not accept.
3. Wait until the server has confirmed the last INSERT. This time counts for the rate of stored values.
4. For each counter, compare the number, the sum and the time-weighted sum with an independent model of the generator.
5. Record CPU, memory and network of the switch and of the server during the test.

Setup B:

1. Fill the tables with some minutes of values, so that there is a history.
2. Send the INSERTs on their schedule, while the users query all the time.
3. Measure how long after its scheduled time each INSERT is confirmed, and how long each query takes.
4. Record CPU, memory, disk and network of the server during the test, and what the merges write until they are finished.
5. In a separate run, compare the results of queries with the recordings.

### 6.4. Functional tests

F6, F7 and F30 are from setup B, and F8 is from both. The other results are from setup A with a virtual switch and the generator, unless the test names something else. The switch ran a public image, to which the packages and files of `INCLUDE_KUBERNETES=y` were added.

**Values:**

| No. | Requirement | Test | Result |
| --- | ----------- | ---- | ------ |
| F1  | R2 | Compare every stored value with the model of the generator | All equal |
| F2  | R2 | The same for mixed widths, on a development machine | All equal |
| F3  | R2 | The [HFT tests](https://github.com/sonic-net/sonic-mgmt/blob/master/docs/testplan/HFT-test-plan.md) of sonic-mgmt with a real ASIC and the export enabled | All passed, with an earlier version of the export |
| F4  | R2 | Stop the server for a moment at full load, on a development machine. This server only confirms the INSERTs | No loss |
| F5  | R2 | Unit tests: values that do not fit into a 32-bit offset, sampling times that go back, new templates, unavailable server, both error policies, limits, shutdown | Passed |
| F6  | R2, R3 | Compare the results of `series` and `overview` with recordings of several templates that have different sampling times | All values and rows are equal |
| F7  | R4 | Shorten the history to some minutes, and send values for much longer | The server deletes the old values, and the tables stop growing. All INSERTs succeed at the same rate as before |
| F8  | R3, R5 | Fill the disk of a small server. In another test, let the server of a virtual switch refuse INSERTs as with a full disk | The server refuses INSERTs, and stored values can still be read. It accepts INSERTs again after a partition has been deleted, or by itself after the oldest values have expired. `countersyncd` keeps running, and exports again |

**Operation:**

| No. | Requirement | Test | Result |
| --- | ----------- | ---- | ------ |
| F9  | R5 | Deploy with the manifest | `countersyncd` runs, and Kubernetes reports the container as ready |
| F10 | R5 | Delete the DaemonSet while values arrive | `countersyncd` first sends what it has collected, and then ends. All values that it received are stored |
| F11 | R5 | Kill `countersyncd` twice | It runs again both times. The second time, Kubernetes waits longer |
| F12 | R2, R5 | Restart the server, and later stop it for some seconds, while values arrive | `countersyncd` keeps running and reconnects by itself. Its log accounts for every value: stored, dropped or not confirmed |
| F13 | R5 | Roll out a new image and a new option, and take the option back with `kubectl rollout undo` | The values that are sent after each of the three steps are stored |
| F14 | R5 | Disconnect the switch from the cluster for some minutes. Then kill `countersyncd` | The export goes on without the cluster, and all values are stored. The container also starts again without it |
| F15 | R5 | Restart the switch: normally, with a warm reboot, and with a fast reboot | The switch joins the cluster by itself, and the container starts |
| F16 | R5 | `config reload` on the switch | The container keeps running, and exports again as soon as the templates are in STATE_DB |
| F17 | R5 | The switch leaves the cluster, and joins again | The container ends as in F10. It starts again after the switch has joined |
| F18 | R5 | Send the values through a front panel port | All values are stored, and all of this traffic uses the port |
| F19 | R5 | Export without Kubernetes, with `hft.env` | All values are stored |

**Security:**

| No. | Requirement | Test | Result |
| --- | ----------- | ---- | ------ |
| F20 | R5, R6 | Change the password while values arrive, then go back to the previous Secret with `kubectl rollout undo` | No INSERT fails. No values are received while the container restarts |
| F21 | R6 | Search for the password in the process list, the environment of all processes, the container runtime, the databases, the logs, the disk of the switch, and the archive of `show techsupport` | Only in the file in memory |
| F22 | R6 | Read, change and delete values with the account of the switches, and log in from another network. On a separate server, log in as `default` from the network | All refused |
| F23 | R6 | Use a server whose certificate comes from another CA | No connection, and nothing is stored |
| F24 | R6 | Use a wrong password, then roll out the right one | `countersyncd` ends with an error, then works again |
| F25 | R6 | From the switch, connect to the HTTPS port without encryption, and to the other ports of the server | Refused |
| F26 | R6 | On the switch, read the Secrets of the cluster as root, with the certificates of SONiC and of the kubelet | With the [rights](#212-data-security) in this document, only the Secret of the container on this switch was readable, and only with the certificate of the kubelet |
| F27 | R5, R6 | Replace the certificate of the server while values arrive. Then use one of a new CA, with a new Secret | Same CA: all values are stored. New CA: the values that are sent after the update are stored |
| F28 | R6 | Turn on the check of the certificate, and join a cluster with an unknown CA. Then give `ctrmgrd` the certificate of this CA | The switch first refuses to join, and then joins |

**Several switches:**

| No. | Requirement | Test | Result |
| --- | ----------- | ---- | ------ |
| F29 | R7 | Give the switch the host name `sonic` in the tables, and take this back | The values are first stored under `sonic-` and the MAC address, then under the old name. `switches` shows both |
| F30 | R7 | Setup B with many switches. Compare one query for ten of them with a query for each, in both views | All columns of all rows are equal, for every switch |

[Interruptions](#58-interruptions) has the times that were measured in F8, F9, F11, F13 to F15, F17 and F20.

### 6.5. Performance tests

| No. | Requirement | Test | Result | Numbers |
| --- | ----------- | ---- | ------ | ------- |
| P1  | R1, R2 | Setup A with a real switch above full load, 64-bit counters | No loss | [5.2](#52-switch-at-full-load) |
| P2  | R1, R2 | The same with mixed widths | No loss | [5.2](#52-switch-at-full-load) |
| P3  | R1, R2 | The same with 64-bit counters and a long RTT, with many starts | No loss in any of them | [5.2](#52-switch-at-full-load) |
| P4  | R1, R2 | Setup A with ClickHouse in the PTF container, and a development machine in place of the switch. 64-bit counters, and mixed widths | No loss | [5.2](#52-switch-at-full-load) |
| P5  | R2 | Setup A with a virtual switch, 64-bit counters | No loss up to a certain rate. With more, its kernel drops messages | [5.2](#52-switch-at-full-load) |
| P6  | R3, R5 | Setup B without users, and with more and more of them | The INSERT rate stays the same, and the number of parts does not grow | [5.3](#53-server-with-inserts-and-queries), [5.4](#54-query-times) |
| P7  | R5 | Setup B with many users, without the limit for queries | The server stores all values, but the merges fall behind | [5.3](#53-server-with-inserts-and-queries) |
| P8  | R3, R4 | Queries with more parts than the whole history has, without INSERTs | Not slower than with a short history | [5.4](#54-query-times) |
| P9  | R7 | Setup B with many switches, and the default time to collect a batch | No loss | [5.7](#57-several-switches-on-one-server) |
| P10 | R1, R2 | P4 with the final version, and ClickHouse in a container of its own | No loss | [5.2](#52-switch-at-full-load) |

### 6.6. Not tested yet

- A server with physical disks at full load, with queries, for a day or longer. Its numbers in this document are scaled up from a smaller test. Without queries, an earlier version with other options stored the full load on physical disks for some minutes without loss.
- The deployment with Kubernetes on a real switch, with ClickHouse in the PTF container. In the performance tests with a real switch, `countersyncd` was started by hand, and ClickHouse ran on the test server itself.
- Recordings of queue and buffer counters. Only generated values were measured, see [History and disk space](#55-history-and-disk-space).
- A longer RTT than in P3, and connections that lose packets.
- Several real switches with one server, and users who query a server while several switches send. The INSERTs of P9 were generated.
- Switches with several ASICs, and clusters with another version of Kubernetes than 1.22.

The results come from separate scripts. [sonic-mgmt#30193](https://github.com/sonic-net/sonic-mgmt/pull/30193) adds cases for the main checks of F1, F4, F10 to F16, F19 to F23, and F29, at a low rate. They run on switches with one ASIC. They passed on a virtual switch with the final version of the program, the options and the tables.

## References <!-- omit in toc -->

| Repository | Pull request | Content |
| ---------- | ------------ | ------- |
| sonic-swss | [#5284](https://github.com/sonic-net/sonic-swss/pull/5284) | Export to ClickHouse, `tables.sql`, and faster receiving and decoding |
| sonic-buildimage | [#30211](https://github.com/sonic-net/sonic-buildimage/pull/30211) | The `hft` container |
| sonic-mgmt | [#30193](https://github.com/sonic-net/sonic-mgmt/pull/30193) | Test cases for the export |

- [High frequency telemetry HLD](high-frequency-telemetry-hld.md)
- [Kubernetes support in SONiC](../kubernetes/Kubernetes-support.md)
- [ClickHouse: HTTP interface](https://clickhouse.com/docs/interfaces/http)
- [ClickHouse: MergeTree tables](https://clickhouse.com/docs/engines/table-engines/mergetree-family/mergetree)
- [ClickHouse: workload scheduling](https://clickhouse.com/docs/operations/workload-scheduling)
