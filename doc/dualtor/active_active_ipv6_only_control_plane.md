# IPv6-Only Active-Active Control Plane Support

## Revision

| Rev | Date | Author | Change Description |
| --- | --- | --- | --- |
| 0.1 | 2026-06-22 | Jing Zhang | Initial design for IPv6-only active-active DualToR control-plane support |
| 0.2 | 2026-09-08 | Jing Zhang | Clarify endpoint-family selection and IPv6 source-loopback requirements |
| 0.3 | 2026-11-30 | Jing Zhang | Add host-to-SoC source NAT requirements and automatic rule validation |

## Overview

This document describes the SONiC behavior required to support IPv6-only active-active DualToR clusters for control-plane paths that currently depend on IPv4 endpoints.

The change is intentionally conservative. Existing IPv4-only and dual-stack deployments must continue to use IPv4. IPv6 is selected only when the corresponding IPv4 field is missing.

This document does not redesign DualToR data-plane forwarding, neighbor handling, IPinIP routing, or the active-active state machine. Those behaviors should remain unchanged unless validation exposes a direct dependency on IPv4-only control endpoints.

## Background

Active-active DualToR deployments use linkmgrd to probe server or SoC reachability and use ycabled to send gRPC requests to the SoC or NIC side for forwarding-state control.

The `MUX_CABLE` schema already has both IPv4 and IPv6 endpoint fields:

```text
MUX_CABLE|<port>:
    server_ipv4: <server IPv4 prefix>
    server_ipv6: <server IPv6 prefix>
    soc_ipv4:    <SoC IPv4 prefix>
    soc_ipv6:    <SoC IPv6 prefix>
    cable_type:  active-active | active-standby
    state:       auto | manual | detach | active | standby
```

No new Config DB fields are required.

## Problem Statement

An IPv6-only active-active cluster may have `server_ipv6` and `soc_ipv6` for a mux cable, but no `server_ipv4` or `soc_ipv4`. Existing IPv4-oriented control paths can fail in this shape:

1. Config generation may skip a `MUX_CABLE` row when the server IPv4 loopback is missing, even if the server IPv6 loopback exists.
2. linkmgrd may fail to select an IPv6 endpoint for link probing when IPv4 is absent.
3. ycabled may fail to create a gRPC channel when `soc_ipv4` is absent, even if `soc_ipv6` exists.
4. caclmgrd may fail to install host-to-SoC source NAT (SNAT) rules when `soc_ipv4` is absent. Supporting an IPv6 gRPC target in ycabled alone does not provide the required IPv6 source translation.

As a result, an IPv6-only active-active cluster can miss required mux configuration, fail link probing, or fail SoC-side gRPC control.

## Goals

1. Support IPv6-only active-active DualToR control-plane endpoints.
2. Preserve IPv4 behavior for existing deployments.
3. Preserve IPv4 preference for dual-stack deployments.
4. Avoid Config DB schema changes.
5. Keep failures isolated to the affected port when an endpoint is missing or malformed.
6. Preserve existing active-active state-machine behavior.

## Component Requirements

| Component | Required behavior |
| --- | --- |
| Config generation | <ul><li>Generate `MUX_CABLE` entries when `server_ipv6` exists even if `server_ipv4` is absent.</li><li>Include `server_ipv6` and `soc_ipv6` fields when available.</li><li>Preserve IPv4 fields when they are present.</li></ul> |
| linkmgrd | <ul><li>Select IPv4 endpoints first when present.</li><li>Use `server_ipv6` and `soc_ipv6` when the matching IPv4 field is absent.</li><li>Use Loopback2 IPv6 as the link-prober source address when the selected probe endpoint is IPv6.</li><li>Use Loopback3 IPv6 as the GUID source component when the selected probe endpoint is IPv6.</li><li>Use ICMPv6 link probing for IPv6-selected endpoints.</li><li>Create IPv6 hardware ICMP echo session fields when hardware probing is enabled for IPv6-selected endpoints.</li></ul> |
| ycabled | <ul><li>Select `soc_ipv4` first when present.</li><li>Use `soc_ipv6` when `soc_ipv4` is absent.</li></ul> |
| caclmgrd (sonic-host-services) | <ul><li>Use the same IPv4-preferred SoC endpoint selection as ycabled, independently for each active-active port.</li><li>Generate host-to-SoC SNAT using VLAN and Loopback3 addresses of the selected family.</li><li>Preserve existing IPv4 NAT behavior and isolate IPv6 SoC rule cleanup from unrelated NAT rules.</li></ul> |

