# Feature Name
Deterministic Approach for Interface Link bring-up sequence

# High Level Design Document
#### Rev 1.1

# Table of Contents
  * [List of Tables](#list-of-tables)
  * [Revision](#revision)
  * [About This Manual](#about-this-manual)
  * [Abbreviation](#abbreviation)
  * [References](#references)
  * [Problem Definition](#problem-definition)
  * [Background](#background)
  * [Objective](#objective)
  * [Plan](#plan)
  * [Pre-requisite](#pre-requisite)
  * [Breakout handling](#breakout-handling)
  * [Proposed Work-Flows](#proposed-work-flows)
  * [SI settings synchronization (xcvrd ↔ orchagent)](#si-settings-synchronization-xcvrd--orchagent)
  * [Port re-initialization during syncd/swss/orchagent crash](#port-re-initialization-during-syncdswssorchagent-crash)

# List of Tables
  * [Table 1: Definitions](#table-1-definitions)
  * [Table 2: References](#table-2-references)

# Revision
| Rev |     Date    |       Author                       | Change Description                  |
|:---:|:-----------:|:----------------------------------:|-------------------------------------|
| 0.1 | 08/16/2021  | Shyam Kumar                        | Initial version                       
| 0.2 | 12/13/2021  | Shyam Kumar,  Jaganathan Anbalagan | Added uses-cases, workflows  
| 0.3 | 01/19/2022  | Shyam Kumar,  Jaganathan Anbalagan | Addressed review-comments    
| 0.4 | 01/26/2022  | Shyam Kumar,  Jaganathan Anbalagan | Addressed further review-comments 
| 0.5 | 01/28/2022  | Shyam Kumar,  Jaganathan Anbalagan | Addressed further review-comments
| 0.6 | 02/02/2022  | Shyam Kumar                        | Added feature-enablement workflow 
| 0.7 | 02/02/2022  | Jaganathan Anbalagan               | Added Breakout Handling 
| 0.8 | 02/16/2022  | Shyam Kumar                        | Updated feature-enablement workflow
| 0.9 | 04/05/2022  | Shyam Kumar                        | Addressed review comments           |
| 1.0 | 10/20/2023  | Mihir Patel                        | Added Port re-initialization during syncd/swss/orchagent crash section           |
| 1.1 | 12/01/2026  | Arpit Kumar                        | Added the SI settings synchronization section (xcvrd ↔ orchagent): a one-way, publish-once, counterless notification (APPL_DB `si_settings_notification` with values `SI_SETTINGS_NOTIFIED` / `SI_SETTINGS_UNAVAIL` / `SI_SETTINGS_DEFAULT`) that gates the orchagent admin-state path; swss.sh restarts xcvrd on cold restart for recovery; `host_tx_ready` is not forced by the SI bounce and keeps following the ASIC TX-ready signal |


# About this Manual
This is a high-level design document describing the need to have determinstic approach for
Interface link bring-up sequence and workflows for use-cases around it 

# Abbreviation

# Table 1: Definitions
| **Term**       | **Definition**                                   |
| -------------- | ------------------------------------------------ |
| pmon           | Platform Monitoring Service                      |
| xcvr           | Transceiver                                      |
| xcvrd          | Transceiver Daemon                               |
| CMIS           | Common Management Interface Specification        |
| gbsyncd        | Gearbox (External PHY) docker container          |
| DPInit         | Data-Path Initialization                         |
| QSFP-DD        | QSFP-Double Density (i.e. 400G) optical module   |
| OIR            | Online Insertion and Removal                     |
| SM             | State Machine                                    |

# References

# Table 2 References

| **Document**                                            | **Location**  |
|---------------------------------------------------------|---------------|
| CMIS v4 | [QSFP-DD-CMIS-rev4p0.pdf](http://www.qsfp-dd.com/wp-content/uploads/2019/05/QSFP-DD-CMIS-rev4p0.pdf) | 
| CMIS v5 | [CMIS5p0.pdf](http://www.qsfp-dd.com/wp-content/uploads/2021/05/CMIS5p0.pdf) |


# Problem Definition

1.	Presently in SONiC, there is no synchronization between Datapath Init operation of CMIS complaint optical module and enabling ASIC (NPU/PHY) Tx which may cause link instability during administrative interface enable “config interface startup Ethernet” configuration and bootup scenarios. 
      
    For CMIS-compliant active (optical) modules, the Host (NPU/PHY) needs to provide a valid high-speed Tx input signal at the required signaling rate and encoding type prior to causing a DPSM to exit from DPDeactivated state and to move to DP Init transient state.
      
    Fundamentally it means - have a deterministic approach to bring-up the interface.
      
    Also, this problem is mentioned ‘as outside-the-scope’ of ‘CMIS Application Initialization’ high-level design document
      **(https://github.com/ds952811/SONiC/blob/0e4516d7bf707a36127438c7f2fa9cc2b504298e/doc/sfp-cmis/cmis-init.md#outside-the-scope)**

2.  During administrative interface disable “config interface shutdown Ethernet”, only the ASIC(NPU) Tx is disabled and not the opticcal module Tx/laser. 
      This will lead to power wastage and un-necessary fan power consumption to keep the module temperature in operating range 

# Background

  Per the ‘CMIS spec’,  ‘validation, diagnostics’ done by HW team' and 'agreement with vendors', 
  need to follow following bring-up seq to enable port/interface with CMIS compliant optical modules in LC/chassis:

    a) Enable port on NPU (bring-up port, serdes on the NPU ; enable signals) : syncd
    b) Enable port on PHY (bring-up port, serdes on the PHY ; enable signals) : gbsyncd
       - Wait for signal to stabilize on PHY   
    c) Enable optical module (data path initializatio, turn laser on/ enable tx) : xcvrd

  In boards not having PHY, #b) not needed but #a) and #c) sequence to be followed.
  
  ## Clause from CMIS4.0 spec
  
     Excerpt from CMIS4.0 spec providing detailed reasoning for the above-mentioned bring-up sequence
     
  ![61f5b485-cf3b-4ca8-beac-9102b6feabfe](https://user-images.githubusercontent.com/69485234/147173702-f124fc9d-ef27-4816-b1a1-b4a44a5833a7.PNG)


  ## Clause from CMIS5.0 spec
  
     Excerpt from CMIS5.0 spec providing detailed reasoning for the above-mentioned bring-up sequence
     
  ![96a35dc5-618f-418c-9593-5639a90f1b28](https://user-images.githubusercontent.com/69485234/147173164-5ad0123c-479a-4774-b3ee-12a81fdd7d7e.PNG)
     

# Objective

Have a determistic approach for Interface link bring-up sequence for all interfaces types i.e. below sequence to be followed:
  1. Initialize and enable NPU Tx and Rx path
  2. For system with 'External' PHY: Initialize and enable PHY Tx and Rx on both line and host sides; ensure host side link is up 
  3. Then only perform optics data path initialization/activation/Tx enable (for CMIS complaint optical modules) and Tx enable (for SFF complaint optical modules)

# Plan

Plan is to follow this high-level work-flow sequence to accomplish the Objective:
- xcvrd to subscribe to a new field “host_tx_ready” in port table state-DB
- Orchagent will set the “host_tx_ready” to true/false based on the SET_ADMIN_STATE attribute return status from syncd/gbsyncd. (As part of SET_ADMIN_STATE attribute enable, the NPU Tx is enabled)
- xcvrd process the “host_tx_ready” value change event and do optics datapath init / de-init using CMIS API
- Per the discussion and agreement in sonic-chassis workgroup and OCP community, plan is to follow this proposal for all the known interfaces types- 400G/100G/40G/25G/10G. Reason being: 
  - CMIS complaint optical modules:-
      All CMIS complaint optical modules will follow this approach as recommended in the CMIS spec.
  - SFF complaint optical modules:- 
    - deterministic approach to bring the interface will eliminate any link stability issue which will be difficult to chase in the production network
      e.g. If there is a PHY device in between, and this 'deterministic approach' is not followed, PHY may adapt to a bad signal or interface flaps may occur when the optics tx/rx  enabled during PHY initialization. 
    - there is a possibility of interface link flaps with non-quiescent optical modules <QSFP+/SFP28/SFP+> if this 'deterministic approach' is not followed
    - It helps bring down the optical module laser when interface is adminstiratively shutdown. Per the workflow here, this is acheived by xcvrd listening to host_tx_ready field from PORT_TABLE of STATE_DB. Turning the laser off would reduce the power consumption and avoid any lab hazard
    - Additionally provides uniform workflow (from SONiC NOS) across all interface types with or without module presence. 
  - This synchronization will also benefit SFP+ optical modules as they are "plug N play" and may not have quiescent functionality. (xcvrd can use the optional 'soft tx disable' ctrl reg to disable the tx)

# Pre-requisite

As mentioned above in 'Background' and 'Plan' sections, need to follow specified bring-up sequence.
Work flows are designed considering SONiC NOS operating in sync mode.

In case SONiC NOS operates in async mode, then expected behavior is - the return status of the set ADMIN_STATE attribute update in ASIC-DB (syncd/GBsyncd) will be treated to set the host_tx_ready in Orchagent.

# Breakout Handling
  - The new 'host_tx_ready' field of Port table in state-DB is created for every interface <regular/breakout interface>.
  - Xcvrd processes the 'host_tx_ready' change event and is responsible to disable Tx/laser for all optical lanes or respective optical lane that belongs to the interface in case of breakout.
  - Currently the logical mapping between the interface and optical lane is not present in xcvrd. Creating this logical mapping in xcvrd will address breakout interface handling.

# Proposed Work-Flows

Please refer to the  flow/sequence diagrams which covers the following required use-cases
  - Enabling this feature 
  - Transceiver initialization
  - admin enable configurations 
  - admin disable configurations
  - No transceiver present

# Feature enablement
  This feature (optics Interface Link bring-up sequence) would be enabled on per platform basis.
  There could be cases where vendor(s)/platform(s) may take time to shift from existing codebase to the model (work-flows) described in this document.
  In order to avoid any breakage and ensure gradual migration of different platforms/vendors to this model, will add this new workflow to enable/disable this feature:
  
  In order to enable this feature, the platform would set ‘skip_xcvrd_cmis_mgr’ to ‘false’ in their respective pmon_daemon_control.json as part of platform bootstrap. When xcvrd would spawn on that hwsku (LC/board), it would parse ‘skip_xcvrd_cmis_mgr’ and if found 'false', it would launch CMIS task manager. This implies enabling this feature. 

Else, if ‘skip_xcvrd_cmis_mgr’ is set/found 'true' by xcvrd, it would skip launching CMIS task manager and this feature would remain disabled.
If a platform/vendor does not specify/set ‘skip_xcvrd_cmis_mgr’, xcvrd would exercise the default workflow (i.e. when xcvrd detects QSFP-DD, it would luanch CMIS task manager and initialize the module per CMIS specification). 

Note: This feature flag (skip_xcvrd_cmis_mgr) was added as a flexibility in case vendor/platform intend to disable this feature and not use CMIS task manager. However, techinically, as mentioned in this document, that should not be the case.
  
  Workflow :
  ![Enabling 'Interface link bring-up sequence' feature(2)](https://user-images.githubusercontent.com/69485234/154403945-654b49d7-e85f-4a7a-bb4d-e60a16b826a7.png)



# Transceiver Initialization 
  (at platform bootstrap layer)
  
![LC boot-up sequence - optics INIT (platform bootstrap)](https://user-images.githubusercontent.com/69485234/152261613-e20dcda9-2adc-42aa-a1f1-4b8a47dd32af.png)

# Applying 'interface admin startup' configuration

![LC boot-up sequence - 'admin enable' Config gets applied](https://user-images.githubusercontent.com/69485234/147166867-56f3e82d-1b1c-4b7a-a867-5470ee6050e7.png)


# Applying 'interface admin shutdown' configuration

![LC boot-up sequence - 'admin disable' Config gets applied](https://user-images.githubusercontent.com/69485234/147166884-92c9af48-2d64-4e67-8933-f80531d821b4.png)

# No transceiver present
if transceiver is not present:
 - All the workflows mentioned above will reamin same ( or get exercised) till host_tx_ready field update
 - xcvrd will not perform any action on receiving host_tx_ready field update 

# SI settings synchronization (xcvrd ↔ orchagent)

SI (SerDes Interface) settings synchronization makes orchagent apply a front-panel port's SI / serdes settings before the NPU MAC is brought up, so the MAC is never enabled on un-tuned serdes. xcvrd publishes a port's settings (the serdes values and the `si_settings_notification` are written together), and orchagent applies them when they arrive and **gates the port's first admin-up** on them — covering the normal boot bring-up.

The settings are re-published when the SI input actually changes: a transceiver insertion (a new module's SI) or a fresh xcvrd after a cold restart (see **Behavior across restart and reboot**). An ordinary `config interface shutdown`/`startup` of an already-synced port does not re-apply SI — that command carries no serdes values, and the gate is already open, so the port comes back up on the serdes already programmed. The gate is checked on every admin-up but only defers-and-applies on the first notification; afterwards it is a pass-through.

## Protocol

SI settings synchronization uses the `si_settings_notification` field in PORT_TABLE (APPL_DB) — written by xcvrd and read by OA (Orchagent) via its normal ConsumerStateTable flow.

| Value                  | Written by                                                                           | Orchagent action                                                                   |
| ---------------------- | ----------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `SI_SETTINGS_NOTIFIED` | SfpStateUpdateTask on module insertion / boot scan, when media settings exist (`notify_media_setting`) | Program serdes on the down MAC, then replay the deferred admin_up call      |
| `SI_SETTINGS_UNAVAIL`  | SfpStateUpdateTask when no media settings apply to the port, or after it gives up reading a present module's EEPROM (`SI_EEPROM_GIVEUP_HOLD_SECS` after the first failed read, ~60 s) | Bring the port admin-up without programming SI serdes (the port runs on the ASIC's existing serdes)                        |
| `SI_SETTINGS_DEFAULT`  | SfpStateUpdateTask on transceiver removal / reset                                    | Clear `si_notified`; re-arm the admin gate so the next bring-up waits for fresh SI  |

xcvrd publishes the notification once per port. The retained APPL_DB value is the idempotency marker across an xcvrd restart (a terminal value already present is not re-published, which keeps a warm restart hitless). Orchagent consumes the notification and gates the port's administrative bring-up on it. Once the admin-up call happens, orchagent notifies xcvrd back with host_tx_ready. The gate prevents the extra link flap that would occur if the MAC were brought up before SI settings are applied, which in turn can lead to reinit in xcvrd.

## Orchagent admin-state gate

The SI notification gates the administrative bring-up of a port. For a front-panel **external** (transceiver) port where xcvrd is expected to run, when OA is asked to bring the MAC up (a `config interface startup`, or the boot-time replay of the admin state) and it has not yet received an SI notification for that port, OA defers that admin-up — leaving the MAC admin-down — and remembers the request. It then applies the deferred admin-up once a notification arrives:
  - On `SI_SETTINGS_NOTIFIED`: program serdes on the (admin-down) MAC, then bring the MAC admin-up (replaying the deferred request exactly once).
  - On `SI_SETTINGS_UNAVAIL`: bring the MAC admin-up without programming SI serdes (the MAC runs on the ASIC's existing serdes).
  - On `SI_SETTINGS_DEFAULT` (transceiver removed / reset): clear the "notified" state so the next admin-up waits for fresh SI.

Only an up-transition on a currently-down MAC is gated. A port that is already admin-up — for example one retained across a warm reboot — is never deferred or bounced by the gate.

The gate never leaves a present, readable module waiting forever — every case reaches a terminal value or is a deliberate hold:
  - **xcvrd not expected** (`skip_xcvrd` in `pmon_daemon_control.json`, or `FEATURE|pmon` state `disabled`/`always_disabled`): the port is never gated.
  - **No media settings apply** (passive copper, manager off, no `media_settings.json`): xcvrd publishes `SI_SETTINGS_UNAVAIL` and the port comes up without SI serdes programming.
  - **Present module whose EEPROM cannot be read** (`get_transceiver_info()` returns `None`, or an SFP/EEPROM read error): xcvrd keeps the port in its retry set and, once `SI_EEPROM_GIVEUP_HOLD_SECS` (~60 s, one retry interval) has elapsed since the first failed read, publishes `SI_SETTINGS_UNAVAIL` so the port comes up without SI serdes programming while xcvrd keeps retrying. `UNAVAIL` is soft — a later successful read upgrades the port to `SI_SETTINGS_NOTIFIED`.
  - **Empty cage**: no module means no notification, so the port stays deferred until a transceiver is inserted (which then publishes `NOTIFIED`/`UNAVAIL`). This is intentional — a port with no module carries no traffic — not a fault.
  - **xcvrd expected but not running** (crash, or pmon down): the port stays deferred until xcvrd returns and publishes. This is a required-daemon-down fault, not a steady state the gate resolves on its own.

Whether xcvrd is expected to run (the `skip_xcvrd`/pmon decision above) is read once when orchagent starts. Changing `FEATURE|pmon` state at runtime therefore does not re-arm or release the gate; a swss restart is required for it to take effect. This is not a hot operation on these platforms.

A deferred port is marked `si_admin_gate=deferred` in STATE_DB `PORT_TABLE|<port>` while it waits, so an operator (and tooling) can tell a port held for SI apart from a plain link-down; the marker is cleared once the port is notified or set admin-down.

The gate logic itself never writes `host_tx_ready`; that field is driven separately, following the ASIC's host-side TX-ready signal (so it tracks the real MAC state — see the serdes bounce in **Publishing and applying SI settings**). Internal-role ports (inband/recirc/internal/DPU-connect) are never gated.

```mermaid
flowchart TD
    A[APPL_DB si_settings_notification update<br/>or admin_status change] --> B{xcvrd expected AND<br/>front-panel Ext port?}
    B -- no --> UP[Apply admin_status normally<br/>port never gated]
    B -- yes --> C{notification value}
    C -- NOTIFIED --> D[Program serdes on DOWN MAC<br/>then admin-up]
    C -- UNAVAIL --> E[Open gate<br/>admin-up, no SI serdes programming]
    C -- DEFAULT --> F[Clear si_notified<br/>re-arm gate]
    C -- none yet --> G{admin-up requested<br/>AND MAC down?}
    G -- yes --> H[Defer admin-up<br/>hold until notified]
    G -- no --> UP
    H -. notification arrives .-> C
    D --> R[Replay deferred admin-up once]
    E --> R
```

## Publishing and applying SI settings

1. **xcvrd publishes:** `SfpStateUpdateTask` publishes the notification for every present port — on a module-insert event and during the boot-up scan. `notify_media_setting` skips re-publishing if a terminal value is already present in APPL_DB (keeps a warm restart hitless); otherwise it writes the `media_settings.json` serdes params plus `si_settings_notification = SI_SETTINGS_NOTIFIED` in the same APPL_DB update — once — or `SI_SETTINGS_UNAVAIL` when no media settings apply. CMIS and non-CMIS modules are published the same way; the CMIS/SFF managers drive their own datapath but do not publish SI.

2. **Orchagent applies and gates:** On `SI_SETTINGS_NOTIFIED` OA programs the serdes and brings the port admin-up (a SAI failure retries on the next pass); on `SI_SETTINGS_UNAVAIL` it brings the port up without programming SI serdes; on `SI_SETTINGS_DEFAULT` it clears `si_notified` and re-arms the gate without bringing the MAC down. In the regular boot flow the gate holds the MAC admin-down until the notification, so the serdes are always written on a down MAC.

> **Note — SI programming on an already-up MAC.** Programming serdes requires the MAC to be down, so applying SI to a port that is *already admin-up* forces a bounce (disable → write → re-enable). The gate avoids this in the regular boot flow — serdes are applied before the first admin-up. It happens, by design, when fresh SI reaches OA for a port it has already brought up:
> - **Hot transceiver swap** (the common case): removal publishes `SI_SETTINGS_DEFAULT`, which re-arms the gate but leaves the MAC admin-up (config intent is unchanged). The new module's `SI_SETTINGS_NOTIFIED` then programs serdes on the still-up MAC, which bounces the link.
> - **Late EEPROM read**: a port published as `SI_SETTINGS_UNAVAIL` (up on existing serdes) is later read successfully and upgraded to `SI_SETTINGS_NOTIFIED`, applying the correct serdes.
>
> In both cases the serdes write bounces the link once. Whether that bounce re-runs the CMIS datapath init depends on how `host_tx_ready` is driven. On platforms with ASIC host_tx_ready sync (`m_cmisModuleAsicSyncSupported`) the field follows the ASIC TX-ready signal, so the bounce produces a clean `false`→`true` transition and xcvrd re-runs the CMIS bring-up. Without that capability, `setPortAdminStatus()` writes `host_tx_ready=false` before the admin-down and `true` after the admin-up; if both writes land before xcvrd reads the table, xcvrd sees only the unchanged `true`, drops it, and CMIS does not re-init after the serdes change. That coalescing is a limitation of the non-sync path, independent of the gate — the gate itself never writes `host_tx_ready`.

## Behavior across restart and reboot

- **Warm reboot** — STATE_DB and APPL_DB PORT_TABLE are retained. The retained terminal `si_settings_notification` (`NOTIFIED`, or `UNAVAIL` for a port with no SI) means xcvrd does not re-publish, and OA, during its warm-restore stage, records the port as notified and replays the serdes like any other attribute while skipping only the pre-serdes MAC bounce. The replayed values match what the ASIC already runs, so the `PORT_SERDES` object stays consistent in the temporary view and APPLY_VIEW applies no change; the MAC stays up. No re-initialization, no link flap. (Skipping the serdes replay instead would leave the `PORT_SERDES` object inconsistent in the temporary view and fail reconciliation at APPLY_VIEW.) If the module's EEPROM is briefly unreadable while xcvrd rescans after the reboot, xcvrd keeps the retained value rather than downgrading it to `UNAVAIL`, so a later successful read does not re-notify and the already-up port is never bounced; a genuine module change is handled through OIR (`DEFAULT` re-arm), not this path.
- **Fast reboot** — STATE_DB and APPL_DB PORT_TABLE are retained, but the ASIC re-initializes from zero. The retained `si_settings_notification` suppresses an xcvrd re-publish, so OA replays the serdes from the retained APPL_DB fields onto the fresh ASIC (programmed on a down MAC — there is no retained-up MAC to bounce), and the port comes up on the correct serdes rather than default. Like any fast reboot this is not hitless: the data plane is briefly down while it re-initializes.
- **xcvrd-only crash/restart** — STATE_DB/APPL_DB are retained; the retained terminal value suppresses re-publish, so the port is not re-notified and does not flap.
- **Cold swss/syncd/orchagent restart** (container crash) — clears APPL_DB and STATE_DB PORT_TABLE|Ethernet*, including `si_settings_notification`.
  - **Problem:** the fresh orchagent re-arms its gate for every port, but xcvrd (a separate pmon process) keeps running and considers itself already-published, so nothing re-fires the notification and the gate would wait forever.
  - **Solution:** on the cold-restart path, after flushing the DBs, `swss.sh` restarts xcvrd (`docker exec pmon supervisorctl restart xcvrd`); the fresh xcvrd re-publishes once per port and releases the gate. The restart is gated like orchagent's `isXcvrdExpectedToRun()` — skipped when `skip_xcvrd` is set in `pmon_daemon_control.json` or pmon is not running.
  - Recovery is this single re-publish — no periodic re-send or polling. The broader CMIS re-initialization on such a crash is covered in the next section.

## Transceiver OIR handling

On a hot transceiver swap the MAC stays administratively up throughout: removal publishes `SI_SETTINGS_DEFAULT`, which re-arms the gate but does not bring the MAC down, and the new module's `SI_SETTINGS_NOTIFIED` then programs serdes on the still-up MAC — a deliberate one-time bounce (see the note in [Publishing and applying SI settings](#publishing-and-applying-si-settings)). If the port is administratively shut between removal and insertion, the later `startup` takes the normal gated down-MAC path instead.

```mermaid
sequenceDiagram
    participant STATE_DB as STATE_DB_@asic_n
    participant OA
    participant APPL_DB as APPL_DB@asic_n
    participant CmisManagerTask
    participant SfpStateUpdateTask

    SfpStateUpdateTask ->> SfpStateUpdateTask : event = SFP_STATUS_REMOVED
    SfpStateUpdateTask -x STATE_DB : Delete TRANSCEIVER_INFO table for the port
    par CmisManagerTask, SfpStateUpdateTask
        CmisManagerTask ->> CmisManagerTask : Transition CMIS SM to CMIS_STATE_REMOVED
        SfpStateUpdateTask ->> APPL_DB : PORT_TABLE|<lport>.si_settings_notification = SI_SETTINGS_DEFAULT
    end
    APPL_DB -->> OA: si_settings_notification = SI_SETTINGS_DEFAULT (via ConsumerStateTable)
    Note over OA: Clear si_notified — re-arm admin gate.<br>MAC stays admin-up (config intent unchanged).

    SfpStateUpdateTask ->> SfpStateUpdateTask : event = SFP_STATUS_INSERTED
    SfpStateUpdateTask ->> STATE_DB : Create TRANSCEIVER_INFO table for the port
    par CmisManagerTask, SfpStateUpdateTask
        Note over CmisManagerTask: Transition CMIS SM to CMIS_STATE_INSERTED,<br>drive the optical datapath (DP_DEINIT to AP_CONF to DP_INIT, no SI wait). Does not publish SI.
        opt si_settings_notification not already terminal in APPL_DB
          SfpStateUpdateTask ->> APPL_DB: Update SI params from media_settings.json to PORT_TABLE:<lport><br>si_settings_notification = SI_SETTINGS_NOTIFIED (once)
        end
        activate OA
        APPL_DB -->> OA: si_settings_notification = SI_SETTINGS_NOTIFIED (via ConsumerStateTable)
        Note over OA: si_notified re-set; setPortSerdesAttribute programs serdes.<br>On a hot swap the MAC is still admin-up, so the write bounces it once<br>(host_tx_ready follows the MAC via the ASIC TX-ready callback).
        deactivate OA
    end
```

# Port re-initialization during syncd/swss/orchagent crash

When syncd/swss/orchagent crashes, xcvrd re-initializes the affected namespace's ports (CMIS re-init) and they experience link-down until init completes. If only xcvrd crashes and restarts, this forced re-init is not performed, so the ports do not flap. `CMIS_REINIT_REQUIRED` in STATE_DB `PORT_TABLE|<port>` drives this.

Pre-requisites:
  - STATE_DB `PORT_TABLE|Ethernet*` keys are cleared after a syncd/swss/orchagent crash/restart, config reload and cold reboot.
  - STATE_DB `PORT_TABLE|Ethernet*` keys are retained after a pmon crash/restart, an xcvrd-only crash/restart, and a warm reboot.

- **CMIS_REINIT_REQUIRED** — xcvrd's main thread sets it `true` at init for any port lacking the key; CmisManagerTask clears it to `false` once the CMIS SM reaches a steady state (UNKNOWN / FAILED / READY / REMOVED). It drives CMIS re-init after a crash (per namespace), not after a plain transceiver insertion.
- **xcvrd self-restart** — xcvrd subscribes to STATE_DB `PORT_TABLE` and, on a `PORT_TABLE|Ethernet*` deletion for its namespace, gracefully stops its tasks, deinits, and SIGABRTs so supervisord respawns it; after respawn CMIS re-init and the SI notification run for the affected ports.

## XCVRD init sequence to support port re-initialization during syncd/swss/orchagent crash

```mermaid
sequenceDiagram
    participant STATE_DB as STATE_DB@asic_n
    participant XCVRDMT as XCVRD main thread
    participant CmisManagerTask
    participant SfpStateUpdateTask
    participant DomInfoUpdateTask

    Note over XCVRDMT: Load new platform specific api class,<br> sfputil class and load namespace details
    XCVRDMT ->> XCVRDMT: Wait for port config completion
    loop lport in logical_port_list
        alt if CMIS_REINIT_REQUIRED not in PORT_TABLE|<lport>
            XCVRDMT ->> STATE_DB: PORT_TABLE|<lport>.CMIS_REINIT_REQUIRED = true
        end
    end
    Note over STATE_DB: PORT_TABLE|<lport><br>CMIS_REINIT_REQUIRED : true/false
    XCVRDMT ->> CmisManagerTask: Spawns
    XCVRDMT ->> DomInfoUpdateTask: Spawns
    XCVRDMT ->> SfpStateUpdateTask: Spawns
    par XCVRD main thread, CmisManagerTask, SfpStateUpdateTask, DomInfoUpdateTask
        loop Wait for stop_event else poll every 60s
            DomInfoUpdateTask->>DomInfoUpdateTask: Update TRANSCEIVER_DOM_SENSOR,<br>TRANSCEIVER_STATUS (HW section)<br>TRANSCEIVER_PM tables
        end
        loop Wait for stop_event
            XCVRDMT->>XCVRDMT: Check for changes in STATE_DB:PORT_TABLE and act upon receiving DEL event
        end
        Note over CmisManagerTask: Subscribe to CONFIG_DB:PORT,<br>STATE_DB:TRANSCEIVER_INFO and STATE_DB:PORT_TABLE
        loop Wait for stop_event
            Note over CmisManagerTask: Start the CMIS SM and act based on subscribed DB related changes
        end
        Note over SfpStateUpdateTask: _post_port_sfp_info_and_dom_thr_to_db_once<br>_init_port_sfp_status_tbl<br>Subscribe to CONFIG_DB:PORT
        loop Wait for stop_event
            SfpStateUpdateTask ->> SfpStateUpdateTask: Handle config change event<br>retry_eeprom_reading()<br>_get_port_change_event
        end
    end
```

## CMIS State machine

The below state machine is a high level flow and doesn't capture details for states other than CMIS_STATE_AP_CONF. `CMIS_STATE_AP_CONF` transitions directly to `CMIS_STATE_DP_INIT`; the optical datapath does not block on SI sync.

```mermaid
stateDiagram-v2
    [*] --> CMIS_STATE_INSERTED
    state if_state <<choice>>
    state if_state2 <<choice>>
    state if_state4 <<choice>>
    CMIS_STATE_INSERTED --> if_state
    note right of CMIS_STATE_INSERTED
        Drives the optical datapath only.
        SI settings are published separately by SfpStateUpdateTask.
    end note
    if_state --> CMIS_STATE_READY : if host_tx_ready != True or admin_status != up - Action disable TX
    if_state --> if_state2 : if host_tx_ready == True and admin_status == up
    if_state2 --> CMIS_STATE_DP_PRE_INIT_CHECK : if appl >= 1 and host_lanes_mask > 0 and SI_lanes_mask > 0
    if_state2 --> CMIS_STATE_FAILED : if appl < 1 or host_lanes_mask <= 0 or SI_lanes_mask <= 0
    note left of CMIS_STATE_FAILED : PORT_TABLE.port.CMIS_REINIT_REQUIRED = false

    CMIS_STATE_DP_PRE_INIT_CHECK --> if_state4
    if_state4 --> CMIS_STATE_READY : if no CMIS application/datapath update is required
    note left of CMIS_STATE_READY : PORT_TABLE.port.CMIS_REINIT_REQUIRED = false
    if_state4 --> CMIS_STATE_DP_DEINIT : if PORT_TABLE.port.CMIS_REINIT_REQUIRED == true or is_cmis_application_update_required
    CMIS_STATE_DP_DEINIT --> CMIS_STATE_AP_CONF

    note left of CMIS_STATE_AP_CONF
        Ensure ModuleReady and DataPathDeactivated
        Configure ZR laser frequency
        Apply optics SI settings (optics_si_settings.json) via stage_custom_si_settings
        Call set_application
    end note
    CMIS_STATE_AP_CONF --> CMIS_STATE_DP_INIT : directly (no wait on SI sync)
    CMIS_STATE_DP_INIT --> CMIS_STATE_DP_TXON
    CMIS_STATE_DP_TXON --> CMIS_STATE_DP_ACTIVATE
    CMIS_STATE_DP_ACTIVATE --> CMIS_STATE_READY
```

## XCVRD termination during syncd/swss/orchagent crash

The below sequence diagram captures the termination of XCVRD during syncd/swss/orchagent crash.
<br> supervisord will respawn XCVRD after termination as xcvrd is killed using SIGABRT signal

```mermaid
sequenceDiagram
    participant OA
    participant STATE_DB as STATE_DB@asic_n
    participant XCVRDMT as XCVRD main thread
    participant CmisManagerTask
    participant DomInfoUpdateTask
    participant SfpStateUpdateTask

    activate OA
    activate XCVRDMT
    activate CmisManagerTask
    activate DomInfoUpdateTask
    activate SfpStateUpdateTask
    OA -x OA: Crashes while handling a routine
    deactivate OA
    OA ->> STATE_DB : DEL PORT_TABLE

    XCVRDMT -x STATE_DB : XCVRD main thread proecesses DEL event of STATE_DB PORT_TABLE
    Note over XCVRDMT: generate_sigabrt = True
    alt If threads > 0 are dead
        XCVRDMT -x XCVRDMT : Kill XCVRD with SIGKILL
    end
    XCVRDMT -x CmisManagerTask : Stop CmisManagerTask
    deactivate CmisManagerTask
    XCVRDMT -x DomInfoUpdateTask : Stop DomInfoUpdateTask
    deactivate DomInfoUpdateTask
    XCVRDMT -x SfpStateUpdateTask : Stop SfpStateUpdateTask
    deactivate SfpStateUpdateTask
    Note over XCVRDMT : deinit()
    alt self.sfp_error_event.is_set()
        XCVRDMT -x XCVRDMT : sys.exit(SFP_SYSTEM_ERROR)
    else if generate_sigabrt is True
        XCVRDMT -x XCVRDMT : Kill XCVRD with SIGABRT

    else
        XCVRDMT -x XCVRDMT : Graceful exit
    end
    deactivate XCVRDMT
```

## Test plan and expectation

**Process and device crash/restart and interface config command handling testplan**  
“Admin-up gated” = whether OA defers the port's administrative bring-up pending the SI notification.  
| Event          | STATE_DB_<asic_n> cleared | Xcvrd restarted | SI settings renotify | Admin-up gated | CMIS re-init triggered | Link flap |
| -------------- | ------------------------ | --------------- | -------------------- | -------------- | ---------------------- | --------- |
| Xcvrd restart | N | Y | N (APPL_DB value retained) | N | N | N |
| Pmon restart | N | Y | N | N | N | N |
| orchagent restart | Y | Y (swss.sh) | Y (fresh xcvrd) | until notified | Y | N/A |
| Swss restart | Y | Y (swss.sh) | Y | until notified | Y | N/A |
| Syncd restart | Y | Y (swss.sh) | Y | until notified | Y | N/A |
| config reload | Y | Y | Y | until notified | Y | N/A |
| Cold reboot | Y | Y | Y | until notified | Y | N/A |
| Warm reboot | N | Y | N (APPL_DB value retained) | N (retained up) | N | N |
| Fast reboot | N | Y | N (APPL_DB value retained) | N (retained value) | Y | Y (data plane re-init) |
| Swss warm restart | N | N | N (APPL_DB value retained) | N (retained up) | N | N |
| Warm upgrade from pre-PR image | N | Y | Y (UNAVAIL, boot scan) | N (retained up) | N | N |
| Fast upgrade from pre-PR image | N | Y | Y (UNAVAIL; serdes replayed from APPL_DB) | until notified | Y | Y |
| Swss restart, no `media_settings.json` | Y | Y (swss.sh) | Y (UNAVAIL) | until notified | Y | N/A |
| xcvrd not expected (`skip_xcvrd` / FEATURE pmon disabled) | N/A | N/A | N/A | N (gate off) | N/A | N/A |
| xcvrd expected but not running (crash / pmon down) | N | N | N (none until it returns) | until notified (`si_admin_gate=deferred`) | N/A | N/A |  
| config interface shutdown | N | N | N | N | N | N/A |
| config interface startup | N | N | N | N (already notified) | N | N/A |

**Transceiver OIR testplan**  
| Event | STATE_DB_<asic_n> cleared | Xcvrd restarted | SI settings notified | si_settings_notification (APPL_DB) on event completion | CMIS init triggered |
| -------------- | ------------------------ | --------------- | -------------------- | --------------------------------------------------------- | ---------------------- |
| Transceiver Removal | N | N | Resets to DEFAULT | SI_SETTINGS_DEFAULT | N/A |
| Transceiver Insertion | N | N | Y (once) | SI_SETTINGS_NOTIFIED | Y |

# Out of Scope 
Following items are not in the scope of this document. They would be taken up separately
1. CMIS API feature is not part of this design and the APIs will be used in this design. For CMIS HLD, Please refer to:
   https://github.com/sonic-net/SONiC/blob/9d480087243fd1158e785e3c2f4d35b73c6d1317/doc/sfp-cmis/cmis-init.md
2. Error handling of SAI attributes
   a) At present, If there is a set attribute failure, orch agent will exit. 
      Refer the error handling API : https://github.com/sonic-net/sonic-swss/blob/master/orchagent/orch.cpp#L885
   b) Error handling for SET_ADMIN_STATUS attribute will be added in future.
   c) A propabale way to handle the failure is to set a error handling attribute to respective container syncd/GBsyncd with attribute that is failed. 
      The platform layer knows the error better and it will try to recover.
