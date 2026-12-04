# OpenConfig support for interface router advertisement

# High Level Design Document
#### Rev 0.2

# Table of Contents
  * [List of Tables](#list-of-tables)
  * [Revision](#revision)
  * [About This Manual](#about-this-manual)
  * [Scope](#scope)
  * [Definition/Abbreviation](#definitionabbreviation)
  * [1 Feature Overview](#1-feature-overview)
    * [1.1 Requirements](#11-requirements)
      * [1.1.1 Functional Requirements](#111-functional-requirements)
      * [1.1.2 Configuration and Management Requirements](#112-configuration-and-management-requirements)
    * [1.2 Design Overview](#12-design-overview)
      * [1.2.1 Basic Approach](#121-basic-approach)
      * [1.2.2 Container](#122-container)
      * [1.2.3 Repository Changes](#123-repository-changes)
  * [2 Functionality](#2-functionality)
      * [2.1 Target Deployment Use Cases](#21-target-deployment-use-cases)
  * [3 Design](#3-design)
    * [3.1 Overview](#31-overview)
      * [3.1.1 Mapping Details](#311-mapping-details)
      * [3.1.2 OpenConfig Extensions](#312-openconfig-extensions)
    * [3.2 DB Changes](#32-db-changes)
      * [3.2.1 CONFIG DB](#321-config-db)
      * [3.2.2 APPL_DB](#322-appl_db)
      * [3.2.3 STATE DB](#323-state-db)
      * [3.2.4 ASIC DB](#324-asic-db)
      * [3.2.5 COUNTER DB](#325-counter-db)
    * [3.3 User Interface](#33-user-interface)
      * [3.3.1 Data Models](#331-data-models)
      * [3.3.2 REST API Support](#332-rest-api-support)
      * [3.3.3 gNMI Support](#333-gnmi-support)
  * [4 Error Handling](#4-error-handling)
  * [5 Unit Test Cases](#5-unit-test-cases)
    * [5.1 Functional Test Cases](#51-functional-test-cases)
    * [5.2 Negative Test Cases](#52-negative-test-cases)
  * [6 References](#6-references)

# List of Tables
[Table 1: Abbreviations](#table-1-abbreviations)

[Table 2: Interface to SONiC Table Mapping](#table-2-interface-to-sonic-table-mapping)

[Table 3: Router Advertisement Mapping](#table-3-router-advertisement-mapping)

[Table 4: Advertised Prefix Mapping](#table-4-advertised-prefix-mapping)

[Table 5: OpenConfig Extension Leaves](#table-5-openconfig-extension-leaves)

# Revision
| Rev |     Date    |       Author          | Change Description                |
|:---:|:-----------:|:---------------------:|-----------------------------------|
| 0.1 | 01/05/2026  | Anukul Verma          | Initial version                   |
| 0.2 | 12/02/2026  | Anukul Verma          | Add support for Ethernet, PortChannel and VLAN sub-interfaces, the remaining router-advertisement and prefix leaves, and OpenConfig extension leaves |

# About this Manual
This document provides general information about the OpenConfig configuration of IPv6 Router Advertisement (RA) parameters on Ethernet, PortChannel, VLAN and sub-interfaces in SONiC, corresponding to the openconfig-if-ip.yang module. It describes how the OpenConfig router-advertisement model is translated to SONiC CONFIG_DB entries and FRR IPv6 Neighbor Discovery configuration over REST and gNMI.

Router advertisement is configured under:
/interfaces/interface/subinterfaces/subinterface/ipv6/router-advertisement
/interfaces/interface/routed-vlan/ipv6/router-advertisement

# Scope
- This document describes the high level design of IPv6 Router Advertisement configuration using OpenConfig models via REST and gNMI.
- This does not cover the SONiC KLISH CLI.
- Supported interfaces:
  - VLAN interfaces, through `routed-vlan`.
  - Ethernet and PortChannel interfaces, through `subinterfaces/subinterface[index=0]`.
  - Ethernet and PortChannel VLAN sub-interfaces, through `subinterfaces/subinterface[index=N]` (N = 1..4094).
- Router advertisement on other interface types (for example Loopback) is not supported.
- Supported attributes in OpenConfig YANG tree (+ openconfig-if-ip-extension):

```
module: openconfig-interfaces
  +--rw interfaces
     +--rw interface* [name]
        +--rw subinterfaces
        |  +--rw subinterface* [index]
        |     +--rw oc-ip:ipv6
        |        +--rw oc-ip:router-advertisement
        |           +--rw oc-ip:config
        |           |  +--rw oc-ip:enable?                               boolean
        |           |  +--rw oc-ip:interval?                             uint32
        |           |  +--rw oc-ip:lifetime?                             uint32
        |           |  +--rw oc-ip:managed?                              boolean
        |           |  +--rw oc-ip:other-config?                         boolean
        |           |  +--rw oc-ip:reachable-time?                       uint32
        |           |  +--rw oc-ip:router-preference?                    enumeration
        |           |  +--rw oc-if-ip-ext:hop-limit?                     uint8
        |           |  +--rw oc-if-ip-ext:retransmit-time?               uint32
        |           |  +--rw oc-if-ip-ext:mtu?                           uint32
        |           |  +--rw oc-if-ip-ext:advertisement-interval-option? boolean
        |           |  +--rw oc-if-ip-ext:fast-retransmit?               boolean
        |           +--ro oc-ip:state
        |           |  +--ro oc-ip:enable?                               boolean
        |           |  +--ro oc-ip:interval?                             uint32
        |           |  +--ro oc-ip:lifetime?                             uint32
        |           |  +--ro oc-ip:managed?                              boolean
        |           |  +--ro oc-ip:other-config?                         boolean
        |           |  +--ro oc-ip:reachable-time?                       uint32
        |           |  +--ro oc-ip:router-preference?                    enumeration
        |           |  +--ro oc-if-ip-ext:hop-limit?                     uint8
        |           |  +--ro oc-if-ip-ext:retransmit-time?               uint32
        |           |  +--ro oc-if-ip-ext:mtu?                           uint32
        |           |  +--ro oc-if-ip-ext:advertisement-interval-option? boolean
        |           |  +--ro oc-if-ip-ext:fast-retransmit?               boolean
        |           +--rw oc-ip:prefixes
        |              +--rw oc-ip:prefix* [prefix]
        |                 +--rw oc-ip:prefix    -> ../config/prefix
        |                 +--rw oc-ip:config
        |                 |  +--rw oc-ip:prefix?                         oc-inet:ipv6-prefix
        |                 |  +--rw oc-ip:valid-lifetime?                 uint32
        |                 |  +--rw oc-ip:preferred-lifetime?             uint32
        |                 |  +--rw oc-ip:disable-advertisement?          boolean
        |                 |  +--rw oc-ip:disable-autoconfiguration?      boolean
        |                 |  +--rw oc-ip:enable-onlink?                  boolean
        |                 |  +--rw oc-if-ip-ext:router-address?          boolean
        |                 +--ro oc-ip:state
        |                    +--ro oc-ip:prefix?                         oc-inet:ipv6-prefix
        |                    +--ro oc-ip:valid-lifetime?                 uint32
        |                    +--ro oc-ip:preferred-lifetime?             uint32
        |                    +--ro oc-ip:disable-advertisement?          boolean
        |                    +--ro oc-ip:disable-autoconfiguration?      boolean
        |                    +--ro oc-ip:enable-onlink?                  boolean
        |                    +--ro oc-if-ip-ext:router-address?          boolean
        +--rw oc-vlan:routed-vlan
           +--rw oc-ip:ipv6
              +--rw oc-ip:router-advertisement
                 (same config, state and prefixes subtree as subinterface)
```

Extension leaves are documented in [Section 3.1.2 OpenConfig Extensions](#312-openconfig-extensions).

# Definition/Abbreviation
### Table 1: Abbreviations
| **Term**                 | **Definition**                         |
|--------------------------|-------------------------------------|
| YANG                     | Yet Another Next Generation: modular language representing data structures in an XML tree format        |
| REST | REpresentative State Transfer |
| gNMI                     | gRPC Network Management Interface: used to retrieve or manipulate the state of a device via telemetry or configuration data         |
| IPv6                     | Internet Protocol version 6   |
| RA                       | Router Advertisement   |
| ND                       | Neighbor Discovery   |
| UMF                      | Unified Management Framework   |

# 1 Feature Overview
## 1.1 Requirements
### 1.1.1 Functional Requirements
1. Provide support for OpenConfig YANG models for IPv6 Router Advertisement configuration.
2. Configure/Set, GET, Delete and Subscribe IPv6 Router Advertisement parameters on Ethernet, PortChannel, VLAN and sub-interfaces.
3. Support enabling and suppressing router advertisements, the M and O flags, RA interval, router lifetime, reachable time, router preference and additional RA options.
4. Support configuration of advertised prefixes with lifetimes and prefix flags.
5. Map the OpenConfig router-advertisement model to the SONiC interface tables and their ND prefix tables.

### 1.1.2 Configuration and Management Requirements
The IPv6 Router Advertisement configurations can be done via REST and gNMI. The implementation returns an error if a configuration is not allowed.

## 1.2 Design Overview
### 1.2.1 Basic Approach
SONiC already supports IPv6 Router Advertisement configuration via FRR. This feature adds support for OpenConfig based YANG models using a transformer based implementation in the Management Framework.

The implementation provides mapping between:
- OpenConfig router-advertisement config parameters → SONiC interface table fields (`INTERFACE`, `PORTCHANNEL_INTERFACE`, `VLAN_INTERFACE`, `VLAN_SUB_INTERFACE`)
- OpenConfig router-advertisement prefix parameters → SONiC ND prefix tables (`INTERFACE_ND_PREFIX`, `PORTCHANNEL_INTERFACE_ND_PREFIX`, `VLAN_INTERFACE_ND_PREFIX`, `VLAN_SUB_INTERFACE_ND_PREFIX`)

The FRR configuration is managed through the Unified FRR Management Interface framework. For details on the configuration sequence and FRR integration, refer to the [SONiC Unified FRR Management Interface Design - Configuration Sequence](https://github.com/sonic-net/SONiC/blob/master/doc/mgmt/SONiC_Design_Doc_Unified_FRR_Mgmt_Interface.md#41-configuration-sequence).

### 1.2.2 Container
The code changes for this feature are part of *mgmt-framework* container which includes the REST server and *gnmi* container for gNMI support in *sonic-mgmt-common* repository.

### 1.2.3 Repository Changes
Changes are also made in **sonic-buildimage** repository:
1. **sonic-yang-models**:
   - `sonic-vlan.yang`: router advertisement fields in `VLAN_INTERFACE` and the `VLAN_INTERFACE_ND_PREFIX` table.
   - `sonic-interface.yang`, `sonic-portchannel.yang` and `sonic-vlan-sub-interface.yang`: router advertisement fields in `INTERFACE`, `PORTCHANNEL_INTERFACE` and `VLAN_SUB_INTERFACE`, and the `INTERFACE_ND_PREFIX`, `PORTCHANNEL_INTERFACE_ND_PREFIX` and `VLAN_SUB_INTERFACE_ND_PREFIX` tables.
2. **sonic-frr-mgmt-framework**: frrcfgd subscribes to the interface and ND prefix tables in CONFIG_DB and configures the corresponding FRR IPv6 Neighbor Discovery commands.

In **sonic-mgmt-common**, openconfig-if-ip.yang is updated to the upstream OpenConfig revision 3.12.0, which adds `reachable-time` and `router-preference`.

# 2 Functionality
## 2.1 Target Deployment Use Cases
1. REST client through which the user can perform PATCH, DELETE, POST, PUT, and GET operations on IPv6 Router Advertisement configuration paths.
2. gNMI client with support for capabilities, get, set, and subscribe operations based on the supported YANG models.

# 3 Design
## 3.1 Overview
This HLD design is in line with the [Management Framework HLD](https://github.com/sonic-net/SONiC/blob/master/doc/mgmt/Management%20Framework.md).

The OpenConfig router-advertisement model is translated to CONFIG_DB by the transformer in sonic-mgmt-common. frrcfgd applies the CONFIG_DB fields to FRR. DELETE, PUT, POST and PATCH follow standard UMF behavior.

### 3.1.1 Mapping Details

#### Table 2: Interface to SONiC Table Mapping

| OpenConfig anchor | Interface | Config table | Prefix table |
|-------------------|-----------|--------------|--------------|
| `routed-vlan` | VlanX | VLAN_INTERFACE | VLAN_INTERFACE_ND_PREFIX |
| `subinterfaces/subinterface[index=0]` | EthernetX | INTERFACE | INTERFACE_ND_PREFIX |
| `subinterfaces/subinterface[index=0]` | PortChannelX | PORTCHANNEL_INTERFACE | PORTCHANNEL_INTERFACE_ND_PREFIX |
| `subinterfaces/subinterface[index=N]` | EthernetX.N, PortChannelX.N | VLAN_SUB_INTERFACE | VLAN_SUB_INTERFACE_ND_PREFIX |

The config table key is the interface name (for example `Vlan100`, `Ethernet28`, `Ethernet28.310`). The prefix table key is `<interface>|<ipv6-prefix>`, for example `Vlan100|2001:db8::/64`.

#### Table 3: Router Advertisement Mapping

Path: `.../ipv6/router-advertisement/config/<leaf>`. State leaves return the same CONFIG_DB fields.

| OpenConfig leaf | Extension | Table:Field | SONiC Default | FRR Command | Notes |
|-----------------|-----------|-------------|---------------|-------------|-------|
| enable | | `<config table>`:nd_suppress_ra | true (router advertisements not sent) | `ipv6 nd suppress-ra` | Inverted: `enable=true` is stored as `nd_suppress_ra=false`. DELETE of the leaf writes the OpenConfig default, `nd_suppress_ra=false` |
| managed | | `<config table>`:nd_managed_config_flag | None (M-bit not set) | `ipv6 nd managed-config-flag` | DELETE of the leaf writes the OpenConfig default, `false` |
| other-config | | `<config table>`:nd_other_config_flag | None (O-bit not set) | `ipv6 nd other-config-flag` | DELETE of the leaf writes the OpenConfig default, `false` |
| interval | | `<config table>`:nd_ra_interval | None (FRR uses 600 seconds) | `ipv6 nd ra-interval <seconds>` | Seconds. SET also removes `nd_ra_interval_msec`. When only `nd_ra_interval_msec` is configured, GET returns it in seconds if it is a whole number of seconds |
| lifetime | | `<config table>`:nd_ra_lifetime | None | `ipv6 nd ra-lifetime <seconds>` | Must be 0 or not less than the RA interval |
| reachable-time | | `<config table>`:nd_reachable_time | None (unspecified) | `ipv6 nd reachable-time <ms>` | Milliseconds. Value 0 means unspecified and removes the field |
| router-preference | | `<config table>`:nd_router_preference | None (FRR uses medium) | `ipv6 nd router-preference <high\|medium\|low>` | HIGH, MEDIUM, LOW are stored as high, medium, low. DELETE of the leaf removes the field |
| hop-limit | Yes | `<config table>`:nd_ra_hop_limit | None | `ipv6 nd ra-hop-limit <value>` | 0 means unspecified |
| retransmit-time | Yes | `<config table>`:nd_ra_retrans_interval | None | `ipv6 nd ra-retrans-interval <ms>` | Milliseconds |
| mtu | Yes | `<config table>`:nd_mtu | None (MTU option not sent) | `ipv6 nd mtu <octets>` | Advertised MTU only; does not change the interface MTU |
| advertisement-interval-option | Yes | `<config table>`:nd_adv_interval_option | None | `ipv6 nd adv-interval-option` | |
| fast-retransmit | Yes | `<config table>`:nd_ra_fast_retrans | None (FRR enables it) | `ipv6 nd ra-fast-retrans` | |

#### Table 4: Advertised Prefix Mapping

Path: `.../ipv6/router-advertisement/prefixes/prefix[prefix=<prefix>]/config/<leaf>`. FRR applies all prefix fields as one `ipv6 nd prefix <prefix> ...` command.

| OpenConfig leaf | Extension | Table:Field | SONiC Default | FRR Command | Notes |
|-----------------|-----------|-------------|---------------|-------------|-------|
| prefix | | `<prefix table>`:`<key>` | — | `ipv6 nd prefix <prefix>` | A prefix entry with only its key is valid and advertises the prefix with FRR defaults |
| valid-lifetime | | `<prefix table>`:nd_prefix_valid_lifetime | None | `ipv6 nd prefix <prefix> <valid> <preferred>` | Seconds |
| preferred-lifetime | | `<prefix table>`:nd_prefix_preferred_lifetime | None | `ipv6 nd prefix <prefix> <valid> <preferred>` | Seconds. Requires `valid-lifetime` and must not exceed it |
| disable-advertisement | | `<prefix table>`:nd_prefix_no_advertise | None | `ipv6 nd prefix <prefix> no-advertise` | Cannot be combined with the other prefix options |
| disable-autoconfiguration | | `<prefix table>`:disable_autoconfiguration | None (autoconfiguration enabled) | `ipv6 nd prefix <prefix> no-autoconfig` | Optional |
| enable-onlink | | `<prefix table>`:nd_prefix_off_link | None (on-link) | `ipv6 nd prefix <prefix> off-link` | Inverted: `enable-onlink=false` is stored as `nd_prefix_off_link=true` |
| router-address | Yes | `<prefix table>`:nd_prefix_router_address | None | `ipv6 nd prefix <prefix> router-address` | |

**Notes:**
- GET follows explicit mode: only values present in CONFIG_DB are returned, including values explicitly configured to their default. A leaf missing from the GET response is not configured, and the SONiC default in Table 3 and Table 4 applies. For example, on an interface without router-advertisement configuration, a response without `enable` means router advertisements are suppressed.
- A SET of router-advertisement configuration also writes the OpenConfig defaults of the leaves the request does not set: `enable` (true), `managed` (false), `other-config` (false) and `router-preference` (MEDIUM). Configuring any router-advertisement leaf therefore enables router advertisements, unless the request also sets `enable=false`.
- Setting a boolean field to `false` applies the `no` form of the FRR command. DELETE of `enable`, `managed` or `other-config` writes the OpenConfig default. DELETE of any other leaf removes the field, and the SONiC default applies.
- DELETE of the router-advertisement `config` container removes all router advertisement fields, so the SONiC defaults apply, including `ipv6 nd suppress-ra`. Advertised prefixes are kept.
- PUT of the router-advertisement `config` container removes the router advertisement fields the payload omits, and writes the OpenConfig defaults again for omitted `enable`, `managed`, `other-config` and `router-preference`.
- `managed` and `other-config` are stored while router advertisements are suppressed, and are advertised once router advertisements are enabled.
- The deprecated `suppress` leaf and the OpenConfig `mode`, `dns-servers` and `counters` nodes are not supported.

### 3.1.2 OpenConfig Extensions

Module: `openconfig-if-ip-extension` (prefix `oc-if-ip-ext`, version 0.2.0)

The extension leaves augment the router-advertisement `config` and `state` containers, and the prefix `config` and `state` containers, under both `subinterfaces/subinterface/ipv6` and `routed-vlan/ipv6`. They cover RA options that FRR supports and that are not present in openconfig-if-ip.

#### Table 5: OpenConfig Extension Leaves

| Leaf | Container | Data type | Description |
|------|-----------|-----------|-------------|
| hop-limit | router-advertisement | uint8 | Current hop limit advertised in RAs; 0 means unspecified |
| retransmit-time | router-advertisement | uint32 (units: milliseconds) | Neighbor solicitation retransmit timer advertised in RAs |
| mtu | router-advertisement | uint32 (range: 1..65535, units: octets) | MTU value sent in the RA MTU option |
| advertisement-interval-option | router-advertisement | boolean | Include the Advertisement Interval option in RAs |
| fast-retransmit | router-advertisement | boolean | Fast retransmission of RAs |
| router-address | prefix | boolean | Set the Router Address flag for the prefix |

The CONFIG_DB mapping of the extension leaves is listed in [Table 3](#table-3-router-advertisement-mapping) and [Table 4](#table-4-advertised-prefix-mapping).

## 3.2 DB Changes

### 3.2.1 CONFIG DB

The router advertisement fields are part of the interface tables, and advertised prefixes are stored in the ND prefix tables. The schema is the same for all four table pairs in [Table 2](#table-2-interface-to-sonic-table-mapping).

**SONiC YANG Schema (VLAN_INTERFACE and VLAN_INTERFACE_ND_PREFIX):**

```yang
module: sonic-vlan
  +--rw sonic-vlan
     +--rw VLAN_INTERFACE
     |  +--rw VLAN_INTERFACE_LIST* [name]
     |     +--rw name                      -> /sonic-vlan/VLAN/VLAN_LIST/name
     |     +--rw nd_suppress_ra?           boolean
     |     +--rw nd_managed_config_flag?   boolean
     |     +--rw nd_other_config_flag?     boolean
     |     +--rw nd_ra_interval?           uint32
     |     +--rw nd_ra_interval_msec?      uint32
     |     +--rw nd_ra_lifetime?           uint32
     |     +--rw nd_reachable_time?        uint32
     |     +--rw nd_router_preference?     enumeration
     |     +--rw nd_ra_hop_limit?          uint8
     |     +--rw nd_ra_retrans_interval?   uint32
     |     +--rw nd_mtu?                   uint32
     |     +--rw nd_adv_interval_option?   boolean
     |     +--rw nd_ra_fast_retrans?       boolean
     +--rw VLAN_INTERFACE_ND_PREFIX
        +--rw VLAN_INTERFACE_ND_PREFIX_LIST* [name ip-prefix]
           +--rw name                            -> /sonic-vlan/VLAN/VLAN_LIST/name
           +--rw ip-prefix                       inet:ipv6-prefix
           +--rw nd_prefix_no_advertise?         boolean
           +--rw nd_prefix_valid_lifetime?       uint32
           +--rw nd_prefix_preferred_lifetime?   uint32
           +--rw nd_prefix_router_address?       boolean
           +--rw nd_prefix_off_link?             boolean
           +--rw disable_autoconfiguration?      boolean
```

**Notes:**
- `nd_ra_interval` and `nd_ra_interval_msec` are mutually exclusive. `nd_ra_interval_msec` is not configurable through OpenConfig; it can be set through the SONiC CLI.
- The interface row does not depend on the ND prefix entries. RA fields can be configured on an interface without an IP address, and they remain when the last IP address is removed.
- ND prefix entries depend on the interface row, so the interface (or VLAN) cannot be deleted while ND prefix entries exist.
- PUT of the `ipv6`, `subinterface` or `interface` container replaces the advertised prefixes of that interface: prefixes omitted from the payload are removed. A PUT of a single prefix with only its key removes that prefix's other fields.
- DELETE of the `ipv6` container removes the router advertisement fields and the advertised prefixes of that interface. The interface row and its other fields (for example `admin_status` and `vlan` of a sub-interface) are kept.
- A request on the `subinterfaces/subinterface` list without an index changes only the requested interface and its sub-interfaces. Interfaces whose names start with the same string (for example Ethernet280 for Ethernet28) are not changed.

**CONFIG_DB Examples:**

**VLAN_INTERFACE Table:**
```
VLAN_INTERFACE|Vlan100
  "nd_suppress_ra": "false"
  "nd_managed_config_flag": "true"
  "nd_other_config_flag": "false"
  "nd_ra_interval": "300"
  "nd_router_preference": "high"
```

**VLAN_INTERFACE_ND_PREFIX Table:**
```
VLAN_INTERFACE_ND_PREFIX|Vlan100|2001:db8::/64
  "disable_autoconfiguration": "true"
```

**VLAN_SUB_INTERFACE Table:**
```
VLAN_SUB_INTERFACE|Ethernet28.310
  "admin_status": "up"
  "vlan": "310"
  "nd_suppress_ra": "false"
  "nd_ra_hop_limit": "64"
  "nd_mtu": "1500"
```

### 3.2.2 APPL_DB
There are no changes to APPL_DB schema definition for this feature.

### 3.2.3 STATE DB
There are no changes to STATE DB schema definition for this feature.

### 3.2.4 ASIC DB
There are no changes to ASIC DB schema definition.

### 3.2.5 COUNTER DB
There are no changes to COUNTER DB schema definition.

## 3.3 User Interface
### 3.3.1 Data Models
The implementation uses standard OpenConfig YANG models:
- **openconfig-interfaces.yang**: Main interface model
- **openconfig-if-ip.yang**: IPv6 and router-advertisement definitions (revision 3.12.0)
- **openconfig-vlan.yang**: VLAN interface (routed-vlan) augmentation
- **openconfig-if-ip-extension.yang**: Additional router advertisement and prefix leaves

Annotations are defined in:
- **openconfig-interfaces-annot.yang**: Field and table mapping annotations

### 3.3.2 REST API Support

#### 3.3.2.1 GET
Supported at container, list and leaf level. GET returns only configured values.

**Example: GET router-advertisement config on a VLAN**
```bash
curl -X GET -k "https://<device>/restconf/data/openconfig-interfaces:interfaces/interface=Vlan100/routed-vlan/ipv6/router-advertisement/config" -H "accept: application/yang-data+json"
```

Response:
```json
{
  "openconfig-if-ip:config": {
    "enable": true,
    "managed": true,
    "other-config": false,
    "router-preference": "MEDIUM"
  }
}
```

#### 3.3.2.2 POST
Used to create new configuration. Supported at container and leaf levels.

**Example: POST a new prefix on a VLAN**
```bash
curl -X POST -k "https://<device>/restconf/data/openconfig-interfaces:interfaces/interface=Vlan100/routed-vlan/ipv6/router-advertisement/prefixes" \
  -H "accept: */*" \
  -H "Content-Type: application/yang-data+json" \
  -d '{
    "prefix": [
      {
        "prefix": "2001:db8::/64",
        "config": {
          "prefix": "2001:db8::/64",
          "valid-lifetime": 2592000,
          "preferred-lifetime": 604800,
          "disable-autoconfiguration": true
        }
      }
    ]
  }'
```

**Example: POST router-advertisement config on an Ethernet VLAN sub-interface**
```bash
curl -X POST -k "https://<device>/restconf/data/openconfig-interfaces:interfaces/interface=Ethernet28/subinterfaces/subinterface=310/ipv6/router-advertisement/config" \
  -H "accept: */*" \
  -H "Content-Type: application/yang-data+json" \
  -d '{
    "enable": true,
    "interval": 300,
    "lifetime": 900,
    "reachable-time": 30000,
    "router-preference": "HIGH",
    "openconfig-if-ip-extension:hop-limit": 64,
    "openconfig-if-ip-extension:retransmit-time": 1000,
    "openconfig-if-ip-extension:mtu": 1500
  }'
```

#### 3.3.2.3 PUT
Used to replace entire configuration. Supported at container and leaf levels.

**Example: PUT router-advertisement config on an Ethernet interface**
```bash
curl -X PUT -k "https://<device>/restconf/data/openconfig-interfaces:interfaces/interface=Ethernet28/subinterfaces/subinterface=0/ipv6/router-advertisement/config" \
  -H "accept: */*" \
  -H "Content-Type: application/yang-data+json" \
  -d '{
    "config": {
      "enable": true,
      "managed": true,
      "other-config": true
    }
  }'
```

#### 3.3.2.4 PATCH
Used to modify specific fields without replacing entire configuration. Supported at all levels.

**Example: PATCH managed flag**
```bash
curl -X PATCH -k "https://<device>/restconf/data/openconfig-interfaces:interfaces/interface=Vlan100/routed-vlan/ipv6/router-advertisement/config/managed" \
  -H "accept: */*" \
  -H "Content-Type: application/yang-data+json" \
  -d '{"managed": false}'
```

**Example: PATCH an advertised prefix on a PortChannel**
```bash
curl -X PATCH -k "https://<device>/restconf/data/openconfig-interfaces:interfaces/interface=PortChannel31/subinterfaces/subinterface=0/ipv6/router-advertisement/prefixes/prefix=2001:db8:31::%2F64/config" \
  -H "accept: */*" \
  -H "Content-Type: application/yang-data+json" \
  -d '{
    "openconfig-if-ip:config": {
      "prefix": "2001:db8:31::/64",
      "enable-onlink": false,
      "openconfig-if-ip-extension:router-address": true
    }
  }'
```

This writes `PORTCHANNEL_INTERFACE_ND_PREFIX|PortChannel31|2001:db8:31::/64` with `nd_prefix_off_link=true` and `nd_prefix_router_address=true`, and FRR applies `ipv6 nd prefix 2001:db8:31::/64 router-address off-link`.

#### 3.3.2.5 DELETE
Supported at all levels.

**Example: DELETE specific prefix**
```bash
curl -X DELETE -k "https://<device>/restconf/data/openconfig-interfaces:interfaces/interface=Vlan100/routed-vlan/ipv6/router-advertisement/prefixes/prefix=2001:db8::%2F64" \
  -H "accept: */*"
```

**Note:** `disable-autoconfiguration` is optional. Deleting only this leaf keeps the prefix entry, and the prefix is advertised with autoconfiguration enabled.

### 3.3.3 gNMI Support

#### 3.3.3.1 GET

**Example: GET router-advertisement config**
```bash
gnmic -a <device>:<port> --insecure --target OC-YANG get \
  --path "/openconfig-interfaces:interfaces/interface[name=Vlan100]/routed-vlan/ipv6/router-advertisement/config"
```

Response:
```json
[
  {
    "source": "<device>:<port>",
    "timestamp": 1736064000000000000,
    "time": "2026-01-05T12:00:00Z",
    "updates": [
      {
        "Path": "openconfig-interfaces:interfaces/interface[name=Vlan100]/openconfig-vlan:routed-vlan/openconfig-if-ip:ipv6/router-advertisement/config",
        "values": {
          "openconfig-interfaces:interfaces/interface/openconfig-vlan:routed-vlan/openconfig-if-ip:ipv6/router-advertisement/config": {
            "openconfig-if-ip:config": {
              "enable": true,
              "managed": true,
              "other-config": false
            }
          }
        }
      }
    ]
  }
]
```

#### 3.3.3.2 SET

**Example: SET router-advertisement config on a PortChannel**
```bash
gnmic -a <device>:<port> --insecure --target OC-YANG set \
  --update-path "/openconfig-interfaces:interfaces/interface[name=PortChannel31]/subinterfaces/subinterface[index=0]/ipv6/router-advertisement/config" \
  --update-value '{
    "enable": true,
    "managed": true,
    "interval": 300,
    "router-preference": "HIGH"
  }'
```

Response:
```json
{
  "source": "<device>:<port>",
  "timestamp": 1736064000000000000,
  "time": "2026-01-05T12:00:00Z",
  "results": [
    {
      "operation": "UPDATE",
      "path": "openconfig-interfaces:interfaces/interface[name=PortChannel31]/subinterfaces/subinterface[index=0]/openconfig-if-ip:ipv6/router-advertisement/config"
    }
  ]
}
```

#### 3.3.3.3 DELETE

**Example: DELETE specific prefix**
```bash
gnmic -a <device>:<port> --insecure --target OC-YANG set \
  --delete "/openconfig-interfaces:interfaces/interface[name=Vlan100]/routed-vlan/ipv6/router-advertisement/prefixes/prefix[prefix=2001:db8::/64]"
```

Response:
```json
{
  "source": "<device>:<port>",
  "timestamp": 1736064000000000000,
  "time": "2026-01-05T12:00:00Z",
  "results": [
    {
      "operation": "DELETE",
      "path": "openconfig-interfaces:interfaces/interface[name=Vlan100]/openconfig-vlan:routed-vlan/openconfig-if-ip:ipv6/router-advertisement/prefixes/prefix[prefix=2001:db8::/64]"
    }
  ]
}
```

#### 3.3.3.4 SUBSCRIBE

gNMI ON_CHANGE subscription is supported for router-advertisement config, state and prefixes, including a prefix list subscription without a prefix key.

**Limitation:** a subscription to the router-advertisement `config` or `state` container does not report changes of `enable`, `interval`, `reachable-time` and `router-preference`, or of prefix `enable-onlink`. Subscribe to these leaves directly to receive their changes.

**Example: Subscribe to router-advertisement state on a VLAN**
```bash
gnmic -a <device>:<port> --insecure --target OC-YANG subscribe \
  --path "/openconfig-interfaces:interfaces/interface[name=Vlan100]/routed-vlan/ipv6/router-advertisement/state" \
  --mode stream
```

**Example: Subscribe to router-advertisement state on all sub-interfaces of an Ethernet interface**
```bash
gnmic -a <device>:<port> --insecure --target OC-YANG subscribe \
  --path "/openconfig-interfaces:interfaces/interface[name=Ethernet28]/subinterfaces/subinterface[index=*]/ipv6/router-advertisement/state" \
  --mode stream
```

Response:
```json
{
  "source": "<device>:<port>",
  "subscription-name": "default-1767604549",
  "timestamp": 1767604550005727146,
  "time": "2026-01-05T14:45:50.005727146+05:30",
  "prefix": "openconfig-interfaces:interfaces/interface[name=Vlan100]/openconfig-vlan:routed-vlan/openconfig-if-ip:ipv6/router-advertisement/state",
  "target": "OC-YANG",
  "updates": [
    {
      "Path": "managed",
      "values": {
        "managed": true
      }
    }
  ]
}
{
  "sync-response": true
}
```

# 4 Error Handling

The implementation handles various error scenarios and returns appropriate error responses:

- **Unsupported Interface Type**: Configuring router-advertisement on an interface type other than Ethernet, PortChannel, VLAN or their VLAN sub-interfaces (for example Loopback) returns an error. `routed-vlan` router-advertisement is accepted only on VLAN interfaces.
- **Interface Not Configured**: Configuring router-advertisement on a non-existent interface, VLAN or sub-interface returns an error.
- **Unsupported Leaf**: Configuring a leaf that is not in the Scope tree (for example `suppress`, `mode` or `dns-servers`) returns an error.
- **SONiC YANG Constraint Violation**: Values outside the SONiC YANG range, a router lifetime lower than the RA interval, `preferred-lifetime` greater than `valid-lifetime`, or `disable-advertisement` combined with other prefix options return an error.
- **Dependent Entry Present**: Deleting an interface or VLAN while ND prefix entries exist for it returns an error.
- **Invalid IPv6 Prefix Format**: Providing an invalid IPv6 prefix format returns an error indicating the prefix format is invalid.


# 5 Unit Test Cases

## 5.1 Functional Test Cases

**Router Advertisement Configuration (Ethernet, PortChannel, VLAN and sub-interfaces)**

- POST, PATCH, PUT, GET and DELETE of router-advertisement config
- `enable` stored inverted as `nd_suppress_ra`; DELETE of `enable` writes `nd_suppress_ra=false`
- A SET of one leaf (for example `reachable-time`) also writes the OpenConfig defaults of `enable`, `managed`, `other-config` and `router-preference`
- `interval` SET removes a CLI-configured `nd_ra_interval_msec`; GET of an interface with only `nd_ra_interval_msec`; DELETE of `interval` removes both fields
- `reachable-time` 0 removes the field; PUT without `reachable-time` removes a configured value
- `router-preference` HIGH, MEDIUM and LOW; DELETE of `router-preference` removes the field
- Extension leaves: hop-limit, retransmit-time, mtu, advertisement-interval-option, fast-retransmit
- DELETE of the router-advertisement config container removes all router advertisement fields and keeps the interface row, its IP addresses and its advertised prefixes
- PUT and DELETE on the subinterface list without an index change only the requested interface (Ethernet28, not Ethernet280)

**Prefix Configuration**

- POST prefix with lifetimes and flags, including `router-address`
- POST, PATCH and nested PATCH of a prefix with only its key
- PUT of a prefix with only its key removes the prefix's populated fields
- GET all prefixes and a specific prefix
- PATCH `disable-autoconfiguration` and `enable-onlink` for an existing prefix
- DELETE `disable-autoconfiguration` only; prefix entry is kept
- DELETE specific prefix
- Configure multiple prefixes on the same interface
- PUT prefix config to replace settings

**Lifecycle**

- Configure router-advertisement on an interface without an IP address
- Router-advertisement config remains after the last IP address is removed
- PUT of the `ipv6`, `interface`, keyed `subinterface` or unkeyed `subinterface` list container removes omitted advertised prefixes
- DELETE of the `ipv6` container removes the advertised prefixes and keeps the shared interface or sub-interface row

**Subscribe**

- ON_CHANGE subscription for config, state and prefixes
- ONCE and ON_CHANGE subscription for prefix state without a prefix key
- Subscription for a parent interface returns only that interface and its sub-interfaces (for example Ethernet28, not Ethernet280)

## 5.2 Negative Test Cases

- Configure router-advertisement on a non-existent interface
- Configure router-advertisement on a Loopback interface
- Configure `routed-vlan` router-advertisement on a non-VLAN interface
- Configure unsupported leaves (`suppress`, `mode`)
- Configure values outside the SONiC YANG range
- Configure a router lifetime lower than the RA interval
- Configure `preferred-lifetime` without or greater than `valid-lifetime`
- Configure `disable-advertisement` with other prefix options
- Delete an interface while ND prefix entries exist
- DELETE non-existing prefix
- POST prefix with invalid IPv6 prefix format
- POST duplicate prefix

# 6 References

1. [OpenConfig Interfaces YANG Model](https://github.com/openconfig/public/tree/master/release/models/interfaces)
2. [OpenConfig IP YANG Model](https://github.com/openconfig/public/blob/master/release/models/interfaces/openconfig-if-ip.yang)
3. [SONiC Management Framework HLD](https://github.com/sonic-net/SONiC/blob/master/doc/mgmt/Management%20Framework.md)
4. [RFC 4861 - Neighbor Discovery for IP version 6 (IPv6)](https://tools.ietf.org/html/rfc4861)
5. [RFC 4862 - IPv6 Stateless Address Autoconfiguration](https://tools.ietf.org/html/rfc4862)
6. [RFC 4191 - Default Router Preferences and More-Specific Routes](https://tools.ietf.org/html/rfc4191)
