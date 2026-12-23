# Static L2 Forwarding for SONiC — High Level Design

## Revision

| Rev | Date       | Author            | Change          |
|-----|------------|-------------------|-----------------|
| 0.1 | 2026-07-21 | Anant Kishor Sharma | Initial draft |

## Table of Contents
1. Scope
2. Definitions / Abbreviations
3. Overview
4. Requirements
5. SAI dependency
6. Architecture
7. High-Level Design
   - 7.1 Per-VLAN MAC-learning disable
   - 7.2 Per-VLAN BUM flood disable
   - 7.3 Static FDB via config
8. Configuration examples
9. Warm/Fast reboot
10. Test plan
11. Backward compatibility
12. Open questions

## 1. Scope

This HLD covers config-driven **static L2 forwarding**, made of three independent,
per-VLAN, SAI-backed features:

1. Per-VLAN MAC-learning disable
2. Per-VLAN BUM (Broadcast, Unknown-unicast, Unknown-multicast) flood disable
3. Static FDB entries via CONFIG_DB

Each is usable on its own and defaults to today's behavior (no functional change
unless explicitly configured).

## 2. Definitions / Abbreviations

| Term | Meaning |
|------|---------|
| BUM  | Broadcast, Unknown-unicast, Unknown-multicast traffic |
| FDB  | Forwarding Database (MAC address table) |
| GCU  | Generic Config Updater (`config apply-patch`) |
| RIF  | Router interface |

## 3. Overview

Some deployments provision Layer-2 forwarding **entirely statically**: dynamic
MAC learning is off, BUM flooding is
off, and forwarding is driven by static FDB entries, with the **VLAN as the
traffic-isolation domain**. A controller/agent pushes this intent (via gNMI).

Static L2 forwarding is used, for example, in SONiC-based AI scale-up (GPU) fabrics,
where forwarding is statically provisioned and dynamic learning + BUM flooding are
unnecessary. The capability itself is generic and applies to any statically provisioned
L2 domain.

SONiC today cannot express any of these three behaviors per VLAN via configuration:

- MAC-learning control in swss today is only at the bridge-port level: the `learn_mode`
  field is handled for `PORT` (`porthlpr`/`portsorch`) and `PORTCHANNEL` (`teammgr`) and
  mapped to `SAI_BRIDGE_PORT_ATTR_FDB_LEARNING_MODE`. There is no per-VLAN learning control.
- Per-VLAN flood control is set today only by internal features (never by user
  config): `proxy_arp` sets broadcast/unknown-multicast flood to `NONE`
  (`IntfsOrch::setIntfVlanFloodType`), and VXLAN/EVPN sets unknown-unicast/broadcast
  flood via an L2MC group (`COMBINED`, `PortsOrch::addVlanFloodGroups`).
- Static FDB can only be injected into APPL_DB `FDB_TABLE`; the CONFIG_DB `FDB` table
  constant is reserved (`CFG_FDB_TABLE_NAME`) but has **no consumer**, and there is no
  CLI/YANG, so it is not persistable or gNMI-settable.

This HLD adds CONFIG_DB schema + YANG + orchagent wiring for all three.

## 4. Requirements

1. Disable MAC learning per VLAN via configuration.
2. Disable BUM flooding per VLAN via configuration.
3. Program static FDB entries via CONFIG_DB.
4. All settable via `config apply-patch` / GCU / gNMI (i.e. YANG-modeled).
5. Persist across `config reload` and warm/fast reboot.
6. Defaults preserve current behavior (learning on, flooding on, no static FDB).

## 5. SAI dependency

All three are already defined by SAI (`saivlan.h`, `saifdb.h`); no SAI change:

| Feature | SAI attribute / value |
|---------|-----------------------|
| VLAN MAC-learning disable | `SAI_VLAN_ATTR_LEARN_DISABLE` (bool) |
| VLAN BUM flood disable | `SAI_VLAN_ATTR_UNKNOWN_UNICAST_FLOOD_CONTROL_TYPE`, `..._UNKNOWN_MULTICAST_...`, `..._BROADCAST_...` = `SAI_VLAN_FLOOD_CONTROL_TYPE_NONE` |
| Static FDB | `SAI_FDB_ENTRY_TYPE_STATIC` (already programmed by `fdborch`) |