Address-family selection is performed independently for each logical endpoint. The `server_*` fields used for server probing and the `soc_*` fields used for SoC probing or gRPC control do not need to select the same family. For example, a port with `server_ipv4` and `soc_ipv6`, but no `soc_ipv4`, uses IPv4 for the server endpoint and IPv6 for the SoC endpoint. This mixed-family configuration is supported.

## Loopback Address Selection

linkmgrd follows the existing active-active DualToR addressing convention: Loopback2 supplies the link-prober source address, while Loopback3 supplies a stable, independently configured source component for link-prober GUID generation. Keeping those roles on their established loopbacks preserves probe routing and GUID identity across IPv4 and IPv6 deployments.

| Selected probe endpoint | Link-prober source address | GUID source component |
| --- | --- | --- |
| IPv4 server or SoC address | Loopback2 IPv4 | Loopback3 IPv4 |
| IPv6 server or SoC address | Loopback2 IPv6 | Loopback3 IPv6 |

## Host-to-SoC Source NAT

In addition to its link-prober GUID role, Loopback3 supplies the translated source address for host-originated traffic to the SoC, including ycabled gRPC. caclmgrd in sonic-host-services must install this translation automatically; it must not depend on manually provisioned testbed rules.

For each active-active mux port, select `soc_ipv4` when that field is present. Select `soc_ipv6` only when `soc_ipv4` is absent. A malformed or empty IPv4 value is a configuration error, not a reason to select IPv6. Different ports may select different families.

The SNAT rule matches the selected SoC destination and the local VLAN interface source address whose subnet contains that destination. It translates the source to the local Loopback3 address of the same family. The endpoint prefix length does not determine VLAN membership; the configured VLAN subnet does.

| Selected SoC endpoint | NAT command | Original source | Translated source |
| --- | --- | --- | --- |
| `soc_ipv4` | `iptables` | Matching VLAN IPv4 address | Loopback3 IPv4 |
| `soc_ipv6`, with `soc_ipv4` absent | `ip6tables` | Matching VLAN IPv6 address | Loopback3 IPv6 |

Both rules apply on the host-to-SoC POSTROUTING path in the appropriate network namespace. IPv6 selection must not require IPv4 VLAN or loopback addresses. Dual-stack ports continue to use IPv4 SNAT and do not receive an IPv6 SoC SNAT rule by default.

At daemon startup and NAT rule regeneration, caclmgrd must reconcile its IPv6 SoC rules with the current configuration. Use a dedicated, caclmgrd-owned IPv6 NAT chain so regeneration does not flush unrelated IPv6 POSTROUTING rules. Repeated regeneration must not duplicate rules or the chain attachment. Stale IPv6 SoC rules must be cleared when the selected endpoint or required source addresses change or disappear, including when a port returns to IPv4 selection. Existing IPv4 NAT behavior is unchanged.

## Examples

IPv6-only active-active port:

```json
{
    "MUX_CABLE": {
        "Ethernet8": {
            "state": "auto",
            "cable_type": "active-active",
            "server_ipv6": "fc02:1000::2/128",
            "soc_ipv6": "fc02:1000::3/128"
        }
    }
}
```

Expected behavior:

1. Config generation emits the `MUX_CABLE` entry.
2. linkmgrd probes `fc02:1000::3` with ICMPv6.
3. ycabled connects gRPC to `[fc02:1000::3]:<port>`.
4. With the required IPv6 VLAN and Loopback3 addresses configured, caclmgrd automatically translates host traffic from the matching VLAN IPv6 source to Loopback3 IPv6 for destination `fc02:1000::3`.

Dual-stack active-active port:

```json
{
    "MUX_CABLE": {
        "Ethernet8": {
            "state": "auto",
            "cable_type": "active-active",
            "server_ipv4": "10.10.10.2/32",
            "server_ipv6": "fc02:1000::2/128",
            "soc_ipv4": "10.10.10.3/32",
            "soc_ipv6": "fc02:1000::3/128"
        }
    }
}
```

Expected behavior:

1. linkmgrd continues to use `soc_ipv4` for probing.
2. ycabled continues to use `soc_ipv4` for gRPC.
3. IPv6 fields remain available but are not selected by default.
4. caclmgrd retains IPv4 SNAT for destination `10.10.10.3`; it does not add an IPv6 SoC SNAT rule for this port.

