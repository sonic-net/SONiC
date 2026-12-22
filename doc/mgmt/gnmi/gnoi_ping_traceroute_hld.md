# gNOI HLD for System Ping and Traceroute APIs #

# High Level Design Document

#### Rev 0.1

## Table of Contents
- [Table of Contents](#table-of-contents)
- [Revision](#revision)
- [Scope](#scope)
- [Definitions/Abbreviations](#definitionsabbreviations)
- [Overview](#overview)
- [Requirements](#requirements)
- [Architecture Design](#architecture-design)
- [High-Level Design](#high-level-design)
  - [Running the tools on the host](#running-the-tools-on-the-host)
  - [Request validation](#request-validation)
  - [System.Ping](#systemping)
  - [System.Traceroute](#systemtraceroute)
  - [Network instances](#network-instances)
  - [Errors](#errors)
  - [Authorization](#authorization)
- [SAI API](#sai-api)
- [Configuration and management](#configuration-and-management)
- [Warmboot and Fastboot Design Impact](#warmboot-and-fastboot-design-impact)
- [Restrictions/Limitations](#restrictionslimitations)
- [Testing Requirements/Design](#testing-requirementsdesign)
- [Open/Action items - if any](#openaction-items---if-any)
- [References](#references)

### Revision

| Rev  | Rev Date   | Author(s)          | Change Description |
|------|------------|--------------------|--------------------|
| v0.1 | 12/03/2026 | Wu Miao (Nokia)    | Initial version |

## Scope

This document describes the high level design of the gNOI `System.Ping` and `System.Traceroute` RPCs in the SONiC gNMI server ([sonic-gnmi](https://github.com/sonic-net/sonic-gnmi)). The underlying gNMI server design is described in the [gNMI server interface design](SONiC_GNMI_Server_Interface_Design.md). The other gNOI System RPCs are covered in the [gNOI System HLD](gnoi_system_hld.md), which is limited to Reboot, RebootStatus and CancelReboot.

The RPCs covered in this doc are: Ping, Traceroute.

Implementation:
- sonic-gnmi: [#902](https://github.com/sonic-net/sonic-gnmi/pull/902) (Ping), [#914](https://github.com/sonic-net/sonic-gnmi/pull/914) (Traceroute)
- sonic-mgmt tests: [#29515](https://github.com/sonic-net/sonic-mgmt/pull/29515) (Ping), [#29516](https://github.com/sonic-net/sonic-mgmt/pull/29516) (Traceroute)

## Definitions/Abbreviations

- [gNOI](https://github.com/openconfig/gnoi) : gRPC Network Operations Interface
- VRF : Virtual Routing and Forwarding
- RTT : round-trip time
- iputils : the Linux package that provides `ping`
- `traceroute` : the Linux `traceroute` tool installed on the SONiC host

## Overview

gNOI [system.proto](https://github.com/openconfig/gnoi/blob/main/system/system.proto) defines two network diagnostic RPCs. Both are server-streaming: the client sends one request and the target streams results while the tool runs.

```
service System {
  // Ping executes the ping command on the target and streams back
  // the results.  Some targets may not stream any results until all
  // results are in.  If a packet count is not explicitly provided,
  // 5 is used.
  rpc Ping(PingRequest) returns (stream PingResponse) {}

  // Traceroute executes the traceroute command on the target and streams back
  // the results.  Some targets may not stream any results until all
  // results are in.  If a hop count is not explicitly provided,
  // 30 is used.
  rpc Traceroute(TracerouteRequest) returns (stream TracerouteResponse) {}
  ...
}
```

Until now sonic-gnmi answered both RPCs with `Unimplemented`. They let a gNOI client check reachability from the switch, including from inside a VRF, without CLI access.

## Requirements

- Implement `System.Ping` and `System.Traceroute` as defined in system.proto, for IPv4 and IPv6 destinations, in the default network instance and in a VRF.
- Stream results as the tool produces them: one `PingResponse` per reply, then a summary; one `TracerouteResponse` summary, then one per probe.
- Stop the tool when the client cancels the RPC or the RPC deadline expires.
- Never let a request value be interpreted as an option or a shell command by the tool.
- Refuse requests that would flood the network.
- Report invalid requests with `INVALID_ARGUMENT`.
- No new CONFIG_DB, STATE_DB or YANG; no new host service.

## Architecture Design

This feature does not change the SONiC architecture. The RPC handlers live in the gNMI server, in `pkg/gnoi/system`. They run the host's `ping` and `traceroute` with `nsenter`, through the existing `pkg/exec` package that the gNOI `OS.Verify` and `System.SetPackage` handlers already use for `sonic-installer`.

```
gNOI client
    |  System.Ping / System.Traceroute (gRPC, TLS)
    v
+---------------------- gnmi container -----------------------+
|  gnmi_server: authenticate (gnoi, write access)              |
|  pkg/gnoi/system: validate request -> build argv             |
|  pkg/exec.RunHostCommandStream: nsenter -> read output lines |
|  pkg/gnoi/system: parse each line -> stream.Send(response)   |
+--------------------------------------------------------------+
    |  nsenter --target 1 --mount --uts --ipc --net --cgroup
    v
host: [ip vrf exec <vrf>] ping|traceroute <options> <destination>
```

D-Bus and sonic-host-services are not used, for these reasons:
- The results must be streamed line by line while the tool runs. A host-service D-Bus call returns one reply when the command ends.
- A ping can run for a long time (`count` -1 runs until cancelled). host-services handles D-Bus calls one at a time, so a running ping would block other requests.
- Cancelling the RPC must stop the tool. With `nsenter` the tool is a child of the gNMI server and is killed with the RPC context.

## High-Level Design

### Running the tools on the host

`pkg/exec` gets a new function next to the existing `RunHostCommand`:

```go
// RunHostCommandStream runs a command on the host like RunHostCommand, but
// passes each line of its combined stdout and stderr to onLine as soon as it
// is printed. The command runs until it exits or ctx is done. If onLine
// returns an error, the command is killed and that error is returned.
// Otherwise the command's exit code is returned.
func RunHostCommandStream(ctx context.Context, command string, args []string,
    opts *RunHostCommandOptions, onLine func(string) error) (int, error)
```

- The command is started as an argv list, never through a shell.
- The handlers enter the host's mount, uts, ipc, net and cgroup namespaces:
  - net, so that the tool uses the host's interfaces, routes and VRFs;
  - mount, so that the host's `ping`, `traceroute` and `ip` binaries are used;
  - cgroup, because `ip vrf exec` attaches the process to a VRF cgroup, which fails from the container's own cgroup namespace.
- The pid namespace is not entered. Without it `nsenter` execs the tool instead of forking it, and `ip vrf exec` also execs the tool, so cancelling the RPC context kills the tool itself and closes its output.
- The RPC stream context is passed in. When the client cancels or the deadline expires, the tool is killed and the RPC ends with `CANCELLED` or `DEADLINE_EXCEEDED`.
- If sending a response fails, for example because the client went away, the tool is killed.

### Request validation

All validation is done before the tool is started. A request that fails it is answered with `INVALID_ARGUMENT` and nothing is run.

| Field | Rule |
|-------|------|
| `destination` | Required. At most 255 characters of `A-Z a-z 0-9 _ . : % -`, not starting with `-`. This covers host names and IPv4/IPv6 addresses with an optional `%zone`, and keeps the value from being read as an option. |
| `source` | Same rule as `destination`. |
| `network_instance` | Empty, `default` or `DEFAULT` for the default instance. Otherwise a Linux interface name: 1-15 characters of `A-Z a-z 0-9 _ . -`, not starting with `-`. |
| `l3protocol` | `UNSPECIFIED`, `IPV4` or `IPV6`. |
| `l4protocol` (Traceroute) | `ICMP`, `TCP` or `UDP`. |

The values are passed to the tool as separate argv entries, so a shell never sees them.

`interval` and `wait` are in nanoseconds in the proto, and are passed to the tools in seconds.

### System.Ping

#### Request mapping

| PingRequest field | ping option | Notes |
|-------------------|-------------|-------|
| (always) | `-n` | PingResponse has no name field, so replies are reported by address. |
| `l3protocol` IPV4 / IPV6 | `-4` / `-6` | Not set: ping chooses by the destination. |
| `count` 0 | `-c 5` | The proto default. |
| `count` > 0 | `-c <count>` | |
| `count` -1 | (none) | Ping until the client cancels the RPC. |
| `count` < -1 | rejected | |
| `interval` 0 | (none) | ping's default of 1 s. |
| `interval` -1 | `-f` | Flood ping. Requires a `count`, so an endless flood is refused. |
| other `interval` | `-i <seconds>` | Must be at least 10 ms, to keep a client from flooding the network. |
| `wait` | `-W <seconds>` | Time to wait for each reply. Negative values are rejected. |
| `size` | `-s <bytes>` | 0-65507. |
| `do_not_fragment` | `-M do` | |
| `source` | `-I <source>` | |
| `network_instance` | `ip vrf exec <vrf>` | See [Network instances](#network-instances). |
| `destination` | last argument | |

#### Responses

ping's output is parsed line by line:
- Each reply line (`64 bytes from <addr>: icmp_seq=1 ttl=64 time=0.42 ms`) is sent at once as a `PingResponse` with `source`, `bytes`, `sequence`, `ttl` and `time`.
- The statistics at the end are sent as the last `PingResponse`, with `sent`, `received`, `time` (the total time) and `min_time`, `avg_time`, `max_time`, `std_dev`.
- Times are converted from milliseconds to nanoseconds.

A flood ping prints no reply lines, so only the summary is sent. A destination that does not answer also gets only the summary, with `received` 0. ping exits with 1 in that case, which is still a valid result.

### System.Traceroute

#### Request mapping

| TracerouteRequest field | traceroute option | Notes |
|-------------------------|-------------------|-------|
| `do_not_resolve` | `-n` | |
| `l3protocol` IPV4 / IPV6 | `-4` / `-6` | |
| `l4protocol` ICMP / TCP / UDP | `-I` / `-T` / (none) | ICMP is the proto default, so a request without `l4protocol` probes with ICMP. UDP is traceroute's own default. |
| `max_ttl` 0 | `-m 30` | The proto default. |
| `max_ttl` 1-255 | `-m <max_ttl>` | |
| `max_ttl` -1 | `-m 255` | traceroute does not go beyond 255 hops. |
| `initial_ttl` | `-f <initial_ttl>` | Must not be above max_ttl. |
| `wait` | `-w <seconds>` | Negative values are rejected. |
| `do_not_fragment` | `-F` | |
| `source` | `-s <source>` | |
| `network_instance` | `ip vrf exec <vrf>` | See [Network instances](#network-instances). |
| `do_not_lookup_asn` | (none) | AS path lookups (`-A`) query whois servers on the Internet, so they are never done. `as_path` is always empty. |
| `destination` | last argument | |

#### Responses

traceroute's output is parsed line by line:
- The header (`traceroute to <name> (<addr>), 30 hops max, 60 byte packets`) is sent as the first `TracerouteResponse`, with `destination_name`, `destination_address`, `hops` and `packet_size`.
- Each hop line is split into its probes. Each probe is sent as a `TracerouteResponse` with `hop`, `address`, `name` (unless `do_not_resolve`) and `rtt` in nanoseconds. traceroute prints a probe's address only when it differs from the previous probe's, so the parser carries it over.
- A probe that timed out (`*`) is sent with `state` NONE and no address.
- The `!X` markers that traceroute prints after a probe set its `state`: `!H` HOST_UNREACHABLE, `!N` NETWORK_UNREACHABLE, `!P` PROTOCOL_UNREACHABLE, `!S` SOURCE_ROUTE_FAILED, `!X` PROHIBITED, `!V` PRECEDENCE_VIOLATION, `!C` PRECEDENCE_CUTOFF, `!F` FRAGMENTATION_NEEDED, `!<n>` ICMP with `icmp_code` n.

### Network instances

`network_instance` is the name of a Linux VRF device on the host, such as a SONiC data VRF (`Vrf_red`) or the management VRF (`mgmt`). The tool is run as `ip vrf exec <vrf> ping|traceroute ...`, so its sockets are bound to the VRF. `source` and `destination` are resolved and routed in that VRF.

### Errors

| Condition | gRPC status |
|-----------|-------------|
| Request fails validation | `INVALID_ARGUMENT` |
| The tool exits with 2: bad arguments or an unresolvable destination | `INVALID_ARGUMENT`, with the tool's message |
| `network_instance` is not a VRF on the host (`ip vrf exec` prints "Invalid VRF name") | `INVALID_ARGUMENT` |
| Ping: no statistics were printed; Traceroute: no header was printed | `INTERNAL`, with the tool's message |
| The tool could not be started | `INTERNAL` |
| The client cancelled, or the deadline expired | `CANCELLED` / `DEADLINE_EXCEEDED` |
| Sending a response failed | the error from `Send` |

A ping that gets no replies, or a traceroute that does not reach its destination, is not an error: the client gets the results that were printed.

### Authorization

Both RPCs call the gNMI server's `authenticate` with target `gnoi` and write access, like the other gNOI System RPCs. A client therefore needs the same role as for `System.Reboot`.

## SAI API

No change in SAI API.

## Configuration and management

No new CONFIG_DB, STATE_DB or YANG. No new CLI. No new gNMI server flags.

The RPCs need `ping` (iputils), `traceroute` and `ip` (iproute2) on the host, which the SONiC host image already includes.

## Warmboot and Fastboot Design Impact

No effect on warm/fast boot.

## Restrictions/Limitations

- `as_path` is never filled in and `do_not_lookup_asn` has no effect; see [System.Traceroute](#systemtraceroute).
- A flood ping (`interval` -1) only returns the summary.
- `network_instance` selects a VRF in the host network namespace. The per-ASIC network namespaces of a multi-ASIC system are not selectable.
- The responses are built from the text output of iputils `ping` and `traceroute`. A change in their output format needs a change in the parsers. The parsers are covered by unit tests with captured output.
- The server does not limit the number of concurrent Ping or Traceroute RPCs, or the duration of a `count` -1 ping. The client decides when to stop, and the RPC deadline applies.

## Testing Requirements/Design

### Manual Tests

The upstream `gnoi_client` has no Ping or Traceroute commands. [gnoic](https://gnoic.kmrd.dev/) can be used:

```
gnoic -a <switch>:<port> --tls-ca <ca> --tls-cert <cert> --tls-key <key> system ping --destination <addr> --count 3
gnoic -a <switch>:<port> --tls-ca <ca> --tls-cert <cert> --tls-key <key> system ping --destination <addr> --ns <vrf>
gnoic -a <switch>:<port> --tls-ca <ca> --tls-cert <cert> --tls-key <key> system traceroute --destination <addr> --max-ttl 5
```

### Automated Tests

#### Unit Tests

`pkg/gnoi/system/netdiag_test.go`, with the host command replaced by captured ping and traceroute output:
- Validation: `TestValidateHostArg`, `TestHostVrf`, `TestHandlePingUnknownVrf`, `TestHandleTracerouteUnknownVrf`
- Ping command line: `TestPingCommand` (defaults, all options in a VRF, flood ping, count -1), `TestPingCommandRejects`
- Ping streaming: `TestHandlePing`, `TestHandlePingIPv6`, `TestHandlePingNoReplies`, `TestHandlePingFlood`, `TestHandlePingUnknownHost`, `TestHandlePingInvalidRequest`, `TestHandlePingSendError`, `TestHandlePingCancelled`, `TestHandlePingStartFailure`
- Traceroute command line: `TestTracerouteCommand` (defaults, all options in a VRF, UDP with max_ttl -1), `TestTracerouteCommandRejects`
- Traceroute parsing and streaming: `TestTracerouteParseHops`, `TestHandleTraceroute`, `TestHandleTracerouteUnknownHost`, `TestHandleTracerouteInvalidRequest`, `TestHandleTracerouteExitAfterHops`, `TestHandleTracerouteSendError`, `TestHandleTracerouteCancelled`, `TestHandleTracerouteStartFailure`

`pkg/exec/command_test.go` covers `RunHostCommandStream`.

#### System Tests (sonic-mgmt)

`tests/gnmi/test_gnoi_ping.py` and `tests/gnmi/test_gnoi_traceroute.py`, using the `gnmi_tls` fixture and the shared `PtfGnoi` client like the other gNOI tests. A VRF with a loopback address that is reachable only inside the VRF is configured for the VRF cases. The tests are skipped on images that do not implement the RPCs.

- Ping the PTF management address: one reply per packet, then a summary with the sent and received counts and consistent RTTs.
- Ping an address that never answers: only the summary, with nothing received.
- Ping the VRF loopback with `network_instance` set.
- Ping requests that cannot run are rejected with `INVALID_ARGUMENT`: no destination, an option (`-f`) as destination, an unresolvable name, an interval below 10 ms, a negative count, a size above 65507, an invalid network instance.
- Traceroute to the PTF management address with ICMP and with UDP probes: the summary reports the destination and the hop limit, and the last hop is answered by the PTF host.
- Traceroute to the VRF loopback with `network_instance` set.
- Traceroute requests that cannot run are rejected with `INVALID_ARGUMENT`: no destination, an option as destination, max_ttl 256, initial_ttl above max_ttl, a negative wait, an invalid network instance.

## Open/Action items - if any

- Whether the server should limit concurrent Ping/Traceroute RPCs, or cap the duration of a `count` -1 ping.
- Ping and Traceroute commands in the upstream `gnoi_client`.

## References

- [gNOI system.proto](https://github.com/openconfig/gnoi/blob/main/system/system.proto)
- [gNMI server interface design](SONiC_GNMI_Server_Interface_Design.md)
- [gNOI System HLD](gnoi_system_hld.md)
- [gNOI OS HLD](gnoi_os_hld.md)
- Implementation: [sonic-gnmi#902](https://github.com/sonic-net/sonic-gnmi/pull/902), [sonic-gnmi#914](https://github.com/sonic-net/sonic-gnmi/pull/914)
- Tests: [sonic-mgmt#29515](https://github.com/sonic-net/sonic-mgmt/pull/29515), [sonic-mgmt#29516](https://github.com/sonic-net/sonic-mgmt/pull/29516)
