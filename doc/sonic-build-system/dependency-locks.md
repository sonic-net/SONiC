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
  - [7.5 Debian packages](#75-debian-packages)
  - [7.6 What a version update looks like](#76-what-a-version-update-looks-like)
  - [7.7 Rollout](#77-rollout)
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
| 0.2 | 2026-12-12 | Brad House (Nexthop) | Review changes: Debian lock split into an image lock (`sonic-buildimage`) and a toolchain lock (`sonic-build-infra`), and Make's Debian records are not pins (D1, D1a, D2); FIPS builds compared (F1, after Azure/sonic-fips#106); the gNOI generator gets its own lock so every image runs one `grpcio` and `protobuf` (P8, P1a); a wheel's dependencies written once (P9, P9a, P9b); `rules_rs` path crates (R6a); R1 merged, R1b; one uv version for CI and the update bot; rollout diagrams match section 14 |

### 2. Scope

In scope, on `master`:

| Ecosystem | Repos |
|-----------|-------|
| Python | `sonic-buildimage`, `sonic-build-infra`, `sonic-platform-daemons`; one requirements file per wheel in `sonic-host-services`, `sonic-utilities`, `sonic-snmpagent`, `sonic-platform-common`, `sonic-py-swsssdk` |
| Rust | `sonic-swss-common`, `sonic-host-services`, `sonic-swss`, `sonic-dash-ha`, `sonic-buildimage`, `sonic-build-infra`, `sonic-bazel-registry` |
| Go | Done; listed for completeness ([7.4](#74-go)) |
| Debian packages, including FIPS | `sonic-buildimage`, `sonic-build-infra`, `sonic-bazel-registry` ([7.5](#75-debian-packages)) |

Out of scope:

| Item | Why |
|------|-----|
| Release branches | They get security updates only ([dependency hygiene HLD](https://github.com/sonic-net/SONiC/pull/2531)) |
| bookworm and bullseye containers | They keep Make's pins and the version freeze |
| Hand-pinned toolchains and downloads | Covered by the dependency hygiene HLD |

### 3. Definitions/Abbreviations

| Term | Meaning |
|------|---------|
| Manifest | Where a component lists what it needs: `requirements.in`, `Cargo.toml`, `go.mod` |
| Lock | Every dependency at an exact version, generated from manifests: `*requirements_lock.txt`, `Cargo.lock`, `go.sum`, Bazel's APT lock |
| `-r <file>` | A line in a `requirements.in` that includes another `requirements.in` |
| Header | The comment at the top of a Python lock: the command that generated it |
| uv | The tool that generates Python locks (`uv pip compile`) |
| Universal lock | One Python lock valid for amd64, arm64 and armhf (`uv pip compile --universal`) |
| Version freeze | The Make pipeline that records what a build installed into `files/build/versions*`. Make's CI applies the Python records, not the Debian ones ([7.5](#75-debian-packages)) |
| pip hook | Make's wrapper around `pip3` that applies pinned versions |
| `runtime_lock` | The `sonic-build-infra` tool that makes the PMON, PDDF, DHCP relay and VS image Python locks from a Bazel build |
| Hub | A Bazel external repository (`@name`) that exposes one set of third-party crates or Python packages |
| `rust/deps` | The shared Rust crate set in `sonic-build-infra` that Bazel builds use today (`@sonic_rust_deps`) |
| `rules_rs` | The Bazel Rust rules SONiC uses; `crate.from_cargo` builds a hub from a `Cargo.lock` |
| Renovate | The bot that opens dependency-update PRs in `sonic-net` repos |
| Debian snapshot | One day's copy of the Debian archive (`snapshot.debian.org`); a build that reads it gets that day's package versions |
| APT lock | Bazel's list of every Debian package at an exact version and hash, generated from a snapshot (`apt.lock.json`) |
| FIPS bundle | The prebuilt OpenSSL and SymCrypt Debian packages from `sonic-fips` that Make installs |
| Registry release | A new module version in `sonic-bazel-registry`; the only way a `sonic-build-infra` or `sonic-swss-common` change reaches another repo's Bazel build |
| P1, H1, G2, R1 ... | PR IDs in the rollout table, [section 14](#14-openaction-items) |

### 4. Overview

**The problem: Make and Bazel read dependency versions from different files.** Anyone who changes a version, for a feature or a security fix, has to know and edit every copy. Some copies can only be regenerated by a Bazel build. The SONiC TSC (2026-12-10 meeting) plans to make Bazel checks required on PRs by 2026-12-18; then a change that Make accepts can fail Bazel.

| Ecosystem | Make reads | Bazel reads | Result |
|-----------|-----------|-------------|--------|
| Python | `Dockerfile.j2` pins, version freeze | Locks built from `.in` files chained with `-r` | A version change is made in several places; the builds ship different versions |
| Rust | Each repo's `Cargo.lock` | One shared set, `rust/deps` in `sonic-build-infra` | A crate change needs a PR in another repo and a release |
| Go | `go.sum` | `go.sum` | Same source (fixed) |
| Debian | Snapshot of 2026-11-28, moved weekly (`files/build/versions*` records what a build installed; CI does not apply it) | Snapshot of 2026-07-27 and versions in `sonic-build-infra`'s APT lock, moved by hand | Bazel images miss four months of Debian fixes, and nothing reports it |

**What a developer hits today:**

| A developer changes | Make | Bazel, once required | What they must also do today | After this design |
|---------------------|------|----------------------|------------------------------|-------------------|
| A pin in a `Dockerfile.j2` | New version | Passes, but builds the old version | Nothing fails; the builds silently differ | Make reads the lock, so there is one version (P6, P7) |
| A pin in a `.in` that other locks include with `-r` | Not used | Every lock that includes it is now stale | Find every lock that includes it and regenerate each | One command regenerates every lock; the lock check names any it missed (P1) |
| Code in `sonic-py-common`, no dependency change | Passes | Fails: the PMON lock records a digest of every package it builds from source, so any code edit makes it stale | Run a Bazel lock refresh | Passes: the PMON lock changes only when a dependency does (G2) |
| A crate in a Rust package's `Cargo.toml` (`sonic-host-services`, `sonic-swss`, `sonic-buildimage`) | Passes | Builds `rust/deps`' version, or fails | A PR in `sonic-build-infra`, a release, then every consumer | One PR per repo: Bazel reads that repo's `Cargo.lock` (R1-R8; R1, for `sonic-swss-common`, has merged) |

Example of the last row: [sonic-swss-common#1309](https://github.com/sonic-net/sonic-swss-common/pull/1309) moves to `rand` 0.10. cargo builds it, but before R1 Bazel built `rust/deps`' `rand` 0.8 and 4 targets failed. `rust/deps` holds one version of each crate for every repo, so when two repos need different versions, no merge order works. R1 fixed it for `sonic-swss-common`; R4-R8 do the same for the other repos.

**Python example:** to move `wheel` today:

```
src/sonic-py-common/requirements.in      wheel==0.45.1   <- the pin
src/sonic-config-engine/requirements.in  -r ../sonic-py-common/requirements.in
... and other .in files that include it the same way
```

You must know the pin is in `sonic-py-common`, find every lock that includes that file, and regenerate each one. No lock says which command made it. Miss one and it stays old. Regenerate a lock without editing the pin and uv fails:

```
error: you require wheel==0.45.1 and wheel==0.46.2
```

That is what happened to the `wheel` security fix in [sonic-buildimage#31331](https://github.com/sonic-net/sonic-buildimage/pull/31331).

**Rust example:** `tokio`.

```
sonic-swss-common/Cargo.lock      tokio 1.54.1   <- what cargo builds
sonic-build-infra rust/deps       tokio 1.38.2   <- what Bazel builds
```

Bazel ships a `tokio` without the [RUSTSEC-2026-0386](https://rustsec.org/advisories/RUSTSEC-2026-0386.html) soundness fix, and no change in `sonic-swss-common` can fix that.

**Other effects today:** the host image pins `redis==3.5.3` and end-of-life `azure-storage==0.36.0`, which nothing updates; `PyYAML` is installed twice (Debian 6.0.2, then pip 6.0.4 over it).

**This design:** for every ecosystem, the version lives in one manifest, the lock is generated from it and checked in CI, and Make and Bazel read the same lock.

**Why this approach:**

- **One file to edit per version**, and the ecosystem's own command regenerates the lock.
- **Make and Bazel ship the same versions**, so a change is tested once, and required Bazel checks block only real problems.
- **Every lock can be regenerated from a plain checkout**, with published releases and no Bazel build. That also lets an update bot keep them current.
- **Go already works this way** ([#31555](https://github.com/sonic-net/sonic-buildimage/pull/31555)).

Each point follows the tools' own guidance; see [15. References](#15-references).

**Ruled out:**

| Option | Why not |
|--------|---------|
| A CI job that pushes fixes to update PRs | Tried for `go.sum` in `sonic-gnmi` ([#847](https://github.com/sonic-net/sonic-gnmi/pull/847) to [#892](https://github.com/sonic-net/sonic-gnmi/pull/892)), then removed ([#906](https://github.com/sonic-net/sonic-gnmi/pull/906)); those PRs needed admin merges |
| Keep the copies and refresh them by hand | That is today: every change needs someone who knows every copy, and locks drift |
| Bazel reads Make's version freeze | The freeze is written after a build, has no hashes, and no tool updates it |
| Keep `runtime_lock`'s own lock format | Regenerating it needs a full Bazel image build |
| One shared Rust crate set | See [7.3](#73-rust) |

### 5. Requirements

| # | Requirement |
|---|-------------|
| REQ-1 | Each version is written once, in a manifest |
| REQ-2 | Every lock is generated by the ecosystem's tool and checked in CI |
| REQ-3 | Make and Bazel read the same lock |
| REQ-4 | One PR per repo updates every lock in that repo that holds a dependency, and passes both Make and Bazel |
| REQ-5 | Every rollout PR passes on its own; none needs another to merge at the same time |
| REQ-6 | Python: a package in a lock is installed by `pip` only, not also by `apt`, except the few Debian must keep ([7.2](#72-python)) |
| REQ-7 | Rust: each binary links one copy of the crates that cross repos (`serde_core`, `tokio`), and `sonic-swss-common`'s C++ and Rust come from the same commit |

### 6. Architecture Design

```mermaid
flowchart LR
  U["Developer or bot"] -->|edits| M["Manifest<br/>requirements.in / Cargo.toml / go.mod"]
  M -->|ecosystem tool| L["Lock<br/>requirements_lock.txt / Cargo.lock / go.sum"]
  L --> B["Bazel build"]
  L --> K["Make build"]
  C["CI check"] -.->|lock still matches manifest?| L
```

Every lock is checked in. The CI check never picks up newer releases, so it gives the same answer on the developer's machine and in CI:

| Ecosystem | Check | Why it is stable |
|-----------|-------|------------------|
| Python | Rerun the lock's header command and compare | uv keeps every version already in the lock; only `--upgrade-package` moves one |
| Rust | `cargo metadata --locked` | Fails if `Cargo.lock` would have to change; never updates it |
| Go | Go's `go.sum` checksums | Verifies the versions in `go.mod`; never updates them |

Versions move only in a PR that edits a manifest or runs an update command.

No runtime code changes; nothing changes on the switch.

### 7. High-Level Design

#### 7.1 The rule for every ecosystem

| Rule | Python | Rust | Go |
|------|--------|------|----|
| Version lives in | One `requirements.in` | The repo's `Cargo.toml` | `go.mod` |
| Lock | `requirements_lock.txt` from `uv pip compile` | The repo's `Cargo.lock` | `go.sum` |
| Bazel reads it through | `rules_python` hub | `rules_rs` hub | `rules_go` `go_deps` |
| Make reads it through | pip hook | cargo | go |
| CI check | Regenerate and compare | 7.3's checks | Go's own `h1:` checksums |

Debian packages follow the same rule: the snapshot date is written once, and Bazel's APT lock is generated from it ([7.5](#75-debian-packages)).

#### 7.2 Python

**One place per version.**

| Rule | Why | Example |
|------|-----|---------|
| A version goes in the `.in` of the component that needs it | The owner of the need owns the pin | `grpcio==1.71.0` in config-engine's `.in`, for the generated gNOI code |
| Build tools have no version in any `.in` | Every component needs them, so a pin would be copied everywhere; the lock records the version | `wheel`, `setuptools`, `pytest-runner`, `installer` |
| A lock built from several `.in` files names each one in its header, no `-r` | The header lists every file that sets a version in that lock | below |
| A wheel's dependencies are written once, in `install-requirements.txt` | `setup.py`, `py_wheel` and `site_packages` all read it (`requires_file`). It gives the lowest version the code needs (`bitarray>=2.8.1`); the exact version the image installs is only in the lock, so a version bump edits only the lock's `.in`. Today 11 packages copy the list into `BUILD.bazel`, 7 of them twice (`py_wheel` and `site_packages`), and the copies drift. The same copy exists in `sonic-host-services`, `sonic-utilities`, `sonic-snmpagent`, `sonic-platform-common` and `sonic-py-swsssdk` | `bitarray==2.8.5` in config-engine's `setup.py`, `2.8.1` in its `BUILD.bazel` on master; `pycairo==1.29.2` in `sonic-host-services`' `setup.py`, `1.26.1` in its `BUILD.bazel` |

Before:

```
# src/sonic-config-engine/requirements.in
-r ../sonic-py-common/requirements.in
-r ../sonic-supervisord-utilities/requirements.in
-r ../sonic-yang-mgmt/requirements.in
-r ../../dockers/docker-base-trixie/requirements.in
Jinja2==3.1.6

# src/sonic-py-common/requirements.in
wheel==0.45.1          <- pin hidden behind -r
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

- Every lock gets a header that regenerates it in a plain checkout.
- Hand-made locks become generated, with no version changes: `sonic-yang-models`, `sonic-yang-mgmt`, `docker-database`, `docker-orchagent`.
- New check `Python locks match their sources` on every PR:

| Fails when | Prints |
|------------|--------|
| Lock differs from what its header generates | The diff and the command to fix it |
| Lock has no header, or one that cannot run in a plain checkout | Which lock |
| Header uses a source outside the repo, or `-r` / `-c` | Which source |
| Two `.in` files of one lock pin the same package | Both files |

- The 4 `runtime_lock` locks (PMON, PDDF, DHCP relay, VS image) become ordinary uv locks, checked the same way (G2). Each gets a hand-edited `roots.in` for its own pins and two generated files: what its sources require (`requires.in`) and what Debian and SONiC packages already install (`provided.txt`).
- `docker-snmp`'s lock comes from Make's version freeze; P7 gives it a `.in` and a header.

**Make reads the lock.**

| | Today | After |
|---|-------|-------|
| Bazel, trixie containers | Lock | Lock |
| Make, trixie containers | `Dockerfile.j2` pins + version freeze | Same lock, via the pip hook; freeze for everything else |
| Host image | Pins in `sonic_debian_extension.j2`, nothing updates them | One universal lock, read by Make and by Bazel's VS build |

First, the config-engine lock is raised to Make's newer versions (P2). The gNOI code generator (`grpcio-tools` 1.71.0) then gets its own build-time lock (P8), so the runtime lock can carry Make's `grpcio` 1.85.4 and `protobuf` 7.36.2. PMON moves with it: `sonic-ycabled` today caps `protobuf` below 6, so P1a lets it run on `protobuf` 7 first. After that every switch image runs the same `grpcio` and `protobuf`. The gNOI generator stays on `grpcio-tools` 1.71.0 in P8's generator lock, and `docker-sonic-mgmt` stays on `protobuf` 6 with current snappi (P10c). This is the planned end state, and the older generator is accepted. `docker-sonic-mgmt` installs snappi next to the gNOI modules, and every snappi release pins `protobuf` 6 and `grpcio` 1.80, so it cannot load code generated by `grpcio-tools` 1.85. If a snappi release accepts `protobuf` 7 (open-traffic-generator/snappi#275), an optional cleanup moves the generators to 1.85.4 and into the runtime lock (P10, then P10b).

**Packages Debian also installs.** `pip` owns every package in a lock. The system Python and `break-system-packages` stay.

In the containers (P5):

| Package | Today | After |
|---------|-------|-------|
| `PyYAML` | Debian 6.0.2 and pip 6.0.4 (pip's wins) | pip only |
| `pip`, `setuptools`, `wheel` | Debian and pip | pip only |
| `redis` | Debian and pip | pip only, in the lock |
| `cffi` | Debian only, needed by `libyang` but not declared | pip, in the lock |

On the host, pip takes over 6 duplicate packages (`cffi`, `paramiko`, `scp`, `requests`, `click`, `lxml`) and what they pull in (H7). Some packages stay with Debian. A generated `provided.txt` holds the lock at Debian's version of each (except `wcwidth`), and the overlap check allows only these:

| Package | Why Debian keeps it |
|---------|---------------------|
| `cryptography`, `bcrypt` | Debian's `cryptography` uses the system (FIPS) OpenSSL; PyPI's wheel bundles its own |
| `PyYAML`, `setuptools`, `wcwidth` (host) | Debian packages the image needs depend on them. `wcwidth` is not held: Debian's 0.2.13 would pull `telnetlib3` back to 2.6.0, and pip's copy wins |
| `cffi`, `PyNaCl`, `lxml` on armhf | PyPI has no armhf wheels. Their bumps fail on every architecture until Debian's armhf version moves |

A CI check fails if any other Debian `python3-*` package shares a name with a lock entry.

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
| Force every lock to match `rust/deps` | Downgrades `tokio` below its fix; features from every repo merge (DASH HA lost DEBUG events this way) |
| Share only `serde` and `tokio` | 33 other crates pull them in; mixing copies fails to build (`serde_core`) or panics at run time (`tokio`: "there is no reactor running") |

**`sonic-swss-common` inside each consumer.** Its `build.rs` accepts `SWSS_COMMON_BINDINGS`, so Bazel passes in the bindings it generated instead of running bindgen. Without the variable, cargo builds as before. `sonic-buildimage` takes the crate by path, from its submodule; that needs `rules_rs` 0.1.0.sonic.1 (R6a), because 0.1.0 cannot read a path crate that inherits settings from its workspace (`*.workspace = true`). The fix is also sent upstream ([hermeticbuild/rules_rs#422](https://github.com/hermeticbuild/rules_rs/pull/422)).

A package that moves to its own lock can get newer crates than the shared set gave it, so each PR runs the package's tests, not only its build. `supervisord`'s tests compiled only against the shared set's `nix` 0.27 and are fixed in R6.

**Checks in each repo's CI** (one line each):

| Check | Fails when |
|-------|------------|
| `cargo metadata --locked` | `Cargo.lock` does not match `Cargo.toml` (Bazel does not notice a dependency missing from the lock) |
| One copy | A Rust binary links two versions of `serde_core` or `tokio`, or a crate from outside the repo's hub |
| Same commit | The `swss-common` git revision in `Cargo.lock` differs from the `sonic-swss-common` Bazel module's commit |

#### 7.4 Go

Already one source. [sonic-buildimage#31555](https://github.com/sonic-net/sonic-buildimage/pull/31555) removed the second lock (a ZIP digest list); Bazel and Make both read `go.sum`.

#### 7.5 Debian packages

Debian versions are set in two layers, and Make and Bazel each have their own copy of both:

| Layer | Make reads | Bazel reads |
|-------|-----------|-------------|
| Snapshot: which day of the Debian archive | `files/build/versions/default/versions-mirror` (`debian==20261128T000915Z`) | `sonic-build-infra` `apt/sources.json` (`debian/20260727T143429Z`) |
| Exact version of each package | `files/build/versions*/**/versions-deb-*`: a record of what the last build installed (`make freeze`). Master CI does not apply it, so a build installs the newest version in the snapshot | `sonic-build-infra` `apt/apt.lock.json`, regenerated from the snapshot |
| Updated by | The weekly "Upgrade SONiC package versions" PR | Hand edits; nothing moves the snapshot |

Today, in `trixie`:

| Package | Make | Bazel |
|---------|------|-------|
| `openssl` | 3.5.7-1~deb13u3+fips | 3.5.6-1~deb13u2 |
| `curl` | 8.14.1-2+deb13u7 | 8.14.1-2+deb13u4 |
| `libexpat1` | 2.9.0-1~deb13u1 | 2.7.1-2 |
| `python3.13` | 3.13.5-2+deb13u5 | 3.13.5-2+deb13u4 |

**After:**

- One snapshot date for image packages, written once. Both builds read it.
- The weekly PR that moves Make's snapshot also regenerates Bazel's image APT lock from it (D2).
- A CI check fails when the two snapshots differ, or when a package both builds install has two versions.

The lock is split by what it is for:

| Lock | Lives in | Holds | Moves with |
|------|----------|-------|------------|
| Image | `sonic-buildimage` `tools/bazel/apt` | The packages installed into images | Make's snapshot, in the same weekly PR |
| Toolchain | `sonic-build-infra` `apt/apt.lock.json`, in its own extension namespace | The compiler sysroot and build tools, which `sonic-build-infra` names by version | `sonic-build-infra` releases |

The image lock sits next to Make's snapshot so that a snapshot move is one PR and never waits for a release. A `sonic-build-infra` change reaches `sonic-buildimage` only through a hand-made `sonic-bazel-registry` release today. The toolchain keeps its own lock so that moving the image lock never has to match the versions `sonic-build-infra` names its repositories by. A component built on its own, such as `sonic-swss` in its own CI, still uses `sonic-build-infra`'s lock at the release it pins. It never needs `sonic-buildimage`.

**Compiler sysroot.** Make compiles against the packages installed in its build container (`sonic-slave-trixie`). Bazel compiles against the toolchain lock. D1 puts the toolchain lock on Make's snapshot, so the two match when D1 merges. After that, the weekly PR moves the build container with Make's snapshot, but the toolchain lock moves only when `sonic-build-infra` regenerates it and releases. Until then a compiler package such as `libc6-dev` or `linux-libc-dev` can differ between the two builds. The Debian check (D2) compares the build container's compiler and sysroot packages with the toolchain lock and flags a difference without failing: the packages are build-only, the toolchain lags so Bazel compiles against the same or older headers, which is the safe direction, and failing would stall the weekly PR on an infra release.

**FIPS.** Make installs a prebuilt FIPS bundle, named in `rules/sonic-fips.mk` by its `symcrypt-openssl` version and built from one `sonic-fips` commit. Bazel builds the `sonic-fips` module from source at another commit. Today Bazel is 39 commits behind (`openssl` `deb13u2` against Make's `deb13u3`, and different SymCrypt versions), and no check compares them. The module version names the bundle and its `sonic-fips` commit, and a check fails when any FIPS package the Bazel image installs differs from `rules/sonic-fips.mk` (F1). F1 starts after [Azure/sonic-fips#106](https://github.com/Azure/sonic-fips/pull/106), which builds Make's bundle and Bazel's module from the same pinned sources (SymCrypt 1.11.3).

Make's CI does not apply its per-image records, so a build installs the snapshot's newest version, and the two builds agree on every image package when they read the same snapshot. A build that applies them (`deb` in `SONIC_VERSION_CONTROL_COMPONENTS`) agrees too: the weekly PR writes the records from a build at the new snapshot, and the Debian check fails on any record that differs from the image lock. The Debian check exempts FIPS builds, which F1 compares instead, and packages SONiC builds itself.

#### 7.6 What a version update looks like

| Update | The PR |
|--------|--------|
| Python `Jinja2` 3.1.6 → 3.1.7 (pinned in one `.in`) | Edits that `.in`, regenerates every lock holding `Jinja2` |
| Python `wheel` security fix (no `.in` pins it) | Regenerates every lock holding `wheel` |
| Python `grpcio` with `grpcio-tools` | Moves both together, in the config-engine lock and PMON's pins; `protobuf` takes the version they allow (P4, P8) |
| Rust `tokio` in `sonic-host-services` | Edits that repo's `Cargo.lock`; cargo and Bazel both build it |
| Debian `curl` security fix | The weekly upgrade PR moves the snapshot; both builds install the fixed version (D2) |

#### 7.7 Rollout

Each box is one PR from [section 14](#14-openaction-items); a box named by its PR number is an outside PR the rollout waits on. Arrows are merge order. Every PR passes on its own. The tracks are independent except where an arrow crosses them.

**Python and host** (`sonic-buildimage` unless noted):

```mermaid
flowchart TB
  subgraph Docker["Docker images"]
    P1["P1. One .in per pin + lock check<br/>(merged)"] --> P2["P2. Raise lock to Make's versions"]
    P1 --> P3["P3. Check: same pin in two .in"]
    P1 --> P4["P4. grpcio pair moves together"]
    P2 --> P5["P5. pip owns lock packages<br/>+ sonic-build-infra"]
    P2 --> P8["P8. gNOI generator gets its own lock"]
    P1a["P1a. sonic-ycabled accepts protobuf 7<br/>(then submodule update)<br/>(merged)"] --> P8
    P8 --> P6["P6. Make reads the lock<br/>base, config-engine"]
    P10e["P10e. sonic-ycabled codegen lock regenerates,<br/>accepts a newer generator<br/>(merged)"]
    H2 --> P6
    P6 --> P7["P7. Make reads the lock<br/>database, orchagent, snmp"]
    P9a["P9a. site_packages reads a requirements file<br/>sonic-build-infra<br/>(merged)"] --> P9["P9. One install-requirements.txt per wheel"]
    P9a --> P9b["P9b. The same in the Python submodule repos"]
    P9c["P9c. Renovate preset widens install-requirements.txt<br/>(merged)"] --> P9b
    P7 --> P9
    H2 --> P9
  end
  subgraph Host["Host image"]
    H1["H1. Universal host lock"] --> H2["H2. Make host reads it"]
    H2 --> H5["H5. redis 8.2.0"]
    H2 --> H6["H6. azure-storage-file-share"]
    H2 --> H8["H8. VS test wheelhouse from the lock"]
    H8 --> H7["H7. pip owns host lock packages"]
    H1 --> H4["H4. Bazel VS reads it"]
    H7 --> H9["H9. Bot updates the host lock"]
    H8 --> H9
    H6 --> H9
  end
  H3["H3. runtime_lock checks an existing lock<br/>sonic-build-infra"] --> H4
  H3 --> G2["G2. runtime_lock locks become uv locks"]
  P1 --> G2
  B["sonic-buildimage PR 31488<br/>Bazel builds bitarray 2.8.5<br/>(merged)"] --> P6
  B --> H4
  B --> P9
  subgraph Cleanup["Optional cleanup, only if a snappi release accepts protobuf 7"]
    P10["P10. Generator joins the runtime lock"] --> P10b["P10b. sonic-ycabled generator 1.85.4"]
  end
  P8 -.-> P10
  P10e -.-> P10
```

**Rust:**

```mermaid
flowchart TB
  R1["R1. swss-common: own hub, bindings hook, checks<br/>(merged)"] --> R2["R2. buildimage: submodule update<br/>(merged)"]
  R1 --> R3["R3. registry: release swss-common"]
  R1 --> R1b["R1b. swss-common: same-commit check reads<br/>the version Bazel resolved"]
  R2 --> R4["R4. host-services"]
  R3 --> R4
  R2 --> R5["R5. swss (countersyncd)"]
  R3 --> R5
  R2 --> R6["R6. buildimage: 5 packages"]
  R6a["R6a. registry: rules_rs 0.1.0.sonic.1<br/>path crates inherit their workspace"] --> R6
  R2 --> R7["R7. dash-ha"]
  R3 --> R7
  R4 --> R8["R8. buildimage: submodule updates"]
  R5 --> R8
  R6 --> R8
  R7 --> R8
  R8 --> R9["R9. swss-common: CI on its own lock"]
  R9 --> R10["R10. registry: release"]
  R9 --> R11["R11. build-infra: remove rust/deps"]
```

**Debian and FIPS:**

```mermaid
flowchart TB
  D1["D1. build-infra: APT lock on Make's snapshot;<br/>toolchain gets its own namespace"] --> D2["D2. buildimage: image APT lock<br/>moves next to Make's snapshot"]
  D1a["D1a. registry: rules_distroless checks<br/>a root's own requests"] --> D2
  S["Azure/sonic-fips PR 106<br/>both builds from the same pinned sources"] --> F1["F1. buildimage: Bazel FIPS from<br/>Make's bundle commit, and a check"]
```

### 8. SAI API

No change.

### 9. Configuration and management

No CLI, YANG or Config DB change.

To change a version after this design:

| Change | Steps |
|--------|-------|
| Python, pinned package | Edit the one `.in` that pins it; run `python3 -B -m tools.bazel.ci.check_python_locks --write` (regenerates every lock) |
| Python, unpinned package | Find the locks that list it (`git grep -l '^<pkg>==' -- '*requirements_lock.txt'`); run each one's header command with `--upgrade-package <pkg>` |
| Rust | `cargo update -p <crate>` in the repo |
| Go | `go get <module>@<version>`; `go mod tidy` |
| Debian image package | Move the snapshot: the weekly "Upgrade SONiC package versions" PR does it, and after D2 it also regenerates Bazel's image lock |

Open PRs that edit a `.in` when P1 lands: rebase, put the pin in the one `.in` that owns it, and run the `--write` command above.

### 10. Warmboot and Fastboot Design Impact

None.

### 11. Memory Consumption

No increase. Packages installed by both Debian and pip are installed once.

### 12. Restrictions/Limitations

| Limitation | Effect |
|------------|--------|
| Python build tools have no pin | A lock refresh can move them across a major version (e.g. `pytest` 9). Each refresh is a reviewed PR |
| Make applies the lock's versions, not its hashes | pip checks hashes only if every package in the install has one, and SONiC's own wheels do not. Bazel checks every hash |
| The lock check compares versions, not hashes, for unpinned packages | A hand-edited version with old hashes passes the check; Bazel then fails on the hash mismatch |
| A lock generated with another uv version can differ, so a developer, CI and the update bot must all use the same uv | One version, in a `uv.toml` (`required-version`) next to the lock check: the check passes it to uv as `UV_CONFIG_FILE`, and CI's `setup-uv` reads it. It is not at the root, so other uv commands in the repository, such as CI jobs that install tools, run any uv. The update bot (Renovate) does not read `uv.toml`, so `renovate.json` repeats it in `constraints.uv`, and the lock check fails when the two differ. One PR moves both |
| Rust crates are compiled once per repo hub | Longer clean builds; `serde` and `tokio` build in each hub |
| Released Bazel modules still use `rust/deps` | Published versions stay in the registry so old releases keep building |

### 13. Testing Requirements/Design

#### 13.1 Unit Test cases

| Test | Expected |
|------|----------|
| Regenerate every Python lock from its new header | Identical to `master` |
| Hand-edit a pinned version in a Python lock | Check fails |
| Edit a `.in` without regenerating | Check fails |
| Python lock with no header | Check fails |
| Bump `wheel` by hand in a clean checkout, following section 9 | Every lock holding `wheel` regenerated; check passes |
| `wheel` security update from the update bot | `master`: fails as in #31331. After P1: every lock holding `wheel` regenerated |
| Universal host lock vs separate amd64 and arm64 locks | Same versions |
| Debian `python3-*` package that a lock also lists | Overlap check fails |
| Rust binary with a second `tokio` | One-copy check fails |
| `swss-common` lock revision differs from its module commit | Same-commit check fails |
| `swss-common` with and without `SWSS_COMMON_BINDINGS` | Bazel uses the passed bindings; cargo runs bindgen |
| Bazel's image APT lock on a different snapshot than Make's | Debian check fails |
| A FIPS package in the Bazel image differs from `rules/sonic-fips.mk` | FIPS check fails |

#### 13.2 System Test cases

| Test | Expected |
|------|----------|
| Bazel tests, before and after each step | Same results |
| `host-services`, `swss`, `dash-ha` built against R1 | Build unchanged |
| `Azure.sonic-buildimage` and regression suite | Pass |
| `pip3 freeze` in a Make-built container, after P6 | Matches the lock |
| A `tokio` update in `sonic-host-services`, after R4 | Cargo and Bazel both build the new version |

### 14. Open/Action items

Every PR, grouped by track, in merge order within each track. **Merge after** lists what must merge first. **Can merge alongside** lists PRs with no order between them. A PR marked *draft* waits on a PR it builds on, or builds against a temporary stand-in until the release it names exists.

| # | PR | Repo | Change | Merge after | Can merge alongside |
|---|----|------|--------|-------------|---------------------|
| P1 | ~~[#31583](https://github.com/sonic-net/sonic-buildimage/pull/31583)~~ (merged) | `sonic-buildimage` | ~~One `.in` per pin, generated locks, lock check~~ | - | H, R |
| P1a | ~~[sonic-platform-daemons#1026](https://github.com/sonic-net/sonic-platform-daemons/pull/1026)~~ (merged) | `sonic-platform-daemons` | ~~`sonic-ycabled` accepts `protobuf` 7 (one line)~~ | None | All but P8 |
| P10c | [#31731](https://github.com/sonic-net/sonic-buildimage/pull/31731) | `sonic-buildimage` | `docker-sonic-mgmt` takes `protobuf` 6 and current snappi, off end-of-life 5.29 | None | Everything |
| P10e | ~~[sonic-platform-daemons#1037](https://github.com/sonic-net/sonic-platform-daemons/pull/1037)~~ (merged) | `sonic-platform-daemons` | ~~sonic-ycabled's Bazel codegen lock regenerates again (grpcio-tools back to 1.71.0, as setup.py); its generator check becomes a floor, and Renovate leaves that pin alone~~ | None | Everything |
| P9a | ~~[sonic-build-infra#42](https://github.com/sonic-net/sonic-build-infra/pull/42)~~ (merged); release [sonic-bazel-registry#73](https://github.com/sonic-net/sonic-bazel-registry/pull/73) | `sonic-build-infra` | ~~`site_packages` reads its requirements from a file (`requires_file`), as `py_wheel` does~~ | None | P9 |
| P9c | ~~[sonic-pipelines#285](https://github.com/sonic-net/sonic-pipelines/pull/285)~~ (merged) | `sonic-pipelines` | ~~The shared Renovate preset widens ranges in `install-requirements.txt`, as it does in `setup.py`, so Renovate keeps each lower bound~~ | None | Everything |
| P2 | [#31604](https://github.com/sonic-net/sonic-buildimage/pull/31604) | `sonic-buildimage` | Raise config-engine lock to Make's versions | P1 (merged) | P3, P4, H, R |
| P8 | [#31616](https://github.com/sonic-net/sonic-buildimage/pull/31616) | `sonic-buildimage` | gNOI code generator gets its own lock; runtime lock and PMON move to `grpcio` 1.85.4, `protobuf` 7.36.2 | P2; P1a and the `sonic-platform-daemons` submodule update | P3, P4, H, R |
| P3 | [#31596](https://github.com/sonic-net/sonic-buildimage/pull/31596) | `sonic-buildimage` | Lock check fails on the same pin in two `.in` files | P1 (merged) | P2, P4, H, R |
| P4 | [#31597](https://github.com/sonic-net/sonic-buildimage/pull/31597) | `sonic-buildimage` | `grpcio` and `grpcio-tools` move together; `protobuf` and `jinjanator-plugins` lose their own pin | P1 (merged) | P2, P3, H, R |
| P5 | [#31611](https://github.com/sonic-net/sonic-buildimage/pull/31611) (draft) | `sonic-buildimage`, `sonic-build-infra` | `pip` owns lock packages: drop duplicate `python3-*`; `cffi` and `redis` into the lock; overlap check | P2 | P3, P4, P6, P7, H, R |
| P6 | [#31609](https://github.com/sonic-net/sonic-buildimage/pull/31609) (draft) | `sonic-buildimage` | Make reads the lock: base and config-engine images (reuses H2's pip hook change) | P8, H2, [#31488](https://github.com/sonic-net/sonic-buildimage/pull/31488) (merged; `bitarray` 2.8.5) | P5, R |
| P7 | [#31610](https://github.com/sonic-net/sonic-buildimage/pull/31610) (draft) | `sonic-buildimage` | Make reads the lock: database, orchagent, snmp (`docker-snmp` gets a `requirements.in`) | P6 | P5, R |
| P9 | [#31652](https://github.com/sonic-net/sonic-buildimage/pull/31652) (draft) | `sonic-buildimage` | 11 wheels: `setup.py`, `py_wheel` and `site_packages` read one `install-requirements.txt`, with lower bounds; the lock alone sets the installed version | [#31488](https://github.com/sonic-net/sonic-buildimage/pull/31488) (merged); P9a and its registry release; P6, P7, H2 (Make installs from the locks first) | P9b, R |
| P9b | Not opened yet (@Bojun-Feng) | `sonic-host-services`, `sonic-utilities`, `sonic-snmpagent`, `sonic-platform-common`, `sonic-py-swsssdk` | Same rule: one `install-requirements.txt` per package, one PR per repo | P9a and its registry release; P9c (merged) | P9, H, R |
| H1 | [#31598](https://github.com/sonic-net/sonic-buildimage/pull/31598) | `sonic-buildimage` | Universal host lock, including the host's `sonic-config-engine` requirements | - | P, R, H3 |
| H3 | ~~[sonic-build-infra#38](https://github.com/sonic-net/sonic-build-infra/pull/38)~~ (merged); release [sonic-bazel-registry#73](https://github.com/sonic-net/sonic-bazel-registry/pull/73) | `sonic-build-infra` | ~~`runtime_lock` can check a lock another tool made~~ | - | P, R, H1, H2 |
| H2 | [#31600](https://github.com/sonic-net/sonic-buildimage/pull/31600) | `sonic-buildimage` | Make's host build reads the host lock | H1 | P, R, H3, H4 |
| H4 | [#31607](https://github.com/sonic-net/sonic-buildimage/pull/31607) (draft) | `sonic-buildimage` | Bazel's VS build reads the host lock | H1, [#31488](https://github.com/sonic-net/sonic-buildimage/pull/31488) (merged), H3 and its registry release, H10c | H2, H5-H8, P, R |
| H5 | [#31601](https://github.com/sonic-net/sonic-buildimage/pull/31601) | `sonic-buildimage` | `redis` to 8.2.0 | H2 | H6, H7, H8 |
| H6 | [#31602](https://github.com/sonic-net/sonic-buildimage/pull/31602) | `sonic-buildimage` | Core uploader moves off end-of-life `azure-storage` to `azure-storage-file-share` | H2 | H5, H7, H8 |
| H8 | [#31613](https://github.com/sonic-net/sonic-buildimage/pull/31613) | `sonic-buildimage` | VS test host's offline wheelhouse is built from the host lock, not a hand copy | H2 | H5, H6 |
| H7 | [#31615](https://github.com/sonic-net/sonic-buildimage/pull/31615) | `sonic-buildimage` | Host: `pip` owns lock packages: drop 6 duplicate `python3-*` packages | H8 | H5, H6 |
| H9 | [#31740](https://github.com/sonic-net/sonic-buildimage/pull/31740) (draft) | `sonic-buildimage` | Renovate keeps the host lock current; pins copied from another file (`grpcio`, and the `==` pins in wheel `setup.py` files) stay off | H6, H7, H8 | P, R |
| H10a | [sonic-bazel-registry#77](https://github.com/sonic-net/sonic-bazel-registry/pull/77) | `sonic-bazel-registry` | `pycairo` 1.29.2 built from source, the version sonic-host-services requires and the host lock pins | - | H10b, H1-H8 |
| H10b | [sonic-host-services#576](https://github.com/sonic-net/sonic-host-services/pull/576) | `sonic-host-services` | `BUILD.bazel`'s copy of the `pycairo` requirement matches `setup.py` (1.29.2); P9b removes the copy | - | H10a, H1-H8 |
| H10c | [#31874](https://github.com/sonic-net/sonic-buildimage/pull/31874) (draft) | `sonic-buildimage` | Bazel's VS image builds `pycairo` 1.29.2, as Make's host image installs | H10a, H10b | H1-H3, H5-H8 |
| G2 | [#31603](https://github.com/sonic-net/sonic-buildimage/pull/31603) (draft) | `sonic-buildimage` | The 4 `runtime_lock` locks become uv locks ([7.2](#72-python)) | P1 (merged), H3 and its registry release | P2-P7, H1, H2, H4-H9, R |
| D1 | [sonic-build-infra#40](https://github.com/sonic-net/sonic-build-infra/pull/40) | `sonic-build-infra` | Bazel's APT lock moves to Make's current snapshot; toolchain and sysroot packages get their own namespace | - | P, H, R, D1a, F1 |
| D1a | [sonic-bazel-registry#66](https://github.com/sonic-net/sonic-bazel-registry/pull/66) (draft) | `sonic-bazel-registry` | `rules_distroless`: a root's lock is checked against the root's requests only | - | All but D2 |
| D2 | [#31635](https://github.com/sonic-net/sonic-buildimage/pull/31635) (draft) | `sonic-buildimage` | The image's APT lock moves into `sonic-buildimage` on Make's snapshot; check that both builds match, and flag compiler drift from the toolchain lock; the weekly upgrade PR moves both | D1 and its registry release, D1a | P, H, R |
| F1 | Not opened yet | `sonic-buildimage` | Bazel builds FIPS from the `sonic-fips` commit Make's bundle was built from; a check compares every FIPS package with `rules/sonic-fips.mk` | [Azure/sonic-fips#106](https://github.com/Azure/sonic-fips/pull/106) and the bundle it builds (both builds move to SymCrypt 1.11.3); a `sonic-bazel-registry` release of `sonic-fips` at that commit | P, H, R, D |
| R1 | ~~[#1348](https://github.com/sonic-net/sonic-swss-common/pull/1348)~~ (merged) | `sonic-swss-common` | ~~Own Rust hub, bindings hook, checks~~ | - | P, H, G2 |
| R6a | [sonic-bazel-registry#64](https://github.com/sonic-net/sonic-bazel-registry/pull/64) (draft) | `sonic-bazel-registry` | Register `rules_rs` 0.1.0.sonic.1: a path crate inherits `*.workspace = true` from its own workspace | None | R1-R5, R7 |
| R1b | [#1355](https://github.com/sonic-net/sonic-swss-common/pull/1355) | `sonic-swss-common` | The Common-commit check reads the version Bazel resolved, not the minimum in `MODULE.bazel` | R1 | Everything |
| R2 | ~~[#31633](https://github.com/sonic-net/sonic-buildimage/pull/31633)~~ (merged) | `sonic-buildimage` | ~~Submodule update to R1~~ | R1 | R3 |
| R3 | [sonic-bazel-registry#62](https://github.com/sonic-net/sonic-bazel-registry/pull/62) | `sonic-bazel-registry` | Release `sonic-swss-common` with R1 | R1 | R2 |
| R4 | [sonic-host-services#551](https://github.com/sonic-net/sonic-host-services/pull/551) (draft) | `sonic-host-services` | Bazel reads its own `Cargo.lock` | R2, R3 | R5, R6, R7 |
| R5 | [sonic-swss#5282](https://github.com/sonic-net/sonic-swss/pull/5282) (draft) | `sonic-swss` | The same, for `countersyncd` | R2, R3 | R4, R6, R7 |
| R6 | [#31606](https://github.com/sonic-net/sonic-buildimage/pull/31606) (draft) | `sonic-buildimage` | The same, for its five Rust packages | R2, R6a | R4, R5, R7 |
| R7 | [sonic-dash-ha#265](https://github.com/sonic-net/sonic-dash-ha/pull/265) (draft) | `sonic-dash-ha` | Use `sonic-swss-common`'s Bazel setup instead of its own copy | R2, R3 | R4, R5, R6 |
| R8 | [#31608](https://github.com/sonic-net/sonic-buildimage/pull/31608) (draft) | `sonic-buildimage` | Submodule updates to R4, R5, R7 | R4, R5, R6, R7 | - |
| R9 | [sonic-swss-common#1352](https://github.com/sonic-net/sonic-swss-common/pull/1352) (draft) | `sonic-swss-common` | CI builds from its own lock only | R8 | - |
| R10 | [sonic-bazel-registry#63](https://github.com/sonic-net/sonic-bazel-registry/pull/63) (draft) | `sonic-bazel-registry` | Release `sonic-swss-common` with R9 | R9 | R11 |
| R11 | [sonic-build-infra#39](https://github.com/sonic-net/sonic-build-infra/pull/39) (draft) | `sonic-build-infra` | Remove `rust/deps` | R8, R9 | R10 |

PRs that change the same files; whichever merges second regenerates or rebases:

- G2 with P2 and P8: the PMON and DHCP relay locks repeat config-engine's pins, and P8 regenerates the PMON lock.
- G2 with H4: G2 regenerates the VS image lock with uv; H4 replaces it with the host lock.
- H7 with H4: both drop the same Debian packages from the VS image's list.

Other actions:

| Item | When | Owner |
|------|------|-------|
| Make the Python lock check required on `master` | After P1 (merged) | `sonic-buildimage` maintainers |
| Make Bazel build checks required on `master` | TSC target 2026-12-18. Until G2 merges (P1 has), Python PRs hit the cases in [4](#4-overview); until R1-R8 merge, Rust crate changes do | `sonic-buildimage` maintainers |
| Update bot settings: stop edits to Python locks alone (`sonic-pipelines`) | After P7, H4, H9, G2 | `sonic-pipelines` maintainers |
| Remove `sonic-swss-common`'s public Rust targets that released modules still use | After R11 | `sonic-swss-common` maintainers |

Open questions:

- **Compiler sysroot drift between Make and Bazel ([7.5](#75-debian-packages)).** Between `sonic-build-infra` releases, Bazel can compile against older `-dev` packages (for example `libc6-dev`, `linux-libc-dev`) than Make's build container. D2 flags this without failing. This design relies on Debian's ABI stability within a stable release and adds no binary equivalence check (such as the one in [sonic-buildimage#28005](https://github.com/sonic-net/sonic-buildimage/pull/28005)). Revisit if a runtime failure is traced to this drift, or if Bazel starts linking a sysroot library statically.

**Optional cleanup.** Done only if a snappi release accepts `protobuf` 7 (open-traffic-generator/snappi#275). No other PR waits on it. Until then the gNOI generator stays on `grpcio-tools` 1.71.0 in P8's generator lock, and `docker-sonic-mgmt` stays on `protobuf` 6 with current snappi (P10c).

| # | PR | Repo | Change | Merge after | Can merge alongside |
|---|----|------|--------|-------------|---------------------|
| P10 | [#31742](https://github.com/sonic-net/sonic-buildimage/pull/31742) (draft) | `sonic-buildimage` | The gNOI generator joins the runtime lock at 1.85.4 and P8's generator lock goes; build containers move to `grpcio-tools` 1.85.4 (P10e makes `sonic-ycabled` accept it); `docker-sonic-mgmt` takes `protobuf` 7 | P8, P10c, P10e; a snappi release that accepts `protobuf` 7 (open-traffic-generator/snappi#275) | P6, P7, H, R |
| P10b | [sonic-platform-daemons#1038](https://github.com/sonic-net/sonic-platform-daemons/pull/1038) (draft) | `sonic-platform-daemons` | `sonic-ycabled`'s generator moves to `grpcio-tools` 1.85.4 | P10 and its build container images; P10e; the `tests/bazel` archive moves to a `sonic-buildimage` commit with P8's lock | Everything else |

### 15. References

| Practice in this design | Source | What it says |
|-------------------------|--------|--------------|
| Versions in a manifest; a generated lock with hashes | [pip: Repeatable installs](https://pip.pypa.io/en/stable/topics/repeatable-installs/), [pip-tools](https://github.com/jazzband/pip-tools), [uv pip compile](https://docs.astral.sh/uv/pip/compile/) | Pin every package, add hashes, and generate the pinned file from a `.in` file. uv: "If a dependency is pinned it will not be upgraded on a subsequent compile run" |
| Python lock files are now a packaging standard | [PEP 751](https://peps.python.org/pep-0751/) | Defines a lock file format so installs are reproducible |
| Rust: `Cargo.toml` is written by people, `Cargo.lock` by cargo | [Cargo book: Cargo.toml vs Cargo.lock](https://doc.rust-lang.org/cargo/guide/cargo-toml-vs-cargo-lock.html) | "`Cargo.lock` ... is maintained by Cargo and should not be manually edited" |
| CI fails when a lock does not match its manifest | [cargo metadata `--locked`](https://doc.rust-lang.org/cargo/commands/cargo-metadata.html) | Cargo exits with an error if the lock would change |
| Bazel reads the same lock as the language tool | [rules_python: Lock](https://rules-python.readthedocs.io/en/latest/pypi/lock.html), [rules_rust crate_universe](https://bazelbuild.github.io/rules_rust/crate_universe_bzlmod.html) | Bazel builds from `uv pip compile` output and from `Cargo.lock` (`rules_rs` follows the same `from_cargo` model) |
| Go: `go.sum` is the one lock | [Go modules reference](https://go.dev/ref/mod#go-sum-files) | `go.sum` holds the checksums every build verifies |
| A CI job pushing commits to update PRs stops the bot from updating them | [Renovate: Updating and rebasing](https://docs.renovatebot.com/updating-rebasing/) | "If you push a new commit to a Renovate branch ... Renovate stops all updates of that branch" |
| One owner per Python package, pip or the OS | [PEP 668](https://peps.python.org/pep-0668/) | Documents the conflicts when an OS package manager and pip manage the same packages |
| Check lock files in | [OpenSSF Scorecard: Pinned-Dependencies](https://github.com/ossf/scorecard/blob/main/docs/checks.md#pinned-dependencies) | Check in lock files; they hold signatures for the whole dependency tree |
