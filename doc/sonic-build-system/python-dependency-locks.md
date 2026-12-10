# Python Dependency Locks: One Source for Make and Bazel #

## Table of Content

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions/Abbreviations](#3-definitionsabbreviations)
- [4. Overview](#4-overview)
- [5. Requirements](#5-requirements)
- [6. Architecture Design](#6-architecture-design)
- [7. High-Level Design](#7-high-level-design)
  - [7.1 One place per version](#71-one-place-per-version)
  - [7.2 Every lock is generated and checked](#72-every-lock-is-generated-and-checked)
  - [7.3 Make reads the lock](#73-make-reads-the-lock)
  - [7.4 The host image](#74-the-host-image)
  - [7.5 Packages Debian also installs](#75-packages-debian-also-installs)
  - [7.6 What a Renovate update looks like](#76-what-a-renovate-update-looks-like)
  - [7.7 Rollout](#77-rollout)
- [8. SAI API](#8-sai-api)
- [9. Configuration and management](#9-configuration-and-management)
- [10. Warmboot and Fastboot Design Impact](#10-warmboot-and-fastboot-design-impact)
- [11. Memory Consumption](#11-memory-consumption)
- [12. Restrictions/Limitations](#12-restrictionslimitations)
- [13. Testing Requirements/Design](#13-testing-requirementsdesign)
- [14. Open/Action items](#14-openaction-items)

### 1. Revision

| Rev | Date | Author | Change |
|-----|------|--------|--------|
| 0.1 | 2026-12-10 | Brad House (Nexthop) | First draft |

### 2. Scope

In scope, in `sonic-buildimage` on `master`:

- `requirements.in` files and `*requirements_lock.txt` files
- Python pins in the trixie `Dockerfile.j2` templates and `sonic_debian_extension.j2`
- Python packages installed by both `apt` and `pip`

Out of scope:

| Item | Why |
|------|-----|
| Release branches | They get security updates only ([dependency hygiene HLD](https://github.com/sonic-net/SONiC/pull/2531)) |
| bookworm and bullseye containers | They keep Make's pins and the version freeze |
| Python packages only Debian installs | The version freeze moves them |

No runtime code changes.

### 3. Definitions/Abbreviations

| Term | Meaning |
|------|---------|
| `.in` file | `requirements.in`: the packages a component needs |
| Lock | `*requirements_lock.txt`: every package at an exact version, generated from `.in` files |
| Header | The command at the top of a lock that generated it |
| uv | The tool that generates locks (`uv pip compile`) |
| Universal lock | One lock valid on every architecture (`--universal`) |
| Version freeze | The pipeline that records what a build installed into `files/build/versions*` |
| pip hook | The build's wrapper around `pip3` that applies pinned versions |

### 4. Overview

**Today the same version is written in many places, and they drift.**

| Where | Read by | Problem |
|-------|---------|---------|
| `.in` files | Bazel | Same pin copied into several files |
| Locks (12) | Bazel | 4 hand-made, 1 unreadable header, none checked in CI |
| `Dockerfile.j2` pins | Make | Can differ from Bazel's lock |
| `sonic_debian_extension.j2` | Make (host) | No tool updates it: `redis==3.5.3`, `azure-storage==0.36.0` (end of life) |
| Debian `python3-*` | Both | Same package installed twice, at two versions |

**Example failure:** [sonic-buildimage#31331](https://github.com/sonic-net/sonic-buildimage/pull/31331), a `wheel` security update.

```
src/sonic-py-common/requirements.in      wheel==0.45.1   <- copy
src/sonic-config-engine/requirements.in  -r ../sonic-py-common/requirements.in

Renovate: upgrade wheel to 0.46.2 in config-engine's lock
uv:       error: you require wheel==0.45.1 and wheel==0.46.2
```

Renovate cannot see or edit pins pulled in by `-r`, so it can never fix this.

**This design:** each version in one place, each lock generated and checked, both builds read the same lock.

### 5. Requirements

| # | Requirement |
|---|-------------|
| R1 | Each version is written in exactly one `.in` file |
| R2 | Every lock has a header Renovate can run |
| R3 | CI fails when a lock does not match its header |
| R4 | Make and Bazel install the same versions, from the same lock |
| R5 | One Renovate PR updates every lock that holds a package |
| R6 | A package in a lock is installed by `pip` only, not also by `apt` |
| R7 | Every rollout PR passes on its own; none needs another to merge at the same time |

### 6. Architecture Design

```mermaid
flowchart LR
  IN[".in files<br/>(one place per version)"] -->|uv pip compile<br/>command in lock header| LOCK["lock"]
  LOCK --> BAZEL["Bazel build"]
  LOCK --> MAKE["Make build<br/>(pip hook)"]
  CHECK["CI lock check"] -.->|regenerates and compares| LOCK
  RENOVATE["Renovate"] -->|edits| IN
  RENOVATE -->|regenerates| LOCK
```

Nothing changes on the switch.

### 7. High-Level Design

#### 7.1 One place per version

| Rule | Example |
|------|---------|
| A version goes in the `.in` of the component that needs it | `grpcio==1.71.0` in config-engine's `.in`, for the generated gNOI code |
| Build tools have no version in any `.in` | `wheel`, `setuptools`, `pytest-runner`, `installer` |
| A shared lock names each `.in` in its header, no `-r` | see below |

Before:

```
# src/sonic-config-engine/requirements.in
-r ../sonic-py-common/requirements.in
-r ../sonic-supervisord-utilities/requirements.in
-r ../sonic-yang-mgmt/requirements.in
-r ../../dockers/docker-base-trixie/requirements.in
Jinja2==3.1.6

# src/sonic-py-common/requirements.in
wheel==0.45.1          <- copy; Renovate cannot see it
```

After:

```
# src/sonic-config-engine/requirements.in
Jinja2==3.1.6          <- no -r lines

# src/sonic-py-common/requirements.in
wheel                  <- no version; the lock records it

# header of src/sonic-config-engine/requirements_lock.txt: every .in named directly
#    uv pip compile src/sonic-config-engine/requirements.in src/sonic-py-common/requirements.in
#        src/sonic-supervisord-utilities/requirements.in src/sonic-yang-mgmt/requirements.in
#        dockers/docker-base-trixie/requirements.in --python-version=3.13 --generate-hashes
#        --output-file=src/sonic-config-engine/requirements_lock.txt
```

#### 7.2 Every lock is generated and checked

- Every lock gets a `uv pip compile` header Renovate can run (options written `--option=value`).
- Hand-made locks become generated, with no version changes: `sonic-yang-models`, `sonic-yang-mgmt`, `docker-database`, `docker-orchagent`.
- New CI check `Python locks match their sources` (`.github/workflows/python-locks.yml`), on every PR:

| Fails when | Prints |
|------------|--------|
| Lock differs from what its header generates | The diff and the command to fix it |
| Lock has no header, or one Renovate cannot run | Which lock |
| Header uses a source outside the repo, or `-r` / `-c` | Which source |

Locks from other generators (4 `runtime_lock` locks, `docker-snmp`) are skipped until they write a readable header.

#### 7.3 Make reads the lock

| | Today | After |
|---|-------|-------|
| Bazel, trixie containers | Lock | Lock |
| Make, trixie containers | `Dockerfile.j2` pins + version freeze | Same lock, via the pip hook; freeze for everything else |
| Pins in `Dockerfile.j2` | Yes | Removed |

First, the config-engine lock is raised to Make's newer versions, and `protobuf` moves off end-of-life 5.x (`grpcio-tools` 1.72, `protobuf` 6.33).

#### 7.4 The host image

- One universal lock for amd64, arm64 and armhf.
- Make's host build reads it; pins leave `sonic_debian_extension.j2`.
- Bazel's VS build reads the same file, replacing its hand copy.
- Upgrades as their own PRs: `redis` to a current release, `azure-storage` to `azure-storage-blob`.

#### 7.5 Packages Debian also installs

`pip` owns every package in a lock. The system Python and `break-system-packages` stay.

| Package | Today | After |
|---------|-------|-------|
| `PyYAML` | Debian 6.0.2 and pip 6.0.4 (pip's wins) | pip only |
| `pip`, `setuptools`, `wheel` | Debian and pip | pip only |
| `redis` | Debian and pip | pip only, in the lock |
| `cffi` | Debian only, needed by `libyang` but not declared | pip, in the lock |

A CI check fails if a Debian `python3-*` package and a lock entry share a name.

#### 7.6 What a Renovate update looks like

| Update | Renovate's PR |
|--------|---------------|
| `Jinja2` 3.1.6 → 3.1.7 (pinned in one `.in`) | Edits that `.in`, regenerates every lock holding `Jinja2` |
| `wheel` security fix (no `.in` pins it) | Regenerates every lock holding `wheel` |
| `grpcio-tools` with `protobuf` | One grouped PR (they must move together) |

#### 7.7 Rollout

Each box is one PR. Arrows are merge order. Every PR passes on its own.

```mermaid
flowchart TB
  subgraph Docker["Docker images"]
    A1["1. One .in per pin + lock check<br/>sonic-buildimage#31583"] --> A2["2. Raise lock to Make's versions<br/>protobuf 6"]
    A2 --> A3["3. pip owns lock packages<br/>drop duplicate python3-*"]
    A3 --> A4["4. Make reads the lock<br/>base, config-engine"]
    A4 --> A5["5. More images<br/>database, orchagent, snmp"]
  end
  subgraph Host["Host image"]
    H1["H1. Universal host lock + check"] --> H2["H2. Make host reads it"]
    H2 --> H3["H3. Check-lock mode<br/>sonic-build-infra"]
    H3 --> H4["H4. Bazel VS reads it"]
    H4 --> H5["redis, azure-storage-blob"]
  end
  subgraph Gen["Other generators"]
    G1["Readable headers<br/>sonic-build-infra runtime_lock"] --> G2["Those locks join the check"]
  end
  A5 --> P["Last: preset stops lock-only edits<br/>sonic-pipelines"]
  H5 --> P
  G2 --> P
```

### 8. SAI API

No change.

### 9. Configuration and management

No CLI, YANG or Config DB change.

To change a Python version:

1. Edit the one `.in` that pins it.
2. Run the command in the lock's header.

### 10. Warmboot and Fastboot Design Impact

None.

### 11. Memory Consumption

No increase. Duplicate packages are installed once.

### 12. Restrictions/Limitations

| Limitation | Effect |
|------------|--------|
| Build tools have no pin | A lock refresh can move them across a major (e.g. `pytest` 9). Each refresh is a reviewed PR |
| Duplicate pins not caught yet | Until open item 3 lands |
| CI pins uv; Renovate uses the newest | A uv output change fails Renovate's lock PRs until CI's uv moves |

### 13. Testing Requirements/Design

#### 13.1 Unit Test cases

| Test | Expected |
|------|----------|
| Regenerate every lock from its new header | Identical to `master` |
| Hand-edit a pinned version in a lock | Check fails |
| Edit a `.in` without regenerating | Check fails |
| Lock with no header | Check fails |
| Clean tree | Check passes |
| Renovate run, `wheel` security update | `master`: fails as in #31331. Branch: both locks regenerated |
| Universal host lock vs separate amd64 and arm64 locks | Same versions |
| Debian `python3-*` package that a lock also lists | Overlap check fails |

#### 13.2 System Test cases

| Test | Expected |
|------|----------|
| Bazel tests using these locks, before and after | Same results |
| `Azure.sonic-buildimage` and regression suite | Pass |
| `pip3 freeze` in a Make-built container, after step 4 | Matches the lock |

### 14. Open/Action items

| # | Item | Repo | Suggested owner |
|---|------|------|-----------------|
| 1 | Make the lock check required on `master` | `sonic-buildimage` | Maintainers |
| 2 | `runtime_lock` writes a readable header | `sonic-build-infra` | Maintainers |
| 3 | Check fails on the same pin in two `.in` files | `sonic-buildimage` | Author |
| 4 | Group `grpcio`/`grpcio-tools`/`protobuf` and `jinjanator`/`jinjanator-plugins` | `sonic-buildimage` | Author |
| 5 | Preset stops lock-only edits, after item 2 | `sonic-pipelines` | Maintainers |
