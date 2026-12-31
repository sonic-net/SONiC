# PON Feature Enable/Disable in SONiC

## Table of Contents

- [Revision](#revision)
- [Scope](#scope)
- [References](#references)
- [Definitions/Abbreviations](#definitionsabbreviations)
- [Goal](#goal)
- [Background](#background)
- [Approach 1: Containers running by default](#approach-1-containers-running-by-default)
- [Approach 2: In-service enable/disable](#approach-2-in-service-enabledisable)
- [Approach 3: Out-of-service enable/disable](#approach-3-out-of-service-enabledisable)
- [Comparison](#comparison)
- [Precedents in SONiC](#precedents-in-sonic)
- [Open Questions](#open-questions)

## Revision

| Rev | Date       | Author             | Change Description |
|:---:|:----------:|:------------------:|--------------------|
| 0.1 | 2026-12-15 | John Durai Singh Y | Initial version    |

## Scope

This document describes the options for starting and stopping the PON related containers (*pon-manager*, *pon-syncd*) in SONiC and the impact of each option on swss/orchagent initialization.

## References

| Document | Link |
|----------|------|
| PON High Level Design | [pon_hld.md](pon_hld.md) ([sonic-net/SONiC#2377](https://github.com/sonic-net/SONiC/pull/2377)) |
| Dual Homed PON Gateway active/standby solution | [dual_homed_pon_gateway.md](dual_homed_pon_gateway.md) ([sonic-net/SONiC#2376](https://github.com/sonic-net/SONiC/pull/2376)) |
| SONiC Optional Feature Control | [Optional-Feature-Control.md](../optional-feature-control/Optional-Feature-Control.md) |

## Definitions/Abbreviations

| Term        | Meaning |
|-------------|---------|
| PON         | Passive Optical Network |
| featured    | sonic-host-services daemon that handles the *FEATURE* table and starts/stops services based on the feature state. This was previously part of hostcfgd, as described in the [Optional Feature Control HLD](../optional-feature-control/Optional-Feature-Control.md). |
| pon-manager | Container that processes PON configuration from CONFIG_DB and programs APPL_DB |
| pon-syncd   | syncd instance that programs the PON ASIC (sairedis context 2) |
| Context     | A sairedis context, defined in *context_config.json*, that maps orchagent to a syncd instance and its databases |
| INIT_VIEW   | sairedis notification sent by orchagent to a syncd at startup to begin a new view |

## Goal

Start the PON related containers (*pon-manager*, *pon-syncd*) through configuration (*FEATURE* table in CONFIG_DB) instead of the build flag. The build flag *include_dcpon* only decides whether the PON containers are included in the image; they are disabled by default.

## Background

orchagent connects to pon-syncd as a separate sairedis context (context 2). The relevant orchagent startup steps are:

| Function           | Usage |
|--------------------|-------|
| *initSaiApi()*     | Calls *sai_api_initialize()*, which creates one sairedis context for each entry in *context_config.json*. This happens only once, at orchagent startup. |
| *initSaiRedis()*   | Sets communication mode, recording, response timeout and sends INIT_VIEW. These are broadcast to all contexts, so every syncd in *context_config.json* (including pon-syncd) must reply within the response timeout (60 seconds). If a syncd does not reply, orchagent aborts. |
| *init_pon_context()* | Asks pon-syncd to create the PON switch. Runs only if *PON_SYNCD_GLOBAL_CONTEXT* is set. |

PON YANG models and CONFIG_DB tables are available regardless of the feature state, so PON configuration can exist before the feature is enabled.

## Approach 1: Containers running by default

The build flag *include_dcpon=y* includes the PON containers in the image and sets *pon-manager* and *pon-syncd* to *enabled* by default in the *FEATURE* table.

If the feature is enabled in CONFIG_DB, two things happen at boot:

| Module     | Action |
|------------|--------|
| swss       | supervisord points orchagent to the PON *context_config.json* (with context 2) and sets *PON_SYNCD_GLOBAL_CONTEXT*. |
| featured   | Starts the pon-manager and pon-syncd containers. |

orchagent then connects to pon-syncd during *initSaiApi()* / *initSaiRedis()* and creates the PON switch in *init_pon_context()*.

### Pros

- Follows the standard SONiC pattern for adding a new container: a *FEATURE* table entry enabled by default, with the containers started by featured at boot.
- PON context setup uses the existing orchagent startup path (*initSaiApi()* / *initSaiRedis()*); no changes to generic sairedis or orchagent init.
- No extra enable/disable handling is needed, because the feature state is fixed at boot.

### Cons

- The PON containers are enabled and started by default on any image built with *include_dcpon=y*, whether or not the deployment uses PON. There is no way to keep them disabled and turn them on later through configuration.
- On deployments that do not use PON, the running PON containers consume memory and CPU unnecessarily.

Making the feature disabled by default means it must be enabled at runtime. orchagent sets up the PON context only at startup, so enabling PON later needs either runtime context support in sairedis and orchagent (Approach 2) or a swss restart (Approach 3).

## Approach 2: In-service enable/disable

In this approach, no existing containers are restarted, but changes are needed in generic SONiC infrastructure code (sairedis and orchagent init).

### Changes to make

- Disable pon-syncd and pon-manager feature in *files/build_templates/init_cfg.json.j2*. This change ensures that
  1. The two containers are not started by featured at boot.
  2. swss supervisord on its bootup, does not point orchagent to the PON *context_config.json* and does not set *PON_SYNCD_GLOBAL_CONTEXT*.

### Feature enable

1. When feature is enabled, featured will start pon-syncd and pon-manager.
2. When pon-syncd is ready (notify to STATE_DB), orchagent will subscribe to that and do the below things.

| Function | Changes required |
|----------|------------------|
| *InitSaiApi*, *sai_api_initialize* | *sai_api_initialize()* creates the sairedis contexts for all entries in *context_config.json*, and only once, at orchagent startup. *sai_api_initialize* is a standard SAI API, so it can't be made context-specific. A new sairedis API is needed to add a single context (PON) at runtime without affecting existing ones. |
| *InitSaiRedis* | Sets communication mode, recording, response timeout and INIT_VIEW, broadcast to all contexts. It can't be reused at runtime, because that would reset the live main context. The new context needs those settings applied to it alone, through the new sairedis API. INIT_VIEW is not needed for a freshly started pon-syncd. |
| *init_pon_context* | Remove the context check from this function and use the context ID as a parameter to invoke calls towards pon-syncd. |

### Feature disable

1. When feature is disabled, featured will stop pon-syncd and pon-manager.
2. orchagent gets notified that the feature is disabled. It removes the PON context through a new sairedis API and tears down the connection.
3. Remove all PON related local data from orchagent.
4. orchagent cleans up the STATE_DB entries it populated. Stale PON_ASIC_DB and PON counters DB data must also be flushed, because there is no swss restart to flush them.

### Note

- No change needed in featured; featured already starts/stops pon-manager and pon-syncd based on feature setting.
- YANG and config part will be available even if feature is disabled. So, if user expects all the configs done before feature enable to work after enabling, pon-manager should be able to handle it. The flow is similar to config reload.

### Pros

- No restart of SONiC existing containers.

### Cons

- Changes are required in sairedis infra part.
  - We have to implement a new sairedis API which would take context as an input and initiate/connect to the pon-syncd without affecting existing connections.
  - Changes are required in the generic sairedis infrastructure and in orchagent's init code, both community repos. Likely pushback upstream, and a larger testing effort.
- orchagent's *context_config.json* will no longer reflect all contexts it is connected to. Existing or future SONiC functionality that treats *context_config.json* as the source of truth for contexts/switches will not see the PON context.
- On enable, creating the PON switch at runtime blocks the orchagent loop until pon-syncd replies.
- On disable, when featured stops pon-syncd, any inflight PON config will get timeout and will lead to orchagent abort.

## Approach 3: Out-of-service enable/disable

In this approach, swss is restarted when the PON feature is enabled or disabled. When swss restarts, its peer and dependent services (syncd, bgp, etc.) also restart, causing a service and traffic outage on all ports until they recover.

### Changes to make

1. Disable pon-syncd and pon-manager feature in *files/build_templates/init_cfg.json.j2*. This change ensures that
   1. The two containers are not started by featured at boot.
   2. swss supervisord on its bootup, does not point orchagent to the PON *context_config.json* and does not set *PON_SYNCD_GLOBAL_CONTEXT*.
2. When the feature is enabled, featured starts pon-manager and pon-syncd and restarts swss.
3. Add pon-syncd as a swss peer in *swss.sh* when feature pon-syncd is enabled. This ensures
   1. pon-syncd starts together with swss, before orchagent needs it.
   2. swss and pon-syncd always stop and restart together, so pon-syncd starts fresh each time, the same as syncd and gbsyncd.

### Feature enable

1. When the feature is enabled, featured starts pon-manager, pon-syncd and restarts swss.
   1. On swss restart, supervisord points orchagent to the PON *context_config.json* and sets *PON_SYNCD_GLOBAL_CONTEXT*.
   2. On startup, orchagent connects to all contexts in *context_config.json*, including pon-syncd. This follows SONiC's existing pattern and uses the existing functions.

### Feature disable

1. When the feature is disabled, featured stops pon-syncd and pon-manager. Because pon-syncd is a swss peer, swss restarts automatically.
   1. On swss restart, supervisord points orchagent back to the default *context_config.json* and does not set *PON_SYNCD_GLOBAL_CONTEXT*, so orchagent connects only to the default contexts.

### Pros

- No change to generic SONiC infrastructure (sairedis / orchagent init).
- SONiC DualToR follows a similar approach: it requires a reload or reboot for the DualToR subtype to take effect.
- orchagent's *context_config.json* stays the single source of truth for its contexts.
- Startup order between orchagent and pon-syncd is guaranteed.

### Cons

- Enabling or disabling the feature restarts swss and its peer and dependent services, which interrupts traffic on all ports.
  - Mitigation: enabling PON changes the box's transport from electrical to optical, a one-time event, so a restart is acceptable.
- A pon-syncd crash or restart also restarts swss and its peers, the same as syncd today.

## Comparison

| Aspect | Approach 1: Running by default | Approach 2: In-service | Approach 3: Out-of-service |
|--------|:---:|:---:|:---:|
| Containers controlled by configuration | No | Yes | Yes |
| Traffic impact on enable/disable | N/A | No | Yes (swss restart) |
| Changes to generic sairedis / orchagent init | No | Yes | No |
| orchagent / pon-syncd startup order guaranteed | Partial (systemd ordering only) | Yes (ready signal) | Yes (swss peer) |
| *context_config.json* reflects all contexts | Yes | No | Yes |
| Risk of orchagent abort on disable / pon-syncd crash | N/A | Yes | No (swss restarts with peers) |

## Precedents in SONiC

- **gbsyncd (gearbox)**: a second syncd with its own sairedis context. *swss.sh* adds gbsyncd as a swss peer only if *gearbox_config.json* exists for the HWSKU, and orchagent connects to the gearbox context only at startup. Approach 3 follows the same pattern, with the *FEATURE* table instead of a file.
- **DualToR (mux)**: the *mux* feature state is rendered from *DEVICE_METADATA|localhost.subtype*, and swss, bgp and other services read the subtype only at startup. Changing the subtype to DualToR requires a config reload or reboot to take effect.

## Open Questions

1. Is a swss restart on PON feature enable/disable (Approach 3) acceptable to the community, given the precedents above?
2. If Approach 2 is preferred, is a new sairedis API for adding/removing a context at runtime acceptable?
