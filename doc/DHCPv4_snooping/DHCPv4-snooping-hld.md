# DHCPv4 Snooping

## Table of Content

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions/Abbreviations](#3-definitionsabbreviations)
- [4. Overview](#4-overview)
  - [4.1 DHCP snooping concept](#41-dhcp-snooping-concept)
  - [4.2 Binding table](#42-binding-table)
  - [4.3 IP Source Guard](#43-ip-source-guard)
- [5. Requirements](#5-requirements)
  - [5.1 Phase 1 Requirements](#51-phase-1-requirements)
  - [5.2 Future work](#52-future-work)
- [6. Architecture Design](#6-architecture-design)
- [7. High-Level Design](#7-high-level-design)
  - [7.1 Modules and repositories](#71-modules-and-repositories)
  - [7.2 Installation of L2 DHCP Copp Rules](#72-installation-of-l2-dhcp-copp-rules)
  - [7.3 DHCP Snooping Container](#73-dhcp-snooping-container)
    - [7.3.1 Configuration Manager Thread](#731-configuration-manager-thread)
    - [7.3.2 DHCPv4 snooping Event Manager thread](#732-dhcpv4-snooping-event-manager-thread)
      - [7.3.2.1 APP_DB entries](#7321-app_db-entries)
      - [7.3.2.2 StateDB entries](#7322-statedb-entries)
    - [7.3.3 DHCPv4 snooping stats manager thread](#733-dhcpv4-snooping-stats-manager-thread)
    - [7.3.4 Feature enable flow](#734-feature-enable-flow)
    - [7.3.5 Feature disable flow](#735-feature-disable-flow)
    - [7.3.6 Snooping enable on a VLAN](#736-snooping-enable-on-a-vlan)
    - [7.3.7 Policy bind and unbind](#737-policy-bind-and-unbind)
    - [7.3.8 Snooping disable on a VLAN](#738-snooping-disable-on-a-vlan)
    - [7.3.9 Trusted interface add flow](#739-trusted-interface-add-flow)
    - [7.3.10 Trusted interface remove flow](#7310-trusted-interface-remove-flow)
    - [7.3.11 VLAN member add flow](#7311-vlan-member-add-flow)
    - [7.3.12 VLAN member remove flow](#7312-vlan-member-remove-flow)
    - [7.3.13 L2 VLAN deleted while snooping enabled](#7313-l2-vlan-deleted-while-snooping-enabled)
    - [7.3.14 Interface admin down and admin up](#7314-interface-admin-down-and-admin-up)
  - [7.4 dhcpSnoopOrch](#74-dhcpsnooporch)
    - [7.4.1 Overview](#741-overview)
      - [`DHCPV4_SNOOPING_VLAN`](#dhcpv4_snooping_vlan)
      - [`DHCPV4_SNOOPING_UNTRUSTED_INTERFACE`](#dhcpv4_snooping_untrusted_interface)
      - [`DHCPV4_SNOOPING_BINDING`](#dhcpv4_snooping_binding)
    - [7.4.2 Configuring ACLs](#742-configuring-acls)
      - [`DHCP_SNOOPING_INTERFACE_TABLE_TYPE`](#dhcp_snooping_interface_table_type)
      - [`DHCP_SNOOPING_INTERFACE_TABLE_ID` rules](#dhcp_snooping_interface_table_id-rules)
        - [1. Drop DHCP server messages on untrusted access ports](#1-drop-dhcp-server-messages-on-untrusted-access-ports)
        - [2. Allow DHCP client packets on the access port and VLAN](#2-allow-dhcp-client-packets-on-the-access-port-and-vlan)
        - [3. Deny all other IPv4 on the access port and VLAN](#3-deny-all-other-ipv4-on-the-access-port-and-vlan)
        - [4. Allow IPv4 traffic from a bound host on the correct interface and VLAN](#4-allow-ipv4-traffic-from-a-bound-host-on-the-correct-interface-and-vlan)
    - [7.4.3 Event sequences](#743-event-sequences)
      - [When an entry in `DHCPV4_SNOOPING_VLAN` is created](#when-an-entry-in-dhcpv4_snooping_vlan-is-created)
      - [When an entry in `DHCPV4_SNOOPING_VLAN` is deleted](#when-an-entry-in-dhcpv4_snooping_vlan-is-deleted)
      - [When an entry in `DHCPV4_SNOOPING_UNTRUSTED_INTERFACE` is created](#when-an-entry-in-dhcpv4_snooping_untrusted_interface-is-created)
      - [When an entry in `DHCPV4_SNOOPING_UNTRUSTED_INTERFACE` is deleted](#when-an-entry-in-dhcpv4_snooping_untrusted_interface-is-deleted)
      - [When an entry in `DHCPV4_SNOOPING_BINDING` is created](#when-an-entry-in-dhcpv4_snooping_binding-is-created)
      - [When an entry in `DHCPV4_SNOOPING_BINDING` is deleted](#when-an-entry-in-dhcpv4_snooping_binding-is-deleted)
      - [When an untrusted interface transitions to the operationally up state](#when-an-untrusted-interface-transitions-to-the-operationally-up-state)
      - [When an untrusted interface transitions to the operationally down state](#when-an-untrusted-interface-transitions-to-the-operationally-down-state)
      - [When a snooped VLAN is created in PortsOrch](#when-a-snooped-vlan-is-created-in-portsorch)
      - [When a snooped VLAN is removed from PortsOrch](#when-a-snooped-vlan-is-removed-from-portsorch)
  - [7.5 syncd](#75-syncd)
  - [7.6 DB and Schema changes](#76-db-and-schema-changes)
    - [7.6.1 CONFIG_DB Changes](#761-config_db-changes)
    - [7.6.2 APP_DB Changes](#762-app_db-changes)
    - [7.6.3 STATE_DB Changes](#763-state_db-changes)
    - [7.6.4 COUNTERS_DB Changes](#764-counters_db-changes)
  - [7.7 Linux dependencies and interfaces](#77-linux-dependencies-and-interfaces)
  - [7.8 Docker dependency](#78-docker-dependency)
  - [7.9 Build dependency](#79-build-dependency)
- [8. SAI API](#8-sai-api)
- [9. Configuration and management](#9-configuration-and-management)
  - [9.1. CLI](#91-cli)
    - [9.1.1. Enable/Disable DHCPv4 snooping feature](#911-enabledisable-dhcpv4-snooping-feature)
    - [9.1.2. DHCPv4 snooping policy](#912-dhcpv4-snooping-policy)
    - [9.1.3. Enable/Disable DHCPv4 snooping on a VLAN](#913-enabledisable-dhcpv4-snooping-on-a-vlan)
    - [9.1.4. Bind/unbind a policy on a VLAN](#914-bindunbind-a-policy-on-a-vlan)
    - [9.1.5. Configure trusted interfaces for DHCPv4 snooping](#915-configure-trusted-interfaces-for-dhcpv4-snooping)
    - [9.1.6. Add/Delete static entries in the DHCPv4 snooping binding table](#916-adddelete-static-entries-in-the-dhcpv4-snooping-binding-table)
    - [9.1.7. Show DHCPv4 snooping operational state](#917-show-dhcpv4-snooping-operational-state)
    - [9.1.8. Show DHCPv4 snooping binding table](#918-show-dhcpv4-snooping-binding-table)
    - [9.1.9. Show/clear DHCPv4 snooping statistics](#919-showclear-dhcpv4-snooping-statistics)
  - [9.2. YANG Model](#92-yang-model)
- [10. Warmboot and Fastboot Design Impact](#10-warmboot-and-fastboot-design-impact)
  - [10.1 Warm reboot](#101-warm-reboot)
  - [10.2 Fast reboot](#102-fast-reboot)
- [11. Memory Consumption](#11-memory-consumption)
- [12. Restrictions/Limitations](#12-restrictionslimitations)
- [13. Testing Requirements/Design](#13-testing-requirementsdesign)
  - [13.1. Unit Test cases](#131-unit-test-cases)
  - [13.2. System Test cases](#132-system-test-cases)
- [14. Open/Action items - if any](#14-openaction-items---if-any)
- [15. References](#15-references)

### 1. Revision


| Rev | Date       | Author                              | Change Description |
| --- | ---------- | ----------------------------------- | ------------------ |
| 0.1 | 09/14/2026 | Ankur Dwivedi, Ram Hegde            | Initial version    |

### 2. Scope

This document specifes the requirements of DHCPv4 snooping on SONiC and the Phase 1 high-level design for implementing this feature.
It specifies the control software architecture , Redis database changes, CLI configuration and show interfaces, warm boot, memory, and test considerations.

### 3. Definitions/Abbreviations

#### Table 1: Abbreviations

| Abbreviation | Description |
|--------------|-------------|
| **Binding table**  | The set of `(VLAN, IP, MAC, port)` tuples that represent hosts authorized to use an IP address on the switch. |
| **CoPP**           | Control Plane Policing. The SONiC mechanism that traps selected packet types from the ASIC to the CPU. |
| **DHCPv4**         | Dynamic Host Configuration Protocol for IPv4 |
| **dhcpSnoopOrch**  | The orchagent module that translates **APP_DB** snooping rows into ASIC ACL programming for rogue DHCP blocking and IPSG. |
| **dhcpv4snoopd**   | The userspace daemon in the `dhcp_snooping` container that owns configuration translation and binding learning. |
| **IPSG**           | IP Source Guard. A data-plane enforcement feature that permits IPv4 traffic only from addresses present in the binding table on the correct ingress port. |
| **PortChannel**    | Link Aggregation Group interface in SONiC |
| **Trusted port**   | A VLAN member that faces a legitimate DHCP server or uplink. DHCP server messages are accepted on trusted ports. |
| **Untrusted port** | A VLAN member that faces end hosts. DHCP server messages are denied at line rate on untrusted ports. |

### 4. Overview

#### 4.1 DHCP snooping concept

DHCP snooping is a switch security feature that mitigates rogue DHCP servers and source-address spoofing on access ports. The switch passively inspects DHCP transactions on VLANs where snooping is enabled and maintains a binding table that records which IP addresses are assigned to which hosts and on which ports.

Trusted ports connect to legitimate DHCP infrastructure or upstream switches. Untrusted ports connect to end hosts.

The switch does not allow DHCP server packets on untrusted ports. Any DHCP OFFER, ACK, or NAK received on an untrusted port is dropped at line rate. Only trusted ports may receive DHCP server traffic.

#### 4.2 Binding table

The binding table maps each leased IP address to a client MAC address and ingress port on a VLAN. The switch learns bindings from DHCP traffic and removes them on lease expiry or DHCP RELEASE. A binding becomes active for enforcement only after the lease is confirmed by a matching DHCP ACK.

#### 4.3 IP Source Guard

IP Source Guard (IPSG) validates ingress IPv4 traffic on untrusted ports against the binding table. When enabled on a VLAN, the switch denies all IPv4 on untrusted members except packets whose source IP, source MAC, and ingress port match an active binding. Trusted ports are exempt.

### 5. Requirements

#### 5.1 Phase 1 Requirements

1. Support enabling/disabling DHCPv4 snooping feature. By default, the feature is disabled.
2. Support enabling/disabling DHCPv4 snooping on a per VLAN basis. By default, snooping is disabled on all VLANs.
3. Support configuring interfaces (ports or LAGs) as trusted. By default, all interfaces are untrusted.
4. Add infrastructure to drop DHCP server packets on untrusted DHCP ports.
5. Support addition, deletion and updation of dynamic entries in the DHCPv4 snooping binding table.
6. Support adding and deleting static entries from the DHCPv4 snooping binding table manually.
7. DHCPv4 snooping should work with dhcp relay enabled or disabled on the same vlan.
8. Support enabling/disabling of IP source guard feature for a snooped vlan. By default IP source guard
   is disabled.


#### 5.2 Future work

The following items are planned for subsequent phases:

1. Implement Dynamic ARP Inspection (DAI) for IPv4 traffic.
2. Implement DHCPv6 snooping.
3. Verify that the Ethernet source MAC matches the DHCP client hardware address on untrusted ports.
4. Support configurable handling of relay agent options (Option 82) received on untrusted ports.
5. Support operator-configurable violation actions and the duration of MAC or port blocks.
6. Support control over whether a new binding may replace an existing binding for the same IP address.
7. Support capping the maximum lease duration learned from DHCP ACK messages.
8. Support an optional per-policy allow-list of trusted DHCP server addresses.
9. Apply per-port DHCP rate limits and maximum binding counts.
10. Extend the policy and CLI model to DHCPv6 snooping.

### 6. Architecture Design

The following diagram shows the architecture of the DHCPv4 snooping feature.

<div align="center"> <img src=images/dhcpv4_snooping_architecture.png width=800 /> </div>


| Redis DB       | Role in DHCP snooping                                                                                              |
| -------------- | ------------------------------------------------------------------------------------------------------------------ |
| **CONFIG_DB**  | The operator writes policy, VLAN enablement, trust, and static bindings through the CLI.                           |
| **APP_DB**     | **dhcpv4snoopd daemon** publishes programming intent consumed by **dhcpSnoopOrch** (ASIC). |
| **STATE_DB**   | **dhcpv4snoopd daemon** publishes operational bindings and VLAN state consumed by the `show` CLI and lease timers.          |
| **COUNTER_DB** | Two tables: `DHCPV4_SNOOPING_COUNTERS` written by **dhcpv4snoopd** stats manager (DHCP message counters); `DHCPV4_SNOOPING_DROP_COUNTERS` written by **syncd** via flex-counter polling (IPSG and rogue-server drops). |
| **ASIC_DB**    | **dhcpSnoopOrch** and **CoppOrch** publish SAI objects consumed by **syncd**.                                      |






### 7. High-Level Design

The feature is a **built-in SONiC capability** delivered in the standard image and not a SONiC Application Extension.

Control-plane work is split between

- **dhcpv4snoopd**, a userspace daemon that owns configuration translation and binding learning for ipv4 snooping.
- **dhcpSnoopOrch**, an orchagent module that programs the ASIC for rogue DHCP blocking and IP Source Guard.

#### 7.1 Modules and repositories


| Module                                      | Type       | Repository                    | Phase 1 change                                                                                                                                                   |
| ------------------------------------------- | ---------- | ----------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **dhcpv4snoopd**                              | Daemon     | **sonic-dhcp-snooping** (new) | New binary: Event Manager thread plus worker threads for config manager and stats manager |
| **dhcpSnoopOrch**                           | Orch       | **sonic-swss**                | New orch — programs ASIC ACLs for rogue DHCP deny and IPSG; attaches flex counters so **syncd** populates `DHCPV4_SNOOPING_DROP_COUNTERS` in **COUNTERS_DB** |
| **VlanOrch**, **PortsOrch**                 | Orch       | **sonic-swss**                | Extended — **dhcpSnoopOrch** observes VLAN and port oper-state                                                                                                   |
| **FlexCounterOrch**                         | Orch       | **sonic-swss**                | Used — IPSG deny counter polling (no code change)                                                                                                                |
| **CoppOrch**                                | Orch       | **sonic-swss**                | Extended — install L2 DHCP CoPP trap (`SAI_HOSTIF_TRAP_TYPE_DHCP_L2`) gated by `FEATURE                                                                          |
| **syncd**                                   | Daemon     | **sonic-sairedis**            | No new module — applies SAI ACL objects created by **dhcpSnoopOrch**                                                                                             |
| **config** / **show** / **sonic-clear** CLI | CLI        | **docker-dhcp-snooping**      | Config/show/clear plugins under `dockers/docker-dhcp-snooping/cli/`. `cli-plugin-tests/` run when building `docker-dhcp-snooping`. |
| **sonic-dhcp-snooping.yang**                | YANG / CVL | **sonic-yang-models**         | New YANG module and validation schema                                                                                                                            |
| **schema.h**                                | Library    | **sonic-swss-common**         | New **APP_DB** and **CounterDB** table name constants                                                                                                            |
| **docker-dhcp-snooping**                    | Packaging  | **sonic-buildimage**          | New container image, `FEATURE` entry, supervisord program                                                                                                        |
| **Integration tests**                           | QA         | **sonic-mgmt**                | Phase 1 test cases                                                                                                                                               |
#### 7.2 Installation of L2 DHCP Copp Rules

The DHCPv4 snooping feature requires copying DHCPv4 packets to the CPU for creating the binding
table entries. For this a L2 DHCP Copp rule with packet action as copy is installed when `dhcp_snooping`
feature is enabled. The `SAI_HOSTIF_TRAP_TYPE_DHCP_L2` copp trap type is used to install the dhcp L2 copp rule.
This Copp rule is removed when the `dhcp_snooping` feature is disabled. CLI command to enable/disable
`dhcp_snooping` feature is given in Section 9.1.1.

When both dhcpv4 snooping and dhcpv4 relay is enabled on the switch, there will be 2 Copp rule - L2 DHCP and L3 DHCP.

L3 DHCP traps L3 broadcast (255.255.255.255) and unicast to local router IP address. It cannot trap unicast to dhcp server packets.
 
<div align="center"> <img src=images/copp_rules_snooping_and_relay.png width=700 /> </div>

| DHCPv4 Snooping | DHCP Relay | DHCP Copp rules | Packet action |
|-----------------|------------|-----------------|---------------|
| enabled         | disabled   | L2 Copp         | copy          |
| enabled         | enabled    | L3 Copp and L2 Copp | trap and copy |
| disabled        | enabled    | L3 Copp         | trap          |

#### 7.3 DHCP Snooping Container

DHCP snooping runs in a single container named `dhcp_snooping`. The `featured` daemon watches
`FEATURE|dhcp_snooping` and starts or stops `dhcp_snooping.service`. That starts or stops the
whole container. The container hosts a **separate daemon process per IP protocol**, managed by
`supervisord`:

| Process | Binary | Package (deb) | Purpose |
|---------|--------|---------------|---------|
| `dhcpv4snoopd` | `/usr/sbin/dhcpv4snoopd` | `sonic-dhcpv4-snooping` | DHCPv4 snooping |

```
src/dhcpsnooping/
  dhcpv4snooping/     -> Debian package sonic-dhcpv4-snooping  -> /usr/sbin/dhcpv4snoopd
```

dhcpv6 snooping will be added in future inside src/dhcpsnooping directory as dhcpv6snooping/.

Stopping `dhcp_snooping.service` tears down the container and stops `dhcpv4snoopd`.

The DHCPv4 snooping daemon has the following threads:

##### 7.3.1 Configuration Manager Thread

The config manager thread does the following tasks:

1. Subscribes to the following tables in `CONFIG_DB`:

| DB | Table | Purpose of subscription |
| -- | ----- | ----------------------- |
| `CONFIG_DB` | `DHCPV4_SNOOPING_VLAN` | Track the VLANs that are snooped. |
| `CONFIG_DB` | `DHCPV4_SNOOPING_POLICY` | To get the snooping policy per VLAN. |
| `CONFIG_DB` | `DHCPV4_SNOOPING_TRUSTED_INTERFACE` | Track which interfaces (ports/LAGs) are trusted. Trusted interfaces are exempt from enforcement. |
| `CONFIG_DB` | `DHCPV4_SNOOPING_STATIC_BINDING` | To get the static bindings. Static entries are never aged out. |
| `CONFIG_DB` | `VLAN` | CONFIG VLAN add/delete (`config vlan add` / `config vlan del`). |
| `CONFIG_DB` | `VLAN_MEMBER` | Detect when a port/LAG is added to or removed from a VLAN. |
| `CONFIG_DB` | `VLAN_INTERFACE` | To know about the interface to VLAN mapping (used in DHCP relay scenario). |
| `CONFIG_DB` | `PORTCHANNEL_MEMBER` | To know the member ports of a LAG. |
| `CONFIG_DB` | `PORT` | Detect the admin status changes of the port. |
| `CONFIG_DB` | `PORTCHANNEL` | Detect the admin status changes of the LAG. |
| `CONFIG_DB` | `FEATURE` | Detect enable/disable of the `dhcp_snooping` feature. |
| `CONFIG_DB` | `FLEX_COUNTER_TABLE` | Read `POLL_INTERVAL` from the `ACL` row for the stats manager flush. |

2. Sends each `CONFIG_DB` change as an event on the inter-process communication pipe (ipc_pipe). The Event Manager thread reads from the other end of the pipe.

##### 7.3.2 DHCPv4 snooping Event Manager thread

The Event Manager thread runs entirely inside the libevent's `event_base_dispatch()`. It reacts to the
following event sources:

1. ipc_pipe - Receives config changes from config manager thread over inter process communication pipe and updates internal snooping information.

2. raw_sock - Receives DHCP packets, parses the packets and updates pending cache and binding table. Increments the corresponding in memory counters.

3. pending entry timer - Evicts stale dhcp request entries from pending cache.

4. lease timer - Evicts expired entries from binding table in `STATE_DB`. Expiry time is derived
   from dhcpv4 lease.

5. SIGINT/SIGTERM - The handler is called. When `FEATURE|dhcp_snooping` is `disabled`, that function clears the bindings and the pending cache and removes the runtime ACL rows before it frees the process. When the feature is still enabled, it only frees the process.

The following diagram shows the state transition about how the entries are added and removed from
pending list and binding tables.

<div align="center"> <img src=images/dhcpv4_messages_state_diagram.png width=600 /> </div>

The Event Manager thread writes entries to the following tables in APP_DB.

###### 7.3.2.1 APP_DB entries


| Table                                       | Written by                                                | Consumer          |
| ------------------------------------------- | --------------------------------------------------------- | ----------------- |
| `DHCPV4_SNOOPING_VLAN`                | Event Manager thread                                   | **dhcpSnoopOrch** |
| `DHCPV4_SNOOPING_UNTRUSTED_INTERFACE` | Event Manager thread                                   | **dhcpSnoopOrch** |
| `DHCPV4_SNOOPING_BINDING`             | Event Manager thread                                   | **dhcpSnoopOrch** |


###### 7.3.2.2 StateDB entries


| Table                               | Written by                                        | Consumer                 |
| ----------------------------------- | ------------------------------------------------- | ------------------------ |
| `DHCPV4_SNOOPING_VLAN`        | Event Manager thread                              | `show` CLI               |
| `DHCPV4_SNOOPING_VLAN_INTERFACE` | Event Manager thread                              | `show` CLI               |
| `DHCPV4_SNOOPING_BINDING`     | Event Manager thread                              | `show` CLI, Event Manager thread lease timers |



##### 7.3.3 DHCPv4 snooping stats manager thread

The stats manager thread does the following tasks:

1. The stats manager thread wakes up on the flex-counter poll interval and reads the in-memory DHCP message counters
   (`dhcp_request_snooped`, `dhcp_ack_snooped`, `dhcp_nak_snooped`, `dhcp_release_snooped`,
   `dhcp_decline_snooped`) that are incremented by the Event Manager thread on each received DHCP packet.

2. It writes these DHCP message counters to the `DHCPV4_SNOOPING_COUNTERS` table in `COUNTERS_DB`.

3. It clears the in-memory DHCP message counters when `clear dhcp_snooping ipv4 statistics` is run, for all VLANs or for one VLAN.

> **Note:** The security drop counters (`rogue_server_drops`, `ipsg_drop`) are **not** written by
> the stats manager. They are maintained by **syncd** via flex-counter polling on the ASIC ACL rules
> installed by **dhcpSnoopOrch**, and are stored in the separate `DHCPV4_SNOOPING_DROP_COUNTERS`
> table in `COUNTERS_DB` (see §7.6.4).

##### 7.3.4 Feature enable flow

```mermaid
sequenceDiagram
    autonumber
    participant Admin
    participant CONFIG_DB
    participant featured
    participant systemd
    participant supervisord
    participant Snoopd as dhcpv4<br/>snoopd
    participant coppmgrd
    participant APP_DB
    participant orchagent

    Admin->>CONFIG_DB: FEATURE dhcp_snooping = enabled
    CONFIG_DB-->>featured: FEATURE change
    featured->>systemd: systemctl start dhcp_snooping
    systemd->>supervisord: start container
    supervisord->>Snoopd: start daemon

    CONFIG_DB-->>coppmgrd: FEATURE change
    coppmgrd->>APP_DB: queue4_group4 dhcp_l2, action copy
    APP_DB-->>orchagent: COPP_TABLE update
    orchagent->>orchagent: create DHCP L2 trap, action COPY
    Note over orchagent: DHCP L2 copied to CPU
```

##### 7.3.5 Feature disable flow

```mermaid
sequenceDiagram
    autonumber
    participant Admin
    participant CONFIG_DB
    participant Config as config<br/>thread
    participant Events as Event Manager<br/>thread
    participant coppmgrd
    participant APP_DB
    participant orchagent
    participant featured
    participant systemd

    Admin->>CONFIG_DB: FEATURE dhcp_snooping = disabled
    CONFIG_DB-->>Config: FEATURE change
    Config->>Events: feature disabled
    Events->>Events: stop learning new bindings

    CONFIG_DB-->>coppmgrd: FEATURE change
    coppmgrd->>APP_DB: delete queue4_group4
    APP_DB-->>orchagent: COPP_TABLE delete
    orchagent->>orchagent: remove DHCP L2 trap

    CONFIG_DB-->>featured: FEATURE change
    featured->>systemd: systemctl stop dhcp_snooping
    systemd->>Events: SIGTERM
    Events->>Events: clear bindings and pending cache
    Events->>APP_DB: delete binding rows and VLAN rows
    APP_DB-->>orchagent: VLAN delete
    orchagent->>orchagent: remove rogue_dhcp_deny<br/>dhcp_client_allow ipsg_deny<br/>and ipsg_permit
    Events->>Events: wait until drop counters are gone
    Events->>Events: free the process
```

##### 7.3.6 Snooping enable on a VLAN

```mermaid
sequenceDiagram
    autonumber
    participant Admin
    participant CONFIG_DB
    participant Config as config<br/>thread
    participant Events as Event Manager<br/>thread
    participant APP_DB
    participant STATE_DB
    participant orchagent

    Admin->>CONFIG_DB: enable snooping on VLAN 100
    CONFIG_DB-->>Config: VLAN notification
    Config->>Events: VLAN 100 enabled
    Events->>APP_DB: VLAN 100, ipsg false
    Events->>STATE_DB: policy default, ipsg false
    APP_DB-->>orchagent: VLAN 100 set
    orchagent->>orchagent: cache VLAN 100

    Config->>CONFIG_DB: read VLAN_MEMBER for VLAN 100
    CONFIG_DB-->>Config: member ports and tagging mode
    loop each VLAN 100 member
        Config->>Events: member add
        alt member is untrusted
            Events->>APP_DB: set untrusted row
            Events->>STATE_DB: trust = untrusted
            APP_DB-->>orchagent: untrusted row
            alt VLAN and port are up
                orchagent->>orchagent: install rogue_dhcp_deny
            else VLAN or port is down
                orchagent->>orchagent: keep the row, install no rules
            end
        else member is trusted
            Events->>APP_DB: delete untrusted row
            Events->>STATE_DB: trust = trusted
        end
    end
    loop each static binding on VLAN 100
        Config->>Events: static binding add
        Events->>STATE_DB: binding row
        Events->>APP_DB: binding row
        APP_DB-->>orchagent: store binding, no ipsg_permit
    end
```

##### 7.3.7 Policy bind and unbind

```mermaid
sequenceDiagram
    autonumber
    participant Admin
    participant CONFIG_DB
    participant Config as config<br/>thread
    participant Events as Event Manager<br/>thread
    participant APP_DB
    participant STATE_DB
    participant orchagent

    Admin->>CONFIG_DB: bind access-strict on VLAN 100
    CONFIG_DB-->>Config: VLAN notification
    Config->>Events: policy access-strict
    Events->>APP_DB: ipsg true
    Events->>STATE_DB: policy access-strict
    APP_DB-->>orchagent: VLAN update
    orchagent->>orchagent: add dhcp_client_allow and ipsg_deny<br/>keep rogue_dhcp_deny

    Note over Admin: Unbind keeps rogue-server drop
    Admin->>CONFIG_DB: unbind access-strict on VLAN 100
    CONFIG_DB-->>Config: VLAN notification
    Config->>Events: default policy
    Events->>APP_DB: ipsg false
    Events->>STATE_DB: policy default
    APP_DB-->>orchagent: VLAN update
    orchagent->>orchagent: remove dhcp_client_allow and ipsg_deny<br/>keep rogue_dhcp_deny
```

##### 7.3.8 Snooping disable on a VLAN

```mermaid
sequenceDiagram
    autonumber
    participant Admin
    participant CONFIG_DB
    participant Config as config<br/>thread
    participant Events as Event Manager<br/>thread
    participant APP_DB
    participant STATE_DB
    participant orchagent

    Admin->>CONFIG_DB: delete snooping on VLAN 100
    CONFIG_DB-->>Config: VLAN notification
    Config->>Events: VLAN 100 disabled
    Events->>STATE_DB: delete VLAN 100<br/>bindings and state
    Events->>APP_DB: delete VLAN 100<br/>snooping rows
    APP_DB-->>orchagent: VLAN 100 delete
    orchagent->>orchagent: remove rogue_dhcp_deny<br/>dhcp_client_allow ipsg_deny<br/>and ipsg_permit for VLAN 100
```

##### 7.3.9 Trusted interface add flow

```mermaid
sequenceDiagram
    autonumber
    participant Admin
    participant CONFIG_DB
    participant Config as config<br/>thread
    participant Events as Event Manager<br/>thread
    participant APP_DB
    participant STATE_DB
    participant orchagent

    Admin->>CONFIG_DB: trust Ethernet8
    CONFIG_DB-->>Config: trusted-interface set
    Config->>Events: Ethernet8 trusted
    loop each snooping VLAN on Ethernet8
        Events->>APP_DB: delete untrusted row
        Events->>STATE_DB: trust = trusted
        APP_DB-->>orchagent: untrusted row delete
        orchagent->>orchagent: remove rogue_dhcp_deny<br/>dhcp_client_allow ipsg_deny<br/>and ipsg_permit on Ethernet8
    end
```

##### 7.3.10 Trusted interface remove flow

```mermaid
sequenceDiagram
    autonumber
    participant Admin
    participant CONFIG_DB
    participant Config as config<br/>thread
    participant Events as Event Manager<br/>thread
    participant APP_DB
    participant STATE_DB
    participant orchagent

    Admin->>CONFIG_DB: untrust Ethernet8
    CONFIG_DB-->>Config: trusted-interface delete
    Config->>Events: Ethernet8 untrusted
    loop each snooping VLAN on Ethernet8
        Events->>APP_DB: set untrusted row
        Events->>STATE_DB: trust = untrusted
        APP_DB-->>orchagent: untrusted row set
        orchagent->>orchagent: install rogue_dhcp_deny<br/>When IPSG is enabled also install<br/>dhcp_client_allow and ipsg_deny
    end
```

##### 7.3.11 VLAN member add flow

```mermaid
sequenceDiagram
    autonumber
    participant Admin
    participant CONFIG_DB
    participant Config as config<br/>thread
    participant Events as Event Manager<br/>thread
    participant APP_DB
    participant STATE_DB
    participant orchagent

    Admin->>CONFIG_DB: add Ethernet8 to VLAN 100
    CONFIG_DB-->>Config: VLAN_MEMBER set
    Config->>Events: member add
    alt Ethernet8 is untrusted
        Events->>APP_DB: set untrusted row
        Events->>STATE_DB: trust = untrusted
        APP_DB->>orchagent: untrusted row set
        orchagent->>orchagent: when VLAN 100 and Ethernet8<br/>are oper up install rogue_dhcp_deny<br/>When IPSG is enabled also install<br/>dhcp_client_allow and ipsg_deny
    else Ethernet8 is trusted
        Events->>APP_DB: delete untrusted row
        Events->>STATE_DB: trust = trusted
    end
```

##### 7.3.12 VLAN member remove flow

```mermaid
sequenceDiagram
    autonumber
    participant Admin
    participant CONFIG_DB
    participant Config as config<br/>thread
    participant Events as Event Manager<br/>thread
    participant APP_DB
    participant STATE_DB
    participant orchagent

    Admin->>CONFIG_DB: remove Ethernet8 from VLAN 100
    CONFIG_DB-->>Config: VLAN_MEMBER delete
    Config->>Events: member delete
    loop each VLAN 100 binding on Ethernet8
        Events->>STATE_DB: delete binding
        Events->>APP_DB: delete binding
        APP_DB-->>orchagent: remove ipsg_permit
    end
    Events->>APP_DB: delete untrusted row
    Events->>STATE_DB: delete interface state
    APP_DB-->>orchagent: remove rogue_dhcp_deny<br/>dhcp_client_allow and ipsg_deny
```

##### 7.3.13 L2 VLAN deleted while snooping enabled

When `CONFIG_DB` `VLAN|VlanN` is **deleted** (`config vlan del N`) but `DHCPV4_SNOOPING_VLAN|N` remains, the daemon **suspends** runtime enforcement for VLAN **N** and keeps only minimum state:

**Retained:** `N ∈ mgr_snooping_vlans` / `snooping_vlans`; CONFIG `DHCPV4_SNOOPING_VLAN` and `DHCPV4_SNOOPING_STATIC_BINDING` rows; in-memory `vlan_to_policy[N]` (from CONFIG).

**Flushed:** bindings, pending, APP/STATE rows for **N**, membership mirror, in-memory `static_bindings` / `static_binding_details` for keys `N|*`, per-VLAN counters; `vlan_present` cleared for **N**.

On `VLAN|VlanN` **add** (`config vlan add N`), mgr replays `VLAN_MEMBER` and static bindings and republishes `DHCPV4_SNOOPING_VLAN`.

##### 7.3.14 Interface admin down and admin up

```mermaid
sequenceDiagram
    autonumber
    participant Admin
    participant CONFIG_DB
    participant Config as config<br/>thread
    participant Events as Event Manager<br/>thread
    participant APP_DB
    participant STATE_DB
    participant orchagent

    Admin->>CONFIG_DB: Ethernet8 admin down
    CONFIG_DB-->>Config: PORT change
    Config->>Events: Ethernet8 admin down
    loop each snooping VLAN on Ethernet8
        Events->>STATE_DB: delete bindings<br/>and interface state
        Events->>APP_DB: delete bindings<br/>and untrusted row
        APP_DB-->>orchagent: remove rogue_dhcp_deny<br/>dhcp_client_allow ipsg_deny<br/>and ipsg_permit on Ethernet8
    end

    Admin->>CONFIG_DB: Ethernet8 admin up
    CONFIG_DB-->>Config: PORT change
    Config->>Events: Ethernet8 admin up
    loop each present VLAN on Ethernet8
        Events->>APP_DB: untrusted row set or delete
        Events->>STATE_DB: trust state
        Events->>APP_DB: restore static bindings
        Events->>STATE_DB: restore static bindings
    end
```

#### 7.4 dhcpSnoopOrch


##### 7.4.1 Overview

**dhcpSnoopOrch**, implemented as the `Dhcpv4SnoopOrch` class, is a new orch registered in `orchdaemon.cpp`. It subscribes to **APP_DB** only through three `TableConnector` entries:


| **APP_DB** table                      | Role                              |
| ------------------------------------- | --------------------------------- |
| `DHCPV4_SNOOPING_VLAN`                | VLAN-level `ipsg` status          |
| `DHCPV4_SNOOPING_UNTRUSTED_INTERFACE` | Untrusted VLAN member ports       |
| `DHCPV4_SNOOPING_BINDING`             | Bound hosts for IPSG permit rules |


###### `DHCPV4_SNOOPING_VLAN`

- Caches whether IP Source Guard, `ipsg`, is enabled for the VLAN, and resolves whether the VLAN itself is currently present in `PortsOrch`.
- Toggling `ipsg` on an existing row adds or removes the IPSG baseline-deny rule, and any already-programmed IPSG-permit rule, on every untrusted member interface of the VLAN that is already operationally up.



###### `DHCPV4_SNOOPING_UNTRUSTED_INTERFACE`

Row presence marks a VLAN, interface pair as untrusted.

- When both the VLAN and the interface are operationally up, **dhcpSnoopOrch** installs a rule to drop DHCP server messages on that interface and VLAN, unconditionally.
- If IP Source Guard is also enabled on the VLAN, **dhcpSnoopOrch** additionally installs the IPSG baseline-deny rule together with a rule to permit DHCP client messages. The DHCP-client-allow rule exists solely to carve DHCP client traffic out of the IPSG baseline deny, so it is installed only while that deny rule is also installed, and removed together with it.
- If there are no untrusted interface members for a VLAN, no ACL rules for that VLAN are programmed in hardware.



###### `DHCPV4_SNOOPING_BINDING`

- When IP Source Guard is effective on the binding, meaning the VLAN is operationally up, the interface is operationally up, and `ipsg` is enabled on the VLAN, **dhcpSnoopOrch** installs a permit rule at a priority higher than the IPSG baseline-deny rule to allow IPv4 traffic from the bound host, matched on `src_ip` and `src_mac`, on that interface and VLAN.



##### 7.4.2 Configuring ACLs

- dhcpSnoopOrch uses AclOrch with internal table type DHCP_SNOOPING_INTERFACE_TABLE_TYPE and one shared table DHCP_SNOOPING_INTERFACE_TABLE_ID bound to every port or LAG that has at least one untrusted VLAN membership.
- The shared table is created when the first such interface appears, rebinding is updated as interfaces join or leave, and the table is removed when the last one leaves.
- PortsOrch port and VLAN updates and IPSG toggles on a snooped VLAN reconcile VLAN–interface ACL rules and per-binding IPSG permit rules on the same path.
- Rules are AclRulePacket instances in the shared table, each scoped to one VLAN and interface via in_ports and outer_vlan.
- Rogue-DHCP-deny and IPSG baseline-deny rules publish counter object IDs to COUNTERS_DB DHCPV4_SNOOPING_DROP_COUNTERS keyed by rule_id; entries are removed when the rule is removed.
- clear dhcp_snooping ipv4 statistics sends an orchagent notification; dhcpSnoopOrch clears packet and byte statistics on in-scope rogue-deny and IPSG-deny SAI ACL counters in the ASIC.

###### `TABLE_TYPE_DHCP_SNOOPING_INTERFACE`

This table type carries every rule for every untrusted interface and binding, on one shared table instance.


| Property        | Value                                                                             |
| --------------- | --------------------------------------------------------------------------------- |
| Stage           | `INGRESS`                                                                         |
| Bind point type | `SAI_ACL_BIND_POINT_TYPE_PORT` and `SAI_ACL_BIND_POINT_TYPE_LAG`                  |
| Bind object     | Port or LAG object ID of every interface in `m_snoopInterfaces`, one shared table |
| Owned by        | `Dhcpv4SnoopOrch`                                                                 |


**Supported match fields**


| Field         | Use                                              |
| ------------- | ------------------------------------------------ |
| `in_ports`    | Interface or LAG that the rule is scoped to      |
| `outer_vlan`  | VLAN ID that the rule is scoped to               |
| `ethertype`   | IPv4, `0x0800`                                   |
| `ip_protocol` | UDP, rogue-DHCP-deny and DHCP-client-allow rules |
| `l4_src_port` | 67, rogue-DHCP-deny rule                         |
| `l4_dst_port` | 67, DHCP-client-allow rule                       |
| `src_ip`      | Binding IP address, IPSG-permit rule             |
| `src_mac`     | Binding MAC address, IPSG-permit rule            |


**Supported actions**


| Action                | Use                                                                       |
| --------------------- | ------------------------------------------------------------------------- |
| `PERMIT`              | DHCP-client-allow rule and IPSG-permit rule for a bound host              |
| `DENY`                | Rogue-DHCP-deny rule and IPSG baseline-deny rule                          |
| Packet action counter | Attached to the rogue-DHCP-deny rule and the IPSG baseline-deny rule only |


**Installation order** on a newly-untrusted, operationally-up interface, within `createInterfaceRules()`, `createIpsgRules()`, and `createBindingRule()`, all reached through `updateInterfaceRules()`:

```text
1. Drop rogue DHCP server messages, unconditionally
2. If ipsg is enabled: allow DHCP client traffic from untrusted ports
3. If ipsg is enabled: deny all other IPv4 (IPSG baseline deny)
4. Allow IPv4 from bound host (IPSG permit), for each binding already cached, if ipsg is enabled
```

**ACL evaluation priority** on the same interface and VLAN, highest numeric priority value evaluated first, per the `SAI_ACL_ENTRY_ATTR_PRIORITY` convention used throughout `AclOrch`:


| Rule                   | Priority value |
| ---------------------- | -------------- |
| Rogue DHCP server deny | 400            |
| IPSG permit            | 300            |
| DHCP client allow      | 200            |
| IPSG baseline deny     | 100            |




###### `DHCP_SNOOPING_INTERFACE_TABLE_ID` rules



###### 1. Drop DHCP server messages on untrusted access ports


|                      |                                                                                                                |
| -------------------- | -------------------------------------------------------------------------------------------------------------- |
| **Bind point**       | Port or LAG object ID of `interface`, within the shared table                                                  |
| **Match**            | `in_ports` = `interface` **and** `outer_vlan` = VLAN ID **and** `ip_protocol` = UDP **and** `l4_src_port` = 67 |
| **Action**           | `DENY`, with a packet action counter                                                                           |
| **In-memory handle** | `DHCPv4SnoopVlanInterface::rogue_dhcp_deny_rule`                                                               |


Drops Offer, ACK, and NAK from a rogue server at line rate on this VLAN and interface.

###### 2. Allow DHCP client packets on the access port and VLAN


|                      |                                                                                                                |
| -------------------- | -------------------------------------------------------------------------------------------------------------- |
| **Bind point**       | Port or LAG object ID of `interface`, within the shared table                                                  |
| **Match**            | `in_ports` = `interface` **and** `outer_vlan` = VLAN ID **and** `ip_protocol` = UDP **and** `l4_dst_port` = 67 |
| **Action**           | `PERMIT`                                                                                                       |
| **In-memory handle** | `DHCPv4SnoopVlanInterface::dhcp_client_allow_rule`                                                             |


`l4_dst_port` = 67 matches client-originated DHCP messages, DISCOVER, REQUEST, DECLINE, and RELEASE, which are sent to the server port even before a binding exists.

###### 3. Deny all other IPv4 on the access port and VLAN


|                      |                                                                                    |
| -------------------- | ---------------------------------------------------------------------------------- |
| **Bind point**       | Port or LAG object ID of `interface`, within the shared table                      |
| **Match**            | `in_ports` = `interface` **and** `outer_vlan` = VLAN ID **and** `ethertype` = IPv4 |
| **Action**           | `DENY`, with a packet action counter                                               |
| **In-memory handle** | `DHCPv4SnoopVlanInterface::ipsg_deny_rule`                                         |


`in_ports` and `outer_vlan` scope the deny to this untrusted member on this VLAN. Traffic is dropped unless a higher-priority permit rule matches.

###### 4. Allow IPv4 traffic from a bound host on the correct interface and VLAN


|                      |                                                                                                                                                          |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Bind point**       | Port or LAG object ID of `binding.interface`, within the shared table                                                                                    |
| **Match**            | `in_ports` = `binding.interface` **and** `outer_vlan` = VLAN ID **and** `ethertype` = IPv4 **and** `src_ip` = binding IP **and** `src_mac` = binding MAC |
| **Action**           | `PERMIT`                                                                                                                                                 |
| **In-memory handle** | `DHCPv4Binding::ipsg_permit_rule`                                                                                                                        |


`in_ports` scopes the permit to the ingress interface where the binding was learned. `outer_vlan` scopes it to the snooping VLAN.



##### 7.4.3 Event sequences



###### When an entry in `DHCPV4_SNOOPING_VLAN` is created

```mermaid
sequenceDiagram
    autonumber
    participant APP_DB as APP_DB
    participant Orch as dhcpSnoopOrch
    participant PortsOrch as PortsOrch

    Note over APP_DB, PortsOrch: Event DHCPV4_SNOOPING_VLAN SET

    APP_DB->>Orch: Vlan100 ipsg

    rect rgb(230, 240, 255)
        Note over Orch, PortsOrch: Parse and cache only. No ACL rules are programmed by this event
        Orch->>Orch: doVlanTask then createSnoopVlan
        Orch->>Orch: validate ipsg
        Orch->>Orch: m_snoopVlans Vlan100 stores ipsg
        Orch->>PortsOrch: getVlanByVlanId Vlan100
        PortsOrch-->>Orch: vlan_up
        Orch->>Orch: m_snoopVlans Vlan100 vlan_up set from PortsOrch
    end

    Note over Orch: Deferred UNTRUSTED_INTERFACE or BINDING rows for this VLAN are picked up on the next consumer pass
```





###### When an entry in `DHCPV4_SNOOPING_VLAN` is deleted

```mermaid
sequenceDiagram
    autonumber
    participant APP_DB as APP_DB
    participant Orch as dhcpSnoopOrch
    participant AclOrch as AclOrch
    participant syncd as syncd
    participant ASIC as ASIC

    Note over APP_DB, ASIC: Event: DHCPV4_SNOOPING_VLAN DEL

    APP_DB->>Orch: Vlan100

    rect rgb(255, 220, 220)
        Note over Orch, ASIC: Teardown cascades through every interface
        Note over Orch, ASIC: still cached under this VLAN
        Orch->>Orch: doVlanTask() -> deleteSnoopVlan()
        loop each interface still present under Vlan100
            Orch->>Orch: deleteVlanInterface(Vlan100, interface)
            Orch->>AclOrch: removeAclRule rogue_dhcp_deny
            AclOrch->>syncd: remove_acl_entry
            syncd->>ASIC: remove rule
            opt ipsg_deny_rule programmed
                Orch->>AclOrch: removeAclRule ipsg_deny, dhcp_client_allow
                AclOrch->>syncd: remove_acl_entry
                syncd->>ASIC: remove rules
            end
            loop each binding referenced from this interface
                Orch->>AclOrch: removeAclRule ipsg_permit
                AclOrch->>syncd: remove_acl_entry
                syncd->>ASIC: remove rule
                Orch->>Orch: erase binding from this VLAN's bindings
            end
            opt this was the last VLAN membership of the interface
                Orch->>Orch: erase m_snoopInterfaces[interface]
                alt no interfaces remain at all
                    Orch->>AclOrch: removeAclTable(DHCP_SNOOPING_INTERFACE_TABLE_ID)
                else
                    Orch->>AclOrch: updateAclTable, unbind interface
                end
            end
        end
    end

    rect rgb(230, 240, 255)
        Note over Orch, Orch: Remove orch state
        Orch->>Orch: erase m_snoopVlans[Vlan100]
    end
```





###### When an entry in `DHCPV4_SNOOPING_UNTRUSTED_INTERFACE` is created

```mermaid
sequenceDiagram
    autonumber
    participant APP_DB as APP_DB
    participant Orch as dhcpSnoopOrch
    participant PortsOrch as PortsOrch
    participant AclOrch as AclOrch
    participant syncd as syncd
    participant ASIC as ASIC

    Note over APP_DB, ASIC: Event: DHCPV4_SNOOPING_UNTRUSTED_INTERFACE SET

    APP_DB->>Orch: Vlan100|Ethernet8

    alt Vlan100 not yet present in m_snoopVlans
        Orch->>Orch: defer this row, retried on the next pass over this consumer
    else Vlan100 already cached
        Note over Orch, PortsOrch: Parse and cache
        Orch->>Orch: doVlanInterfaceTask() then createVlanInterface()
        Orch->>Orch: snoopVlan.interfaces[Ethernet8] stores DHCPv4SnoopVlanInterface
        opt first VLAN membership for Ethernet8
            Orch->>PortsOrch: getPort(Ethernet8)
            PortsOrch-->>Orch: oper_status
            Orch->>Orch: m_snoopInterfaces[Ethernet8].interface_up = oper_status is UP
            alt first interface ever tracked
                Orch->>AclOrch: addAclTable DHCP_SNOOPING_INTERFACE_TABLE_ID bound to Ethernet8
            else
                Orch->>AclOrch: updateAclTable, bind Ethernet8
            end
        end
        Note over Orch, ASIC: updateInterfaceRules() to ASIC only if Vlan100 and Ethernet8 are both operationally up
        Orch->>Orch: updateInterfaceRules(Ethernet8, vlanIf)
        opt Vlan100.vlan_up and Ethernet8.interface_up
            Orch->>AclOrch: addAclRule rogue_dhcp_deny, DENY plus counter
            AclOrch->>syncd: create_acl_entry
            syncd->>ASIC: program rule
            Orch->>Orch: publish counter OID to DHCPV4_SNOOPING_DROP_COUNTERS
            opt Vlan100.ipsg enabled
                Orch->>AclOrch: addAclRule dhcp_client_allow, PERMIT
                AclOrch->>syncd: create_acl_entry
                syncd->>ASIC: program rule
                Orch->>AclOrch: addAclRule ipsg_deny, DENY plus counter
                AclOrch->>syncd: create_acl_entry
                syncd->>ASIC: program rule
                Orch->>Orch: publish counter OID to DHCPV4_SNOOPING_DROP_COUNTERS
            end
        end
    end
```





###### When an entry in `DHCPV4_SNOOPING_UNTRUSTED_INTERFACE` is deleted

```mermaid
sequenceDiagram
    autonumber
    participant APP_DB as APP_DB
    participant Orch as dhcpSnoopOrch
    participant AclOrch as AclOrch
    participant syncd as syncd
    participant ASIC as ASIC

    Note over APP_DB, ASIC: Event: DHCPV4_SNOOPING_UNTRUSTED_INTERFACE DEL

    APP_DB->>Orch: Vlan100|Ethernet8

    rect rgb(255, 220, 220)
        Note over Orch, ASIC: Teardown interface and binding rules
        Orch->>Orch: doVlanInterfaceTask() -> deleteVlanInterface()
        Orch->>AclOrch: removeAclRule rogue_dhcp_deny
        AclOrch->>syncd: remove_acl_entry
        syncd->>ASIC: remove rule
        Orch->>Orch: erase DHCPV4_SNOOPING_DROP_COUNTERS entry
        opt ipsg_deny_rule programmed
            Orch->>AclOrch: removeAclRule ipsg_deny
            AclOrch->>syncd: remove_acl_entry
            syncd->>ASIC: remove rule
            Orch->>Orch: erase DHCPV4_SNOOPING_DROP_COUNTERS entry
            Orch->>AclOrch: removeAclRule dhcp_client_allow
            AclOrch->>syncd: remove_acl_entry
            syncd->>ASIC: remove rule
        end
        loop each binding referenced from this interface
            Orch->>AclOrch: removeAclRule ipsg_permit
            AclOrch->>syncd: remove_acl_entry
            syncd->>ASIC: remove rule
            Orch->>Orch: erase binding from Vlan100's bindings
        end
    end

    rect rgb(230, 240, 255)
        Note over Orch, Orch: Remove orch state
        Orch->>Orch: erase snoopVlan.interfaces[Ethernet8]
        opt last VLAN membership of Ethernet8
            Orch->>Orch: erase m_snoopInterfaces[Ethernet8]
            alt no interfaces remain at all
                Orch->>Orch: deleteAclTable()
            else
                Orch->>Orch: updateAclTable(), unbind Ethernet8
            end
        end
    end
```





###### When an entry in `DHCPV4_SNOOPING_BINDING` is created

```mermaid
sequenceDiagram
    autonumber
    participant APP_DB as APP_DB
    participant Orch as dhcpSnoopOrch
    participant AclOrch as AclOrch
    participant syncd as syncd
    participant ASIC as ASIC

    Note over APP_DB, ASIC: Event: DHCPV4_SNOOPING_BINDING SET

    APP_DB->>Orch: Vlan100|192.0.2.10 mac, interface

    alt Vlan100 not yet present in m_snoopVlans
        Orch->>Orch: defer this row, retried on the next pass over this consumer
    else Vlan100 already cached
        Orch->>Orch: doBindingTask then createSnoopBinding or updateSnoopBinding
        alt interface not yet untrusted under Vlan100
            Orch->>Orch: wait_for_if is true, row stays queued and is retried on the next pass
        else interface is untrusted under Vlan100
            Note over Orch: Parse and cache
            Orch->>Orch: snoopVlan.bindings[192.0.2.10] stores DHCPv4Binding
            Orch->>Orch: register in binding_refs on the interface and on the VLAN, interface pair
            Note over Orch, ASIC: updateBindingRule() to ASIC
            Orch->>Orch: updateBindingRule(binding)
            opt Vlan100.vlan_up and interface.interface_up and Vlan100.ipsg
                Orch->>AclOrch: addAclRule ipsg_permit src_ip and src_mac, PERMIT
                AclOrch->>syncd: create_acl_entry
                syncd->>ASIC: program rule
            end
        end
    end
```





###### When an entry in `DHCPV4_SNOOPING_BINDING` is deleted

```mermaid
sequenceDiagram
    autonumber
    participant APP_DB as APP_DB
    participant Orch as dhcpSnoopOrch
    participant AclOrch as AclOrch
    participant syncd as syncd
    participant ASIC as ASIC

    Note over APP_DB, ASIC: Event: DHCPV4_SNOOPING_BINDING DEL

    APP_DB->>Orch: Vlan100|192.0.2.10

    rect rgb(255, 220, 220)
        Note over Orch, ASIC: Teardown binding rule
        Orch->>Orch: doBindingTask() -> deleteSnoopBinding()
        Orch->>AclOrch: removeAclRule ipsg_permit
        AclOrch->>syncd: remove_acl_entry
        syncd->>ASIC: remove rule
    end

    rect rgb(230, 240, 255)
        Note over Orch, Orch: Remove orch state
        Orch->>Orch: erase binding from the interface's and VLAN's<br/>binding_refs, and from Vlan100's bindings
    end
```





###### When an untrusted interface transitions to the operationally up state

```mermaid
sequenceDiagram
    autonumber
    participant PortsOrch as PortsOrch
    participant Orch as dhcpSnoopOrch
    participant AclOrch as AclOrch
    participant syncd as syncd
    participant ASIC as ASIC

    Note over PortsOrch, ASIC: Event: SUBJECT_TYPE_PORT_OPER_STATE_CHANGE<br/>Ethernet8, UP

    PortsOrch->>Orch: update(PortOperStateUpdate)
    Orch->>Orch: interfaceStateChange(portUpdate)

    alt Ethernet8 not tracked in m_snoopInterfaces
        Orch->>Orch: ignore
    else
        Orch->>Orch: m_snoopInterfaces[Ethernet8].interface_up ← true

        loop each VLAN, interface pair referencing Ethernet8
            rect rgb(220, 255, 220)
                Orch->>Orch: updateInterfaceRules(Ethernet8, vlanIf)
                opt the pair's VLAN is also operationally up
                    Orch->>AclOrch: addAclRule rogue_dhcp_deny, DENY + counter
                    AclOrch->>syncd: create_acl_entry
                    syncd->>ASIC: program rule
                    Orch->>Orch: publish counter OID to DHCPV4_SNOOPING_DROP_COUNTERS
                    opt ipsg enabled on the VLAN
                        Orch->>AclOrch: addAclRule dhcp_client_allow, PERMIT
                        AclOrch->>syncd: create_acl_entry
                        syncd->>ASIC: program rule
                        Orch->>AclOrch: addAclRule ipsg_deny, DENY + counter
                        AclOrch->>syncd: create_acl_entry
                        syncd->>ASIC: program rule
                        Orch->>Orch: publish counter OID to DHCPV4_SNOOPING_DROP_COUNTERS
                    end
                    loop each binding referenced from this pair
                        Orch->>Orch: updateBindingRule(binding)
                        opt ipsg effective for this binding
                            Orch->>AclOrch: addAclRule ipsg_permit, PERMIT
                            AclOrch->>syncd: create_acl_entry
                            syncd->>ASIC: program rule
                        end
                    end
                end
            end
        end
    end
```





###### When an untrusted interface transitions to the operationally down state

```mermaid
sequenceDiagram
    autonumber
    participant PortsOrch as PortsOrch
    participant Orch as dhcpSnoopOrch
    participant AclOrch as AclOrch
    participant syncd as syncd
    participant ASIC as ASIC

    Note over PortsOrch, ASIC: Event: SUBJECT_TYPE_PORT_OPER_STATE_CHANGE<br/>Ethernet8, DOWN

    PortsOrch->>Orch: update(PortOperStateUpdate)
    Orch->>Orch: interfaceStateChange(portUpdate)

    alt Ethernet8 not tracked in m_snoopInterfaces
        Orch->>Orch: ignore
    else
        Orch->>Orch: m_snoopInterfaces[Ethernet8].interface_up ← false

        loop each VLAN, interface pair referencing Ethernet8
            rect rgb(255, 220, 220)
                Orch->>Orch: updateInterfaceRules(Ethernet8, vlanIf)
                Orch->>AclOrch: removeAclRule rogue_dhcp_deny
                AclOrch->>syncd: remove_acl_entry
                syncd->>ASIC: remove rule
                Orch->>Orch: erase DHCPV4_SNOOPING_DROP_COUNTERS entry
                opt ipsg_deny_rule programmed
                    Orch->>AclOrch: removeAclRule ipsg_deny, dhcp_client_allow
                    AclOrch->>syncd: remove_acl_entry
                    syncd->>ASIC: remove rules
                    Orch->>Orch: erase DHCPV4_SNOOPING_DROP_COUNTERS entry
                end
                loop each binding referenced from this pair
                    Orch->>Orch: updateBindingRule(binding)
                    opt ipsg_permit_rule programmed
                        Orch->>AclOrch: removeAclRule ipsg_permit
                        AclOrch->>syncd: remove_acl_entry
                        syncd->>ASIC: remove rule
                    end
                end
            end
        end
    end
```





###### When a snooped VLAN is created in PortsOrch

```mermaid
sequenceDiagram
    autonumber
    participant PortsOrch as PortsOrch
    participant Orch as dhcpSnoopOrch
    participant AclOrch as AclOrch
    participant syncd as syncd
    participant ASIC as ASIC

    Note over PortsOrch, ASIC: Event: SUBJECT_TYPE_VLAN_CHANGE<br/>Vlan100, created = true

    PortsOrch->>Orch: update(VlanUpdate)
    Orch->>Orch: vlanStateChange(vlanUpdate)

    alt Vlan100 not tracked in m_snoopVlans
        Orch->>Orch: ignore
    else
        Orch->>Orch: m_snoopVlans[Vlan100].vlan_up ← true

        loop each interface configured as untrusted under Vlan100
            rect rgb(220, 255, 220)
                Orch->>Orch: updateInterfaceRules(interface, vlanIf)
                opt the interface is also operationally up
                    Orch->>AclOrch: addAclRule rogue_dhcp_deny, DENY + counter
                    AclOrch->>syncd: create_acl_entry
                    syncd->>ASIC: program rule
                    Orch->>Orch: publish counter OID to DHCPV4_SNOOPING_DROP_COUNTERS
                    opt ipsg enabled on Vlan100
                        Orch->>AclOrch: addAclRule dhcp_client_allow, PERMIT
                        AclOrch->>syncd: create_acl_entry
                        syncd->>ASIC: program rule
                        Orch->>AclOrch: addAclRule ipsg_deny, DENY + counter
                        AclOrch->>syncd: create_acl_entry
                        syncd->>ASIC: program rule
                        Orch->>Orch: publish counter OID to DHCPV4_SNOOPING_DROP_COUNTERS
                    end
                    loop each binding referenced from this interface
                        Orch->>Orch: updateBindingRule(binding)
                        opt ipsg effective for this binding
                            Orch->>AclOrch: addAclRule ipsg_permit, PERMIT
                            AclOrch->>syncd: create_acl_entry
                            syncd->>ASIC: program rule
                        end
                    end
                end
            end
        end
    end
```





###### When a snooped VLAN is removed from PortsOrch

```mermaid
sequenceDiagram
    autonumber
    participant PortsOrch as PortsOrch
    participant Orch as dhcpSnoopOrch
    participant AclOrch as AclOrch
    participant syncd as syncd
    participant ASIC as ASIC

    Note over PortsOrch, ASIC: Event: SUBJECT_TYPE_VLAN_CHANGE<br/>Vlan100, created = false

    PortsOrch->>Orch: update(VlanUpdate)
    Orch->>Orch: vlanStateChange(vlanUpdate)

    alt Vlan100 not tracked in m_snoopVlans
        Orch->>Orch: ignore
    else
        Orch->>Orch: m_snoopVlans[Vlan100].vlan_up ← false

        loop each interface configured as untrusted under Vlan100
            rect rgb(255, 220, 220)
                Orch->>Orch: updateInterfaceRules(interface, vlanIf)
                Orch->>AclOrch: removeAclRule rogue_dhcp_deny
                AclOrch->>syncd: remove_acl_entry
                syncd->>ASIC: remove rule
                Orch->>Orch: erase DHCPV4_SNOOPING_DROP_COUNTERS entry
                opt ipsg_deny_rule programmed
                    Orch->>AclOrch: removeAclRule ipsg_deny, dhcp_client_allow
                    AclOrch->>syncd: remove_acl_entry
                    syncd->>ASIC: remove rules
                    Orch->>Orch: erase DHCPV4_SNOOPING_DROP_COUNTERS entry
                end
                loop each binding referenced from this interface
                    Orch->>Orch: updateBindingRule(binding)
                    opt ipsg_permit_rule programmed
                        Orch->>AclOrch: removeAclRule ipsg_permit
                        AclOrch->>syncd: remove_acl_entry
                        syncd->>ASIC: remove rule
                    end
                end
            end
        end
    end
```





#### 7.5 syncd

No new syncd module is required. **syncd** applies the SAI ACL table, entry, and counter objects that **AclOrch** creates on behalf of **dhcpSnoopOrch**. No snooping-specific SAI adapter changes are required beyond platform support for the ACL match fields and actions used by **dhcpSnoopOrch** (see §7.4).


#### 7.6 DB and Schema changes

The following sections document all new and modified Redis tables.


##### 7.6.1 CONFIG_DB Changes

**FEATURE** *(existing table — new entry added)*

Producer: `featured` daemon (populated from `manifest.json` at package install time)

Consumer: `featured` daemon, CLI (`config feature state`)

Description: The existing `FEATURE` table is used to enable or disable the `dhcp_snooping` service. A new row is added for `dhcp_snooping` with the following fixed values (derived from the container `manifest.json`) and a default `state` of `disabled`.

Schema:

```
; Existing table — new entry added for dhcp_snooping

key = FEATURE|dhcp_snooping
; field                 = value
state                   = "enabled" / "disabled"    ; Controlled by: config feature state dhcp_snooping
                                                    ; Default: "disabled"
auto_restart            = "enabled"                 ; Restart container automatically on crash
has_global_scope        = "true"                    ; Single instance runs on the device (not per-ASIC)
has_per_asic_scope      = "false"                   ; Not an ASIC-scoped service
delayed                 = "false"                   ; Starts immediately after swss/syncd/teamd
high_mem_alert          = "disabled"                ; No high-memory alerting by default
set_owner               = "local"                   ; Managed locally, not by Kubernetes
check_up_status         = "false"
support_syslog_rate_limit = "true"                  ; Supports per-service syslog rate limiting
```

---

The following new tables are added in CONFIG_DB.

**DHCPV4_SNOOPING_POLICY**

Producer: config CLI (`config dhcp_snooping policy add|update|del`)

Consumer: DHCPv4 snooping daemon (config manager thread)

Description: Holds named DHCP-snooping security policies. The policy toggles the snooping-dependent security features — IP Source Guard (IPSG).

Schema:

```
; New table
; Holds named DHCP-snooping security policies (IP Source Guard)

key = DHCPV4_SNOOPING_POLICY|policy_name   ; policy_name = 1*64VCHAR
                                         ; administrator-chosen name, e.g. "access-strict"

; field            = value
ip_source_guard    = "true" / "false"    ; Enable IP Source Guard on VLANs using this
                                         ; policy. Default "false".
```

Example:
```
"DHCPV4_SNOOPING_POLICY": {
    "access-strict": {
        "ip_source_guard": "true",
    }
}
```

---

**DHCPV4_SNOOPING_VLAN**

Producer: config CLI (`config dhcp_snooping ipv4 vlan enable|disable|bind|unbind`)

Consumer: DHCPv4 snooping daemon (config manager thread)

Description: Stores the set of VLANs on which DHCPv4 snooping is enabled. Row presence means snooping is enabled on that VLAN; deleting the row disables snooping and flushes dynamic and static bindings for that VLAN in the runtime binding table.

Schema:

```
; New table
; Holds the set of VLANs on which DHCPv4 snooping is enabled

key = DHCPV4_SNOOPING_VLAN|vlan_id     ; vlan_id = 1*4DIGIT; 1 to 4094
                                        ; Row presence = IPv4 snooping enabled on this VLAN;
                                        ; DEL = disabled
; field   = value
policy    = policy_name                ; Reference to a DHCPV4_SNOOPING_POLICY row.
                                       ; Applies that policy's IPSG settings in addition
                                       ; to the built-in default policy.
                                       ; Optional; absent = default policy only
                                       ; (rogue-server drop, IPSG off).
```

Example:
```
"DHCPV4_SNOOPING_VLAN": {
    "10": {
        "policy": "access-strict"
    },
    "20": {
    }
}
```

VLAN 10 has snooping enabled, the default rogue-server policy, and the named policy `access-strict`. VLAN 20 has snooping enabled with only the default policy.

---

**DHCPV4_SNOOPING_TRUSTED_INTERFACE**

Producer: config CLI (`config dhcp_snooping ipv4 trusted-interface add|remove`)

Consumer: DHCPv4 snooping daemon (config manager thread)

Description: Stores the set of interfaces (Ethernet ports or PortChannels) configured as trusted toward a DHCP server or relay agent. Row presence means trusted; deleting the row reverts the interface to untrusted.

Schema:

```
; New table
; Holds the set of interfaces configured as DHCPv4 snooping trusted interfaces

key = DHCPV4_SNOOPING_TRUSTED_INTERFACE|ifname   ; Interface name, e.g. "Ethernet4" or "PortChannel1"
                                                  ; Row presence = trusted; DEL = untrusted
; field   = value
trust     = "trusted"                            ; A row exists only for a trusted interface.
```

---

**DHCPV4_SNOOPING_STATIC_BINDING**

Producer: config CLI (`config dhcp_snooping ipv4 static-binding add|remove`)

Consumer: DHCPv4 snooping daemon (config manager thread)

Description: Stores manually provisioned binding entries. Static entries are mirrored into `DHCPV4_SNOOPING_BINDING` in STATE_DB and APP_DB with `binding_type = static` and are never lease-aged. If a port leaves a snooping VLAN, static binding rows (along with dynamic binding rows) for that `(vlan, interface)` are removed from STATE_DB and APP_DB while this CONFIG row is **retained**; member re-add restores runtime static rows. On snooping VLAN enable also, static rows are replayed from CONFIG. If an interface is admin-down,static rows for that interface are removed from STATE_DB and APP_DB while CONFIG are retained; admin-up reinstalls STATE/APP rows from the in-memory mirror.

Schema:

```
; New table
; Holds statically configured DHCPv4 snooping binding entries

key = DHCPV4_SNOOPING_STATIC_BINDING|vlan_id|ip_address
                                         ; Composite key: VLAN ID and client IPv4 address
                                         ; vlan_id    = 1*4DIGIT; 1 to 4094, e.g. "100"
                                         ; ip_address = client IPv4, e.g. 192.168.1.10
; field                 = value
mac_address             = mac            ; MAC address of the client, e.g. aa:bb:cc:dd:ee:ff
interface               = ifname         ; Interface through which the client is connected
```

---

##### 7.6.2 APP_DB Changes

The following new tables are added in `APP_ DB`. The DHCPv4 snooping daemon resolves the CONFIG_DB policy references and the live binding table into these `APP_DB` tables. `dhcpSnoopOrch ` consumes them to program the Rogue server drop, IP Source Guard (IPSG) enforcement state entries into hardware.

**DHCPV4_SNOOPING_VLAN**

Producer: DHCPv4 snooping daemon (Event Manager thread)

Consumer: dhcpSnoopOrch

Description: Per-VLAN resolved security state. For each snooping-enabled VLAN, the daemon reads a bound `DHCPV4_SNOOPING_POLICY`, if any, and publishes the effective VLAN-wide IPSG enable flag.

Schema:

```
; New table
; Per-VLAN resolved IPSG enable state

key = DHCPV4_SNOOPING_VLAN|vlan_id ; vlan_id = 1*4DIGIT; 1 to 4094, e.g. "100"
; field   = value
ipsg      = "true" / "false"                 ; VLAN-wide IP Source Guard enable,
                                             ; resolved from policy ip_source_guard
```

Example:
```
"DHCPV4_SNOOPING_VLAN|100": {
    "ipsg": "true",
}
```

---

**DHCPV4_SNOOPING_UNTRUSTED_INTERFACE**

Producer: DHCPv4 snooping daemon (Event Manager thread)

Consumer: dhcpSnoopOrch

Description: The set of `(VLAN, untrusted interface)` pairs on which Rogue server drop and IPSG enforcement applies. The daemon publishes one entry, with `trust` set to `untrusted`, for each untrusted member port of a snooping-enabled VLAN. `orchagent` uses these to scope enforcement to untrusted ports only; trusted interfaces are exempt.

Schema:

```
; New table
; Set of (VLAN, untrusted interface) pairs subject to IPSG enforcement

key = DHCPV4_SNOOPING_UNTRUSTED_INTERFACE|vlan_id|ifname
                                             ; vlan_id = 1*4DIGIT; 1 to 4094, e.g. "100"
                                             ; ifname  = member port, e.g. "Ethernet8"
; field   = value
trust     = "untrusted"                      ; Mandatory. A row exists only for an untrusted member.
```

Example:
```
"DHCPV4_SNOOPING_UNTRUSTED_INTERFACE|100|Ethernet8": {
    "trust": "untrusted"
}
```

---

**DHCPV4_SNOOPING_BINDING**

Producer: DHCPv4 snooping daemon (Event Manager thread)

Consumer: dhcpSnoopOrch

Description: The hardware-facing binding table. Mirrors the live binding table into `APP_DB` keyed by `(vlan, ip)`. `orchagent` uses the key directly to program IPSG permit entries, which match on client IP within a VLAN.

Schema:

```
; New table
; Hardware-facing binding table, keyed by VLAN and client IP

key = DHCPV4_SNOOPING_BINDING|vlan_id|ip_address
                                             ; vlan_id    = 1*4DIGIT; 1 to 4094, e.g. "100"
                                             ; ip_address = client IPv4, e.g. "192.0.2.10"
; field      = value
mac        = mac                             ; Client MAC address, e.g. 00:11:22:33:44:55
interface  = ifname                          ; Ingress interface where the client REQUEST was
                                             ; observed (not the ACK/server-facing interface)
```

Example:
```
"DHCPV4_SNOOPING_BINDING|100|192.0.2.10": {
    "mac": "00:11:22:33:44:55",
    "interface": "Ethernet8"
}
```

---

##### 7.6.3 STATE_DB Changes

**DHCPV4_SNOOPING_BINDING**

Producer: DHCPv4 snooping daemon (Event Manager thread)

Consumer: CLI show commands

Description: The live binding table. Dynamic entries are created when a DHCP ACK is snooped and deleted when the lease expires, a DHCP RELEASE/DECLINE is received, or snooping is disabled on the VLAN. Static entries are created/deleted by the CLI in response to changes in CONFIG_DB `DHCPV4_SNOOPING_STATIC_BINDING`; they are also deleted when snooping is disabled on the VLAN.

Schema:

```
; New table
; Holds the DHCPv4 snooping binding table (dynamic and static entries)

key = DHCPV4_SNOOPING_BINDING|vlan_id|ip_address
                                         ; Composite key: VLAN ID and client IPv4 address
; field                 = value
mac_address             = mac            ; MAC address of the client
lease_time              = 1*DIGIT        ; Lease duration in seconds (DHCP option 51); 0 for static
expiry_time             = date-time      ; Absolute expiry as a local datetime string in
                                         ; "YYYY-MM-DD hh:mm:ss" format, e.g. "2026-09-15 10:30:56"
                                         ; = (wall-clock at DHCP ACK) + lease_time for dynamic entries
                                         ; Empty for static entries, which never expire
                                         ; (shown as "never" in show binding-table)
binding_type            = "dynamic" / "static"
                                         ; dynamic = learned by snooping DHCP messages
                                         ; static  = added manually via CLI
interface               = ifname         ; Interface through which the client is connected
```

---

**DHCPV4_SNOOPING_VLAN**

Producer: DHCPv4 snooping daemon (Event Manager thread)

Consumer: CLI show commands

Description: Per-VLAN operational state for snooping-enabled VLANs.

Schema:

```
; New table
; Per-VLAN operational state (resolved policy, IPSG status, binding count)

key = DHCPV4_SNOOPING_VLAN|vlan_id     ; vlan_id = 1*4DIGIT; 1 to 4094, e.g. "100"
; field         = value
policy          = "default" / policy_name    ; "default" when only the built-in
                                             ; rogue-server policy is applied.
                                             ; Otherwise the bound DHCPV4_SNOOPING_POLICY name.
                                             ; Rogue-server drop is on in both cases.
ipsg            = "true" / "false"           ; Effective IP Source Guard state.
                                             ; false for the default policy;
                                             ; otherwise the bound policy's ip_source_guard.
binding_count   = 1*DIGIT                    ; Number of active bindings on this VLAN
```

Example:
```
"DHCPV4_SNOOPING_VLAN|100": {
    "policy": "access-strict",
    "ipsg": "true",
    "binding_count": "42"
}
```

---

**DHCPV4_SNOOPING_VLAN_INTERFACE**

Producer: DHCPv4 snooping daemon (Event Manager thread)

Consumer: CLI show commands

Description: Per-`(VLAN, interface)` operational state. For each interface of a snooping-enabled VLAN, the daemon publishes the resolved trust state. Used by `show` commands to display which interfaces are trusted vs untrusted within a snooping VLAN.

Schema:

```
; New table
; Per-(VLAN, member port) resolved trust state

key = DHCPV4_SNOOPING_VLAN_INTERFACE|vlan_id|ifname
                                             ; vlan_id = 1*4DIGIT; 1 to 4094, e.g. "100"
                                             ; ifname  = member port, e.g. "Ethernet8"
; field   = value
trust     = "trusted" / "untrusted"          ; Resolved trust state of the port on this VLAN
```

Example:
```
"DHCPV4_SNOOPING_VLAN_INTERFACE|100|Ethernet8": {
    "trust": "untrusted"
}
```

##### 7.6.4 COUNTERS_DB Changes

---

**DHCPV4_SNOOPING_COUNTERS**

Producer: DHCPv4 snooping daemon (stats manager thread)

Consumer: CLI show commands (`show dhcp_snooping ipv4 statistics`)

Description: Per-VLAN DHCP message counters. Incremented by the daemon's Event Manager thread on every
received DHCP packet and flushed to COUNTERS_DB by the stats manager thread at the
`FLEX_COUNTER_TABLE|ACL` `POLL_INTERVAL`.
Counters are cumulative since the last `clear dhcp_snooping ipv4 statistics`.

Schema:

```
; New table
; Per-VLAN DHCP message counters (populated by dhcpv4snoopd stats manager thread)

key = DHCPV4_SNOOPING_COUNTERS|vlan_id     ; vlan_id = 1*4DIGIT; 1 to 4094, e.g. "100"
; field                  = value
dhcp_request_snooped     = 1*DIGIT             ; DHCP REQUEST packets snooped
dhcp_ack_snooped         = 1*DIGIT             ; DHCP ACK packets snooped
dhcp_nak_snooped         = 1*DIGIT             ; DHCP NAK packets snooped
dhcp_release_snooped     = 1*DIGIT             ; DHCP RELEASE packets snooped
dhcp_decline_snooped     = 1*DIGIT             ; DHCP DECLINE packets snooped
```

Example:
```json
"DHCPV4_SNOOPING_COUNTERS|100": {
    "dhcp_request_snooped": "200",
    "dhcp_ack_snooped": "180",
    "dhcp_nak_snooped": "5",
    "dhcp_release_snooped": "15",
    "dhcp_decline_snooped": "2"
}
```

---

**DHCPV4_SNOOPING_DROP_COUNTERS**

Producer: syncd (flex-counter polling on ASIC ACL rules installed by **dhcpSnoopOrch**)

Consumer: CLI show commands (`show dhcp_snooping ipv4 statistics`)

Description: Per-VLAN ASIC security drop counters. **dhcpSnoopOrch** attaches flex counters to the
rogue-server-drop ACL rule and the IPSG-deny ACL rule when it programs them. **syncd** reads the
hardware counters periodically and writes the results here. These counters are reset by
`clear dhcp_snooping ipv4 statistics`.

Schema:

```
; New table
; Per-VLAN ASIC security drop counters (populated by syncd via flex counters)

key = DHCPV4_SNOOPING_DROP_COUNTERS|vlan_id ; vlan_id = 1*4DIGIT; 1 to 4094, e.g. "100"
; field              = value
rogue_server_drops   = 1*DIGIT             ; DHCP server messages (OFFER/ACK/NAK) dropped
                                           ; in the ASIC on untrusted ports
ipsg_drop            = 1*DIGIT             ; Packets dropped by IP Source Guard in the ASIC
```

Example:
```json
"DHCPV4_SNOOPING_DROP_COUNTERS|100": {
    "rogue_server_drops": "5",
    "ipsg_drop": "10"
}
```
#### 7.7 Linux dependencies and interfaces


| Dependency                     | Use                                                                                                                         |
| ------------------------------ | --------------------------------------------------------------------------------------------------------------------------- |
| **AF_PACKET** raw socket       | **dhcpv4snoopd** Event Manager thread receives DHCP frames from the CPU punt path                                                   |
| BPF filter `udp and port 67`   | Limits Event Manager thread CPU load to DHCP server-port traffic                                                                  |
| **swss-common** / **libevent** | Redis pub/sub and event loop in **dhcpv4snoopd daemon** (same stack as `dhcp4relay`)                                                 |
| CoPP L2 DHCP trap (UDP 67/68)  | **CoppOrch** delivers L2 DHCP to CPU for binding learn (§7.3); **dhcpSnoopOrch** does not add a VLAN-scoped copy-to-CPU ACL |

#### 7.8 Docker dependency

See §7.3 for the `dhcp_snooping` container and **dhcpv4snoopd** daemon. The **swss** and **syncd** containers are unchanged except for the new **dhcpSnoopOrch** code inside `orchagent`.

The **docker-dhcp-snooping** image installs SONiC CLI plugins for `config dhcp_snooping`, `show dhcp_snooping`, and `clear dhcp_snooping` (§9.1). Building `target/docker-dhcp-snooping.gz` runs pytest in `dockers/docker-dhcp-snooping/cli-plugin-tests/` unless `BUILD_SKIP_TEST=y`.

#### 7.9 Build dependency


| Package / library           | Consumer                          |
| --------------------------- | --------------------------------- |
| `libswsscommon`             | **dhcpv4snoopd**, **dhcpSnoopOrch** |
| `libsai`                    | **dhcpSnoopOrch**                 |
| `libevent`                  | **dhcpv4snoopd** event loop         |
| `sonic-swss-common` headers | `schema.h` constants              |


**sonic-buildimage** rules add `sonic-dhcp-snooping` and `sonic-swss` package dependencies to the `dhcp-snooping` and `swss` docker images respectively.


### 8. SAI API

No new SAI API.

### 9. Configuration and management

#### 9.1. CLI

The following CLI commands are available for the DHCPv4 snooping feature.

##### 9.1.1. Enable/Disable DHCPv4 snooping feature

Uses the standard SONiC feature management command:

```
config feature state dhcp_snooping enabled
config feature state dhcp_snooping disabled
```

##### 9.1.2. DHCPv4 snooping policy

Add/update/delete a named policy. The built-in default policy cannot be added or deleted with these commands.

```
config dhcp_snooping policy add <name> [--ip-source-guard enable|disable]
config dhcp_snooping policy update <name> [--ip-source-guard enable|disable]
config dhcp_snooping policy del <name>
```

Example:
```
config dhcp_snooping policy add access-strict --ip-source-guard enable
DHCPv4 snooping policy 'access-strict' added (ip-source-guard: enable).

config dhcp_snooping policy add plain
DHCPv4 snooping policy 'plain' added (ip-source-guard: disable).

config dhcp_snooping policy update access-strict --ip-source-guard disable
DHCPv4 snooping policy 'access-strict' updated (ip-source-guard: disable).

config dhcp_snooping policy del plain
DHCPv4 snooping policy 'plain' deleted.
```

Notes:
- Policy names are 1–64 characters.
- If `--ip-source-guard` is omitted on **add**, the default is **disable** (`ip_source_guard = false` in CONFIG_DB).
- **update** requires at least one option (for example `--ip-source-guard`).
- **del** fails if any snooping-enabled VLAN still binds the policy in CONFIG_DB `DHCPV4_SNOOPING_VLAN|policy`.
- The name `default` is reserved for the built-in policy and is rejected by **add**.
- Changing a policy's `ip_source_guard`, or binding or unbinding a policy on a VLAN, causes **dhcpv4snoopd** to refresh APP_DB / STATE_DB `ipsg` for affected VLANs. Rogue-server drop is unchanged by those updates.

##### 9.1.3. Enable/Disable DHCPv4 snooping on a VLAN

```
config dhcp_snooping ipv4 vlan enable <vlan_id>
config dhcp_snooping ipv4 vlan disable <vlan_id>
```

Example:
```
config dhcp_snooping ipv4 vlan enable 10
DHCPv4 snooping enabled on Vlan 10 (policy: default).

config dhcp_snooping ipv4 vlan disable 10
DHCPv4 snooping disabled on Vlan 10.
```

Notes:
- The VLAN must exist in CONFIG_DB `VLAN` before enabling snooping on it.
- Enable assigns the built-in default policy: rogue-server drop, with IP source guard off. No `policy` field is written.
- Disabling snooping on a VLAN removes runtime bindings for that VLAN (dynamic and static) from STATE_DB / APP_DB; CONFIG_DB `DHCPV4_SNOOPING_STATIC_BINDING` rows are retained and re-applied when snooping is enabled again on the VLAN. A bound policy is not restored on re-enable.
- Binding a named policy is described in §9.1.4.

##### 9.1.4. Bind/unbind a policy on a VLAN

Bind adds a named policy on a VLAN that already has snooping enabled. The built-in default policy stays in effect: rogue-server drop remains on. The named policy controls IP source guard. Unbind removes that named policy and the default policy applies again.

```
config dhcp_snooping ipv4 vlan bind <vlan_id> <policy_name>
config dhcp_snooping ipv4 vlan unbind <vlan_id> <policy_name>
```

Example:
```
config dhcp_snooping ipv4 vlan bind 10 access-strict
Policy 'access-strict' bound to Vlan 10.

config dhcp_snooping ipv4 vlan unbind 10 access-strict
Policy 'access-strict' unbound from Vlan 10. Default policy applied.
```

Notes:
- Snooping must already be enabled on the VLAN.
- The policy must exist. The name `default` is reserved and is rejected.
- Bind sets `DHCPV4_SNOOPING_VLAN|<vlan_id>` field `policy` to the policy name.
- Unbind removes the `policy` field only when the name matches the policy currently bound on that VLAN.
- Unbind does not disable snooping and does not disable rogue-server drop.

##### 9.1.5. Configure trusted interfaces for DHCPv4 snooping

Supports both Ethernet ports and PortChannels (LAGs):

```
config dhcp_snooping ipv4 trusted-interface add <interface>
config dhcp_snooping ipv4 trusted-interface remove <interface>
```

Example:
```
config dhcp_snooping ipv4 trusted-interface add Ethernet48
Interface 'Ethernet48' marked as trusted for DHCPv4 snooping.

config dhcp_snooping ipv4 trusted-interface add PortChannel1
Interface 'PortChannel1' marked as trusted for DHCPv4 snooping.

config dhcp_snooping ipv4 trusted-interface remove Ethernet48
Interface 'Ethernet48' removed from trusted interfaces.
```

Notes:
- By default all interfaces are untrusted.
- DHCP server messages (OFFER, ACK, NAK) arriving on untrusted interfaces on a snooped VLAN are dropped in hardware via ACL rules.
- When a PortChannel is marked trusted, any DHCP server packet arriving on any of its physical member ports is treated as trusted.

##### 9.1.6. Add/Delete static entries in the DHCPv4 snooping binding table

```
config dhcp_snooping ipv4 static-binding add <vlan_id> <ip_address> <mac_address> <interface>
config dhcp_snooping ipv4 static-binding remove <vlan_id> <ip_address>
```

Example:
```
config dhcp_snooping ipv4 static-binding add 10 192.168.1.10 aa:bb:cc:dd:ee:ff Ethernet4
Static binding added: Vlan 10 IP=192.168.1.10 MAC=aa:bb:cc:dd:ee:ff Interface=Ethernet4.

config dhcp_snooping ipv4 static-binding remove 10 192.168.1.10
Static binding removed: Vlan 10 IP=192.168.1.10.
```

Notes:
- DHCPv4 snooping must be enabled on the VLAN before adding a static binding.
- Static entries have infinite lease time and are never aged out.
- Static entries are not overwritten by dynamically snooped entries.

##### 9.1.7. Show DHCPv4 snooping operational state

```
show dhcp_snooping ipv4 vlan
show dhcp_snooping ipv4 trusted-interface
```

Example output:
```
show dhcp_snooping ipv4 vlan
VLAN    Policy         IP-Source-Guard  Bindings
------  -------------  ---------------  --------
10      access-strict  true             42
20      default        false            8

show dhcp_snooping ipv4 trusted-interface
Trusted Interface
-----------------
Ethernet48
PortChannel1
```

##### 9.1.8. Show DHCPv4 snooping binding table

```
show dhcp_snooping ipv4 binding-table [--vlan <vlan_id>]
```

Example output:
```
show dhcp_snooping ipv4 binding-table
MAC Address        IP Address     VLAN      Interface    Type     Lease(s)  Expiry Time
-----------------  -------------  --------  -----------  -------  --------  -----------
aa:bb:cc:dd:ee:01  192.168.1.10   10        Ethernet4    dynamic  86400     2026-09-17 10:30:56
aa:bb:cc:dd:ee:02  192.168.1.11   10        Ethernet8    dynamic  86400     2026-09-17 10:36:29
aa:bb:cc:dd:ee:03  192.168.2.5    20        PortChannel1 static   -         never

Total entries: 3
```

Filter the binding table by VLAN:
```
show dhcp_snooping ipv4 binding-table --vlan 10
```

##### 9.1.9. Show/clear DHCPv4 snooping statistics

```
show dhcp_snooping ipv4 statistics [--vlan <vlan_id>]
clear dhcp_snooping ipv4 statistics [--vlan <vlan_id>]
```

Displays the per-VLAN DHCPv4 snooping statistics. The CLI reads from two COUNTERS_DB tables and presents a merged view:

- **`DHCPV4_SNOOPING_COUNTERS`** — DHCP message counters written by the **dhcpv4snoopd** stats manager thread (`Request-Snooped`, `Ack-Snooped`, `Nak-Snooped`, `Release-Snooped`, `Decline-Snooped`).
- **`DHCPV4_SNOOPING_DROP_COUNTERS`** — ASIC security drop counters written by **syncd** via flex-counter polling (`Rogue-Server-Drop`, `IPSG-Drop`).

Example output:
```
show dhcp_snooping ipv4 statistics
VLAN  Request-Snooped  Ack-Snooped  Nak-Snooped  Release-Snooped  Decline-Snooped  Rogue-Server-Drop  IPSG-Drop
----  ---------------  -----------  -----------  ---------------  ---------------  -----------------  ---------
10    200              180            5            15               2                5                  10
20    100              100            0            0                0                0                  0
```

Filter the statistics by VLAN:
```
show dhcp_snooping ipv4 statistics --vlan 10
VLAN  Request-Snooped  Ack-Snooped  Nak-Snooped  Release-Snooped  Decline-Snooped  Rogue-Server-Drop  IPSG-Drop
----  ---------------  -----------  -----------  ---------------  ---------------  -----------------  ---------
10    200              180          5            15               2                5                  10
```

**Per-VLAN, per-interface security drops** (rogue DHCP server and IPSG deny ACL counters on one untrusted member):

```
show dhcp_snooping ipv4 statistics --vlan <vlan_id> --interface <interface>
```

Both `--vlan` and `--interface` are **required**.

Example output:
```
show dhcp_snooping ipv4 statistics --vlan 10 --interface Ethernet4
VLAN  Interface   Rogue-Server-Drop  IPSG-Drop
----  ----------  -----------------  ---------
10    Ethernet4   2                  4
```

Clear the statistics (all VLANs or a single VLAN):

```
clear dhcp_snooping ipv4 statistics
DHCPv4 snooping statistics cleared for all VLANs.

clear dhcp_snooping ipv4 statistics --vlan 10
DHCPv4 snooping statistics cleared for Vlan 10.
```

#### 9.2. YANG Model

The DHCPv4 snooping data model is defined in **one YANG module** covering the CONFIG_DB configuration tables.

```yang
module sonic-dhcpv4-snooping {

    yang-version 1.1;

    namespace "http://github.com/sonic-net/sonic-dhcpv4-snooping";

    prefix dhcpv4snooping;

    import ietf-inet-types  { prefix inet; }
    import ietf-yang-types  { prefix yang; }
    import sonic-port       { prefix port; }
    import sonic-portchannel { prefix lag; }

    organization "SONiC";
    contact      "SONiC";
    description  "DHCPv4 Snooping YANG Module for SONiC OS";

    revision 2026-09-15 {
        description "Regenerated from HLD §7.6 CONFIG_DB schema (IP Source Guard only)";
    }

    container sonic-dhcpv4-snooping {

        /* ── CONFIG_DB: DHCPV4_SNOOPING_POLICY ─────────────────────────────────
         * Key: policy_name
         * Named security policies toggling the snooping-dependent feature
         * (IP Source Guard). Referenced by DHCPV4_SNOOPING_VLAN.
         */
        container DHCPV4_SNOOPING_POLICY {
            description "Named DHCP snooping security policies (IP Source Guard)";

            list DHCPV4_SNOOPING_POLICY_LIST {
                key "policy_name";
                leaf policy_name {
                    description "Administrator-chosen policy name (e.g. access-strict)";
                    type string { length "1..64"; }
                }
                leaf ip_source_guard {
                    description "Enable IP Source Guard on VLANs using this policy";
                    type boolean;
                    default false;
                }
            }
        }

        /* ── CONFIG_DB: DHCPV4_SNOOPING_VLAN ─────────────────────────────────
         * Key: vlan_id
         * Row presence = snooping enabled on that VLAN; DEL = disabled.
         * Optional 'policy' leaf binds a DHCPV4_SNOOPING_POLICY (IPSG)
         * on top of the built-in default policy. Absent = default only.
         */
        container DHCPV4_SNOOPING_VLAN {
            description "VLANs on which DHCPv4 snooping is enabled";

            list DHCPV4_SNOOPING_VLAN_LIST {
                key "vlan_id";
                leaf vlan_id {
                    description "VLAN ID (1-4094) on which DHCPv4 snooping is enabled";
                    type uint16 { range "1..4094"; }
                }
                leaf policy {
                    description "Optional named policy bound on top of the built-in default policy. Controls IP Source Guard. Does not disable rogue-server drop.";
                    type leafref {
                        path "/dhcpv4snooping:sonic-dhcpv4-snooping/dhcpv4snooping:DHCPV4_SNOOPING_POLICY/dhcpv4snooping:DHCPV4_SNOOPING_POLICY_LIST/dhcpv4snooping:policy_name";
                    }
                }
            }
        }

        /* ── CONFIG_DB: DHCPV4_SNOOPING_TRUSTED_INTERFACE ───────────────────
         * Key: ifname
         * Row presence = interface is trusted toward DHCP server/relay.
         * Accepts both Ethernet ports and PortChannels (LAGs).
         */
        container DHCPV4_SNOOPING_TRUSTED_INTERFACE {
            description "Ports/LAGs explicitly configured as trusted for DHCPv4 snooping";

            list DHCPV4_SNOOPING_TRUSTED_INTERFACE_LIST {
                key "ifname";
                leaf ifname {
                    description "Port or LAG name configured as trusted";
                    type union {
                        type leafref {
                            path "/port:sonic-port/port:PORT/port:PORT_LIST/port:name";
                        }
                        type leafref {
                            path "/lag:sonic-portchannel/lag:PORTCHANNEL/lag:PORTCHANNEL_LIST/lag:name";
                        }
                    }
                }

                leaf trust {
                    description "Trust role. A row exists only for a trusted interface.";
                    mandatory true;
                    type enumeration {
                        enum trusted;
                    }
                }
            }
        }

        /* ── CONFIG_DB: DHCPV4_SNOOPING_STATIC_BINDING ──────────────────────
         * Key: vlan_id|ip_address
         * Manually provisioned entries; never aged out; not overwritten by
         * dynamic snooping.
         */
        container DHCPV4_SNOOPING_STATIC_BINDING {
            description "Statically configured DHCPv4 snooping binding entries";

            list DHCPV4_SNOOPING_STATIC_BINDING_LIST {
                key "vlan_id ip_address";

                leaf vlan_id {
                    description "VLAN ID the client belongs to (1-4094)";
                    type uint16 { range "1..4094"; }
                }
                leaf ip_address {
                    description "IPv4 address to bind to this client";
                    type inet:ipv4-address;
                }
                leaf mac_address {
                    description "MAC address of the client (e.g. aa:bb:cc:dd:ee:ff)";
                    mandatory true;
                    type yang:mac-address;
                }
                leaf interface {
                    description "Interface through which the client is reachable";
                    mandatory true;
                    type union {
                        type leafref {
                            path "/port:sonic-port/port:PORT/port:PORT_LIST/port:name";
                        }
                        type leafref {
                            path "/lag:sonic-portchannel/lag:PORTCHANNEL/lag:PORTCHANNEL_LIST/lag:name";
                        }
                    }
                }
            }
        }

    } /* end of container sonic-dhcpv4-snooping (CONFIG_DB) */

} /* end of module sonic-dhcpv4-snooping */
```

### 10. Warmboot and Fastboot Design Impact

#### 10.1 Warm reboot

The ASIC is not reset. Snooping rules stay programmed through the reboot. Redis is restored from `dump.rdb`.

| Component | Warmboot behavior |
| --- | --- |
| **CONFIG_DB** | Persists across reboot. |
| **APP_DB** | Persists across reboot. After startup, binding rows that were not restored into memory are deleted. |
| **STATE_DB** | The warm-reboot script keeps the binding rows. The rest of this database is deleted before the dump and published again from `CONFIG_DB`. |
| **ASIC_DB** | Persists across reboot. |
| **COUNTERS_DB** | Persists across reboot. |
| **FLEX_COUNTER_DB** | Persists across reboot. |
| **dhcpv4snoopd** | Process memory starts empty. The daemon reads `CONFIG_DB` and rebuilds VLANs, policies, trusted ports, and static bindings. Dynamic bindings whose expiry is still in the future are loaded from `STATE_DB`, and the lease timer is armed for the remaining time.  An expired dynamic binding is deleted from `STATE_DB` and `APP_DB`. In-memory packet counters are populated from `COUNTERS_DB`. |
| **dhcpSnoopOrch** | In-memory cache starts empty. ASIC objects remain. Warm restore replays `APP_DB`. |


#### 10.2 Fast reboot

The ASIC is programmed again. Snooping rules do not stay programmed through the reboot. Redis is restored from `dump.rdb`. `ASIC_DB`, `COUNTERS_DB`, and `FLEX_COUNTER_DB` are cleared before the dump.

| Component | Fastboot behavior |
| --- | --- |
| **CONFIG_DB** | Persists across reboot. |
| **APP_DB** | Persists across reboot. After startup, binding rows that were not restored into memory are deleted. |
| **STATE_DB** | The fast-reboot script keeps the binding rows. The rest of this database is deleted before the dump and published again from `CONFIG_DB`. |
| **ASIC_DB** | Cleared before the dump. Snooping rules are created again after reboot. |
| **COUNTERS_DB** | Cleared before the dump. Packet counters and drop counters start at zero. |
| **FLEX_COUNTER_DB** | Cleared before the dump. Counter polling state is created again with the new rules. |
| **dhcpv4snoopd** | Process memory starts empty. The daemon reads `CONFIG_DB` and rebuilds VLANs, policies, trusted ports, and static bindings. Dynamic bindings whose expiry is still in the future are loaded from `STATE_DB`, and the lease timer is armed for the remaining time. An expired dynamic binding is deleted from `STATE_DB` and `APP_DB`. In-memory packet counters stay at zero because `COUNTERS_DB` was cleared. |
| **dhcpSnoopOrch** | In-memory cache starts empty. ASIC objects are gone. Restoring `APP_DB` creates the snooping rules again. |

### 11. Memory Consumption

| Component             | Estimate                                                                                                                                     |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| **dhcpv4snoopd**        | number of snooped vlans, pending list and binding table stored in-process                                          |
| **dhcpSnoopOrch**     | In-memory `m_vlans` map: one `SnoopConfig` per snooping VLAN, one `Binding` per **APP_DB** binding row, one `InterfaceState` per VLAN member |
| Redis                 | Proportional to number of VLANs, members, and bindings across **ConfigDB**, **APP_DB**, and **StateDB**                                      |


No additional memory reservation beyond standard container limits is required for Phase 1.

### 12. Restrictions/Limitations

- Enabling of the feature leads to copying of all the DHCP packets to CPU even on VLANs where snooping is not enabled
- Does not scale for deployments where DHCP is not running on well known ports
- Trust is global for the interface and not VLAN specific.

### 13. Testing Requirements/Design

#### 13.1. Unit Test cases

| #  | Test Case |
|----|-----------|
| 1  | Verify that L2 DHCP CoPP rules are installed correctly. |
| 2  | Verify the feature enable and disable. |
| 3  | Verify policy add, update, and delete (`DHCPV4_SNOOPING_POLICY`) and that VLAN `ipsg` in APP_DB / STATE_DB tracks policy changes. |
| 4  | Verify VLAN enable assigns the default policy (rogue-server drop, IPSG off), bind applies a named policy without removing rogue-server drop, and unbind restores the default policy. |
| 5  | Verify the add and remove of trusted interfaces. |
| 6  | Verify the add and delete of static bindings into the binding table. |
| 7  | Verify the various dhcp snooping show commands. |
| 8  | Verify the counters commands. |
| 9  | Verify that on a DORA handshake the binding tables are populated properly. |
| 10 | On renew verify the binding table is updated properly. |
| 11 | When DHCP nack is received from server the entry should not be populated in binding table. |
| 12 | When DHCP release and DHCP decline is sent by client, the entry should be removed from binding table. |
| 13 | Verify the rogue server drop is working correctly on untrusted port. Verify the counters. |
| 14 | Verify that entries in binding table are aged out on reaching expiry time. |
| 15 | Verify the CONFIG_DB tables are populated correctly (VLAN row with no policy field for the default policy, and `policy` set only while a named policy is bound). |
| 16 | Verify the APP_DB and STATE_DB tables are populated correctly (`ipsg` resolved from policy). |
| 17 | Verify the IP source guard functionality. Verify the counters. |
| 18 | Add a `VLAN_MEMBER` on a snooping VLAN: verify APP/STATE untrusted-interface (or trusted) rows and static binding restore for that interface on live add. |
| 19 | Remove a `VLAN_MEMBER` on a snooping VLAN: verify membership cache update, pending flush, dynamic/static binding removal from STATE/APP, untrusted/VLAN-interface DEL, and that CONFIG static-binding rows remain. |
| 20 | Enable snooping on a VLAN with existing `VLAN_MEMBER` rows: verify CONFIG member replay (trust) and static-binding replay without requiring new member events. |
| 21 | `VLAN_MEMBER` changes on a non-snooping VLAN: verify the daemon ignores them (no membership cache, no APP/STATE). |
| 22 | Admin-down a port or PortChannel on a snooping VLAN: verify dynamic and static bindings and pending entries for that `(vlan, interface)` are removed from memory and from STATE/APP `DHCPV4_SNOOPING_BINDING`, untrusted/VLAN-interface rows are deleted, `VLAN_MEMBER` and CONFIG static-binding rows remain, and DHCP packets on that interface are not snooped. |
| 23 | Admin-up the same interface: verify untrusted/trust APP/STATE interface rows and static `DHCPV4_SNOOPING_BINDING` rows are restored from the retained CONFIG mirror; dynamic bindings appear only after a new DHCP ACK. |
| 24 | Warm-start restore from `STATE_DB DHCPV4_SNOOPING_BINDING`: a dynamic row with `expiry_time` in the future is loaded and the lease timer is armed for the remaining time; an already expired dynamic row is deleted from `STATE_DB` and `APP_DB`; a static row is skipped. |

#### 13.2. System Test cases

| #  | Test Case |
|----|-----------|
| 1  | When dhcp relay and dhcp snooping is enabled on a vlan, both features should work as expected. |
| 2  | Verify that there is no break of functionality of dhcp relay because of snooping feature. |
| 3  | Fast reboot: the same binding restore runs, and the snooping ACL table and rules are created again from `APP_DB` after the ASIC is reprogrammed. |

### 14. Open/Action items - if any

None.

### 15. References

- [SONiC DHCPv4 Relay Agent HLD](https://github.com/sonic-net/SONiC/blob/master/doc/DHCPv4_relay/DHCPv4-relay-agent-High-Level-Design.md#6-detailed-design) — DHCP relay agent architecture in SONiC (`dhcp4relay`, CoPP, container design)
- [RFC 7513](https://www.rfc-editor.org/rfc/rfc7513) — Source Address Validation Improvement (SAVI) Using DHCP
- [RFC 2131](https://www.rfc-editor.org/rfc/rfc2131) — Dynamic Host Configuration Protocol
- [RFC 3046](https://www.rfc-editor.org/rfc/rfc3046) — DHCP Relay Agent Information Option
