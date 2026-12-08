# SONiC reboot types

SONiC provides several reboot paths for different upgrade and traffic-continuity goals. Command availability, platform support, and prerequisites vary by SONiC release and switch platform. Check the command help and the platform-specific release notes before using a disruptive reboot on a production system.

| Command / path | Purpose and behavior | Important requirements and references |
| --- | --- | --- |
| `reboot` (standard or cold reboot) | Performs the ordinary system reboot path and shuts down `syncd` in cold mode. It does not use fast- or warm-boot forwarding-state preservation. | Use when a full cold start is required or when the optimized paths are unsupported. The kernel boot type used by the warm/fast reboot infrastructure is `cold`; see [system warm boot](../warm-reboot/system-warmboot.md). |
| `soft-reboot` | Uses the `kexec` reboot path and stops SONiC services without a full platform power cycle. It stops `pmon` and, where the platform script performs this step, shuts down `syncd` in cold mode. Its internal boot type is `soft`. | Support and exact behavior depend on the release and platform. Review the current `soft-reboot` script and platform plugin before using it. |
| `fast-reboot` | Restarts into a SONiC image while preserving selected forwarding and neighbor state to shorten the outage. The fast-reboot HLD targets data-plane disruption below 30 seconds and control-plane disruption below 90 seconds. | Requires platform, SAI/SDK, and configuration support, plus the prechecks performed by the script (for example disk space, database state, and neighbor/LAG handling). See [Fast-reboot flow improvements](../fast-reboot/Fast-reboot_Flow_Improvements_HLD.md). |
| `warm-reboot` | Restarts or upgrades SONiC with warm-start state recovery and reconciliation. Its goal is to avoid impacting the data plane. | Requires warm-boot support in the platform, SAI/SDK, `syncd`, and relevant applications. Warm reboot is not a downgrade mechanism; see [SONiC warm reboot](../warm-reboot/SONiC_Warmboot.md) and the [requirements on `syncd`](../warm-reboot/SONiC_Warmboot.md#requirements-on-syncd). |
| `express-reboot` | An optimized fast-reboot variant that avoids reinitializing external PHYs and delays NPU initialization until configuration updates have been received. It targets sub-second data-plane interruption. | Platform-specific and documented for Cisco 8000; see [Cisco 8000 express reboot](../express-reboot/Cisco_8000_Express_Reboot_HLD.md). |

## Before rebooting

1. Confirm that the target image is installed and that the selected reboot type is supported by the platform, ASIC/SDK, and release.
2. Save and verify the intended configuration. Review disk space, database consistency, and any platform-specific prechecks.
3. For fast, warm, and express reboot, read the detailed design and validation guidance linked above. Do not assume that every application or extension supports warm start.
4. Use the console or another out-of-band management path where available, and plan for the possibility that an optimized reboot falls back to a cold start.
5. After the system returns, verify interfaces, neighbors, routes, services, and the reboot cause. See [reboot cause telemetry](../system-telemetry/reboot-cause.md).

The current `reboot` command also supports blocking and verbose operation (`-b` and `-v`). Smart-switch DPU/pre-shutdown options (`-d` and `-p`) are valid only on the supported roles described by the command help. Blocking-mode behavior is documented in [Reboot blocking mode](./Reboot_BlockingMode_HLD.md).

## Detailed design documents

- [SONiC warm reboot](../warm-reboot/SONiC_Warmboot.md)
- [Warmboot manager HLD](../warm-reboot/Warmboot_Manager_HLD.md)
- [Multi-ASIC warm reboot](../warm-reboot/Multi_ASIC_warm_reboot.md)
- [Fast-reboot flow improvements](../fast-reboot/Fast-reboot_Flow_Improvements_HLD.md)
- [Cisco 8000 express reboot](../express-reboot/Cisco_8000_Express_Reboot_HLD.md)
- [Reboot blocking mode](./Reboot_BlockingMode_HLD.md)
- [Reboot cause telemetry](../system-telemetry/reboot-cause.md)
