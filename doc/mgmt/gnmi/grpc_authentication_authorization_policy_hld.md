# Shared gRPC Certificate Authentication and Authorization Policy HLD

_Revision v0.1_

## Table of Contents

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions and Abbreviations](#3-definitions-and-abbreviations)
- [4. Overview](#4-overview)
- [5. Requirements](#5-requirements)
- [6. Architecture Design](#6-architecture-design)
- [7. High-Level Design](#7-high-level-design)
- [8. SAI API](#8-sai-api)
- [9. Configuration and Management](#9-configuration-and-management)
- [10. Warmboot and Fastboot Design Impact](#10-warmboot-and-fastboot-design-impact)
- [11. Memory Consumption](#11-memory-consumption)
- [12. Restrictions and Limitations](#12-restrictions-and-limitations)
- [13. Testing Requirements and Design](#13-testing-requirements-and-design)
- [14. Open and Action Items](#14-open-and-action-items)

## 1. Revision

| Revision | Date | Author | Change Description |
|----------|------|--------|--------------------|
| v0.1 | 2026-08-20 | Dawei Huang | Initial design |

## 2. Scope

This document defines a shared SONiC policy registry for certificate-authenticated
gRPC clients. The registry contains authenticated principals, role assignments,
exact gRPC method rules, and gNMI resource rules.

The first milestone uses only the gNMI path track. It reads the verified
certificate Common Name (CN) and an opt-in resource policy from `CONFIG_DB`.
An empty path-rule table preserves existing access checks. The eventual
registry supports two independent tracks:

1. gRPC proposal [A43](https://github.com/grpc/proposal/blob/master/A43-grpc-authorization-api.md)
   semantics for full-method authorization.
2. OpenConfig gNSI [Pathz](https://github.com/openconfig/gnsi/blob/4aaf7b37/pathz/pathz.proto)
   semantics for resources addressed by gNMI requests.

This document also defines image packaging, policy configuration, runtime reload,
upgrade, restart, rollback, and failure behavior.

The following items are outside this design:

- Certificate enrollment, trust-anchor distribution, and private-key storage.
- Password, JSON Web Token (JWT), SSH, console, and TACACS+ authorization.
- A general policy language for HTTP headers or wildcard gRPC methods.
- Policy storage outside `CONFIG_DB`.
- Image qualification and production rollout procedures.

### 2.1 Implementation Status

This document is a design. It does not state that the design is deployed.

On 2026-08-20, [sonic-buildimage PR 29087](https://github.com/sonic-net/sonic-buildimage/pull/29087)
was open and unmerged. That pull request proposed the `sonic-grpc-authz.yang`
model and `sonic-yang-models` package changes. PR 29087 did not implement policy
configuration or runtime policy enforcement. This design requires the schema and
consumers to be part of the SONiC image. It does not assume that the unmerged
change is present in a released SONiC image.

## 3. Definitions and Abbreviations

| Term | Definition |
|------|------------|
| A43 | The gRPC authorization API proposal and its deny-first decision order. |
| AAA | Authentication, authorization, and accounting. |
| Canonical principal | The stable identity string derived from a verified client certificate. |
| gNMI | gRPC Network Management Interface. |
| gNOI | gRPC Network Operations Interface. |
| gNSI | gRPC Network Security Interface. |
| Pathz | OpenConfig path-based authorization for gNMI resources. |
| Protected service | A gRPC service configured to enforce this registry. |
| Registry version 1 | The initial three-table policy contract defined in this document. |
| Role | A policy label assigned to one or more authenticated principals. |
| SAN | Subject Alternative Name in an X.509 certificate. |
| TLS | Transport Layer Security. |

The words **must**, **should**, and **may** identify required, recommended, and
optional behavior in this design.

## 4. Overview

Authentication proves a client's identity. Authorization decides which gRPC
methods and gNMI resources that identity can use. These operations remain
separate.

This design has two independent tracks. The first milestone adds path
authorization to the existing gNMI Get, Set, and Subscribe handlers. It uses
`GNMI_PATHZ_RULE` to decide which resources a verified client can access. It
does not enable the separate gRPC method authorization track, which uses
`GRPC_AUTHZ_RULE` to decide which RPCs a client can call.

Method authorization and Pathz authorization have separate tables and separate
decision algorithms. A method allow does not imply a resource permit. A Pathz
permit cannot bypass a method deny.

Each track selects its policy source independently. Shipping the YANG model
does not change runtime behavior. In the path track, an empty
`GNMI_PATHZ_RULE` table or no applicable subject enrollment leaves existing
authorization in place.

## 5. Requirements

### 5.1 Functional Requirements

- A verified client certificate must map to one canonical principal.
- A principal must map to one or more roles.
- Method rules must match exact full gRPC method names.
- Method decisions must use deny-first, allow-second, default-deny semantics.
- Pathz rules must distinguish `READ` from `WRITE` access.
- Pathz rules must support direct-principal and role subjects.
- A gNMI request must pass each independently enabled authorization check.
- Policy consumers must never activate a partially loaded policy snapshot.
- Each protected service must expose local readiness for its active snapshot.

### 5.2 Security Requirements

- Authorization must use only an identity produced by authenticated TLS state.
- Request metadata must not override the certificate-derived principal.
- Invalid policies must not grant access. The method track and enrolled path
  clients deny unmatched requests. Path clients not enrolled by any rule
  retain the existing checks.
- An authenticated but unauthorized request must return gRPC
  `PERMISSION_DENIED`.
- A post-handshake identity extraction failure must return `UNAUTHENTICATED`.
  A TLS handshake failure closes the transport before a gRPC status exists.
- Policy changes must keep the active snapshot unchanged until a complete
  replacement is ready.
- Policy logs must not include certificate private material or secret values.

### 5.3 Compatibility Requirements

- The compatible YANG model must be active before policy data is published.
- The SONiC configuration path must validate each candidate policy
  configuration against the image-provided model.
- Upgrade and rollback must not leave `CONFIG_DB` data without a compatible
  schema.
- Adding the model to an image must remain backward compatible with systems that
  do not enable the new authorization consumers.
- Legacy gNMI certificate configuration must not be silently treated as this
  shared registry.

## 6. Architecture Design

This feature extends the management plane. It does not change the packet data
plane, SWSS, Syncd, or the SAI interface.

```mermaid
flowchart LR
    Client[Certificate-authenticated gRPC client]
    TLS[Verified TLS client certificate]
    Method[Method authorization consumer]
    Pathz[gNMI Pathz consumer]
    Handler[gRPC method handler]
    DB[(CONFIG_DB policy registry)]
    Config[SONiC configuration path]
    Validator[YANG validation]
    Schema[Image-provided sonic-grpc-authz.yang]

    Client --> TLS
    TLS -->|Existing gNMI authentication and authorization| Pathz --> Handler
    TLS -->|Independent method track| Method --> Handler
    DB --> Method
    DB --> Pathz
    Config --> Validator --> DB
    Schema --> Validator
```

### 6.1 Component Ownership

| Component | Responsibility |
|-----------|----------------|
| `sonic-buildimage` | Own the shared YANG model and include it in the SONiC image through `sonic-yang-models`. |
| SONiC configuration path | Validate and write one complete registry through standard SONiC configuration mechanisms. |
| TLS-enabled gRPC server | Validate the client certificate and derive the canonical principal. |
| Method authorization consumer | Load principal and method tables and enforce the full gRPC method. |
| gNMI path consumer | Load principal and path-rule tables as one snapshot; do not read method rules. |
| SONiC configuration persistence | Save and restore the registry through standard `config save` and `config reload` behavior. |

The schema defines valid data. It does not own policy generation or implement
either authorization algorithm.

### 6.2 Trust Boundaries

The design trusts the following components to perform security-sensitive work:

- The configured certificate authority and TLS stack authenticate the peer.
- The principal extractor produces a stable identity from verified TLS state.
- Authorized SONiC configuration interfaces can grant or remove access.
- The SONiC image supplies the schema and authorization binaries.
- Runtime consumers correctly validate, load, and enforce policy snapshots.

Any actor that can modify the SONiC image, these components, `CONFIG_DB`, or
process startup options can change authorization behavior. These interfaces
must use existing SONiC access controls. The policy registry is not a
substitute for protecting those interfaces.

## 7. High-Level Design

### 7.1 Policy Configuration Flow

The image build packages the schema with the validator and consumers. A
standard SONiC configuration path must use the image-provided model to validate
a complete candidate registry before it writes policy data. Model presence
alone is not a sufficient readiness signal. Validation must load the expected
module revision successfully.

```mermaid
sequenceDiagram
    participant Input as SONiC configuration input
    participant Config as SONiC configuration path
    participant Validator as YANG validator
    participant Model as Image-provided YANG model
    participant DB as CONFIG_DB
    participant Runtime as Authorization consumers

    Input->>Config: Submit complete candidate registry
    Config->>Validator: Validate candidate
    Validator->>Model: Load expected module revision
    Validator->>Validator: Validate complete candidate
    alt compatible
        Validator-->>Config: Valid
        Config->>DB: Commit one configuration transaction
        DB-->>Runtime: Policy change notification
        Runtime->>Runtime: Validate and atomically activate snapshot
    else incompatible
        Validator-->>Config: Reject candidate
        Config--xDB: Do not commit
    end
```

The committed `CONFIG_DB` transaction is the configuration boundary. A change
notification is only a reload trigger. A write that changes related entries
must commit them together.

Each method consumer loads a principal and method-rule snapshot. The path
consumer loads a principal and path-rule snapshot. Neither track requires the
other track's rule table or activation.

If a configuration path cannot provide an atomic commit and an observable commit
boundary, it must not publish this registry. Registry version 1 has no
activation marker that can make a sequence of independent table writes safe.

Consumers must stop accepting new protected requests after they observe a new
commit and until they activate that snapshot. They must also terminate existing
protected streams. A consumer can resume requests after it validates and
activates the new snapshot. A failed reload keeps that service unready and
closed.

Changes made to live `CONFIG_DB` follow normal SONiC persistence behavior. An
operator uses `config save` to update `/etc/sonic/config_db.json`. Device boot or
`config reload` restores the saved registry through the same validation rules.

### 7.2 Request Authorization Flow

For each request, the server performs these steps:

1. Establish the authenticated TLS identity.
2. If the method track is enabled, find its principal and roles and apply the
   method algorithm in section 7.4. Deny if it does not permit the method.
3. If the path track is enabled and its table is not empty, derive the path
   identity. For an enrolled client, apply the algorithm in section 7.5 to
   every resource addressed by Get, Set, or Subscribe.
4. Proceed only if all applicable checks permit the request.

For an enrolled client, Get or Subscribe requires a permit for every requested
path. A subtree request must not emit denied descendants. The prototype
rejects the whole request when it cannot guarantee this.

Every explicit and implicit resource changed by Set must be permitted. This
includes descendants changed by replace and implicit delete behavior. One
denied resource denies the complete transaction before mutation.

### 7.3 Certificate Principal and Roles

`GRPC_AUTHZ_PRINCIPAL` is an authorization registry. It does not configure TLS
trust, certificate revocation, or server certificates.

For the first path milestone, `subject-cn` uses the Common Name (CN) of the
verified leaf client certificate. It compares the CN exactly, without case
folding or wildcard expansion. It does not derive identity from the request,
an unverified certificate, or another certificate field. With a non-empty
path-rule table, a request without a usable verified CN cannot use the path
track.

After client certificates are reissued, the path track can explicitly
switch to `dns-san`: match a DNS Subject Alternative Name (SAN) exactly,
without wildcard matching or fallback to CN. Define how to handle
certificates with multiple DNS SANs before enabling that profile. This
change does not select or change a principal profile for the method track.

The runtime must use an exact match against the `name` key. Case folding, alias
expansion, and substring matching are not allowed unless the selected identity
profile requires them. Enforcement must remain disabled until the identity
profile is defined.

Each principal entry contains at least one role. Registry version 1 has no
independent role table. A role exists because it appears in a principal's
`roles` field. Method and Pathz role references must resolve to such a role. An
empty role with no members cannot be represented.

### 7.4 gRPC Method Authorization

Method rules use the A43 decision order, narrowed to role subjects and exact
method names. A method name has the form `/package.Service/Method`.

A method rule matches when both conditions are true:

- The authenticated principal has at least one role listed by the rule.
- The request's full method name exactly equals the rule's `rpc` value.

The consumer then applies this algorithm:

1. If any matching rule has `effect=deny`, deny the request.
2. Otherwise, if any matching rule has `effect=allow`, allow the method layer.
3. Otherwise, deny the request.

Rule order is not significant. Method rules have no priority field. Wildcard,
prefix, suffix, header, and arbitrary principal matching from the wider A43
policy language are not part of this registry.

The method layer applies to all protected gRPC services, including gNMI, gNOI,
and gNSI. Each server implementation is responsible for registering the
authorization consumer on unary and streaming RPC paths.

### 7.5 gNMI Pathz Authorization

Pathz adds a check to Get, Set, and Subscribe. It does not require the separate
method authorization track. The design uses the Pathz protobuf semantics at
OpenConfig gNSI commit `4aaf7b37de5f`. `READ`
applies to data retrieval and subscription. `WRITE` applies to delete, replace,
update, and the gNMI `union_replace` extension. Union replacement requires a
permit for every affected origin and resource; the prototype does not support
union replacement with path enforcement.

An empty rule table is a no-op. A principal opts in when at least one path rule
references it directly or references one of its roles. For that principal, any
resource without a permit is denied, even if a rule exists only for a different
mode. A mixed request is denied as a whole if any resource is not permitted.
Existing authentication and authorization still apply, including the separate
`GNMI_CLIENT_CERT` role check where configured.

The consumer combines the gNMI prefix elements before the request path
elements. A target is valid only in the request prefix. If a prefix is present,
its origin applies to all paths and an origin in a request path is invalid.
Without a prefix, each request path can identify its origin. An unspecified
origin uses the gNMI default.

The policy path string is converted to a structured `gnmi.Path`. `/` is the
root. Each element uses `/name`, followed by zero or more `[key=value]`
selectors. Key names are sorted lexicographically in the canonical string. A
key value of exactly `*` is a wildcard. A different value containing `*` is
invalid. Registry version 1 has no escape syntax, so a key value containing
`[`, `]`, or `=` is not representable. Key values must not be empty. Path
element and key names must match `[A-Za-z_][A-Za-z0-9_.:-]*`. A path element
must not repeat a key name. The configuration path must reject paths that
violate these rules.

A Pathz candidate must match all configured selectors:

- The rule subject is the exact principal or one of that principal's roles.
- The rule mode equals the requested mode.
- A configured `target` equals the request target.
- A configured `origin` equals the request origin.
- The rule path is a prefix of the requested resource path.

An omitted target or origin does not constrain that selector. Path element names
must match exactly. Configured key values match exactly, except `*`, which
matches any value for that key. Missing request keys do not match configured
keys.

The consumer selects a result in this order:

1. Prefer the longest matching path by path elements.
2. For equal path lengths, prefer the rule with more exact key values over key
   wildcards.
3. For equal path specificity, prefer a direct-principal rule over a role rule.
4. If equally specific rules remain, `DENY` wins over `PERMIT`.
5. If no rule matches, deny the resource.

Method-rule conflict handling does not apply to Pathz. Pathz uses the preceding
specificity algorithm and its own default deny.

### 7.6 Runtime Policy Loading

Each consumer must build a complete immutable policy snapshot before replacing
its active snapshot. Unary requests and new streaming requests must observe one
snapshot for each authorization decision. A consumer must not combine entries
from two configuration transactions.

When enforcement is enabled, initial startup requires a valid snapshot. If no
valid snapshot is available, the protected server must not accept requests or
must deny them all.

For a later malformed or unreadable update, the consumer must not activate the
candidate. It must stop serving protected requests, terminate protected
streams, and report an unhealthy state. After an operator restores the previous
committed registry, the consumer can reactivate the corresponding validated
snapshot. If no valid snapshot exists, it must remain closed.

Long-running consumers must reload after a committed policy update. After a new
snapshot becomes active, the server must terminate existing protected streams
and require clients to reconnect. This rule includes gNMI subscriptions and
prevents a revoked permission from remaining active on an old stream.

Consumers load the image-provided model during process startup. A service
restart or image boot must complete model loading before policy activation.

### 7.7 Policy Source Authority

`CONFIG_DB` is the only policy authority for this design. When a server enables
this registry, it must disable independent method and Pathz policy files. It
must also reject gNSI Authz or Pathz rotation that would bypass the registry.

A future implementation can support another policy management interface only
if that interface publishes through the same validation, atomic transaction,
and runtime activation contract. Two active policy sources must never be
combined with logical OR behavior.

### 7.8 Image Packaging and Lifecycle

`sonic-buildimage` owns the model. The `sonic-yang-models` package includes
`sonic-grpc-authz.yang`, and the SONiC image includes that package. Validators
and consumers use this image-provided schema.

The build must keep the model, validator, and consumers compatible within one
image. A process that cannot load the image-provided model must fail closed.

#### 7.8.1 Upgrade

An upgrade uses this order:

1. Build one SONiC image with compatible schema, validator, and consumers.
2. Boot the new image and start the validator and consumers.
3. Validate the complete persisted registry against the new image schema.
4. Activate one runtime policy snapshot for each protected service.

The image must not serve protected requests if schema or policy validation
fails.

#### 7.8.2 Restart

Policy saved in `/etc/sonic/config_db.json` persists across service and device
restart through normal SONiC `config save` and `config reload` behavior. On
restart, each consumer must load the image-provided schema and revalidate its
initial snapshot before serving protected requests. It must not rely only on an
in-memory snapshot from before restart.

#### 7.8.3 Rollback

A rollback uses an older SONiC image that contains its matching schema,
validator, and consumers. The operator must restore policy data that the older
image accepts, or remove all three tables from startup configuration. The older
image must validate restored `CONFIG_DB` before it serves protected requests.

An incompatible policy must stop the rollback from enabling protected
services. The system must retain a bootable image and policy combination that
can validate the stored configuration.

### 7.9 Failure Behavior

| Failure | Required behavior |
|---------|-------------------|
| TLS certificate validation fails | Close the TLS transport; no gRPC status is available. |
| Post-handshake identity extraction fails | Deny if the active track requires the identity. |
| Principal is absent | Deny in the method track. A verified path CN not enrolled by any rule retains existing checks. |
| No matching rule | Deny in the method track or for an enrolled path CN. An empty path table has no effect. |
| Candidate policy fails YANG validation | Do not publish or activate it. |
| Image schema cannot load | Do not publish policy or serve protected requests. |
| Consumer cannot load an initial policy | Do not serve protected requests. |
| Later update is invalid | Stop protected traffic until a valid policy is restored and activated. |
| Rollback data is incompatible with the old schema | Stop rollback before schema downgrade. |

### 7.10 Serviceability and Debug

Consumers should log policy load success, validation failure, reload failure,
and authorization denial. A denial log should identify the service, full method,
decision layer, and stable rule name when one matched. Logs should limit or hash
principal values according to the operator's privacy requirements.

Implementations should expose counters for method and Pathz allow and deny
decisions. Health must distinguish model loading, policy validity, and consumer
activation. Only successful model loading can establish model readiness.

### 7.11 Scalability and Performance

Policy configuration is outside the request path. Consumers should parse and
index a snapshot before activation. The request path should perform role, exact
method, and path-prefix lookups without reading `CONFIG_DB` for each request.

Memory and load time grow with the number of principals, role assignments,
method rules, Pathz rules, and indexed path elements. Implementations must set
and test practical limits. This design does not set platform-specific limits.

### 7.12 Repository and Platform Impact

The feature is a built-in SONiC management function, not a SONiC Application
Extension. The schema package and authorization services are part of the SONiC
image. Runtime consumers belong in their respective public gRPC server
repositories.

The design is platform independent. It requires no ASIC vendor or platform SAI
implementation.

### 7.13 First Prototype Deviations

The first prototype, [sonic-gnmi PR 984](https://github.com/sonic-net/sonic-gnmi/pull/984),
is for a lab device only. It implements the Pathz track from 7.3 and 7.5. It
differs from this design as follows. Each row is a prototype limit, not a
change to the requirement.

| Area | Design | Prototype | Effect |
|------|--------|-----------|--------|
| Policy loading (7.6, 7.11) | Index an immutable snapshot at activation; no `CONFIG_DB` read per request. | One Lua script scans both tables with `KEYS` and reads every row at each check: at RPC start, before every stream `Send`, and every minute per stream. At most 256 entries are read. | Consistent snapshot per decision. Latency and Redis load grow with request rate. No performance qualification. |
| Reload and streams (7.6) | Terminate existing streams when a new snapshot activates. | A stream ends when its next `Send` or its one-minute recheck is denied. Other streams continue. | A revoked stream can stay open until its next sample or one minute. |
| Readiness (5.1, 7.10, 14.4) | Each consumer exposes local readiness for its active snapshot. | None. Failures appear only in the server log. | An operator sees `UNAVAILABLE` and must read the log and `CONFIG_DB`. |
| Invalid policy (7.9) | Stop protected traffic. | Same. Any invalid row or unreadable table returns `UNAVAILABLE` to every client, enrolled or not. | One bad row stops all Get, Set and Subscribe until it is fixed with `sonic-db-cli`. |
| Target (9.3.3) | A rule can carry a `target`. | Enrolled clients can use only OpenConfig paths without a target. A rule with any `target`, or an origin other than `openconfig`, is invalid. | See the invalid-policy row. Native database paths cannot be permitted. |
| Origin in a path (7.5) | An origin inside a request path is invalid when a prefix is present. | Rejected only if it differs from the prefix origin; an identical one is accepted. | None for a client that follows the gNMI conventions. |
| No verified CN (5.2) | `UNAUTHENTICATED`. | `PERMISSION_DENIED`. | Unreachable: the server requires mutual TLS. |
| `union_replace` (7.5) | Needs a permit for every affected resource. | `UNIMPLEMENTED` when a path policy is active. | Clients must use Replace and Update. |
| Namespaces | Not specified. | Default namespace only. | Multi-ASIC is not handled. |
| gNSI Pathz Rotate (7.7) | Rejected while `CONFIG_DB` is the source. | Same: `FAILED_PRECONDITION`. | None. |
| File-based `-pathz_policy` (7.7) | Disabled while `CONFIG_DB` is the source. | The flags cannot be combined. Without the new flag, file-based behavior is unchanged from master. | None. |
| Policy update (7.1) | One transaction. | The lab playbook writes rows with separate commands. | A reader can see a partial policy between commands. |

## 8. SAI API

No SAI API change is required.

## 9. Configuration and Management

### 9.1 Manifest

This feature is not a SONiC Application Extension. It has no application
manifest.

### 9.2 CLI and YANG Model Enhancements

The design adds the shared `sonic-grpc-authz.yang` model. The model is separate
from `sonic-gnmi.yang` because method authorization applies to shared gRPC
services, not only gNMI.

This revision adds no dedicated CLICK, KLISH, REST, or operator CLI commands.
Policy enters `CONFIG_DB` through standard SONiC configuration paths and can be
included in `/etc/sonic/config_db.json`.

### 9.3 CONFIG_DB Enhancements

The model defines three tables. Stable rule names are table keys and are used
for diagnostics. Names and role identifiers are non-empty strings with a
maximum length of 255 characters.

#### 9.3.1 `GRPC_AUTHZ_PRINCIPAL`

| Field | Required | Description |
|-------|----------|-------------|
| `name` | Yes, table key | Exact canonical principal from authenticated transport identity. |
| `roles` | Yes | One or more role identifiers assigned to the principal. |

#### 9.3.2 `GRPC_AUTHZ_RULE`

| Field | Required | Description |
|-------|----------|-------------|
| `name` | Yes, table key | Stable method-rule identifier. |
| `roles` | Yes | One or more roles to which the rule applies. |
| `rpc` | Yes | Exact method in `/package.Service/Method` form. |
| `effect` | Yes | `allow` or `deny`. |

The table has no priority field.

#### 9.3.3 `GNMI_PATHZ_RULE`

These are the fields from
[sonic-buildimage #29087](https://github.com/sonic-net/sonic-buildimage/pull/29087).
The `principal` and `role` references use `GRPC_AUTHZ_PRINCIPAL` as a data
table; they do not depend on loading `GRPC_AUTHZ_RULE` or enabling method
authorization. For `subject-cn`, use the exact CN in the principal table's
`name` key.

| Field | Required | Description |
|-------|----------|-------------|
| `name` | Yes, table key | Stable Pathz rule identifier. |
| `principal` | Conditional | Exact direct principal subject. Exactly one subject field is required. |
| `role` | Conditional | Role subject. Exactly one subject field is required. |
| `target` | No | Exact gNMI target selector. |
| `origin` | No | Exact gNMI origin selector. |
| `path` | Yes | Canonical gNMI path, including path-element keys; maximum 4096 characters. |
| `mode` | Yes | `READ` or `WRITE`. |
| `action` | Yes | `PERMIT` or `DENY`. |

The following `config_db.json` fragment shows the canonical data shape:

```json
{
    "GRPC_AUTHZ_PRINCIPAL": {
        "client.example.com": {
            "roles": ["reader"]
        }
    },
    "GRPC_AUTHZ_RULE": {
        "allow-gnmi-get": {
            "roles": ["reader"],
            "rpc": "/gnmi.gNMI/Get",
            "effect": "allow"
        }
    },
    "GNMI_PATHZ_RULE": {
        "allow-interface-read": {
            "role": "reader",
            "origin": "openconfig",
            "path": "/interfaces/interface[name=*]",
            "mode": "READ",
            "action": "PERMIT"
        },
        "deny-interface-write": {
            "principal": "client.example.com",
            "path": "/interfaces/interface[name=Ethernet1/2/3]",
            "mode": "WRITE",
            "action": "DENY"
        }
    }
}
```

The example sets no `target`. A gNMI request for an OpenConfig path carries no
target, and `default` is not a target value that the gNMI server assigns. A rule
with `"target": "default"` therefore never matches an ordinary OpenConfig
request, and the first prototype rejects it as invalid (see
[7.13](#713-first-prototype-deviations)). Set `target` only when the consumer
documents the target values it supports.

The model has no policy metadata or activation table. Policy identity,
freshness, and transaction signaling are runtime and configuration concerns
until a consumer contract requires a shared schema.

### 9.4 Backward Compatibility

Systems without these tables remain schema-valid when the model is present in
the image. Adding the model does not enable enforcement. In the path track, a
valid empty table is a no-op; an invalid or unreadable policy must not be
treated as empty. In the method track, an empty table denies by default.

`GNMI_CLIENT_CERT` is an existing gNMI-specific certificate allowlist. This
design does not redefine or automatically migrate that table. SONiC must select
one authoritative principal-to-role source during migration and must not allow
conflicting tables to grant broader access.

## 10. Warmboot and Fastboot Design Impact

The policy is management-plane configuration. It does not change data-plane
warmboot or fastboot behavior.

During warmboot, fastboot, or cold restart, the active schema must remain
compatible with persisted `CONFIG_DB`. Authorization consumers must revalidate
their initial policy before serving protected requests.

### 10.1 Warmboot and Fastboot Performance Impact

The image adds one YANG model to `sonic-yang-models`. Policy consumers add model
and policy parsing to management-service startup. They add no intentional delay
or costly configuration generation to the data-plane boot-critical sequence.

Authorization checks add management-plane CPU work for each gRPC request. The
feature adds no packet-processing stall or data-plane downtime.

## 11. Memory Consumption

When enforcement is disabled, image packaging adds only the model file and
normal YANG loader metadata. When enforcement is enabled, each consumer holds
an indexed policy snapshot. During reload, it may briefly hold the active and
candidate snapshots together.

Consumers must release superseded snapshots after in-flight decisions finish.
Memory use must not grow with the number of reloads.

## 12. Restrictions and Limitations

- `CONFIG_DB` is the only first-phase policy store.
- Method rules support only exact full methods, roles, and allow or deny effects.
- Pathz applies only to gNMI resources and has independent `READ` and `WRITE`
  decisions.
- Registry version 1 has no independent role declaration or policy metadata
  table.
- This design does not specify gNSI Authz or Pathz Rotate as the source of the
  `CONFIG_DB` registry.
- At the 2026-08-20 evidence cutoff, the proposed schema package changes in PR
  29087 were unmerged and were not part of a released SONiC image.

## 13. Testing Requirements and Design

### 13.1 Unit and Component Tests

Schema tests must accept a complete valid registry and reject these cases:

- A principal without roles or a rule with an unknown role.
- An invalid method name, invalid path, or unsupported priority field.
- A Pathz rule with no subject, two subjects, or a missing path, mode, or action.
- A method rule containing Pathz fields, or a Pathz rule containing method
  fields.

Runtime tests must cover these decision boundaries:

- A43 deny, allow, conflict, and default-deny results across multiple roles.
- Pathz path length, exact-key, wildcard-key, principal, role, deny-tie, and
  default-deny precedence.
- Unknown principals, failed authentication, unary RPCs, and streaming RPCs.
- Atomic policy reload, invalid candidate rejection, and fail-closed recovery.
- Stream termination after policy activation.
- Canonical path parsing, prefix merge, key ordering, and invalid key values.
- Rejection of duplicate key names within one path element.
- Compound gNMI reads, subscriptions, and explicit or implicit writes.
- Union replacement across every affected origin and resource.

Image build tests must verify that `sonic-yang-models` contains the model and
that the validator and consumers load the expected revision.

### 13.2 System Tests

System tests must verify the lifecycle on a SONiC device:

1. Boot an image without the new tables and confirm that model presence has no
   runtime effect before enforcement is enabled.
2. Publish valid policy and confirm method and Pathz decisions.
3. Publish invalid policy and confirm rejection without changing `CONFIG_DB`.
4. Run `config save`, restart each authorization consumer, and confirm the same
   policy becomes active after readiness changes from false to true.
5. Run `config reload` and reboot the device. Confirm the saved policy returns,
   readiness remains false until validation completes, and default deny remains
   effective during failure injection.
6. Upgrade and roll back between images with different schema revisions.
   Confirm data is migrated or removed before the older image serves requests.
7. Run warmboot and fastboot regression tests. Confirm management-plane policy
   recovery does not change the existing data-plane performance boundary.

Tests must also inject malformed policy, an unknown principal, certificate
authentication failure, `CONFIG_DB` unavailability, consumer reload failure,
and image model-load failure. Tests must confirm that no failure enables access.

At the 2026-08-20 evidence cutoff, PR 29087 reported local schema, fixture,
package, and libyang 3 evidence. That evidence does not replace a full image
build, runtime enforcement tests, or on-device lifecycle validation for this
design.

## 14. Open and Action Items

1. Define certificate reissuance and the transition from `subject-cn` to
   exact `dns-san`. Keep the existing `GNMI_CLIENT_CERT` checks independent.
2. Define service startup options that select `CONFIG_DB` authorization and the
   certificate identity profile.
3. Decide whether a future revision needs independent role declarations or
   policy version and activation metadata.
4. Define reload triggers and local readiness reporting for every authorization
   consumer. The first prototype has neither: it reads `CONFIG_DB` at each check
   and reports no readiness (7.13).
5. Confirm the canonical Pathz parser and precedence contract against runtime
   consumer tests before implementation review. The first prototype's tests in
   `internal/configpathz/policy_test.go` cover length, exact key,
   wildcard, direct-principal, deny-tie, partial-overlap and default-deny
   precedence. They also pin that a keyed rule never covers a keyless request.
   Another consumer must pass the same cases before this item closes.
