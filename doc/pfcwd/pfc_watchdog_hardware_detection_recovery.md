# PFC Watchdog Hardware-Based Detection and Recovery

## Table of Contents
- [PFC Watchdog Hardware-Based Detection and Recovery](#pfc-watchdog-hardware-based-detection-and-recovery)
  - [Table of Contents](#table-of-contents)
  - [Revision](#revision)
  - [Scope](#scope)
  - [Abbreviations](#abbreviations)
  - [1. Overview](#1-overview)
  - [2. Requirements](#2-requirements)
  - [3. Architecture Design](#3-architecture-design)
  - [4. High-Level Design](#4-high-level-design)
    - [4.1 Hardware Recovery Mechanism](#41-hardware-recovery-mechanism)
      - [4.1.1 Hardware vs Software Recovery Flow](#411-hardware-vs-software-recovery-flow)
      - [4.1.2 Hardware Recovery Workflow](#412-hardware-recovery-workflow)
    - [4.2 PFC Watchdog Orchagent Refactoring](#42-pfc-watchdog-orchagent-refactoring)
      - [Design Goals](#design-goals)
      - [Current Architecture](#current-architecture)
      - [Proposed Architecture](#proposed-architecture)
      - [Implementation Details](#implementation-details)
      - [PfcWdHwOrch vs PfcWdSwOrch Selection](#pfcwdhworch-vs-pfcwdsworch-selection)
  - [5. CLI Changes](#5-cli-changes)
    - [5.1 Configuration Validation](#51-configuration-validation)
    - [5.2 CLI Output](#52-cli-output)
    - [5.3 CLI Data Flow](#53-cli-data-flow)
    - [5.4 Timers Outside the Hardware Range at Startup](#54-timers-outside-the-hardware-range-at-startup)
  - [6. SAI API](#6-sai-api)
    - [6.1 SAI Attributes](#61-sai-attributes)
    - [6.2 SAI Events](#62-sai-events)
    - [6.3 SAI Statistics](#63-sai-statistics)
  - [7. Configuration and Management](#7-configuration-and-management)
    - [7.1 Database Schema](#71-database-schema)
  - [8. Manifest](#8-manifest)
  - [9. CLI-YANG Model Enhancements](#9-cli-yang-model-enhancements)
  - [10. Warmboot and Fastboot Design Impact](#10-warmboot-and-fastboot-design-impact)
  - [11. Restrictions/Limitations](#11-restrictionslimitations)
  - [12. Testing Requirements/Design](#12-testing-requirementsdesign)
    - [12.1 Additional Test Cases for Hardware Recovery](#121-additional-test-cases-for-hardware-recovery)
      - [CLI Output Testing](#cli-output-testing)
      - [Configuration Validation Testing](#configuration-validation-testing)
      - [Startup Timer Correction Testing](#startup-timer-correction-testing)
      - [Hardware Recovery Functionality Testing](#hardware-recovery-functionality-testing)
      - [Telemetry Testing](#telemetry-testing)

## Revision

| Rev | Date       | Author        | Change Description |
|-----|------------|---------------|--------------------|
| 0.1 | 12/13/2025 | Pinky Agrawal | Initial version    |
| 0.2 | 02/05/2026 | Pinky Agrawal | Addressed review comments: Added configuration validation using SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL_RANGE, clarified counter polling mechanism, updated show pfcwd status for software mode, added telemetry test cases |
| 0.3 | 06/09/2026 | Pinky Agrawal | HW-vs-SW recovery path is now determined solely by the SAI capability query; removed the SKU-based determination and the operator override for path selection (addresses review feedback from @eddyk-nvidia, @kperumalbfn, @yunang-c) |
| 0.4 | 12/03/2026 | Balaji Murali | Added section 5.4: timers already outside the hardware range when orchagent starts, per-timer ranges, value written for an out-of-range timer, platform independence; section 9: `sonic-pfcwd.yang` `POLL_INTERVAL` constraint; section 10: startup clear of the watchdog's STATE_DB entry; section 7.1: per-queue storm state and storm history; PFC stat history in both modes. Aligned sections 2, 4, 5.1-5.3, 6, 7, 11 and 12 with the orchagent and CLI design: three-way watchdog selection, detection and restoration ranges, STATE_DB and COUNTERS_DB schema, `show pfcwd config --json` instead of `show pfcwd status`, notification path and storm counters |

## Scope

This document describes the design for hardware-based PFC (Priority Flow Control) watchdog detection and recovery mechanism in SONiC. It covers the extension of existing software-based PFC watchdog functionality to support hardware-accelerated detection and recovery.

The term "hardware-based" (or "H/W") in this document refers to capabilities exposed through the SAI API layer. The actual implementation is vendor-specific and can be realized in various ways:
- Fully in hardware (ASIC)
- In ASIC firmware
- In the vendor SAI implementation
- Any combination of the above (e.g., detection in hardware/firmware and recovery in vendor SAI)

Throughout this document, wherever "H/W", "hardware", "ASIC", or similar terms are used to describe detection, recovery, or other operations, they refer to this vendor-specific implementation layer. This document focuses on the SONiC perspective and interactions with the SAI layer, without prescribing specific vendor implementation details.

## Abbreviations

| Abbreviation | Description |
|--------------|-------------|
| PFC | Priority Flow Control |
| HLD | High Level Design |
| SAI | Switch Abstraction Interface |
| CLI | Command Line Interface |
| ACL | Access Control List |
| TC | Traffic Class |
| DLR | Deadlock Recovery |
| DLD | Deadlock Detection |
| DLDR | Deadlock Detection and Recovery |

## 1. Overview

This design document is an extension of the existing PFC watchdog functionality described in the [PFC Watchdog Design](https://github.com/sonic-net/SONiC/wiki/PFC-Watchdog-Design). Newer network chips are capable of PFC storm detection and mitigation in the hardware without software intervention. Current implementation of software based PFC watchdog detection depends on constant polling of the queue's pause state, mitigation requires installation of ACLs to take drop action and restoration requires constant polling of PFC frames received on the queue.

This document provides an overview of the programming requirements to enable hardware based recovery for PFC watchdog.

## 2. Requirements

The hardware-based PFC watchdog recovery feature shall provide:

1. **Hardware Detection**: Automatic PFC deadlock detection in hardware without software polling
2. **Hardware Recovery**: Automatic recovery actions (drop/forward) performed by hardware
3. **Backward Compatibility**: Existing software-based PFC watchdog functionality remains unchanged
4. **Runtime Selection**: Automatic selection between hardware and software implementations based on the SAI capability query (on Broadcom platforms; orchagent's `PFC_DLR_INIT_ENABLE` environment variable can override it for PFC tests, section 4.2)
5. **Enhanced CLI**: `show pfcwd config` reports the recovery mode, and `show pfcwd config --json` adds the hardware timer ranges and, per port, the programming status and the timer values read back from hardware
6. **Error Handling**: Proper validation and error reporting for programming based on SAI errors

## 3. Architecture Design

The architecture maintains separation between hardware and software PFC watchdog implementations while sharing common CLI parsing and validation logic.

```
Current: Orch -> PfcWdOrch<Handler> -> PfcWdSwOrch<Handler>
Proposed: Orch -> PfcWdBaseOrch -> {PfcWdHwOrch | PfcWdSwOrch<Handler>}
```

## 4. High-Level Design

### 4.1 Hardware Recovery Mechanism

Hardware recovery mechanism requires the application to program certain SAI attributes to initiate hardware based PFC deadlock detection and recovery. The below table highlights the key differences between hardware and software recovery.
Each phase of hardware detection and recovery happens based on the programming of a corresponding SAI attribute.

| Phase | Software Recovery | Hardware Recovery |
| ----- | ----- | ----- |
| Deadlock detection requirement | Polling period for lua script configured in S/W | Enable h/w deadlock detection and recovery. Configure detection timer. Register callback for h/w events |
| Detection mechanism | Lua script polls the queue to check if queue received PFC frames continuously for detection time | H/w detects the deadlock and publishes an event to the s/w to take action, if required. |
| PFC pause frame handling | Software disables PFC by clearing the PFC mask bit for the affected queue (ignores incoming PFC pause frames) | H/W ignores PFC pause frames for the affected queue during storm mitigation. No action needed in orchagent. |
| Mitigation | Orchagent programs ACLS to take drop action or programs a zero-buffer profile | H/w takes the drop/forward action |
| Recovery requirement | Polling period for lua script configured in S/W | Configure recovery timer attribute |
| Recovery | Lua script polls if the queue remains unpaused for restoration-time amount of time to recover | H/W recovers the queue and publishes an event to the s/w when recovery completes. |

**Timer granularity constraints:**
- Hardware may have vendor-specific granularity limitations
- Configured values may differ from actual hardware-programmed values
- Timer value calculations and constraints are vendor-specific

**Hardware recovery advantages:**
- **Better accuracy in storm detection**: Hardware-based detection operates at line rate without software polling delays, providing more precise detection timing
- **Better accuracy in storm restoration**: Hardware-based restoration timing is more accurate as it doesn't depend on software polling intervals or system load
- **Reduced latency**: Hardware detection and recovery actions happen immediately without waiting for software polling cycles
- **Lower CPU overhead**: Eliminates continuous software polling, reducing CPU utilization and system load

#### 4.1.1 Hardware vs Software Recovery Flow

The following diagram illustrates the decision flow for selecting hardware vs software recovery (section 4.2) and where each watchdog keeps its state:

```mermaid
flowchart TD
    A[orchagent start, Broadcom platform] --> B{SAI queue capabilities}
    B -->|ENABLE_PFC_DLDR and PFC_DLR_INIT| C[PfcWdHwOrch]
    B -->|PFC_DLR_INIT only| D[PfcWdSwOrch with DLR handlers - hybrid]
    B -->|PFC_DLR_INIT not supported| E[PfcWdSwOrch with ACL handlers]

    C --> C1[STATE_DB PFC_WD_STATE_TABLE: RECOVERY_MECHANISM HARDWARE, timer ranges]
    D --> D1[STATE_DB PFC_WD_STATE_TABLE: RECOVERY_MECHANISM SOFTWARE]
    E --> D1

    C1 --> F[Per port: program action, timers, enable DLDR on lossless queues]
    F --> F1[STATE_DB PFC_WD_HW_STATE: configured or failed]
    F1 --> G[Hardware detects storm, applies action, sends DETECTED notification]
    G --> G1[COUNTERS_DB queue: PFC_WD_STATUS stormed, detect count]
    G --> G2[pfc-storm event published]
    G1 --> H[Hardware recovers queue, sends RECOVERED notification]
    H --> H1[COUNTERS_DB queue: PFC_WD_STATUS operational, restore count]

    D1 --> S[Lua plugins poll queue state through flex counters]
    S --> S1[Handlers apply the action, COUNTERS_DB queue status and counters]
```

#### 4.1.2 Hardware Recovery Workflow

The following diagram shows the detailed hardware recovery process:

```mermaid
sequenceDiagram
    participant CLI as CLI/Config
    participant Orch as PfcWdHwOrch
    participant SAI as SAI Layer
    participant HW as Hardware
    participant DB as COUNTERS_DB
    participant StateDB as STATE_DB

    CLI->>Orch: CONFIG_DB PFC_WD port entry
    Orch->>Orch: Check timers against the hardware ranges
    Orch->>SAI: SAI_SWITCH_ATTR_PFC_DLR_PACKET_ACTION (only when no port holds an action)
    Orch->>SAI: SAI_PORT_ATTR_PFC_TC_DLD_INTERVAL (lossless TCs)
    Orch->>SAI: SAI_PORT_ATTR_PFC_TC_DLR_INTERVAL (if a restoration time is configured)
    Orch->>SAI: SAI_QUEUE_ATTR_ENABLE_PFC_DLDR = true (each lossless queue)
    SAI->>HW: Program Hardware Timers
    Orch->>SAI: Get DLD / DLR intervals back
    Orch->>StateDB: PFC_WD_HW_STATE port row: status=configured,<br/>hw_detection_time, hw_restoration_time
    Orch->>DB: PFC_WD_STATUS=operational (each lossless queue)

    Note over HW: PFC Storm Occurs
    HW->>HW: Detect Storm (Hardware Timer)
    HW->>HW: Apply drop/forward action
    HW->>SAI: Deadlock event DETECTED
    SAI->>Orch: Via ASIC_DB NOTIFICATIONS channel
    Orch->>SAI: Read queue stats as the storm baseline (kept in memory)
    Orch->>DB: PFC_WD_STATUS=stormed,<br/>DEADLOCK_DETECTED++, *_LAST counters reset
    loop Every second while in storm
        Orch->>SAI: Read SAI_QUEUE_STAT_PACKETS / DROPPED_PACKETS
        Orch->>DB: Update storm counters
    end

    Note over HW: Storm Subsides
    HW->>HW: Restoration Timer Expires
    HW->>HW: Restore Normal Operation
    HW->>SAI: Deadlock event RECOVERED
    SAI->>Orch: Via ASIC_DB NOTIFICATIONS channel
    Orch->>DB: PFC_WD_STATUS=operational,<br/>DEADLOCK_RESTORED++, final storm counters
```

The event reaches orchagent on the ASIC_DB `NOTIFICATIONS` channel. In the default redis mode, syncd publishes it there; in ZMQ mode, orchagent's SAI callback republishes it there. `PfcWdHwOrch` handles it on the orchagent thread. A repeated DETECTED or RECOVERED for a queue already in that state is not counted again. Recovery is always hardware-managed: the hardware watchdog does not use `SAI_QUEUE_ATTR_PFC_DLR_INIT` or app-managed recovery.

### 4.2 PFC Watchdog Orchagent Refactoring

This document outlines a proposal to refactor the PFC watchdog orchestrator architecture to support both hardware-based and software-based PFC recovery mechanisms.

#### Design Goals

- **Clean separation**: Hardware-specific logic isolated from software watchdog logic  
- **Backward compatibility**: Existing software implementation remains unchanged  
- **Code reuse**: Common functionality (CLI parsing, validation) remains in one place for both.

#### Current Architecture

```
Orch (base class)
  └── PfcWdOrch<DropHandler, ForwardHandler> (template class)
      └── PfcWdSwOrch<DropHandler, ForwardHandler> (template class)
```

#### Proposed Architecture

```
Orch (base class)
  └── PfcWdBaseOrch (new base class)
      ├── PfcWdHwOrch (new hardware-based class - no handlers)
      └── PfcWdSwOrch<DropHandler, ForwardHandler> (existing template class)
```

#### Implementation Details

`PfcWdBaseOrch` is the new base class that will have the common logic of parsing the CLI and creating the tasks. This implementation exists in `PfcWdOrch` today and will be moved to this new class. `PfcWdOrch` will be removed and renamed to `PfcWdBaseOrch` without the template parameters.

`PfcWdHwOrch` is the new class that will handle hardware recovery mechanisms. There will be no handlers defined in hardware-based recovery unlike software recovery which defines drop and forward handlers. For storm detection and storm counters, `PfcWdHwOrch` registers nothing for flex counter polling and runs no Lua plugins. When a queue enters a storm, it reads `SAI_QUEUE_STAT_PACKETS` and `SAI_QUEUE_STAT_DROPPED_PACKETS` from SAI as a baseline. It reads them again every second while the queue is in storm, and once more when the queue recovers. It writes the storm counters to the queue's COUNTERS_DB entry, in the software watchdog's TX fields; the RX fields stay 0, since the hardware watchdog does not count RX (section 7.1).

PFC stat history (`pfc_stat_history`) works in both modes. The software watchdog records it in its detection plugin. On a port with history enabled, `PfcWdHwOrch` registers the port's PFC RX and ON2OFF counters for the lossless priorities, and the lossless queues' pause status, in the `PFC_WD` flex counter group. That group's only plugin in hardware mode, `pfc_stat_history.lua`, writes the same history fields as the software watchdog (section 7.1). Nothing is registered for a port without history.

#### PfcWdHwOrch vs PfcWdSwOrch Selection

At init, SwitchOrch queries two queue capabilities, `SAI_QUEUE_ATTR_ENABLE_PFC_DLDR` and `SAI_QUEUE_ATTR_PFC_DLR_INIT`, and publishes them in STATE_DB `SWITCH_CAPABILITY|switch` as `PFC_DLDR_CAPABLE` and `PFC_DLR_INIT_CAPABLE`. On Broadcom platforms, orchagent passes them to `selectPfcWdRecoveryMode(dldrCapable, dlrInitCapable)`, which picks the watchdog:

| `ENABLE_PFC_DLDR` | `PFC_DLR_INIT` | Watchdog | Class |
| --- | --- | --- | --- |
| supported | supported | hardware | `PfcWdHwOrch` |
| not supported | supported | hybrid: software detection, recovery through `SAI_QUEUE_ATTR_PFC_DLR_INIT` | `PfcWdSwOrch<PfcWdDlrHandler, PfcWdDlrHandler>` |
| either | not supported | software | `PfcWdSwOrch<PfcWdAclHandler, PfcWdLossyHandler>` |

For PFC tests, orchagent's `PFC_DLR_INIT_ENABLE` environment variable overrides the capabilities: `1` treats `PFC_DLR_INIT` as supported, and `0` treats both as not supported, which selects the software watchdog.

Each watchdog writes its mode to STATE_DB `PFC_WD_STATE_TABLE|PFC_WD` `RECOVERY_MECHANISM` when it is built: `HARDWARE` for `PfcWdHwOrch`, `SOFTWARE` for the software and hybrid watchdogs.

## 5. CLI Changes

All existing CLI commands for PFC watchdog keep their syntax as documented in [section 2.7 of the PFC Watchdog Design](https://github.com/sonic-net/SONiC/wiki/PFC-Watchdog-Design#27-cli). In hardware mode, `config pfcwd start` also checks the hardware ranges and action (section 5.1), and `show pfcwd config` shows the hardware information (section 5.2). The CLI refuses `config pfcwd interval` and `config pfcwd big_red_switch` ("Error: This command is not supported with hardware based PFC watchdog"), and refuses `config pfcwd stop` on ports with a queue in storm.

### 5.1 Configuration Validation

During orchagent initialization, the hardware watchdog queries `SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL_RANGE` for the detection time and `SAI_SWITCH_ATTR_PFC_TC_DLR_INTERVAL_RANGE` for the restoration time, and stores both ranges in STATE_DB. Each timer is checked against its own range, in the CLI and in orchagent.

**Validation Process:**
1. **Initialization**: During orchagent startup, query both ranges and store them in STATE_DB with the recovery mode
2. **Config Validation**: In hardware mode, `config pfcwd start` checks each timer against the range both the hardware and `sonic-pfcwd.yang` allow (100-5000 ms detection, 100-60000 ms restoration). If no restoration time is given, the default (twice the detection time) is capped at the hardware maximum. The CLI also requires the action used by the ports already configured, since the hardware has one action for all ports (`DLR_PACKET_ACTION`)
3. **Rejection**: The CLI rejects an out-of-range value with an error. orchagent also rejects a port whose detection or restoration time is outside the reported range, or whose action is `alert`, logs the error and does not program the port. The CLI does not check for `alert`, so such a port is accepted into CONFIG_DB but gets no watchdog
4. **Programming**: Only valid configurations are programmed to hardware

If the range query fails, orchagent stores no ranges and does not check the timers against the hardware; the SAI reports any value it does not accept. The CLI then has no hardware range to check against.

**STATE_DB Storage:**
The recovery mode, the hardware timer ranges and the switch-level action are stored in STATE_DB for access by the CLI and other components:
```
PFC_WD_STATE_TABLE|PFC_WD
    "RECOVERY_MECHANISM": "HARDWARE" | "SOFTWARE"
    "DETECTION_TIME_MIN": <value_in_ms>      // hardware mode only
    "DETECTION_TIME_MAX": <value_in_ms>      // hardware mode only
    "RESTORATION_TIME_MIN": <value_in_ms>    // hardware mode only
    "RESTORATION_TIME_MAX": <value_in_ms>    // hardware mode only
    "DLR_PACKET_ACTION": "drop" | "forward" | "unknown"   // hardware mode only
```
**Example:**
```bash
# Hardware ranges: detection 1-1500 ms, restoration 100-1000 ms
admin@sonic:~$ sudo config pfcwd start --action drop --restoration-time 2000 Ethernet0 400
Error: restoration_time 2000ms is outside hardware supported range [100-1000]ms

admin@sonic:~$ sudo config pfcwd start --action drop --restoration-time 800 Ethernet0 400
Configuration submitted. Run 'show pfcwd config' to verify hardware programming.
```

**Hardware Constraints:**

Even with validation, hardware may have additional constraints:

**Timer granularity**
The actual value programmed in hardware may differ from the value configured through the CLI due to vendor-specific granularity constraints and timer implementation details.

There is no SAI attribute for the granularity. After programming a port, orchagent reads `SAI_PORT_ATTR_PFC_TC_DLD_INTERVAL` and `SAI_PORT_ATTR_PFC_TC_DLR_INTERVAL` back, logs a warning if they differ from the values sent, and stores them in STATE_DB `PFC_WD_HW_STATE|<port>` as `hw_detection_time` and `hw_restoration_time`. If the read fails, the configured values are stored. `show pfcwd config --json` shows them next to the configured values (section 5.2).

### 5.2 CLI Output
The hardware-specific information is shown by the existing `show pfcwd config` command. No new command is needed.

- `show pfcwd config`: in hardware mode, prints `Recovery mode: hardware` above the port table. It does not print the `PFC_WD|GLOBAL` polling interval and `BIG_RED_SWITCH` lines, since the hardware watchdog does not apply `PFC_WD|GLOBAL`.
- `show pfcwd config --json` adds:
  - `mode`: `hardware` or `software`
  - `hw_detection_time_ms` and `hw_restoration_time_ms`: the `min` and `max` each timer can be set to, within both the hardware range and the `sonic-pfcwd.yang` range (hardware mode only)
  - per port, `hw_detection_time`, `hw_restoration_time` and `hw_status`, from STATE_DB `PFC_WD_HW_STATE|<port>` (hardware mode only)
- `show pfcwd stats` reads the queue counters from COUNTERS_DB in both modes (section 7.1). In hardware mode it shows the RX columns as `N/A`, since the hardware watchdog does not count RX.

**Timer determination for hardware-based model**
For hardware-based recovery, the actual timer values programmed in hardware are determined through the following process:
1. **User Configuration**: User configures desired timer values through CLI
2. **Range Validation**: The CLI and orchagent check the detection time against `SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL_RANGE` and the restoration time against `SAI_SWITCH_ATTR_PFC_TC_DLR_INTERVAL_RANGE`
3. **Value Adjustment**: The actual programmed value may differ from the configured value based on vendor-specific hardware constraints and granularity requirements
4. **Hardware Programming**: Program the timer value using `SAI_PORT_ATTR_PFC_TC_DLD_INTERVAL` / `SAI_PORT_ATTR_PFC_TC_DLR_INTERVAL`
5. **Verification**: orchagent reads the programmed values back and stores them in STATE_DB, where `show pfcwd config --json` shows them

**Note:** The timer value calculation and adjustment is vendor-specific and depends on the hardware implementation.


### 5.3 CLI Data Flow

The following diagram illustrates how `show pfcwd config --json` retrieves and displays information:

```mermaid
flowchart TB
    A[show pfcwd config --json] --> B[STATE_DB PFC_WD_STATE_TABLE PFC_WD]
    A --> C[CONFIG_DB PFC_WD per port]
    A --> D[STATE_DB PFC_WD_HW_STATE per port]

    B --> E[mode: hardware or software]
    B --> F[hw_detection_time_ms, hw_restoration_time_ms: min, max]

    C --> G[action, detection_time, restoration_time, pfc_stat_history]

    D --> H[hw_status]
    D --> I[hw_detection_time, hw_restoration_time]

    E --> K[JSON output]
    F --> K
    G --> K
    H --> K
    I --> K
```

`PFC_WD_HW_STATE` is read only in hardware mode.

**Example: ASIC with Hardware Recovery**

```shell
admin@sonic:~$ show pfcwd config
Recovery mode: hardware
      PORT    ACTION    DETECTION TIME    RESTORATION TIME    HISTORY
----------  --------  ----------------  ------------------  ---------
 Ethernet0      drop               400                 800    disable
 Ethernet8      drop              1600                1600    disable
Ethernet16      drop               400                 800    disable
```

```shell
admin@sonic:~$ show pfcwd config --json
{
    "big_red_switch": null,
    "hw_detection_time_ms": {
        "max": 1500,
        "min": 100
    },
    "hw_restoration_time_ms": {
        "max": 1000,
        "min": 100
    },
    "mode": "hardware",
    "poll_interval": null,
    "ports": {
        "Ethernet0": {
            "action": "drop",
            "detection_time": "400",
            "hw_detection_time": "400",
            "hw_restoration_time": "800",
            "hw_status": "configured",
            "pfc_stat_history": "disable",
            "restoration_time": "800"
        },
        "Ethernet16": {
            "action": "drop",
            "detection_time": "400",
            "hw_detection_time": null,
            "hw_restoration_time": null,
            "hw_status": "failed",
            "pfc_stat_history": "disable",
            "restoration_time": "800"
        },
        "Ethernet8": {
            "action": "drop",
            "detection_time": "1600",
            "hw_detection_time": null,
            "hw_restoration_time": null,
            "hw_status": null,
            "pfc_stat_history": "disable",
            "restoration_time": "1600"
        }
    }
}
```

**Key Observations:**
- **mode**: Indicates whether hardware or software mode is in use
- **hw_detection_time_ms / hw_restoration_time_ms**: The values each timer can be set to, from the hardware ranges (queried from SAI) and the `sonic-pfcwd.yang` ranges
- **hw_status**: `configured` if hardware programming succeeded, `failed` if it failed (Ethernet16). A port orchagent rejected before it was ever programmed, for example a timer outside the hardware range (Ethernet8), has no `PFC_WD_HW_STATE` row, so its hardware fields are `null`. orchagent checks the ranges before it tears down an existing configuration, so a port that was already programmed keeps its programming and its row when a change is rejected
- **hw_detection_time / hw_restoration_time**: The values read back from hardware after programming
- **Configuration verification**: `detection_time` and `restoration_time` are what the user requested; the `hw_` fields are what the hardware holds

**Example: ASIC with Software Recovery**

For platforms using software-based PFC watchdog recovery, `show pfcwd config` prints no recovery mode line, and `show pfcwd config --json` reports `"mode": "software"` with no hardware fields.

### 5.4 Timers Outside the Hardware Range at Startup

Section 5.1 rejects an out-of-range timer when it is configured. It does not cover a `PFC_WD` table that is already outside the hardware range when orchagent starts. orchagent refuses each such port, so the port gets no watchdog while CONFIG_DB says it is configured. This happens when:

- **First boot from minigraph**: `config load_minigraph` runs `pfcwd start_default` before swss starts. STATE_DB does not yet say which watchdog runs, so `start_default` writes the software defaults: 200 ms multiplied by the number of 32-port groups, and `PFC_WD|GLOBAL` `POLL_INTERVAL`. In hardware mode it writes 200 ms, not scaled and kept within the hardware range, and removes any `POLL_INTERVAL`. With enough ports the scaled value exceeds the hardware maximum, and then no port gets a watchdog.
- **Upgrade**: a config saved by an image that ran the software watchdog keeps the scaled timers and `POLL_INTERVAL`.
- **Timers configured before the hardware range was known**, for example in a saved config.

**Boot-time correction**

A boot service, `pfcwd-hw-defaults.service`, runs `pfcwd_hw_defaults` once swss has started. In each namespace:

1. It waits, up to a time limit, for orchagent to report the watchdog mode in STATE_DB. It stops at once where STATE_DB `SWITCH_CAPABILITY|switch` `PFC_DLDR_CAPABLE` is `false` (no `SAI_QUEUE_ATTR_ENABLE_PFC_DLDR` support), since the hardware watchdog cannot run without it. It changes nothing where the mode is software, or where no mode is reported by the time limit. The hybrid watchdog (software detection, recovery through `SAI_QUEUE_ATTR_PFC_DLR_INIT`) reports its mode as software.
2. Where the mode is hardware, `DEVICE_METADATA|localhost` `default_pfcwd_status` is `enable`, and `PFC_WD` is still exactly what software-mode `pfcwd start_default` writes for this switch, it runs `pfcwd start_default` again, which writes the hardware defaults. A table anyone changed is kept, including a port whose row `pfcwd stop` removed. On a multi-ASIC switch it re-runs only if this holds in every namespace where the default is enabled, because `start_default` configures them all.
3. It brings any timer still outside the hardware range to the nearest allowed value (below), and removes the software watchdog's `POLL_INTERVAL`, which the hardware watchdog does not use. Other `PFC_WD|GLOBAL` fields such as `BIG_RED_SWITCH` are kept, with a warning that the hardware watchdog does not apply them. If orchagent reports no range, timers are left as they are (orchagent does not check them either); `POLL_INTERVAL` is still removed.

It does not save the config. Until `config save`, each boot and `config reload` corrects the saved values again; once they are in range, it changes nothing. The service does not delay boot or `config reload`.

swss.sh does not clear the watchdog's STATE_DB entry (mode and ranges), and orchagent deletes it only when it builds the watchdog, which can be minutes after swss starts. So swss.sh deletes it on every start, warm and fast included, and the service reads only the current run's mode. Each watchdog writes the entry again when orchagent builds it. While the entry is missing, the CLI behaves as in software mode: no hardware range check, the `POLL_INTERVAL` check applies, and `show pfcwd config` shows software mode.

**Each timer has its own range**

Detection and restoration times are corrected separately, each into its own range: `SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL_RANGE` for detection and `SAI_SWITCH_ATTR_PFC_TC_DLR_INTERVAL_RANGE` for restoration. orchagent reads both when the hardware watchdog starts and publishes them in STATE_DB. For example, with a detection range of 1-1500 ms and a restoration range of 100-1000 ms, a port configured with 1600 ms for both becomes 1500 ms detection and 1000 ms restoration.

**Value written for an out-of-range timer**

A timer below its range is set to the larger of the SAI minimum and the `sonic-pfcwd.yang` minimum (100 ms). A timer above its range is set to the smaller of the SAI maximum and the `sonic-pfcwd.yang` maximum (5000 ms detection, 60000 ms restoration). The value is not rounded to a 100 ms step; it is the bound itself. `pfcwd start` accepts any integer in the YANG range, not only multiples of 100 ms. If a timer has no value in both ranges (for example, a SAI maximum below 100 ms), it is left unchanged and logged, and `start_default` is not re-run.

How the hardware rounds a configured value is the SAI's timer granularity (section 5.1, Hardware Constraints). There is no SAI attribute for it (section 6.1). After programming a port, orchagent records in STATE_DB the values the SAI's get returns, or the configured values if the get fails. These show the rounding where the SAI reports it.

**Platforms**

Nothing in this logic depends on the ASIC. It acts only where orchagent reports the hardware watchdog, and uses the ranges the SAI reported on that switch. On platforms that run the software watchdog, including the hybrid one, it changes nothing.

## 6. SAI API

Following SAI statistics and attributes are used in this feature:

### 6.1 SAI Attributes

**Queue Attributes (SAI_OBJECT_TYPE_QUEUE):**

| SAI Attribute | Type | Flags | Description |
| ------------- | ---- | ----- | ----------- |
| `SAI_QUEUE_ATTR_ENABLE_PFC_DLDR` | bool | CREATE_AND_SET | Enable PFC deadlock detection and recovery on a lossless queue |
| `SAI_QUEUE_ATTR_PFC_DLR_INIT` | bool | CREATE_AND_SET | Start/stop PFC deadlock recovery manually (app-managed recovery) |

**Port Attributes (SAI_OBJECT_TYPE_PORT):**

| SAI Attribute | Type | Flags | Description |
| ------------- | ---- | ----- | ----------- |
| `SAI_PORT_ATTR_PFC_TC_DLD_INTERVAL_RANGE` | sai_u32_range_t | READ_ONLY | Query supported detection timer range per port (capability query) |
| `SAI_PORT_ATTR_PFC_TC_DLD_INTERVAL` | sai_map_list_t | CREATE_AND_SET | Detection timer intervals per port/per TC in milliseconds |
| `SAI_PORT_ATTR_PFC_TC_DLR_INTERVAL_RANGE` | sai_u32_range_t | READ_ONLY | Query supported recovery timer range per port (capability query) |
| `SAI_PORT_ATTR_PFC_TC_DLR_INTERVAL` | sai_map_list_t | CREATE_AND_SET | Recovery timer intervals per port/per TC in milliseconds |

**Switch Attributes (SAI_OBJECT_TYPE_SWITCH):**

| SAI Attribute | Type | Flags | Description |
| ------------- | ---- | ----- | ----------- |
| `SAI_SWITCH_ATTR_QUEUE_PFC_DEADLOCK_NOTIFY` | sai_pointer_t | CREATE_AND_SET | Register callback for PFC deadlock events |
| `SAI_SWITCH_ATTR_PFC_DLR_PACKET_ACTION` | sai_packet_action_t | CREATE_AND_SET | Configure drop/forward action during recovery |
| `SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL_RANGE` | sai_u32_range_t | READ_ONLY | Query supported detection timer range at switch level (capability query) |
| `SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL` | sai_map_list_t | CREATE_AND_SET | Switch-level detection timer intervals per TC in milliseconds (global default for all ports) |
| `SAI_SWITCH_ATTR_PFC_TC_DLR_INTERVAL_RANGE` | sai_u32_range_t | READ_ONLY | Query supported recovery timer range at switch level (capability query) |
| `SAI_SWITCH_ATTR_PFC_TC_DLR_INTERVAL` | sai_map_list_t | CREATE_AND_SET | Switch-level recovery timer intervals per TC in milliseconds (global default for all ports) |

**Notes:**
- The `*_RANGE` attributes are READ_ONLY and used to query hardware capabilities (min/max timer values)
- **Switch-level vs Port-level attributes**: Some platforms use a single set of timers for all ports (switch-level). Other platforms may support per-port timer configuration. The switch-level attributes (`SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL` / `SAI_SWITCH_ATTR_PFC_TC_DLR_INTERVAL`) can be used to set global defaults, which can be overridden by port-level attributes (`SAI_PORT_ATTR_PFC_TC_DLD_INTERVAL` / `SAI_PORT_ATTR_PFC_TC_DLR_INTERVAL`) when supported by the platform
- There is no READ_ONLY attribute to query the timer granularity; orchagent reads the programmed intervals back instead (section 5.1)

**Attributes orchagent uses:**
- Switch: `SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL_RANGE` and `SAI_SWITCH_ATTR_PFC_TC_DLR_INTERVAL_RANGE` are read at init. `SAI_SWITCH_ATTR_PFC_DLR_PACKET_ACTION` is set when a port is configured while no port holds an action, and is the action for all ports. `SAI_SWITCH_ATTR_QUEUE_PFC_DEADLOCK_NOTIFY` is set when the SAI reports it as supported. The switch-level `SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL` / `SAI_SWITCH_ATTR_PFC_TC_DLR_INTERVAL` are not used.
- Port: `SAI_PORT_ATTR_PFC_TC_DLD_INTERVAL` and, if a restoration time is configured, `SAI_PORT_ATTR_PFC_TC_DLR_INTERVAL` are set for the port's lossless TCs, read back after programming, and cleared with an empty list when the watchdog stops on the port. The port-level `*_RANGE` attributes are not used.
- Queue: `SAI_QUEUE_ATTR_ENABLE_PFC_DLDR` is set on each lossless queue when the watchdog starts on the port, and cleared when it stops. `SAI_QUEUE_ATTR_PFC_DLR_INIT` is only queried as a capability for watchdog selection (section 4.2); the hardware watchdog does not set it. The hybrid watchdog sets it to start and stop recovery.

### 6.2 SAI Events

- `SAI_QUEUE_PFC_DEADLOCK_EVENT_TYPE_DETECTED` - PFC deadlock detected event
- `SAI_QUEUE_PFC_DEADLOCK_EVENT_TYPE_RECOVERED` - PFC deadlock recovered event

### 6.3 SAI Statistics

Hardware-based PFC watchdog reads these SAI statistics directly from SAI while a queue is in storm (section 4.2):

- `SAI_QUEUE_STAT_PACKETS` - Queue packet counters
- `SAI_QUEUE_STAT_DROPPED_PACKETS` - Queue dropped packet counters

## 7. Configuration and Management

The hardware-based PFC watchdog uses the same configuration interface as the existing software implementation:

- Configuration is done through CONFIG_DB PFC_WD table
- Runtime selection between hardware and software is automatic based on platform capabilities
- No additional configuration parameters are required for hardware mode
- In hardware mode, `PFC_WD|GLOBAL` (`POLL_INTERVAL`, `BIG_RED_SWITCH`) is not applied, and the `alert` action is not supported
- `pfc_stat_history` works in both modes (section 4.2)

### 7.1 Database Schema

The following tables track the PFC watchdog mode, capabilities and per-port status for both hardware and software-based methods. They are the data source for `show pfcwd config --json`, `show pfcwd stats`, `show pfcwd stats --history`, `show pfc counters --history` and telemetry.

**PFC_WD_STATE_TABLE (STATE_DB):**

The recovery mode and, in hardware mode, the timer ranges and the switch-level action (section 5.1). When orchagent builds the watchdog, it deletes the entry and the watchdog then writes `RECOVERY_MECHANISM`. swss.sh also deletes the entry on every start, since orchagent may build the watchdog minutes later (section 5.4).

```
PFC_WD_STATE_TABLE|PFC_WD
    "RECOVERY_MECHANISM": "HARDWARE"
    "DETECTION_TIME_MIN": "1"
    "DETECTION_TIME_MAX": "1500"
    "RESTORATION_TIME_MIN": "100"
    "RESTORATION_TIME_MAX": "1000"
    "DLR_PACKET_ACTION": "drop"
```

**PFC_WD_HW_STATE (STATE_DB, hardware mode):**

One row per port the hardware watchdog programs. The row is removed when the watchdog stops on the port, and the hardware watchdog removes all rows when it starts.

```
PFC_WD_HW_STATE|<port_name>
    "recovery_type": "hardware"
    "status": "configured" | "failed"
    "hw_detection_time": <value_in_ms>              // read back from hardware; configured value if the read fails
    "hw_restoration_time": <value_in_ms>            // read back from hardware; configured value if the read fails
    "configured_detection_time": <value_in_ms>
    "configured_restoration_time": <value_in_ms>    // only if configured
    "action": "drop" | "forward"
```

A port whose programming failed, or that has no lossless TC, has only `recovery_type` and `status` `failed`.

**PFC_WD_SW_STATE_TABLE (STATE_DB, software and hybrid modes):**

One row per lossless queue the software watchdog watches.

```
PFC_WD_SW_STATE_TABLE|<port_name>:<queue_index>
    "status": "configured" | "failed"
```

**SWITCH_CAPABILITY (STATE_DB):**

The capabilities used to select the watchdog (section 4.2).

```
SWITCH_CAPABILITY|switch
    "PFC_DLDR_CAPABLE": "true" | "false"
    "PFC_DLR_INIT_CAPABLE": "true" | "false"
```

**Queue counters (COUNTERS_DB, both modes):**

Storm state and counters are kept in each watched queue's COUNTERS_DB entry. The hardware watchdog sets `PFC_WD_STATUS` to `operational` when it starts on the port, and removes it when it stops. Both modes write the status, the detect and restore counts and the TX counters. The RX counters are counted only by the software watchdog. The software watchdog also writes `PFC_WD_DETECTION_TIME`, `PFC_WD_RESTORATION_TIME` and `PFC_WD_ACTION` there for its Lua plugins. Both modes write `PFC_STAT_HISTORY` on a queue whose port has history enabled.

```
COUNTERS:<queue_oid>
    "PFC_WD_STATUS": "operational" | "stormed"
    "PFC_WD_QUEUE_STATS_DEADLOCK_DETECTED": <number>
    "PFC_WD_QUEUE_STATS_DEADLOCK_RESTORED": <number>
    "PFC_WD_QUEUE_STATS_TX_PACKETS": <number>
    "PFC_WD_QUEUE_STATS_TX_DROPPED_PACKETS": <number>
    "PFC_WD_QUEUE_STATS_RX_PACKETS": <number>           // software mode only
    "PFC_WD_QUEUE_STATS_RX_DROPPED_PACKETS": <number>   // software mode only
    "PFC_WD_QUEUE_STATS_TX_PACKETS_LAST": <number>
    "PFC_WD_QUEUE_STATS_TX_DROPPED_PACKETS_LAST": <number>
    "PFC_WD_QUEUE_STATS_RX_PACKETS_LAST": <number>
    "PFC_WD_QUEUE_STATS_RX_DROPPED_PACKETS_LAST": <number>
```

**PFC_WD_STATE and PFC_WD_STORM_HISTORY (STATE_DB, both modes):**

Each watched queue's storm state, and a record of its last 10 storms, for `show pfcwd stats --history`. Both watchdogs write them when they report a storm detected or restored. Times are microseconds since the epoch. A cold start clears `PFC_WD_STATE` and marks any storm still open in `PFC_WD_STORM_HISTORY` as interrupted; a warm start keeps both, and a detection replayed for a storm still open continues that storm. A storm whose handling ends without a restore (Big Red Switch, or the watchdog stopped or restarted on the port) is marked interrupted. Deleting a port's `PFC_WD` entry deletes its rows in both tables.

```
PFC_WD_STATE|<port_name>|<queue_index>
    "status": "storm_detected" | "storm_restored"
    "detection_count": <number>
    "restoration_count": <number>
    "last_detection_time": <microseconds>
    "last_restoration_time": <microseconds>
    "storm_duration_ms": <value_in_ms>

PFC_WD_STORM_HISTORY|<port_name>|<queue_index>
    "last_storm": <N>                       // number of the latest storm; the last 10 are kept
    "storm_<N>_detected": <microseconds>
    "storm_<N>_mechanism": "HARDWARE" | "SOFTWARE"
    "storm_<N>_restored": <microseconds>     // or "storm_<N>_interrupted": <microseconds>
    "storm_<N>_duration_ms": <value_in_ms>
    "storm_<N>_tx_packets": <number>
    "storm_<N>_tx_dropped": <number>
    "storm_<N>_rx_packets": <number>         // 0 in hardware mode
    "storm_<N>_rx_dropped": <number>         // 0 in hardware mode
```

**PFC stat history (COUNTERS_DB, both modes):**

On a port with `pfc_stat_history` enabled, the history is kept in the port's COUNTERS_DB entry for each lossless priority. The total is estimated only when the SAI does not provide `SAI_PORT_STAT_PFC_<prio>_RX_PAUSE_DURATION_US`.

```
COUNTERS:<port_oid>
    "EST_PORT_STAT_PFC_<prio>_RX_PAUSE_DURATION_US": <microseconds>
    "EST_PORT_STAT_PFC_<prio>_RECENT_PAUSE_TIME_US": <microseconds>
    "EST_PORT_STAT_PFC_<prio>_RECENT_PAUSE_TIMESTAMP": <timestamp>
```

**Example Entries:**

PFC_WD_HW_STATE (hardware mode):
```
PFC_WD_HW_STATE|Ethernet0
    "recovery_type": "hardware"
    "status": "configured"
    "hw_detection_time": "400"
    "hw_restoration_time": "800"
    "configured_detection_time": "400"
    "configured_restoration_time": "800"
    "action": "drop"
```

PFC_WD_SW_STATE_TABLE (software mode):
```
PFC_WD_SW_STATE_TABLE|Ethernet8:3
    "status": "configured"
```

## 8. Manifest

Not applicable - this is a core SONiC feature enhancement.

## 9. CLI-YANG Model Enhancements

No new YANG model is required for this feature. The hardware fields shown by `show pfcwd config --json` are operational state data, not configuration data.

**Rationale**: The hardware fields are runtime operational data (timer values read back from hardware, timer ranges, recovery mode) rather than user configuration. This operational data is derived from:
- Platform hardware capabilities (timer ranges)
- Runtime hardware programming (actual timer values)
- SAI capability queries (recovery mode selection)

One existing constraint in `sonic-pfcwd.yang` changes. The `detection_time` and `restoration_time` `must` expressions compare a port's timer with `PFC_WD|GLOBAL` `POLL_INTERVAL` whenever a GLOBAL row exists. The hardware watchdog takes no `POLL_INTERVAL`, so `pfcwd start_default` in hardware mode and the boot-time correction (section 5.4) remove it and keep the other GLOBAL fields. A GLOBAL row without `POLL_INTERVAL`, for example one holding only `BIG_RED_SWITCH`, would then make every port timer invalid. The expressions compare a timer with `POLL_INTERVAL` only when GLOBAL has `POLL_INTERVAL`.

No new configuration fields are needed; all user-configurable parameters (detection_time, restoration_time, action, etc.) are already supported.

## 10. Warmboot and Fastboot Design Impact

The hardware PFC watchdog configuration will be restored during the warmboot process through the standard CONFIG_DB restoration mechanism.

swss.sh deletes the watchdog's STATE_DB entry (mode and ranges) on every start, warm and fast included. orchagent deletes it again when it builds the watchdog, and the watchdog then writes it (section 5.4). Until then, readers of that entry see no mode, as on a cold boot, and the CLI behaves as in software mode.

## 11. Restrictions/Limitations

- Hardware timer granularity constraints may prevent exact timer value programming
- Platform-specific upper limits on timer values may apply
- All ports share one hardware action (`SAI_SWITCH_ATTR_PFC_DLR_PACKET_ACTION`). It can change only when no port is configured, or on the only configured port
- The `alert` action is not supported in hardware mode, since hardware detection and recovery are one SAI attribute
- `PFC_WD|GLOBAL` (`POLL_INTERVAL`, `BIG_RED_SWITCH`) has no effect in hardware mode
- The CLI refuses `config pfcwd interval` and `config pfcwd big_red_switch` in hardware mode, and refuses `config pfcwd stop` on ports with a queue in storm. A change or delete that reaches orchagent for a port with a queue in storm is deferred until the storm ends
- If the SAI does not support `SAI_SWITCH_ATTR_QUEUE_PFC_DEADLOCK_NOTIFY`, the hardware still detects and recovers, but orchagent receives no events: COUNTERS_DB shows no storm status or counts, and no queue stats are read
- Recovery is hardware-managed; the hardware watchdog does not use `SAI_QUEUE_ATTR_PFC_DLR_INIT`

## 12. Testing Requirements/Design

All existing PFC watchdog testing remains unchanged as documented in the [PFC Watchdog Test Plan](https://github.com/sonic-net/SONiC/wiki/PFC-Watchdog-Test-Plan).

### 12.1 Additional Test Cases for Hardware Recovery

#### CLI Output Testing
- Verify `show pfcwd config` prints the recovery mode in hardware mode, and no `PFC_WD|GLOBAL` lines
- Verify `show pfcwd config --json` reports `mode`, `hw_detection_time_ms` and `hw_restoration_time_ms`
- Verify the per-port `hw_status` (`configured`, `failed`, or `null` for a port rejected before programming)
- Validate the per-port `hw_detection_time` and `hw_restoration_time` read back from hardware
- Verify the software mode output has no hardware fields

#### Configuration Validation Testing
- Verify that `config pfcwd start` validates the detection time against `SAI_SWITCH_ATTR_PFC_TC_DLD_INTERVAL_RANGE` and the restoration time against `SAI_SWITCH_ATTR_PFC_TC_DLR_INTERVAL_RANGE`
- Verify that orchagent rejects a port whose timers are outside the ranges, or whose action is `alert`
- Verify that an action different from the one the configured ports use is rejected
- Test rejection of out-of-range timer values with appropriate error messages
- Validate that only in-range configurations are accepted and programmed to hardware
- Test edge cases (minimum value, maximum value, just below minimum, just above maximum)

#### Startup Timer Correction Testing
- Saved software-mode `start_default` output on a hardware-watchdog switch is replaced with the hardware defaults, and `POLL_INTERVAL` is removed
- Timers outside the hardware range are brought to the nearest allowed value, detection and restoration each into its own range; after `config save`, a `config reload` changes nothing
- A changed table is not replaced with defaults, and a port stopped with `pfcwd stop` stays stopped
- Nothing changes on a switch running the software or hybrid watchdog, including after a `config reload` or warm reboot where the previous run used the hardware watchdog
- A GLOBAL row holding only `BIG_RED_SWITCH` passes YANG validation; a timer below `POLL_INTERVAL` is still rejected

#### Hardware Recovery Functionality Testing
- Verify hardware capability detection and automatic selection between hardware/software implementations
- Test SAI attribute programming for hardware watchdog configuration
- Validate that the timer values read back from hardware are stored in `PFC_WD_HW_STATE`
- Verify the selection between hardware, hybrid and software watchdogs for each combination of `PFC_DLDR_CAPABLE` and `PFC_DLR_INIT_CAPABLE`
- Verify that PFC stat history is recorded in hardware mode on a port with `pfc_stat_history` enabled, and that nothing is registered for a port without it
- Verify that each storm is recorded in `PFC_WD_STATE` and `PFC_WD_STORM_HISTORY` in both modes, including an interrupted storm and a cold start with a storm open

#### Telemetry Testing
- **Test PFC watchdog telemetry reporting via gNMI/streaming telemetry**
  - Subscribe to the queue `PFC_WD_*` fields in COUNTERS_DB and to STATE_DB `PFC_WD_HW_STATE` and `PFC_WD_STATE` via gNMI
  - Trigger a PFC storm and verify detection event is reported via telemetry
  - Verify restoration event is reported via telemetry
  - Validate all fields are correctly mapped in telemetry data model
  - Test telemetry reporting for both hardware and software recovery modes
  - Verify `PFC_WD_QUEUE_STATS_DEADLOCK_DETECTED` and `PFC_WD_QUEUE_STATS_DEADLOCK_RESTORED` are correctly incremented
- **Test telemetry data model mapping**
  - Verify COUNTERS_DB and STATE_DB fields map correctly to OpenConfig or SONiC YANG paths
  - Test telemetry subscription filters (per-port, per-queue)
  - Validate telemetry data types and encoding