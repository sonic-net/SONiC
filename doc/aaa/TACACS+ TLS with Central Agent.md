# TACACS+ TLS with Central Agent

## Table of Content

- [TACACS+ TLS with Central Agent](#tacacs-tls-with-central-agent)
  - [Table of Content](#table-of-content)
  - [1. Revision](#1-revision)
  - [2. Scope](#2-scope)
  - [3. Definitions/Abbreviations](#3-definitionsabbreviations)
  - [4. Overview](#4-overview)
  - [5. Requirements](#5-requirements)
    - [5.1 Functional Requirements](#51-functional-requirements)
    - [5.2 Security Requirements](#52-security-requirements)
    - [5.3 Configuration and Management Requirements](#53-configuration-and-management-requirements)
    - [5.4 Scalability and Performance Requirements](#54-scalability-and-performance-requirements)
    - [5.5 Backward Compatibility Requirements](#55-backward-compatibility-requirements)
    - [5.6 Serviceability Requirements](#56-serviceability-requirements)
    - [5.7 Exemptions and Not Supported Items](#57-exemptions-and-not-supported-items)
  - [6. Architecture Design](#6-architecture-design)
    - [6.1 Existing SONiC TACACS+ Architecture](#61-existing-sonic-tacacs-architecture)
    - [6.2 Proposed Central Agent Architecture](#62-proposed-central-agent-architecture)
    - [6.3 Component Responsibilities](#63-component-responsibilities)
    - [6.4 Repositories and Modules](#64-repositories-and-modules)
  - [7. High-Level Design](#7-high-level-design)
    - [7.1 Feature Type and Deployment Model](#71-feature-type-and-deployment-model)
    - [7.2 Existing Consumer Proxy Path](#72-existing-consumer-proxy-path)
    - [7.3 TACACS+ TLS Transport](#73-tacacs-tls-transport)
    - [7.4 TLS Credential Choices](#74-tls-credential-choices)
    - [7.5 Single Connection Model](#75-single-connection-model)
    - [7.6 Ordered Failover and Recovery](#76-ordered-failover-and-recovery)
    - [7.7 Native UDS Interface](#77-native-uds-interface)
    - [7.8 SONiC ConfigDB Integration](#78-sonic-configdb-integration)
    - [7.9 Secret and Certificate Material](#79-secret-and-certificate-material)
    - [7.10 Error Handling](#710-error-handling)
    - [7.11 Serviceability and Debug](#711-serviceability-and-debug)
    - [7.12 Container Packaging and Runtime Dependencies](#712-container-packaging-and-runtime-dependencies)
  - [8. SAI API](#8-sai-api)
  - [9. Configuration and Management](#9-configuration-and-management)
    - [9.1 Manifest](#91-manifest)
    - [9.2 CLI and Configuration Model Enhancements](#92-cli-and-configuration-model-enhancements)
    - [9.3 Config DB Enhancements](#93-config-db-enhancements)
    - [9.4 Logs, Counters, and Show Commands](#94-logs-counters-and-show-commands)
  - [10. Warmboot and Fastboot Design Impact](#10-warmboot-and-fastboot-design-impact)
    - [10.1 Warmboot and Fastboot Performance Impact](#101-warmboot-and-fastboot-performance-impact)
  - [11. Memory Consumption](#11-memory-consumption)
  - [12. Restrictions/Limitations](#12-restrictionslimitations)
  - [13. Testing Requirements/Design](#13-testing-requirementsdesign)
    - [13.1 Unit Test Cases](#131-unit-test-cases)
    - [13.2 System Test Cases](#132-system-test-cases)
    - [13.3 Security Test Cases](#133-security-test-cases)
    - [13.4 sonic-mgmt Test Plan](#134-sonic-mgmt-test-plan)
    - [13.5 Backward Compatibility and Regression Tests](#135-backward-compatibility-and-regression-tests)
  - [14. Open/Action Items](#14-openaction-items)
  - [15. References](#15-references)

## 1. Revision

| Rev | Date | Author | Change Description |
| --- | --- | --- | --- |
| 0.1 | 2026-05-14 | Rodney Persky | Initial split HLD for TACACS+ TLS, single connection mode, and central client agent architecture. |
| 0.2 | 2026-06-25 | Rodney Persky | Refocus on KubeSONiC-managed local forwarding, separate TLS ConfigDB tables, loopback compatibility, and native UDS integration surface. |
| 0.3 | 2026-07-31 | Rodney Persky | Finalize the first schema contract: EPSK-only TLS rows, opaque credential IDs, higher-first priority, deterministic collision rules, and restart-required forwarder changes. |

## 2. Scope

This document describes the high-level design for adding TACACS+ over TLS to SONiC through a local TACACS+ central agent. The central agent is packaged as a KubeSONiC-managed feature container that operates a TACACS+ proxy service for existing SONiC TACACS+ consumers and a gRPC forwarding service for new components. The goal is to improve management-plane TACACS+ transport security while minimizing changes to the SONiC root OS and existing AAA plugins.

The scope includes the following areas:

| Area | Included scope |
| --- | --- |
| Upstream transport | Support TACACS+ over TCP and TACACS+ over TLS 1.3, with TLS mode following [RFC 9887](https://datatracker.ietf.org/doc/rfc9887/). |
| TLS credentials | The first schema supports TLS 1.3 external pre-shared keys (EPSKs). Certificate-authenticated TLS and mTLS remain roadmap transport capabilities and require a later schema revision after ACMS object semantics are reviewed. |
| Existing consumers | Support a local loopback TACACS+ TCP listener for existing SONiC code that already uses native TACACS+ libraries, so upstream transport can move to TLS without replacing PAM, shell, audit, accounting, or CLI integrations. |
| Native IPC | Support a local UDS IPC surface for new SONiC code, or for components written in languages that have gRPC/protobuf support but do not have native TACACS+ libraries. |
| Connection model | Support a single connection model where the central agent reuses an upstream TACACS+ connection for multiple TACACS+ sessions when supported by the server, while preserving dedicated per-request connections for existing TACACS+ deployments that require them. |
| Deployment model | Introduce a KubeSONiC-managed central-agent container per SONiC compute device or SONiC OS instance that owns upstream transport, TLS state, connection reuse, and failover. |
| Configuration isolation | Read TLS-capable upstream TACACS+ server configuration from new SONiC CONFIG_DB tables that are not consumed by existing SONiC TACACS+ components. |
| Compatibility view | Use the existing `TACPLUS|global` and `TACPLUS_SERVER|*` rows only for the compatibility path seen by existing SONiC TACACS+ consumers, including a loopback server entry followed by optional existing non-TLS fallback servers during migration. |
| Feature boundaries | Make Unix domain socket IPC available through the forwarding service, while adding SONiC component integrations only when a component requires the direct IPC contract. |
| Review scope | Define configuration, management, serviceability, testing, and approval requirements for this feature. |

This document does not propose changes to authentication, command authorization, accounting coverage, or current root OS AAA plugins.

## 3. Definitions/Abbreviations

| Term | Meaning |
| --- | --- |
| AAA | Authentication, Authorization, and Accounting. |
| Central agent | KubeSONiC-managed local service that operates a TACACS+ proxy service and a gRPC forwarding service for SONiC TACACS+ consumers, while owning upstream TCP/TLS transport, connection reuse, server selection, and failover. |
| CONFIG_DB | SONiC Redis-backed configuration database, database index 4. |
| gRPC | Google Remote Procedure Call framework used here only for host-local IPC over UDS. |
| IPC | Inter-process communication. |
| KubeSONiC | SONiC deployment model where Kubernetes manages selected SONiC feature containers through manifests while SONiC keeps control of when a feature starts or stops. |
| Existing TACACS+ consumer | Existing SONiC host component that reads `TACPLUS` and `TACPLUS_SERVER` configuration and sends TACACS+ over TCP without understanding TACACS+ TLS fields. |
| Forwarding service | Central-agent downstream interface that exposes the gRPC/protobuf IPC contract over a host-local Unix domain socket for new SONiC components, then relays requests to the selected upstream TACACS+ server over TCP or TLS. |
| Proxy service | Central-agent downstream interface that accepts TACACS+ over a host-local loopback TCP listener for existing SONiC TACACS+ consumers, then relays requests to the selected upstream TACACS+ server over TCP or TLS. |
| Loopback TACACS+ server | Compatibility `TACPLUS_SERVER` entry, such as `127.0.0.1` or `::1`, used by existing SONiC TACACS+ consumers to reach the central agent's proxy service first. |
| mTLS | Mutual TLS, where both client and server present TLS certificates. |
| protobuf | Protocol Buffers schema language and encoding used for the local IPC contract. |
| PSK | Pre-shared key. In this document it means TLS 1.3 PSK unless otherwise specified. |
| SAI | Switch Abstraction Interface. |
| Single connection | TACACS+ operating model where one upstream transport connection carries multiple sessions identified by TACACS+ session ID. |
| TACACS+ | Terminal Access Controller Access-Control System Plus, as specified by RFC 8907. |
| TLS | Transport Layer Security. |
| Transport-security mode | The selected TACACS+ server connection mode over TCP: plain TCP/shared-secret, TLS server authentication, mTLS, or TLS PSK. |
| UDS | Unix domain socket. UDS is the native host-local IPC surface for integrations that use gRPC/protobuf instead of a native TACACS+ client library. |
| YANG | Data modeling language used for network configuration models. |

## 4. Overview

TACACS+ ([RFC 8907](https://datatracker.ietf.org/doc/rfc8907/)) protects its payload with an MD5-derived keystream XORed over the packet body and keyed by the shared secret. RFC 8907 calls this "obfuscation" rather than encryption and states plainly that it provides no confidentiality, integrity, or replay protection: the shared secret is reused across every session, the 12-byte packet header travels in clear text, and the construction is cryptographically weak. The standards-based remedy is to carry TACACS+ inside a modern transport, and [RFC 9887](https://datatracker.ietf.org/doc/rfc9887/), *TACACS+ over TLS 1.3*, was approved in December 2025 to define exactly that profile. This HLD brings RFC 9887 to SONiC.

The practical constraint is that SONiC's existing TACACS+ consumers — PAM, shell, audit, accounting, and CLI — speak shared-secret TACACS+ over TCP and have no notion of TLS. Adding TLS to each of them would be a large, high-risk change spread across the root OS. This design avoids that: an optional local central agent terminates the existing consumers' TACACS+ over loopback, exactly as any TACACS+ server does today, and owns upstream TLS, credential handling, connection reuse, server selection, and failover in one place. Upstream transport modernizes while the consumer model, configuration paths, and fallback behavior stay intact.

The HLD delivers the following outcomes:

- **Centralized TACACS+ proxying.** Existing consumers send to the central agent, which owns upstream server selection, transport security, connection management, and failover, as described in the [feature deployment model (Section 7.1)](#71-feature-type-and-deployment-model) and [existing-consumer proxy path (Section 7.2)](#72-existing-consumer-proxy-path).
- **Transport modernization without component rewrites.** PAM, shell, audit, accounting, and CLI keep their current path while the agent forwards to existing TCP servers or new TLS servers, as described in the [TACACS+ TLS transport (Section 7.3)](#73-tacacs-tls-transport).
- **Reversible migration.** Deployments place the agent first, keep non-TLS servers as fallback, and return to existing behavior if the feature is disabled, absent, or deprioritized, following the [backward compatibility requirements (Section 5.5)](#55-backward-compatibility-requirements) and [error handling (Section 7.10)](#710-error-handling).
- **TLS credential roadmap.** The first schema enables TLS 1.3 EPSK with protected opaque references. Certificate validation and mTLS remain transport capabilities planned for a later ACMS-backed schema revision, as described in [TLS credential choices (Section 7.4)](#74-tls-credential-choices) and [secret and certificate material (Section 7.9)](#79-secret-and-certificate-material).
- **Optional native IPC.** New components can use protected local UDS IPC when a gRPC/protobuf API fits better than a TACACS+ library; existing components need not adopt it, as described in the [native UDS interface (Section 7.7)](#77-native-uds-interface).
- **Resilience and scale.** Persistent upstream connections, dedicated-connection mode, ordered failover, preferred-server recovery, and runtime configuration reload, as described in the [single connection model (Section 7.5)](#75-single-connection-model), [ordered failover and recovery (Section 7.6)](#76-ordered-failover-and-recovery), and [SONiC ConfigDB integration (Section 7.8)](#78-sonic-configdb-integration).
- **Operational visibility and test coverage.** Logs, counters, show-command state, TLS validation and failover status, and coverage across unit, system, security, compatibility, and boot scenarios, as described in [serviceability and debug (Section 7.11)](#711-serviceability-and-debug), [logs, counters, and show commands (Section 9.4)](#94-logs-counters-and-show-commands), and [testing requirements (Section 13)](#13-testing-requirementsdesign).

This feature targets **Alpha** maturity under the [SONiC feature quality definition](../guidelines/SONiC%20feature%20quality%20definition.md): it is disabled by default in CONFIG_DB, ships with unit tests aligned to code coverage, and carries a sonic-mgmt test plan prepared for review, as described in the [sonic-mgmt test plan (Section 13.4)](#134-sonic-mgmt-test-plan). It adds no SAI or platform-vendor dependency and must not degrade existing AAA behavior when disabled.

## 5. Requirements

### 5.1 Functional Requirements

| Area | Requirement |
| --- | --- |
| Compatibility baseline | The implementation shall support existing TACACS+ shared-secret operation for compatibility with current TACACS+ deployments. |
| Upstream TLS transport | The implementation shall support TACACS+ over TLS 1.3 for upstream server communication. |
| TLS credential choices | The first implementation shall support TLS 1.3 EPSK using a distinct PSK identity, opaque protected-secret object ID, handshake hash, and key-exchange policy. Certificate-authenticated TLS and mTLS shall not be accepted by the first ConfigDB schema. |
| TLS library capability | The implementation shall include TLS library support for every TLS credential choice, PSK key exchange policy, and configured PSK-DHE group that the configuration accepts. |
| TLS validation | The implementation shall validate the populated TLS credential choice and reject incomplete TLS identity or trust material. |
| Deployment | The central agent shall run as a KubeSONiC-managed container when KubeSONiC is available for the target deployment. |
| Proxy listener | The proxy use case shall expose a host-local TACACS+ TCP listener on loopback for existing SONiC TACACS+ consumers. |
| Native IPC | The native IPC use case shall expose a UDS endpoint for SONiC components that require a direct gRPC/protobuf API. |
| Existing consumers | Existing SONiC TACACS+ consumers shall not need to implement TLS, read TLS fields, or call UDS IPC when they use the proxy path. |
| Compatibility server list | The compatibility `TACPLUS_SERVER` list shall allow a loopback entry as the first server and existing non-TLS servers as later fallback entries. |
| Upstream configuration source | The central agent shall read upstream TLS-capable TACACS+ server configuration from new ConfigDB keys that are not consumed by existing SONiC TACACS+ components. |
| Upstream server ordering | The implementation shall support multiple upstream TACACS+ servers using the priority order configured across filtered TCP candidates and TLS candidates. |
| Failover | The implementation shall prefer the first healthy server and fail over to later servers when the preferred server is not reachable. |
| Recovery | The implementation shall periodically probe the preferred server while failed over and return traffic to it when it recovers. |
| Persistent connection reuse | The implementation shall support a single connection model where one service-owned upstream connection can carry multiple TACACS+ sessions. |
| Dedicated connection mode | The implementation shall support a dedicated connection mode for deployments that require one upstream connection per request. |
| Proxy preservation | The proxy path shall preserve current SONiC PAM, shell, audit, accounting, and CLI modules without requiring their replacement; this is a core requirement of the proxy service design. |

### 5.2 Security Requirements

| Area | Requirement |
| --- | --- |
| TLS server authentication | TLS connections shall authenticate the upstream TACACS+ server according to the configured TLS credential choice. |
| Certificate verification | Certificate verification shall be disabled only when an explicitly unsafe diagnostic option is selected. |
| Secret storage | The design shall not store raw TLS private keys or raw PSK material in plaintext CONFIG_DB fields. |
| Credential protection | The feature shall define how certificates, trust anchors, private keys, and PSK material are referenced and protected on the device. |
| Loopback exposure | The loopback TACACS+ listener shall bind only to a host-local address and shall not expose a network-reachable TACACS+ listener. |
| Loopback packet forms | The loopback TACACS+ listener shall support both unobfuscated local TACACS+ packets and obfuscated local TACACS+ packets from existing SONiC consumers. |
| Loopback request handling | For obfuscated local packets, the central agent shall deobfuscate using the loopback server configuration passkey and preserve the TACACS+ message data. |
| Upstream request handling | The central agent shall apply the selected upstream server obfuscation policy before sending the request upstream. |
| Loopback response handling | Responses shall be decoded using the selected upstream policy and re-encoded for the local hop when the local client session uses obfuscation. |
| Obfuscation consistency | The central agent shall keep one obfuscation mode per hop for the whole session. It shall reject a local request whose mode does not match the loopback configuration, and it shall treat an upstream response whose mode does not match the selected upstream policy as a transport failure and disconnect that upstream connection rather than accept a downgraded packet. |
| Native IPC protection | Any native IPC endpoint shall be protected by Unix socket permissions on Linux. |
| Unsafe TLS diagnostics | Unsafe TLS options, such as disabling certificate verification, shall be explicit in configuration and visible in logs and show output. |
| Secret redaction | Sensitive values such as shared secrets, private keys, PSK values, and user passwords shall not be logged or displayed. |

### 5.3 Configuration and Management Requirements

| Area | Requirement |
| --- | --- |
| Feature control | The feature shall be controlled by CONFIG_DB and disabled by default unless explicitly enabled. |
| Existing configuration | Existing `TACPLUS|global` and `TACPLUS_SERVER|*` configuration shall remain valid. |
| Existing rows | Existing `TACPLUS|global` and `TACPLUS_SERVER|*` rows shall not be extended with TLS upstream server fields for the proxy path. |
| New upstream fields | New TLS-related upstream server fields shall be stored under new ConfigDB keys that existing SONiC TACACS+ components do not read. |
| Runtime validation | The central agent shall validate stored upstream TACACS+ configuration against the TACACS+ model used by the implementation before runtime use. |
| YANG mapping priority | New stored CONFIG_DB fields should map cleanly into the TACACS+ YANG model where practical, but isolation from existing SONiC TACACS+ rows has priority for the compatibility path. |
| Save and restore | CLI changes shall preserve save and restore compatibility with configurations from previous releases. |
| CLI row ownership | CLI commands shall manage existing `TACPLUS` and `TACPLUS_SERVER` compatibility rows separately from new `TACPLUS_SERVER_TLS` rows; they shall not transform an existing TCP server row into a TLS server row or a TLS server row into a TCP server row. |
| CLI validation | CLI commands that add or modify a `TACPLUS_SERVER_TLS` row shall validate the resulting TLS server configuration before committing the change. |
| Priority control | Priority changes shall control whether the central agent selects a TCP or TLS upstream candidate first. |
| Credential shape | Each active stored TLS server configuration shall map to one valid YANG security and credential choice. Redundant fields from another credential choice shall be rejected rather than ignored. |
| YANG model contents | YANG model changes shall describe TLS transport, single connection mode, and secret/certificate references, aligned with the TACACS+ YANG model in [RFC 9950](https://datatracker.ietf.org/doc/rfc9950/). |
| Priority-order model | YANG model changes shall preserve upstream TACACS+ server priority ordering, using a SONiC extension to RFC 9950 when needed. |
| Upstream candidate management | The management model shall allow operators to configure TCP and TLS upstream candidates independently. |
| TLS credential management | The first management model shall configure TLS EPSK only. A later reviewed schema revision may add certificate validation and mTLS. |
| TLS PSK management | For PSK, the CLI workflow shall default to PSK-DHE with approved TLS groups, allow optional group constraints, and allow explicit PSK-only interop mode. |
| Connection mode selection | The management model shall allow operators to select persistent connection reuse or dedicated per-request connections. |
| Compatibility workflow | The management workflow shall configure the existing `TACPLUS_SERVER` compatibility list separately from the new upstream server list so existing consumers can use loopback first and non-TLS fallback servers later. |

### 5.4 Scalability and Performance Requirements

| Area | Requirement |
| --- | --- |
| Handshake reduction | The central agent shall avoid a new TCP or TLS handshake for every TACACS+ request when persistent single connection mode is enabled. |
| Reconnect control | The central agent shall serialize reconnect attempts per upstream server so concurrent local clients do not create a connection storm. |
| Configuration hot reload | The central agent shall debounce CONFIG_DB updates, re-read upstream TACACS+ configuration, validate the complete effective configuration, and hot-reload affected upstream server state without requiring a service restart. |
| Data plane isolation | TLS and failover behavior shall not be in the switching data plane path. |
| SAI isolation | The feature shall not add SAI dependencies or data plane dependencies. |

### 5.5 Backward Compatibility Requirements

| Area | Requirement |
| --- | --- |
| Existing AAA workflows | Existing TACACS+ authentication, authorization, accounting, and local fallback configuration shall continue to operate when the central agent is disabled, absent, or not selected by TACACS+ server priority. |
| Existing rows | Existing `TACPLUS|global` and `TACPLUS_SERVER|*` rows shall continue to map only to existing shared-secret TACACS+ behavior. |
| Downgrade and disable | Downgrading or disabling the feature shall not require existing SONiC TACACS+ consumers to parse or ignore TLS fields because upstream TLS configuration is stored in separate tables. |
| Existing CLI | Existing SONiC CLI commands shall continue to work unless explicitly changed and documented. |
| Operator rollback | Device administrators shall be able to disable the KubeSONiC-managed central agent and return to the existing SONiC TACACS+ path. |
| Save and restore | Configuration save and restore across upgrade and downgrade paths shall be documented and tested. |

### 5.6 Serviceability Requirements

| Area | Requirement |
| --- | --- |
| Logs | The central agent shall log upstream connection state changes, failover decisions, TLS validation failures, configuration parse errors, and local listener errors. |
| Operator diagnostics | The feature shall provide show commands or equivalent diagnostics for container health, local listener health, configured upstream server state, active failover target, and counters. |
| Test visibility | The feature shall expose enough information for sonic-mgmt tests to determine whether TCP, TLS credential choices, PSK key exchange and group selection, failover, and single connection paths are active. |

### 5.7 Exemptions and Not Supported Items

| Area | Exemption or unsupported item |
| --- | --- |
| SAI | This HLD does not propose any SAI API change. |
| Platform APIs | This HLD does not require switch ASIC or platform vendor API changes. |
| Existing TACACS+ implementation | This HLD does not remove the existing SONiC TACACS+ implementation. |
| Command authorization coverage | This HLD does not change command authorization coverage. |
| Shell enforcement | This HLD does not introduce shell command interception or host session enforcement. |
| Existing component IPC | This HLD does not require native UDS integration with PAM, shell, audit, accounting, or CLI components. |
| TLS raw public key | Raw public key TLS server authentication is not supported by this design. |

## 6. Architecture Design

### 6.1 Existing SONiC TACACS+ Architecture

Existing SONiC TACACS+ workflows integrate with Linux login services and SONiC AAA configuration. In simplified form, host-side TACACS+ consumers use TACACS+ settings derived from CONFIG_DB to communicate with configured TACACS+ servers.

```text
+----------+        +--------------------+        +--------------+
| PAM/AAA  | -----> | SONiC TACACS+      | -----> | TACACS+      |
| consumer |        | configuration      |        | server       |
+----------+        +--------------------+        +--------------+
```

This architecture continues to work for existing shared-secret deployments and remains the compatibility baseline.

### 6.2 Proposed Central Agent Architecture

The proposed architecture adds a KubeSONiC-managed central agent between local SONiC consumers and upstream TACACS+ servers. Existing consumers continue to read `TACPLUS|global` and `TACPLUS_SERVER|*` so they reach the central agent's loopback listener first. The central agent reads those same existing tables for non-TLS upstream candidates, plus the new `TACPLUS_FORWARDER` and `TACPLUS_SERVER_TLS` tables for its local listener settings and TLS upstream servers.

```text
+----------------+        TCP to loopback        +----------------------+       TCP/TLS      +--------------+
| Existing PAM / | ----------------------------> | KubeSONiC-managed    | =================> | TACACS+      |
| AAA consumer   |        (proxy service)        | central agent        | <================= | server       |
+-------+--------+                               |                      |                    +--------------+
        |                                        |                      |
        |              +----------------+        |                      |
        |              | New            | gRPC   |                      |
        |              | integration    | -----> |                      |
        |              +----------------+ (UDS)  +----------+-----------+
        |                                                   |
        | reads existing compatibility rows                 | reads upstream and forwarder rows
        v                                                   v
      +-------------------------+                    +-------------------------------+
      | TACPLUS and             |                    | TACPLUS, TACPLUS_SERVER,      |
      | TACPLUS_SERVER          |                    | TACPLUS_FORWARDER and         |
      | compatibility tables    |                    | TACPLUS_SERVER_TLS            |
      +-------------------------+                    | tables in CONFIG_DB           |
                                                     +-------------------------------+
```

The compatibility `TACPLUS_SERVER` list places the loopback listener first. Existing non-TLS servers may remain later in the list so the current SONiC TACACS+ path can fall back during migration if the local listener is unavailable or if confirmed existing client behavior treats a local service error as a server failure.

The central agent exposes two downstream interfaces toward local clients: a TACACS+ proxy service on a loopback TCP listener for existing SONiC consumers, and a gRPC forwarding service on a Unix domain socket for new components. Both interfaces hand requests to the central agent's single upstream engine for server selection, TLS, connection reuse, and failover.

The central agent can serve multiple local consumers without each local consumer opening its own upstream TACACS+ connection. It also isolates the TLS upstream server configuration from existing SONiC components that cannot distinguish TLS and non-TLS server entries.

### 6.3 Component Responsibilities

| Component | Responsibility | Lifetime |
| --- | --- | --- |
| Central agent | Operates the TACACS+ proxy service for existing SONiC consumers on loopback and the gRPC forwarding service for native UDS clients, reads upstream TACACS+ configuration, opens upstream TCP/TLS connections, and performs ordered failover. | Feature container managed through KubeSONiC and SONiC feature control. |
| Existing SONiC TACACS+ consumer | Sends TACACS+ requests to the first reachable server in `TACPLUS_SERVER`, normally the loopback listener when using the proxy path. Examples include PAM, AAA, CLI, shell, audit, or accounting integrations as applicable. | Existing service or one-shot process. |
| Configuration model mapper | Parses and validates TACACS+ YANG or CONFIG_DB input and maps it into runtime upstream server configuration. | Library or service module. |
| SONiC CONFIG_DB adapter | Maps new SONiC ConfigDB upstream tables into the runtime configuration model and optionally reads existing compatibility rows for diagnostics. | Library or service module. |
| Diagnostic TACACS+ client | Sends test TACACS+ requests to the loopback listener, directly to an upstream server, or through a native IPC interface. | One-shot command. |
| Native client integration | Optional integration where selected SONiC consumers call a local UDS IPC contract instead of using the loopback TACACS+ compatibility path. | Service or module change. |

### 6.4 Repositories and Modules

The expected SONiC implementation requires changes in the following areas:

| Repository or area | Expected change |
| --- | --- |
| SONiC doc repository | This HLD and any related test plan documentation. |
| sonic-buildimage or KubeSONiC integration path | Provide the minimal feature metadata, service control, and container deployment integration required for a KubeSONiC-managed feature. Exact root OS changes should be kept small and reviewed for backport feasibility. |
| sonic-utilities | CLI changes for configuring the loopback compatibility entry, upstream TACACS+ TLS tables, and show commands, if accepted by review. |
| sonic-yang-models | YANG changes for upstream TLS transport fields, single connection mode, secret/certificate references, and priority-order preservation for the new upstream tables. |
| sonic-mgmt | Test plan and automated tests for KubeSONiC deployment, loopback compatibility, configuration, TLS, failover, and rollback. |
| Implementation repository or container image source | Source for the central agent, ConfigDB mapping, tests, diagnostic tools, and container integration assets. The source can remain in a separate repository if SONiC consumes it through a reviewed container image, source import, submodule, or approved package source. |

## 7. High-Level Design

### 7.1 Feature Type and Deployment Model

The feature is an optional KubeSONiC-managed SONiC feature controlled by the SONiC `FEATURE` table, KubeSONiC deployment labels, and TACACS+ CONFIG_DB state. The runtime service is delivered as a container image managed through KubeSONiC. It is not a SAI feature and does not require changes to switch ASIC programming.

The service scope is one central agent per SONiC compute device or SONiC OS instance. It is not a chassis-wide singleton across multiple compute devices and is not a per-ASIC service. The design assumes the container can access the local Redis-backed CONFIG_DB and credential provisioning mechanisms, such as ACMS or equivalent protected credential storage, through SONiC-approved mounts or APIs.

KubeSONiC is selected because it provides the feature-container boundary for the central agent that owns upstream transport, TLS state, connection reuse, and failover. The root OS work should stay limited to the minimum feature metadata, CLI/schema integration, and host-loopback exposure required for the container to participate in existing SONiC TACACS+ workflows.

If a target deployment cannot run KubeSONiC-managed feature containers, that deployment requires a separate approval path. A built-in host service or Debian package fallback changes the deployment model and ownership boundary and is not the design target for this HLD.

### 7.2 Existing Consumer Proxy Path

The proxy service uses a host-local TACACS+ TCP listener as the compatibility surface for existing SONiC TACACS+ consumers. Existing consumers continue to use the current `TACPLUS|global` and `TACPLUS_SERVER|*` configuration. Operators configure the loopback listener as the first TACACS+ server, with existing non-TLS servers retained later in the list when migration fallback is desired.

```text
Existing SONiC consumer
  -> TACACS+ over TCP to 127.0.0.1 or ::1
  -> KubeSONiC-managed central agent
  -> TACACS+ over TCP or TACACS+ over TLS to configured upstream servers
```

The local listener accepts TACACS+ packets from existing consumers on loopback. Obfuscation handling follows the ConfigDB integration rules in this HLD. The proxy preserves the TACACS+ message data but may rewrite TACACS+ session IDs to avoid collisions between local client components, so it treats TACACS+ shared-secret obfuscation as hop-local: local-hop obfuscation uses the loopback server configuration passkey, and upstream-hop obfuscation uses the selected upstream server configuration.

The KubeSONiC deployment must make the listener reachable from the host network namespace at the configured loopback address and TCP port. A pod-local `127.0.0.1` listener is not sufficient because existing PAM, shell, audit, accounting, and CLI components run in the SONiC host context. The exact mechanism, such as host networking or an approved host-local port exposure pattern, requires KubeSONiC review.

When the local listener is unavailable, existing SONiC TACACS+ clients should be able to try later non-TLS servers in the current `TACPLUS_SERVER` priority list according to existing client failover behavior. The central agent must avoid converting upstream transport outages into authentication denials when fallback is configured; it should surface local service failure in a form that the existing clients treat as a server failure. The exact failover trigger must be confirmed against existing SONiC TACACS+ client behavior and covered by sonic-mgmt tests.

### 7.3 TACACS+ TLS Transport

The central agent uses TCP for all upstream TACACS+ server communication. This HLD uses transport-security mode to distinguish plain TACACS+ over TCP from TACACS+ over TLS 1.3 on TCP:

1. Plain TACACS+ over TCP using the [RFC 8907](https://datatracker.ietf.org/doc/rfc8907/) shared-secret obfuscation model.
2. TACACS+ over TLS 1.3 on TCP using the [RFC 9887](https://datatracker.ietf.org/doc/rfc9887/) profile. The first ConfigDB schema uses TLS 1.3 EPSK; certificate-backed modes require a later schema revision.

When certificate-backed TLS is enabled, the central agent validates the server certificate using configured trust anchors and the configured server name. SNI is independent of the selected TLS credential choice and shall be sent when enabled and when a server domain name is configured, including TLS PSK deployments where the server uses SNI for virtual hosting or PSK selection. A server entry from `TACPLUS_SERVER` uses plain TACACS+ over TCP. A server entry from `TACPLUS_SERVER_TLS` uses TACACS+ over TLS.

The first-version TLS transport contract includes only inputs consumed end to end. Fields not listed here are rejected instead of accepted and ignored:

| Input | Purpose |
| --- | --- |
| Server table | Select plain TCP from `TACPLUS_SERVER` or TLS over TCP from `TACPLUS_SERVER_TLS`. |
| `tcp_port` | Select the TCP port for the target transport-security mode. TLS examples in this HLD use port 449. |
| `domain_name` | Optional SNI server name. When absent, SNI is not sent. |
| `sni_enabled` | Enable SNI using `domain_name`; it requires a non-empty `domain_name`. |
| `single_connection` | Request persistent connection reuse when the server supports it. |
| `psk_identity` | Required external PSK identity. It is distinct from the secret-object reference. |
| `psk_secret_ref` | Required opaque EPSK object ID matching `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`. It is never a path. |
| `psk_hash` | EPSK handshake hash, `sha-256` by default or `sha-384`. The implementation derives matching TLS 1.3 cipher suites from this value. |
| `psk_key_exchange` | `psk-dhe` by default or explicit `psk-only` for interoperability. |
| `psk_key_exchange_groups` | Optional colon-separated approved group preference list for `psk-dhe`. Absence uses the implementation's preferred group list. It is forbidden with `psk-only`. |

The existing shared-secret `passkey` remains valid for the local compatibility hop, for plain TCP upstream servers, and for deployments where the TACACS+ server still requires a TACACS+ shared secret inside the TLS-protected channel.

### 7.4 TLS Credential Choices

The first schema has one TLS credential choice: EPSK. ConfigDB stores a distinct external identity and opaque EPSK object ID. It never stores an EPSK path or value. The SONiC credential provider validates the ID and resolves it beneath `/etc/sonic/tacacs/credentials/epsk`.

The configuration model shall make these modes explicit:

| Mode | Required material |
| --- | --- |
| TLS server authentication | Deferred from the first ConfigDB schema pending ACMS object-ID and stable-link review. |
| mTLS | Deferred from the first ConfigDB schema pending ACMS certificate/key object review. |
| TLS PSK | Required PSK identity, opaque `psk_secret_ref`, handshake hash, and key-exchange policy. |

When a later schema revision enables certificate-backed modes, certificate and key encodings and ACMS link semantics must be reviewed and documented before those fields are accepted.

The first `TACPLUS_SERVER_TLS` schema does not accept a TACACS+ `passkey`. Existing `TACPLUS` and `TACPLUS_SERVER` compatibility rows retain their current shared-secret behavior.

The PSK key exchange policy is a PSK sub-mode, not a separate TLS credential choice. Stored configuration defaults `psk_key_exchange` to `psk-dhe`. When `psk-dhe` is active, an absent group list uses the implementation's preferred groups and a present list constrains their order. PSK-only mode requires explicit `psk_key_exchange` value `psk-only` and must not include `psk_key_exchange_groups`.

The implementation shall reject incomplete or unsupported TLS configurations. A PSK identity without an opaque secret reference fails validation. Certificate, mTLS, cipher-suite override, certificate-verification override, and TLS-row `passkey` fields are unknown to the first schema and are rejected rather than ignored.

### 7.5 Single Connection Model

In single connection mode, the central agent reuses an upstream connection for multiple TACACS+ sessions. TACACS+ packets are routed by session ID so simultaneous local clients can share a connection without opening a new upstream TCP or TLS connection for every request.

```text
+----------+   loopback TACACS+   +------------------+      one TLS connection
| client A | -------------------> |                  | =======================>
+----------+                      |  central agent   |      TACACS+ server
+----------+   loopback TACACS+   |                  | <=======================
| client B | -------------------> |                  |      multiplexed by
+----------+                      +------------------+      session ID
```

Dedicated connection mode remains available. In dedicated mode, a request uses its own upstream connection. This mode is required for compatibility with servers or deployments that do not support persistent single connection operation.

### 7.6 Ordered Failover and Recovery

The central agent maintains upstream server state. The preferred upstream server is the first healthy server in the priority order configured by the new upstream ConfigDB tables. When the service maps SONiC upstream rows into the RFC 9950-based model used internally, the implementation must preserve that SONiC priority order, using a SONiC YANG extension when the base RFC 9950 model does not carry the needed ordering field. If the preferred upstream server fails, the service tries the next upstream server. While using a backup server, the service periodically probes the preferred server and moves traffic back when it recovers.

The service shall serialize reconnect attempts for each upstream server. If multiple local requests arrive while a reconnect is in progress, one reconnect attempt is performed and the other requests wait for the result.

### 7.7 Native UDS Interface

Native UDS IPC is the direct host-local API for SONiC components that need a gRPC/protobuf interface instead of the loopback TACACS+ proxy. Existing SONiC TACACS+ consumers remain on the loopback TACACS+ compatibility path unless a component owner chooses to integrate with UDS, so TLS can be introduced without replacing PAM, shell, audit, accounting, or CLI TACACS+ integrations.

Selected local clients may communicate with the forwarding service through gRPC over a Unix domain socket. The default Linux endpoint would be a protected path such as `/run/tacacs.sock` or a SONiC-approved equivalent. Network IPC between compute devices remains out of scope.

The IPC schema shall be defined with protobuf so clients can be written in the language most natural for each SONiC component. gRPC is used only as a host-local IPC mechanism in this design; the upstream TACACS+ server protocol remains TACACS+ over TCP or TACACS+ over TLS on TCP.

The candidate IPC service exposes unary request/response methods for TACACS+ authentication, accounting, and authorization operations. Each request carries the local user/session context and operation-specific fields, such as password material for login authentication, command accounting arguments, or authorization arg-value pairs. The service selects an upstream server, opens or reuses the upstream TACACS+ connection, applies failover, and returns either the TACACS+ server response or a structured service error with retry guidance.

The candidate IPC scope is limited as follows:

| Operation | IPC scope |
| --- | --- |
| Authentication | Password-based unary request. The service uses the configured SONiC TACACS+ authentication type, such as PAP or ASCII, and does not expose an arbitrary interactive challenge loop to local clients in the native IPC contract. CHAP, MS-CHAP, password-change flows, and TACACS+ FOLLOW handling remain out of scope unless a later HLD expands them. |
| Accounting | Unary request for command accounting. The local client supplies the user/session context, command, and command arguments, and the service returns the upstream accounting result or a structured service error. |
| Authorization | Unary request for command or service authorization. The local client supplies the user/session context, privilege level, and arg-value pairs, and the service returns the upstream authorization result, including any returned arg-value pairs, or a structured service error. |

The candidate IPC contract has the following shape:

```text
service TacacsLocalService
  Authenticate(AuthenticationRequest) -> AuthenticationReply
  Accounting(AccountingRequest)       -> AccountingReply
  Authorization(AuthorizationRequest) -> AuthorizationReply

AuthenticationRequest
  user, port, remote_address, password, authen_service, privilege_level

AuthenticationReply
  result = AuthenticationResponse { server, status, server_message, data }
         | ServiceError { message, server, retriable }

AccountingRequest
  user, port, remote_address, command, command_arguments[]

AccountingReply
  result = AccountingResponse { server, status, server_message, data }
         | ServiceError { message, server, retriable }

AuthorizationRequest
  user, port, remote_address, privilege_level, args[]

AuthorizationReply
  result = AuthorizationResponse { server, status, server_message, args[], data }
         | ServiceError { message, server, retriable }

AuthorizationArg
  name, mandatory, value
```

The socket permissions shall restrict access to trusted local users or groups. Host-side consumers, such as SONiC AAA integration modules, CLI diagnostic tools, or test clients, could use this IPC surface so they do not need to implement upstream TACACS+ packet framing, TLS handling, single connection negotiation, or failover. When the central agent feature is disabled, existing SONiC TACACS+ paths continue to use the current implementation and do not depend on native IPC.

### 7.8 SONiC ConfigDB Integration

Existing SONiC TACACS+ consumers and the central agent share four CONFIG_DB tables: two existing shared-secret tables and two new tables added by this design. The split follows one rule — non-TLS upstream servers stay in the existing tables, while TLS upstream servers and the central agent's own settings live in the new tables — so existing consumers never have to understand TLS fields or filter TLS rows.

| Table | Contents | Read by |
| --- | --- | --- |
| `TACPLUS` | Existing global TACACS+ defaults in the `global` row: authentication type, default timeout, shared-secret `passkey`, and source interface. These defaults apply both to the existing-consumer view and to the non-TLS `TACPLUS_SERVER` upstream candidates. | Existing consumers and the central agent. |
| `TACPLUS_SERVER` | Existing per-server TACACS+ over TCP rows with shared-secret obfuscation only: priority, TCP port, timeout, and `passkey`. During migration this list normally holds the loopback row first and optional non-TLS fallback servers later. | Existing consumers, as their server list, and the central agent, as non-TLS upstream candidates after it filters its own loopback row. |
| `TACPLUS_SERVER_TLS` | New self-contained per-server TACACS+ over TLS rows: TLS port, timeout, optional SNI, single-connection policy, EPSK identity, opaque EPSK object ID, hash, and key-exchange policy. | The central agent only. |
| `TACPLUS_FORWARDER` | New global settings for the central agent itself in the `global` row: the loopback listener address and port and the agent's own operational defaults. | The central agent only. |

The following rules keep these tables consistent:

- Existing `TACPLUS` and `TACPLUS_SERVER` rows shall not contain TLS upstream server fields, so existing consumers never parse or filter TLS rows.
- The central agent draws upstream candidates from both server tables: `TACPLUS_SERVER` rows as TCP candidates after it filters its own loopback row, and `TACPLUS_SERVER_TLS` rows as TLS candidates.
- `TACPLUS|global` and `TACPLUS_FORWARDER|global` are independent. Non-TLS `TACPLUS_SERVER` upstream candidates inherit their global defaults — authentication type, default timeout, and source interface — from `TACPLUS|global`, exactly as existing consumers interpret those rows. `TACPLUS_FORWARDER|global` governs only the central agent itself and does not override those upstream defaults. TLS upstream servers depend on neither global row because each `TACPLUS_SERVER_TLS` row carries its own complete settings.
- Operators add a loopback `TACPLUS_SERVER` row as the first server when they want existing consumers to reach the central agent first.

The central agent combines the filtered TCP server candidates and TLS server candidates using configured priority order. Operators can add a TLS server and promote it above an existing TCP server, or demote the TCP server, so the TLS server is selected first while the TCP server remains available as fallback.

Existing rows such as the following remain valid:

```text
TACPLUS|global
    auth_type   "pap"
    timeout     "5"
    passkey     "shared-secret"
    src_intf    "Management0"

TACPLUS_SERVER|192.0.2.10
    priority    "1"
    tcp_port    "49"
    timeout     "10"
    passkey     "server-secret"
```

The proxy migration view uses those same existing rows with a loopback entry for the central agent, plus a TLS server row for the upstream TLS candidate:

```text
TACPLUS_SERVER|127.0.0.1
  priority    "64"
  tcp_port    "49"
  timeout     "3"
  passkey     "loopback-secret"

TACPLUS_SERVER|192.0.2.10
  priority    "16"
  tcp_port    "49"
  timeout     "10"
  passkey     "upstream-secret"

TACPLUS_SERVER_TLS|192.0.2.20
  priority    "48"
  tcp_port    "449"
  timeout     "10"
  domain_name "tacacs.example.com"
  sni_enabled "true"
  single_connection "true"
  psk_identity "sonic-switch-01"
  psk_secret_ref "tacacs-psk-01"
  psk_hash "sha-256"
  psk_key_exchange "psk-dhe"
  psk_key_exchange_groups "x25519:secp256r1"
```

The proxy does not exchange or synchronize TACACS+ shared-secret obfuscation keys between hops. It terminates TACACS+ obfuscation at the proxy boundary and applies the local-hop and upstream-hop obfuscation policies independently. TACACS+ obfuscation depends on packet header fields, including the session ID, and the proxy may rewrite TACACS+ session IDs to avoid collisions among local client components. Therefore, preserving TACACS+ message data across a proxied session may require deobfuscating and reobfuscating packet bodies rather than forwarding an obfuscated body unchanged.

Obfuscation is a per-hop, per-session invariant, not a per-packet choice. Each hop — the local loopback hop and the upstream hop — has a single obfuscation mode for the whole session, fixed by whether that hop has a shared secret: a configured `passkey` means obfuscated, no `passkey` means cleartext. Within a hop the request and the response must use that one mode. The central agent enforces this in both roles. As the loopback server it expects every local request, and emits every local response, in the local-hop mode, and it rejects a local packet whose mode does not match. As the upstream client it sends the request in the upstream-hop mode and requires the response in the same mode; a response whose obfuscation does not match is a protocol error, so the agent disconnects that upstream connection and treats it as a server failure, which drives failover. The agent never downgrades between obfuscated and cleartext within a hop. The two hops stay independent, so the local-hop mode and the upstream-hop mode can differ.

The flow below follows one request across both hops and shows the error exits taken when a packet does not match the hop mode:

```text
Local TACACS+ request
    |
    v
Local-hop mode is fixed by the loopback passkey
(obfuscated when a passkey is set, otherwise cleartext)
    |
    +--> request mode does not match the local-hop mode
    |       --> reject the local request as a mode mismatch
    |
    v  request mode matches the local-hop mode
Decode the request in the local-hop mode
    |
    v
Select the upstream server; the upstream-hop mode is fixed
by the selected server passkey
    |
    v
Encode the request in the upstream-hop mode and send it
to the upstream TACACS+ server
    |
    v
Receive the upstream response
    |
    +--> response mode does not match the upstream-hop mode
    |       --> protocol error: disconnect the upstream and
    |           treat it as a server failure (drives failover)
    |
    v  response mode matches the upstream-hop mode
Decode the response in the upstream-hop mode
    |
    v
Encode the local response in the local-hop mode
(the same mode as the local request)
    |
    v
Local TACACS+ client
```

When the loopback compatibility row configures a `passkey`, that value is the local-hop TACACS+ obfuscation key for existing local clients that send obfuscated packets to the loopback listener. The loopback `passkey` does not need to match any upstream server `passkey`; each upstream candidate uses its own `passkey` only for the upstream hop when that hop requires TACACS+ shared-secret obfuscation.

The loopback TCP hop is locally sniffable with tools such as tcpdump. Operators choose between obfuscating the loopback hop with the loopback compatibility row `passkey`, which hides local packet contents on that hop, and leaving the loopback hop unobfuscated, which avoids maintaining a local-hop TACACS+ shared secret. This choice is independent of upstream obfuscation and TLS policy because the proxy applies obfuscation per hop. The unobfuscated loopback option keeps a similar practical security posture to current on-box TACACS+ behavior because the protection boundary remains the local device and the upstream connection policy.

The SONiC CLI is not required to expose the full TACACS+ YANG tree directly. CLI and management changes update the existing TCP compatibility rows, new TLS server rows, and forwarder-local row through stable SONiC commands. The central agent validates and maps the combined upstream candidate set before use. This HLD does not propose replacing Redis-backed ConfigDB storage with RFC 7951 JSON or another YANG-backed datastore; RFC 7951 is used here only for the lexical style of values that map to YANG-modeled data.

The upstream model should follow `ietf-system-tacacs-plus` concepts used by the implementation configuration library, including server entries, `server-authentication`, `client-identity`, `client-credentials`, `server-credentials`, and credential references. SONiC-specific extensions are expected where the base RFC 9950 model does not describe SONiC behavior, such as upstream server priority ordering. The service preserves references for reporting and resolves them only when building runtime connection settings.

The central agent reads CONFIG_DB at startup and observes relevant upstream key changes through Redis keyspace notifications. It debounces related changes, re-reads the complete effective upstream TACACS+ configuration, validates it, and hot-reloads affected upstream server state. If the new configuration is invalid, the service keeps the previous valid runtime state when one exists, logs the validation error, and reports the configuration failure in diagnostics.

### 7.9 Secret and Certificate Material

The first implementation keeps certificate ownership and EPSK ownership separate. ACMS continues to own certificate material under `/etc/sonic/credentials`; certificate-authenticated TLS and mTLS remain deferred until their object-ID and stable-link contract is reviewed. The SONiC TACACS+ configuration service owns EPSKs under `/etc/sonic/tacacs/credentials/epsk`.

CONFIG_DB shall not contain raw private key or raw PSK contents. The upstream TACACS+ TLS server row shall contain only references for private key and PSK material that the central agent resolves at runtime:

| Reference | Runtime material |
| --- | --- |
| `trust_anchor_ref` | Deferred; reserved for a later ACMS-backed schema revision. |
| `client_certificate_ref` | Deferred; reserved for a later ACMS-backed schema revision. |
| `client_private_key_ref` | Deferred; reserved for a later ACMS-backed schema revision. |
| `psk_secret_ref` | Opaque object ID resolved only beneath `/etc/sonic/tacacs/credentials/epsk`; never a ConfigDB path. |

Referenced files shall be root-owned, writable only by the provisioning authority, and readable only by the central agent or the least-privileged group required for operation. The service shall validate that referenced material exists and has acceptable permissions before using it. Missing files, unreadable files, unsafe permissions, or mismatched certificate/key pairs shall cause configuration validation or connection setup to fail.

Normal EPSK rotation provisions a new immutable object ID, validates it, atomically switches `psk_secret_ref`, retains the old object for rollback, and deletes it only after it is unreferenced. Explicit same-ID replacement writes and fsyncs a same-directory temporary regular file, atomically renames it over the safe existing object, fsyncs the directory, and triggers complete re-resolution. Failed replacement keeps the previous known-good runtime configuration.

The implementation shall prevent sensitive values from appearing in show command output, syslog, debug logs, crash dumps where practical, and generated configuration reports. The first implementation reports typed state and counts without object IDs, paths, PSK identities, raw private keys, PSK values, shared secrets, or user passwords.

### 7.10 Error Handling

The loopback compatibility path speaks TACACS+ to existing SONiC consumers, so it cannot depend on structured native service errors. The central agent shall distinguish authentication results from local service or upstream transport failures. Authentication failures returned by an upstream TACACS+ server shall be returned as TACACS+ authentication results. Local service failures, missing upstream availability, and upstream transport failures shall be surfaced in a way that existing clients treat as server failure when migration fallback is configured.

Native UDS clients may receive structured service errors. Errors that may succeed after reconnect or failover should be marked retriable. Errors caused by invalid configuration, missing TLS credential material, or failed TLS validation should be non-retriable until configuration changes.

Expected error behavior:

| Condition | Behavior |
| --- | --- |
| Preferred upstream TACACS+ server unreachable | Try next upstream server in priority order. |
| Upstream response obfuscation mismatch | Treat as a transport failure: disconnect the upstream connection, do not deliver the packet, and fail over to the next server in priority order. |
| All upstream TACACS+ servers unreachable | Surface local service failure in a form that enables existing fallback when configured; return retriable service error to native IPC clients. |
| TLS certificate validation failure | Reject connection and log validation failure without exposing secrets. |
| Incomplete TLS credential configuration | Reject the new configuration and keep the previous valid state when available. |
| CONFIG_DB parse failure | Keep previous valid state when available, otherwise keep feature inactive. |
| Loopback listener unavailable | Existing SONiC TACACS+ consumers may try later existing `TACPLUS_SERVER` entries according to existing failover behavior. |
| Native IPC endpoint unavailable | Native clients receive a retriable local service error. |

### 7.11 Serviceability and Debug

The implementation shall provide logs and counters for operational troubleshooting. Counter names and semantics shall align at minimum with the RFC 9950 TACACS+ YANG statistics leaves for each configured server. Expected diagnostics include:

| Area | Expected diagnostics |
| --- | --- |
| Startup | Container startup, listener startup, and active configuration source. |
| Failover state | Current preferred TACACS+ server and failover state. |
| TLS session identity | Active TLS credential mode and negotiated TLS cipher suite. |
| Server certificate identity | Certificate-backed TLS sessions shall report the validated server certificate SHA-256 thumbprint and certificate expiry timestamp in ISO 8601/RFC 3339 UTC format. |
| Client certificate identity | mTLS sessions shall report the configured client certificate SHA-256 thumbprint and expiry timestamp in ISO 8601/RFC 3339 UTC format. |
| TLS PSK identity | TLS 1.3 PSK sessions shall report the configured PSK identity, effective PSK key exchange policy, and selected DHE group when DHE is active, not the PSK value. |
| Per-server statistics | RFC 9950 statistics: `connection-opens`, `connection-closes`, `connection-aborts`, `connection-failures`, `connection-timeouts`, `messages-sent`, `messages-received`, `errors-received`, `sessions`, and `cert-errors`. |
| TLS failures | TLS handshake failures and certificate validation errors, mapped to the appropriate RFC-aligned counters and logs. |
| Request and reconnect failures | Loopback request failures, native IPC request failures, and reconnect attempts. |
| Configuration failures | CONFIG_DB parse and validation failures. |

Show commands shall present status without exposing sensitive values.

### 7.12 Container Packaging and Runtime Dependencies

The proposed SONiC deployment should follow the KubeSONiC feature container flow. The central agent and related tools are delivered in a container image whose manifest declares the required runtime mounts, networking, environment, and feature labels. The SONiC image should contain only the minimal service metadata and management glue required for KubeSONiC to start, stop, and observe the feature.

The container image may be built from an approved source import, submodule, or external build pipeline and published to an approved registry. The KubeSONiC manifest controls which image version runs on eligible SONiC nodes. This allows service fixes to move through container qualification and manifest rollout without requiring every central agent change to rebuild and validate the root SONiC OS image.

The container and management split should allow SONiC images or operators to enable only the desired components, such as the central agent, diagnostic tools, operator CLI support, and native IPC client integrations.

The following packaging and runtime dependencies are expected:

| Dependency or deployment item | Purpose |
| --- | --- |
| Container image | Provides the central agent binary, TLS library support, Redis client support, and supporting runtime dependencies. |
| KubeSONiC manifest | Declares image version, node selectors, feature labels, network exposure, resource limits, restart policy, and required mounts. |
| Host-loopback exposure | Makes the local TACACS+ listener reachable from existing SONiC host consumers at the configured loopback address and TCP port. |
| CONFIG_DB access | Allows the service to read and subscribe to the new upstream TACACS+ tables through a SONiC-approved Redis access pattern. |
| Credential mounts or APIs | Provide read access to trust anchors, client certificates, private keys, and PSK material without storing raw secrets in ConfigDB. |
| Diagnostic and operator tooling | Provides show commands, test commands, and logs either in the feature container or through SONiC utilities. |

## 8. SAI API

No SAI API changes are required for this feature.

This feature is a control-plane AAA and host-service feature. It does not add or modify ASIC_DB objects, does not require new SAI attributes, and does not require switch ASIC vendor implementation.

## 9. Configuration and Management

### 9.1 Manifest

This design proposes a KubeSONiC-managed feature container. A KubeSONiC manifest is required for this feature.

The manifest shall describe the central agent image, node selector labels, feature enablement labels, restart policy, resource limits, ConfigDB access, credential mounts or APIs, logs, and the host-local listener exposure. The manifest shall make the listener reachable from the SONiC host network namespace only on the configured loopback address and TCP port.

The manifest shall not expose the local compatibility listener on the management interface or any data plane interface. If host networking is used, the service itself must still bind only to loopback. If KubeSONiC uses another approved host-local port exposure pattern, sonic-mgmt tests must verify that the listener is not network reachable.

### 9.2 CLI and Configuration Model Enhancements

CLI changes shall be reviewed with sonic-utilities maintainers. The exact command syntax is subject to review, but the following capabilities are required:

The CLI is the operator workflow. It should provide stable SONiC commands that update the existing TCP compatibility configuration, the new TLS server configuration, and the forwarder-local configuration without requiring operators to understand the full TACACS+ YANG tree. The central agent validates the combined upstream candidate set before using it.

The existing `config tacacs` commands continue to manage `TACPLUS|global` and `TACPLUS_SERVER|*`. During migration, operators use those commands to put the loopback listener first and to keep existing non-TLS fallback servers later if desired. These rows remain plain TACACS+ TCP rows and shall not receive upstream TLS fields.

New TLS-specific commands manage `TACPLUS_SERVER_TLS|*` rows. These commands add, modify, and delete TLS server entries; they do not change existing `TACPLUS_SERVER|*` TCP entries into TLS entries. To move traffic to TLS, an operator adds a TLS server entry and assigns it a higher priority than the existing TCP server, or demotes the TCP server, so the central agent selects the TLS server first while the TCP server remains available as fallback.

The stored TLS server row shall remain valid after every committed change. The first schema accepts only the EPSK fields listed below. Certificate, mTLS, cipher-suite override, certificate-verification override, and TLS-row `passkey` fields are rejected as unknown instead of being stored for future use.

The central agent shall repeat validation when reading stored TCP and TLS server configuration so direct ConfigDB updates, config reload, or restored configuration cannot bypass the same checks.

| Area | CLI capability |
| --- | --- |
| Feature state | Enable or disable the central agent feature. |
| Compatibility list | Configure the existing `TACPLUS_SERVER` compatibility list with the loopback listener first and optional non-TLS fallback servers later. |
| Forwarder-local settings | Configure the forwarder-local listener and agent settings in `TACPLUS_FORWARDER`. |
| TLS server rows | Add, modify, and delete TACACS+ over TLS server entries in `TACPLUS_SERVER_TLS`. |
| TLS credential mode | Configure the first-version EPSK fields. Certificate and mTLS commands are deferred. |
| TLS port | Set the TLS TCP port for a TLS server. |
| Priority | Promote or demote TLS and TCP servers by priority so the central agent selects the desired server first. |
| Server name and SNI | Configure server domain name and SNI behavior. |
| Credential references | Configure a distinct PSK identity and opaque EPSK object ID. |
| Connection mode | Configure single connection mode or dedicated connection mode. |
| Diagnostics | Display container health, loopback listener health, upstream connection state, failover state, and counters. |

Command names and argument spellings remain owned by `sonic-utilities` review. The first command implementation must produce only the schema-valid rows in Section 9.3. The following is an illustrative workflow, not accepted command syntax:

```bash
config feature state tacacs-tls-forwarder enabled

# Existing SONiC TACACS+ consumers use loopback first (higher priority first).
config tacacs add 127.0.0.1 --port 49 --timeout 3 --key loopback-secret --type pap --pri 64

# Optional migration fallback through the existing non-TLS path.
config tacacs add 192.0.2.10 --port 49 --timeout 10 --key upstream-secret --type pap --pri 16

# Add a TACACS+ over TLS 1.3 PSK server. The domain name enables SNI when SNI is active. PSK-DHE uses approved default groups unless groups are supplied.
config tacacs tls add 192.0.2.30 psk \
  --port 449 \
  --priority 48 \
  --domain-name tacacs.example.com \
  --psk-identity sonic-switch-01 \
  --psk-secret-ref tacacs-psk-01 \
  --psk-hash sha-256 \
  --psk-key-exchange psk-dhe

# Promote TLS by priority and keep the existing TCP server as fallback.
config tacacs tls modify 192.0.2.30 --priority 48
config tacacs modify 192.0.2.10 --pri 16

config tacacs tls modify 192.0.2.30 --single-connection enabled
show tacacs tls-forwarder status
show tacacs tls-forwarder counters
```

The TLS command family writes only `TACPLUS_SERVER_TLS` rows; existing `config tacacs` commands write only `TACPLUS` and `TACPLUS_SERVER` rows. Priority changes control which server the central agent selects first; they never convert a TCP row into a TLS row or the reverse. PSK defaults to PSK-DHE with the implementation's preferred groups unless the operator explicitly requests PSK-only.

Any TLS server row must be valid and complete when it is committed. The referenced EPSK object must be safely provisioned before the row becomes active and remain until unreferenced. A CLI operator must not receive the secret material itself. The central agent always re-validates the full configuration and credential object before atomically applying a candidate.

Candidate CLI, ConfigDB, and model mapping:

| CLI option or model concept | ConfigDB table or field | Purpose |
| --- | --- | --- |
| `--local-listen-address` | `TACPLUS_FORWARDER|global` / `local_listen_address` | Host-local loopback address used by existing SONiC TACACS+ consumers. |
| `--local-listen-port` | `TACPLUS_FORWARDER|global` / `local_listen_port` | TCP port used by the local loopback TACACS+ listener. |
| Server command family | `TACPLUS_SERVER` or `TACPLUS_SERVER_TLS` | Existing `config tacacs` commands manage TACACS+ over TCP/shared-secret rows; `config tacacs tls` commands manage TACACS+ over TLS rows. |
| `--port` | `tcp_port` | TCP port for the selected transport-security mode. |
| `--priority` or `--pri` | `priority` | Upstream server ordering used by the central agent. |
| `--timeout` | `timeout` | Runtime server timeout policy. |
| `--domain-name` | `domain_name` | Optional name used for SNI. |
| `--sni-enabled` | `sni_enabled` | Enable SNI. |
| `--single-connection` | `single_connection` | Enable persistent connection reuse. |
| `--key` | Existing compatibility `passkey` | TACACS+ shared-secret value for existing `TACPLUS` or `TACPLUS_SERVER` rows only. It is not valid in `TACPLUS_SERVER_TLS`. |
| `--psk-identity` | `psk_identity` | TLS PSK identity. |
| `--psk-secret-ref` | `psk_secret_ref` | Opaque EPSK object ID, never a path. |
| `--psk-hash` | `psk_hash` | `sha-256` or `sha-384`; defaults to `sha-256`. |
| `--psk-key-exchange-groups` | `psk_key_exchange_groups` | Optional colon-separated approved group preference list for PSK-DHE. Absence uses implementation defaults. |
| `--psk-key-exchange` | `psk_key_exchange` | `psk-dhe` by default or explicit `psk-only`; `psk-only` forbids groups. |

### 9.3 Config DB Enhancements

Existing TACACS+ CONFIG_DB entries remain valid. This HLD does not propose changing Redis to store TACACS+ configuration as a JSON document. The JSON below is the normal SONiC `config_db.json` representation of Redis-backed CONFIG_DB tables and hash fields. New TLS values use RFC 7951 JSON encoding lexical style where those values map to YANG-modeled data, while ConfigDB table names and field names keep the existing SONiC TACACS+ naming style.

The version-1 contract keeps `TACPLUS` and `TACPLUS_SERVER` as the existing TCP shared-secret tables, adds `TACPLUS_SERVER_TLS` for EPSK-authenticated TLS upstream servers, and adds `TACPLUS_FORWARDER` for bind-time central-agent listener settings.

`TACPLUS_SERVER_TLS|<ipaddress>` version-1 fields:

| Field | Type and encoding | Required/default | Validation and delete semantics |
| --- | --- | --- | --- |
| Row key `ipaddress` | `inet:host` | Required | Logical server name/address. At most eight TLS rows. A row delete removes that complete candidate at the next atomic reload. |
| `priority` | Unsigned integer `1..64` | Default `1` | Higher values are selected first. |
| `tcp_port` | Port `1..65535` | Default `449` | Forms normalized endpoint identity with the row key. |
| `timeout` | Unsigned integer `1..60` seconds | Default `5` | Per-server operation timeout. |
| `domain_name` | Non-empty DNS name | Optional | Used only as SNI when `sni_enabled` is true. |
| `sni_enabled` | Boolean | Default `false` | `true` requires `domain_name`. |
| `single_connection` | Boolean | Default `false` | Requests service-owned persistent connection reuse. |
| `psk_identity` | String length `1..255` | Required | External PSK identity; distinct from the object ID. |
| `psk_secret_ref` | Pattern `[A-Za-z0-9][A-Za-z0-9_-]{0,63}` | Required | Opaque object ID under the fixed EPSK provider root. Paths and separators are invalid. |
| `psk_hash` | Enumeration `sha-256` or `sha-384` | Default `sha-256` | Selects the EPSK hash and matching implementation cipher suites. |
| `psk_key_exchange` | Enumeration `psk-dhe` or `psk-only` | Default `psk-dhe` | `psk-only` forbids groups. |
| `psk_key_exchange_groups` | Colon-separated unique ordered values | Optional | Valid only for `psk-dhe`. Values: `x25519`, `secp256r1`, `secp384r1`, `secp521r1`, and `ffdhe2048` through `ffdhe8192`. Absence uses implementation defaults. |

`TACPLUS_FORWARDER|global` version-1 fields:

| Field | Type and encoding | Required/default | Validation and delete semantics |
| --- | --- | --- | --- |
| `local_listen_address` | Loopback IP address | Required | IPv4 or IPv6 loopback only. Loaded before listener construction. |
| `local_listen_port` | Port `1..65535` | Default `49` | Loaded before listener construction. |

The fixed first-pilot service mode is both proxy and Client API, and the Client API UDS path remains `/run/tacacs/tacacs.sock`; neither is duplicated in ConfigDB. Any forwarder row change or deletion after bind is validated, reported as restart-required degradation, and left unapplied until restart. TLS server row changes and deletion remain live-reloadable through complete candidate replacement.

The `FEATURE` scope fields in the example follow existing SONiC multi-ASIC service metadata. `has_global_scope` set to `True` and `has_per_asic_scope` set to `False` mean the central agent is a single host-global feature instance for the SONiC OS instance, not a per-ASIC service instance. These fields do not imply one central agent for an entire modular chassis across multiple compute devices. A per-ASIC, chassis-wide, or DPU-specific service topology would require separate SONiC ownership and service-scope review, including confirmation that the target scope has the required local CONFIG_DB/Redis access, loopback exposure, and protected credential provisioning.

```json
{
  "FEATURE": {
    "tacacs-tls-forwarder": {
      "state": "disabled",
      "auto_restart": "enabled",
      "has_global_scope": "True",
      "has_per_asic_scope": "False"
    }
  },
  "TACPLUS": {
    "global": {
      "auth_type": "pap",
      "timeout": "5",
      "passkey": "shared-secret",
      "src_intf": "Management0"
    }
  },
  "TACPLUS_SERVER": {
    "127.0.0.1": {
      "priority": "64",
      "tcp_port": "49",
      "timeout": "3",
      "passkey": "loopback-secret"
    },
    "192.0.2.10": {
      "priority": "16",
      "tcp_port": "49",
      "timeout": "10",
      "passkey": "upstream-secret"
    }
  },
  "TACPLUS_FORWARDER": {
    "global": {
      "local_listen_address": "127.0.0.1",
      "local_listen_port": "49"
    }
  },
  "TACPLUS_SERVER_TLS": {
    "192.0.2.20": {
      "priority": "48",
      "tcp_port": "449",
      "timeout": "10",
      "domain_name": "tacacs.example.com",
      "sni_enabled": "true",
      "single_connection": "true",
      "psk_identity": "sonic-switch-01",
      "psk_secret_ref": "tacacs-psk-01",
      "psk_hash": "sha-256",
      "psk_key_exchange": "psk-dhe",
      "psk_key_exchange_groups": "x25519:secp256r1"
    }
  }
}
```

The following rule groups apply:

Compatibility and upstream candidate selection:

| Topic | Rule |
| --- | --- |
| Existing compatibility rows | Existing `TACPLUS` and `TACPLUS_SERVER` rows remain valid TACACS+ TCP/shared-secret rows and shall not contain upstream TLS-only fields. |
| Existing consumers | Existing consumers read only the existing compatibility rows. The new `TACPLUS_SERVER_TLS` and `TACPLUS_FORWARDER` rows are used only by the central agent and management tooling. |
| Loopback compatibility row | The loopback compatibility row shall point to a host-local address and shall be the first server only when operators want existing consumers to use the central agent first. |
| Loopback filtering | The central agent shall filter out the loopback compatibility row assigned to itself before treating `TACPLUS_SERVER` rows as upstream TCP candidates. |
| Migration fallback | Optional non-TLS fallback servers may remain later in the existing `TACPLUS_SERVER` list during migration. |
| Local listener address | The local listener address must be loopback or another SONiC-approved host-local endpoint. |
| Upstream self-targeting | Normalize IPv4, IPv6, IPv4-mapped IPv6, and `localhost` endpoint identity. Any upstream row targeting the active local listener is rejected. |
| TCP upstream candidates | `TACPLUS_SERVER` rows are upstream plain TCP/shared-secret candidates after loopback filtering. |
| TLS upstream candidates | `TACPLUS_SERVER_TLS` rows are EPSK-authenticated TLS candidates. |
| Runtime mapping | Stored `TACPLUS_SERVER`, `TACPLUS_SERVER_TLS`, and `TACPLUS_FORWARDER` rows are mapped into the validated runtime configuration before use. |
| Priority ordering | The central agent combines filtered TCP and TLS candidates by descending numeric priority, then normalized logical name and endpoint. Redis insertion order never affects selection. |
| Cross-table duplicates | Duplicate logical names or normalized endpoints across compatibility and TLS tables are rejected, regardless of priority. |

TLS credentials and sensitive material:

| Topic | Rule |
| --- | --- |
| Private material | ConfigDB stores no raw or base64 EPSK, private key, arbitrary credential path, or decoded secret. |
| EPSK identity and object | `psk_identity` and `psk_secret_ref` are both required and distinct. The reference matches the D034 opaque-ID grammar. |
| EPSK hash | `psk_hash` is `sha-256` by default or `sha-384`. Other values are rejected. |
| TLS PSK row behavior | `psk_key_exchange` defaults to `psk-dhe`; absent groups use implementation defaults and present groups constrain preference order. |
| PSK-DHE group list | The colon-separated list is non-empty when present, contains no duplicates, and uses only groups supported by the implementation. |
| PSK-only override | Explicit `psk-only` maps to TLS 1.3 `psk_ke` and is invalid with a group list. |
| Unsupported fields | Certificate/mTLS references, cipher-suite overrides, certificate-verification overrides, and TLS-row `passkey` fields are rejected as unknown in version 1. |

CLI and direct ConfigDB updates:

| Topic | Rule |
| --- | --- |
| CLI and direct edits | CLI commands that add or modify TLS server rows shall set the target TLS fields and commit only a valid final `TACPLUS_SERVER_TLS` row. Direct ConfigDB edits are still validated by the central agent when it loads or hot-reloads configuration. |

Candidate ConfigDB-to-runtime mapping:

| Stored SONiC field | Model concept |
| --- | --- |
| `TACPLUS_SERVER` row key for loopback | Existing compatibility server entry consumed by existing SONiC TACACS+ clients. |
| `TACPLUS_SERVER` non-loopback row key | Upstream plain TCP/shared-secret server entry after loopback filtering, inheriting global defaults such as authentication type, default timeout, and source interface from `TACPLUS|global`. |
| `TACPLUS_FORWARDER` row | Global bind-time settings containing only loopback `local_listen_address` and `local_listen_port`. Fixed service mode and UDS path follow the deployment contract. Any post-bind row change is validated and reported as restart-required; it is not acknowledged as live. |
| `TACPLUS_SERVER_TLS` row key | Upstream TLS server entry with name/address derived from the SONiC row. |
| `tcp_port` | `server.port`. |
| `priority` | Upstream server ordering, preserved through a SONiC extension to the RFC 9950-based model when needed. |
| `timeout` | Runtime server timeout policy. |
| `domain_name` and `sni_enabled` | `domain-name` and `sni-enabled`. |
| `passkey` | Existing compatibility-table shared secret only; not accepted in TLS rows. |
| `psk_identity` and `psk_secret_ref` | TLS external identity and opaque central-keystore symmetric-key reference. |
| `psk_hash` | RFC EPSK hash. |
| `psk_key_exchange_groups` | Ordered PSK-DHE groups; absence preserves implementation defaults. |
| `psk_key_exchange` | `psk-dhe` or explicit `psk-only`. |
| `single_connection` | Service connection reuse policy associated with the upstream server entry. |

Version-1 review record:

| Review disposition | Fields or behavior | Reason |
| --- | --- | --- |
| Accepted | `priority`, `tcp_port`, `timeout`, `domain_name`, `sni_enabled`, `single_connection`, `psk_identity`, `psk_secret_ref`, `psk_hash`, `psk_key_exchange`, and `psk_key_exchange_groups` | Each field maps to implemented RFC configuration and transport behavior. |
| Accepted | `TACPLUS_FORWARDER|global` with `local_listen_address` and `local_listen_port`; post-bind changes are restart-required | Listener resources must be selected before service construction. |
| Deferred | `trust_anchor_ref`, `client_certificate_ref`, and `client_private_key_ref` | ACMS opaque-ID, stable-link, ownership, and rotation semantics require a later review. |
| Rejected in version 1 | `cipher_suites`, `certificate_verify`, TLS-row `passkey`, forwarder `auth_type`, and forwarder `timeout` | No complete first-version schema-to-runtime behavior exists; accepting ignored security fields is prohibited. |
| Deferred to CLI review | Exact command names, option spelling, sudoers integration, and Hardware Proxy invocation | The schema contract is fixed here; `sonic-utilities` owns the command surface. |

### 9.4 Logs, Counters, and Show Commands

The implementation shall include operator-facing status and counters. Counter output shall expose the RFC 9950 TACACS+ statistics leaves per server. Candidate show output includes:

```text
show tacacs tls-forwarder status
  Feature state: disabled|enabled
  Container state: running|stopped|failed|pending
  Listener: 127.0.0.1:49
  Active upstream server: 192.0.2.20
  Transport: tls
  TLS negotiated cipher suite: TLS_AES_128_GCM_SHA256
  TLS credential mode: psk
  TLS PSK key exchange: DHE (psk_dhe_ke)
  TLS PSK selected DHE group: x25519
  Failover state: preferred-active|failed-over|no-responsive-server

show tacacs tls-forwarder counters
  Upstream server: 192.0.2.20
  discontinuity-time
  connection-opens
  connection-closes
  connection-aborts
  connection-failures
  connection-timeouts
  messages-sent
  messages-received
  errors-received
  sessions
  cert-errors
```

The implementation may expose additional SONiC-local counters, such as loopback requests accepted, rejected, timed out, retried, or forwarded. For the proxy use case, SONiC-local counters should include loopback listener accepts, loopback listener rejects, local TACACS+ decode failures, upstream selection failures, and existing fallback-triggering local failures. UDS counters may be added when native IPC clients are implemented. Those counters shall not replace the RFC 9950-aligned server statistics.

Sensitive fields shall be masked or omitted from all show output.

The first-version status surface reports the effective key-exchange policy and DHE group selection. It does not report the PSK value, PSK identity, object ID, or provider path.

## 10. Warmboot and Fastboot Design Impact

This feature does not program the ASIC and does not require SAI state restore. Therefore, it is not expected to affect data plane warmboot or fastboot behavior.

When the feature is disabled, there shall be no central agent container startup and no runtime memory growth from this feature.

When the feature is enabled, the KubeSONiC-managed central agent container starts after CONFIG_DB and network availability according to the approved feature dependency model. It shall not block database service startup, platform initialization, or data plane restoration.

### 10.1 Warmboot and Fastboot Performance Impact

The feature shall be analyzed against the following boot impact points:

| Area | Impact or requirement |
| --- | --- |
| Data plane restoration | The central agent reads CONFIG_DB and may open upstream TACACS+ connections after its container starts. This must not be in the boot critical path for switching data plane restoration. |
| TLS handshakes | TLS handshakes can be delayed until the service starts or until the first TACACS+ request, depending on final service policy. |
| Boot scripts | The feature shall not add sleeps or long-running waits to existing SONiC boot scripts. |
| Disabled feature path | The feature shall not require Jinja template rendering in the boot critical path when disabled. |
| Service ordering | If enabled, the service may be delayed until management network readiness, subject to SONiC service ordering review. |
| Regression coverage | Warmboot and fastboot regression tests shall verify no unexpected data plane downtime is introduced. |

## 11. Memory Consumption

When the feature is disabled by configuration, there shall be no running central agent container. Installed feature metadata does not create runtime memory consumption.

When enabled, memory consumption comes from:

| Source | Runtime memory |
| --- | --- |
| Service process | One central agent process in the feature container. |
| Upstream server state | One upstream connection state machine per configured server, with only the active server normally holding an established connection. |
| Request handling | Bounded request and response buffers per loopback TACACS+ request. |
| TLS material | Optional TLS session state and certificate material loaded by the service. |

The implementation shall cap request sizes and prevent unbounded queue growth. Long-running tests shall verify that repeated configuration changes, upstream server failover, loopback requests, and native IPC requests do not cause unbounded memory growth.

## 12. Restrictions/Limitations

| Area | Restriction or limitation |
| --- | --- |
| Default state | The feature is disabled by default unless explicitly enabled. |
| Existing TACACS+ behavior | The feature is additive and does not replace existing SONiC TACACS+ behavior. |
| Deployment path | The proxy use case depends on a KubeSONiC deployment path that can run the feature container and expose a host-local loopback listener. |
| TLS library support | The selected TLS library must support every TLS credential choice, PSK key exchange policy, and configured PSK-DHE TLS group accepted by the configuration model. |
| Schema work | The current upstream SONiC TACACS+ schema does not contain the reviewed EPSK and forwarder tables. Schema work is required. |
| TLS field placement | TLS fields are stored in `TACPLUS_SERVER_TLS`, not in existing `TACPLUS_SERVER` rows. |
| Sensitive material | Raw private keys and raw PSK material shall not be placed in plaintext CONFIG_DB fields. TACACS+ `passkey` storage follows the existing `TACPLUS` and `TACPLUS_SERVER` behavior. |
| Hot reload | ConfigDB changes shall be applied through hot-reload with debounce. Invalid new configuration keeps the previous valid runtime state when one exists. |
| Raw public key authentication | Raw public key TLS server authentication is not supported by this design. |
| Shell authorization coverage | This HLD does not improve shell command authorization coverage. That is covered by a separate HLD. |
| Native UDS integrations | Native UDS integrations for PAM, shell, audit, accounting, and CLI consumers are optional component work; upstream TACACS+ TLS does not require those current modules to be replaced. |
| Credential provisioning | EPSK ownership and rotation follow the fixed TACACS+ root and opaque-ID lifecycle. ACMS certificate integration remains deferred. |

## 13. Testing Requirements/Design

### 13.1 Unit Test Cases

The implementation shall include unit tests for the following items:

| Area | Test coverage |
| --- | --- |
| Existing compatibility configuration | Parsing existing `TACPLUS|global` and `TACPLUS_SERVER|*` rows for compatibility checks. |
| Forwarder and TLS configuration | Parsing new `TACPLUS_FORWARDER|global` and `TACPLUS_SERVER_TLS|*` rows. |
| Loopback listener validation | Validating host-local address, TCP port, and rejection of upstream self-targeting loops. |
| Upstream TACACS+ validation | Validating credential references, priority ordering across filtered TCP rows and TLS rows, target port, and TLS credential choices. |
| CLI required fields | CLI validation rejects adding or modifying a TLS server row when required fields for the target TLS credential shape are missing. |
| CLI ambiguity rejection | CLI validation rejects direct or restored TLS server rows with redundant credential fields that would make the TLS credential choice ambiguous. |
| CLI row separation | CLI validation keeps TCP server rows and TLS server rows separate; priority changes can promote TLS above TCP without changing an existing TCP row into a TLS row. |
| TLS transport parsing | Parsing TLS transport fields, domain name, SNI, cipher suite preference lists, PSK key exchange mode, PSK-DHE group lists, and single connection mode. |
| TLS cipher suites | Rejecting empty or unsupported TLS cipher suite preference lists. |
| TLS credential completeness | Rejecting incomplete EPSK configuration and every deferred or unknown credential field. |
| TLS PSK policy | Rejecting unsupported, empty, or unapproved PSK-DHE group lists and rejecting PSK-only configuration combined with DHE groups. |
| TACACS+ proxy body handling | Deobfuscating and reobfuscating proxied TACACS+ packets when loopback and upstream hops use different session IDs or different passkeys, while preserving TACACS+ message data. |
| Credential file safety | Rejecting referenced credential files that are missing, unreadable, or have unsafe ownership or permissions. |
| Secret masking | Masking sensitive fields in logs and show output helpers. |
| Failover selection | Selecting preferred upstream server and ordered failover behavior. |
| Reconnect serialization | Serializing reconnect attempts per upstream server. |
| Fallback mapping | Mapping upstream transport failures into local TACACS+ listener behavior that can trigger existing fallback. |
| Native IPC errors | Native IPC error mapping and retriable flag behavior. |
| CLI/YANG separation | CLI/YANG validation for separated compatibility and upstream configuration. |

### 13.2 System Test Cases

The implementation shall include system tests for the following items:

| Area | Test coverage |
| --- | --- |
| Disabled feature baseline | Existing TACACS+ shared-secret configuration continues to work with the central agent feature disabled. |
| Feature lifecycle | The central agent feature can be enabled and disabled through the SONiC feature mechanism and KubeSONiC controls. |
| Container deployment | KubeSONiC deploys the feature container only on eligible nodes and reports container state. |
| Listener exposure | The local listener is reachable from existing SONiC host TACACS+ consumers on loopback and is not reachable from management or data plane interfaces. |
| Existing consumer compatibility | Existing SONiC TACACS+ consumers use the loopback `TACPLUS_SERVER` row first and can use configured non-TLS fallback servers later in the existing list. |
| Loopback filtering | The central agent filters its own loopback row before using `TACPLUS_SERVER` entries as upstream TCP candidates. |
| ConfigDB source | The central agent reads upstream TACACS+ server configuration from CONFIG_DB. |
| Runtime validation | The central agent reports the active configuration source and validates the runtime configuration derived from stored upstream ConfigDB rows. |
| CLI pre-commit validation | CLI attempts to add or modify a `TACPLUS_SERVER_TLS` row fail before commit when the effective TLS server configuration is incomplete or ambiguous. |
| CLI row separation | CLI TLS server add and modify commands commit only valid `TACPLUS_SERVER_TLS` rows and do not mutate existing `TACPLUS_SERVER` TCP rows. |
| Priority migration | Priority changes can promote a TLS server above an existing TCP server or demote the TCP server so the central agent selects TLS first while keeping TCP fallback available. |
| TCP upstream connectivity | The central agent connects to an upstream TACACS+ server over TCP. |
| TLS server authentication | Deferred until the ACMS-backed certificate schema revision. |
| mTLS connectivity | Deferred until the ACMS-backed certificate schema revision. |
| TLS credential modes | The first-version central agent connects using configured TLS EPSK. |
| TLS PSK modes | The central agent connects to TLS PSK servers using the default approved PSK-DHE groups, explicit PSK-DHE group lists, and explicit PSK-only interop mode when supported. |
| Certificate validation failures | Deferred until certificate-backed modes enter the schema. |
| Ordered failover | Multiple upstream TACACS+ servers fail over in configured priority order. |
| Preferred server recovery | Preferred server probing returns traffic to the preferred server after recovery. |
| Single connection mode | Single connection mode reuses upstream connections for multiple requests. |
| Dedicated connection mode | Dedicated connection mode opens separate connections for compatibility. |
| ConfigDB change observation | CONFIG_DB changes are observed, debounced, validated, and logged. |
| Hot reload | Changed upstream server sets are hot-reloaded without container restart, and invalid changes keep the previous valid runtime state when available. |

### 13.3 Security Test Cases

The implementation shall include security tests for the following items:

| Area | Test coverage |
| --- | --- |
| Show output masking | Private keys, PSK values, shared secrets, and passwords are not printed by show commands. |
| Log masking | Sensitive fields are not emitted in normal logs. |
| ConfigDB secret handling | ConfigDB contains only an opaque EPSK object ID, never a path, encoded value, or raw EPSK. |
| Listener binding | The loopback listener does not bind to network-reachable interfaces. |
| Native IPC permissions | Native IPC socket permissions prevent unauthorized local access. |
| Certificate verification | TLS certificate verification rejects expired, untrusted, and wrong-name certificates. |
| Unsafe verification visibility | Unsafe certificate verification disablement is visible in configuration and logs. |

### 13.4 sonic-mgmt Test Plan

A sonic-mgmt test plan shall be prepared and reviewed before broad enablement. The test plan shall cover:

| Area | Test plan coverage |
| --- | --- |
| Configuration persistence | Configuration load and save behavior. |
| Row separation | Separation between existing compatibility rows and upstream forwarding rows. |
| Feature lifecycle | KubeSONiC feature enable, disable, deployment, rollback, and container health behavior. |
| Loopback compatibility | Loopback listener behavior and existing SONiC TACACS+ consumer compatibility. |
| Upstream connectivity | Plain TCP and TLS-over-TCP EPSK connectivity for the first schema; certificate modes are added to the test plan with their later schema revision. |
| Failover | Failover and recovery. |
| Existing configuration | Backward compatibility with existing TACACS+ configuration. |
| Fallback behavior | Existing non-TLS fallback behavior when the central agent feature or all upstream servers are unavailable. |
| Hot reload | Hot-reload behavior for upstream TACACS+ ConfigDB changes. |
| Boot regression | Warmboot and fastboot regression. |

### 13.5 Backward Compatibility and Regression Tests

Backward compatibility tests shall verify:

| Area | Regression coverage |
| --- | --- |
| Existing ConfigDB | Existing TACACS+ ConfigDB without new fields loads successfully. |
| Existing CLI configuration | Existing CLI-generated configuration can be saved and restored. |
| Feature disablement | Disabling the central agent feature restores existing TACACS+ behavior. |
| Upgrade behavior | Upgrading from a release without the central agent feature does not enable the new feature unexpectedly. |
| Downgrade behavior | Downgrading with new upstream tables does not break the old TACACS+ path because existing consumers do not read those tables. |
| Existing AAA tests | Existing AAA sonic-mgmt tests continue to pass. |

## 14. Open/Action Items

This section tracks the remaining implementation and ownership work needed to close deployment, existing-client fallback behavior, schema, credential, CLI, testing, release, and operator documentation details.

| Item | Owner | Status |
| --- | --- | --- |
| Confirm the KubeSONiC feature-container deployment path, host-loopback exposure mechanism, node labels, and rollback workflow for this service. | SONiC community and KubeSONiC owners | Open |
| Agree on ConfigDB table and field names for version-1 EPSK transport, key exchange, group selection, single connection mode, SNI, and TLS port defaults. | AAA and YANG reviewers | Reviewed in revision 0.3; schema validation pending. |
| Confirm existing SONiC TACACS+ client failover behavior when the loopback listener is unavailable or closes a request because all upstream servers are unavailable. | AAA and sonic-mgmt reviewers | Open |
| Define the SONiC YANG extension used to preserve upstream TACACS+ server priority ordering when mapping toward RFC 9950. | AAA and YANG reviewers | Reviewed: retain SONiC priority in the private typed row and order generated servers before runtime use. |
| Decide whether stored configuration remains table-shaped with TACACS+ model mapping or moves toward a more YANG-native representation in a separate HLD. | AAA, YANG, and ConfigDB reviewers | Open |
| Confirm ACMS object IDs, stable-link rules, permissions, and reference naming for certificate-backed TLS and mTLS. | Security and platform reviewers | Deferred from version 1. |
| Define the central-agent credential-validation API that the CLI calls at command issuance, such as an upsert-server assessment, so referenced credential material can be confirmed without granting the CLI operator read access to the secret material. The central agent also re-validates the full configuration on startup. | AAA, security, and sonic-utilities reviewers | Proposed |
| Define exact CLI syntax, sudoers integration, and show commands for EPSK lifecycle, TLS rows, and diagnostics. | sonic-utilities reviewers | Deferred to the owning CLI review; no CLI source change is part of the version-1 schema commit. |
| Confirm which SONiC versions have enough KubeSONiC support to backport the feature without root OS TACACS+ plugin changes. | Release and platform owners | Open |
| Prepare sonic-mgmt test plan and identify testbed topology. | Test subgroup | Open |
| Prepare release notes and operator documentation. | Feature owner | Open |

## 15. References

- [RFC 8907, The TACACS+ Protocol](https://datatracker.ietf.org/doc/rfc8907/).
- [RFC 7951, JSON Encoding of Data Modeled with YANG](https://datatracker.ietf.org/doc/rfc7951/).
- [RFC 8446, The Transport Layer Security (TLS) Protocol Version 1.3](https://datatracker.ietf.org/doc/rfc8446/).
- [RFC 9887, Terminal Access Controller Access-Control System Plus (TACACS+) over TLS 1.3](https://datatracker.ietf.org/doc/rfc9887/).
- [RFC 9950, A YANG Data Model for Terminal Access Controller Access-Control System Plus (TACACS+)](https://datatracker.ietf.org/doc/rfc9950/).
- [SONiC HLD template](../guidelines/hld_template.md).
- [SONiC feature quality definition](../guidelines/SONiC%20feature%20quality%20definition.md).
- [SONiC TACACS+ improvement HLD](../aaa/TACACS+%20Design.md).
- [SONiC TACACS+ passkey encryption HLD](../tacacs-passkey/TACACSPLUS_PASSKEY_ENCRYPTION.md).
- [SONiC LDAP HLD](../aaa/ldap/hld_ldap.md).
- [SONiC gNSI HLD](../mgmt/gnmi/gnsi.md).
- [SONiC gRPC client HLD](../grpc_client/design_doc.md).
- [SONiC Management Framework HLD](../mgmt/Management%20Framework.md).
