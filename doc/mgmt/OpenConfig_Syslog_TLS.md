# OpenConfig Model Support for SONiC Syslog TLS

# High Level Design Document
#### Rev 0.3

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
 * [2.2 Profile Delivery Contract](#22-profile-delivery-contract)
 * [3 Design](#3-design)
 * [3.1 Overview](#31-overview)
 * [3.1.1 UMF Translation](#311-umf-translation)
 * [3.1.2 Mapping Rules and Exceptions](#312-mapping-rules-and-exceptions)
 * [3.1.3 Port Rules](#313-port-rules)
 * [3.1.4 Operational Transport Security](#314-operational-transport-security)
 * [3.1.5 OpenConfig Extensions](#315-openconfig-extensions)
 * [3.2 DB Changes](#32-db-changes)
 * [4 OpenConfig to SONiC Mapping Table](#4-openconfig-to-sonic-mapping-table)
 * [4.1 Remote-Server TLS Leaves](#41-remote-server-tls-leaves)
 * [4.2 Global Source Interface](#42-global-source-interface)
 * [4.3 Existing Remote-Server Leaves](#43-existing-remote-server-leaves)
 * [4.4 Unsupported](#44-unsupported)
 * [5 User Interface](#5-user-interface)
 * [5.1 Data Models](#51-data-models)
 * [5.2 REST API Support](#52-rest-api-support)
 * [5.3 gNMI Support](#53-gnmi-support)
 * [6 Error Handling](#6-error-handling)
 * [7 Unit Test Cases](#7-unit-test-cases)
 * [8 Differences from the Community Design](#8-differences-from-the-community-design)

# List of Tables
[Table 1: Abbreviations](#table-1-abbreviations)

OpenConfig to SONiC mapping tables: [Section 4](#4-openconfig-to-sonic-mapping-table)

# Revision
| Rev | Date | Author | Change Description |
|:---:|:-----------:|:---------------------------:|-----------------------------------|
| 0.1 | 11/16/2026 | Malavika Unnikrishnan | Initial UMF mapping for OpenConfig syslog TLS |
| 0.2 | 12/17/2026 | Malavika Unnikrishnan | Match the implementation: `transport-security` true writes `protocol=tls` and needs a profile and permitted peers; add `tls-permitted-peers` and the global `source-interface`; port, disable and DELETE rules; STATE_DB failure reasons; native profile ID rules |
| 0.3 | 12/17/2026 | Malavika Unnikrishnan | Match the reviewed implementation: port rules on enable and disable, `oper-transport-security` in `openconfig-system-ext` (google-pins-system removed), whole-server ON_CHANGE, extension definition and typed mapping tables, gNMI/host contract, differences from the community design |

# About this Manual
This document is the UMF increment to [OpenConfig_System.md](OpenConfig_System.md) logging. It maps OpenConfig syslog TLS leaves on a remote server onto CONFIG_DB / STATE_DB `SYSLOG_SERVER`, and the global logging `source-interface` onto `SYSLOG_CONFIG|GLOBAL`.

Certificate delivery, the rsyslog renderer, and CLI are described only as far as the mapping depends on them ([Section 2](#2-functionality)).

OpenConfig xpath root:

```
/openconfig-system:system/logging/remote-servers/remote-server[host=<host>]
```

# Related Documents
| Document | Description |
|----------|-------------|
| Management Framework.md | UMF architecture |
| OpenConfig_System.md | Existing OpenConfig system / logging mapping |
| [sonic-net/SONiC#2663](https://github.com/sonic-net/SONiC/pull/2663) | Community OpenConfig syslog HLD; source of the merged-row TLS rules. It puts `tls-permitted-peers` in `openconfig-system-logging-ext`, not `openconfig-system-ext` ([Section 8](#8-differences-from-the-community-design)) |
| [sonic-net/SONiC#2600](https://github.com/sonic-net/SONiC/pull/2600) | rsyslog over TLS HLD (native `SYSLOG_SERVER` TLS fields, profile delivery) |
| [sonic-net/sonic-mgmt-common#296](https://github.com/sonic-net/sonic-mgmt-common/pull/296) | Community OpenConfig `/system/logging` transformer (`applySyslogTlsSemantics`) |
| [sonic-net/sonic-host-services#488](https://github.com/sonic-net/sonic-host-services/pull/488), [#565](https://github.com/sonic-net/sonic-host-services/pull/565) | Community `ssl_profile` host module |
| [sonic-net/sonic-gnmi#905](https://github.com/sonic-net/sonic-gnmi/pull/905), [sonic-net/sonic-buildimage#31794](https://github.com/sonic-net/sonic-buildimage/pull/31794) | Community gNSI Certz named profiles and the gNMI container mounts |

# Scope
- **In scope:** REST and gNMI Get, Set, Delete, and Subscribe for `transport-security`, `tls-profile-id`, `tls-permitted-peers`, operational `oper-transport-security` on a remote-server list entry, and the global logging `source-interface`.
- **Also in scope:** how TLS changes the existing `remote-port` default, a TLS disable, and DELETE of the remote-server `config` container.
- **Out of scope:** host, VRF and selector mapping already in OpenConfig_System.md; gNSI Certz profile installation beyond the contract in [Section 2.2](#22-profile-delivery-contract); the native rsyslog renderer; CLI.
- Attributes added to the OpenConfig logging tree:

```
module: openconfig-system (+ openconfig-system-logging, openconfig-system-ext)
  +--rw system
     +--rw logging
        +--rw oc-sys-ext:config
        |  +--rw oc-sys-ext:source-interface?            string
        +--ro oc-sys-ext:state
        |  +--ro oc-sys-ext:source-interface?            string
        +--rw remote-servers
           +--rw remote-server* [host]
              +--rw config
              |  +--rw transport-security?               boolean
              |  +--rw tls-profile-id?                   string
              |  +--rw oc-sys-ext:tls-permitted-peers?   string
              +--ro state
                 +--ro transport-security?               boolean
                 +--ro tls-profile-id?                   string
                 +--ro oc-sys-ext:tls-permitted-peers?   string
                 +--ro oc-sys-ext:oper-transport-security?   enumeration
```

`transport-security` and `tls-profile-id` are the public `openconfig-system-logging` leaves (revision 2024-08-20). `tls-permitted-peers`, `oper-transport-security` and `source-interface` have no public OpenConfig leaf; they are SONiC extensions in `openconfig-system-ext` ([Section 3.1.5](#315-openconfig-extensions)).

# Definition/Abbreviation
### Table 1: Abbreviations
| **Term** | **Definition** |
|----------|----------------|
| UMF | Unified Management Framework (translib + transformers) |
| gNMI | gRPC Network Management Interface |
| gNSI Certz | gRPC Network Security Interface certificate management service |
| CVL | Config Validation Library (native YANG validation in UMF) |
| PINS | P4 Integrated Network Stack |

# 1 Feature Overview
## 1.1 Requirements
1. `transport-security` true turns on TLS for the remote server. It writes `SYSLOG_SERVER.transport_security=true` and `protocol=tls`.
2. TLS needs both a `tls-profile-id` and `tls-permitted-peers`, either in the same request or already stored on the server. Otherwise the request is rejected and the row is unchanged.
3. The permitted peer is never derived from the server host. For IPv4 or IPv6 collectors the client supplies a name matching the collector certificate.
4. `tls-profile-id` and `tls-permitted-peers` are accepted only while TLS is on, in the same request or in the stored row.
5. `transport-security` false, or DELETE of the leaf, turns TLS off: it clears `protocol=tls`, the profile and the peers. A native `tcp` or `udp` protocol is kept.
6. Enabling TLS without `remote-port` leaves `port` unset, so the renderer uses 6514. Disabling TLS moves a stored 6514 back to 514 unless `remote-port` is sent in the same request ([Section 3.1.3](#313-port-rules)).
7. Report the applied outcome on `openconfig-system-ext:oper-transport-security` from STATE_DB.
8. Map the global logging `source-interface` to `SYSLOG_CONFIG|GLOBAL.source_interface`.

## 1.2 Design Overview
Field transformers and a post-transformer on the existing `SYSLOG_SERVER` remote-server list. No new Redis table. Code is in `sonic-mgmt-common`: `xfmr_system_logging_tls.go`, annotations in `openconfig-system-annotation.json`, and the YANG listed in [Section 5.1](#51-data-models).

# 2 Functionality
A controller enables TLS on a remote syslog server by sending `transport-security` true together with a Certz profile ID and the permitted peer names. GET of `transport-security` returns what was requested. GET of `oper-transport-security` returns whether rsyslog actually applied TLS, and if not, the closest reason.

## 2.1 Dependencies
The mapping writes intent only. These native pieces act on it:

| Piece | Role |
|-------|------|
| `sonic-syslog.yang` (`SYSLOG_SERVER`) | Validates the row through CVL. `transport_security` true cannot be combined with `protocol` `tcp` or `udp`. `protocol=tls` needs `tls_profile_id` and `tls_permitted_peers`. `tls_profile_id` is 1 to 64 characters from `A-Z a-z 0-9 . _ -`, must not start with `.`, and must not be `gnxi`. |
| gNSI Certz | Installs the named profile. The gNMI server sends the trust bundle, certificate and key over D-Bus to the host `ssl_profile` module, which writes `/etc/sonic/ssl-certs/<tls_profile_id>/` and restarts `rsyslog-config` when a syslog server uses the profile ([Section 2.2](#22-profile-delivery-contract)). A profile can also be placed in that directory manually, followed by `systemctl restart rsyslog-config` or the `notify_profile_update` D-Bus method. The gNMI listener identity `gnxi` cannot be used for syslog. |
| `rsyslog-config` | Renders rsyslog with the `gtls` driver and `x509/name` peer authentication, then writes the outcome to STATE_DB `SYSLOG_SERVER` ([Section 3.1.4](#314-operational-transport-security)). |

## 2.2 Profile Delivery Contract
The gNMI server (gNSI Certz) and the host `ssl_profile` module agree on the following. Every host method returns `(code, message)`.

| Host code | Meaning |
|:---------:|---------|
| 0 | Done |
| 1 | Failed; host state may have changed, or the outcome is unknown |
| 2 | `remove` only: a `SYSLOG_SERVER` row uses the profile; nothing changed |
| 3 | `restore_checkpoint` / `delete_checkpoint` only: no checkpoint; nothing changed |

| Certz action | Host method | D-Bus timeout | Result |
|--------------|-------------|:-------------:|--------|
| AddProfile / Rotate install | `write` | 60 s | Stages the PEMs, checks their PEM types and that they load as a TLS client identity, installs them with one rename, then restarts `rsyslog-config` if a syslog server uses the profile. The restart is bounded to 30 s; a restart failure returns code 1 after the files are written. |
| Rotate start | `create_checkpoint` | 10 s | Copies the profile to `/etc/sonic/.ssl-profile/checkpoint/<id>`, which survives a reboot. |
| Rotate rollback | `restore_checkpoint` | 60 s | Puts the profile back and reloads the consumers; the checkpoint is kept if the reload fails. |
| Rotate finalize | `delete_checkpoint` | 10 s | Drops the checkpoint. |
| DeleteProfile | `remove` | 10 s | Host code 2 maps to `FailedPrecondition` and the pending marker is cleared. Any other failure, including a D-Bus error or timeout, maps to `Unavailable` and the pending marker is kept, so recovery reinstalls the committed profile. |
| Upload of a CRL bundle to a named profile | none | n/a | Rejected with `Unimplemented` until MIGSOFTWAR-55034; rsyslog cannot enforce it yet. |

Certz metadata: when `server_crt` is set and `grpc_meta` is empty or left at `/keys/grpc-version.json`, the gNMI server uses `Dir(server_crt)/grpc-version.json`; otherwise it uses `grpc_meta`. The gNMI container mounts `/etc/sonic/telemetry` read-write for this file and the rotated credentials. Named profiles reach the host only through D-Bus; there is no `certz_profiles` mount.

# 3 Design
## 3.1 Overview
Same UMF path as other `openconfig-system` logging leaves.

### 3.1.1 UMF Translation
| Artifact | Role |
|----------|------|
| `openconfig-system-annotation.json` | Field bindings on remote-server config/state and logging config/state |
| `openconfig-system-logging.yang` | `transport-security`, `tls-profile-id` (public 2024-08-20 revision) |
| `openconfig-system-ext.yang` | `tls-permitted-peers`, `oper-transport-security`, global logging `config`/`state` `source-interface` |
| `xfmr_system_logging_tls.go` | YangToDb / DbToYang for the TLS leaves and the oper leaf; post-transformer for the merged-row rules, port handling, disable, and config DELETE |
| `xfmr_system.go` | Selector key transformer reads the server entry when an ON_CHANGE notification has no prefetched data |
| `subscribe_req_xlate.go` | Treats a child list annotated with its parent's table like a container, so `selectors/selector` does not block a whole-server subscription |

### 3.1.2 Mapping Rules and Exceptions
| Rule | Detail |
|------|--------|
| Enable | `transport-security` true writes `transport_security=true` and `protocol=tls`. The merged row (request plus stored fields) must have `tls_profile_id` and `tls_permitted_peers`. A leaf PATCH and a leaf PUT get the same check. A replace (PUT of the server or its `config`) has no stored row to merge with, so it must send both. |
| Permitted peers | Comma-separated names matching the extension pattern; spaces around entries are trimmed, and an empty entry is rejected. A `*.` wildcard prefix is allowed. Never derived from the host. |
| Profile and peers without TLS | `tls-profile-id` or `tls-permitted-peers` is rejected unless TLS is on in the same request or in the stored row. |
| Disable | `transport-security` false or DELETE of the leaf deletes `protocol` (when `tls`), `tls_profile_id` and `tls_permitted_peers` in one operation. A native `tcp` or `udp` protocol stays. Port handling is in [Section 3.1.3](#313-port-rules). |
| Replace that disables | A PUT of the server or an ancestor that turns TLS off keeps native-only fields (for example a `tcp` protocol) and drops `severity` unless the request sends selectors. A PUT of only `config` keeps the sibling selectors. |
| Delete profile or peers | Rejected while TLS is on; disable TLS first. |
| Config container DELETE | DELETE of `remote-server[host]/config` removes the whole `SYSLOG_SERVER|<host>` row. |
| GET of intent | `true` when `protocol=tls`; otherwise the `transport_security` flag when set; otherwise absent. `protocol=udp` alone is not reported as `false`. |
| Profiles | `tls-profile-id` names a gNSI Certz profile. UMF stores the name; it does not install certificates. |

### 3.1.3 Port Rules
The renderer sends TLS to 6514 when `port` is unset, and plain syslog to 514. UMF keeps a TLS server off 514 and a plain server off 6514 unless the client asks for that port.

| Request | `remote-port` in request | Stored `port` | Result |
|---------|:------------------------:|---------------|--------|
| Enable by PATCH or POST of `config`, `remote-server` or `remote-servers` | no | none | `port` not written; rsyslog uses 6514 |
| Enable by PATCH or POST of `config`, `remote-server` or `remote-servers` | no | `514` | `port` removed |
| Enable by PATCH or POST of `config`, `remote-server` or `remote-servers` | no | other (for example `5514`) | kept |
| Enable by PUT of `config` | no | any | `port` removed |
| Enable by PUT of `remote-server` | no | any | row replaced without `port` |
| Enable by leaf PATCH or PUT of `transport-security` | n/a | any | unchanged |
| Enable, any container request | yes | any | written as given, including 514 |
| Disable by leaf PATCH, PUT or DELETE of `transport-security` | n/a | `6514` | reset to 514 |
| Disable by PATCH of `config`, `remote-server` or `remote-servers` | no | `6514` | reset to 514 |
| Disable by PUT of `config` or `remote-server` | no | any | OpenConfig default 514 |
| Disable, any container request | yes | any | written as given, including 6514 |
| Non-TLS server, any request | no | none | OpenConfig default 514 |

Community sonic-mgmt-common#296 keeps the stored port on disable ([Section 8](#8-differences-from-the-community-design)).

### 3.1.4 Operational Transport Security
`rsyslog-config` writes these STATE_DB `SYSLOG_SERVER|<host>` fields after each render: `host`, `transport_security` (requested), `applied_transport_security`, `failure_reason`, and the effective `port`.

`failure_reason` values:

| Value | Meaning |
|-------|---------|
| `NONE` | TLS not requested, or applied |
| `NO_PROFILE` | TLS requested without `tls_profile_id` |
| `NO_PERMITTED_PEERS` | TLS requested without `tls_permitted_peers` |
| `NO_CERTIFICATE` | `/etc/sonic/ssl-certs/<tls_profile_id>/` has no `ca-bundle.pem`, or has only one of `cert.pem` and `key.pem` |
| `RSYSLOG_APPLY_FAILED` | The profile is usable but rsyslog did not come up with the new configuration |

`openconfig-system-ext:oper-transport-security` keeps the four values of the Google PINS leaf `pins-oper-transport-security` (`NONE`, `ENABLED`, `NO_CERTIFICATE`, `INVALID_CERTIFICATE`), so a PINS client maps it one to one. The leaf is defined in the vendor-neutral `openconfig-system-ext`; `google-pins-system.yang` is no longer used. The native reasons map onto the closest value:

| STATE_DB | `oper-transport-security` |
|----------|---------------------------|
| No row, or no `transport_security` and no `protocol=tls` | leaf omitted |
| `transport_security` false | `NONE` |
| `applied_transport_security` true | `ENABLED` |
| Requested, `failure_reason` empty or `NONE` | `NONE` |
| `failure_reason` `NO_CERTIFICATE`, `NO_PROFILE`, `NO_PERMITTED_PEERS` | `NO_CERTIFICATE` |
| `failure_reason` `INVALID_CERTIFICATE`, `RSYSLOG_APPLY_FAILED` or any other value | `INVALID_CERTIFICATE` |

A parent GET of `remote-server` prefetches only CONFIG_DB, so the transformer reads the STATE_DB entry itself.

### 3.1.5 OpenConfig Extensions
SONiC augments the OpenConfig logging tree using `openconfig-system-ext.yang`. `transport-security` and `tls-profile-id` are base `openconfig-system-logging` leaves and are not extensions.

| Property | Value |
|----------|-------|
| Module | `openconfig-system-ext.yang` |
| Prefix | `oc-sys-ext` |
| Namespace | `http://openconfig.net/yang/system/sonic/extension` |
| Revision | 2026-12-16 (openconfig-version 0.6.0) |

Extension leaf DB mappings are documented in [Section 4](#4-openconfig-to-sonic-mapping-table) only.

| OpenConfig YANG Node | Data type | Notes |
|----------------------|-----------|-------|
| **logging/config** (extension container) | | |
| source-interface | string | |
| **logging/state** (extension container) | | |
| source-interface | string | GET symmetry with config |
| **logging/remote-servers/remote-server/config** | | |
| tls-permitted-peers | string (pattern) | Required with TLS, rejected without it |
| **logging/remote-servers/remote-server/state** | | |
| tls-permitted-peers | string (pattern) | GET symmetry with config |
| oper-transport-security | enumeration | `NONE`, `ENABLED`, `NO_CERTIFICATE`, `INVALID_CERTIFICATE` |

Extension definition (logging augments only):

```yang
grouping logging-source-interface {
  leaf source-interface {
    type string;
  }
}

augment "/oc-sys:system/oc-sys:logging" {
  container config {
    uses logging-source-interface;
  }
  container state {
    config false;
    uses logging-source-interface;
  }
}

grouping logging-remote-tls-peers {
  leaf tls-permitted-peers {
    type string {
      length "1..max";
      pattern '\s*(\*\.)?[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?\s*'
            + '(,\s*(\*\.)?[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?\s*)*';
    }
  }
}

augment "/oc-sys:system/oc-sys:logging/oc-sys:remote-servers/oc-sys:remote-server/oc-sys:config" {
  uses logging-remote-tls-peers;
}

augment "/oc-sys:system/oc-sys:logging/oc-sys:remote-servers/oc-sys:remote-server/oc-sys:state" {
  uses logging-remote-tls-peers;

  leaf oper-transport-security {
    type enumeration {
      enum NONE;
      enum ENABLED;
      enum NO_CERTIFICATE;
      enum INVALID_CERTIFICATE;
    }
  }
}
```

Descriptions and the `oc-ext:posix-pattern` of `tls-permitted-peers` are omitted here; see the module.

## 3.2 DB Changes
No new tables.
- CONFIG_DB `SYSLOG_SERVER`: UMF reads and writes `transport_security`, `protocol`, `tls_profile_id`, `tls_permitted_peers`, and `port`.
- CONFIG_DB `SYSLOG_CONFIG|GLOBAL`: UMF reads and writes `source_interface`. The logging `config` and `messages/config` containers do not own the table, so deleting one field keeps the others.
- STATE_DB `SYSLOG_SERVER`: UMF reads `transport_security`, `applied_transport_security` and `failure_reason`.

# 4 OpenConfig to SONiC Mapping Table

Key notation:
- **OpenConfig YANG Node** — parent container or list paths, relative to `/openconfig-system:system/logging`, appear in **bold** on their own row; child leaves below use the leaf name only. Extension leaves omit the `openconfig-system-ext:` prefix; in requests it is required.
- **Extension** — `Yes` on extension leaves; blank on base OpenConfig leaves. Definitions are in [Section 3.1.5](#315-openconfig-extensions).
- **Type** — YANG data type of the leaf.
- **Table:Field** — SONiC table and field in `TABLE:field` form. The `SYSLOG_SERVER` Redis key is the `host`.

## 4.1 Remote-Server TLS Leaves

| OpenConfig YANG Node | Extension | Type | DB Name | Table:Field | Notes |
|----------------------|-----------|------|---------|-------------|-------|
| **remote-servers/remote-server** | | | CONFIG_DB | SYSLOG_SERVER | key `sys_logging_remote_server_key_xfmr`; Redis key = `host` |
| **remote-servers/remote-server/config** | | | | | DELETE removes the whole row |
| transport-security | | boolean | CONFIG_DB | SYSLOG_SERVER:transport_security, SYSLOG_SERVER:protocol | `sys_logging_transport_security_xfmr`; true also writes `protocol=tls`; rules in [3.1.2](#312-mapping-rules-and-exceptions) and [3.1.3](#313-port-rules) |
| tls-profile-id | | string | CONFIG_DB | SYSLOG_SERVER:tls_profile_id | `sys_logging_tls_profile_id_xfmr`; needs TLS on; native YANG validates the ID |
| tls-permitted-peers | Yes | string | CONFIG_DB | SYSLOG_SERVER:tls_permitted_peers | `sys_logging_tls_permitted_peers_xfmr`; needs TLS on; entries trimmed |
| **remote-servers/remote-server/state** | | | | | |
| transport-security | | boolean | CONFIG_DB | SYSLOG_SERVER:transport_security, SYSLOG_SERVER:protocol | same transformer; `true` when `protocol=tls` |
| tls-profile-id | | string | CONFIG_DB | SYSLOG_SERVER:tls_profile_id | direct field mapping |
| tls-permitted-peers | Yes | string | CONFIG_DB | SYSLOG_SERVER:tls_permitted_peers | direct field mapping |
| oper-transport-security | Yes | enumeration | STATE_DB | SYSLOG_SERVER:applied_transport_security, SYSLOG_SERVER:failure_reason, SYSLOG_SERVER:transport_security | `sys_logging_oper_transport_security_xfmr`; GET only; [3.1.4](#314-operational-transport-security) |

## 4.2 Global Source Interface

| OpenConfig YANG Node | Extension | Type | DB Name | Table:Field | Notes |
|----------------------|-----------|------|---------|-------------|-------|
| **config** | Yes | | CONFIG_DB | SYSLOG_CONFIG | key `GLOBAL`; not table owner, other `GLOBAL` fields are kept |
| source-interface | Yes | string | CONFIG_DB | SYSLOG_CONFIG:source_interface | |
| **state** | Yes | | CONFIG_DB | SYSLOG_CONFIG | key `GLOBAL` |
| source-interface | Yes | string | CONFIG_DB | SYSLOG_CONFIG:source_interface | GET symmetry with config |

## 4.3 Existing Remote-Server Leaves

Host, source-address, network-instance and selectors remain as in OpenConfig_System.md (`server_address`, `source`, `vrf`, facility/severity). `remote-port` (`oc-inet:port-number`) maps to `SYSLOG_SERVER:port` as before, with the TLS rules in [3.1.3](#313-port-rules).

## 4.4 Unsupported
| Item | Result |
|------|--------|
| OpenConfig ssl-profile / a CONFIG_DB profile table | not modeled; profiles are gNSI Certz profiles named by `tls-profile-id` |
| Deriving permitted peers from the host | not done; `tls-permitted-peers` is required |
| `tls-profile-id` `gnxi` | rejected by the native YANG |
| CRL bundle on a named Certz profile | rejected by gNSI Certz with `Unimplemented` until MIGSOFTWAR-55034 |

# 5 User Interface
## 5.1 Data Models
| Model | Source | Purpose |
|-------|--------|---------|
| openconfig-system-logging.yang | sonic-mgmt-common | `transport-security`, `tls-profile-id` |
| openconfig-system-ext.yang | sonic-mgmt-common | `tls-permitted-peers`, `oper-transport-security`, global `source-interface` |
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

Result: `SYSLOG_SERVER|<host>` has `transport_security=true`, `protocol=tls`, `tls_profile_id=siem-east`, `tls_permitted_peers=collector.example.com`. With no `remote-port`, `port` is not written (a stored 514 is removed) and rsyslog uses 6514.

Disable TLS:

```
PATCH /restconf/data/openconfig-system:system/logging/remote-servers/remote-server=<host>/config/transport-security
{"openconfig-system:transport-security": false}
```

Result: `transport_security=false`; `protocol`, `tls_profile_id` and `tls_permitted_peers` are removed; port 6514 becomes 514. A `config` PATCH with `"transport-security": false` gives the same result; adding `"remote-port": 6514` keeps 6514.

GET oper:

```
GET /restconf/data/openconfig-system:system/logging/remote-servers/remote-server=<host>/state/openconfig-system-ext:oper-transport-security
```

## 5.3 gNMI Support
Get, Set, Delete, and Subscribe on the leaves in [Section 4.1](#41-remote-server-tls-leaves) and [Section 4.2](#42-global-source-interface).

ON_CHANGE is supported on `remote-servers`, a whole `remote-server`, its `config`, `state` and `selectors`, and their CONFIG_DB leaves. For `remote-servers` and `remote-server`, translib treats `selectors/selector`, which is annotated with its parent's `SYSLOG_SERVER` table, like a container, and the selector key transformer reads the server entry when the notification has no prefetched data.

ON_CHANGE limitations:
- `transport-security` watches `transport_security`. A native change only to `protocol` (to or from `tls`) changes the reported value without an ON_CHANGE notification.
- `oper-transport-security` has no ON_CHANGE source: a change only in STATE_DB is not notified until MIGSOFTWAR-54699. Use SAMPLE or GET.
- A `severity` change notifies the new selector but does not report deletion of the old one.

# 6 Error Handling
| Condition | Result |
|-----------|--------|
| `transport-security` true and the merged row has no `tls-profile-id` | `tls-profile-id is required when transport-security is true`; row unchanged |
| `transport-security` true and the merged row has no `tls-permitted-peers` | `tls-permitted-peers is required when transport-security is true`; row unchanged |
| `tls-profile-id` or `tls-permitted-peers` while TLS is off | `transport-security true is required when <leaf> is set` |
| `tls-permitted-peers` with an empty entry | `tls-permitted-peers contains an empty entry` |
| `tls-permitted-peers` not matching the extension pattern | rejected by YANG validation |
| DELETE `tls-profile-id` or `tls-permitted-peers` while TLS is on | `<leaf> can be deleted only when transport-security is false or not set` |
| DELETE of `remote-server/config` without a host | `A remote-server host is required to delete its config` |
| Non-boolean `transport-security` | `Invalid transport-security value` |
| `tls-profile-id` `gnxi`, starting with `.`, longer than 64 characters, or with other characters | rejected by CVL (native YANG) |
| Native `transport_security` true with `protocol` `tcp` or `udp` | rejected by CVL; every OpenConfig enable writes `protocol=tls` |
| Oper GET before `rsyslog-config` has written STATE_DB | leaf omitted |

Error strings follow the sonic-mgmt-common#296 wording.

# 7 Unit Test Cases
## 7.1 Functional
1. PATCH of `config` with `transport-security` true, `tls-profile-id` and `tls-permitted-peers` writes all three fields and `protocol=tls`, without `port`.
2. Leaf PATCH and leaf PUT of `transport-security` true on a stored row that has the profile and peers enable TLS and keep the stored port.
3. Enable without `remote-port` by PATCH, PUT or POST of `config`, `remote-server` or `remote-servers` leaves `port` unset; a stored 514 is removed by PATCH and POST; a stored 5514 is kept by PATCH; a `config` or server PUT removes any stored port; an explicit 514 or 6514 is written.
4. Disable by `config`, `remote-server` or `remote-servers` PATCH, `config` PUT, or leaf PATCH/PUT clears `protocol=tls`, the profile and the peers and resets 6514 to 514; `remote-port` 6514 in a `config` PATCH is kept; a native `tcp`/`udp` protocol stays.
5. A server PUT that disables TLS and omits selectors drops `severity`; a `config` PUT keeps it.
6. DELETE of `remote-server[host]/config` removes the row.
7. GET of `transport-security` follows `protocol=tls`, then the flag; GET with no stored port omits `remote-port`.
8. GET of `oper-transport-security` for each STATE_DB case in [3.1.4](#314-operational-transport-security).
9. `source-interface` SET, GET and DELETE keep the other `SYSLOG_CONFIG|GLOBAL` fields.
10. ON_CHANGE on `remote-server/config` and `remote-server/state` notifies each mapped field; ON_CHANGE on a whole `remote-server` and on `remote-servers` also notifies `severity`; `IsSubscribeSupported` reports ON_CHANGE for `remote-servers`, `remote-server`, `config`, `state` and `selectors`.

## 7.2 Negative
1. Enable without a profile, without peers, or without both is rejected and the row is unchanged (PATCH, leaf PUT, replace).
2. `tls-profile-id` or `tls-permitted-peers` without TLS is rejected.
3. DELETE of the profile or peers while TLS is on is rejected.
4. A `tls-permitted-peers` list with an empty entry or an invalid name is rejected.
5. Non-boolean `transport-security` is rejected.
6. `tls-profile-id` `gnxi` (leaf and `config` PATCH) and a leading-dot ID are rejected by CVL, and the row is unchanged.

# 8 Differences from the Community Design
| Area | Community | This design |
|------|-----------|-------------|
| Port on disable | [sonic-mgmt-common#296](https://github.com/sonic-net/sonic-mgmt-common/pull/296) keeps the stored port | A stored 6514 is reset to 514 unless `remote-port` is sent ([3.1.3](#313-port-rules)) |
| `tls-permitted-peers` module | [SONiC#2663](https://github.com/sonic-net/SONiC/pull/2663) uses `openconfig-system-logging-ext` | `openconfig-system-ext`, with the other SONiC system extensions, as Anukul Verma requested in review |
| Error wording | sonic-mgmt-common#296 | Same strings ([Section 6](#6-error-handling)) |
| `ssl_profile` return codes | [sonic-host-services#488](https://github.com/sonic-net/sonic-host-services/pull/488), [#565](https://github.com/sonic-net/sonic-host-services/pull/565) | 0 ok, 1 failed, 2 in use (`remove`), 3 no checkpoint ([2.2](#22-profile-delivery-contract)) |
| `ssl_profile` checkpoints | Kept in `/tmp` | Kept in `/etc/sonic/.ssl-profile`, so a Rotate cut short by a reboot can still be restored or deleted |
| `ssl_profile` consumer restart | | A failed `rsyslog-config` restart is reported as code 1; the restart is bounded to 30 s |
| `ssl_profile` PEM checks | | The CA bundle holds only certificates and CRLs, the certificate file only certificates, and the key file exactly one private key |
| Certz metadata and mounts | [sonic-gnmi#905](https://github.com/sonic-net/sonic-gnmi/pull/905), [sonic-buildimage#31794](https://github.com/sonic-net/sonic-buildimage/pull/31794) | `grpc-version.json` beside the server certificate, `/etc/sonic/telemetry` mounted read-write; no `certz_profiles` mount, named profiles go to the host over D-Bus |
| rsyslog TLS driver | | `gtls` is kept; moving to `ossl` is MIGSOFTWAR-55035 |
| CRLs on named profiles | | Rejected with `Unimplemented` until MIGSOFTWAR-55034 |
