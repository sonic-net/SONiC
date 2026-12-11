# OpenConfig Model Support for SONiC RSTP

# High Level Design Document
#### Rev 0.6

# Table of Contents
 * [List of Tables](#list-of-tables)
 * [Revision](#revision)
 * [About This Manual](#about-this-manual)
 * [Related Documents](#related-documents)
 * [Scope](#scope)
 * [Definition/Abbreviation](#definitionabbreviation)
 * [1 Feature Overview](#1-feature-overview)
 * [1.1 Requirements](#11-requirements)
 * [1.2 Design Overview](#12-design-overview)
 * [2 Functionality](#2-functionality)
 * [3 Design](#3-design)
 * [3.1 Overview](#31-overview)
 * [3.1.1 UMF Translation](#311-umf-translation)
 * [3.1.2 Mapping Rules and Exceptions](#312-mapping-rules-and-exceptions)
 * [3.2 DB Changes](#32-db-changes)
 * [4 OpenConfig to SONiC Mapping Table](#4-openconfig-to-sonic-mapping-table)
 * [4.1 Global / RSTP Instance](#41-global--rstp-instance)
 * [4.2 RSTP Interfaces](#42-rstp-interfaces)
 * [4.3 Common Interfaces](#43-common-interfaces)
 * [4.4 Operational State](#44-operational-state)
 * [4.5 Unsupported](#45-unsupported)
 * [5 User Interface](#5-user-interface)
 * [5.1 Data Models](#51-data-models)
 * [5.2 REST API Support](#52-rest-api-support)
 * [5.3 gNMI Support](#53-gnmi-support)
 * [6 Error Handling](#6-error-handling)
 * [7 Unit Test Cases](#7-unit-test-cases)

# List of Tables
[Table 1: Abbreviations](#table-1-abbreviations)

OpenConfig to SONiC mapping tables: [Section 4](#4-openconfig-to-sonic-mapping-table)

# Revision
| Rev | Date | Author | Change Description |
|:---:|:-----------:|:---------------------------:|-----------------------------------|
| 0.1 | 11/16/2026 | Malavika Unnikrishnan | Initial UMF mapping for OpenConfig RSTP |
| 0.2 | 12/01/2026 | Malavika Unnikrishnan | RSTP-mode-only disable; REPLACE preserves sibling fields on shared Redis rows; packed IEEE Bridge ID and native `link_type auto` notes |
| 0.3 | 12/04/2026 | Malavika Unnikrishnan | Enable rejected while MST/PVST is configured; CLI-equivalent port validation; REPLACE resets omitted own-view fields; OpenConfig `port-priority` range 1..240 (native 0 omitted on GET) |
| 0.4 | 12/08/2026 | Malavika Unnikrishnan | Aligned to the native RSTP HLD (sonic-net/SONiC#2570): `STP_PORT` lifecycle follows enable and VLAN membership with the RSTP port defaults; `bridge_address` is a packed Bridge ID; `hold_time` (Transmit Hold Count) maps to `rstp/state/hold-count`; operational timers and bridge priority read from `STP_RSTP_INST_TABLE` |
| 0.5 | 12/10/2026 | Malavika Unnikrishnan | SONiC augment module `openconfig-spanning-tree-ext`: per-port `enabled` and `bpdu-guard-do-disable`, the `ROOT-INC` port state and the read-only `rstp/state/vlans-mapped`; `port-priority` accepts 0..240; PortChannel VLAN membership tests |
| 0.6 | 12/11/2026 | Malavika Unnikrishnan | Leaf-level PUT is validated like PATCH (bridge-priority multiple of 4096, timer relation); a single-leaf REPLACE resets only that leaf, not the sibling port leaves; PUT `/stp` enabling RSTP keeps the payload values; an `enabled-protocol` value that does not parse is rejected instead of disabling RSTP; DELETE of `bpdu-guard-do-disable` resets it to `false` and keeps the row |

# About this Manual
This document is the UMF (transformer) design for OpenConfig spanning-tree **RSTP**. It maps `/openconfig-spanning-tree:stp` onto the CONFIG_DB `STP` / `STP_PORT` and APPL_DB `STP_RSTP_*` tables defined by the native RSTP HLD ([sonic-net/SONiC#2570](https://github.com/sonic-net/SONiC/pull/2570)), which is the source of truth for RSTP behavior and table schema.

It is mapping only. It does not add native RSTP leaves, daemons, or CLI.

OpenConfig xpath root:

```
/openconfig-spanning-tree:stp
```

# Related Documents
| Document | Description |
|----------|-------------|
| Management Framework.md | UMF architecture |
| [SONiC_RSTP_HLD.md](https://github.com/sonic-net/SONiC/pull/2570) | Native IEEE 802.1w RSTP mode: `STP\|GLOBAL mode=rstp`, `STP_PORT` lifecycle and defaults, `STP_RSTP_INST_TABLE` / `STP_RSTP_PORT_TABLE` schema |

# Scope
- **In scope:** REST and gNMI Get, Set, Delete, and Subscribe for RSTP enable, timers, bridge priority, and the port leaves in [Section 4](#4-openconfig-to-sonic-mapping-table).
- **Out of scope:** MSTP, rapid-pvst, native STP daemon design, and the not-supported leaves in [Section 4.5](#45-unsupported).
- Supported attributes in the OpenConfig YANG tree:

```
module: openconfig-spanning-tree
  +--rw stp
     +--rw global
     |  +--rw config
     |  |  +--rw enabled-protocol*   identityref
     |  +--ro state
     |     +--ro enabled-protocol*   identityref
     +--rw rstp
     |  +--rw config
     |  |  +--rw hello-time?         uint8
     |  |  +--rw max-age?            uint8
     |  |  +--rw forwarding-delay?   uint8
     |  |  +--rw bridge-priority?    oc-stp-types:stp-bridge-priority-type
     |  +--ro state
     |  |  +--ro hello-time?         uint8
     |  |  +--ro max-age?            uint8
     |  |  +--ro forwarding-delay?   uint8
     |  |  +--ro bridge-priority?    oc-stp-types:stp-bridge-priority-type
     |  |  +--ro bridge-address?     oc-yang:mac-address
     |  |  +--ro designated-root-priority?   oc-stp-types:stp-bridge-priority-type
     |  |  +--ro designated-root-address?    oc-yang:mac-address
     |  |  +--ro root-port?          uint16
     |  |  +--ro root-cost?          uint32
     |  |  +--ro hold-count?         uint8
     |  +--rw interfaces
     |     +--rw interface* [name]
     |        +--rw name      -> ../config/name
     |        +--rw config
     |        |  +--rw name?            oc-if:base-interface-ref
     |        |  +--rw cost?            uint32
     |        |  +--rw port-priority?   oc-stp-types:stp-port-priority-type
     |        +--ro state
     |           +--ro name?            oc-if:base-interface-ref
     |           +--ro cost?            uint32
     |           +--ro port-priority?   oc-stp-types:stp-port-priority-type
     |           +--ro port-num?        uint16
     |           +--ro role?            identityref
     |           +--ro port-state?      identityref
     |           +--ro designated-*     ...
     +--rw interfaces
        +--rw interface* [name]
           +--rw name      -> ../config/name
           +--rw config
           |  +--rw name?         oc-if:base-interface-ref
           |  +--rw edge-port?    identityref
           |  +--rw link-type?    enumeration
           |  +--rw guard?        enumeration
           |  +--rw bpdu-guard?   boolean
           +--ro state
              +--ro name?         oc-if:base-interface-ref
              +--ro edge-port?    identityref
              +--ro link-type?    enumeration
              +--ro guard?        enumeration
              +--ro bpdu-guard?   boolean
```

# Definition/Abbreviation
### Table 1: Abbreviations
| **Term** | **Definition** |
|----------|----------------|
| UMF | Unified Management Framework (translib + transformers) |
| RSTP | Rapid Spanning Tree Protocol |

# 1 Feature Overview
## 1.1 Requirements
1. Map OpenConfig RSTP onto the `STP|GLOBAL` and `STP_PORT|<if>` CONFIG_DB rows from the native RSTP HLD, with the same row lifecycle and defaults as the native CLI.
2. Enable/disable uses protocol CONFIG_DB (`mode=rstp`). UMF never writes `FEATURE|*`.
3. Accept only identity `RSTP` in `enabled-protocol`.
4. Map timers and bridge-priority on `/openconfig-spanning-tree:stp/rstp/config`.
5. Map cost / port-priority on `/openconfig-spanning-tree:stp/rstp/interfaces`. Map edge-port / link-type / guard / bpdu-guard / bpdu-guard-do-disable / enabled on `/openconfig-spanning-tree:stp/interfaces`.
6. Reject `EDGE_AUTO` and guard `LOOP`.
7. Mark MSTP, rapid-pvst, and the leaves in [Section 4.5](#45-unsupported) as not-supported.
8. Operational state GET reads APPL_DB `STP_RSTP_INST_TABLE` / `STP_RSTP_PORT_TABLE` when those rows exist. `rstp/state` hello-time, max-age and forwarding-delay report the configured timers.
9. Apply the checks the native CLI makes on `STP|GLOBAL`: bridge priority is a multiple of 4096, and `2*(forward_delay-1) >= max_age >= 2*(hello_time+1)`.

## 1.2 Design Overview
Leaves map through the annotation (table, key and field names) with field transformers for enums and packed values, a pre-transformer that rejects RSTP writes while RSTP is not the configured mode, and a post-transformer (`stp_post_xfmr`) that owns the shared `STP|GLOBAL` / `STP_PORT` rows, the DELETE and REPLACE scope, and the global validation. A hook in the switched-vlan and VLAN delete transformers keeps `STP_PORT` in step with VLAN membership in RSTP mode. Mapping only onto native STP tables already owned by the RSTP implementation. No new Redis tables and no new native yang leaves from UMF.

# 2 Functionality
A REST or gNMI client enables RSTP, sets hello-time / max-age / forwarding-delay / bridge-priority, and sets per-port cost, priority, edge, link-type, root-guard, and bpdu-guard. GET returns CONFIG_DB for config leaves and APPL_DB for operational state when present.

# 3 Design
## 3.1 Overview
OpenConfig YANG → `openconfig-spanning-tree-annotation.json` → `xfmr_stp.go` → CONFIG_DB / APPL_DB.

### 3.1.1 UMF Translation
| Artifact | Role |
|----------|------|
| `openconfig-spanning-tree-annotation.json` | `STP\|GLOBAL` / `STP_PORT` / `STP_RSTP_*` table, key and field mappings (`table-owner false` on the shared rows); pre/post transformers on `/openconfig-spanning-tree:stp`; `validate-xfmr` that hides the RSTP view unless `mode=rstp`; not-supported on MSTP / rapid-pvst / unused leaves |
| `openconfig-spanning-tree-ext.yang` | SONiC augment module for what the stock model lacks: `enabled` and `bpdu-guard-do-disable` on `/stp/interfaces/interface/config` and `state`, the `ROOT-INC` port-state identity, and `rstp/state/vlans-mapped` |
| `openconfig-spanning-tree-types.yang` | `stp-port-priority-type` range widened from 1..240 to 0..240 to match `sonic-spanning-tree.yang` |
| `xfmr_stp.go` | Field transformers (`enabled-protocol`, port priority, edge-port, link-type, guard, packed Bridge IDs, port role and state, configured timers), `stp_pre_xfmr`, `stp_post_xfmr`, and the port and global validation |
| `sw_vlan.go` | Calls `syncRstpPortForVlanMembership` after switched-vlan SET/DELETE and VLAN delete |

### 3.1.2 Mapping Rules and Exceptions
| Rule | Detail |
|------|--------|
| Enable | `enabled-protocol` containing `RSTP` writes `STP|GLOBAL mode=rstp` plus default timers if absent. Like `config spanning_tree enable rstp`, it is rejected while `mode` is `mst` or `pvst`, and it creates an `STP_PORT` row with the RSTP port defaults for every `PORT` / `PORTCHANNEL` that is already in `VLAN_MEMBER`. Setting `RSTP` again while RSTP is already enabled is a no-op and does not reset port rows. |
| Port defaults | New `STP_PORT` rows get the native RSTP defaults: `enabled=true`, `edge_port=false`, `link_type=auto`, `root_guard=false`, `bpdu_guard=false`, `bpdu_guard_do_disable=false`, `priority=128`. `path_cost` is not written, so stpd derives the cost from port speed. |
| VLAN membership | In RSTP mode, the first VLAN added to an Ethernet / PortChannel through `openconfig-vlan` switched-vlan creates its `STP_PORT` row with the defaults, and removing its last VLAN (switched-vlan DELETE or deleting the VLAN interface) deletes the row, matching `config vlan member add/del`. In other modes UMF does not touch `STP_PORT`. |
| Per-port enable | Native `config spanning_tree interface enable/disable` toggles `STP_PORT.enabled`. OpenConfig has no such leaf in stock STP, so the SONiC extension module `openconfig-spanning-tree-ext` adds `enabled` (boolean, default true) to `/openconfig-spanning-tree:stp/interfaces/interface/config` and `state`. PATCH/PUT of `enabled` writes `STP_PORT.enabled`; DELETE restores `true` and keeps the row. The `STP_PORT` row itself still follows VLAN membership: DELETE of the interface list entry does not delete it. |
| Disable | Empty `enabled-protocol`, DELETE `/openconfig-spanning-tree:stp`, DELETE `/openconfig-spanning-tree:stp/rstp`, or DELETE `enabled-protocol` deletes `STP|GLOBAL` and `STP_PORT` rows. DELETE `/openconfig-spanning-tree:stp/rstp` is RSTP-mode only: it is a no-op when `mode` is `mst` or `pvst`. DELETE `/openconfig-spanning-tree:stp/global` or `/openconfig-spanning-tree:stp/global/config` (without the `enabled-protocol` leaf) does not disable. UMF does not write `FEATURE|*`. |
| RSTP-only | Any other `enabled-protocol` identity is rejected. GET is silent (empty tree) when `mode` is not `rstp`. |
| Timer DELETE | DELETE of a timer leaf restores the UMF default (`hello-time=2`, `max-age=20`, `forwarding-delay=15`, `bridge-priority=32768`), it does not disable RSTP. DELETE `/openconfig-spanning-tree:stp/rstp/config` resets those timers only. |
| REPLACE siblings | REPLACE of `/openconfig-spanning-tree:stp/rstp` preserves `mode=rstp` on the shared `STP|GLOBAL` row. REPLACE of `/openconfig-spanning-tree:stp/rstp/interfaces` preserves common-view `STP_PORT` fields (`edge_port`, `link_type`, `root_guard`, `bpdu_guard`, `bpdu_guard_do_disable`, `enabled`). REPLACE of `/openconfig-spanning-tree:stp/interfaces` preserves RSTP-view `path_cost` / `priority`. Fields owned by the replaced view and omitted from the payload are removed (timers return to their defaults), so REPLACE is not a PATCH. Ownership is by target: the whole tree, a view, an interface list, one interface entry or its `config` container own the sibling leaves; a REPLACE of a single leaf (for example `edge-port`) replaces only that leaf. |
| Port validation | Creating an `STP_PORT` row applies the `config spanning_tree interface enable` checks: the interface is a `PORT` or `PORTCHANNEL`, has no IP address, is not a PortChannel member, and is a VLAN member. Native `STP_PORT.ifname` is a plain string, so CVL does not catch these. |
| Port split | Cost and port-priority are under `/openconfig-spanning-tree:stp/rstp/interfaces`. Edge, link-type, guard, and bpdu-guard are under `/openconfig-spanning-tree:stp/interfaces`. Both write `STP_PORT|<if>`. |
| Enums | `edge-port` `EDGE_ENABLE`/`EDGE_DISABLE` → `edge_port` true/false. `EDGE_AUTO` is rejected. `link-type` `P2P`/`SHARED` → `point-to-point`/`shared`. Native `link_type` `auto` (the row default) has no OpenConfig enum and is omitted on GET; DELETE of `link-type` removes the field, which the native default treats as `auto`. `guard` `ROOT`/`NONE` → `root_guard` true/false. `LOOP` is rejected. Port state `ROOT-INC` (root-guard inconsistent) is reported as the extension identity `openconfig-spanning-tree-ext:ROOT-INC`; `DISCARDING` and `BLOCKING` both report `BLOCKING`. |
| First port PATCH | A port SET on a VLAN member that has no `STP_PORT` row yet (for example a VLAN added outside UMF before RSTP was enabled) creates the row with the port defaults first. |
| Native dependency | The `STP_PORT.edge_port` and `link_type` musts in `sonic-spanning-tree.yang` are written as `not(mode='pvst')`. CVL only evaluates the first DB lookup in `mode='mst' or mode='rstp'`, which rejected both leaves in RSTP mode. `mode!='pvst'` is also avoided: it is false when `STP\|GLOBAL` is absent, so deleting `STP\|GLOBAL` and `STP_PORT` together (DELETE `/stp/rstp`) failed whenever a port row carried `edge_port` or `link_type`. |
| Global validation | Like the native `config spanning_tree` commands, `bridge-priority` must be a multiple of 4096 (0 to 61440) and the timers must satisfy `2*(forward-delay-1) >= max-age >= 2*(hello-time+1)`; the check runs on the merged request, so one request may change several timers. A timer DELETE (reset to default) is checked the same way. A violation is InvalidArgs and nothing is written. |
| enabled-protocol instance DELETE | DELETE of `enabled-protocol=<identity>` disables RSTP only when the identity is `RSTP`. DELETE of another identity (for example `MSTP`) is a no-op. |
| Port priority | Native `priority` allows 0..240 (`sonic-spanning-tree.yang`, CLI). The OpenConfig `stp-port-priority-type` is widened to 0..240 to match, so SET and GET of 0 are accepted and a native 0 is reported as 0. |
| Unknown if GET | GET of a concrete interface that is absent from CONFIG_DB `STP_PORT` and APPL_DB `STP_RSTP_PORT_TABLE` returns NotFound when RSTP is enabled. |

## 3.2 DB Changes
No new tables.

| DB | Table | Written / read by UMF |
|----|-------|------------------------|
| CONFIG_DB | `STP\|GLOBAL` | write/read `mode`, `hello_time`, `max_age`, `forward_delay`, `priority` |
| CONFIG_DB | `STP_PORT\|<if>` | write/read `path_cost`, `priority`, `edge_port`, `link_type`, `root_guard`, `bpdu_guard`, `enabled`, `bpdu_guard_do_disable`; `enabled` and `bpdu_guard_do_disable` are also written with the row defaults on row create |
| CONFIG_DB | `VLAN_MEMBER\|<vlan>\|<if>` | read to decide `STP_PORT` create/delete |
| APPL_DB | `STP_RSTP_INST_TABLE:0` | read-only state |
| APPL_DB | `STP_RSTP_PORT_TABLE:<if>` | read-only state |

# 4 OpenConfig to SONiC Mapping Table

## 4.1 Global / RSTP Instance

| OpenConfig YANG Node | Extension | DB Name | Table:Field | Notes |
|----------------------|-----------|---------|-------------|-------|
| `/openconfig-spanning-tree:stp` | | CONFIG_DB | subtree `stp_xfmr` | |
| `/openconfig-spanning-tree:stp/global/config/enabled-protocol` | | CONFIG_DB | `STP\|GLOBAL.mode` | `RSTP` → `rstp`; empty/DELETE disables |
| `/openconfig-spanning-tree:stp/global/state/enabled-protocol` | | CONFIG_DB | `STP\|GLOBAL.mode` | |
| `/openconfig-spanning-tree:stp/rstp/config/hello-time` | | CONFIG_DB | `STP\|GLOBAL.hello_time` | default 2 on DELETE |
| `/openconfig-spanning-tree:stp/rstp/state/hello-time` | field-transformer | CONFIG_DB | `STP\|GLOBAL.hello_time` | Configured value, so state mirrors config. Returned with the `STP_RSTP_INST_TABLE:0` state container; the root bridge's `root_hello_time` is not exposed |
| `/openconfig-spanning-tree:stp/rstp/config/max-age` | | CONFIG_DB | `STP\|GLOBAL.max_age` | default 20 on DELETE |
| `/openconfig-spanning-tree:stp/rstp/state/max-age` | field-transformer | CONFIG_DB | `STP\|GLOBAL.max_age` | Configured value; `root_max_age` is not exposed |
| `/openconfig-spanning-tree:stp/rstp/config/forwarding-delay` | | CONFIG_DB | `STP\|GLOBAL.forward_delay` | default 15 on DELETE |
| `/openconfig-spanning-tree:stp/rstp/state/forwarding-delay` | field-transformer | CONFIG_DB | `STP\|GLOBAL.forward_delay` | Configured value; `root_forward_delay` is not exposed |
| `/openconfig-spanning-tree:stp/rstp/config/bridge-priority` | | CONFIG_DB | `STP\|GLOBAL.priority` | default 32768 on DELETE; multiple of 4096 |
| `/openconfig-spanning-tree:stp/rstp/state/bridge-priority` | | APPL_DB | `STP_RSTP_INST_TABLE.bridge_priority` | CONFIG_DB `priority` when APPL_DB has no row |

## 4.2 RSTP Interfaces

| OpenConfig YANG Node | Extension | DB Name | Table:Field | Notes |
|----------------------|-----------|---------|-------------|-------|
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/config/name` | | CONFIG_DB | `STP_PORT` key | |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/config/cost` | | CONFIG_DB | `STP_PORT.path_cost` | |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/cost` | | CONFIG_DB | `STP_PORT.path_cost` | |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/config/port-priority` | | CONFIG_DB | `STP_PORT.priority` | |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/port-priority` | | CONFIG_DB | `STP_PORT.priority` | |

## 4.3 Common Interfaces

| OpenConfig YANG Node | Extension | DB Name | Table:Field | Notes |
|----------------------|-----------|---------|-------------|-------|
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/edge-port` | | CONFIG_DB | `STP_PORT.edge_port` | `EDGE_ENABLE`/`EDGE_DISABLE` only |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/state/edge-port` | | CONFIG_DB | `STP_PORT.edge_port` | |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/link-type` | | CONFIG_DB | `STP_PORT.link_type` | `P2P` → `point-to-point`; `SHARED` → `shared`. Native `auto` is unmapped |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/state/link-type` | | CONFIG_DB | `STP_PORT.link_type` | |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/guard` | | CONFIG_DB | `STP_PORT.root_guard` | `ROOT`/`NONE` only |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/state/guard` | | CONFIG_DB | `STP_PORT.root_guard` | |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/bpdu-guard` | | CONFIG_DB | `STP_PORT.bpdu_guard` | boolean |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/state/bpdu-guard` | | CONFIG_DB | `STP_PORT.bpdu_guard` | |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/bpdu-guard-do-disable` | openconfig-spanning-tree-ext | CONFIG_DB | `STP_PORT.bpdu_guard_do_disable` | boolean, default false. true shuts the port down on a BPDU; false blocks it. A DELETE of the leaf writes the default false; a REPLACE that omits it removes the field, which the native default also reads as false |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/state/bpdu-guard-do-disable` | openconfig-spanning-tree-ext | CONFIG_DB | `STP_PORT.bpdu_guard_do_disable` | |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/enabled` | openconfig-spanning-tree-ext | CONFIG_DB | `STP_PORT.enabled` | boolean, default true. DELETE and REPLACE that omits it restore true and keep the row |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/state/enabled` | openconfig-spanning-tree-ext | CONFIG_DB | `STP_PORT.enabled` | |

## 4.4 Operational State

Read from APPL_DB when the native daemon has populated the row. Missing APPL_DB is not treated as a config failure.

`bridge_address`, `root_address`, `desig_root`, and `desig_bridge` are IEEE 802.1 8-byte Bridge IDs packed as 16 hex digits (2-byte priority followed by 6-byte MAC, e.g. `8000022c95695468`). UMF unpacks OpenConfig `designated-*-priority` and `designated-*-address` from one value, and takes `bridge-address` from the MAC part of `bridge_address`. The priority is the top 4 bits of the 2-byte field (`value & 0xF000`); the low 12 bits are the system ID extension and are not reported, so `800a...` is priority 32768.

| OpenConfig YANG Node | DB Name | Table:Field | Notes |
|----------------------|---------|-------------|-------|
| `/openconfig-spanning-tree:stp/rstp/state/bridge-address` | APPL_DB | `STP_RSTP_INST_TABLE.bridge_address` | MAC part of the packed Bridge ID |
| `/openconfig-spanning-tree:stp/rstp/state/designated-root-priority` | APPL_DB | `STP_RSTP_INST_TABLE.root_address` | Packed IEEE Bridge ID |
| `/openconfig-spanning-tree:stp/rstp/state/designated-root-address` | APPL_DB | `STP_RSTP_INST_TABLE.root_address` | Packed IEEE Bridge ID |
| `/openconfig-spanning-tree:stp/rstp/state/root-cost` | APPL_DB | `STP_RSTP_INST_TABLE.root_path_cost` | |
| `/openconfig-spanning-tree:stp/rstp/state/hold-count` | APPL_DB | `STP_RSTP_INST_TABLE.hold_time` | The native field is the 802.1w Transmit Hold Count (default 6), which is OpenConfig `hold-count`, not `hold-time` |
| `/openconfig-spanning-tree:stp/rstp/state/root-port` | APPL_DB | `STP_RSTP_INST_TABLE.root_port` → port number from `STP_RSTP_PORT_TABLE` | Omitted when `root_port` is `Root` (this bridge is root) |
| `/openconfig-spanning-tree:stp/rstp/state/vlans-mapped` | openconfig-spanning-tree-ext | APPL_DB | `STP_VLAN_INSTANCE_TABLE:Vlan<N>` rows with `stp_instance` 0 (`STP_RSTP_INST_TABLE.vlan@` is informational and not used) | Read-only string of VLAN IDs and ranges, for example `4, 10-12`, as `show spanning_tree` prints it. Omitted when no VLAN is mapped. Requires RSTP to be the enabled protocol |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/role` | APPL_DB | `STP_RSTP_PORT_TABLE.role` | |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/port-state` | APPL_DB | `STP_RSTP_PORT_TABLE.port_state` | `ROOT-INC` → `openconfig-spanning-tree-ext:ROOT-INC`; `DISCARDING` and `BLOCKING` → `BLOCKING`; `DISABLED`, `LISTENING`, `LEARNING`, `FORWARDING` as-is |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/port-num` | APPL_DB | `STP_RSTP_PORT_TABLE.port_number` | |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/designated-root-address` | APPL_DB | `STP_RSTP_PORT_TABLE.desig_root` | Packed IEEE Bridge ID |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/designated-root-priority` | APPL_DB | `STP_RSTP_PORT_TABLE.desig_root` | Packed IEEE Bridge ID |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/designated-bridge-address` | APPL_DB | `STP_RSTP_PORT_TABLE.desig_bridge` | Packed IEEE Bridge ID |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/designated-bridge-priority` | APPL_DB | `STP_RSTP_PORT_TABLE.desig_bridge` | Packed IEEE Bridge ID |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/designated-cost` | APPL_DB | `STP_RSTP_PORT_TABLE.desig_cost` | |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/designated-port-num` | APPL_DB | `STP_RSTP_PORT_TABLE.desig_port` | |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/forward-transisitions` | APPL_DB | `STP_RSTP_PORT_TABLE.fwd_transitions` | OC leaf spelling is `forward-transisitions` |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/counters/bpdu-sent` | APPL_DB | `STP_RSTP_PORT_TABLE.bpdu_sent` | |
| `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/state/counters/bpdu-received` | APPL_DB | `STP_RSTP_PORT_TABLE.bpdu_received` | |

## 4.5 Unsupported

| OpenConfig YANG Node | Result |
|----------------------|--------|
| `/openconfig-spanning-tree:stp/mstp` | not-supported |
| `/openconfig-spanning-tree:stp/rapid-pvst` | not-supported |
| `/openconfig-spanning-tree:stp/global/config/bridge-assurance` | not-supported |
| `/openconfig-spanning-tree:stp/global/state/bridge-assurance` | not-supported |
| `/openconfig-spanning-tree:stp/global/config/etherchannel-misconfig-guard` | not-supported |
| `/openconfig-spanning-tree:stp/global/state/etherchannel-misconfig-guard` | not-supported |
| `/openconfig-spanning-tree:stp/global/config/bpduguard-timeout-recovery` | not-supported |
| `/openconfig-spanning-tree:stp/global/state/bpduguard-timeout-recovery` | not-supported |
| `/openconfig-spanning-tree:stp/global/config/loop-guard` | not-supported |
| `/openconfig-spanning-tree:stp/global/state/loop-guard` | not-supported |
| `/openconfig-spanning-tree:stp/global/config/bpdu-guard` | not-supported |
| `/openconfig-spanning-tree:stp/global/state/bpdu-guard` | not-supported |
| `/openconfig-spanning-tree:stp/global/config/bpdu-filter` | not-supported |
| `/openconfig-spanning-tree:stp/global/state/bpdu-filter` | not-supported |
| `/openconfig-spanning-tree:stp/rstp/config/hold-count` | not-supported (no native config field or CLI) |
| `/openconfig-spanning-tree:stp/rstp/state/hold-time` | not-supported (no native `dot1dStpHoldTime`; native `hold_time` is the Transmit Hold Count) |
| `/openconfig-spanning-tree:stp/rstp/state/topology-changes` | not-supported |
| `/openconfig-spanning-tree:stp/rstp/state/last-topology-change` | not-supported |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/bpdu-filter` | not-supported |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/state/bpdu-filter` | not-supported |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/edge-port` = `EDGE_AUTO` | InvalidArgs |
| `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/guard` = `LOOP` | InvalidArgs |
| `/openconfig-spanning-tree:stp/global/config/enabled-protocol` other than `RSTP` | InvalidArgs |

# 5 User Interface
## 5.1 Data Models
| Model | Source | Purpose |
|-------|--------|---------|
| openconfig-spanning-tree.yang | openconfig/public | RSTP tree |
| openconfig-spanning-tree-ext.yang | sonic-mgmt-common | SONiC augments: per-port `enabled`, `bpdu-guard-do-disable`, `ROOT-INC` identity, `rstp/state/vlans-mapped` |
| openconfig-spanning-tree-annotation.json | sonic-mgmt-common | UMF bindings and not-supported deviations |

## 5.2 REST API Support
Enable RSTP:

```
PATCH /restconf/data/openconfig-spanning-tree:stp/global/config/enabled-protocol
{"openconfig-spanning-tree:enabled-protocol": ["RSTP"]}
```

Result: `STP|GLOBAL mode=rstp` with default timers, and an `STP_PORT` row with the RSTP port defaults for every Ethernet / PortChannel VLAN member.

PATCH hello-time:

```
PATCH /restconf/data/openconfig-spanning-tree:stp/rstp/config/hello-time
{"openconfig-spanning-tree:hello-time": 1}
```

Result: `STP|GLOBAL hello_time=1`.

## 5.3 gNMI Support
Get, Set, Delete, and Subscribe on the supported paths in [Section 4](#4-openconfig-to-sonic-mapping-table). Subscribe maps Redis fields to YANG leaf names (`hello_time` → `hello-time`, `path_cost` → `cost`, `root_guard` → `guard`, `hold_time` → `hold-count`, `enabled` → `enabled`, `bpdu_guard_do_disable` → `bpdu-guard-do-disable`). ON_CHANGE is disabled on the `rstp/state` timer leaves, which are read from CONFIG_DB while their container is keyed on APPL_DB. Packed bridge IDs notify both leaves (`root_address` → `designated-root-priority`, `designated-root-address`).

# 6 Error Handling
| Condition | Result |
|-----------|--------|
| `enabled-protocol` other than RSTP | InvalidArgs |
| `enabled-protocol` value that does not parse, or names no protocol (UNSET) | InvalidArgs (`enabled-protocol value is not recognised`); RSTP is not disabled |
| Enable RSTP while `mode` is `mst` or `pvst` | InvalidArgs (`<MST\|PVST> is already configured; disable <MST\|PVST> before enabling RSTP`) |
| Port SET on an interface that fails the CLI checks | InvalidArgs (invalid name, IP configured, PortChannel member, or no VLAN) |
| `bridge-priority` not a multiple of 4096 | InvalidArgs (`STP bridge priority must be multiple of 4096`) |
| Timers violate `2*(forward-delay-1) >= max-age >= 2*(hello-time+1)` after the request is merged | InvalidArgs (names the resulting hello-time, max-age and forwarding-delay) |
| DELETE `enabled-protocol=<identity other than RSTP>` | Success, no change |
| Timer / port SET while RSTP is not enabled | InvalidArgs (`set enabled-protocol to RSTP first`) |
| `enabled` on an interface with no STP_PORT row (no VLAN membership) | NotFound, as for `cost` |
| New STP_PORT row from a list PATCH on a port that fails the CLI checks (no VLAN, IP address, PortChannel member, invalid name) | InvalidArgs |
| `EDGE_AUTO` | InvalidArgs |
| `guard LOOP` | InvalidArgs |
| `/openconfig-spanning-tree:stp/mstp` or `/openconfig-spanning-tree:stp/rapid-pvst` | Rejected as an unknown path (InvalidArgs); `deviate not-supported` removes them from the schema |
| Unknown interface GET | NotFound |
| GET while `STP\|GLOBAL.mode` is not `rstp` | Empty tree (not an error) |

# 7 Unit Test Cases
## 7.1 Functional
1. PATCH `/openconfig-spanning-tree:stp/global/config/enabled-protocol` = `RSTP` writes `STP|GLOBAL mode=rstp` and a default `STP_PORT` row for the VLAN member port only; re-enabling while enabled keeps port config.
2. PATCH `/openconfig-spanning-tree:stp/rstp/config/hello-time`, `/openconfig-spanning-tree:stp/rstp/config/max-age`, `/openconfig-spanning-tree:stp/rstp/config/forwarding-delay`, `/openconfig-spanning-tree:stp/rstp/config/bridge-priority` write the matching GLOBAL fields.
3. PATCH `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/config/cost` / `/openconfig-spanning-tree:stp/rstp/interfaces/interface[name=<if>]/config/port-priority` write `STP_PORT`.
4. PATCH `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/edge-port`, `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/link-type`, `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/guard` = `ROOT`, `/openconfig-spanning-tree:stp/interfaces/interface[name=<if>]/config/bpdu-guard` write `STP_PORT`.
5. GET of `/openconfig-spanning-tree:stp/rstp/config/bridge-priority` and `/openconfig-spanning-tree:stp/rstp/config/hello-time` matches CONFIG_DB.
6. DELETE of a timer leaf restores the default without deleting `STP|GLOBAL`.
7. REPLACE of `/openconfig-spanning-tree:stp/rstp/config` keeps `mode=rstp` and resets omitted timers to defaults.
8. REPLACE of RSTP interface config keeps existing `edge_port` / `root_guard` and removes an omitted `port-priority`.
9. PATCH `/openconfig-spanning-tree:stp` with both interface views writes the new `cost` and `edge-port` together.
9a. PATCH `enabled` false writes `STP_PORT.enabled=false` and keeps the other fields; DELETE `enabled` writes `true` and keeps the row. PATCH `bpdu-guard-do-disable` true/false writes `bpdu_guard_do_disable`; DELETE `bpdu-guard-do-disable` writes `false` and keeps the row.
9b. A PortChannel that joins a VLAN in RSTP mode gets `STP_PORT|<po>`; its member Ethernets get none; adding a VLAN while another remains leaves the row unchanged; removing the last VLAN deletes it; a PortChannel created after RSTP is on follows the same rules.
10. A native `priority` of 0 is reported as port-priority 0 on GET, and PATCH port-priority 0 is accepted.
11. GET of `bridge-address` and `hold-count` reads `STP_RSTP_INST_TABLE` (packed `bridge_address`, `hold_time`). State `hello-time` / `max-age` / `forwarding-delay` equal the CONFIG_DB timers even when `STP_RSTP_INST_TABLE` carries different `root_*` timers.
11a. A packed Bridge ID whose low 12 priority bits hold a system ID extension (`800a...`) reports priority 32768.
11b. PATCH `rstp/config` with `hello-time` 5, `max-age` 30, `forwarding-delay` 20 succeeds as one request; DELETE of `max-age` is rejected when the default would break the relation.
12. In RSTP mode, the first switched-vlan VLAN on a port creates its default `STP_PORT` row; switched-vlan DELETE of the last VLAN, or deleting the VLAN interface, deletes it. With RSTP disabled, VLAN changes do not create `STP_PORT`.
13. DELETE `/openconfig-spanning-tree:stp/rstp` deletes `STP|GLOBAL` and all `STP_PORT` rows, including rows carrying `edge_port` and `link_type`.
14. PUT `/openconfig-spanning-tree:stp` that enables RSTP with `bridge-priority` 8192, `edge-port` and `link-type` writes those values; omitted fields take the RSTP defaults.
15. A single-leaf PUT (for example `edge-port`, `cost`, `hello-time`) replaces only that leaf and keeps the other port leaves (`guard`, `link-type`, `enabled`, `bpdu-guard-do-disable`, `port-priority`) and the other timers.

## 7.2 Negative
1. Non-RSTP `enabled-protocol` is rejected.
2. `EDGE_AUTO` is rejected.
3. `guard LOOP` is rejected.
4. SET of `/openconfig-spanning-tree:stp/mstp` or `/openconfig-spanning-tree:stp/rapid-pvst` is rejected (paths removed by `deviate not-supported`).
5. GET of an unknown ifname returns NotFound.
6. DELETE `/openconfig-spanning-tree:stp/rstp` does not delete `STP|GLOBAL` when `mode` is `mst` or `pvst`.
7. Enable RSTP while `mode` is `mst` is rejected.
8. Port SET on a non-existent interface, an interface without a VLAN, a PortChannel member, or an L3 interface is rejected.
9. PATCH `port-priority` 256 is rejected (outside 0..240).
10. GET of `/openconfig-spanning-tree:stp/rstp/state/hold-time` is rejected (not-supported).
10a. PATCH `enabled` on a port with no STP_PORT row (no VLAN membership) is NotFound.
10b. GET of `/openconfig-spanning-tree:stp/rstp/state/vlans-mapped` returns the per-VLAN rows for instance 0 as ranges (`4, 10-12`), skips other instances, and ignores `vlan@` (the leaf is omitted when there are no per-VLAN rows).
11. PATCH `bridge-priority` 32769 is rejected; 0, 4096 and 61440 are accepted.
12. PATCH `hello-time` 10 with `max-age` 20, `max-age` 29 with `forwarding-delay` 15, and `forwarding-delay` 10 with `max-age` 20 are rejected and write nothing.
13. DELETE `enabled-protocol=openconfig-spanning-tree-types:MSTP` leaves RSTP enabled.
14. PATCH or PUT `enabled-protocol` with a value that does not parse, or names no protocol, is rejected and leaves RSTP enabled.
