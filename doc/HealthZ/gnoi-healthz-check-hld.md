# gNOI Healthz.Check High Level Design #

## Table of Contents
- [Revision](#revision)
- [Scope](#scope)
- [Definitions/Abbreviations](#definitionsabbreviations)
- [Overview](#overview)
- [Requirements](#requirements)
- [Architecture Design](#architecture-design)
- [High-Level Design](#high-level-design)
  - [Healthz.Check](#healthzcheck)
  - [Collectors](#collectors)
  - [Healthz.Artifact](#healthzartifact)
  - [Healthz.Acknowledge](#healthzacknowledge)
  - [Host service interface](#host-service-interface)
  - [Resource usage](#resource-usage)
  - [Deviations from the gNOI Healthz specification](#deviations-from-the-gnoi-healthz-specification)
- [SAI API](#sai-api)
- [Configuration and management](#configuration-and-management)
- [Warmboot and Fastboot Design Impact](#warmboot-and-fastboot-design-impact)
- [Testing Requirements/Design](#testing-requirementsdesign)
- [References](#references)

## Revision

| Rev  | Rev Date   | Author(s)        | Change Description |
|------|------------|------------------|--------------------|
| v0.1 | 12/04/2026 | Manasa Mananjaya | Initial version    |

## Scope

This document describes the `Healthz.Check` RPC of the gNOI Healthz service in the SONiC gNMI server. It covers the chassis component, whose OpenConfig name is `chassis 1`. A Check collects system-wide diagnostic data and makes it available through the existing `Healthz.Artifact` and `Healthz.Acknowledge` RPCs.

The reference implementation collects the host techsupport and two ASIC dumps that a platform provides. The flow (Check, background collection, Artifact, Acknowledge) is platform independent, and the collectors are the platform-specific part. A platform can supply its own collectors. See [Collectors](#collectors).

The Healthz service, its `Get`, `Artifact` and `Acknowledge` RPCs, and the path from the gNMI server to the host service over D-Bus are described in the [gNOI HLD for Healthz API](../mgmt/gnmi/gnoi_healthz_hld.md). That document lists `Check` as not supported. This document adds it.

Out of scope: `Healthz.Get` and `Healthz.List` (unchanged), components other than the chassis, Healthz telemetry (`healthz/state/status`, `last-unhealthy`, `unhealthy-count`), and event-based Check.

## Definitions/Abbreviations

| Term            | Meaning |
|-----------------|---------|
| [gNOI](https://github.com/openconfig/gnoi) | gRPC Network Operations Interface |
| Collector       | A program that the host service runs to produce one archive of a Check |
| Artifact        | One file that a Check produces and a controller can fetch |
| Job             | One run of the collectors started by one Check |
| Host service    | The SONiC host process that serves container requests over D-Bus |
| Controller      | The system that sends the Healthz RPCs |

## Overview

`Healthz.Check` asks the switch to collect diagnostic data for a component and returns the ids of the files that the collection will produce. The files are fetched later with `Healthz.Artifact` and deleted with `Healthz.Acknowledge`.

A Check on `chassis 1` produces up to three archives:

| Archive            | Contents                                            | Collected by                  |
|--------------------|-----------------------------------------------------|-------------------------------|
| `techsupport`      | The host techsupport                                | `generate_dump`               |
| `asic_techsupport` | The techsupport of the forwarding ASIC              | A platform tool for the ASIC  |
| `asic_dump`        | A full dump of the ASIC software and hardware state | A platform tool for the ASIC  |

The last two collectors are provided by the platform. A platform without them gets the techsupport archive only.

This data is system-wide and does not belong to a single ASIC, so Check is addressed to the chassis component. The component name is published by the OpenConfig platform model; a controller can read it with a gNMI Get on `/components/component` and select the component of type `CHASSIS`.

Each collection can take minutes and an archive can be large. Check therefore returns as soon as the job has started, and the archives are produced in the background:

1. The controller calls `Check` on `/components/component[name=chassis 1]`. The gNMI server asks the host service to start the job and returns the three archive ids.
2. The host service runs the three collectors one after another and publishes each result under `/tmp/dump`.
3. The controller calls `Healthz.Artifact` with an archive id. The server answers `Unavailable` until that archive is complete, then streams it.
4. The controller calls `Healthz.Acknowledge` with the archive id. The host service deletes that archive.

The archive id is the path of the file under `/tmp/dump`. No new daemon, database table, or configuration file is added.

Check is on demand. Healthz telemetry is not supported on this platform, so the device does not tell a controller when to collect. The controller decides when to call Check, for example on its own schedule or on an operator request.

## Requirements

- `Check` on `chassis 1` starts a collection and returns within seconds. It does not wait for the archives.
- One Check yields up to three archives, each with its own id. A collector whose program is not installed is left out.
- `Artifact` for a Check archive returns `Unavailable` while the archive is not ready, `FailedPrecondition` if its collection failed, `NotFound` if it does not exist, and streams the file when it is ready.
- `Acknowledge` deletes only the named archive. It returns `FailedPrecondition` while that archive is still being collected.
- Every other component name returns `NotFound`.
- A non-empty `event_id` returns `Unimplemented` with the message "Event id based Check calls are not supported".
- A failure of one collector does not stop the next one. The failure is reported for that archive only.
- A second Check while a job is running returns the running job.

## Architecture Design

Check uses the Healthz path that already exists. The Healthz server runs in the gNMI container and does not run the dump programs itself. It calls the `debug_info` module of the host service over D-Bus, the same path used by `Get`, `Artifact` and `Acknowledge`.

![Healthz Check architecture](images/healthz-check-flow.png)

```mermaid
flowchart LR
  C[Controller] -->|"Check / Artifact / Acknowledge"| G["gNMI container: Healthz server"]
  G -->|"D-Bus: start_check, check_status, check_ack"| H["Host service: debug_info"]
  H --> D["diag_collect: one job at a time"]
  D -->|"runs one after another"| X["Collectors: techsupport, ASIC techsupport, ASIC dump"]
  X -->|"write"| V["/var/dump: raw collector output"]
  V -->|"copy"| T["/tmp/dump: archive id is the file path"]
  T -.->|"read-only mount /mnt/host/tmp/dump"| G
```

The host service runs the collectors because they need the host filesystem and, for the ASIC collectors, access to the switch software stack. A worker thread in the host module `diag_collect` runs them one after another. They write under `/var/dump`, as they do from the CLI. The host then copies each result to `/tmp/dump/<host>_<timestamp>_<kind>.tar.gz`. The copy is written to a temporary name and renamed when complete, so a reader never opens a partial archive.

The gNMI container already sees `/tmp` through the existing `/tmp:/mnt/host/tmp:rw` mount. This design adds a second, read-only bind mount of `/tmp/dump` at `/mnt/host/tmp/dump`. `Artifact` reads archives through that mount. Because it is read-only, the container cannot delete or modify an archive. Only the host service deletes archives, when `Acknowledge` asks it to over D-Bus.

## High-Level Design

### Healthz.Check

The path must be exactly `/components/component[name=<name>]`.

- A nil path, or a path of another form, returns `InvalidArgument`.
- A non-empty `event_id` returns `Unimplemented`. The host service is not called.
- A name other than `chassis 1` returns `NotFound`. The message names `chassis 1` as the only component Check is available for. The host service is not called.
- `chassis 1` starts a job on the host service, and the server returns a `CheckResponse` immediately. The gNMI server sends the host service the key `chassis`, because the host service does not accept a space in a name.

Handler steps:

1. Validate the path, reject a non-empty `event_id`, and reject every name other than `chassis 1`.
2. Call `start_check` on the host service with the key `chassis`.
3. The host service reserves one id per archive, checks the free space in `/tmp/dump`, starts a worker thread, and returns the job. A job that is already running is returned as it is.
4. Validate the reply of the host service. An invalid reply is answered with `Internal`.
5. Return the `CheckResponse`. Collection continues in the background.

The `CheckResponse`:

- `Status.Id` is the job id.
- `Status.Status` is `STATUS_UNSPECIFIED`. Check collects data and gives no health verdict.
- `Status.Artifacts` has one artifact header per archive. The id is the file id and the file type is `application/gzip`. In each `FileArtifactType`, `name` is the base name and `path` is the full path under `/tmp/dump`. `size` and `hash` are not set, because the archive is not finished when Check returns. They are in the header returned by `Artifact`.

Example with three archives:

```
Status.Id: switch-01_20261207_120214244527
Artifacts:
  /tmp/dump/switch-01_20261207_120214244527_techsupport.tar.gz
  /tmp/dump/switch-01_20261207_120214244527_asic_techsupport.tar.gz
  /tmp/dump/switch-01_20261207_120214244527_asic_dump.tar.gz
```

A controller calls `Artifact` for each id and retries on `Unavailable` until that archive is ready. `FailedPrecondition` means that archive failed; the other archives of the job are not affected. `NotFound` means the id is not known.

Check and every Acknowledge are gNOI writes, and Artifact is a gNOI read. With client certificate authentication, the certificate needs the `gnoi` role `readwrite` for Check and Acknowledge.

### Collectors

The host service runs the collectors one after another in a fixed order: techsupport, ASIC techsupport, ASIC dump. A collector whose program is not installed is skipped. The command line of each program is fixed, and nothing from the request is placed on it.

| Archive            | Command                                      | Stopped after |
|--------------------|----------------------------------------------|---------------|
| `techsupport`      | `/usr/local/bin/generate_dump -t 5`          | 20 min        |
| `asic_techsupport` | The platform tool, with a fixed command line | 20 min        |
| `asic_dump`        | The platform tool, with a fixed command line | 20 min        |

- `-t 5` limits each step inside `generate_dump` to 5 minutes. A platform tool that has a per-step limit is given the same value. A platform tool is always run non-interactively.
- The 20 minute limit is the host service's limit on the whole program. It applies to each collector separately.

Each program writes its output under `/var/dump`. When the program finishes, the host service turns that file into `/tmp/dump/<host>_<timestamp>_<kind>.tar.gz`:

- The `generate_dump` output is already a `.tar.gz` and is copied.
- The output of a platform collector that is not a `.tar.gz` is compressed with `gzip` or `tar -czf`.

The compressors run at the lowest priority (`nice -n 19`) and have their own limit of 5 minutes. A compressor that runs longer is stopped and that archive reports `FAILED`. The three archives of one job share the timestamp. `<kind>` is `techsupport`, `asic_techsupport` or `asic_dump`.

The host service must know which file under `/var/dump` belongs to the run:

- Each collector reports the path of its output on a line of its output (`generate_dump` prints it as the last line). The host service uses the file only if it appeared during the run, and it deletes only that file.
- A collector can exit 0 without producing a file, so the exit code alone is not trusted. An archive is published only when the reported file exists.
- A path that does not resolve to a file directly under `/var/dump`, or that does not have the expected name, is refused.

After a successful copy, the original file under `/var/dump` is deleted.

### Healthz.Artifact

Ids that belong to a Check take the Check path. Other ids keep the behavior described in the existing Healthz HLD.

1. Authenticate the call as a gNOI read.
2. For a Check id, ask the host service for the state of the archive with `check_status`. Only `READY` continues. The other states are answered as in the table below and the file is not opened.
3. Open the file with a path-contained opener. The id must be a regular file inside `/tmp/dump`, and the directory must pass an owner and permission check. Any other id returns `InvalidArgument`.
4. Stream the header, the bytes and the trailer. For a Check id the file is read through the read-only mount, and streaming does not delete it. The header has the same `name`, `path` and `mimetype` as the Check response, plus `size` and `hash`.

| State              | Meaning                                                           | Answer from Artifact |
|--------------------|-------------------------------------------------------------------|----------------------|
| `READY`            | The archive exists                                                | The file is streamed |
| `PENDING`          | The archive is not finished, or is queued behind another collector | `Unavailable`        |
| `FAILED: <reason>` | The collector failed, timed out, or produced no output            | `FailedPrecondition` |
| `MISSING`          | Nothing is known about the id                                     | `NotFound`           |

The state comes from the files on disk, so it survives a restart of the host service. A restart loses only the list of archives still being collected. Those ids then report `FAILED` or `MISSING`.

### Healthz.Acknowledge

1. Authenticate the call as a write, for every id.
2. Refuse a bare job id. `Acknowledge` takes one archive id, not the job id (`Status.Id`). A job id returns `Unimplemented` with the message "Acknowledge takes an artifact id under /tmp/dump; a job id is not supported, acknowledge each id in Status.Artifacts", and nothing reaches the host service.
3. For a Check id, call `check_ack` over D-Bus. The host service deletes that archive and its markers. It returns `FailedPrecondition` while the archive is still being collected and `NotFound` when there is nothing to delete.
4. For a Check id, the response `status` holds the archive id, the request path and `acknowledged: true`.

Other ids keep the existing delete call, which is confined to `/tmp/dump` by the host service. They return the existing empty response, and they also require write authentication.

### Host service interface

Three methods are added to the D-Bus name `org.SONiC.HostService.debug_info`. They are implemented in the host module `diag_collect`. Like the other methods of the module, they take a list of strings and return an integer code and a string.

| Method         | Argument                            | Result                                                     |
|----------------|-------------------------------------|------------------------------------------------------------|
| `start_check`  | JSON string `{"component": "chassis"}` | The job and its artifact ids                            |
| `check_status` | An artifact id                      | `READY`, `PENDING`, `FAILED: <reason>` or `MISSING`        |
| `check_ack`    | An artifact id                      | Deletes that archive                                       |

On error the message starts with a class prefix: `INVALID_ARGUMENT`, `NOT_FOUND`, `RESOURCE_EXHAUSTED` or `FAILED_PRECONDITION`. The gNMI server maps each prefix to the gRPC code of the same name. Any other message becomes `Internal`.

The artifact id pattern is defined on both sides: the host service accepts only ids of that form, and the gNMI server uses the same pattern to decide whether an id belongs to a Check. The two definitions must stay identical.

### Resource usage

**Time.** The collectors run one after another, so the worst case for one job is 70 minutes: 3 x 20 minutes to collect and 2 x 5 minutes to compress, plus a few seconds for each program that is stopped.

**Free space.** The collectors write under `/var/dump` (on disk) and the host service then copies the archive to `/tmp/dump` (a tmpfs on many platforms, so in memory).

- `start_check` returns `RESOURCE_EXHAUSTED` when `/tmp/dump` has less than 1 GiB free.
- Before each collector runs, both directories must have enough free space: 1 GiB for techsupport and ASIC techsupport, 2 GiB for the ASIC dump. When either directory has less, that archive is reported as failed with a message that names the directory.
- Before an archive is copied to `/tmp/dump`, the destination must have room for the archive plus 64 MiB. Otherwise that archive is reported as failed.

**Retention.** Archives stay until acknowledged, for up to 3 Checks. When a fourth Check starts, the archives of the oldest unacknowledged Check are removed and its ids answer `NotFound`. A reboot clears `/tmp`.

The limit is a count of Checks, not a size. Three Checks of three archives each can be in `/tmp/dump` at the same time. The size of an archive depends on the platform. The count of 3 has not been checked against the smallest supported platform. On a platform with little memory, controllers should acknowledge each archive after reading it, or the count can be lowered.

### Deviations from the gNOI Healthz specification

- **Asynchronous Check.** The gNOI proto describes the Check response as listing the generated artifacts. Here Check returns before the archives exist, because a synchronous call could stay open for up to 70 minutes. Clients retry `Artifact` on `Unavailable`.
- **`STATUS_UNSPECIFIED`.** Check collects data and makes no health judgement, so `Status.Status` is `STATUS_UNSPECIFIED`. The proto defines that value as "the path doesn't support healthz". A controller must not read it that way: the job id and the artifacts in the same response are valid. `STATUS_HEALTHY` or `STATUS_UNHEALTHY` would claim a verdict that Check does not make.
- **No persistence.** The gNOI Healthz README says events are persisted across restarts and removed only for resource management. Here the job list is kept in memory and the archives are in `/tmp/dump`. A host service restart loses the job list, and a reboot removes the archives.
- **Acknowledge by archive id.** The gNOI event id is the job id (`Status.Id`). `Acknowledge` takes an archive id instead, and a job id is refused.
- **Get does not return a Check.** The spec expects `Get` to return the latest event. It does not return a Check here.
- **No event-based Check.** A non-empty `event_id` returns `Unimplemented`.

## SAI API

No change.

## Configuration and management

No CLI, YANG or Config DB change. Authorization uses the existing gNMI roles described in [Healthz.Check](#healthzcheck). The collectors can also be run from the CLI as before, and Check does not change their behavior.

## Warmboot and Fastboot Design Impact

No change to the warmboot or fastboot flow. A Check does not survive a reboot: a running job is stopped and the archives in `/tmp/dump` are cleared.

## Testing Requirements/Design

### Unit tests

gNMI server:

- Path validation: nil path, wrong shape, extra elements, wrong key return `InvalidArgument`.
- Non-empty `event_id` returns `Unimplemented`. A name other than `chassis 1` returns `NotFound`. In both cases the host service is not called.
- `chassis 1` sends the key `chassis` to the host service and builds the `CheckResponse`: job id, artifact ids, `name`, `path`, mimetype, `STATUS_UNSPECIFIED`.
- An invalid reply from the host service returns `Internal`.
- Each host error prefix maps to its gRPC code.
- `Artifact` answers `Unavailable`, `FailedPrecondition` and `NotFound` for `PENDING`, `FAILED` and `MISSING`.
- `Acknowledge` routes Check ids to `check_ack` and other ids to the existing delete call, and refuses a bare job id without calling the host service.
- Authentication: Check and Acknowledge need write access, Artifact needs read access.

Host service (`diag_collect`):

- `start_check` returns the job and the ids, returns the running job on a second call, and refuses a component name that is not `chassis`.
- A missing collector program is skipped. A failing collector does not stop the next one.
- A collector that times out reports `FAILED`. A compressor that times out reports `FAILED`.
- Collector output is accepted only when the reported path names a regular file directly under `/var/dump`. A `..` path, a symbolic link, a path outside `/var/dump`, and a missing path are refused.
- The free-space rules for `/tmp/dump` and `/var/dump`, and the check before an archive is copied.
- Retention keeps the newest 3 jobs. A refused Check or a failed worker start keeps the archives of the oldest job.
- `check_ack` deletes the archive and its markers, returns `FAILED_PRECONDITION` while it is being collected, and `NOT_FOUND` when nothing exists.
- A nonzero exit with an archive present is published with a warning.

### System tests

A gNOI client on the switch, using the device certificate over TLS, takes the place of the controller.

- A client without a certificate, a plaintext connection, and a server certificate used as the client certificate are refused at the TLS layer.
- An unknown Check id returns `NotFound`. A path outside `/tmp/dump`, including one that climbs out with `..`, returns `InvalidArgument`.
- Several Check calls at the same instant return one job with three artifact ids, and one set of collectors runs.
- While an archive is being collected, `Artifact` returns `Unavailable` and `Acknowledge` returns `FailedPrecondition`.
- All three archives stream with the size in the header equal to the bytes received. Several parallel readers of the same archive get the same SHA-256.
- A client that drops a stream leaves the file unchanged, and a later fetch returns the same SHA-256.
- `Acknowledge` during a stream lets the stream finish with the original bytes and deletes the file. A later fetch of that id returns `NotFound`.
- When one collector fails, the other archives still reach `READY` and the failed id returns `FailedPrecondition`.
- With one collector program not executable, Check returns the other two archives. With no collector installed, Check returns `Internal`.
- With little free space in `/tmp/dump`, Check returns `ResourceExhausted`, or collects the smaller archives and refuses the ASIC dump.
- Restarting the gNMI service shortly after Check gives `Unavailable` for a few seconds. After the service returns, the archives stream and can be acknowledged, and a new Check succeeds.

## References

- [gNOI HLD for Healthz API](../mgmt/gnmi/gnoi_healthz_hld.md)
- [gNOI Healthz proto](https://github.com/openconfig/gnoi/blob/main/healthz/healthz.proto)
- [gNOI Healthz README](https://github.com/openconfig/gnoi/blob/main/healthz/README.md)
- [sonic-gnmi: Healthz Check and Check artifact handling](https://github.com/sonic-net/sonic-gnmi/pull/973)
- [sonic-host-services: Healthz Check start/status/ack host methods](https://github.com/sonic-net/sonic-host-services/pull/563)
