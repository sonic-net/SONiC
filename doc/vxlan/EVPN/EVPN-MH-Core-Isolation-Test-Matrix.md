# Test coverage matrix: EVPN MH core isolation

Status of every row: **proposed, not executed.** No test below has been written or run against this design.
Topology: HLD §4.1 (spine1/spine2, leaf1/leaf2 sharing ES 03:00:00:5e:00:53:01:00:00:01 on PortChannel1, leaf3 remote, host1/host2, VLAN 100, L2VNI 1000).

Legend for "Where":
- **FRR topotest**: extend `tests/topotests/bgp_evpn_mh/` (it already builds an MH topology with uplink tracking and protodown checks). Checks stop at zebra and the kernel.
- **frrcfgd unit**: `src/sonic-frr-mgmt-framework/tests/test_config.py` style, CONFIG_DB → vtysh command.
- **YANG**: `src/sonic-yang-models/tests/yang_model_tests/`.
- **sonic-mgmt**: data-plane test on a dual-homed testbed. Needs open items O-1 (kernel protodown → ASIC) and O-15 (teamd members) settled first.

| # | Scenario | Setup → action | Expected result | Traffic | Where | Req | Status |
|---|---|---|---|---|---|---|---|
| T1 | All tracked down, links up | FABRIC tracked; shut l2vpn evpn on both spines toward leaf1 | `core-track-down` at once in leaf1 `show evpn`; kernel protodown on PortChannel1's members with zebra's bit | Control | FRR topotest | R2 | Proposed |
| T2 | Recovery | From T1, restore one session | `core-track-down` clears; `startup-delay` set; protodown stays until timer end, then clears | Control | FRR topotest | R3 | Proposed |
| T3 | Untracked session stays up | Add untracked l2vpn evpn session (server VTEP role); drop FABRIC sessions | Held at once | Control | FRR topotest | R1, R2 | Proposed |
| T4 | Nothing tracked | No `evpn-mh-core-track`; drop all sessions | Never `core-track-down`; `core-track-cfg-cnt: 0` | Control | FRR topotest | R4 | Proposed |
| T5 | Foreign reason bit, both directions | (a) Set another agent's kernel reason bit on a member, then trigger T1. (b) From T1, clear the other bit while the core reason is still set | (a) zebra adds its bit, the port stays down, zebra shows `external`. (b) The port stays down while zebra's bit is set. Check `ip -d link` protodown and reasons at each step | Control | FRR topotest | R5 | Proposed |
| T6 | bgpd restart, GR off | Kill bgpd on leaf1 | `core-track-down` set at once | Control | FRR topotest | R2 | Proposed |
| T7 | bgpd restart, GR on | Same with GR enabled | State unchanged until the new bgpd reports | Control | FRR topotest | R2 | Proposed |
| T8 | Uplinks and sessions together | Shut both uplinks; restore uplinks first, then sessions; repeat in reverse order | Held until both clear and the last start-up delay ends | Control | FRR topotest | R5 | Proposed |
| T9 | Show and JSON | Check counts in each state | `core-track-cfg-cnt`, `core-track-up-cnt` shown; JSON keys present | Control | FRR topotest | R6 | Proposed |
| T10 | Config rendering | Set/unset `evpn_mh_core_track` on peer group and neighbor | Correct command and `no` form, live and boot template | Config | frrcfgd unit | R7 | Proposed |
| T11 | Peer-group follow-up | Member added after group flag; group flag removed later | Depends on O-4 outcome | Config | frrcfgd unit | R7 | Proposed, blocked on O-4 |
| T12 | YANG | `evpn_mh_core_track` true/false; non-boolean value | Accept true/false; reject other values | Config | YANG | R7 | Proposed |
| T13 | Bridged failover | host1 ↔ host2 stream; T1 trigger on leaf1 | Traffic moves to leaf2; loss bounded and reported, not asserted against a fixed number | Bridged | sonic-mgmt | R2 | Proposed, needs O-1 and O-15 |
| T14 | IRB failover | host1 VLAN 100 → VLAN 200 host on leaf3, L3VNI 5000 | Same as T13 | IRB | sonic-mgmt | R2 | Proposed, needs O-1 and O-15 |
| T15 | Anycast gateway | host1 → 203.0.113.1 gateway (ARP + routed) | Same as T13; ARP to gateway answered by leaf2 | Anycast GW | sonic-mgmt | R2 | Proposed, needs O-1 and O-15 |
| T16 | Recovery data path | From T13–T15, restore a session | Traffic returns to leaf1 only after start-up delay | All three | sonic-mgmt | R3 | Proposed, needs O-1 and O-15 |
| T17 | Both PEs isolated | Drop tracked sessions on leaf1 and leaf2 | Both hold; host1 isolated (documents §12) | Bridged | sonic-mgmt | §12 | Proposed, needs O-1 and O-15 |
| T18 | Whole bgp container stop | `systemctl stop bgp` on leaf1 | Documents the restriction: record port state, no protection claimed | Bridged | sonic-mgmt | §12 | Proposed |
| T19 | Warm reboot | Warm reboot leaf1 with and without the trigger | Records ES port state over time (O-9) | Bridged | sonic-mgmt | §10 | Proposed, measurement |
| T20 | Flap during recovery | Session flaps 3× during start-up delay | Hold stays; each recovery re-arms the timer; no early release | Control | FRR topotest | R3 | Proposed |
| T21 | Shared spine pair fails | Every leaf tracks spine1 and spine2 only; both spines stop EVPN | Every leaf shows `core-track-down` and protodown on every local ES bond; release follows the start-up delay after the spines return | Control | FRR topotest | Section 12 | Proposed |
| T22 | GR on, restart time ends with no report | GR on; kill bgpd on leaf1; keep the new bgpd from reporting until the restart time ends | Record what zebra does | Control | FRR topotest | R2, O-7 | Proposed. Outcome depends on O-7 |
| T23 | New ES while held | From T1, configure a second ES on leaf1 | The members of its PortChannel show `core-track-down` in the per-interface protodown reasons | Control | FRR topotest | R2 | Proposed |
| T24 | Group sets flag, member runs `no` | Peer group has `evpn-mh-core-track`; run the `no` form on one member | The member stays tracked (records today's inheritance) | Config | FRR topotest | R1, O-4 | Proposed |
| T25 | Flag removed from last tracked neighbor while held | From T1, remove the flag from the last tracked neighbor | Record whether the hold clears at once | Control | FRR topotest | R4, O-5 | Proposed. Outcome depends on O-5 |
| T26 | Local shutdown of every tracked neighbor | `neighbor shutdown` on every tracked neighbor | Record whether the ES ports are held | Control | FRR topotest | R2, O-5 | Proposed. Outcome depends on O-5 |
| T27 | Recovery order | From T1, restore one session; sample the reasons | `startupDelay` is set before `coreTrackDown` clears; no sample shows an empty reason set | Control | FRR topotest | R3 | Proposed |
| T28 | Start-up delay 0 | `evpn mh startup-delay 0`; T1 then restore a session | Release is immediate | Control | FRR topotest | R3 | Proposed |
| T29 | Team member reaches ASIC as down | T1 trigger on leaf1 with a team PortChannel | The held member is down in the ASIC | Bridged | sonic-mgmt | R2, O-1, O-15 | Proposed. Blocked on O-1 and O-15 |

Existing upstream tests (FRR master d32bd89):

| Test | Kind | What it checks | Gap |
|---|---|---|---|
| `bgp_evpn_mh/test_evpn_mh.py::test_evpn_uplink_tracking` | Existing | Global `protodownReasons` in `show evpn json` | No per-interface reason, no recovery order |
| `bgp_evpn_mh_v4_v6_num` copy of the same test | Existing | Same | Same |
| `zebra_rib/test_zebra_rib.py::test_protodown` | Existing | sharp reason only | No EVPN reason |

Control-plane tests check the per-interface `protodownReason` in `show interface json` and `ip -d link`, not only the global list.

Coverage by requirement:

| Req | Tests |
|---|---|
| R1 | T3, T24 |
| R2 | T1, T3, T6, T7, T13–T15, T22, T23, T26, T29 |
| R3 | T2, T16, T20, T27, T28 |
| R4 | T4, T25 |
| R5 | T5, T8 |
| R6 | T9 |
| R7 | T10–T12 |
| R8 | No SAI test needed; T13–T17 run on any platform that resolves O-1 |

Executed tests: **none.**
