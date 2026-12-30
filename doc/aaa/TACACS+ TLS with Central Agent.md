# TACACS+ TLS with Central Agent

## Table of contents

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions/Abbreviations](#3-definitionsabbreviations)
- [4. Overview](#4-overview)
- [5. Requirements](#5-requirements)
  - [5.1 Functional requirements](#51-functional-requirements)
  - [5.2 Security requirements](#52-security-requirements)
  - [5.3 Configuration and management requirements](#53-configuration-and-management-requirements)
  - [5.4 Scalability and performance requirements](#54-scalability-and-performance-requirements)
  - [5.5 Backward compatibility requirements](#55-backward-compatibility-requirements)
  - [5.6 Serviceability requirements](#56-serviceability-requirements)
  - [5.7 Exemptions and unsupported items](#57-exemptions-and-unsupported-items)
- [6. Architecture design](#6-architecture-design)
  - [6.1 Existing SONiC TACACS+ architecture](#61-existing-sonic-tacacs-architecture)
  - [6.2 Proposed central agent architecture](#62-proposed-central-agent-architecture)
  - [6.3 Component responsibilities](#63-component-responsibilities)
  - [6.4 Repositories and modules](#64-repositories-and-modules)
- [7. High-level design](#7-high-level-design)
  - [7.1 Feature type and deployment model](#71-feature-type-and-deployment-model)
  - [7.2 Existing consumer proxy path](#72-existing-consumer-proxy-path)
  - [7.3 TACACS+ TLS transport](#73-tacacs-tls-transport)
  - [7.4 TLS credential choices](#74-tls-credential-choices)
  - [7.5 Single connection model](#75-single-connection-model)
  - [7.6 Ordered failover and recovery](#76-ordered-failover-and-recovery)
  - [7.7 Native UDS interface](#77-native-uds-interface)
  - [7.8 SONiC ConfigDB integration](#78-sonic-configdb-integration)
  - [7.9 Secret and certificate material](#79-secret-and-certificate-material)
  - [7.10 Error handling](#710-error-handling)
  - [7.11 Serviceability and debug](#711-serviceability-and-debug)
  - [7.12 Host service dependencies](#712-host-service-dependencies)
- [8. SAI API](#8-sai-api)
- [9. Configuration and management](#9-configuration-and-management)
  - [9.1 systemd service](#91-systemd-service)
  - [9.2 CLI and configuration model enhancements](#92-cli-and-configuration-model-enhancements)
  - [9.3 Config DB enhancements](#93-config-db-enhancements)
    - [Global defaults and TCP servers](#global-defaults-and-tcp-servers)
    - [Common server fields](#common-server-fields)
    - [TLS servers](#tls-servers)
    - [Agent listeners and transport](#agent-listeners-and-transport)
    - [Runtime policy](#runtime-policy)
    - [Operation limits](#operation-limits)
    - [Candidate preparation](#candidate-preparation)
    - [Certificate revocation](#certificate-revocation)
    - [Process settings](#process-settings)
    - [Configuration examples](#configuration-examples)
  - [9.4 Logs, counters, and show commands](#94-logs-counters-and-show-commands)
- [10. Warmboot and fastboot design impact](#10-warmboot-and-fastboot-design-impact)
  - [10.1 Warmboot and fastboot performance impact](#101-warmboot-and-fastboot-performance-impact)
- [11. Memory consumption](#11-memory-consumption)
- [12. Restrictions/Limitations](#12-restrictionslimitations)
- [13. Testing requirements/design](#13-testing-requirementsdesign)
  - [13.1 Unit test cases](#131-unit-test-cases)
  - [13.2 System test cases](#132-system-test-cases)
  - [13.3 Security test cases](#133-security-test-cases)
  - [13.4 sonic-mgmt test plan](#134-sonic-mgmt-test-plan)
  - [13.5 Backward compatibility and regression tests](#135-backward-compatibility-and-regression-tests)
- [14. Open/action items](#14-openaction-items)
- [15. References](#15-references)

## 1. Revision

| Rev | Date | Author | Change description |
| --- | --- | --- | --- |
| 0.1 | 2026-05-14 | Rodney Persky | Proposed a central agent to manage TACACS+ over TLS and share upstream connections across client sessions. |
| 0.2 | 2026-06-25 | Rodney Persky | Defined loopback forwarding for existing TACACS+ clients, a Unix domain socket for native clients, and separate CONFIG_DB tables for TCP and TLS servers. |
| 0.3 | 2026-07-31 | Rodney Persky | Specified how the agent selects servers by priority and how operators configure listeners and reference EPSK credentials. |
| 0.4 | 2026-12-18 | Rodney Persky | Defined `tacacsrs-agentd` as a systemd service that operators can start and test before `hostcfgd` redirects TACACS+ traffic. Established mTLS as the preferred authentication method, with EPSK as an alternative. |

## 2. Scope

This high-level design (HLD) specifies how SONiC can use a local agent, `tacacsrs-agentd`, to protect TACACS+ traffic between a switch and its authentication, authorization and accounting (AAA) servers with TLS 1.3. The proposed change covers the path from the existing host applications to the remote servers, including the configuration that selects the path and the credentials that authenticate each peer.

The boundary between the applications and the agent is the existing TACACS+ client interface. Login, name service, command authorization and accounting components retain their libraries and their roles in enforcing the switch's AAA policy. On a switch configured to use the agent, `hostcfgd` directs those libraries to a local endpoint, and the agent assumes responsibility for the connection to each remote server. The design includes the systemd service that runs `tacacsrs-agentd --sonic` in the base OS, the means to test it before redirecting traffic, and the procedure for returning to direct operation. Both service startup and traffic redirection require explicit configuration.

The [configuration reference](#93-config-db-enhancements) specifies how SONiC represents upstream servers, credentials and agent policy. The feature targets **Alpha** maturity under the [SONiC feature quality definition](../guidelines/SONiC%20feature%20quality%20definition.md). Selection of a release depends on qualifying the host integration, schema and daemon together.

## 3. Definitions/Abbreviations

| Term | Meaning |
| --- | --- |
| AAA | Authentication, authorization and accounting. Each operation has its own eligible servers and request limits. |
| Central agent | The `tacacsrs-agentd` process that owns local listeners, upstream connections, credentials, routing and failover. |
| Client API | The agent's local gRPC interface using Protocol Buffers over a Unix domain socket (UDS). |
| CONFIG_DB | The Redis-backed SONiC configuration database, also called ConfigDB. |
| CRL | Certificate revocation list issued by a certificate authority (CA). |
| EPSK | External pre-shared key for TLS 1.3. It is provisioned independently of TLS session resumption and classic TACACS+ shared secrets. |
| IPC | Inter-process communication. |
| mTLS | Mutual TLS using certificates. The client and server each present a certificate and verify the other peer. |
| PAM and NSS | Pluggable Authentication Modules and Name Service Switch, respectively. |
| Proxy | The agent's loopback TCP listener for existing TACACS+ consumers. |
| SAI | Switch Abstraction Interface. |
| Single connection | TACACS+ negotiation that allows multiple sessions to share a transport connection, distinguished by session ID. |
| SNI | Server Name Indication, a TLS extension carrying the requested DNS name. |
| SSL profile | A named directory under `/etc/sonic/ssl-certs/`. An mTLS profile contains a CA bundle, a client certificate chain and its private key. This design adds a key-only profile for EPSK. |
| TACACS+ | Terminal Access Controller Access-Control System Plus, as specified by [RFC 8907](https://www.rfc-editor.org/rfc/rfc8907.html). |
| TLS | Transport Layer Security. This design uses TLS 1.3. |
| VRF | Virtual routing and forwarding instance used for upstream traffic. |
| YANG | Data modeling language used to define the SONiC and TACACS-RS configuration models. |

## 4. Overview

Protecting a management session on a SONiC switch requires protecting several independent TACACS+ exchanges. A login can involve an authentication request from PAM and an account lookup from NSS. Once the user has logged in, the shell can submit commands and their arguments for authorization, and the audit plugin can send accounting records. These exchanges belong to the same user's session, but the processes that initiate them establish their own connections. Enabling TLS in the component that authenticates the user would still leave the switch dependent on the transport capabilities of every other component that handles the session.

On a classic TACACS+ connection, the peers use a shared secret to derive an MD5-based stream that obscures the packet body. The header travels in clear text, and the obfuscation provides neither reliable confidentiality nor integrity. [RFC 9887](https://www.rfc-editor.org/rfc/rfc9887.html) assigns protection of the entire packet to TLS 1.3. The peers authenticate one another during the handshake and then exchange TACACS+ packets without applying the classic obfuscation algorithm.

The central agent gives SONiC a single place to authenticate remote peers and enforce the transport policy for all of these exchanges. Existing consumers send classic TACACS+ requests to a loopback destination supplied by `hostcfgd`. The agent terminates the local connection and establishes a separate connection to the remote server. Because the agent owns the remote connection, it can reuse an authenticated connection across several consumers and retire it when its credentials change. Native clients can submit the same operations through the Client API without implementing TACACS+ framing.

Migration to the agent and migration to TLS can proceed independently. Moving consumers to the loopback destination transfers responsibility for server selection, request limits and failover to the agent. An operator can verify that change against the existing TCP servers before introducing a new set of TLS endpoints and credentials. Once the agent has validated the TLS configuration, the operator can require TLS by changing the upstream transport policy alone. The original TCP rows remain available for an explicit rollback.

Deployments that require TLS must use `tls`. The optional [`both` policy for onboarding](#76-ordered-failover-and-recovery) allows fallback to classic TCP after a TLS failure, a deviation from RFC 9887.

## 5. Requirements

The agent must allow a switch to enforce a common upstream transport policy while preserving the AAA decisions that SONiC delegates to its host applications. This distinction determines which behavior must remain compatible with direct operation and which behavior changes when the agent takes responsibility for a request.

### 5.1 Functional requirements

The agent must serve both existing TACACS+ clients and native applications. Although the two interfaces accept different request formats, a request for the same AAA operation must be subject to the same upstream transport policy and server eligibility rules on either interface.

| Area | Requirement |
| --- | --- |
| Existing consumers | When selected, route all TACACS+ authentication, authorization and accounting from PAM, NSS, bash and audisp through one loopback proxy. Preserve AAA method order, local fallback, authentication protocol and command coverage. |
| Service lifecycle | Start and check the host service independently of consumer cutover. A disabled agent must never be selected. Only explicit administrative action can restore direct routing after cutover. |
| Native clients | Provide a host-local Client API with structured results, service errors, health and statistics. |
| Transport | Require an explicit `tcp`, `tls` or `both` policy before cutover. Keep legacy server rows usable without enabling the agent. |
| TLS | Support certificate-based mutual authentication (mTLS) and external pre-shared keys (EPSK). Accept only combinations that the packaged TLS implementation can enforce. |
| Routing | Determine eligibility separately for authentication, authorization and accounting. Apply transport order before numeric priority. Recover preferred servers without replaying an operation whose outcome is unknown. |
| Connections | Support dedicated connections and negotiated single connection mode independently for each server. |

### 5.2 Security requirements

The agent has two interfaces for applications on the SONiC host: a TCP proxy for existing TACACS+ libraries and a Client API for native applications. Neither interface may accept connections from outside the host. The proxy must bind exclusively to loopback, which limits where a connection can originate but does not identify the local process that opened it. The Client API uses a Unix domain socket, so the host can also restrict which local users and groups may connect. The socket's filesystem permissions must grant access only to approved local principals.

Every TLS connection requires mutual authentication. Each server row must specify exactly one complete credential choice, either mTLS or EPSK, without storing raw keys in the row. For mTLS the agent must verify the server's configured identity regardless of whether it sends SNI, check certificate revocation and present its own client identity. Server-only authentication, disabling certificate verification and applying shared-secret obfuscation inside TLS are prohibited.

The configured transport policy must remain in force when a connection fails. In `tls` mode, a configuration error, failed handshake, expired credential, restart or loss of every TLS server must never make classic TCP eligible. An operator who selects `both` explicitly accepts that a failed TLS connection can result in unencrypted upstream traffic. The CLI must disclose that risk before accepting the change, and diagnostics must identify the active mode and every transition to TCP.

The confidentiality requirement extends to diagnostic data. Logs, configuration validation errors, crash reports and other diagnostic output must exclude credentials and user data.

### 5.3 Configuration and management requirements

The SONiC CLI and YANG model must represent TCP servers, TLS servers and service settings in the separate tables defined in [section 9.3](#93-config-db-enhancements). A change to one table can invalidate another. For example, a new listener address can make a previously valid upstream point back to the proxy. Validation must therefore cover the effective configuration on CLI changes, startup, restore and reload. Only a complete server list with valid credentials and consistent host and listener settings may take effect.

### 5.4 Scalability and performance requirements

The agent must bound the resources that concurrent AAA requests can consume on the host. These bounds apply to listener connections, concurrent sessions, queued work, packet sizes and upstream request rates. They must also account for the work that precedes the first exchange with a server. For example, when several consumers need a shared connection to the same server, the agent must serialize connection establishment to avoid initiating a TLS handshake for each waiting consumer. Neither configuration processing nor TLS establishment may run on the switching data plane or delay its initialization at boot.

### 5.5 Backward compatibility requirements

Installation and upgrade must leave the behavior of an unmodified SONiC configuration unchanged. A compatible package upgrade must also preserve an operator's decision to use the agent. Although SONiC retains the original TCP configuration for rollback, loss of the agent after cutover must never cause consumers to resume direct connections. An operator must verify that the direct configuration works before removing the feature or downgrading to an image without the new schema.

### 5.6 Serviceability requirements

An operator must be able to determine where a consumer sent a request and how the agent handled it. Diagnostics must show the administrative state, effective consumer destination, listener readiness, applied configuration and any changes awaiting restart. For each operation, the operator must be able to identify eligible servers, the negotiated transport and any failover, and use request counters to distinguish upstream denials from service unavailability, overload and rejected configuration. Security policy changes must be visible even when made directly in CONFIG_DB.

### 5.7 Exemptions and unsupported items

This design does not change which commands require authorization or accounting, introduce shell interception, replace AAA method selection, or require existing components to adopt gRPC. Raw public key TLS, network-facing IPC, changes to SAI and platform vendor APIs are outside the scope.

## 6. Architecture design

The proposed architecture moves the point at which SONiC selects a remote TACACS+ server from each host consumer to a shared agent. The two paths below show how this changes the role of `hostcfgd`, which supplies connection settings to the consumers in both designs.

### 6.1 Existing SONiC TACACS+ architecture

In the existing architecture, each consumer chooses a remote server from an ordered list prepared by `hostcfgd`. The `AAA` table determines whether the consumer uses TACACS+ and where it appears in the method order. For the TACACS+ method, `hostcfgd` combines the defaults in `TACPLUS|global` with the overrides in each `TACPLUS_SERVER|<host>` row, sorts the result by descending numeric priority and renders the PAM and NSS configuration. It then notifies the audit plugin to reload.

```text
CONFIG_DB -> hostcfgd -> PAM and NSS configuration -> host consumers -> TCP servers
```

Once a consumer has read the list, it can open a connection to any server on it without consulting `hostcfgd` again.

### 6.2 Proposed central agent architecture

In the proposed architecture, the local proxy is the only TACACS+ destination that `hostcfgd` supplies to consumers after cutover. Merely placing it first in the existing list would allow a consumer to try the next remote server if the proxy stopped responding. That retry would bypass the agent and any requirement to use TLS. Removing the remote destinations from the generated list closes this path while leaving the original rows in CONFIG_DB available to the agent.

The two paths from CONFIG_DB in the diagram reflect this division of responsibility. `hostcfgd` supplies the local endpoint to the applications, while the agent reads the remote server rows and applies the upstream transport policy.

```text
CONFIG_DB -----> hostcfgd -----> PAM, NSS, shell and audit consumers
    |                                        |
    |                                        | TACACS+ over loopback TCP
    |                                        v
    |                              +----------------------+
    +----------------------------->| tacacsrs-agentd      |----> TLS servers
                                   | proxy and Client API |      (mTLS or EPSK)
Native clients ---- gRPC/UDS ----->| shared AAA routing   |----> TCP servers
                                   +----------------------+      (if permitted)
                                             ^
                                             |
                                   Credential providers
```

The two request paths converge at the agent's routing decision. For authentication, for example, a request from PAM and one from a native client draw on the same set of eligible servers and the same pool of authentication slots. The interfaces can still have different retry strategies. If the first server is unreachable, the agent can apply the retry policy of the interface that accepted the request without changing which servers are eligible.

### 6.3 Component responsibilities

Responsibility for a request passes from the host consumer to the agent at the local interface. The components that prepare the configuration on either side must agree on the endpoint and its credentials before that handoff can succeed.

| Component | Responsibility |
| --- | --- |
| systemd | Supervise one `tacacsrs-agentd.service` instance per SONiC OS instance and restart the process on failure. |
| `hostcfgd` | Reconcile service enablement separately from consumer selection. Render the selected view, coordinate local endpoint and secret changes, and notify consumers. |
| Host consumers | Retain existing AAA decisions and send TACACS+ to the rendered destination. Consumers that read CONFIG_DB independently must honor the same destination selection. |
| SONiC loader | Observe CONFIG_DB, normalize rows, resolve references through providers, validate and publish the server list, local services and policy. |
| Agent | Own the proxy and Client API, admission limits, upstream connections, transport choice, response delivery and diagnostics. |
| Provisioning services | Install and rotate protected objects. Expose only the material needed by the agent and the authorized host configuration service. |

### 6.4 Repositories and modules

TACACS-RS supplies the agent and its client interfaces. SONiC packages these components in the base image and manages them through CONFIG_DB and the host services.

| Repository or area | Role in the integration |
| --- | --- |
| `authscaffold/tacacs-rs` | Provides `tacacsrs-agentd`, the SONiC configuration loader, credential providers, upstream routing and failover, the Client API, `tacacsrs-agent-health` and integration tests. |
| `sonic-buildimage` and `sonic-yang-models` | Build the host package from a pinned source revision. Install the daemon, health client, unit and service permissions in the base OS and define the CONFIG_DB schema. |
| `sonic-host-services` | Update `hostcfgd`, PAM and NSS templates and plugin reload handling. Where available, use the `ssl_profile` consumer hook to advance the next credential refresh. |
| `sonic-utilities` | Provide separate service and routing controls, configuration validation and redacted show commands for readiness and operational state. |
| `sonic-mgmt` | Test direct, staged and proxied operation, TLS, recovery, service lifecycle and rollback on supported images. |

## 7. High-level design

The design separates the lifetime of the agent process, the path a host application uses to reach it and the lifetime of an upstream TACACS+ session. An operator can start the process without changing the application path. Once the agent carries production traffic, it can replace an upstream connection without changing that path again. The distinction matters during failure recovery: a service restart, a failed server connection and an interrupted authentication exchange each leave different state available for recovery.

### 7.1 Feature type and deployment model

SONiC runs `tacacsrs-agentd.service` as a native systemd service in the host network namespace. PAM, NSS, bash and audisp share that namespace, so one instance of the agent serves the host regardless of how many ASICs the switch contains. The agent can continue to use its last valid configuration during a CONFIG_DB interruption, subject to the [source freshness limit](#runtime-policy).

Service startup and traffic selection have separate administrative controls in `TACPLUS_AGENT|global`. `hostcfgd` uses `enabled` to manage the systemd unit and `use_agent` to determine which destination to supply to consumers.

| `enabled` | `use_agent` | Desired service state | Destination rendered by `hostcfgd` |
| --- | --- | --- | --- |
| `false` | `false` | Stopped (default). | Existing direct servers. |
| `true` | `false` | Running for validation. | Existing direct servers, unchanged. |
| `true` | `true` | Running and selected. | Only the configured loopback endpoint, regardless of readiness. |
| `false` | `true` | Invalid configuration. | Reject the change. Never select a disabled agent. |

The intermediate state, `enabled=true` and `use_agent=false`, gives the operator a way to test both the local listeners and upstream connectivity on the running switch. A successful test establishes that the agent can handle the test request. Only an explicit change to `use_agent` authorizes `hostcfgd` to redirect production traffic.

### 7.2 Existing consumer proxy path

The proxy path divides a consumer's direct connection into two independently configured connections. The first runs from the consumer to the agent over loopback; the second runs from the agent to the remote server. A switch that reaches its TACACS+ server through the management VRF illustrates why the distinction matters. Before cutover the consumer needs the VRF to reach the server. After cutover the consumer connects to `127.0.0.1:49` in the host namespace, and only the agent needs the management VRF. Copying the server row into the consumer's configuration would apply the remote routing constraint to the local connection.

`hostcfgd` generates the loopback destination directly in the PAM and NSS configuration, including the settings consumed by the bash and audisp plugins. It takes the address and port from the proxy settings, uses the global authentication type and sets a timeout that covers the agent's operation budget. The generated entry omits remote source addresses and management VRFs. Since the entry exists only in the consumer files, switching between direct and proxied operation leaves both server tables in CONFIG_DB unchanged and consumes none of the eight TCP server slots.

The existing `libtac` clients continue to exchange TACACS+ packets over TCP after `hostcfgd` publishes the files and reloads the audit plugin. The change of destination preserves PAM login order, failthrough and the flags governing local authorization and accounting.

The local hop carries unobfuscated TACACS+ packets by default, even on a switch with a global passkey. A sufficiently privileged host process can therefore observe authentication data. To enable local obfuscation, the operator sets `proxy_credential_source` to `global`. The agent and `hostcfgd` then use the same passkey from `TACPLUS|global`. If that key is unavailable, validation rejects the change.

SONiC already allows an operator to select a TACACS+ method before provisioning any servers. For example, `config aaa authentication login tacacs+` sets the login method independently of the server list. With an empty list, the [PAM login template](https://github.com/sonic-net/sonic-host-services/blob/master/data/templates/common-auth-sonic.j2) emits no `pam_tacplus.so` entries and retains `pam_unix.so` for local authentication.

The agent follows the same principle of independent configuration. Once the operator sets `enabled=true` and `use_agent=true` with a valid proxy configuration, `hostcfgd` renders the loopback destination without waiting for a health check or an upstream server. In this case PAM has a TACACS+ destination even if the agent has no eligible upstream. A reachable proxy returns `ERROR` for an operation it cannot route; an unavailable proxy causes a local connection failure. The existing AAA policy determines how the consumer handles either outcome. Adding a server later requires no further change to `use_agent`.

| Transition | Required behavior |
| --- | --- |
| Enable without cutover | Set `enabled=true` with `use_agent=false`. Start the unit and expose listener, configuration and upstream health. Leave existing traffic on direct servers even if startup or validation fails. |
| Select the agent | With the service and proxy enabled in configuration, set `use_agent=true`. Prepare both consumer files, replace each atomically and notify dependent services. If publication fails, restore the prior view and selection and report the error. |
| Active listener or local key change | Validate both sides before switching. Coordinate listener activation, consumer reload and draining of old sessions. If activation fails, retain or restore the previous pair and report degradation. A same-port rebind can interrupt service. |
| Outage, restart or boot with the feature already selected | Keep the loopback-only view, even while the agent is pending or unhealthy. Report service failure and follow existing local AAA policy. Never infer administrative disablement from a failed health check. |
| Return to direct routing | Clear `use_agent`. Render the current direct server list, which can be empty, and reload consumers. Keep the agent running for diagnostics. |
| Disable the service | Once `use_agent=false` and `hostcfgd` has restored direct routing, set `enabled=false` and stop the unit. A combined disable must restore direct routing first. |

### 7.3 TACACS+ TLS transport

TACACS+ over TLS begins with a TLS 1.3 handshake on a dedicated endpoint. The server table tells the agent which protocol the peer expects: `TACPLUS_SERVER` designates a classic endpoint, normally on TCP port 49, and `TACPLUS_SERVER_TLS` designates a TLS endpoint, normally on TCP port 300. As required by [RFC 9887 section 3.1](https://www.rfc-editor.org/rfc/rfc9887.html#section-3.1), the agent starts the TLS handshake as soon as the TCP connection opens and never upgrades a classic connection in place. To prevent replay of early data, [section 5.1.2](https://www.rfc-editor.org/rfc/rfc9887.html#section-5.1.2) requires the agent to wait for the full handshake, including mutual authentication, to complete before sending any TACACS+ data.

The agent never retries a TLS endpoint in clear text. Any [fallback to classic TCP](#76-ordered-failover-and-recovery) uses a separate server from `TACPLUS_SERVER`.

The TACACS+ clients used by PAM, NSS, bash and audisp assign session IDs independently, without coordinating their choices. Two clients can therefore use the same ID at the same time. The proxy can distinguish those sessions by the local connections on which they arrived, but the upstream server loses that distinction when the agent forwards both sessions over a [shared connection](#75-single-connection-model). The agent therefore maps each local connection and session ID pair to an upstream ID that is unique among active sessions on the upstream connection. It uses the mapping to route each reply to the originating client and restore the client's original ID.

Remapping a session ID also affects how the proxy handles an obfuscated packet body. The session ID and the secret for that hop both contribute to the obfuscation stream, so changing the header alone would prevent the recipient from recovering the message. The proxy decodes the body with the incoming ID and secret before rewriting the header, then applies the protection required on the outgoing hop. It preserves the message data and sequence number in both directions.

On the TLS hop, [RFC 9887 section 4](https://www.rfc-editor.org/rfc/rfc9887.html#section-4) requires the agent to set `TAC_PLUS_UNENCRYPTED_FLAG` on every TACACS+ packet. The flag indicates that the TACACS+ body is unobfuscated inside the encrypted TLS record.

Each hop retains its own obfuscation mode for the duration of the session. A mismatch on the local hop causes the proxy to reject the request, whereas a mismatch on the upstream hop requires the agent to terminate the affected session, retire the faulty connection and report a protocol error.

### 7.4 TLS credential choices

Certificate-based mutual authentication (mTLS) is the preferred mechanism for TACACS+ over TLS. The switch and server each present a certificate and prove possession of the corresponding private key. Deployments that provision a shared external key can select EPSK instead. The [TLS server fields](#tls-servers) must specify exactly one mechanism per server. Both mechanisms authenticate the switch and the server.

| Choice | Peer authentication |
| --- | --- |
| mTLS | Load the CA bundle, client certificate chain and matching private key from a [SONiC SSL profile or explicit files](#79-secret-and-certificate-material). Present the client chain and prove possession of the key. Require the upstream server to authenticate the client. Validate the server chain against the CA bundle, check validity and revocation, and match its identity against the configured DNS name or server address. |
| EPSK | Resolve the external identity and secret reference, restrict the handshake to the configured hash and key exchange, and verify the negotiated choice before sending TACACS+ data. Reject certificate fallback and incompatible exchanges. |

For mTLS, the server's network address and the identity the agent expects in its certificate can differ. In the [configuration examples](#configuration-examples), the agent connects to `192.0.2.30` but expects a certificate for `aaa.example.net`. Sending that name in the SNI extension helps the server select a certificate. Disabling SNI omits the name from the handshake without changing the expected identity. Only when the row omits `domain_name` does the agent use the row's hostname or IP address for verification. The expected identity must match a subject alternative name of the corresponding type, with no fallback to the certificate common name.

With EPSK there is no certificate to match, so `domain_name` serves only as an optional SNI input.

### 7.5 Single connection model

Single connection mode allows several independent TACACS+ sessions to share one transport connection. A session comprises an initial request and any continuation packets needed to complete the exchange. In the default, dedicated mode, each such exchange occupies its own connection. On a TLS server this means that two simultaneous sessions ordinarily require two handshakes, even when both use the same client identity.

Setting `single_connection` allows the agent to negotiate reuse with the server. The agent opens one connection and sends the first session's request, holding any other sessions for that server until the first reply indicates whether the server accepts multiplexing. A refusal leaves the first session on its own connection and requires dedicated connections for the others. Acceptance permits the agent to send packets for both sessions on the connection shown below.

```text
Local session A ----+
                    +-- agent -- negotiated connection -- upstream server
Local session B ----+             (distinct session IDs)
```

The distinct upstream session IDs let the agent associate replies with A or B even if both clients chose the same local ID. The sessions share the cost of a TLS handshake but still count separately against the admission limits for their respective operations.

Connection reuse also determines when a credential change takes effect. A new session on the shared connection would use the identity established in the original handshake, regardless of which credentials the agent has since loaded. When the server or its credentials change, the agent must therefore stop assigning new sessions to the old connection.

### 7.6 Ordered failover and recovery

Failover follows an ordered list of eligible servers for each AAA operation. The lists can differ because a server that accepts accounting records need not accept authentication requests. To construct each list, the agent filters the upstream rows by `server_type` and orders the permitted transports according to `transport_mode`. Numeric priority then ranks the servers within each transport.

| `transport_mode` | Selection order | When no eligible peer remains |
| --- | --- | --- |
| `tcp` | TCP only, highest numeric priority first. | Return service failure. |
| `tls` | TLS only, highest numeric priority first. | Return service failure, even if TCP rows exist. |
| `both` | All TLS candidates in descending priority, then TCP candidates in descending priority. | Return service failure after permitted attempts. |

Transport precedence in `both` mode is absolute: a TLS server at the lowest priority of 1 precedes a TCP server at the highest priority of 64. Within a transport, the loader breaks priority ties by normalized host and then port so that Redis enumeration order cannot change the result. It preserves the resulting order in the RFC 9950 server list and retains the numeric priority in the SONiC row for configuration round trips.

The `both` policy supports onboarding switches while a deployment moves from classic TACACS+ to TLS. It permits the agent to try a classic TCP server after all eligible TLS servers fail. This is an intentional deviation from [RFC 9887 section 5.1.1](https://www.rfc-editor.org/rfc/rfc9887.html#section-5.1.1), which prohibits fallback to a non-TLS connection even during migration. The operator must select `both` explicitly, and the agent must report each transition to TCP and its cause.

An invalid server row or an unresolved credential causes the agent to reject the entire proposed configuration. Dropping just the invalid TLS rows could turn a configuration error into an unintended TCP-only policy.

The result of each attempt determines whether the agent can safely try another server. A connection failure before transmission leaves the request unsent. A valid TACACS+ `ERROR` reply provides a different assurance: the server received the request but did not complete it, as defined in [RFC 8907 section 4.4](https://www.rfc-editor.org/rfc/rfc8907.html#section-4.4). Under the default `ordered-safe-retry` strategy, either outcome allows the agent to try the next eligible server for an initial request. It continues in order within the original deadline, trying each eligible server at most once. If all return `ERROR`, the agent returns the last valid `ERROR` to the caller and retains the previous server preference. With `deferred-failover`, the caller receives the first `ERROR` immediately.

A lost or invalid reply leaves the outcome uncertain. The server might already have recorded an accounting event, for example, so repeating the request could create a duplicate. The agent stops retrying in this case even if an earlier server returned `ERROR`. A definitive denial also ends the request. Once an interactive authentication challenge has begun, the conversation stays on its original server and the agent forwards any subsequent `ERROR` to the caller.

Recovery restores a preferred route for subsequent work without disturbing exchanges already in progress. A failed route becomes eligible for a recovery trial after the configured interval, or earlier as a last resort within the permitted transports. A successful trial restores the route's preference for the operation it exercised. For this reason, an optional accounting probe cannot establish that authentication or authorization has recovered.

### 7.7 Native UDS interface

The native Client API lets a host application submit an AAA operation and receive a structured result without encoding TACACS+ packets. It uses gRPC over a protected Unix domain socket, by default `/run/tacacs/tacacs.sock`. The [TACACS-RS protobuf definitions](https://github.com/authscaffold/tacacs-rs/blob/cee3d5640861abbc6cea56c729e4f388f6da6bce/libraries/tacacsrs_ipc/proto/tacacsrs_agent.proto) define the messages for the methods below. Applications that use the loopback proxy need no gRPC dependency.

| Method | Contract |
| --- | --- |
| `TacacsAgent.AuthenticatePap` | Unary PAP authentication with user and session context. The PAM `auth_type` setting does not change this method or add interactive exchanges. |
| `TacacsAgent.Authorization` | Submit the requested service or command, privilege and arguments. Return the authorization result and response arguments. |
| `TacacsAgent.Accounting` | Submit an accounting record with session and command context. Return the upstream result or a service error with delivery state. |
| `Diagnostics.Statistics` and `AgentHealth.Details` | Read operational statistics and component health. The standard gRPC health service provides readiness and liveness checks. |

A native client receives a TACACS+ result, including a valid upstream `ERROR` after permitted attempts are exhausted, or a `ServiceError` describing why the agent could not return a result. The latter includes the category, phase, delivery state, retry advice, configuration generation and attempt. If the socket itself is unavailable, the client experiences a local service failure. In the absence of a reply the caller cannot assume that the upstream server never received the request.

### 7.8 SONiC ConfigDB integration

`hostcfgd` and the agent derive different views of the switch's TACACS+ configuration from the same CONFIG_DB tables. `hostcfgd` uses the administrative settings to manage the unit and select the destination it supplies to applications. The agent uses the complete server list, credential references and policies to route each operation. The distinction is visible after cutover: editing a remote server can change the agent's next connection while leaving every application's loopback destination unchanged. [Section 9.3](#93-config-db-enhancements) specifies the fields in each table.

| CONFIG_DB table | Owner and effect |
| --- | --- |
| `AAA` | Existing host AAA method selection and local fallback. |
| `TACPLUS` | Existing global client defaults and shared network defaults. |
| `TACPLUS_SERVER` | Classic upstream servers used for direct operation and agent TCP routing. |
| `TACPLUS_SERVER_TLS` | TLS peers and protected credential references. Only the agent and management tools interpret these rows. |
| `TACPLUS_AGENT` | Host service enablement, consumer selection, local services, transport selection, runtime policy, certificate revocation, preparation limits and daemon settings. |

The decision to start the agent must be available while the daemon is stopped. `hostcfgd` therefore reads the administrative settings at startup and subscribes to changes alongside the existing AAA and TACACS+ tables. On an unmodified image, the absence of agent configuration leaves the unit stopped and consumers on the direct path. After cutover, however, a database outage, a missing required setting or an invalid update provides no evidence that the operator intended to restore direct routing. The loopback destination remains in effect.

The agent applies configuration in *generations*. Each generation contains the server lists, resolved credentials, local services and policies that passed validation together. A change to a TLS server and its revocation policy, for example, can involve several Redis keys. Acting on the first keyspace notification alone could pair the new server with the old revocation policy. Instead, the agent coalesces related notifications and reads a consistent snapshot of the relevant tables. It repeats the full read after any interruption to the subscription.

The agent evaluates each snapshot as a candidate to replace the active generation:

1. Parse the rows, apply defaults and resolve the global passkey if selected for the proxy. Normalize names and endpoints, check duplicates and reject upstream self-targets.
2. Build the per-operation candidate lists and policy. Resolve protected objects, validate every configured server and prepare the local services. Validate staged rows even when their transport is inactive.
3. Publish a complete validated generation. Coordinate host-visible changes with `hostcfgd` as described in [section 7.2](#72-existing-consumer-proxy-path). New work takes the applied policy. Existing work keeps its captured deadlines and session binding. Drain replaced connections and prevent reuse of retired credentials.
4. On rejection, retain the previous valid generation within the applicable stale limits and report the cause. With no valid generation, remain unready and continue observing the source. A valid later snapshot can restore service without a process restart.

A listener change also affects processes outside the agent. Where the two addresses and ports can coexist, the agent binds the replacement before draining the old listener. If the bindings conflict and the replacement fails, the agent must restore the prior listener and retry with bounded backoff. Until `hostcfgd` and the agent agree on the endpoint, diagnostics must not report the replacement as active.

### 7.9 Secret and certificate material

The preferred way to provision mTLS credentials is to reference a SONiC SSL profile by `tls_profile_id`. Each profile ID names a directory under `/etc/sonic/ssl-certs/`. Deployments that manage certificates outside this directory can specify explicit files in the [TLS server row](#tls-servers). For servers that use EPSK, `psk_secret_ref` selects a key-only profile. The loader determines the authentication mechanism from the configured fields and rejects incomplete or mixed choices before opening any file.

mTLS and EPSK profiles share the ownership and permissions defined by the [syslog over TLS profile layout](https://github.com/govi-nokia/SONiC/blob/0408898d49791540b2ae20455228bc167fd91a3f/doc/syslog/syslog-over-tls-hld.md#22-trust-material-and-ssl-profiles). The directory and its files belong to `root:ssl-certs`, with mode `0750` on the directory and `0640` on each credential file. Membership in `ssl-certs` gives the agent read access to the credentials while the provisioning authority retains write access.

**mTLS profile (preferred for certificate authentication).** The agent verifies the server against the profile's CA bundle and authenticates itself by presenting its client certificate chain and proving possession of the corresponding private key. For `tls_profile_id` set to `aaa-east`, the loader resolves the following three files in `/etc/sonic/ssl-certs/aaa-east/`.

| Profile file | Use by the agent |
| --- | --- |
| `ca-bundle.pem` | CA certificates for validating the upstream server chain (`server-authentication/ca-certs`). |
| `cert.pem` | Client leaf certificate containing the public key, followed by the intermediate certificates needed to present the client chain (`client-identity/certificate`). |
| `key.pem` | Private key matching the client leaf certificate. |

The proposed [SONiC `ssl_profile` host service](https://github.com/sonic-net/sonic-host-services/pull/565) provides installation and rollback of the three mTLS files for gNSI Certz. Its installation interface takes a certificate, private key and CA bundle.

**Explicit mTLS files.** A provisioning service that uses another directory layout can supply the client certificate chain and private key in separate files or in one PEM file. The combined PEM contains the leaf certificate, any intermediates in issuer order and exactly one matching private key. The loader reads the file once and parses both the chain and the key from that snapshot. In either layout the CA bundle remains separate, since presenting a certificate as part of the client chain gives the agent no basis for trusting it as an issuer of server certificates.

The host provisioning policy determines which directories the loader may read, independently of the paths supplied in CONFIG_DB. A path that resolved to an approved file during configuration validation can resolve elsewhere after a file replacement, so the loader must enforce containment every time it opens a file. It accepts only absolute paths to regular files and rejects traversal, links that escape an approved directory, unsafe ownership and write access by anyone other than the provisioning authority. Since `tls_client_pem` contains a private key, the same access restrictions apply to it as to `tls_client_private_key`. Only paths may appear in CONFIG_DB, never the PEM contents.

**EPSK profile.** The local profile ID and the identity presented to the server serve different purposes. In the [configuration example](#configuration-examples), `psk_secret_ref` is `east-01`, so the agent reads `/etc/sonic/ssl-certs/east-01/psk.bin`. During the TLS handshake the agent presents `psk_identity`, `switch-01`, so the server can select its copy of the shared key. The server does not need to know the switch's profile ID.

An EPSK profile contains one file, `psk.bin`, with 16 through 4096 raw key bytes. The provisioning tool installs the key as a regular file with the profile permissions described above. The provider rejects unsafe ownership or permissions, symbolic links and files with multiple hard links. Support for provisioning a key-only EPSK profile remains a separate integration task.

**Validation and rotation.** The CLI or service that provisions a profile coordinates its replacement and rollback. Replacing credentials under an existing ID requires no CONFIG_DB update or change to the consumer destination. For EPSK, the provisioning tool replaces `psk.bin` atomically. When the ID changes, the tool prepares the new profile before updating `psk_secret_ref` and retains the previous profile while an active configuration or rollback depends on it.

The agent checks all referenced credentials at startup and periodically thereafter, using [`credential_refresh_interval_seconds`](#runtime-policy) to bound the interval between checks. A filesystem event for a referenced file or its directory advances the next check so that a replacement takes effect promptly. On hosts with the `ssl_profile` service, a profile notification can advance the same check after installation, deletion or checkpoint restoration. The [syslog over TLS validation example](https://github.com/govi-nokia/SONiC/blob/0408898d49791540b2ae20455228bc167fd91a3f/doc/syslog/syslog-over-tls-hld.md#32-manual--lab-validation) illustrates how a provisioning tool can invoke `notify_profile_update` over D-Bus. Periodic refresh also covers manual updates, so operators need no separate notification step.

The agent validates a replacement for every server that references the changed profile or explicit files. For mTLS this includes validating the CA bundle, the client certificate chain and the correspondence between the private key and the leaf certificate. A successful rotation makes the replacement available to new sessions and retires connections authenticated with the old credentials.

Invalid credentials prevent initial activation of the affected configuration. If a refresh fails, the agent reports degraded health and may continue using the previous valid generation only until the [credential stale deadline](#runtime-policy) or certificate expiry, whichever comes first. Successful revalidation restores service.

**Classic TCP credentials.** Under the [SONiC TACACS+ passkey encryption design](../tacacs-passkey/TACACSPLUS_PASSKEY_ENCRYPTION.md), the `key_encrypt` flag describes the passkey stored in the same row. An authorized host service resolves the two together so that the agent can use the correct wire key without receiving the host's master key or treating ciphertext as a passkey. The CLI may request a validation result without receiving key material.

### 7.10 Error handling

The agent must preserve the distinction between a decision made by a TACACS+ server and a failure to obtain that decision. A denial completes an exchange. A service failure can leave the outcome unknown, in which case the agent must report what it knows about delivery without treating the request as denied or assuming it can safely repeat it.

| Condition | Behavior |
| --- | --- |
| Authentication failure or authorization denial | Return the result to the caller. Do not try a different server to obtain a different decision. |
| Valid upstream TACACS+ `ERROR` | For an initial request under `ordered-safe-retry`, try each remaining eligible backup in order within the original deadline. If all attempts return `ERROR`, return the last valid `ERROR` to the caller. With `deferred-failover` or an active conversation, return the `ERROR` immediately. |
| Eligible upstream unavailable | Apply the transport and replay rules in [section 7.6](#76-ordered-failover-and-recovery). Report the selected route and failure category. |
| Invalid TLS identity, revocation failure or key exchange mismatch | Reject the connection before sending TACACS+ data. Apply the configured route policy without relaxing verification on that peer. |
| No usable route, overload or deadline expiry | Return an appropriate TACACS+ `ERROR` when framing and delivery permit, otherwise close the affected connection. Return a structured error to native clients. Do not turn service failure into a denial. |
| Lost source or credential freshness | Report degradation, enforce the independent stale deadlines and withdraw upstreams on expiry. Keep observation and health reporting active. |
| Proxy unavailable | Render the destination selected by `use_agent` and report the outage. Consumers configured for loopback follow the existing AAA failure policy until service recovers or the operator changes the selection. |
| Invalid startup-only change | Reject invalid values. Show a valid but unapplied change as restart required; keep the effective value until restart. |

### 7.11 Serviceability and debug

The TACACS-RS health API exposes the state of the running agent to both operators and monitoring software. The [health client](https://github.com/authscaffold/tacacs-rs/blob/cee3d5640861abbc6cea56c729e4f388f6da6bce/executables/tacacsrs_agent_health/README.md) queries the standard gRPC startup, liveness and readiness probes over the Client API socket. A readiness result summarizes the service as a whole. It requires an applied configuration, bound listeners, at least one eligible upstream and, when enabled, a successful watchdog probe for the current server set. An accounting server alone can satisfy the upstream requirement even when no server accepts authentication.

`AgentHealth.Details` explains a probe result through individual component checks, including the datastore, listeners, upstream availability, watchdog, degradation reasons and runtime revisions. `Diagnostics.Statistics` adds per-operation routing, connection state, retry delays, negotiated TLS parameters and request counters. Both calls return snapshots without initiating upstream traffic or changing the routing state. The [examples in section 9.4](#94-logs-counters-and-show-commands) show how to retrieve these snapshots as JSON and correlate them with the state transitions recorded in the systemd journal.

When the Client API is disabled, the gRPC probes and snapshot calls are unavailable. The daemon continues to report service state through systemd notifications and the journal.

### 7.12 Host service dependencies

The base OS package supplies the daemon, `tacacsrs-agent-health` client, systemd unit, SONiC loader, TLS library and credential providers. The service needs access to the Redis socket and read-only access to credentials. It uses its runtime directory for the local socket and optional statistics, and the configured CRL cache for persistent revocation data. Network privileges must be limited to those necessary for the selected port and local bindings, with the TCP proxy restricted to host loopback.

A compatible host upgrade preserves both administrative settings while the old process drains within its shutdown budget. Restarting the agent can interrupt AAA, but the interruption must not cause consumers to switch to direct TCP. After restart the operator can verify recovery by checking the listeners, applied generation and routes. Downgrading to an image without the agent requires an explicit return to direct routing and disablement of the unit before the downgrade.

## 8. SAI API

No SAI API changes are required for this feature. The agent does not program ASIC_DB or require changes to SWSS, `orchagent`, `syncd`, APPL_DB or forwarding hardware.

## 9. Configuration and management

SONiC maintains the administrative state of the agent separately from its server configuration. An operator can provision a server without making it eligible for traffic, run the service without selecting it for host applications, and change the permitted upstream transports without reconfiguring those applications. The management interfaces expose these decisions through the same CONFIG_DB rows that `hostcfgd` and the agent read at startup and on subsequent changes.

### 9.1 systemd service

Systemd supervises the agent process, while `hostcfgd` determines whether the service should run. The base OS installs `tacacsrs-agentd.service` in the disabled state so that installing the package leaves existing switches on the direct path. At boot and whenever the configuration changes, `hostcfgd` uses `TACPLUS_AGENT|global.enabled` to decide whether to start or stop the unit. The unit fragment below defines the fixed service settings. The SONiC integration supplies the remaining validated [process settings](#process-settings) at startup.

```ini
[Unit]
Description=SONiC TACACS+ agent
After=database.service

[Service]
Type=notify
NotifyAccess=all
ExecStart=/usr/sbin/tacacsrs-agentd --sonic --host-integration systemd
StandardError=journal
Restart=on-failure
RuntimeDirectory=tacacs
CacheDirectory=tacacs
SupplementaryGroups=ssl-certs
NoNewPrivileges=true
```

The unit orders startup after `database.service` without coupling the agent's lifetime to database restarts. At shutdown the unit's stop timeout must allow the daemon its configured time to drain outstanding work.

The daemon uses the `systemd-notify` helper to send `READY=1` once its enabled listeners have bound. `NotifyAccess=all` allows systemd to accept the helper's notifications on behalf of the unit. Startup can complete while the agent is still waiting for configuration or its first upstream server. The [health API](#711-serviceability-and-debug) reports that distinction to operators; `hostcfgd` uses the administrative settings alone to select the consumer destination.

### 9.2 CLI and configuration model enhancements

The proposed Click extensions to `config tacacs` and `show tacacs` distinguish settings that belong to an individual TLS server from policies that govern the entire service. A TLS command identifies a server by host, with `--port` and `--priority` mapping to `tcp_port` and `priority`. An agent command identifies a policy row by name and uses hyphens in field names. Existing TCP commands retain their syntax, including `--pri`, `--port`, `--timeout`, `--auth_type` and `--use-mgmt-vrf`. [Section 9.3](#93-config-db-enhancements) defines the defaults for omitted fields. The proposed command spelling is subject to `sonic-utilities` review.

**Configure an mTLS server.** In this example the agent connects to `192.0.2.30` and verifies the server certificate against the DNS name `aaa.example.net`. Provision the [SONiC SSL profile](#79-secret-and-certificate-material) `aaa-east` with the trusted CA bundle, client certificate chain and private key. Configure the permitted CRL distribution point before adding the server. The `--tls-profile-id` option takes the same bare profile ID as syslog.

```text
config tacacs agent set certificate_revocation --allowed-distribution-point 'http://pki.example.net/crl/*'
config tacacs tls add 192.0.2.30 --priority 60 --domain-name aaa.example.net --sni-enabled true --tls-profile-id aaa-east
```

For explicit mTLS files, replace `--tls-profile-id aaa-east` in the preceding command with **one** of the following option sets. Both assume that the host approves `/etc/credentials/` for TACACS+ credentials and differ only in whether the client certificate chain and private key occupy separate files or a single PEM file.

```text
--tls-ca-certificate /etc/credentials/ca.pem --tls-client-certificate /etc/credentials/client.crt --tls-client-private-key /etc/credentials/client.key

--tls-ca-certificate /etc/credentials/ca.pem --tls-client-pem /etc/credentials/client.pem
```

**Start the agent with mTLS.** The first command requests connection reuse for `192.0.2.30`. The remaining commands require TLS for upstream traffic, limit the authentication queue to 32 requests across the service and start the agent.

```text
config tacacs tls modify 192.0.2.30 --single-connection true
config tacacs agent set global --transport-mode tls --local-listen-address 127.0.0.1
config tacacs agent set authentication --max-queued-requests 32
config tacacs agent set global --enabled true
show tacacs agent status
```

Existing consumers still use their direct servers. The operator can inspect agent health and exercise the proxy at this stage. The following command selects the agent for all host TACACS+ traffic regardless of its current readiness:

```text
config tacacs agent set global --use-agent true
show tacacs agent status
show tacacs agent counters
```

**Optional EPSK server.** To add a second TLS server that authenticates with an external pre-shared key, provision `/etc/sonic/ssl-certs/east-01/psk.bin` and configure `192.0.2.20` with the same key for identity `switch-01`. The lower priority places this server after the mTLS server in the initial selection order.

```text
config tacacs tls add 192.0.2.20 --priority 48 --psk-identity switch-01 --psk-secret-ref east-01
```

Only an explicit transport policy change can permit fallback from TLS to TCP. Changing a server's priority cannot move it between transports. Before accepting `config tacacs agent set global --transport-mode both`, the CLI must warn that a TLS failure can send AAA traffic over classic TCP in violation of RFC 9887. Configuration management must display the same warning when restoring this mode.

To [return to direct routing](#72-existing-consumer-proxy-path), run `config tacacs agent set global --use-agent false` and confirm that the effective consumer destination has returned to the direct servers. Only then, if the agent is no longer needed, stop it with `config tacacs agent set global --enabled false`.

The extensions to `sonic-system-tacacs.yang` express the credential alternatives as nested, mandatory YANG choices alongside the new tables, typed row keys and field constraints. The outer `choice` selects mTLS or EPSK. Within mTLS, a second choice selects a profile ID or explicit files. Both file layouts require the CA bundle, so only the client identity belongs in the innermost choice between separate files and a combined PEM. This structure rules out both an empty choice and a mixture of fields from different choices.

A change of credential source must replace the entire choice atomically. Deleting the old reference first would leave an incomplete row, while adding the new fields first would mix two choices. The CLI validates the resulting row and its dependencies before committing the change. The loader must enforce the same constraints when it receives direct CONFIG_DB edits or restored rows.

All management interfaces share the same Redis datastore and the same validation and redaction requirements. REST and gNMI interfaces that expose the SONiC model operate on those rows without introducing an independent REST datastore. The agent preserves the SONiC priority convention when translating the rows into the ordered [RFC 9950](https://www.rfc-editor.org/rfc/rfc9950.html) server model and TACACS-RS YANG policy resources.

### 9.3 Config DB enhancements

The proposed CONFIG_DB schema adds `TACPLUS_SERVER_TLS` for individual TLS peers and `TACPLUS_AGENT` for service policy. It extends the existing TCP configuration with the network, connection and operation settings that the agent can apply to either transport. Existing switches retain their `AAA`, `TACPLUS` and `TACPLUS_SERVER` rows, including legacy fields that the agent does not interpret. Validation rejects unknown agent rows, misplaced settings and unknown TLS fields.

`TACPLUS_AGENT` accepts seven keys: `global`, `authentication`, `authorization`, `accounting`, `candidate_preparation`, `certificate_revocation` and `process`. Every enabled agent requires `global`. The other rows take their defaults where applicable, subject to the requirements of the configured servers. For instance, the default revocation policy has no permitted distribution points, so an mTLS server requires additional revocation configuration.

CONFIG_DB stores one hash per `TABLE|key`. In the corresponding `config_db.json` representation used in the examples, scalar values are strings and lists of distribution points are SONiC leaf-lists. The new Boolean fields use `true` and `false`, integers use decimal notation unless otherwise specified, and enumerations require the exact spellings shown in the tables.

Changes normally apply to new work after a successful [configuration reload](#78-sonic-configdb-integration). Deleting a server removes it from selection for new sessions. Removing an optional field restores its inherited value or default, and removing an optional policy row restores its defaults if the resulting configuration is valid. A required field cannot be satisfied by an empty string, nor can a required row be deleted while the feature depends on it. Process settings take effect only on restart.

#### Global defaults and TCP servers

The loader resolves a TCP setting first from the server row, then from `TACPLUS|global`, and finally from the schema default. Suppose the global timeout is 10 seconds and a server row explicitly specifies 5 seconds. Although 5 seconds is also the schema default, removing that field would change the server's timeout to 10 seconds. The loader must therefore preserve the distinction between an omitted field and an explicit default value.

| Field | Scope and default | Effect |
| --- | --- | --- |
| `auth_type` | Global and TCP; `pap`, `chap`, `mschap` or `login`. Default `pap`. | Selects the consumer's authentication exchange. The agent forwards the exchange without changing the method. |
| `timeout` | Global and TCP; 1-60 seconds, default 5. | Supplies the direct consumer timeout and fallback for a TCP server with no override. See [common server fields](#common-server-fields) for the agent's use. |
| `passkey` | Global and TCP; optional, subject to existing SONiC length and character constraints. | The server key overrides the global key. Neither key automatically applies to the synthetic loopback destination or TLS. |
| `key_encrypt` | Global and TCP; Boolean, default `false`. | Describes the stored passkey in the same row. An inherited key uses the flag from the row that supplied it. |
| `src_intf` | Global; optional SONiC source interface. | Supplies the upstream source interface unless the server specifies its own interface or source IP. |
| `traceid_authorization` | Global; Boolean, default `false` on supporting images. | Preserves the consumer's existing command authorization trace ID behavior. |

In direct operation PAM can select the authentication type configured for each server. With a single loopback destination, PAM begins the exchange before the agent chooses an upstream server. `hostcfgd` therefore uses the `auth_type` from `TACPLUS|global` for the local entry. Every server used for authentication must support the selected method.

The proposed `egress_intf` and `binding_policy` defaults on `TACPLUS|global` apply to both TCP and TLS connections opened by the agent without changing direct client behavior. Settings owned by `AAA` and `TACPLUS` remain in those tables and must not be duplicated in `TACPLUS_AGENT`.

#### Common server fields

Each row in `TACPLUS_SERVER|<host>` or `TACPLUS_SERVER_TLS|<host>` represents one logical server. The two tables each admit up to eight rows, so staging TLS servers does not reduce the number of TCP servers the switch can retain. The following fields describe the agent's input for both transports. Per-server source selection, forced egress, binding policy, connection reuse and operation filtering extend the existing SONiC TCP schema without changing the capabilities of direct clients.

| Field | Accepted values and default | Mapping and behavior |
| --- | --- | --- |
| Row key `ipaddress` | Required `inet:host`: IPv4, IPv6 or DNS hostname. | Maps to `address`. Generate the stable server name `sonic-server-<host>` independently of priority. |
| `priority` | Integer 1-64, default 1. | Larger numbers precede smaller numbers within a transport. The loader orders the list before publication. |
| `tcp_port` | Integer 1-65535. TCP default 49; TLS default 300. | Maps to `port`. Explicit alternate ports are preserved. |
| `timeout` | Integer 1-60 seconds. TCP inherits the global value; TLS defaults independently to 5. | Bounds a server attempt, including connection establishment and handshake. It can shorten admission or exchange time but cannot extend the request deadline. |
| `single_connection` | Boolean, default `false`. | Maps to `single-connection`. `true` requests negotiation; it does not guarantee peer support. |
| `server_type` | `all` (default) or a comma-separated, nonempty set of `authentication`, `authorization`, `accounting`. | Maps to `server-type`. A server participates only in the listed operations. Do not combine `all` with individual operations. |
| `vrf` | `mgmt` or `default`; omitted means no explicit VRF. | Maps to `vrf-instance`. An interface can imply a VRF. An explicit management VRF must agree with the interfaces. |
| `src_ip` | Optional local IPv4 or IPv6 address. | Maps to `source-ip`. Suppresses inherited `src_intf`. Reject an explicit source IP and source interface in the same row. |
| `src_intf` | Optional SONiC interface, otherwise inherit global `src_intf` if applicable. | Maps to `source-interface`. Derive a source address without forcing the egress device. With no source constraint, the kernel selects the address. |
| `egress_intf` | Linux device name, 1-15 characters. Inherit the global value, otherwise unset. | Maps to `tacacsrs:egress-interface`. Restrict egress to this device. |
| `binding_policy` | `best-effort` or `strict`. Inherit the global value, otherwise `best-effort`. | Maps to `tacacsrs:binding-policy`. Strict binding fails if a constraint is unavailable. Best effort permits a logged retry without an unavailable local constraint, never relaxed TLS verification. |

The management model exposes a single VRF selection under the existing SONiC name `vrf`. Input adapters that also recognize `vrf_name` must normalize `default` and an empty selection to no explicit VRF and reject conflicting selections.

Server identity must be unique across both tables after normalization. The loader ignores case and a trailing dot in DNS names, canonicalizes IP literals and treats IPv4-mapped IPv6 addresses as IPv4 while preserving distinct loopback addresses. It rejects duplicate normalized endpoints as well as duplicate logical names, even when the rows for a logical name specify different ports.

An upstream server in either table must not resolve to the proxy's own address and port. Because a hostname can resolve to a different address after validation, the agent checks for this conflict both during validation and when opening a connection. This prevents aliases such as `localhost` from routing a request back to the proxy.

#### TLS servers

Each `TACPLUS_SERVER_TLS|<host>` row adds the peer's TLS identity and authentication settings to the common server fields. The loader determines whether the row specifies mTLS or EPSK from the fields the operator supplied, before applying any EPSK defaults. Otherwise, inserting a default such as `psk_hash` could make a valid mTLS row appear to contain both credential families. An explicitly supplied EPSK field is incompatible with mTLS even when its value equals the default.

| Field | Accepted values and default | Requirement and mapping |
| --- | --- | --- |
| `domain_name` | Optional nonempty DNS name. | Maps to `domain-name`. Selects the expected mTLS identity and, when enabled, the SNI name. |
| `sni_enabled` | Boolean, default `false`. | Maps to `sni-enabled`. `true` requires `domain_name` for either credential family. |
| `tls_profile_id` | Bare SONiC SSL profile ID, no default. | Preferred mTLS source. Selects all three profile files. Excludes all explicit file fields. |
| `tls_ca_certificate` | Absolute path to a PEM CA bundle, no default. | Required for either explicit file layout. Supplies the trust anchors for upstream server verification. |
| `tls_client_certificate` | Absolute path to a PEM certificate chain, no default. | Required with `tls_client_private_key`. List the client leaf first, followed by any intermediates in issuer order. |
| `tls_client_private_key` | Absolute path to a PEM private key, no default. | Required with `tls_client_certificate`. The key must match the client leaf. |
| `tls_client_pem` | Absolute path to a combined client PEM, no default. | Supplies the client chain and key together. Excludes `tls_client_certificate` and `tls_client_private_key`. |
| `psk_identity` | Nonempty external identity, 1-255 octets. | Required for EPSK. Maps to `tls13-epsk/external-identity`, the identity presented to the server during the TLS handshake. |
| `psk_secret_ref` | Bare EPSK profile ID, no default. | Required for EPSK. The SONiC provider resolves the symmetric key reference to `/etc/sonic/ssl-certs/<psk_secret_ref>/psk.bin`. |
| `psk_hash` | `sha-256` (default) or `sha-384`. | EPSK only. Selects the hash and compatible TLS 1.3 cipher suites. |
| `psk_key_exchange` | `psk-dhe` (default) or `psk-only`. | EPSK only. Require the selected exchange. Explicit PSK-only mode omits DHE and its forward secrecy. |
| `psk_key_exchange_groups` | Optional colon-separated ordered list of unique supported groups. | Only for `psk-dhe`. Omission uses the implementation's preferred groups. Reject an empty list, unknown group or use with `psk-only`. |

`tls_profile_id` must match `[A-Za-z0-9._-]+`. Reject `.` and `..`, the reserved gNMI identity `gnxi`, prefixes, directory separators and empty IDs. Explicit paths must meet the [host credential access rules](#79-secret-and-certificate-material). No mTLS field may coexist with a `psk_*` field.

`psk_secret_ref` retains the EPSK identifier syntax `[A-Za-z0-9][A-Za-z0-9_-]{0,63}` and excludes the reserved profile `gnxi`. It accepts neither a path nor a filename in place of the profile ID. TLS rows must reject encoded keys, inline private material, `passkey`, `cipher_suites` and `certificate_verify` overrides.

The accepted group names for `psk_key_exchange_groups` are `x25519`, `secp256r1`, `secp384r1`, `secp521r1`, `ffdhe2048`, `ffdhe3072`, `ffdhe4096`, `ffdhe6144` and `ffdhe8192`. The reference implementation prefers `secp384r1:secp256r1` when the list is omitted. The packaged provider must support every selected group and hash or validation fails.

#### Agent listeners and transport

Within `TACPLUS_AGENT|global`, `hostcfgd` interprets `enabled` and `use_agent` to control service startup and consumer cutover. The daemon uses the transport policy and `tacacsrs:local-services` settings to determine how to handle requests once running. Both local interfaces default to enabled, but neither starts the service. A running agent requires at least one interface, and management must retain a way to report health if the Client API is disabled.

| Field | Accepted values and default | Effect |
| --- | --- | --- |
| `enabled` | Boolean, default `false`. | Start or stop `tacacsrs-agentd.service`. Starting it alone leaves the direct client view unchanged. |
| `use_agent` | Boolean, default `false`. | Select the [loopback destination](#72-existing-consumer-proxy-path) for all host TACACS+ transactions. Requires `enabled=true` and `tacacs_proxy_enabled=true`. No runtime readiness check or minimum server count applies. Reject disabling the proxy while selected. |
| `transport_mode` | Required: `tcp`, `tls` or `both`. No default. | Selects upstream classes as specified in [section 7.6](#76-ordered-failover-and-recovery). Independent of listener enablement. |
| `tacacs_proxy_enabled` | Boolean, default `true`. | Serve legacy consumers. If false, omit listener address, port and local credential selection. |
| `local_listen_address` | Required when the proxy is enabled. IPv4 or IPv6 loopback literal. | Together with the port, forms `tacacs-proxy-endpoint`. Reject wildcard and non-loopback binds. |
| `local_listen_port` | Integer 1-65535, default 49 when enabled. | Local TCP port. Format IPv6 endpoints as `[address]:port`. Port zero is invalid. |
| `proxy_credential_source` | `none` (default) or `global`. | `none` maps to unobfuscated local TACACS+. `global` requires the passkey from `TACPLUS\|global` for both the proxy and consumers. |
| `client_api_enabled` | Boolean, default `true`. | Serve the local gRPC API. This setting does not enable network IPC. |
| `client_api_endpoint` | Absolute UDS path under `/run/tacacs`, at most 107 path bytes. Default `/run/tacacs/tacacs.sock`. | Select the shared local socket. Validate path ownership, collisions and consumer compatibility before rebinding. |
| `unix_socket_mode` | Octal permission string, default `0660`. | Map to the numeric YANG permission bits (default 432). Restrict access to the approved owner and group. Reject access for others. |
| `max_connections` | Positive `uint16`, default 512. | Maximum simultaneous connections per enabled listener. |
| `max_client_api_streams` | Positive `uint16`, default 64. | Maximum concurrent HTTP/2 streams per Client API connection. |
| `connection_lifetime_seconds` | Positive `uint32`, default 300 seconds. | Maximum local connection lifetime including setup and reply delivery. Expiry can interrupt outstanding requests. |

The loader supplies the proxy with the selected local credential independently of the upstream server list. `hostcfgd` makes the same selection for the consumer, using the client's supported no-secret representation for `none`.

The loopback timeout must accommodate the entire operation, including delivery of the reply. An upstream timeout bounds only one attempt. If a consumer and the first upstream server both have five-second timeouts, the consumer can give up just as the agent becomes free to try the next server. For this reason `hostcfgd` cannot simply copy a server timeout into the local entry. Validation must compare each consumer's supported timeout with the configured operation budgets.

SONiC adapts the generic listener model to the existing TACACS+ libraries by enabling the proxy alongside the Client API and requiring a loopback endpoint before cutover. The SONiC value `none` maps to the model's `unobfuscated` credential source, while `global` reuses the existing passkey without introducing a `proxy_shared_secret` field in CONFIG_DB.

#### Runtime policy

Runtime policy governs how the agent admits and retries requests, reuses connections and responds to a loss of configuration or credential freshness. These settings apply across the service unless a field names a specific interface. The additional fields in `TACPLUS_AGENT|global` below map to `tacacsrs:runtime-policy`.

For this and the remaining policy rows, the corresponding YANG names use hyphens in place of underscores. Positive `uint16` and `uint32` values exclude zero and have upper bounds of 65535 and 4294967295 respectively. The tables specify the effect of zero wherever it is permitted.

| Field | Accepted values and default | Effect |
| --- | --- | --- |
| `client_api_failover_strategy` | `ordered-safe-retry` (default) or `deferred-failover`. | Selects same-request retry policy for the Client API. |
| `tacacs_proxy_failover_strategy` | `ordered-safe-retry` (default) or `deferred-failover`. | Applies to the initial proxy request only. Continuations stay on their server. |
| `failover_recovery_interval_seconds` | Positive `uint32`, default 30 seconds. | Delay before a failed route receives a recovery trial. A last-resort trial may run earlier. |
| `upstream_connection_idle_timeout_seconds` | `uint32`, default 60 seconds. | Retain an unused connection with no bindings or operation preferring it. Zero evicts it immediately. |
| `connect_preflight` | `disabled` (default) or `accounting-watchdog`. | Optionally send one accounting `WATCHDOG` on opening an accounting-capable client. |
| `max_upstream_packets_per_second` | Positive `uint32`, default 512 packets per second. | Aggregate admission rate across operations, with a one-second burst. |
| `max_packet_body_length` | Positive `uint32`, default 65536 bytes. | Bounds downstream proxy frames and upstream responses. Must cover each operation's body limit. |
| `max_proxy_sessions_per_connection` | Positive `uint16`, default 64. | Maximum concurrent TACACS+ sessions on a single proxy connection. |
| `proxy_frame_read_timeout_seconds` | Positive `uint32`, default 15 seconds. | Bounds reading a downstream frame or waiting on an idle connection with no active session. |
| `source_stale_timeout_seconds` | Positive `uint32`, default 300 seconds. | Bound use of the last valid configuration after loss or rejection of the source. |
| `credential_stale_timeout_seconds` | Positive `uint32`, default 300 seconds. | Bound use of referenced material after invalidation, refresh failure or loss of an active credential monitor. |
| `credential_refresh_interval_seconds` | Positive `uint32`, default 60 seconds. | Maximum scheduled delay between refresh attempts. File changes, profile notifications and approaching expiry can advance the next check. |
| `shutdown_timeout_seconds` | Positive `uint32`, default 30 seconds. | One deadline for graceful drain and cleanup, captured when shutdown starts. |

The two failover strategies differ in when another server can receive work. With `ordered-safe-retry`, the agent may try the next eligible server for the current request if replay is safe. With `deferred-failover`, the agent makes one attempt and accounts for the failure when selecting a route for subsequent requests. Both strategies operate within the transports allowed by `transport_mode`.

The agent tracks the freshness of configuration and credentials independently. A successful read of CONFIG_DB, for example, says nothing about the validity of a private key the agent could not reload. Each grace interval starts at the first observed failure of its own input. Retries, unrelated successful refreshes and policy edits cannot extend it. If either interval expires, the agent withdraws the server list and reports that it is not ready until the affected input passes validation as part of a complete configuration.

#### Operation limits

The agent limits authentication, authorization and accounting independently, with the proxy and Client API sharing the capacity assigned to each operation. For example, an authentication request arriving through the proxy competes for the same authentication slots as a native request. It does not occupy an accounting slot, although both operations remain subject to the aggregate rate limit.

`TACPLUS_AGENT|authentication`, `TACPLUS_AGENT|authorization` and `TACPLUS_AGENT|accounting` populate the corresponding `runtime-policy` containers. Where defaults differ, the table lists them in that order.

| Field | Accepted values and default | Effect |
| --- | --- | --- |
| `request_timeout_seconds` | Positive `uint32`, default 30 seconds. | Active budget from before admission through connection, retries and active exchanges. A reload or retry cannot extend it. |
| `prompt_idle_timeout_seconds` | Positive `uint32`, default 120 seconds. Authentication only. | Maximum wait for each downstream `CONTINUE` after a challenge. Pause the active request budget during this wait. |
| `max_body_length` | Positive `uint32`, defaults 4096, 16384, 16384 bytes. | Maximum encoded request body. Must not exceed `max_packet_body_length`. |
| `max_in_flight_requests` | Positive `uint32`, default 64. | Active admissions for this operation. A proxy conversation releases its slot while waiting for user input. |
| `max_queued_requests` | `uint32`, default 64. | Additional waiting requests. Zero permits immediate admission only. |
| `max_packets_per_second` | Positive `uint32`, defaults 128, 256, 512 packets per second. | Per-operation admission rate with a one-second burst, also subject to the aggregate rate. |

The queue belongs to the operation, so trying a different server cannot provide another queue slot. The agent rejects excess work locally when the queue is full and preserves existing work and queue order if a limit is lowered.

Rate limits count admissions rather than individual wire transmissions. An initial request and each admitted continuation consume capacity, whereas a retry of the initial request reuses its admission.

#### Candidate preparation

Candidate preparation limits bound the work the agent can perform while validating a replacement configuration. A candidate can reference the same object several times or require the agent to retain both decoded material and copies of the original payload. Limiting the number of server rows alone would not bound either cost. The agent therefore tracks elapsed time, resolution attempts and retained bytes, rejecting the candidate before publication if any limit is exceeded.

`TACPLUS_AGENT|candidate_preparation` maps to `runtime-policy/candidate-preparation`. All three fields take positive `uint32` values.

| Field | Default | Effect |
| --- | --- | --- |
| `timeout_seconds` | 30 seconds | Total preparation budget from admission through publication commit. |
| `max_resolution_requests` | 256 | Maximum resolution attempts, counting repeated references. |
| `max_retained_material_bytes` | 67108864 bytes | Bound decoded material and retained payload copies during preparation. This is not a process memory cap. |

#### Certificate revocation

The revocation policy determines where the agent may obtain certificate revocation lists and whether it can establish an mTLS connection when fresh evidence is unavailable. All mTLS servers share the policy in `TACPLUS_AGENT|certificate_revocation`, which maps to `tacacsrs:certificate-revocation` under the TACACS+ resource. Configure permitted distribution points before activating certificate rows. An EPSK-only deployment requires no CRL configuration.

| Field | Accepted values and default | Effect |
| --- | --- | --- |
| `enforcement` | `hard-fail` (SONiC default), `soft-fail` or `warn-only`. | Hard fail requires fresh evidence. Soft fail permits a previously validated CRL during the grace interval if refresh is unavailable. Warn only logs unavailable evidence and permits the connection. A confirmed revocation always rejects the peer. |
| `soft_fail_grace_seconds` | 1-2592000 seconds, default 86400. | Maximum grace after the original CRL `nextUpdate` in soft-fail mode. |
| `allowed_distribution_point` | Ordered list of HTTP URL patterns, each 1-2048 characters. No implicit destinations. | At least one allowed pattern is required for mTLS. Restrict CRL retrieval to matching locations. |
| `prefetch_distribution_point` | Ordered list of exact HTTP URLs, each 1-2048 characters. Default empty. | Fetch these CRLs at startup. Every URL must match an allowed pattern. |
| `allow_private_addresses` | Boolean, default `true`. | Permit private and unique local CRL destinations. Loopback, link-local, unspecified and multicast destinations remain excluded. |
| `fetch_timeout_seconds` | 1-60 seconds, default 5. | Maximum duration of a CRL fetch including resolution, connection and body transfer, subject to the request deadline. |
| `max_crl_bytes` | 1024-67108864 bytes, default 16777216. | Maximum size of one downloaded CRL. |
| `cache_directory` | Optional absolute directory under `/var/cache/tacacs`, up to 4096 characters. | Persist validated CRLs and revalidate them on startup. Omission disables persistent caching. |

SONiC requires revocation checking and overrides the library's disabled default with `hard-fail`. The alternatives `soft-fail` and `warn-only` reduce assurance when fresh evidence is unavailable, so diagnostics must identify either override.

The agent checks revocation when establishing a connection. A refreshed CRL applies to subsequent handshakes; it does not reauthenticate sessions on an established connection.

#### Process settings

Process settings take effect when the host service creates the daemon runtime. The service first validates `TACPLUS_AGENT|process` and, if validation fails, reports the error and waits for correction. A valid change to this row while the daemon is running remains pending until restart. Diagnostics must show both the pending and effective settings while redacting protected paths.

| Field | Accepted values and default | Daemon input and effect |
| --- | --- | --- |
| `worker_threads` | Positive integer representable as `usize` on the target, default 1. | `--worker-threads`; number of runtime workers. Validate against package resource limits. |
| `host_integration` | Fixed to `systemd` by the unit. | `--host-integration systemd` supplies the notifications required by `Type=notify`. Reject conflicting overrides. |
| `verbose` | Integer 0-4. SONiC default 2. | Number of `-v` flags: off, warning, information, debug or trace. Keep redaction and mandatory security event reporting independent of verbosity. |
| `statistics_file` | Optional absolute file under `/run/tacacs`. Default absent. | `--statistics-file`; publish an atomic read-only snapshot once per second. Require an existing parent, reject symlinks and socket or input collisions. Omission disables file export. |
| `upstream_watchdog_interval_seconds` | Positive `uint64` seconds, default absent. | `--upstream-watchdog-interval-seconds`; periodically submit accounting `WATCHDOG` records. Omission disables periodic probing. A failed probe withdraws readiness until recovery. |

The loader needs the configuration source, Redis endpoint and database index to locate the very first row. The unit and SONiC loader must therefore supply these inputs before the first read. Once connected, the loader obtains policy, listeners and servers from CONFIG_DB and must not combine them with competing `--runtime-policy`, `--local-services`, inline server or file configuration. The two listener enablement fields express the service mode, and the selected credential source replaces any inline proxy secret.

#### Configuration examples

The migration in this example moves a switch from direct TCP to mTLS while preserving its AAA method lists. First, the operator moves the existing traffic to the proxy. Keeping the original TCP server in service makes it possible to verify forwarding before introducing TLS. The operator then configures an mTLS server and changes the upstream transport policy without changing the local endpoint. Each fragment shows only the CONFIG_DB entries relevant to that stage. The passkey placeholder represents the switch's existing TCP credential.

**Direct TCP baseline.** Initially, `hostcfgd` directs consumers to `192.0.2.10:49` through the management VRF. Because the server row omits `timeout` and `passkey`, the consumers use the five-second timeout and passkey from `TACPLUS|global`.

```json
{
  "TACPLUS": {
    "global": {
      "auth_type": "pap",
      "timeout": "5",
      "passkey": "<existing-passkey>"
    }
  },
  "TACPLUS_SERVER": {
    "192.0.2.10": {
      "priority": "64",
      "tcp_port": "49",
      "vrf": "mgmt"
    }
  }
}
```

**Start the service without moving traffic.** The new `TACPLUS_AGENT` row makes a second path to the original TCP server available for testing. A request sent to `127.0.0.1:49` reaches the server through the agent over the management VRF, while existing clients continue to receive the direct destination `192.0.2.10:49` because `use_agent` is still `false`.

```json
{
  "TACPLUS_AGENT": {
    "global": {
      "enabled": "true",
      "use_agent": "false",
      "transport_mode": "tcp",
      "local_listen_address": "127.0.0.1",
      "local_listen_port": "49",
      "proxy_credential_source": "none"
    }
  }
}
```

**Cut over to the proxy.** Change only `use_agent` in the preceding row. `hostcfgd` now supplies `127.0.0.1:49` as the sole destination for all existing consumers without adding a loopback server to CONFIG_DB. The management VRF and global passkey still apply to the agent's upstream connection. Neither applies to the local connection because the listener is on loopback and `proxy_credential_source` is `none`.

```json
{
  "TACPLUS_AGENT": {
    "global": {
      "use_agent": "true"
    }
  }
}
```

**Require TLS with an mTLS server.** Provision the `aaa-east` profile and stage the revocation policy and server row before switching `transport_mode` to `tls`. The following configuration replaces the agent settings and adds the TLS table. The original TCP row remains available for deliberate rollback.

```json
{
  "TACPLUS_AGENT": {
    "global": {
      "enabled": "true",
      "use_agent": "true",
      "transport_mode": "tls",
      "local_listen_address": "127.0.0.1",
      "failover_recovery_interval_seconds": "30"
    },
    "authentication": {
      "max_in_flight_requests": "16",
      "max_queued_requests": "32"
    },
    "certificate_revocation": {
      "enforcement": "hard-fail",
      "allowed_distribution_point": ["http://pki.example.net/crl/*"]
    }
  },
  "TACPLUS_SERVER_TLS": {
    "192.0.2.30": {
      "priority": "60",
      "domain_name": "aaa.example.net",
      "sni_enabled": "true",
      "single_connection": "true",
      "vrf": "mgmt",
      "tls_profile_id": "aaa-east"
    }
  }
}
```

The agent now connects to `192.0.2.30:300` using the client identity in `aaa-east` and verifies the server certificate against `aaa.example.net`. The TCP server at priority 64 remains ineligible because `tls` excludes it before the agent compares priorities.

**Alternative mTLS credential layouts.** If the host provisions explicit files instead of the `aaa-east` profile, replace `tls_profile_id` in the `192.0.2.30` row with exactly one of the following fragments in a single update. The server address, expected DNS identity, other common fields and revocation policy remain unchanged.

Separate client certificate and private key:

```json
{
  "tls_ca_certificate": "/etc/credentials/ca.pem",
  "tls_client_certificate": "/etc/credentials/client.crt",
  "tls_client_private_key": "/etc/credentials/client.key"
}
```

Combined client certificate chain and private key:

```json
{
  "tls_ca_certificate": "/etc/credentials/ca.pem",
  "tls_client_pem": "/etc/credentials/client.pem"
}
```

**Optional EPSK server.** For a second TLS server that uses an external pre-shared key, provision the `east-01` profile and add the following row to `TACPLUS_SERVER_TLS` alongside `192.0.2.30`. The mTLS server comes first because its priority is 60 and the EPSK server's priority is 48. The authentication mechanism itself does not affect server order.

```json
{
  "TACPLUS_SERVER_TLS": {
    "192.0.2.20": {
      "priority": "48",
      "tcp_port": "300",
      "vrf": "mgmt",
      "psk_identity": "switch-01",
      "psk_secret_ref": "east-01",
      "psk_hash": "sha-256",
      "psk_key_exchange": "psk-dhe",
      "psk_key_exchange_groups": "secp384r1:secp256r1"
    }
  }
}
```

**Optional mixed transport.** Changing only `transport_mode` to `both` permits unencrypted upstream TCP after TLS failure, in violation of RFC 9887 section 5.1.1. Apply this update only if the deployment explicitly accepts the exception.

```json
{
  "TACPLUS_AGENT": {
    "global": {
      "transport_mode": "both"
    }
  }
}
```

With both TLS servers configured, the mixed policy places the TCP server last despite its higher numeric priority. The agent first tries `192.0.2.30:300` and can advance to `192.0.2.20:300` if the initial request is safe to retry. If neither TLS server is reachable and the agent has not transmitted the request, it can try `192.0.2.10:49`. A denial from the first server completes the exchange and leaves both later candidates unused.

Throughout these transport changes the consumer continues to contact `127.0.0.1:49`. Returning `transport_mode` to `tls` removes the TCP server from consideration without deleting its row or requiring another consumer cutover.

### 9.4 Logs, counters, and show commands

`show tacacs agent status` distinguishes the destination configured for host applications from the upstream route selected for each AAA operation. The service and listener fields indicate whether the agent can accept requests. `Use agent` and `Consumer destination` show whether the host has directed applications to the agent. Before cutover, for example, a healthy agent reports `Use agent: false` and the direct server list. After cutover, the per-operation entries identify the remote endpoints and transports the agent uses on behalf of those applications.

The following output illustrates a switch operating in `both` mode after cutover, with neither TLS route available for authentication.

```text
show tacacs agent status
  Service enabled: true
  Systemd unit: tacacsrs-agentd.service (active)
  Proxy: ready
  Use agent: true
  Consumer destination: 127.0.0.1:49
  Proxy credential source: none
  Client API: ready
  Applied generation: 12
  Restart required: no
  Transport mode: both
  Warning: TCP fallback after TLS failure violates RFC 9887 section 5.1.1
  Authentication: 192.0.2.10:49 (TCP, failed over)
  Reason: no eligible TLS server
  Authorization: 192.0.2.30:300 (TLS 1.3, mTLS)
  Accounting: 192.0.2.20:300 (TLS 1.3, EPSK)
```

Only authentication has fallen back to TCP in this example. The host applications still contact `127.0.0.1:49`, and the agent continues to use mTLS for authorization and EPSK for accounting. A check of the local destination alone would miss the downgrade, as would a check of either unaffected operation. The authentication entry and its reason identify both the change of transport and the loss of eligible TLS servers that caused it.

`show tacacs agent counters` reports the following per-server statistics with their discontinuity time. Operation outcomes must remain separate from transport statistics because a rejected login can represent a completed exchange on a healthy connection.

| Scope | Required observations |
| --- | --- |
| RFC 9950 connections | `connection-opens`, `connection-closes`, `connection-aborts`, `connection-failures`, `connection-timeouts`. |
| RFC 9950 traffic | `messages-sent`, `messages-received`, `errors-received`, `sessions`, `cert-errors`. |
| Routing and admission | Eligible and preferred peers by operation, failovers, recovery trials, current active and queued work, overload rejections, expiries and denials. |
| Local services | Listener state, accepts, decode and obfuscation mismatches, local errors and reply delivery failures. |
| TLS | Negotiated protocol and cipher, credential family, effective EPSK exchange and selected group where applicable. For mTLS, report available certificate SHA-256 fingerprints, expiry in RFC 3339 UTC, revocation policy and failures. |
| Configuration | Applied generation, rejected updates, pending restart fields, source and credential freshness, and withdrawal or recovery events. |

Monitoring software can query the agent directly through `tacacsrs-agent-health`. The following commands use the default Client API socket. For a nondefault socket, supply `--endpoint` with the configured path.

```bash
tacacsrs-agent-health --check readiness
tacacsrs-agent-health details --format json
tacacsrs-agent-health statistics --format json
```

The readiness probe exits with `0` for serving, `1` for not serving, `2` for invalid arguments and `3` for a failed query or timeout. For `details` and `statistics`, exit status `0` means the query succeeded, even if the agent reports degraded health. Monitoring software can inspect the component checks in `details` and correlate them with routing and connection counters in `statistics`. The latter returns the RFC 7951 operational tree rooted at `ietf-system-tacacs-plus:tacacs-plus`. An unavailable measurement must be identified as unavailable because zero indicates an observed value.

The [structured event log](https://github.com/authscaffold/tacacs-rs/blob/cee3d5640861abbc6cea56c729e4f388f6da6bce/docs/errors.md#structured-json-logging-and-verbosity) records how the agent reached its current state. The daemon writes one JSON record per event to standard error, which systemd captures in the journal. The following command displays the journal messages without adding a second layer of journal metadata:

```bash
journalctl -u tacacsrs-agentd.service -o cat
```

For example, after a failover the current statistics identify the preferred server, while the journal records the connection failure, change of route and subsequent recovery. Each agent record includes a timestamp (`ts`), event name (`event`) and stable code (`code`). Where applicable, the server and connection identifiers let an operator correlate the transition with the corresponding statistics. The agent also records configuration reloads, validation failures, listener and readiness changes, and changes of transport with their cause. It summarizes repeated failures and leaves routine transaction auditing to the AAA services.

Redaction applies equally to show output, logs and generated support reports. All three must omit user passwords, passkeys, EPSK identities and values, profile and object IDs, protected paths and private material.

## 10. Warmboot and fastboot design impact

Warmboot and fastboot preserve the configured choice of AAA path, but a restart of the agent ends the TACACS+ sessions on that path. The agent holds its session state in the host process and programs no state in the ASIC. Preserving forwarding state therefore cannot recover either the local or the upstream connections, and consumers must establish new sessions. The replacement process must never replay an incomplete operation because its predecessor may have sent the request without receiving the reply.

The persisted values of `enabled` and `use_agent` determine where consumers reconnect. With a staged agent (`enabled=true`, `use_agent=false`), consumers continue to contact their servers directly. When both settings are true, consumers retain the loopback destination even while the agent waits for CONFIG_DB, network connectivity or credentials. In that interval, the switch can be forwarding traffic while management access through TACACS+ is still unavailable.

### 10.1 Warmboot and fastboot performance impact

Restoration of the data plane must proceed independently of the time required to restore AAA service. With the feature disabled, boot requires no agent startup, TLS handshake or credential resolution. When enabled, the unit starts after the database service and retries unavailable dependencies asynchronously. Platform initialization and data plane restoration must proceed without waiting for certificate loading, CRL retrieval, DNS resolution, watchdog probes or connection negotiation. The agent opens connections on demand unless the configured policy requests earlier probes.

Qualification requires separate measurements of data plane disruption and time to working management AAA for cold boot, warmboot and fastboot. Compare enabled and disabled runs against a baseline without the feature under otherwise identical image and topology conditions, and evaluate the results against the platform's existing downtime limits.

## 11. Memory consumption

The agent's memory footprint depends on the state of the service, the volume of concurrent work and the number of configurations it must hold in memory. With the service disabled, there is no daemon or connection pool. Starting the service allocates the runtime, listeners, credential objects and any cached CRLs before the first production request arrives. This staged state provides an idle baseline against which to measure the additional memory consumed by local streams and sessions, upstream connections, request buffers and queue reservations.

Configuration changes can raise peak memory consumption even when the request rate is constant. During a certificate rotation, for example, the agent must validate the replacement credentials while the active generation and its connections are still in use. The candidate preparation budget bounds the material retained for validation. It excludes the memory already committed to the running service and its outstanding requests, so it cannot serve as a limit on total resident memory. After publication, the memory associated with the old generation can be released as its remaining work drains.

Host sizing requires measurements of resident and peak memory at the supported listener, session, queue and packet limits. Compare the idle baseline with concurrent authentication and accounting, then repeat reload, failover and rotation under load to verify that drained generations and obsolete credentials are released. Finally, verify that disabling the service stops the process.

## 12. Restrictions/Limitations

The protection provided by TLS extends from the agent to a TLS peer. Its effect on a deployment depends on the permitted transports, the trust placed in local processes and the availability of the host services listed below.

| Area | Restriction |
| --- | --- |
| Transport | Only `tls` prohibits classic upstream TCP while using TLS. `both` permits a downgrade and cannot be described as RFC 9887 compliant. |
| Local hop | Loopback traffic is visible to privileged local observers. TCP obfuscation is not equivalent to TLS. No-secret operation requires compatible consumer libraries. |
| Credential management | Certificate enrollment and issuing keys are external responsibilities. The host must supply protected objects and reachable, permitted revocation sources. |
| Host compatibility | The base image must supply the unit, matching YANG definitions, host templates and SSL profile permissions. |
| Availability | Selecting an unavailable agent can interrupt remote AAA. Keep local recovery access available when changing routing. Consumers remain on loopback until the operator changes the selection. In-flight sessions cannot survive a process replacement. |
| Scope | No chassis-wide proxy, remote Client API, new shell enforcement mechanism or change to existing AAA method policy is proposed. |

## 13. Testing requirements/design

The tests must establish both the AAA result and the path taken to obtain it. The same login can succeed through a direct TCP connection, a proxied TLS connection or an unintended fallback to TCP. Verifying the result alone would miss a failure to enforce the configured transport policy. The unit tests cover the decisions that determine the path, while the system tests compare those decisions with the traffic observed at the host and remote servers.

### 13.1 Unit test cases

Unit tests exercise how the loader and agent turn individual configuration fields and protocol events into routing, admission and retry decisions.

| Area | Expected result |
| --- | --- |
| Existing rows | Omitted TCP fields inherit the correct global values. An explicit override wins. An encrypted key retains the flag of its source row. TLS never inherits the TCP passkey or timeout. |
| Administrative controls | Test all four `enabled` and `use_agent` combinations, omitted settings, and selection with the proxy disabled. Starting a healthy service alone never switches consumers. |
| Server schema | Accept priority 1 and 64, timeout 1 and 60 seconds and explicit alternate ports. Reject out-of-range values, duplicate normalized names or endpoints, misplaced fields and a ninth row in either table. |
| Binding | Exercise source IP versus interface, inherited egress, management VRF and strict versus best-effort behavior. Reject conflicting VRF inputs and explicit source selectors. |
| Host rendering | Verify that the generated loopback entry uses the global authentication type. With `none`, omit the global passkey even if configured. With `global`, use that passkey on both sides and reject a missing key. |
| Filtering | Reject TCP and TLS upstreams that resolve to the proxy endpoint. Check IPv4, IPv6, mapped addresses, DNS aliases and distinct loopback destinations. |
| Credential choice | Accept complete EPSK and mTLS rows. Reject partial or mixed credentials, inline material, unsafe IDs, verification bypass, TLS passkeys and unknown TLS fields. |
| SSL profile selector | Round-trip `tls_profile_id` with value `aaa-east` through CLI, YANG and CONFIG_DB. Resolve exactly the three PEM files under `/etc/sonic/ssl-certs/aaa-east/`. Reject prefixed or empty IDs, `gnxi`, `.` or `..` and directory separators. |
| EPSK profile selector | Round-trip `psk_secret_ref` with value `east-01` through CLI, YANG and CONFIG_DB. Resolve only `/etc/sonic/ssl-certs/east-01/psk.bin` and present `switch-01` as the configured `psk_identity`. Accept 16 and 4096 raw bytes. Reject 15 and 4097 bytes, `gnxi`, invalid IDs and a profile containing only `key.pem`. |
| Explicit mTLS files | Verify both layouts produce the same trust anchors and client identity as an equivalent profile. Reject a missing CA bundle, an incomplete certificate/key pair, mixed layouts and a combined PEM containing zero or multiple private keys. |
| EPSK | Verify both hashes, DHE defaults, group ordering and explicit PSK-only operation. Reject duplicate, unsupported or empty groups, groups with PSK-only and negotiation of a different mode. |
| Policy | Verify named row defaults, absent and invalid modes, zero queue and idle retention, positive-only limits, authentication-only prompt timeout, and operation bodies larger than the global cap. |
| Ordering | Check all three modes, transport precedence over priority, deterministic ties, per-operation filtering and a lack of eligible servers. Verify that priority edits never move rows between tables. |
| Session handling | Preserve payload and sequence across rewritten session IDs and different hop keys. Reject mode mismatch. Verify upstream TLS packets always omit TACACS+ obfuscation. |
| Failure handling | On both interfaces, verify ordered retry after a valid initial `ERROR` or a failure before transmission. With deferred failover, return the first `ERROR`. Verify that a denial, an uncertain outcome or an `ERROR` after a challenge ends the exchange without replay. Confirm that retries consume the original deadline. |

### 13.2 System test cases

System tests verify that `hostcfgd`, systemd, the agent and the existing consumers agree on the effective configuration as the switch moves between direct, staged and proxied operation.

| Scenario | Expected result |
| --- | --- |
| Staged startup | Start with the unit stopped and direct routing. Enable only the unit and send a diagnostic request through it. Verify that production traffic stays on the direct path until `use_agent` changes. |
| Selection without readiness | Select the agent with no upstream rows and repeat with the proxy temporarily unavailable. Verify loopback-only rendering, the existing AAA failure policy and no direct retries. Add a valid server or restore the proxy and verify service resumes without toggling `use_agent`. Clear `use_agent` with an empty TCP list and compare with direct operation on the baseline image. |
| Consumer routing | Select the agent with all eight TCP server slots occupied. Verify PAM login, NSS lookup, bash authorization and audisp accounting use exactly one loopback destination and only the agent contacts remote peers. Exercise `none` and `global`. Compare both CONFIG_DB server tables before selection, after selection and after rollback to confirm that the rows remain unchanged. Repeat after changing the remote list. |
| Health and journal | With the Client API enabled, query readiness, details and statistics before and after a route failure and recovery. Verify the JSON snapshots and journal transitions agree, and that repeated queries do not initiate upstream traffic. With only the proxy enabled, verify systemd status and journal reporting. |
| Profile lifecycle | Rotate key-only EPSK and manually provisioned or Certz-managed mTLS profiles, including one used by two servers. Verify periodic refresh without notifications, earlier checks on file replacement or a profile event, and recovery after deletion and restoration. Change a file during validation and verify that no partial credential set becomes active. |
| File lifecycle | Establish mTLS with each explicit file layout. Rotate the CA bundle, separate certificate and key, and combined PEM, including atomic replacement by rename. Verify that partial or mismatched updates never become active and that a complete replacement is used on the next connection without a restart. |
| TLS selection | Verify the [mTLS configuration](#configuration-examples) works with only the `aaa-east` profile. Add the optional EPSK server and verify mTLS at priority 60, then EPSK at 48. In `tls`, never connect to the TCP server at 64. In `tcp`, never connect to a TLS server. |
| Mixed transport | In `both`, exhaust the two unavailable TLS routes before TCP. Verify the warning and actual route. Repeat with a terminal denial and uncertain delivery and verify neither results in replay. |
| Upstream `ERROR` | With ordered retry, return `ERROR` from the preferred server and a valid decision from a backup. Then have every eligible server return a distinguishable `ERROR`. Verify one attempt per eligible server in order and delivery of the final `ERROR`. Repeat with a lost backup reply and verify that the agent reports an unknown outcome without another attempt. |
| Recovery | Restore the preferred route and verify a recovery trial and subsequent selection. Confirm accounting-only probes cannot declare other operations healthy. |
| Connection reuse | With simultaneous clients, verify one negotiated shared connection, serialized reconnect, peer refusal of reuse and dedicated mode. Verify continuation affinity after a change in preference. |
| Admission | Saturate each operation from both local interfaces. Verify queue rejection without upstream traffic, preservation of existing waiters after limits shrink, and prompt idle time independent of active time. |
| Reload | Change server rows, policy, credentials and listener address or port without a restart. Exercise a failed rebind, row deletion, rejected candidate and recovery. Confirm startup-only changes remain pending until restart. |
| Source loss | Interrupt Redis and an active credential monitor independently. Verify bounded grace, no deadline extension on repeated failures, route withdrawal at expiry and recovery after complete validation. |
| Service loss and rollback | Fail the selected process and verify systemd restarts it without direct remote retries. Clear `use_agent` deliberately and verify direct routing while the agent stays running. Then clear `enabled` and verify the unit stops. |

### 13.3 Security test cases

Security tests establish which local callers can reach each interface, which credentials the agent will accept and what information it exposes when validation fails.

| Scenario | Expected result |
| --- | --- |
| Listener isolation | Verify reachability from the host, no proxy listener on management or data interfaces, and denied UDS access for unauthorized local users. |
| Mutual authentication | Reject a missing client certificate, mismatched key, expired or untrusted chain, incorrect DNS or IP identity and a server that does not meet mutual authentication requirements. Test the expected identity with SNI both enabled and disabled. |
| Revocation | Test a revoked peer, unavailable or stale CRL, unapproved distribution point and oversized response. Verify hard failure by default and the selected grace or warning behavior on explicit override. |
| Material safety | Reject paths in EPSK IDs, unsafe EPSK files, profile escapes, relative paths, files outside approved directories, links escaping those directories, unreadable files, an empty CA bundle and a certificate/key mismatch. Reject overly permissive private keys and combined PEM files on initial load and rotation. |
| Profile permissions | Verify that the agent reads `psk.bin` and `key.pem` with the same `root:ssl-certs` ownership, `0750` directory mode and `0640` file mode. Reject unsafe EPSK file ownership or permissions on initial load and rotation. |
| Redaction | Inspect normal, failure and debug output, show commands, statistics and support reports. Confirm no secret, password, EPSK identity, profile ID or protected object identifier appears. |

### 13.4 sonic-mgmt test plan

The `sonic-mgmt` integration plan compares the same AAA operations before enablement, after proxy cutover, in each transport mode and after deliberate rollback. The testbed requires a SONiC device with a verified local recovery account, a classic TCP peer and independent mTLS and EPSK peers. Control of certificate issuance and revocation allows the test to vary credential validity independently of network reachability. For each request, correlate the consumer destination and agent status with the operation counts observed at each server. Account separately for deliberate repetitions by the test client and attempts made by the agent so that the results reveal any unintended replay.

Coverage extends to IPv4 and IPv6, the management VRF, simultaneous proxy and native clients, configuration save and restore, credential rotation, host upgrades and rollback with an empty direct server list. During warmboot and fastboot, record readiness, management service interruption, memory consumption and data plane downtime. Review the plan and testbed requirements with `sonic-mgmt` before broad enablement.

### 13.5 Backward compatibility and regression tests

Installing and starting the agent must preserve direct AAA behavior until the operator selects the proxy. Run the existing AAA tests on the baseline image and repeat them on the upgraded image with the service disabled. This comparison isolates the effect of the image change. Repeat the tests with the service running before cutover to isolate the effect of starting the daemon. Across all three runs, verify the method lists, global and per-server keys, priorities, authentication types and direct connections.

Persistence tests must distinguish a compatible image rollback from a downgrade to an image that cannot run the agent. For compatible images, save and restore each valid administrative state and check the destination consumers receive at startup. A staged service must leave direct routing intact, while a selected service must retain loopback-only routing through upgrade and rollback. Include a base OS or schema combination that the integration must reject.

An image without the service cannot honor a saved selection of the proxy. Before that downgrade, explicitly restore and validate direct routing and remove unsupported configuration from the downgrade input. The test succeeds only if the older image loads the preserved TCP configuration and no synthetic loopback server remains.

## 14. Open/action items

Release qualification depends on agreement between the maintainers of the host services, the management model and the agent on the integration points below.

| Item | Owner |
| --- | --- |
| Qualify a target release, systemd unit ordering, service identity, network capabilities, socket ownership and host upgrade combinations. | SONiC release and host service maintainers |
| Confirm the consumer inventory, no-secret wire behavior, supported timeout budgets and coordination of live listener changes. | `sonic-host-services` and AAA maintainers |
| Review revocation enforcement choices and the local trust boundary before release. | SONiC AAA and security reviewers |
| Identify the provisioning tool responsible for key-only EPSK profile installation, rotation and rollback. Qualify shared profile permissions, optional notifications, approved credential directories, file monitoring and privileged credential validation. | Platform and credential service owners |
| Coordinate the SONiC YANG constraints, CLI syntax, loader validation, runtime mappings and redacted diagnostics. | `sonic-buildimage`, `sonic-utilities` and TACACS-RS maintainers |
| Qualify consumer interoperability, resource limits, boot impact, migration and rollback and publish operator guidance. | `sonic-mgmt` and feature owners |

## 15. References

- [RFC 8907: The TACACS+ Protocol](https://www.rfc-editor.org/rfc/rfc8907.html).
- [RFC 7951: JSON Encoding of Data Modeled with YANG](https://www.rfc-editor.org/rfc/rfc7951.html).
- [RFC 8446: The Transport Layer Security (TLS) Protocol Version 1.3](https://www.rfc-editor.org/rfc/rfc8446.html).
- [RFC 9525: Service Identity in TLS](https://www.rfc-editor.org/rfc/rfc9525.html).
- [RFC 9887: TACACS+ over TLS 1.3](https://www.rfc-editor.org/rfc/rfc9887.html), especially [transport separation](https://www.rfc-editor.org/rfc/rfc9887.html#section-3.1) and [TLS fallback restrictions](https://www.rfc-editor.org/rfc/rfc9887.html#section-5.1.1).
- [RFC 9950: A YANG Data Model for TACACS+](https://www.rfc-editor.org/rfc/rfc9950.html).
- [SONiC TACACS+ YANG model](https://github.com/sonic-net/sonic-buildimage/blob/master/src/sonic-yang-models/yang-models/sonic-system-tacacs.yang) and [host configuration daemon](https://github.com/sonic-net/sonic-host-services/blob/master/scripts/hostcfgd).
- [SONiC syslog over TLS: trust material and SSL profiles](https://github.com/govi-nokia/SONiC/blob/0408898d49791540b2ae20455228bc167fd91a3f/doc/syslog/syslog-over-tls-hld.md#22-trust-material-and-ssl-profiles) and [TACACS+ host integration discussion](https://github.com/sonic-net/SONiC/pull/2352#issuecomment-7780569261).
- [SONiC HLD template](../guidelines/hld_template.md) and [feature quality definition](../guidelines/SONiC%20feature%20quality%20definition.md).
- [SONiC TACACS+ improvement HLD](./TACACS+%20Design.md) and [TACACS+ passkey encryption HLD](../tacacs-passkey/TACACSPLUS_PASSKEY_ENCRYPTION.md).
- [SONiC LDAP HLD](./ldap/hld_ldap.md), [gNSI HLD](../mgmt/gnmi/gnsi.md), [gRPC client design](../grpc_client/design_doc.md) and [management framework](../mgmt/Management%20Framework.md).
- TACACS-RS reference revision `cee3d564`: [SONiC mapper](https://github.com/authscaffold/tacacs-rs/blob/cee3d5640861abbc6cea56c729e4f388f6da6bce/libraries/tacacsrs_sonic/src/mapping.rs), [configuration defaults](https://github.com/authscaffold/tacacs-rs/blob/cee3d5640861abbc6cea56c729e4f388f6da6bce/libraries/tacacsrs_config/src/builders.rs), [YANG policy resources](https://github.com/authscaffold/tacacs-rs/blob/cee3d5640861abbc6cea56c729e4f388f6da6bce/libraries/tacacsrs_config/yang/modules/tacacsrs%402026-12-10.yang), [daemon options](https://github.com/authscaffold/tacacs-rs/blob/cee3d5640861abbc6cea56c729e4f388f6da6bce/executables/tacacsrs_agentd/src/cli.rs) and [agent behavior](https://github.com/authscaffold/tacacs-rs/blob/cee3d5640861abbc6cea56c729e4f388f6da6bce/docs/agent.md).
