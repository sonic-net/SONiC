# VLAN Autostate HLD #

## Table of Content

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions/Abbreviations](#3-definitionsabbreviations)
- [4. Overview](#4-overview)
- [5. Requirements](#5-requirements)
- [6. Architecture Design](#6-architecture-design)
- [7. High-Level Design](#7-high-level-design)
- [8. SAI API](#8-sai-api)
- [9. Configuration and management](#9-configuration-and-management)
- [10. Warmboot and Fastboot Design Impact](#10-warmboot-and-fastboot-design-impact)
- [11. Memory Consumption](#11-memory-consumption)
- [12. Restrictions/Limitations](#12-restrictionslimitations)
- [13. Testing Requirements/Design](#13-testing-requirementsdesign)
- [14. Open/Action items - if any](#14-openaction-items---if-any)

### 1. Revision

| Rev | Date       | Author   | Change Description |
|-----|------------|----------|--------------------|
| 0.1 | 2026-12-01 | sridhartalari | Initial version    |
| 0.2 | 2026-12-29 | sridhartalari | Neighbor flush for both families, constant-time warm-restart reconcile, and rejection of autostate on a VNI-mapped VLAN. |

### 2. Scope

This document describes the design of per-VLAN **autostate** in SONiC. Autostate controls whether a VLAN interface (`VlanX`) follows the operational state of its member ports.

The scope covers:

- A new `autostate` attribute in the CONFIG_DB `VLAN` table, with its YANG model.
- A new CLI command, `config vlan autostate`, and an `Autostate` column in `show vlan brief`.
- vlanmgrd changes that program the Linux VLAN interface so its operational state follows the configured autostate.

It changes only the Linux (host) network stack. There are no ASIC, SAI or syncd changes.

### 3. Definitions/Abbreviations

| Term | Definition |
|------|------------|
| Autostate | Behavior in which a VLAN interface is operationally up only while at least one of its member ports is operationally up. |
| SVI | Switched Virtual Interface. This is the routed VLAN interface, `VlanX` in SONiC. |
| `Bridge` | The single VLAN-aware Linux bridge that vlanmgrd creates. All front-panel VLAN members are its ports. |
| `dummy` | An always-up Linux dummy interface that vlanmgrd adds as a port of `Bridge` ([sonic-swss#3370](https://github.com/sonic-net/sonic-swss/pull/3370)). |
| `bridge_binding` | Flag on a Linux 802.1Q VLAN device (`VLAN_FLAG_BRIDGE_BINDING`). When set on a VLAN device stacked on a bridge, the device's carrier follows the bridge ports that are members of that VLAN ID, instead of the bridge device itself. |
| Carrier | The Linux link-layer operational state of a netdev (`/sys/class/net/<dev>/carrier`). |
| linkwatch | The Linux kernel mechanism that propagates carrier changes to the operational state. |
| DVS | Docker Virtual Switch, the SONiC swss test environment. |
| CONFIG_DB / APPL_DB / STATE_DB | SONiC Redis databases. |

### 4. Overview

In SONiC, vlanmgrd creates one VLAN-aware Linux bridge, `Bridge`. Every VLAN gets an 802.1Q VLAN device, `VlanX`, stacked on `Bridge`. The routing stack treats `VlanX` as the routed interface. FRR/zebra watches its kernel operational state, and so do the services that depend on it, such as BGP neighbors on the subnet and connected routes.

By default, a Linux VLAN device's carrier follows its lower device, here `Bridge`. A bridge is up when any of its ports is up. [sonic-swss#3370](https://github.com/sonic-net/sonic-swss/pull/3370) added an always-up `dummy` port to `Bridge` so that VLAN interfaces never flap when front-panel ports go down. As a result, **every VLAN interface is always operationally up**, even when all of its member ports are down or it has no members.

Many deployments expect the classic switch behavior called autostate. With autostate, an SVI goes down when no member port is up, so its connected subnet is withdrawn from routing and traffic is steered elsewhere. This feature makes that behavior configurable per VLAN:

- `disabled` (default): the VLAN interface stays up regardless of its members. This is the same as current SONiC behavior.
- `enabled`: the VLAN interface goes down when all member ports are down or the VLAN has no members. It comes back up when any member port comes up.

[sonic-net/SONiC#2657](https://github.com/sonic-net/SONiC/pull/2657) (closed, not merged) proposed the same field with values `enable`/`disable`, default `enable`, consumed by the port orchestrator. This design uses `enabled`/`disabled`, defaults to `disabled`, and is applied only by vlanmgrd on the host.

### 5. Requirements

#### 5.1. Functional requirements

1. Autostate can be configured per VLAN with the values `enabled` and `disabled`.
2. Autostate is `disabled` by default. VLANs without the attribute behave exactly as they do today, so existing configurations need no migration.
3. With autostate enabled, the `VlanX` kernel interface:
   - is operationally down when the VLAN has no members or all members are operationally down.
   - is operationally up when at least one member is operationally up. Members are physical ports or PortChannels.
   - does not apply to a VLAN mapped to a VNI. vxlanmgrd adds the VXLAN netdev to that VLAN and sets it up, and the kernel counts that port as an up member, so `VlanX` would stay up with every front-panel member down. Enabling autostate on such a VLAN is rejected. See [Section 12](#12-restrictionslimitations).
4. Autostate can be changed at runtime, in both directions, without deleting and recreating the VLAN. The VLAN's IP addresses and other attributes are not disturbed.
5. Autostate can be set when the VLAN is created, or later on an existing VLAN.
6. The configuration is persisted in CONFIG_DB, so it survives `config save` / `config reload` and reboots.
7. The CLI validates the VLAN ID range and the VLAN's existence, and rejects `enabled` when the VLAN is mapped to a VNI. The YANG model rejects invalid values.
8. `show vlan brief` displays the configured autostate of each VLAN.
9. Docker warm restart of swss must not disrupt existing VLAN interfaces.

#### 5.2. Not supported / exemptions

- Excluding individual member ports from the autostate calculation (`switchport autostate exclude` on other network operating systems).
- Publishing the VLAN operational state to APPL_DB or STATE_DB. The VLAN oper state is visible in the kernel (`ip link show VlanX`), and to applications that use it, such as FRR.
- Changing the ASIC router interface state. The ASIC reacts only through the existing control-plane paths, for example zebra withdrawing the connected route.
- Changing autostate on a VLAN created by an older vlanmgrd that did not set `bridge_binding`. Such a VLAN needs to be recreated; see [Section 10](#10-warmboot-and-fastboot-design-impact).

### 6. Architecture Design

The existing SONiC architecture is unchanged. The feature adds one CONFIG_DB attribute, which flows through the existing path: CLI -> CONFIG_DB -> vlanmgrd -> Linux kernel. No new daemons, containers or DB tables are introduced.

```mermaid
flowchart LR
    CLI["config vlan autostate<br/>(sonic-utilities)"] -->|"VLAN table: autostate"| CDB[(CONFIG_DB)]
    YANG["sonic-vlan.yang<br/>(validation)"] -.-> CDB
    CDB --> VM["vlanmgrd<br/>(swss container)"]
    VM -->|"ip link / bridge vlan"| K["Linux kernel<br/>Bridge, dummy, VlanX"]
    K -->|"netlink: VlanX oper up/down"| Z["zebra / bgpd<br/>(bgp container)"]
    Z -->|"connected route add/withdraw"| F["fpmsyncd -> APPL_DB -> orchagent -> ASIC"]
    SHOW["show vlan brief"] --> CDB
```

This is not a SONiC Application Extension, and no Application Extension infrastructure changes are needed.

### 7. High-Level Design

#### 7.1. Feature type and repositories

Autostate is a built-in SONiC feature. It touches the following repositories:

| Repository | Change |
|------------|--------|
| sonic-buildimage | `sonic-vlan.yang`: new `autostate` leaf, plus YANG tests |
| sonic-utilities | `config vlan autostate` command, `show vlan brief` column, unit tests, Command Reference |
| sonic-swss | vlanmgrd (`cfgmgr/vlanmgr.cpp`, `cfgmgr/vlanmgr.h`), DVS tests |

#### 7.2. Linux mechanism

Autostate relies on the Linux `bridge_binding` VLAN flag. When it is set on `VlanX` (stacked on `Bridge`), the kernel computes the carrier of `VlanX` from the bridge ports that are members of VLAN ID X, not from `Bridge`. The kernel recomputes it when a member port's state changes and when VLAN membership is added or removed.

On Linux 6.12, `bridge_binding` is honored only when it is set at the moment the VLAN device is created and linked to the bridge. Toggling the flag on an existing device with `ip link set VlanX type vlan bridge_binding on|off` is accepted but has no effect. Upstream Linux added support for runtime changes in the "bridge: Handle changes in VLAN_FLAG_BRIDGE_BINDING" series, around 6.14.

The design therefore does not toggle the flag. Instead it works as follows:

1. **Every** host VLAN is created with `bridge_binding on`.
2. **Autostate disabled:** the always-up `dummy` port is added as a member of VLAN X. The VLAN then always has an up member, so `VlanX` stays up. This preserves current behavior.
3. **Autostate enabled:** `dummy` is not a member of VLAN X, so `VlanX` follows the real member ports only.
4. Changing autostate at runtime adds or removes `dummy` from VLAN X, and the kernel recomputes the `VlanX` carrier immediately.

| Autostate | `dummy` member of VLAN X | Real members | `VlanX` oper state |
|-----------|--------------------------|--------------|--------------------|
| disabled | yes | any (including none) | up |
| enabled | no | none, or all down | down |
| enabled | no | at least one up | up |

#### 7.3. vlanmgrd changes

**Host VLAN creation (`addHostVlan(vlan_id, autostate)`).** The VLAN is created with one shell command. The `dummy` step is included only when autostate is disabled:

```
/bin/bash -c "/sbin/bridge vlan add vid <X> dev Bridge self &&
              [/sbin/bridge vlan add vid <X> dev dummy &&]
              /sbin/ip link add link Bridge up name Vlan<X> address <mac> type vlan id <X> bridge_binding on"
```

After the device exists, vlanmgrd sets neighbor eviction. The writes are part of creation, before vlanmgrd returns, so they are in place before `VlanX` can lose carrier:

- **Autostate disabled:** write `0` to `/proc/sys/net/ipv4/conf/Vlan<X>/arp_evict_nocarrier`, as today. The interface does not lose carrier.
- **Autostate enabled:** write `1` to both `/proc/sys/net/ipv4/conf/Vlan<X>/arp_evict_nocarrier` and `/proc/sys/net/ipv6/conf/Vlan<X>/ndisc_evict_nocarrier`. `ndisc_evict_nocarrier` defaults to `1` and SONiC does not otherwise set it; the write makes the choice explicit. On carrier loss the kernel flushes IPv4 and IPv6 neighbors. neighsyncd deletes the corresponding APPL_DB `NEIGH_TABLE` entries, and orchagent removes the ASIC host entries. The neighbors are not restored when `VlanX` comes back up; they are relearned.

**Host VLAN removal (`removeHostVlan`).** This also removes any `dummy` membership:

```
/bin/bash -c "/sbin/ip link del Vlan<X> &&
              { /sbin/bridge vlan del vid <X> dev dummy 2>/dev/null;
                /sbin/bridge vlan del vid <X> dev Bridge self; }"
```

**Runtime change (`setHostVlanAutostate(vlan_id, enabled)`).** Both directions are idempotent, so the same function is used for reconciliation. When enabling, the sysctls are set to `1` before `dummy` is removed, so the carrier drop flushes both neighbor families. When disabling, `arp_evict_nocarrier` is restored to `0` after `dummy` is added:

```
enabled:  echo 1 > /proc/sys/net/ipv4/conf/Vlan<X>/arp_evict_nocarrier
          echo 1 > /proc/sys/net/ipv6/conf/Vlan<X>/ndisc_evict_nocarrier
          /bin/bash -c "/sbin/bridge vlan del vid <X> dev dummy 2>/dev/null || true"
disabled: /sbin/bridge vlan add vid <X> dev dummy
          echo 0 > /proc/sys/net/ipv4/conf/Vlan<X>/arp_evict_nocarrier
```

**Warm-restart snapshot.** On master, the docker warm-restart path runs no command per VLAN: vlanmgrd only inserts the key into `m_vlans`. This design reads the host state once, at the start of that path, and reconciles from the parsed sets:

```
ip -d -j link show type vlan
bridge -j vlan show dev dummy
```

The first command lists every VLAN device, including whether it has `bridge_binding`. The second lists the VLAN IDs programmed on `dummy`. `isHostVlanBridgeBound` is a lookup in the first set, not a per-VLAN `ip link show`. A `bridge vlan add` or `bridge vlan del` runs only when `dummy` membership disagrees with the configured autostate. The two reads run whether or not autostate is used. They replace up to two process spawns per VLAN (up to 8188 processes for 4094 VLANs).

**State tracking.** vlanmgrd keeps two in-memory sets:

- `m_autostateVlans`: VLANs whose current host programming has autostate enabled.
- `m_unboundVlans`: VLANs retained from an older vlanmgrd without `bridge_binding`.

**`doVlanTask` flow for `SET VLAN|VlanX`:**

The docker warm-restart path loads the two snapshots above once, before this per-VLAN flow.

```mermaid
flowchart TD
    A["SET VLAN|VlanX<br/>parse autostate == enabled"] --> B{"STATE_DB has VlanX<br/>and not in m_vlans?<br/>(docker warm restart)"}
    B -- yes --> C{"VlanX in the<br/>bridge_binding snapshot?"}
    C -- yes --> D["reconcile dummy from snapshot<br/>bridge command only if mismatched"]
    C -- no --> E["add to m_unboundVlans<br/>WARN if autostate enabled"]
    D --> F["record in m_vlans / m_autostateVlans<br/>skip further processing"]
    E --> F
    B -- no --> G{"VlanX in m_vlans?"}
    G -- no --> H["addHostVlan(vlan_id, autostate)<br/>record in m_autostateVlans"]
    G -- yes --> I{"autostate changed?"}
    I -- no --> K["continue with admin_status / mtu / mac / members"]
    I -- yes --> J{"in m_unboundVlans?"}
    J -- yes --> L["WARN: takes effect after VLAN is recreated"]
    J -- no --> M["setHostVlanAutostate()<br/>NOTICE log"]
    L --> N["update m_autostateVlans"]
    M --> N
    H --> K
    N --> K
```

On `DEL VLAN|VlanX`, the VLAN is removed from `m_vlans`, `m_autostateVlans` and `m_unboundVlans`.

VLAN member handling (`doVlanMemberTask`) is unchanged. Adding or removing real members and their link state changes are handled entirely by the kernel through `bridge_binding`.

#### 7.4. Sequence: enabling autostate on an existing VLAN

```mermaid
sequenceDiagram
    participant U as User
    participant CLI as config vlan autostate
    participant CDB as CONFIG_DB
    participant VM as vlanmgrd
    participant K as Linux kernel
    participant Z as zebra

    U->>CLI: config vlan autostate 100 enabled
    CLI->>CLI: validate VLAN ID (2-4094), that Vlan100 exists, and that it is not in VXLAN_TUNNEL_MAP
    CLI->>CDB: HSET VLAN|Vlan100 autostate enabled
    CDB-->>VM: SET VLAN|Vlan100
    VM->>K: set arp_evict_nocarrier and ndisc_evict_nocarrier to 1
    VM->>K: bridge vlan del vid 100 dev dummy
    K->>K: recompute Vlan100 carrier from real members
    alt all members down / no members
        K-->>Z: RTM_NEWLINK Vlan100 oper down
        K->>K: flush IPv4 and IPv6 neighbors
        Z->>Z: withdraw connected subnet
    else at least one member up
        K-->>Z: Vlan100 stays up
    end
```

#### 7.5. SWSS and syncd changes

- **swss:** only vlanmgrd (cfgmgr) changes. orchagent does not change: it continues to create the SAI VLAN and router interface objects as today.
- **syncd:** no changes.

#### 7.6. DB and schema changes

| DB | Change |
|----|--------|
| CONFIG_DB | New optional field `autostate` (`enabled`/`disabled`) in the `VLAN` table. See [Section 9.3](#93-config-db-enhancements). |
| APPL_DB | No change. vlanmgrd does not propagate `autostate` to `VLAN_TABLE`. |
| STATE_DB | No change. |
| ASIC_DB, COUNTERS_DB, LOGLEVEL_DB | No change. |

#### 7.7. Linux dependencies

- The kernel must support `VLAN_FLAG_BRIDGE_BINDING` (Linux 5.5 and later). Kernels through 6.12 honor the flag only at VLAN device creation, as described in [Section 7.2](#72-linux-mechanism).
- iproute2 must support `ip link add ... type vlan ... bridge_binding on` and show the `BRIDGE_BINDING` flag in `ip -d link show`. Debian trixie iproute2 (6.15) does both.
- The design does not depend on runtime `bridge_binding` toggling, so it works the same on kernels before and after the upstream change.
- Neighbor eviction follows autostate. For `disabled`, `arp_evict_nocarrier` stays `0`, as today, and the interface does not lose carrier. For `enabled`, both `arp_evict_nocarrier` and `ndisc_evict_nocarrier` are `1` before `VlanX` can lose carrier. Carrier loss flushes IPv4 and IPv6 neighbors together, so a retained IPv4 host entry does not keep pointing into the down VLAN after its subnet is withdrawn. Coming back up does not restore the neighbors.

#### 7.8. Behavioral and timing notes

- Linux linkwatch rate-limits carrier-up events. When a member comes up, `VlanX` becomes operationally up within about 1 second. Going down is immediate.
- With autostate disabled, `dummy` is a member of the VLAN, so the kernel bridge also floods that VLAN's broadcast and unknown-unicast traffic to `dummy`, which discards it. This affects only the CPU (slow-path) bridge, not ASIC forwarding.
- The VLAN's admin state (`admin_status`) is independent of autostate. An admin-down VLAN stays down regardless of autostate.

#### 7.9. Scalability and performance

- There are no new processes, timers or polling.
- VLAN creation: the optional `dummy` step is chained into the existing `bash -c` command, so creation spawns no additional processes.
- Runtime autostate change: one `bridge` command per change.
- Docker warm restart: two JSON reads at the start of the path (`ip -d -j link show type vlan` and `bridge -j vlan show dev dummy`), then one `bridge` command only for each VLAN whose `dummy` membership disagrees with CONFIG_DB. On master this path runs no command. The two reads are new work on every swss docker warm restart. See [Section 10](#10-warmboot-and-fastboot-design-impact).
- The supported number of VLANs (up to 4094) is unchanged.

#### 7.10. Docker and build dependencies

- No new docker or build dependencies.
- The sonic-buildimage `src/sonic-swss` and `src/sonic-utilities` submodule pointers must be updated once the swss and utilities PRs merge.

#### 7.11. Management interfaces

- CLI: new `config vlan autostate` command and a new `show vlan brief` column. See [Section 9.2](#92-cliyang-model-enhancements).
- YANG: new `autostate` leaf in `sonic-vlan`. Interfaces generated from the YANG model, such as GCU / `config apply-patch`, can set the field.
- SNMP / RestAPI / gNMI: no feature-specific changes. Interface operational status reported for `VlanX` reflects the kernel state.

#### 7.12. Serviceability and debug

- vlanmgrd logs to syslog:
  - `NOTICE`: `VlanX autostate enabled|disabled` when the setting changes at runtime.
  - `WARN`: `VlanX was created without bridge_binding, autostate takes effect after the VLAN is recreated`, for VLANs left over from an older vlanmgrd.
  - Failed `ip` / `bridge` commands raise the existing `EXEC_WITH_ERROR_THROW` error logs.
- sonic-utilities logs `setting autostate to <mode> for VlanX` at INFO level.
- Useful debug commands:

  ```
  show vlan brief                                  # configured autostate
  sonic-db-cli CONFIG_DB HGETALL "VLAN|Vlan100"    # CONFIG_DB value
  ip -d link show Vlan100                          # BRIDGE_BINDING flag, oper state
  cat /sys/class/net/Vlan100/carrier               # 1 = up, 0 = down
  bridge vlan show dev dummy                       # dummy is a member only for autostate-disabled VLANs
  bridge vlan show vid 100                         # real members of VLAN 100
  ```

#### 7.13. Platform dependency

The feature is platform independent. It uses only the Linux host network stack and needs nothing from platform or SAI vendors.

### 8. SAI API

No SAI API changes. No SAI APIs or attributes are newly used.

### 9. Configuration and management

There are no breaking changes. VLANs without the `autostate` field keep their current behavior.

#### 9.1. Manifest (if the feature is an Application Extension)

Not applicable. This is a built-in feature.

#### 9.2. CLI/YANG model Enhancements

##### 9.2.1. Config command

```
config vlan [-n <namespace>] autostate <vid> <enabled|disabled>
```

| Argument | Description |
|----------|-------------|
| `vid` | VLAN ID. Must be in the range 2-4094, and the VLAN must exist. |
| `enabled` / `disabled` | Autostate mode. |

Behavior:

- The command writes `autostate` to `VLAN|Vlan<vid>` in CONFIG_DB (`mod_entry`, so the other VLAN fields are preserved).
- `enabled` is rejected when any `VXLAN_TUNNEL_MAP` entry has `vlan` equal to `Vlan<vid>`. `disabled` is still accepted on that VLAN.
- Errors:
  - `Invalid VLAN ID <vid> (2-4094)`
  - `Vlan<vid> does not exist`
  - `Vlan<vid> is mapped to a VNI; autostate cannot be enabled`
  - `Invalid value for "<mode>"` (click choice validation)
  - `Invalid ConfigDB. Error: ...` (YANG validation failure)

Example:

```
admin@sonic:~$ sudo config vlan autostate 1000 enabled
admin@sonic:~$ sudo config vlan autostate 1000 disabled
admin@sonic:~$ sudo config vlan autostate 5000 enabled
...
Error: Invalid VLAN ID 5000 (2-4094)
```

##### 9.2.2. Show command

`show vlan brief` gets a new `Autostate` column, placed after `Static Anycast Gateway`. A VLAN without the field is shown as `disabled`.

```
admin@sonic:~$ show vlan brief
+-----------+------------------+-----------+----------------+-------------+--------------------------+-------------+-----------------------+
|   VLAN ID | IP Address       | Ports     | Port Tagging   | Proxy ARP   | Static Anycast Gateway   | Autostate   | DHCP Helper Address   |
+===========+==================+===========+================+=============+==========================+=============+=======================+
|         3 | 200.200.200.1/24 | Ethernet8 | untagged       | disabled    | enabled                  | disabled    |                       |
+-----------+------------------+-----------+----------------+-------------+--------------------------+-------------+-----------------------+
|         4 | 100.200.200.1/24 | Ethernet4 | untagged       | disabled    | enabled                  | enabled     |                       |
+-----------+------------------+-----------+----------------+-------------+--------------------------+-------------+-----------------------+
```

Scripts that parse `show vlan brief` by column position may need updating for the new column.

##### 9.2.3. YANG model

`sonic-vlan.yang` gets a new revision and a new leaf in `VLAN_LIST`. The new revision is listed first, and its date is later than the current master revision (`2026-12-02` at the time of this writing):

```yang
revision 2026-12-29 {
    description "Add VLAN autostate";
}

leaf autostate {
    description "When enabled, the VLAN interface goes operationally down
        when all of its member ports are down. Disabled when not set.";
    type string {
        pattern "enabled|disabled";
    }
}
```

The leaf has no YANG `default`, so configurations without it stay valid and unchanged. The "disabled when not set" behavior is applied by vlanmgrd and `show vlan brief`.

##### 9.2.4. Command Reference

`doc/Command-Reference.md` in sonic-utilities is updated with the new `config vlan autostate enabled/disabled` section and the new `show vlan brief` column.

#### 9.3. Config DB Enhancements

```
VLAN|Vlan{{vlan_id}}
    "vlanid":     {{vlan_id}}
    "autostate":  "enabled" | "disabled"     ; optional, default "disabled"
    ... existing fields (admin_status, mtu, mac, members, dhcp_servers, ...) ...
```

Example `config_db.json`:

```json
"VLAN": {
    "Vlan100": {
        "vlanid": "100",
        "autostate": "enabled"
    }
}
```

Downward compatibility:

- Existing `config_db.json` files without `autostate` load unchanged, and their VLANs keep the always-up behavior.
- A configuration with `autostate` loaded on an older image fails YANG validation where YANG validation is enforced. Otherwise the older vlanmgrd ignores the field.

### 10. Warmboot and Fastboot Design Impact

**Docker warm restart of swss.** Linux VLAN devices are retained, and vlanmgrd rebuilds its in-memory state from CONFIG_DB and STATE_DB without recreating them. On master this path only inserts each existing VLAN into `m_vlans` and runs no command. With autostate, vlanmgrd first reads host state once, with `ip -d -j link show type vlan` and `bridge -j vlan show dev dummy`. For each retained VLAN it then:

1. If `bridge_binding` is absent from the snapshot (the VLAN was created by an older vlanmgrd, for example after an in-place swss upgrade), leaves the device unchanged and logs a warning if autostate is enabled. Recreating the device would delete its IP addresses and disrupt traffic, which is not acceptable during warm restart. The VLAN keeps its always-up behavior until it is recreated by a VLAN delete and add, `config reload`, or a cold or warm reboot.
2. If `bridge_binding` is set, compares `dummy` membership in the snapshot with the configured autostate. When they already match, it runs no command, so there is no disruption. When they differ, including when autostate changed in CONFIG_DB while vlanmgrd was down, it runs one `bridge vlan add` or `bridge vlan del`.

**System warm reboot / fast reboot.** The kernel restarts, so all VLAN devices are created again by vlanmgrd with `bridge_binding` and the configured autostate. Autostate does not change the data plane: ASIC forwarding and SAI objects are untouched, so warm reboot data-plane downtime is unaffected. A VLAN with autostate enabled whose members are still coming up after boot stays down until a member is up. This is the intended behavior.

### Warmboot and Fastboot Performance Impact

- **Stalls, sleeps or I/O in the boot critical chain:** none added to VLAN creation. Creation runs the same single shell command, with one optional chained `bridge` step, plus the neighbor-eviction sysctl writes. During docker warm restart, vlanmgrd runs two commands at the start of the path, `ip -d -j link show type vlan` and `bridge -j vlan show dev dummy`, then one `bridge` command only for each VLAN whose `dummy` membership disagrees with CONFIG_DB. On master this path runs no command per VLAN. The two reads, and any mismatch updates, are new work. The reads run whether or not autostate is used. The cost does not grow by a process spawn per VLAN. [Test 12](#132-system-test-cases) records the measured time for 4094 VLANs.
- **CPU-heavy processing:** none beyond parsing those two JSON snapshots once. There is no template rendering and no per-VLAN `ip link show`.
- **Third-party dependencies:** no updates.
- **Can the feature be delayed:** autostate is applied inline with VLAN creation in vlanmgrd. No separate service exists to delay.
- **Expected degradation:** negligible. No change to data-plane downtime.

### 11. Memory Consumption

- No new processes or containers.
- vlanmgrd keeps one `std::string` entry per VLAN in `m_autostateVlans` (autostate enabled) and in `m_unboundVlans` (retained older VLANs). At most about 4094 entries each, a few hundred KB at worst, and memory does not grow over time.
- CONFIG_DB: one extra small field per VLAN where it is configured.
- Kernel: one extra bridge VLAN entry on `dummy` per autostate-disabled VLAN.
- With autostate unused, the only extra memory is the `dummy` VLAN entries, which provide today's always-up behavior.

### 12. Restrictions/Limitations

1. On Linux 6.12, `bridge_binding` is honored only at VLAN device creation. VLANs created by an older vlanmgrd (without `bridge_binding`) and retained across an swss docker warm restart cannot honor autostate until they are recreated. A warning is logged.
2. The VLAN operational state is not published to APPL_DB or STATE_DB. orchagent does not track VLAN oper state.
3. The ASIC router interface for the VLAN is not brought down. Traffic redirection relies on the control plane reacting to the kernel interface state, for example zebra withdrawing the connected route.
4. No per-member exclusion from the autostate calculation.
5. When a member comes up, the VLAN comes up after up to about 1 second (kernel linkwatch rate limiting).
6. With autostate disabled, the kernel bridge floods the VLAN's broadcast and unknown-unicast traffic to `dummy`, which discards it. This affects the CPU slow path only.
7. The CLI accepts VLAN IDs 2-4094 only, consistent with the other `config vlan` commands.
8. `show vlan brief` has one additional column, so scripts that parse it positionally may need to be updated.
9. A VLAN mapped to a VNI does not go down under autostate. vxlanmgrd puts the VXLAN netdev on `Bridge`, adds it to the VLAN, and sets it up. The kernel counts any port in that VLAN that is admin up and oper up, the same rule that keeps `VlanX` up through `dummy`, so the VXLAN port keeps `VlanX` up with every front-panel member down. `config vlan autostate <vid> enabled` is rejected while any `VXLAN_TUNNEL_MAP` entry has `vlan` equal to `Vlan<vid>`. Adding a VNI map later, onto a VLAN that already has autostate enabled, is not rejected by this command, and that VLAN stays up.

### 13. Testing Requirements/Design

Existing VLAN functionality, including the always-up behavior with autostate disabled, must not regress. Warm restart must not disrupt existing VLAN interfaces.

#### 13.1. Unit Test cases

**sonic-buildimage, YANG model tests** (`src/sonic-yang-models/tests/yang_model_tests/tests/vlan.json`):

| Test | Description | Status |
|------|-------------|--------|
| `VLAN_VALID_AUTOSTATE` | `autostate` = `enabled` and `disabled` are accepted. | Pass |
| `VLAN_INVALID_AUTOSTATE` | `autostate` = `on` is rejected (pattern mismatch). | Pass |

The full sonic-yang-models test suite passes (928 tests).

**sonic-utilities** (`tests/vlan_test.py`):

| Test | Description | Status |
|------|-------------|--------|
| `test_config_vlan_autostate` | Setting `enabled` and `disabled` updates CONFIG_DB. | Pass |
| `test_config_vlan_autostate_with_nonexist_vlan` | Fails with `Vlan<id> does not exist`. | Pass |
| `test_config_vlan_autostate_with_invalid_vlan_id` | Fails with `Invalid VLAN ID`. | Pass |
| `test_config_vlan_autostate_with_invalid_mode` | Rejects values other than `enabled` / `disabled`. | Pass |
| `test_config_vlan_autostate_vni_mapped` | `enabled` fails when `VXLAN_TUNNEL_MAP` contains `Vlan<id>`. `disabled` is accepted. | To be written |
| `test_show_vlan_brief_autostate` | `show vlan brief` displays the configured value, with `disabled` by default. | Pass |
| Existing `show vlan brief` tests | 13 expected tables in `vlan_test.py` and `multi_asic_vlan_test.py` updated for the new column. | Pass |

**sonic-swss, DVS tests** (`tests/test_vlan.py`):

| Test | Description | Status |
|------|-------------|--------|
| `test_VlanAutostate` | VLAN created with `BRIDGE_BINDING`. Default: `dummy` is a member and the VLAN stays up with all members down. Enabled: `dummy` removed and the VLAN goes down. A member up brings the VLAN up, and that member going down brings it down. Disabled again: the VLAN comes back up. Removal leaves no `dummy` membership. | Written, not yet run |
| `test_VlanCreatedWithAutostate` | VLAN created with autostate enabled and no members is down. Adding an up member brings it up. Removing the only member brings it down. | Written, not yet run |

`test_VlanMgrdWarmRestart` in `tests/test_warm_reboot.py` already restarts vlanmgrd warm. It is extended with one VLAN whose autostate is enabled, one whose autostate is disabled, and one whose autostate is changed in CONFIG_DB while vlanmgrd is down. After the warm restart, `dummy` membership matches CONFIG_DB and the VLAN devices are not recreated.

**vlanmgrd command verification:** the exact commands generated by vlanmgrd were run in a Linux network namespace with the same topology (`Bridge` with `vlan_filtering`, up `dummy`, veth members). Verified cases:

- default (disabled), enabled, and runtime enable and disable
- members up, down, and up without carrier
- multiple VLANs with independent settings
- member add and remove
- `Bridge` down and up, and VLAN admin down and up
- VLAN delete
- `bridge_binding` detection on new and older VLANs, and idempotent `dummy` add and remove

#### 13.2. System Test cases

To be run on a SONiC image, with physical ports and PortChannel members:

| # | Test | Expected result |
|---|------|-----------------|
| 1 | VLAN with an IP, autostate not configured; shut all members. | `VlanX` stays up; connected route stays installed. |
| 2 | Enable autostate with all members down. | `VlanX` goes down; zebra withdraws the connected route (`show ip route`), and the route is removed from APPL_DB and ASIC_DB. |
| 3 | With autostate enabled, bring one member up, then down. | `VlanX` up within about 1 s, with the route reinstalled; then down, with the route withdrawn. |
| 4 | PortChannel as the only member; bring LAG members down and up. | `VlanX` follows the PortChannel oper state. |
| 5 | Disable autostate while all members are down. | `VlanX` comes up. |
| 6 | Create a VLAN with autostate enabled and no members. | `VlanX` is down. |
| 7a | Static single-hop eBGP neighbor (TTL 1) on the VLAN subnet; enable autostate and shut all members. | The BGP session goes down when zebra reports the interface down. |
| 7b | Dynamic `BGP_PEER_RANGE` peer on the VLAN subnet (`ebgp-multihop 255`, no `fast-convergence`); enable autostate and shut all members. | The session stays up until the configured hold timer expires. In frrcfgd mode, `fast_external_failover` set to `false` also disables the interface-down path, so a single-hop peer in that mode waits for the hold timer too. |
| 8 | `config save` and `config reload` with autostate configured. | The setting persists and the oper state matches. |
| 9 | Cold reboot with autostate configured. | The setting persists and the oper state matches. |
| 10 | Docker warm restart with mixed autostate VLANs. Record whether `WARM_RESTART_ENABLE_TABLE\|swss` or `\|system` exists, run `config warm_restart enable swss`, then `systemctl restart swss`. Restore the previous key afterwards, and delete it if it was absent, because `config warm_restart disable` writes `false`. | Compare `ip -d link show type vlan` and `bridge vlan show dev dummy` before and after. No `VlanX` flaps; `dummy` membership and autostate settings are unchanged. A restart without the warm-restart enable key is a cold start: swss flushes APPL_DB, vlanmgrd recreates `Bridge` and every `VlanX`, and this row does not pass. |
| 11 | Warm reboot with autostate VLANs. | No additional data-plane disruption beyond the warm-reboot baseline; settings are applied after reboot. |
| 12 | Scale: 4094 VLANs, half with autostate enabled, including a swss docker warm restart. | Config loads; no vlanmgrd errors; toggling works. Record the measured vlanmgrd reconcile time for 4094 VLANs. |
| 13 | Regression: existing sonic-mgmt VLAN and SVI tests. | Pass. |
| 14 | Autostate-enabled VLAN with an IPv4 neighbor and an IPv6 neighbor; shut all members, then bring one member up. | After `VlanX` goes down, both neighbors are gone from `show arp`, `show ndp`, and APPL_DB `NEIGH_TABLE`. After `VlanX` comes back up, they are not restored until they are relearned. |
| 15 | VLAN present in `VXLAN_TUNNEL_MAP`; run `config vlan autostate <vid> enabled`, then shut all front-panel members. | The command is rejected. `VlanX` stays up. |

`tests/vlan/test_autostate_disabled.py` in sonic-mgmt already covers case 1: the VLAN interface stays up with all members shut. Cases 2-6 extend that test instead of adding a second test of the same behavior. Case 10 is included in that extension.

### 14. Open/Action items - if any

1. Run the DVS tests (`test_VlanAutostate`, `test_VlanCreatedWithAutostate`) on a docker-sonic-vs build.
2. Validate on hardware, including PortChannel members and BGP interaction ([Section 13.2](#132-system-test-cases)).
3. Extend sonic-mgmt `tests/vlan/test_autostate_disabled.py` for cases 2-6 and 10 in [Section 13.2](#132-system-test-cases).
4. Submit the sonic-swss, sonic-utilities, and sonic-buildimage changes. Update the `src/sonic-swss` and `src/sonic-utilities` submodule pointers in sonic-buildimage after the swss and utilities changes merge.
5. Decide whether to publish the VLAN operational state to STATE_DB in a follow-up.
6. Once kernels with runtime `bridge_binding` support (around 6.14 and later) are used, consider whether older VLANs could be migrated without being recreated.
