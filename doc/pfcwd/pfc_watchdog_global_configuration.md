# PFC Watchdog Global Configuration

## Table of Contents

- [Scope](#scope)
- [1. Overview](#1-overview)
- [2. Requirements](#2-requirements)
- [3. Architecture design](#3-architecture-design)
  - [3.1 NVIDIA hardware offload](#31-nvidia-hardware-offload)
- [4. High-level design](#4-high-level-design)
  - [4.1 Enable and disable monitoring](#41-enable-and-disable-monitoring)
  - [4.2 Detect and recover from a storm](#42-detect-and-recover-from-a-storm)
  - [4.3 Change configuration during a storm](#43-change-configuration-during-a-storm)
- [5. CLI changes](#5-cli-changes)
- [6. SAI API](#6-sai-api)
- [7. Database and YANG changes](#7-database-and-yang-changes)
- [8. Upgrade and warm reboot](#8-upgrade-and-warm-reboot)
- [9. Restrictions](#9-restrictions)
- [10. Test plan](#10-test-plan)

## Revision

| Rev | Date | Author | Change |
| --- | --- | --- | --- |
| 0.1 | 11/30/2026 | Geoffrey Lyu | Initial proposal |

## Scope

This proposal adds switch-wide configuration for the Priority Flow Control (PFC) watchdog. An operator can set the detection time, restoration time, and recovery action once for all monitored ports. Port entries identify which ports to monitor. NVIDIA provides a hardware offload implementation that extends the community hardware recovery design. [Community PFC watchdog hardware design](pfc_watchdog_hardware_detection_recovery.md)

## 1. Overview

Use GLOBAL configuration when all monitored ports need the same PFC watchdog settings. For example, Ethernet0 and Ethernet4 both need a detection time of 200 ms, a restoration time of 400 ms, and the `drop` action. On a platform that supports GLOBAL mode, the operator sets these values in `PFC_WD|GLOBAL` and enables monitoring on each port.

A change to the GLOBAL restoration time applies to both ports. Disabling monitoring on Ethernet0 leaves Ethernet4 active. The platform reports the supported mode at startup. Matching values in port entries do not select GLOBAL mode or create a GLOBAL configuration.

## 2. Requirements

1. Apply one timer pair and one action to the lossless queues of all enabled ports. Accept port and GLOBAL entries in either order.
2. Apply valid configuration changes without a config reload. Preserve the active recovery action until the affected queues recover.
3. Report the active mode, available timer ranges, and storm status. Preserve the existing per-queue statistics and event interfaces.
4. Preserve the existing port commands, mode selection, and recovery behavior on platforms that use per-port configuration.
5. Preserve existing port entries on upgrade and block a user-requested warm reboot during a confirmed storm.

## 3. Architecture design

In GLOBAL mode, orchagent consumes two inputs from CONFIG_DB. The GLOBAL entry supplies the shared settings. Each port entry selects that port's eligible lossless queues. The operator can provide these inputs in either order.

### 3.1 NVIDIA hardware offload

On a 512-port switch, polling lossless queues in software can make it difficult to meet the detection time. Shorter polling intervals also increase CPU use. NVIDIA hardware offload detects storms without periodic SONiC polling of healthy queues. It extends the community `PfcWdHwOrch` with switch-level SAI programming. Other vendors keep their existing orchestration paths.

```mermaid
flowchart TD
    G["CONFIG_DB: PFC_WD GLOBAL entry"] --> V["Orchagent validates shared settings"]
    V --> S["Program switch timers and action through SAI"]
    P["CONFIG_DB: PFC_WD port entry"] --> Q["Orchagent identifies eligible queues on the port"]
    S --> E["Enable deadlock detection and recovery on the selected queues through SAI"]
    Q --> E
    E --> H["NVIDIA hardware monitors the enabled queues"]
```

At startup, the NVIDIA offload implementation checks that SAI supports the required SET operations in section 6. If a query fails or a required operation is unsupported, orchagent publishes `HW_CAPABLE=UNAVAILABLE` and leaves PFC watchdog monitoring disabled. Other orchestration services can start. After the capability checks succeed, orchagent reads the timer ranges. If a range read fails, GLOBAL mode remains available and orchagent uses the YANG limits.

## 4. High-level design

### 4.1 Enable and disable monitoring

| Configuration change | Orchagent behavior in GLOBAL mode |
| --- | --- |
| Set both GLOBAL timers | Program both switch timer maps and the packet action. Enable detection and recovery on eligible queues of ports that already have entries. |
| Enable the PFC watchdog on a port | Retain the port entry. Enable the port's lossless queues when valid GLOBAL timers are in effect and the port has eligible traffic classes. |
| Change timers or action in a port entry | Keep the values in CONFIG_DB for compatibility. The queues continue to use the GLOBAL values, including ports whose stored action is `alert`. |
| Disable the PFC watchdog on a port | Disable that port's monitored queues. Other ports continue to use the shared settings. |
| Remove both GLOBAL timers | Disable all monitored queues and retain the port entries. Setting a valid timer pair starts monitoring those ports again. |

Orchagent validates a direct CONFIG_DB write before programming SAI. A single timer, an out-of-range value, or an invalid action causes an error log. Invalid values at startup leave monitoring disabled. During operation, the last valid settings stay in effect. Removing both timers is a valid request to stop monitoring.

Orchagent sets the detection time, restoration time and packet action in that order before it enables queues. If the first SET fails, orchagent keeps the current policy and retries the update. If a later SET fails, orchagent restores only the timers that changed under the active policy. If rollback fails, it attempts to disable the affected queues before retrying the update.

### 4.2 Detect and recover from a storm

The NVIDIA hardware offload path owns detection, mitigation, recovery, and re-arming. Orchagent programs the queues and records the notifications. A second storm on the same queue requires no new port command.

```mermaid
sequenceDiagram
    participant O as orchagent
    participant S as SAI and NVIDIA hardware offload
    participant C as COUNTERS_DB
    O->>S: Set shared timers and packet action
    O->>S: Enable detection and recovery on the lossless queue
    S->>S: Detect continuous pause and apply drop or forward
    S-->>O: DETECTED for the queue
    O->>C: Mark queue stormed and increment detection count
    S->>S: Observe no new pause frames for the restoration time
    S->>S: Restore queue and re-arm detection
    S-->>O: RECOVERED for the queue
    O->>C: Mark queue operational and increment recovery count
```

During mitigation, `drop` discards packets for the affected queue. With `forward`, packets can leave the queue despite incoming PFC pause frames. SAI samples receive pause counters to determine when the restoration interval has elapsed. Orchagent publishes the existing storm events and writes the detection and recovery messages to syslog.

### 4.3 Change configuration during a storm

| Request | Behavior |
| --- | --- |
| Change GLOBAL timers or action | The CLI stores valid values. Orchagent applies the update after the last stormed queue recovers. |
| Remove GLOBAL settings | The CLI rejects removal while any monitored queue is in a storm. If a direct CONFIG_DB write removes both timers, orchagent waits for all stormed queues to recover before disabling monitoring. |
| Disable a port | The CLI rejects a stop if that port has a stormed queue. If a direct CONFIG_DB write deletes `PFC_WD\|<port>`, orchagent waits for recovery on that port. Other ports can be disabled independently. |
| Disable RX PFC for some priorities | In GLOBAL mode, orchagent reads the current priority-to-queue map for the port. If a queue loses its last enabled RX priority, orchagent marks the storm as interrupted and the queue as operational. DLDR stays enabled. |
| Disable all RX PFC priorities | Orchagent ends all active storms on that port without reading the map. A TX-only change has no effect on storm state. |

CONFIG_DB holds the requested settings. During a storm, the new settings can therefore appear in `show pfcwd config` before they take effect.

## 5. CLI changes

Set the shared parameters once, then enable monitoring on Ethernet0 and Ethernet4. The existing port command requires a detection-time argument. In GLOBAL mode, the CLI warns that the shared timers and action take precedence over the port values.

```bash
sudo config pfcwd global set --detection-time 200 --restoration-time 400 --action drop
sudo config pfcwd start Ethernet0 200
sudo config pfcwd start Ethernet4 200
show pfcwd config
show pfcwd stats
```

- To change only the action, use `sudo config pfcwd global set --action forward`. An action alone cannot start monitoring.
- To disable one port, use `sudo pfcwd stop Ethernet0`. To suspend monitoring on all selected ports while keeping their entries, use `sudo config pfcwd global remove`. Removal preserves unrelated GLOBAL fields.
- With default provisioning enabled, `sudo config pfcwd start_default` replaces the selected port entries with their defaults. Only `HW_CAPABLE=GLOBAL` makes it write both GLOBAL timers as 200 ms and the action as `drop`, replacing any earlier values. If the mode has not yet been published, the command writes the software port defaults and polling interval and skips the GLOBAL timers and action. Run it again after GLOBAL mode appears, or set the GLOBAL values explicitly.
- In software mode, `global set` stores valid values and warns that the software PFC watchdog ignores them. On a platform that reports hardware recovery without GLOBAL support, or when `HW_CAPABLE=UNAVAILABLE`, the CLI rejects `global set` before it writes CONFIG_DB.
- GLOBAL mode rejects the software polling interval and Big Red Switch commands. Orchagent ignores stored `POLL_INTERVAL` and `BIG_RED_SWITCH` values in this mode.

## 6. SAI API

DLDR means PFC deadlock detection and recovery. During NVIDIA hardware offload initialization, orchagent calls `sai_query_attribute_capability()` for every SET attribute below. Each query must succeed and report `set_implemented`. Orchagent reads the timer ranges at startup. It logs the configured timer values without reading them back after each SET.

| SAI attribute | Operation | Purpose in GLOBAL mode |
| --- | --- | --- |
| `SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL` | SET | Set the detection time for traffic classes 0 through 7. |
| `SAI_SWITCH_ATTR_PFC_TC_DLR_INTERVAL` | SET | Set the restoration time for traffic classes 0 through 7. |
| `SAI_SWITCH_ATTR_PFC_DLR_PACKET_ACTION` | SET | Select `DROP` or `FORWARD` for all monitored queues. |
| `SAI_SWITCH_ATTR_QUEUE_PFC_DEADLOCK_NOTIFY` | SET | Register for `DETECTED` and `RECOVERED` notifications with the queue object ID. |
| `SAI_QUEUE_ATTR_ENABLE_PFC_DLDR` | SET | Enable or disable monitoring for one lossless queue. |
| `SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL_RANGE` | GET | Read the minimum and maximum detection times in milliseconds. |
| `SAI_SWITCH_ATTR_PFC_TC_DLR_INTERVAL_RANGE` | GET | Read the minimum and maximum restoration times in milliseconds. |
| `SAI_PORT_ATTR_QOS_PFC_PRIORITY_TO_QUEUE_MAP` | GET | Get the map ID when some RX PFC priorities are disabled on a port with an active storm. |
| `SAI_QOS_MAP_ATTR_MAP_TO_VALUE_LIST` | GET | Identify all PFC priorities mapped to each affected queue. |

SAI represents each switch timer as a map indexed by traffic class. Orchagent writes the same value to all eight entries in each map. It programs only switch timers on this path. Other platforms can continue to program port timers through their own orchestration path.

## 7. Database and YANG changes

### CONFIG_DB

The `sonic-pfcwd` YANG model permits three optional fields in `PFC_WD|GLOBAL`. Both timers must be present together. GLOBAL accepts `drop` (default) and `forward`. A port entry can still store `alert`.

| Timer | YANG range for GLOBAL and port entries | Existing port CLI range |
| --- | --- | --- |
| `detection_time` | 20–7500 ms | 100–5000 ms |
| `restoration_time` | 20–60000 ms | 100–60000 ms |

The polling-interval constraint applies only to port entries. For GLOBAL timers, the CLI and orchagent use the intersection of the YANG bounds and the SAI ranges when available. For example, a GLOBAL detection time of 20 ms is valid even if software provisioning stored a 1000 ms polling interval.

```json
{
  "PFC_WD": {
    "GLOBAL": {"detection_time": "200", "restoration_time": "400", "action": "drop"},
    "Ethernet0": {"detection_time": "200", "restoration_time": "800", "action": "alert"},
    "Ethernet4": {"detection_time": "200", "restoration_time": "400", "action": "drop"}
  }
}
```

This example includes an existing Ethernet0 entry with a restoration time of 800 ms and an action of `alert`. In GLOBAL mode, Ethernet0 and Ethernet4 both use the 400 ms restoration time and the `drop` action from the GLOBAL entry. The stored port values remain in CONFIG_DB.

### STATE_DB

Orchagent publishes startup state at `PFC_WD_STATE_TABLE|PFC_WD`.

| Field | Meaning |
| --- | --- |
| `HW_CAPABLE` | `GLOBAL` indicates support for switch-wide hardware recovery. `NONE` indicates software recovery. `UNAVAILABLE` indicates a failed required capability check. Other vendors do not need to publish this field. |
| `RECOVERY_MECHANISM` | `SOFTWARE` or `HARDWARE` after successful initialization. An `UNAVAILABLE` result takes precedence over a retained value. |
| `DETECTION_TIME_MIN`, `DETECTION_TIME_MAX`, `RESTORATION_TIME_MIN`, `RESTORATION_TIME_MAX` | Hardware limits in milliseconds. If either range GET fails at startup, orchagent logs a warning and leaves all four fields absent. |
| `DLR_PACKET_ACTION` | Switch packet action after programming. |

`show pfcwd config` and its `--json` form report the mode and the configured values. If the capability check fails, they report the initialization error. If only a range read fails, the CLI reports that the hardware range is unavailable.

### COUNTERS_DB

The hardware path reuses `COUNTERS:<queue oid>`. `PFC_WD_STATUS` is `stormed` or `operational`. The `PFC_WD_QUEUE_STATS_DEADLOCK_DETECTED` and `PFC_WD_QUEUE_STATS_DEADLOCK_RESTORED` fields count transitions for that queue.

Orchagent reads `SAI_QUEUE_STAT_PACKETS` and `SAI_QUEUE_STAT_DROPPED_PACKETS` at detection, once per second during the storm, and at recovery. The deltas supply the TX columns in `show pfcwd stats`. The RX columns show `N/A` because these counters describe an egress queue. Healthy queues require no PFC watchdog statistics polls or Lua processing in GLOBAL mode.

## 8. Upgrade and warm reboot

An upgrade preserves existing `PFC_WD` entries. If the upgraded system uses GLOBAL mode and has only port entries, monitoring stays disabled until the operator configures both GLOBAL timers. The operator can use `global set` to supply the shared settings or run `start_default` after GLOBAL mode becomes available to apply the defaults.

During a warm upgrade from software to GLOBAL hardware recovery, orchagent clears the old software PFC watchdog counters and state. A subsequent warm reboot in hardware mode retains the hardware PFC watchdog statistics.

The warm reboot script uses `pfcwd show stats --check-storm`. A confirmed storm (exit 1) blocks the reboot. If the check returns 2 because `HW_CAPABLE=UNAVAILABLE`, the script logs a warning and continues the remaining warm reboot checks. This permits a second warm reboot after capability discovery failed during the first warm startup. A retained queue counter cannot establish the current storm status in that case.

## 9. Restrictions

- A port entry cannot override a switch timer or the recovery action in GLOBAL mode. GLOBAL supports two mitigation actions, drop and forward.
- Hardware timer granularity can round the detection time up. Recovery latency includes the time to sample the pause counters.
- If orchagent cannot read the map during a partial RX PFC disable, it logs an error and keeps the storm state. It does not retry the read. If SAI sends no `RECOVERED` notification, the queue can remain marked as stormed.

## 10. Test plan

| Area | Verification |
| --- | --- |
| Shared settings | Configure GLOBAL first, then enable Ethernet0 and Ethernet4. Change the GLOBAL restoration time once and verify the new time on both ports. Change one port's stored timer and verify that both ports still use the GLOBAL time. |
| Port and GLOBAL lifecycle | Enable both ports first. Verify that monitoring starts only after both GLOBAL timers are set. Disable one port and verify that the other stays active. Remove GLOBAL, then set it again. Verify that monitoring resumes only on the port that still has an entry. |
| NVIDIA hardware offload | Check the switch timer maps and packet action in SAI. Verify that DLDR is enabled only on eligible queues of selected ports. Check that a failed required SET capability query produces `UNAVAILABLE` and that a failed range GET leaves GLOBAL mode active with YANG limits. |
| GLOBAL SET failures | Fail the first SET and verify that monitoring continues without rollback. Fail a later SET and verify that orchagent restores the changed timers. If rollback fails, verify that orchagent attempts to disable the affected queues. |
| Compatibility | On other vendors' software and per-port hardware platforms, verify existing startup, port commands, and recovery. Verify that per-port hardware rejects `global set` before writing CONFIG_DB. |
| Validation and defaults | Test each timer boundary and a value outside each limit. Reject a single GLOBAL timer and GLOBAL alert. Verify that an invalid direct write leaves monitoring off at startup and preserves the active policy at runtime. Run `start_default` before and after GLOBAL mode is published. |
| Detection and recovery | Inject a sustained pause on a lossless queue for drop and forward. Check traffic, status, events, and TX deltas. Stop the pause, wait for recovery, and repeat. Each storm must add one detection and one recovery to that queue. |
| RX PFC changes | Map two priorities to one queue. Disable one priority and verify that the storm continues. Disable the last priority and verify one recovery. Simulate a failed map read and check the error log and unchanged storm state. |
| Changes during storms | Storm two ports. Check CLI removal and port-stop rejection. Change GLOBAL and delete a port entry directly. Recover one port, then the other. Check that each operation takes effect at the boundary specified in section 4.3. |
| Scale | Use as many PFC-enabled ports as the testbed supports. Measure detection and restoration latency and CPU use for orchagent, syncd, and Redis. Compare idle CPU use with a software-release baseline on the same switch. |
| Upgrade and warm reboot | Upgrade a port-only configuration and enable GLOBAL. Check software-state cleanup and hardware counter retention. Verify warm reboot rejection during a confirmed storm and the warning path when current storm status is unavailable. |
