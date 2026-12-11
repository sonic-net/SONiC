# System LED design approach on SONiC switches with BMC

> **Status:** DRAFT. Initial content is based on sonic-buildimage issue #30916. Updated Dec 10, 2026 with review decisions (see Section 13.1).

| Item | Detail |
|---|---|
| Source | [sonic-net/sonic-buildimage#30916](https://github.com/sonic-net/sonic-buildimage/issues/30916): *[BMC] On first boot of a Liquid cooled device with BMC - Set the external System LED correct* |
| Type | Enhancement, generic (not platform specific) |
| Tracking | "SONiC BMC" project (Status: Todo) |
| Reviewers tagged | @carl-nokia, @roger-nexthop, @oleksandrivantsiv, @vivekverma-arista |
| Discussion forum | SONiC BMC work group |

---

## 1. Purpose

This document describes how the external **System LED (SysLed)** should be driven on SONiC switches that have a BMC, with focus on liquid-cooled devices. The goal is for the SysLed to show a correct, meaningful state from the very first power-on. That includes:

- when the BMC is up but the Switch-Host (x86) is still powered down
- when a coolant leak is detected

## 2. Background / problem statement

When a liquid-cooled device with BMC is powered on for the first time:

1. There is no config DB on the BMC.
2. The admin state of the Switch-Host defaults to **admin down**, so the Switch-Host stays powered down.
3. The `bmcctld` / `thermalctld` processes in the pmon container (on the BMC) should be up and able to identify a leak.
4. Any leak present is visible in the `show platform leak` command.

**Current behavior:** the System LED is not updated, because the Switch-Host is down on first boot. Today the SysLed is effectively driven from the Switch-Host side. With the host powered off, the LED gives no indication of BMC state or leak state.

**Proposed behavior:** support more valid System LED states, which can be controlled from the BMC.

## 3. Current SONiC System LED behavior (existing design)

> **Reference:** [SONiC System Health Monitor HLD](https://github.com/sonic-net/SONiC/blob/master/doc/system_health_monitoring/system-health-HLD.md), Section 1.5 "System status LED color definition".

### 3.1 States and colors

The system health monitor (`healthd`) runs on the Switch-Host and sets the System status LED to one of three states:

| Status | Condition | Default color (no platform config) |
|---|---|---|
| booting | System uptime is less than 5 minutes and not all services/devices are ready | red |
| normal | All services/devices are in a good state | green |
| fault | Not all services/devices are in a good state | red |

### 3.2 Platform-configurable colors

Because vendor platforms have different LED color capabilities, the color for each state is configurable per platform in `/usr/share/sonic/device/{platform_name}/system_health_monitoring_config.json`. The HLD's example:

```json
{
  "led_color": {
    "fault": "amber",
    "normal": "green",
    "booting": "orange_blink"
  }
}
```

The proposed `led_color` JSON with the existing and new states is in Section 10.2.

### 3.3 How the LED is driven

- `healthd` runs on the Switch-Host and checks critical services/processes, `monit summary`, and PSU, fan and thermal status from STATE_DB every 60 seconds.
- If anything is abnormal, the LED is set to the **fault** color; when the fault clears, it returns to **normal**.
- The LED is set through the system status LED object on the `Chassis` class in the platform API.
- `show system-health summary` reports the current LED color, e.g. `System status LED  green` or `amber`.

### 3.4 BMC health on the Switch-Host (existing design)

> **Reference:** [BMC Health Monitoring on Switch-Host HLD](https://github.com/sonic-net/SONiC/blob/master/doc/bmc/bmc-health-monitoring-on-switch-host-hld.md). This HLD defines how `healthd` on the Switch-Host gets BMC health. This LED design reuses it and does not redefine it.

| Aspect | Design in the referenced HLD |
|---|---|
| Model | **Pull model.** The Switch-Host reads health data from the BMC's Redis over the bmc0 USB ethernet link. |
| BMC side | The BMC runs its own `healthd`, which writes full stats (OK and Not OK) to the `SYSTEM_HEALTH_INFO` hash in its STATE_DB, with `summary`, `last_updated` and `polling_interval`. |
| Switch-Host side | A new `BmcChecker` in the existing health checker framework (no new daemon). It first checks the bmc0 link with the platform API `get_bmc_if_link_status()` (sysfs + ping), then reads the BMC's `SYSTEM_HEALTH_INFO`. |
| Storage | BMC entries are stored in the Switch-Host STATE_DB with a `BMC:` prefix, e.g. `BMC:lldp:lldpd`. |
| CLI | `show system-health summary` shows a separate "BMC" section with status, reasons, last updated time and BMC refresh interval. |
| Polling | Vendor-configurable via `polling_interval` in `system_health_monitoring_config.json` (the HLD's example shows 300 s on the BMC). |
| Future | Use Redfish instead of the BMC's STATE_DB, for OpenBMC compatibility. |


### 3.5 Gaps for BMC / liquid-cooled platforms

| Gap | Impact |
|---|---|
| The LED is driven only by `healthd` on the Switch-Host | With the Switch-Host admin-down at first boot, nothing sets the LED. |
| No BMC states | There is no state for "BMC booting", "BMC up, host down" or "BMC failed". |
| No leak states | Leak detection ([Leak Detection HLD](https://github.com/sonic-net/SONiC/blob/master/doc/bmc/leakage_detection_hld.md)) raises syslog, a gNMI event and `show platform leakage status`, but does not drive any LED. |
| Single "booting" state | It does not distinguish BMC boot from Switch-Host boot. |

### 3.6 Alignment with this proposal

1. **`healthd` stays the single runtime health owner.** `healthd` on the Switch-Host checks the health of both the Switch-Host and the BMC (BMC data via `BmcChecker`, Section 3.4) and sets the LED for runtime states. There is no separate LED-driving `healthd` on the BMC.
2. **`bmcctld` owns the BMC-set states.** On the BMC, `bmcctld` already controls Switch-Host power and knows the BMC, Switch-Host and leak state, so it sets the LED for those states (Section 11).
3. **Existing `healthd` states are unchanged.** `booting`, `normal` and `fault` keep their current names, meaning and defaults, and existing platform files keep working. This proposal only **adds** new states and keys for BMC, Switch-Host and leak (Section 10.2).
4. **First-boot LED does not use config.** Blinking Blue at first power-on is the CPLD hardware default. This is required because there is no config DB on the BMC at first boot.

## 4. Scenarios the System LED must represent

From the issue description, the SysLed should show a distinct state (color) for each of these:

| # | Scenario |
|---|---|
| a | BMC is up and the switch (Switch-Host) is down |
| b | BMC is up and there is a **minor** leak in the device |
| c | BMC is up and there is a **critical** leak in the device |
| d | BMC is up and the switch is up |

## 5. LED color behavior (overview)

```mermaid
flowchart LR
    PWR["Power applied"]
    BB["Blinking Blue<br/>bmc_booting<br/>First power-on, BMC booting<br/><i>Owner: CPLD, HW default</i>"]
    SB["Solid Blue<br/>bmc_normal<br/>BMC up, Switch-Host admin down<br/><i>Owner: bmcctld</i>"]
    BG["Blinking Green<br/>switch_booting<br/>Switch-Host booting<br/><i>Owner: x86 via CPLD register</i>"]
    SG["Solid Green<br/>normal<br/>Normal operation<br/><i>Owner: x86 healthd</i>"]
    AMB["Amber<br/>fault / bmc_fault<br/>Runtime failure on Switch or BMC<br/>e.g. container down<br/><i>Owner: x86 healthd</i>"]
    BMCR["Blinking Blue<br/>bmc_booting<br/>BMC reboots mid-run<br/><i>Owner: CPLD, HW default</i>"]
    SWR["Blinking Green<br/>switch_booting<br/>Switch-Host reboots mid-run<br/><i>Owner: x86 via CPLD register</i>"]
    BMCF["Solid Red<br/>bmc_down<br/>BMC down / fails to boot<br/>incl. BMC and Switch-Host both down<br/><i>Owner: CPLD</i>"]
    SWF["Solid Red<br/>switch_down<br/>Switch-Host down / fails to boot<br/><i>Owner: bmcctld</i>"]

    PWR --> BB
    BB -->|BMC ready| SB
    BB -->|BMC boot fails| BMCF
    SB -->|Host admin up| BG
    BG -->|Host up| SG
    BG -->|Host boot fails| SWF
    SG -->|health issue| AMB
    AMB -->|recovered| SG
    SG -->|BMC reboot| BMCR
    BMCR -->|BMC up| SG
    BMCR -->|BMC fails| BMCF
    SG -->|host reboot| SWR
    SWR -->|host up| SG
    SWR -->|host fails| SWF
    SG -->|host goes down| SWF

    subgraph LEAK["Leak handling: overrides the states above whenever the BMC is up"]
        DET["Leak detected by BMC<br/>bmcctld / thermalctld<br/>show platform leak"]
        ML["Solid Yellow<br/>leak_minor<br/>Minor leak, SysLed and Leak LED<br/><i>Owner: bmcctld, vetoes x86 state</i>"]
        CL["Solid Red<br/>leak_critical<br/>Critical leak, host forced down<br/>SysLed and Leak LED<br/><i>Owner: bmcctld + CPLD HW interlock</i>"]
        DET --> ML
        ML -->|escalates| CL
    end

    classDef solidBlue fill:#1565C0,stroke:#222,stroke-width:2px,color:#fff
    classDef blinkBlue fill:#1565C0,stroke:#222,stroke-width:3px,stroke-dasharray:6 4,color:#fff
    classDef solidGreen fill:#2E7D32,stroke:#222,stroke-width:2px,color:#fff
    classDef blinkGreen fill:#2E7D32,stroke:#222,stroke-width:3px,stroke-dasharray:6 4,color:#fff
    classDef solidRed fill:#C62828,stroke:#222,stroke-width:2px,color:#fff
    classDef amber fill:#FF8F00,stroke:#222,stroke-width:2px,color:#111
    classDef yellow fill:#FFD60A,stroke:#222,stroke-width:2px,color:#111
    classDef plain fill:#FFF8E1,stroke:#B08900,stroke-width:1px,color:#333

    class PWR,DET plain
    class BB,BMCR blinkBlue
    class SB solidBlue
    class BG,SWR blinkGreen
    class SG solidGreen
    class BMCF,SWF,CL solidRed
    class AMB amber
    class ML yellow
    style LEAK fill:#FFF8E1,stroke:#B08900,stroke-width:1px,color:#6D5300
```

*Figure 1. Proposed System LED states and transitions: boot path, failure states, mid-run reboots and leak handling. New keys show their proposed default colors (Section 10.2). The existing `normal` and `fault` keys show the color the platform configures today (Green / Amber, as in the System Health HLD example).*

**Legend:** solid border = solid LED; **dashed border = blinking**; second line = `led_color` key; italic line = LED owner.

## 6. Proposed LED behavior: initial sequence

**Boot sequence**

| SysLed | Meaning |
|---|---|
| Blinking Blue | First power-on / BMC is booting up. CPLD hardware default, not from config. |
| Solid Blue | BMC is completely up; Switch-Host is admin down |
| Blinking Green | Switch-Host is booting up |
| Solid Green | Switch-Host is up |

**Runtime health** (after the Switch-Host is up and health monitoring starts)

| SysLed | Meaning |
|---|---|
| Amber | `healthd` on the Switch-Host finds an issue on the Switch-Host or the BMC (e.g. a container down on either). See Section 3.6. |

**Leak** (at any time)

| SysLed | Meaning |
|---|---|
| Yellow | Minor leak |
| Red | Critical leak |

## 7. Platforms with a separate Leak LED

Some systems may have a separate LED for leak status (e.g. minor/critical). In that case, the System LED could focus on reflecting whether the BMC and Switch-Host are up.

**Decision (Dec 10):** the System LED and the Leak LED show the **same** color on a leak.

| LED | Minor leak | Critical leak |
|---|---|---|
| Leak LED (if present) | Yellow (`leak_minor`) | Red (`leak_critical`) |
| SysLed | Yellow (`leak_minor`) | Red (`leak_critical`) |

> **Key open question:** can all platforms control the LEDs from the BMC? To be discussed in the WG meeting (Section 13.2).

## 8. Proposed LED state matrix

| Scenario | x86 (Switch) status | BMC status | System LED | Color key | Leak LED (if present) | Owner |
|---|---|---|---|---|---|---|
| First power-on | Down | Booting | Blinking Blue | `bmc_booting` | Off | CPLD (hardware default, not config) |
| BMC ready | Down (admin down) | Up | Solid Blue | `bmc_normal` | Off (ready) | BMC (`bmcctld`) |
| Switch booting | POST / Booting | Up | Blinking Green | `switch_booting` | Off (ready) | x86 Host (via CPLD register) |
| Normal operation | Up | Up | Solid Green | `normal` | Off | x86 Host (`healthd`, via CPLD register) |
| Runtime failure (e.g. container down on Switch or BMC) | Up | Up | Amber | `fault` (existing) / `bmc_fault` (new) | Off | x86 Host (`healthd`, BMC data via `BmcChecker`) |
| Minor leak detected | Up | Up | Solid Yellow | `leak_minor` | Solid Yellow | BMC (`bmcctld`, vetoes x86 state) |
| Critical leak detected | Down (forced) | Up | Solid Red | `leak_critical` | Solid Red | BMC (`bmcctld`) + CPLD (hardware interlock) |
| BMC reboots mid-run | Up | Resetting | Blinking Blue | `bmc_booting` | — | CPLD (hardware default while BMC boots) |
| Switch reboots mid-run | POST / Booting | Up | Blinking Green | `switch_booting` | Off (ready) | x86 Host (via CPLD register) |
| BMC down / fails to boot | Any | Down / Failed | Solid Red | `bmc_down` | — | CPLD |
| BMC and Switch-Host both down | Down | Down / Failed | Solid Red | `bmc_down` | — | CPLD |
| Switch down / fails to boot | Down / Failed | Up | Solid Red | `switch_down` | Off | BMC (`bmcctld`) |

> Colors for the existing `normal` and `fault` keys follow the platform config (Green / Amber shown). Colors for new keys are the proposed defaults (Section 10.2).

## 9. LED color meanings

| System LED | Color key | Meaning | Action |
|---|---|---|---|
| Blinking Blue | `bmc_booting` | BMC is booting: first power-on, or BMC reboot mid-run | Wait |
| Solid Blue | `bmc_normal` | BMC is up; Switch-Host is admin down (not yet powered on) | Admin up the Switch-Host when ready |
| Blinking Green | `switch_booting` | Switch-Host is booting: first boot, or reboot mid-run | Wait |
| Solid Green | `normal` | Normal: BMC and Switch-Host up and healthy | None |
| Amber | `fault` (existing) / `bmc_fault` (new) | Runtime health fault on the Switch-Host or the BMC (e.g. a container down), reported by `healthd` | Check `show system-health summary` (Services, Hardware and BMC sections) |
| Solid Yellow | `leak_minor` | Minor leak | Check `show platform leak`; schedule service |
| Solid Red | `leak_critical` | Critical leak (Switch-Host forced down) | Check the Leak LED (if present) and `show platform leak` |
| Solid Red | `bmc_down` | BMC down / failed to boot, including BMC and Switch-Host both down | Check the BMC console |
| Solid Red | `switch_down` | Switch-Host down / failed to boot (BMC up) | Check the BMC console and Switch-Host power state |

**Rules**

- **Blinking** means a boot is in progress: blue for the BMC, green for the Switch-Host.
- **Red** is always a failure or a critical leak and needs attention.
- On a leak, the SysLed and the Leak LED (if present) show the same color.

## 10. LED color configuration

The current platform-configurable colors is there in Section 3.2

### 10.1 Proposed: new states on top of the existing keys

The existing `booting`, `normal` and `fault` keys are **not changed**: same names, meaning and defaults, and existing platform files keep working. The following keys are **added** to the same `led_color` section for BMC platforms.

**Proposed `system_health_monitoring_config.json`: existing states plus new states**

The first three keys are today's keys with the System Health HLD example values, unchanged. The rest are the new states.

```json
{
  "led_color": {
    "fault": "amber",
    "normal": "green",
    "booting": "orange_blink",

    "bmc_booting": "blue_blink",
    "bmc_normal": "blue",
    "bmc_fault": "amber",
    "bmc_down": "red",
    "switch_booting": "green_blink",
    "switch_down": "red",
    "leak_minor": "yellow",
    "leak_critical": "red"
  }
}
```

**New keys and their default colors**

| Key | Default color | State | Set by |
|---|---|---|---|
| `bmc_booting` | `blue_blink` | First power-on / BMC booting / BMC reboot mid-run | CPLD (hardware default) |
| `bmc_normal` | `blue` | BMC up and healthy, Switch-Host admin down | `bmcctld` (BMC) |
| `bmc_fault` | `amber` | BMC runtime failure, e.g. a container down on the BMC | `healthd` (Switch-Host, via `BmcChecker`) |
| `bmc_down` | `red` | BMC down / fails to boot, including BMC and Switch-Host both down | CPLD (hardware) |
| `switch_booting` | `green_blink` | Switch-Host booting / reboot mid-run | x86 Host (via CPLD register) |
| `switch_down` | `red` | Switch-Host down / fails to boot, BMC up | `bmcctld` (BMC) |
| `leak_minor` | `yellow` | Minor leak (SysLed and Leak LED) | `bmcctld` (BMC) |
| `leak_critical` | `red` | Critical leak, Switch-Host forced down (SysLed and Leak LED) | `bmcctld` (BMC) + CPLD interlock |


**Platform override example** (`/usr/share/sonic/device/{platform_name}/system_health_monitoring_config.json`), for a platform with no yellow LED:

```json
{
  "led_color": {
    "leak_minor": "amber_blink"
  }
}
```

### 10.3 Approach

1. A **common default file** defines the default color for every **new** state. It ships with the SONiC image. **[TBD]** File path.
2. The existing **platform file** (`led_color` section) can override any key. Keys not overridden fall back to the default file.
3. A platform that cannot show a color or blink pattern (e.g. no blue, no yellow, no blinking) overrides that key with a color it supports. This is the fallback mechanism.
4. The diagram (Section 5), state matrix (Section 8) and color meanings (Section 9) refer to these keys. Colors shown there are the proposed defaults for new keys, and the platform-configured color for existing keys.

### 10.4 Notes

- **Hardware-set states.** `bmc_booting` and `bmc_down` are shown by the CPLD before or without BMC software, so the file cannot change them at runtime. For these keys, the platform file records the platform's CPLD default so that the CLI and documentation match the hardware.
- **First boot without config DB.** `bmcctld` reads the color keys from files in the image (default file plus platform file), not from CONFIG_DB, so BMC-set states work on first boot.
- **Existing keys unchanged.** `booting`, `normal` and `fault` keep their current meaning and code defaults (red / green / red). Platforms continue to set them in their platform file as today.

## 11. LED ownership model

| Owner | Responsibility |
|---|---|
| CPLD (hardware) | Default pattern at first power-on, before any software runs. |
| BMC (`bmcctld`) | Sets the LED once the BMC is initialized and the host is still down. Owns leak indication and can veto the x86 state on a leak. Sets Red when the Switch-Host is down or fails to boot. |
| x86 Switch-Host | Drives the LED through a CPLD register during host boot and normal operation. `healthd` (system-health) sets Amber on runtime failures on both Switch and BMC, as today. |
| BMC + CPLD | Critical leak uses a hardware interlock. The switch is forced down and the LED is Solid Red. |


## 12. Impact on existing daemons (proposed)

### 12.1 Per-state impact

| New key | Set by | `healthd` change? | Reason |
|---|---|---|---|
| `bmc_booting` | CPLD | No | Hardware default, before any software runs. |
| `bmc_down` | CPLD | No | Set by hardware. What `healthd` shows when the BMC is unreachable is open item 13.3 #3. |
| `bmc_normal` | `bmcctld` | No | The Switch-Host is down, so `healthd` is not running. |
| `switch_down` | `bmcctld` | No | The Switch-Host is down. |
| `leak_minor` | `bmcctld` | **Yes**, unless the CPLD enforces priority | `healthd` sets the LED from its own health result and would overwrite Yellow with Green or Amber. |
| `leak_critical` | `bmcctld` + CPLD interlock | Likely no | The Switch-Host is forced down, so `healthd` is not running. |
| `bmc_fault` | `healthd` | **Yes**, if a separate color is needed | Today a BMC Not OK from `BmcChecker` already counts toward `fault` (BMC health HLD CLI examples). |
| `switch_booting` | x86 Host | **Yes**, if `healthd` sets it | Overlaps the existing `booting` state; `healthd` needs a rule for which key to use. |

### 12.2 `healthd` (Switch-Host)

| # | Change | Needed when |
|---|---|---|
| 1 | **Leak guard:** do not overwrite the LED while a leak is active (leak state read from the BMC) | Always, unless the CPLD enforces LED priority in hardware (WG item 13.2 #2) |
| 2 | Use `bmc_fault` instead of `fault` when only the BMC category is Not OK | Only if `bmc_fault` must differ from `fault` |
| 3 | Use `switch_booting` instead of `booting` on BMC platforms | Only if `switch_booting` is kept as a separate key |
| 4 | Read the new `led_color` keys from the default file and platform file | If change 2 or 3 is made. **[TBD]** Check whether today's config loader ignores unknown keys. |

**Minimal option:** use the existing `fault` for any runtime fault (drop `bmc_fault`), and let platforms set `booting: green_blink` in their platform file (drop `switch_booting`). Then the only `healthd` change is the leak guard, and that one also goes away if the CPLD enforces priority. The existing `booting` / `normal` / `fault` behavior is unchanged in every option.

### 12.3 `bmcctld` (BMC)

| # | Change |
|---|---|
| 1 | Set `bmc_normal` once the BMC is ready and the Switch-Host is admin down. |
| 2 | Set `switch_down` when the Switch-Host is down or fails to boot while the BMC is up. |
| 3 | Set `leak_minor` / `leak_critical` on leak detection (leak data from `thermalctld`), on the SysLed and the Leak LED (if present). For a critical leak, work with the CPLD interlock that forces the Switch-Host down. |
| 4 | Read `led_color` from the default file and the platform file in the image, not from CONFIG_DB, so it works on first boot. |
| 5 | Hand the LED to the x86 Host when the Switch-Host starts booting, except while a leak is active. **[TBD]** Exact hand-off point; depends on the CPLD arbitration item (13.2 #2). |

### 12.4 Platform API (vendor)

- The `Chassis` system status LED API on the BMC and the Switch-Host must accept the new colors (`blue`, `yellow` and blink variants), or the platform overrides those keys with colors it supports (Section 10.3).

## 13. Open items

### 13.1 To discuss in the WG meeting

1. **Platform capability:** can all platforms control the System LED (and Leak LED) from the BMC? Can all of them show blue, yellow and a blinking pattern? Check the Section 11 ownership model against each vendor's CPLD.
2. **CPLD register arbitration** between BMC and x86 writes (Section 11).

### 13.2 Still open

1. **Red has three meanings** (critical leak, BMC failure, Switch-Host failure). Confirm this is acceptable, given the Leak LED, `show platform leak` and the BMC console can tell them apart.
2. **BMC up but degraded while the Switch-Host is admin down** (e.g. a BMC container down, BMC itself still running): `healthd` on the Switch-Host is not running, so nothing sets `bmc_fault`. Decide whether the LED stays `bmc_normal`, or `bmcctld` sets `bmc_fault` from the BMC's local health data.
3. **BMC unreachable from the Switch-Host** (`BmcChecker` reports bmc0 link down or BMC Redis not answering): decide whether `healthd` shows `bmc_fault` or `bmc_down`.
4. **Default file path** for the common default color file (Section 10.3).
5. **Existing vs new keys when both apply** (see Section 12 for the `healthd` impact of each option): define which key wins, e.g. `booting` (uptime under 5 minutes) vs `switch_booting`, and `fault` vs `bmc_fault` (with `BmcChecker`, a BMC Not OK already drives the LED to the `fault` color today, per the BMC health HLD CLI examples).
