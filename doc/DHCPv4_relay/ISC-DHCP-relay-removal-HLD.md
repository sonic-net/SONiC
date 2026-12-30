# Remove ISC DHCP relay from SONiC master

## Table of contents

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions](#3-definitions)
- [4. Overview](#4-overview)
- [5. Requirements](#5-requirements)
- [6. Architecture design](#6-architecture-design)
- [7. High-level design](#7-high-level-design)
- [8. SAI API](#8-sai-api)
- [9. Configuration and management](#9-configuration-and-management)
- [10. Warm reboot and fast reboot](#10-warm-reboot-and-fast-reboot)
- [11. Memory consumption](#11-memory-consumption)
- [12. Restrictions and limitations](#12-restrictions-and-limitations)
- [13. Testing](#13-testing)
- [14. Open items](#14-open-items)

## 1. Revision

| Date | Status | Summary |
| --- | --- | --- |
| 2026-12-14 | Draft | Recommend ISC DHCP relay removal from `master`. Define CLI compatibility, configuration conversion, previous-release upgrade and downgrade, reboot behavior and required test changes. |
| 2026-12-15 | Draft | Specify schema changes and relay-only conversion failures; document native Option 82 identity and public VXLAN validation evidence. |

## 2. Scope

Remove ISC `dhcrelay` and its SONiC build, packaging, service and configuration paths from upstream SONiC `master`. This includes `isc-dhcp-relay`, its debug package and the installed relay files. Convert saved ISC relay configuration so upgraded switches use SONiC `dhcp4relay` with their existing helpers.

The configuration and lifecycle changes below are proposed implementation requirements. The default-change PRs have some upgrade validation, but a complete removal image has not been validated.

## 3. Definitions

| Term | Meaning |
| --- | --- |
| ISC relay | ISC DHCPv4 relay executable `dhcrelay`, packaged as `isc-dhcp-relay`. |
| SONiC native relay | SONiC's maintained DHCPv4 relay, `dhcp4relay`. |
| Previous release | The immediately preceding SONiC release, with support for both ISC and SONiC native relay. Downgrade coverage is limited to this release. |
| DORA | DHCPv4 Discover, Offer, Request and Acknowledgment. |
| GCU | Generic Config Updater. |
| Helper | A DHCP server address to which the relay forwards requests. |

## 4. Overview

This HLD recommends removing ISC DHCP relay from `master` and using SONiC native relay, following the Security Working Group recommendation. ISC's relay reached end of life in January 2022. Continuing to ship it leaves SONiC responsible for identifying and fixing security defects without upstream relay maintenance. Changing the default alone still leaves ISC installed and selectable through `has_sonic_dhcpv4_relay=False`. SONiC has already migrated IPv6 relaying to its native `dhcp6relay` implementation. [ISC end-of-life announcement](https://www.isc.org/blogs/isc-dhcp-eol/)

### SONiC ISC relay history

SONiC began applying downstream ISC relay patches on June 24, 2017 and introduced the per-VLAN process design that October, making this architecture about nine years old. The ISC source was subsequently upgraded, including a move to 4.4.3-P1 in March 2024. [First custom build and patch, PR #747](https://github.com/sonic-net/sonic-buildimage/pull/747) · [Per-VLAN relay design, PR #999](https://github.com/sonic-net/sonic-buildimage/pull/999) · [ISC source upgrade, PR #17783](https://github.com/sonic-net/sonic-buildimage/pull/17783)

### SONiC native relay capabilities

SONiC native relay uses one process for all VLANs and applies ConfigDB updates without restarting the relay container. Its structured configuration supports VRF and source-interface selection, extended Option 82 handling, dual-ToR operation, relay chaining and per-VLAN diagnostics. EVPN/VXLAN support has existing validation. Public corroborating evidence includes CONFIG_DB-based EVPN tunnel discovery tests in [native relay PR #109](https://github.com/sonic-net/sonic-dhcp-relay/pull/109) and [Mellanox SN4600C VNET/VXLAN forwarding results in PR #153](https://github.com/sonic-net/sonic-dhcp-relay/pull/153#issuecomment-7430084129). Section 13.3 distinguishes those results from removal-image acceptance. These capabilities and the database-driven configuration model address SONiC's current and future functional requirements, which the ISC implementation does not meet. The maintained [native DHCPv4 relay HLD](DHCPv4-relay-agent-High-Level-Design.md) describes the features and packet flows.

## 5. Requirements

- Ship only SONiC native relay for DHCPv4. Remove ISC relay packages, binaries, service entries, source pins and build dependencies from Make and Bazel images.
- Preserve the active helper list on upgrade. Retain existing SONiC native settings and convert ISC settings using the explicit precedence rules in section 9.2.
- Keep the IPv4 helper, show and counter CLI workflows listed in section 9.1. Reject requests to select ISC before changing configuration.
- Keep DHCP monitoring and bundled DHCP server integration working after removing ISC subprocess management.
- Support upgrade from, and downgrade to, the previous release through the configuration and reboot paths in sections 9 and 10.

## 6. Architecture design

The `dhcp_relay` container runs `dhcp4relay` under Supervisor. For an external DHCP server, it reads helpers and options from `CONFIG_DB.DHCPV4_RELAY`. In bundled DHCP server mode, it follows the server configuration and `STATE_DB.DHCP_SERVER_IPV4_SERVER_IP`. Remove ISC subprocess management from `dhcprelayd` while retaining the monitor lifecycle and server integration that it still owns. Supervisor always selects `dhcp4relay` for IPv4, independently of the old engine selector.

Host configuration setup attempts relay conversion before `config-setup.service` reports success. It records the result separately in each namespace's `STATE_DB`. A failed relay conversion leaves DHCPv4 relay stopped and logs the VLAN or field error; management, routing and other services can still start. The DHCPv4 Supervisor command checks for successful conversion in the current boot before executing `dhcp4relay`. Both file-based and restored-database boot paths use this check. [Relay service ordering](https://github.com/sonic-net/sonic-buildimage/blob/7c672d6760f68c4566aa43e26f02ff26383c2c7a/files/build_templates/dhcp_relay.service.j2) · [Host config setup](https://github.com/sonic-net/sonic-buildimage/blob/7c672d6760f68c4566aa43e26f02ff26383c2c7a/files/image_config/config-setup/config-setup)

## 7. High-level design

| Area | Work |
| --- | --- |
| Make and Debian packaging | Remove `src/isc-dhcp/`, its patch series, `rules/isc-dhcp.mk` and `.dep`, and the ISC normal/debug package inputs from `rules/docker-dhcp-relay.mk`. Remove the dedicated builder `apt-get build-dep isc-dhcp` steps, relay version and source pins, and relay-only ownership references. |
| Bazel image | Remove the `isc-dhcp` module and source-version entries, relay runtime package and provenance entries, defaults, init scripts and runlevel links. Update the package manifest, image assembly checks and runtime probes to reject ISC artifacts and require the SONiC native agents. |
| Container and daemon | Remove per-VLAN `isc-dhcpv4-relay-*` Supervisor programs, ISC command generation, the ISC port alias map and `dhcrelay` process checks. Keep native relay, monitor and bundled server readiness checks. |
| Configuration producers | Make minigraph and platform configuration generation emit `DHCPV4_RELAY`. Remove new writes of `VLAN.dhcp_servers`. Normalize supported saved configurations as defined in section 9.2. |
| Host utilities and models | Add shared conversion before file validation and to boot database migration. Retain the deprecated compatibility field described in section 9.1. Keep VLAN, source-interface and server-VRF dependency checks independent of that field. |
| Management tests and docs | Update fixtures to select SONiC native relay and require it on removal images. Keep ISC cases runnable on the previous release. Publish the CLI disposition and previous-release recovery procedure. |

[Relay image sources](https://github.com/sonic-net/sonic-buildimage/tree/7c672d6760f68c4566aa43e26f02ff26383c2c7a/dockers/docker-dhcp-relay) · [Existing host dependency checks](https://github.com/sonic-net/sonic-utilities/blob/00927a41033dea4324283a734fc4c8e0a868768f/utilities_common/dhcp_relay_util.py) · [Minigraph parser](https://github.com/sonic-net/sonic-buildimage/blob/7c672d6760f68c4566aa43e26f02ff26383c2c7a/src/sonic-config-engine/minigraph.py)

### Implementation and merge order

1. Develop removal changes directly on `master`. Add host conversion and its tests first, then pin that utility revision in the buildimage removal PR. Update management fixtures before running image CI.
2. The removal PR author builds both image variants, verifies artifact absence and runs the new migration and previous-release tests in section 13. Existing feature tests run against the same removal image. Attach results and unresolved failures to the removal PR before requesting merge.

## 8. SAI API

No SAI API or packet trap changes are required.

## 9. Configuration and management

### 9.1 CLI and models

The proposed command behavior is as follows. `<vid>` is a numeric VLAN ID and `<VLAN_NAME>` is a name such as `Vlan1000`.

| Existing command or option | Behavior after removal |
| --- | --- |
| `config dhcp_relay ipv4 helper add <vid> <IPs> [options]` | Continues to work. Creates native configuration or appends helpers to an existing entry while preserving its options. Duplicate addresses are rejected. |
| `config dhcp_relay ipv4 helper update <vid> <IPs> [options]` | Continues to work. Updates SONiC native helpers and supplied options. |
| `config dhcp_relay ipv4 helper del <vid> <IPs>` | Continues to work. Deletes the listed SONiC native helpers. |
| `config vlan dhcp_relay add <vid> <IPs>` | Continues to work. IPv4 addresses update `DHCPV4_RELAY`. |
| `config vlan dhcp_relay del <vid> <IPs>` | Continues to work. IPv4 addresses are removed from `DHCPV4_RELAY`. |
| `config dhcpv4_relay add <VLAN_NAME> --dhcpv4-servers <IPs> [options]` | Continues to work with the existing native command semantics. |
| `config dhcpv4_relay update <VLAN_NAME> [options]` | Continues to work, including helper and individual option updates. |
| `config dhcpv4_relay del <VLAN_NAME> [options]` | Continues to work. Removes the entry, listed helpers or selected optional fields. |
| `--relay-type sonic` on helper configuration and display commands | Accepted as a compatibility alias. |
| `--relay-type legacy` on IPv4 commands | Fails with `ISC DHCPv4 relay has been removed. Use --relay-type sonic or omit --relay-type`. Makes no DB write. |
| `show dhcp_relay ipv4 helper` and `show vlan brief` | Continue to work. Display helpers from `DHCPV4_RELAY`. |
| `show dhcp_relay ipv4 vlan-counters <VLAN_NAME>` and `show dhcp4relay-counters vlan-counts <VLAN_NAME>` | Continue to display native relay counters, with existing direction and message-type filters. |
| `sonic-clear dhcp4relay-vlan-counters [VLAN_NAME]` | Continues to clear native relay counters, with existing filters. |
| `show dhcp_relay ipv4 counters [VLAN_NAME]` and `sonic-clear dhcp_relay ipv4 counters` | Continue to display and clear `dhcpmon` counters, with existing filters. |
| `config feature state dhcp_relay <state>` | Continues to enable or disable the relay service. |
| `config save`, `config load`, `config reload` | Continue to work. Export canonical native configuration and accept previous-release files through section 9.2 conversion. |

Native configuration commands retain `--source-interface`, `--link-selection`, `--vrf-selection`, `--server-id-override`, `--server-vrf`, `--agent-relay-mode` and `--max-hop-count`, including their existing validation and delete forms. Native helper and option changes apply live. They do not restart the container. [Configuration CLI](https://github.com/sonic-net/sonic-buildimage/blob/7c672d6760f68c4566aa43e26f02ff26383c2c7a/dockers/docker-dhcp-relay/cli/config/plugins/dhcp_relay.py) · [Show CLI](https://github.com/sonic-net/sonic-buildimage/blob/7c672d6760f68c4566aa43e26f02ff26383c2c7a/dockers/docker-dhcp-relay/cli/show/plugins/show_dhcp_relay.py) · [Clear CLI](https://github.com/sonic-net/sonic-buildimage/blob/7c672d6760f68c4566aa43e26f02ff26383c2c7a/dockers/docker-dhcp-relay/cli/clear/plugins/clear_dhcp_relay.py)

Keep `DEVICE_METADATA|localhost.has_sonic_dhcpv4_relay` as a deprecated compatibility field, set to `True` in generated and saved configurations. The previous release reads this field to select native relay on downgrade. The new image never uses it to select an engine. File import consumes old `False` values during conversion. New CLI, GCU and model writes cannot select ISC. GCU also rejects deleting this compatibility field, including through a parent-object replacement, so a later boot does not mistake canonical native configuration for an old ISC-default input. Keep native dependency checks active regardless of the field. `FEATURE.dhcp_relay` remains the service enable/disable control.

#### Explicit schema changes

The proposal changes the YANG schema as well as the producers and consumers of configuration.

| Table and field | Before removal | After removal and import behavior |
| --- | --- | --- |
| `VLAN.dhcp_servers` | Ordered `inet:ip-address` list; requires an IPv4 prefix on the VLAN. Used by ISC for IPv4. | Deprecated and restricted to `inet:ipv6-address`. Convert active IPv4 helpers to `DHCPV4_RELAY` and remove those IPv4 values. Retain any IPv6 values as inactive data, without the old IPv4-prefix dependency. They never enable IPv6 relaying. New IPv4 writes to this field fail validation. |
| `DEVICE_METADATA.localhost.has_sonic_dhcpv4_relay` | Boolean-compatible string, default `false`; selects an engine. | Deprecated, default `True`, with a `must` constraint requiring the exact compatibility value `True`. Generated and saved configurations include it explicitly for downgrade. File import consumes the old value before validation; live GCU updates cannot remove it or select ISC. |
| `DHCPV4_RELAY.dhcpv4_servers` | Ordered IPv4 helper list in the native relay table. | Schema unchanged. Becomes the sole active external IPv4 helper list. |
| `DHCPV4_RELAY.server_vrf` | Leafref to `VRF.name`, although the CLI also accepts `default` without a VRF row. | Union of the `default` sentinel and the existing VRF leafref. Named VRFs must still exist. Existing link-selection, server-ID override and VRF-selection requirements remain. This makes model validation accept the CLI's existing default-routing-table behavior. |
| Native relay options, including `agent_relay_mode` and `max_hop_count` | Existing native options and defaults, including hop limit 4. | Schema and defaults unchanged. Converted ISC entries explicitly use `discard` and hop limit 10. |
| `VLAN.dhcpv6_servers` and `DHCP_RELAY` | Existing IPv6 configuration. | Unchanged. Retained IPv6 values in the deprecated IPv4 field are not copied here. |

`STATE_DB.DHCP_RELAY_MIGRATION|STATE` is a new operational status record, not a ConfigDB schema change. Its `state` is `pending`, `ready` or `failed`; `boot_id` identifies the boot for which conversion ran, and `error` records a failure. Each namespace owns its record. Startup requires `ready` with the current boot ID, so a restored record cannot authorize startup after a failed warm upgrade.

### 9.2 ConfigDB migration

Use a shared, deterministic converter in `sonic-utilities`. The current `db_migrator.py` only runs helper conversion for an explicit native selector and selected older schema versions. Running it after config load also cannot fix input rejected during file validation. The removal therefore needs both a file-import integration and a database-migration integration. [Current host migrator](https://github.com/sonic-net/sonic-utilities/blob/00927a41033dea4324283a734fc4c8e0a868768f/scripts/db_migrator.py)

For the previous ISC-default release, an omitted selector, `False`, or lowercase `true` means that ISC was active: the old Supervisor template selected native relay only for the exact string `True`. Use that effective engine to select the source configuration before setting the compatibility field to `True`.

| Previous effective state | Conversion |
| --- | --- |
| ISC active, legacy helpers present | Replace each VLAN's native entry with its active legacy helper list. Do not activate staged native options or combine helper lists. Set `agent_relay_mode=discard` and `max_hop_count=10` to preserve the ISC command policy and hop limit. |
| ISC active, both helper tables populated | The same rule applies. The legacy list wins even when the native list differs. |
| ISC active, no legacy helpers on a VLAN | Keep that VLAN unconfigured for external relaying. Remove any inactive native entry for the VLAN so conversion does not enable forwarding that was disabled. |
| SONiC native active, native entry present | Preserve the complete native entry, including its helpers, source interface, server VRF, options and hop limit. Remove the unused legacy helper field. |
| SONiC native selected, only legacy helpers present | Convert the legacy list to a native entry. This retains support for saved files that select native relay before their helpers have been migrated. |
| No helpers in either table | Keep external relay forwarding unconfigured. |

Remove converted IPv4 values from `VLAN.dhcp_servers` and retain any inactive IPv6 values as described in section 9.1. Preserve all other configuration. Preserve helper order. For converted ISC entries, explicitly retaining hop limit 10 avoids adopting the native model's default of 4. Existing dual-ToR and deployment-specific native behavior remains automatic. [ISC command generation](https://github.com/sonic-net/sonic-buildimage/blob/7c672d6760f68c4566aa43e26f02ff26383c2c7a/src/sonic-dhcp-utilities/dhcp_utilities/dhcprelayd/dhcprelayd.py) · [Native defaults](https://github.com/sonic-net/sonic-buildimage/blob/7c672d6760f68c4566aa43e26f02ff26383c2c7a/src/sonic-yang-models/yang-models/sonic-dhcpv4-relay.yang)

Apply the converter at these entry points.

1. For live `config load/reload`, convert a copy before merging or flushing ConfigDB. Validate relay data and references before committing a relay update. Full reload retains its existing strict validation; unrelated merge imports retain their existing behavior and can preserve extension tables without YANG models. Invalid relay input fails while the current running configuration remains intact.
2. For boot, convert restored or loaded ConfigDB through the host migrator in every local namespace. If normal loading of a previous-image file fails, `config-setup` may use its forced boot-only fallback to load the old configuration before isolated relay conversion. A conversion error records `failed` and leaves the unconverted relay data intact; it does not fail shared configuration setup. The DHCPv4 startup command refuses to run until the namespace has `ready` for the current boot. General database migration failures still propagate through the database startup wrapper.
3. Persist the converted boot configuration using a temporary file and atomic rename. Keep the pre-upgrade configuration with the previous image for recovery. Commit database changes and the compatibility field together in a Redis transaction. Record `ready` only after both database conversion and saved-file conversion succeed. A persistence failure keeps the relay stopped even if the database transaction already completed. Repeating the operation must produce the same result. `config save` exports the canonical table and compatibility field.

After correcting a failed relay configuration, run `db_migrator.py -o migrate_dhcp_relay` in the affected namespace (`-n asicN` when applicable), confirm `STATE_DB` reports `ready` for the current boot, then restart `dhcp_relay`. The startup check reports the recorded error until conversion succeeds.

For a partial `config load`, convert only entries present in the input. Explicit native-table updates remain native updates. Legacy helper fragments become native helper updates with the ISC compatibility defaults. Reject a fragment containing both representations for the same VLAN unless it includes the source selector needed to apply the precedence table. Do not delete configuration for VLANs absent from a merge input. A hostname or other metadata field does not turn a fragment into a full configuration. Recognize a saved full dump by its `VERSIONS.DATABASE` record; ambiguous fragments still need an explicit source selector.

Minigraph import generates the canonical table and compatibility field directly, using ISC compatibility defaults when translating legacy helpers. GCU and northbound updates use that table after boot and reject new legacy helper fields. Configuration normalization is a host operation, so container startup no longer needs a second helper migration.

### 9.3 Upgrade and downgrade paths

| Operation | Input configuration | Result |
| --- | --- | --- |
| Clean install of removal image | Newly generated configuration | Native tables and compatibility field `True`. SONiC native relay is the only IPv4 engine. |
| Previous release with ISC active to removal image | Legacy helpers, selector omitted or `False` | Convert using section 9.2. Start SONiC native relay with the active ISC helper list and explicit compatibility defaults. |
| Previous release with native relay active to removal image | Native table, selector `True` | Keep native helpers and options. Remove unused legacy IPv4 helper fields. |
| Reload a previous-release saved file on the removal image | Either of the preceding source states | Normalize and validate before replacing running configuration. |
| Boot back into the previous image with its pre-upgrade configuration | Previous image's preserved configuration | Restore the original ISC or native selection and helpers. Use a cold boot when restoring that checkpoint. |
| Install or boot the previous release while carrying the new configuration | Native table and compatibility field `True` | Previous release selects its native relay and uses the carried helper configuration. ISC remains installed in that previous image but is not selected. |

The rollback procedure is to select the previous image and restore its matching pre-upgrade configuration before cold boot. Carrying the new configuration to the previous release is separately supported through its native relay. Downgrades to earlier releases are outside this proposal.

### 9.4 Option 82 identity and server policy

For external servers, native relay deliberately sends circuit ID `hostname:alias:Vlan1000`, while ISC sends `hostname:alias`. The VLAN suffix was present in the [initial native implementation, PR #67](https://github.com/sonic-net/sonic-dhcp-relay/pull/67). The [native design](DHCPv4-relay-agent-High-Level-Design.md) specifies using that suffix to select the downstream VLAN on a server reply.

The suffix matters when several VLANs share a physical port or PortChannel, or when `source_interface` makes several VLANs use a loopback address as `giaddr`. In the latter case, `giaddr` identifies the relay rather than the client VLAN. The current [reply path](https://github.com/sonic-net/sonic-dhcp-relay/blob/ed5893cdfbd09d7248d082e94825cd802b4e2bcb/dhcp4relay/src/dhcp4relay.cpp#L964-L1025) first reads the VLAN from circuit ID; its fallback maps `giaddr` to a local SVI. A shared loopback cannot select the client VLAN through that fallback. This supports the source-interface and link-selection design used for anycast gateway and dual-ToR deployments. VXLAN and multihoming are deployment contexts for those requirements, rather than independent reasons to assume every deployment needs the suffix.

Native remote ID also uses the device MAC, whereas ISC's `%P` uses the receiving interface MAC; those values can differ. The bundled DHCP server keeps its existing two-part circuit-ID handling. Removal does not change either native encoding.

An external server with exact circuit-ID or remote-ID reservations may need a policy update before an ISC-to-native upgrade. Existing per-engine packet tests expect different identities and do not prove reservation compatibility. Test the deployed server and version with its actual reservations, including DORA and renewal. Section 14 tracks whether a deployment requires a native compatibility option; the removal converter does not silently select a two-part format whose reply routing has not been established.

## 10. Warm reboot and fast reboot

Both reboot paths restart the relay process. Neither ISC relay nor SONiC native relay owns the client lease database, which remains with the DHCP server and client. The native relay rebuilds its interface, helper and option state from ConfigDB after restart. An exchange in flight during the outage can be lost and must succeed on client retry. This proposal does not promise uninterrupted DHCP packet forwarding.

SONiC's reboot script saves Redis state. On a warm image upgrade, `config-setup` preserves restored ConfigDB and invokes database migration. The new conversion must run there before native relay startup. Fast boot and cold file-load paths must reach the same canonical result. The service dependency in section 6 supplies the ordering. No ISC process state is transferred to `dhcp4relay`. [Common warm/fast reboot implementation](https://github.com/sonic-net/sonic-utilities/blob/00927a41033dea4324283a734fc4c8e0a868768f/scripts/fast-reboot)

| Reboot case | Relay behavior |
| --- | --- |
| Warm or fast upgrade from previous release with ISC active | Stop ISC with the old container. Normalize restored or loaded configuration on the new image. Start `dhcp4relay` with converted helpers. DORA and renewal resume after interfaces and routes are ready. |
| Warm or fast upgrade from previous release with native relay active | Restart native relay with the existing native configuration. No helper schema conversion is needed. |
| Warm or fast reboot on the removal image | Restart native relay from canonical ConfigDB. Conversion is idempotent. |
| Warm or fast downgrade to previous release with carried configuration | Start the previous image's native relay because the compatibility field is `True`. Keep native helpers and options. |
| Roll back to the previous image and its pre-upgrade ISC configuration | Restore the saved checkpoint and cold boot, as specified in section 9.3. |
| Restart only the relay container | Restart native relay against the current canonical ConfigDB. No image migration runs. |

The author must exercise supported warm and fast image changes in both directions with DORA and renewal traffic. Report the last successful exchange before restart and the first successful exchange afterward. The existing default-change tests establish cold upgrade and downgrade behavior only. They do not establish warm or fast reboot results for the removal image.

## 11. Memory consumption

An isolated idle probe on December 14, 2026 measured the following relay-process memory. Each VLAN had one helper and a member port. ISC ran one process per VLAN with SONiC's `discard` policy. Native relay ran one process, and its startup log confirmed that all configured relay entries were loaded.

| Relayed VLANs | ISC processes | Total ISC PSS, KiB | Native processes | Native PSS, KiB |
| --- | --- | --- | --- | --- |
| 1 | 1 | 2,575 | 1 | 7,269 |
| 8 | 8 | 9,623 | 1 | 7,276 |
| 32 | 32 | 33,275 | 1 | 7,856 |

PSS apportions shared pages across processes, avoiding the double counting in summed RSS. Values are medians of three samples after four seconds of startup, with no DHCP traffic. Native relay has a higher fixed cost at one VLAN and uses less aggregate process memory at 8 and 32 VLANs in this probe.

The probe used local development image `sha256:5063fc75c969f6a89b9ef1636b22388a31ecd2ff7fb5e0a1e689ce273438358e`. The accompanying data records the relay binary hashes. It ran with private Redis and virtual interfaces in an isolated container network. This is an architectural baseline from an existing image, not a measurement of the proposed removal image. It excludes Redis, Supervisor, monitors, kernel socket memory and traffic load. [Probe source](isc-dhcp-relay-removal/relay-memory-probe.py) · [Raw results and provenance](isc-dhcp-relay-removal/idle-memory-baseline.json)

For a switch already using SONiC native relay, removal adds no packet-processing daemon or recurring migration task. For an ISC switch with N relayed VLANs, it replaces N ISC processes with one native process. Native configuration, membership and counter state still grows with configured scale. The shared converter runs once per imported configuration and requires memory proportional to configuration size for its validated copy.

The author still needs to measure the completed removal image under DHCP traffic, including container peak memory, CPU and migration cost at the tested maximum scale. The isolated baseline does not establish those results or a forwarding-rate limit.

## 12. Restrictions and limitations

There is no ISC fallback on the removal image. All SONiC ISC patches are already applied during the existing build. Removal must preserve their supported external behavior through native relay, including dual-ToR handling, deployment-specific source selection and primary/secondary subnet behavior. The intentional native Option 82 identity difference and required server-policy checks are described in section 9.4. These are regression cases for the built image. They do not require operators to identify or reapply patches.

Helpers and native options supported by the previous release can be carried back to that release. Configuration using a feature introduced only in the removal release must be restored from the previous image's checkpoint before downgrade.

## 13. Testing

### 13.1 Existing tests to reuse or adapt

Existing forwarding tests cover much of native relay behavior. They do not cover removal artifacts or the new host conversion and recovery paths, so additional tests are required.

| Existing coverage | Work for removal |
| --- | --- |
| `sonic-mgmt/tests/dhcp_relay/test_dhcp_relay.py` | Reuse DORA, interface binding, source address, link flap, uplinks-down startup, unicast replies, random source port and checksum tests. Require native relay on the removal image. |
| `sonic-mgmt/tests/dhcp_relay/test_dhcpv4_relay.py` | Reuse Option 82, relay chaining, non-default/cross-VRF and hop-limit tests. Replace selector-toggle expectations with native-only behavior while retaining previous-release cases. |
| Relay restart/packet stress and monitor counter stress tests | Run with native relay, check readiness and process identity, and report skips and expected failures separately. |
| `sonic-mgmt/tests/generic_config_updater/test_dhcp_relay.py` | Adapt helper add/remove/replace tests to `DHCPV4_RELAY`. Keep previous-release storage handling in fixtures. |
| Buildimage config-engine, DHCP utility and CLI tests | Update expected Supervisor programs, remove ISC process mocks, retain monitor/server lifecycle assertions and check every command in section 9.1. |
| Native relay unit and existing feature validation | Retain the packet-validation suite and rerun applicable dual-ToR, VRF and already validated EVPN/VXLAN scenarios against the removal image. Exercise bundled server and SmartSwitch integration where supported. |

### 13.2 New tests required by removal

| New coverage | Assertions |
| --- | --- |
| Shared conversion unit tests | Every row in section 9.2, including conflicting lists, dormant native options, omitted/`False`/`True` selectors, several VLANs, no helpers, preserved order, hop limit 10, unrelated fields and a second pass. |
| File and database integration tests | Full and partial old-schema `config load/reload` before validation, restored warm-boot Redis, minigraph input, saved-file persistence, retry after an interrupted write and failure before DB replacement. Verify relay readiness remains failed on conversion or persistence errors while unrelated services can initialize. Reject stale readiness restored from another boot, and isolate status by namespace. |
| Installed-image migration tests (`sonic-mgmt/tests/dhcp_relay/test_dhcp_relay_migration.py`) | Verify native-only executables and current-boot readiness, native fragments containing metadata, legacy precedence, invalid-input preservation and GCU compatibility-field deletion rejection. Restore configuration through a checkpoint after each mutating case. |
| Model and CLI compatibility tests | Legacy engine requests fail before writes. Native aliases and options work. GCU rejects new legacy fields. GCU cannot remove the compatibility field. Interface/VRF dependency checks remain active regardless of that field, and inactive retained IPv6 values do not block IPv4 changes. Saved output contains native helpers and compatibility field `True`. |
| Make and Bazel artifact acceptance | Inspect the built image, package manifest and SBOM. Reject `isc-dhcp-relay`, its debug package, `/usr/sbin/dhcrelay`, ISC init/default files and per-VLAN Supervisor entries. Require native relay and monitor binaries. |
| Previous-release image tests | Execute every upgrade/downgrade row in section 9.3 and supported warm/fast cases in section 10. Compare effective helpers and packet options, check DORA and renewal, then save/reload/reboot and repeat. |
| Resource regression | Measure container peak/steady memory and CPU under load, plus conversion time and peak memory at the tested VLAN/helper scale. |

The removal PR author owns adding these tests, running the VS/VPP upgrade and recovery cases, and collecting image provenance and results. Physical feature results must identify the testbed, image, management revision and case outcomes. A skipped ISC case is expected on a removal image. A missing or unhealthy native process is a failure.

### 13.3 Results available so far

The default-change PRs report successful VS upgrade and downgrade lease exchanges. Both relay modes passed ten restart rounds in the paired `t0-vpp` run. OFFER and ACK stress cases passed under expected-failure marks. DISCOVER and REQUEST stress cases were skipped. These results establish behavior for images that still contain ISC. They do not validate complete removal. EVPN/VXLAN support has existing validation outside a dedicated `sonic-mgmt` EVPN topology. Public evidence includes:

- [PR #109](https://github.com/sonic-net/sonic-dhcp-relay/pull/109) adds tests for exact EVPN `<tunnel>-<vlan id>` netdevice discovery from `VXLAN_TUNNEL_MAP`, including hyphenated names, startup priming and runtime add/delete. These are component tests.
- [PR #153 hardware results](https://github.com/sonic-net/sonic-dhcp-relay/pull/153#issuecomment-7430084129) report a Mellanox SN4600C with VNET `Vnet1` and VNI 10000: replies through `Vxlan10000` were relayed 2/2 with the fix, versus 0/2 with the stock binary. The report also covers client requests in `Vnet1`, ignoring mismatched STATE_DB VRF updates, and restart binding to the correct VNET. This establishes a tested VNET/VXLAN path, not the complete EVPN multihoming matrix.

Both fixes are included in the native relay revision pinned by the removal PR. There is no dedicated EVPN topology in the current `sonic-mgmt` relay suite. Record the existing EVPN feature-validation image and topology, and rerun the applicable scenarios on the removal image. The isolated memory baseline in section 11 was measured separately. [Buildimage validation](https://github.com/sonic-net/sonic-buildimage/pull/28115) · [Management validation](https://github.com/sonic-net/sonic-mgmt/pull/29757)

The completed removal image, new conversion integrations, warm/fast image changes and loaded resource measurements remain unvalidated. The author must attach those results before asking to merge the removal implementation.

## 14. Open items

- Record any compatibility or feature gap raised during review, with its affected deployment, owner and required validation.
- Establish whether an external DHCP server deployment cannot migrate reservations or policy from `hostname:alias` and the ISC remote ID. Record the server/version, exact matching rule and failing exchange. If compatibility is needed, define a configurable native format and a reliable reply-to-VLAN lookup for shared loopback, overlapping VRF addresses and trunk/PortChannel cases before implementing it. A format toggle alone is insufficient; retain the native three-part default and test bundled-server behavior separately.
- Identify the exact previous-release image for the upgrade/downgrade matrix and the physical dual-ToR, EVPN/VRF and SmartSwitch testbeds used for removal acceptance.
- Decide when to retire the deprecated compatibility field after previous-release downgrade no longer requires it.

The author is open to a transition period if known compatibility or feature gaps prevent a deployment from moving to SONiC native relay. During that period, change the default to `dhcp4relay`, retain the ISC opt-out while addressing the gaps as soon as possible, and complete removal within at most one release cycle. Agree on a named removal release when adopting the transition and remove ISC sooner if fixes and validation are complete.

Changing the default reduces ISC usage while retaining the security and maintenance obligations of shipping it. Any agreed transition needs ownership of ISC security fixes until removal and must account for the support lifetime of the release carrying the fallback.

The existing default-change and fixture PRs remain open for this option. If a transition is agreed, merge the fixture PR first so buildimage CI picks it up from `sonic-mgmt` `master`, then prioritize the gap fixes and removal validation. [Default change](https://github.com/sonic-net/sonic-buildimage/pull/28115) · [Companion fixtures](https://github.com/sonic-net/sonic-mgmt/pull/29757)