Support for `NONE` and `LEARN_DISABLE` is optional. `PortsOrch` queries it at start-up
(`sai_query_attribute_enum_values_capability` for each of the three flood-control
attributes, `sai_query_attribute_capability` for `SAI_VLAN_ATTR_LEARN_DISABLE`). When the
platform reports a value as unsupported, a `disabled` setting is refused with an error
log instead of being sent to SAI. If a query is not answered, the setting is programmed
as before.

## 6. Architecture

Two independent, config-driven paths, both landing on existing SAI objects
(`PortsOrch` owns the SAI VLAN; `FdbOrch` is unchanged):

```
Per-VLAN learning + BUM flood
  CONFIG_DB   VLAN|VlanX            { mac_learning, *_flood }
      │  vlanmgr
      ▼
  APPL_DB     VLAN_TABLE:VlanX      { mac_learning, *_flood }
      │  PortsOrch::doVlanTask (create and change)
      ▼
  SAI / ASIC  SAI_VLAN_ATTR_LEARN_DISABLE
              SAI_VLAN_ATTR_*_FLOOD_CONTROL_TYPE

Per-VLAN static FDB
  CONFIG_DB   FDB|VlanX|MAC         { port }
      │  vlanmgr
      ▼
  APPL_DB     FDB_TABLE:VlanX:MAC   { type=static, port }
      │  FdbOrch (existing, unchanged)
      ▼
  SAI / ASIC  SAI_FDB_ENTRY_TYPE_STATIC
```

## 7. High-Level Design

### 7.1 Per-VLAN MAC-learning disable

- **CONFIG_DB** `VLAN` table: new field `mac_learning` — enumeration `"enabled"|"disabled"`, default `"enabled"`.
- **YANG**: `sonic-vlan.yang`, leaf `mac_learning` in `VLAN_LIST`.
- **cfgmgr**: `vlanmgr` propagates `mac_learning` from CONFIG_DB `VLAN` to APPL_DB `VLAN_TABLE`.
- **orchagent**: `PortsOrch` owns SAI VLAN objects (`PortsOrch::addVlan`, which today sets only `SAI_VLAN_ATTR_VLAN_ID`). Set `SAI_VLAN_ATTR_LEARN_DISABLE = (mac_learning == "disabled")` on VLAN create and on change. `SAI_VLAN_ATTR_LEARN_DISABLE` is not set anywhere in swss today, so there is no existing owner to coordinate with.
- Disabling learning stops new learning only; MACs already learned on the VLAN are not flushed and age out normally (or can be cleared with `sonic-clear fdb`).
- On a platform that reports `SAI_VLAN_ATTR_LEARN_DISABLE` as not settable, `mac_learning: disabled` is refused with an error (see §5).

### 7.2 Per-VLAN BUM flood disable

Writers of the three `SAI_VLAN_ATTR_*_FLOOD_CONTROL_TYPE` attributes:
- `PortsOrch::addVlan` sets the baseline `ALL` (tracked in `Port::m_vlan_info`; this
  feature adds `umc_flood_type` so all three are tracked).
- VXLAN/EVPN owns unknown-unicast + broadcast while remote VTEPs are present on the VLAN,
  in either tunnel peer mode:
  - **P2MP**: an L2MC flood group sets them to `COMBINED` (`PortsOrch::addVlanFloodGroups`)
    and releases them when the last remote VTEP leaves (`PortsOrch::removeVlanEndPointIp`).
  - **P2P**: each remote VTEP is a plain VLAN member and floods through the VLAN's own
    flood control, so `PortsOrch` holds them at `ALL` while any VXLAN tunnel port is a
    member (`addVlanMember`) and releases them when the last one leaves (`removeVlanMember`).
- `proxy_arp` sets broadcast + unknown-multicast to `NONE`. Today this is written from
  `IntfsOrch::setIntfVlanFloodType`, which bypasses the `PortsOrch` cache; this feature
  moves it to `PortsOrch::setVlanProxyArpFloodType` (the `IntfsOrch` helper is removed) so
  `PortsOrch` is the single owner of all three attributes and its cache matches the ASIC.
