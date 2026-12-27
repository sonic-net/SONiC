# ICMP Echo Hardware Offload on the SONiC VPP Dataplane: High Level Design

## Table of Contents

1. [Revisions](#1-revisions)
2. [Scope](#2-scope)
3. [Definitions](#3-definitions)
4. [Overview](#4-overview)
5. [Requirements](#5-requirements)
6. [Architecture](#6-architecture)
7. [High Level Design](#7-high-level-design)
8. [SAI API](#8-sai-api)
9. [Configuration and Management](#9-configuration-and-management)
10. [Warm Boot and Fast Boot](#10-warm-boot-and-fast-boot)
11. [Memory and Performance](#11-memory-and-performance)
12. [Restrictions and Limitations](#12-restrictions-and-limitations)
13. [Testing](#13-testing)
14. [Open Items](#14-open-items)
15. [References](#15-references)

---

## 1. Revisions

| Rev | Date | Author(s) | Changes |
| ----- | ------ | ----------- | --------- |
| v0.1 | 12/26/2026 | Longxiang Lyu | Initial draft |

---

## 2. Scope

This document describes how SONiC-VPP implements SAI ICMP echo sessions, so that the link prober
offload of dual ToR also runs on the VPP dataplane. The SONiC side of the offload (linkmgrd,
orchagent, CLI and DB schemas) already exists. It is described in
[ICMP Hardware Offload and Protection](../dualtor/ICMP_Hardware_Offload_and_Protecion.md), called
the *generic HLD* below. This design supplies the part below orchagent: the sessions in VPP, the SAI
objects in saivpp, and the recovery when VPP fails.

The first user is the `dualtor-aa-vpp` KVM testbed of sonic-mgmt. No virtual testbed runs linkmgrd's
hardware prober today, so the PR checkers do not cover that path end to end. The design targets the
master branch.

### 2.1 In Scope

- ICMP echo sessions in VPP: sending heartbeats, consuming replies, reporting state changes and
  counting packets.
- SAI ICMP echo session objects, their state change notification and their statistics in saivpp.
- The capability report, and the fallback to the software prober when VPP cannot run the offload.
- Restart of the syncd container when the VPP process exits on its own, and `Down` states for the
  ToR's own sessions while VPP does not answer.
- The upstream fix for VPP's clock, which times the heartbeats.
- Fixes of existing defects that the offload exposes in saivpp, linkmgrd and orchagent
  ([7.10](#710-existing-defects-to-fix-first)).
- sonic-mgmt coverage on `dualtor-aa-vpp`.

### 2.2 Out of Scope

- New features in linkmgrd or orchagent, and changes to the CLI, YANG models, DB schemas or SAI
  headers.
- Active-standby ports (`dualtor-vpp`). linkmgrd's hardware prober supports active-active ports only
  (see [Open Items](#14-open-items)).
- Next hop group switchover in the dataplane
  (`SAI_ICMP_ECHO_SESSION_ATTR_SET_NEXT_HOP_GROUP_SWITCHOVER`).
- IPv6 heartbeats.

---

## 3. Definitions

| Term | Meaning |
| --- | --- |
| SoC | Processor on the SmartNIC of an active-active server. It answers heartbeats and controls the forwarding state of the server's two links. |
| Heartbeat | ICMP echo request that a ToR sends to the SoC of a mux port. |
| NORMAL session | Session with the ToR's own GUID. It sends heartbeats and watches the replies. |
| RX session | Session with the peer ToR's GUID. It only watches: the server's NIC copies every reply to both ToRs, so each ToR can see whether its peer is alive. |
| GUID, cookie | Fields of the heartbeat's payload. The GUID names the link prober that sent the heartbeat. The cookie tells offloaded heartbeats from those that linkmgrd sends itself. |
| Detection time | Time without a reply after which a session goes `Down` (`SAI_ICMP_ECHO_SESSION_ATTR_RX_INTERVAL`). linkmgrd sets it to a number of heartbeat intervals, 3 by default. |
| Software prober, hardware prober | linkmgrd's two link probers. The first sends the heartbeats from linkmgrd, the second creates ICMP echo sessions through orchagent. |
| saivpp | The VPP implementation of SAI in sonic-sairedis (`vslib/vpp`). It runs inside syncd. |
| `sonic_ext` | VPP plugin with the SONiC extensions, in sonic-platform-vpp. |
| `device-input` | VPP feature arc for packets that a port has just received, ahead of all Ethernet processing. |

---

## 4. Overview

### 4.1 Background: Existing SONiC Flow (Unchanged)

linkmgrd sends heartbeats on every mux port to decide which ToR may use the link to a server. Its
software prober sends them from linkmgrd, while the offload moves this periodic work into the
dataplane:

1. At startup, orchagent asks the SAI whether
   `SAI_SWITCH_ATTR_ICMP_ECHO_SESSION_STATE_CHANGE_NOTIFY` is implemented. It publishes the answer
   as `ICMP_OFFLOAD_CAPABLE` in `SWITCH_CAPABILITY|switch` of STATE_DB.
2. linkmgrd uses the hardware prober on a port if the switch is capable and `MUX_CABLE|<port>` has
   `prober_type` = `hardware`. Otherwise it uses the software prober.
3. The hardware prober writes a NORMAL session for the port to `ICMP_ECHO_SESSION_TABLE` in APPL_DB.
   When linkmgrd receives a reply with an unknown GUID, it has found its peer and writes the RX
   session as well.
4. `IcmpOrch` creates one SAI ICMP echo session for each entry.
5. The dataplane sends the heartbeats, watches the replies, and reports `Up` and `Down` with the SAI
   notification. `IcmpOrch` writes the state to STATE_DB, where linkmgrd reads it. When a NORMAL
   session goes `Down`, the port becomes unhealthy. For an RX session that goes `Down`, linkmgrd
   asks the SoC to set the peer's link to standby, provided that its own port is healthy and in mux
   mode `auto`.

The GUID tells the two ToRs apart. linkmgrd builds it from the low 16 bits of the ToR's Loopback3
address and the low 16 bits of the SoC's address. Both ToRs send from the same Loopback2 address, so
the SoC's replies reach both of them. The low 16 bits of their Loopback3 addresses therefore have to
differ, because a ToR takes every heartbeat with its own GUID for its own. SONiC's dual ToR testbeds
meet both conditions: Loopback2 is 10.1.0.36 on both ToRs, and Loopback3 is 10.1.0.38 and 10.1.0.39.
The software prober has the same conditions.

linkmgrd keeps a small part of the traffic in software: the replies of step 3 and the packets that
carry commands to the peer (TLV). The dataplane has to pass both to linkmgrd.

### 4.2 Gap on SONiC-VPP

saivpp has no code for ICMP echo sessions, yet it reports that it supports them.
[`SwitchVpp::queryAttributeCapability()`](https://github.com/sonic-net/sonic-sairedis/blob/851918f6f2/vslib/vpp/SwitchVpp.cpp#L1195)
answers "implemented" for every attribute that it has no rule for. The switch therefore looks
capable, and linkmgrd starts the hardware prober on every port that asks for it. Their sessions then
exist only in saivpp's object store, and nothing sends a heartbeat. A KVM DUT with a master image
(sonic-buildimage
[cbd8055](https://github.com/sonic-net/sonic-buildimage/commit/cbd805516d447590cbfaa934ee0a444a66673b2f))
and `prober_type` = `hardware` on its 24 mux ports showed:

| Observation | Stock image |
| --- | --- |
| Sessions in STATE_DB | 24 |
| Sessions with a state | 0 |
| Heartbeats sent in 5 s | 0 |
| Mux ports `unhealthy` | 24 of 24 |

A second gap matters as soon as VPP owns the session state. When the VPP process exits or hangs,
syncd hangs as well, and nothing restarts the container. With the software prober, linkmgrd notices
the failure at once, because its own heartbeats stop. The offload would leave every session `Up` in
STATE_DB, and linkmgrd would keep using ports that forward nothing (see
[7.7](#77-state-changes-and-resync) and [7.12](#712-vpp-exit)).

### 4.3 Summary of the Design

1. **VPP runs the sessions.** A new `icmp-echo` feature of the `sonic_ext` plugin sends the
   heartbeats, consumes the matching replies on `device-input`, and reports each state change over
   the VPP binary API.
2. **saivpp maps them to SAI.** It implements create, remove, set, get and statistics of
   `SAI_OBJECT_TYPE_ICMP_ECHO_SESSION`, and turns VPP's events into SAI notifications. The
   interfaces to linkmgrd, orchagent and the CLI stay as they are.
3. **The capability follows the running VPP.** saivpp reports the offload only if VPP has the
   feature and the feature is on. Otherwise linkmgrd keeps the software prober.
4. **The loss of VPP shows.** If VPP stops answering, saivpp reports the ToR's own sessions as
   `Down` within a few seconds, unless a request is already waiting for VPP
   ([7.7](#77-state-changes-and-resync)). If VPP exits, the syncd container restarts, because VPP
   becomes a critical process of `docker-syncd-vpp` ([7.12](#712-vpp-exit)). SONiC then recovers as
   it does from a syncd crash.
5. **Existing defects are fixed first.** saivpp's VPP client gets four fixes, `IcmpOrch` two and
   linkmgrd's hardware prober five ([7.10](#710-existing-defects-to-fix-first)). SONiC-VPP takes the
   upstream fix for VPP's clock ([7.5](#75-detection-time)).

---

## 5. Requirements

| ID | Requirement |
| --- | --- |
| REQ-1 | Support both session types of linkmgrd: NORMAL sessions, which send and watch, and RX sessions, which only watch. |
| REQ-2 | Report `Down` when no reply arrives for the detection time, and `Up` on the first reply after that. Report `Down` once for a new session that never gets a reply. |
| REQ-3 | Consume only the replies that belong to a session. All other packets, including the heartbeats and TLV packets of linkmgrd and its peer, must reach linkmgrd as they do today. |
| REQ-4 | Keep an installed session running in every mux state of the port, including standby. |
| REQ-5 | Do not count heartbeats or consumed replies as drops of a port. |
| REQ-6 | Do not report a false `Down` because VPP's main thread ran late, or because a reply arrived during the time-out. |
| REQ-7 | Report the offload as supported only if the running VPP can run it. Every mix of old and new VPP and saivpp versions must keep the software prober working. |
| REQ-8 | After the event connection between VPP and saivpp breaks and comes back, report the current state of every session that has one. |
| REQ-9 | Recover from a VPP exit without operator action, within the limits that systemd sets for repeated restarts ([7.12](#712-vpp-exit)). |
| REQ-10 | Change no SAI header, DB schema, YANG model or CLI, and add no feature to linkmgrd or orchagent. Fixes of their existing defects are separate changes ([7.10](#710-existing-defects-to-fix-first)). |
| REQ-11 | Add no cost to ports without a session. |
| REQ-12 | If VPP has exited or stops answering, report the ToR's own sessions as `Down` until it answers again, so that its ports do not look healthy. A VPP that stops answering is reported after 2 to 4 s. |

**Exemptions.** The generic HLD aims at detection times below 10 ms. This design allows them, but a
KVM testbed cannot keep them reliably (see [11.3](#113-detection-and-recovery-time)). REQ-6 and
REQ-12 are not met if a request of orchagent is open when VPP stops answering: the `Down` states
then arrive only after VPP has answered (see [7.7](#77-state-changes-and-resync)).

---

## 6. Architecture

```mermaid
flowchart TB
  L["linkmgrd<br/>(mux)"]
  O["orchagent<br/>(swss)"]
  S["saivpp<br/>(syncd)"]
  P["VPP, sending<br/>(syncd)"]
  I["VPP, receiving<br/>(syncd)"]
  N["SoC"]
  L -- "session (APPL_DB)" --> O
  O -- "create, set, remove (SAI)" --> S
  S -- "add, update, delete<br/>(binary API)" --> P
  P == "heartbeat" ==> N
  N == "reply" ==> I
  I -. "arrival time,<br/>wake-up" .-> P
  P -. "state event<br/>(binary API)" .-> S
  S -. "notification (SAI)" .-> O
  O -. "state (STATE_DB)" .-> L
  classDef new fill:#d5f5d5,stroke:#2e7d32,color:#000
  class S,P,I new
```

Green marks new code, and the names in parentheses are containers. In VPP, the process
`sonic-ext-icmp-echo-process` does the sending ([7.3](#73-sending-heartbeats)) and the node
`sonic-ext-icmp-echo-input` does the receiving ([7.4](#74-receiving-replies)).

| Component | Repository | Change | Responsibility |
| --- | --- | --- | --- |
| `sonic_ext` plugin, feature `icmp-echo` | sonic-platform-vpp | New | Session table, heartbeats, reply matching, detection time, state events, packet counts |
| VPP library `vppinfra` | sonic-platform-vpp (`vppbld/patches`) | Changed | Upstream fix for VPP's clock |
| `docker-syncd-vpp` | sonic-platform-vpp | Changed | Restart the container when VPP exits |
| `SwitchVpp`, ICMP echo sessions | sonic-sairedis (`vslib/vpp`) | New | SAI object, capability, notification, statistics, resync, report of a lost VPP |
| `SaiVppXlate` | sonic-sairedis (`vslib/vpp/vppxlate`) | Changed | Messages of the new binary API, detection of a lost VPP, four fixes of the VPP client |
| Hardware prober of linkmgrd, `IcmpOrch` | sonic-linkmgrd, sonic-swss | Fixed | Seven defects on every platform |
| `SwitchOrch`, CLI | sonic-swss, sonic-utilities | None | As on hardware platforms |
| `dualtor-aa-vpp` testbed | sonic-mgmt | Changed | Run with `prober_type` = `hardware` |

---

## 7. High Level Design

The feature is built into SONiC. It is not an Application Extension. Its code runs only on
`asic_type` = `vpp`, while the fixes in linkmgrd and `IcmpOrch`
([7.10](#710-existing-defects-to-fix-first)) apply to every platform. Neither adds a container,
package, service or Linux kernel dependency.

### 7.1 Sessions in VPP

The plugin keeps a table of sessions with these fields:

| Field | SAI attribute | Notes |
| --- | --- | --- |
| `session_id` | OID of the SAI object | Key of every message and event. syncd does not reuse an object ID while it runs, so a late event cannot reach a newer session. |
| `sw_if_index` | `PORT` | A physical port |
| `guid`, `cookie` | `GUID`, `COOKIE` | Unique together with the port |
| `src_ip`, `dst_ip` | `SRC_IP_ADDRESS`, `DST_IP_ADDRESS` | IPv4 |
| `src_mac`, `dst_mac` | `SRC_MAC_ADDRESS`, `DST_MAC_ADDRESS` | Used as given, without a route or neighbor lookup |
| `tos`, `ttl` | `TOS`, `TTL` | 0 and 255 by default |
| `tx_interval_usec` | `TX_INTERVAL` | Heartbeat interval, 0 for an RX session |
| `rx_interval_usec` | `RX_INTERVAL` | Detection time |

A session has three states:

```mermaid
stateDiagram-v2
  [*] --> INIT: session added
  INIT --> UP: reply
  INIT --> DOWN: detection time over
  UP --> DOWN: detection time over
  DOWN --> UP: reply
```

Each change to `UP` or `DOWN` sends one event. `INIT` means that the first detection time is still
running, and VPP does not report it.

`INIT` serves REQ-2. `IcmpOrch` adds a new session to STATE_DB without a state, and linkmgrd waits
for the first one. A session that never gets a reply therefore has to report `DOWN` once, or
linkmgrd would never learn that the SoC is silent. Reporting `DOWN` right at creation would be wrong
as well: linkmgrd re-creates its sessions during normal operation, and each time a healthy port
would look failed.

The main thread owns the session table, and VPP's barrier stops the workers while a session is
added, updated or deleted. A worker writes only the arrival time and the packet count of a session,
with atomic operations. If VPP deletes an interface, the plugin deletes its sessions as well,
without an event, because the interface index can come back as another port. A heartbeat that is
already on its way to this port is dropped ([7.3](#73-sending-heartbeats)).

### 7.2 VPP Binary API

| Message | Purpose |
| --- | --- |
| `sonic_ext_icmp_echo_session_add` | Add a session and send its first heartbeat |
| `sonic_ext_icmp_echo_session_update` | Change the intervals, TOS and TTL. The session keeps its state, and its detection time starts again. |
| `sonic_ext_icmp_echo_session_del` | Delete a session, without an event |
| `sonic_ext_icmp_echo_session_dump`, `_details` | Read the state and packet counts of one session or of all |
| `want_sonic_ext_icmp_echo_events` | Subscribe to state events |
| `sonic_ext_icmp_echo_event` | A session's new state |

The messages have their own file, `sonic_ext_icmp_echo.api`. VPP registers the messages of an API
file under a name that contains the file's checksum, and saivpp looks up that name. A message added
to the existing `sonic_ext.api` would therefore break every saivpp built against the older file.
With a separate file, an older saivpp ignores the new messages, and a newer saivpp can tell that an
older VPP does not have them (REQ-7).

saivpp receives the events over VPP's API socket. A client that uses shared memory instead misses
events while its queue is full, because the main thread must not wait for it. As with VPP's own
events, a client with a private memory segment cannot read them.

### 7.3 Sending Heartbeats

An offloaded heartbeat has the format that the generic HLD defines, 66 bytes in total:

| Offset | Bytes | Content |
| --- | --- | --- |
| 0 | 14 | Ethernet header with the session's MAC addresses, type 0x0800 |
| 14 | 20 | IPv4 header with the session's addresses, TOS and TTL, protocol ICMP |
| 34 | 8 | ICMP echo request, code 0, identifier 0, sequence number 0 |
| 42 | 4 | Cookie |
| 46 | 4 | Version, 0 |
| 50 | 8 | GUID |
| 58 | 8 | Payload sequence number, 0 |

The identifier and the version have to stay 0, because linkmgrd ignores an offloaded heartbeat with
other values. This matters for the replies that linkmgrd uses to find its peer. The frame ends after
the payload. It carries no TLV, and linkmgrd does not look for one in an offloaded heartbeat.

The plugin builds the frame when a session is added or updated. `sonic-ext-icmp-echo-process`, a
process node on VPP's main thread, sends a copy in every interval. One process serves all sessions,
as in VPP's own BFD implementation, and it sleeps until the next heartbeat or deadline is due.

- **Schedule.** The first heartbeat leaves at once, also after a change of the interval, and the
  later ones at multiples of the interval. Sessions with the same interval thus share one wake-up of
  the main thread. Two heartbeats are never planned more than one interval apart, because the peer
  ToR could take a longer pause for a failure.
- **Output.** The frame goes straight to the output node of the port, so a session needs neither a
  route nor a neighbor entry. The heartbeats therefore stay on the port in standby (REQ-4), although
  orchagent then points the SoC's address in VPP to the tunnel to the peer ToR. An API request can
  delete the port before the output node runs. In this case, the port's own node drops the frame,
  while the common node, `interface-output`, would read data that VPP has freed.
- **Port down.** The process sends nothing on a port that is down, because VPP would count the frame
  as a drop of the port (REQ-5). The session goes `DOWN` when its detection time is over.

### 7.4 Receiving Replies

`sonic-ext-icmp-echo-input` is a feature node on the `device-input` arc. The plugin enables it only
on ports that have a session (REQ-11). It runs before `sonic-ext-capture`, `sonic-ext-host-xc`,
`sflow`, `span-input` and `ethernet-input`. A consumed reply therefore passes no VLAN, ACL or CoPP
processing, and port mirroring and sFlow do not see it. The mux state does not affect the replies
(REQ-4), because orchagent installs no ACL that drops the traffic of an active-active port in
standby
([active-active HLD, 3.8.4](../dualtor/active_active_hld.md#384-skip-adding-ingress-drop-acl)).

A packet is a reply to a session of the port if it meets all of these conditions:

| Header | Condition |
| --- | --- |
| Ethernet | Untagged, type IPv4 |
| IPv4 | No options, no fragment, protocol ICMP, source and destination are the session's destination and source |
| ICMP | Echo reply, code 0 |
| Payload | Cookie and GUID of the session |
| Lengths and checksums | The IPv4 packet is complete and holds the payload up to the GUID. The IPv4 header checksum and the ICMP checksum are correct. |

The node checks the lengths and checksums itself, because no later node sees a reply that it
consumes. A damaged reply does not count for the session, and `vppctl show errors` counts it.

For a reply, the node counts the packet, stores the arrival time and frees the buffer. It does not
send the buffer to `error-drop`, where VPP would count it as a drop of the port (REQ-5). The node
then reads the state of the session. If the session is not `UP`, the node wakes the main thread,
which changes the state and sends the event. The wake-up is an interrupt to a node on the main
thread (`sonic-ext-icmp-echo-wake`). An RPC to the main thread would stop all workers for each state
change.

Every other packet, including a damaged reply, passes unchanged and takes the path that it takes
today (REQ-3). Packets with linkmgrd's software cookie pass because the cookie differs. Replies with
the GUID of an unknown peer pass because no session has that GUID yet.

### 7.5 Detection Time

A session goes `DOWN` when the time since its last reply reaches the detection time. Before the
first reply, the time counts from the creation of the session. Four rules prevent a false `DOWN`
(REQ-6):

- **One clock.** The worker records the raw CPU clock when a reply arrives, and the main thread
  converts it to its own time. VPP keeps a separate time per thread (`vlib_time_now()`). It aligns
  these times whenever it stops the workers, but it never sets a worker's time back, so a worker can
  be ahead of the main thread.
- **A reply during the time-out is not lost.** At the deadline, the main thread stores `DOWN` first
  and reads the arrival time afterwards. The worker does the reverse: it stores the arrival time and
  then reads the state ([7.4](#74-receiving-replies)). All four accesses are sequentially
  consistent, so at least one thread sees what the other one stored. Either the main thread sees the
  reply and withdraws the `DOWN` before it sends an event, or the worker sees `DOWN` and wakes the
  main thread, which then reports `UP` as well.
- **NORMAL sessions: a late main thread is not silence.** While the main thread is busy, it sends no
  heartbeats, so missing replies say nothing about the SoC. If the process wakes up later than
  planned, it extends the running detection time of each NORMAL session by the delay, up to one full
  detection time from the wake-up. The time between the wake-ups still counts, so constant delays do
  not hide a failed SoC.
- **RX sessions: the delay counts, but queued replies get a chance.** The peer ToR sends its
  heartbeats regardless of the local main thread, so the delay is real silence. Replies may still
  wait in the port's queue, however, because VPP stops its workers while it handles most API
  requests. After a late wake-up, an RX session therefore gets a grace period before it can go
  `DOWN`: the length of the delay, but at most a third of the detection time. With linkmgrd's
  default settings, that third is one heartbeat interval of the peer. A session gets at most three
  grace periods until its next reply, so constant delays do not hide a failed peer either.

The last two rules also apply to the first wake-up after a session is added or updated. VPP handles
that request on the same thread, and other requests may follow before the process runs.

For example, the detection time is 300 ms, the last reply arrives at 0 ms, and the main thread wakes
up at 350 ms instead of 100 ms. Without another reply, an RX session goes `DOWN` at 450 ms and a
NORMAL session at 550 ms. If the detection time was already over at the planned wake-up, a session
of either type goes `DOWN` at once.

Constant delays postpone the `DOWN`, but they do not prevent it. In a test that stopped VPP for 150
ms again and again, with 2 ms in between, the RX session went `DOWN` after 457 ms and the NORMAL
session after 609 ms.

`show sonic-ext icmp-echo` reports how often the main thread was more than 1 ms late, and the
longest delay.

**VPP's time has to run evenly.** With the offload, the heartbeats follow VPP's clock instead of the
kernel's. VPP derives its time from the CPU's cycle counter and corrects the rate every 8 to 16 s,
so that it keeps up with the kernel's clock. In the version that SONiC-VPP pins, each correction
also makes the time jump, by about the uptime multiplied by the change of the rate. A jump forward
looks like a late main thread, which the rules above cover. After a jump back, every timer in VPP
waits until the time has caught up, and the plugin cannot prevent that. The next heartbeat is late
by the length of the jump. If the gap between two heartbeats exceeds the detection time, the RX
session of the peer ToR goes `DOWN` although nothing has failed.

An NTP correction can cause such a gap once VPP has been up for some hours. To estimate the jumps,
the clock of the KVM host was recorded for 15 minutes, with one NTP correction in it, and replayed
through a model of the pinned clock code. The largest jump back was 140 ms after 1 hour of uptime,
274 ms after 2 hours and 3.2 s after a day.

Upstream VPP
[fixed this in October 2026](https://github.com/FDio/vpp/commit/7d65ef4b8a29db95c4b3c230eaf8b26e34c77e68)
and now corrects its time gradually. With the fix, the same recording causes no jump at any uptime.
SONiC-VPP needs the fix before the offload ([7.14](#714-files-changed-and-merge-order)). The plugin
tests run VPP's own check of its clock, so the CI of sonic-platform-vpp rejects a VPP package that
has the feature but not the fix.

### 7.6 SAI Sessions in saivpp

A new file, `vslib/vpp/SwitchVppIcmpEcho.cpp`, handles the SAI object:

| SAI call | Action |
| --- | --- |
| Create | Check the attributes ([8](#8-sai-api)), find the VPP interface of the port, add the session in VPP, store the object with `STATE` = `DOWN` |
| Remove | Delete the session in VPP, then the object |
| Set `TX_INTERVAL`, `RX_INTERVAL`, `TOS` or `TTL` | Update the session in VPP, then the object |
| Set `STATS_COUNT_MODE` | Store a mode that includes packets ([8](#8-sai-api)), refuse the others |
| Set any other attribute | `SAI_STATUS_NOT_SUPPORTED` |
| Get | Read the object. `STATE` is the last state that saivpp reported. |
| Get statistics | Read the packet counts from VPP ([7.9](#79-counters)) |

Create registers an undo action with `VppTransaction`
([SAI transactions in saivpp](vpp-sai-transaction.md)). If a later step fails, saivpp deletes the
VPP session again.

Each request to VPP carries its own context, and saivpp waits for the reply with that context. A
late reply to an earlier request thus cannot end the request with a wrong result.

As for every request of saivpp, the wait has no limit while VPP sends nothing, because VPP's client
library returns only when a message arrives. [7.7](#77-state-changes-and-resync) covers what
linkmgrd sees in the meantime, and [12](#12-restrictions-and-limitations) what follows when
orchagent stops waiting for syncd after 60 s. saivpp gives up on a request only if VPP first sends
other messages, for example the rest of an earlier dump, and the reply is then still missing after 1
to 10 s. VPP handles such a request later, in the order of the requests:

- After a create, saivpp asks VPP to delete the session again and returns
  `SAI_STATUS_INSUFFICIENT_RESOURCES`, which makes orchagent repeat the create.
- A remove counts as done, and a set as applied.

### 7.7 State Changes and Resync

```mermaid
sequenceDiagram
  participant L as linkmgrd
  participant O as orchagent
  participant S as syncd (saivpp)
  participant V as VPP
  participant N as SoC
  L->>O: APPL_DB: NORMAL session
  O->>S: create ICMP echo session
  S->>V: session_add
  V->>N: heartbeat
  N->>V: reply
  V-->>S: event UP
  S-->>O: notification UP
  O-->>L: STATE_DB: Up
  loop every interval, in VPP only
    V->>N: heartbeat
    N->>V: reply
  end
  Note over V,N: replies stop, detection time passes
  V-->>S: event DOWN
  S-->>O: notification DOWN
  O-->>L: STATE_DB: Down
  L->>N: set this ToR's link to standby (ycabled, gRPC)
```

saivpp receives the events on the VPP connection that already carries link and BFD events. The
*event thread* reads this connection and only queues the events. vslib's event queue thread then
applies them under vslib's API mutex: it updates `STATE` and sends the SAI notification, as it does
for BFD. It ignores an event for a session that has just been removed. A resync or a loss of VPP can
change all sessions at once. Each of them sends a single notification for all sessions, while BFD
sends one per session.

**Loss of VPP.** When no event has arrived for 2 s, the event thread sends VPP a ping. VPP counts as
lost if it closes the connection or sends nothing for another 2 s, so a hang is reported after 2 to
4 s. A closed connection means that VPP has exited, because VPP itself closes only connections that
no longer work. The event thread then reports every NORMAL session as `Down` (REQ-12). It does so
before anything that can wait for VPP, such as a new connection. In the prototype, all ports were
`unhealthy` 2.6 to 4.5 s after a hang or a crash, and within 1.5 s after a kill. This report has six
properties:

- **It bypasses the event queue.** The queue can be stuck behind a thread that polls port counters,
  because that thread holds the API mutex while it waits for VPP. The event thread therefore has its
  own list of the NORMAL sessions, with a separate lock, and calls syncd's notification callback
  itself.
- **It is one notification.** linkmgrd answers the first `Down` with requests that a lost VPP cannot
  handle, and syncd delivers no further notification while such a request waits.
- **It also goes through the event queue.** The queue can still hold an `Up` from before the loss.
  The second report comes after it, and it also sets `STATE` of the sessions.
- **It leaves out the RX sessions.** linkmgrd would answer their `Down` with a command that sets the
  peer's link to standby, although the peer may be the only ToR that still forwards.
- **A pause of the whole VM does not trigger it.** saivpp counts 20 intervals of 100 ms without
  data, and a pause of any length counts as one of them.
- **An open request delays it.** syncd handles requests and notifications one at a time. If
  orchagent has a request open when VPP hangs or crashes, or sends one before the report, the report
  stays in syncd until VPP answers or the container exits. A faster way through syncd would not
  help, because orchagent handles no notification while it waits for the answer. If VPP runs on, the
  late report still takes all ports through standby, for up to 2 s. This is accepted, because the
  peer ToR has set these links to standby at the SoCs during the hang: the report makes linkmgrd set
  them active again at once instead of after up to 10 s ([12](#12-restrictions-and-limitations)).

**Resync.** VPP drops an event when nobody is connected to receive it. saivpp replaces a closed
connection right after the report. It keeps a silent one, which works again as soon as VPP runs on,
and replaces it only after about a minute, in case the connection itself is broken. After it has
subscribed on a new connection, and after the first answer of a VPP that was lost, saivpp dumps all
sessions and reports each one that is `UP` or `DOWN` (REQ-8). It skips a session that is still in
`INIT`: VPP reports that session with its first reply or at the end of its detection time. A session
that is missing in VPP counts as `DOWN`. If the dump fails, saivpp repeats it within a second,
together with the BFD resync. A repeated state has no effect, because `IcmpOrch` ignores a
notification without a change.

### 7.8 Capability and Fallback

When orchagent queries `SAI_SWITCH_ATTR_ICMP_ECHO_SESSION_STATE_CHANGE_NOTIFY`, saivpp asks VPP. The
answer is `true` only if VPP has the new API, the `icmp-echo` feature is on, and VPP has accepted
saivpp's subscription to the events, because linkmgrd would not notice a failure without them. Which
prober runs in the end depends on the versions of saivpp and VPP:

| saivpp | VPP | `ICMP_OFFLOAD_CAPABLE` | Result with `prober_type` = `hardware` |
| --- | --- | --- | --- |
| With ICMP echo sessions | New, feature on | `true` | Hardware prober |
| With ICMP echo sessions | New, feature off | `false` | Software prober |
| With ICMP echo sessions | Old | `false` | Software prober |
| With the corrected answer only | Old or new | `false` | Software prober |
| Today's | Old or new | `true` | Sessions without heartbeats, as today |

An image with today's saivpp cannot protect itself, because it claims the offload. It meets
`prober_type` = `hardware` when a testbed is deployed with an older image, or when somebody installs
an older image over a newer one, because the installer takes the configuration over. Three measures
keep the software prober in these cases (REQ-7):

- **Correct the answer first.** The first change to merge
  ([7.14](#714-files-changed-and-merge-order)) makes saivpp report the offload as not implemented.
  It needs nothing from VPP, so release branches can take it as well. An image with this change is
  safe with either value of `prober_type`.
- **Check the image before setting `hardware`.** sonic-mgmt sets the value in two places: when it
  generates the golden configuration, and for the `--prober_type` option of the tests. For a VPP
  switch, both first check that the image's `docker-syncd-vpp` contains
  `sonic_ext_icmp_echo.api.json`, which works even before syncd runs. If the file is missing, the
  deployment sets `software`, and tests that ask for `hardware` are skipped. On a branch that has
  the feature, a missing file is an error, and a test case reports it
  ([13.3](#133-sonic-mgmt-tests)).
- **Switch the prober before a rollback.** Before an image without the corrected answer is installed
  on a testbed with the hardware prober, `config muxcable probertype software all` and
  `config save -y` make the configuration safe for it. The first command changes only ports that
  have an entry in `MUX_CABLE_TABLE` of STATE_DB, and it reports success in any case. Before the
  save, every `MUX_CABLE` entry in CONFIG_DB therefore has to show `software`.

**Two ToRs with different probers.** Each ToR chooses its prober on its own, so after a fallback one
ToR can use the hardware prober while the other one uses the software prober. Both still notice when
the other one fails:

- The ToR with the software prober has no sessions in VPP. All replies reach its linkmgrd, which
  accepts the heartbeats of both probers.
- The ToR with the hardware prober creates no RX session for such a peer. Its linkmgrd receives the
  peer's heartbeats itself and detects their loss with a timer, which needs a fix
  ([7.10](#710-existing-defects-to-fix-first)). If an RX session is left from before a restart of
  linkmgrd, the first heartbeat of the software prober removes it, and linkmgrd ignores its states
  from then on. Otherwise `IcmpOrch` could publish its `Down` again, for example after a change of
  the intervals, and linkmgrd would set a working peer to standby. When the peer returns to the
  hardware prober, linkmgrd creates the session again and follows it.

With the fix and heartbeats of 100/300 ms, the SoC learns about the loss of the peer after a median
of about 300 to 370 ms in each of the four combinations.

**A change of the prober needs `config reload`.** linkmgrd reads `prober_type` only when it starts,
on every platform. A restart of the mux container alone is not enough: the sessions of the hardware
prober stay in the dataplane, and their RX sessions go on consuming the heartbeats of a peer ToR
that uses the hardware prober. The software prober then takes a working peer for lost. In a test
with 24 ports, linkmgrd told all 24 SoCs to set the link of the working peer to standby.
`config reload` removes the sessions.

saivpp also reports `SAI_ICMP_ECHO_SESSION_ATTR_SELECTIVE_COUNTER_LIST` as not implemented.
orchagent then uses its native counter back-end, which reads the statistics of the session.

### 7.9 Counters

VPP counts the heartbeats sent and the replies consumed by each session. saivpp returns them as
`SAI_ICMP_ECHO_SESSION_STAT_OUT_PACKETS` and `SAI_ICMP_ECHO_SESSION_STAT_IN_PACKETS`. The existing
commands work: `counterpoll icmp enable` starts the polling, and `show icmp stats` shows the
packets, with `N/A` for bytes, as with any native back-end. saivpp implements only the read mode of
the statistics. SONiC does not need the clear modes, because `sonic-clear icmp counters` stores a
baseline in the CLI. syncd reads the sessions one by one, because the virtual switch has no bulk
statistics for any object.

### 7.10 Existing Defects to Fix First

The offload runs into eleven defects that exist today. Their fixes do not depend on it, so they
merge first ([7.14](#714-files-changed-and-merge-order)).

Four are in saivpp's VPP client, `SaiVppXlate.c`:

- **The client setup runs once per thread.** `init_vpp_client()` connects to VPP and fills
  process-wide tables, but it remembers per thread whether it has run. Today only syncd's main
  thread calls it. ICMP session counters are read on a flex counter thread, which would run the
  setup a second time, empty the interface tables and fail to connect. The attempt would repeat on
  every poll, and each one allocates a new heap of 128 MB, until syncd crashes. With the fix, the
  client has one flag per process, protected by a mutex.
- **The event thread can wait forever.** If VPP closes the event connection or sends only a part of
  a message, the read in VPP's client library does not return, and the thread keeps the lock that
  every request needs. The resync of [7.7](#77-state-changes-and-resync) would never start, and
  syncd would stop answering orchagent. With the fix, saivpp reads this connection itself: it never
  waits longer than a time limit, treats a closed connection as an error, and keeps an incomplete
  message until the rest arrives. The request for the speed of a port that comes up moves to the
  event queue thread. Only the first exchange on a new connection still uses the library's read,
  which has no time limit. By then, saivpp has reported the loss and holds no lock. A VPP that hangs
  answers when it runs on, and one that has exited restarts the container ([7.12](#712-vpp-exit)).
- **Request contexts run out.** The context of a request contains the use count of its slot. The
  count does not wrap at its 24 bits, so after 2^24 uses of a slot, no reply finds its request any
  more. Each counter read of a session is one use. 48 sessions reach the limit after 40 days at the
  default polling interval of 10 s, and after 4 days at the shortest one, 1 s. The fix wraps the
  count.
- **A late reply can answer the query of a feature.** saivpp asks VPP once whether a `sonic_ext`
  feature such as `icmp-echo` is on, and takes the first reply that arrives for the answer. If an
  earlier request has timed out, its late reply reads as "off", and saivpp keeps this answer until
  syncd restarts. With the fix, only the reply to the query itself counts.

The other seven affect the hardware prober on every platform. Two are in orchagent:

- **`IcmpOrch` publishes a state only when it changes.** While linkmgrd starts, it can create its
  own session, remove it and create it again. If orchagent sees the last two requests as one,
  nothing changes for it, and it publishes no state. The earlier state is lost on linkmgrd, which
  ignores it while its heartbeats are suspended, so the port stays `unhealthy`. In the prototype,
  this hit 8 of 360 ports in 15 restarts of the mux container and 21 of 360 ports in 15 restarts of
  linkmgrd, but none with the software prober. The fix publishes the current state again when a
  request changes nothing. With this fix and those in linkmgrd, all 720 ports became `healthy`. The
  same has to hold after a change of the intervals, for which linkmgrd writes only these two fields.
  Today, `IcmpOrch` then forgets all other fields of the session and refuses the next complete
  request, so the fix also keeps those fields. One case remains, as on every platform: if linkmgrd
  creates the session again with another MAC or IP address and orchagent sees the two requests as
  one, it refuses the new address. The session keeps the old one until linkmgrd removes it the next
  time, for example on a change to standby. With the default settings, only a new `soc_ipv4` address
  leads to this.
- **`IcmpOrch` keeps a session whose removal timed out.** orchagent gives up on a request after 60
  s, for example while VPP hangs, but syncd still completes it later. If the request was the removal
  of a session, `IcmpOrch` keeps the session in its tables although VPP no longer has it. linkmgrd's
  next request then only updates it, so its port stays `unhealthy`. At the next removal, syncd does
  not know the session any more and stops. In the prototype, a hang of 70 s during a removal led to
  both. With the fix, `IcmpOrch` also forgets the session if the removal returns
  `SAI_STATUS_FAILURE`, the status of a time-out, and linkmgrd's next request creates a new one.
  After any other error it keeps the session, as today. All 24 ports were `healthy` after each of
  three such hangs, and syncd kept running. A SAI can return this status for a removal that really
  failed as well. The dataplane then keeps the old session without an owner. If it refuses
  duplicates, it also rejects linkmgrd's next request, and this port stays `unhealthy` until
  `config reload`. This is the smaller damage: a request for a session that syncd does not know
  stops syncd for all ports.

Five are in linkmgrd:

- **Changes of the peer's state get lost** while linkmgrd's own heartbeats are suspended or shut
  down, for example during a change to standby. A wrong state then stays until the next change. The
  fix drops only changes of its own session.
- **The loss of a peer with the software prober goes unnoticed.** The RX session covers only
  heartbeats of the hardware prober. linkmgrd receives the others itself, but the timer that should
  detect their loss either does not start or has no effect. In the prototype, linkmgrd missed 12 of
  12 losses, and with the fix it reported 12 of 12. The fixed timer counts a loss only if no
  heartbeat has arrived since it last expired. An RX session that is left from before a restart is
  removed, and its states no longer count ([7.8](#78-capability-and-fallback)).
- **A failed session can still make the link active.** When a session comes up, linkmgrd waits one
  more interval before it treats the link as active. If the session goes `Down` during this wait,
  linkmgrd cancels the wait, but the handler of the cancelled wait makes the link active anyway.
  When linkmgrd replaces the session, the old wait goes on and can make the link active before the
  new session has a reply. The fix ends the wait in both cases.
- **The mux port races with the prober.** linkmgrd has several threads and keeps the work of one
  object in order with a queue, a Boost.Asio strand. The heartbeats and timers of the prober have a
  queue of their own, but linkmgrd handles the session states and restarts the read of heartbeats in
  the queue of the mux port. Two threads can therefore change the same timer or the same receive
  buffer at once. The fix moves both tasks to the prober's queue, keeps their order, and makes the
  flags that both queues use atomic.
- **`interval_v6` changes IPv4 sessions.** When `interval_v4` or `interval_v6` changes, linkmgrd
  sets the intervals of all sessions. In the prototype, `interval_v6` = 1000 slowed all 48 IPv4
  sessions down to 1000 / 3000 ms. The fix applies each setting to the sessions of its own address
  family.

### 7.11 Failure Handling

| Failure | Behavior |
| --- | --- |
| The SoC stops replying | The NORMAL session goes `Down` after the detection time |
| The peer ToR fails | The RX session goes `Down` after the detection time |
| The port goes down | VPP sends no heartbeats on it, and its sessions go `Down` after the detection time |
| The default route is lost | Unless the mux mode is `active` or `manual`, linkmgrd removes the NORMAL session until the route is back, just as the software prober stops its heartbeats. The port is `unhealthy` and in standby, and the RX session of the peer ToR goes `Down`. |
| VPP's main thread is late | The delay does not count as silence of the SoC, and an RX session gets a grace period for queued replies ([7.5](#75-detection-time)). The heartbeats of this ToR leave late as well, however. A delay of more than the detection time minus one interval, 200 ms with the default settings, takes the RX sessions of the peer ToR `Down`, and the peer asks the SoCs to set this ToR's links to standby. VPP logs a warning for such a delay ([9.5](#95-debugging)). |
| NTP corrects the kernel's clock | With the upstream fix, VPP's time follows gradually, which changes the heartbeat interval by less than 1% ([7.5](#75-detection-time)) |
| VPP has no free packet buffer | It skips the heartbeat, counts it in `show errors`, and sends the next one on schedule |
| A reply is damaged | It does not count, as if it had been lost ([7.4](#74-receiving-replies)) |
| VPP cannot run a session | Create returns an error, and orchagent logs it and drops the entry. linkmgrd asks for no such session today. |
| The event connection breaks | This counts as a loss of VPP. saivpp reports the ToR's own sessions as `Down`, reconnects and resyncs all states ([7.7](#77-state-changes-and-resync)). |
| linkmgrd restarts | It writes its NORMAL sessions again. The GUIDs come from IP addresses, so the keys stay the same, and `IcmpOrch` publishes the current states again ([7.10](#710-existing-defects-to-fix-first)). The RX sessions stay, and linkmgrd reads their states from STATE_DB. It does not act on a peer that fails during the restart ([12](#12-restrictions-and-limitations)). |
| The mux container stops | The sessions stay, so VPP keeps sending heartbeats and the peer ToR sees no failure. `mux.service` sets this ToR's ports to standby, as it does today. |
| VPP hangs, or its main thread is late by more than 2 to 4 s | saivpp reports the ToR's own sessions as `Down` until VPP runs on. An open request delays the report until then ([7.7](#77-state-changes-and-resync)). The peer ToR misses the heartbeats and asks the SoCs to set this ToR's links to standby. Nothing restarts a hung VPP, as today, and after 60 s orchagent gives up on an open request ([12](#12-restrictions-and-limitations)). |
| VPP exits or crashes | saivpp reports the ToR's own sessions as `Down`, but an open request delays the report ([7.7](#77-state-changes-and-resync)). SONiC then restarts the containers, within the limits of [7.12](#712-vpp-exit). |

On every platform, linkmgrd leaves its sessions in place when it stops, and the dataplane keeps
sending. With the software prober, a stopped mux container has two effects: the peer ToR misses the
heartbeats, and
[`mux.service`](https://github.com/sonic-net/sonic-buildimage/blob/cbd805516d447590cbfaa934ee0a444a66673b2f/files/build_templates/mux.service.j2)
runs `write_standby.py`. Only the second one is left with the hardware prober. In the prototype, the
SoCs received the standby command for all 24 ports 2 s after `systemctl stop mux`, while the
heartbeats went on.

### 7.12 VPP Exit

VPP runs in the syncd container as a child of the supervisord program `vpp_init.sh`. If VPP exits on
its own, supervisord starts it again within seconds, with empty tables. saivpp opens its command
connection only once, so its next request reads from the closed socket. VPP's client library then
loops forever, since it treats the end of the stream as "no data yet". syncd spins at about 100%
CPU, orchagent's requests time out, and nothing recovers until syncd restarts.

Today's images behave the same way. The offload alone would change what linkmgrd sees:

| VPP exit without this design's change | Software prober | Hardware prober |
| --- | --- | --- |
| Heartbeats | Stop | Stop |
| What linkmgrd sees | Its own heartbeats fail | The last reported state, `Up` |
| Mux ports | 24 of 24 `unhealthy` within 1 s | 24 of 24 still `healthy` after 2 minutes |

A ToR that forwards nothing must not look healthy. saivpp therefore reports the loss of VPP
([7.7](#77-state-changes-and-resync)), and VPP becomes a critical process of the container:

- `docker-syncd-vpp/critical_processes` lists `program:vpp_init.sh`.
- `vpp_init.sh` returns an error whenever VPP ends, even if VPP itself exited with status 0.
  [`supervisor-proc-exit-listener`](https://github.com/sonic-net/sonic-buildimage/blob/cbd805516d447590cbfaa934ee0a444a66673b2f/src/sonic-supervisord-utilities/scripts/supervisor-proc-exit-listener)
  acts only on unexpected exits.
- `vpp_init.conf` sets `autorestart=false`, as syncd's entry does. Otherwise supervisord would start
  an empty VPP while the container stops. It also sets `startsecs=0`, as linkmgrd's entry in
  `docker-mux` does. Otherwise supervisord would retry a VPP that exits within its first second, and
  give up after three retries without telling the listener. The container would then run on without
  VPP.

The listener then stops the container, and SONiC restarts swss, syncd and mux as after a syncd crash
(REQ-9). This applies to every SONiC-VPP topology, also without the offload. `docker-syncd-brcm`
handles its `dsserve` process
[in the same way](https://github.com/sonic-net/sonic-buildimage/blob/cbd805516d447590cbfaa934ee0a444a66673b2f/platform/broadcom/docker-syncd-brcm/critical_processes).
As for every critical process, `auto_restart` has to be enabled for syncd in the `FEATURE` table,
which is the default. If it is disabled, VPP stays down, and the listener logs an error every
minute. systemd allows `swss` and `mux` three starts within 20 minutes, and each VPP exit takes one
of them. If VPP exits more often in that time, the recovery needs `systemctl reset-failed`, as it
does after repeated syncd crashes. The syncd container has no such limit. If VPP cannot start at
all, the container starts again every few seconds, 35 times in 200 s in the prototype, until the
cause is removed.

The prototype recovered as follows, with 24 mux ports and no request of orchagent open at the time
of the failure. All times count from the failure:

| Event | VPP killed (6 runs) | VPP crashed (4 runs) |
| --- | --- | --- |
| All 24 ports are `unhealthy` | within 1 s | 2.6 to 3.7 s |
| The syncd process has ended | 3.5 to 3.6 s | 63 to 82 s |
| All 24 ports are `healthy` again, all sessions `Up` | 88 to 91 s | 147 to 168 s |

A crash looks like a hang at first. The kernel writes a core file of VPP, SONiC then collects a
techsupport dump, and VPP's sockets stay open until both are done. Five more runs on a busy host
recovered as well, but took longer: 107 to 121 s after three kills, 272 s after one crash, and at
most 396 s after another. None of this delays the peer ToR. Its RX sessions go `Down` when the
heartbeats stop, and it asks the SoC to set the failed ToR's link to standby.

### 7.13 Scaling

Each mux port needs two sessions, so the 24 mux ports of a dual ToR KVM testbed need 48. VPP sets no
limit of its own, and orchagent allows 1024 sessions. At an interval of 100 ms, 24 ports send 240
heartbeats and receive 480 replies per second. The process checks every session on each wake-up.
That is cheap for 48 sessions ([11.2](#112-cpu)); larger numbers have not been measured.

### 7.14 Files Changed and Merge Order

| Repository | Files | Change |
| --- | --- | --- |
| sonic-platform-vpp | `vppbld/plugins/src/sonic_ext/icmp_echo.c`, `icmp_echo.h`, `icmp_echo_node.c`, `icmp_echo_api.c`, `sonic_ext_icmp_echo.api` | New: the `icmp-echo` feature |
| | `vppbld/plugins/src/sonic_ext/sonic_ext.c`, `sonic_ext.h`, `CMakeLists.txt`, `FEATURE.yaml` | Feature switch, build |
| | `vppbld/plugins/tests/sonic_ext/test_sonic_ext_icmp_echo.py`, `test_sonic_ext.py` | Plugin tests |
| | `docker-syncd-vpp/conf/startup.conf.tmpl`, `docker-sonic-vpp/conf/startup.conf.tmpl` | Description of the feature switch |
| | `docker-syncd-vpp/critical_processes`, `docker-syncd-vpp/scripts/vpp_init.sh`, `docker-syncd-vpp/conf/vpp_init.conf` | Container restart on a VPP exit |
| | `vppbld/patches/` | Upstream fix for VPP's clock |
| | `rules/vpp.mk` | VPP package version |
| sonic-sairedis | `vslib/vpp/SwitchVppIcmpEcho.cpp` | New: SAI sessions |
| | `vslib/vpp/SwitchVpp.cpp`, `SwitchVpp.h`, `SwitchVppRif.cpp`, `EventPayloadVppEvent.h` | Dispatch, capability, events |
| | `vslib/vpp/vppxlate/SaiVppXlate.c`, `SaiVppXlate.h` | Binary API messages, fixes of the VPP client |
| | `unittest/vslib/TestSwitchVppIcmpEcho.cpp`, `TestSaiVppXlate.c`, `MockVppXlate.cpp`, `MockVppXlate.h` | Unit tests |
| | `vslib/Makefile.am`, `vslib/BUILD.bazel`, `unittest/vslib/Makefile.am`, `tests/aspell.en.pws` | Build, dictionary of the spelling test |
| sonic-swss | `orchagent/icmporch.cpp`, `orchagent/saioffloadsession.h`, `tests/mock_tests/icmporch_ut.cpp` | Two fixes of `IcmpOrch` ([7.10](#710-existing-defects-to-fix-first)) |
| sonic-linkmgrd | `src/link_prober/LinkProberHw.cpp`, `LinkProberHw.h`, `LinkProberBase.h`, `src/DbInterface.cpp`, `DbInterface.h`, `test/LinkProberHardwareTest.cpp`, `LinkProberHardwareTest.h` | Five fixes of the hardware prober ([7.10](#710-existing-defects-to-fix-first)) |
| sonic-buildimage | Submodules `platform/vpp`, `src/sonic-sairedis`, `src/sonic-swss` and `src/linkmgrd` | Update |
| sonic-mgmt | `ansible/vtestbed.yaml`, `ansible/library/generate_golden_config_db.py`, `tests/` | `prober_type` = `hardware` on `dualtor-aa-vpp`, check of the image, `--prober_type` for `dualtor_mgmt`, heartbeat fixture, tests for a VPP that exits or hangs |

The changes merge in this order. Steps 1 to 6 do not depend on the offload, and only step 6 depends
on another one of them:

1. sonic-sairedis: the corrected capability answer. saivpp reports the offload as not implemented.
2. sonic-sairedis: the four fixes of the VPP client ([7.10](#710-existing-defects-to-fix-first)).
3. sonic-platform-vpp: restart of the container on a VPP exit.
4. sonic-platform-vpp: the upstream fix for VPP's clock ([7.5](#75-detection-time)), as a patch
   until SONiC-VPP moves to VPP 26.10 or later, which has it. VPP's branch `stable/2606` has the fix
   as well, but SONiC-VPP pins a commit that VPP's master branch got after this branch was split
   off.
5. sonic-linkmgrd: the five fixes of the hardware prober
   ([7.10](#710-existing-defects-to-fix-first)). Steps 5 and 6 affect the hardware prober on every
   platform. Before step 5, the `dualtor-aa-vpp` suite therefore runs on a private image with all
   changes, three times with each prober, and the `dualtor_io` tests run with the hardware prober on
   a dual ToR of a hardware platform that has the fixes of steps 5 and 6.
6. sonic-swss: the two fixes of `IcmpOrch`, after sonic-buildimage has taken step 5. An older
   linkmgrd keeps the RX session of a peer that has changed to the software prober. Each time
   orchagent publishes the state `Down` of this session again, linkmgrd sets the link of the working
   peer to standby. This happens today, and more often with the fixes of `IcmpOrch` alone
   ([13.2](#132-system-tests-with-the-prototype)).
7. sonic-platform-vpp: the `icmp-echo` feature, after sonic-buildimage has taken step 1. Every image
   that passes the check of step 10 then has at least the corrected answer. It also has the clock
   fix, because the plugin tests of this step fail without step 4.
8. sonic-buildimage: the update of `platform/vpp` with step 7. The offload stays off, because saivpp
   still reports it as not implemented.
9. sonic-sairedis: the SAI sessions. The capability now follows the running VPP. This code includes
   the header that VPP generates from `sonic_ext_icmp_echo.api`, so it builds only with the VPP
   packages of step 7. It must not merge before step 8: sonic-buildimage updates
   `src/sonic-sairedis` automatically, and with the old `platform/vpp` that update would break the
   VPP build and hold back the sairedis changes of all platforms.
10. sonic-mgmt: the hardware prober on `dualtor-aa-vpp`, with the check of the image, in the scope
    that open item 1 settles ([14](#14-open-items)). sonic-buildimage must have all steps above; it
    takes those of sonic-swss, sonic-linkmgrd and sonic-sairedis with its automatic updates. The
    private image must have shown no failure that the software prober does not show as well, and on
    neither ToR may VPP's main thread have been more than 200 ms late, except in tests that stop VPP
    ([13.3](#133-sonic-mgmt-tests)). If the hardware prober causes failures in CI later,
    `prober_type` = `software` in `ansible/vtestbed.yaml` is the way back.

Steps 4 and 7 both change the VPP packages. Each one has to raise the version in `rules/vpp.mk`,
because the build caches the packages under that version. If both are prepared from the same base,
they raise it to the same number, and git merges that without a conflict. The second one then has to
raise it again.

Images between these steps keep working. `prober_type` is `software` until step 10, and from step 1
on, saivpp does not claim the offload before it has the sessions.

### 7.15 Alternatives Considered

| Alternative | Reason against it |
| --- | --- |
| Only correct the capability answer and keep the software prober | The hardware prober of linkmgrd, `IcmpOrch` and the notification path stay untested on virtual testbeds |
| Run the sessions in saivpp, on the Linux interfaces of the ports | This needs no change in VPP and tests the same path above saivpp. Every reply would still reach linkmgrd, however, which logs a warning and writes the RX session again for each reply of its peer, 240 times per second with 24 ports at 100 ms. REQ-10 excludes a change of linkmgrd for this, and the dataplane would take no part. |
| Use VPP's `ping` plugin | It has its own payload and matches replies by the ICMP identifier, while a session needs GUID and cookie |
| Run the sessions on VPP's worker threads | Sessions would need locks between threads. VPP's BFD uses the main thread as well. |
| Reconnect after a VPP exit and program all SAI objects again | Every object type of saivpp would need a replay. A container restart uses the existing recovery. |

---

## 8. SAI API

The design needs no new SAI attribute, statistic or header change. saivpp implements the
[ICMP echo session API](https://github.com/opencomputeproject/SAI/blob/master/inc/saiicmpecho.h) as
follows (attribute names without `SAI_ICMP_ECHO_SESSION_ATTR_`):

| Attribute | Support in saivpp |
| --- | --- |
| `HW_LOOKUP_VALID` | Must be `false`, as orchagent sets it for linkmgrd's sessions |
| `VIRTUAL_ROUTER` | Not implemented, because it applies only to a session with a route lookup |
| `PORT` | Physical port, required. A LAG is not supported. |
| `RX_PORT` | Null or the same as `PORT` |
| `SRC_MAC_ADDRESS`, `DST_MAC_ADDRESS` | Required |
| `SRC_IP_ADDRESS`, `DST_IP_ADDRESS` | Required, IPv4 only |
| `IPHDR_VERSION` | Required, must be 4. orchagent derives it from the source address. |
| `GUID`, `COOKIE` | Required |
| `TX_INTERVAL` | Create and set. 0 for an RX session, otherwise at least 1000 µs. orchagent limits it to 3 to 1200 ms. |
| `RX_INTERVAL` | Create and set, at least 1000 µs. orchagent limits it to 9 to 24000 ms. |
| `TOS`, `TTL` | Create and set |
| `STATS_COUNT_MODE` | Create and set, `PACKET_AND_BYTE` (default) or `PACKET`. saivpp already reports these two modes as the supported ones. They have the same effect, because SAI has no byte statistics for a session. |
| `SELECTIVE_COUNTER_LIST` | Not implemented, must be empty |
| `SET_NEXT_HOP_GROUP_SWITCHOVER` | Must be `false`. A read returns `false`. |
| `STATE` | Read-only, the last state that saivpp reported ([7.7](#77-state-changes-and-resync)) |

Only the attributes marked "Create and set" can change during the life of a session, and orchagent
changes only the two intervals and the TOS. saivpp refuses a change of any other attribute with
`SAI_STATUS_NOT_SUPPORTED`. A read of an attribute that the create request left out returns SAI's
default. Capability queries for these attributes follow the table, and while `icmp-echo` is off,
they report none as implemented.

Without a required attribute, create returns `SAI_STATUS_MANDATORY_ATTRIBUTE_MISSING`. A create or
set that asks for something the table excludes, for example a shorter interval, returns
`SAI_STATUS_NOT_SUPPORTED`, and so does a create while `icmp-echo` is off. If the port has no VPP
interface or VPP itself refuses the session, create returns `SAI_STATUS_FAILURE`. VPP refuses a
session with the GUID and cookie of another session on the port. If saivpp gives up on the reply,
create returns `SAI_STATUS_INSUFFICIENT_RESOURCES` ([7.6](#76-sai-sessions-in-saivpp)).

| Other SAI item | Support in saivpp |
| --- | --- |
| `SAI_ICMP_ECHO_SESSION_STAT_IN_PACKETS`, `SAI_ICMP_ECHO_SESSION_STAT_OUT_PACKETS` | Read, one session per call. Clear and bulk read are not implemented. |
| `SAI_SWITCH_ATTR_ICMP_ECHO_SESSION_STATE_CHANGE_NOTIFY` | Capability as in [7.8](#78-capability-and-fallback), notification as in [7.7](#77-state-changes-and-resync) |
| `SAI_SWITCH_ATTR_AVAILABLE_ICMP_ECHO_SESSION`, `SAI_SWITCH_ATTR_MAX_ICMP_ECHO_SESSION` | Not implemented, and capability queries say so. orchagent does not read them. |

---

## 9. Configuration and Management

### 9.1 Manifest

Not applicable, because the feature is not an Application Extension.

### 9.2 CLI and YANG Model

No change. The existing settings apply:

| Setting (CONFIG_DB) | Meaning | Default |
| --- | --- | --- |
| `MUX_CABLE\|<port>`, `prober_type` | `hardware` or `software`. A change needs `config reload` ([7.8](#78-capability-and-fallback)). | `software` |
| `MUX_LINKMGR\|LINK_PROBER`, `interval_v4` | Heartbeat interval in ms. `interval_v6` has no effect, because linkmgrd creates no IPv6 session ([7.10](#710-existing-defects-to-fix-first)). | 100 |
| `MUX_LINKMGR\|LINK_PROBER`, `negative_signal_count` | The detection time of both session types is `interval_v4` times this count. | 3 |
| `MUX_LINKMGR\|LINK_PROBER`, `positive_signal_count` | After `Up`, linkmgrd waits `interval_v4` times this count before it makes the link active. | 1 |
| `FLEX_COUNTER_TABLE\|ICMP_SESSION` | Polling of the session counters | Off |

Both ToRs need the same `interval_v4`, with either prober, because a ToR derives the detection time
for the heartbeats of its peer from its own settings. Existing sessions take a change of
`interval_v4` at once. For a change of `negative_signal_count`, they need `config reload`.

The generic HLD also describes `self_interval` and `peer_interval` for each port, with a default of
3 ms for the hardware prober. linkmgrd does not implement them yet, so both probers use
`interval_v4`. If linkmgrd adds them with that default, KVM testbeds have to set both to 100 ms
([11.3](#113-detection-and-recovery-time)).

`show icmp sessions`, `show icmp summary` and `show icmp stats` show the result, as on hardware
platforms. `show mux config` shows only the configured prober, which can differ from the one in use
([9.5](#95-debugging)).

### 9.3 Config DB

No change to the schema and no migration.

### 9.4 Feature Switch

`icmp-echo` is on by default, like the other `sonic_ext` features. To turn it off, set
`SONIC_EXT_CONFIG=icmp-echo=off` in `/etc/sonic/vpp/syncd_vpp_env` and run `config reload`. All
ports then use the software prober. The feature costs nothing until linkmgrd creates a session, so
the switch is only needed for debugging. `vppctl show sonic-ext` shows whether the feature is on.

The switch takes effect because `vpp_init.sh` generates VPP's configuration, which is the default.
With `VPP_CONF_DB=y`, VPP starts from `/etc/sonic/vpp/startup.conf` instead, and the setting has no
effect, as for every `sonic_ext` feature.

After such a change, the last states of the old sessions stay in STATE_DB, because `IcmpOrch`
removes them only if the switch is capable. `show icmp sessions` still lists them, but the software
prober ignores them.

### 9.5 Debugging

`vppctl show sonic-ext icmp-echo`, in the syncd container, lists the sessions:

```text
icmp-echo: on, 48 sessions, 8 wake-ups late by more than 1 ms, worst 5.130 ms
session 0x6f00000000 on bobm1: up
  guid 0x260003 cookie 0x58767e7a
  10.1.0.36 00:aa:bb:cc:dd:ee -> 192.168.0.3 04:27:28:7a:00:04 tos 0x0 ttl 255
  interval tx 100000 rx 300000 usec
  packets tx 271 rx 271
  last reply .095 s ago
```

- `ICMP_OFFLOAD_CAPABLE` in `SWITCH_CAPABILITY|switch` of STATE_DB shows whether saivpp offers the
  offload. linkmgrd logs the prober in use for each port, for example
  `Ethernet0: Link Prober type = {hardware}`.
- A VPP packet trace shows for each packet whether `sonic-ext-icmp-echo-input` matched it to a
  session or passed it. `tcpdump` on the DUT cannot capture offloaded heartbeats, because they do
  not reach the Linux interfaces. A mirror of the port shows the heartbeats that leave it, but not
  the consumed replies.
- `vppctl show errors` counts "heartbeat replies consumed", "damaged heartbeat replies passed" and
  "heartbeats not sent, no buffers".
- orchagent logs each state change at level NOTICE with the port, the GUID and the session type, for
  example `ICMP session state for default|Ethernet4|0x00260003|NORMAL changed from Up to Down`.
  syncd logs it as well, but only with the object ID of the session. It also logs each created
  session, and the loss of VPP as a warning. Under route load, rsyslog in the syncd container can
  drop these messages, because it accepts only 20,000 messages of a process in 5 minutes.
- VPP logs a warning when it sends heartbeats so late that the peer ToR may have taken this ToR for
  lost ([7.11](#711-failure-handling)), for example
  `main thread 350 ms late: 24 sessions may have timed out at the peer ToR`.

---

## 10. Warm Boot and Fast Boot

VPP runs inside the syncd container today, so every restart of syncd restarts the dataplane as well.
The design keeps no state across it: linkmgrd creates its sessions again through APPL_DB.

The [warm boot proposal for SONiC-VPP](https://github.com/sonic-net/SONiC/pull/2643) adds an opt-in
mode in which VPP runs in its own container on the KVM host and keeps running while SONiC restarts.
ICMP echo sessions can fit that mode. Their key is the SAI object ID, which a warm boot restores, so
saivpp has no VPP handle to save. The resync of [7.7](#77-state-changes-and-resync) would also have
to run when saivpp starts, as the one for link states does, because this design runs it only after a
loss of VPP. Another gap is the VPP exit, because [7.12](#712-vpp-exit) covers today's layout only.
In the new mode, `vpp_init.sh` runs a relay to the host in place of VPP, so supervisord does not see
VPP exit, and that mode has to detect it in another way.

**Boot time.** The design adds no service, process or configuration step to the boot. VPP allocates
sessions only when linkmgrd creates them.

---

## 11. Memory and Performance

All figures in this section come from a prototype of this design on one KVM DUT with 6 vCPUs, 24 mux
ports and 48 sessions. VPP had one main and one worker thread. Scripts emulated the SoCs and the
peer ToR. The timings at 100 / 300 ms come from later builds of the prototype than the CPU figures
and the timings at 10 ms and 3 ms.

### 11.1 Memory

A session takes 184 bytes in VPP, about 9 KB for 48 sessions. saivpp keeps the usual SAI object for
each session. When no session exists, the feature uses no memory beyond its code and empty tables.

### 11.2 CPU

Average use of one CPU over 60 s, without other load:

| Process | Software, 100 ms | Offload, 100 ms | Offload, 10 ms | Offload, 3 ms |
| --- | --- | --- | --- | --- |
| linkmgrd | 4.6% | 0.1% | 0.1% | 0.1% |
| VPP main thread | 10.3% | 10.0% | 19.0% | 39.0% |
| VPP worker thread | 100% | 100% | 100% | 100% |
| syncd | 5.2% | 4.9% | 5.0% | 5.3% |
| orchagent | 0.1% | 0.1% | 0.1% | 0.1% |

linkmgrd saves nearly all of its CPU time. At the default interval of 100 ms, VPP shows no
measurable increase. Shorter intervals raise the load of the main thread, although the new process
itself takes less than 1% of a CPU at every interval. Most of the growth comes from VPP's main loop,
which polls instead of sleeping when the next timer is less than 1 ms away. The worker thread always
polls. Checking and consuming a reply costs it 1300 to 2600 clock cycles.

### 11.3 Detection and Recovery Time

For each measurement, a script cut the replies of one random SoC and restored them after a few
seconds. The table gives the median and the range in ms:

| Prober, interval / detection time | Route load | Cuts | Last reply to `Down` in STATE_DB | Last reply to standby at the SoC | First reply to active at the SoC |
| --- | --- | --- | --- | --- | --- |
| Software, 100 / 300 ms | No | 12 | n/a | 406 (394-418) | 11 (8-20) |
| Offload, 100 / 300 ms | No | 24 | 303 (302-305) | 318 (311-328) | 117 (110-129) |
| Offload, 10 / 30 ms | No | 12 | 33 (31-53) | 46 (41-66) | 21 (19-37) |
| Offload, 3 / 9 ms | No | 12 | 11 (10-14) | 26 (20-40) | 18 (12-25) |
| Software, 100 / 300 ms | Yes | 30 | n/a | 542 (401-744) | 132 (9-245) |
| Offload, 100 / 300 ms | Yes | 30 | 371 (302-587) | 578 (308-825) | 352 (109-625) |

"Route load" means that 10,000 routes with four next hops each were added and deleted without a
pause. During the runs at 100 / 300 ms, other jobs of the host used less than 3 of its 16 CPUs.

- **Without load**, the offload detects a failure about 90 ms earlier at the same interval. Recovery
  takes about 100 ms longer, because linkmgrd waits one more interval after `Up`.
- **Under route load**, the two probers detect a failure equally fast within the noise. In two other
  runs with the offload, the SoC was told after a median of 468 and 544 ms. Recovery takes about 200
  ms longer than with the software prober. About 100 ms of this is the extra interval of linkmgrd.
  The rest is the time that VPP's events wait while syncd programs a batch of routes.
- **On a busy host**, route load costs more time. With other jobs on 8 to 10 CPUs, four more runs of
  30 cuts with the offload gave medians of 0.6 to 1.3 s until the SoC was told. In the two runs that
  also recorded STATE_DB, `Down` arrived there after a median of 412 and 428 ms. Most of the delay
  comes later: with either prober, linkmgrd's command for its own link passes through orchagent,
  which is busy with the routes. The software prober was not measured on the busy host.
- **A failed peer ToR** is noticed as fast as a failed SoC. When the heartbeats of the peer stopped
  (12 cuts, 100 / 300 ms, no load), its RX session went `Down` 302 ms (301-305) after the last
  reply. The SoC was told to set the peer's link to standby after 304 ms (303-312).
- **Route programming** is not slower with the offload. In three runs each without other load,
  adding 10,000 routes took 2.2 s (median) and deleting them 1.9 s, against 2.8 s and 2.4 s with the
  software prober.

A KVM host can also delay packets for longer than a short detection time:

| Interval / detection time | Route load | Duration | State changes in STATE_DB without a failure |
| --- | --- | --- | --- |
| 100 / 300 ms | No | 600 s | 0 |
| 100 / 300 ms | Yes | 290 s | 0 |
| 10 / 30 ms | No | 600 s | 0 |
| 3 / 9 ms | No | 300 s, three times | 92, 107 and 120 |

One false `Down` causes several of these changes: the `Down`, the return to `Up`, and often a
removal and a new session in between, because linkmgrd replaces its session on a change to standby.
In a capture of 200 s at 3 / 9 ms, two heartbeats were up to 18 ms apart on the wire, twice the
detection time. CI should therefore use the default interval of 100 ms.

---

## 12. Restrictions and Limitations

- **Active-active ports only.** linkmgrd ignores `prober_type` = `hardware` on active-standby ports.
- **Untagged IPv4 heartbeats on physical ports only.** saivpp refuses sessions on a LAG, sessions
  with IPv6 addresses and sessions that need a route lookup.
- **No next hop group switchover.** linkmgrd and orchagent switch the traffic over, as they do
  today.
- **Packet counts only.** VPP does not count the bytes of a session.
- **Short intervals depend on the host.** Heartbeats leave from VPP's main thread, which also
  handles every request of syncd. The peer ToR takes this ToR for failed if the main thread is late
  by more than the detection time minus one interval: 200 ms at 100 / 300 ms, 20 ms at 10 / 30 ms,
  and 6 ms at 3 / 9 ms. On the KVM DUT, it was up to 47 ms late while syncd programmed routes, and
  up to 54 ms on a busy host, which is too much for 10 / 30 ms. Without that load, 10 / 30 ms caused
  no false state change in 10 minutes, while 3 / 9 ms caused dozens in 5 minutes
  ([11.3](#113-detection-and-recovery-time)).
- **State changes wait for syncd.** While syncd programs a batch of routes, a state change can reach
  STATE_DB some hundred milliseconds late.
- **linkmgrd decides only once about a lost peer.** When it notices the loss, it sets the link of
  the peer to standby if its own port is healthy and in mux mode `auto` at that moment. It does not
  check again later. linkmgrd does this on every platform, with three consequences:
  - **The peer fails while this ToR is unhealthy.** If this ToR recovers while the peer is still
    down, the SoC may go on using the link to the failed peer. In a test of ten rounds with each
    prober, the SoC never received the command.
  - **The peer fails while linkmgrd restarts.** The hardware prober reports the loss at once, before
    linkmgrd takes the port for healthy, and the SoC received the command for none of 12 ports. With
    the software prober, linkmgrd first has to miss three heartbeats. By then the port was healthy,
    and the SoC received the command for all 12. After `config reload`, neither prober sent it.
  - **The replies to both ToRs stop at once, but the SoC still takes commands.** If linkmgrd misses
    the peer's replies first, it sets the link of the peer to standby shortly before its own. This
    happened in 13 of 24 cuts with the offload and in 11 of 24 with the software prober. The peer
    compares its state with the SoC every 10 s and then sets its link active again, in a test after
    4.3 s (median) and at most 9.8 s. A broken link does not lead to this, because it cuts off the
    commands as well.
- **A new address of the peer ToR can leave an old RX session behind.** The GUID of a peer comes
  from its Loopback3 address and the address of the SoC. When it changes, linkmgrd removes the RX
  session of the old GUID only if it has received heartbeats with this GUID since its own start.
  Otherwise the old session stays `Down` next to the new one, and linkmgrd can take its state for
  that of the peer. This applies to every platform. `config reload` on this ToR removes the old
  session.
- **A lost VPP can look healthy on its own ToR.** If orchagent has a request open when VPP hangs or
  crashes, or sends one before saivpp reports the loss, the report waits until VPP answers or the
  container exits. syncd holds one lock while it handles a request or a notification, and orchagent
  itself waits for the answer. The ports then stayed `healthy` during a hang of 30 s, in four of
  four runs. During the hang, this changes only what the ToR shows, and no traffic. With either
  prober, a hung VPP forwards nothing and takes no new routes, and the commands of this ToR to the
  SoCs do not leave. The software prober showed all 24 ports `unhealthy` within a second, but 23 of
  them stayed active. In both cases, the peer ToR reacts, because the heartbeats stop. Once VPP runs
  on, the late report takes the ports through standby before they are `healthy` again, 0.7 to 2.0 s
  after VPP in these runs ([7.7](#77-state-changes-and-resync)).
- **Nothing restarts a hung VPP.** This is the same as today. orchagent gives up on each request
  after 60 s, logs an error and sends the next one. If VPP runs on later, syncd still completes such
  a request, so orchagent and VPP can disagree about any object:
  - **Tunnel route.** A standby port needs this route for its SoC. With either prober, it was the
    open request in a test with a hang of 70 s. It stayed after the port was active again, so VPP
    sent the packets for this SoC to the peer ToR until the next change of the mux state. At a later
    change to standby, orchagent could not add the route again, and VPP had none.
  - **Removal of an ICMP session.** The second fix of `IcmpOrch` covers this case
    ([7.10](#710-existing-defects-to-fix-first)). sairedis still counts the abandoned session as a
    user of its port, however. orchagent therefore cannot delete this port, for example for a
    breakout, until swss restarts.
  - **Creation of an ICMP session.** VPP then has a session that orchagent does not know, and it
    refuses the one that linkmgrd requests next, so the port stays `unhealthy`. This takes a hang
    that begins during the request or lasts several minutes, and no test has shown it.

  `config reload` corrects each of them. A watchdog that restarts such a VPP is an open item
  ([14](#14-open-items)).
- **Single-container image.** `docker-sonic-vpp` has no list of critical processes, so it does not
  restart when VPP exits.

---

## 13. Testing

### 13.1 Unit Tests

The VPP plugin tests run in VPP's `make test` framework in the CI of sonic-platform-vpp. In the
prototype, `test_sonic_ext_icmp_echo.py` has 17 new cases:

| Area | Checks |
| --- | --- |
| Heartbeat | Every field of the frame, the first heartbeat at once, also after a change of the interval, never more than one interval between two heartbeats, nothing on a port that is down |
| State | `UP` on the first reply, `DOWN` after the detection time, one `DOWN` for a session that never gets a reply |
| Session types | NORMAL and RX session on the same port |
| Matching | Replies of a session are consumed and not counted as drops. Other cookies, GUIDs, addresses, ICMP types and fragments pass. A reply with a wrong length or checksum does not count. |
| Timing | After VPP was stopped for 2 s, a NORMAL session gets the time back, and an RX session gets only its grace period. If VPP stops again and again, an RX session still goes `DOWN`. A session is not `DOWN` too early if the main thread is late right after adding it. VPP warns if a heartbeat leaves too late for the peer ToR. An update keeps the state and restarts the detection time. |
| Management | Error codes, deletion of an interface with sessions and with a heartbeat on its way to it, feature off at startup |
| Clock | VPP's own check of its clock, which only passes with the upstream fix ([7.5](#75-detection-time)) |

A reply that arrives exactly during a time-out ([7.5](#75-detection-time)) is not among these cases,
because a test cannot hit an interval of nanoseconds on purpose. It was checked once with a
temporary build that held the main thread for 200 ms at each step of the time-out, while a worker
received a reply. The order of 7.5 lost no reply, and the reverse order lost each one.

The saivpp unit tests run in the CI of sonic-sairedis. In `TestSwitchVppIcmpEcho.cpp`, the prototype
adds 13 cases with VPP mocked: programming of a session, refused sessions, rollback after a failed
create, failed remove, set, notifications, resync after a lost event connection, the report of a
lost VPP by the event thread itself, the sessions that this report takes down, statistics, the
offload capability with the feature on, off and missing, and the capability of every attribute of a
session. `TestSaiVppXlate.c` covers the VPP client:

- A second thread reuses a client that is already set up, and the request contexts wrap.
- A session request and the query of a feature ignore the late reply of an earlier request.
- If VPP closes the event connection or sends only a part of a message, the event thread returns
  instead of hanging.
- A silent VPP is reported once, also while a request holds the lock. The connection stays, and the
  first answer starts a resync.
- After VPP has closed the connection, the loss is reported before saivpp connects again.
- The offload is not offered if VPP refuses the subscription to the events.

The fixes in linkmgrd and orchagent ([7.10](#710-existing-defects-to-fix-first)) add nine cases to
`LinkProberHardwareTest.cpp` and four to `icmporch_ut.cpp`. All but two of them fail without the
fixes. The exceptions check that the new timer reports no loss while heartbeats arrive, and that
`IcmpOrch` keeps a session whose removal is refused. Two of the fixes have no unit test. The one for
`interval_v6` needs a Redis server, which linkmgrd's CI does not run, so it was checked on the DUT
([13.2](#132-system-tests-with-the-prototype)). A test cannot trigger the race between the mux port
and the prober on purpose. In one run on the DUT, ThreadSanitizer reported five data races between
the two in today's linkmgrd and none with the fix.

### 13.2 System Tests with the Prototype

These cases ran on the KVM DUT of [11](#11-memory-and-performance). All of them passed except the
last four, which show known limitations:

| Case | Result |
| --- | --- |
| Hardware prober on all ports | 48 sessions `Up`, 24 of 24 ports `healthy` |
| All ports set to standby, then to auto | linkmgrd removes each NORMAL session, as it does on every change to standby, and adds it again. In standby, VPP routes the SoC addresses to the peer ToR, but the heartbeats leave on every port at the same rate and all sessions are `Up`. All ports active again after the change to auto |
| Link of one port down, then up | Both sessions `Down` and the port `unhealthy`, then `Up` and `healthy` |
| Peer ToR stops | RX session `Down`, the SoC sets the peer's link to standby, own session stays `Up` ([11.3](#113-detection-and-recovery-time)) |
| linkmgrd restart, with and without replies from the SoCs | All ports `healthy`, or all `unhealthy` and in standby, as before the restart. 48 sessions, none left over in VPP |
| Mux container and linkmgrd restarted, 15 times each | All ports `healthy` 12 s after each restart. Without the fixes, 29 of 720 ports were still `unhealthy` ([7.10](#710-existing-defects-to-fix-first)) |
| Peer ToR with the software prober stops | linkmgrd reports 12 of 12 losses with the fix, none without it ([7.10](#710-existing-defects-to-fix-first)) |
| Peer ToR stops while this ToR has the software prober | linkmgrd reports 12 of 12 losses, six with each prober of the peer |
| linkmgrd restarts while the peer ToR changes to the software prober, then the interval changes twice | linkmgrd removes the old RX sessions, and the SoCs receive no command during the interval changes. With today's linkmgrd and orchagent, they received 46 commands to set the links of the working peer to standby, and 160 with only the fixes of `IcmpOrch` ([7.8](#78-capability-and-fallback)) |
| Interval changed, then linkmgrd restarted six times | All ports `healthy` after each restart, and orchagent refuses no request. Without the fix, it refused 102 ([7.10](#710-existing-defects-to-fix-first)) |
| Mux container stopped, sessions deleted from APPL_DB, mux container started | All ports in standby, then no heartbeats on any port, then all ports active again |
| VPP's time set forward and back by 50 to 1000 ms | No state change and no command to a SoC. After a jump back, the next heartbeat is late by the length of the jump ([7.5](#75-detection-time)) |
| Kernel clock sped up and slowed down by 100 ppm for 8 s, VPP up for 35 minutes | VPP's time jumps by up to 50 ms with the pinned version. With the upstream fix, it does not jump by more than the 0.4 ms that the test can resolve. All sessions stay `Up` in both cases |
| Session counters read every second for 9 minutes | Correct counts, constant memory in syncd |
| `icmp-echo` turned off | Capability `false`, software prober on 24 of 24 ports, all `healthy` |
| `interval_v6` = 1000, then `interval_v4` = 200 | Only `interval_v4` changes the 48 IPv4 sessions. Without the fix in linkmgrd, `interval_v6` changes them as well ([7.10](#710-existing-defects-to-fix-first)) |
| VPP killed nine times, crashed six times | All ports `unhealthy`, container restart and full recovery ([7.12](#712-vpp-exit)) |
| VPP killed while `auto_restart` is disabled for syncd | VPP stays down, and `supervisor-proc-exit-listener` logs an error every minute |
| VPP exits at every start | The container restarts every few seconds. With supervisord's default for `startsecs`, it ran on without VPP ([7.12](#712-vpp-exit)) |
| VPP frozen for 30 s, ten times, and twice for 120 s | All ports `unhealthy` after 3.4 to 3.7 s, and `healthy` again 0.7 to 2.2 s after VPP runs on. No restart |
| VPP frozen for 70 s, three times, while orchagent waits for the removal of a session | All ports `healthy` afterwards, and syncd keeps running. Without the fix, one port stays `unhealthy`, and syncd stops at its next removal ([7.10](#710-existing-defects-to-fix-first)) |
| Port mirrored to another port | The heartbeats that leave the port are mirrored, the consumed replies are not ([7.4](#74-receiving-replies)) |
| VPP frozen for 30 s while syncd handles a request, four times | Limitation: the ports stay `healthy` until VPP runs on, and then go through standby for up to 2 s ([12](#12-restrictions-and-limitations)) |
| VPP frozen for 70 s while orchagent waits for a tunnel route, with either prober | Limitation: all ports recover, but VPP keeps a route that orchagent does not know, until `config reload` ([12](#12-restrictions-and-limitations)) |
| Peer ToR stops while this ToR is unhealthy or restarts linkmgrd | Limitation: with the hardware prober, the SoC receives no command for the link of the peer. The software prober sends it after a restart of linkmgrd ([12](#12-restrictions-and-limitations)) |
| Replies to both ToRs cut at once, 24 times with each prober | Limitation: in about half of the cuts, linkmgrd sets the link of the peer to standby shortly before its own ([12](#12-restrictions-and-limitations)) |

### 13.3 sonic-mgmt Tests

The prototype has not run on a real two-ToR topology or with the sonic-mgmt suite. These tests are
part of the implementation:

- Set `prober_type` to `hardware` for `dualtor-aa-vpp` in `ansible/vtestbed.yaml`. The deployment
  scripts and the `--prober_type` option of the tests support this value already, and both get the
  check of the image ([7.8](#78-capability-and-fallback)). `dualtor-aa-vpp` is the only virtual
  testbed with active-active ports, and `software` stays SONiC's default. CI therefore has to cover
  the software prober there as well ([14](#14-open-items)).
- Add a case that expects the hardware prober on every branch that has the feature: the API file of
  [7.8](#78-capability-and-fallback) in the image, `ICMP_OFFLOAD_CAPABLE` = `true`, a NORMAL and an
  RX session in state `Up` for every port, and packet counts that grow in
  `vppctl show sonic-ext icmp-echo`. An RX session that is `Up` also shows that the GUIDs of the two
  ToRs differ ([4.1](#41-background-existing-sonic-flow-unchanged)). Without this case, a fallback
  to the software prober would go unnoticed, because `show mux config` shows the configured prober
  only.
- Run the `dualtor-aa-vpp` PR checker suite. The modules that depend most on the link prober are
  `dualtor_io/test_heartbeat_failure.py`, `test_link_drop.py`, `test_tor_failure.py`,
  `test_tor_bgp_failure.py` and `test_normal_op.py`, and `dualtor_mgmt/test_server_failure.py` and
  `test_dualtor_linkmgrd_restart_mux_port_status.py`. Among them, `test_tor_bgp_failure.py` covers
  the loss of the default route ([7.11](#711-failure-handling)).
- Let `--prober_type` work for `dualtor_mgmt` as well. Today only `tests/dualtor_io/conftest.py`
  imports the fixture that applies the option, so the two `dualtor_mgmt` modules above would run
  with the default prober. The fixture also has to check on both ToRs that linkmgrd runs the
  intended prober. With the software prober, APPL_DB has no ICMP echo sessions.
- Run `test_tor_failure.py` and `test_heartbeat_failure.py` once more with the software prober on
  only one ToR ([7.8](#78-capability-and-fallback)). The fixture has to learn this, because today it
  sets both ToRs alike.
- After each module, read the longest delay of VPP's main thread on both ToRs from
  `vppctl show sonic-ext icmp-echo`, and look for VPP's warning ([9.5](#95-debugging)). A restart of
  VPP resets the first, and rsyslog's rate limit can drop the second. Without this check, a false
  `Down` could go unnoticed, because the helpers of the suite wait up to 60 s for the expected mux
  state, and some cases accept a disruption of up to 30 s. The two-ToR testbed also runs the private
  image for some hours without a test, which should cause no state change.
- Extend the fixture `shutdown_tor_heartbeat` in `tests/common/dualtor/tor_failure_utils.py`. It
  stops the mux container to stop a ToR's heartbeats, but with the hardware prober they go on
  ([7.11](#711-failure-handling)). The fixture also has to delete the ToR's sessions from APPL_DB,
  as `freeze_mux_for_qos` in `tests/qos/qos_sai_base.py` already does. Otherwise
  `test_heartbeat_failure.py` no longer tests a loss of heartbeats.
- Add a case in which only the heartbeats of one ToR stop. With both ToRs healthy and in mux mode
  `auto`, it deletes the first ToR's NORMAL sessions from APPL_DB while its mux container runs. The
  other ToR has to report its RX sessions as `Down` and set the first ToR's link to standby. The
  case takes this command from linkmgrd's log on the other ToR or from the flap counter of the NIC
  simulator, because the first ToR sets its link active again within 10 s
  ([12](#12-restrictions-and-limitations)). At the end, it restarts the mux container of the first
  ToR, which creates the sessions again, and checks that both ToRs have two sessions `Up` per port
  and healthy ports. A test that stops the mux container cannot show this, because the stop also
  sets the ToR's own ports to standby.
- Add a case that kills VPP. It first resets systemd's start counters. After the kill, it expects
  the containers to restart, and then two sessions per port in state `up` in
  `vppctl show sonic-ext icmp-echo` and all mux ports active and healthy. It does not expect
  `unhealthy` ports in between, because an open request can delay that report
  ([12](#12-restrictions-and-limitations)). `autorestart/test_container_autorestart.py` does not
  cover this, because it kills only the first process in the list.
- Add a case that stops VPP with `SIGSTOP` for 6 s and then lets it run on. It expects all mux ports
  of this ToR to become `unhealthy` in between and `healthy` afterwards (REQ-12), and the syncd
  container to keep running. The testbed has to be quiet, because an open request can delay the
  report. With a longer stop, the BGP sessions could reach their hold time of 10 s.

---

## 14. Open Items

1. **CI coverage.** `dualtor-aa-vpp` has to cover both probers. This design proposes the whole suite
   with the hardware prober and the link-prober modules of [13.3](#133-sonic-mgmt-tests) a second
   time with `--prober_type software`. The reverse is possible as well: it leaves today's suite
   unchanged, but tests the offload less. Results from the private image
   ([7.14](#714-files-changed-and-merge-order)) can help to decide.
2. **Active-standby ports.** `dualtor-vpp` could use the same sessions, but linkmgrd has to change
   first, on all platforms: accept `prober_type` on active-standby ports, create the hardware prober
   in the active-standby state machine, and derive the self, peer and unknown states from the two
   sessions. The ACL with which orchagent drops the traffic of such a port in standby would not stop
   the replies, because the input node runs before any ACL. This needs its own HLD.
3. **Next hop group switchover.** VPP could move traffic to the peer ToR as soon as a session goes
   `Down`, without waiting for linkmgrd.
4. **IPv6 heartbeats**, when linkmgrd supports them.
5. **Requests to a silent VPP.** A request of saivpp has no time limit while VPP sends nothing, so
   it can delay the report of [7.7](#77-state-changes-and-resync), and nothing restarts a VPP that
   hangs for good. A limit belongs in VPP's client library, which should also return an error when
   VPP closes the connection. It must not hit a VPP that is only slow, because orchagent drops a
   request that fails. As a simpler step, syncd could exit when VPP has been silent for some
   minutes. The container would then restart, which also corrects what an abandoned request leaves
   behind ([12](#12-restrictions-and-limitations)). This changes every SONiC-VPP topology, and the
   limit has to leave VPP the time to write a core file, up to three minutes in the prototype.
6. **Heartbeats after a stop of linkmgrd.** Should linkmgrd delete its sessions when it stops,
   except for a warm restart? The peer ToR would then miss the heartbeats, as with the software
   prober. This change affects all platforms and belongs in the generic HLD.
7. **A second look at a lost peer.** linkmgrd could check for a lost peer again, one detection time
   after its own port has become healthy. This would close the first two gaps that
   [12](#12-restrictions-and-limitations) lists for a lost peer. For the third one, it would have to
   wait before it sets the link of the peer to standby, which delays every failover. Both changes
   concern all platforms and both probers, so they belong in sonic-linkmgrd.

---

## 15. References

- [ICMP Hardware Offload and Protection](../dualtor/ICMP_Hardware_Offload_and_Protecion.md) (generic
  HLD)
- [Dual ToR active-active HLD](../dualtor/active_active_hld.md)
- [SAI ICMP echo session API (`saiicmpecho.h`)](https://github.com/opencomputeproject/SAI/blob/master/inc/saiicmpecho.h)
- [Transactions in saivpp](vpp-sai-transaction.md)
- [Policy-based hashing on SONiC-VPP](vpp-policy-based-hashing.md), which defines the conventions
  for `sonic_ext` features that this design follows

The implementation PRs for sonic-platform-vpp, sonic-sairedis, sonic-swss, sonic-linkmgrd and
sonic-mgmt will follow and will be listed here.
