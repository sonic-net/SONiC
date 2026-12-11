# Bridge-Port Protection (Software Mode) on VPP Dataplane: High Level Design

## Table of Contents

1. [Revisions](#1-revisions)
2. [Scope](#2-scope)
3. [Overview](#3-overview)
4. [Design](#4-design)
5. [SONiC Configuration](#5-sonic-configuration)
6. [SAI API](#6-sai-api)
7. [VPP Implementation](#7-vpp-implementation)
8. [saivpp Implementation](#8-saivpp-implementation)
9. [Test Plan](#9-test-plan)
10. [Restrictions and Limitations](#10-restrictions-and-limitations)
11. [Open Items and Landing Order](#11-open-items-and-landing-order)
12. [Appendix A: File Changes](#appendix-a-file-changes)
13. [Appendix B: VPP API Reference](#appendix-b-vpp-api-reference)

---

## 1. Revisions

| Rev | Date | Author(s) | Changes |
|-----|------|-----------|---------|
| 0.1 | 12/04/2026 | Aaron Bernardino (aaronber@microsoft.com) | Initial draft. |
| 0.2 | 12/11/2026 | Aaron Bernardino (aaronber@microsoft.com) | Review: members per VRF, so a port can be in VLANs of several VRFs; the peer mark moves to the `sonic_ext` buffer side-band; decap-any members described; up to 1024 members; vslib reports `SOFTWARE` as the only protection mode. |

---

## 2. Scope

SAI bridge-port protection gives a protected bridge port (the PortChannel of an EVPN Ethernet Segment)
a backup path: a next-hop group of VXLAN tunnels to the peer leaves on the same segment. This document
covers **software protection mode** on the SONiC VPP dataplane, in the two layers below syncd:

- **`sonic-platform-vpp`**: a new L2 output protection node and binary API in the `sonic_ext` VPP
  plugin.
- **`sonic-sairedis`**: the virtual switch library (`vslib`). The common part keeps the protection
  state of a bridge port; the VPP part (`vslib/vpp`, saivpp) programs the plugin.

This HLD covers only the VPP platform layer. It builds on the existing SONiC Bridge-Port Protection
HLDs ([§3.3](#33-related-designs)), which define the SONiC design, the orchagent component
(`bpProtOrch`) and the FRR changes.

**In scope**

- The `SAI_BRIDGE_PORT_ATTR_BRIDGE_PORT_PROTECTION_*` attributes in software mode, on a bridge port of
  type `PORT` over a port or LAG, with a group of type `SAI_NEXT_HOP_GROUP_TYPE_BRIDGE_PORT` whose
  members are VXLAN tunnel next hops with an L3VNI.
- IPv4 and IPv6 traffic, routed or bridged out of the port, untagged or tagged. saivpp makes a VPP
  sub-interface of the bond for each tagged VLAN member; these are not protected bridge ports of their own.
- A port in VLANs of several VRFs: each VRF's frames go over that VRF's L3VNI.
- Flow-hashed spreading over the members, and the inner MAC rewrite that lets a peer route the frames.
- Loop prevention between two peers that are both on their protection path.
- Advertising the `BRIDGE_PORT` group type only when VPP supports it.
- saivpp VXLAN tunnel fixes that the protection tunnels depend on ([§8.6](#86-related-tunnel-fixes)).

**Out of scope**

- Hardware mode and its switchover notification. saivpp rejects hardware mode with
  `SAI_STATUS_NOT_SUPPORTED`; orchagent (sonic-swss#5070) programs software mode.
- When to switch over. `bpProtOrch` decides (link state, admin mode, revertive and wait-to-restore
  policy); VPP and saivpp only follow it.
- orchagent, fpmsyncd, FRR, CONFIG_DB and CLI changes.
- L2VNI members, which the Bridge-Port Protection HLD defers.
- Non-IP traffic on the protection path.

---

## 3. Overview

### 3.1 Terminology

| Term | Meaning |
|------|---------|
| ES | EVPN Ethernet Segment: the links from one multihomed host to two or more leaves, a PortChannel (LACP) on each leaf. |
| Protected interface | The VPP interface of the protected bridge port: the bond (`BondEthernet<id>`) of the ES PortChannel, or a physical port. |
| Member | One next hop of the protection group in one VRF: a VXLAN tunnel to a peer leaf on the same ES with that VRF's L3VNI, plus the peer's router MAC and the local router MAC of the VRF. |
| Frame's VRF | The VRF of the BVI (the VLAN's SVI) of the bridge domain a frame leaves from, for its IP version; table 0, the default VRF, for a bridge domain with no BVI. |
| Protection entry (entry) | The plugin's record for one protected interface (`sonic_ext_l2_prot_t`, [§7.5](#75-lifecycle-and-validation)): active or standby, and the members, grouped by VRF. |
| Active / standby | State of the VPP entry. Active: traffic leaves over the members (SAI `PROTECTION`). Standby: it leaves through the interface (SAI `PRIMARY`). |
| Committed path | `SAI_BRIDGE_PORT_ATTR_BRIDGE_PORT_PROTECTION_STATE`: `PRIMARY`, `PROTECTION`, or `NOT_APPLICABLE` without a group. |
| Router MAC | The MAC a leaf routes on in a VRF. A protected frame carries the peer's as its inner DMAC and the local one as its inner SMAC. |
| Peer frame | A frame that arrived over a member tunnel from that tunnel's peer. Usually one the peer protected, but the node does not know why the peer sent it. |

### 3.2 How it works

The SAI model (`SAI/inc/saibridge.h`) attaches protection to the bridge port, not to routes or MAC
entries:

| Attribute | Use |
|-----------|-----|
| `..._PROTECTION_NEXT_HOP_GROUP_ID` | The protection path: a group of type `BRIDGE_PORT`. The primary path is the bridge port itself. |
| `..._PROTECTION_MODE` | `SOFTWARE` or `HARDWARE`. |
| `..._PROTECTION_ADMIN_MODE` (`AUTO`, `PRIMARY`, `PROTECTION`), `..._SET_SWITCHOVER` (older boolean form) | How the control plane switches over in software mode. |
| `..._PROTECTION_STATE` (read only) | The committed path. |
| `SAI_TUNNEL_ATTR_VXLAN_TUNNEL_MAC` | The peer's router MAC, on each peer's VXLAN tunnel. |

Every MAC entry, neighbor and host route behind the bridge port inherits the protection, so a
switchover changes one object, however many hosts are behind the port.

<p align="center">
  <img src="images/bridge-port-protection-topology.png" width="720"
       alt="Two panels. Normal: traffic to host H comes down from the spine to leaf A, which sends it over its ES link; the entry is standby (SAI PRIMARY). A's ES link down: the entry is active (SAI PROTECTION); leaf A encapsulates the traffic in VXLAN with the L3VNI and sends it back up to the spine, which routes it on the outer IP to leaf B; B decapsulates it and routes it to H in its VRF over its own ES link.">
</p>

The stack programs the dataplane through SAI:

```
FRR -> fpmsyncd -> APPL_DB -> orchagent (L2NhgOrch, VxlanTunnelOrch, bpProtOrch) -> ASIC_DB -> syncd
    -> vslib (protection state) -> saivpp -> VPP binary API -> sonic_ext l2-protection nodes
    -> VXLAN encap -> peer leaf
```

This design adds the last stages. vslib keeps the committed path; saivpp resolves the protected
interface, its VRFs, their L3VNI tunnels and router MACs, and pushes one entry per protected interface; the plugin
redirects the interface's traffic while the entry is active.

Stock VPP and saivpp could not do this:

- **saivpp** ignored the protection attributes, and its capability query reported unordered ECMP only.
  orchagent could still create a `BRIDGE_PORT` group, but it protected nothing.
- **VPP** has no object that chooses between an L2 output interface and a group of tunnels. A bond that
  loses its last member drops what it is given, and its L2FIB entries still point at it.
- **The L3 FIB** can't help: hosts behind the ES route to the VLAN's BVI, which stays up when the bond
  loses its members, so a FIB backup path would never be used.

### 3.3 Related designs

| Document | Relationship |
|----------|--------------|
| [opencomputeproject/SAI#2332](https://github.com/opencomputeproject/SAI/pull/2332) (merged): SAI EVPN multihoming fast reroute for L3VNI-routed traffic | Defines the attributes implemented here. |
| [`doc/vxlan/EVPN/BridgePort_Protection_HLD.md`](../vxlan/EVPN/BridgePort_Protection_HLD.md), [SONiC#2556](https://github.com/sonic-net/SONiC/pull/2556): Bridge-Port Protection Group HLD | The SONiC design, `bpProtOrch`, and the switchover policy this layer follows. |
| [SONiC#2576](https://github.com/sonic-net/SONiC/pull/2576): Bridge-Port Protection Group FRR HLD | How FRR computes the backup group. |
| [`doc/vxlan/EVPN/EVPN-L3MH-Neighbor-Sync.md`](../vxlan/EVPN/EVPN-L3MH-Neighbor-Sync.md), [SONiC#2543](https://github.com/sonic-net/SONiC/pull/2543): EVPN L3 multihoming neighbor sync | Installs the host neighbors behind the protected bridge port and pins their MACs to the local bond. |
| [sonic-swss#5070](https://github.com/sonic-net/sonic-swss/pull/5070): software-mode protection orchestration | The orchagent code that drives the SAI calls. |
| [sonic-swss#4965](https://github.com/sonic-net/sonic-swss/pull/4965): L3VNI for the default VRF | Lets the protection tunnels use the default VRF. |
| [sonic-sairedis#2198](https://github.com/sonic-net/sonic-sairedis/pull/2198): shared VPP VXLAN encap tunnels | The shared tunnel table the protection tunnels join. |
| [sonic-sairedis#2229](https://github.com/sonic-net/sonic-sairedis/pull/2229): VRF L3VNI SVI router MAC | Makes a receiving leaf accept the router MAC that protected frames carry. |
| [`sonic-platform-vpp/docs/HLD/vxlan-vnet.md`](https://github.com/sonic-net/sonic-platform-vpp/blob/master/docs/HLD/vxlan-vnet.md) | The saivpp VXLAN tunnel model for VNET. |

---

## 4. Design

### 4.1 Motivation

In EVPN L3 multihoming, a host is attached to several leaves over an all-active ES, and each leaf
routes to the host's /32 or /128 over its own link. When that link fails, the leaf keeps receiving the
host's traffic until the control plane reconverges. The protection group closes that window: the leaf
sends the traffic over a VXLAN tunnel to a peer that still has a link to the host.

On an ASIC this happens in hardware. On SONiC-VPP, without this design, the leaf drops the traffic:
saivpp accepts the group but doesn't act on it, so the EVPN L3 multihoming stack can't be run end to
end on a virtual switch, in simulation, a lab or CI.

### 4.2 Expected behaviour

For a frame the bridge sends out of a protected interface or one of its VLAN sub-interfaces:

| Protection entry | Frame | Result | VPP counter ([§7.6](#76-counters-api-and-cli)) |
|------------------|-------|--------|---------|
| None, or standby | Any | Sent out of the interface as usual. | none |
| Active | IPv4 or IPv6 | Sent over one member of the frame's VRF chosen by flow hash: VLAN tags removed, inner DMAC = the peer's router MAC, inner SMAC = the local router MAC of the VRF, then VXLAN-encapsulated with that VRF's L3VNI. | `PROTECTED` |
| Active | IPv4 or IPv6, no member in the frame's VRF | Dropped, as an empty next-hop group would. | `NO_MEMBER` |
| Active | Non-IP | Dropped: L3VNI tunnels carry routed traffic only. | `NON_IP` |
| Active | Peer frame from one of this entry's members | Dropped, never sent back ([§4.4](#44-loops-between-peers)). | `FROM_PEER` |
| Standby | Peer frame | Sent out of the interface: the peer's protection traffic arriving where it should. | none |

The peer decapsulates into its VRF, routes on the inner destination IP and delivers over its own link.
With the members already in place, no route, neighbor or MAC entry changes on either leaf. In VPP a
switchover is one `set` call, whose cost depends on the number of members and sub-interfaces, not on the
number of hosts. saivpp recomputes the entry first; without a VRF source MAC, choosing the inner SMAC
scans the routes ([§8.3](#83-vrf-tunnels-and-inner-macs)).

### 4.3 Approach

The protection is new nodes in the existing `sonic_ext` plugin; there is no core VPP patch. Like other
`sonic_ext` features, the nodes sit on VPP feature arcs and saivpp enables them per interface through a
binary API. The node runs on the protected interface's L2 output arcs and, while active, hands each
frame to a member VXLAN tunnel's output node. Stock VPP does the rest: VXLAN encap, the underlay FIB and
ECMP, the inner-aware encap hash (patch `0015`), and the tunnel counters.

| Alternative | Why not |
|-------------|---------|
| Re-point each host's L2FIB entry to a tunnel | O(MACs) per switchover, no spreading, no inner MAC rewrite, and it needs an L2VNI. |
| Override each host route with a higher-priority FIB entry | O(hosts) per switchover, misses bridged traffic. |
| FIB backup path behind the BVI | The BVI stays resolved, so the backup is never taken. |
| Change the bond or `l2-output` in core VPP | A feature-specific core patch for behaviour that fits in a plugin. |
| Encapsulate in the node | Duplicates VPP's VXLAN encap, counters and underlay ECMP. |

### 4.4 Loops between peers

If two leaves both lose their link to a host, or are both forced onto protection, before the control
plane removes them from each other's group, each would send the host's traffic to the other until its
TTL ran out. The plugin never protects a frame back into the group it came from:

- A member tunnel marks the frames it receives from its own peer VTEP. The peer is identified by the
  outer source address, so a decap-any tunnel does not mark frames from other VTEPs.
- An active entry drops a frame marked by one of its own members (`FROM_PEER`). A standby entry
  delivers it.
- A frame marked by a member of another entry only is protected as usual: that peer is not on this ES.

This stops a loop between two leaves that list each other. While the control plane converges, a frame
can still take more protection hops (for example A to B after B removed A, then B to C), and each
receiving leaf routes the frame, so TTL bounds the path. A copy that `l2-flood` makes of a peer frame
loses the mark ([§7.4](#74-peer-marking)) and can be protected once more. The peer it reaches marks it
again and routes it, so each such hop also costs a TTL. Flooding is rare here, since the control
plane pins the hosts' MACs to the protected port.

<p align="center">
  <img src="images/bridge-port-protection-data-path.png" width="560"
       alt="Leaf A, ES link down, entry active: fabric traffic to H is routed in the VRF to the BVI and bridge domain, leaves on BondEthernet0 or its VLAN sub-interface, and the sonic-ext-l2-protection-ip4 node strips the tag, rewrites DMAC to B's router MAC and SMAC to A's, picks a member by flow hash and hands it to vxlan4-encap with the L3VNI. Leaf B, entry standby: VXLAN decap, the peer-marking node marks the frame if an entry on B lists this tunnel, B routes it in the VRF to H, and its bond output passes it to host H.">
</p>

If B's entry were also active, B would drop the marked frame (`FROM_PEER`) instead of sending it back.

### 4.5 Compatibility and impact

- **API.** The messages are in their own API file, `sonic_ext_l2_protection.api` (v1.0.0), so the
  `sonic_ext.api` CRCs are unchanged and an older saivpp works with the new plugin. A newer saivpp with
  an older plugin finds no message table, reports the feature unsupported and does not advertise the
  `BRIDGE_PORT` group type.
- **Cost when unused.** The nodes run only on protected interfaces and member tunnels. On a standby
  protected interface, the node adds one vector lookup and one flag test per frame.
- **Buffer side-band.** The peer mark is kept in the `sonic_ext` per-buffer side-band
  (`sonic_ext_vnet_buf_t`, `README.sonic_ext.vnet_buf.md`), not in VPP buffer flags or the opaque areas.
  Every entry holds a side-band reference. The side-band needs VPP's buffer callbacks, which bufmon also
  takes while it traces buffers (`set buffer traces on`). So no entry can be created while bufmon
  traces, and bufmon can't start while an entry exists.
- **Existing objects.** Routes, neighbors and FDB entries are programmed as before. A protection
  tunnel is the same VPP tunnel an EVPN route next hop to that peer and VNI uses; giving that tunnel
  source-independent decap tries to recreate it and move its routes to the new tunnel ([§8.3](#83-vrf-tunnels-and-inner-macs)).
- **Other `sonic-vs` platforms.** The protection state is in the common vslib code, so every virtual
  switch rejects hardware mode, reports `SOFTWARE` as the only protection mode ([§6.4](#64-capability-query))
  and, except the BCM81724 gearbox, reports `PROTECTION_STATE`; only VPP forwards on the protection path.
- **Build.** The plugin change bumps `VPP_VERSION` in `rules/vpp.mk`, which sets `VPP_VERSION_SONIC`, the
  prebuilt VPP cache key.

---

## 5. SONiC Configuration

No CONFIG_DB table or CLI is added. orchagent drives the SAI attributes as the Bridge-Port Protection HLD
describes.

The platform has one knob, on by default: the `l2-protection` keyword of the `sonic-ext` stanza. To turn
it off, set it in `/etc/sonic/vpp/syncd_vpp_env`:

```
SONIC_EXT_CONFIG=l2-protection=off
```

`vpp_init.sh` renders this as `sonic-ext { l2-protection off }` in VPP's startup configuration. With
`VPP_CONF_DB=y`, it ignores `SONIC_EXT_CONFIG`: `vppcfgd` generates `/etc/sonic/vpp/startup.conf` from
`/etc/sonic/vpp/vpp_template.json` and the `PLATFORM|vpp` entry of CONFIG_DB and STATE_DB. The shipped
template does not load `sonic_ext_plugin.so`, which saivpp requires at startup, so that mode needs a
template that loads it; to turn the feature off there, add `"sonic-ext": {"l2-protection": "off"}` to
the template, then restart `vppcfg.service`, which reads the template only when it starts. A
`sonic-ext` value in either database's `PLATFORM|vpp` entry overrides the template, so check that
`startup.conf` has `sonic-ext { l2-protection off }`. syncd caches the answer, so in either mode a
change then needs VPP and syncd restarted.

With the feature off, or a `sonic_ext` plugin without the protection API:

| SAI operation | Result |
|---------------|--------|
| Capability query for `SAI_NEXT_HOP_GROUP_ATTR_TYPE` | `DYNAMIC_UNORDERED_ECMP` only. |
| Create a bridge port with a group, or set its group | `SAI_STATUS_NOT_SUPPORTED`; nothing changes. |
| Set the group to `SAI_NULL_OBJECT_ID` | Succeeds. |

The plugin also refuses `set` and `del` with `VNET_API_ERROR_FEATURE_DISABLED`.

A feature query that VPP does not answer is not taken as "off": attaching a group returns
`SAI_STATUS_FAILURE`, which `bpProtOrch` retries, and the capability query fails. saivpp asks again on each call until VPP answers, then keeps that
answer.

---

## 6. SAI API

This design adds no SAI API. saivpp implements the bridge-port protection attributes defined in
[opencomputeproject/SAI#2332](https://github.com/opencomputeproject/SAI/pull/2332) (merged) and the
existing SAI objects they use ([§3.3](#33-related-designs)). The only new API is the VPP binary API between
saivpp and the plugin ([§7.6](#76-counters-api-and-cli)).

### 6.1 Handled operations

| SAI object type | Operation / attribute | Handling |
|-----------------|----------------------|----------|
| `BRIDGE_PORT` (type `PORT`) | Create or set `..._PROTECTION_NEXT_HOP_GROUP_ID` | vslib validates and stores it; saivpp pushes the VPP entry. Null detaches and deletes the entry. |
| `BRIDGE_PORT` | `..._PROTECTION_ADMIN_MODE`, `..._SET_SWITCHOVER` | Select the committed path ([§6.2](#62-committed-path)); saivpp sets the entry active or standby. |
| `BRIDGE_PORT` | `..._PROTECTION_MODE` | `SOFTWARE` accepted; `HARDWARE` returns `SAI_STATUS_NOT_SUPPORTED`. |
| `BRIDGE_PORT` | `..._PROTECTION_REVERTIVE`, `..._PROTECTION_WAIT_TO_RESTORE_TIME` | Stored and read back once set; not acted on (the control plane owns that policy). |
| `BRIDGE_PORT` | Get `..._PROTECTION_STATE` | The committed path. On `PORT` bridge ports, an unset group, mode, admin mode or switchover reads back as its SAI default. |
| `BRIDGE_PORT` | Remove | The VPP entry is removed first; if the remove then fails, saivpp tries to restore the entry. |
| `NEXT_HOP_GROUP_MEMBER` (in a `BRIDGE_PORT` group) | Create, remove, set `NEXT_HOP_ID` | Re-sync every bridge port using the group. |
| `NEXT_HOP` (`BRIDGE_PORT`) | `IP`, `TUNNEL_ID` | Identify the peer VTEP and its VXLAN tunnel. |
| `TUNNEL` (VXLAN) | `VXLAN_TUNNEL_MAC` | The member's inner DMAC. |
| `TUNNEL_MAP_ENTRY` | `VIRTUAL_ROUTER_ID_TO_VNI`, `VNI_TO_VIRTUAL_ROUTER_ID` | Select the member's L3VNI. |
| `VIRTUAL_ROUTER`, `SWITCH` | `SRC_MAC_ADDRESS`, `VXLAN_DEFAULT_ROUTER_MAC` | Inner SMAC and the default inner DMAC ([§8.3](#83-vrf-tunnels-and-inner-macs)). |

### 6.2 Committed path

`PROTECTION_STATE` is read-only. It reports which path carries traffic to the host: `PRIMARY` (the local ES
link) or `PROTECTION` (the VXLAN backup group). In hardware mode the ASIC would switch on its own when the
link fails. In software mode nothing in VPP switches on its own: orchagent selects the path with
`ADMIN_MODE` or `SET_SWITCHOVER`, so vslib reports the last path selected. The table shows how each SAI
call changes it:

| SAI call on the bridge port | `PROTECTION_STATE` after the call |
|-----------------------------|-----------------------------------|
| Any call while the bridge port is not of type `PORT` or has no group | `NOT_APPLICABLE` |
| Create with a group, or set `PROTECTION_NEXT_HOP_GROUP_ID` from null to a group (group attached) | `PROTECTION` if `ADMIN_MODE` is `PROTECTION` (or, with no admin mode, `SET_SWITCHOVER` is true); else `PRIMARY` |
| Set `ADMIN_MODE` to `PRIMARY` or `PROTECTION` | That path |
| Set `ADMIN_MODE` to `AUTO`, or `SET_SWITCHOVER` to false | Unchanged |
| Set `SET_SWITCHOVER` to true | `PROTECTION` |
| Set `PROTECTION_NEXT_HOP_GROUP_ID` to another group (group replaced) | Unchanged |
| Set `PROTECTION_NEXT_HOP_GROUP_ID` to null (group detached) | `NOT_APPLICABLE` |

`SET_SWITCHOVER` and `ADMIN_MODE` are one control: setting either updates the other, so `ADMIN_MODE`
reads back the last request made through either. When both are given at create, `ADMIN_MODE` wins.

### 6.3 Return codes

| Condition | Status |
|-----------|--------|
| Hardware mode; a group on a non-`PORT` bridge port; feature off or missing in VPP; a member next hop not of type `BRIDGE_PORT` or a tunnel not VXLAN | `SAI_STATUS_NOT_SUPPORTED` |
| Group missing or not of type `BRIDGE_PORT`; a member to an unspecified or multicast VTEP | `SAI_STATUS_INVALID_PARAMETER` |
| Feature query unanswered; member next hop or tunnel missing; tunnel used by an L2VNI or decapsulating into another VRF; any other VPP failure | `SAI_STATUS_FAILURE` |
| A group member beyond the 1024th, or more than 1024 usable members over the port's VRFs | `SAI_STATUS_INSUFFICIENT_RESOURCES` |
| A VLAN member that VPP can't yet take safely ([§8.5](#85-error-handling)) | `SAI_STATUS_INSUFFICIENT_RESOURCES`, so orchagent retries |

SAI's usual object-reference checks run at member create. The protection checks on a member's next
hop, tunnel and VTEP run only when saivpp syncs a bridge port that uses the group: a member created in
a group that no bridge port uses is accepted, and attaching the group fails instead. The checks run
once per VRF of the port. A member waits until its tunnel has both L3VNI mappings for the VRF and the
VRF has a VPP table ([§8.3](#83-vrf-tunnels-and-inner-macs)); until then its VTEP isn't checked in that
VRF.

A failed create or set is undone as [§8.5](#85-error-handling) describes; putting VPP back is best effort.

A member whose tunnel has no L3VNI for the VRF yet is not an error: it is left out until its tunnel maps
are complete.

### 6.4 Capability query

| Query | Answer |
|-------|--------|
| `SAI_NEXT_HOP_GROUP_ATTR_TYPE` | `[DYNAMIC_UNORDERED_ECMP, BRIDGE_PORT]` when the feature is supported, else `[DYNAMIC_UNORDERED_ECMP]`; an unanswered feature query gives `SAI_STATUS_FAILURE`. |
| `SAI_BRIDGE_PORT_ATTR_BRIDGE_PORT_PROTECTION_MODE` | `[SOFTWARE]`, from the common vslib code on every virtual switch, whatever the feature state. |

A list that is too short gets the needed count and `SAI_STATUS_BUFFER_OVERFLOW`.

The two answers are separate gates. The Bridge-Port Protection HLD has `bpProtOrch` check at startup
whether `HARDWARE` is supported, and fall back to `SOFTWARE` when it isn't; the mode answer settles that
on a virtual switch. Whether protection can be attached at all follows the next hop group answer: with
the feature off, `BRIDGE_PORT` is not listed, and attaching a group returns `SAI_STATUS_NOT_SUPPORTED`
([§5](#5-sonic-configuration)).

---

## 7. VPP Implementation

### 7.1 Components and state

```
vppbld/plugins/src/sonic_ext/
├── l2_protection.c              # nodes, arc registration, set/del, interface hook, CLI
├── l2_protection_api.c          # binary API handlers
├── sonic_ext_l2_protection.api  # new API file, v1.0.0
├── sonic_ext.h, sonic_ext.c     # types, feature toggle, API hookup
├── sonic_ext_vnet_buf.h         # side-band: the peer-mark flag and peer id
├── README.sonic_ext.vnet_buf.md # side-band users
├── CMakeLists.txt, FEATURE.yaml
vppbld/plugins/tests/sonic_ext/test_sonic_ext_l2_protection.py
```

State lives in `sonic_ext_main`. The main thread writes it under the worker barrier; the nodes read it:

```c
typedef struct {
  u32 tunnel_sw_if_index;
  mac_address_t dst_mac;                     /* peer's router MAC */
  u32 table_id;                              /* the VRF whose frames it carries */
  mac_address_t src_mac;                     /* local router MAC of the VRF */
  u16 peer_id;                               /* the tunnel's peer id */
  u32 next_index[SONIC_EXT_L2_PROT_N_ARCS];  /* per arc, to the tunnel's output node */
} sonic_ext_l2_prot_member_t;

typedef struct {
  u32 table_id;
  mac_address_t src_mac;
  u32 first;                           /* its members are contiguous */
  u32 n_members;
} sonic_ext_l2_prot_vrf_t;

typedef struct {
  u32 sw_if_index;                     /* protected sup interface */
  u8 active;
  sonic_ext_l2_prot_member_t *members; /* vec, grouped by VRF */
  sonic_ext_l2_prot_vrf_t *vrfs;       /* vec, one per VRF with members */
  u32 *tx_sw_if_indices;               /* the interface and its sub-interfaces */
} sonic_ext_l2_prot_t;

sonic_ext_l2_prot_t *l2_prots;        /* pool */
u32 *l2_prot_index_by_tx;             /* per TX sw_if_index: entry or ~0 */
u32 *l2_prot_peer_refs;               /* per tunnel: number of entries listing it */
u16 *l2_prot_peer_ids;                /* per member tunnel: its peer id */
ip46_address_t *l2_prot_peer_addrs;   /* per member tunnel: its peer VTEP */
u32 *l2_prot_peer_tunnels;            /* pool of peer ids: each one's tunnel */
```

### 7.2 Feature arcs

| Node | Arc | Ordering | Enabled on |
|------|-----|----------|------------|
| `sonic-ext-l2-protection-ip4` / `-ip6` | `l2-output-ip4` / `-ip6` | after `acl-plugin-out-ip{4,6}-l2` and `sonic-ext-l2-isolation-ip{4,6}` | the protected interface and its VLAN sub-interfaces |
| `sonic-ext-l2-protection-nonip` | `l2-output-nonip` | after `sonic-ext-l2-isolation-nonip`, before `l2-output-feat-arc-end` | same |
| `sonic-ext-l2-protection-peer-ip4` / `-ip6` | `l2-input-ip4` / `-ip6` | before `sonic-ext-ip2me-ip{4,6}` and `acl-plugin-in-ip{4,6}-l2` | every member tunnel |

- The ACL plugin's L2 output ACLs still apply to protected frames, as does the EFP check `l2-output`
  makes with tag rewrite. So do SAI isolation groups (the sonic_ext `isolation-group` feature): a frame
  isolated from the protected interface is dropped, not sent to a peer that could send it back.
  Features VPP runs after the arc (classic `l2-output-acl`, output classify,
  the `l2-efp-filter` node, SPAN) do not, and neither do the member tunnel's L2 output features: the
  node sends the frame straight to the tunnel's VXLAN encap.
- The L2 output arcs run before VPP checks the link state, so the node still sees the frames of a bond
  with no active member.
- VPP clears an interface's L2 feature-arc bits when it leaves a bridge domain and doesn't restore them
  on rejoin. Every `set` re-enables them, and saivpp re-pushes after a VLAN membership change.
- A VLAN sub-interface created later is covered automatically by an interface add/del hook.

### 7.3 Node algorithm

<p align="center">
  <img src="images/bridge-port-protection-node-flow.png" width="1000"
       alt="Decision chain for a frame leaving a protected interface or its VLAN sub-interface: no entry or standby, send out of the interface as usual; active and marked by a member of this entry, drop FROM_PEER; not IPv4 or IPv6, drop NON_IP; no member in the frame's VRF, drop NO_MEMBER; otherwise a flow hash picks a member of that VRF, VLAN tags are stripped, DMAC is set to the peer router MAC and SMAC to the VRF's local router MAC, and the member tunnel's vxlan4 or vxlan6 encap sends it with the VRF's L3VNI, counted as PROTECTED.">
</p>

1. Look up the TX interface's entry. No entry, or standby: continue on the arc.
2. Marked by any of this entry's members, in any VRF: drop (`FROM_PEER`).
3. On the non-IP arc, or if the first buffer is too short for the IP header: drop (`NON_IP`). The IP
   header starts at the frame's current L2 header length (the tags ethernet-input parsed, after tag
   rewrite), the same header VPP chose the arc by. A frame whose IP header is behind a tag VPP did not
   parse is on the non-IP arc, so it is dropped rather than slipping past the IP egress ACLs.
4. Find the frame's VRF: the IPv4 or IPv6 table, by arc, of the BVI of the frame's bridge domain
   (`l2.bd_index`, which the L2 output path keeps), or table 0 if the bridge domain has no BVI. No
   member in that VRF: drop (`NO_MEMBER`). This covers routed frames, which reach the bridge domain
   through its BVI, and bridged ones alike.
5. Hash source and destination address and protocol, plus TCP/UDP ports when the packet is not a
   fragment and the ports are in the first buffer, so all fragments of a datagram take one member.
   IPv6 steps over at most one hop-by-hop header. Pick the VRF's member `hash % n_members`. A VRF's
   members are contiguous and in saivpp's peer order, so the same flow picks the same peer in every VRF
   that has the same peers.
6. Strip the tags and write a new Ethernet header before the IP header: DMAC = member `dst_mac`,
   SMAC = the VRF's `src_mac`.
7. Set the TX interface to the member tunnel and send to its `vxlan4-encap` or `vxlan6-encap` node.

A packet trace shows the node's record followed by the encap (values illustrative):

```
sonic-ext-l2-protection-ip4
  SONIC-EXT-L2-PROTECTION: tx 5 protected via 9 table 10 hash 0x6b1e94c2
vxlan4-encap
  VXLAN encap to vxlan_tunnel3 vni 10000
```

### 7.4 Peer marking

Peer marking implements the loop prevention in [§4.4](#44-loops-between-peers). It flags each frame that
a peer leaf sent over a protection tunnel, so an active entry drops that frame
([§7.3](#73-node-algorithm) step 2) instead of sending it back to the same peer.

- **Where it runs:** on the tunnel's IPv4 and IPv6 L2 input arcs, while at least one entry lists the
  tunnel as a member (`l2_prot_peer_refs`). If the tunnel leaves a bridge domain and rejoins it,
  marking resumes after the next `set` that lists it.
- **Peer ids:** when the first entry lists a tunnel, the plugin gives it a 16-bit peer id from a pool
  and caches its destination, which is the peer VTEP. The id goes back to the pool when the last entry
  drops the tunnel or VPP deletes it.
- **Decap-any members:** saivpp shares each member tunnel with the EVPN route next hops to the same peer
  and L3VNI, and makes it decap-any (source-independent decap, patch `0017`) when it creates it
  ([§8.3](#83-vrf-tunnels-and-inner-macs)). A decap-any tunnel also receives what other VTEPs send to
  that VNI. VPP tries the exact (source, destination, VNI) key before the decap-any one, so the peer's
  own frames always come in on its own member tunnel; the outer source tells the rest apart.
- **What it compares:** the outer IP source with the cached peer VTEP. The outer header is still in the
  buffer, just in front of the decapsulated frame: no L2 input feature runs before the arc.
- **Non-IP frames** are never marked; an active entry drops them anyway (`NON_IP`).

The result of the comparison:

- **Match:** set `SONIC_EXT_VNET_BUF_PROTECTION_PEER` in the frame's side-band flags and record the
  tunnel's peer id in the side-band; count `MARKED`.
- **No match:** another VTEP through a decap-any tunnel; count `OTHER_VTEP`, don't mark.
- **Outer header not where VXLAN leaves it** (IPv4 options, not UDP, outside the buffer): mark. Dropping
  is the safe side.

The mark is set at L2 input because routing replaces the RX interface. It is kept in the `sonic_ext`
side-band ([§4.5](#45-compatibility-and-impact)), which uses no buffer flag or opaque field. Side-band
slots belong to a buffer, so the copies `l2-flood` makes of a frame lose the mark; [§4.4](#44-loops-between-peers)
bounds what that costs. One of the copies is the original buffer and keeps the mark.

### 7.5 Lifecycle and validation

saivpp creates, changes and removes protection entries with the `set` and `del` API calls
([§7.6](#76-counters-api-and-cli)). There is one entry per protected interface (full state in
[§7.1](#71-components-and-state)):

```c
typedef struct {
  u32 sw_if_index;                     /* protected interface, e.g. BondEthernet0 */
  u8 active;                           /* 1: send over the members (SAI PROTECTION) */
  sonic_ext_l2_prot_member_t *members; /* per VRF, one per peer leaf on the ES */
  sonic_ext_l2_prot_vrf_t *vrfs;       /* each VRF's members and router MAC */
  u32 *tx_sw_if_indices;               /* the interface and its VLAN sub-interfaces */
} sonic_ext_l2_prot_t;

typedef struct {
  u32 tunnel_sw_if_index;              /* VXLAN tunnel to the peer leaf, VRF's L3VNI */
  mac_address_t dst_mac;               /* inner DMAC: the peer's router MAC */
  u32 table_id;                        /* the VRF whose frames it carries */
  mac_address_t src_mac;               /* inner SMAC: the local router MAC of the VRF */
} sonic_ext_l2_prot_member_t;          /* trimmed: peer id and per-arc next indices omitted */
```

`set` takes the members in any order and groups them by `table_id`, keeping their order within a VRF.

The plugin also cleans up by itself when VPP deletes an interface or tunnel that an entry uses. The first
table lists what the plugin does for each event; the second lists the checks a `set` must pass.

| Event | Plugin action |
|-------|---------------|
| `set`, no entry yet | Take a side-band reference; create the entry; enable the output arcs on the interface and its sub-interfaces. |
| `set`, entry exists | Replace `active` and the members; update the tunnels' peer references and ids. |
| `del` | Disable the arcs, release the peer references and the side-band reference, free the entry. |
| Sub-interface added / deleted | Enable the arcs on it / forget it. |
| Protected interface deleted | Disable its arcs and remove its entry. |
| Member tunnel deleted | Remove it from every entry; disable its marking, free its peer id, reset its count and peer address. |

`set` and `del` take the worker barrier. A `set` that fails any check leaves the entry as it was:

| Check | Error |
|-------|-------|
| Feature on | `VNET_API_ERROR_FEATURE_DISABLED` |
| Interface exists and is not `local0` | `VNET_API_ERROR_INVALID_SW_IF_INDEX` |
| Interface is a sup interface | `VNET_API_ERROR_INVALID_INTERFACE` |
| At most 1024 members, over all VRFs | `VNET_API_ERROR_INVALID_VALUE` |
| No member is the protected interface or one of its sub-interfaces | `VNET_API_ERROR_INVALID_VALUE_2` |
| Each member exists and is a VXLAN tunnel with a non-multicast destination that decapsulates to `l2-input` | `VNET_API_ERROR_INVALID_SW_IF_INDEX_2` |
| The members of a VRF have the same `src_mac` | `VNET_API_ERROR_INVALID_VALUE_3` |
| A new entry can take a side-band reference (bufmon isn't tracing) | `VNET_API_ERROR_RSRC_IN_USE` |
| A free 16-bit peer id for each new member tunnel | `VNET_API_ERROR_TABLE_TOO_BIG` |

### 7.6 Counters, API and CLI

The plugin has three interfaces:

- **Counters** show what happened to each packet, for example how many were protected or dropped.
- **The binary API** (`sonic_ext_l2_protection.api`) is how saivpp programs the entries.
- **The CLI** does the same by hand, for testing and debugging.

| Node | Counters (`show errors` prints their descriptions) |
|------|----------|
| `sonic-ext-l2-protection-*` | `PROTECTED`, `NO_MEMBER`, `NON_IP`, `FROM_PEER` |
| `sonic-ext-l2-protection-peer-*` | `MARKED`, `OTHER_VTEP` |

The member tunnel's TX counters count protected packets after encap.

| Message | Purpose |
|---------|---------|
| `sonic_ext_l2_protection_set` | Add or replace an interface's entry: `sw_if_index`, `active`, up to 1024 `{tunnel_sw_if_index, dst_mac, table_id, src_mac}` (a `u16` count). |
| `sonic_ext_l2_protection_del` | Remove an entry (`VNET_API_ERROR_NO_SUCH_ENTRY` if absent). |
| `sonic_ext_l2_protection_dump` / `_details` | List the entries. |

```
vpp# sonic-ext l2-protection <interface> [active|standby] [[table <id>] src-mac <mac> [member <vxlan-tunnel> <peer-router-mac>]...]...
vpp# sonic-ext l2-protection <interface> del
vpp# show sonic-ext l2-protection
BondEthernet0: active
  covers:
    BondEthernet0
    BondEthernet0.100
  members: 2
    table 10, src-mac 02:00:00:00:00:01: 1
      vxlan_tunnel3 02:00:00:00:00:02 (peer 0)
    table 20, src-mac 02:00:00:00:00:11: 1
      vxlan_tunnel4 02:00:00:00:00:02 (peer 1)
```

The CLI replaces the whole entry, like the API. `table` and `src-mac` apply to the members that follow
them; `table` defaults to 0, and a member needs a `src-mac` given since the last `table`.

---

## 8. saivpp Implementation

### 8.1 Components

| File | Role |
|------|------|
| `vslib/SwitchStateBase.{cpp,h}` | Common to all virtual switches: validation, committed path, `SET_SWITCHOVER`/`ADMIN_MODE` equivalence, defaults on read, the protection mode capability. |
| `vslib/vpp/SwitchVppBridgePortProtection.cpp` (new) | Sync, removal and resync of the VPP entries; VRF choice; tunnel references. |
| `vslib/vpp/SwitchVpp.{cpp,h}` | Create/set/remove hooks, the capability query, per-port state `m_bp_protection`. |
| `vslib/vpp/TunnelManager.{cpp,h}` | Protection tunnels (`acquire_`/`release_protection_vxlan_tunnel`), inner source MAC, tunnel fixes. |
| `vslib/vpp/SwitchVppNexthop.cpp`, `SwitchVppRif.cpp`, `SwitchVppRoute.cpp`, `SwitchVppFdb.cpp` | Resync triggers. |
| `vslib/vpp/vppxlate/SaiVppXlate.{c,h}` | `vpp_sonic_ext_l2_protection_supported`, `_set`, `_del`; reply tags. |

Per protected bridge port, saivpp keeps the entry it last pushed or tried to push:

```cpp
struct BridgePortProtectionMember {
    uint32_t tunnel_sw_if_index;
    std::array<uint8_t, 6> dst_mac;       // peer router MAC
    uint32_t table_id;                    // VPP table of the member's VRF
    std::array<uint8_t, 6> src_mac;       // the VRF's router MAC
};

struct BridgePortProtection {
    sai_object_id_t nhg_oid;
    uint32_t sw_if_index;                 // the port or bond
    bool active;                          // committed path == PROTECTION
    std::vector<BridgePortProtectionMember> members;
    std::vector<std::pair<sai_object_id_t, TunnelManager::L2TunnelKey>> held;  // tunnel references
    bool synced;                          // false after a failed VPP call
};
```

### 8.2 Sync algorithm

`syncBridgePortProtection(bridge_port, force)` builds the entry from the SAI objects and pushes it if it
changed, is out of step, or the sync is forced:

1. No group: remove the entry and return.
2. Not of type `PORT`, or VPP lacks the feature: `SAI_STATUS_NOT_SUPPORTED`.
3. Collect the port's VRFs ([§8.3](#83-vrf-tunnels-and-inner-macs)).
4. Resolve the port or LAG to its VPP interface (the port, or `BondEthernet<id>`); the plugin covers the
   sub-interfaces.
5. `active` = committed path is `PROTECTION`.
6. For each VRF, in OID order: choose its inner SMAC, then, for each group member in OID order, acquire
   its protection tunnel for that VRF. Skip a member whose L3VNI maps for that VRF are not complete yet.
7. More than 1024 members over all VRFs: `SAI_STATUS_INSUFFICIENT_RESOURCES`.
8. Call `vpp_sonic_ext_l2_protection_set`. If the port's VPP interface changed, delete the entry on the
   old one, unless saivpp knows it can only be another bridge port's; a failed delete is logged and does
   not fail the set.
9. Release the old tunnel references only after the new ones are held, so a tunnel that the old and
   new members share is not deleted in between.

### 8.3 VRF, tunnels and inner MACs

**VRFs.** The port's VRFs are those its VLANs are routed in, through their SVIs. A VLAN with no SVI, or
a port in no VLAN, adds the default VRF, as VPP takes table 0 for a bridge domain with no BVI. Each
VRF gets its own members, one per peer, over that VRF's L3VNI, so the peer decapsulates each frame into
the VRF it left in. A VRF that has no VPP table or L3VNI yet gets no members; while active, its frames
are dropped (`NO_MEMBER`) until a resync adds them. Every VRF has the same peers: the group's
next hops, as in the Bridge-Port Protection HLD.

**Tunnels** (`TunnelManager::acquire_protection_vxlan_tunnel`):

- The next hop must be of type `BRIDGE_PORT` with a VXLAN tunnel. The tunnel's source IP and the next
  hop's IP are the outer addresses.
- The VNI is the tunnel's `VIRTUAL_ROUTER_ID_TO_VNI` entry for the VRF. The member also waits for the
  reverse `VNI_TO_VIRTUAL_ROUTER_ID` entry and the VRF's VPP table, and is added by a later resync.
- The VPP tunnel is shared, keyed by (source, destination, VNI), with EVPN route next hops to the same
  peer and VNI. A new one is created with source-independent decap. One that only sends, without the
  flag, is recreated with it, since VPP reads that flag only at create; if VPP refuses, the member
  fails. If senders remain when the last decap owner goes, saivpp tries to hand the decap to a route
  next hop waiting for it, else tries to recreate the tunnel without the flag.
  One that already decapsulates into the same VRF is shared as it is.
- A tunnel used by an L2VNI, or already decapsulating into another VRF, is refused
  (`SAI_STATUS_FAILURE`).
- Releasing drops the reference and deletes the tunnel with its last user. A release that fails is
  retried on the next release and after every SAI create, remove or set request.

**Inner MACs.**

| Field | Source |
|-------|--------|
| Inner SMAC | The VRF's `SRC_MAC_ADDRESS`; else the MAC of its L3VNI VLAN router interface, which `get_vr_router_mac` (from sonic-sairedis#2229) takes to be the VLAN router interface with the lowest VLAN ID in the VRF that has a source MAC, has no L2VNI and is no route's next hop; else the switch `SRC_MAC_ADDRESS`. Routed EVPN tunnels pick their encap MAC by the same rule for the VRF they decapsulate into, or take the switch `SRC_MAC_ADDRESS` if none; one that loses its decap without being recreated keeps the MAC it had. Their decap BVI falls back to the switch `VXLAN_DEFAULT_ROUTER_MAC` instead. |
| Inner DMAC | The peer tunnel's `VXLAN_TUNNEL_MAC`, else the switch `VXLAN_DEFAULT_ROUTER_MAC`. |

### 8.4 Resync triggers

orchagent creates the objects in any order, so saivpp recomputes the entries when they change:

| Trigger | Re-synced |
|---------|-----------|
| Bridge port created with a group, or its group, admin mode or switchover set; group member create, remove or next hop set | That bridge port; the group's bridge ports |
| VLAN member of a protected bridge port added or removed | That bridge port, forced (to re-enable the arc bits) |
| Tunnel `VXLAN_TUNNEL_MAC` set | Bridge ports with a member through that tunnel |
| L3VNI map entries; VNI-to-VLAN map entries; VXLAN tunnels and termination entries removed; tunnel next hops with a decap removed | All (a member's VNI or VRF, or a key it was refused, may be free now) |
| Router interfaces created; VLAN router interfaces removed; routes through a router interface; switch, VRF and VLAN router interface MACs | All (the VRFs and their inner MACs) |
| A request that frees a VXLAN key a failed decap term or path waits for ([§8.6](#86-related-tunnel-fixes)) | All, after the decaps are retried (up to four passes) |

Most triggers log a failed sync and leave the change for a later sync to push. A bridge port create or
set, a group member create or set, or a tunnel MAC set, that a bridge port can't take is refused
instead.

### 8.5 Error handling

A VPP call can fail, and a call whose reply is lost may still have been applied. saivpp follows six
rules:

1. **Roll back on failure.** A failed bridge port set restores the old attributes and syncs again. A
   bridge port created with a group that fails to sync is removed. A group member or tunnel MAC that a
   bridge port can't take is undone; a refused new member that can't be removed again is kept and its
   create succeeds.
2. **Treat a failed push as maybe applied.** Unless putting back the old entry or a delete shows VPP
   no longer holds it, the entry is marked out of step (`synced=false`) and also keeps the failed
   push's tunnel references, so the next sync pushes it again, even unchanged, or deletes it. Otherwise
   the new references are released. A successful sync releases the old references even while VPP may
   still hold an older entry on another interface (rule 5); VPP removes a deleted tunnel from every
   entry ([§7.5](#75-lifecycle-and-validation)).
3. **Keep one VRF's frames off another VRF's L3VNI.** Each member carries only the frames of its own
   VRF ([§7.3](#73-node-algorithm)), so whatever entry VPP keeps after a failed sync, including the
   previous one or a push whose reply was lost, never sends a frame into another VRF. A forced sync that
   fails pushes the previous entry again, to turn the node back on after a bridge domain change. A VLAN
   member in a VRF the entry has no members for joins at once; while active, that VLAN's frames are
   dropped (`NO_MEMBER`) until the forced sync that the join triggers adds its members.
4. **Delete before release.** Detaching a group or removing its bridge port deletes each VPP entry it
   may still hold, or syncs another protected bridge port on the interface in its place, before
   releasing its tunnels. If
   that fails, the detach is refused (the group is put back) or the bridge port remove fails.
5. **Track what VPP may hold per interface.** VPP keys entries by interface. For each interface saivpp
   records the bridge ports whose entry VPP may hold. Before and after every SAI create, remove or set,
   it tries to delete the entries of bridge ports that are gone or have no group; if another bridge port
   on the interface still has a group, it re-syncs that one instead. A failed cleanup stays pending.
   While VPP may still hold such an entry, a VLAN member on the same VPP interface is refused with
   `SAI_STATUS_INSUFFICIENT_RESOURCES`, even through another bridge port.
6. **Each request waits for its own reply.** `set` and `del` carry their own request context, so a late
   reply can't complete a later request.

### 8.6 Related tunnel fixes

These saivpp VXLAN fixes came up while running protection with L3VNI and L2VNI tunnels to the same peers.
They also apply without protection. Several change the protection path, so they land with it.

1. L3VNI decap terms use placeholder keys (`240.0.0.0/8` and `100::/64`, named by bridge domain ID), off
   the key of a source-independent decap entry.
2. When a tunnel's create reply is lost, saivpp tries to delete it by its key, unless saivpp holds that key.
3. An IPv6 source-independent decap entry doesn't take the key of an exact tunnel to its local VTEP.
   A decap term, a tunnel gaining decap or a path of an attached group waits and is retried when that
   tunnel goes; a new route next hop, group member or group attachment that needs it fails.
4. No tunnel to an unspecified or multicast VTEP (`SAI_STATUS_INVALID_PARAMETER`).
5. Reply tags on feature queries, classify table, L2 classify bind, bridge join/leave and VXLAN tunnel
   requests; MAC aging and packet trimming wait for their own reply.
6. Request context generations wrap within 24 bits.
7. An L3 next hop and an L2VNI with the same key share one VPP tunnel, unless the tunnel is term-owned
   or its decap modes conflict (`SAI_STATUS_NOT_SUPPORTED` or `SAI_STATUS_FAILURE`).
8. Recreating a shared tunnel keeps its inner DMAC.
9. When VPP refuses a tunnel delete, saivpp tries to put back the inner-MAC neighbor it removed, or the
   switch's VXLAN default router MAC when a protection path was its last user.
10. A failed decap clears its bridge domain ID from the tunnel's state; the ID goes back per item 11.
11. A bridge domain ID is reused only once VPP holds no BVI, bridge domain or (for a decap term)
    placeholder tunnel made with it.
12. One decap VRF per shared tunnel; when the decap frees up, saivpp tries it at once for a route next
    hop kept out (which stays send-only if that fails, unless the tunnel then can't be recreated; see
    [§10.2](#102-vxlan-tunnel-layer-limits)) and at its next resync for a protection path.
13. The last decap owner's removal uses the shared tunnel state.
14. A BVI that VPP refuses back into its bridge domain is tried again after each SAI create, remove or
    set until VPP takes it or the decap goes.

The sonic-sairedis PR description has the details.

### 8.7 Control flow

<p align="center">
  <img src="images/bridge-port-protection-control-flow.png" width="1000"
       alt="Sequence: orchagent creates a BRIDGE_PORT next-hop group and members through syncd; it sets the bridge port's protection group; vslib/saivpp validates, sets the committed path to PRIMARY, chooses the VRFs and their source MACs, acquires the L3VNI tunnels and calls sonic_ext_l2_protection_set standby; VPP enables the output arcs on the bond and sub-interfaces and the peer arcs on the tunnels. On PortChannel oper down, orchagent sets PROTECTION_ADMIN_MODE to PROTECTION; saivpp sets the committed path to PROTECTION and pushes the entry active; a get of PROTECTION_STATE returns PROTECTION.">
</p>

---

## 9. Test Plan

### 9.1 VPP plugin tests

`vppbld/plugins/tests/sonic_ext/test_sonic_ext_l2_protection.py`: 46 tests in VPP's `make test`
framework.

| Class | Covers |
|-------|--------|
| `TestSonicExtL2Protection` (28) | Standby and active IPv4/IPv6; inner MAC rewrite; flow spreading; switchover both ways; flooded frames; drops (no member, non-IP, short frames, unparsed tags); members per VRF, each VRF's frames over its own members and source MAC; VLAN sub-interfaces, also added later; arc bits after a bridge-domain rejoin; tunnel deletion; dump and CLI, with the member limit and a `src-mac` per VRF; invalid arguments; fragments on one member; order against the ACL, isolation group and ip2me nodes, and frames isolated from the protected interface dropped. |
| `TestSonicExtL2ProtectionPeer` (14) | Peer frames (bridged, flooded, routed) dropped when active and delivered when standby, and flooded copies that lost the mark; non-member and other-entry tunnels; decap-any members over IPv4 and IPv6, with frames from other VTEPs not marked; reference counting; tunnel recreate and delete. |
| `TestSonicExtL2ProtectionBond` (2) | A bond with no active member is protected; deleting the bond removes the entry. |
| `TestSonicExtL2ProtectionBufmon` (1) | No entry while bufmon traces (`RSRC_IN_USE`), and no bufmon tracing while an entry exists. |
| `TestSonicExtL2ProtectionStartupOff` (1) | With `l2-protection off`, `set` returns `FEATURE_DISABLED`. |

Run `make ci-test` from `vppbld`, or in the patched tree from `make repo_clone` (`vppbld/repo`):
`make test TEST=test_sonic_ext_l2_protection EXTERN_TESTS=$(realpath ../plugins/tests)`.

### 9.2 sonic-sairedis unit tests

gtest cases in `unittest/vslib`, with the VPP calls mocked in `MockVppXlate` (failure injection, lost
replies, and a model of VPP's VXLAN tunnel keys):

| Suite | Cases | Covers |
|-------|-------|--------|
| `BridgePortProtectionTest` | 8 (new) | Committed path, defaults, unsupported configurations, the protection mode capability, `SET_SWITCHOVER`/`ADMIN_MODE` equivalence. |
| `SwitchVppBridgePortProtection` | 1 (new) | The checks go through the VPP dispatch. |
| `SwitchVppBridgePortProtectionVpp` | 119 (new) | Entry programming and switchover; LAG to bond; inner MACs; feature off, missing or unanswered; members per VRF and VLAN changes across VRFs; the member limit; tunnel sharing with route next hops and refusal of L2VNI or other-VRF tunnels; rollback, lost replies and stale entries; held-key waits and retries. |
| `SwitchVppTunnelNexthop` | added cases | The tunnel fixes of [§8.6](#86-related-tunnel-fixes). |
| `SwitchVppDecapHostPath` | added cases | Decap host path teardown; BVI rejoin. |
| `sai_vpp_xlate_tests` (`TestSaiVppXlate.c`) | added test functions | Request fields, reply tags and late replies, no free context, error mapping. |

Run in a tree configured with the VPP libraries:

```bash
cd unittest/vslib && make tests sai_vpp_xlate_tests
./tests --gtest_filter='*BridgePortProtection*:SwitchVppTunnelNexthop.*:SwitchVppDecapHostPath.*'
./sai_vpp_xlate_tests
```

### 9.3 System tests

Topology: two SONiC-VPP leaves with an all-active ES (an LACP PortChannel on each) to a dual-homed host,
EVPN between the leaves, and the orchagent and FRR changes of the Bridge-Port Protection HLDs.

| Scenario | Expected result |
|----------|-----------------|
| Steady state | The protection entry is standby on both leaves; traffic leaves locally; `PROTECTED` stays 0. |
| Leaf A's link to the host fails | orchagent sets `PROTECTION`; a packet trace shows `sonic-ext-l2-protection-ip4` -> `vxlan4-encap` -> uplink; leaf B delivers; IPv4 and IPv6 traffic to the host continues. |
| Link restored | With a revertive policy, back to `PRIMARY`; traffic leaves locally. |
| Host in VLANs of two VRFs, link fails | Each VRF's traffic goes over that VRF's L3VNI and leaf B routes it in the same VRF. |
| Both leaves forced to `PROTECTION` | Each drops the other's frames as `FROM_PEER` and sends none back. |
| All of the host's links fail | The peers leave each other's groups; traffic is dropped, not looped. |

---

## 10. Restrictions and Limitations

### 10.1 Feature limits

| Limit | Detail |
|-------|--------|
| Software mode only | No hardware switchover, notification or data-plane timing guarantee. |
| IP only | Non-IP frames are dropped while active. Flooded IP frames are redirected too, and the peer routes them. |
| At most 1024 members | Over all of a port's VRFs; the API carries the count in a `u16`. |
| L3VNI unicast VXLAN members only | No L2VNI members; members must decapsulate to `l2-input`. |
| Buffer side-band shared with bufmon | Both use the `sonic_ext` buffer side-band: no entry can be created while bufmon traces buffers, and bufmon can't trace while an entry exists. |
| Flooded copies lose the peer mark | A copy that `l2-flood` makes in a new buffer has no side-band, so the copy for the protected port can take one extra hop to the peer while active (not a loop: each hop costs a TTL). Flooding is rare, as the ES's host MACs are pinned. |
| Output features after the arc | Classic `l2-output-acl`, output classify, the `l2-efp-filter` node and SPAN don't see protected frames; the ACL plugin's L2 output ACLs and `l2-output`'s own EFP check do. |
| Peer identified by outer source | An outer IPv4 header with options is treated as from the peer. |
| Same MTU on an ES's leaves | VPP doesn't copy the peer mark onto fragments it makes, so a fragmented peer frame can take one extra hop (not a loop). |
| Convergence | A frame can take a second protection hop while the control plane converges ([§4.4](#44-loops-between-peers)). |
| Bridge ports of type `PORT` only | As in the SAI model. |

### 10.2 VXLAN tunnel layer limits

Protection shares saivpp's VXLAN tunnels with route next hops, so it inherits these limits. Most predate
this design; orchagent's usual configuration avoids several of them.

- **No reconciliation after a lost reply.** saivpp does not audit VPP state, so a request VPP applied
  without replying can leave the two out of step until syncd restarts. An untagged request can still be
  completed by another request's late reply.
- **A reply VPP never sends** can hold the request's wait, and the VPP lock, until VPP sends another
  message, since VPP's socket client checks the timeout only once a whole message arrives.
- **One IPv6 tunnel per peer, VNI, UDP port and underlay VRF**, since VPP's IPv6 tunnel key has no
  local address.
- **Bridge domain IDs** that VPP may still hold are not reused until syncd restarts.
- **Decapsulating next hops through P2P tunnels** can block a later next hop through the P2MP VTEP to
  the same peer and VNI: its create returns `SAI_STATUS_NOT_SUPPORTED` (`SAI_STATUS_FAILURE` for a
  route through it), and this is checked before the decap VRF below. orchagent uses the P2MP VTEP, so
  this doesn't arise with it.
- **After a VXLAN UDP port change**, a new next hop or protection path still shares an existing tunnel
  made with the old port.
- **One decap VRF per tunnel**: two VRFs using the same VNI to the same peer can't both decapsulate on
  that tunnel. A route next hop that needs the other VRF's decap is refused with `SAI_STATUS_FAILURE`
  when it, or a route through it, is created; a next hop with its own VNI whose VRF mapping arrives later
  stays send-only until the decap frees up ([§8.6](#86-related-tunnel-fixes) item 12). orchagent maps
  each VNI to one VRF, so this doesn't arise with it.
- **A next hop without its own VNI** keeps its decap until it goes; meanwhile a protection path in the
  new VRF that needs the same shared tunnel (local VTEP, peer and VNI) is refused.
- **A decap VPP refuses to put back** stays off until a retried release puts it back or the tunnel is
  created again.
- **Source-independent decap** can stay on a sending tunnel if VPP refuses its recreation.
- **A shared tunnel VPP refuses to recreate**, when VPP also refuses to restore it or restoring it
  would take another tunnel's source-independent decap entry, leaves the next hops sending through it
  without a tunnel until they go.

---

## 11. Open Items and Landing Order

| Item | Notes |
|------|-------|
| [sonic-platform-vpp#361](https://github.com/sonic-net/sonic-platform-vpp/pull/361) | This design: the `l2-protection` node, its tests and the `VPP_VERSION` bump. Draft. |
| [sonic-sairedis#2257](https://github.com/sonic-net/sonic-sairedis/pull/2257) | This design: the common vslib protection state and mode capability. Draft. |
| [sonic-sairedis#2255](https://github.com/sonic-net/sonic-sairedis/pull/2255) | This design: saivpp, with the tunnel fixes. Draft, stacked on #2198, #2229, #2197, #2120 and #2257 until they are rebased onto [#2236](https://github.com/sonic-net/sonic-sairedis/pull/2236). |
| [sonic-sairedis#2256](https://github.com/sonic-net/sonic-sairedis/pull/2256) | vslib port state notifications report no port error status. Found in the system tests; independent of this design. Draft. |
| [sonic-sairedis#2198](https://github.com/sonic-net/sonic-sairedis/pull/2198), [#2229](https://github.com/sonic-net/sonic-sairedis/pull/2229) by [@rnwolfe](https://github.com/rnwolfe) | The saivpp change builds on them. Both open. |
| [sonic-sairedis#2197](https://github.com/sonic-net/sonic-sairedis/pull/2197), [#2120](https://github.com/sonic-net/sonic-sairedis/pull/2120) by [@rnwolfe](https://github.com/rnwolfe) | Tagged port and LAG FDB entries, and LAG FDB flushes. The saivpp change doesn't need them to build, but the system tests in [§9.3](#93-system-tests) were run with them. Both open. |
| [sonic-swss#5070](https://github.com/sonic-net/sonic-swss/pull/5070) by [@nitin-kalavala](https://github.com/nitin-kalavala) | Drives the SAI calls. Open. |
| LAG collecting/distributing | saivpp removes a non-distributing member from VPP's bond, which also stops it receiving. The Bridge-Port Protection HLD switches over on PortChannel oper down, which covers this; setting the member state in VPP's bond directly could shorten the switchover. |
| Hardware mode | Not planned: a software dataplane has no hardware switchover. |

Landing order:

1. `sonic-platform-vpp`: the plugin, its tests and the `VPP_VERSION` bump
   ([#361](https://github.com/sonic-net/sonic-platform-vpp/pull/361)).
2. `sonic-sairedis`: the common vslib protection state
   ([#2257](https://github.com/sonic-net/sonic-sairedis/pull/2257)).
3. `sonic-sairedis`: saivpp, after #2198 and #2229, with the tunnel fixes
   ([#2255](https://github.com/sonic-net/sonic-sairedis/pull/2255)).
4. The `sonic-buildimage` submodule advances.

---

## Appendix A: File Changes

**sonic-platform-vpp**

| File | Change |
|------|--------|
| `vppbld/plugins/src/sonic_ext/l2_protection.c`, `l2_protection_api.c`, `sonic_ext_l2_protection.api` | New: nodes, API handlers, API file. |
| `vppbld/plugins/src/sonic_ext/sonic_ext.{h,c}`, `CMakeLists.txt`, `FEATURE.yaml` | Types, feature toggle, build. |
| `vppbld/plugins/src/sonic_ext/sonic_ext_vnet_buf.h`, `README.sonic_ext.vnet_buf.md` | The side-band peer flag and id ([§7.4](#74-peer-marking)). |
| `vppbld/plugins/tests/sonic_ext/test_sonic_ext_l2_protection.py` | New: 46 plugin tests. |
| `vppbld/plugins/tests/sonic_ext/test_sonic_ext.py` | Expects the new feature. |
| `docker-syncd-vpp/conf/startup.conf.tmpl` | Documents the `l2-protection` keyword. |
| `rules/vpp.mk` | `VPP_VERSION` bump. |

**sonic-sairedis**

| File | Change |
|------|--------|
| `vslib/SwitchStateBase.{cpp,h}` | Protection validation, state and mode capability. |
| `vslib/vpp/SwitchVppBridgePortProtection.cpp` | New: saivpp protection sync. |
| `vslib/vpp/SwitchVpp.{cpp,h}` | Hooks, capability query, state. |
| `vslib/vpp/TunnelManager.{cpp,h}` | Protection tunnels, inner MAC, tunnel fixes. |
| `vslib/vpp/SwitchVppNexthop.cpp`, `SwitchVppRif.cpp`, `SwitchVppRoute.cpp`, `SwitchVppFdb.cpp` | Resync triggers. |
| `vslib/vpp/vppxlate/SaiVppXlate.{c,h}` | Protection API wrappers and reply tags. |
| `vslib/Makefile.am`, `vslib/BUILD.bazel` | New source file. |
| `unittest/vslib/*` | Tests and VPP mocks. |

---

## Appendix B: VPP API Reference

### B.1 Feature-arc calls

```c
vnet_l2_feature_enable_disable ("l2-output-ip4", "sonic-ext-l2-protection-ip4", sw_if_index, enable, 0, 0);
vnet_l2_feature_enable_disable ("l2-input-ip4", "sonic-ext-l2-protection-peer-ip4", tunnel_sw_if_index, enable, 0, 0);
l2output_intf_bitmap_enable (sw_if_index, L2OUTPUT_FEAT_OUTPUT_FEAT_ARC, 1);
l2input_intf_bitmap_enable (tunnel_sw_if_index, L2INPUT_FEAT_INPUT_FEAT_ARC, 1);
```

### B.2 Plugin messages

```
option version = "1.0.0";
import "vnet/interface_types.api";
import "vnet/ethernet/ethernet_types.api";

typedef sonic_ext_l2_protection_member
{
  vl_api_interface_index_t tunnel_sw_if_index;
  vl_api_mac_address_t dst_mac;
  u32 table_id;
  vl_api_mac_address_t src_mac;
};

autoreply define sonic_ext_l2_protection_set
{
  u32 client_index;
  u32 context;
  vl_api_interface_index_t sw_if_index;
  bool active;
  u16 n_members;
  vl_api_sonic_ext_l2_protection_member_t members[n_members];
};

autoreply define sonic_ext_l2_protection_del
{
  u32 client_index;
  u32 context;
  vl_api_interface_index_t sw_if_index;
};

define sonic_ext_l2_protection_dump
{
  u32 client_index;
  u32 context;
};

define sonic_ext_l2_protection_details
{
  u32 context;
  vl_api_interface_index_t sw_if_index;
  bool active;
  u16 n_members;
  vl_api_sonic_ext_l2_protection_member_t members[n_members];
};
```