- This feature: the configured per-VLAN value (`NONE` for `disabled`, `ALL` for `enabled`).

**Ownership and precedence (per attribute):** VXLAN/EVPN remote VTEPs > `proxy_arp`
(`NONE`) > per-VLAN config. `PortsOrch` always records the configured value
(`cfg_*` in `m_vlan_info`) and programs the highest-precedence owner's value:

| Attribute | VXLAN/EVPN remote VTEPs | `proxy_arp` | Per-VLAN config |
|-----------|-------------------------|-------------|-----------------|
| unknown-unicast | `COMBINED` (P2MP) / `ALL` (P2P) | — | applied unless remote VTEPs own it |
| unknown-multicast | — | `NONE` | applied unless `proxy_arp` is on |
| broadcast | `COMBINED` (P2MP) / `ALL` (P2P) | `NONE` | applied unless either owns it |

One exception keeps existing EVPN behavior: with P2P remote VTEPs, `proxy_arp` still sets
broadcast to `NONE` as it does today (ARP suppression towards the remote VTEPs). Only the
P2MP flood group keeps `COMBINED`, because overwriting it would orphan the L2MC group.

- **Config while a higher owner is active** is recorded and **deferred**, not dropped
  (logged), and is applied when that owner releases the attribute.
- **Higher owner released:** disabling `proxy_arp` restores the configured
  broadcast/unknown-multicast values (broadcast stays `ALL` while P2P remote VTEPs are
  present); removing the last remote VTEP restores the configured unknown-unicast value and
  the configured broadcast value, or `NONE` if `proxy_arp` is still on. With no per-VLAN
  config this is `ALL`, the same as today.
- **Behavior change for an existing combination:** with `proxy_arp` on a VLAN that also has
  a VXLAN/EVPN flood group, `proxy_arp` no longer overwrites a `COMBINED` attribute with
  `NONE` (which left the L2MC flood group orphaned); the VXLAN/EVPN group keeps it, and
  `proxy_arp` applies when the group is removed.

> **Non-goal:** merging semantics *within* an attribute. A per-VLAN `disabled` does not
> suppress VXLAN/EVPN flooding while remote VTEPs are present, in either peer mode (the
> overlay owns the attribute), and `enabled` does not override `proxy_arp`. The static-L2
> isolation VLANs this feature targets run neither a VXLAN/EVPN overlay nor `proxy_arp`, so
> the precedence only matters when the features are combined or toggled.

Design:
- **CONFIG_DB** `VLAN` table: new fields `unknown_unicast_flood`,
  `unknown_multicast_flood`, `broadcast_flood` — enumeration `"enabled"|"disabled"`,
  default `"enabled"` (single `bum_flooding` convenience flag: open question).
- **YANG**: `sonic-vlan.yang` leaves in `VLAN_LIST`.
- **orchagent (`PortsOrch`)**: applied in `doVlanTask` on VLAN create and on change,
  per the precedence above, skipping the SAI call when the value is already programmed.
  `addVlanFloodGroups` is unchanged; `removeVlanEndPointIp` restores the configured values
  instead of a hard-coded `ALL`.
- **Field removal:** `vlanmgr` publishes every flood field (and `mac_learning`) to APPL_DB
  on each VLAN update, using `"enabled"` for a field that is absent from CONFIG_DB. Removing
  a field therefore returns it to the default at once, the same result as `config reload`.

### 7.3 Static FDB via config

