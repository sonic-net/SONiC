# Dynamic Update of LACP Parameters on PortChannels — HLD

## Table of Contents

1. [Revision](#1-revision)
2. [Scope](#2-scope)
3. [Definitions and Abbreviations](#3-definitions-and-abbreviations)
4. [Overview](#4-overview)
5. [Requirements](#5-requirements)
6. [Architecture](#6-architecture)
7. [High-Level Design](#7-high-level-design)
8. [Configuration and Management](#8-configuration-and-management)
9. [Error Handling](#9-error-handling)
10. [Serviceability and Debug](#10-serviceability-and-debug)
11. [Warm Boot / Upgrade](#11-warm-boot--upgrade)
12. [Restrictions and Limitations](#12-restrictions-and-limitations)
13. [Dependencies](#13-dependencies)
14. [Testing](#14-testing)

## 1. Revision

| Rev | Date       | Author                  | Change Description |
|-----|------------|-------------------------|--------------------|
| 0.1 | 2026-12-01 | Varuna Mayya (Nokia)    | Initial version    |
| 0.2 | 2026-12-07 | Varuna Mayya (Nokia)    | Add `show interfaces portchannel lacp-mode \| min-links \| fallback \| fast-rate`, which show the values teamd is running with (STATE_DB) |
| 0.3 | 2026-12-18 | Varuna Mayya (Nokia)    | The runtime update covers all five options, including `active` (LACP mode). SONiC#2676 is reduced to setting `active` when the PortChannel is created; its runtime update, the `runner.active` setter and `config` / `show` `lacp-mode` are part of this design. One libteam patch (`0024`) adds all setters |

## 2. Scope

This document describes how the LACP parameters of an existing PortChannel are
changed at runtime, without removing and recreating the PortChannel and without
flapping its members.

The parameters covered are:

| CONFIG_DB field (`PORTCHANNEL`) | teamd runner option | Meaning |
|---------------------------------|---------------------|---------|
| `active` | `runner.active` | LACP activity mode (active / passive) |
| `min_links` | `runner.min_ports` | Minimum number of selected members for the PortChannel to be up |
| `fallback` | `runner.fallback` | LACP fallback |
| `fallback_timeout` | `runner.fallback_timeout` | Time a member waits in DEFAULTED state before fallback is allowed |
| `fast_rate` | `runner.fast_rate` | LACP timeout (fast = 1 s, slow = 30 s LACPDU interval from the partner) |

The `active` field itself (CONFIG_DB field, YANG leaf, `teammgrd` passing it to
teamd when the PortChannel is created, and `config portchannel add --lacp-mode`)
is introduced by [SONiC#2676](https://github.com/sonic-net/SONiC/pull/2676).
Until this design is implemented, a change of `active` on an existing
PortChannel is not applied (delete and re-create the PortChannel, as for the
other fields). This design applies the change at runtime, for `active` and the
other four options, with one mechanism: the `LagRunnerAttrs` cache and
`setLagRunnerAttrs()` in teammgrd, and the work-queue based setter pattern in
libteam.

In scope:

| Repository | Component | Change |
|------------|-----------|--------|
| sonic-buildimage | `src/libteam` | New patch `0024`: runtime setters in the teamd LACP runner for `active`, `min_ports`, `fallback`, `fallback_timeout` and `fast_rate` |
| sonic-buildimage | `src/sonic-yang-models` | `fallback_timeout` may stay configured while fallback is disabled; `Configuration.md` documents runtime changes |
| sonic-swss | `cfgmgr/teammgr.cpp`, `cfgmgr/teammgr.h` | teammgrd applies changed fields to the running teamd instance, and recreates the PortChannel only when teamd is gone |
| sonic-swss | `tlm_teamd` | Export `runner.min_ports` to STATE_DB |
| sonic-utilities | `config/main.py` | `config portchannel lacp-mode \| min-links \| fallback \| fallback-timeout \| fast-rate` |
| sonic-utilities | `show/interfaces/portchannel.py` | `show interfaces portchannel lacp-mode \| min-links \| fallback \| fast-rate`: show the values teamd is running with, read from STATE_DB |
| sonic-mgmt-common | `translib/transformer/xfmr_lacp.go`, `models/yang/extensions/openconfig-lacp-deviation.yang` | `config/lacp-mode`, `config/fallback-timeout` and `state/fallback-timeout`, mapped to `active`, `fallback_timeout` and `runner.fallback_timeout`. Implemented in sonic-mgmt-common#298 and described here because they need the runtime update to take effect without a recreate |

Out of scope:

- Other PortChannel attributes that are already applied at runtime (`admin_status`,
  `mtu`, `tpid`, `system_mac`, `lacp_key` handling, members).
- Per-member LACP parameters.

## 3. Definitions and Abbreviations

| Term | Definition |
|------|------------|
| LACP | Link Aggregation Control Protocol (IEEE 802.1AX) |
| LACPDU | LACP Protocol Data Unit |
| LAG / PortChannel | Link Aggregation Group |
| teamd | The libteam daemon that runs the LACP state machines for each PortChannel |
| teamdctl | CLI to query and change the state of a running teamd instance |
| teammgrd | SWSS daemon that creates and configures teamd instances from CONFIG_DB |
| tlm_teamd | SWSS daemon that exports the teamd state to STATE_DB |
| CURRENT / DEFAULTED | LACP receive machine states. CURRENT: LACPDUs are being received from the partner. DEFAULTED: no LACPDU received; partner information is defaulted |
| Fallback | A PortChannel in fallback brings up one member without an LACP partner |
| GCU | Generic Config Updater (`config apply-patch`) |

## 4. Overview

Today the LACP runner options of a PortChannel are given to teamd only on the
command line, when teammgrd starts the teamd instance. teammgrd ignores later
changes to `min_links`, `fallback`, `fallback_timeout`, `fast_rate` and
`active` in CONFIG_DB. To change any of them, the operator has to remove the
members, delete the PortChannel, recreate it with the new values and add the
members again. That takes the PortChannel down along with all the L2 and L3
configuration that depends on it.

teamd already lets a few runtime values be changed with
`teamdctl <lag> state item set`, but the LACP runner does not provide setters
for these options.

This feature:

1. Adds runtime setters for these options to the teamd LACP runner (libteam
   patch).
2. Makes teammgrd apply changed fields to the running teamd instance.
3. Adds CLI commands, and enables the OpenConfig leaves, to change the fields on
   an existing PortChannel.

The PortChannel netdev, its SAI objects, its members and its dependent
configuration are not touched. Members only change LACP state if the protocol
requires it (for example, a passive PortChannel facing a passive partner stops
exchanging LACPDUs).

This design builds on:

- LACP fallback timeout and single-member fallback election
  ([SONiC#2558](https://github.com/sonic-net/SONiC/pull/2558)).
- LACP activity mode (`active`) ([SONiC#2676](https://github.com/sonic-net/SONiC/pull/2676)).
- OpenConfig LACP ([SONiC#2664](https://github.com/sonic-net/SONiC/pull/2664),
  [sonic-mgmt-common#298](https://github.com/sonic-net/sonic-mgmt-common/pull/298)).

## 5. Requirements

### 5.1 Functional

1. `active`, `min_links`, `fallback`, `fallback_timeout` and `fast_rate` can be
   changed on an existing PortChannel.
2. A change is applied without recreating the teamd instance, the PortChannel
   netdev or its SAI LAG / LAG member objects.
3. Removing a field from CONFIG_DB restores the default value of that option.
4. Only the options whose value changed are sent to teamd.
5. A change that teamd cannot apply while it is running is retried. If teamd
   is no longer running (its process is gone and the PortChannel netdev does
   not exist), the PortChannel is recreated with the new values and its members
   are added again, so the configuration never stays unapplied.
6. `fallback_timeout` keeps its value while fallback is disabled, and is used
   again when fallback is re-enabled.
7. The running values are visible in STATE_DB (`LAG_TABLE`), including
   `runner.min_ports`, and through `show interfaces portchannel` subcommands
   for each option ([7.5.1](#751-show-commands)).
8. The fields can be changed through CONFIG_DB, GCU, the CLI and the management
   framework (REST / gNMI).

### 5.2 Non-functional

1. No change to SAI, orchagent or syncd.
2. No new CONFIG_DB fields. The `sonic-portchannel` YANG model only relaxes
   the condition on `fallback_timeout` (see [7.1](#71-config_db-and-yang)).
3. Backward compatible with existing `config_db.json` files.

## 6. Architecture

No new components are added.

```
 config portchannel <option>    config_db.json / GCU     REST / gNMI (mgmt-framework)
            |                          |                          |
            v                          v                          v
 +------------------------------------------------------------------------------+
 | CONFIG_DB  PORTCHANNEL|PortChannelN                                          |
 |   active, min_links, fallback, fallback_timeout, fast_rate                   |
 +------------------------------------------------------------------------------+
            |
            v
 teammgrd (sonic-swss)
   new LAG      : teamd -t PortChannelN -c '{"runner": {...}}'      (unchanged)
   existing LAG : teamdctl PortChannelN state item set runner.<option> <value>
            |
            v
 teamd LACP runner (libteam patch)
   setter -> work queue -> update member state machines, send LACPDU
            |
            v
 tlm_teamd  <-- teamdctl state dump --
            |
            v
 STATE_DB  LAG_TABLE|PortChannelN  runner.active, runner.min_ports, runner.fallback,
                                   runner.fallback_timeout, runner.fast_rate
```

## 7. High-Level Design

### 7.1 CONFIG_DB and YANG

No new fields. The existing fields are used:

| Field | Values | Default when absent |
|-------|--------|---------------------|
| `active` | `true` / `false` | `true` |
| `min_links` | 1..1024 | 1 (teamd `min_ports`) |
| `fallback` | `true` / `false` | `false` |
| `fallback_timeout` | 1..300 seconds; requires `fallback` to be configured | 90 when fallback is enabled |
| `fast_rate` | `true` / `false` | `false` |

SONiC#2558 defines `fallback_timeout` with `when` fallback is `true` and
`default 90`. With that model, disabling fallback has to remove the timeout in
the same write, so the operator loses the configured value every time fallback
is toggled. This design changes the leaf as follows:

```yang
leaf fallback_timeout {
    must "../fallback = 'true' or ../fallback = 'True' or "
       + "../fallback = 'false' or ../fallback = 'False'" {
        error-message "fallback_timeout requires fallback to be configured.";
        error-app-tag fallback-timeout-requires-fallback;
    }
    type uint16 {
        range 1..300;
    }
}
```

- `when` is replaced by `must`: the timeout requires `fallback` to be present,
  but it may stay configured while `fallback` is `false`. teamd uses it again
  when fallback is re-enabled.
- `default 90` is removed. The default is applied by teammgrd and teamd when
  fallback is enabled without a timeout. A leaf default under a `when` was also
  rejected by CVL in the management framework: CVL adds the default to the data
  tree and then fails the `when` check whenever fallback is absent or `false`,
  so every translib write to `PORTCHANNEL` failed.

`src/sonic-yang-models/doc/Configuration.md` is updated to say that these
fields can be changed on an existing PortChannel, that removing a field
restores its default, and that `fallback_timeout` is kept while fallback is
disabled.

### 7.2 teamd LACP runner (libteam patch)

A new patch, `0024-libteam-Add-runtime-LACP-runner-option-setters.patch`, is
added on top of the fallback patches from SONiC#2558 (`0020`, `0022`) and the
teamd serviceability patch (`0023`). It adds a `.setter` to the existing
`active`, `fast_rate`, `fallback` and `fallback_timeout` entries of
`lacp_state_vals`, and a setter for `runner.min_ports`, which `0023` exposes as
a state value. The options can then be changed with:

```
teamdctl <lag> state item set runner.<option> <value>
```

The setter only validates and stores the request. The change itself is done
from the teamd work queue (`teamd_workq`), so the member state machines are
not updated from inside the control (D-Bus / unix socket) handler.

| Option | Validation | What the work item does |
|--------|------------|-------------------------|
| `runner.active` | boolean | Re-evaluates the periodic LACPDU timer of every member, updates the actor state and sends an LACPDU with the new activity bit |
| `runner.fast_rate` | boolean | Re-arms the partner timeout of CURRENT members, updates the actor state and sends an LACPDU with the new timeout bit, so the partner changes its transmit rate |
| `runner.fallback` | boolean | Enabling: if the stored timeout is 0 (fallback was disabled when teamd started), it is set to the default of 90 s; DEFAULTED members restart their fallback timer. Disabling: the timeout is set to 0, and DEFAULTED members cancel the timer and clear their fallback-ready flag. In both cases the single fallback member is re-elected and the aggregator is updated on every member |
| `runner.fallback_timeout` | 1..300 | Stores the value. If fallback is enabled, DEFAULTED members that are still waiting restart their timer with the new value. Members that are already fallback-ready are not affected |
| `runner.min_ports` | 1..1024 | Re-evaluates the PortChannel carrier |

Members in CURRENT state are not reset by any setter, so traffic on an
aggregated PortChannel continues while the options change. The exception is
when the new value makes the protocol stop working with the partner, for
example both sides passive: neither side sends LACPDUs, so the partner timeout
expires and the members are deselected.

### 7.3 teammgrd (sonic-swss)

#### 7.3.1 Applying changes

`TeamMgr::doLagTask()` already receives a SET for every change to
`PORTCHANNEL|<lag>`. For an existing PortChannel it previously applied only
`admin_status`, `mtu`, `tpid` and the MAC address. It now also applies the LACP
runner options.

1. The task reads the current CONFIG_DB entry (`m_cfgLagTable.get()`), falling
   back to the task fields. A queued task can still carry a value that has
   since been removed from CONFIG_DB (for example `min_links` was 2 when the
   task was queued and was deleted afterwards). Reading the entry again means
   the removed field is treated as absent and gets its default, instead of the
   stale value being applied.
2. `active`, `min_links`, `fallback`, `fallback_timeout` (90 if unset) and
   `fast_rate` are collected in a `LagRunnerAttrs` struct, which is the unit
   that is compared, applied and cached.
3. New PortChannel: `addLag()` builds the teamd configuration as today, and the
   values are cached in `m_lagRunnerAttrs[alias]`.
4. Existing PortChannel: the new values are compared with the cached ones and
   only changed options are sent with
   `teamdctl <lag> state item set runner.<option> <value>`, by
   `setLagRunnerAttrs()`, in this order: `runner.active`, `runner.min_ports`
   (`min_links`, or 1 if unset), `runner.fallback`, `runner.fallback_timeout`,
   `runner.fast_rate`.
   If a call fails, the task stays in the queue and is retried. The cache is
   updated after each option, so a retry only sends the options that were not
   applied yet.
5. `runner.fallback_timeout` is only sent while fallback is enabled. It is sent
   when the timeout changes and every time fallback is re-enabled, because
   teamd clears its timeout when fallback is disabled. A timeout changed while
   fallback is disabled is therefore applied when fallback is enabled again.
6. On DEL, the cache entries are removed together with the PortChannel.

#### 7.3.2 Recovery

Recreating the teamd instance deletes and recreates the PortChannel netdev.
orchagent then removes the SAI LAG and LAG members, and every dependent object
(VLAN membership, router interface, IP addresses, ACL bindings, BGP sessions).
teammgrd therefore uses `teamdctl` for every change, and retries it if it fails.
It recreates the PortChannel only when teamd is gone:

| Condition | Action |
|-----------|--------|
| teamd is not running (`/var/run/teamd/<lag>.pid` missing or the process is gone) and the PortChannel netdev does not exist | No `teamdctl` call is attempted. The PortChannel is recreated with the new values, including `active` |
| teamd is not running but the netdev still exists | Treated as running; the change is applied with `teamdctl` |
| `teamdctl state item set` fails for any option while teamd is running | The task is retried. The PortChannel is not recreated |

Retrying alone is not enough, because a `teamdctl` call to a teamd that has
exited fails on every retry. The PortChannel then stays down with stale
configuration until teammgrd is restarted. The teamd-gone check above ends that
loop by recreating the PortChannel.

A recreate runs `removeLag()`, `addLag()` with the new values and then
`resyncLagMembers()`, which adds every `PORTCHANNEL_MEMBER` of the PortChannel
again. The following changes make this reliable:

- `addLag()` waits up to 2 s for the PortChannel netdev to appear after
  `teamd -d` returns, so `admin_status` and `mtu` are not applied before the
  device exists.
- `removeLag()` sends SIGTERM to teamd, waits up to 2 s for it to exit and then
  sends SIGKILL, removes the PID file, detaches the remaining members
  (`ip link set <member> nomaster`) and deletes the PortChannel netdev. A
  leftover netdev or PID file does not block the next `teamd -r`.
- `addLagMember()` skips a member only if it is enslaved and teamd knows it
  (`teamdctl <lag> state dump`). A member that is still enslaved in the kernel
  but unknown to teamd is detached and added again. A "does not exist" error
  from `teamdctl port add` is retried.
- `setLagAdminStatus()` and `setLagMtu()` return an error instead of throwing,
  and the task is retried until the netdev is ready.
- If `addLag()` fails during a recreate, the PortChannel is removed and marked;
  the next retry creates it again and adds its members.

### 7.4 STATE_DB and telemetry (`tlm_teamd`)

`tlm_teamd` already exports `runner.active`, `runner.fallback`,
`runner.fallback_timeout` and `runner.fast_rate` from the teamd state dump to
`STATE_DB LAG_TABLE|<lag>`. Because teamd updates its state, these fields
reflect runtime changes without any change.

`runner.min_ports` is added to `values_store.h`, so that `min_links` changes
can also be checked in STATE_DB.

### 7.5 CLI (sonic-utilities)

New `config portchannel` subcommands change one option of an existing
PortChannel:

| Command | CONFIG_DB change |
|---------|------------------|
| `config portchannel lacp-mode <lag> (active \| passive)` | `active` = `true` / `false` |
| `config portchannel min-links <lag> <1-1024>` | `min_links` |
| `config portchannel fallback <lag> true [--fallback-timeout <1-300>]` | `fallback` = `true`; `fallback_timeout` if given, otherwise the configured timeout is kept, or 90 is written if there is none |
| `config portchannel fallback <lag> false` | `fallback` = `false`; `fallback_timeout` is kept |
| `config portchannel fallback-timeout <lag> <1-300>` | `fallback_timeout`; requires `fallback` to be configured. If fallback is `false`, the command prints that the timeout takes effect when fallback is enabled |
| `config portchannel fast-rate <lag> (true \| false)` | `fast_rate` |

The commands:

- check that the PortChannel name is valid and the PortChannel exists;
- merge the change into the existing entry and write the whole entry through
  `ValidatedConfigDBConnector.set_entry()`, so that the YANG validation applies;
- skip the write if nothing changes;
- reject `fallback false --fallback-timeout <n>`, and `fallback-timeout` on a
  PortChannel without `fallback` configured.

The existing `config portchannel add` options are unchanged. As in the fallback
timeout design ([SONiC#2558](https://github.com/sonic-net/SONiC/pull/2558)),
`--fallback-timeout` is valid only with `--fallback true`. That design enforces
the rule through the `when` condition of `fallback_timeout` in the YANG model.
This design relaxes that condition (see [7.1](#71-config_db-and-yang)), so the
CLI checks it as well: `add --fallback-timeout` without `--fallback true` fails
with `--fallback-timeout requires --fallback true`, and nothing is written.

#### 7.5.1 Show commands

`show interfaces portchannel` changes from a command to a command group. Without
a subcommand it behaves as before (the summary of port channels). The new
subcommands show one option each, for all PortChannels or for the one that is
given:

| Command | STATE_DB field (`LAG_TABLE`) | Output column |
|---------|------------------------------|---------------|
| `show interfaces portchannel lacp-mode [<lag>]` | `runner.active` | `LACP Mode` (`active` / `passive`) |
| `show interfaces portchannel min-links [<lag>]` | `runner.min_ports` | `Min Links` |
| `show interfaces portchannel fallback [<lag>]` | `runner.fallback`, `runner.fallback_timeout` | `Fallback`, `Fallback Timeout` (seconds) |
| `show interfaces portchannel fast-rate [<lag>]` | `runner.fast_rate` | `Fast Rate` |

The values are read from STATE_DB, which `tlm_teamd` fills from the running
teamd ([7.4](#74-state_db-and-telemetry-tlm_teamd)). They are not read from
CONFIG_DB. After a `config portchannel` change, the show command therefore
shows the value teamd is using, and a change that teammgrd has not applied
(for example, a failed update that is being retried) is visible as the old
value. A PortChannel that is in CONFIG_DB but has no `LAG_TABLE` entry (for
example, teamd is not running) is shown as `N/A`. A subcommand with the name of
a PortChannel that is not in CONFIG_DB fails with
`No such PortChannel interface: <lag>`. The commands support `-n/--namespace`
and `-d/--display` as the summary does, and collect the values of every
namespace on a multi-ASIC system.

Example:

```
admin@sonic:~$ show interfaces portchannel fallback
PortChannel    Fallback      Fallback Timeout
-------------  ----------  ------------------
PortChannel1   true                        70
PortChannel2   false                        0
admin@sonic:~$ show interfaces portchannel lacp-mode PortChannel1
PortChannel    LACP Mode
-------------  -----------
PortChannel1   active
```

Relation to the `show portchannel` command of the fallback timeout design
([SONiC#2558](https://github.com/sonic-net/SONiC/pull/2558),
[sonic-utilities#4971](https://github.com/sonic-net/sonic-utilities/pull/4971)):
that command is generated from the `sonic-portchannel` YANG model and lists the
PortChannel configuration in CONFIG_DB (`FALLBACK`, `FALLBACK TIMEOUT`,
`FAST RATE`, and others). It shows what is configured. The commands above show
what teamd is running with. They do not replace each other: with runtime
updates the two can differ for a moment, or for as long as a change cannot be
applied, and the difference is the information the operator needs.

### 7.6 Management framework (sonic-mgmt-common)

#### 7.6.1 OpenConfig transformer

`/openconfig-lacp:lacp/interfaces/interface/config` already maps `interval`
(`fast_rate`), `system-id-mac` (`system_mac`) and `fallback` (`fallback`).
The following leaves are added:

| OpenConfig leaf | CONFIG_DB / STATE_DB |
|-----------------|----------------------|
| `config/lacp-mode` (`ACTIVE` / `PASSIVE`) | `PORTCHANNEL` `active` (`true` / `false`) |
| `config/fallback-timeout` | `PORTCHANNEL` `fallback_timeout` |
| `state/fallback-timeout` | `LAG_TABLE` `runner.fallback_timeout` (not reported when 0, that is, when fallback is disabled) |

`state/lacp-mode` already maps to `runner.active`.

Set rules:

- `fallback-timeout` is accepted only if fallback is enabled, either in the
  same request or in CONFIG_DB. Otherwise the request fails with an
  invalid-argument error.
- `fallback-timeout` must be 1..300.
- Setting `fallback` to `false` keeps `fallback_timeout`.
- Setting `fallback` to `true` without `fallback-timeout` keeps the configured
  timeout, or writes 90 if none is configured.
- On REPLACE of `config`, an absent `lacp-mode` writes `active: true`, as an
  absent `interval` writes `fast_rate: false`.

`active` and `fallback_timeout` are added to the PORTCHANNEL fields owned by the
LACP transformer, so a DELETE of `config` removes them as well.

`config/lacp-mode`, `config/fallback-timeout` and `state/fallback-timeout` are
supported by [sonic-mgmt-common#298](https://github.com/sonic-net/sonic-mgmt-common/pull/298)
and are not listed in `openconfig-lacp-deviation.yang`. The OpenConfig LACP HLD
([SONiC#2664](https://github.com/sonic-net/SONiC/pull/2664)) lists the
remaining deviations (system priority only).

`config/fallback-timeout` reports the configured value, also while fallback is
disabled. `state/fallback-timeout` reports the value teamd uses, so it is not
reported while fallback is disabled.

Because teammgrd applies changes at runtime, all of these leaves, and
`interval`, take effect on an existing PortChannel without a recreate.

## 8. Configuration and Management

### 8.1 CLI

```
config portchannel lacp-mode <portchannel_name> (active | passive)
config portchannel min-links <portchannel_name> <1-1024>
config portchannel fallback <portchannel_name> (true | false) [--fallback-timeout <1-300>]
config portchannel fallback-timeout <portchannel_name> <1-300>
config portchannel fast-rate <portchannel_name> (true | false)
```

Example:

```
admin@sonic:~$ sudo config portchannel lacp-mode PortChannel0001 passive
admin@sonic:~$ sudo config portchannel fallback PortChannel0001 true --fallback-timeout 30
admin@sonic:~$ sudo config portchannel fallback-timeout PortChannel0001 60
admin@sonic:~$ sudo config portchannel fast-rate PortChannel0001 true
admin@sonic:~$ sudo config portchannel min-links PortChannel0001 2
admin@sonic:~$ sudo config portchannel fallback PortChannel0001 false
```

The running values can be checked with:

```
show interfaces portchannel lacp-mode [<portchannel_name>]
show interfaces portchannel min-links [<portchannel_name>]
show interfaces portchannel fallback [<portchannel_name>]
show interfaces portchannel fast-rate [<portchannel_name>]
```

(see [7.5.1](#751-show-commands)), or with `teamdctl <lag> state dump` and
STATE_DB.

### 8.2 config_db.json and GCU

The fields can be changed with `config apply-patch`, for example:

```json
[
    {"op": "add", "path": "/PORTCHANNEL/PortChannel0001/fast_rate", "value": "true"},
    {"op": "remove", "path": "/PORTCHANNEL/PortChannel0001/min_links"}
]
```

Removing a field restores its default ([7.1](#71-config_db-and-yang)).
`fallback_timeout` can stay in CONFIG_DB when a patch disables fallback.

### 8.3 Management framework (REST / gNMI)

Example (gNMI / REST PATCH):

```
PATCH /restconf/data/openconfig-lacp:lacp/interfaces/interface=PortChannel0001/config
{
  "openconfig-lacp:config": {
    "lacp-mode": "PASSIVE",
    "interval": "FAST",
    "fallback": true,
    "fallback-timeout": 30
  }
}
```

## 9. Error Handling

| Condition | Behavior |
|-----------|----------|
| teamd is not running and the PortChannel netdev is gone | teammgrd recreates the PortChannel with the new values and adds its members again ([7.3.2](#732-recovery)) |
| `teamdctl state item set` fails while teamd is running | teammgrd logs an error and retries the task; options already applied are not sent again; the PortChannel is not recreated. The `admin_status` and `mtu` updates for this PortChannel wait until the runner options are applied |
| teamd rejects a value (out of range) | Same as above. The CLI and YANG validation prevent such values in normal operation |
| Recreate: teamd fails to start | The task is retried; members are added once the PortChannel is created |
| CLI: PortChannel does not exist or invalid name | Command fails, CONFIG_DB is not changed |
| CLI: `fallback-timeout` without fallback configured | `Fallback is not configured on <lag>...`; CONFIG_DB is not changed |
| CLI: `fallback-timeout` while fallback is `false` | Timeout is stored; `Fallback is disabled on <lag>; the timeout takes effect when fallback is enabled.` |
| YANG: `fallback_timeout` without `fallback` | `fallback_timeout requires fallback to be configured.` |
| CLI: `fallback false --fallback-timeout <n>` | Command fails |
| CLI / GCU: YANG validation failure | `Invalid configuration for <lag>: <reason>` |
| OpenConfig: `fallback-timeout` while fallback is not enabled | Invalid-argument error |
| OpenConfig: `fallback-timeout` out of 1..300 | Invalid-argument error |
| `min_links` raised above the number of selected members | PortChannel carrier goes down, as it would at creation. This is expected and not caused by a recreate |
| PortChannel changed to passive while the partner is passive | LACPDUs stop and the members are deselected once the partner timeout expires. This is expected 802.1AX behavior |

## 10. Serviceability and Debug

- teammgrd logs every applied option at NOTICE level:
  `Set runner.<option>=<value> on port channel <lag>`, and every failure at
  ERROR level (`... will retry`). A recreate is logged as
  `teamd for <lag> is not running, recreating LAG`.
- `show interfaces portchannel lacp-mode | min-links | fallback | fast-rate`
  show the running values from STATE_DB. If a value shown there differs from
  CONFIG_DB, teammgrd has not applied the change yet: check its log for the
  retry message.
- `teamdctl <lag> state dump` and `teamdctl <lag> state item get runner.<option>`
  show the running values directly from teamd.
- `redis-cli -n 6 HGETALL "LAG_TABLE|<lag>"` shows `runner.active`,
  `runner.min_ports`, `runner.fallback`, `runner.fallback_timeout` and
  `runner.fast_rate`.
- The teamd PID (`/var/run/teamd/<lag>.pid`), the SAI LAG OID and the LAG member
  OIDs in ASIC_DB stay the same across a change that was applied with
  `teamdctl`. They change only after a recreate.

## 11. Warm Boot / Upgrade

- Warm boot: teammgrd starts teamd from CONFIG_DB with the current values, as
  today. The runtime-change path is used only for changes made after the
  PortChannel exists, so warm boot behavior is unchanged.
- teammgrd restart: the runner option cache is rebuilt when the PortChannels
  are created again from CONFIG_DB.
- Upgrade: no new CONFIG_DB fields; no db_migrator change. The relaxed
  `fallback_timeout` condition accepts every configuration the previous model
  accepted.
- Downgrade: older images ignore changes to these fields until the PortChannel
  is recreated (current behavior).

## 12. Restrictions and Limitations

1. The setters need the libteam patch from this design. With an unpatched teamd,
   `teamdctl state item set` fails and teammgrd keeps retrying the task. The
   `admin_status` and `mtu` updates for that PortChannel are blocked meanwhile.
   Both run in the same container image, so a version mismatch is not expected.
2. `fallback_timeout` stays in CONFIG_DB while fallback is disabled, but teamd
   clears its timeout until fallback is enabled again. `state/fallback-timeout`
   and `LAG_TABLE` `runner.fallback_timeout` therefore show 0 or nothing while
   fallback is disabled.
3. A new `fallback_timeout` only restarts the timer of DEFAULTED members that
   are still waiting. A member that is already fallback-ready (DEFAULTED, with
   the fallback timeout already expired, so it can be elected as the single
   fallback member) keeps its state.
4. Changing an option can change LACP state when the protocol requires it (see
   [9](#9-error-handling)). The PortChannel is only recreated when teamd is
   gone ([7.3.2](#732-recovery)).
5. The OpenConfig `fallback-timeout` leaf can only be set while fallback is
   enabled; the CLI also accepts it while fallback is `false`.
6. The `show interfaces portchannel` option commands read STATE_DB, which
   `tlm_teamd` updates from the teamd state. A value can lag behind a
   `config portchannel` change until `tlm_teamd` has refreshed it, and is `N/A`
   while the PortChannel has no `LAG_TABLE` entry.

## 13. Dependencies

| Item | Link |
|------|------|
| LACP fallback timeout and election HLD | [SONiC#2558](https://github.com/sonic-net/SONiC/pull/2558) |
| libteam fallback patches, YANG `fallback_timeout` (relaxed in this design) | [sonic-buildimage#30162](https://github.com/sonic-net/sonic-buildimage/pull/30162), [sonic-buildimage#30168](https://github.com/sonic-net/sonic-buildimage/pull/30168) |
| teammgrd / tlm_teamd `fallback_timeout` | [sonic-swss#5015](https://github.com/sonic-net/sonic-swss/pull/5015) |
| CLI `--fallback-timeout` | [sonic-utilities#4971](https://github.com/sonic-net/sonic-utilities/pull/4971) |
| teamd serviceability (libteam `0023`, `tlm_teamd` export of `runner.min_ports`, `show interfaces portchannel info`) | [sonic-swss#3779](https://github.com/sonic-net/sonic-swss/pull/3779), [sonic-utilities#3994](https://github.com/sonic-net/sonic-utilities/pull/3994), [sonic-buildimage#23380](https://github.com/sonic-net/sonic-buildimage/pull/23380) |
| LACP activity mode HLD (CONFIG_DB `active`, YANG leaf, applied at PortChannel creation, `config portchannel add --lacp-mode`) | [SONiC#2676](https://github.com/sonic-net/SONiC/pull/2676) |
| LACP activity mode implementation | [sonic-buildimage#31114](https://github.com/sonic-net/sonic-buildimage/pull/31114), [sonic-swss#5212](https://github.com/sonic-net/sonic-swss/pull/5212), [sonic-utilities#5119](https://github.com/sonic-net/sonic-utilities/pull/5119) |
| OpenConfig LACP | [SONiC#2664](https://github.com/sonic-net/SONiC/pull/2664), [sonic-mgmt-common#298](https://github.com/sonic-net/sonic-mgmt-common/pull/298) |

Merge order: this design builds on the fallback timeout (SONiC#2558), teamd
serviceability and LACP activity mode (SONiC#2676) changes, and is merged after
them in each repository. The sonic-swss change depends on the libteam patch in
sonic-buildimage. `tlm_teamd` requires every path in `values_store.h`, including
the new `runner.min_ports`, to be present in the teamd state dump, and the
teammgrd runtime path needs the new setters. The sonic-buildimage change must
therefore be merged (or the swss submodule updated together with it) before the
sonic-swss VS tests can pass.

## 14. Testing

### 14.1 Unit tests

| Repository | Test | Coverage |
|------------|------|----------|
| sonic-buildimage | libteam build | The `0023` patch applies on top of the fallback patches and `teamd_runner_lacp.c` compiles without warnings. |
| sonic-swss | `teammgr_ut`: `testUpdateAllRunnerAttrsWithoutRecreate` | All options changed on an existing LAG produce `teamdctl state item set` commands in the documented order, and no teamd restart |
| sonic-swss | `teammgr_ut`: `testUnchangedRunnerAttrsAreNotReapplied` | A SET with unchanged values sends no command |
| sonic-swss | `teammgr_ut`: `testRemovedRunnerAttrsRestoreDefaults` | Removed fields restore `min_ports` 1, fallback off, slow rate, active |
| sonic-swss | `teammgr_ut`: `testFallbackTimeoutUpdates` | Timeout only sent while fallback is enabled; default 90 when unset |
| sonic-swss | `teammgr_ut`: `testFallbackTimeoutRetainedWhileFallbackDisabled`, `testFallbackTogglePreservesTimeoutForHotUpdate` | Timeout kept while fallback is disabled and sent again when fallback is re-enabled |
| sonic-swss | `teammgr_ut`: `testRuntimeRunnerAttrHotUpdate` | Runtime update with teamd running sends no signal to teamd |
| sonic-swss | `teammgr_ut`: `testRuntimeRunnerAttrHotUpdateFailureIsRetried`, `testFailedActiveUpdateIsRetried` | A failed update with teamd running is retried and does not recreate the LAG |
| sonic-swss | `teammgr_ut`: `testRetryOnlySendsOptionsNotYetApplied` | After a partial failure, the retry only sends the options not yet applied |
| sonic-swss | `teammgr_ut`: `testActiveModeHotUpdateDoesNotRecreate` | An `active` change is applied with `teamdctl` and does not recreate the LAG |
| sonic-swss | `teammgr_ut`: `testActiveModeChangeWhileTeamdGoneRecreatesWithNewMode` | teamd and netdev gone: no `teamdctl` call; LAG recreated with the new mode |
| sonic-swss | `teammgr_ut`: `testFailedRecreateReaddsMembersOnRetry` | If teamd fails to start during a recreate, the retry creates the LAG and adds its members |
| sonic-swss | `teammgr_ut`: `testProcessKilledAfterAddLagFailure`, `testProcessCleanupAfterAddLag` and others | `removeLag()` waits for teamd, removes the PID file and deletes the netdev; `addLag()` waits for the netdev |
| sonic-utilities | `test_set_portchannel_lacp_mode` | `active` / `passive` write `true` / `false` |
| sonic-utilities | `test_set_portchannel_min_links`, `test_set_portchannel_invalid_min_links` | Valid and out-of-range values |
| sonic-utilities | `test_set_portchannel_fast_rate` | `fast_rate` update |
| sonic-utilities | `test_enable_portchannel_fallback_with_timeout`, `test_enable_portchannel_fallback_without_timeout` | Enabling fallback with and without a timeout |
| sonic-utilities | `test_disable_portchannel_fallback_keeps_timeout`, `test_reenable_portchannel_fallback_keeps_timeout`, `test_disable_portchannel_fallback_with_timeout_fails` | Disabling fallback keeps the timeout, re-enabling uses it again; a timeout with `false` is rejected |
| sonic-utilities | `test_set_portchannel_fallback_timeout`, `test_set_portchannel_fallback_timeout_without_fallback`, `test_set_portchannel_fallback_timeout_while_fallback_disabled`, `test_set_portchannel_invalid_fallback_timeout` | Timeout update rules |
| sonic-utilities | `test_set_lacp_option_on_non_existing_portchannel`, `test_set_lacp_option_with_invalid_portchannel_name`, `test_set_lacp_option_yang_validation_failure` | Error handling for all commands |
| sonic-utilities | `test_add_portchannel_with_fallback_timeout_without_fallback_true`, `test_add_portchannel_with_fallback_timeout_and_fallback_true_any_case` | `config portchannel add --fallback-timeout` is rejected, and writes nothing, unless `--fallback` is `true` (any case); with `true` the timeout is written |
| sonic-utilities | `test_show_portchannel_runtime_option` (`lacp-mode`, `min-links`, `fallback`, `fast-rate`) | Column headers and values come from STATE_DB `LAG_TABLE`; all PortChannels are listed, a PortChannel without a `LAG_TABLE` entry is `N/A`; a PortChannel name shows only that row |
| sonic-utilities | `test_show_portchannel_runtime_option_non_existing` | A PortChannel that is not in CONFIG_DB fails with `No such PortChannel interface` |
| sonic-mgmt-common | `Test_openconfig_lacp_config_lacp_mode` | GET default `ACTIVE`; SET `PASSIVE` / `ACTIVE` writes `active` |
| sonic-mgmt-common | `Test_openconfig_lacp_config_fallback_set` | Enabling fallback writes the default timeout; disabling keeps it |
| sonic-mgmt-common | `Test_openconfig_lacp_config_fallback_timeout` | Timeout rejected without fallback and out of range; set and get with fallback; disabling fallback keeps the timeout; re-enabling keeps it |
| sonic-buildimage | YANG: `PORT_CHANNEL_FALLBACK_TIMEOUT_WHILE_DISABLED`, `PORT_CHANNEL_FALLBACK_TIMEOUT_WITHOUT_FALLBACK` | Timeout accepted with fallback `false`; rejected without fallback |

### 14.2 VS tests (sonic-swss)

`test_portchannel.py::test_Portchannel_runner_dynamic_update` creates a
PortChannel with a member, then:

1. changes all options and checks the running values in
   `teamdctl <lag> state dump`;
2. changes only `fallback_timeout`;
3. removes the fields and checks that the defaults are restored.

After each step it checks that the teamd PID, the SAI LAG OID and the LAG
member OID did not change.

### 14.3 System tests

| # | Setup | Action | Expected result |
|---|-------|--------|-----------------|
| 1 | LAG up, DUT active, peer active | `lacp-mode passive` | LAG stays up; `LACP(I)`; no flap |
| 2 | LAG up, DUT active, peer passive | `lacp-mode passive` | LACPDUs stop; LAG goes down after the partner timeout |
| 3 | LAG up, slow rate | `fast-rate true` | Peer sends LACPDUs every second (capture); LAG stays up |
| 4 | LAG up, 2 members selected | `min-links 3`, then `min-links 2` | LAG goes down, then comes back up; teamd PID unchanged |
| 5 | Peer LACP disabled, members DEFAULTED, fallback disabled | `fallback true --fallback-timeout 10` | One member is selected about 10 s later |
| 6 | Same as 5, waiting with timeout 90 | `fallback-timeout 10` | Waiting member falls back about 10 s later |
| 7 | LAG in fallback | `fallback false`, then `fallback true` | Fallback member is deselected; `fallback_timeout` stays in CONFIG_DB and is used again after `fallback true` |
| 8 | LAG up | Same changes through gNMI / REST | Same results as through the CLI |
| 9 | LAG up | Same changes through `config apply-patch` | Same results as through the CLI |
| 10 | Changes applied | Warm reboot | LAG stays up with the updated values |
| 11 | LAG up with members | Kill teamd for the LAG, then `fast-rate true` | LAG is recreated with fast rate and its members are added again |
| 12 | LAG up | Each `config portchannel` command, then the matching `show interfaces portchannel <option> <lag>` | The show command shows the new value without a recreate; it matches `teamdctl <lag> state item get runner.<option>`; the teamd PID is unchanged |
| 13 | Two PortChannels with different values | `show interfaces portchannel <option>` without a name | One row for each PortChannel with its own value |
| 14 | PortChannel in CONFIG_DB without a running teamd | `show interfaces portchannel <option>` | The PortChannel is shown as `N/A` |
