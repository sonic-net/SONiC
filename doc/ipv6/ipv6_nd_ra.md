# IPv6 Neighbor Discovery Router Advertisement (ND RA) Parameters

## High Level Design Document

### Rev 0.2

## Table of Contents

* [Revision](#revision)
* [Scope](#scope)
* [Definitions/Abbreviations](#definitionsabbreviations)
* [Overview](#overview)
* [Comparison with radvd](#comparison-with-radvd)
* [Requirements](#requirements)
* [Architecture Design](#architecture-design)
* [High-Level Design](#high-level-design)
  * [Affected Repositories](#affected-repositories)
  * [Config DB Schema](#config-db-schema)
  * [YANG Model Changes](#yang-model-changes)
    * [YANG Tree](#yang-tree)
    * [YANG Model](#yang-model)
  * [FRR / zebra Integration](#frr--zebra-integration)
* [SAI API](#sai-api)
* [CLI / User Interface](#cli--user-interface)
  * [Config Commands](#config-commands)
  * [Show Commands](#show-commands)
* [Warm Boot / Fast Reboot Support](#warm-boot--fast-reboot-support)
* [Restrictions/Limitations](#restrictionslimitations)
* [Testing Requirements/Design](#testing-requirementsdesign)
* [Future Work](#future-work)
* [Open/Action items](#openaction-items)

## Revision

| Rev |     Date    |       Author       | Change Description                                      |
|:---:|:-----------:|:------------------:|----------------------------------------------------------|
| 0.1 | 2026-10-14  |   Aakash Tiwari    | Initial version                                         |
| 0.2 | 2026-11-15  |   Aakash Tiwari    | Add VLAN subinterface support and YANG model            |

## Scope

This document describes the high level design for configuring IPv6 Neighbor
Discovery (ND) Router Advertisement (RA) parameters in SONiC on a
per-interface and per-prefix basis.

Per-interface RA parameters:

* **`nd_reachable_time`** – reachable time (milliseconds) advertised for
  neighbor entries.
* **`nd_managed_config_flag`** – Managed Address Configuration flag (M-bit);
  addresses are available via DHCPv6.
* **`nd_other_config_flag`** – Other Configuration flag (O-bit); other
  configuration (e.g. DNS) is available via DHCPv6.
* **`nd_ra_interval`** / **`nd_ra_interval_msec`** – RA transmission interval
  in seconds or milliseconds (mutually exclusive).
* **`nd_ra_lifetime`** – router lifetime advertised in RAs (0 = non-default
  gateway).
* **`nd_ra_hop_limit`** – current hop limit advertised in RAs.
* **`nd_ra_retrans_interval`** – neighbor solicitation retransmit interval.
* **`nd_router_preference`** – default router preference (`high`/`medium`/`low`).
* **`nd_mtu`** – MTU option advertised in RAs.
* **`nd_adv_interval_option`** – include the Advertisement Interval option in RAs.
* **`nd_ra_fast_retrans`** – enable/disable fast RA retransmission (FRR default
  is enabled).
* **`nd_suppress_ra`** – suppress RA transmission on the interface (defaults
  to `true`, matching FRR).

Per-prefix RA attributes live in dedicated `*_ND_PREFIX` tables, keyed by
interface and IPv6 prefix and independent of interface address assignment:

* **`nd_prefix_no_advertise`** – do not advertise this prefix in RAs.
* **`nd_prefix_valid_lifetime`** – valid lifetime (seconds).
* **`nd_prefix_preferred_lifetime`** – preferred lifetime (seconds); must not
  exceed `nd_prefix_valid_lifetime`.
* **`nd_prefix_router_address`** – set the Router Address flag.
* **`nd_prefix_off_link`** – do not use the prefix for on-link determination.
* **`disable_autoconfiguration`** – do not use the prefix for SLAAC.

Supported interface types:

* `INTERFACE` (routed physical/Ethernet)
* `PORTCHANNEL_INTERFACE` (routed PortChannel)
* `VLAN_INTERFACE` (SVI)
* `VLAN_SUB_INTERFACE` (e.g. `Eth0.10` / `Po01.10`)

Loopback interfaces are out of scope.

## Definitions/Abbreviations

| Term    | Meaning                                                    |
|---------|------------------------------------------------------------|
| ND      | Neighbor Discovery (RFC 4861)                              |
| RA      | Router Advertisement                                       |
| PIO     | Prefix Information Option                                  |
| M-bit   | Managed Address Configuration flag                         |
| O-bit   | Other Configuration flag                                   |
| SVI     | Switched Virtual Interface (VLAN interface)                |
| Subinterface | 802.1Q VLAN subinterface (`VLAN_SUB_INTERFACE`) on an Ethernet or PortChannel parent |
| FRR     | Free Range Routing                                         |
| frrcfgd | FRR Config Daemon (SONiC FRR management framework)         |
| GCU     | Generic Config Updater                                     |

## Overview

IPv6 hosts rely on Router Advertisements to learn default gateways, on-link
prefixes, and configuration policy (stateless vs. stateful/DHCPv6). In SONiC,
RAs for routed interfaces are originated by **FRR/zebra** using `ipv6 nd ...`
interface commands.

This feature adds per-interface RA scalars and per-prefix advertisement
on Ethernet, PortChannel, VLAN, and VLAN subinterfaces. An RA prefix is an independent
object (matching FRR/zebra) rather than a property of an assigned interface
address.

## Comparison with radvd

SONiC already ships radvd in the `radv` container (`docker-router-advertiser`).
Its `radvd.conf` is rendered from CONFIG_DB at container start and:

* covers only `VLAN_INTERFACE`;
* uses fixed RA values (M-bit on, O-bit off, MTU 9100, 60–180 s interval,
  autoconfig off) that cannot be changed per interface;
* advertises only the interface's own address prefixes.

This design uses FRR/zebra instead, because:

* all RA scalars and per-prefix attributes are configurable per interface;
* it covers Ethernet, PortChannel, VLAN, and VLAN subinterfaces;
* changes are applied at runtime through `frrcfgd`, without restarting a
  container;
* RA lives in the same routing stack as BGP unnumbered and VRRPv3, which
  already rely on zebra for RAs, so there is one RA sender per interface.

radvd and zebra must not both send RAs on the same interface. Disable the
`radv` feature, or leave `nd_suppress_ra=true` on interfaces radvd manages
and do not configure BGP unnumbered / link-local extended-nexthop peers on
them (bgpd can enable zebra RAs regardless of `nd_suppress_ra`).

## Requirements

* Configure the full set of per-interface RA parameters listed in [Scope](#scope)
  on `INTERFACE`, `PORTCHANNEL_INTERFACE`, `VLAN_INTERFACE`, and
  `VLAN_SUB_INTERFACE`.
* Configure per-prefix advertisement attributes independently of interface
  address assignment, including keys-only rows that advertise a prefix with
  FRR defaults.
* Support `nd_prefix_no_advertise` so a prefix can be present without emitting
  a PIO in RAs.
* Validate ranges, mutual exclusion of `nd_ra_interval` /
  `nd_ra_interval_msec`, `nd_ra_lifetime` vs. the effective interval, and
  no-advertise vs. other prefix flags in YANG.
* Program FRR at runtime (`frrcfgd` / `vtysh`) and restore the same state from
  CONFIG_DB when the BGP container starts (zebra templates).
* Default `nd_suppress_ra` to `true`, matching FRR.

## Architecture Design

There is no change to the overall SONiC architecture. New leaves are added to
existing CONFIG_DB interface tables, four dedicated per-prefix tables are
introduced, and `frrcfgd` in the `bgp` container consumes those tables and
programs FRR.

```
                 +------------------------------+
   config CLI    |          CONFIG_DB           |
  (config intf   |  INTERFACE / PORTCHANNEL_    |
   ipv6 nd ...)  |  INTERFACE / VLAN_INTERFACE /|  <- per-interface scalars
        +------->|  VLAN_SUB_INTERFACE          |
                 |                              |
                 |  INTERFACE_ND_PREFIX         |
   GCU /         |  PORTCHANNEL_INTERFACE_      |
   config load   |  ND_PREFIX                   |  <- per-prefix RA attributes
        +------->|  VLAN_INTERFACE_ND_PREFIX    |
                 |  VLAN_SUB_INTERFACE_         |
                 |  ND_PREFIX                   |
                 +-------------+----------------+
                               |
                               v
                 +----------------------+
                 |  bgp container       |
                 |  frrcfgd + zebra     |
                 |  templates           |
                 |  -> FRR              |
                 |  "ipv6 nd ..."       |
                 +----------------------+
```

## High-Level Design

### Affected Repositories

| Repository | Change |
|------------|--------|
| `sonic-yang-models` | ND scalar leaves on the four interface lists; `INTERFACE_ND_PREFIX`, `PORTCHANNEL_INTERFACE_ND_PREFIX`, `VLAN_INTERFACE_ND_PREFIX`, and `VLAN_SUB_INTERFACE_ND_PREFIX` |
| `sonic-frr-mgmt-framework` | `frrcfgd` handlers for scalars and prefixes (including `VLAN_SUB_INTERFACE` / `VLAN_SUB_INTERFACE_ND_PREFIX`); VLAN zebra template |
| `sonic-buildimage` | `zebra.interfaces.conf.j2` for Ethernet, PortChannel, and VLAN subinterfaces; FRR patch for `ipv6 nd prefix ... no-advertise` (see [FRR enhancement: `no-advertise`](#frr-enhancement-no-advertise)) |
| `sonic-utilities` | `config interface ipv6 nd ...` and `show ipv6 nd ...` (Ethernet, PortChannel, VLAN, VLAN subinterface); ND cleanup on `config vlan del`, `config portchannel del`, `config subinterface del`, and VRF/VNET bind/unbind |

### Config DB Schema

New fields on the interface-name keyed rows of `INTERFACE`,
`PORTCHANNEL_INTERFACE`, `VLAN_INTERFACE`, and `VLAN_SUB_INTERFACE`.
Address rows (`<if>|<ip-prefix>`) are ignored for ND scalars.

```
; INTERFACE / PORTCHANNEL_INTERFACE / VLAN_INTERFACE / VLAN_SUB_INTERFACE

nd_reachable_time       = 1*7DIGIT              ; 1..3600000, milliseconds. Absent = FRR default.
nd_managed_config_flag  = "true" / "false"
nd_other_config_flag    = "true" / "false"
nd_ra_interval          = 1*4DIGIT              ; 1..1800, seconds. Mutually exclusive with nd_ra_interval_msec.
nd_ra_interval_msec     = 2*7DIGIT              ; 70..1800000, milliseconds. Mutually exclusive with nd_ra_interval.
nd_ra_lifetime          = 1*4DIGIT              ; 0..9000, seconds (0 = non-default gateway)
nd_ra_hop_limit         = 1*3DIGIT              ; 0..255
nd_ra_retrans_interval  = 1*10DIGIT             ; 0..4294967295, milliseconds
nd_router_preference    = "high" / "medium" / "low"
nd_mtu                  = 1*5DIGIT              ; 1..65535
nd_adv_interval_option  = "true" / "false"
nd_ra_fast_retrans      = "true" / "false"      ; FRR default is enabled
nd_suppress_ra          = "true" / "false"      ; default "true"
```

Boolean fields also accept the aliases `on`/`enabled`/`1` and
`off`/`disabled`/`0` (case-insensitive) on the ConfigDB / `frrcfgd` path.

Per-prefix attributes live in tables keyed by `<if>|<ipv6-prefix>`, decoupled
from interface address assignment:

* `INTERFACE_ND_PREFIX|<if>|<ipv6-prefix>`
* `PORTCHANNEL_INTERFACE_ND_PREFIX|<if>|<ipv6-prefix>`
* `VLAN_INTERFACE_ND_PREFIX|<if>|<ipv6-prefix>`
* `VLAN_SUB_INTERFACE_ND_PREFIX|<subif>|<ipv6-prefix>`

```
; INTERFACE_ND_PREFIX|<if>|<ipv6-prefix> (and PORTCHANNEL / VLAN / VLAN_SUB equivalents)

nd_prefix_no_advertise        = "true" / "false"
nd_prefix_valid_lifetime      = 1*10DIGIT  ; seconds
nd_prefix_preferred_lifetime  = 1*10DIGIT  ; seconds, must be <= nd_prefix_valid_lifetime
nd_prefix_router_address      = "true" / "false"
nd_prefix_off_link            = "true" / "false"
disable_autoconfiguration     = "true" / "false"
```

A keys-only row (interface + prefix, no optional attributes) is valid and
means "advertise this prefix with FRR defaults". Optional attributes only
change how it is advertised. `nd_prefix_no_advertise = true` is mutually
exclusive with the lifetime and flag attributes on the same prefix.

Example:

```json
{
    "INTERFACE": {
        "Ethernet0": {
            "nd_reachable_time": "30000",
            "nd_managed_config_flag": "true",
            "nd_other_config_flag": "false",
            "nd_ra_interval": "200",
            "nd_suppress_ra": "false"
        }
    },
    "INTERFACE_ND_PREFIX": {
        "Ethernet0|2001:db8:1::/64": {},
        "Ethernet0|2001:db8:2::/64": {
            "nd_prefix_no_advertise": "true"
        }
    }
}
```

`Ethernet0|2001:db8:1::/64` with an empty hash is a keys-only advertise. The
PortChannel, VLAN, and VLAN subinterface prefix tables use the same key and
optional leaves.

VLAN subinterface example (long-name and short-name subinterfaces):

```json
{
    "VLAN_SUB_INTERFACE": {
        "Ethernet12.10": {
            "admin_status": "up",
            "nd_suppress_ra": "false",
            "nd_ra_interval": "600"
        },
        "Ethernet12.10|fc00::1:71/126": {},
        "Po0003.10": {
            "vlan": "10",
            "nd_managed_config_flag": "true"
        }
    },
    "VLAN_SUB_INTERFACE_ND_PREFIX": {
        "Ethernet12.10|2001:db8:a::/64": {
            "nd_prefix_valid_lifetime": "3600",
            "nd_prefix_preferred_lifetime": "1800"
        },
        "Po0003.10|2001:db8:b::/64": {
            "nd_prefix_no_advertise": "true"
        }
    }
}
```

### YANG Model Changes

YANG is the validation source of truth used by GCU. The Config DB fields above
are added to:

| YANG module | Revision | Scalar leaves added to | New prefix list |
|-------------|----------|------------------------|-----------------|
| `sonic-interface.yang` | 2026-10-01 | `INTERFACE_LIST` | `INTERFACE_ND_PREFIX_LIST` |
| `sonic-portchannel.yang` | 2026-10-01 | `PORTCHANNEL_INTERFACE_LIST` | `PORTCHANNEL_INTERFACE_ND_PREFIX_LIST` |
| `sonic-vlan.yang` | 2026-10-01 | `VLAN_INTERFACE_LIST` | `VLAN_INTERFACE_ND_PREFIX_LIST` |
| `sonic-vlan-sub-interface.yang` | 2026-10-30 | `VLAN_SUB_INTERFACE_LIST` | `VLAN_SUB_INTERFACE_ND_PREFIX_LIST` |

Each prefix list is keyed by `name ip-prefix`. `ip-prefix` is
`sonic-ip6-prefix` (IPv6 only), so IPv4 prefixes are rejected by type rather
than a `must`. `name` must refer to an existing interface-list entry in the
same module.

Notable constraints:

| Constraint | Rule |
|------------|------|
| RA interval | `nd_ra_interval` and `nd_ra_interval_msec` are mutually exclusive |
| RA lifetime | 0, or ≥ `nd_ra_interval`, or ≥ `nd_ra_interval_msec / 1000`, or ≥ 600 s when neither interval is set |
| Reachable time | `1..3600000` ms; `0` is not accepted |
| No-advertise | cannot be combined with valid/preferred lifetime or router-address / off-link / no-autoconfig |
| Preferred lifetime | requires `nd_prefix_valid_lifetime` and must not exceed it |

#### YANG Tree

Only the nodes added by this feature are shown. The same scalar leaves and
the same prefix list layout are used in all four modules.

```
module: sonic-interface
  +--rw sonic-interface
     +--rw INTERFACE
     |  +--rw INTERFACE_LIST* [name]
     |     +--rw name                      -> /port:sonic-port/PORT/PORT_LIST/name
     |     ...
     |     +--rw nd_reachable_time?        uint32
     |     +--rw nd_managed_config_flag?   boolean
     |     +--rw nd_other_config_flag?     boolean
     |     +--rw nd_ra_interval?           uint32
     |     +--rw nd_ra_interval_msec?      uint32
     |     +--rw nd_ra_lifetime?           uint32
     |     +--rw nd_ra_hop_limit?          uint8
     |     +--rw nd_ra_retrans_interval?   uint32
     |     +--rw nd_router_preference?     enumeration
     |     +--rw nd_mtu?                   uint32
     |     +--rw nd_adv_interval_option?   boolean
     |     +--rw nd_ra_fast_retrans?       boolean
     |     +--rw nd_suppress_ra?           boolean <true>
     +--rw INTERFACE_ND_PREFIX
        +--rw INTERFACE_ND_PREFIX_LIST* [name ip-prefix]
           +--rw name                            -> /port:sonic-port/PORT/PORT_LIST/name
           +--rw ip-prefix                       stypes:sonic-ip6-prefix
           +--rw nd_prefix_no_advertise?         boolean
           +--rw nd_prefix_valid_lifetime?       uint32
           +--rw nd_prefix_preferred_lifetime?   uint32
           +--rw nd_prefix_router_address?       boolean
           +--rw nd_prefix_off_link?             boolean
           +--rw disable_autoconfiguration?      boolean

module: sonic-portchannel
  +--rw sonic-portchannel
     +--rw PORTCHANNEL_INTERFACE
     |  +--rw PORTCHANNEL_INTERFACE_LIST* [name]
     |     ...
     |     +--rw nd_* (same 13 scalar leaves as INTERFACE_LIST)
     +--rw PORTCHANNEL_INTERFACE_ND_PREFIX
        +--rw PORTCHANNEL_INTERFACE_ND_PREFIX_LIST* [name ip-prefix]
           +--rw name         -> /lag:sonic-portchannel/PORTCHANNEL/PORTCHANNEL_LIST/name
           +--rw ip-prefix    stypes:sonic-ip6-prefix
           +--rw nd_prefix_* / disable_autoconfiguration (same as INTERFACE_ND_PREFIX_LIST)

module: sonic-vlan
  +--rw sonic-vlan
     +--rw VLAN_INTERFACE
     |  +--rw VLAN_INTERFACE_LIST* [name]
     |     ...
     |     +--rw nd_* (same 13 scalar leaves as INTERFACE_LIST)
     +--rw VLAN_INTERFACE_ND_PREFIX
        +--rw VLAN_INTERFACE_ND_PREFIX_LIST* [name ip-prefix]
           +--rw name         -> /vlan:sonic-vlan/VLAN/VLAN_LIST/name
           +--rw ip-prefix    stypes:sonic-ip6-prefix
           +--rw nd_prefix_* / disable_autoconfiguration (same as INTERFACE_ND_PREFIX_LIST)

module: sonic-vlan-sub-interface
  +--rw sonic-vlan-sub-interface
     +--rw VLAN_SUB_INTERFACE
     |  +--rw VLAN_SUB_INTERFACE_LIST* [name]
     |     ...
     |     +--rw nd_* (same 13 scalar leaves as INTERFACE_LIST)
     +--rw VLAN_SUB_INTERFACE_ND_PREFIX
        +--rw VLAN_SUB_INTERFACE_ND_PREFIX_LIST* [name ip-prefix]
           +--rw name         -> /vlan-sub-interface:sonic-vlan-sub-interface/VLAN_SUB_INTERFACE/VLAN_SUB_INTERFACE_LIST/name
           +--rw ip-prefix    stypes:sonic-ip6-prefix
           +--rw nd_prefix_* / disable_autoconfiguration (same as INTERFACE_ND_PREFIX_LIST)
```

#### YANG Model

##### Per-interface scalar leaves

These leaves are added, unchanged, to `INTERFACE_LIST`,
`PORTCHANNEL_INTERFACE_LIST`, `VLAN_INTERFACE_LIST`, and
`VLAN_SUB_INTERFACE_LIST`.

```yang
leaf nd_reachable_time {
    description "IPv6 Neighbor Discovery Router Advertisement reachable time in milliseconds";
    type uint32 {
        range "1..3600000" {
            error-message "Invalid IPv6 RA reachable time, valid range is 1..3600000 ms.";
        }
    }
}

leaf nd_managed_config_flag {
    description "IPv6 Router Advertisement Managed Address Configuration flag (M-bit)";
    type boolean;
}

leaf nd_other_config_flag {
    description "IPv6 Router Advertisement Other Configuration flag (O-bit)";
    type boolean;
}

leaf nd_ra_interval {
    description "IPv6 Router Advertisement interval in seconds";
    type uint32 {
        range "1..1800" {
            error-message "Invalid IPv6 RA interval, valid range is 1..1800 seconds.";
        }
    }
    must "not(../nd_ra_interval_msec)" {
        error-message "nd_ra_interval and nd_ra_interval_msec are mutually exclusive; configure only one.";
    }
}

leaf nd_ra_interval_msec {
    description "IPv6 Router Advertisement interval in milliseconds";
    type uint32 {
        range "70..1800000" {
            error-message "Invalid IPv6 RA interval, valid range is 70..1800000 ms.";
        }
    }
    must "not(../nd_ra_interval)" {
        error-message "nd_ra_interval and nd_ra_interval_msec are mutually exclusive; configure only one.";
    }
}

leaf nd_ra_lifetime {
    description "IPv6 Router Advertisement router lifetime in seconds (0 stands for a non-default gw)";
    type uint32 {
        range "0..9000" {
            error-message "Invalid IPv6 RA lifetime, valid range is 0..9000 seconds.";
        }
    }
    must "current() = 0 or
        (../nd_ra_interval and current() >= ../nd_ra_interval) or
        (../nd_ra_interval_msec and current() >= (../nd_ra_interval_msec div 1000)) or
        (not(../nd_ra_interval) and not(../nd_ra_interval_msec) and current() >= 600)" {
        error-message "nd_ra_lifetime must be 0 or >= the effective RA interval (nd_ra_interval, nd_ra_interval_msec converted to seconds, or the FRR default of 600 seconds when neither is configured).";
    }
}

leaf nd_ra_hop_limit {
    description "IPv6 Router Advertisement current hop limit";
    type uint8 {
        range "0..255" {
            error-message "Invalid IPv6 RA hop limit, valid range is 0..255.";
        }
    }
}

leaf nd_ra_retrans_interval {
    description "IPv6 Router Advertisement neighbor solicitation retransmit interval in milliseconds";
    type uint32 {
        range "0..4294967295" {
            error-message "Invalid IPv6 RA retransmit interval, valid range is 0..4294967295 ms.";
        }
    }
}

leaf nd_router_preference {
    description "IPv6 Router Advertisement default router preference";
    type enumeration {
        enum high;
        enum medium;
        enum low;
    }
}

leaf nd_mtu {
    description "IPv6 Router Advertisement MTU option";
    type uint32 {
        range "1..65535" {
            error-message "Invalid IPv6 RA MTU, valid range is 1..65535.";
        }
    }
}

leaf nd_adv_interval_option {
    description "Include the Advertisement Interval option in IPv6 Router Advertisements";
    type boolean;
}

leaf nd_ra_fast_retrans {
    description "Enable fast retransmit of IPv6 Router Advertisements (enabled by default in FRR)";
    type boolean;
}

leaf nd_suppress_ra {
    description "When set to true, IPv6 Router Advertisement neighbor discovery messages are not transmitted on this interface";
    type boolean;
    default true;
}
```

##### Per-prefix list

`sonic-interface.yang` is shown in full. The other three modules define an
identical list; only the container/list names and the `name` leaf differ
(shown after this block).

```yang
container INTERFACE_ND_PREFIX {

    description "Per-prefix IPv6 ND Router Advertisement attributes for physical Ethernet interfaces";

    list INTERFACE_ND_PREFIX_LIST {

        description "Per-prefix IPv6 ND Router Advertisement attributes for a physical Ethernet interface. These prefixes are advertised in RAs independently of interface address assignment.";

        key "name ip-prefix";

        leaf name {
            description "Reference to a physical Ethernet port that must also exist in INTERFACE_LIST";
            must "(current() = /intf:sonic-interface/intf:INTERFACE/intf:INTERFACE_LIST[intf:name=current()]/intf:name)"
            {
                error-message "Must condition not satisfied, Try adding PORT: {}, Example: 'Ethernet0': {}";
            }

            type leafref {
                path /port:sonic-port/port:PORT/port:PORT_LIST/port:name;
            }
        }

        leaf ip-prefix {
            description "IPv6 address prefix to advertise in Router Advertisements";
            type stypes:sonic-ip6-prefix;
        }

        leaf nd_prefix_no_advertise {
            description "Do not advertise this IPv6 prefix in Router Advertisements";
            must "not(../nd_prefix_valid_lifetime or ../nd_prefix_preferred_lifetime or
                ../nd_prefix_router_address = 'true' or ../nd_prefix_off_link = 'true' or
                ../disable_autoconfiguration = 'true') or current() = 'false'" {
                error-message "nd_prefix_no_advertise cannot be combined with valid/preferred lifetime or router-address/off-link/no-autoconfig flags.";
            }
            type boolean;
        }

        leaf nd_prefix_valid_lifetime {
            description "Valid lifetime in seconds for this IPv6 prefix in Router Advertisements";
            must "not(../nd_prefix_no_advertise = 'true')" {
                error-message "nd_prefix_valid_lifetime cannot be combined with nd_prefix_no_advertise.";
            }
            type uint32;
        }

        leaf nd_prefix_preferred_lifetime {
            description "Preferred lifetime in seconds for this IPv6 prefix in Router Advertisements";
            must "not(../nd_prefix_no_advertise = 'true')" {
                error-message "nd_prefix_preferred_lifetime cannot be combined with nd_prefix_no_advertise.";
            }
            must "../nd_prefix_valid_lifetime" {
                error-message "nd_prefix_valid_lifetime must be configured when nd_prefix_preferred_lifetime is set.";
            }
            must "not(../nd_prefix_valid_lifetime) or current() <= ../nd_prefix_valid_lifetime" {
                error-message "nd_prefix_preferred_lifetime must not exceed nd_prefix_valid_lifetime.";
            }
            type uint32;
        }

        leaf nd_prefix_router_address {
            description "Set the Router Address flag on this IPv6 prefix in Router Advertisements";
            must "not(../nd_prefix_no_advertise = 'true')" {
                error-message "nd_prefix_router_address cannot be combined with nd_prefix_no_advertise.";
            }
            type boolean;
        }

        leaf nd_prefix_off_link {
            description "Do not use this IPv6 prefix for onlink determination";
            must "not(../nd_prefix_no_advertise = 'true')" {
                error-message "nd_prefix_off_link cannot be combined with nd_prefix_no_advertise.";
            }
            type boolean;
        }

        leaf disable_autoconfiguration {
            description "Do not use this IPv6 prefix for autoconfiguration";
            must "not(../nd_prefix_no_advertise = 'true')" {
                error-message "disable_autoconfiguration cannot be combined with nd_prefix_no_advertise.";
            }
            type boolean;
        }
    }
    /* end of INTERFACE_ND_PREFIX_LIST */
}
/* end of INTERFACE_ND_PREFIX container */
```

`name` leaf in `sonic-portchannel.yang`
(`PORTCHANNEL_INTERFACE_ND_PREFIX` / `PORTCHANNEL_INTERFACE_ND_PREFIX_LIST`):

```yang
leaf name {
    description "Reference to the PortChannel interface";
    must "(current() = /lag:sonic-portchannel/lag:PORTCHANNEL_INTERFACE/lag:PORTCHANNEL_INTERFACE_LIST[lag:name=current()]/lag:name)"
    {
        error-message "Must condition not satisfied, Try adding PORTCHANNEL_INTERFACE: {}, Example: 'PortChannel0001': {}";
    }

    type leafref {
        path "/lag:sonic-portchannel/lag:PORTCHANNEL/lag:PORTCHANNEL_LIST/lag:name";
    }
}
```

`name` leaf in `sonic-vlan.yang`
(`VLAN_INTERFACE_ND_PREFIX` / `VLAN_INTERFACE_ND_PREFIX_LIST`):

```yang
leaf name {
    description "VLAN interface name (e.g., Vlan100)";
    must "(current() = /vlan:sonic-vlan/vlan:VLAN_INTERFACE/vlan:VLAN_INTERFACE_LIST[vlan:name=current()]/vlan:name)"
    {
        error-message "Must condition not satisfied, Try adding Vlan<vlanid>: {}, Example: 'Vlan100': {}";
    }

    type leafref {
        path "/vlan:sonic-vlan/vlan:VLAN/vlan:VLAN_LIST/vlan:name";
    }
}
```

`name` leaf in `sonic-vlan-sub-interface.yang`
(`VLAN_SUB_INTERFACE_ND_PREFIX` / `VLAN_SUB_INTERFACE_ND_PREFIX_LIST`):

```yang
leaf name {
    description "Reference to a VLAN sub-interface that must also exist in VLAN_SUB_INTERFACE_LIST";
    must "(current() = /vlan-sub-interface:sonic-vlan-sub-interface/vlan-sub-interface:VLAN_SUB_INTERFACE/vlan-sub-interface:VLAN_SUB_INTERFACE_LIST[vlan-sub-interface:name=current()]/vlan-sub-interface:name)"
    {
        error-message "Must condition not satisfied, Try adding VLAN_SUB_INTERFACE: {}, Example: 'Ethernet0.10': {}";
    }

    type leafref {
        path "/vlan-sub-interface:sonic-vlan-sub-interface/vlan-sub-interface:VLAN_SUB_INTERFACE/vlan-sub-interface:VLAN_SUB_INTERFACE_LIST/vlan-sub-interface:name";
    }
}
```

### FRR / zebra Integration

Two paths keep FRR in sync with CONFIG_DB:

1. **Runtime** — `frrcfgd` subscribes to the four interface tables
   (`INTERFACE`, `PORTCHANNEL_INTERFACE`, `VLAN_INTERFACE`,
   `VLAN_SUB_INTERFACE`) and the four `*_ND_PREFIX` tables and issues
   `ipv6 nd` commands over `vtysh`. All eight tables are routed to `mgmtd`.
   Only the interface-name key is handled on the scalar tables; address rows
   (for example `Ethernet12.10|fc00::1:71/126`) are skipped.
2. **Startup / config reload** — the same fields are rendered into zebra
   templates (`dockers/docker-fpm-frr/frr/zebra/zebra.interfaces.conf.j2` for
   Ethernet, PortChannel, and VLAN subinterfaces,
   `src/sonic-frr-mgmt-framework/templates/zebra/zebra.vlan.conf.j2` for
   VLAN) so the container restores ND state on boot.

VLAN subinterface stanzas use the CONFIG_DB name as-is, in long or short
form (e.g. `interface Ethernet12.10` or `interface Eth120.10`).

An ND interface stanza is emitted only when at least one scalar is set, a
prefix row exists, or `nd_suppress_ra` is present. When a stanza is emitted,
`ipv6 nd suppress-ra` or `no ipv6 nd suppress-ra` is always written
(default suppress).

#### Per-interface command mapping

| CONFIG_DB field | FRR command |
|-----------------|-------------|
| `nd_suppress_ra=true` (default) | `ipv6 nd suppress-ra` |
| `nd_suppress_ra=false` | `no ipv6 nd suppress-ra` |
| `nd_reachable_time` | `ipv6 nd reachable-time <ms>` |
| `nd_managed_config_flag=true` | `ipv6 nd managed-config-flag` |
| `nd_other_config_flag=true` | `ipv6 nd other-config-flag` |
| `nd_ra_interval` | `ipv6 nd ra-interval <sec>` |
| `nd_ra_interval_msec` | `ipv6 nd ra-interval msec <ms>` |
| `nd_ra_lifetime` | `ipv6 nd ra-lifetime <sec>` |
| `nd_ra_hop_limit` | `ipv6 nd ra-hop-limit <n>` |
| `nd_ra_retrans_interval` | `ipv6 nd ra-retrans-interval <ms>` |
| `nd_router_preference` | `ipv6 nd router-preference <high\|medium\|low>` |
| `nd_mtu` | `ipv6 nd mtu <mtu>` |
| `nd_adv_interval_option=true` | `ipv6 nd adv-interval-option` |
| `nd_ra_fast_retrans=false` | `no ipv6 nd ra-fast-retrans` |
| delete `nd_ra_fast_retrans` | `ipv6 nd ra-fast-retrans` (restore FRR default) |
| delete `nd_suppress_ra` | `ipv6 nd suppress-ra` (restore default) |
| delete interval field | `no ipv6 nd ra-interval` |

`nd_ra_interval` and `nd_ra_interval_msec` program FRR's single
`ra-interval`. Switching from seconds to msec (or the reverse) SETs the new
form only; `frrcfgd` does not send `no ipv6 nd ra-interval` first. If both
fields are present (YANG should have rejected this), `frrcfgd` logs an error
and uses seconds.

#### Per-prefix command mapping

Prefix flags are combined into one FRR command, not separate lines:

| CONFIG_DB | FRR |
|-----------|-----|
| keys-only row | `ipv6 nd prefix <network>` |
| `nd_prefix_no_advertise=true` | `ipv6 nd prefix <network> no-advertise` |
| valid / preferred lifetimes | `ipv6 nd prefix <network> <valid> <preferred>` |
| `nd_prefix_router_address=true` | append `router-address` |
| `nd_prefix_off_link=true` | append `off-link` |
| `disable_autoconfiguration=true` | append `no-autoconfig` |
| row deleted | `no ipv6 nd prefix <network>` |

If only `nd_prefix_valid_lifetime` is set, preferred is programmed as the
same value. Removing the last optional attribute leaves a keys-only row,
which stays programmed with FRR defaults; it does **not** unconfigure the
prefix. IPv4 and invalid IPv6 keys are skipped.

Example composite command:

```
ipv6 nd prefix 2001:db8:a::/64 3600 1800 router-address off-link no-autoconfig
```

#### FRR enhancement: `no-advertise`

Upstream FRR does not accept `no-advertise` on `ipv6 nd prefix`. A new
SONiC FRR patch adds it:

* `ipv6 nd prefix <network> no-advertise` is accepted, mutually exclusive
  with the lifetimes and flags (matching the SONiC YANG constraint).
* zebra omits the PIO for that prefix from RAs, including the prefix it
  advertises automatically for an interface address.
* Switching a prefix to or from `no-advertise` updates it in place, so the
  change takes effect from the next RA.

## SAI API

No SAI changes are required. RAs are handled entirely in the control plane
(FRR/zebra); no ASIC programming is involved.

## CLI / User Interface

### Config Commands

A new `nd` sub-group is added under `config interface ipv6`. ND is allowed
only on routed Ethernet, PortChannel, VLAN, and VLAN subinterfaces (not VLAN
members, PortChannel members, or ports in access/trunk mode).

The interface name selects the CONFIG_DB tables:

| Interface name | Scalar table | Prefix table |
|----------------|--------------|--------------|
| `Ethernet<N>` | `INTERFACE` | `INTERFACE_ND_PREFIX` |
| `PortChannel<N>` | `PORTCHANNEL_INTERFACE` | `PORTCHANNEL_INTERFACE_ND_PREFIX` |
| `Vlan<N>` | `VLAN_INTERFACE` | `VLAN_INTERFACE_ND_PREFIX` |
| `Eth<N>.<vlan>` / `Po<N>.<vlan>` | `VLAN_SUB_INTERFACE` | `VLAN_SUB_INTERFACE_ND_PREFIX` |

Validation per interface type:

* Ethernet, PortChannel, and VLAN subinterfaces must be valid interface
  names (`interface_name_is_valid`); VLANs must exist.
* Ethernet and PortChannel interfaces are rejected if they are PortChannel
  members, VLAN members, or in `access` / `trunk` mode.
* VLAN subinterfaces are L3 objects already, so the membership and
  access/trunk checks are skipped for them (those properties belong to the
  parent port or PortChannel).

```
config interface ipv6 nd reachable-time           <interface_name> [<reachable_time>]
config interface ipv6 nd managed-config-flag       <interface_name> [<enable|disable>]
config interface ipv6 nd other-config-flag         <interface_name> [<enable|disable>]
config interface ipv6 nd ra-interval               <interface_name> [<interval>]
config interface ipv6 nd ra-interval-msec          <interface_name> [<interval_msec>]
config interface ipv6 nd ra-lifetime               <interface_name> [<lifetime>]
config interface ipv6 nd ra-hop-limit              <interface_name> [<hop_limit>]
config interface ipv6 nd ra-retrans-interval       <interface_name> [<retrans_interval>]
config interface ipv6 nd ra-router-preference      <interface_name> [<high|medium|low>]
config interface ipv6 nd ra-mtu                    <interface_name> [<mtu>]
config interface ipv6 nd ra-adv-interval-option    <interface_name> [<enable|disable>]
config interface ipv6 nd ra-fast-retrans           <interface_name> [<enable|disable>]
config interface ipv6 nd suppress-ra               <interface_name> [<enable|disable>]
config interface ipv6 nd prefix add                <interface_name> <ipv6_prefix>
                                                    [--no-advertise]
                                                    [--valid-lifetime <seconds>]
                                                    [--preferred-lifetime <seconds>]
                                                    [--router-address | --no-router-address]
                                                    [--off-link | --on-link]
                                                    [--no-autoconfig | --autoconfig]
config interface ipv6 nd prefix del                <interface_name> <ipv6_prefix>
```

Omitting the optional value on a scalar command clears the CONFIG_DB field
(revert to FRR default). Configuring `ra-interval` clears `ra-interval-msec`
and the reverse. `prefix add` with no options writes a keys-only row.
`--no-advertise` cannot be combined with the other prefix options. The
inverse prefix flags (`--no-router-address`, `--on-link`, `--autoconfig`)
clear the corresponding field.

Deleting an interface (`config vlan del`, `config portchannel del`,
`config subinterface del`) or changing its VRF/VNET binding clears its ND
configuration. Removing the last IP address fails while ND prefixes are
still configured on the interface; remove them first with
`config interface ipv6 nd prefix del`.

Example:

```
admin@sonic:~$ sudo config interface ipv6 nd reachable-time Ethernet0 30000
admin@sonic:~$ sudo config interface ipv6 nd managed-config-flag Ethernet0 enable
admin@sonic:~$ sudo config interface ipv6 nd other-config-flag Vlan100 disable
admin@sonic:~$ sudo config interface ipv6 nd ra-interval Ethernet0 200
admin@sonic:~$ sudo config interface ipv6 nd suppress-ra Ethernet0 disable
admin@sonic:~$ sudo config interface ipv6 nd prefix add Ethernet0 2001:db8:1::/64
admin@sonic:~$ sudo config interface ipv6 nd prefix add Ethernet0 2001:db8:2::/64 --no-advertise
admin@sonic:~$ sudo config interface ipv6 nd prefix del Ethernet0 2001:db8:2::/64
admin@sonic:~$ sudo config interface ipv6 nd suppress-ra Ethernet12.10 disable
admin@sonic:~$ sudo config interface ipv6 nd ra-interval Ethernet12.10 600
admin@sonic:~$ sudo config interface ipv6 nd prefix add Ethernet12.10 2001:db8:a::/64 --valid-lifetime 3600 --preferred-lifetime 1800
admin@sonic:~$ sudo config interface ipv6 nd managed-config-flag Po0003.10 enable
```

### Show Commands

The show commands read `INTERFACE`, `PORTCHANNEL_INTERFACE`,
`VLAN_INTERFACE`, and `VLAN_SUB_INTERFACE`, plus their four `*_ND_PREFIX`
tables, so VLAN subinterfaces appear alongside the other interface types.

`show ipv6 nd interfaces [<interface_name>]` lists per-interface ND RA
scalars. Omit the interface to show every interface that has ND fields
configured. `nd_ra_interval` and `nd_ra_interval_msec` are mutually
exclusive, so only one interval column is populated:

```
admin@sonic:~$ show ipv6 nd interfaces Vlan1000
Interface      Reachable Time (ms)    RA Interval (s)    RA Interval (ms)    RA Lifetime (s)    RA Hop Limit    Retrans Interval (ms)  Router Preference      MTU  Managed Flag    Other Flag    Adv Interval Option    Fast Retrans    Suppress RA
-----------  ---------------------  -----------------  ------------------  -----------------  --------------  -----------------------  -------------------  -----  --------------  ------------  ---------------------  --------------  -------------
Vlan1000                     30000                600                                     1800              64                     1000  high                  1500  true            true          true                   false           false
```

`show ipv6 nd prefix [<interface_name>]` lists advertised prefixes,
including keys-only rows. Omit the interface to show prefixes on all
interfaces:

```
admin@sonic:~$ show ipv6 nd prefix Vlan1000
Interface    Prefix           No Advertise    Valid Lifetime (s)    Preferred Lifetime (s)    Router Address    Off-Link    No Autoconfig
-----------  ---------------  --------------  --------------------  ------------------------  ----------------  ----------  ---------------
Vlan1000     2001:db8:1::/64                  3600                  1800                      true              true        true
Vlan1000     2001:db8:2::/64  true
```

## Warm Boot / Fast Reboot Support

The parameters are CONFIG_DB fields consumed at container start and by
`frrcfgd`. No special warm-boot handling is required; the configuration is
restored from CONFIG_DB and re-applied to FRR after reboot.

## Restrictions/Limitations

* CONFIG_DB/YANG accept reachable time `1..3600000` ms, matching FRR's
  `ipv6 nd reachable-time` range. `0` is not accepted. To restore FRR's
  default, remove `nd_reachable_time`.
* `nd_ra_interval` and `nd_ra_interval_msec` are mutually exclusive.
* `nd_suppress_ra` defaults to `true`; set it to `false` to transmit RAs.
  FRR daemons can still enable RAs while it is `true`: bgpd for BGP
  unnumbered / link-local extended-nexthop peers (using the interface's
  configured `nd_*` and `nd_prefix_*` settings), and vrrpd for a VRRPv3
  IPv6 master on its VRRP interface.
* Per-prefix `nd_prefix_*` leaves and `disable_autoconfiguration` are
  IPv6-only and mutually exclusive with `nd_prefix_no_advertise = true`.
  These prefixes are independent of interface address assignment.
* `nd_prefix_preferred_lifetime` requires `nd_prefix_valid_lifetime` and
  must not exceed it.
* Parameters take effect only when IPv6 is operational on the interface.
* Loopback interfaces are not supported.
* `nd_prefix_no_advertise` requires the SONiC FRR `no-advertise` patch.
  Switching a prefix to `no-advertise`
  stops including it in RAs but does not withdraw it from hosts: the router
  does not send a zero-lifetime PIO, so hosts keep the prefix until the
  valid lifetime they last received expires.
* A `VLAN_SUB_INTERFACE_ND_PREFIX` row requires the subinterface to exist in
  `VLAN_SUB_INTERFACE`.
* Runtime programming through `frrcfgd` requires the FRR management framework
  (`DEVICE_METADATA.localhost.frr_mgmt_framework_config` set to `true`).
  Without it, ND settings are applied from the zebra templates when the BGP
  container starts or reloads.

## Testing Requirements/Design

### System tests

`sonic-mgmt` `tests/ip/test_ipv6_nd.py` configures RA settings through `vtysh` on a routed Ethernet or PortChannel interface and checks the RAs captured on the PTF side: suppression, header fields, MTU and Advertisement Interval options, router lifetime 0, solicited RAs, and prefix defaults, flags, no-advertise, and removal.

## Future Work

* Global IPv6 ND configuration: today ND RA parameters can only be set per
  interface. A future revision will add device-wide ND settings in addition
  to the per-interface configuration described in this document.

## Open/Action items

* None.
