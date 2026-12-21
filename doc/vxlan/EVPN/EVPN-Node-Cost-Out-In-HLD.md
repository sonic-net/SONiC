# Node Cost-Out and Cost-In — SONiC High-Level Design

## Table of Contents

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions and abbreviations](#3-definitions-and-abbreviations)
- [4. References](#4-references)
- [5. Overview and requirements](#5-overview-and-requirements)
- [6. Architecture](#6-architecture)
  - [6.1 Reference topologies](#61-reference-topologies)
  - [6.2 Maintenance controls and ownership](#62-maintenance-controls-and-ownership)
  - [6.3 BGP and Ethernet Segment route lifecycle](#63-bgp-and-ethernet-segment-route-lifecycle)
  - [6.4 Forwarding checks by service](#64-forwarding-checks-by-service)
- [7. Maintenance procedure](#7-maintenance-procedure)
  - [7.1 Cost-out](#71-cost-out)
  - [7.2 Cost-in](#72-cost-in)
- [8. Configuration and operational visibility](#8-configuration-and-operational-visibility)
- [9. Data-plane and SAI impact](#9-data-plane-and-sai-impact)
- [10. Restart and recovery](#10-restart-and-recovery)
- [11. Testing](#11-testing)

## 1. Revision

| Revision | Date | Author | Description |
|---|---|---|---|
| 0.1 | 2026-12-16 | Patrice Brissette | Initial HLD covering BGP unicast and EVPN maintenance |

## 2. Scope

This design covers planned maintenance of SONiC nodes running BGP for IPv4
unicast, IPv6 unicast, EVPN, or a combination of those address families. BGP
graceful shutdown is the common fabric drain. EVPN deployments can carry
bridged L2VNI services, routed L3VNI services, or both.

The access-side action depends on the attachment. For a routed LACP
PortChannel without an ESI, administratively shut down the PortChannel after
both endpoints move traffic to alternate forwarding paths. For an all-active
EVPN LACP Ethernet Segment (ES), use the node-wide maintenance out-of-service
(OOS) control and verify the existing EVPN forwarding and recovery behavior.
These operations require surviving forwarding paths. Single-homed services
require their own continuity plan before node maintenance.

## 3. Definitions and abbreviations

| Term | Meaning |
|---|---|
| CE | Customer edge device, typically the host or downstream switch using the LACP bundle. |
| ES / ESI | Ethernet Segment and its identifier, shared by the leaves serving the attachment. |
| EVI | EVPN instance. The per-EVI A-D route identifies the ES attachment to that service. |
| A-D / RT-1 | EVPN Auto-Discovery route. The per-ES and per-EVI forms have separate lifecycles. Routed-only L3MH uses IP A-D. |
| RT-2 | EVPN MAC/IP advertisement. It carries reachability for bridged endpoints and supports L3MH neighbor synchronization. |
| BUM | Broadcast, unknown-unicast, and multicast traffic in a bridged service. |
| BPP | Bridge-port protection. A preprogrammed peer forwarding path for a protected ES. |
| Cost-out | Move traffic off a leaf before maintenance. |
| Cost-in | Return the leaf to service after its forwarding is ready. |
| North-to-south / south-to-north | Fabric-to-host and host-to-fabric traffic, respectively. |

## 4. References

| Reference | Relevance |
|---|---|
| [RFC 8326](https://www.rfc-editor.org/rfc/rfc8326.html) | BGP graceful shutdown and the well-known community. |
| [FRR BGP graceful shutdown](https://docs.frrouting.org/en/stable-10.7/bgp.html#clicmd-bgp-graceful-shutdown) | FRR configuration and peer behavior. |
| [FRR EVPN uplink tracking](https://docs.frrouting.org/en/stable-10.7/bgp.html#uplink-core-tracking) | Existing Zebra ES isolation trigger. |
| [SONiC EVPN VXLAN multihoming](EVPN_VxLAN_Multihoming.md) | All-active Ethernet Segments, aliasing, and designated-forwarder election. |
| [EVPN L3MH neighbor synchronization](EVPN-L3MH-Neighbor-Sync.md) | Neighbor synchronization for routed VLANs without an L2VNI. |
| [EVPN L3MH port-down handoff and recovery](https://github.com/sonic-net/SONiC/pull/2678) | Local and peer neighbor ownership, hold expiry, and port-up validation. |
| [EVPN bridge-port protection FRR HLD](EVPN-Bridge-Port-Protection-FRR-HLD.md) and [SONiC HLD](BridgePort_Protection_HLD.md) | Optional backup forwarding for a protected ES. |
| [LACP maintenance OOS](https://github.com/sonic-net/sonic-buildimage/pull/31300) and [team PortChannel isolation](https://github.com/sonic-net/sonic-buildimage/pull/31643) | Proposed SONiC FRR patches for the maintenance trigger and the team backend. |

## 5. Overview and requirements

BGP graceful shutdown lowers the preference of paths through the maintenance
node while its BGP sessions and forwarding remain active. The peer's route
selection and LACP member selection are separate events. Cost-out verifies the
fabric drain, isolates the affected attachments, and confirms service through
the surviving paths. Cost-in restores forwarding and access connectivity
before restoring normal BGP preference.

- For a routed PortChannel without an ESI, verify that both endpoints have
  installed and are using alternate paths for the affected IPv4 or IPv6 traffic
  before shutdown. Keep the PortChannel up while either endpoint still uses it.
- EVPN ES isolation requires the maintenance OOS command and, on Linux
  `team` PortChannels, the team isolation backend. Verify the forwarding
  prerequisites for each service in [section 6.4](#64-forwarding-checks-by-service).
- Both transitions must meet the hitless requirement for the supported
  deployment. Verify continuous traffic in both directions for the affected
  unicast address families, VRFs, and EVPN instances where present.
- Before cost-out, verify reachability, forwarding state, and capacity on the
  surviving paths. BGP peers involved in the drain must honor graceful
  shutdown and select usable alternatives.
- For EVPN ESs, manual maintenance OOS and uplink tracking must compose. An ES
  remains isolated while either reason is active. Existing startup-delay and
  operator administrative state continue to apply.
- Keep BGP sessions, route import, and the fabric reachability needed for
  forwarding active during the drain. Verify recovery before permitting the
  peer or fabric to use the returning node. Replay the applicable maintenance
  controls before exposing traffic after a restart during maintenance.

## 6. Architecture

### 6.1 Reference topologies

#### BGP unicast with routed LACP PortChannels

```text
                         Routed fabric
                       /               \
             Maintenance node       Surviving node
                       \               /
                        Routed BGP peer
```

The peer uses independent routed links or PortChannels to the two nodes. For
each affected address family, verify alternate forwarding at the peer and at
the maintenance node before shutting down the routed PortChannel between them.

#### EVPN multihoming

```text
                      Remote VTEPs and fabric
                         /              \
               Maintenance leaf       Surviving leaf
                         \              /
                          CE LACP bundle
                         (one shared ESI)
```

The maintenance leaf and the surviving leaves carry the affected bridge
domains, tenant VRFs, or both. Verify an alternate forwarding path for each
affected ES and service.
Where BPP is enabled, the maintenance leaf can redirect residual fabric
traffic over the preprogrammed peer tunnel after its local ES goes down.

### 6.2 Maintenance controls and ownership

| Component | Responsibility |
|---|---|
| Operator or orchestrator | Drain BGP traffic, apply the attachment-specific isolation, then reverse the sequence after maintenance. Advance only after observing forwarding and protocol state. |
| FRR bgpd | With `bgp graceful-shutdown` set, re-advertise with the graceful-shutdown community to eBGP peers and local preference zero to iBGP peers. Maintain BGP sessions and route import. When EVPN is in use, manage advertisement, import, and withdrawal for all EVPN route types through their existing lifecycles. |
| FRR Zebra | Apply the node-wide `evpn mh lacp oos` reason to local ES aggregates. Reuse the uplink-tracking reason path and drive the isolation backend for the aggregate type. Derive ES operational state from interface notifications and notify bgpd. |
| Linux and SONiC | Apply an operator shutdown to the parent of a routed PortChannel. For EVPN OOS, Linux bonds use member protodown and the team backend changes the parent administrative state. teamd and SWSS handle LAG member state for team PortChannels. |
| Routed peers and EVPN CEs | BGP peers select alternate routed paths during the drain. LACP peers deselect the affected members after isolation. When EVPN is in use, remote VTEPs and surviving ES peers update forwarding and neighbor state. |

Manual OOS applies to local aggregates with an ESI. Its reason is independent
of uplink-down and startup-delay. The uplink-down reason is active when at
least one uplink is tracked and all tracked uplinks are down. Clearing the
last applicable EVPN reason releases the EVPN hold. Operator shutdown still
governs the administrative state. The team backend records which parent it
held so recovery does not enable an operator-disabled PortChannel.

Track the request, the kernel operation, the link notification, and the peer's
LACP selection separately. For EVPN OOS on a team PortChannel, the kernel
acknowledgment establishes whether the parent admin-state request succeeded.
Zebra updates ES operational state when it processes the link notification,
and bgpd updates the ES routes. The peer and ASIC can converge on a different
schedule.

### 6.3 BGP and Ethernet Segment route lifecycle

During cost-out and cost-in, verify the expected advertisements, path
preferences, and withdrawals for every EVPN route type used by the affected
services. When graceful shutdown is enabled, FRR refreshes outbound
advertisements across the active address families in scope, including eligible
EVPN routes of each advertised type. FRR adds the `GRACEFUL_SHUTDOWN` community
(`65535:0`) to ordinary eBGP advertisements and sets `LOCAL_PREF` to zero on
iBGP advertisements. A receiver honoring the community lowers the path's
preference. The path remains valid and can still be used if no better eligible
path exists. [RFC 8326 graceful shutdown procedure](https://www.rfc-editor.org/rfc/rfc8326.html#section-4) · [FRR graceful shutdown command](https://docs.frrouting.org/en/stable-10.7/bgp.html#clicmd-bgp-graceful-shutdown)

An explicit BGP withdrawal removes the advertised path at the receiver. The
following table describes which routes FRR withdraws on ES-down, which depend
on other state, and what must be restored during cost-in.

| Event | Expected control-plane behavior |
|---|---|
| Enable BGP graceful shutdown | Check reception of the updated attributes and verify that the remote IPv4 unicast, IPv6 unicast, and EVPN forwarding paths using the maintenance node have switched to usable alternatives. BGP sessions stay active during the drain. |
| Shut down a routed PortChannel | Routed adjacencies and any directly attached BGP sessions on the PortChannel go down. Traffic continues using the alternate paths verified before shutdown. |
| Local ES becomes operational-down | FRR processes the ES route changes below. Remote peers update the usable ES paths. |
| Bring up a routed PortChannel | Re-establish LACP and routed adjacencies, and verify installed forwarding while BGP graceful shutdown is still active. |
| Local ES becomes operational-up | FRR processes the ES recovery below. Confirm host delivery when remote peers can select the returning leaf again. |
| Disable BGP graceful shutdown | Re-advertise at normal preference, allowing remote forwarding to return to the leaf. |

| EVPN route type | Cost-out after local ES isolation | Cost-in after local ES recovery |
|---|---|---|
| RT-1 — Auto-Discovery | FRR withdraws the per-ES A-D route. With the default FRR behavior, per-EVI A-D stays advertised while the ES-to-EVI association remains configured. Remote peers remove the failed leaf from the usable paths for the ES. | FRR re-advertises per-ES A-D when the ES becomes active again. Verify the applicable per-EVI A-D routes and remote forwarding through the recovered ES. |
| RT-2 — MAC/IP Advertisement | Routes follow endpoint reachability and ownership. For an L2VNI, FRR can continue advertising a retained local MAC/IP route with its L3 extended communities suppressed while the ES is inactive. For routed-only L3MH, eligible peer takeover withdraws the local RT-2. Without eligible peer backing, the local RT-2 can stay during the bounded down-peering hold and withdraw on expiry. | FRR restores eligible L3 attributes on retained L2VNI MAC/IP routes when the ES is active. For routed-only L3MH, local neighbor validation and ownership determine whether FRR retains, re-advertises, or withdraws a local RT-2. Verify endpoint delivery as the recovered ES becomes selectable. |
| RT-3 — Inclusive Multicast Ethernet Tag (IMET) | Once surviving PEs can deliver BUM, withdraw IMET for each affected ingress-replicated L2VNI and verify remote flood-list removal. ES isolation can leave IMET advertised while the L2VNI remains active, so withdraw it separately. | Re-advertise IMET when the L2VNI can receive BUM. Verify remote flood-list restoration before the PE can resume designated-forwarder duties. |
| RT-4 — Ethernet Segment Route | FRR withdraws the local Ethernet Segment route when the ES goes down. The surviving peers recompute the designated forwarder using the remaining candidates. | FRR re-advertises the route when the local ES becomes active. Verify designated-forwarder election and BUM forwarding for the recovered ES where applicable. |
| RT-5 — IP Prefix | Routes follow eligible IPv4 and IPv6 prefixes in the tenant VRF and the EVPN export policy. FRR withdraws the affected export if isolation removes its eligible source path. Prefixes with usable eligible source paths can continue to be advertised during the drain. | FRR re-advertises withdrawn prefixes when eligible source paths return and export policy permits. Verify remote route resolution and forwarding for affected prefixes before clearing graceful shutdown. |

The route expectations follow FRR 10.7.1's existing mechanisms. The published
namespace test covers RT-1. The RT-2 through RT-5 expectations are based on the
route handlers and require validation on the target system. [FRR ES and MAC/IP handling](https://github.com/FRRouting/frr/blob/frr-10.7.1/bgpd/bgp_evpn_mh.c#L2222-L2444) · [FRR VNI flood control](https://github.com/FRRouting/frr/blob/frr-10.7.1/bgpd/bgp_evpn.c#L4940-L4958) · [FRR IP prefix export](https://github.com/FRRouting/frr/blob/frr-10.7.1/bgpd/bgp_evpn.c#L6901-L6953)

### 6.4 Forwarding checks by service

| Service | Checks during cost-out and cost-in |
|---|---|
| IPv4 or IPv6 unicast over a routed PortChannel without an ESI | Verify installed alternate next hops and traffic on those paths at both endpoints before shutdown. Verify LACP, routed adjacencies, and forwarding after startup and before restoring normal BGP preference. |
| EVPN bridging with an L2VNI | Verify MAC reachability, ES aliasing, remote flood lists, and BUM delivery across the designated-forwarder transition. |
| EVPN routing with an L3VNI | Verify programmed IP routes, recursive nexthops, and egress adjacency for each affected VRF and address family. Where a routed service also uses an L2VNI for attachment, run the bridging checks for that attachment. |
| Routed-only L3MH with an L3VNI and no L2VNI | Use L3MH neighbor synchronization and the existing port-down handoff. When eligible peer backing takes over, verify local ownership is replaced and local RT-2 is withdrawn according to the handoff lifecycle. With no eligible peer, the local binding and RT-2 remain for the bounded down-peering hold, then are cleaned up on expiry. Expiry without takeover fails hitless acceptance. At cost-in, per-ES RT-1 restoration and local neighbor validation proceed independently. Verify host delivery as the returning leaf becomes selectable. |

## 7. Maintenance procedure

### 7.1 Cost-out

Apply the BGP steps to the affected node. Use the isolation step for each
attachment in the maintenance scope.

1. **Verify surviving forwarding.** Check reachability, capacity, and the
   forwarding state for affected prefixes, VRFs, and EVPN instances. Use the
   service checks in
   [section 6.4](#64-forwarding-checks-by-service).
   Where BPP is enabled, verify that the Member, Group, and Binding are
   installed and the backup path forwards in hardware.
2. **Lower BGP preference.** Apply `bgp graceful-shutdown` to the affected BGP
   instances. Include the affected underlay and overlay instances for EVPN
   deployments. Keep peer reachability and any required VTEP reachability
   intact during the drain.
3. **Confirm the fabric drain.** Inspect forwarding next hops, ECMP membership,
   and traffic counters on the affected remote paths. Confirm the graceful
   shutdown attributes arrived and verify that surviving paths carry the
   affected routed and known-unicast traffic before taking attachments out of
   service. For EVPN, check the selected forwarding in the affected bridge
   domains and tenant VRFs. Check BUM forwarding alongside the other service
   checks in [section 6.4](#64-forwarding-checks-by-service).
4. **Isolate the access side.** For local LACP Ethernet Segments, apply
   `evpn mh lacp oos`. Verify Zebra ES operational-down and CE deselection of
   the maintenance leaf. If BPP is in use, verify its forwarding for any
   traffic still reaching the leaf.

   For a routed LACP PortChannel without an ESI, verify that both endpoints
   have installed and are using alternate forwarding paths for the affected
   traffic. If either endpoint still sends traffic over the PortChannel, keep
   it up and finish the drain. Once traffic has moved in both directions, run
   `config interface shutdown <PortChannel>` and confirm peer LACP deselection.
   The forwarding check gates shutdown. Peer deselection confirms the link is
   out of service afterward.

5. **Verify service continuity and complete cost-out.** Verify forwarding
   through the surviving paths. For EVPN, complete the route withdrawals and
   forwarding handoffs in [section 6.3](#63-bgp-and-ethernet-segment-route-lifecycle).
   Confirm the receiving PEs have processed the route changes and programmed
   the resulting forwarding state.

   Begin maintenance only once traffic in both directions has moved off the
   node and the transition meets the hitless requirement. Keep the active
   maintenance controls asserted for the maintenance interval.

### 7.2 Cost-in

1. **Start with the maintenance controls asserted.** Keep graceful shutdown
   effective before the node attracts fabric traffic. Where maintenance OOS is
   in use, keep it effective before the CE selects the node's links. Keep routed
   PortChannels shut until their cost-in step. Restore sessions on paths that
   are available while the affected attachments are held down and import
   surviving peer state.
2. **Verify forwarding readiness.** Check required routes, nexthops, neighbor
   and MAC state, and hardware programming. Check protection state where it
   is configured. Confirm that restored CE members can carry south-to-north
   traffic immediately when LACP selects them.

   For EVPN, complete the forwarding prerequisites in
   [section 6.3](#63-bgp-and-ethernet-segment-route-lifecycle) before releasing
   the ES hold.

3. **Release the access hold where applied.** For local Ethernet Segments held
   out of service, apply `no evpn mh lacp oos`. Confirm that other EVPN reasons
   are clear before expecting recovery. Verify LACP selection at the CE,
   Zebra ES state, and the expected route and forwarding recovery in
   [sections 6.3](#63-bgp-and-ethernet-segment-route-lifecycle) and
   [6.4](#64-forwarding-checks-by-service).

   For a routed PortChannel without an ESI that was shut down for maintenance,
   use `config interface startup <PortChannel>` while graceful shutdown is
   active. Verify LACP, routed adjacencies, and installed forwarding before
   restoring normal BGP preference.

4. **Restore normal BGP preference.** Apply `no bgp graceful-shutdown` only
   after verifying access forwarding. Confirm that return to normal remote
   route selection preserves traffic in both directions, then complete cost-in.

If a gate fails, stop at that stage and keep the controls needed to prevent
traffic from returning prematurely. Investigate the failed gate before
advancing.

## 8. Configuration and operational visibility

| Configuration | Context and purpose |
|---|---|
| `[no] bgp graceful-shutdown` | Existing FRR control covering the configured address families in scope. Choose global or per-instance scope. For a drain of only one address family in a dual-stack instance, use address-family-specific routing policy to deprefer the affected paths. |
| `[no] evpn mh lacp oos` | Proposed global FRR configuration command. Sets or clears only maintenance OOS. |
| `evpn mh uplink` | Existing Zebra interface configuration. Identifies an underlay interface for uplink tracking. |
| `config interface shutdown <PortChannel>` and `config interface startup <PortChannel>` | Existing SONiC controls for the routed PortChannel admin state. Apply shutdown after the two-sided drain and startup while BGP preference is still reduced. |

Use the startup configuration source that the target SONiC image actually
replays. The OOS patch can write the command to FRR's saved configuration. For
images that regenerate routing configuration, verify the management path can
replay the applicable BGP and EVPN controls. A CONFIG_DB field, YANG leaf, or
renderer change is needed only if that path cannot replay those controls.
FRR-managed mode uses the existing FRR startup configuration. Keep any
maintenance shutdown for routed PortChannels in the active SONiC configuration
source if the node will restart.

| Check | Evidence |
|---|---|
| IPv4 and IPv6 forwarding entries and interface counters at both ends of a routed PortChannel | Verify alternate next hops are installed and carrying traffic before administrative shutdown. |
| `show evpn json` | `protodownReasons` contains `maintenance` when OOS is set. Inspect any remaining reasons before expecting the ES to come up. |
| `show evpn es json` and `ip link show dev <PortChannel>` | Compare Zebra ES operational state with the kernel's parent admin and oper flags. |
| `teamdctl <PortChannel> state`, CE LACP state, and forwarding counters | Confirm local member selection and whether the CE sends traffic on the leaf's members. |
| `show bgp l2vpn evpn route [type <route-type>] [json]` | Check the expected advertisements, withdrawals, and attributes for each EVPN route type used by the affected services. |
| Neighbor and FDB state, remote forwarding entries, and traffic | Verify handoff or recovery and usable forwarding, including ASIC state. |

## 9. Data-plane and SAI impact

The maintenance control uses existing interface and LAG operations. For a
team PortChannel, teamd processes the parent admin-state change and SWSS
propagates member state through the existing SAI LAG collection and
distribution controls. Teamd stops sending LACPDUs once the parent is
admin-down. Physical member carrier can remain up, and the peer can continue
selecting the members until its LACP receive timer expires. Traffic still
using the PortChannel during that interval can be dropped. Measure peer LACP
convergence on the target image and peer. [libteam LACP transmit path](https://github.com/jpirko/libteam/blob/v1.31/teamd/teamd_runner_lacp.c#L978-L990)

The OOS change is confined to FRR and its Linux interface operations.
Deployments using BPP rely on the existing protection objects and forwarding
mode. A maintenance transition applies to each affected local ES. In routed-only
L3MH, the existing per-binding lifecycle handles the neighbor work.

## 10. Restart and recovery

The saved maintenance configuration must take effect before restored BGP
advertisements or access attachments attract traffic. Keep normal BGP
preference suppressed until forwarding passes the cost-in checks. Restore
routed PortChannels administratively during cost-in. Clear EVPN maintenance
OOS explicitly. EVPN startup-delay expiry is independent of that release.

Test a node restart while costed out and a routing-daemon restart when Linux
interfaces survive. Verify that routed PortChannels held admin-down stay down
until startup is requested. On the EVPN team backend, verify recovery of a
parent previously held by Zebra and preservation of independently configured
admin-down state.
An abrupt Zebra restart with the parent held down requires validation because
the running daemon tracks hold ownership in memory. Warm-boot and fast-boot
support is subject to the restart and forwarding checks for the target image
and configuration mode.

## 11. Testing

Use event barriers at CLI return, kernel link change, BGP route update, and
peer and ASIC forwarding. Include Zebra ES state for EVPN tests. Drive both
event orders where applicable and record packets, drops, and reordering across
the full maintenance window. Packet loss attributable to the transition fails
hitless acceptance. Exercise BPP enabled and disabled where both configurations
are supported.

| Scenario | Events and assertions |
|---|---|
| BGP fabric drain | Exercise IPv4-only, IPv6-only, and dual-stack unicast deployments without EVPN. Repeat with EVPN where deployed. Confirm the receiver retains the graceful-shutdown paths at lower preference and installs eligible alternate forwarding before attachment isolation. Verify sessions and route import stay active during the drain. For a destination with only the maintenance path, verify it remains usable and the drain check prevents isolation until an alternative is available. |
| Routed LACP PortChannel without an ESI | If either endpoint still uses the PortChannel, verify the procedure stops before shutdown. After both endpoints move traffic, shut down and verify uninterrupted bidirectional forwarding through peer LACP timeout or deselection while member carrier remains up. |
| Manual OOS and uplink tracking | Run manual OOS and last-uplink loss independently. Verify the kernel and Zebra ES transitions, both endpoints' LACP state, and RT-1 lifecycle. On team, include physical carrier staying up. |
| Overlapping holds | Assert maintenance then fail the last uplink, and reverse the order. Clear the first reason and keep the ES isolated. Clear the remaining reason and restore a previously active ES. Verify that a pre-existing or subsequently configured operator shutdown remains effective. |
| Bridged and routed service continuity | Exercise L2VNI and L3VNI services. Verify route changes against section 6.3 and forwarding against section 6.4 during cost-out and cost-in. For bridged services, check MAC reachability, BUM delivery, and duplicates with either PE initially acting as designated forwarder. For routed services, verify IPv4 and IPv6 forwarding and egress adjacencies. |
| Routed-only L3MH neighbor handoff | Exercise an eligible peer already present, an eligible peer arriving during the hold, and no eligible peer before hold expiry. Assert kernel neighbor and FDB ownership, Zebra binding state, per-ES withdrawal, per-EVI retention, and the expected RT-2 handoff or expiry. Reuse the port-down HLD's coverage for duplicate paths and peer withdrawal order. |
| Cost-in | Install forwarding before clearing manual OOS. Verify CE selection, kernel and Zebra ES recovery, per-ES RT-1 restoration, and delivery for each service. Restore normal BGP preference after the access checks pass. |
| Restart while costed out | Persist the applicable BGP and attachment controls and restart the node. Check their effective state before traffic admission. Repeat for the supported routing-daemon restart modes and complete cost-in. |
| Hardware acceptance | Send continuous bidirectional traffic for each affected service through the complete cost-out and cost-in procedure. Measure loss and reordering during fabric drain, CE deselection, optional protection, and recovery. Verify ECMP, LAG member, and protection state on the target image. |

The implementation PRs report Linux namespace validation of the team
PortChannel and local BGP RT-1 transitions and separate checks of overlapping
reasons. The target SONiC image, service forwarding, CE convergence, and
hitless operation require the system tests above.
