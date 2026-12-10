# Dependency Locks: One Source for Make and Bazel #

## Table of Content

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions/Abbreviations](#3-definitionsabbreviations)
- [4. Overview](#4-overview)
- [5. Requirements](#5-requirements)
- [6. Architecture Design](#6-architecture-design)
- [7. High-Level Design](#7-high-level-design)
  - [7.1 The rule for every ecosystem](#71-the-rule-for-every-ecosystem)
  - [7.2 Python](#72-python)
  - [7.3 Rust](#73-rust)
  - [7.4 Go](#74-go)
  - [7.5 What a Renovate update looks like](#75-what-a-renovate-update-looks-like)
  - [7.6 Rollout](#76-rollout)
- [8. SAI API](#8-sai-api)
- [9. Configuration and management](#9-configuration-and-management)
- [10. Warmboot and Fastboot Design Impact](#10-warmboot-and-fastboot-design-impact)
- [11. Memory Consumption](#11-memory-consumption)
- [12. Restrictions/Limitations](#12-restrictionslimitations)
- [13. Testing Requirements/Design](#13-testing-requirementsdesign)
- [14. Open/Action items](#14-openaction-items)
- [15. References](#15-references)

### 1. Revision

| Rev | Date | Author | Change |
|-----|------|--------|--------|
| 0.1 | 2026-12-10 | Brad House (Nexthop) | First draft |

### 2. Scope

In scope, on `master`:

| Ecosystem | Repos |
|-----------|-------|
| Python | `sonic-buildimage` |
| Rust | `sonic-swss-common`, `sonic-host-services`, `sonic-swss`, `sonic-dash-ha`, `sonic-buildimage`, `sonic-build-infra`, `sonic-bazel-registry` |
| Go | Done; listed for completeness ([7.4](#74-go)) |

Out of scope:

| Item | Why |
|------|-----|
| Release branches | They get security updates only ([dependency hygiene HLD](https://github.com/sonic-net/SONiC/pull/2531)) |
| bookworm and bullseye containers | They keep Make's pins and the version freeze |
| Debian packages | The version freeze moves them |
| Hand-pinned toolchains and downloads | Covered by the dependency hygiene HLD |

No runtime code changes.

### 3. Definitions/Abbreviations

| Term | Meaning |
|------|---------|
| Manifest | Where a component lists what it needs: `requirements.in`, `Cargo.toml`, `go.mod` |
| Lock | Every dependency at an exact version, generated from manifests: `*requirements_lock.txt`, `Cargo.lock`, `go.sum` |
| Header | The command at the top of a Python lock that generated it |
| uv | The tool that generates Python locks (`uv pip compile`) |
| Hub | The Bazel repository that holds one set of third party crates or packages |
| `rust/deps` | The shared Rust crate set in `sonic-build-infra` that Bazel builds use today (`@sonic_rust_deps`) |
| Version freeze | The pipeline that records what a build installed into `files/build/versions*` |
| pip hook | The build's wrapper around `pip3` that applies pinned versions |

### 4. Overview

**The problem: Make and Bazel read versions from different places, and Renovate only updates one.**

| Ecosystem | Make reads | Bazel reads | Result |
|-----------|-----------|-------------|--------|
| Python | `Dockerfile.j2` pins, version freeze | Locks built from `.in` files that copy each other | Renovate updates fail; builds differ |
| Rust | Each repo's `Cargo.lock` | One shared set, `rust/deps` | Bazel ignores Renovate's `Cargo.lock` updates |
| Go | `go.sum` | `go.sum` | Same source (fixed) |

**Python example:** [sonic-buildimage#31331](https://github.com/sonic-net/sonic-buildimage/pull/31331), a `wheel` security update.

```
src/sonic-py-common/requirements.in      wheel==0.45.1   <- copy
src/sonic-config-engine/requirements.in  -r ../sonic-py-common/requirements.in

Renovate: upgrade wheel to 0.46.2 in config-engine's lock
uv:       error: you require wheel==0.45.1 and wheel==0.46.2
```

**Rust example:** `tokio` in `sonic-swss-common`.

```
sonic-swss-common/Cargo.lock      tokio 1.54.1   <- what Renovate updates, what cargo builds
sonic-build-infra rust/deps       tokio 1.38.2   <- what Bazel builds
```

Bazel ships a `tokio` below the RUSTSEC-2026-0386 fix (1.51.6), and no Renovate PR can change that. All 9 Rust locks differ from `rust/deps`.

**What is broken today:**

| Symptom | Example |
|---------|---------|
| Renovate's Python PRs fail, security fixes included | [#31331](https://github.com/sonic-net/sonic-buildimage/pull/31331) (`wheel` security fix) cannot generate its lock |
| A code-only change breaks a lock check | Editing `sonic-py-common`'s code, with no dependency change, makes the PMON lock check fail until someone refreshes the lock by hand |
| Make and Bazel ship different versions | config-engine's Bazel lock is older than Make's pins and still on end-of-life `protobuf` 5.x |
| Some pins are never updated | Host image: `redis==3.5.3`, end-of-life `azure-storage==0.36.0` |
| Hand-made locks drift | [#31488](https://github.com/sonic-net/sonic-buildimage/pull/31488) fixes `bitarray` drift by hand |
| A package is installed twice | `PyYAML`: Debian 6.0.2, then pip 6.0.4 over it |
| Bazel misses Rust security fixes | `tokio` 1.38.2, above |

**People hit this too, not only Renovate.** A person bumping a version by hand edits the same files and gets the same failures. It gets worse once Bazel checks are required on PRs: a change Make accepts can fail Bazel, and the fix is often somewhere the person did not touch, or in another repo.

| A person changes | Make | Bazel, once required | What they must also do today |
|------------------|------|----------------------|------------------------------|
| A pin in a `Dockerfile.j2` | New version | Passes, old version | Nothing fails; the two builds silently ship different versions |
| A pin in a `.in` that other `.in` files copy with `-r` | - | Lock cannot be generated: `uv` reports the two copies conflict | Find and edit every copy |
| Code in `sonic-py-common`, no dependency change | Passes | PMON lock check fails | Run a Bazel lock refresh they did not know about |
| A crate in `sonic-swss-common`'s `Cargo.toml` | Passes (cargo) | Bazel still builds `rust/deps`' version | Update `rust/deps` in `sonic-build-infra`, release it, then every consumer. `rust/deps` is shared, so one repo's bump can break another's build. [sonic-swss-common#1309](https://github.com/sonic-net/sonic-swss-common/pull/1309) (`rand` 0.10) cannot merge until [#1348](https://github.com/sonic-net/sonic-swss-common/pull/1348) |

The last row can deadlock: when two repos need different versions of one crate, `rust/deps` holds only one, so no merge order passes. After this design, each row is one edit to one manifest plus the regenerated lock, and the CI check prints the command when a lock is stale.

**Why it breaks:**

1. **Copies.** One version is written in several `.in` files, joined by `-r`. Renovate only edits the files named in a lock's header, so it updates one copy and the others conflict.
2. **Two sources.** Make reads `Dockerfile.j2` pins and the version freeze; Bazel reads locks. Renovate updates one, and the other falls behind.
3. **Locks no tool can regenerate.** Some locks were made by hand. Others come from a generator that needs a Bazel build, which Renovate cannot run.
4. **Rust versions live in another repo.** Renovate updates each repo's `Cargo.lock`; Bazel reads `rust/deps` in `sonic-build-infra` instead.

**This design:** for every ecosystem, the version lives in the manifest, the lock is generated and checked, and both builds read the same lock.

**Why this approach:**

- **Renovate's built-in managers do the work** (`pip-compile`, `cargo`, `gomod`). No custom bot, no workflow that commits to Renovate's branches.
- **Every lock can be regenerated from a plain checkout**, using only published releases. Renovate runs no build, so a lock that needs one cannot be updated.
- **Make and Bazel ship the same versions**, so a change is tested once, and "works in Make, fails in Bazel" goes away.
- **CI catches drift on the PR that causes it**, not later in a build.
- **Go already works this way** ([#31555](https://github.com/sonic-net/sonic-buildimage/pull/31555)); this applies the same rule to Python and Rust.
- **Small steps.** Each rollout PR passes on its own, and nothing changes on the switch.

Each point follows the tools' own guidance; see [15. References](#15-references).

**Ruled out:**

| Option | Why not |
|--------|---------|
| A workflow that fixes up Renovate's branches | Tried for `go.sum` in `sonic-gnmi`: six fixes ([#847](https://github.com/sonic-net/sonic-gnmi/pull/847) to [#892](https://github.com/sonic-net/sonic-gnmi/pull/892)), then removed ([#906](https://github.com/sonic-net/sonic-gnmi/pull/906), [sonic-mgmt-framework#192](https://github.com/sonic-net/sonic-mgmt-framework/pull/192)). Renovate stops rebasing a branch someone else committed to, so its PRs needed admin merges |
| Turn Renovate off for locks and refresh them by hand | That is today: security fixes wait for a person, and locks drift |
| Bazel reads Make's version freeze | The freeze is written after a build, has no hashes, and no tool updates it |
| Keep `runtime_lock`'s own lock format | Renovate cannot regenerate it without a Bazel build |
| One shared Rust crate set | See [7.3](#73-rust) |

### 5. Requirements

| # | Requirement |
|---|-------------|
| R1 | Each version is written once, in a manifest |
| R2 | Every lock is generated by the ecosystem's tool and checked in CI |
| R3 | Make and Bazel read the same lock |
| R4 | One Renovate PR updates every lock that holds a dependency |
| R5 | Every rollout PR passes on its own; none needs another to merge at the same time |
| R6 | Python: a package in a lock is installed by `pip` only, not also by `apt` |
| R7 | Rust: each binary links one copy of the crates that cross repos (`serde_core`, `tokio`), and `sonic-swss-common`'s C++ and Rust come from the same commit |

### 6. Architecture Design

```mermaid
flowchart LR
  M["Manifest<br/>requirements.in / Cargo.toml / go.mod"] -->|ecosystem tool| L["Lock<br/>requirements_lock.txt / Cargo.lock / go.sum"]
  L --> B["Bazel build"]
  L --> K["Make build"]
  C["CI check"] -.->|regenerates and compares| L
  R["Renovate"] -->|edits| M
  R -->|regenerates| L
```

Nothing changes on the switch.

### 7. High-Level Design

#### 7.1 The rule for every ecosystem

| Rule | Python | Rust | Go |
|------|--------|------|----|
| Version lives in | One `requirements.in` | The repo's `Cargo.toml` | `go.mod` |
| Lock | uv lock with a header | The repo's `Cargo.lock` | `go.sum` |
| Bazel reads it through | `rules_python` hub | `rules_rs` `crate.from_cargo` hub | Gazelle |
| Make reads it through | pip hook | cargo | go |
| CI check | Regenerate and compare | `cargo metadata --locked`, plus 7.3's checks | Go's own `h1:` checksums |

#### 7.2 Python

**One place per version.**

| Rule | Example |
|------|---------|
| A version goes in the `.in` of the component that needs it | `grpcio==1.71.0` in config-engine's `.in`, for the generated gNOI code |
| Build tools have no version in any `.in` | `wheel`, `setuptools`, `pytest-runner`, `installer` |
| A shared lock names each `.in` in its header, no `-r` | below |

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

**Every lock is generated and checked.**

- Every lock gets a header Renovate can run (options written `--option=value`).
- Hand-made locks become generated, with no version changes: `sonic-yang-models`, `sonic-yang-mgmt`, `docker-database`, `docker-orchagent`.
- New check `Python locks match their sources` on every PR:

| Fails when | Prints |
|------------|--------|
| Lock differs from what its header generates | The diff and the command to fix it |
| Lock has no header, or one Renovate cannot run | Which lock |
| Header uses a source outside the repo, or `-r` / `-c` | Which source |

The 4 `runtime_lock` locks become ordinary uv locks, checked the same way (G2 in [14](#14-openaction-items)). `docker-snmp`'s lock is skipped until it has a header Renovate can run.

**Make reads the lock.**

| | Today | After |
|---|-------|-------|
| Bazel, trixie containers | Lock | Lock |
| Make, trixie containers | `Dockerfile.j2` pins + version freeze | Same lock, via the pip hook; freeze for everything else |
| Host image | Pins in `sonic_debian_extension.j2`, no tool updates them (`redis==3.5.3`, `azure-storage==0.36.0`) | One universal lock (amd64, arm64, armhf), read by Make and Bazel's VS build |

First, the config-engine lock is raised to Make's newer versions. Moving `protobuf` off end-of-life 5.x comes later: `sonic-ycabled` (in `sonic-platform-daemons`) requires `grpcio-tools==1.71.0` and `protobuf<6`, and `docker-sonic-mgmt` caps `protobuf<6` for `snappi`.

**Packages Debian also installs.** `pip` owns every package in a lock. The system Python and `break-system-packages` stay.

| Package | Today | After |
|---------|-------|-------|
| `PyYAML` | Debian 6.0.2 and pip 6.0.4 (pip's wins) | pip only |
| `pip`, `setuptools`, `wheel` | Debian and pip | pip only |
| `redis` | Debian and pip | pip only, in the lock |
| `cffi` | Debian only, needed by `libyang` but not declared | pip, in the lock |

A CI check fails if a Debian `python3-*` package and a lock entry share a name.

#### 7.3 Rust

**Each repo's Bazel build reads its own `Cargo.lock`**, the same one cargo uses. `rust/deps` goes away.

| | Today | After |
|---|-------|-------|
| Bazel crates come from | `@sonic_rust_deps` (`rust/deps` in `sonic-build-infra`) | The repo's own hub: `crate.from_cargo(cargo_lock = "//:Cargo.lock")` |
| BUILD files | `@sonic_rust_deps//:tokio` | Unchanged: `use_repo(crate, sonic_rust_deps = "<repo>_crates")` maps the old name to the new hub |
| `sonic-swss-common`'s Rust crate | Built once, in the shared set | Built inside each consumer's hub, as cargo does |
| Updating `tokio` | PRs in `sonic-build-infra`, the registry, then each consumer | One PR in the repo |

`sonic-dash-ha` already builds this way.

**Why not keep one shared set:**

| Option | Problem |
|--------|---------|
| Force every lock to match `rust/deps` | Downgrades `tokio` below its security fix; features from every repo merge (DASH HA lost DEBUG events this way) |
| Share only `serde` and `tokio` | 33 other crates pull them in; mixing copies fails to build (`serde_core`) or panics at run time (`tokio`: "there is no reactor running") |

**`sonic-swss-common` inside each consumer.** Its `build.rs` accepts `SWSS_COMMON_BINDINGS`, so Bazel passes in the bindings it generated instead of running bindgen. Without the variable, cargo builds as before.

**Checks in each repo's CI** (one line each):

| Check | Fails when |
|-------|------------|
| `cargo metadata --locked` | `Cargo.lock` does not match `Cargo.toml` (Bazel does not notice a dependency missing from the lock) |
| One copy | A Rust binary links two versions of `serde_core` or `tokio`, or a crate from outside the repo's hub |
| Same commit | The `swss-common` git revision in `Cargo.lock` differs from the `sonic-swss-common` Bazel module's commit |

#### 7.4 Go

Already one source. [sonic-buildimage#31555](https://github.com/sonic-net/sonic-buildimage/pull/31555) removed the second lock (a ZIP digest list); Bazel and Make both read `go.sum`.

#### 7.5 What a Renovate update looks like

| Update | Renovate's PR |
|--------|---------------|
| Python `Jinja2` 3.1.6 → 3.1.7 (pinned in one `.in`) | Edits that `.in`, regenerates every lock holding `Jinja2` |
| Python `wheel` security fix (no `.in` pins it) | Regenerates every lock holding `wheel` |
| Python `grpcio` with `grpcio-tools` | One grouped PR; `protobuf` follows their bounds |
| Rust `tokio` in `sonic-host-services` | Edits that repo's `Cargo.lock`; cargo and Bazel both build it |

#### 7.6 Rollout

Each box is one PR. Arrows are merge order. Every PR passes on its own. The tracks are independent.

**Python** (`sonic-buildimage` unless noted):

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
    H4 --> H5["redis, azure-storage-file-share"]
  end
  subgraph Gen["Other generators"]
    G2["runtime_lock locks become uv locks<br/>checked by H3"]
  end
  H3 --> G2
  A5 --> P["Last: preset stops lock-only edits<br/>sonic-pipelines"]
  H5 --> P
  G2 --> P
```

**Rust:**

```mermaid
flowchart TB
  R1["R1. swss-common: own hub, bindings hook, checks<br/>sonic-swss-common#1348"] --> R2["R2. buildimage: submodule update"]
  R1 --> R3["R3. registry: release swss-common"]
  R2 --> R4["R4. host-services"]
  R3 --> R4
  R2 --> R5["R5. swss (countersyncd)"]
  R3 --> R5
  R2 --> R6["R6. buildimage: 5 packages"]
  R2 --> R7["R7. dash-ha (optional)"]
  R3 --> R7
  R4 --> R8["R8. buildimage: submodule updates,<br/>drop rust/deps override"]
  R5 --> R8
  R6 --> R8
  R8 --> R9["R9. swss-common: CI on its own lock"]
  R9 --> R10["R10. registry: release"]
  R9 --> R11["R11. build-infra: remove rust/deps"]
```

### 8. SAI API

No change.

### 9. Configuration and management

No CLI, YANG or Config DB change.

To change a version:

| Ecosystem | Steps |
|-----------|-------|
| Python | Edit the one `.in` that pins it; run the command in the lock's header |
| Rust | `cargo update -p <crate>` in the repo |
| Go | `go get <module>@<version>`; `go mod tidy` |

### 10. Warmboot and Fastboot Design Impact

None.

### 11. Memory Consumption

No increase. Duplicate Python packages are installed once.

### 12. Restrictions/Limitations

| Limitation | Effect |
|------------|--------|
| Python build tools have no pin | A lock refresh can move them across a major (e.g. `pytest` 9). Each refresh is a reviewed PR |
| Duplicate Python pins not caught yet | Until P3 lands |
| The lock check compares versions, not hashes, for packages with no pin | A hand-edited version with old hashes passes the check; installs still fail on the hash mismatch |
| CI pins uv; Renovate uses the newest | A uv output change fails Renovate's lock PRs until CI's uv moves |
| Rust crates are compiled once per repo hub | Longer clean builds; `serde` and `tokio` build in each hub |
| Rust hub annotation names `@@sonic-swss-common+` | Bazel does not promise that name; a change fails loudly at analysis time |
| Released Bazel modules still use `rust/deps` | Published versions stay in the registry so old releases keep building |

### 13. Testing Requirements/Design

#### 13.1 Unit Test cases

| Test | Expected |
|------|----------|
| Regenerate every Python lock from its new header | Identical to `master` |
| Hand-edit a pinned version in a Python lock | Check fails |
| Edit a `.in` without regenerating | Check fails |
| Python lock with no header | Check fails |
| Renovate run, `wheel` security update | `master`: fails as in #31331. Branch: both locks regenerated |
| Universal host lock vs separate amd64 and arm64 locks | Same versions |
| Debian `python3-*` package that a lock also lists | Overlap check fails |
| Rust binary with a second `tokio` | One-copy check fails |
| `swss-common` lock revision differs from its module commit | Same-commit check fails |
| `swss-common` with and without `SWSS_COMMON_BINDINGS` | Bazel uses the passed bindings; cargo runs bindgen |

#### 13.2 System Test cases

| Test | Expected |
|------|----------|
| Bazel tests, before and after each step | Same results |
| `host-services`, `swss`, `dash-ha` built against R1 | Build unchanged |
| `Azure.sonic-buildimage` and regression suite | Pass |
| `pip3 freeze` in a Make-built container, after Python step 4 | Matches the lock |
| One real Renovate cargo PR on `sonic-host-services`, after R4 | Cargo and Bazel both build the new version |

### 14. Open/Action items

Every PR, in merge order. **Merge after** lists what must merge first. **Can merge alongside** lists PRs with no order between them. A PR marked *draft* builds against a temporary stand-in until the release it names exists.

| # | PR | Repo | Change | Merge after | Can merge alongside |
|---|----|------|--------|-------------|---------------------|
| P1 | [#31583](https://github.com/sonic-net/sonic-buildimage/pull/31583) | `sonic-buildimage` | One `.in` per pin, generated locks, lock check | - | All H, R1 |
| P2 | [#31604](https://github.com/sonic-net/sonic-buildimage/pull/31604) (draft) | `sonic-buildimage` | Raise config-engine lock to Make's versions (`protobuf` stays 5.x) | P1 | P3, P4 |
| P3 | [#31596](https://github.com/sonic-net/sonic-buildimage/pull/31596) | `sonic-buildimage` | Lock check fails on the same pin in two `.in` files | P1 | P2, P4 |
| P4 | [#31597](https://github.com/sonic-net/sonic-buildimage/pull/31597) | `sonic-buildimage` | Move `grpcio` and `grpcio-tools` in one PR; `protobuf` and `jinjanator-plugins` follow their bounds | P1 | P2, P3 |
| P5 | Not opened yet | `sonic-buildimage`, `sonic-build-infra` | `pip` owns lock packages: drop duplicate `python3-*`, `cffi` and `redis` into the lock, overlap check. Bazel's Debian package lists live in `sonic-build-infra` | P2 | P3, P4 |
| P6 | Not opened yet | `sonic-buildimage` | Make reads the lock: base and config-engine images | P5 | - |
| P7 | Not opened yet | `sonic-buildimage` | Make reads the lock: database, orchagent, snmp | P6 | - |
| H1 | [#31598](https://github.com/sonic-net/sonic-buildimage/pull/31598) | `sonic-buildimage` | Universal host lock and its check | - | All P, R |
| H2 | [#31600](https://github.com/sonic-net/sonic-buildimage/pull/31600) | `sonic-buildimage` | Make's host build reads the host lock | H1 | P |
| H3 | [sonic-build-infra#38](https://github.com/sonic-net/sonic-build-infra/pull/38) | `sonic-build-infra` | Mode that checks an existing lock | - | Everything |
| H4 | [#31607](https://github.com/sonic-net/sonic-buildimage/pull/31607) (draft) | `sonic-buildimage` | Bazel's VS build reads the host lock | H1, H3 and its registry release | H5, H6 |
| H5 | [#31601](https://github.com/sonic-net/sonic-buildimage/pull/31601) | `sonic-buildimage` | `redis` to 8.2.0 | H2 | H6 |
| H6 | [#31602](https://github.com/sonic-net/sonic-buildimage/pull/31602) | `sonic-buildimage` | Core uploader moves off end-of-life `azure-storage` to `azure-storage-file-share` | H2 | H5 |
| H7 | Not opened yet | `sonic-buildimage` | Host: `pip` owns lock packages (Debian also installs 18 of them) | H2 | H4, H8 |
| H8 | Not opened yet | `sonic-buildimage` | VS test host's offline wheelhouse (`vs_host_pypi.lock`) is generated from the host lock | H2 | H4, H7 |
| H9 | Not opened yet | `sonic-buildimage` | Renovate updates the host lock | H7, H8 | P, R |
| G1 | Not needed | `sonic-build-infra` | None: G2 makes these ordinary `uv` locks, and H3 checks them. [sonic-build-infra#29](https://github.com/sonic-net/sonic-build-infra/pull/29) can close once G2 is accepted | - | - |
| G2 | [#31603](https://github.com/sonic-net/sonic-buildimage/pull/31603) (draft) | `sonic-buildimage` | The 4 `runtime_lock` locks become `uv` locks: hand-owned `roots.in`; generated `requires.in` and `provided.txt` (what Debian and SONiC wheels install); checked by H3 | P1, H3 and its registry release | P, H |
| R1 | [#1348](https://github.com/sonic-net/sonic-swss-common/pull/1348) | `sonic-swss-common` | Own Rust hub, bindings hook, checks | - | All P, H, G |
| R2 | [#31605](https://github.com/sonic-net/sonic-buildimage/pull/31605) (draft) | `sonic-buildimage` | Submodule update to R1 | R1 | R3 |
| R3 | [sonic-bazel-registry#62](https://github.com/sonic-net/sonic-bazel-registry/pull/62) (draft) | `sonic-bazel-registry` | Release `sonic-swss-common` with R1 | R1 | R2 |
| R4 | [sonic-host-services#551](https://github.com/sonic-net/sonic-host-services/pull/551) (draft) | `sonic-host-services` | Bazel reads its own `Cargo.lock` | R2, R3 | R5, R6, R7 |
| R5 | [sonic-swss#5282](https://github.com/sonic-net/sonic-swss/pull/5282) (draft) | `sonic-swss` | The same, for `countersyncd` | R2, R3 | R4, R6, R7 |
| R6 | [#31606](https://github.com/sonic-net/sonic-buildimage/pull/31606) (draft) | `sonic-buildimage` | The same, for its five Rust packages | R2 | R4, R5, R7 |
| R7 | [sonic-dash-ha#265](https://github.com/sonic-net/sonic-dash-ha/pull/265) (draft) | `sonic-dash-ha` | Use the shared recipe instead of its own copy (optional) | R2, R3 | R4, R5, R6 |
| R8 | [#31608](https://github.com/sonic-net/sonic-buildimage/pull/31608) (draft) | `sonic-buildimage` | Submodule updates (the `rust/deps` override stays until R11) | R4, R5, R6 | - |
| R9 | [sonic-swss-common#1352](https://github.com/sonic-net/sonic-swss-common/pull/1352) (draft) | `sonic-swss-common` | CI builds from its own lock only | R8 | - |
| R10 | [sonic-bazel-registry#63](https://github.com/sonic-net/sonic-bazel-registry/pull/63) (draft) | `sonic-bazel-registry` | Release `sonic-swss-common` with R9 | R9 | R11 |
| R11 | [sonic-build-infra#39](https://github.com/sonic-net/sonic-build-infra/pull/39) (draft) | `sonic-build-infra` | Remove `rust/deps` | R8, R9 | R10 |
| L1 | Last | `sonic-pipelines` | Preset stops Python lock-only edits | P7, H4, H9, G2 | R |

Other actions:

| Item | When | Owner |
|------|------|-------|
| Make the Python lock check required on `master` | After P1 | `sonic-buildimage` maintainers |
| Make Bazel build checks required on `master` | After P1, G2 and R1-R8; before that, the cases in [4](#4-overview) block people's PRs | `sonic-buildimage` maintainers |
| Remove `sonic-swss-common`'s public Rust targets that released modules still use | After R11 | `sonic-swss-common` maintainers |

### 15. References

| Practice in this design | Source | What it says |
|-------------------------|--------|--------------|
| Versions in a manifest; a generated lock with hashes | [pip: Repeatable installs](https://pip.pypa.io/en/stable/topics/repeatable-installs/), [pip-tools](https://github.com/jazzband/pip-tools), [uv pip compile](https://docs.astral.sh/uv/pip/compile/) | Pin every package, add hashes, and generate the pinned file from a `.in` file |
| Python lock files are now a packaging standard | [PEP 751](https://peps.python.org/pep-0751/) | Defines a lock file format so installs are reproducible |
| Rust: `Cargo.toml` is written by people, `Cargo.lock` by cargo | [Cargo book: Cargo.toml vs Cargo.lock](https://doc.rust-lang.org/cargo/guide/cargo-toml-vs-cargo-lock.html) | "`Cargo.lock` ... is maintained by Cargo and should not be manually edited" |
| CI fails when a lock does not match its manifest | [cargo metadata `--locked`](https://doc.rust-lang.org/cargo/commands/cargo-metadata.html) | Cargo exits with an error if the lock would change |
| Bazel reads the same lock as the language tool | [rules_python: Lock](https://rules-python.readthedocs.io/en/latest/pypi/lock.html), [rules_rust crate_universe](https://bazelbuild.github.io/rules_rust/crate_universe_bzlmod.html) | Bazel builds from `uv pip compile` output and from `Cargo.lock` |
| Go: `go.sum` is the one lock | [Go modules reference](https://go.dev/ref/mod#go-sum-files) | `go.sum` holds the checksums every build verifies |
| Renovate only edits a lock header's source files | [Renovate pip-compile manager](https://docs.renovatebot.com/modules/manager/pip-compile/) | Reads the header's positional source files and `--output-file`; files pulled in with `-r` are not among them |
| No commits on Renovate's branches | [Renovate: Updating and rebasing](https://docs.renovatebot.com/updating-rebasing/) | "If you push a new commit to a Renovate branch ... Renovate stops all updates of that branch" |
| One owner per Python package, pip or the OS | [PEP 668](https://peps.python.org/pep-0668/) | Documents the conflicts when an OS package manager and pip manage the same packages |
| Check lock files in | [OpenSSF Scorecard: Pinned-Dependencies](https://github.com/ossf/scorecard/blob/main/docs/checks.md#pinned-dependencies) | Check in lock files; they hold signatures for the whole dependency tree |
