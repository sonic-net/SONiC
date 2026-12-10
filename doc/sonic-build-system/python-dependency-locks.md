# Python Dependency Locks: One Source for Make and Bazel #

## Table of Content

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions/Abbreviations](#3-definitionsabbreviations)
- [4. Overview](#4-overview)
- [5. Requirements](#5-requirements)
- [6. Architecture Design](#6-architecture-design)
- [7. High-Level Design](#7-high-level-design)
  - [7.1 Root causes](#71-root-causes)
  - [7.2 One generator per lock](#72-one-generator-per-lock)
  - [7.3 One place per version](#73-one-place-per-version)
  - [7.4 Make reads the lock](#74-make-reads-the-lock)
  - [7.5 The host image](#75-the-host-image)
  - [7.6 Packages Debian also installs](#76-packages-debian-also-installs)
  - [7.7 Renovate](#77-renovate)
  - [7.8 Rollout](#78-rollout)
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
| 0.1 | 2026-12-10 | Brad House (Nexthop) | First draft. |

### 2. Scope

How `sonic-buildimage` records the versions of the Python packages it installs, so that the Make and Bazel builds install the same versions and [Renovate](https://docs.renovatebot.com/) can update them. It builds on the [automated dependency hygiene HLD](https://github.com/sonic-net/SONiC/pull/2531), whose section 7.8 leaves Python packages a build installs with `pip` to the version freeze.

In scope:

- The `requirements.in` files and `*requirements_lock.txt` files in `sonic-buildimage`, and the CI check that keeps them consistent.
- The Python version pins in the trixie `Dockerfile.j2` templates and in `files/build_templates/sonic_debian_extension.j2`.
- Python packages installed both by `apt` and by `pip` in the same image.
- The order of the pull requests that make the change.

Out of scope:

| Item | Reason |
|------|--------|
| Release branches | The change applies to `master`. Release branches keep their current files and receive security updates as the dependency hygiene HLD sets out |
| The bookworm and bullseye containers | They keep Make's pins and the version freeze |
| Python packages only Debian installs | The version freeze moves them |
| Moving SONiC's Python into a virtual environment | Considered and not chosen: the system Python and `break-system-packages` stay. See [7.6](#76-packages-debian-also-installs) |

The design changes no runtime code.

### 3. Definitions/Abbreviations

| Term | Meaning |
|------|---------|
| `.in` file | A `requirements.in` file: the packages a component needs, with a version only where the component has a reason for one |
| Lock | A `*requirements_lock.txt` file: every package of one install set, each at an exact version with its hashes, generated from `.in` files |
| Header | The comment at the top of a lock that records the command that generated it |
| uv | The Python package tool that generates the locks (`uv pip compile`) |
| Universal lock | A lock generated with `--universal`, valid on every platform and architecture |
| Version freeze | The pipeline that records what a build installed into `files/build/versions*` |
| pip hook | `src/sonic-build-hooks/scripts/buildinfo_base.sh` and the wrapped `pip3`, which apply the frozen versions to every `pip install` |
| PEP 668 | The Python rule that lets a distribution mark its Python as externally managed, so `pip` refuses to install into it |

### 4. Overview

`sonic-buildimage` writes the version of the same Python package in several places, and nothing keeps them in step:

| Where versions live | Read by | Problem |
|---------------------|---------|---------|
| `requirements.in` files in each component | Bazel, through uv locks | The same version is copied by hand into several `.in` files to keep separately generated locks matching: `wheel`, `setuptools`, `pytest-runner`, `jinja2`, `markupsafe`, `six`, `pytest` |
| `*requirements_lock.txt` files (12) | Bazel | 4 have no generator, 1 has a header Renovate cannot run, 4 come from `sonic-build-infra`'s `runtime_lock` generator. No CI check regenerates them |
| Version pins in the trixie `Dockerfile.j2` templates | Make | Separate from the Bazel locks, so the two builds can install different versions of one package |
| `files/build_templates/sonic_debian_extension.j2` | Make, host image | No Renovate manager reads it, so pins such as `redis==3.5.3`, `azure-storage==0.36.0` and `grpcio-tools==1.71.0` never move. Bazel's VS host lock copies them by hand and has already drifted |
| Debian `python3-*` packages | Both | Several packages are installed by `apt` and by `pip` into the same Python, at different versions |

The visible failure is [sonic-buildimage#31331](https://github.com/sonic-net/sonic-buildimage/pull/31331). Renovate's `wheel` security update fails with `you require wheel==0.45.1 and wheel==0.46.2`: it moved the lock, but a copy of the pin in another component's `.in` held the old version.

This design gives every version one home and every lock one generator, checked in CI. Make and Bazel read the same lock, so one Renovate pull request moves both builds.

### 5. Requirements

| # | Requirement |
|---|-------------|
| R1 | Each Python version SONiC chooses is written in exactly one `.in` file |
| R2 | Every lock carries a header with the command that generates it, in a form Renovate can run |
| R3 | CI fails when a lock differs from what its header generates, and prints the command that fixes it |
| R4 | Make and Bazel install the same version of each package, read from the same lock |
| R5 | One Renovate pull request moves a version in every lock that holds it |
| R6 | A package in a lock is installed by `pip` only, never also by `apt` |
| R7 | Every pull request in the rollout builds and passes against `master` on its own. None needs another to merge at the same time |
| R8 | The version freeze keeps working for every package no lock lists |

### 6. Architecture Design

Nothing changes on a switch. The change is to where the build reads Python versions from:

```
requirements.in files ──▶ uv pip compile (command in the lock header) ──▶ lock ──┬─▶ Bazel (rules_python hub)
        ▲                                                                       └─▶ Make (pip hook, trixie dockers and host)
        │
     Renovate edits the one .in that pins a package, then regenerates every lock that holds it
```

A required CI check regenerates every lock from its header and compares.

### 7. High-Level Design

#### 7.1 Root causes

1. **Versions are copied, not shared.** `src/sonic-config-engine/requirements.in` pulls four other `.in` files in with `-r` lines. Renovate's `pip-compile` manager edits only the sources named in a lock's header, and warns that a `-r` file "does not appear to be a requirements file managed by pip-compile". Versions in those files can never move. Comments such as "Match ... Make's pins" show the copies were made to keep locks aligned.
2. **Some locks have no generator.** The `sonic-yang-models` and `sonic-yang-mgmt` locks are hand-made subsets ("Runtime subset of config-engine lock"). Renovate cannot regenerate a lock without a command header, and nothing in CI notices a stale one.
3. **Make and Bazel resolve separately.** Make installs from the `Dockerfile.j2` templates and the version freeze; Bazel from its locks.
4. **`apt` and `pip` share one Python.** Debian marks its Python as externally managed (PEP 668). `docker-base-trixie` sets `break-system-packages = true` in `pip.conf`, so both install into `/usr/bin/python3`, and a package can have two owners at two versions.

The shared Renovate preset turns these into failures. It disables lock-only edits to `pip_requirements` lock files, but a vulnerability alert re-enables them, so a security update edits a lock whose sources still pin the old version.

#### 7.2 One generator per lock

Every lock that Renovate maintains carries a `uv pip compile` header that Renovate can run:

- every option that takes a value is written `--option=value`;
- no `--no-emit-index-url` and no `--system-certs`;
- every source is a `.in` file inside the repository, named as a positional argument.

The hand-made locks (`sonic-yang-models`, `sonic-yang-mgmt`, `docker-database/bazel`, `docker-orchagent/config`) become generated, with no version changes.

A workflow, `.github/workflows/python-locks.yml`, runs `tools/bazel/ci/check_python_locks.py` on every pull request with no path filter, so it can be a required check. For each lock it reruns the header's command with a pinned uv and compares. It fails, printing the difference and the command to regenerate, when:

- a lock differs from what its header generates;
- a lock has no header, or a header Renovate cannot run;
- a header names a source outside the repository, or a source that uses `-r` or `-c`.

Locks written by other generators (the four `runtime_lock` locks and `docker-snmp`) are listed in the script and skipped. The check fails when that list goes stale.

#### 7.3 One place per version

Each version lives in the one `.in` of the component that has a reason for it, for example `grpcio==1.71.0` for the generated gNOI modules. The hand copies go.

Build tools (`wheel`, `setuptools`, `pytest-runner`, `installer`) carry no version in any `.in`. The lock records the version uv chose.

A lock shared by several components lists each component's `.in` as a positional source in its header, instead of chaining them with `-r`. A `.in` used by two locks causes both to regenerate when it changes.

#### 7.4 Make reads the lock

For the trixie containers, the Bazel lock is Make's source too. The pip hook already applies the frozen `versions-py3` file to every `pip install` as constraints. It also applies the `name==version` lines of the container's lock, which take precedence over the freeze. The version pins leave the `Dockerfile.j2` templates.

Before Make reads it, the config-engine lock is raised to the versions Make installs today, where those are newer, and the code generator moves to `grpcio-tools` 1.72.x with `protobuf` 6.33.x, since `protobuf` 5.x is end of life.

#### 7.5 The host image

The host image gets one universal lock, generated with `uv pip compile --universal`. A universal lock gives the same versions as separate amd64 and arm64 compiles, has no machine-specific lines, and so covers armhf too.

- Make's host build reads it through the same pip hook, and the pins leave `sonic_debian_extension.j2`.
- Bazel's VS build reads the same file through its `rules_python` hub, restricted to x86_64 by its target platform. This replaces the hand copy of the host pins.
- `sonic-build-infra` gains a mode that checks an existing lock instead of writing one.

Upgrades follow as their own pull requests: `redis` to a current release, `azure-storage` (end of life) to `azure-storage-blob`, and the `grpcio-tools`/`protobuf` move in 7.4.

#### 7.6 Packages Debian also installs

The system Python and `break-system-packages` stay as they are. `pip` owns every package a lock lists:

- Debian `python3-*` packages that `pip` also installs at another version are no longer installed by `apt`. Today these include `pip`, `setuptools`, `wheel` and the packages they bring in, `PyYAML` (Debian's 6.0.2 is shadowed by `pip`'s 6.0.4) and `redis`.
- `cffi`, which SONiC's `libyang` package needs at run time without declaring it, and `redis` move into the lock.
- A CI check fails when a Debian package installed into an image provides a Python distribution with the same name as a lock entry.

A virtual environment owned by the lock was considered. It removes the overlap entirely, but changes every container's Python path; it is not chosen.

#### 7.7 Renovate

With 7.2 and 7.3 in place, the `pip-compile` manager sees every version:

- An update to a pinned package edits the one `.in` that pins it and regenerates every lock that holds it, in one pull request.
- An update to a package no `.in` pins (a security update, or lock file maintenance) regenerates every lock that holds it.
- Packages that must move together are grouped in `sonic-buildimage`'s `renovate.json`: `grpcio`, `grpcio-tools` and `protobuf`; `jinjanator` and `jinjanator-plugins`.

Last, the shared preset stops lock-only edits to `*lock*.txt` files. Made earlier, that would stop security updates for locks that do not yet have a generator.

#### 7.8 Rollout

Each pull request builds and passes on its own against what has already merged (R7). The docker and host tracks are independent.

```mermaid
flowchart TB
  subgraph Docker["Docker images (sonic-buildimage)"]
    A1["1. One .in per pin, generated locks, the lock check<br/>(sonic-buildimage#31583)"] --> A2["2. Raise the config-engine lock to Make's versions<br/>grpcio-tools 1.72, protobuf 6"]
    A2 --> A3["3. pip owns lock packages<br/>drop duplicate python3-*, cffi and redis into the lock"]
    A3 --> A4["4. Make reads the lock<br/>base and config-engine images"]
    A4 --> A5["5. More images read it<br/>database, orchagent, snmp"]
  end
  subgraph Host["Host image"]
    H1["H1. Universal host lock and its check<br/>nothing reads it yet"] --> H2["H2. Make's host build reads it"]
    H2 --> H3["H3. Check-lock mode<br/>(sonic-build-infra)"]
    H3 --> H4["H4. Bazel VS build reads it"]
    H4 --> H5["Upgrades: redis, azure-storage-blob"]
  end
  subgraph Gen["Generated locks"]
    G1["Readable headers from runtime_lock<br/>(sonic-build-infra): vs, pmon, pddf, dhcp-relay"] --> G2["Those locks join the check"]
  end
  A5 --> P["Last: shared preset stops lock-only edits<br/>(sonic-pipelines)"]
  H5 --> P
  G2 --> P
```

Once step 1 merges, Renovate rebuilds sonic-buildimage#31331 correctly.

### 8. SAI API

No change.

### 9. Configuration and management

No CLI, YANG or Config DB change.

To change a Python version, a developer edits the one `.in` that pins it and runs the command in the lock's header. The lock check prints that command when it is forgotten.

### 10. Warmboot and Fastboot Design Impact

No impact. No code on the boot path changes.

### 11. Memory Consumption

No increase. Packages installed twice are installed once.

### 12. Restrictions/Limitations

| Limitation | Effect |
|------------|--------|
| Build tools move on lock maintenance | `wheel`, `setuptools`, `pytest` and `installer` carry no version in a `.in`, so a lock refresh moves them, sometimes across a major. Each refresh is a reviewed pull request, as the dependency hygiene HLD sets for `master` |
| A new copy of a pin is not yet caught | Nothing stops a version being added to a second `.in` until the duplicate check in [14](#14-openaction-items) lands |
| Renovate's uv is not pinned | The check pins uv; Renovate runs the newest. A uv release that changes its output fails Renovate's lock pull requests until the pinned uv moves |
| Generated locks outside this design | The four `runtime_lock` locks and `docker-snmp` join only once their generators write a readable header |
| Release branches | Unchanged; see [2](#2-scope) |

### 13. Testing Requirements/Design

#### 13.1 Unit Test cases

| Test | Method |
|------|--------|
| Generators change no versions | Every lock regenerated from its new header is byte-identical to `master`, with two uv versions and an empty cache |
| The check catches a stale lock | `tools/bazel/tests/python_locks_test.py`, and a probe that fails each of: a hand edit to a pinned version, a `.in` edit without regenerating, an edit to a `.in` shared by two locks, a header option written with a space, a lock with no header, a package added to a `.in`. A clean tree passes |
| One `.in` per pin | A full local Renovate run reproduces sonic-buildimage#31331 on `master`. On the branch, the `wheel` security update regenerates both locks that hold `wheel`, and a `pytest` update edits one `.in` and regenerates both locks that hold it |
| A universal lock serves every architecture | The universal host lock matches separate amd64 and arm64 compiles |
| No package has two installers | The overlap check fails on an image with a Debian `python3-*` package a lock also lists |

#### 13.2 System Test cases

| Test | Method |
|------|--------|
| Bazel is unaffected | The Bazel tests that use these locks give the same results before and after each step |
| Images build and work | `Azure.sonic-buildimage` and the existing regression suite on each pull request |
| Make and Bazel agree | After step 4, `pip3 freeze` in a Make-built container matches the lock |

### 14. Open/Action items

| # | Item | Touches | Suggested owner |
|---|------|---------|-----------------|
| 1 | Make the lock check a required status check on `master` | Branch protection | `sonic-buildimage` maintainers |
| 2 | Write a readable `uv pip compile` header from the `runtime_lock` generator | `sonic-build-infra` | `sonic-build-infra` maintainers |
| 3 | Fail the lock check when two `.in` files of one lock pin the same package | `sonic-buildimage` | Author |
| 4 | Group coupled Python packages in `renovate.json` | `sonic-buildimage` | Author |
| 5 | Stop lock-only edits in the shared preset, after 2 | `sonic-pipelines` | `sonic-pipelines` maintainers |