> Designed in the merged **Layer 2 Forwarding Enhancements HLD** (#379,
> `doc/layer2-forwarding-enhancements`) but only **partially landed**: the CONFIG_DB
> `FDB` table constant merged (`CFG_FDB_TABLE_NAME = "FDB"`, swss-common #303) and
> `FdbOrch` handles APPL static FDB, but the **config→APPL consumer, the CLI**
> (sonic-utilities #529, **closed**) **and YANG were never completed**. This piece completes it.

- **CONFIG_DB**: use the reserved `FDB` table (`CFG_FDB_TABLE_NAME`), key
  `VlanX|<mac>`, field `port` (entry type is implicitly static).
- **YANG**: new `sonic-fdb.yang` modeling the `FDB` table.
- **cfgmgr**: add a consumer of CONFIG_DB `FDB` in `vlanmgr`, which already owns the
  APPL `FDB_TABLE` producer (`m_appFdbTableProducer`), so it writes APPL_DB `FDB_TABLE`
  with `type=static` + `port`. No new manager is needed. Multicast and broadcast MACs are
  rejected (also by the YANG), and the VLAN name is normalized from its VLAN ID.
- **orchagent**: **no change** — `FdbOrch` already programs APPL static FDB as
  `SAI_FDB_ENTRY_TYPE_STATIC`.
- **CLI** (sonic-utilities): follow the approved #379 precedent —
  `config mac add <mac> <vlan> <interface>` / `config mac del <mac> <vlan>` (implemented
  in the closed sonic-utilities #529). That name is available today; `config fdb` is a
  more descriptive alternative.

## 8. Configuration examples

```json
{
  "VLAN": {
    "Vlan100": {
      "vlanid": "100",
      "mac_learning": "disabled",
      "unknown_unicast_flood": "disabled",
      "unknown_multicast_flood": "disabled",
      "broadcast_flood": "disabled"
    }
  },
  "FDB": {
    "Vlan100|00:11:22:33:44:55": { "port": "Ethernet8" }
  }
}
```

## 9. Warm / Fast reboot

All state is config-driven and restored from `config_db.json`; APPL_DB entries are
re-created by the managers on start, and orchagent reprograms SAI. No new warmboot
state required.

## 10. Test plan

- **YANG**: sonic-yang-models positive/negative cases for each new leaf/table.
- **swss**: mock/VS tests asserting orchagent programs `SAI_VLAN_ATTR_LEARN_DISABLE`,
  the flood-control attrs, and static FDB entries.
- **swss flood precedence (mock)**: config deferred and later applied across `proxy_arp`
  enable/disable and VXLAN/EVPN remote VTEP add/remove in both P2MP and P2P mode, in both
  orders; with no per-VLAN config, removing the remote VTEPs still restores `ALL`.
- **swss capability and field removal (mock)**: `disabled` refused when the platform
  reports `NONE`/`LEARN_DISABLE` as unsupported; a removed field resets to `enabled`;
  repeated values make no SAI calls.
- **End-to-end attribute (VS + HW)**: `config apply-patch`/gNMI → CONFIG_DB → APPL_DB →
  ASIC_DB, confirming the SAI attributes are programmed (VLAN learn-disable, the three
  `*_FLOOD_CONTROL_TYPE`, and the static FDB entry as `SAI_FDB_ENTRY_TYPE_STATIC`).
- **Dataplane / traffic (VS + HW)**: with the config applied, verify forwarding behavior:
  (a) learning disabled → no new MACs are learned on the VLAN; (b) BUM flood disabled →
  broadcast, unknown-unicast, and unknown-multicast are not flooded to VLAN members;
  (c) static FDB entry → known-unicast is forwarded only to the configured port.

## 11. Backward compatibility

All new fields default to today's behavior. Absent config = learning on, flooding
on, no static FDB. No change to existing deployments.

## 12. Open questions

1. BUM flood granularity: both SAI (three separate `*_FLOOD_CONTROL_TYPE` attributes)
   and SONiC's existing BUM precedent (`sonic-storm-control.yang` keyed by `storm_type`;
   the BUM storm-control HLD configures the types **independently**) model broadcast,
   unknown-unicast, and unknown-multicast per-type — so the schema uses three granular
   fields (`unknown_unicast_flood`, `unknown_multicast_flood`, `broadcast_flood`). Open:
   whether to also offer a single `bum_flooding` convenience flag that fans out to all three.
2. Static FDB CLI name: the approved #379 HLD and its (closed) implementation #529 both
   proposed `config mac add <mac> <vlan> <interface>` / `config mac del <mac> <vlan>`, and
   that name is free today. Leaning to reuse it for precedent;
   `config fdb` is a more descriptive alternative. Key format `Vlan<id>|<mac>` in the
   reserved `FDB` table, per #379.