## Compatibility

The IPv4-preferred rule applies separately to the `server_*` and `soc_*` field pairs:

| Endpoint field pair | Selected endpoint |
| --- | --- |
| IPv4 only | IPv4 |
| IPv4 and IPv6 | IPv4 |
| IPv6 only | IPv6 |
| Neither field present | unavailable |

The independent selections produce the following supported family combinations:

| Server endpoint selection | SoC endpoint selection | Result |
| --- | --- | --- |
| IPv4 | IPv4 | Existing IPv4 behavior |
| IPv4 | IPv6 | IPv4 server probing and IPv6 SoC probing or gRPC control |
| IPv6 | IPv4 | IPv6 server probing and IPv4 SoC probing or gRPC control |
| IPv6 | IPv6 | IPv6-only control-plane behavior |

No migration is required for existing deployments.

## Error Handling

For each mux port:

1. If both IPv4 and IPv6 endpoint fields are missing, leave the endpoint unavailable for that port and log the condition.
2. If the selected endpoint is malformed, reject that endpoint for the affected port and log the condition.
3. If IPv4 is present but malformed, do NOT silently fall back to IPv6.
4. If an IPv6 probe endpoint is selected but Loopback2 has no usable IPv6 address, do not start link probing for the affected port and log the missing source address.
5. If an IPv6 probe endpoint is selected but Loopback3 has no usable IPv6 address, do not start link probing for the affected port and log the missing GUID source component.
6. If an IPv6 SoC endpoint is selected but Loopback3 IPv6 or a matching VLAN IPv6 source is unavailable, do not install an SNAT rule for that endpoint. Log the missing prerequisite and continue processing other ports. Do not substitute an IPv4 source or endpoint. Rule regeneration must also clear any stale IPv6 SoC rule that no longer has valid prerequisites.

## Validation

Validation should be covered through sonic-mgmt so the IPv6-only active-active topology is represented by the same testbed, simulator, and traffic-control framework used by existing DualToR testing.

Required sonic-mgmt adaptation:

1. Configuration examples and generated testbed inputs must support active-active mux ports that have `server_ipv6` and `soc_ipv6`, without `server_ipv4` or `soc_ipv4`.
2. Testbed and simulator configuration must carry Loopback2 IPv6 and Loopback3 IPv6 addresses so linkmgrd can use Loopback2 as the ICMPv6 probe source and Loopback3 as the GUID source component.
3. The ICMP responder must support ICMPv6 echo replies for link-prober validation while preserving the link-prober payload.
4. The NiC simulator and its control helpers must support IPv6 SoC endpoints. Simulator management paths that build HTTP or gRPC URLs must handle IPv6 addresses correctly, while preserving existing IPv4 behavior.
5. Existing IPv4-only and dual-stack sonic-mgmt coverage must remain in place.
6. Testbed inputs must provide VLAN IPv6 addresses whose subnets contain the selected SoC IPv6 destinations, together with Loopback3 IPv6 on each ToR, for automatic host-to-SoC SNAT.

Required SNAT validation:

1. Starting without manually installed SoC SNAT rules, verify that caclmgrd installs the IPv6 rules automatically and that ycabled gRPC reaches the SoC with the ToR's Loopback3 IPv6 source address.
2. Verify IPv6-only operation without IPv4 VLAN or loopback addresses, IPv4 preference for dual-stack ports, and independent rule generation for IPv4-selected and IPv6-selected ports on the same ToR.
3. Repeat NAT regeneration and restart caclmgrd. Verify that the intended rules are restored without duplicate rules or chain attachments and that unrelated IPv6 NAT rules remain intact.
4. Change or remove an IPv6 endpoint or its required source addresses, and change a port from IPv6 to IPv4 selection. After NAT regeneration, verify stale IPv6 SoC rules are removed, invalid configurations are logged, and unaffected ports retain their required rules.
5. Verify that missing, malformed, or wrong-family endpoints do not crash rule generation, and that a present but invalid `soc_ipv4` does not trigger IPv6 fallback. Verify rule placement in the appropriate network namespace.

Validation is complete when sonic-mgmt can load an IPv6-only active-active configuration, drive ICMPv6 link-prober health through the responder, exercise NiC simulator gRPC control over automatically configured IPv6 SNAT without manual NAT rules, pass the SNAT regeneration and error-path checks above, verify mux state transitions, and rerun dual-stack coverage to confirm IPv4 preference.
