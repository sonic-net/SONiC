# SONiC Port Mirroring HLD
#### Rev 1.0

# Table of Contents
  * [List of Tables](#list-of-tables)
  * [Revision](#revision)
  * [About This Manual](#about-this-manual)
  * [Scope](#scope)
  * [Definition/Abbreviation](#definitionabbreviation)
  * [1. Requirements Overview](#1-requirement-overview)
      * [1.1 Functional Requirements](#11-functional-requirements)
      * [1.2 Configuration and Management Requirements](#12-configuration-and-management-requirements)
      * [1.3 Scalability Requirements](#13-scalability-requirements)
      * [1.4 Warm Boot Requirements](#14-warm-boot-requirements)
  * [2. Functionality](#2-functionality)
      * [2.1 Functional Description](#21-functional-description)
  * [3. Design](#3-design)
      * [3.1 Overview](#31-overview)
          * [3.1.1 Architecture Overview](#311-architecture-overview)
          * [3.1.2 Data Format](#312-data-format)
              * [HWSFLOW Datagram Format](#hwsflow-datagram-format)
      * [3.2 DB Changes](#32-db-changes)
          * [3.2.1 CONFIG DB](#321-config-db)
              * [Sampled Mirroring Extension: PORT_MIRROR_SAMPLE](#sampled-mirroring-extension-port_mirror_sample)
              * [HWSFLOW Extension: MIRROR_SESSION](#hwsflow-extension-mirror_session)
          * [3.2.2 APP_DB](#322-app_db)
          * [3.2.3 STATE_DB](#323-state_db)
              * [HWSFLOW Capabilities](#hwsflow-capabilities)
          * [3.2.4 ASIC_DB](#324-asic_db)
          * [3.2.5 COUNTER_DB](#325-counter_db)
      * [3.3 Switch State Service Design](#33-switch-state-service-design)
          * [3.3.1 Orchestration Agent](#331-orchestration-agent)
              * [Sampled Port Mirroring Extension](#sampled-port-mirroring-extension)
              * [HWSFLOW Session Extension](#hwsflow-session-extension)
          * [3.3.2 Other Process](#332-other-process)
      * [3.4 Mirror Capability Discovery](#34-mirror-capability-discovery)
          * [3.4.1 Capability Discovery Process](#341-capability-discovery-process)
          * [3.4.2 Capability Validation Flow](#342-capability-validation-flow)
          * [3.4.3 Error Handling](#343-error-handling)
          * [3.4.4 Implementation Components](#344-implementation-components)
      * [3.5 SAI](#35-sai)
         * [3.5.1 Port Mirroring SAI APIs](#351-port-mirroring-sai-apis)
         * [3.5.2 Sampled Port Mirroring SAI APIs](#352-sampled-port-mirroring-sai-apis)
      * [3.6 CLI](#36-cli)
          * [3.6.1 Data Models](#361-data-models)
          * [3.6.2 Configuration Commands](#362-configuration-commands)
              * [Sampled Port Mirroring on ERSPAN](#sampled-port-mirroring-on-erspan)
              * [HWSFLOW Session Configuration](#hwsflow-session-configuration)
          * [3.6.3 Show Commands](#363-show-commands)
              * [Sampled Port Mirroring on ERSPAN](#sampled-port-mirroring-on-erspan-1)
              * [HWSFLOW Session Show Output](#hwsflow-session-show-output)
          * [3.6.4 Clear Commands](#364-clear-commands)
          * [3.6.5 Debug Commands](#365-debug-commands)
          * [3.6.6 Rest API Support](#366-rest-api-support)
          * [3.6.7 GNMI Support](#367-gnmi-support)
  * [4. Flow Diagrams](#4-flow-diagrams)
  * [5. Error Handling](#5-Error-Handling)
  * [6. Serviceability and Debug](#6-serviceability-and-debug)
  * [7. Warm Boot Support](#7-warm-boot-support)
  * [8. Scalability](#8-scalability)
  * [9. Unit Test](#9-unit-test)
      * [9.1 CLI Test Cases](#91-cli-test-cases)
      * [9.2 Mirror Capability Test Cases](#92-mirror-capability-test-cases)
          * [9.2.1 CLI Capability Validation Tests](#921-cli-capability-validation-tests)
          * [9.2.2 Swss Mock Tests](#922-swss-mock-tests)
      * [9.3 Sampled Port Mirroring Test Cases](#93-sampled-port-mirroring-test-cases)
          * [9.3.1 Swss Virtual Switch Tests](#931-swss-virtual-switch-tests)
          * [9.3.2 System Tests](#932-system-tests)
      * [9.4 HWSFLOW Session Test Cases](#94-hwsflow-session-test-cases)
  * [Appendix A: Problem Statement](#appendix-a-problem-statement)
  * [Appendix B: Bandwidth Estimation](#appendix-b-bandwidth-estimation)

# List of Tables
[Table 1: Abbreviations](#table-1-abbreviations)


# Revision
| Rev |     Date    |       Author       | Change Description                         |
|:---:|:-----------:|:------------------:|--------------------------------------------|
| 0.1 | 05/17/2019  |   Rupesh Kumar      | Initial version                            |
| 0.2 | 09/05/2025  |   Stephen Sun      | Added mirror capability discovery and validation |
| 0.3 | 04/16/2026  |   Janet Cui        | Added sampled port mirroring with truncation support on ERSPAN sessions |
| 0.4 | 10/12/2026  |   Janet Cui        | Separate sampled source bindings and per-port policies into PORT_MIRROR_SAMPLE; add sampled binding CLI |
| 0.5 | 11/25/2026  |   Darius Grassi    | Add the HWSFLOW session type: sFlow export from the ASIC with the sampling policy on the session |

# About this Manual
This document provides general information about extending mirroring implementation in SONiC.
# Scope
This document describes the high-level design of the Mirroring feature in SONiC, including enhancements for per-port
sampled mirroring and packet truncation support for ERSPAN (Enhanced Remote Switched Port Analyzer) sessions.

Sampled mirroring enables users to configure a sampling rate per source port and direction so that only a statistical
subset of packets is mirrored, reducing bandwidth consumption on the monitor port and the collector. Packet
truncation further reduces bandwidth by mirroring only the first N bytes of each sampled packet.

The HWSFLOW session type exports the sampled packets as sFlow datagrams that the ASIC builds and sends to a collector.

# Definition/Abbreviation
### Table 1: Abbreviations
| **Term**                 | **Meaning**                         |
|--------------------------|-------------------------------------|
|   SPAN                   |  Switched Port ANalyzer                |
|   ERSPAN                 |  Encapsulated Remote Switched Port ANalyzer                |
|   SAI                    | Switch Abstraction Interface |
|   ASIC                   | Application-Specific Integrated Circuit |
|   MirrorOrch             | Orchagent module that manages mirror sessions |
|   CoPP                   | Control Plane Policing |
|   HWSFLOW                | Mirror session type that exports sFlow datagrams from the ASIC |


# 1 Requirement Overview
## 1.1 Functional Requirements

1. Port/Port-channel mirroring support
     - Add support to mirror ingress traffic on port/port-channel to SPAN/ERPSAN mirror session.
     - Add support to mirror egress traffic on port/port-channel to SPAN/ERSPAN mirror session.
     - Add support to mirror both ingress/egress traffic on port/port-channel to SPAN/ERSPAN mirror session.
     - Add support for per-port sampled mirroring with configurable sample rate and packet truncation on ERSPAN sessions
     - Backward compatible — unsampled mirror sessions continue to work as before (full mirroring)
     - SAI capability check to gracefully handle platforms that do not support sampled mirroring or truncation
     - Add the HWSFLOW session type. The ASIC samples packets, builds sFlow datagrams and sends them to a collector
     - An HWSFLOW session sets the sample rate and the truncate size. All source ports bound to the session use them

2. Dynamic session management
    - Allow multiple source to single destination.
    - Mirror session on source portchannel will be active if at least one port is part of portchannel.
    - Mirror session on source portchannel will become inactive when portchannel has no members.
    - ERSPAN session will be active/inactive based on destination IP reachability.

3. ACL rules can continue to use port/ERSPAN sessions as the action.

4. Configuration CLI for mirror session
    - CLI allows all flavors of mirror sessions.
    - CLI validation for all mandatory parameters in ERSPAN configuration.
    - CLI validation for all mandatory parameters in port/portchannel mirroring.
    - CLI to allow mirror session configuration only with destination port.
    - Configure sampled source bindings with `config mirror_session sample add/remove` and per-port policy in `PORT_MIRROR_SAMPLE`. Use `sample enable/disable` to change an existing binding's admin state in place.
    - Show command displays mirror-session information; sampling policies are configured per source binding.


## 1.2 Configuration and Management Requirements
- Existing CLI 'config mirror_session add/remove'to be extended to include source port/portchannel.
- Existing CLI 'config mirror_session add/remove' to be extended to include destination port/portchannel.
- Existing CLI 'show mirror session' is extended to support all flavors of mirror sessions.


## 1.3 Scalability Requirements
- Up to max ASIC capable mirror sessions to be supported.
- Once max mirror sessions are created and user attempts to create new session, error will be logged in syslog.


## 1.4 Warm Boot Requirements
- Mirroring functionality should continue to work across warm reboot.

To support planned system warm boot.
To support SWSS docker warm boot.


# 2 Functionality

Refer section 1

## 2.2 Functional Description
Refer section 1.1

## 2.3 Functional Description

Mirroring to destination VLAN (RSPAN) is not supported in this release.

# 3 Design
## 3.1 Overview

This HLD describes the design of port mirroring in SONiC, covering SPAN and ERSPAN session management, per-port/port-channel source binding, dynamic session lifecycle based on destination reachability, and ACL-based mirroring integration.

Additionally, this HLD covers per-port sampled port mirroring with packet truncation on ERSPAN sessions (added in revision 0.3), and mirror capability discovery. See [Appendix A](#appendix-a-problem-statement) for the problem statement and [Appendix B](#appendix-b-bandwidth-estimation) for bandwidth estimation.

Revision 0.5 adds the HWSFLOW session type. An HWSFLOW session exports sampled packets as sFlow version 5 datagrams. The ASIC samples the packets, builds the datagrams and sends them to the collector over UDP. The CPU is not in the data path.

HWSFLOW uses the same `MIRROR_SESSION` and `PORT_MIRROR_SAMPLE` tables as sampled ERSPAN. The session says where the samples go and how to sample. `PORT_MIRROR_SAMPLE` says which ports and directions to sample.

```
  PORT_MIRROR_SAMPLE                 MIRROR_SESSION (type HWSFLOW)
  +------------------+               +---------------------------+
  | Ethernet0|rx     |--+            | src_ip, dst_ip, dscp, ttl |          sFlow v5
  +------------------+  |            | udp_src_port, udp_dst_port|          over UDP
  +------------------+  +----------->| sample_rate               |--------> collector
  | PortChannel1|tx  |--+            | truncate_size             |
  +------------------+               +---------------------------+
   which ports, which direction       where to send, how to sample
```

| | Sampled ERSPAN | HWSFLOW |
|---|---|---|
| Encapsulation | GRE with ERSPAN header | sFlow version 5 over UDP |
| Sample rate and truncate size | On each binding | On the session |
| PortChannel source | Member ports | The LAG object when the SAI supports it, else the member ports |

HWSFLOW bindings and the sFlow feature (`SFLOW|global`) cannot be configured together, the same as sampled ERSPAN bindings. An HWSFLOW session without bindings can coexist with `SFLOW|global`. Switching between sFlow and HWSFLOW bindings needs the same `orchagent` restart as sampled ERSPAN.

### 3.1.1 Architecture Overview
The following diagram shows the end-to-end control flow for sampled port mirroring with truncation:

```mermaid
flowchart LR
    subgraph Redis
        config_db[(CONFIG_DB)]
        state_db[(STATE_DB)]
    end

    subgraph SONiC Services
        subgraph SWSS Container
            subgraph Orchagent
                switch_orch(SwitchOrch)
                mirror_orch(MirrorOrch)
            end
        end
        subgraph SYNCD Container
            syncd(Syncd)
        end
    end

    asic[/ASIC/]

    cli[CLI] -->|erspan add and sample add/remove/enable/disable| config_db
    config_db -->|MIRROR_SESSION and PORT_MIRROR_SAMPLE| mirror_orch
    switch_orch -->|sai_query_attribute_capability| syncd
    switch_orch -->|SWITCH_CAPABILITY| state_db
    mirror_orch -->|SAI mirror + samplepacket| syncd
    mirror_orch -->|MIRROR_SESSION_TABLE| state_db
    syncd -->|Vendor SDK| asic
    asic -->|ERSPAN packets| collector[Collector]
    asic -->|sFlow datagrams| collector
```

### 3.1.2 Data Format

The mirrored packet goes through the following processing in the ASIC hardware pipeline:
1. Sampling: Each source port/direction uses its configured SamplePacket policy, with an intended sampling probability of 1/N. CLI `both` configures separate ingress and egress bindings.
2. Truncation: When configured and supported, the selected packet is truncated to the requested size (e.g., 128 bytes). Without `truncate_size`, the policy does not request truncation.
3. GRE encapsulation: The selected packet, truncated if requested, is encapsulated with outer headers for tunneling to the collector.
4. Forwarding: The encapsulated mirror packet is forwarded to the monitor port and routed to the collector. The original packet continues normal forwarding unaffected.

Encapsulation format (GRE type 0x8949):

```mermaid
---
title: ERSPAN Encapsulation Header (60 bytes)
---
packet-beta
0-111: "Outer Ethernet Header (14B)"
112-271: "Outer IP Header (20B)"
272-303: "GRE Header (4B)"
304-479: "ERSPAN Mirror Header (22B)"
```

Payload: Original packet truncated to 128B. Total mirror packet size: 60B + 128B = 188 bytes (estimated).

Encapsulation overhead: 60 bytes. The overhead includes the outer Ethernet header (14B), outer IP header (20B), GRE header (4B), and ERSPAN mirror header (22B).

#### HWSFLOW Datagram Format

An HWSFLOW session samples and truncates the packet the same way, with the sample rate and truncate size of the session. In place of the GRE encapsulation, the ASIC puts the sampled header in an sFlow version 5 flow sample and sends the datagram to the collector over UDP, from `udp_src_port` to `udp_dst_port`.

Example datagram with one flow sample, an IPv4 agent address and a 128-byte sampled header:

```mermaid
---
title: HWSFLOW Datagram Headers (134 bytes)
---
packet-beta
0-111: "Outer Ethernet Header (14B)"
112-271: "IPv4 Header (20B)"
272-335: "UDP Header (8B)"
336-559: "sFlow Datagram Header (28B)"
560-879: "Flow Sample Header (40B)"
880-1071: "Raw Packet Header Record (24B)"
```

- sFlow datagram header: version 5, agent address (`src_ip`), sub-agent ID, sequence number, uptime and sample count.
- Flow sample header: sequence number, source ID, sampling rate, sample pool, drops, input and output interfaces and record count.
- Raw packet header record: header protocol (Ethernet), frame length, stripped bytes and header length, followed by the sampled header.

Payload: the first 128 bytes of the sampled packet. Total datagram size: 134B + 128B = 262 bytes. Some ASICs use the expanded flow sample format or add other flow records, which makes the datagram larger.

Without `truncate_size`, the session truncates at 128 bytes.

The number of samples in one datagram, and so how the datagram stays below the egress MTU, is vendor defined and out of the scope of this document.


## 3.2 DB Changes
### 3.2.1 CONFIG DB

Existing table PORT_MIRROR_TABLE is enhanced to accept new source and destination configuration options  in the configuration database. This table is filled by the management framework.

#### CONFIG_PORT_MIRROR_TABLE

    ;Configure SPAN/ERSPAN mirror session.
    ;storm control type - broadcast / unknown-unicast / unknown-multicast
    key       = PORT_MIRROR:mirror_session_name ; mirror_session_name is
                                                      ; unique session
                                                      ; identifier
    ;field  = value
    type = SPAN or ERSPAN ; SPAN or ERSPAN session.
    destination_port = PORT_TABLE:ifname    ; ifname must be unique across PORT TABLE.
    source_port = PORT_TABLE:ifname    ; ifname must be unique across PORT,LAG TABLES
    direction     = RX or TX or BOTH           ; Direction RX or TX or BOTH.

    mirror_session_name = 1*255VCHAR

#### Sampled Mirroring Extension: PORT_MIRROR_SAMPLE

For sampled ERSPAN, `PORT_MIRROR_SAMPLE` separates per-port sampling policies and source bindings from ERSPAN export configuration in `MIRROR_SESSION`. Different source ports can reference the same export session while using different sampling rates. Unsampled SPAN/ERSPAN configuration, including `MIRROR_SESSION.src_port` and `direction`, remains unchanged and does not require this table.

The referenced `MIRROR_SESSION` contains export attributes such as `src_ip`, `dst_ip`, `gre_type`, `dscp`, `ttl`, and optional `queue` / `policer`. Sampled sources and directions are defined by the binding keys rather than the export session's source fields.

    ;Configure a sampled ERSPAN source binding.
    key = PORT_MIRROR_SAMPLE|port|direction
        ;port references a physical port in PORT or a PortChannel in PORTCHANNEL.
        ;direction is rx or tx; CLI both creates one entry per direction.
        ;The port and direction together uniquely identify the binding.

    ;field         = value
    admin_state    = up or down         ;Optional. Default: down.
                                       ;up requests activation; down retains a disabled binding.
                                       ;Supports in-place up/down changes.
    mirror_session = mirror_session_name ;Required. References an ERSPAN entry in MIRROR_SESSION.
    sample_rate    = uint32             ;Required. Range: 2..4294967295. Sampling probability: 1/N.
    truncate_size  = uint32             ;Optional. Range: 64..9216 bytes. Absent: no truncation.

PortChannel source bindings are stored at the logical interface level in CONFIG_DB; no separate member-port entries are generated.

Truncation is configured through the SamplePacket object, subject to hardware support for the requested scope and value.

#### HWSFLOW Extension: MIRROR_SESSION

An HWSFLOW session is a `MIRROR_SESSION` entry with type `HWSFLOW`. It holds the sampling policy that a sampled ERSPAN binding holds in `PORT_MIRROR_SAMPLE`.

    ;Configure an HWSFLOW session.
    key = MIRROR_SESSION|mirror_session_name

    ;field         = value
    type           = HWSFLOW
    src_ip         = ip_address   ;Required. The sFlow agent address.
    dst_ip         = ip_address   ;Required. The collector address.
    dscp           = uint8
    ttl            = uint8
    udp_src_port   = uint16       ;Optional. Default: 6343.
    udp_dst_port   = uint16       ;Optional. Default: 6343.
    sample_rate    = uint32       ;Required. Range: 2..4294967295. One packet in N is sampled.
    truncate_size  = uint32       ;Optional. Range: 64..9216 bytes. Default: 128.

An HWSFLOW session does not accept `gre_type`, `queue`, `policer`, `src_port`, `dst_port` or `direction`.

A `PORT_MIRROR_SAMPLE` binding that names an HWSFLOW session has `mirror_session` and `admin_state` only. It does not accept `sample_rate` or `truncate_size`.

To change the sample rate or the truncate size, remove the bindings and the session, then add them again.

Example: one collector. Ethernet0 is sampled on ingress and PortChannel1 on egress, both at 1 in 4096 with 128-byte truncation.

```json
"MIRROR_SESSION": {
    "hws1": {
        "type": "HWSFLOW",
        "src_ip": "10.1.0.32",
        "dst_ip": "10.2.0.10",
        "dscp": "8",
        "ttl": "64",
        "sample_rate": "4096",
        "truncate_size": "128"
    }
},
"PORT_MIRROR_SAMPLE": {
    "Ethernet0|rx":    { "mirror_session": "hws1", "admin_state": "up" },
    "PortChannel1|tx": { "mirror_session": "hws1", "admin_state": "up" }
}
```

### 3.2.2 APP_DB
No tables are introduced in APP_DB
### 3.2.3 STATE_DB

#### Table SWITCH_CAPABILITY

Table `SWITCH_CAPABILITY` is not a new table. It has been designed to represent various switch object capabilities supported on the platform.

The following fields are introduced in this design for mirror capability discovery:

```text
PORT_INGRESS_MIRROR_CAPABLE            = "true" | "false"    ; whether SAI attribute SAI_PORT_ATTR_INGRESS_MIRROR_SESSION is supported
PORT_EGRESS_MIRROR_CAPABLE             = "true" | "false"    ; whether SAI attribute SAI_PORT_ATTR_EGRESS_MIRROR_SESSION is supported
PORT_INGRESS_SAMPLE_MIRROR_CAPABLE     = "true" | "false"    ; whether SAI_PORT_ATTR_INGRESS_SAMPLE_MIRROR_SESSION is supported
PORT_EGRESS_SAMPLE_MIRROR_CAPABLE      = "true" | "false"    ; whether SAI_PORT_ATTR_EGRESS_SAMPLE_MIRROR_SESSION is supported
SAMPLEPACKET_TRUNCATION_CAPABLE        = "true" | "false"    ; whether SAI_SAMPLEPACKET_ATTR_TRUNCATE_ENABLE is supported
```

These capabilities are discovered during system initialization by SwitchOrch using `sai_query_attribute_capability()` and stored in STATE_DB under the key `SWITCH_CAPABILITY|switch`.

**Example STATE_DB entry:**
```text
SWITCH_CAPABILITY|switch
  PORT_INGRESS_MIRROR_CAPABLE: "true"
  PORT_EGRESS_MIRROR_CAPABLE: "false"
  PORT_INGRESS_SAMPLE_MIRROR_CAPABLE: "true"
  PORT_EGRESS_SAMPLE_MIRROR_CAPABLE: "false"
  SAMPLEPACKET_TRUNCATION_CAPABLE: "true"
```

This indicates that the ASIC supports ingress mirror sessions but does not support egress mirror sessions. The platform also supports ingress sampled port mirroring and packet truncation on sampled sessions. The actual values depend on the platform and vendor SAI implementation. MirrorOrch checks the required capabilities before activating a sampled binding. If a required capability is unsupported, it logs an error and does not activate the binding.

#### HWSFLOW Capabilities

The HWSFLOW session type adds these fields to `SWITCH_CAPABILITY|switch`. A failed query gives "false".

```text
MIRROR_SESSION_HWSFLOW_CAPABLE         = "true" | "false"    ; SAI_MIRROR_SESSION_ATTR_TYPE lists SAI_MIRROR_SESSION_TYPE_SFLOW
MIRROR_SESSION_SAMPLE_RATE_CAPABLE     = "true" | "false"    ; create_implemented on SAI_MIRROR_SESSION_ATTR_SAMPLE_RATE
MIRROR_SESSION_TRUNCATION_CAPABLE      = "true" | "false"    ; create_implemented on SAI_MIRROR_SESSION_ATTR_TRUNCATE_SIZE
LAG_INGRESS_SAMPLE_MIRROR_CAPABLE      = "true" | "false"    ; set_implemented on SAI_LAG_ATTR_INGRESS_SAMPLE_MIRROR_SESSION_LIST
LAG_EGRESS_SAMPLE_MIRROR_CAPABLE       = "true" | "false"    ; set_implemented on SAI_LAG_ATTR_EGRESS_SAMPLE_MIRROR_SESSION_LIST
```

| Field | What it decides |
|---|---|
| `MIRROR_SESSION_HWSFLOW_CAPABLE` | Whether an HWSFLOW session is accepted |
| `MIRROR_SESSION_SAMPLE_RATE_CAPABLE` | Whether an HWSFLOW session is accepted; the session carries the sample rate |
| `MIRROR_SESSION_TRUNCATION_CAPABLE` | Whether an HWSFLOW session is accepted; the session carries the truncate size |
| `LAG_INGRESS_SAMPLE_MIRROR_CAPABLE`, `LAG_EGRESS_SAMPLE_MIRROR_CAPABLE` | Whether a PortChannel source is bound on the LAG object or on its member ports |

There is no platform-specific code.

### 3.2.4 ASIC_DB
No changes are introduced in ASIC_DB.·
### 3.2.5 COUNTER_DB
No changes are introduced in COUNTER_DB.·

## 3.3 Switch State Service Design
### 3.3.1 Orchestration Agent

Mirror Orchestration agent is modified to support this feature:
   - Handle both SPAN and ERSPAN sessions separately·
   - No changes to unsampled ERSPAN functionality.
   - Configure mirror session based on CONFIG_DB parameters.
   - Port mirror session will be active in below cases.
        - Session with destination port only config becomes active when session is created in SAI. These sessions can be used for ACL mirroring.
        - Session with source/destination/direction config will be active once the session created from SAI is programmed on the source ports.
   - Populates the mirror attribute SAI structures and pushes the entry to ASIC_DB.·

#### Sampled Port Mirroring Extension

MirrorOrch consumes `MIRROR_SESSION` for export configuration and `PORT_MIRROR_SAMPLE` for sampled source bindings. Each enabled binding applies its sampling policy and references the corresponding export session's SAI object. Disabled bindings retain their configuration without active sampling attachments.

An enabled binding creates or acquires a compatible SamplePacket profile. Its direction selects the following port attributes:

- **rx**: `SAI_PORT_ATTR_INGRESS_SAMPLEPACKET_ENABLE` + `SAI_PORT_ATTR_INGRESS_SAMPLE_MIRROR_SESSION`.
- **tx**: `SAI_PORT_ATTR_EGRESS_SAMPLEPACKET_ENABLE` + `SAI_PORT_ATTR_EGRESS_SAMPLE_MIRROR_SESSION`.
- **Both directions**: MirrorOrch programs the ingress and egress attribute pairs independently for the corresponding `rx` and `tx` bindings.

Bindings wait for the referenced session and its destination to be ready. Removing one binding releases only its attachment and unused sampling resources, not a still-referenced export session.

For a PortChannel source, MirrorOrch expands the binding to its physical member ports for SAI programming and updates the attachments as members join or leave. Each member uses the configured sampling policy.

See Section 3.1.1 for the architecture overview and Section 4 for the detailed workflow.

**Configuration semantics:**

- **Duplicate session names are rejected; in-place export-session updates are not supported.** The sampled `add` command also rejects duplicate port/direction keys. Changes to a binding's `sample_rate`, `truncate_size`, or `mirror_session` require removing and recreating the binding. The referenced export session does not need to be recreated.
- **Binding admin state supports in-place updates.** Enabling or disabling a binding preserves its configuration and shared export session. Disabling removes its sampled attachments and releases unused sampling resources. Reactivation waits for any pending cleanup to complete.
- **Unsupported platforms are rejected, not silently downgraded.** MirrorOrch checks the required per-direction sampling and truncation capabilities before activation.

#### HWSFLOW Session Extension

**Session.** MirrorOrch creates the SAI mirror session with type `SAI_MIRROR_SESSION_TYPE_SFLOW`, the IP header fields, `SAI_MIRROR_SESSION_ATTR_UDP_SRC_PORT`, `SAI_MIRROR_SESSION_ATTR_UDP_DST_PORT`, `SAI_MIRROR_SESSION_ATTR_SAMPLE_RATE` and `SAI_MIRROR_SESSION_ATTR_TRUNCATE_SIZE`. The session resolves its route and neighbor as an ERSPAN session does.

**Binding.** A binding programs the same objects as a sampled ERSPAN binding: one SamplePacket, bound to the port together with the mirror session.

| | SAI mirror session | SamplePacket |
|---|---|---|
| Sample rate | `SAMPLE_RATE` = `sample_rate` | `SAMPLE_RATE` = `sample_rate` |
| Truncation | `TRUNCATE_SIZE` = `truncate_size` | `TRUNCATE_ENABLE` and `TRUNCATE_SIZE` = `truncate_size`, if `SAMPLEPACKET_TRUNCATION_CAPABLE` is "true" |

SAI does not say which object samples when both carry a rate ([OCP SAI #1082](https://github.com/opencomputeproject/SAI/pull/1082)). SAI puts truncation for a mirror session on the session ([Samplepacket truncation proposal](https://github.com/opencomputeproject/SAI/blob/master/doc/Samplepacket/SAI-Proposal-Samplepacket_truncation.md)). The SamplePacket rate is mandatory, so both objects get the same rate. A SAI that applies both rates samples 1 in N² packets. The SAI must apply one of them. The SamplePacket also gets the session truncate size, so the two objects do not carry different values.

**PortChannel source.** When the LAG capability for the direction is "true", MirrorOrch sets the SamplePacket and the mirror session on the LAG object. Member changes then need no reprogramming. A binding on a port that is a member of a PortChannel is not programmed in this case; MirrorOrch logs an error that names the port, and the CLI rejects the command. Bind the PortChannel. When the capability is "false", MirrorOrch binds each member port, as for sampled ERSPAN.

**Admin state and removal.** These work as for sampled ERSPAN bindings. Disabling a binding detaches its ports and removes its SamplePacket. The session and the other bindings are not changed.

## 3.4 Mirror Capability Discovery

The mirror capability discovery feature provides runtime detection and validation of ASIC mirror capabilities to ensure proper configuration and graceful error handling.

### 3.4.1 Capability Discovery Process

The capability discovery process involves multiple layers:

1. **SAI Layer Discovery**: SwitchOrch queries SAI for port mirror capabilities using `sai_query_attribute_capability()` for:
   - `SAI_PORT_ATTR_INGRESS_MIRROR_SESSION`
   - `SAI_PORT_ATTR_EGRESS_MIRROR_SESSION`
   - `SAI_PORT_ATTR_INGRESS_SAMPLE_MIRROR_SESSION`
   - `SAI_PORT_ATTR_EGRESS_SAMPLE_MIRROR_SESSION`
   - `SAI_SAMPLEPACKET_ATTR_TRUNCATE_ENABLE`

2. **STATE_DB Storage**: Discovered capabilities are stored in STATE_DB under `SWITCH_CAPABILITY|switch`:
   - `PORT_INGRESS_MIRROR_CAPABLE`: "true"/"false"
   - `PORT_EGRESS_MIRROR_CAPABLE`: "true"/"false"
   - `PORT_INGRESS_SAMPLE_MIRROR_CAPABLE`: "true"/"false"
   - `PORT_EGRESS_SAMPLE_MIRROR_CAPABLE`: "true"/"false"
   - `SAMPLEPACKET_TRUNCATION_CAPABLE`: "true"/"false"

3. **Runtime Validation**: MirrorOrch validates capabilities before configuring mirror sessions

### 3.4.2 Capability Validation Flow

The capability validation follows this sequence:

1. **User CLI Command**: User executes a mirror session configuration command
2. **CLI Validation**: `is_port_mirror_capability_supported()` function is called
3. **STATE_DB Query**: System queries STATE_DB for mirror capabilities
4. **Direction Validation**: System validates if the requested mirror direction is supported
5. **Result**: Command proceeds if supported, or returns error message if not supported

### 3.4.3 Error Handling

- **CLI Level**: Early validation prevents invalid configurations
- **OrchAgent Level**: Runtime validation with detailed error logging
- **Graceful Degradation**: System continues to function with unsupported features disabled

### 3.4.4 Implementation Components

#### SwitchOrch Enhancements
- New capability constants: `SWITCH_CAPABILITY_TABLE_PORT_INGRESS_MIRROR_CAPABLE`, `SWITCH_CAPABILITY_TABLE_PORT_EGRESS_MIRROR_CAPABLE`, `SWITCH_CAPABILITY_TABLE_PORT_INGRESS_SAMPLE_MIRROR_CAPABLE`, `SWITCH_CAPABILITY_TABLE_PORT_EGRESS_SAMPLE_MIRROR_CAPABLE`, `SWITCH_CAPABILITY_TABLE_SAMPLEPACKET_TRUNCATION_CAPABLE`
- `querySwitchPortMirrorCapability()`: Discovers and stores port mirroring capabilities
- `querySwitchSamplePacketCapability()`: Discovers and stores sampled mirroring and truncation capabilities
- Public interface methods: `isPortIngressMirrorSupported()`, `isPortEgressMirrorSupported()`, `isPortIngressSampleMirrorSupported()`, `isPortEgressSampleMirrorSupported()`, `isSamplepacketTruncationSupported()`

#### MirrorOrch Enhancements
- Capability validation in `setUnsetPortMirror()`
- Separate validation for ingress and egress directions
- Detailed error logging for unsupported operations

#### CLI Enhancements
- `is_port_mirror_capability_supported()`: Queries STATE_DB for capabilities
- Integration with `validate_mirror_session_config()`
- User-friendly error messages for unsupported directions

## 3.5 SAI
### 3.5.1 Port Mirroring SAI APIs
Mirror SAI interface APIs are already defined.
More details about SAI API and attributes are described below SAI Spec:

https://github.com/opencomputeproject/SAI/blob/master/inc/saimirror.h
```
    /**
     * @brief SAI type of mirroring
     */
    typedef enum _sai_mirror_session_type_t
    {
        /** Local SPAN */
        SAI_MIRROR_SESSION_TYPE_LOCAL = 0,

        /** Remote SPAN */
        SAI_MIRROR_SESSION_TYPE_REMOTE,

        /** Enhanced Remote SPAN */
        SAI_MIRROR_SESSION_TYPE_ENHANCED_REMOTE,
    } sai_mirror_session_type_t;

    /**
     * @brief Destination/Analyzer/Monitor Port.
     *
     * @type sai_object_id_t
     * @flags MANDATORY_ON_CREATE | CREATE_AND_SET
     * @objects SAI_OBJECT_TYPE_PORT, SAI_OBJECT_TYPE_LAG
     * @condition SAI_MIRROR_SESSION_ATTR_MONITOR_PORTLIST_VALID == false
     */
    SAI_MIRROR_SESSION_ATTR_MONITOR_PORT,
```
https://github.com/opencomputeproject/SAI/blob/master/inc/saimirror.h

```
    /**
     * @brief Enable/Disable Mirror session
     *
     * Enable ingress mirroring by assigning list of mirror session object id
     * as attribute value, disable ingress mirroring by assigning object_count
     * as 0 in objlist.
     *
     * @type sai_object_list_t
     * @flags CREATE_AND_SET
     * @objects SAI_OBJECT_TYPE_MIRROR_SESSION
     * @default empty
     */
    SAI_PORT_ATTR_INGRESS_MIRROR_SESSION,

    /**
     * @brief Enable/Disable Mirror session
     *
     * Enable egress mirroring by assigning list of mirror session object id as
     * attribute value Disable egress mirroring by assigning object_count as 0
     * in objlist.
     *
     * @type sai_object_list_t
     * @flags CREATE_AND_SET
     * @objects SAI_OBJECT_TYPE_MIRROR_SESSION
     * @default empty
     */
    SAI_PORT_ATTR_EGRESS_MIRROR_SESSION,
```
### 3.5.2 Sampled Port Mirroring SAI APIs
Sampled port mirroring leverages the SAI SamplePacket object to enable per-port hardware-based sampling with optional truncation. The ingress pair (INGRESS_SAMPLEPACKET_ENABLE + INGRESS_SAMPLE_MIRROR_SESSION) carries an `rx` binding; the egress pair (EGRESS_SAMPLEPACKET_ENABLE + EGRESS_SAMPLE_MIRROR_SESSION) carries a `tx` binding. CLI `both` creates two entries. The export session's SAI object carries export configuration, while the SamplePacket object carries sampling and truncation settings.

#### SamplePacket Attributes

More details about the [SamplePacket SAI API](https://github.com/opencomputeproject/SAI/blob/master/inc/saisamplepacket.h).

```
    /**
      * @brief Sampling rate: 1 out of every N packets is sampled.
      *
      * @type sai_uint32_t
      * @flags MANDATORY_ON_CREATE | CREATE_AND_SET
      */
     SAI_SAMPLEPACKET_ATTR_SAMPLE_RATE,
 
     /**
      * @brief SamplePacket type.
      * MIRROR_SESSION type directs sampled packets to a mirror session (hardware path).
      * SLOW_PATH type directs sampled packets to CPU (used by sFlow).
      *
      * @type sai_samplepacket_type_t
      * @flags CREATE_ONLY
      * @default SAI_SAMPLEPACKET_TYPE_SLOW_PATH
      */
     SAI_SAMPLEPACKET_ATTR_TYPE,
 
     /**
      * @brief Enable truncation on sampled packets.
      *
      * @type bool
      * @flags CREATE_AND_SET
      * @default false
      */
     SAI_SAMPLEPACKET_ATTR_TRUNCATE_ENABLE,
 
     /**
      * @brief Truncation size in bytes. Only valid when TRUNCATE_ENABLE is true.
      *
      * @type sai_uint32_t
      * @flags CREATE_AND_SET
      * @validonly SAI_SAMPLEPACKET_ATTR_TRUNCATE_ENABLE == true
      * @default 0
      */
     SAI_SAMPLEPACKET_ATTR_TRUNCATE_SIZE,
```

#### Port Attributes for Sampled Mirroring

More details about the [Port SAI API](https://github.com/opencomputeproject/SAI/blob/master/inc/saiport.h)

```
    /**
      * @brief Enable/Disable SamplePacket session on port.
      *
      * Enable ingress sampling by assigning samplepacket object id.
      * Disable ingress sampling by assigning SAI_NULL_OBJECT_ID.
      *
      * @type sai_object_id_t
      * @flags CREATE_AND_SET
      * @objects SAI_OBJECT_TYPE_SAMPLEPACKET
      * @allownull true
      * @default SAI_NULL_OBJECT_ID
      */
     SAI_PORT_ATTR_INGRESS_SAMPLEPACKET_ENABLE,
 
    /**
      * @brief Enable/Disable sample ingress mirroring.
      *
      * Enable sample ingress mirroring by assigning list of mirror object ids.
      * Disable sample ingress mirroring by assigning object_count as 0.
      *
      * @type sai_object_list_t
      * @flags CREATE_AND_SET
      * @objects SAI_OBJECT_TYPE_MIRROR_SESSION
      * @default empty
      */
     SAI_PORT_ATTR_INGRESS_SAMPLE_MIRROR_SESSION,

    /**
      * @brief Enable/Disable SamplePacket session on port for egress.
      *
      * Enable egress sampling by assigning samplepacket object id.
      * Disable egress sampling by assigning SAI_NULL_OBJECT_ID.
      *
      * @type sai_object_id_t
      * @flags CREATE_AND_SET
      * @objects SAI_OBJECT_TYPE_SAMPLEPACKET
      * @allownull true
      * @default SAI_NULL_OBJECT_ID
      */
     SAI_PORT_ATTR_EGRESS_SAMPLEPACKET_ENABLE,

    /**
      * @brief Enable/Disable sample egress mirroring.
      *
      * Enable sample egress mirroring by assigning list of mirror object ids.
      * Disable sample egress mirroring by assigning object_count as 0.
      *
      * @type sai_object_list_t
      * @flags CREATE_AND_SET
      * @objects SAI_OBJECT_TYPE_MIRROR_SESSION
      * @default empty
      */
     SAI_PORT_ATTR_EGRESS_SAMPLE_MIRROR_SESSION,
```

#### SAI API Call Sequence

**Activate a sampled source binding:**
 
 1. Resolve the referenced export session and wait until it is active and its ERSPAN mirror SAI object is available.
 2. `sai_samplepacket_api->create_samplepacket()` — Create a SamplePacket object for the binding with `SAMPLE_RATE`, `TYPE=SAI_SAMPLEPACKET_TYPE_MIRROR_SESSION`, and optionally `TRUNCATE_ENABLE` and `TRUNCATE_SIZE`. The implementation relies on the default SAI `EXCLUSIVE` mode.
 3. `sai_port_api->set_port_attribute(...)` — Attach the SamplePacket object to the source port using `INGRESS_SAMPLEPACKET_ENABLE` for `rx` or `EGRESS_SAMPLEPACKET_ENABLE` for `tx`.
 4. `sai_port_api->set_port_attribute(...)` — Attach the referenced mirror session using `INGRESS_SAMPLE_MIRROR_SESSION` for `rx` or `EGRESS_SAMPLE_MIRROR_SESSION` for `tx`.

For a PortChannel binding, the port-attribute operations apply to its physical member ports.

**Disable or remove a sampled binding:**

Disabling retains the binding configuration with `admin_state=down`; removal deletes it. Both use the following resource cleanup sequence.
 
 1. `sai_port_api->set_port_attribute(...)` — Clear the binding's directional sampled-mirror attachment by setting the mirror-session list to empty.
 2. `sai_port_api->set_port_attribute(...)` — Clear the corresponding SamplePacket attachment by setting its OID to `SAI_NULL_OBJECT_ID`.
 3. `sai_samplepacket_api->remove_samplepacket()` — Remove the binding's SamplePacket object after all its port attachments have been successfully cleared.
 4. Release the binding's reference to the export session. The `MIRROR_SESSION` configuration remains; export-session deletion is a separate operation and must respect remaining sampled and ACL references.

**SAI Header References:**
- saisamplepacket.h: https://github.com/opencomputeproject/SAI/blob/master/inc/saisamplepacket.h
- saimirror.h: https://github.com/opencomputeproject/SAI/blob/master/inc/saimirror.h
- saiport.h: https://github.com/opencomputeproject/SAI/blob/master/inc/saiport.h

## 3.6 CLI
### 3.6.1 Data Models

SONiC Yang model  and OpenConfig extension models will be introduced for this feature.

## openconfig-mirror-ext
```diff
  +--rw mirror
     +--rw config
     +--ro state
     +--rw sessions
        +--rw session* [name]
           +--rw name      -> ../config/name
           +--rw config
           |  +--rw name?        string
           |  +--rw dst-port?    oc-if:base-interface-ref
           |  +--rw src-port?    oc-if:base-interface-ref
           |  +--rw direction?   mirror-session-direction
           |  +--rw src-ip?      oc-inet:ip-address
           |  +--rw dst-ip?      oc-inet:ip-address
           |  +--rw dscp?        uint8
           |  +--rw gre-type?    string
           |  +--rw ttl?         uint8
           |  +--rw queue?       uint8
           +--ro state
              +--ro name?           string
              +--ro dst-port?       oc-if:base-interface-ref
              +--ro src-port?       oc-if:base-interface-ref
              +--ro direction?      mirror-session-direction
              +--ro src-ip?         oc-inet:ip-address
              +--ro dst-ip?         oc-inet:ip-address
              +--ro dscp?           uint8
              +--ro gre-type?       string
              +--ro ttl?            uint8
              +--ro queue?          uint8
              +--ro status?         string
              +--ro monitor-port?   oc-if:base-interface-ref
              +--ro dst-mac?        oc-yang:mac-address
              +--ro route-prefix?   oc-inet:ip-address
              +--ro vlan-id?        uint16
              +--ro next-hop-ip?    oc-inet:ip-address

```
| Prefix |     Module Name    |
|:---:|:-----------:|
| oc-mirror-ext | openconfig-mirror-ext  |
| oc-ext | openconfig-extensions  |
| oc-yang | openconfig-yang-types  |
| oc-inet | openconfig-inet-types  |
| oc-if | openconfig-interfaces  |

## sonic-mirror-session
```diff
  +--rw sonic-mirror-session
     +--rw MIRROR_SESSION
     |  +--rw MIRROR_SESSION_LIST* [name]
     |     +--rw name         string
     |     +--rw src_ip?      inet:ipv4-address
     |     +--rw dst_ip?      inet:ipv4-address
     |     +--rw gre_type?    string
     |     +--rw dscp?        uint8
     |     +--rw ttl?         uint8
     |     +--rw queue?       uint8
     |     +--rw dst_port?    union
     |     +--rw src_port?    union
     |     +--rw direction?   enumeration
     +--ro MIRROR_SESSION_TABLE
        +--ro MIRROR_SESSION_TABLE_LIST* [name]
           +--ro name            string
           +--ro status?         string
           +--ro monitor_port?   -> /prt:sonic-port/PORT/PORT_LIST/ifname
           +--ro dst_mac?        yang:mac-address
           +--ro route_prefix?   inet:ipv4-address
           +--ro vlan_id?        -> /svlan:sonic-vlan/VLAN/VLAN_LIST/name
           +--ro next_hop_ip?    inet:ipv4-address

```
#### YANG Model (Sampled Port Mirroring)

`PORT_MIRROR_SAMPLE` is defined alongside `MIRROR_SESSION` in `sonic-mirror-session.yang`. The following tree shows the sampled-binding table:

```text
+--rw sonic-mirror-session
   +--rw PORT_MIRROR_SAMPLE
      +--rw PORT_MIRROR_SAMPLE_LIST* [port direction]
         +--rw port             union (PORT or PORTCHANNEL reference)
         +--rw direction        enumeration (rx, tx)
         +--rw admin_state?     enumeration (up, down; default down)
         +--rw mirror_session   -> /sonic-mirror-session/MIRROR_SESSION/MIRROR_SESSION_LIST/name
         +--rw sample_rate      uint32 (2..max)
         +--rw truncate_size?   uint32 (64..9216)
```

The `port` key is a union of leafrefs to `PORT/PORT_LIST/name` and `PORTCHANNEL/PORTCHANNEL_LIST/name` in their respective YANG modules. YANG validates source-port and mirror-session references, mandatory fields, and value ranges for both enabled and disabled bindings. A mirror session referenced by `PORT_MIRROR_SAMPLE` must have type `ERSPAN`. Each sampled binding specifies its source interface and direction through the `port` and `direction` keys. The referenced `MIRROR_SESSION` entry must not configure `src_port`.

**Configuration exclusivity:** Explicit `SFLOW|global` configuration and `PORT_MIRROR_SAMPLE` entries are mutually exclusive system-wide. GCU/YANG validation rejects any candidate configuration containing both, regardless of port, direction, or admin state. Unsampled SPAN/ERSPAN is not subject to this restriction.

**Runtime mode:** Once `orchagent` selects sFlow or sampled ERSPAN, it keeps that mode for the lifetime of the process. Even after the old configuration and its hardware resources have been removed, switching to the other mode requires an `orchagent` restart.

### 3.6.2 Configuration Commands

**Unsampled ERSPAN:**

```text
config mirror_session erspan add <session_name> \
    <src_ip> <dst_ip> <dscp> <ttl> \
    [gre_type] [queue] [src_port] [direction] \
    [--policer <policer_name>]
```

Unsampled mirroring retains the existing source fields. Direction accepts `rx`, `tx`, or `both` and defaults to `both` when source ports are supplied. The command writes a `MIRROR_SESSION` entry; no `PORT_MIRROR_SAMPLE` entry is created.

KLISH CLI Support.

    # SPAN config
    # **switch(config)# [no] mirror-session <session-name>** <br>
    **switch(config-mirror-<session-name>)# [no] destination <dest_ifName> [source <src_ifName> direction <rx/tx/both>]** <br>
    dest_ifName can be port only
    src_ifName can be port/port-channel>

    # ERSPAN config
    **switch(config)# [no] mirror-session <session-name>** <br>
    **switch(config-mirror-<session-name>)# [no] destination erspan src_ip <src_ip> dst_ip <dst_ip> dscp < dscp > ttl < ttl > [ gre < gre >] [queue <queue>] [source <src_ifName> direction <rx/tx>**] [policer <policer>]<br>

#### Sampled Port Mirroring on ERSPAN

Configure sampled ERSPAN by creating an export session and then attaching source ports with their sampling policies.

**1. Create a destination-only ERSPAN export session:**

```text
config mirror_session erspan add <session_name> \
    <src_ip> <dst_ip> <dscp> <ttl> \
    [gre_type] [queue] [--policer <policer_name>]
```

This writes export attributes without `src_port` or an explicitly supplied direction. No source traffic is attached by this command alone.

**2. Add the sampling policy and export reference for each source port:**

```text
config mirror_session sample add <session_name> <src_port> <rx|tx|both> \
    --sample_rate <N> [--truncate_size <bytes>] [--disabled]
```

`src_port` accepts a physical port or PortChannel, or a comma-separated list of source interfaces. `sample add` creates a `PORT_MIRROR_SAMPLE` entry for each source and direction, referencing the export session without modifying it. It explicitly writes `admin_state=up`; `--disabled` writes `down`. Omitted truncation leaves `truncate_size` absent.

For `both`, the CLI creates separate `rx` and `tx` entries with the same policy and session reference. Validate both before any write and reject duplicate keys rather than overwriting them.

**3. Enable or disable existing sampled source bindings in place:**

```text
config mirror_session sample enable <session_name> <src_port> <rx|tx|both>
config mirror_session sample disable <session_name> <src_port> <rx|tx|both>
```

These commands reuse the source-interface and direction parsing of `sample add/remove`, including physical ports, PortChannels, comma-separated source lists, and `both`. Every selected binding must already exist and reference the specified session. For `both`, both directional bindings must exist. Validate all selected bindings before writing; a missing binding or mismatched session reference rejects the request without changing any entries.

`enable` and `disable` update only `admin_state` to `up` and `down`, respectively. The binding and its policy remain unchanged. Both operations are idempotent.

**4. Remove sampled source bindings:**

```text
config mirror_session sample remove <session_name> <src_port> <rx|tx|both>
```

Removal deletes the selected bindings, not the export session. Verify session references before deleting any entries. For `both`, remove all matching directional entries; reject a mismatched reference before any deletion. Report an error if no matching binding exists.

To change `sample_rate`, `truncate_size`, or `mirror_session`, remove and recreate the binding. Delete the export session separately with `config mirror_session remove <session_name>` after removing its sampled and ACL references.

**Switching between sFlow and sampled ERSPAN:**

1. Remove the current mode's configuration. When leaving sampled ERSPAN, remove all `PORT_MIRROR_SAMPLE` bindings, including disabled ones. When leaving sFlow, remove the sFlow configuration, including `SFLOW|global`. Disabling the current mode is not sufficient.
2. Wait for `orchagent` to detach the old mode's sampling resources from the affected ports and remove its SamplePacket objects.
3. Restart `orchagent`.
4. Configure the new mode.

**CLI validation:** Relevant sFlow and sampled-mirroring CLI commands enforce the configuration-exclusivity rule in Section 3.6.1 before writing CONFIG_DB and return a clear error on conflict.

#### HWSFLOW Session Configuration

```text
config mirror_session hwsflow add <session_name> <src_ip> <dst_ip> <dscp> <ttl> --sample_rate <N>
    [--truncate_size <bytes>] [--udp_src_port <port>] [--udp_dst_port <port>]

config mirror_session sample add <session_name> <source-port-list> <rx|tx|both> [--disabled]
config mirror_session sample remove|enable|disable <session_name> <source-port-list> <rx|tx|both>
```

Example:

```text
config mirror_session hwsflow add hws1 10.1.0.32 10.2.0.10 8 64 --sample_rate 4096 --truncate_size 128
config mirror_session sample add hws1 Ethernet0 rx
config mirror_session sample add hws1 PortChannel1 tx
```

- `hwsflow add` fails when `MIRROR_SESSION_HWSFLOW_CAPABLE`, `MIRROR_SESSION_SAMPLE_RATE_CAPABLE` or `MIRROR_SESSION_TRUNCATION_CAPABLE` is "false".
- `sample add` on an HWSFLOW session does not accept `--sample_rate` or `--truncate_size`.

### 3.6.3 Show Commands

The session display shows configured mirror sessions and export status.

    # show mirror-session
    ERSPAN Sessions
    Name       Status   SRC IP    DST IP      GRE    DSCP    TTL  Queue    Policer    Monitor Port    SRC Port    Direction
    ---------  ------   --------  --------  -----  ------  -----  -------  ---------  --------------  ----------  -----------
    everflow0  active   10.1.1.1  12.1.1.1      0      10     10

    SPAN Sessions
    Name    Status    DST Port    SRC Port    Direction    Queue    Policer
    ------  --------  ----------  ----------  -----------  -------  ---------
    sess1   active    Ethernet24  Ethernet32  rx

KLISH show mirror-session is same as above.

#### Sampled Port Mirroring on ERSPAN

`show mirror_session sample` displays the configuration in `PORT_MIRROR_SAMPLE`, with one row per source port and direction. Bindings sharing an export session can have different sampling rates.

```text
# show mirror_session sample
Sampled ERSPAN Bindings
Source Port    Direction    Mirror Session    Admin State      Sample Rate  Truncate Size
-------------  -----------  ----------------  -------------  -------------  ---------------
Ethernet0      rx           sampled_erspan    up                      5000  128
Ethernet0      tx           sampled_erspan    up                      5000  128
Ethernet4      rx           sampled_erspan    down                    1000  Disabled
```

#### HWSFLOW Session Show Output

`show mirror_session` lists HWSFLOW sessions in their own table:

```text
HWSFLOW Sessions
Name    Status    SRC IP     DST IP       DSCP    TTL    UDP SRC Port    UDP DST Port    Sample Rate  Truncate Size    Monitor Port
------  --------  ---------  ---------  ------  -----  --------------  --------------  -------------  ---------------  --------------
hws1    active    10.1.0.32  10.2.0.10       8     64            6343            6343           4096  128              Ethernet8
```

`show mirror_session sample` lists HWSFLOW bindings with the sample rate and the truncate size of their session.

###  3.6.4 Clear Commands
Use the configuration removal commands to delete bindings and sessions; no separate clear command is defined.

### 3.6.5 Debug Commands
Not applicable

### 3.6.6 REST API Support

- Please check all REST API from link @ https://<switch_ip>/ui link. 
- This webserver provides user information about all the REST URLS, REST Data. Return codes. 
- This webserver also provides interactive support to try REST queries.

- Following REST SET and GET APIs will be supported

The following show command display all the mirror sessions that are configured.
```
    # Get all mirror sessions
    # curl -X GET "https://<switch_ip>/restconf/data/sonic-mirror-session:sonic-mirror-session" -H "accept: application/yang-data+json"

    # Create SPAN session
    # curl -X POST "https://<switch_ip>/restconf/data/sonic-mirror-session:sonic-mirror-session" -H "accept: application/yang-data+json" -H "Content-Type: application/yang-data+json" -d "{ \"sonic-mirror-session:MIRROR_SESSION\": { \"MIRROR_SESSION_LIST\": [ { \"name\": \"sess1\", \"dst_port\": \"Ethernet10\", \"src_port\": \"Ethernet8\", \"direction\": \"rx\" } ] }}"

    # Delete all mirror sessions
    # curl -X DELETE "https://<switch_ip>/restconf/data/sonic-mirror-session:sonic-mirror-session" -H "accept: application/yang-data+json"

    # Delete specific mirror session
    # curl -X DELETE "https://<switch_ip>/restconf/data/sonic-mirror-session:sonic-mirror-session/MIRROR_SESSION/MIRROR_SESSION_LIST=mirr3" -H "accept: application/yang-data+json"
```

### 3.6.7 GNMI Support

- Following GNMI set and get commands will be supported.
```
    # Get all mirror sessions
    # gnmi_get -xpath /sonic-mirror-session:sonic-mirror-session -target_addr 127.0.0.1:8080 -insecure

    # Create SPAN session. mirror.json includes json payload same as rest-api above.
    # gnmi_set -update /sonic-mirror-session:sonic-mirror-session/:@./mirror.json -target_addr 127.0.0.1:8080 -insecure

    # Delete all mirror sessions
    # gnmi_set -delete /sonic-mirror-session:sonic-mirror-session -target_addr 127.0.0.1:8080 -insecure

    # Delete specific mirror session
    # gnmi_set -delete /sonic-mirror-session:sonic-mirror-session/MIRROR_SESSION/MIRROR_SESSION_LIST[name=Mirror1] -target_addr 127.0.0.1:8080 -insecure
```


# 4 Flow Diagrams

The following diagram shows export creation and sampled-binding activation, disable, and removal after configuration validation. Invalid candidate configurations are rejected before CONFIG_DB writes. CLI `both` operates on two directional entries.

An HWSFLOW session follows the same flow. MirrorOrch creates the SAI mirror session with type `SAI_MIRROR_SESSION_TYPE_SFLOW`, and each binding takes its sampling policy from the session.

```mermaid
sequenceDiagram
     autonumber
     box Redis
         participant config_db as CONFIG_DB
         participant state_db as STATE_DB
     end
     box SWSS container
         participant mirror_orch as MirrorOrch
     end
     box SYNCD container
         participant syncd as Syncd
     end
     participant asic as ASIC
     Note over config_db,asic: === Create Export Session ===
     config_db ->> mirror_orch: SET MIRROR_SESSION
     mirror_orch ->> mirror_orch: Resolve export destination
     opt Export destination ready
         mirror_orch ->> syncd: Create ERSPAN mirror session
         syncd ->> asic: Program export session
     end
     Note over config_db,asic: === Activate Sampled Binding ===
     config_db ->> mirror_orch: SET PORT_MIRROR_SAMPLE with admin_state=up<br/>Create or enable existing binding
     mirror_orch ->> mirror_orch: Check capabilities via SwitchOrch
     alt Dependencies ready, supported, and resources available
         mirror_orch ->> mirror_orch: Acquire export reference
         mirror_orch ->> syncd: Create SamplePacket<br/>Rate and optional truncation
         Note over mirror_orch,syncd: rx → ingress attribute pair<br/>tx → egress attribute pair
         mirror_orch ->> syncd: Attach SamplePacket and mirror session<br/>to source port/direction
         syncd ->> asic: Program sampled attachment
     else Sampled mirroring or truncation not supported
         mirror_orch ->> mirror_orch: Log error and leave inactive
     else Dependencies pending or conflicting resources still owned
         mirror_orch ->> mirror_orch: Wait and retry<br/>Do not overwrite attachments
     end
     Note over config_db,asic: === Disable or Remove Binding ===
     alt Disable existing binding
         config_db ->> mirror_orch: SET admin_state=down on PORT_MIRROR_SAMPLE
         Note over config_db,mirror_orch: Retain binding configuration and policy
     else Remove binding
         config_db ->> mirror_orch: DEL PORT_MIRROR_SAMPLE
     end
     mirror_orch ->> syncd: Clear owned sampled-mirror attachment
     syncd ->> asic: Clear sampled-mirror port attribute
     mirror_orch ->> syncd: Clear SamplePacket attachment
     syncd ->> asic: Clear SamplePacket port attribute
     opt SamplePacket no longer referenced
         mirror_orch ->> syncd: Remove SamplePacket
         syncd ->> asic: Delete SamplePacket object
     end
     mirror_orch ->> mirror_orch: Release export reference<br/>Keep export configuration
```

# 5 Error Handling

## 5.1 Basic Error Handling

- show mirror_session command will display any errors during session configuration and current status of session.
- Internal processing errors within SwSS will be logged in syslog with ERROR level
- SAI interaction errors will be logged in syslog

## 5.2 Enhanced Mirror Capability Error Handling

### 5.2.1 Capability Validation Errors

The enhanced error handling system provides comprehensive validation and user-friendly error messages for mirror capability issues:

#### CLI Level Validation
- **Early Detection**: Capability validation occurs before configuration attempts
- **User-Friendly Messages**: Clear error messages indicating unsupported directions
- **Example Error Messages**:
  ```
  Error: Port mirror direction 'rx' is not supported by the ASIC
  Error: Port mirror direction 'tx' is not supported by the ASIC
  Error: Port mirror direction 'both' is not supported by the ASIC
  ```

#### OrchAgent Level Validation
- **Runtime Validation**: MirrorOrch validates capabilities before SAI operations
- **Detailed Logging**: Comprehensive error logging for debugging
- **Graceful Degradation**: System continues to function with unsupported features disabled

### 5.2.2 Error Handling Flow

The error handling follows a two-stage validation process:

**Stage 1: CLI Validation**
1. **Configuration Attempt**: User attempts to configure mirror session
2. **CLI Validation**: Early validation checks are performed
3. **Capability Check**: System queries STATE_DB for mirror capabilities
4. **Decision Point**:
   - If supported: Proceed to OrchAgent
   - If not supported: Return error message to user

**Stage 2: OrchAgent Validation**
1. **OrchAgent Validation**: Runtime validation before SAI operations
2. **Final Decision Point**:
   - If supported: Configure SAI attributes
   - If not supported: Log error and skip operation

### 5.2.3 Error Recovery and Status Reporting

- **Error Prevention**: CLI validation prevents invalid configurations from being applied
- **Status Reporting**: Clear status reporting in show commands
- **Logging**: Comprehensive logging for troubleshooting and monitoring
- **Graceful Rejection**: System rejects unsupported configurations with clear error messages

### 5.2.4 SamplePacket Conflict Detection

Sampled port mirroring and sFlow share sampling resources. The configuration exclusion is defined in Section 3.6.1. Runtime conflict detection remains symmetric: a request must not overwrite another feature's binding, and activation must wait for successful cleanup of conflicting resources.

### 5.2.5 Backward Compatibility

- **Legacy Support**: Unsampled configurations remain unchanged.
- **Graceful Migration**: New capability checks don't break existing functionality
- **Default Behavior**: When capability detection fails, system assumes full support for backward compatibility

# 6 Serviceability and Debug

# 7 Warm Boot Support
The mirroring configurations be retained across warmboot so that source traffic gets mirrored properly to destination port.

Warmboot/fastboot support is not required in Sampled Port Mirroring.

# 8 Scalability

Max mirror sessions supported are silicon specific. 

###### Table 3: Scaling limits
|Name                      |   Scaling value    |
|--------------------------|--------------------|
| Max mirror sessions      | silicon specific   |

# 8.1 Backward Compatibility

## 8.1.1 Mirror Capability Feature Compatibility

The mirror capability discovery and validation feature is designed to be fully backward compatible:

### 8.1.2 Existing Configurations
- **Legacy Support**: Unsampled mirror configurations continue to use the existing table and source-binding model.
- **Graceful Migration**: New capability checks are additive and don't interfere with existing functionality

### 8.1.3 Capability Detection Fallback
- **Default Behavior**: When capability detection fails, the system assumes full support for backward compatibility
- **Error Handling**: If STATE_DB is unavailable or capability queries fail, the system continues to function
- **Logging**: Capability detection failures are logged but don't prevent normal operation

### 8.1.4 CLI Compatibility
Unsampled mirroring commands retain their syntax. The sampled workflow is defined in Section 3.6.2.

### 8.1.5 OrchAgent Compatibility
- **Runtime Validation**: New capability validation is performed at runtime without affecting existing sessions
- **Graceful Degradation**: Unsupported operations are logged but don't crash the system
- **State Preservation**: Existing mirror sessions continue to function regardless of capability status

# 9 Unit Test

## 9.1 CLI Test Cases

This feature comes with a full set of virtual switch tests in SWSS.
| S.No | Test case synopsis                                                                                                                      |
|------|-----------------------------------------------------------------------------------------------------------------------------------------|
|  1   | Verify that session with only destination port can be created.                                                                          |
|  2   | Verify that session becomes active with single source, destination, direction.                                                          |
|  3   | Verify that session becomes active with multiple source ports.                                                                          |
|  4   | Verify that session becomes active with policer and destination port.                                                                   |
|  5   | Verify that session becomes active with source, destination, policer , queue config.                                                    |
|  6   | Verify that session becomes active with multiple source, different policer config.                                                      |
|  7   | Verify that session becomes active with LAG as source port.                                                                             |
|  8   | Verify that mirror config on LAG ports gets deleted when member port is deleted from LAG.                                                            |
|  9   | Verify that session can be created with multiple source ports and LAG ports.                                                            |
| 10   | Verify that ERSPAN session can be created with source ports.                                                                            |
| 11   | Verify that ERSPAN session becomes active when next hop is reachable and source port will be configured with mirror config.             |
| 12   | Verify that ERSPAN session with next hop on VLAN and source port will be configured with mirror config.                                 |
| 13   | Verify that ERSPAN session with next hop on LAG and source ports will be configured with mirror config.                                 |
| 14   | Verify that ERSPAN session with next hop on LAG and source port as LAG.                                                                 |
| 15   | Verify that mirror config on source LAG gets deleted when destination IP is not reachable.                                              |
| 16   | Verify that mirror config on source LAG gets deleted when destination IP on LAG becomes not reachable.                                  |
| 17   | Verify that ERSPAN mirror config on source LAG gets deleted when port is removed from portchannel                                       |
| 18   | Verify that rx/tx/both directions in SPAN mirror session.                                                                               |
| 19   | Verify that rx/tx/both directions in ERSPAN mirror session.                                                                             |


Sample virtual switch test outputs captured below.

```
platform linux2 -- Python 2.7.13, pytest-4.6.2, py-1.8.1, pluggy-0.13.1 -- /usr/bin/python
cachedir: .pytest_cache
rootdir: /home/brcm/tests
collected 12 items

test_mirror_port_erspan.py::TestMirror::test_PortMirrorERSpanAddRemove PASSED                                                                                                                                                          [  8%]
test_mirror_port_erspan.py::TestMirror::test_PortMirrorToVlanAddRemove PASSED                                                                                                                                                          [ 16%]
test_mirror_port_erspan.py::TestMirror::test_PortMirrorToLagAddRemove PASSED                                                                                                                                                           [ 25%]
test_mirror_port_erspan.py::TestMirror::test_PortMirrorDestMoveVlan PASSED                                                                                                                                                             [ 33%]
test_mirror_port_erspan.py::TestMirror::test_PortMirrorDestMoveLag PASSED                                                                                                                                                              [ 41%]
test_mirror_port_erspan.py::TestMirror::test_LAGMirrorToERSPANLagAddRemove PASSED                                                                                                                                                      [ 50%]
test_mirror_port_span.py::TestMirror::test_PortMirrorAddRemove PASSED                                                                                                                                                                  [ 58%]
test_mirror_port_span.py::TestMirror::test_PortMirrorMultiSpanAddRemove PASSED                                                                                                                                                         [ 66%]
test_mirror_port_span.py::TestMirror::test_PortMirrorPolicerAddRemove PASSED                                                                                                                                                           [ 75%]
test_mirror_port_span.py::TestMirror::test_PortMirrorPolicerMultiAddRemove PASSED                                                                                                                                                      [ 83%]
test_mirror_port_span.py::TestMirror::test_PortMirrorPolicerWithAcl PASSED                                                                                                                                                             [ 91%]
test_mirror_port_span.py::TestMirror::test_LAGMirorrSpanAddRemove PASSED                                                                                                                                                               [100%]
```

## 9.2 Mirror Capability Test Cases

### 9.2.1 CLI Capability Validation Tests

The following test cases validate the mirror capability discovery and validation functionality:

| S.No | Test Case Synopsis |
|------|-------------------|
| 20 | Verify that capability checking fails when direction is not supported |
| 21 | Verify that CLI returns appropriate error messages for unsupported directions |
| 22 | Verify that CLI allows configuration when capabilities are supported |

### 9.2.2 Swss Mock Tests

| S.No | Test Case Synopsis |
|------|-------------------|
| 25 | Verify that capability checking fails when direction is not supported |
| 26 | Verify that the mirror capability is inserted into the STATE_DB |

## 9.3 Sampled Port Mirroring Test Cases

### 9.3.1 Swss Virtual Switch Tests

| S.No | Test Case Synopsis |
|------|-------------------|
| 27 | Verify enabled PORT_MIRROR_SAMPLE creation and removal, including SamplePacket and export-reference lifecycle |
| 28 | Verify that truncation attributes (TRUNCATE_ENABLE, TRUNCATE_SIZE) are set on the SamplePacket when truncate_size > 0 |
| 29 | Verify unsampled MIRROR_SESSION source bindings without sampling entries create no SamplePacket |
| 30 | Verify two ports with different rates share an export OID and use distinct compatible SamplePacket profiles |
| 31 | Verify that the sampled-mirror capabilities are published to STATE_DB (SWITCH_CAPABILITY) |
| 32 | Verify TX direction: SamplePacket bound via EGRESS_SAMPLEPACKET_ENABLE + EGRESS_SAMPLE_MIRROR_SESSION, with no active ingress binding |
| 33 | Verify sample_rate=1 is rejected, including when truncate_size is configured, and sample_rate=2 is accepted as the minimum valid value |
| 34 | Verify that removing a sampled binding clears only its source-port/direction attributes |
| 35 | Verify multiple source ports: each configured port is programmed with the sampled-mirror attributes |
| 36 | Verify CLI both produces RX and TX attachments; equal-policy profile reuse preserves independent sampling |
| 37 | Verify binding remove/add changes policy without disrupting other users of the shared export session |
| 38 | Verify in-place down/up/down transitions preserve the binding configuration and policy, activate/clean up sampled attachments, and leave the shared export and other bindings unaffected; repeated enable/disable is idempotent |
| 39 | Verify bypassed validation cannot overwrite conflicting sFlow resources; cleanup failure blocks activation |
| 40 | Verify a PortChannel binding remains a logical CONFIG_DB entry, programs its physical members, follows member additions/removals, and does not overwrite overlapping direct member-port bindings |
| 41 | Verify that a binding whose export destination is unresolved has no active sampled source attachment |
| 42 | Verify route withdraw/reactivate: the session deactivates when the route is withdrawn and reactivates when it returns |

### 9.3.2 System Tests

| S.No | Test Case Synopsis |
|------|-------------------|
| 43 | Verify destination-only export creation followed by sample add with --sample_rate and optional --truncate_size |
| 44 | Verify sample add defaults to up, --disabled stores down, enable/disable updates only admin_state on existing matching bindings, duplicate add is rejected, and remove preserves the export session |
| 45 | Verify that mirrored traffic rate matches expected sampling ratio (1:N) |
| 46 | Verify that mirrored packets are truncated to configured size |
| 47 | Verify that a sampled mirror session is rejected when the platform does not support sampled mirroring or truncation |

Additional configuration tests cover new-table field/reference validation, CLI `both` prevalidation, and rejection of explicit `SFLOW|global` plus sampled-binding entries in either configuration order, including disabled entries. A rejected request must leave CONFIG_DB unchanged.

## 9.4 HWSFLOW Session Test Cases

| S.No | Test Case Synopsis |
|------|-------------------|
| 1 | Swss mock: the mirror session gets the sample rate and the truncate size; the SamplePacket gets the same sample rate and truncate size, and no truncation if `SAMPLEPACKET_TRUNCATION_CAPABLE` is "false" |
| 2 | Swss mock: a PortChannel binding uses the LAG object when capable and the member ports otherwise; a binding on a member port is not programmed where the LAG is sampled |
| 3 | Swss mock: an HWSFLOW session is rejected without one of its three capabilities, without `sample_rate`, or with an ERSPAN-only field; without `truncate_size` it truncates at 128 bytes |
| 4 | Swss mock: a binding takes its sample rate from the session; a binding with its own rate is not programmed |
| 5 | YANG and CLI: field rules of the session and the binding. CLI: an HWSFLOW binding and `SFLOW|global` are rejected in both orders; an HWSFLOW session without bindings is accepted with `SFLOW|global` |
| 6 | System: the collector receives sFlow version 5 datagrams with the session's agent address, UDP ports and sample rate; the sample count matches the rate; the sampled header has the truncate size |
| 7 | System: two sessions with different rates, one port each; each port samples at the rate of its session |
| 8 | System: a PortChannel source; packets received on each member are sampled at the session rate |
| 9 | System: a disabled or removed binding stops sampling and the other bindings of the session continue; an enabled binding samples again |

# Appendix A: Problem Statement

In large-scale AI clusters, network traffic monitoring is critical for debugging backend issues, optimizing job scheduling, and analyzing traffic patterns. Operators need visibility into metrics such as RDMA operation distribution, congestion hotspots, and per-job traffic behavior across thousands of switches.

Current SONiC ERSPAN port mirroring mirrors every packet in full on the monitored port(s). At high line rates (e.g., 51 Tbps for a 64x800G switch), this creates several problems:

- Exceed monitor port bandwidth: Mirroring at full rate with ERSPAN encapsulation overhead causes mirror packet loss

- Overwhelm the collector: The collector cannot process full line-rate mirrored traffic from thousands of switches

- Waste bandwidth and storage: Full packet payloads are unnecessary when header-level statistical sampling is sufficient for monitoring

Sampled port mirroring solves this by only mirroring 1 out of every N packets, providing statistical visibility while keeping bandwidth consumption manageable. Packet truncation further reduces mirror bandwidth by discarding payload beyond the header bytes needed for analysis.

# Appendix B: Bandwidth Estimation

The following table shows the mirror bandwidth estimation for a 51T switch (64x800G ports) with an average packet size of 3.7KB at 100% line rate:

| Metric | Value |
|---|---|
| Total ingress throughput | ~1.72G pps |
| After 1:50,000 sampling | ~34,400 pps |
| Mirror BW without truncation | ~1.03 Gbps per switch |
| Mirror BW with 128B truncation (+ 60B encap overhead) | ~51 Mbps per switch |

Truncation reduces mirror bandwidth by approximately 95%, making it feasible to collect sampled traffic from thousands of switches simultaneously.
