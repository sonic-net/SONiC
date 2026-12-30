# SONiC Remote Syslog over TLS

## High Level Design document

## Table of contents

- [Revision](#revision)
- [About this manual](#about-this-manual)
- [Scope](#scope)
- [Abbreviations](#abbreviations)
- [1. Introduction](#1-introduction)
  - [1.1. Feature overview](#11-feature-overview)
  - [1.2. Requirements](#12-requirements)
- [2. Design](#2-design)
  - [2.1. Overview](#21-overview)
  - [2.2. Trust material and SSL profiles](#22-trust-material-and-ssl-profiles)
    - [2.2.1. Using Certz certificates](#221-using-certz-certificates)
  - [2.3. Configuration model](#23-configuration-model)
  - [2.4. rsyslog rendering and apply](#24-rsyslog-rendering-and-apply)
  - [2.5. Operational state](#25-operational-state)
  - [2.6. CLI and Generic Config Updater](#26-cli-and-generic-config-updater)
  - [2.7. YANG model](#27-yang-model)
  - [2.8. Host image changes](#28-host-image-changes)
  - [2.9. Security properties](#29-security-properties)
  - [2.10. Multi-ASIC and containers](#210-multi-asic-and-containers)
- [3. Test plan](#3-test-plan)

## Revision

| Rev | Date       | Author                      | Description        |
|:---:|:----------:|:---------------------------:|:-------------------|
| 0.1 | 17/12/2026 | Govindaraj Haridass (Nokia) | Initial draft      |

## About this manual

This document describes the high-level design for forwarding SONiC host syslog to remote collectors over TLS. It extends the remote syslog capabilities documented in [syslog-design.md](syslog-design.md) (UDP/TCP, source IP, VRF, filter, severity) with a `tls` transport option backed by rsyslog’s OpenSSL stream driver.

## Scope

**In scope:**

1. Remote syslog from the **host** rsyslog instance to one or more collectors over **TLS** (TCP + rsyslog `ossl`).
2. CONFIG_DB schema, YANG validation, CLI (`config` / `show`), and Generic Config Updater validation.
3. Rendering `/etc/rsyslog.conf` via `rsyslog-config` and `rsyslog.conf.j2`.
4. Use of SSL profile material under `/etc/sonic/ssl-certs/<profile_id>/`, provided by gNSI **Certz** or placed there manually by the operator. When a profile used by a `SYSLOG_SERVER` row is updated, the syslog consumer hook of the `ssl_profile` host module (`sonic-host-services`) restarts `rsyslog-config`.
5. STATE_DB visibility of whether TLS forwarding was actually applied.

**Out of scope:**

1. TLS for syslog **reception** on the switch (containers still ship logs to the host over existing UDP/RELP paths).
2. Per-container remote syslog over TLS (only the host aggregates and forwards).
3. The Certz implementation (certificate provisioning, CSR, issuance and rotation) and the `ssl_profile` host module that installs the PEMs on the host; both are defined in [gNSI Certz](../mgmt/gnmi/gnsi.md). This design only defines the profile directory contract and the syslog consumer of the module's profile update hook ([2.2.1](#221-using-certz-certificates)).
4. Mutual TLS with client certificate **authentication enforced by the collector** beyond installing client PEMs for the TLS handshake (client certs are configured; collector policy is external).

## Abbreviations

| Term   | Meaning                                              |
|:-------|:-----------------------------------------------------|
| SONiC  | Software for Open Networking in the Cloud            |
| CONFIG_DB | Redis configuration database (DB 4)               |
| STATE_DB  | Redis operational state database (DB 6)           |
| Certz  | gNSI certificate rotation service                    |
| GNSI   | gRPC Network Security Interface                      |
| PEM    | Privacy-Enhanced Mail encoding for X.509 keys/certs  |
| omfwd  | rsyslog forwarding module (UDP/TCP/TLS)              |
| ossl   | rsyslog OpenSSL stream driver                        |

## 1. Introduction

### 1.1. Feature overview

Operators often centralize switch logs on a SIEM or syslog collector. Plain UDP/TCP syslog is easy to deploy but offers no confidentiality or integrity on the wire. This feature lets each `SYSLOG_SERVER` entry use `protocol` `tls` so the host rsyslog daemon opens a **TLS** session to the collector (default port **6514**), authenticates the server with **x509/name** against a configured permitted-peer list, and uses CA/client material from an **SSL profile** directory (installed by Certz or stored manually).

Design principles:

- **Fail closed for TLS**: If TLS is requested but profile PEMs are missing, `tls_permitted_peers` is unset, or rendering/restart fails, that server is **omitted** from generated config. The implementation does **not** fall back to cleartext TCP/UDP for that destination.
- **Reuse the SSL profile layout**: The same profile directory layout used elsewhere on the switch (`ca-bundle.pem`, `cert.pem`, `key.pem`) avoids a parallel PKI stack for syslog. The PEMs may come from Certz or be copied in manually; syslog only checks that the files exist under the profile directory.
- **Operator feedback**: STATE_DB fields report whether TLS forwarding is active and why not, surfaced in `show syslog tls-state`.

### 1.2. Requirements

#### 1.2.1. Functionality

1. Support `protocol` values `udp`, `tcp`, and `tls` on `SYSLOG_SERVER` (existing behaviors unchanged for `udp`/`tcp`).
2. For `tls` (or `transport_security` `true`):
   - Require `tls_profile_id` and `tls_permitted_peers`.
   - Default port **6514** when not specified.
   - Map to rsyslog `omfwd` with `Protocol="tcp"`, `StreamDriver="ossl"`, `StreamDriverMode="1"`, `StreamDriverAuthMode="x509/name"`, and profile paths under `/etc/sonic/ssl-certs/<tls_profile_id>/`.
3. Forbid using the `gnxi` profile id (reserved for the gNMI listener).
4. Preserve existing per-server options: `source`, `vrf`, `filter` / `filter_regex`, `severity`, and global format/severity from `SYSLOG_CONFIG|GLOBAL`.
5. Publish `applied_transport_security` and `failure_reason` in STATE_DB after each `rsyslog-config` run. `applied_transport_security` `true` means that the TLS action was rendered and rsyslog restarted successfully. It does not mean that the collector is reachable or that the TLS handshake passed.

#### 1.2.2. Command interface

- `config syslog add <server> --protocol tls --tls-profile-id <id> --tls-permitted-peers <names>` (optional `--port`, `--source`, `--vrf`).
- `show syslog` extended with configuration columns: TLS profile id, permitted peers.
- `show syslog tls-state`: new command showing the TLS apply state (TLS applied, failure reason) of TLS-configured servers, read from STATE_DB. The apply-state columns are intentionally not part of `show syslog`.
- Generic Config Updater: reject invalid TLS combinations; restart `rsyslog-config` when `SYSLOG_SERVER` changes.

#### 1.2.3. Error handling

| Condition | Config accepted? | Forwarding behavior | `failure_reason` |
|-----------|------------------|---------------------|------------------|
| `protocol` `tls` without profile or peers | No (CLI/YANG/GCU) | N/A | N/A |
| Profile id set but PEMs missing on disk | Yes | Server skipped in rsyslog.conf | `NO_CERTIFICATE` |
| `tls_permitted_peers` empty in DB | No (CLI/YANG) | Server skipped if only in partial config | `NO_PERMITTED_PEERS` |
| `rsyslog.conf` fails to render (or renders empty), or cannot be installed | Yes | The running `rsyslog.conf` is kept | `RSYSLOG_APPLY_FAILED` |
| `systemctl restart rsyslog` fails | Yes | The new config is installed; rsyslog may not be running | `RSYSLOG_APPLY_FAILED` |
| CONFIG_DB or STATE_DB cannot be read or written while publishing | Yes | Not affected | The STATE_DB entry is left as it was and nothing is deleted if CONFIG_DB is unreadable; the error is logged by `rsyslog-config` |
| TLS fully applied | Yes | omfwd TLS action present | `NONE` (`applied_transport_security` `true`) |

Non-TLS servers are not listed in `show syslog tls-state`. For TLS servers with no STATE_DB entry published yet, `TLS APPLIED` / `FAILURE REASON` show `N/A`.

## 2. Design

### 2.1. Overview

End-to-end flow:

```mermaid
sequenceDiagram
    participant Op as Operator / GCU
    participant CDB as CONFIG_DB
    participant CLI as sonic-utilities
    participant RCfg as rsyslog-config
    participant CfgGen as sonic-cfggen
    participant RS as rsyslog (host)
    participant SDB as STATE_DB
    participant Coll as Remote collector

    Op->>CLI: config syslog add (tls options)
    CLI->>CDB: SYSLOG_SERVER|&lt;ip&gt;
    CLI->>RCfg: systemctl restart rsyslog-config
    RCfg->>RCfg: Scan /etc/sonic/ssl-certs/*/ PEMs
    RCfg->>CfgGen: rsyslog.conf.j2 + CONFIG_DB + ssl_profiles
    CfgGen->>RCfg: rendered rsyslog.conf
    RCfg->>RS: systemctl restart rsyslog
    RCfg->>SDB: applied_transport_security, failure_reason
    RS->>Coll: TLS syslog (omfwd ossl)
```

When the profile material is delivered by Certz instead of by hand, Certz asks the `ssl_profile` host module to install the PEMs (at FinalizeRotation) or to remove them. The module then runs its consumer hook, which triggers the same `rsyslog-config` run (see [2.2.1](#221-using-certz-certificates)):

```mermaid
sequenceDiagram
    participant Certz as Certz (sonic-gnmi)
    participant SP as ssl_profile (host service)
    participant FS as ssl-certs dir
    participant CDB as CONFIG_DB
    participant RCfg as rsyslog-config
    participant SDB as STATE_DB

    Certz->>SP: install_profile / delete_profile / restore_checkpoint (id)
    SP->>FS: install / remove PEMs
    SP->>SP: _notify_consumers(id)
    SP->>CDB: any SYSLOG_SERVER with tls_profile_id == id?
    SP->>RCfg: systemctl restart rsyslog-config (only if yes)
    RCfg->>SDB: SYSLOG_SERVER|&lt;addr&gt; applied_transport_security, failure_reason
```

Logging path on the switch is unchanged at a high level: container rsyslog instances forward to the host; the **host** `rsyslog.conf` applies remote `omfwd` actions, including TLS destinations.

### 2.2. Trust material and SSL profiles

Profile directories are populated in one of two ways:

1. **Certz** installs them there through the `ssl_profile` host module, which notifies syslog ([2.2.1](#221-using-certz-certificates)).
2. **Manually**: the operator creates `/etc/sonic/ssl-certs/<profile_id>/` and stores the three PEM files there. This is useful for labs and for deployments that do not use Certz.

Either way the layout is:

```text
/etc/sonic/ssl-certs/<profile_id>/
    ca-bundle.pem
    cert.pem
    key.pem
```

Syslog does not care how a profile was created. A manually stored profile is used exactly like a Certz-installed one: reference it with `tls_profile_id` / `--tls-profile-id`. The same rules apply: all three PEMs must be present, the profile id must match `[A-Za-z0-9._-]+`, and `gnxi` is not allowed.

For a manually stored profile, make the directory and files readable by the `syslog` user through group `ssl-certs`. For example:

```text
sudo mkdir -p /etc/sonic/ssl-certs/<profile_id>
sudo cp ca-bundle.pem cert.pem key.pem /etc/sonic/ssl-certs/<profile_id>/
sudo chown -R root:ssl-certs /etc/sonic/ssl-certs/<profile_id>
sudo chmod 750 /etc/sonic/ssl-certs/<profile_id>
sudo chmod 640 /etc/sonic/ssl-certs/<profile_id>/*.pem
```

PEMs are scanned each time `rsyslog-config.sh` runs, so after adding, replacing or removing files by hand, re-render with `sudo systemctl restart rsyslog-config` to apply the change. Manually stored profiles are not rotated by Certz; the operator is responsible for renewing them. Profiles provided by Certz need no manual step: once the `ssl_profile` module has installed or removed the PEMs it runs its consumer hook, which restarts `rsyslog-config` when the profile is in use.

The image creates the group `ssl-certs` and `/etc/sonic/ssl-certs` (owner `root:ssl-certs`, mode `0750`) in the gNSI image change, see [gNSI Certz](../mgmt/gnmi/gnsi.md). The syslog image change adds the `syslog` user to group `ssl-certs` so rsyslog can read keys.

`rsyslog-config.sh` builds a JSON map `ssl_profiles` of profile ids that have all three PEMs present. The Jinja template only emits a TLS `omfwd` block when:

- `protocol` is `tls` or `transport_security` is true, **and**
- `tls_profile_id` is set, **and**
- `tls_permitted_peers` is set, **and**
- `ssl_profiles[tls_profile_id]` is true.

Otherwise a comment is written and **no** action line is generated for that server.

#### 2.2.1. Using Certz certificates

The Certz implementation is out of scope of this feature. Syslog relies on the following contract, so certificates produced by Certz are used exactly like manually stored ones:

1. Certz installs the profile's PEMs through the `ssl_profile` host module (see "Host SSL profile install" in [gNSI Certz](../mgmt/gnmi/gnsi.md)), at FinalizeRotation, into `/etc/sonic/ssl-certs/<profile_id>/` as `ca-bundle.pem`, `cert.pem` and `key.pem`, owned by `root:ssl-certs` with mode `0750` (directory) and `0640` (files), as described in [2.2](#22-trust-material-and-ssl-profiles). rsyslog runs on the host as the `syslog` user, so the files must be readable there.
2. The operator references the profile with `tls_profile_id` / `--tls-profile-id` (not `gnxi`, which is the gNMI listener identity).
3. When the module installs, replaces or removes the PEMs of a profile, it calls its consumer hook, so the new material is loaded without a manual restart.

**Syslog consumer hook.** The `ssl_profile` module (`host_modules/ssl_profile.py` in `sonic-host-services`, registered in `sonic-host-server`), its D-Bus methods, the profile directory and the `STATE_DB` `SSL_PROFILE` table are defined by the gNSI HLD and are not repeated here. This design adds only the syslog implementation of the hook `_notify_consumers(profile_id)`. The module calls the hook after `install_profile`, `delete_profile` and `restore_checkpoint`, and from the D-Bus method `org.SONiC.HostService.ssl_profile.notify_profile_update(profile_id)`, which an operator or another component can also call by hand (see [3.2](#32-manual--lab-validation)).

Behavior:

- **Profile id validation:** done by the module. The id must match `[A-Za-z0-9._-]+`; `gnxi` is rejected because it is the gNMI listener identity and is not a host SSL profile.
- **Syslog reaction:** the hook checks CONFIG_DB for a `SYSLOG_SERVER` row whose `tls_profile_id` equals `profile_id`. If one exists it runs `systemctl reset-failed rsyslog-config rsyslog` and `systemctl restart rsyslog-config`; otherwise it does nothing. A CONFIG_DB error is logged and treated as "not used". The re-render picks up the new PEMs, restarts rsyslog and refreshes STATE_DB ([2.5](#25-operational-state)).
- **Extensible:** the dispatch point `_notify_consumers()` is generic, so other TLS consumers can be added later.
- **Ordering independence:** the profile can arrive before or after the `SYSLOG_SERVER` row. If the row exists first, the server is skipped with `NO_CERTIFICATE` until the hook triggers the re-render. If the profile exists first, `config syslog add` renders it immediately.
- **Deleting a profile that is in use:** Certz does not know which host consumers use a profile, so `DeleteProfile` succeeds even if a `SYSLOG_SERVER` row still refers to it. The module removes the PEMs and runs the hook, `rsyslog-config` re-renders, and the server is skipped with `NO_CERTIFICATE`.
- **Caller-agnostic:** any component that changes PEMs (Certz, or an operator running `busctl`) can call `notify_profile_update`; syslog only reads files that are already on disk.

`hostcfgd` is not involved in TLS state: it keeps its existing behavior of restarting `rsyslog-config` when `SYSLOG_SERVER` or `SYSLOG_CONFIG` change, and does not write the TLS apply state.

**Permitted peers:** `tls_permitted_peers` is a comma-separated list of DNS names (optional leading `*.` on one label). It maps to rsyslog `StreamDriverPermittedPeers`. With rsyslog 8.2504 and earlier, wildcard entries match only the certificate **subject CN**, not SAN DNS names; operators should list exact SAN names when possible.

> **Note:** SONiC images based on Debian **trixie** only support rsyslog **8.2504**; no newer rsyslog is available from the distribution. The wildcard behaviour above therefore applies to all trixie-based images, and exact DNS names should be used for `tls_permitted_peers`.

### 2.3. Configuration model

#### 2.3.1. CONFIG_DB: `SYSLOG_SERVER|<server_address>`

New or extended fields:

| Field | Description |
|-------|-------------|
| `protocol` | `udp`, `tcp`, or `tls` |
| `transport_security` | When `true`, equivalent to `tls` (OpenConfig mapping) |
| `tls_profile_id` | Certz profile id (not `gnxi`) |
| `tls_permitted_peers` | Comma-separated permitted server certificate names |
| `port` | Default `514` for udp/tcp; default `6514` for tls |

Example:

```json
{
    "SYSLOG_SERVER": {
        "10.0.0.5": {
            "port": "6514",
            "protocol": "tls",
            "transport_security": "true",
            "tls_profile_id": "siem-east",
            "tls_permitted_peers": "syslog-east.example.com"
        }
    }
}
```

See also [Configuration.md](https://github.com/sonic-net/sonic-buildimage/blob/master/src/sonic-yang-models/doc/Configuration.md) in sonic-yang-models for the canonical field descriptions.

#### 2.3.2. Generated rsyslog fragment (TLS)

For a ready TLS server, the template emits (conceptually):

```text
*.notice
action(type="omfwd" Target="<server>" Port="6514" Protocol="tcp" Template="<SONiC template>"
  StreamDriver="ossl" StreamDriverMode="1" StreamDriverAuthMode="x509/name"
  StreamDriverPermittedPeers="<peers>"
  StreamDriver.CAFile="/etc/sonic/ssl-certs/<profile>/ca-bundle.pem"
  StreamDriver.CertFile="/etc/sonic/ssl-certs/<profile>/cert.pem"
  StreamDriver.KeyFile="/etc/sonic/ssl-certs/<profile>/key.pem"
  ... optional Address= / Device= for source and VRF ...)
```

Severity and filter lines follow the same rules as UDP/TCP in [syslog-design.md](syslog-design.md).

### 2.4. rsyslog rendering and apply

**Components:** `rsyslog-config.service` runs `files/image_config/rsyslog/rsyslog-config.sh`, which:

1. Resolves `udp_server_ip` / `docker0_ip` (unchanged; multi-ASIC / bridged features).
2. Scans SSL profile directories into `ssl_profiles` JSON (via `jq` for safe encoding).
3. Invokes `sonic-cfggen -d -t /usr/share/sonic/templates/rsyslog.conf.j2` with extra arguments including `ssl_profiles`.
4. Renders to a temporary file. If `sonic-cfggen` fails or the output is empty, the running `/etc/rsyslog.conf` is kept, `RSYSLOG_APPLY_FAILED` is published and the script exits non-zero.
5. Writes the docker0 inputs file, installs `/etc/rsyslog.conf` and runs `systemctl restart rsyslog` on every run (the current upstream behavior). If the file cannot be installed, rsyslog is not restarted, `RSYSLOG_APPLY_FAILED` is published and the script exits non-zero.
6. Calls `publish_syslog_tls_apply_state` right after the restart, with the result of the restart: `true` if it succeeded, `false` otherwise. The publish does not depend on the docker0 inputs result.

Publishing is best effort. If the CONFIG_DB keys cannot be read, nothing is deleted or written. If the STATE_DB keys cannot be read, stale entries are kept and the rest is still written. A failed read or write of a server's entry is logged to stderr and the entry is left as it was. The `rsyslog-config` unit does not fail because publishing failed.

Template input sanitization strips newlines/quotes from values embedded in rsyslog directives; JSON arguments to cfggen are built with `jq` to avoid injection from CONFIG_DB content.

**Package dependency:** Host image installs `rsyslog-openssl` alongside `rsyslog` and `rsyslog-relp`.

### 2.5. Operational state

**STATE_DB** key: `SYSLOG_SERVER|<server_address>` (same key shape as CONFIG_DB).

| Field | Values |
|-------|--------|
| `applied_transport_security` | `true` / `false` for TLS-configured servers |
| `failure_reason` | `NONE`, `NO_PROFILE`, `NO_PERMITTED_PEERS`, `NO_CERTIFICATE`, `RSYSLOG_APPLY_FAILED` |

`applied_transport_security` `true` means that `rsyslog.conf` was rendered with the TLS action for the server and `systemctl restart rsyslog` succeeded. It says nothing about whether the collector is reachable or whether the TLS handshake and the permitted-peer check pass; check the collector for that.

Stale STATE_DB keys for servers removed from CONFIG_DB are deleted on each publish pass, unless CONFIG_DB cannot be read in that pass.

`rsyslog-config.sh` is the only writer of `SYSLOG_SERVER|<server_address>` in STATE_DB. It runs after every CONFIG_DB change (via `hostcfgd`), after every install, delete or restore of a profile that a syslog server uses (and every `ssl_profile.notify_profile_update` call for such a profile), and every manual `systemctl restart rsyslog-config`, so the published state reflects the rendered `rsyslog.conf`. Two caveats: the script re-checks the PEM files when it publishes, so a profile that changes during a run can be reported differently from what was rendered until the next run, and the TLS decision is made twice, in the template and in the script, from the same CONFIG_DB fields. `hostcfgd` does not publish this state, which avoids two writers disagreeing about the failure reason.

Syslog decides profile readiness only from the PEM files on disk, not from any STATE_DB profile table.

`show syslog` reads only CONFIG_DB. `show syslog tls-state` reads CONFIG_DB to enumerate TLS-configured servers and STATE_DB for their TLS apply state.

### 2.6. CLI and Generic Config Updater

**config syslog add**

- `--protocol tls` requires `--tls-profile-id` and `--tls-permitted-peers`.
- TLS profile id must match `[A-Za-z0-9._-]+` and cannot be `gnxi`.
- Peers validated per name; whitespace around commas is normalized.
- On success, restarts `rsyslog-config` (and resets failed units for `rsyslog-config` / `rsyslog`).

**show syslog**

- Shows configuration only (CONFIG_DB). Additional columns: TLS profile id, permitted peers.
- TLS apply state is not shown here; use `show syslog tls-state`.

```
admin@sonic:~$ show syslog
SERVER IP    SOURCE IP    PORT    VRF      PROTOCOL    TLS PROFILE ID    PERMITTED PEERS
-----------  -----------  ------  -------  ----------  ----------------  --------------------------
2.2.2.2      1.1.1.1      514     default  udp         N/A               N/A
10.0.0.5     N/A          6514    N/A      tls         siem-east         syslog-east.example.com
10.0.0.8     N/A          6514    N/A      tls         no-certs          syslog-nocerts.example.com
```

**show syslog tls-state**

- Lists only TLS-configured servers (`protocol` `tls`, or `transport_security` `true`), sorted naturally by server address.
- Columns: `SERVER IP`, `TLS APPLIED`, `FAILURE REASON`, taken from STATE_DB `SYSLOG_SERVER|<server>` (`applied_transport_security`, `failure_reason`).
- Shows `N/A` for both state columns when nothing has been published yet for a server.

```
admin@sonic:~$ show syslog tls-state
SERVER IP    TLS APPLIED    FAILURE REASON
-----------  -------------  ----------------
10.0.0.5     true           NONE
10.0.0.8     false          NO_CERTIFICATE
```

**Generic Config Updater** (`services_validator.rsyslog_validator`):

- Enforces TLS field presence and consistency on `SYSLOG_SERVER` updates.
- Restarts `rsyslog-config` when the syslog server table changes.

### 2.7. YANG model

Module: `sonic-syslog.yang` (`sonic-yang-models`).

- `rsyslog-protocol` enum extended with `tls`.
- Leaves: `transport_security`, `tls_profile_id`, `tls_permitted_peers`.
- `must` constraints: TLS requires profile and peers; `gnxi` profile forbidden; mgmt VRF rules unchanged.

YANG revision `2026-08-21` documents the TLS extension.

### 2.8. Host image changes

| Area | Change |
|------|--------|
| `build_debian.sh` | Add `rsyslog-openssl` and add the `syslog` user to the `ssl-certs` group (the group and `/etc/sonic/ssl-certs` are created by the gNSI image change; rsyslog is limited to 8.2504 on Debian trixie) |
| `rsyslog.conf.j2` | TLS `omfwd` blocks, `ssl_profiles` gating |
| `rsyslog-config.sh` | Profile scan, jq-encoded cfggen args, no install of a config that fails to render, STATE_DB publish from the rsyslog restart status, logged Redis errors |
| `sonic-config-engine` tests | Jinja tests for TLS render, skip missing profile/peers |
| `sonic-host-services` `host_modules/ssl_profile.py` | The syslog implementation of `_notify_consumers()`: restarts `rsyslog-config` when a `SYSLOG_SERVER` row uses the profile. The module, its D-Bus methods and its registration in `sonic-host-server` come from the gNSI change (sonic-host-services#565) |

### 2.9. Security properties

- **Confidentiality / integrity on the wire:** Provided by TLS between host and collector (TLS version/ciphers per system OpenSSL and rsyslog build).
- **Server authentication:** `x509/name` with explicit permitted peers; no anonymous TLS to syslog collectors.
- **No cleartext fallback** for destinations configured for TLS.
- **Client identity:** Client cert/key from the profile are offered to the collector; authorization is collector-side.
- **Key storage:** Keys live under `/etc/sonic/ssl-certs` with group-readable semantics for the `syslog` user; profile `gnxi` is blocked from syslog use to avoid reusing the gNMI listener identity, and the `ssl_profile` D-Bus module also rejects it.
- **Profile ids:** validated against `[A-Za-z0-9._-]+` by the CLI, YANG and the `ssl_profile` hook.

### 2.10. Multi-ASIC and containers

- Remote TLS forwarding is configured only on the **host** rsyslog instance; per-namespace container rsyslog behavior is unchanged.
- Multi-ASIC: `rsyslog-config` restarts rsyslog on every run (existing upstream behavior), so the docker0 binding is picked up; TLS state publish still runs after the restart.

## 3. Test plan

### 3.1. Unit tests

| Component | Coverage |
|-----------|----------|
| `sonic-config-engine` | `test_rsyslog_conf_tls_two_profiles_and_skip_missing`, `test_rsyslog_conf_tls_without_profiles_skips_all_tls` |
| `sonic-yang-models` | `tests/yang_model_tests/tests/syslog.json` TLS valid/invalid cases |
| `sonic-utilities` | `tests/syslog_test.py` TLS CLI validation, `show syslog` (configuration only) and `show syslog tls-state` output with STATE_DB |
| `sonic-utilities` | `generic_config_updater/service_validator_test.py` GCU TLS rules |
| `sonic-host-services` | `tests/ssl_profile_test.py` (syslog cases added to the gNSI ones): `SYSLOG_SERVER` lookup including DB errors, the `systemctl` calls, `rsyslog-config` restart only when a row uses the profile, install and delete triggering the restart |

### 3.2. Manual / lab validation

1. Provision a collector listening on TCP 6514 with a server cert whose SAN/CN matches `tls_permitted_peers`.
2. Install a non-`gnxi` profile, either with Certz or by manually copying `ca-bundle.pem`, `cert.pem` and `key.pem` into `/etc/sonic/ssl-certs/<id>/` (owner `root:ssl-certs`, readable by the group); verify the PEMs are present.
3. `config syslog add <collector-ip> --protocol tls --tls-profile-id <id> --tls-permitted-peers <name>`.
4. `show syslog tls-state`: `TLS APPLIED` `true`, `FAILURE REASON` `NONE`.
5. Confirm messages arrive at the collector; packet capture shows TLS (not cleartext syslog).
6. Remove PEMs or use wrong peer name: `TLS APPLIED` `false`, appropriate `failure_reason`; confirm no cleartext fallback to that IP.
7. Regression: existing UDP/TCP servers still forward; `config syslog del` removes destination and STATE_DB key.
8. Profile update hook: configure the TLS server first (state shows `NO_CERTIFICATE`), copy the PEMs into `/etc/sonic/ssl-certs/<id>/`, then call `busctl call org.SONiC.HostService.ssl_profile /org/SONiC/HostService/ssl_profile org.SONiC.HostService.ssl_profile notify_profile_update s <id>`; `rsyslog-config` re-runs and `show syslog tls-state` flips to `true` / `NONE` without a manual restart.
9. Certz-provided certificates: with a `tls` server using the profile, run Certz `AddProfile`, then `Rotate` and `FinalizeRotation`. Verify `/etc/sonic/ssl-certs/<id>/` has `root:ssl-certs` `0750`/`0640`, `rsyslog-config` re-runs after each change, `show syslog tls-state` stays `true` / `NONE`, and the collector sees the new client certificate after rotation. Revert a Rotate and verify the previous PEMs are back and the state is still `true` / `NONE`. Run `DeleteProfile` and verify the PEMs are removed and `show syslog tls-state` shows `false` / `NO_CERTIFICATE`.

### 3.3. Out of scope for automated VS/PTF

Data-plane PTF is not required: the feature is host management-plane forwarding. VS images can run config-engine and CLI unit tests; full TLS handshake validation remains a lab test with a real or containerized collector.

## References

- [SONiC Syslog Design](syslog-design.md)
- [gNSI Certz](../mgmt/gnmi/gnsi.md) (defines the `ssl_profile` host module and the image changes this design builds on)
- Implementation: sonic-net/sonic-utilities#4961 (CLI), sonic-net/sonic-buildimage#30126 (image, YANG, rsyslog), sonic-net/sonic-host-services#488 (syslog consumer hook)
- gNSI Certz custom profiles, on which this design depends: sonic-net/SONiC#2728 (HLD), sonic-net/sonic-host-services#565 (`ssl_profile` module), sonic-net/sonic-buildimage#31794 (`ssl-certs` group and directory), sonic-net/sonic-gnmi#974
