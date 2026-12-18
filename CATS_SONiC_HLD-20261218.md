# High-Level Design: Introducing Computing-Aware Traffic Steering (CATS) into SONiC

## Table of Contents

- [1. Revision History](#1-revision-history)
- [2. Scope](#2-scope)
- [3. Definitions and Abbreviations](#3-definitions-and-abbreviations)
- [4. Overview](#4-overview)
- [5. Requirements](#5-requirements)
- [6. Architecture Design](#6-architecture-design)
- [7. Detailed High-Level Design](#7-detailed-high-level-design)
- [8. Phased Delivery and PR Plan](#8-phased-delivery-and-pr-plan)
- [9. Test Plan](#9-test-plan)
- [10. References](#10-references)

---

## 1. Revision History

| Version | Date | Author | Description |
|---------|------|--------|-------------|
| 0.1 | 2026-12 | Kehan Yao (China Mobile) | Initial draft for discussion in the SONiC Routing Working Group |

> **Status:** Draft / initial proposal. Items marked *(proposal)* or *(to be discussed)* are preliminary and must be aligned with SONiC community feedback and with ongoing work in the IETF CATS WG.

---

## 2. Scope

This document describes how to implement **Computing-Aware Traffic Steering (CATS)** in SONiC. It covers:

- The software components, database model, configuration and CLI required for a SONiC device to act as a **CATS-Forwarder (Ingress / Egress)**, **C-PS (CATS Path Selector)**, **C-SMA (Service Metric Agent)**, **C-NMA (Network Metric Agent)** and **C-TC (Traffic Classifier)** as defined by the CATS framework (RFC 10053).
- The **distributed model**, in which CATS metrics are distributed over **BGP**, and **SRv6** is used as the forwarding tunnel.
- Attachment points for the **centralized** and **hybrid** models, where an external controller supplies selection results via **gNMI** into **CONFIG_DB** (such as CATS_SELECTION) to drive **SRv6** forwarding.
- A three-phase delivery plan:

  - **Phase 1** (CATS metric collection, aggregation and normalization, and BGP distribution via `cats-agent` and FRR extensions)
  - **Phase 2** (joint-metric C-PS path selection and SRv6 forwarding programming reusing existing route/SRv6 tables, plus centralized `CATS_SELECTION` attachment)
  - **Phase 3** (flow-level steering with instance affinity, telemetry/OAM, IETF-aligned YANG modeling, and SAI capability evaluation).

**Out of scope:**

- Internals of compute-side metric collection (for example vendor GPU/NPU telemetry). This document defines only the northbound/southbound integration and configuration interfaces (for example CATS_METRIC_SOURCE and profile inputs).
- Deployment, orchestration and scaling of service instances (handled by the cloud platform / Kubernetes).
- Definition of new SAI attributes (explicitly not required in Phases 1-2; Phase 3 only evaluates whether existing SAI/ASIC capabilities (such as ACL redirect to an SRv6 next-hop) are sufficient before considering any SAI extension proposal.).
- Final IETF standardization of protocol encodings and code points. The BGP encoding in this HLD is a **provisional** scheme behind a replaceable codec abstraction and is subject to change as IETF CATS specifications evolve.

---

## 3. Definitions and Abbreviations

| Term | Description |
|------|-------------|
| CATS | Computing-Aware Traffic Steering |
| CS-ID | CATS Service ID: the service identifier clients connect to (for example the service IP prefix `112.53.124.108/32`) |
| CSCI / CATS Service Contact Instance | A concrete instance serving the service at some site |
| CATS-Forwarder | A forwarding node with CATS capability, either Ingress or Egress |
| C-PS | CATS Path Selector: selects the best instance/path from candidates using network and computing metrics |
| C-SMA | CATS Service Metric Agent: collects service/compute metrics |
| C-NMA | CATS Network Metric Agent: collects network metrics |
| C-TC | CATS Traffic Classifier at the Ingress |
| Level 0 / Level 1 / Level 2 | Metric levels: raw metrics / metrics combined by category / one normalized metric (see draft-ietf-cats-metric-definition-16) |
| SRv6 | Segment Routing over IPv6 |
| SID | Segment Identifier |
| End.DX4 / End.DX6 / End.DT4 / End.DT6 | SRv6 endpoint behaviors (decapsulate and cross-connect to an IPv4/IPv6 next hop / decapsulate and perform an IPv4/IPv6 table lookup) |
| FPM | Forwarding Plane Manager, the interface between zebra and fpmsyncd |
| NHG | Next Hop Group |
| ECMP | Equal-Cost Multi-Path |
| DCA / DCI | Data Center Access network / Data Center Interconnect |

---

## 4. Overview

### 4.1 Background

CATS is a traffic engineering approach that considers both **computing** and **network** metrics in order to select the service instance that can respond best *right now*. Its main features are:

| Features  | Description |
|-----------|-------------|
| Joint awareness | Decide on computing and network state together, not on the shortest path alone |
| Faster response | Pick the service instance that can answer best right now |
| Balanced resources | Keep some sites from overloading while others sit idle |
| Built on routing | Steer inside the network; clients need no knowledge of CATS-Forwarders |

Typical scenarios (RFC 10054) include AI inference in Data Center Access (DCA) networks, where compute processing, (e.g., GPU/NPU load and queuing), strongly shapes first-token latency, as well as multi-site Data Center Interconnect (DCI) and CDN/edge service delivery where server or site load becomes heavily skewed. In SONiC deployments across data-center access, aggregation, and edge/gateway fabrics, these scenarios share the same traits: a single service identifier (CS-ID) maps to multiple dynamic instances whose compute capacity shifts over time, making static shortest-path or ECMP forwarding suboptimal.
Because SONiC sits directly on the traffic path and already provides BGP, SRv6, and SAI building blocks, it can steer traffic using joint compute-network awareness without requiring changes to clients or applications.

IETF CATS WG status (as of December 2026; check the datatracker for the latest revisions):

| Area | Document | Status |
|------|----------|--------|
| Use cases and requirements | RFC 10054 | RFC |
| CATS Framework | RFC 10053 | RFC |
| CATS Metrics definition | draft-ietf-cats-metric-definition (-16) | WG Last Call |
| OAM framework | draft-ietf-cats-oam-fw | CATS WG draft |
| Data model | draft-ietf-cats-data-model | CATS WG draft |
| Benchmarking methodology | draft-ietf-bpm-cats | BPM WG draft |
| Protocol extension analysis | draft-yxl-cats-protocols-applicability | Adoption candidate |

### 4.2 Why Bring CATS into SONiC

1. **SONiC is where the traffic is.** It is an open network OS widely deployed in cloud and AI data center fabrics and gateways, placing it along the DCA and DCI traffic paths where CATS operates.
2. **The building blocks exist.** SONiC already provides core building blocks-BGP via FRR, SRv6 support, and SAI-based forwarding-allowing CATS to reuse existing pipelines with targeted extensions rather than starting from scratch.
3. **Open reference code.** A vendor-neutral open-source implementation helps validate drafts, metrics, and data models in practice and feeds implementation experience back to the IETF CATS WG.
4. **Operator value.** Enables compute-aware traffic steering on disaggregated switch hardware and open SONiC software, reducing reliance on single-vendor closed forwarding appliances.

### 4.3 Design Goals
- G1: A SONiC device can operate as a CATS Ingress and/or Egress CATS-Forwarder.
- G2: Collect, aggregate, and normalize local service and network metrics, and distribute them over BGP.
- G3: Implement C-PS logic on the Ingress to select the best candidate from joint metrics and program the matching SRv6 forwarding path.
- G4: Reuse existing SONiC components and pipelines where possible with targeted extensions, avoiding SAI changes in Phases 1-2.
- G5: Support instance affinity in Phase 3 so active flows generally stay on their assigned instance while handling failover and capacity limits gracefully.
- G6: Provide observability and graceful degradation, falling back to network-only routing or configured fallback behavior when metrics are unavailable or invalid.
- G7: Align configuration and operational state models with the IETF CATS data model and provide a YANG model (sonic-cats.yang).

### 4.4 Non-Goals

- Changing default SONiC routing behavior. Prefixes and services without CATS enabled are unaffected.
- Requiring clients or servers to be CATS-aware. Clients only connect to a CS-ID.
- Hardware flow tables in Phases 1-2 (evaluated in Phase 3).
- Building a full external centralized controller or compute orchestrator inside SONiC (covered only via northbound/southbound integration points such as CATS_SELECTION).

### 4.5 Deployment Models

| Model | Where metrics are aggregated and selection is made | Support in this HLD |
|-------|---------------------------------------------------|---------------------|
| **Distributed** | Metrics are distributed over BGP; each Ingress runs C-PS locally | **Primary target** (Phases 1-3) |
| **Centralized** | A controller collects compute/network information, selects, and drives the Ingress | Southbound attachment via CONFIG_DB / gNMI, from Phase 2 |
| **Hybrid** | Some metrics are centralized, some distributed | Supported through the same selection-source switch |

---

## 5. Functional Requirements


| ID | Requirement |
|----|-------------|
| FR-1 | Configure CATS services (CS-ID), roles, local service instances with Egress SID bindings, and Ingress egress/SRv6 tunnel bindings |
| FR-2 | C-SMA: pull or receive Level 0 service/compute metrics from platform telemetry (such as Prometheus) |
| FR-3 | C-NMA: collect Level 0 network metrics from SONiC (such as COUNTERS_DB) and pluggable network metric sources |
| FR-4 | Support level_0-to-level_1-to-level_2 aggregation and normalization using versioned, configurable parameters (score range, normalization method and bounds, aggregation form and weights, comparison direction) delivered via manifest/profile |
| FR-5 | Enforce a default update window (e.g., 10s) with at most one metric update per window per service/instance, and support a delta threshold (min_delta) to suppress minor jitter |
| FR-6 | Carry CATS metrics in BGP (Level 2 by default, Level 1 optional) and retain multiple candidate paths from different Egresses for the same service prefix |
| FR-7 | Ingress C-PS selects the best candidate using valid metrics, comparison direction, switching hysteresis, and optionally local network metrics (composed mode) |
| FR-8 | Steer traffic to the selected Egress using SRv6 encapsulation (SID list and/or VPN/Service SID), with Egress applying End.DX4/End.DX6/End.DT4/End.DT6 toward the target instance |
| FR-9 | Support failure fallback when metrics expire, become invalid, or mismatch profiles: retain last good value within grace/validity, demote/degrade affected candidates, then fall back to network-only routing |
| FR-10 | Support flow-level instance affinity (Phase 3) so existing flows generally remain pinned to their assigned instance while new flows use updated selection (subject to instance reachability, capacity limits, and fallback rules) |
| FR-11 | Provide CLI (config/show/clear), STATE_DB operational state, counters, logs, and telemetry |
| FR-12 | Provide a YANG model (sonic-cats.yang) aligned with the IETF CATS data model as specifications mature |
| FR-13 | Allow an external controller/C-PS (centralized or hybrid model) to supply selection results via gNMI into CONFIG_DB (CATS_SELECTION), with fallback on expiry or unavailability |

---

## 6. Architecture Design

### 6.1 Mapping CATS Roles to SONiC Components

| CATS role | SONiC realization | New / Extend / Reuse |
|-----------|-------------------|----------------------|
| C-SMA | Service metric collector inside the `cats-agent` container | **New** |
| C-NMA | Network metric collector inside the `cats-agent` container | **New** |
| Metric publication | `cats-agent` -> STATE_DB -> `bgpcfgd` (CatsMgr) -> bgpd | **New + Extend** |
| Metric distribution | BGP (FRR bgpd gains a CATS metric attribute) | **Extend** |
| C-PS | Extension of the bgpd best-path decision (Phase 2) | **Extend** |
| C-TC | Phases 1-2: FIB match on the CS-ID prefix. Phase 3: ACL classification (L4 ports, etc.) | Reuse / Extend |
| Ingress encapsulation | srv6orch + SAI SRv6 SID-list next hop | **Reuse** |
| Egress behavior | SRv6 MY_SID (End.DX4/DX6/DT4/DT6) | **Reuse** |
| Flow-level affinity | `catsorch` + aclorch (Phase 3) | **New + Extend** |
| Config / CLI / YANG | CONFIG_DB, sonic-utilities, sonic-yang-models | **New + Extend** |


### 6.2 Overall Software Architecture

The CATS software design spans the management plane, control plane, and data plane across SONiC containers while keeping forwarding-plane changes focused on targeted extensions.

- **Management plane:** CLI, gNMI, and REST write CATS configuration into `CONFIG_DB` (`CATS_*`), while `sonic-cfggen` and `sonic-cats.yang` manage templates and configuration/state schemas.
- **New `cats` container (`cats-agent`):** Runs C-SMA and C-NMA collectors, aggregates and normalizes metrics from Level 0 to Level 1 and/or Level 2, drives the health and fallback state machine, publishes metrics to `STATE_DB`, and hosts the Phase 3 flow manager (`CATS_FLOW_TABLE`).
- **Extended `bgp` container (FRR):** `bgpcfgd` (`CatsMgr`) consumes `STATE_DB` and `CONFIG_DB` updates and configures `bgpd`; `bgpd` handles CATS metric attributes and C-PS path selection with hysteresis; `zebra` is reused to pass selected routes through FPM to `fpmsyncd`; `fpmsyncd` resolves `CATS_EGRESS` bindings to combine the pre-configured SRv6 SID list with the BGP VPN SID, attaches optional marker fields, and writes `APPL_DB` (`ROUTE_TABLE` / `SRV6_SID_LIST_TABLE`).
- **Redis databases & `swss` container:** `CONFIG_DB`, `STATE_DB`, and `APPL_DB` carry `CATS_*` tables alongside standard routing/SRv6 entries. In `swss`, `routeorch`/`nhgorch` and `srv6orch` program SRv6 forwarding in Phases 1-2, while `catsorch` and `aclorch`/`copporch` handle Phase 3 per-flow affinity and punt traps into `ASIC_DB` and `syncd`/SAI.

### 6.2.1 Extended Architecture View

The end-to-end architecture covers the control plane (metric collection, BGP distribution, C-PS selection, route programming), the data plane (C-TC classification, flow table, SRv6 encapsulation), and a multi-site deployment across three Egress sites. In Figure 1 below, `[N]` marks new components, `[E]` marks extended components, `[R]` marks reused components, and `(P3)` marks Phase 3 items.

```text
                +--------------------------------+
                |      External controller       |            +--------------+            +----------------------------+
                |     (centralized / hybrid)     |            |              |            | Site 1: Egress GW1         |
                +--------------------------------+            |              |            | metric 60                  |
                                |                             |              |    BGP     | [N] cats-agent <- compute  |
                                |  gNMI Set: CATS_SELECTION   |              |<-----------| [E] bgp: prefix+SID+metric |
                                |                             |              |            |     MY_SID End.DX4/DX6     |
                                v                             |              |===========>|     -> CDN 1 instance      |
                +--------------------------------+            |              |    SRv6    |        10.20.1.10          |
                |  SONiC INGRESS CATS-Forwarder  |            |              |            +----------------------------+
                |                                |            |              |
                |  control plane:                | BGP UPDATE |              |
                |   [N] cats-agent (C-NMA)       |<-----------|              |
                |   [E] bgp : CATS attr, C-PS    |            |              |            +----------------------------+
                |   [R] zebra                    |            | SRv6 underlay|            | Site 2: Egress GW2         |
                |   [E] fpmsyncd                 |            | (IPv6)       |            | metric 20  <== SELECTED    |
                |   [E] orchagent -> SAI         |            |              |            | [N] cats-agent <- compute  |
                |                                |            | plain SRv6   |<-----------| [E] bgp: prefix+SID+metric |
                |  data plane:                   |            | transit nodes|            |     MY_SID End.DX4/DX6     |
                |   1 C-TC : match CS-ID         |            | (no CATS     |===========>|     -> CDN 2 instance      |
                |   2 flow table (P3)            |            |  needed)     |            |        10.20.2.10          |
                |   3 CATS next hops             |            |              |            +----------------------------+
                |   4 SRv6 encap:                |            |              |
                |       SID list + VPN SID       |            |              |
                |                                | SRv6 data  |              |
+----------+    |                                |===========>|              |            +----------------------------+
|  Client  |    |                                |            |              |            | Site 3: Egress GW3         |
| -> CS-ID |===>|                                |            |              |            | metric 95                  |
|          |    |                                |            |              |            | [N] cats-agent <- compute  |
+----------+    |                                |            |              |<-----------| [E] bgp: prefix+SID+metric |
                |                                |            |              |            |     MY_SID End.DX4/DX6     |
                |                                |            |              |===========>|     -> CDN 3 instance      |
                |                                |            |              |            |        10.20.3.10          |
                |                                |            +--------------+            +----------------------------+
                |                                |
                +--------------------------------+

*Figure 1. End-to-end CATS architecture*

*Note*: In distributed model, `<-----` (dashes) is the BGP control path; `=====>` is the SRv6 data path.

How to read Figure 1:

- Egress side. cats-agent (C-SMA + C-NMA) pulls Level 0 metrics from the compute platform and normalizes them to Level 2. The bgp container advertises the CS-ID prefix with an SRv6 Service SID and the CATS metric (blue dashed lines). MY_SID End.DX4/DX6 delivers decapsulated traffic to the local instance.

- Ingress control plane. bgpcfgd (CatsMgr) feeds local state to bgpd. bgpd keeps one path per Egress for the same prefix, and C-PS picks the best one with hysteresis. The result goes through zebra (reused) to fpmsyncd, which combines any pre-configured CATS_EGRESS SID list with the BGP VPN SID and writes APPL_DB; then orchagent and SAI program the ASIC. In Phases 1-2 this reuses existing route and SRv6 tables.

- Ingress data plane. A client request to the CS-ID is classified (C-TC), optionally matched against the Phase 3 flow table for instance affinity, and encapsulated in SRv6 with the SID list and VPN SID of the selected candidate (thick purple line to Site 2 in the example, where metric 20 wins).

- Centralized / hybrid. An external controller can write CATS_SELECTION into CONFIG_DB through gNMI, replacing or overriding the local C-PS result.

View of the Ingress control-to-data flow (Figure 2)

```text
[1] BGP UPDATE from each Egress  (service prefix + SRv6 Service SID + CATS metric)
        |
        v
 [2] bgpd [E]  keeps one path per Egress; validates profile id, validity, value range
        |                                    ^
        |                                    | local network metric (optional, "composed" mode)
        |                         cats-agent [N] -> STATE_DB -> bgpcfgd (CatsMgr) [E]
        v
 [3] C-PS in bgpd [E]  score -> rank -> hysteresis (switch_threshold, min_hold_time)
        |               output: selected path + ordered candidate list
        |               no valid metric  ==> fallback to standard BGP best path
        v
 [4] zebra [R] --FPM--> fpmsyncd [E] (combine CATS_EGRESS SID list + VPN SID; add markers)
        |                            --> APPL_DB: ROUTE_TABLE / SRV6_SID_LIST_TABLE
        v
 [5] orchagent: routeorch [R] + srv6orch [R] --> ASIC_DB --> syncd / SAI [R] --> ASIC
        |
        |   Phase 3 only:  Flow Manager [N] --> APPL_DB CATS_FLOW_TABLE
        |                  --> catsorch [N] + aclorch/copporch [E] --> per-flow ACL entry
        v
 [6] Forwarding pipeline
        C-TC match CS-ID --> flow table (P3) --> CATS next hops --> SRv6 encap (SID list + VPN SID)
```

*Figure 2. How a CATS metric becomes a forwarding decision on the Ingress.*

### 6.2.2 Change Map on the SONiC Software Architecture

Figure 3 overlays the CATS changes on the standard SONiC container architecture (user space, kernel space, hardware). [N] marks new, [E] marks extend, [R] marks reuse, and (P3) marks Phase 3 items.

```text
[N] NEW     [E] EXTEND existing     [R] REUSE unchanged     (P3) = Phase 3
USER SPACE .........................................................................................................

+- dhcp-relay [R] --+   +- pmon [R] --------+   +- snmp [R] --------+   +- lldp [R] --------+   +- teamd [R] -------+
|  dhcrelay         |   |  fancontrol       |   |  snmpd            |   |  lldpd            |   |  teamd            |
|                   |   |  sensord          |   |  snmp_subagent    |   |  lldpmgrd         |   |  teamsyncd        |
|                   |   |                   |   |                   |   |  lldp_syncd       |   |                   |
+-------------------+   +-------------------+   +-------------------+   +-------------------+   +-------------------+

+- bgp container (FRR) [E] --------------------------+          +- cats container [N] ------------------------------+
|  [E] bgpcfgd    CatsMgr: STATE_DB -> vtysh         |          |  [N] cats-agent   C-SMA/C-NMA, Level 0->Level 2   |
|  [E] bgpd       CATS attr + C-PS (P1/P2)           |-----+----|  [N] metric publisher  -> STATE_DB, 1 upd/window  |
|  [R] zebra      standard ZAPI/FPM route passing    |     |    |  [N] flow manager      first-pkt punt (P3)        |
|  [E] fpmsyncd   SID-list stitching + markers (P2)  |     |    |                                                   |
+----------------------------------------------------+     |    +---------------------------------------------------+
                                                           |
                                                           v
+- swss container [E] -------------------+   +- database container [E] -----+   +- management ----------------------+
|  [R] portsyncd intfsyncd neighsyncd    |   |  [R] redis-server            |   |  [E] CLI: config/show cats        |
|  [E] orchagent                         |<->|  [N] CATS_* tables           |<->|  [E] sonic-cfggen: cats templates |
|        [R] routeorch/nhgorch srv6orch  |   |      CONFIG/STATE/APPL DB    |   |  [N] sonic-cats.yang              |
|        [N] catsorch (P3)               |<->|      (new schema only)       |   +-----------------------------------+
|        [E] aclorch/copporch (P3)       |   |                              |
|  [R] intfmgrd  vlanmgrd                |<->|                              |   +- syncd container [R] -------------+
+----------------------------------------+   +------------------------------+   |  [R] syncd                        |
                                                                                |  [R] sai api  (no change in P1-2) |
                                                                                |  [R] asic sdk                     |
                                                                                +-----------------------------------+
                                                                                                  |
                                                                                                  |
KERNEL SPACE .....................................................................................v.................
+----------------------------------+         +------------------------------+   +-----------------------------------+
|       platform drivers [R]       |         |     network drivers [R]      |   |         asic drivers [R]          |
+----------------------------------+         +------------------------------+   +-----------------------------------+

HARDWARE ...........................................................................................................
+----------------------------------+         +------------------------------+   +-----------------------------------+
|      fan / power / leds [R]      |         |       transceivers [R]       |   |             asic [R]              |
+----------------------------------+         +------------------------------+   +-----------------------------------+

Note: '<->' and the line into the database container are Redis read/write paths;
      snmp, lldp and teamd keep their existing Redis access.
```

*Figure 3. SONiC container architecture with CATS changes.*

Summary of changes by module:

| Layer | Module | Change | Phase | What changes |
|-------|--------|--------|-------|--------------|
| Containers | `cats` container (`cats-agent`, metric publisher) | **NEW** | P1 | C-SMA / C-NMA collection, Level 0 to Level 2 aggregation, health FSM, publication to STATE_DB |
| Containers | `cats` container: flow manager | **NEW** | P3 | First-packet punt handling, flow install and aging |
| Containers | `bgp` container: `bgpcfgd` | EXTEND | P1 | New `CatsMgr` that turns STATE_DB metrics into batched bgpd configuration |
| Containers | `bgp` container: `bgpd` | EXTEND | P1/P2 | CATS metric attribute (P1); C-PS selection with hysteresis on Ingress/both (P2) |
| Containers | `bgp` container: `zebra` | REUSE | P2 | Reuse existing ZAPI/FPM route passing (extended only under the alternative zebra-stitching option) |
| Containers | `bgp` container: `fpmsyncd` | EXTEND | P2 | `CATS_EGRESS` SID-list + BGP VPN SID stitching and optional CATS marker fields when writing `APPL_DB` |
| Containers | `swss`: `orchagent` | EXTEND | P3 | Hosts the Phase 3 sub-orchs below |
| Containers | `swss`: `catsorch` | **NEW** | P3 | Subscribes to `CATS_FLOW_TABLE`, drives per-flow ACL entries |
| Containers | `swss`: `aclorch` / `copporch` | EXTEND | P3 | ACL redirect to SRv6 nexthop, first-packet punt trap group |
| Containers | `swss`: `routeorch` / `nhgorch`, `srv6orch` | REUSE | P1-P3 | Selected path is a regular SRv6 route (`srv6orch` may need minor changes, see 7.9) |
| Containers | `swss`: `portsyncd`, `intfsyncd`, `neighsyncd`, `intfmgrd`, `vlanmgrd` | REUSE | - | None |
| Containers | `database` | EXTEND (schema only) | P1 | New `CATS_*` tables in CONFIG_DB, STATE_DB, APPL_DB; `redis-server` unchanged |
| Containers | `syncd` (`syncd`, `sai api`, `asic sdk`) | REUSE | P1/P2 | No SAI change; Phase 3 evaluates ACL redirect to SRv6 nexthop |
| Containers | `dhcp-relay`, `pmon`, `snmp`, `lldp`, `teamd` | REUSE | - | None |
| Management | `CLI` | EXTEND | P1 | `config cats ...`, `show cats ...`, `sonic-clear cats ...` |
| Management | `sonic-cfggen` | EXTEND | P1 | Templates for the new `cats` feature |
| Management | `sonic-cats.yang` | **NEW** | P1/P3 | CATS configuration model, aligned with the IETF data model in Phase 3 |
| Kernel / hardware | Platform, network and ASIC drivers; fan, transceivers, ASIC | REUSE | - | None |

In short, the change is concentrated in one new container, the bgp container (bgpcfgd, bgpd, and fpmsyncd, while keeping zebra unchanged in Phase 2), and the Phase 3 part of swss. Everything below the SAI boundary is untouched in Phases 1 and 2.

### 6.3 End-to-End Workflow

This follows the four steps of RFC 10053:

1. **Service announcement.** The CS-ID and service instances are configured on the Egress. The Egress advertises the service over BGP using the same service prefix (for example `112.53.124.108/32`), carrying an SRv6 Service SID (VPN SID). Several sites advertise the same service IP.
2. **Metrics distribution.** The Egress `cats-agent` collects and normalizes metrics each window and passes them through STATE_DB and `bgpcfgd` to bgpd, which sends them as a CATS metric in BGP UPDATEs. The Ingress bgpd keeps multiple candidate paths with their metrics for the same prefix.
3. **Service access.** A client sends a request to the CS-ID. The Ingress hits the CATS service prefix in the FIB (C-TC), C-PS picks the best candidate `(SRv6 policy / SID list + VPN SID)`, encapsulates, and forwards to the corresponding Egress. The Egress applies End.DX4 (or similar) and delivers native IP to the instance.
4. **Instance affinity.** A flow stays on the instance it was given. In Phase 3 this is enforced with a flow table; in Phases 1-2 it is best effort through ECMP hashing consistency (see 7.6).
---

## 7. Detailed High-Level Design

### 7.1 The `cats-agent` Container (New)

**Responsibilities:** acts as C-SMA / C-NMA; collects, aggregates, and normalizes metrics; manages the metric lifecycle; publishes to `STATE_DB`; (Phase 3) manages the flow table.

**Internal modules:**

| Module | Description |
|--------|-------------|
| Service Metric Collector (C-SMA) | Pluggable collectors: `prometheus` (HTTP pull / PromQL), `grpc/http push` (platform pushes metrics), `script/file` (local script, useful for validation). Reads `CONFIG_DB` `CATS_METRIC_SOURCE`. |
| Network Metric Collector (C-NMA) | Reads port/queue utilization from `COUNTERS_DB`; optional active probing plugins (subject to network namespace and capability constraints); extensible to NETCONF/IPFIX and other Level 0 network sources. |
| Aggregator / Normalizer | Three steps: spatio-temporal aggregation `V_state = T(v_t, v_s)`; cross-category aggregation `V_cat = M(v_NPU, v_Net, v_Mem, ...)`; normalization `v_norm = N(V_cat)`. Parameters come from `CATS_METRIC_PROFILE`. |
| Health & Fallback FSM | Tracks the metric health of each `(cs-id, csci-id)` (see 7.13). |
| Publisher | Writes results to `STATE_DB` `CATS_LOCAL_METRIC`, subject to "at most one update per window" and the delta threshold. |
| Flow Manager (Phase 3) | Event-driven handling of first-packet punts, flow entry install, and aging (see 7.6), separate from the periodic metric loop. |

**Runtime form:** a new SONiC feature (`FEATURE|cats`, default `disabled`), managed by systemd and supervisord, using standard SONiC container DB connectivity and `sonic-cfggen` templates. Folding it into the `bgp` container is avoided in favor of a separate container to isolate dependencies (such as the Prometheus client) and allow independent upgrades. Interaction with `bgpd` goes through `STATE_DB` and `bgpcfgd`; no sockets are shared. Container resource limits (CPU/memory) and the exact plugin set are configurable at deployment time.

**Main loop (pseudocode):**

```text
every window W (default 10s):
    for each local service S with role=egress:
        for each csci_id in S.cscis:
            raw_0    = collect(S, csci_id)                           # C-SMA / C-NMA
            level_0  = spatio_temporal_agg(raw_0, profile)       # T(v_t, v_s) + validity/expiry
            level_1  = aggregate_by_category(level_0, profile)   # optional V_cat
            level_2  = normalize(level_1 or level_0, profile)    # v_norm
            state    = fsm.update(S, csci_id, level_2)           # ok / stale / degraded / down
            if changed_enough(prev[S, csci_id], level_2, profile.min_delta) or state_changed:
                publish(STATE_DB.CATS_LOCAL_METRIC[S, csci_id], level_2, level_1, state, obs_time, validity)
        # Multi-instance / service-level aggregation and BGP advertisement follow 7.2.4 via bgpcfgd/bgpd
```

### 7.2 Metric Framework

#### 7.2.1 Levels

| Level | Content | Scope |
|-------|---------|-------|
| Level 0 | Raw, multi-source metrics: CPU/GPU/NPU utilization, memory/cache, tokens per second, bandwidth, delay/jitter, storage | **Local only**; not distributed in the protocol |
| Level 1 | Metrics combined by category: Computing / Communication / Service / Composed (for combined or cross-dimension evaluation) | Optionally distributed (finer control) |
| Level 2 | One normalized, unitless score (`level_2_global`) | **Distributed by default** (simplest encoding) |

#### 7.2.2 Core Fields

`Metric_Type`, `Level (0/1/2)`, `Format`, `Length`, `Unit`, `Source`, `Statistics`, `Value`, `Observation_Time`, `Validity_Interval`. When published or carried in control-plane updates, metric records are also associated with `profile_id` and `version` for receiver validation.

#### 7.2.3 Metric Profile and Manifest

For more information and metric negotiation, please refer to section 7 "Operational Considerations" of draft-ietf-cats-metric-definition-16
<https://datatracker.ietf.org/doc/draft-ietf-cats-metric-definition/>.

Example manifest:

```json
{
  "profile_id": "cats-default",
  "version": 3,
  "level": 2,
  "range": {"min": 0, "max": 100},
  "direction": "lower_better",
  "normalization": {"method": "min-max", "bounds": {"min": 0.0, "max": 1.0}},
  "aggregation": {
    "form": "weighted_sum",
    "weights": {"computing": 0.6, "communication": 0.2, "service": 0.2}
  },
  "update_interval": 10,
  "validity_interval": 30,
  "min_delta": 3
}
```

#### 7.2.4 Aggregating Multiple Instances into a Service-Level Advertisement

An Egress may host several local instances (CSCIs) of the same CS-ID. `CATS_SERVICE.advertise_mode` controls the advertised value:

| Value | Behavior |
|-------|----------|
| `best` (default) | Advertise the metric of the best local instance (the same Egress SID is load-balanced locally across instances) |
| `aggregate` | Advertise an aggregate over local instances (for example a weighted average) |
| `per-instance` | Allocate a separate SRv6 Service SID per instance and advertise each independently *(proposal, for cases where the Ingress must choose the exact instance; requires path differentiation in BGP)* |

#### 7.2.5 Composed Metric

In the distributed model, the compute metric is advertised by the Egress, while the **network metric** toward each Egress is known locally at the Ingress. The Ingress can be configured per service with the basis of selection (assuming both inputs are normalized to the same direction, such as lower-is-better):

```text
selection_metric = compute          # use only the advertised compute Level 2 (default)
selection_metric = network          # network only (equivalent to conventional routing)
selection_metric = composed         # F(compute_level_2, network_level_2[egress]), e.g.:
                                    #   - weighted sum (default): wc*compute + wn*network
                                    #   - bottleneck / worst-case: max(wc*compute, wn*network)
                                    #   - penalty-based / threshold-gated functions per service profile

For `composed`, the weights `wc` and `wn` come from the profile, and both inputs must use the same score range and comparison direction.
```

### 7.3 Metric Distribution over BGP

#### 7.3.1 Advertisement Model

- All sites (Egresses) advertise BGP routes for the **same service prefix** (CS-ID), each with a different next hop (the Egress loopback / locator) by default (`best` / `aggregate` modes); in `per-instance` mode, multiple paths for the same Egress may also be distinguished via Add-Path or distinct service identifiers/SIDs.
- Each path carries:
  1. An **SRv6 Service SID** (VPN SID, for example End.DX4), using the SRv6 L3 Service TLV of the BGP Prefix-SID attribute (RFC 9252).
  2. A **CATS Metric** (new).
- The Ingress must **retain multiple paths for the same prefix**:
  - eBGP (for example site gateways in different ASes): multiple neighbors naturally provide multiple paths.
  - iBGP with route reflectors: enable **BGP Add-Path**, or use distinct RDs / NLRI per Egress, so the route reflector does not reflect only a single best path.

#### 7.3.2 CATS Metric Encoding (*provisional, pending IETF outcome*)

IETF analysis of the protocol used to carry CATS metrics is still ongoing (draft-yxl-cats-protocols-applicability). To allow implementation to proceed, this HLD defines a **replaceable internal abstraction layer** with BGP as one backend:

```text
CATS Metric (provisional BGP optional transitive path attribute / extended community)
 0                   1                   2                   3
 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|    Version    | Level | Flags |         Profile ID            |
+---------------+-------+-------+-------------------------------+
|  Metric Type  |  Format/Unit  |         Metric Value          |
+---------------+---------------+-------------------------------+
| Validity (s)  |  Source       |  (Level 1: optional category  |
|               |               |   TLVs follow)                |
+---------------+---------------+-------------------------------+
```

### 7.4 C-PS Path Selection (Ingress, bgpd Extension)

#### 7.4.1 Placement

C-PS is implemented in the bgpd best-path decision process on nodes acting as CATS Ingress (or both role, for traffic steered in the ingress direction); Egress-only nodes do not execute C-PS path selection. It is enabled only for prefixes identified as CATS services (via CATS_SERVICE configuration or a route-map match), and C-PS selection results are used for local forwarding/next-hop resolution without altering standard BGP propagation semantics for non-CATS prefixes. All other prefixes use the standard BGP decision.

#### 7.4.2 Algorithm

```text
select(S):
    if S.cps_mode == centralized and valid(S.cats_selection):
        return (S.cats_selection.nexthop, ranked_candidates)

    cands = [p in paths(S.prefix) if p.nexthop_reachable and p.srv6_service_sid]
    if S.selection_metric == network:
        ranked = sort(cands, by=(network_score(p), bgp_tie_break(p)), direction=S.profile.direction)
        return (ranked[0], ranked)

    # Retain ok/stale within grace window; demote degraded candidates (aligned with 7.13)
    usable = [p in cands if p.cats_metric.profile == S.profile
                           and p.cats_metric.state in (ok, stale, degraded)]
    if usable is empty:
        return fallback(S)                       # see 7.13: standard BGP decision

    for p in usable:
        p.score = worst_score(S.profile) if p.cats_metric.state == degraded
                  else score_of(S.selection_metric, p)        # compute | network | composed

    ranked = sort(usable, by=(p.score, bgp_tie_break(p)), direction=S.profile.direction)

    cur = S.current_selection
    if cur in usable:
        if now - S.last_switch_time < S.min_hold_time:
            return (cur, ranked)
        if not better_by_threshold(ranked[0], cur, S.switch_threshold):
            return (cur, ranked)                # hysteresis: avoid flapping

    return (ranked[0], ranked)
```

Key points:

- The comparison direction is a negotiated, configurable setting, not hard-coded (for example, "lowest metric wins" when lower values indicate lighter load).

- switch_threshold (hysteresis): a new best candidate must beat the current selection by at least this threshold before a switch occurs, reducing oscillation.

- min_hold_time: after a switch, no further switch occurs for a configured time, keeping BGP selection stateful on the local Ingress.

- Metric states and fallback: ok and stale (within the grace period) preserve their metric values, degraded candidates are demoted/scored worst, and if no usable candidate remains, the selector falls back to standard BGP decision (7.13).

- The output is an ordered candidate list plus the selected path. Phase 2 programs only the selected path; Phase 3 and weighted mode use the full candidate list.


#### 7.4.3 Selection Source

`CATS_SERVICE.cps_mode`:

| Value | Description |
|-------|-------------|
| `distributed` (default) | Built-in C-PS in bgpd |
| `centralized` | An external controller writes the result into `CATS_SELECTION` via gNMI/CONFIG_DB; bgpd only provides candidates and metrics. Matches the centralized model, where a controller collects compute and network information and steers the Ingress. |
| `hybrid` | The controller supplies a preference; bgpd falls back to local selection when the controller is unreachable |


### 7.5 SRv6 Policy Selection and Forwarding-Plane Programming

#### 7.5.1 Next-Hop Model

Each candidate path has the next hop:

```text
Nexthop_i = SRv6 Policy_i (SID list toward Egress_i) + VPN SID_i (Service SID)
```

- SRv6 Policy_i: the underlay path from the Ingress to Egress_i. It can come from:
  - a pre-configured static SID list (reusing existing SONiC SRv6 SID-list configuration), bound to the Egress endpoint via CATS_EGRESS;
  - or, if unbound, plain IPv6 reachability to the Egress locator (only the VPN SID is encapsulated).
- VPN SID_i: taken from the BGP SRv6 Service TLV (RFC 9252).
- In the centralized model, SRv6 tunnels are pre-configured by the controller (consistent with China Mobile's deployment practice) and SONiC only references them according to CATS_SELECTION.

Note that in Phases 1-2, this design selects and combines a pre-configured underlay SID list with the BGP-advertised VPN SID after C-PS picks an Egress, rather than dynamically computing a new SRv6 TE path on the switch. When multiple policies reach the same Egress (for example different SLAs), composed mode can be extended to choose among them using network metrics (Phase 2 defaults to a single sid_list binding per Egress in CATS_EGRESS).

#### 7.5.2 Control-Plane Data Flow (Phase 2)

```text
bgpd (path selected by C-PS: Egress nexthop + VPN SID)
   +-- ZAPI -> zebra: regular SRv6 route (no mandatory SRv6 TE Policy change)
        +-- FPM/netlink -> fpmsyncd [E]: resolve CATS_EGRESS -> prepend SID list + VPN SID
             +-- APPL_DB: ROUTE_TABLE (nexthop/segment), SRV6_SID_LIST_TABLE
                  +-- routeorch / srv6orch [R]
                       +-- ASIC_DB -> syncd -> SAI [R]
```

- Phase 2 reuses existing tables: the C-PS result is programmed as an ordinary SRv6 route (segment and seg_src style fields in ROUTE_TABLE; exact fields follow the current SONiC SRv6 implementation). The orchagent/SAI path needs no modification.

- fpmsyncd stitching and markers (recommended Phase 2 path): to avoid invasive changes to FRR zebra SRv6 TE Policy logic, fpmsyncd performs the composition step for CATS routes-looking up the Egress endpoint in CATS_EGRESS, prepending the bound sid_list to the BGP VPN SID, and writing the combined segment list to APPL_DB. It may also attach marker fields (for example cats_service=true, cats_metric) for show cats route and debugging; routeorch ignores unknown marker fields so forwarding behavior is unaffected.

- Alternative (zebra extension): if upstream FRR later adds native support for combining a BGP SRv6 Service SID with an externally defined SID-list encapsulation, stitching can be migrated from fpmsyncd into zebra/FPM.

#### 7.5.3 Ingress Forwarding Example

Example forwarding structure:

```text
FIB:     112.53.124.108/32 -> CATS service entry
         candidates: Policy1+VPNSID1 [60], Policy2+VPNSID2 [20], Policy3+VPNSID3 [95]
Select:  lowest wins -> Policy2 + VPNSID2
Encap:   H.Encaps(.Red), SID list = [Policy2 SIDs..., VPNSID2], to Egress GW2
Egress:  End.DX4 decapsulation -> native IP -> CDN 2 instance
```

#### 7.5.4 Egress Programming

- Configure a MY_SID (End.DX4 / End.DX6, or End.DT4 / End.DT6) for each CATS service/instance:
  - End.DX4 / End.DX6: cross-connect directly to a specific service instance next hop (used directly in per-instance mode, or pointing to a local ECMP/load-balancer next hop in best/aggregate modes);
  - End.DT4 / End.DT6: perform a lookup in a specified VRF (useful when sharing one Egress SID across multiple local instances).
- The Egress only needs SRv6 MY_SID and BGP advertisement capability. It does not need C-PS.

### 7.6 Flow-Level Steering and Instance Affinity (Phase 3)

#### 7.6.1 Problem

If only the "currently best" route is programmed per prefix, then whenever the best instance changes, **all** flows, including sessions in progress, are redirected to the new instance. This can break sessions (TCP resets, lost state for stateful services). CATS requires that a flow stay on the instance it was given.

#### 7.6.2 Mode Levels

| Mode | Mechanism | Affinity | Resource cost | Phase |
|------|-----------|----------|---------------|-------|
| **M0: prefix-level best** | One best SRv6 next hop | None (all flows move on a switch) | Minimal | Phase 2 |
| **M1: weighted + consistent hashing** | Assign weights to candidates from metrics; use Fine-Grained / resilient ECMP buckets so a weight change remaps only a few buckets | Partial (best effort) | Low, no flow table | Phase 2/3 *(proposal)* |
| **M2: flow entries (5-tuple)** | First-packet punt -> select instance -> install 5-tuple to SRv6 next-hop ACL/PBR entry | **Strong** | Proportional to active flows, bounded by TCAM | Phase 3 |

Example M2 5-tuple entry:

```text
223.88.0.0:33000 -> 112.53.124.108:443, TCP   =>   Policy2 + VPNSID2
```

#### 7.6.3 M2 Procedure

```
Client       ASIC (ACL/PBR)    cats-agent       APPL_DB      catsorch/aclorch
  |-- 1st pkt -->|                 |               |                |
  |              |-- miss punt --->|               |                |
  |              |  (CoPP limit)   |-- query C-PS  |                |
  |              |                 |-- write ----->|-- notify ----->|
  |              |<-- install ACL (redirect -> SRv6 nexthop) -------|
  |              |<-- re-inject ---|               |                |
  |-- next pkts->|== ACL hit ====> pinned instance                  |
```

Key points:

- Enabled only for services that need affinity (CATS_SERVICE.affinity = enabled).
- Punt action and rate limiting: a dedicated trap group with CoPP rate limiting prevents new flows from exhausting the CPU. Using COPY_TO_CPU lets overflow flows continue under M0 (prefix-level best) without packet drops, while TRAP with directed re-injection avoids early miss loops; the chosen action must prevent re-injected packets from re-triggering the miss trap.
- Aging: idle timeout (flow_idle_timeout) based on ACL entry counters. Optional TCP FIN/RST early reclamation requires additional TCP-flag copy-to-CPU ACL rules and is disabled by default.
- Capacity: max_flows (global and per service). An alarm is raised at 80 percent; at 100 percent new flows fall back to M0.
- Instance failure: if the instance (Egress) a flow points to becomes unreachable or is marked down, its flow entries are removed immediately and subsequent packets are assigned to the new best instance (the session necessarily breaks, as in any failure scenario).
- Hardware dependency: requires ASIC support for ACL redirect to an SRv6 SID-list next hop. Where unsupported, the system degrades to M0/M1. (to be evaluated; may require a SAI capability query or attribute additions)
- Transport protocol note (QUIC/HTTP/3): M2 (5-tuple flow entries) primarily targets 5-tuple-stable flows such as TCP. For QUIC, connection migration can invalidate 5-tuple affinity and encrypted CONNECTION_CLOSE frames preclude FIN/RST-style early reclamation (relying solely on flow_idle_timeout); QUIC Connection ID (e.g., QUIC-LB)-based steering is out of scope for Phase 3 and deferred to future work.

### 7.7 Centralized and Hybrid Attachment

| Input | Path | Notes |
|-------|------|-------|
| Controller obtains compute information | Controller <-> compute platform | Does not involve SONiC |
| Controller obtains network information | gNMI telemetry (backed by SONiC `STATE_DB` / `COUNTERS_DB`) | Reuses existing telemetry and monitoring pipeline |
| Controller pushes the selection | gNMI Set -> `CONFIG_DB` `CATS_SELECTION` | Local agent/manager consumes it and updates SRv6 forwarding state |
| Pre-configured tunnels | `CONFIG_DB` `SRV6_SID_LIST` and related tables | Shared with the distributed model |

In **centralized** mode, the external controller computes the selected instance/path and pushes it via `CATS_SELECTION`. In **hybrid** mode, centralized policy/compute guidance is combined with local network state or local steering (such as local C-PS/BGP fallback or per-flow affinity). When `CATS_SELECTION` is active, it takes precedence over local C-PS/BGP selection for the matching service/prefix.

A `CATS_SELECTION` entry carries a `ttl` (refreshed periodically by the controller). On expiry, the entry is invalidated and the system falls back to local selection (C-PS/BGP) or to network-only routing without controller guidance.

### 7.8 Database Design

> Names and fields are proposals. List-type fields are comma-separated strings, following common CONFIG_DB practice.

#### 7.8.1 CONFIG_DB

**`CATS_GLOBAL|global`**

```json
{
  "CATS_GLOBAL": {
    "global": {
      "admin_status": "enabled",
      "role": "both",
      "update_interval": "10",
      "default_profile": "cats-default",
      "fallback_policy": "last_good,degrade,network_only",
      "flow_steering": "disabled",
      "flow_idle_timeout": "60",
      "max_flows": "20000"
    }
  }
}
```

role: ingress | egress | both. flow_steering, flow_idle_timeout, and max_flows are Phase 3 parameters (time values in seconds; per-service flow limits may be added in a future extension if needed).

**`CATS_METRIC_PROFILE|<name>`**

```json
{
  "CATS_METRIC_PROFILE": {
    "cats-default": {
      "version": "3",
      "level": "2",
      "range_min": "0",
      "range_max": "100",
      "direction": "lower_better",
      "normalization": "min-max",
      "aggregation": "weighted_sum",
      "weights": "computing:60,communication:20,service:20",
      "validity_interval": "30",
      "min_delta": "3"
    }
  }
}
```

`direction`: `lower_better` | `higher_better`.

**`CATS_METRIC_SOURCE|<name>`**

```json
{
  "CATS_METRIC_SOURCE": {
    "prom_site1": {
      "type": "prometheus",
      "endpoint": "http://10.0.0.10:9090",
      "query": "avg(gpu_utilization{site=\"cdn2\"})",
      "category": "computing",
      "interval": "10",
      "timeout": "3"
    },
    "net_ports": {
      "type": "local_port_util",
      "ports": "Ethernet0,Ethernet4",
      "category": "communication"
    }
  }
}
```

**`CATS_SERVICE|<service-name>`**

```json
{
  "CATS_SERVICE": {
    "cdn-svc": {
      "cs_id": "112.53.124.108/32",
      "vrf": "default",
      "profile": "cats-default",
      "role": "both",
      "selection_metric": "compute",
      "cps_mode": "distributed",
      "advertise_mode": "best",
      "switch_threshold": "5",
      "min_hold_time": "30",
      "affinity": "disabled",
      "match_proto": "tcp",
      "match_l4_dport": "443"
    }
  }
}
```

`selection_metric`: `compute` | `network` | `composed`. `cps_mode`: `distributed` | `centralized` | `hybrid`. `advertise_mode`: `best` | `aggregate` | `per-instance`. `affinity`(enabling Phase 3 M2 flow-level steering), `match_proto` and `match_l4_dport` are Phase 3 (the latter two provide additional C-TC classification).

**`CATS_INSTANCE|<service>|<instance>`** (local instances on an Egress)

```json
{
  "CATS_INSTANCE": {
    "cdn-svc|ci1": {
      "address": "10.20.1.10",
      "sid_action": "End.DX4",
      "my_sid": "fcbb:bbbb:2:e001::",
      "metric_sources": "prom_site1,net_ports",
      "weight": "1"
    }
  }
}
```
**weight** provides static/base weighting for weighted/ECMP steering (such as M1) alongside metric-derived scores.

**`CATS_EGRESS|<endpoint>`** (optional underlay path binding on the Ingress for each Egress)

```json
{
  "CATS_EGRESS": {
    "fcbb:bbbb:2::1": {
      "sid_list": "to_gw2",
      "network_metric_source": "net_probe_gw2"
    }
  }
}
```

`sid_list` references an existing SRv6 SID-list configuration and is combined/prepended with the advertised BGP VPN SID on the Ingress (e.g., during route/APPL_DB programming).

**`CATS_SELECTION|<service>`** (centralized / hybrid)

```json
{
  "CATS_SELECTION": {
    "cdn-svc": {
      "nexthop": "fcbb:bbbb:2::1",
      "ttl": "60"
    }
  }
}
```
**ttl** is specified in seconds; when refreshed periodically by the controller, CATS_SELECTION takes precedence over local selection, and upon expiry the entry is invalidated with fallback to local selection (C-PS/BGP) or network-only routing. Additional candidate/weight fields may be extended in future revisions.

**`FEATURE|cats`**: consistent with the existing FEATURE table (`state`, `auto_restart`, `has_global_scope`, and so on).

#### 7.8.2 STATE_DB

| Table | Key | Main fields |
|-------|-----|-------------|
| `CATS_LOCAL_METRIC` | `<service>\|<instance>` | `level_2_value`, `level_1_computing`, `level_1_communication`, `level_1_service`, `source`, `observation_time`, `validity`, `state` (ok/stale/degraded/down), `profile_version` |
| `CATS_REMOTE_METRIC` | `<service>\|<egress>` (or `<service>\|<egress>\|<instance>` in `per-instance` mode) | `level_2_value`, `profile_id`, `profile_version`, `received_time`, `validity`, `state` |
| `CATS_SERVICE_STATE` | `<service>` | `selected_nexthop`, `selection_source` (local/centralized/hybrid), `last_switch_time`, `switch_count`, `mode` (normal/fallback), `candidates` |
| `CATS_AGENT_STATE` | `global` | `version`, `last_update`, `collector_status` |
| `CATS_FLOW_STATS` (Phase 3) | `<service>` | `active_flows`, `installed`, `trap_drop`, `overflow` |

#### 7.8.3 APPL_DB

- **Phases 1-2:** no new mandatory table. The selection result is programmed through the existing `ROUTE_TABLE` and SRv6 tables. Optional `cats_service` and `cats_metric` fields serve only as markers.
- **New in Phase 3:**
**`CATS_FLOW_TABLE:<flow_id>`** (written by `cats-agent` Flow Manager, consumed by `catsorch`)

```text
CATS_FLOW_TABLE:7f3a9c1e
    "vrf": "default"
    "src_ip": "223.88.0.0"
    "dst_ip": "112.53.124.108"
    "proto": "tcp"
    "l4_src_port": "33000"
    "l4_dst_port": "443"
    "segment": "<SID list including the VPN SID>"   # or a reference to a nexthop object
    "cs": "cdn-svc"
    "egress": "fcbb:bbbb:2::1"
    "idle_timeout": "60"                            # in seconds
```

### 7.9 orchagent and SAI Usage

| Component | Change | Notes |
|-----------|--------|-------|
| `routeorch` / `nhgorch` | None (Phases 1-2, M0) | The selection result is a regular SRv6 route (M1 weighted/Fine-Grained ECMP support to be evaluated if enabled) |
| `srv6orch` | Reuse; possibly minor extension | Creates SRv6 SID lists, next hops and MY_SID; confirm support for the required End.DX4/DX6/DT4/DT6 behaviors |
| `catsorch` (new, Phase 3) | New Orch class | Subscribes to `CATS_FLOW_TABLE`; cooperates with aclorch/PBR to create 5-tuple entries; handles aging and reports statistics to `STATE_DB` `CATS_FLOW_STATS` |
| `aclorch` | Extend (Phase 3) | Supports an ACL table whose action is "redirect to SRv6 next hop" (`SAI_ACL_ENTRY_ATTR_ACTION_REDIRECT` pointing to an SRv6 SID-list next-hop object), with counters |
| `copporch` | Extend (Phase 3) | New trap group with rate limiting for CATS first-packet punts |

**Expected SAI objects (reuse):**

- `SAI_OBJECT_TYPE_SRV6_SIDLIST`, `SAI_OBJECT_TYPE_NEXT_HOP` (type `SRV6_SIDLIST`), `SAI_OBJECT_TYPE_NEXT_HOP_GROUP` (including the Fine-Grained ECMP type, for M1)
- `SAI_OBJECT_TYPE_MY_SID_ENTRY` (Egress behavior)
- `SAI_OBJECT_TYPE_ACL_TABLE` / `ACL_ENTRY` / `ACL_COUNTER` (Phase 3)
- `SAI_OBJECT_TYPE_HOSTIF_USER_DEFINED_TRAP` + `HOSTIF_TRAP_GROUP` (Phase 3 first-packet punt)

**No SAI change in Phases 1-2.** Phase 3 first confirms through SAI capability queries whether the chip supports "ACL redirect to SRv6 next hop" and the required capacity. If not, a proposal is made separately to the SAI community.

### 7.10 CLI

**Configuration**

```text
config cats global enable|disable
config cats global role ingress|egress|both
config cats global update-interval <seconds>
config cats profile add <name> --direction lower_better|higher_better --range <min> <max> --weights computing:60,communication:20,service:20
config cats source add <name> --type prometheus --endpoint <url> --query <promql> --category computing
config cats service add <name> --cs-id <prefix> [--vrf <vrf>] [--profile <p>] [--metric compute|network|composed] [--cps-mode distributed|centralized|hybrid] [--advertise-mode best|aggregate|per-instance]
config cats service set <name> --switch-threshold <n> --min-hold-time <s> [--affinity enable|disable]   # --affinity is Phase 3
config cats instance add <service> <instance> --address <ip> --sid-action End.DX4|End.DX6|End.DT4|End.DT6 --my-sid <sid> --sources <s1,s2> [--weight <w>]
config cats egress add <endpoint> --sid-list <name> [--network-metric-source <source>]
config cats manifest load <file>
```

**Show**

```text
show cats status
show cats service [<name>]
show cats metric local  [<service>]
show cats metric remote [<service>]
show cats route [<service>]
show cats flows [<service>]            # Phase 3
show cats profile [<name>]
sonic-clear cats flows [<service>]     # Phase 3
```

**Example output (Ingress, illustrative):**

```text
admin@sonic:~$ show cats route cdn-svc
Service: cdn-svc   CS-ID: 112.53.124.108/32   Mode: normal   Source: local   Profile: cats-default (v3, lower_better)
Selected: Policy2+VPNSID2   Last switch: 00:02:41 ago

  Candidate          Egress            level_2  State  Age(s)  Selected
  Policy1+VPNSID1    fcbb:bbbb:1::1    60       ok     4       no
  Policy2+VPNSID2    fcbb:bbbb:2::1    20       ok     4       YES
  Policy3+VPNSID3    fcbb:bbbb:3::1    95       ok     5       no
```

### 7.11 YANG Model

A new `sonic-cats.yang` (in `sonic-yang-models`) models `CATS_GLOBAL`, `CATS_METRIC_PROFILE`, `CATS_METRIC_SOURCE`, `CATS_SERVICE`, `CATS_INSTANCE`, `CATS_EGRESS`, and `CATS_SELECTION`. Field names are kept as close as practical to `draft-ietf-cats-data-model` to ease alignment in Phase 3.

Skeleton (*illustrative*):

```yang
module sonic-cats {
  yang-version 1.1;
  namespace "http://github.com/sonic-net/sonic-cats";  /* proposed */
  prefix scats;

  import sonic-types {
    prefix stypes;
  }

  container sonic-cats {
    container CATS_GLOBAL {
      container global {
        leaf admin_status { type stypes:admin-status; default "disabled"; }
        leaf role { type enumeration { enum ingress; enum egress; enum both; } default both; }
        leaf update_interval { type uint16 { range "1..60"; } default 10; }
        leaf flow_steering { type stypes:admin-status; default "disabled"; } /* Phase 3 */
      }
    }
    container CATS_SERVICE {
      list CATS_SERVICE_LIST {
        key "name";
        leaf name { type string; }
        leaf cs_id { type stypes:ip-prefix; mandatory true; }
        leaf profile { type leafref { path "../../../CATS_METRIC_PROFILE/CATS_METRIC_PROFILE_LIST/name"; } }
        leaf selection_metric { type enumeration { enum compute; enum network; enum composed; } default compute; }
        leaf cps_mode { type enumeration { enum distributed; enum centralized; enum hybrid; } default distributed; }
        leaf affinity { type stypes:admin-status; default "disabled"; } /* Phase 3 */
      }
    }
    /* CATS_METRIC_PROFILE / CATS_METRIC_SOURCE / CATS_INSTANCE / CATS_EGRESS / CATS_SELECTION omitted */
  }
}
```

### 7.12 OAM, Telemetry and Logging

| Item | Content |
|------|---------|
| Counters | Per service/instance: times selected, switch count, fallback count, metric updates, expirations, profile mismatches, `CATS_SELECTION` TTL expirations, and selection-source switches; Phase 3 flow statistics |
| Telemetry | `STATE_DB` tables are available through gNMI subscription; metrics aligned with `draft-ietf-cats-oam-fw` in later phases |
| Logging | syslog entries for state transitions (`ok -> stale -> degraded -> down`), selection switches, `selection_source` changes, `CATS_SELECTION` TTL expiry, profile mismatches, and flow-table overflow |
| Diagnostics | `show cats ...`; optionally include CATS state in `show techsupport` |
| Benchmark calibration | A metric export command supports calibration following the benchmarking methodology in `draft-ietf-bpm-cats` |

### 7.13 Failure Handling and Degradation

Metric health state machine for each `(service, instance)` and each remote path:

```text
  [*] ---> [ ok ] --(no update within validity)--> [ stale ] --(still no metric after grace)--> [ degraded ]
             ^  |                                    ^  |                                          ^  |
             |  +-(valid metric received)------------+  |                                          |  |
             |  +-(valid metric received)----------------------------------------------------------+  |
             |                                          |                                             |
             |  (instance unreachable / path withdrawn) | (instance unreachable / path withdrawn)     | (instance unreachable / path withdrawn)
             |  +---------------------------------------+---------------------------------------------+
             |  v
             [ down ] --(recovered)--> [ ok ]
```

Degradation order:

1. **Last good value.** During `stale`, the last valid metric is kept; selection does not change within the `grace` period.
2. **Degrade the instance.** After the grace period, the instance/path is treated as poor (score set to the worst value, or demoted in the candidate ranking).
3. **Network-only steering.** If a service has no valid metric at all, or all profiles mismatch, fall back to the standard BGP decision (equivalent to the behavior of a prefix without CATS).

Other failures:

| Failure | Handling |
|---------|----------|
| `cats-agent` crash/restart | Metrics held by bgpd go `stale -> degraded` as `validity` expires; on restart the agent republishes. Process supervision follows the SONiC feature auto-restart mechanism. |
| BGP session down | Standard BGP behavior (paths withdrawn); candidates shrink automatically |
| Selected Egress unreachable | Standard underlay/BFD triggers path withdrawal; C-PS re-selects. In Phase 3, flow entries pointing to the unreachable Egress are removed immediately so subsequent packets are re-assigned to the new best instance (see 7.6.3). |
| `CATS_SELECTION` TTL expired (centralized/hybrid) | Entry is invalidated; fall back to local C-PS/BGP selection or network-only routing; event is logged and counted |
| Data source (for example Prometheus) unreachable | `CATS_LOCAL_METRIC.state = stale`; enters the degradation flow |
| All candidates invalid | Fall back to network-only |
| Flow table overflow (Phase 3) | New flows fall back to M0; counted and alarmed |

### 7.14 Reboot and Upgrade

| Scenario | Behavior |
|----------|----------|
| BGP Graceful Restart / warm reboot | Follows existing BGP GR. CATS paths and metrics ride on GR-preserved routes and `validity` timers are paused; after restart `cats-agent` republishes. |
| Warm reboot (centralized / hybrid) | `CATS_SELECTION` is preserved in `CONFIG_DB`. After restart, entries remain active if still within their `ttl`; expired entries are invalidated and fall back to local C-PS/BGP selection or network-only routing until refreshed by the controller. |
| Warm reboot (Phase 3) | `CATS_FLOW_TABLE` is preserved in `APPL_DB` and reconciled by `orchagent` warm restart. Entries that fail reconciliation are dropped, so affinity may be broken. |
| Fast reboot | The flow table is cleared and affinity is interrupted (existing sessions are rebuilt according to the new selection). This is stated explicitly in the documentation. |
| Upgrade / downgrade | `FEATURE|cats` is disabled by default; new tables are used only once enabled. After downgrading to an image without CATS, the CATS configuration tables are ignored without affecting other functions. `CONFIG_DB` migration is handled by `db_migrator`. |

### 7.15 Scalability and Performance

| Dimension | Design |
|-----------|--------|
| Update rate | At most one update per service per window in `best`/`aggregate` mode (per instance in `per-instance` mode). With 1,000 services and a 10 s window, an Egress averages at most 100 UPDATEs/s, usually far fewer thanks to `min_delta`. |
| `bgpcfgd` programming | Changes within one window are batched to avoid per-entry `vtysh` invocations |
| Candidate paths | At most 16 per service; beyond that, truncate by ranking and raise an alarm |
| Collection overhead | Collectors are rate- and timeout-limited per service/instance; one failing source does not block others |
| Flow table (Phase 3) | Bounded by ACL capacity; `max_flows` is configurable; first-packet punts are rate limited |
| Zero-impact principle | With the `cats` feature disabled there are no processes and no extra DB subscriptions; non-CATS prefixes incur no additional cost |


### 7.16 Security Considerations

- **Metric forgery / injection.** A malicious neighbor could attract traffic with false favorable scores. Mitigations: accept CATS metrics only on trusted BGP sessions (TCP-AO/MD5, GTSM) and CATS peer groups; validate against the profile range; allow per-neighbor min/max bounds or route-map restrictions.
- **Metric leakage.** Compute load information is commercially sensitive. Restrict propagation (do not advertise CATS attributes to external eBGP peers outside the domain).
- **Collector authentication.** Use TLS and credentials for Prometheus/push endpoints; credentials must not be stored in clear text in `CONFIG_DB` (reference a secret store).
- **Denial of service.** In Phase 3, CoPP rate limits first-packet punts and flow table capacity is capped; rate protection is enforced against abnormally frequent metric or `CATS_SELECTION` updates.
- **Controller channel.** `CATS_SELECTION` is written through authenticated and authorized gNMI, limiting which principals may write it, with `ttl` bounds validated to prevent stale or permanent overrides.
- **Compatibility with existing mechanisms.** Follows the existing SONiC RBAC and gNMI security model.

### 7.17 Restrictions and Limitations

1. The BGP encoding of the metric is provisional and must follow the final IETF outcome.
2. Phase 2 combines the pre-configured SID list with the BGP VPN SID in `fpmsyncd` to avoid invasive FRR changes; native FRR support for combining a Service SID with an external SRv6 SR policy still needs assessment and may require upstream FRR contributions.
3. Phase 3 flow-level affinity depends on chip capabilities (ACL redirect to SRv6 next hop, TCAM capacity, first-packet punt rate).
4. M1 (consistent hashing) provides best-effort affinity only; strong affinity requires M2.
5. Phase 3 M2 (5-tuple flow entries) primarily targets 5-tuple-stable flows such as TCP. QUIC connection migration and Connection ID-based steering (for example QUIC-LB) are out of scope for Phase 3.
6. IPv4 and IPv6 service prefixes are supported; initial validation focuses on IPv4 services over an IPv6 SRv6 underlay.
7. Cross-domain / cross-vendor metric comparability relies on the manifest and benchmark calibration; there is no runtime negotiation.
8. In Phases 1-2, multi-VRF scenarios are fully validated only for the `default` VRF.

---

## 8. Phased Delivery and PR Plan

### 8.1 Phases and Deliverables

| Phase | Goal | Main deliverables |
|-------|------|-------------------|
| **Phase 0** | Design review | HLD merged into `SONiC/doc/`; confirm Routing WG ownership; agree on the FRR extension and metric-encoding path |
| **Phase 1: Metrics** | Collect, normalize, distribute, display | `cats-agent` container; `CONFIG_DB`/`STATE_DB` schema for `CATS_*`; `bgpcfgd` `CatsMgr`; FRR BGP CATS metric attribute; `show cats status/metric`; virtual-switch tests |
| **Phase 2: Path selection** | Joint-metric selection | `bgpd` C-PS (with hysteresis and degradation); SRv6 policy + VPN SID next hop via `fpmsyncd` stitching; programming via existing `ROUTE_TABLE`/SRv6 tables; `show cats route`; centralized/hybrid `CATS_SELECTION` attachment with TTL fallback |
| **Phase 3: Steering and OAM** | Flow-level affinity and observability | `catsorch`, `CATS_FLOW_TABLE`, `aclorch`/`copporch` extensions, Flow Manager; telemetry; `sonic-cats.yang` aligned with the IETF data model; SAI capability evaluation/proposal |

### 8.2 Repositories Involved

| Repository | Change |
|------------|--------|
| `sonic-net/SONiC` | HLD document, test plan |
| `sonic-net/sonic-buildimage` | `docker-cats`, feature configuration, templates, `db_migrator`, FRR patch integration |
| `sonic-net/sonic-frr` (and upstream FRR) | BGP CATS metric attribute, C-PS decision; optional `zebra`/FPM extensions |
| `sonic-net/sonic-swss` | `fpmsyncd` extension (SID-list stitching and markers), `catsorch`, `aclorch`/`copporch` extensions, dvs tests |
| `sonic-net/sonic-swss-common` | Table-name and field constants |
| `sonic-net/sonic-utilities` | `config cats` / `show cats` / `sonic-clear cats` |
| `sonic-net/sonic-yang-models` | `sonic-cats.yang` |
| `sonic-net/sonic-mgmt` | System-level test cases |
| `sonic-net/sonic-sairedis` / OCP SAI | If needed in Phase 3, capability/attribute proposals |

### 8.3 Suggested PR Breakdown (Phases 1 to 2)

1. HLD document PR.
2. Schema: `sonic-yang-models`, `sonic-swss-common` constants, `CONFIG_DB` defaults.
3. `cats-agent` skeleton (container, feature, collection framework, profile loading).
4. Aggregation/normalization and Publisher (with unit tests).
5. `bgpcfgd` `CatsMgr` and the FRR CATS metric attribute (encode/decode, send/receive).
6. CLI: `config/show cats`.
7. `bgpd` C-PS (selection, hysteresis, degradation) and `CATS_SELECTION` handling with TTL fallback.
8. `fpmsyncd` integration (SID-list + VPN SID stitching, marker fields) and SRv6 next-hop programming.
9. Virtual-switch and `sonic-mgmt` tests.

---
## 9. Test Plan

### 9.1 Unit Tests

| Subject | Cases |
|---------|-------|
| Aggregation / normalization | Combinations of `T/M/N`; boundary values; missing or expired inputs |
| Profile / manifest | Loading, version changes, rejection of invalid parameters |
| Health state machine | `ok`/`stale`/`degraded`/`down` transitions and timers |
| Hysteresis / rate limiting | `min_delta`, one update per window, `min_hold_time` |
| C-PS selection | Direction (lower/higher), tie-breaks, threshold-based switching, profile mismatch, empty candidate set |
| Encoding / decoding | `CatsMetricCodec` round trip, malformed message handling |

### 9.2 System Tests (docker-sonic-vs / sonic-mgmt)

Topology: one Ingress, three Egresses (corresponding to CDN 1/2/3 and GW1/2/3), a client and service instances.

| ID | Scenario | Expected result |
|----|----------|-----------------|
| T1 | Three Egresses advertise the same service prefix with metrics 60/20/95 | Ingress selects Policy2+VPNSID2 (lowest wins); traffic reaches GW2 over SRv6 |
| T2 | Change the Egress1 metric to 10 | Switch to Egress1 once the threshold is exceeded; no switch within the threshold |
| T3 | Set direction to `higher_better` | Highest metric is selected |
| T4 | Stop metric updates (beyond validity) | Last good, then degrade, then network-only, in order |
| T5 | Egress BGP session goes down | Candidate removed, selection recomputed, service recovers |
| T6 | Profile version mismatch | Path ignored and an alarm raised |
| T7 | `cats-agent` restart | Metrics republished; no forwarding churn within the grace period |
| T8 | Disable the feature | Prefix returns to standard BGP behavior; no CATS processes |
| T9 (P2) | Centralized `CATS_SELECTION` write and timeout | Selection follows the write; falls back on timeout |
| T10 | Upgrade/downgrade, warm reboot | No anomalies; behavior matches 7.14 |

### 9.3 Performance and Interoperability

- **Metric consistency and calibration:** Benchmark calibration following `draft-ietf-bpm-cats`.
- **Interoperability:** BGP + SRv6 interoperability with third-party CATS implementations (depending on IETF encoding progress).
- **Optional (Phase 3 / target hardware):** Flow-level affinity (M2 aging, overflow, and punt rate limiting) and scale testing, evaluated subject to target ASIC capabilities and testbed capacity.
---

## 10. References

1. RFC 10053: CATS Framework (Architecture)
2. RFC 10054: CATS Use Cases and Requirements
3. draft-ietf-cats-metric-definition-16: CATS Metrics Definition
   <https://datatracker.ietf.org/doc/draft-ietf-cats-metric-definition/>
4. draft-ietf-cats-oam-fw: CATS OAM Framework
5. draft-ietf-cats-data-model: CATS Data Model
6. draft-ietf-bpm-cats: Benchmarking Methodology for CATS
7. draft-yxl-cats-protocols-applicability: CATS Protocol Extension Analysis
8. IETF CATS Working Group: <https://datatracker.ietf.org/wg/cats/about>
9. RFC 8986: SRv6 Network Programming
10. RFC 9252: BGP Overlay Services Based on SRv6
11. RFC 9256: Segment Routing Policy Architecture
12. SONiC SRv6 HLD and SONiC architecture documents (`doc/` in the `sonic-net/SONiC` repository)

> **Note:** The RFC status and IETF draft versions in this document follow the December 2026 presentation material; check the datatracker for the latest revisions before submission. Table names, fields and SRv6-related implementation details in SONiC must be verified against the current master branch before any PR is submitted.
