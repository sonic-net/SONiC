# Core Isolation on Loss of Tracked BGP Sessions HLD for EVPN Multihoming

## Table of Contents

1. [Revision](#1-revision)
2. [Scope](#2-scope)
3. [Definitions and abbreviations](#3-definitions-and-abbreviations)
4. [Overview](#4-overview)
5. [Requirements](#5-requirements)
6. [Architecture design](#6-architecture-design)
7. [High-level design](#7-high-level-design)
8. [SAI API](#8-sai-api)
9. [Configuration and management](#9-configuration-and-management)
10. [Warmboot and fastboot design impact](#10-warmboot-and-fastboot-design-impact)
11. [Memory consumption](#11-memory-consumption)
12. [Restrictions and limitations](#12-restrictions-and-limitations)
13. [Testing requirements and design](#13-testing-requirements-and-design)
14. [Open items](#14-open-items)
15. [References](#15-references)
16. [Appendix A. Existing behaviour read in source](#appendix-a-existing-behaviour-read-in-source)
17. [Appendix B. Alternatives considered](#appendix-b-alternatives-considered)

## 1. Revision

| Rev | Date | Author | Change |
|---|---|---|---|
| 0.1 | 2026-12-29 | Alton Lo | Initial version |

## 2. Scope

The proposal adds one new reason for zebra to hold Ethernet Segment ports down. Everything else about EVPN multihoming stays as it is today.

In scope:

- A new core-isolation trigger in FRR. bgpd watches a set of BGP sessions that the operator marks for tracking. zebra holds every local ES port down while none of them is up.
- The ZAPI message that carries the session state from bgpd to zebra.
- The SONiC configuration that turns the trigger on: CONFIG_DB fields, YANG, frrcfgd rendering, CLI and show output.
- How the trigger composes with the start-up delay and uplink tracking that zebra has today.

Out of scope:

- Any change to how EVPN routes are originated, imported or withdrawn.
- Any change to DF election, aliasing, backup paths or split horizon.
- The path that turns kernel protodown on an ES port into ASIC state in SONiC. No such path exists upstream today. On a SONiC switch the hold does not reach the ASIC until one is added. With a teamd PortChannel, zebra also applies the hold to no netdev today (section 8). Open items O-1 and O-15 cover both dependencies.
- Platform-specific behaviour and convergence numbers.

## 3. Definitions and abbreviations

The terms below are used with one meaning each throughout the document.

| Term | Meaning in this document |
|---|---|
| PE / VTEP | Provider Edge / VXLAN Tunnel Endpoint. In this document a PE is a leaf switch that runs the EVPN control plane and terminates VXLAN, such as leaf1 to leaf3. A host that runs its own VTEP is a server VTEP, not a PE. |
| ES | Ethernet Segment: a LAG from one host to two or more PEs, identified by an ESI. |
| ESI | Ethernet Segment Identifier. |
| ES port | The local bond that carries an ES on a PE, and its member links. In SONiC this is a PortChannel. |
| Protodown | A Linux interface state that keeps the link operationally down while it stays administratively up. An agent that sets it can record why in a reason bit. |
| Hold | zebra sets protodown on the member links of every local ES bond. The host's LACP stops using the links to this PE. On a teamd PortChannel this does not happen today (O-15). |
| Release | zebra clears its own protodown reasons on the ES ports. |
| zebra reason | One bit in zebra's protodown reason field. zebra holds the ES ports while any EVPN reason is set. |
| Core reason | The new zebra reason this document proposes, `ZEBRA_PROTODOWN_EVPN_CORE_TRACK_DOWN`. Prose drops the `ZEBRA_PROTODOWN_` prefix, and state tables also drop `EVPN_`, as they do for `STARTUP_DELAY` and `UPLINK_DOWN`. The show text is `core-track-down` and the JSON key is `coreTrackDown`. |
| ZAPI | The message protocol between zebra and the routing daemons, such as bgpd. |
| Kernel reason bit | One bit in the kernel's protodown reason mask (`IFLA_PROTO_DOWN_REASON`). zebra uses bit 7 by default. |
| Tracked session | A BGP session the operator marks with `evpn-mh-core-track` under `address-family l2vpn evpn`. |
| Tracked session up | A tracked session that is Established with the l2vpn evpn address family negotiated. |
| Core isolated | The PE has tracked sessions configured and none of them is up. |
| Start-up delay | zebra's existing hold timer, `evpn mh startup-delay`. FRR's default is 180 s. |
| Uplink | An interface marked `evpn mh uplink` in zebra. Uplink tracking holds the ES ports when every uplink is down. |
| Server VTEP | A host, such as a hypervisor, that runs its own VTEP and an l2vpn evpn session to the PE. |
| GR | BGP graceful restart. |
| GR off | bgpd has told zebra that no BGP instance has a peer in graceful-restart restarting mode (`bgp graceful-restart` or `neighbor X graceful-restart`). Helper mode alone does not count. zebra then treats a bgpd disconnect as final and removes bgpd's EVPN state at once. |
| RR | BGP route reflector. |
| BFD | Bidirectional Forwarding Detection. |
| IRB | Integrated routing and bridging: routing between VNIs on the PE. |

## 4. Overview

A PE can lose every EVPN session while its links stay up. Hosts keep sending to it, and that traffic is dropped.

On a SONiC teamd PortChannel the hold has no effect on forwarding or LACP today. zebra sets protodown, but no SONiC component acts on it until O-1 and O-15 are settled.

### 4.1 Example topology

The whole document uses one topology. Figure 1 shows it in normal operation.

| Device | Role | AS | VTEP address |
|---|---|---|---|
| spine1 | Spine | 64500 | — |
| spine2 | Spine | 64501 | — |
| leaf1 | PE | 64496 | 192.0.2.1 |
| leaf2 | PE | 64497 | 192.0.2.2 |
| leaf3 | PE, remote | 64498 | 192.0.2.3 |
| host1 | Dual-homed host, MAC 00:00:5e:00:53:10 | — | — |
| host2 | Single-homed host on leaf3, MAC 00:00:5e:00:53:20 | — | — |

- leaf1 and leaf2 share ES 03:00:00:5e:00:53:01:00:00:01 on `PortChannel1`. host1 sees one LACP bond.
- host1 and host2 are in VLAN 100, L2VNI 1000.
- Each leaf has one eBGP session to each spine. The sessions carry l2vpn evpn.
- Each leaf marks its two spine-facing ports as `evpn mh uplink`.

How to read the figures:

| Element | Drawn as |
|---|---|
| Physical link | Solid line, labelled `link` |
| BGP l2vpn evpn session | Dotted line, labelled `EVPN` |
| Host traffic | Thick arrow, labelled `traffic` |
| Lost traffic | Thick dashed red arrow |
| ES port state on a PE | Text inside the PE box. A held port is drawn in grey |
| Failed session or link | Red X on the line |
| Step missing upstream | Dashed box (Figure 5) |

Every figure repeats this legend.

**Figure 1. Normal operation.** host1 hashes flows to both leaf1 and leaf2. Both reach host2 through the spines.

![Figure 1](images/core-isolation/fig1-normal.svg)

Each leaf has an EVPN session to both spines, and the figures draw both.

### 4.2 The problem

When a PE loses EVPN but keeps its links, the server cannot see the failure, so part of its traffic is lost until the sessions return.

In the example, leaf1 loses both l2vpn evpn sessions to the spines. Its spine links and its PortChannel1 member link stay up. Figure 2 shows the result.

| Step | Component on leaf1 | What happens |
|---|---|---|
| 1 | bgpd | Withdraws the EVPN routes it learned from the two spines. |
| 2 | bgpd | Has no EVPN route left for host2's MAC or for leaf3's VTEP. leaf1 no longer has a path to host2. |
| 3 | host1 LACP bond | Still sees both member links up. It keeps hashing part of its flows to leaf1. |
| 4 | leaf1 data path | Has no remote VTEP to send those flows to. host2 never receives them. |

**Figure 2. Isolation without protection.** leaf1's links are up but its EVPN sessions are down. Flows hashed to leaf1 are lost.

![Figure 2](images/core-isolation/fig2-isolated-unprotected.svg)

Causes that lead here include:

- bgpd on leaf1 stops, with graceful restart off.
- A configuration or policy change ends l2vpn evpn on both sessions.
- Both sessions time out while the physical links stay up.

The new hold covers a bgpd failure only when GR is off. With GR on, zebra keeps bgpd's EVPN state and the ES port state as they are until the new bgpd reports. Section 7.7, row 9, and O-7 cover that case.

### 4.3 Why the existing protections miss it

zebra already holds ES ports for two EVPN reasons: the start-up delay and uplink tracking. Neither one looks at BGP sessions, so the failures in the middle three rows below go unprotected.

| Failure on leaf1 | Uplinks | l2vpn evpn sessions | Held today? | host1 flows hashed to leaf1 |
|---|---|---|---|---|
| Both spine links go down | Down | Down | Yes, uplink tracking | Move to leaf2 |
| Both sessions go down, links up | Up | Down | No | Lost |
| A policy change ends l2vpn evpn, links up | Up | Down | No | Lost |
| bgpd on leaf1 restarts, GR off | Up | Down | No | Lost until bgpd relearns the routes |
| zebra on leaf1 starts | Any | Any | Yes, start-up delay | Released when the timer ends, even if no session is up |

### 4.4 Physical failure and logical isolation

Uplink tracking asks "can leaf1 send packets to the fabric?". This design asks "does leaf1 hold the EVPN state it needs to forward host traffic?". leaf1 can fail the second check while it passes the first.

| | Physical failure | Logical isolation (this design) |
|---|---|---|
| What fails | Every uplink | Every tracked BGP session |
| Who detects it | zebra, from interface state | bgpd, from session state |
| Who holds the ES ports | zebra | zebra |
| zebra reason | `EVPN_UPLINK_DOWN` (exists) | `EVPN_CORE_TRACK_DOWN` (new) |
| Covered today | Yes | No |

## 5. Requirements

Each requirement below is testable in section 13.

| # | Requirement |
|---|---|
| R1 | The operator chooses which BGP sessions count, per neighbor or per peer group, under `address-family l2vpn evpn`. |
| R2 | When tracked sessions are configured and none is up, zebra holds every local ES port at once. On a SONiC teamd PortChannel the hold has no effect until O-1 and O-15 are settled. |
| R3 | When one tracked session comes back, zebra releases the ES ports only after the start-up delay, as uplink tracking does today. |
| R4 | Existing deployments see no change unless they configure the flag. |
| R5 | The new hold composes with the start-up delay, uplink tracking and holds set by other agents. It never clears a reason it did not set. |
| R6 | `show evpn` reports the core-isolation state and the tracked-session counts. |
| R7 | SONiC configures the trigger through CONFIG_DB and renders it with frrcfgd, on the live path and at boot. |
| R8 | The design stays platform-independent. It proposes no new SAI attribute. The answer to O-1 may change this. |

## 6. Architecture design

bgpd detects, because only bgpd knows the session state. zebra acts, because zebra already owns the ES hold and its reasons.

The feature is built into the bgp container. It is not an Application Extension, and it changes no Application Extension.

| Component | Responsibility | Change |
|---|---|---|
| bgpd | Counts the tracked sessions and the tracked sessions that are up. Reports both counts to zebra. | New |
| ZAPI | A new message, `ZEBRA_EVPN_CORE_TRACK_UPDATE` (name open, O-10), carries two 32-bit counts from bgpd to zebra: tracked sessions configured, and tracked sessions up. zebra holds the ES ports when the first is above zero and the second is zero. `show evpn` prints both. | New message |
| zebra | Sets or clears the core-track-down reason. Applies the hold to every local ES port. Re-arms the start-up delay on recovery. | New reason |
| Linux kernel | Holds protodown on each bond member that zebra programs, while any reason bit is set. Only netdev drivers that support protodown accept it. | None |
| SONiC dataplane | Would turn kernel protodown into ASIC port state. | No upstream path today (O-1) |
| CONFIG_DB | Holds the tracking flag. | New field |
| frrcfgd (bgp container) | Renders the new fields into bgpd and zebra commands. | New rendering |

The new zebra reason joins the existing EVPN reasons. zebra holds the ES ports while any of them is set.

| zebra reason | Set when | Cleared when | Status |
|---|---|---|---|
| `ZEBRA_PROTODOWN_EVPN_STARTUP_DELAY` | zebra starts, the first uplink comes back, or (proposed) the first tracked session comes back. Changing the start-up delay restarts the timer only while it runs | The start-up delay ends | Exists |
| `ZEBRA_PROTODOWN_EVPN_UPLINK_DOWN` | Every configured uplink is down | One uplink is up | Exists |
| `ZEBRA_PROTODOWN_EVPN_CORE_TRACK_DOWN` | No tracked session is up | One tracked session is up | Proposed |
| `ZEBRA_PROTODOWN_EXTERNAL` | Another agent sets a kernel reason bit that is not zebra's | That agent clears its bit | Exists |

## 7. High-level design

zebra holds the ES ports when bgpd reports that no tracked session is up. It releases them through the existing start-up delay. Section 7.7 lists every failure and recovery case with its status: existing behaviour, proposed, or open.

### 7.1 Observable behaviour

bgpd decides whether leaf1 is core isolated. zebra holds the ES ports. host1's LACP bond reacts to the held link, so the server needs no change. The table lists the three states an operator can see on leaf1.

| State | Tracked sessions up | PortChannel1 on leaf1 | host1 flows | `show evpn` protodown reasons |
|---|---|---|---|---|
| Normal | At least one | Up | Hashed to leaf1 and leaf2 | (no line) |
| Core isolated | None | Held | All on leaf2 | `core-track-down` (new, proposed) |
| Recovering | At least one, start-up delay running | Held | All on leaf2 | `startup-delay` |

**Figure 3. Core isolated.** (a) leaf1 loses both tracked sessions and holds PortChannel1. host1's LACP moves all flows to leaf2. (b) Both spines stop EVPN. Every leaf loses every tracked session and holds its local ESs, as section 12 describes.

![Figure 3](images/core-isolation/fig3-core-isolated.svg)

When the start-up delay ends, zebra clears its last reason. PortChannel1 on leaf1 comes up, and the network returns to Figure 1.

### 7.2 Which sessions count

The operator marks the sessions that count. Only those sessions decide whether leaf1 is core isolated.

| Rule | Status |
|---|---|
| The flag is `neighbor <X> evpn-mh-core-track` under `address-family l2vpn evpn`. `<X>` is a neighbor or a peer group. | Proposed |
| A tracked session counts as up when it is Established and l2vpn evpn is negotiated. | Proposed. Whether to wait for End-of-RIB is open (O-11). |
| Untracked sessions never cause a hold or a release. | Proposed |
| Only sessions in the BGP instance that holds EVPN count. That is the default instance, unless `advertise-all-vni` is configured in another instance. bgpd allows one such instance at a time. | Proposed |
| A neighbor in another BGP instance can activate l2vpn evpn today. bgpd accepts it. Whether the flag on such a neighbor is ignored or refused is open (O-6). | Existing: activation accepted. Flag: open (O-6) |
| A peer-group member inherits the flag from its group. | Proposed |
| With the standard bgpd per-neighbor flag handling, a member cannot opt out of a flag that is off by default. `no neighbor <member> evpn-mh-core-track` falls back to the group's value. Whether to add an opt-out is open (O-4). | Existing flag handling. Opt-out: open (O-4) |

Untracked sessions stay out of the decision on purpose. A session to a server VTEP can stay up while leaf1 has lost the fabric.

Example on leaf1:

```
router bgp 64496
 neighbor FABRIC peer-group
 neighbor FABRIC remote-as external
 neighbor 198.51.100.0 peer-group FABRIC
 neighbor 198.51.100.2 peer-group FABRIC
 address-family l2vpn evpn
  neighbor FABRIC activate
  neighbor FABRIC evpn-mh-core-track
  advertise-all-vni
 exit-address-family
```

### 7.3 Which ES ports are held

zebra holds every local ES when leaf1 is core isolated. It never holds a chosen subset.

This follows how zebra applies the existing EVPN reasons. zebra keeps one global EVPN reason set. It copies that set to every local ES bond, and from each bond to its member links. The new reason uses the same path, so it needs no per-ES logic.

Open (O-14): should tracking be scoped per ES instead, or stay global as uplink tracking is?

### 7.4 Hold and release

zebra holds the ES ports as soon as no tracked session is up. It releases them only after the start-up delay, which exists today. Uplink tracking works the same way.

**Figure 4. Hold and release states.** Each box is the state of every local ES port on leaf1. The core reason drives the transitions shown. The uplink and external reasons are separate inputs that also hold the ports.

![Figure 4](images/core-isolation/fig4-state-diagram.svg)

| Event | Tracked up | zebra action | Reasons left | PortChannel1 |
|---|---|---|---|---|
| The tracked-up count falls to zero | 1 → 0 | Sets `EVPN_CORE_TRACK_DOWN` on every local ES. | `CORE_TRACK_DOWN` | Held |
| The tracked-up count rises above zero | 0 → 1 | Starts the start-up delay, then clears `EVPN_CORE_TRACK_DOWN`. | `STARTUP_DELAY` | Held |
| A tracked session drops again while the start-up delay runs | 1 → 0 | Sets `EVPN_CORE_TRACK_DOWN`. The timer keeps running. | `STARTUP_DELAY`, `CORE_TRACK_DOWN` | Held |
| The start-up delay ends | Any | Clears `EVPN_STARTUP_DELAY`. | Any other reason still set | Up, if no other reason is set |
| zebra starts | — | Sets `EVPN_STARTUP_DELAY` (exists). Leaves `EVPN_CORE_TRACK_DOWN` clear until bgpd's first report. | `STARTUP_DELAY` | Held until the timer ends |
| bgpd's first report after zebra starts: tracked sessions configured, none up | 0 | Sets `EVPN_CORE_TRACK_DOWN`. | `STARTUP_DELAY`, `CORE_TRACK_DOWN` | Held until a tracked session is up and the timer ends |
| bgpd disconnects with GR off, and its last report had tracked sessions configured | — | Sets `EVPN_CORE_TRACK_DOWN`. | `CORE_TRACK_DOWN` plus any other reason | Held |
| Uplinks down, so sessions down too | 0 | Sets `EVPN_UPLINK_DOWN` (exists) and `EVPN_CORE_TRACK_DOWN`. | Both | Held |
| Uplinks back, sessions not yet up | 0 | Re-arms the start-up delay and clears `EVPN_UPLINK_DOWN` (exists). | `STARTUP_DELAY`, `CORE_TRACK_DOWN` | Held |
| Sessions back over a path that is not an uplink, uplinks still down | 0 → 1 | Re-arms the start-up delay and clears `EVPN_CORE_TRACK_DOWN`. Leaves `EVPN_UPLINK_DOWN` set. | `STARTUP_DELAY`, `UPLINK_DOWN` | Held |
| Uplinks back after the sessions | ≥ 1 | Re-arms the start-up delay and clears `EVPN_UPLINK_DOWN` (exists). | `STARTUP_DELAY` | Held until the timer ends |
| Another agent holds the port | Any | None. zebra never clears another agent's bit. | `EXTERNAL` plus any zebra reason | Held until the other agent clears its bit |

When another agent's bit blocks the clear, zebra logs a generic netlink error today. Open (O-13): should the log name the blocking bit?

How release works:

- When the first tracked session comes back, zebra starts the start-up delay before it clears `EVPN_CORE_TRACK_DOWN`. The core reason is cleared, and only `STARTUP_DELAY` remains. This copies uplink tracking, which starts the start-up delay before it clears `EVPN_UPLINK_DOWN`. Type-2 routes are then advertised and processed before traffic returns. A tracked session that has just come up is in the same position as a returning uplink.
- Each recovery re-arms the same start-up delay timer. Starting the timer cancels a running one and starts it again. It never adds a second timer.
- Appendix B records why this draft adds no separate recovery timer.

How the hold starts:

- The design adds no timer on the way down. A session goes down for the existing BGP reasons, for example hold-timer or BFD expiry, a NOTIFICATION, a TCP close, or the interface going down.
- A brief drop to zero tracked sessions holds the ES ports for at least the start-up delay. Operators who want more tolerance tune the BGP timers or BFD. Open (O-2): does anyone need a separate debounce?
- This draft holds only when zero tracked sessions are up. Open (O-12): should the minimum number of tracked sessions up be configurable?

How bgpd reports:

- bgpd sends both counts when it connects to zebra, and again on every change. zebra therefore learns the state after a zebra restart or a bgpd restart without waiting for the next session event.

Existing behaviour that the new reason inherits, read in FRR source:

- An ES configured while leaf1 is held inherits the hold. zebra copies the global EVPN reason set to each new local ES.
- With `evpn mh startup-delay 0`, zebra sets no `STARTUP_DELAY`. Recovery then releases the ports as soon as the core reason clears.
- Changing `evpn mh startup-delay` while the timer runs restarts the timer with the new value.

### 7.5 Pipeline and sequence

Figure 5 shows where the hold travels, from bgpd's session state to host1's LACP bond. Each step names the component that acts. The step from kernel protodown to the ASIC does not exist in upstream SONiC today, so the figure draws it dashed (O-1).

**Figure 5. From session state to host1.** bgpd counts the tracked sessions and sends both counts over ZAPI. zebra sets or clears its reason and programs kernel protodown on the members of PortChannel1. With a teamd PortChannel this step reaches no netdev today (O-15). A SONiC component would then carry the port state to the ASIC. host1's LACP sees the held link and moves its flows.

![Figure 5](images/core-isolation/fig5-pipeline.svg)

| Step | Component | What it does | Status |
|---|---|---|---|
| 1 | bgpd | Counts the tracked sessions and the tracked sessions that are up. | Proposed |
| 2 | ZAPI | `ZEBRA_EVPN_CORE_TRACK_UPDATE` carries both counts to zebra, on connect and on every change. | Proposed |
| 3 | zebra | Sets or clears `EVPN_CORE_TRACK_DOWN`. Copies the reason set to every local ES bond, then programs it on the bond's members. | Proposed reason. Copy path exists for kernel bonds; zebra finds no members for a teamd PortChannel (O-15) |
| 4 | Linux kernel | Holds protodown on each member zebra programs, while any reason bit is set. | Exists, where the member's driver supports protodown |
| 5 | A SONiC component | Turns kernel protodown on the PortChannel members into ASIC port state. | Missing upstream (O-1) |
| 6 | ASIC and host1 | The link goes down for host1. host1's LACP stops hashing flows to leaf1. | Exists, once step 5 exists |

### 7.6 No sessions tracked

With no tracked session configured, the trigger is off. bgpd reports zero tracked sessions, and zebra never sets `EVPN_CORE_TRACK_DOWN`. This draft proposes "off" and leaves the alternative to review (O-3).

- Existing deployments see no change unless they configure the flag (R4).
- Open: should the trigger instead count every l2vpn evpn session when none is tracked (O-3)?
- Open: when the operator removes the last tracked neighbor while held, should the hold clear at once (O-5)?

### 7.7 Failure and recovery behaviour

Each row is a case on leaf1, with the trigger configured on the FABRIC peer group. The status column says whether the row describes existing FRR behaviour read in source, a proposal, or an open item.

| # | Event | Tracked up | zebra reasons on PortChannel1 | PortChannel1 | Status |
|---|---|---|---|---|---|
| 1 | One tracked session drops | 2 → 1 | none | Up | Proposed |
| 2 | Both tracked sessions drop, links up | 1 → 0 | `CORE_TRACK_DOWN` | Held | Proposed |
| 3 | Fabric sessions drop, a server VTEP session stays up | 0 | `CORE_TRACK_DOWN` | Held. Server VTEPs are not tracked | Proposed |
| 4 | One uplink fails | Unchanged or lower | none, unless the count reaches 0 | Up | Existing for uplinks |
| 5 | Both uplinks fail | 0 | `UPLINK_DOWN`, then `CORE_TRACK_DOWN` | Held | Existing for uplinks, proposed for the new reason |
| 6 | A tracked session comes back | 0 → 1 | The core reason is cleared. Only `STARTUP_DELAY` remains (re-armed) | Held until the timer ends | Proposed |
| 7 | A session flaps while the start-up delay runs | 1 → 0 → 1 | `CORE_TRACK_DOWN` on each drop. Each recovery re-arms `STARTUP_DELAY` | Held | Proposed |
| 8 | bgpd crashes or restarts, GR off, and bgpd's last report had tracked sessions configured | — | `CORE_TRACK_DOWN` at once. zebra also removes remote EVPN state at once | Held | Removal: existing. Hold: proposed |
| 9 | bgpd crashes or restarts, GR on | — | Unchanged until the new bgpd reports. zebra keeps remote EVPN state | Unchanged | Keep: existing. Hold: proposed |
| 10 | GR on, the restart time ends with no report from the new bgpd | — | Open | Open | Open (O-7) |
| 11 | zebra restarts | — | See "Restarts" below | See "Restarts" below | Partly open (O-8) |
| 12 | The whole bgp container stops | — | No process runs to hold or release | Not protected | Restriction (section 12) |
| 13 | Warm restart of the bgp container | — | Section 10 | Section 10 | Open (O-9) |
| 14 | Both leaf1 and leaf2 lose every tracked session | 0 on both | `CORE_TRACK_DOWN` on both | Held on both. host1 loses all connectivity | Proposed (section 12) |
| 14a | Every leaf tracks the same two peers (spine1 and spine2, or a shared route-reflector pair), and both fail | 0 on every leaf | `CORE_TRACK_DOWN` on every leaf | Every leaf holds its local ESs. Every multihomed host loses all connectivity | Proposed (section 12) |
| 15 | No session tracked | — | Never `CORE_TRACK_DOWN` | Unchanged | Proposed (O-3) |
| 16 | The operator removes the flag from the last tracked neighbor while held | — | Open | Open | Open (O-5) |

**Restarts.** The existing rows were read in FRR source. The new rows are proposals.

| Event | What zebra does today | What the new trigger adds |
|---|---|---|
| zebra starts | Starts the start-up delay and sets `EVPN_STARTUP_DELAY`. On the first netlink dump it clears any of its own protodown reasons left on interfaces. It keeps reasons from other agents as `EXTERNAL`. | Leaves `CORE_TRACK_DOWN` clear until bgpd's first report. Sets it if that report has tracked sessions configured and none up. The start-up delay holds the ports until then. |
| zebra stops cleanly | Clears its own reasons as each interface is removed, and asks the dataplane to update the kernel. | Nothing new. |
| bgpd disconnects from zebra, GR off | Removes remote MACs and remote VTEPs at once. | Sets `CORE_TRACK_DOWN` at once, if bgpd's last report had tracked sessions configured (row 8). |
| bgpd disconnects from zebra, GR on | Keeps the remote EVPN state. | Leaves `CORE_TRACK_DOWN` as it was until the new bgpd reports (row 9). |

Open (O-8): on a clean zebra stop, does the kernel update finish before the dataplane thread shuts down? After a zebra restart, is there a window between clearing old reasons and processing the ES configuration in which the ports are not held?

### 7.8 Design checklist

This table answers the SONiC HLD template's design checklist in one place.

| Item | Answer |
|---|---|
| Built-in or Application Extension | Built-in, in the bgp container. |
| Repositories changed | FRRouting/frr for bgpd, zebra and ZAPI. sonic-buildimage for frrcfgd and the YANG models. The repository for the click command in section 9.4 is not chosen yet. The SONiC component that O-1 asks for may add one more. |
| SWSS and syncd | None proposed. O-1 may add a reader of kernel protodown. |
| Databases | CONFIG_DB only (section 9.2). No change to APPL_DB, ASIC_DB, COUNTERS_DB, LOGLEVEL_DB or STATE_DB. |
| Sequence | Section 7.5. |
| Linux dependencies | The kernel's protodown and protodown reason attributes, which zebra uses today for its EVPN reasons. |
| Warm and fast reboot | Section 10. |
| Scalability and performance | bgpd updates two counters and sends one ZAPI message when a tracked session changes state. The cost does not grow with the number of ESs, VNIs or MACs. |
| Memory | Section 11. |
| Docker dependency | The bgp container only. |
| Build dependency | None new. |
| Management interfaces | CONFIG_DB, YANG and the CLI in section 9. No SNMP or gNMI change is proposed. |
| Serviceability and debug | `show evpn` and `show interface` output in section 9.5. No new debug command is proposed. Logging of a blocked clear is open (O-13). |
| Platform dependencies | None in FRR (R8). On SONiC the hold reaches the ASIC only after O-1, and on teamd PortChannels only after O-15 (section 8). |

## 8. SAI API

This design proposes no SAI change. The answer to O-1 may change this. The hold reaches the ASIC only through a SONiC path that does not exist upstream today (O-1).

zebra sets protodown in the kernel, as it does for its existing EVPN reasons. For host1's LACP to see the hold, a SONiC component must turn kernel protodown on the PortChannel into ASIC port state. sonic-swss has no reader of kernel protodown at the commit listed in Appendix A. Two open sonic-buildimage proposals touch this area:

- The open proposal "Team PortChannel uplink tracking" (see section 15) proposes that zebra take a team PortChannel's parent interface admin down while an EVPN multihoming reason is set. It keeps an operator shutdown in place. Kernel bonds keep member protodown. The table below shows both paths.
- The open proposal "EVPN MH maintenance protodown reason" (see section 15) adds a separate maintenance protodown reason in zebra.

Neither is merged. This design adds one more EVPN reason, so it would use whatever path the community settles on for the existing ones.

| Attachment | zebra today (FRR master) | Team PortChannel uplink tracking proposal (open) | ASIC forwarding and LACP partner |
|---|---|---|---|
| Kernel bond | Protodown on each member | No change | Pending validation |
| teamd PortChannel | No netdev held (O-15) | Parent admin down while an MH reason is set | Pending validation |

zebra programs protodown on the member links of an ES bond, not on the bond device. It learns a member only when the kernel reports the member's slave kind as `bond`. A teamd PortChannel member reports `team`, so zebra links no member to the PortChannel and programs protodown on no netdev, for this reason or the existing EVPN ones. The team driver does not accept protodown on the PortChannel device either. Whether a front-panel member netdev accepts protodown depends on the platform driver. Appendix A lists the source. Open item O-15 asks how zebra should treat team members.

## 9. Configuration and management

The trigger is off until a session is tracked. The tables below give the FRR commands, the SONiC CONFIG_DB fields and the show output.

### 9.1 FRR configuration

| Daemon | Command | Default |
|---|---|---|
| bgpd | `neighbor <neighbor or peer-group> evpn-mh-core-track` under `address-family l2vpn evpn` | Not tracked |
| zebra | `evpn mh startup-delay <0-3600>` | 180 s, exists |

The command names are proposals (O-10).

### 9.2 CONFIG_DB

| Table and key | Field | Values (default) | Renders to |
|---|---|---|---|
| `BGP_PEER_GROUP_AF\|default\|<group>\|l2vpn_evpn` | `evpn_mh_core_track` | `true` / `false` (`false`) | `neighbor <group> evpn-mh-core-track` |
| `BGP_NEIGHBOR_AF\|default\|<neighbor>\|l2vpn_evpn` | `evpn_mh_core_track` | `true` / `false` (`false`) | `neighbor <neighbor> evpn-mh-core-track` |
| `EVPN_MH_GLOBAL\|default` | `startup_delay` | Exists | `evpn mh startup-delay <s>` |

Example:

```json
{
  "BGP_PEER_GROUP_AF": {
    "default|FABRIC|l2vpn_evpn": { "admin_status": "up", "evpn_mh_core_track": "true" }
  }
}
```

### 9.3 YANG and frrcfgd

| Component | Change |
|---|---|
| `sonic-bgp-peergroup.yang`, `sonic-bgp-neighbor.yang` | New leaf `evpn_mh_core_track` in `BGP_NEIGHBOR_AF_LIST` and `BGP_PEER_GROUP_AF_LIST`, used with `afi_safi` `l2vpn_evpn`. |
| frrcfgd | Renders the two fields on the live path and in the boot template. Removing a field renders the `no` form. |

frrcfgd must follow later peer-group changes, live and at boot. A member inherits the flag from its group and cannot opt out with the standard bgpd flag handling (section 7.2). Whether to add an opt-out is open (O-4).

### 9.4 CLI

| Command | Effect |
|---|---|
| `config bgp evpn-mh core-track {enable\|disable} <neighbor or peer-group>` | Sets `evpn_mh_core_track`. |

The click command names are proposals (O-10).

### 9.5 Show output

`show evpn` in zebra gains the core state and counts next to the existing uplink counts. Proposed output on leaf1 while core isolated:

```
EVPN MH:
  mac-holdtime: 1080s, neigh-holdtime: 1080s
  startup-delay: 180s, start-delay-timer: --:--:--
  uplink-cfg-cnt: 2, uplink-active-cnt: 2
  core-track-cfg-cnt: 2, core-track-up-cnt: 0
  protodown reasons: (core-track-down)
```

The `core-track` line and the `core-track-down` reason are new. The other lines exist today. zebra prints the reasons in parentheses, separated by commas, for example `(startup-delay,core-track-down)` when zebra starts and no tracked session is up yet. In `show evpn json` the new reason appears as `coreTrackDown`, next to the existing `startupDelay` and `uplinkDown`. `show interface` already prints zebra's protodown reasons, so it shows the new reason by name. The text output prints the reasons on `PortChannel1`, where protodown shows as `(n/a)`, and on each member link. The JSON output carries `protodownReason` on the member links only.

### 9.6 Compatibility and documentation

| Item | Answer |
|---|---|
| Application Extension manifest | Not applicable. The feature is built in. |
| CONFIG_DB and YANG compatibility | The new field defaults to `false`. An existing CONFIG_DB loads unchanged and renders the same FRR configuration (R4). |
| CLI compatibility | The change adds commands and changes no existing command or output field. `show evpn` gains new lines and JSON keys (section 9.5). |
| Command reference | Command-Reference.md gains the command in section 9.4. |

## 10. Warmboot and fastboot design impact

The design changes nothing in the warm or fast reboot sequence itself. Whether the ES ports are held during a warm reboot today is a property of the existing start-up delay, not of this design.

| Event | Existing behaviour | With this design |
|---|---|---|
| bgp container warm restart | zebra starts and sets `EVPN_STARTUP_DELAY` (read in FRR source). The effect on SONiC warm reboot is not measured for this document. | `CORE_TRACK_DOWN` follows the GR rules in rows 8 and 9 of section 7.7. |
| Fast reboot | No change. | No change beyond the start-up behaviour above. |

Open (O-9): measure whether the ES ports are held during a SONiC warm reboot today, with and without this trigger.

### 10.1 Warmboot and fastboot performance impact

| Question | Answer |
|---|---|
| Does it add stalls, sleeps or IO to the boot path? | No. It adds no step to the boot sequence. |
| Does it add CPU-heavy work to the boot path? | No. bgpd counts tracked sessions as they come up. |
| Does it change a third-party dependency used at boot? | No. |
| Can its work be delayed until after boot? | It adds no boot-path work to delay. |
| Expected degradation | None expected. Not measured for this document (O-9, T19). |

## 11. Memory consumption

The design adds a small fixed amount of state. It does not grow with the number of ESs, VNIs or MACs.

| Component | New state |
|---|---|
| bgpd | One flag per neighbor and peer group, and two counters. bgpd's per-address-family peer flags are a 64-bit field with free bits today, so the flag fits without growing the peer structure. |
| zebra | Two counters and one reason bit. |

The design proposes no build option, so there is no compiled-out case. When no session is tracked, the state stays at one clear flag per neighbor and two zero counters. It does not grow.

## 12. Restrictions and limitations

These limits follow from where the trigger runs and what it measures. Operators should know them before turning it on.

- **The whole bgp container stops.** bgpd and zebra run in the bgp container. When it stops, no process runs to detect isolation or to hold the ES ports. The trigger gives no protection in that case. On a clean stop, zebra clears its own reasons as it removes each interface. Whether that update reaches the kernel before zebra exits is open (O-8).
- **Every PE on an ES can be isolated at once.** If both leaf1 and leaf2 lose every tracked session, both hold PortChannel1. host1 then loses all connectivity, including local bridging. Uplink tracking has the same property today. The trigger does not skip the hold in this case. Each PE acts only on its own tracked sessions. Operators who prefer local bridging over isolation leave the trigger off.
- **A shared route-reflector pair is a fabric-wide failure point.** When every leaf tracks only the same route reflectors, an outage of those route reflectors removes every tracked session on every leaf. Every leaf then holds its local ESs, and every multihomed host loses all connectivity. The trigger holds in this case by design.
- **Sessions up does not prove the data path works.** If the sessions stay up but the underlay cannot reach the remote VTEPs, this trigger does not fire.
- **Route reflectors outside the data path.** When the tracked sessions go to route reflectors, the sessions can stay up while the spines in the data path fail. Uplink tracking still covers the local links.
- **All ESs are held together.** The trigger holds every local ES. It cannot hold a subset.
- **The ASIC path is a dependency.** Section 8 and O-1.

## 13. Testing requirements and design

Every test below is proposed. None has been run against this design. Each one names where it runs and which traffic type it checks.

The tests use the topology in section 4.1. Section 13.1 lists the unit and component tests: FRR topotests, frrcfgd unit tests and the sonic-yang-models test. Section 13.2 lists the system tests, which run in sonic-mgmt. [EVPN-MH-Core-Isolation-Test-Matrix.md](EVPN-MH-Core-Isolation-Test-Matrix.md) gives each test's setup, action and expected result. Three traffic types are checked:

| Traffic type | Setup |
|---|---|
| Bridged | host1 to host2 in VLAN 100, L2VNI 1000. |
| IRB | host1 in VLAN 100 (203.0.113.0/25) to a host in VLAN 200 (203.0.113.128/25) on leaf3, routed through L3VNI 5000. |
| Anycast gateway | host1 sends to the VLAN 100 gateway, 203.0.113.1, configured on leaf1 and leaf2 with the same MAC. |

### 13.1 Unit test cases

| # | Test | Traffic | Where | Requirement | Status |
|---|---|---|---|---|---|
| T1 | Every tracked session down, links up: PortChannel1 held at once | Control plane | FRR topotest (`bgp_evpn_mh`) | R2 | Proposed |
| T2 | One tracked session back: release after the start-up delay | Control plane | FRR topotest | R3 | Proposed |
| T3 | Untracked session stays up, tracked sessions down: held | Control plane | FRR topotest | R1, R2 | Proposed |
| T4 | No session tracked: never held | Control plane | FRR topotest | R4 | Proposed |
| T5 | Both directions with another agent's kernel reason bit. (a) The core reason is set while the other bit is present. (b) The other bit is cleared while the core reason is still set. Check `ip -d link` protodown and reasons at each step | Control plane | FRR topotest | R5 | Proposed |
| T6 | bgpd restart, GR off: held at once | Control plane | FRR topotest | R2 | Proposed |
| T7 | bgpd restart, GR on: unchanged until the new bgpd reports | Control plane | FRR topotest | R2 | Proposed |
| T8 | Uplinks and sessions down together, then back in either order | Control plane | FRR topotest | R5 | Proposed |
| T9 | `show evpn` and JSON output | Control plane | FRR topotest | R6 | Proposed |
| T10 | CONFIG_DB fields render and remove the FRR commands, live and at boot | Config | frrcfgd unit test | R7 | Proposed |
| T11 | Peer-group members follow later changes to the group flag | Config | frrcfgd unit test | R7 | Proposed. Depends on O-4 |
| T12 | YANG accepts and rejects values of the new flag | Config | sonic-yang-models test | R7 | Proposed |
| T20 | A tracked session flaps during the start-up delay: hold stays, no early release | Control plane | FRR topotest | R3 | Proposed |
| T21 | Every leaf tracks only spine1 and spine2, and both spines stop EVPN: every leaf holds its local ESs | Control plane | FRR topotest | Section 12 | Proposed |
| T22 | GR on, the restart time ends with no report from the new bgpd: record what zebra does | Control plane | FRR topotest | R2, O-7 | Proposed. Outcome depends on O-7 |
| T23 | A new ES is configured while the PE is held: the members of its PortChannel show `core-track-down` in the per-interface protodown reasons | Control plane | FRR topotest | R2 | Proposed |
| T24 | The peer group sets the flag and a member runs the `no` form: the member stays tracked | Config | FRR topotest | R1, O-4 | Proposed. Records today's inheritance |
| T25 | The flag is removed from the last tracked neighbor while the PE is held: record whether the hold clears at once | Control plane | FRR topotest | R4, O-5 | Proposed. Outcome depends on O-5 |
| T26 | Local `neighbor shutdown` on every tracked neighbor: record whether the ES ports are held | Control plane | FRR topotest | R2, O-5 | Proposed. Outcome depends on O-5 |
| T27 | Recovery order: `startupDelay` is set before `coreTrackDown` clears, and no sample shows an empty reason set | Control plane | FRR topotest | R3 | Proposed |
| T28 | Start-up delay 0: release is immediate when a tracked session comes back | Control plane | FRR topotest | R3 | Proposed |

Control-plane tests check the per-interface reason (`protodownReason` in `show interface json`) and the kernel state (`ip -d link`), not only the global `protodownReasons` list in `show evpn json`.

Existing upstream tests cover part of this area. `bgp_evpn_mh/test_evpn_mh.py::test_evpn_uplink_tracking` and its copy in `bgp_evpn_mh_v4_v6_num` check only the global `protodownReasons` list in `show evpn json`. `zebra_rib/test_zebra_rib.py::test_protodown` checks the sharp reason only. None checks per-interface protodown or the reason order on recovery.

### 13.2 System test cases

| # | Test | Traffic | Where | Requirement | Status |
|---|---|---|---|---|---|
| T13 | Bridged traffic moves to leaf2 on isolation | Bridged | sonic-mgmt | R2 | Proposed |
| T14 | IRB traffic moves to leaf2 on isolation | IRB | sonic-mgmt | R2 | Proposed |
| T15 | Anycast gateway traffic moves to leaf2 on isolation | Anycast gateway | sonic-mgmt | R2 | Proposed |
| T16 | Recovery: traffic returns to leaf1 only after the start-up delay | All three | sonic-mgmt | R3 | Proposed |
| T17 | Both leaf1 and leaf2 isolated: both hold, host1 isolated | Bridged | sonic-mgmt | Section 12 | Proposed |
| T18 | bgp container stop: no hold. Documents the restriction | Bridged | sonic-mgmt | Section 12 | Proposed |
| T19 | Warm reboot: record ES port state with and without the trigger | Bridged | sonic-mgmt | Section 10, O-9 | Proposed, measurement |
| T29 | A held team PortChannel member reaches the ASIC as down | Bridged | sonic-mgmt | R2, O-1, O-15 | Proposed. Blocked on O-1 and O-15 |

T13 to T17 and T29 depend on O-1, the path from kernel protodown to the ASIC, and on O-15 when the PortChannel is a teamd device.

T13 to T17 expect the move within the BGP hold time or the BFD detect time, whichever the tracked sessions use, and the release after the start-up delay. This document sets no other time bound.

## 14. Open items

The community decides each item below in review. An item marked "Blocks acceptance" must be settled before the design can be accepted.

| # | Open item | Section | Blocks acceptance |
|---|---|---|---|
| O-1 | Which SONiC component turns the zebra hold on a PortChannel into ASIC state? sonic-swss has no reader of kernel protodown today. sonic-buildimage#31643 and #31300 are related proposals. sonic-net/SONiC#2726 (node cost-out, open) also takes a PortChannel down, through its admin state. | 2, 7.5, 8 | Yes |
| O-2 | Does any deployment need a debounce beyond the BGP hold timer and BFD before zebra holds the ES ports? | 7.4, Appendix B | No |
| O-3 | With no session tracked, this draft proposes that the trigger is off. Should it instead count every l2vpn evpn session? | 7.6 | Yes |
| O-4 | A member inherits the flag from its peer group and cannot opt out with the standard bgpd flag handling. Should bgpd add an opt-out? Does frrcfgd follow later group changes, live and at boot? | 7.2, 9.3 | No |
| O-5 | Which events count as losing a tracked session? Does removing the last tracked neighbor clear the hold at once? Does the PE's own `neighbor shutdown` count? | 7.6, 7.7 | No |
| O-6 | bgpd accepts l2vpn evpn activation on a neighbor in any BGP instance today. Should the flag on a neighbor in an instance that does not hold EVPN be ignored, or refused? | 7.2 | No |
| O-7 | With GR on, if the restart time ends with no report from the new bgpd, should zebra hold the ports or keep the old state? Today zebra's stale-entry cleanup for EVPN, `zebra_evpn_stale_entries_cleanup()`, runs at that point and changes no protodown reason. | 7.7 | Yes |
| O-8 | On a zebra restart: does the clean-stop release reach the kernel before the dataplane stops? Is there a window after start-up before the ES configuration is applied? | 7.7 | No |
| O-9 | Measure ES port state during a SONiC warm reboot, with and without the trigger. | 10 | No |
| O-10 | Names: the bgpd flag, the ZAPI message, the CONFIG_DB field and the click command. Should the flag be an optional token on an existing command instead? | 9 | No |
| O-11 | Should "tracked session up" also need End-of-RIB from the peer, not only Established? | 7.2 | No |
| O-12 | Should the minimum number of tracked sessions up be configurable? | 7.4 | No |
| O-13 | zebra logs the kernel's refusal to clear protodown as a generic netlink error today. Should it log which other agent's reason bit blocks the clear? | 7.4 | No |
| O-14 | Should tracking be scoped per ES, or stay global as uplink tracking and the other EVPN reasons are? | 7.3 | No |
| O-15 | zebra links a member to its bond only when the kernel reports the member's slave kind as `bond`. teamd members report `team`, so on a SONiC PortChannel zebra applies the hold to no netdev today. The team driver does not accept protodown on the PortChannel device either. Should zebra treat team members as bond members, as it already treats a team device as a bond? | 2, 7.5, 8 | Yes |

## 15. References

| Reference | Link |
|---|---|
| EVPN multihoming in SONiC | https://github.com/sonic-net/SONiC/blob/master/doc/vxlan/EVPN/EVPN_VxLAN_Multihoming.md |
| Bridge-Port Protection Group FRR HLD | https://github.com/sonic-net/SONiC/pull/2576 |
| Bridge-port protection | https://github.com/sonic-net/SONiC/pull/2556 |
| SONiC node cost-out and cost-in (open) | https://github.com/sonic-net/SONiC/pull/2726 |
| Team PortChannel uplink tracking (open) | https://github.com/sonic-net/sonic-buildimage/pull/31643 |
| EVPN MH maintenance protodown reason (open) | https://github.com/sonic-net/sonic-buildimage/pull/31300 |
| FRR EVPN multihoming user guide | https://docs.frrouting.org/en/latest/evpn.html |
| RFC 7432, BGP MPLS-Based Ethernet VPN | https://www.rfc-editor.org/rfc/rfc7432 |
| RFC 8365, A Network Virtualization Overlay Solution Using EVPN | https://www.rfc-editor.org/rfc/rfc8365 |

## Appendix A. Existing behaviour read in source

Each claim about today's behaviour is listed with the function that implements it. FRR links point at FRRouting/frr commit `d32bd89081427c6d58d8413f1ef2b369a71ceb82`. Function names are stable; line numbers are not given.

| Claim | Source |
|---|---|
| zebra's protodown reasons and `ZEBRA_PROTODOWN_EVPN_ALL` | [`zebra/zebra_router.h`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_router.h): `enum protodown_reasons` |
| zebra's kernel reason bit defaults to 7 | [`zebra/zebra_router.h`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_router.h): `FRR_PROTODOWN_REASON_DEFAULT_BIT` |
| One global EVPN reason set, copied to every local ES bond and its members | [`zebra/zebra_evpn_mh.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_evpn_mh.c): `zebra_evpn_mh_update_protodown()`, `zebra_evpn_mh_update_protodown_es_all()`, `zebra_evpn_mh_update_protodown_es()`, `zebra_evpn_mh_update_protodown_bond()`, `zebra_evpn_mh_update_protodown_bond_mbr()` |
| A new local ES takes the current reason set at once | [`zebra/zebra_evpn_mh.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_evpn_mh.c): `zebra_evpn_es_local_info_set()` → `zebra_evpn_mh_update_protodown_es()` |
| Uplink hold fires only when uplinks are configured and none is up | [`zebra/zebra_evpn_mh.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_evpn_mh.c): `zebra_evpn_mh_is_all_uplinks_down()` |
| The first uplink coming back re-arms the start-up delay | [`zebra/zebra_evpn_mh.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_evpn_mh.c): `zebra_evpn_mh_uplink_oper_update()` → `zebra_evpn_mh_startup_delay_timer_start("uplink-up")` |
| The start-up delay starts at init, 180 s by default | [`zebra/zebra_evpn_mh.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_evpn_mh.c): `zebra_evpn_mh_init()`, `ZEBRA_EVPN_MH_STARTUP_DELAY_DEF` |
| A new start-up delay value restarts the timer only while it runs | [`zebra/zebra_evpn_mh.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_evpn_mh.c): `zebra_evpn_mh_startup_delay_update()` |
| zebra clears its own leftover reasons at start-up and keeps others as `EXTERNAL` | [`zebra/interface.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/interface.c): `if_sweep_protodown()`, `interface_if_protodown()`, `is_if_protodown_reason_only_frr()` |
| zebra clears its reasons on interface removal during a clean stop | [`zebra/main.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/main.c): `zebra_finalize()` → `vrf_terminate()`; [`zebra/interface.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/interface.c): `if_zebra_delete_hook()` |
| Remote EVPN state is removed on a bgpd disconnect only with GR off | [`zebra/zebra_vxlan.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_vxlan.c): `zebra_evpn_cfg_clean_up()` |
| When the GR restart time ends, zebra's EVPN stale cleanup changes no protodown reason | [`zebra/zebra_vxlan.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_vxlan.c): `zebra_evpn_stale_entries_cleanup()` |
| On reconnect, bgpd replays advertise-all-vni but sends no MH state | [`bgpd/bgp_zebra.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/bgpd/bgp_zebra.c): `bgp_zebra_connected()` → `bgp_zebra_instance_register()` |
| A peer-group member cannot turn off a default-off flag the group sets | [`bgpd/bgpd.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/bgpd/bgpd.c): `peer_af_flag_modify()` → `peer_af_flag_inherit()` |
| `address-family l2vpn evpn` and `neighbor activate` do not check the BGP instance | [`bgpd/bgp_vty.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/bgpd/bgp_vty.c): `address_family_evpn`, `neighbor_activate`; [`bgpd/bgpd.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/bgpd/bgpd.c): `peer_activate()` |
| The kernel refuses to clear protodown while a reason bit is set | Linux v6.12.41 [`net/core/rtnetlink.c`](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/net/core/rtnetlink.c?h=v6.12.41): `do_set_proto_down()` |
| zebra programs EVPN-MH protodown on bond members, not on the bond | [`zebra/zebra_evpn_mh.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_evpn_mh.c): `zebra_evpn_mh_update_protodown_es()` → `zebra_evpn_mh_update_protodown_bond()` → `zebra_evpn_mh_update_protodown_bond_mbr()` |
| zebra treats a `team` device as a bond, but maps a member to its bond only for slave kind `bond` | [`zebra/if_netlink.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/if_netlink.c): `netlink_determine_zebra_iftype()`, slave-kind check in `netlink_link_change()`; [`zebra/zebra_l2.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zebra_l2.c): `zebra_l2_map_slave_to_bond()` |
| The kernel reports a team member's slave kind as `team` | Linux v6.12.41 [`net/core/rtnetlink.c`](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/net/core/rtnetlink.c?h=v6.12.41): `rtnl_link_slave_info_fill()`; [`drivers/net/team/team_core.c`](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/net/team/team_core.c?h=v6.12.41): `DRV_NAME` |
| The team and bond drivers do not support protodown | Linux v6.12.41 [`net/core/dev.c`](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/net/core/dev.c?h=v6.12.41): `dev_change_proto_down()` needs `dev->change_proto_down`; neither `team_core.c` nor `drivers/net/bonding/bond_main.c` sets it |
| "GR off" means no BGP instance has a peer in restarting mode | [`zebra/zserv.h`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/zebra/zserv.h): `DYNAMIC_CLIENT_GR_DISABLED()`; [`bgpd/bgp_zebra.c`](https://github.com/FRRouting/frr/blob/d32bd89081427c6d58d8413f1ef2b369a71ceb82/bgpd/bgp_zebra.c): `bgp_zebra_send_capabilities()` |
| sonic-swss reads no kernel protodown state | [sonic-swss at `7bccf36f`](https://github.com/sonic-net/sonic-swss/tree/7bccf36f21bad27895f52c6872675f07a3640fb5): no reader of `IFLA_PROTO_DOWN` or the protodown reasons |

## Appendix B. Alternatives considered

Each row is another way to reach the same goal, and says why the draft does not choose it.

| Option | How it works | Why not chosen |
|---|---|---|
| Uplink tracking only (exists) | zebra holds the ES ports when every `evpn mh uplink` is down. | Misses the logical isolation cases in section 4.3. It stays, and composes with the new reason. |
| Count every l2vpn evpn session, one global knob | bgpd counts all l2vpn evpn peers. | Server VTEP sessions keep the count above zero while the fabric is lost. Kept open as the "no session tracked" behaviour (O-3). |
| An optional token on an existing command | Extend an existing EVPN MH command instead of adding a neighbor flag. | Not chosen yet. It cannot select sessions per neighbor. Kept as a CLI-shape option under O-10. |
| zebra infers isolation from the remote VTEPs it knows | No bgpd change. | zebra cannot tell "the other VTEPs went away" from "this PE lost the fabric". The session state in bgpd is the direct signal. |
| An external agent watches bgpd and sets its own kernel reason bit | Runs outside FRR. | It works, but needs polling and each distribution rebuilds it. The kernel reason mask still lets such an agent coexist with this design. |
| A hold-down timer before the hold | zebra waits a set time after the last tracked session drops, and holds only if none has come back. | A session already goes down only for the existing BGP reasons: hold-timer or BFD expiry, a NOTIFICATION, a TCP close, or the interface going down. Uplink tracking has no hold-down either. Flows hashed to the isolated PE are lost while the timer runs. Kept as a question (O-2). |
| A separate recovery timer | A new timer instead of the start-up delay. | The start-up delay already covers "wait for routes after the overlay returns". |
| Planned node cost-out (the open proposal "EVPN node cost-out and cost-in", see section 15) | An operator or orchestrator drains BGP with graceful shutdown first. It then isolates the attachments: the maintenance protodown reason for EVPN Ethernet segments, and the parent admin state from "Team PortChannel uplink tracking" for team PortChannels. | It is planned maintenance with an explicit BGP drain. Core isolation reacts to an unplanned loss of every tracked session, with no drain. Related to O-1, because both need a way to take a PortChannel down. |
