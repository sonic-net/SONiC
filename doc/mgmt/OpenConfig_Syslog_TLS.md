# OpenConfig Model Support for SONiC Syslog TLS

# High Level Design Document
#### Rev 0.2

# Table of Contents
 * [List of Tables](#list-of-tables)
 * [Revision](#revision)
 * [About This Manual](#about-this-manual)
 * [Related Documents](#related-documents)
 * [Scope](#scope)
 * [Definition/Abbreviation](#definitionabbreviation)
 * [1 Feature Overview](#1-feature-overview)
 * [1.1 Requirements](#11-requirements)
 * [1.2 Design Overview](#12-design-overview)
 * [2 Functionality](#2-functionality)
 * [2.1 Dependencies](#21-dependencies)
 * [3 Design](#3-design)
 * [3.1 Overview](#31-overview)
 * [3.1.1 UMF Translation](#311-umf-translation)
 * [3.1.2 Mapping Rules and Exceptions](#312-mapping-rules-and-exceptions)
 * [3.1.3 Operational Transport Security](#313-operational-transport-security)
 * [3.2 DB Changes](#32-db-changes)
 * [4 OpenConfig to SONiC Mapping Table](#4-openconfig-to-sonic-mapping-table)
 * [4.1 Supported Syslog TLS Leaves](#41-supported-syslog-tls-leaves)
 * [4.2 Global Source Interface](#42-global-source-interface)
 * [4.3 Existing Remote-Server Leaves](#43-existing-remote-server-leaves)
 * [4.4 Unsupported](#44-unsupported)
 * [5 User Interface](#5-user-interface)
 * [5.1 Data Models](#51-data-models)
 * [5.2 REST API Support](#52-rest-api-support)
 * [5.3 gNMI Support](#53-gnmi-support)
 * [6 Error Handling](#6-error-handling)
 * [7 Unit Test Cases](#7-unit-test-cases)

# List of Tables
[Table 1: Abbreviations](#table-1-abbreviations)

OpenConfig to SONiC mapping tables: [Section 4](#4-openconfig-to-sonic-mapping-table)

# Revision
| Rev | Date | Author | Change Description |
|:---:|:-----------:|:---------------------------:|-----------------------------------|
| 0.1 | 11/16/2026 | Malavika Unnikrishnan | Initial UMF mapping for OpenConfig syslog TLS |
| 0.2 | 12/17/2026 | Malavika Unnikrishnan | Match the implementation: `transport-security` true writes `protocol=tls` and needs a profile and permitted peers; add `tls-permitted-peers` and the global `source-interface`; port, disable and DELETE rules; STATE_DB failure reasons; native profile ID rules |

# About this Manual
This document is the UMF increment to [OpenConfig_System.md](OpenConfig_System.md) logging. It maps OpenConfig syslog TLS leaves on a remote server onto CONFIG_DB / STATE_DB `SYSLOG_SERVER`, and the global logging `source-interface` onto `SYSLOG_CONFIG|GLOBAL`.

Certificate delivery, the rsyslog renderer, and CLI are described only as far as the mapping depends on them ([Section 2.1](#21-dependencies)).

OpenConfig xpath root:

```
/openconfig-system:system/logging/remote-servers/remote-server[host=<host>]
```

# Related Documents
| Document | Description |
|----------|-------------|
| Management Framework.md | UMF architecture |
| OpenConfig_System.md | Existing OpenConfig system / logging mapping |
| [sonic-net/SONiC#2663](https://github.com/sonic-net/SONiC/pull/2663) | OpenConfig syslog HLD; source of the merged-row TLS rules |
| [sonic-net/SONiC#2600](https://github.com/sonic-net/SONiC/pull/2600) | rsyslog over TLS HLD (native `SYSLOG_SERVER` TLS fields, profile delivery) |
| [sonic-net/sonic-mgmt-common#296](https://github.com/sonic-net/sonic-mgmt-common/pull/296) | Community OpenConfig `/system/logging` transformer (`applySyslogTlsSemantics`) |

# Scope
- **In scope:** REST and gNMI Get, Set, Delete, and Subscribe for `transport-security`, `tls-profile-id`, `tls-permitted-peers`, operational `pins-oper-transport-security` on a remote-server list entry, and the global logging `source-interface`.
- **Also in scope:** how TLS changes the existing `remote-port` default, a TLS disable, and DELETE of the remote-server `config` container.
- **Out of scope:** host, VRF and selector mapping already in OpenConfig_System.md; gNSI Certz profile installation; the native rsyslog renderer; CLI.
- Attributes added to the OpenConfig logging tree:

```
module: openconfig-system
  +--rw system
     +--rw logging
        +--rw oc-sys-ext:config
        |  +--rw oc-sys-ext:source-interface?      string
        +--ro oc-sys-ext:state
        |  +--ro oc-sys-ext:source-interface?      string
        +--rw remote-servers
           +--rw remote-server* [host]
              +--rw config
              |  +--rw transport-security?             boolean
              |  +--rw tls-profile-id?                 string
              |  +--rw oc-sys-ext:tls-permitted-peers?   string
              +--ro state
                 +--ro transport-security?             boolean
                 +--ro tls-profile-id?                 string
                 +--ro oc-sys-ext:tls-permitted-peers?   string
                 +--ro google-pins-system:pins-oper-transport-security?   enumeration
```

`transport-security` and `tls-profile-id` are the public `openconfig-system-logging` leaves (revision 2024-08-20). `tls-permitted-peers` and `source-interface` have no public OpenConfig leaf; they are SONiC extensions in `openconfig-system-ext`, as in [sonic-net/SONiC#2663](https://github.com/sonic-net/SONiC/pull/2663).

# Definition/Abbreviation
### Table 1: Abbreviations
| **Term** | **Definition** |
|----------|----------------|
| UMF | Unified Management Framework (translib + transformers) |
| gNMI | gRPC Network Management Interface |
| gNSI Certz | gRPC Network Security Interface certificate management service |
| CVL | Config Validation Library (native YANG validation in UMF) |

# 1 Feature Overview
## 1.1 Requirements
1. `transport-security` true turns on TLS for the remote server. It writes `SYSLOG_SERVER.transport_security=true` and `protocol=tls`.
2. TLS needs both a `tls-profile-id` and `tls-permitted-peers`, either in the same request or already stored on the server. Otherwise the request is rejected and the row is unchanged.
3. The permitted peer is never derived from the server host. For IPv4 or IPv6 collectors the client supplies a name matching the collector certificate.
4. `tls-profile-id` and `tls-permitted-peers` are accepted only while TLS is on, in the same request or in the stored row.
5. `transport-security` false, or DELETE of the leaf, turns TLS off: it clears `protocol=tls`, the profile and the peers, and moves a server on port 6514 back to 514. A native `tcp` or `udp` protocol is kept.
6. `port` is written only when the client sends `remote-port`. A TLS server without one uses the renderer's TLS port 6514. Non-TLS servers keep the OpenConfig default 514.
7. Report the applied outcome on `google-pins-system:pins-oper-transport-security` from STATE_DB.
8. Map the global logging `source-interface` to `SYSLOG_CONFIG|GLOBAL.source_interface`.

## 1.2 Design Overview
Field transformers and a post-transformer on the existing `SYSLOG_SERVER` remote-server list. No new Redis table. Code is in `sonic-mgmt-common`: `xfmr_system_logging_tls.go`, annotations in `openconfig-system-annotation.json`, and the YANG listed in [Section 5.1](#51-data-models).

# 2 Functionality
A controller enables TLS on a remote syslog server by sending `transport-security` true together with a Certz profile ID and the permitted peer names. GET of `transport-security` returns what was requested. GET of `pins-oper-transport-security` returns whether rsyslog actually applied TLS, and if not, the closest reason.

## 2.1 Dependencies
The mapping writes intent only. These native pieces act on it:

| Piece | Role |
|-------|------|
| `sonic-syslog.yang` (`SYSLOG_SERVER`) | Validates the row through CVL. `transport_security` true cannot be combined with `protocol` `tcp` or `udp`. `protocol=tls` needs `tls_profile_id` and `tls_permitted_peers`. `tls_profile_id` is 1 to 64 characters from `A-Z a-z 0-9 . _ -`, must not start with `.`, and must not be `gnxi`. |
| gNSI Certz | Installs the named profile. The gNMI server sends the trust bundle, certificate and key over D-Bus to the host `ssl_profile` module, which writes `/etc/sonic/ssl-certs/<tls_profile_id>/` and restarts `rsyslog-config` when a syslog server uses the profile. A profile can also be placed in that directory manually. The gNMI listener identity `gnxi` cannot be used for syslog. |
| `rsyslog-config` | Renders rsyslog with the `gtls` driver and `x509/name` peer authentication, then writes the outcome to STATE_DB `SYSLOG_SERVER` ([Section 3.1.3](#313-operational-transport-security)). |

# 3 Design
## 3.1 Overview
Same UMF path as other `openconfig-system` logging leaves.

### 3.1.1 UMF Translation
| Artifact | Role |
|----------|------|
| `openconfig-system-annotation.json` | Field bindings on remote-server config/state and logging config/state |
| `openconfig-system-logging.yang` | `transport-security`, `tls-profile-id` (public 2024-08-20 revision) |
| `openconfig-system-ext.yang` | `tls-permitted-peers`, global logging `config`/`state` `source-interface` |
| `google-pins-system.yang` | `pins-oper-transport-security` state leaf |
| `xfmr_system_logging_tls.go` | YangToDb / DbToYang for the TLS leaves and the oper leaf; post-transformer for the merged-row rules, port handling, disable, and config DELETE |

### 3.1.2 Mapping Rules and Exceptions
| Rule | Detail |
|------|--------|
| Enable | `transport-security` true writes `transport_security=true` and `protocol=tls`. The merged row (request plus stored fields) must have `tls_profile_id` and `tls_permitted_peers`. A leaf PATCH and a leaf PUT get the same check. A replace (PUT of the server or its `config`) has no stored row to merge with, so it must send both. |
| Permitted peers | Comma-separated names; spaces around entries are trimmed, and an empty entry is rejected. A `*.` wildcard prefix is allowed. Never derived from the host. |
| Profile and peers without TLS | `tls-profile-id` or `tls-permitted-peers` is rejected unless TLS is on in the same request or in the stored row. |
| Disable | `transport-security` false or DELETE of the leaf deletes `protocol` (when `tls`), `tls_profile_id` and `tls_permitted_peers` in one operation, and resets port 6514 to 514. A native `tcp` or `udp` protocol stays. |
| Replace that disables | A PUT of the server or an ancestor that turns TLS off keeps native-only fields (for example a `tcp` protocol) and drops `severity` unless the request sends selectors. A PUT of only `config` keeps the sibling selectors. |
| Port | `port` is written only when `remote-port` is sent. The OpenConfig default 514 is not written for a TLS server. A `config` PUT without `remote-port` on a TLS server removes a stored port. An explicit port, including 514, is written as given. |
| Delete profile or peers | Rejected while TLS is on; disable TLS first. |
| Config container DELETE | DELETE of `remote-server[host]/config` removes the whole `SYSLOG_SERVER|<host>` row. |
| GET of intent | `true` when `protocol=tls`; otherwise the `transport_security` flag when set; otherwise absent. `protocol=udp` alone is not reported as `false`. |
| Profiles | `tls-profile-id` names a gNSI Certz profile. UMF stores the name; it does not install certificates. |

### 3.1.3 Operational Transport Security
`rsyslog-config` writes these STATE_DB `SYSLOG_SERVER|<host>` fields after each render: `transport_security` (requested), `applied_transport_security`, `failure_reason`, and the effective `port`.

`failure_reason` values:

| Value | Meaning |
|-------|---------|
| `NONE` | TLS not requested, or applied |
| `NO_PROFILE` | TLS requested without `tls_profile_id` |
| `NO_PERMITTED_PEERS` | TLS requested without `tls_permitted_peers` |
| `NO_CERTIFICATE` | `/etc/sonic/ssl-certs/<tls_profile_id>/` has no `ca-bundle.pem`, or has only one of `cert.pem` and `key.pem` |
| `RSYSLOG_APPLY_FAILED` | The profile is usable but rsyslog did not come up with the new configuration |

`pins-oper-transport-security` is Google's enumeration and cannot be extended, so the native reasons map onto its closest value:

| STATE_DB | `pins-oper-transport-security` |
|----------|-------------------------------|
| No row, or no `transport_security` | leaf omitted |
| `transport_security` false | `NONE` |
| `applied_transport_security` true | `ENABLED` |
| Requested, `failure_reason` empty or `NONE` | `NONE` |
| `failure_reason` `NO_CERTIFICATE`, `NO_PROFILE`, `NO_PERMITTED_PEERS` | `NO_CERTIFICATE` |
| `failure_reason` `RSYSLOG_APPLY_FAILED` or any other value | `INVALID_CERTIFICATE` |

## 3.2 DB Changes
No new tables.
- CONFIG_DB `SYSLOG_SERVER`: UMF reads and writes `transport_security`, `protocol`, `tls_profile_id`, `tls_permitted_peers`, and `port`.
- CONFIG_DB `SYSLOG_CONFIG|GLOBAL`: UMF reads and writes `source_interface`. The logging `config` and `messages/config` containers do not own the table, so deleting one field keeps the others.
- STATE_DB `SYSLOG_SERVER`: UMF reads `transport_security`, `applied_transport_security` and `failure_reason`.

# 4 OpenConfig to SONiC Mapping Table

## 4.1 Supported Syslog TLS Leaves

| OpenConfig YANG Node | Extension | DB Name | Table:Field | Notes |
|----------------------|-----------|---------|-------------|-------|
| `/openconfig-system:system/logging/remote-servers/remote-server[host=<host>]/config/transport-security` | | CONFIG_DB | `SYSLOG_SERVER.transport_security`, `SYSLOG_SERVER.protocol` | `sys_logging_transport_security_xfmr`; rules in [3.1.2](#312-mapping-rules-and-exceptions) |
| `/openconfig-system:system/logging/remote-servers/remote-server[host=<host>]/state/transport-security` | | CONFIG_DB | `SYSLOG_SERVER.transport_security`, `SYSLOG_SERVER.protocol` | same xfmr; `true` when `protocol=tls` |
| `/openconfig-system:system/logging/remote-servers/remote-server[host=<host>]/config/tls-profile-id` | | CONFIG_DB | `SYSLOG_SERVER.tls_profile_id` | `sys_logging_tls_profile_id_xfmr`; needs TLS on |
| `/openconfig-system:system/logging/remote-servers/remote-server[host=<host>]/state/tls-profile-id` | | CONFIG_DB | `SYSLOG_SERVER.tls_profile_id` | |
| `/openconfig-system:system/logging/remote-servers/remote-server[host=<host>]/config/openconfig-system-ext:tls-permitted-peers` | openconfig-system-ext | CONFIG_DB | `SYSLOG_SERVER.tls_permitted_peers` | `sys_logging_tls_permitted_peers_xfmr`; needs TLS on; entries trimmed |
| `/openconfig-system:system/logging/remote-servers/remote-server[host=<host>]/state/openconfig-system-ext:tls-permitted-peers` | openconfig-system-ext | CONFIG_DB | `SYSLOG_SERVER.tls_permitted_peers` | |
| `/openconfig-system:system/logging/remote-servers/remote-server[host=<host>]/state/google-pins-system:pins-oper-transport-security` | google-pins-system | STATE_DB | `SYSLOG_SERVER.applied_transport_security`, `failure_reason`, `transport_security` | `sys_logging_pins_oper_transport_security_xfmr`; [3.1.3](#313-operational-transport-security) |

## 4.2 Global Source Interface

| OpenConfig YANG Node | Extension | DB Name | Table:Field | Notes |
|----------------------|-----------|---------|-------------|-------|
| `/openconfig-system:system/logging/openconfig-system-ext:config/source-interface` | openconfig-system-ext | CONFIG_DB | `SYSLOG_CONFIG|GLOBAL.source_interface` | other `GLOBAL` fields are kept |
| `/openconfig-system:system/logging/openconfig-system-ext:state/source-interface` | openconfig-system-ext | CONFIG_DB | `SYSLOG_CONFIG|GLOBAL.source_interface` | |

## 4.3 Existing Remote-Server Leaves

Host, source-address, network-instance and selectors remain as in OpenConfig_System.md (`server_address`, `source`, `vrf`, facility/severity). `remote-port` maps to `port` as before, with the TLS default rule in [3.1.2](#312-mapping-rules-and-exceptions).

## 4.4 Unsupported
| Item | Result |
|------|--------|
| OpenConfig ssl-profile / a CONFIG_DB profile table | not modeled; profiles are gNSI Certz profiles named by `tls-profile-id` |
| Deriving permitted peers from the host | not done; `tls-permitted-peers` is required |
| `tls-profile-id` `gnxi` | rejected by the native YANG |

# 5 User Interface
## 5.1 Data Models
| Model | Source | Purpose |
|-------|--------|---------|
| openconfig-system-logging.yang | sonic-mgmt-common | `transport-security`, `tls-profile-id` |
| openconfig-system-ext.yang | sonic-mgmt-common | `tls-permitted-peers`, global `source-interface` |
| google-pins-system.yang | sonic-mgmt-common | `pins-oper-transport-security` |
| openconfig-system-annotation.json | sonic-mgmt-common | UMF bindings |
| sonic-syslog.yang | sonic-buildimage | native `SYSLOG_SERVER` validation |

## 5.2 REST API Support
Enable TLS in one request:

```
PATCH /restconf/data/openconfig-system:system/logging/remote-servers/remote-server=<host>/config
{
  "openconfig-system:config": {
    "transport-security": true,
    "tls-profile-id": "siem-east",
    "openconfig-system-ext:tls-permitted-peers": "collector.example.com"
  }
}
```

Result: `SYSLOG_SERVER|<host>` has `transport_security=true`, `protocol=tls`, `tls_profile_id=siem-east`, `tls_permitted_peers=collector.example.com`. With no `remote-port`, `port` is not written and rsyslog uses 6514.

Disable TLS:

```
PATCH /restconf/data/openconfig-system:system/logging/remote-servers/remote-server=<host>/config/transport-security
{"openconfig-system:transport-security": false}
```

Result: `transport_security=false`; `protocol`, `tls_profile_id` and `tls_permitted_peers` are removed; port 6514 becomes 514.

GET oper:

```
GET /restconf/data/openconfig-system:system/logging/remote-servers/remote-server=<host>/state/google-pins-system:pins-oper-transport-security
```

## 5.3 gNMI Support
Get, Set, Delete, and Subscribe on the leaves in [Section 4.1](#41-supported-syslog-tls-leaves) and [Section 4.2](#42-global-source-interface).

ON_CHANGE limitations:
- A parent subscription on `remote-server` or its `state` does not watch STATE_DB, so a change only to `applied_transport_security` or `failure_reason` is reported on the `pins-oper-transport-security` leaf subscription only.
- `transport-security` watches `transport_security`. A native change only to `protocol` (to or from `tls`) changes the reported value without an ON_CHANGE notification.

# 6 Error Handling
| Condition | Result |
|-----------|--------|
| `transport-security` true and the merged row has no `tls-profile-id` | `tls-profile-id is required when transport-security is true`; row unchanged |
| `transport-security` true and the merged row has no `tls-permitted-peers` | `tls-permitted-peers is required when transport-security is true`; row unchanged |
| `tls-profile-id` or `tls-permitted-peers` while TLS is off | `transport-security true is required when configuring <leaf>` |
| `tls-permitted-peers` with an empty entry | `tls-permitted-peers contains an empty peer` |
| DELETE `tls-profile-id` or `tls-permitted-peers` while TLS is on | `Disable transport-security before deleting <leaf>` |
| Non-boolean `transport-security` | `Invalid transport-security value` |
| `tls-profile-id` `gnxi`, starting with `.`, longer than 64 characters, or with other characters | rejected by CVL (native YANG) |
| Native `transport_security` true with `protocol` `tcp` or `udp` | rejected by CVL; every OpenConfig enable writes `protocol=tls` |
| Oper GET before `rsyslog-config` has written STATE_DB | leaf omitted |

# 7 Unit Test Cases
## 7.1 Functional
1. PATCH of `config` with `transport-security` true, `tls-profile-id` and `tls-permitted-peers` writes all three fields and `protocol=tls`, without `port`.
2. Leaf PATCH and leaf PUT of `transport-security` true on a stored row that has the profile and peers enable TLS.
3. `transport-security` false and DELETE of the leaf clear `protocol=tls`, the profile and the peers, reset 6514 to 514, and keep a native `tcp`/`udp` protocol.
4. Explicit `remote-port` 514 and 6514 are written as given; a non-TLS server gets 514.
5. A `config` PUT without `remote-port` on a TLS server removes the stored port.
6. A server PUT that disables TLS and omits selectors drops `severity`; a `config` PUT keeps it.
7. DELETE of `remote-server[host]/config` removes the row.
8. GET of `transport-security` follows `protocol=tls`, then the flag; GET with no stored port omits `remote-port`.
9. GET of `pins-oper-transport-security` for each STATE_DB case in [3.1.3](#313-operational-transport-security).
10. `source-interface` SET, GET and DELETE keep the other `SYSLOG_CONFIG|GLOBAL` fields.

## 7.2 Negative
1. Enable without a profile, without peers, or without both is rejected and the row is unchanged (PATCH, leaf PUT, replace).
2. `tls-profile-id` or `tls-permitted-peers` without TLS is rejected.
3. DELETE of the profile or peers while TLS is on is rejected.
4. A `tls-permitted-peers` list with an empty entry is rejected.
5. Non-boolean `transport-security` is rejected.
6. `tls-profile-id` `gnxi` and a leading-dot ID are rejected by the native YANG.
