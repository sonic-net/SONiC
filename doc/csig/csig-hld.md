# Congestion Signaling (CSIG) HLD

## Table of Content

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions/Abbreviations](#3-definitionsabbreviations)
- [4. Overview](#4-overview)
- [5. Requirements](#5-requirements)
- [6. Architecture Design](#6-architecture-design)
- [7. High-Level Design](#7-high-level-design)
- [8. SAI API](#8-sai-api)
- [9. Configuration and management](#9-configuration-and-management)
- [10. Warmboot and Fastboot Design Impact](#10-warmboot-and-fastboot-design-impact)
- [11. Memory Consumption](#11-memory-consumption)
- [12. Restrictions/Limitations](#12-restrictionslimitations)
- [13. Testing Requirements/Design](#13-testing-requirementsdesign)
- [14. Open/Action items - if any](#14-openaction-items---if-any)

### 1. Revision

| Rev | Date       | Author                   | Change Description                                 |
| --- | ---------- | ------------------------ | -------------------------------------------------- |
| 0.1 | 2026-11-23 | Alpesh Patel, Zhixin Zhu | Initial Phase 1 proposal                           |
| 0.2 | 2026-12-31 | Zhixin Zhu               | Address review comments; add multi-ASIC CLI design |

### 2. Scope

This document describes the Phase 1 design for configuring Congestion
Signaling (CSIG) in SONiC through the standard CSIG SAI attributes
introduced in OCP SAI 1.18.0.

In scope (Phase 1, whole-switch activation):

- Named CSIG profiles, each programmed as one `SAI_OBJECT_TYPE_TAM_INT` object.
- One switch-bound CSIG TAM object that groups the selected profiles.
- Per-port CSIG tag deletion (`SAI_PORT_ATTR_INT_DELETE`) and CSIG metadata
  (`SAI_PORT_ATTR_INT_METADATA`) configuration. These are generic SAI INT
  port attributes that CSIG uses.
- A shared `SwitchOrch` TAM owner registry so CSIG, high frequency telemetry
  (HFTel), and the sFlow drop monitor can coexist on the switch TAM list.
- Capability and object state in `STATE_DB`.
- YANG model, `config csig`, and `show csig`.

Out of scope (Phase 2, selective ACL activation):

- CSIG ACL match fields (`SAI_ACL_*_ATTR_FIELD_CSIG_*`, defined in SAI
  1.18.0+): the SONiC ACL schema and `AclOrch` support are deferred to Phase 2.

### 3. Definitions/Abbreviations

| Term            | Definition                                                                                          |
| --------------- | --------------------------------------------------------------------------------------------------- |
| CSIG            | Congestion Signaling                                                                                |
| TAM             | Telemetry And Monitoring. A SAI object for anything telemetry                                       |
| INT             | In-band Network Telemetry                                                                           |
| TAM INT object  | SAI object of type `SAI_OBJECT_TYPE_TAM_INT`; one per CSIG profile                                  |
| CSIG TAM object | SAI object of type `SAI_OBJECT_TYPE_TAM` that groups the CSIG TAM INT profiles                      |
| ABW             | Available bandwidth per port, in bytes per second                                                   |
| ABW/C           | Available bandwidth as a percentage of port capacity                                                |
| NQD             | Normalized Queue Depth, queue depth divided by port speed                                           |
| D-bit           | "Do not update" bit                                                                                 |
| HFTel           | SONiC high frequency telemetry                                                                      |
| RID             | Real object ID assigned by the vendor SAI; `syncd` maps each SONiC virtual object ID (VID) to a RID |

### 4. Overview

CSIG lets switches stamp congestion signals (available bandwidth, delay, or
queue depth) into packets so end hosts can react to congestion along the path.
OCP SAI 1.18.0 standardizes the CSIG configuration: TAM INT attributes for
each CSIG profile, switch attributes for the bandwidth timer
capabilities, and port attributes for tag deletion and metadata. CSIG profiles
are bound to the switch through the TAM object.

This design adds `CsigOrch` to `orchagent` to program those standard
attributes from new `CONFIG_DB` tables. Profiles are activated for the whole
switch by binding one CSIG TAM object through
`SAI_SWITCH_ATTR_TAM_OBJECT_ID`. Because that attribute is a complete list
shared with other TAM consumers, the design also adds a TAM owner registry in
`SwitchOrch` and migrates HFTel and the sFlow drop monitor to it.

### 5. Requirements

Functional requirements:

1. Configure standard CSIG SAI TAM INT profiles.
2. Activate selected profiles for the whole switch, and deactivate them
   without deleting the profiles, so CSIG can be re-enabled without
   reconfiguring them.
3. Configure per-port CSIG tag deletion and CSIG metadata. When a port's
   `CSIG_PORT` entry is deleted, restore the SAI defaults
   (`int_delete=false`, `int_metadata=0`).
4. Preserve other switch-bound TAM consumers (HFTel, sFlow drop monitor).
5. Use standard CSIG SAI attributes.
6. Discover and publish CSIG capabilities; reject unsupported configuration
   without creating partial ASIC state, and report a reason.
7. Replay correctly on `swss` restart, `config reload`, and warm restart.
8. Support multi-ASIC systems with namespace-local state.
9. On systems without CSIG capability, `swss` boots normally, no CSIG SAI
   objects are created, and existing features (including HFTel and the sFlow
   drop monitor) are unaffected.

Exemptions (not supported in Phase 1):

- Selective, ACL-based CSIG activation.

### 6. Architecture Design

The existing SONiC architecture is not changed. CSIG is a built-in feature in
the `swss` container:

| Container                | CSIG role                                                                                                                              |
| ------------------------ | -------------------------------------------------------------------------------------------------------------------------------------- |
| `database`               | Hosts `CONFIG_DB`, `STATE_DB`, and `ASIC_DB`.                                                                                          |
| `swss`                   | `orchagent` hosts `CsigOrch` and the `SwitchOrch` TAM registry. SAI calls go through sairedis into `ASIC_DB`.                          |
| `syncd`                  | Applies the new TAM INT and TAM objects, and the port and switch attribute updates, from `ASIC_DB` to the vendor SAI.                  |
| Host (`sonic-utilities`) | `config csig` writes `CONFIG_DB` through `config apply-patch` (YANG-validated); `show csig` reads `CONFIG_DB` and `STATE_DB` directly. |

Because `CsigOrch` runs inside `orchagent`:

- CSIG starts, stops, and restarts with `swss`.
- `CsigOrch` is constructed in `OrchDaemon` alongside other orchs, so it
  shares the `orchagent` select loop, `SwitchOrch` instance, and sairedis
  channel.

```mermaid
flowchart TB
    Mgmt["CLI"] --> Model["YANG validation"]
    Model --> DB[("CONFIG_DB")]

    subgraph SWSS["swss container: orchagent"]
        C["CsigOrch"]
        P["PortsOrch"]
        H["HFTelOrch"]
        S["sFlow drop monitor"]
        R["SwitchOrch TAM registry"]
        SR["sairedis client"]
        P -->|Port OIDs and recreation events| C
        C -->|Profiles / CSIG TAM object| SR
        C -->|Metadata / delete| SR
        C -->|CSIG TAM owner| R
        H --> R
        S --> R
        R -->|Switch TAM list| SR
    end

    DB --> C
    C --> State[("STATE_DB")]
    SR --> ASIC[("ASIC_DB")]

    subgraph SYNCD["syncd container"]
        SY["syncd"] --> A["Vendor SAI / SDK / ASIC"]
    end

    ASIC --> SY
```

### 7. High-Level Design

#### 7.1. Modules and repositories

| Component | Repository | Responsibility |
|---|---|---|
| `sonic-csig.yang` | `sonic-buildimage` (`src/sonic-yang-models`) | Validate `CSIG_PROFILE`, `CSIG_GLOBAL`, and `CSIG_PORT`; generate `CFG_CSIG_*_TABLE_NAME` in `cfg_schema.h`. |
| `CsigOrch` (`orchagent/csigorch.{h,cpp}`) | `sonic-swss` | Discover capabilities; validate and program profile, global, and port objects; publish state. |
| `SwitchOrch` TAM registry | `sonic-swss` | Own the complete `SAI_SWITCH_ATTR_TAM_OBJECT_ID` list and merge all feature registrations. |
| `HFTelOrch` and sFlow drop monitor | `sonic-swss` | Register and unregister their TAM objects through `SwitchOrch`. |
| `OrchDaemon` | `sonic-swss` | Create `CsigOrch` with the `CSIG_*` `CONFIG_DB` tables it subscribes to, and add it to the `orchagent` orch list. |
| `config csig` / `show csig` | `sonic-utilities` | Write and display configuration and capabilities. |

#### 7.2. Profile programming

`CsigOrch` creates each profile as a TAM INT object with the five base
attributes (type, device ID, presence type, inline, and EtherType) and the CSIG
signal, timer, quantization, and D-bit attributes. A profile can be selected by
`CSIG_GLOBAL` only after its SAI create succeeds; until then, a `CSIG_GLOBAL`
entry that names it stays `pending`. Replacing a profile uses create-new then remove-old. An active or
referenced profile cannot be replaced or removed.

Profile lifecycle:

![CSIG profile lifecycle](images/csig_profile_lifecycle.png)

#### 7.3. Whole-switch activation

All steps below run inside `orchagent`.

```mermaid
sequenceDiagram
    participant C as CsigOrch (swss)
    participant T as SAI TAM API (sairedis)
    participant R as SwitchOrch registry (swss)
    participant S as SAI Switch API (sairedis)

    C->>C: Resolve configured profile names
    alt CSIG TAM object does not exist
        C->>T: Create CSIG TAM object with switch bind point and TAM INT list
        T-->>C: CSIG TAM object OID
        C->>R: Register owner and OID
        R->>S: Set union of all registered TAM OIDs
        S-->>R: Result
        alt success
            R-->>C: Registered
        else failure
            R-->>C: Failed, registry cache restored
            C->>T: Remove new TAM object
        end
    else CSIG TAM object exists
        C->>T: Set TAM INT list on existing CSIG TAM object
    end
```

Changing the selected profiles while CSIG is enabled only replaces the TAM INT
list on the already-registered CSIG TAM object; the switch TAM object list is
unchanged.

`profiles` may contain at most one profile per tag type and signal type. The
CSIG TAM object is bound to the whole switch, so every selected profile applies
to every tagged packet, and SAI does not define which of two profiles with the
same tag type and signal type updates the tag. Choosing between such profiles
requires the ACL-based selection deferred to Phase 2. A `profiles` list that
breaks this rule sets the `CSIG_GLOBAL` status to `error` and is not applied.

The owner registry is required because the SAI switch attribute represents a
complete list. Writing a singleton for CSIG would remove HFTel or sFlow TAM
objects; writing an empty list during another feature's disable would remove
CSIG. Because every TAM consumer runs in the same `orchagent` process and
`orchagent` processes tables in a single main loop, the registry is a plain
in-memory map in `SwitchOrch`. A failed switch attribute update rolls the map back.

Disabling `CSIG_GLOBAL` unregisters and removes the CSIG TAM object. Profile
objects remain until their own `CSIG_PROFILE` entries are deleted.

#### 7.4. Port programming

For each physical port, `CsigOrch` reads the current CSIG SAI port attributes,
writes the metadata, then writes the delete flag. If the second write fails it restores the previous
metadata. Deleting the port's `CSIG_PORT` entry writes the SAI defaults
(`int_delete=false`, `int_metadata=0`). A `CSIG_PORT` entry for a
port that `PortsOrch` has not created yet stays `pending` and is retried until
the port exists.

#### 7.5. Capability gating

`CsigOrch` is gated at compile time and at runtime:

1. Compile `CsigOrch` only when `SAI_API_VERSION >= SAI_VERSION(1, 18, 0)`.
2. Query create support for the TAM INT attributes every profile needs: the
   five base attributes plus signal type and quantization band count. Without
   them, no profile is supported.
3. Query each optional capability separately, so a missing one disables only
   that capability:
   - Compact tags: the `SAI_TAM_INT_TYPE_CSIG_COMPACT` enum value and the
     band ID and range list attributes.
   - Wide tags: the `SAI_TAM_INT_TYPE_CSIG_WIDE` enum value and the wide base
     and step attributes.
   - Signal types: each `sai_csig_signal_type_t` enum value.
   - D-bit: the `SAI_TAM_INT_ATTR_CSIG_D_BIT` attribute.
   - ACL: the CSIG ACL table match fields. This is reported for Phase 2;
     Phase 1 does not use it.
4. For ABW and ABWC, read `SAI_SWITCH_ATTR_MAX_CSIG_TIMERS` and
   `SAI_SWITCH_ATTR_CSIG_BW_TIME_INTERVAL_IN_USEC`. If either query fails, ABW
   and ABWC are reported as unsupported.
5. Validate each profile against the queried capabilities: its tag type and
   signal type must be supported, and `csig_d_bit=true` requires D-bit support. For ABW
   and ABWC, `bw_time_interval` must be in the supported list, and a profile
   that would exceed the timer count stays `pending` until a timer is free.
6. Let the vendor SAI enforce value limits that SAI capability queries cannot
   report. SAI cannot report which values the platform supports for the
   EtherType, inline or clone mode, compact band count and IDs, or port
   metadata width, so `CsigOrch` checks these only against the SAI definitions
   (for example, at most 32 compact bands). A value the platform does not
   support is rejected by the vendor SAI when the object is created or set.

Failures are classified: dependency and resource failures stay queued for
retry; permanent invalid or unsupported entries are removed from the queue
after publishing `error` or `unsupported`.

#### 7.6. DB and schema changes

**`CONFIG_DB`**

- New `CSIG_PROFILE`, `CSIG_GLOBAL`, and `CSIG_PORT` tables. See
  [9.3](#93-config-db-enhancements).

**`STATE_DB`**

- CSIG capability fields, merged into the existing `SWITCH_CAPABILITY|switch`
  entry:
  - `CSIG_TAM_INT_CAPABLE`
  - `CSIG_SWITCH_BIND_CAPABLE`
  - `CSIG_COMPACT_CAPABLE`
  - `CSIG_WIDE_CAPABLE`
  - `CSIG_SIGNAL_TYPES`: comma-separated list of supported signal types, for
    example `ABW,ABWC`
  - `CSIG_D_BIT_CAPABLE`
  - `PORT_INT_DELETE_CAPABLE`
  - `PORT_INT_METADATA_CAPABLE`
  - `MAX_CSIG_TIMERS`
  - `CSIG_BW_TIME_INTERVAL_IN_USEC`: comma-separated list of supported
    bandwidth intervals, in microseconds, for example `128,256,512`
  - `CSIG_ACL_CAPABLE`
- Per-object state tables, each with a `status` field and an optional
  `reason`:
  - `CSIG_PROFILE_TABLE|<name>`
  - `CSIG_GLOBAL_TABLE|GLOBAL`
  - `CSIG_PORT_TABLE|<ifname>`

  Status values are `pending`, `ready`, `active`, `disabled`, `in-use`,
  `unsupported`, and `error`. `unsupported` means the platform lacks a
  capability the entry needs: CSIG as a whole is not supported, or a profile
  requests a tag type, signal type, `bw_time_interval`, or D-bit that the
  capability queries report as unsupported. `error` means the entry is invalid
  or was rejected: a field fails validation, an enabled `CSIG_GLOBAL` selects
  no profiles or two profiles with the same tag type and signal type (see
  7.3), or the vendor SAI rejects a value. Neither is retried until the entry
  changes.

**`ASIC_DB`**

- New TAM INT and TAM objects.
- Updates to the switch TAM object list and port INT attributes.

**Unchanged databases**

- No `APPL_DB` or `COUNTERS_DB` changes.

#### 7.7. Other considerations

- **Build dependency:** SAI headers, libsaimetadata, sairedis, syncd, and the
  vendor SAI must form a compatible SAI 1.18.0+ stack.
- **Docker dependency:** none beyond the existing `swss` and `syncd`
  containers.
- **Linux dependency:** none.
- **Packet trimming dependency:** the D-bit is set only on packets this switch
  trims, and their DSCP comes from the packet trimming configuration in
  `SWITCH_TRIMMING`. Without packet trimming configured, `csig_d_bit=true` has
  no effect. `CsigOrch` does not check `SWITCH_TRIMMING`.
- **Multi-ASIC:** each `swss@<N>` instance owns its namespace-local profiles,
  CSIG TAM object, ports, state, and switch TAM registry.
- **Platform dependency:** the vendor SAI must implement the standard CSIG
  attributes and:
  - report capabilities that match working data-plane behavior;
  - reject attribute values it does not support with a status in the
    `SAI_STATUS_INVALID_ATTR_VALUE_*` or `SAI_STATUS_ATTR_NOT_SUPPORTED_*`
    range (not a generic `SAI_STATUS_FAILURE`) instead of accepting them;
  - leave no partial object when a create fails.
- **Scalability and performance:** Each signal type and tag format needs its
  own TAM INT object, so at most 8 profiles (4 signals × compact/wide) can be
  active at once (see 7.3). An extra ABW or ABWC profile for another
  `bw_time_interval` value can be created, and holds a bandwidth timer, but
  cannot be active together with a profile of the same tag type and signal
  type. The number of distinct `bw_time_interval` values across all ABW and
  ABWC profiles is limited by `SAI_SWITCH_ATTR_MAX_CSIG_TIMERS`. There is one CSIG TAM object per switch
  (per ASIC on multi-ASIC systems) and at most one `CSIG_PORT` entry per
  physical port. `CsigOrch` does work only on configuration changes; it adds no
  polling or counters, so there is no steady-state CPU cost. CSIG tag processing
  runs in the ASIC pipeline; any data-plane impact is platform-specific and is
  measured during hardware qualification.
- **Serviceability and debug:** object status and reason in `STATE_DB`,
  shown in the Status and Reason columns of `show csig`; capability fields in
  `SWITCH_CAPABILITY|switch`, shown by `show csig capability`; error messages
  in the `orchagent` syslog; and the SAI calls recorded in `sairedis.rec`.

### 8. SAI API

No new SAI API is required. The design uses only standard SAI 1.18.0+
attributes:

| SAI attribute                                   | Usage                                                                                                     | `CONFIG_DB` field                                                  |
| ----------------------------------------------- | --------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| `SAI_TAM_INT_ATTR_TYPE`                         | Base attribute. `SAI_TAM_INT_TYPE_CSIG_COMPACT` (4-byte tag) or `SAI_TAM_INT_TYPE_CSIG_WIDE` (8-byte tag) | `CSIG_PROFILE` `tag_type`                                          |
| `SAI_TAM_INT_ATTR_DEVICE_ID`                    | Base attribute. uint32, default `0`; not carried in the CSIG tag                                          | `CSIG_PROFILE` `device_id`                                         |
| `SAI_TAM_INT_ATTR_INT_PRESENCE_TYPE`            | Base attribute. Always `SAI_TAM_INT_PRESENCE_TYPE_ETH_TYPE` for CSIG tag                                  | None (fixed by `CsigOrch`)                                         |
| `SAI_TAM_INT_ATTR_INLINE`                       | Base attribute. `true` updates the tag in the live packet; `false` processes a clone. Default `true`      | `CSIG_PROFILE` `inline`                                            |
| `SAI_TAM_INT_ATTR_ETH_TYPE_CODE_POINT`          | Base attribute. Compact/wide tag EtherType                                                                | `CSIG_PROFILE` `ether_type`                                        |
| `SAI_TAM_INT_ATTR_CSIG_SIGNAL_TYPE`             | ABW (bytes/s), ABW/C (percent), delay (ns), or NQD                                                        | `CSIG_PROFILE` `signal_type`                                       |
| `SAI_TAM_INT_ATTR_BW_TIME_INTERVAL`             | Time interval for bandwidth computation, in microseconds                                                  | `CSIG_PROFILE` `bw_time_interval`                                  |
| `SAI_TAM_INT_ATTR_QUANT_BANDS`                  | Band count                                                                                                | `CSIG_PROFILE` `quant_bands`                                       |
| `SAI_TAM_INT_ATTR_QUANT_BAND_ID`                | Compact band IDs                                                                                          | `CSIG_PROFILE` `quant_band_ids`                                    |
| `SAI_TAM_INT_ATTR_QUANT_BAND_UINT64_RANGE_LIST` | Compact band ranges, inclusive uint64, in the signal's unit                                               | `CSIG_PROFILE` `quant_band_ranges`                                 |
| `SAI_TAM_INT_ATTR_WIDE_QUANT_BASE_VALUE`        | Wide base; zero or a power of two                                                                         | `CSIG_PROFILE` `wide_quant_base_value`                             |
| `SAI_TAM_INT_ATTR_WIDE_QUANT_STEP_VALUE`        | Wide step; a power of two                                                                                 | `CSIG_PROFILE` `wide_quant_step_value`                             |
| `SAI_TAM_INT_ATTR_CSIG_D_BIT`                   | Set the D-bit on trimmed packets                                                                          | `CSIG_PROFILE` `csig_d_bit`                                        |
| `SAI_TAM_ATTR_TAM_BIND_POINT_TYPE_LIST`         | Always `SAI_TAM_BIND_POINT_TYPE_SWITCH`; set when the CSIG TAM object is created                          | None (fixed by `CsigOrch`)                                         |
| `SAI_TAM_ATTR_INT_OBJECTS_LIST`                 | TAM INT profiles in the CSIG TAM object                                                                   | `CSIG_GLOBAL` `profiles`                                           |
| `SAI_SWITCH_ATTR_TAM_OBJECT_ID`                 | Complete set of switch-bound TAM objects, written by `SwitchOrch`                                         | `CSIG_GLOBAL` `admin_status` (adds or removes the CSIG TAM object) |
| `SAI_PORT_ATTR_INT_DELETE`                      | CSIG strip-and-forward on egress                                                                          | `CSIG_PORT` `int_delete`                                           |
| `SAI_PORT_ATTR_INT_METADATA`                    | Port locator metadata                                                                                     | `CSIG_PORT` `int_metadata`                                         |
| `SAI_SWITCH_ATTR_MAX_CSIG_TIMERS`               | Maximum number of timers supported for bandwidth signal in use                                            | None (published to `STATE_DB` `MAX_CSIG_TIMERS`)                   |
| `SAI_SWITCH_ATTR_CSIG_BW_TIME_INTERVAL_IN_USEC` | List of supported bandwidth time intervals, in microseconds                                               | None (published to `STATE_DB` `CSIG_BW_TIME_INTERVAL_IN_USEC`)     |

The five base attributes are marked `MANDATORY_ON_CREATE | CREATE_ONLY` in
SAI, so `CsigOrch` supplies them on every TAM INT create.

### 9. Configuration and management

There is no breaking change to existing configuration.

#### 9.1. Manifest (if the feature is an Application Extension)

Not applicable. CSIG is a built-in SONiC feature.

#### 9.2. CLI/YANG model Enhancements

##### 9.2.1. YANG model

A new `sonic-csig.yang` module defines the `CSIG_PROFILE`, `CSIG_GLOBAL`, and
`CSIG_PORT` tables. Key constraints:

- `CSIG_PROFILE`:
  - `tag_type`, `signal_type`, and `quant_bands` are mandatory.
  - `bw_time_interval` applies only when `signal_type` is `abw` or `abwc`.
  - Compact profiles allow at most 32 bands, and `quant_band_ids` and
    `quant_band_ranges` must each contain `quant_bands` entries.
  - Wide profiles allow at most 1048576 bands and use `wide_quant_base_value`
    and `wide_quant_step_value` instead of band IDs and ranges.
- `CSIG_GLOBAL` has a single key, `GLOBAL`. `profiles` is a leafref to
  `CSIG_PROFILE`; enabling requires at least one profile.
- `CSIG_PORT` is keyed by a leafref to `PORT`.

##### 9.2.2. Config commands

```
config csig profile add <profile_name> --signal-type {abw|abwc|delay|nqd}
    --quant-bands <n>
    [--tag-type {compact|wide}]            (default: compact)
    [--device-id <uint32>]                 (default: 0)
    [--inline {true|false}]                (default: true)
    [--ether-type <uint16>]                (default: 0x9900)
    [--bw-time-interval <usec>]            (default: 128)
    [--quant-band-ids <id,id,...>]
    [--quant-band-ranges <min-max,min-max,...>]
    [--wide-quant-base-value <n>]          (default: 0)
    [--wide-quant-step-value <n>]          (default: 1)
    [--csig-d-bit {true|false}]            (default: false)
    [-n <namespace>]                       (default: all)
config csig profile delete <profile_name> [-n <namespace>]

config csig enable --profiles <name,name,...> [-n <namespace>]
config csig disable [-n <namespace>]

config csig port set <port_name>
    [--int-metadata <0-65535>]             (default: 0)
    [--int-delete {true|false}]            (default: false)
config csig port delete <port_name>
```

`config csig enable` and `config csig disable` replace the whole
`CSIG_GLOBAL|GLOBAL` entry: `enable` writes `admin_status=enabled` with the
given `profiles`, and `disable` writes `admin_status=disabled` with no
`profiles`, so a disabled `CSIG_GLOBAL` holds no profile references.

`config csig port set` requires at least one option. Options that are not
given keep their current value; the defaults apply only to a new entry.

On a multi-ASIC system, each ASIC namespace has its own `CSIG_*` tables, and
the commands write them through `config apply-patch` with an `/asicN` path
prefix:

- `profile add`, `profile delete`, `enable`, and `disable` write every ASIC
  namespace in one patch, so all ASICs share the same profiles and activation.
  `-n <namespace>` limits the change to one ASIC. `enable` fails if a listed
  profile is missing in any target namespace, and `profile delete` skips
  namespaces that do not have the profile.
- `port set` and `port delete` have no `-n` option. They write the namespace
  whose `PORT` table (for `port set`) or `CSIG_PORT` table (for `port delete`)
  contains the port.

On a single-ASIC system, `-n` is not used and paths have no prefix.

Example:

```
config csig profile add ABWC_COMPACT --signal-type abwc --quant-bands 4 \
    --quant-band-ids 0,1,2,3 --quant-band-ranges 0-24,25-49,50-74,75-100
config csig enable --profiles ABWC_COMPACT
config csig port set Ethernet0 --int-metadata 1
```

##### 9.2.3. Show commands

```
show csig config [-n <namespace>]
show csig profile [<profile_name>] [-n <namespace>]
show csig global [-n <namespace>]
show csig port [<port_name>] [-n <namespace>]
show csig capability [-n <namespace>]
```

Sample output:

```
admin@sonic:~$ show csig profile ABWC_COMPACT
+--------------+---------+----------+-------------+----------+----------------+--------------------+---------+------------+-------------------------+---------+----------+----------+
| Profile      | Tag     | Signal   |   Device ID | Inline   | EtherType      |   BW interval (us) |   Bands | Band IDs   | Band ranges             | D bit   | Status   | Reason   |
+==============+=========+==========+=============+==========+================+====================+=========+============+=========================+=========+==========+==========+
| ABWC_COMPACT | compact | abwc     |           0 | true     | 39168 (0x9900) |                128 |       4 | 0,1,2,3    | 0-24,25-49,50-74,75-100 | false   | ready    | -        |
+--------------+---------+----------+-------------+----------+----------------+--------------------+---------+------------+-------------------------+---------+----------+----------+

admin@sonic:~$ show csig profile ABWC_DBIT
+-----------+---------+----------+-------------+----------+----------------+--------------------+---------+------------+-------------------------+---------+-------------+-----------------------------------------------------+
| Profile   | Tag     | Signal   |   Device ID | Inline   | EtherType      |   BW interval (us) |   Bands | Band IDs   | Band ranges             | D bit   | Status      | Reason                                              |
+===========+=========+==========+=============+==========+================+====================+=========+============+=========================+=========+=============+=====================================================+
| ABWC_DBIT | compact | abwc     |           0 | true     | 39168 (0x9900) |                128 |       4 | 0,1,2,3    | 0-24,25-49,50-74,75-100 | true    | unsupported | CSIG D-bit update is not supported by this platform |
+-----------+---------+----------+-------------+----------+----------------+--------------------+---------+------------+-------------------------+---------+-------------+-----------------------------------------------------+

admin@sonic:~$ show csig global
+----------------+--------------------------+----------+----------+
| Admin status   | Profiles                 | Status   | Reason   |
+================+==========================+==========+==========+
| enabled        | ABW_COMPACT,ABWC_COMPACT | active   | -        |
+----------------+--------------------------+----------+----------+

admin@sonic:~$ show csig port
+-----------+----------------+--------------+----------+----------+
| Port      |   INT metadata | INT delete   | Status   | Reason   |
+===========+================+==============+==========+==========+
| Ethernet0 |              1 | false        | active   | -        |
+-----------+----------------+--------------+----------+----------+
| Ethernet8 |              2 | true         | active   | -        |
+-----------+----------------+--------------+----------+----------+

admin@sonic:~$ show csig capability
+-------------------------------+----------+
| Capability                    | Value    |
+===============================+==========+
| CSIG_ACL_CAPABLE              | false    |
+-------------------------------+----------+
| CSIG_BW_TIME_INTERVAL_IN_USEC | 128      |
+-------------------------------+----------+
| CSIG_COMPACT_CAPABLE          | true     |
+-------------------------------+----------+
| CSIG_D_BIT_CAPABLE            | false    |
+-------------------------------+----------+
| CSIG_SIGNAL_TYPES             | ABW,ABWC |
+-------------------------------+----------+
| CSIG_SWITCH_BIND_CAPABLE      | true     |
+-------------------------------+----------+
| CSIG_TAM_INT_CAPABLE          | true     |
+-------------------------------+----------+
| CSIG_WIDE_CAPABLE             | false    |
+-------------------------------+----------+
| MAX_CSIG_TIMERS               | 1        |
+-------------------------------+----------+
| PORT_INT_DELETE_CAPABLE       | true     |
+-------------------------------+----------+
| PORT_INT_METADATA_CAPABLE     | true     |
+-------------------------------+----------+
```

`show csig config` prints the profile, global, and port tables together.
`show csig` without a subcommand prints the usage help. The Status and Reason columns come from
`CSIG_PROFILE_TABLE`, `CSIG_GLOBAL_TABLE`, and `CSIG_PORT_TABLE` in
`STATE_DB`.

On a multi-ASIC system, each command reads the `CONFIG_DB` and `STATE_DB` of
every ASIC namespace, or only the one given with `-n`, and prints a
`Namespace asicN:` heading before each namespace's output.
`show csig capability` reads `SWITCH_CAPABILITY|switch` from each namespace's
`STATE_DB`, where that namespace's `CsigOrch` publishes it. With a profile or
port name, only namespaces that have that entry are shown.

The [Command Reference](https://github.com/sonic-net/sonic-utilities/blob/master/doc/Command-Reference.md)
will be updated with these commands.

#### 9.3. Config DB Enhancements

##### `CSIG_PROFILE|<name>`

| Field                   | Type                   | Meaning                                                                                                                                                          |
| ----------------------- | ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `tag_type`              | enum                   | `compact` or `wide`                                                                                                                                              |
| `device_id`             | uint32                 | Mandatory base TAM INT device identifier; default `0`                                                                                                            |
| `inline`                | boolean                | Mandatory base TAM INT inline mode; default `true`                                                                                                               |
| `ether_type`            | uint16 string          | Mandatory base TAM INT EtherType, decimal or hexadecimal; default `0x9900`                                                                                       |
| `signal_type`           | enum                   | `abw`, `abwc`, `delay`, or `nqd`                                                                                                                                 |
| `bw_time_interval`      | uint32                 | Microseconds for ABW or ABWC; default `128`                                                                                                                      |
| `quant_bands`           | uint32                 | Number of quantization bands                                                                                                                                     |
| `quant_band_ids`        | ordered list of uint16 | Compact band identifiers                                                                                                                                         |
| `quant_band_ranges`     | ordered list of string | Compact inclusive ranges in `<min>-<max>` form                                                                                                                   |
| `wide_quant_base_value` | uint32                 | Wide base, zero or a power of two                                                                                                                                |
| `wide_quant_step_value` | uint32                 | Wide step, a power of two                                                                                                                                        |
| `csig_d_bit`            | boolean                | Set the D-bit on packets this switch trims, so downstream switches do not update the signal value; requires packet trimming (`SWITCH_TRIMMING`); default `false` |

##### `CSIG_GLOBAL|GLOBAL`

| Field          | Type                  | Meaning                                                                                                      |
| -------------- | --------------------- | ------------------------------------------------------------------------------------------------------------ |
| `admin_status` | enum                  | `enabled` or `disabled`                                                                                      |
| `profiles`     | list of profile names | Profile names placed in the switch-bound CSIG TAM object; at most one per tag type and signal type (see 7.3) |

Remove a profile from `profiles`, or run `config csig disable` (which clears
`profiles`), before changing or deleting it.

##### `CSIG_PORT|<ifname>`

| Field | Type | Meaning |
|---|---|---|
| `int_delete` | boolean | Strip the CSIG tag from packets egressing this port (strip and forward); default `false` |
| `int_metadata` | uint16 | Locator metadata used by CSIG processing; default `0` |

##### Example

```json
{
    "CSIG_PROFILE": {
        "ABW_COMPACT": {
            "tag_type": "compact",
            "device_id": "0",
            "inline": "true",
            "ether_type": "0x9900",
            "signal_type": "abw",
            "bw_time_interval": "128",
            "quant_bands": "4",
            "quant_band_ids": ["0", "1", "2", "3"],
            "quant_band_ranges": [
                "0-12499999999",
                "12500000000-24999999999",
                "25000000000-37499999999",
                "37500000000-18446744073709551615"
            ],
            "csig_d_bit": "false"
        }
    },
    "CSIG_GLOBAL": {
        "GLOBAL": {
            "admin_status": "enabled",
            "profiles": ["ABW_COMPACT"]
        }
    },
    "CSIG_PORT": {
        "Ethernet0": {
            "int_delete": "false",
            "int_metadata": "1"
        }
    }
}
```

The example bands assume a 400G port. ABW is in bytes/s, so the port's
maximum is 400 Gbps / 8 = 50,000,000,000 bytes/s, split into four equal bands
with edges at 100, 200, and 300 Gbps. The last band ends at the uint64 maximum
(18446744073709551615) so the ranges cover the whole domain.

### 10. Warmboot and Fastboot Design Impact

**Warm reboot.**

- Stopping `orchagent` leaves CSIG objects in the ASIC; `CsigOrch` removes
  them only when their `CONFIG_DB` entry is deleted.
- On restart, `CsigOrch` replays `CSIG_PROFILE`, then `CSIG_GLOBAL`, then
  `CSIG_PORT` from `CONFIG_DB`, so the switch TAM binding is never attempted
  before its profiles exist. Entries waiting on a dependency or resource (for
  example, a `CSIG_PORT` entry whose port is not ready yet) stay `pending` and
  are retried.
- The vendor SAI must restore CSIG TAM, TAM INT, and port INT state with the
  same RIDs and without changing hardware behavior, so `syncd` can reconcile
  the replayed objects with the existing ones.

**Fast reboot.** No impact beyond cold boot. CSIG ASIC objects are not
preserved across fast reboot; `CsigOrch` recreates them from `CONFIG_DB` in the
same order after the ASIC is re-initialized, so CSIG tagging stops during the
outage and resumes once the profile, global, and port entries are applied.

**Existing warm reboot and fast reboot.** When CSIG is not configured,
`CsigOrch` creates no SAI objects, so existing warm reboot and fast reboot
behavior is unchanged.

### Warmboot and Fastboot Performance Impact

- CSIG adds no stalls, sleeps, or blocking I/O to the boot critical chain.
  `CsigOrch` runs in the existing `orchagent` select loop.
- No CPU-heavy processing such as template rendering is added to the boot
  path.
- No third-party dependency is updated.
- CSIG has no separate service or container to delay; `CsigOrch` is part of
  `orchagent`, and CSIG entries are processed after the ports and switch TAM
  dependencies are ready.
- No boot time degradation is expected, so no optimization is planned. The
  added work is small:
  - When CSIG is not configured, no CSIG SAI objects are created; the only
    added work is the SAI capability query and the `STATE_DB` capability
    publish, done once each time `orchagent` starts.
  - When CSIG is configured, replay adds at most one TAM create, one TAM INT
    create per profile, and two port attribute sets per `CSIG_PORT` entry.

### 11. Memory Consumption

- When compiled against SAI older than 1.18.0, `CsigOrch` is not built and
  uses no memory.
- When CSIG is not configured, `CsigOrch` holds only capability data and
  empty caches, and memory does not grow.
- When CSIG is configured, memory scales with the number of profiles, selected
  profiles, and configured ports. `CsigOrch` caches each in a small in-memory
  map or set, bounded by the profile limit and the port count.

### 12. Restrictions/Limitations

- Phase 1 supports whole-switch activation only; ACL-based selective CSIG is
  deferred to Phase 2.
- Requires SAI 1.18.0 or newer across headers, metadata, sairedis, syncd, and
  the vendor SAI.
- A profile that is selected by an enabled `CSIG_GLOBAL` (or, in Phase 2, used
  by an ACL rule) cannot be replaced or deleted. Remove it from `CSIG_GLOBAL`
  `profiles` first; until then the profile shows `in-use` and the change is
  retried.
- Per-port configuration applies to physical ports only.

### 13. Testing Requirements/Design

#### 13.1. Unit Test cases

- YANG validation: valid and invalid profiles, band count and list length
  constraints, `when` conditions, `GLOBAL` key, and leafrefs.
- `CsigOrch` parsing and validation of all profile fields, including uint64
  range parsing and coverage without overflow at `UINT64_MAX`.
- Capability gating: unsupported attributes, enums, and intervals.
- Profile lifecycle: create, create-then-remove replacement, and protection of
  active/referenced profiles.
- Global lifecycle: enable, update, disable, and rollback on SAI failure.
- Port lifecycle: transactional metadata/delete writes, rollback, default
  restore on delete, and reapply after port recreation.
- `SwitchOrch` registry: deterministic union, rollback after failed SET, and
  coexistence of CSIG, HFTel, and sFlow owners.
- Failure classification: retry versus permanent rejection.
- CLI: `config csig` and `show csig` command handling.

#### 13.2. System Test cases

- Cold boot, `config reload`, `swss` restart, and warm restart with CSIG
  configured.
- Warm reboot and fast reboot with CSIG configured, with CSIG not configured,
  and on a platform without CSIG support: control-plane and data-plane downtime
  stay within the existing limits, and any configured CSIG state is restored
  afterward.
- Packet trimming with `csig_d_bit=true`: with `SWITCH_TRIMMING` configured,
  trimmed CSIG-tagged packets carry the D-bit and the configured trimming DSCP;
  without it, no packet carries the D-bit.
- Dynamic port breakout: the `CSIG_PORT` entries of the affected ports are
  removed without leaving stale CSIG state, and `CSIG_PORT` entries added for
  the new ports are applied.
- Unsupported hardware: configuration is rejected with a reason and no
  partial ASIC state.
- Multi-ASIC replay with namespace-local state.
- Hardware qualification: encoded compact ABW/ABWC values, intervals,
  metadata, INT deletion, and coexistence with HFTel and sFlow drop monitor.

### 14. Open/Action items - if any

- **Phase 2, selective ACL activation:** add the CSIG ACL match fields to the
  SONiC ACL schema and `AclOrch`, so profiles apply to selected traffic
  instead of the whole switch. This also removes the limit of one active
  profile per tag type and signal type in 7.3. Out of scope for this HLD (see
  section 2).
- **CSIG EtherType:** UEC and IEEE have not assigned CSIG EtherTypes.
  `ether_type` is configurable and defaults to `0x9900` until a standard value
  exists.