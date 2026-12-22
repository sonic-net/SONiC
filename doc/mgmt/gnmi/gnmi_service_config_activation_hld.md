# gNMI Service Configuration Activation

**Status: design-discussion draft.** This HLD compares when new gNMI server
settings become eligible to run and what SONiC guarantees if activation fails.
A restart listener does not inherently require a rollback manager. Activation
and recovery policies remain open.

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
- [14. Open/Action items](#14-openaction-items)
- [15. References](#15-references)

## 1. Revision

| Rev | Date | Author | Change |
| --- | --- | --- | --- |
| 0.1 | 2026-12-10 | Dawei Huang | Initial design-discussion draft |

## 2. Scope

This design covers the gNMI service's own serving and startup settings: endpoints,
TLS/authentication inputs, logging and relevant management-VRF/platform inputs.
It does not define transactions for device configuration written *through*
gNMI, replace Generic Config Updater, or redesign other SONiC services.

Target release is unselected. This draft claims no implementation, deployment or
release qualification.

## 3. Definitions/Abbreviations

| Term | Meaning |
| --- | --- |
| gNMI | gRPC Network Management Interface |
| `gnmi-native` | Supervisor program for the native gNMI server |
| CONFIG_DB | SONiC configuration database |
| Candidate | Captured inputs considered for activation; not proof that an operator has finished editing |
| Published configuration | Inputs explicitly made eligible, if a publication contract is selected |
| Selected configuration | Inputs handed to a particular native-process launch |
| Confirmed configuration | Selected inputs whose required endpoint and authentication mode have passed the chosen serving check |
| Last-known-good | A retained confirmed configuration, including access to the required credential version |
| UDS / DPU | Unix-domain socket / Data Processing Unit |

## 4. Overview

Configuration can differ from what a running gNMI process uses. Operators can
restart after editing; a listener can instead request restarts on relevant
changes. The latter reduces drift but changes the meaning of a database write.

The [prototype][prototype] watches selected `GNMI`,
`DEVICE_METADATA` and `MGMT_VRF_CONFIG` inputs. Its in-container listener requests
Supervisor restarts of `gnmi-native` and uses launcher preflight plus a
same-snapshot handoff. Rejection by that preflight leaves the running process
alone. Its launcher-read acknowledgement does **not** prove that native accepted
the configuration or that the requested endpoint serves clients.

The [native implementation][native-startup] already watches TLS files, but this
is not a general reload hook for startup arguments. Reuse native hooks where
their documented behavior suffices. Native can remain alive with UDS available
after [TCP binding fails][native-listeners].

References pin these observations to specific sources, not every released image.
The [feedback][feedback] motivates settling the contract before expansion.

## 5. Requirements

The proposed common requirements are:

- Keep Supervisor as lifecycle owner; do not restart unrelated programs for an
  ordinary valid change.
- Preserve administrative stop/start/restart workflows. A listener must not undo
  a stop; concurrent stop intent needs explicit coordination.
- Reject known-invalid inputs before stopping a working process, without
  promising recovery from failures that preflight cannot detect.
- Share defaults, validation and launch preparation; do not duplicate them in
  the listener.
- Distinguish desired, selected and confirmed inputs. Apply the latest eligible
  change without restarting solely for obsolete queued events.
- Do not silently relax authentication for incomplete live credentials.
  Boot-time fallback remains a separate compatibility decision.
- Bound pending state and retry/recovery. Report unapplied input and failures
  without logging keys, certificates or credential values.

Readiness confirmation and last-known-good restoration are separate optional
requirements, not implicit consequences of automatic activation.

## 6. Architecture Design

For listener-based options, retain a listener in the gNMI container and the
existing Supervisor API. Existing host/service policy continues to own container
recovery; an external reconciler is not proposed as a second restart owner.

```mermaid
flowchart TD
    I["Configuration edits or publication"] --> L["In-container listener"]
    L -->|"Restart request"| S["Existing Supervisor"]
    O["Operator native-process commands"] --> S
    S --> B["Launcher and shared preparation"]
    B --> N["gnmi-native"]
    L -.->|"Same preparation, without exec"| B
    N -.->|"Optional serving confirmation"| L
```

Solid arrows show lifecycle; dashed arrows show reuse/optional confirmation,
not permission for preflight to start another server. The preparation interface
is unselected. This built-in enhancement is not an Application Extension;
SWSS, syncd and data-plane architecture are unchanged.

## 7. High-Level Design

### 7.1. Activation timing

| Contract | Meaning of an edit | Benefit | Cost or limitation |
| --- | --- | --- | --- |
| Deliberate restart | The next operator/service restart consumes current inputs | Preserves current operational timing | Drift can persist; an unrelated restart can consume unfinished edits |
| Automatic activation | Each relevant write is eligible desired state | Converges without a separate Apply action | Even valid intermediate edits may activate; coalescing is not a transaction |
| Explicit publication | Only an explicitly published input set is eligible | Supports deliberate staging | Needs a defined publication interface, state ownership and restart/boot semantics |

Validation cannot determine whether a valid intermediate edit was intentional.
An Apply notification alone is not isolated staging: manual restart may still
consume pending edits. True staging distinguishes editable and published inputs
at startup too. No storage backend or Apply command is selected here.

### 7.2. Failure guarantees

The timing choice above is independent of these options:

| Option | Guarantee | Additional responsibility |
| --- | --- | --- |
| Preflight-protected restart | Preflight rejection preserves the current process; an accepted candidate can still fail after restart | Small listener and shared preparation; subsequent failure uses existing lifecycle policy |
| Endpoint-confirmed activation | A bounded check distinguishes selected input from serving success | A check of the required endpoint/authentication mode and an explicit failed/unapplied status; no promise of restoration |
| Confirmed activation with restoration | Attempt bounded restoration of a retained confirmed configuration after activation failure | Credential-version availability, durable state, retry limits and recovery through service/container startup |

Choose the minimal option only if its post-restart failure behavior is
acceptable. Stronger availability is a separate requirement, not a listener fix.

### 7.3. Preparation and generation tracking

Startup and candidate checks should share preparation logic. The listener owns
eligibility, coalescing and comparison; preparation owns interpretation;
Supervisor owns stop/start. Do not maintain a second launch-argument validator.

Preparation can reject known errors without starting the server, but cannot
guarantee eventual socket binding or authenticated serving. Running the normal
launcher against a live service is not safe validation. Shared code placement
and any native validation interface follow from the selected guarantee.

Bind selected inputs to their launch; a fresh database read is not evidence of
what native loaded. Reconcile at listener startup and after manual/native
restart, then compare against the latest eligible input. A-to-B-to-A needs a
follow-up only when selected runtime differs from final eligible input, not
merely because events remain. The launch-identity interface is unselected;
a launcher-read receipt is not serving confirmation. Confirmed options must
correlate endpoint checks with that launch, not an unrelated process answering
the same port.

### 7.4. Recovery and lifecycle ownership

`gnmi-native` is [declared critical][critical-program]. With feature
`auto_restart` enabled, the inspected [critical-process handler][critical-handler]
can terminate Supervisor on unexpected critical exit or fatal startup. The
listener can disappear with the container. Restoration cannot depend on its
survival or disable critical-process protection.

If restoration is selected, startup must be able to select the retained
confirmed inputs through existing container recovery. Certificate filenames
alone are insufficient when files can be replaced. Storage, credential
retention/access controls, boot selection and attempt limits remain open.
Do not overwrite desired CONFIG_DB input to conceal failed activation.

Administrative stop wins over activation, including while the listener itself
has stopped native. The coordination mechanism is open; a `RUNNING` check is
not an atomic administrative-intent contract.

### 7.5. Integration and serviceability

Primary integration is in `sonic-buildimage`; a native preparation/readiness
interface, if selected, can require `sonic-gnmi` changes. Existing container
Supervisor and database-client dependencies are reused. Every supported image
packaging path, including Docker and Bazel where applicable, must install the
listener, startup configuration and dependencies together.

Expose only the candidate/selected/confirmed status the chosen option supports.
Log rejection, restart and recovery outcomes without secrets. No status database,
RPC or counter schema is selected. Qualify ordinary and DPU-specific TLS
separately; boot fallback must not silently change live authentication.

## 8. SAI API

No SAI API, object, ASIC_DB or vendor SDK changes are proposed.

## 9. Configuration and management

### 9.1. Manifest

Not applicable: this is not an Application Extension.

### 9.2. CLI/YANG model Enhancements

No new CLI, YANG, SNMP or REST interface is specified. Existing restart commands
remain supported. Explicit publication needs a concrete backward-compatible
CLI/API and data model covering save/restore and startup, not an inferred Apply
command.

### 9.3. Config DB Enhancements

No new table or field is specified. The minimal option uses existing inputs;
published/retained generations need schema/storage and migration decisions.
No APPL_DB, COUNTERS_DB, LOGLEVEL_DB or STATE_DB changes are proposed here.

## 10. Warmboot and Fastboot Design Impact

No data-plane reinitialization is proposed. Startup must reconcile selected
inputs, not assume listener initialization proves activation. Define cold boot,
warmboot, fastboot and downgrade behavior for the selected contract.

### Warmboot and Fastboot Performance Impact

Subscription, preparation and retained-state I/O add control-plane work.
Do not add unbounded waits, sleeps or retries to the boot critical chain;
deferring confirmation needs a boot-readiness decision. No new third-party
dependency is selected. Disabled/unused paths must not add confirmation waits
or repeated work. Measure CPU, I/O, management availability and data-plane
continuity against baseline; impact and accepted degradation remain unmeasured.

## 11. Memory Consumption

Bound candidates, selected/confirmed state and credential versions; do not retain
per-event history indefinitely. Build-time exclusion should add no listener
memory; configuration disablement must not permit growing queues. Measure process
and retained-state sizes for the chosen option.

## 12. Restrictions/Limitations

Restart disconnects clients; this is not zero-downtime reload. Preflight cannot
guarantee future socket binding, credential availability or backend readiness.
PID/`RUNNING`, an input-read acknowledgement or UDS-only success does not prove a
requested TCP/TLS endpoint works. Restoration cannot be promised without the
necessary prior credential material. Release, upgrade and rollback policy remain
open.

## 13. Testing Requirements/Design

This is a qualification plan, not completed product validation.

### 13.1. Unit Test cases

Cover shared defaults/validation without process/file side effects, effective
no-ops, startup-window changes, queued A-to-B-to-A updates, launch identity and
administrative-stop races. Stronger options also need bounded confirmation,
failed/unapplied state, exhausted recovery and unavailable retained credentials.

### 13.2. System Test cases

| Scenario | Required observation |
| --- | --- |
| Fresh final image through every supported packaging path | Listener/dependencies installed and started without script injection; native startup still works |
| Valid endpoint/logging/VRF changes and restoration | Expected settings and authenticated client reconnect; unrelated programs unaffected during normal activation |
| Sequential TLS edits, mismatched keys and DPU fallback cases | Defined rejection and boot/live policy; no silent live authentication downgrade |
| Occupied TCP port with UDS still alive | Correct failed activation, not a false serving success |
| Changes during startup, restart and queued revert | Final eligible input applied without event-loss drift or unnecessary identical restarts |
| Operator stop/start/restart during activation | Existing commands retain authority; listener does not undo a stop |
| Native critical failure or container loss | Existing protection retained; restoration works through startup only if that guarantee was selected |
| Cold/warm/fast boot and supported upgrade/downgrade | Defined configuration selection and bounded boot cost; existing data-plane disruption limits preserved |

Use the final image and a read-only gNMI RPC over the intended endpoint and
authentication mode, not merely flags, PID or an open socket. Include native
TLS-file rotation where supported.

## 14. Open/Action items

Before expanding implementation, settle:

1. Whether raw edits are committed desired state, deliberate restart remains the
   contract, or true staged publication is required.
2. Whether the failure boundary is preflight rejection, detected serving failure,
   or bounded restoration of a confirmed configuration.
3. The shared preparation/launch-identity interface, required endpoint probe,
   authentication identity, deadlines and administrative-stop coordination.
4. If restoration is required, durable state and credential retention, startup
   selection, attempt limits and desired-versus-runtime reporting.
5. Live versus boot TLS policy, supported image/platform coverage, release target,
   schema/upgrade implications and boot/memory qualification budgets.

Keep the in-container listener and existing Supervisor ownership as the proposed
placement. Select only the additional mechanisms needed by the agreed operator
and availability contracts. Community design review precedes implementation
expansion; this draft does not claim that approval has occurred.

## 15. References

- [Existing SONiC gNMI server interface design](SONiC_GNMI_Server_Interface_Design.md)
- [Restart-listener implementation proposal][prototype] and [design feedback][feedback]
- Immutable prototype sources: [listener][listener], [launcher][launcher],
  [critical-process declaration][critical-program] and [critical-process handler][critical-handler]
- Immutable native dependency: [startup/TLS handling][native-startup] and
  [TCP/UDS listener construction][native-listeners]

[prototype]: https://github.com/sonic-net/sonic-buildimage/pull/30935
[feedback]: https://github.com/sonic-net/sonic-buildimage/pull/30935#issuecomment-7506566024
[listener]: https://github.com/sonic-net/sonic-buildimage/blob/364da809f3583f78058aa34c5649798226c1b931/dockers/docker-sonic-gnmi/gnmi-config-listener.py
[launcher]: https://github.com/sonic-net/sonic-buildimage/blob/364da809f3583f78058aa34c5649798226c1b931/dockers/docker-sonic-gnmi/gnmi-native.sh
[critical-program]: https://github.com/sonic-net/sonic-buildimage/blob/364da809f3583f78058aa34c5649798226c1b931/dockers/docker-sonic-gnmi/critical_processes
[critical-handler]: https://github.com/sonic-net/sonic-buildimage/blob/364da809f3583f78058aa34c5649798226c1b931/src/sonic-supervisord-utilities-rs/src/proc_exit_listener.rs#L389-L479
[native-startup]: https://github.com/sonic-net/sonic-gnmi/blob/a0ed4987d3bb8da80d3b9c266affaab6301ae3b5/cmd/telemetry/main.go#L386-L517
[native-listeners]: https://github.com/sonic-net/sonic-gnmi/blob/a0ed4987d3bb8da80d3b9c266affaab6301ae3b5/gnmi_server/server.go#L639-L704
