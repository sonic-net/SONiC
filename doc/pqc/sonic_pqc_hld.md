# Post-Quantum Cryptography (PQC) Support in SONiC

## Table of Contents

- [1. Revision](#1-revision)
- [2. Scope](#2-scope)
- [3. Definitions/Abbreviations](#3-definitionsabbreviations)
- [4. Overview](#4-overview)
  - [4.1 Current SONiC Cryptographic Gap Assessment](#41-current-sonic-cryptographic-gap-assessment)
- [5. Requirements](#5-requirements)
  - [5.1 Functional Requirements](#51-functional-requirements)
  - [5.2 Non-Functional Requirements](#52-non-functional-requirements)
  - [5.3 Phased Transition Model](#53-phased-transition-model)
  - [5.4 Exemptions and Out-of-Scope Items](#54-exemptions-and-out-of-scope-items)
- [6. Architecture Design](#6-architecture-design)
- [7. High-Level Design](#7-high-level-design)
  - [7.1 Feature Type and Repository Impact](#71-feature-type-and-repository-impact)
  - [7.2 Base OS, Crypto Toolchains, and FIPS Integration](#72-base-os-crypto-toolchains-and-fips-integration)
  - [7.3 Management and Telemetry Transport (gNMI, gNOI, gNSI, REST, P4RT, Redfish, OTel)](#73-management-and-telemetry-transport-gnmi-gnoi-gnsi-rest-p4rt-redfish-otel)
  - [7.4 SSH Transport and Credential Lifecycle](#74-ssh-transport-and-credential-lifecycle)
  - [7.5 Secure Boot, Image Signing, and Supply-Chain Verification](#75-secure-boot-image-signing-and-supply-chain-verification)
  - [7.6 AAA, Syslog, SNMP, ZTP, GLOME, Routing, and Dataplane Crypto](#76-aaa-syslog-snmp-ztp-glome-routing-and-dataplane-crypto)
  - [7.7 SwSS and Syncd Impact](#77-swss-and-syncd-impact)
  - [7.8 Sequence Diagram](#78-sequence-diagram)
  - [7.9 Scalability, Performance, and Wire-Size Impact](#79-scalability-performance-and-wire-size-impact)
  - [7.10 Serviceability, Observability, and Debuggability](#710-serviceability-observability-and-debuggability)
  - [7.11 Platform and Build Dependencies](#711-platform-and-build-dependencies)
- [8. SAI API](#8-sai-api)
- [9. Configuration and Management](#9-configuration-and-management)
  - [9.1 Manifest](#91-manifest)
  - [9.2 YANG Model Enhancements](#92-yang-model-enhancements)
  - [9.3 Config DB and State DB Impact](#93-config-db-and-state-db-impact)
- [10. Warmboot and Fastboot Design Impact](#10-warmboot-and-fastboot-design-impact)
- [11. Memory Consumption](#11-memory-consumption)
- [12. Restrictions/Limitations](#12-restrictionslimitations)
- [13. Testing Requirements/Design](#13-testing-requirementsdesign)
  - [13.1 Unit Test Cases](#131-unit-test-cases)
  - [13.2 System Test Cases](#132-system-test-cases)
- [14. Open/Action Items](#14-openaction-items)
- [15. References](#15-references)

---

## 1. Revision

| Rev | Date | Author | Change Description |
| :--- | :--- | :--- | :--- |
| 0.1 | 2026-12-22 | Runming Wu (Google) | Initial HLD for Post-Quantum Cryptography (PQC) support in SONiC |

---

## 2. Scope

This document defines the High-Level Design (HLD) for end-to-end Post-Quantum Cryptography (PQC) support and classical cryptographic hardening in SONiC (`sonic-net`). It covers:

- **Cryptographic foundations:** Base Debian OS, OpenSSL, Go runtime, C++/Python gRPC, and SONiC FIPS (`sonic-fips` / `symcrypt-openssl`) toolchains.
- **Management and telemetry protocols:** gNMI, gNOI, gNSI (`Certz`, `Credentialz`, `Authz`), dial-out telemetry, REST API (`sonic-restapi`), Management Framework REST (`sonic-mgmt-framework`), P4RT (`docker-sonic-p4rt` / `sonic-pins`), Redfish (`docker-sonic-redfish`), OpenTelemetry (`docker-sonic-otel`), and SmartSwitch DPU proxy.
- **Interactive access:** OpenSSH server/client key exchange, host key generation, host/user certificate authentication, and gNSI `Credentialz` rotation.
- **Software and boot integrity:** SONiC installer image signing/verification, kernel module CMS signing, ORAS container image integrity, and Secure Boot transition strategy.
- **Infrastructure and control-plane services:** TACACS+, RADIUS, LDAP, rsyslog, SNMPv3, ZTP, GLOME, MACsec, FRR/BGP, and switch-local/inter-chassis DB IPC transport.
- **Minimal schema and observability:** Key/cert-driven authentication enforcement, toolchain defaults for TLS, targeted SSH/AAA/syslog/SNMP YANG updates (no new global policy or `STATE_DB` tables), and existing gNMI/GCU interfaces.

---

## 3. Definitions/Abbreviations

| Term | Definition |
| :--- | :--- |
| CAK / SAK | Connectivity Association Key / Secure Association Key (IEEE 802.1AE MACsec / 802.1X MKA) |
| CMS | Cryptographic Message Syntax (RFC 5652), used for SONiC installer and kernel module signatures |
| CNSA 2.0 | Commercial National Security Algorithm Suite 2.0 (NSA PQC algorithm suite) |
| CRQC | Cryptographically Relevant Quantum Computer |
| CSR | Certificate Signing Request (PKCS #10) |
| gNMI / gNOI / gNSI | gRPC Network Management / Operations / Security Interfaces (OpenConfig) |
| HNDL | Harvest Now, Decrypt Later (adversary captures ciphertext today to decrypt later) |
| KEM | Key Encapsulation Mechanism |
| ML-DSA | Module-Lattice-Based Digital Signature Algorithm (NIST FIPS 204; formerly Dilithium) |
| ML-KEM | Module-Lattice-Based Key-Encapsulation Mechanism (NIST FIPS 203; formerly Kyber) |
| mTLS | Mutual Transport Layer Security |
| P-256 / P-384 / P-521 | NIST prime elliptic curves (`secp256r1`, `secp384r1`, `secp521r1`) |
| PQC | Post-Quantum Cryptography |
| RadSec | RADIUS over TLS (RFC 6614) |
| SLH-DSA | Stateless Hash-Based Digital Signature Algorithm (NIST FIPS 205; formerly SPHINCS+) |
| SWI | Arista ABoot Software Image format |
| USM | SNMPv3 User-based Security Model |

---

## 4. Overview

Deployed public-key cryptography in network operating systems faces a dual threat: future quantum computers running Shor's algorithm (enabling Harvest Now, Decrypt Later attacks against recorded management/telemetry sessions) and tightening classical cryptanalytic risk against 256-bit elliptic curves (P-256, standalone X25519/Ed25519) and RSA-2048. Recent government advisories (including NSA PP-26-4956, December 2026) and browser/infrastructure root-program deadlines accelerate two parallel requirements:

1. **Immediate classical baseline hardening:** Eliminate reliance on RSA-2048 and 256-bit elliptic curves (P-256, standalone Ed25519) by establishing ECDSA P-384 / P-521 and RSA-3072+ as the minimum interim classical floor wherever PQC cannot yet be deployed.
2. **Full PQC transition:** Enable NIST-standardized PQC key establishment (FIPS 203 ML-KEM hybrid and pure schemes in TLS 1.3 and SSH) and PQC digital signatures (FIPS 204 ML-DSA and FIPS 205 SLH-DSA across X.509 mTLS certificates, gNSI `Certz`/`Credentialz`, SSH authentication, and software/image signing), backed by 256-bit symmetric primitives (AES-256-GCM, SHA-384/SHA-512).

SONiC's transition to Debian 13 (Trixie) provides modern OS-level cryptographic primitives (OpenSSL 3.5 and OpenSSH 10.x), yet several hardcoded SONiC service configurations, Go 1.26 toolchain pins, YANG enumerations, and gNSI/TLS gaps currently disable or block full PQC operation.

### 4.1 Current SONiC Cryptographic Gap Assessment

The table below summarizes the verified state of `sonic-net` as of December 2026:

| Component / Repo | Current Baseline (Dec 2026) | Verified PQC and Hardening Gaps |
| :--- | :--- | :--- |
| Base OS & OpenSSL (`sonic-buildimage`) | Debian Trixie primary (OpenSSL 3.5); Bookworm still built (OpenSSL 3.0) | OpenSSL 3.5 natively supports ML-KEM, ML-DSA, and SLH-DSA; Bookworm lacks native PQC. |
| FIPS Stack (`sonic-fips`) | Trixie uses `symcrypt-openssl` with FIPS-patched OpenSSL 3.5, OpenSSH 10.x, and Go 1.26 | Go 1.26 lacks `crypto/mldsa`. SymCrypt FIPS provider requires validated ML-KEM and ML-DSA enablement; current `golang-fips` + SymCrypt workaround disables TLS session tickets (`sonic-restapi`). |
| Go Toolchain (`sonic-buildimage`, `sonic-gnmi`, `sonic-restapi`, `sonic-mgmt-framework`) | Pinned to Go 1.26 on Trixie builds; Bookworm build environment uses Go 1.19 | Go 1.26 provides `crypto/mlkem` and TLS 1.3 hybrid KEMs, but lacks `crypto/mldsa` (FIPS 204), X.509 ML-DSA certs, and TLS 1.3 ML-DSA auth (introduced in Go 1.27). |
| gNMI / Telemetry TLS (`sonic-gnmi`) | Non-Certz path hardcodes TLS 1.2 minimum and classical elliptic curves (P-521, P-384, P-256). Certz path defaults to TLS 1.2 minimum | Hardcoded classical curves in the standard gNMI TLS listener actively disable Go's default `X25519MLKEM768` PQ KEX and advertise P-256. The Certz-managed path and DPU proxy do not enforce TLS 1.3 or PQC curve preferences. |
| gNSI Certz (`sonic-gnmi`) | Supports only RSA 2048/3072/4096 and ECDSA P-256/P-384/P-521 CSR suites | The `openconfig/gnsi` Certz schema already defines ML-DSA-44, ML-DSA-65, and ML-DSA-87 CSR suites, none of which are implemented in `sonic-gnmi`. `CanGenerateCSR` also does not validate requested suites against supported algorithms. |
| gNMI JWT Auth (`sonic-gnmi`) | Uses a 128-bit HMAC signing secret with HS256 and an archived JWT library | Signing secret should be expanded to 256 bits for CNSA 2.0 symmetric margin, and the JWT dependency migrated to a maintained library. |
| OpenSSH & Host Keygen (`sonic-buildimage`, `hostcfgd`) | OpenSSH 10.0 (defaults to `mlkem768x25519-sha256` KEX); host key startup script only generates an RSA host key | `sonic-ssh-server.yang` omits `mlkem768x25519-sha256` from `kex_algorithms` and lacks host, user, and CA signature policy leaves. Host key initialization removes non-RSA keys. OpenSSH 10.0 lacks PQ signatures (requires 10.4+/10.6+ for hybrid ML-DSA SSH auth). |
| gNSI Credentialz (`sonic-gnmi`, `sonic-host-services`) | Supports only P-256, P-521, Ed25519, RSA-2048, and RSA-4096 key types. `CanGenerateKey` and `GetPublicKeys` RPCs are unimplemented | The `openconfig/gnsi` Credentialz schema already defines RSA-3072, ECDSA P-384, MLDSA44-ED25519, and MLDSA87-P384 key types; all are missing in `sonic-gnmi`. |
| REST API & Mgmt Framework (`sonic-restapi`, `sonic-mgmt-framework`) | Go 1.26, TLS 1.2 minimum, no TLS policy knobs; fallback self-signed cert defaults to RSA-2048 | Cannot enforce TLS 1.3, PQ key exchange groups, or ML-DSA certificates. Fallback self-signed certificate uses RSA-2048 instead of P-384 or ML-DSA. |
| P4RT / C++ & Python gRPC (`docker-sonic-p4rt`, `sonic-pins`) | P4RT gRPC server uses default TLS minimum version and curves; Python gRPC package is below PQC baseline | Does not enforce TLS 1.3 or configure PQ groups and ML-DSA certs. C++ gRPC requires >= v1.83+ (with OpenSSL 3.5+ or updated BoringSSL) for default `X25519MLKEM768` and ML-DSA cert support. |
| Redfish & OTel (`docker-sonic-redfish`, `docker-sonic-otel`) | `bmcweb` (OpenSSL 3.5) with credential staging; OpenTelemetry Collector (Go) | `bmcweb` TLS profile and OpenTelemetry Collector Go 1.27+ build must be validated for PQ KEM and ML-DSA mTLS. |
| Secure Boot & Image Signing (`sonic-buildimage`, `sonic-utilities`) | UEFI Authenticode signing (RSA/SHA-256); installer and kernel module CMS verification against UEFI `db` | No PQC (ML-DSA or SLH-DSA) dual-signature support in image signing or installer verification. Hardware UEFI `db` lacks universal PQC firmware support today. |
| AAA & Syslog (`sonic-buildimage`, `sonic-host-services`) | TACACS+ legacy MD5 obfuscation, RADIUS over UDP/MD5, plain LDAP, plaintext UDP/TCP remote syslog | Lacks TLS 1.3 transport (TACACS+ over TLS RFC 9887, RadSec RFC 6614, LDAPS/StartTLS, rsyslog `ossl` TLS 1.3 driver) needed to inherit OpenSSL 3.5 PQC protection. |
| SNMP, MACsec, FRR, GLOME (`sonic-buildimage`, `sonic-host-services`) | SNMPv3 allows MD5/SHA-1/DES; MACsec defaults to `GCM-AES-128`; FRR supports TCP-AO; GLOME uses X25519 | Symmetric primitives need 256-bit enforcement (SNMPv3 HMAC-SHA-256/512 + AES-256, MACsec `GCM-AES-256` / `XPN-256`). GLOME v1 relies on classical X25519. |

---

## 5. Requirements

### 5.1 Functional Requirements

1. **Key/Cert-Driven Authentication and Toolchain Defaults:** Enforce authentication algorithms via deployed certificates, trust bundles, and SSH keys (with caller-selected CSR suites and `Credentialz` key types), and rely on OpenSSL 3.5+, Go 1.27+, C++ gRPC, and OpenSSH 10.x defaults for TLS/SSH key exchange preference rather than adding a new global `CRYPTO_POLICY` table.
2. **TLS 1.3 Hybrid and Pure PQ Key Exchange:** Support `X25519MLKEM768` (IETF hybrid default) and `SecP384r1MLKEM1024` / `MLKEM1024` (CNSA 2.0 aligned) across all TLS/gRPC/HTTPS servers and clients (gNMI, dial-out, DPU proxy, REST API, Management Framework, P4RT, Redfish, OTel, ZTP).
3. **PQC X.509 Authentication and Certificate Lifecycle:** Support ML-DSA-44, ML-DSA-65, and ML-DSA-87 X.509 certificates, PKCS #8 private keys, CRL verification, and on-device keypair/CSR generation via gNSI `Certz` (`CSRSUITE_X509_KEY_TYPE_ML_DSA_44/65/87`), plus ECDSA P-384/P-521 and RSA-3072/4096 as interim classical fallbacks.
4. **PQC SSH Key Exchange and Authentication:** Support `mlkem768x25519-sha256` (and future `mlkem1024nistp384-sha384`) in `sonic-ssh-server.yang` and `hostcfgd`; update SSH host key initialization to support ECDSA P-384, RSA-3072+, and OpenSSH PQ/hybrid host keys; implement `KEY_TYPE_RSA_3072`, `KEY_TYPE_ECDSA_P_384`, `KEY_TYPE_MLDSA44_ED25519`, and `KEY_TYPE_MLDSA87_P384` in gNSI `Credentialz`.
5. **Dual-Signed PQC Image Verification:** Support hybrid CMS signatures (classical RSA-3072/4096 or P-384 plus ML-DSA-87 or SLH-DSA-SHA2-128s/256s via OpenSSL 3.5 CMS) for SONiC installer images and kernel modules while preserving UEFI Secure Boot compatibility.
6. **Encrypted PQC-Capable AAA and Syslog Transport:** Enable optional TLS 1.3 transport (backed by OpenSSL 3.5) for rsyslog (`ossl` stream driver), LDAP (LDAPS/StartTLS), RADIUS (RadSec), and TACACS+ over TLS (RFC 9887).
7. **Classical 256-Bit Curve and RSA-2048 Deprecation:** Eliminate P-256, standalone X25519/Ed25519, RSA-2048, SHA-1, MD5, and DES by rotating trust bundles, certs, and SSH keys off legacy algorithms, restricting `SSH_SERVER` policies where needed, and configuring 256-bit SNMPv3 and MACsec suites.
8. **Cryptographic Observability:** Reuse existing `STATE_DB` credential metadata (`CREDENTIALS|CERT`, `CREDENTIALS|SSH_HOST`, `CREDENTIALS|SSH_ACCOUNT`, `CREDENTIALS|GLOME_CONFIG`, and `FIPS_STATS|state`) alongside syslog, `sshd -T`, and external TLS/SSH probing to verify active algorithms and certificate key types (no new `STATE_DB` table).

### 5.2 Non-Functional Requirements

1. **Backward Compatibility:** Upgrades from existing SONiC releases must keep existing `config_db.json` files valid and allow existing classical controllers, SSH clients, and automation to connect during rolling upgrades until operators rotate certs, trust bundles, or `SSH_SERVER` policies.
2. **Zero Data-Plane Disruption:** SSH algorithm updates and certificate rotations must never trigger data-plane packet drops, `orchagent`/`syncd` restarts, or warmboot/fastboot regressions.
3. **FIPS Coexistence:** PQC operation must remain compatible with `INCLUDE_FIPS=y` (`FIPS|global|enable=true`) once FIPS 140-3 validated ML-KEM and ML-DSA implementations are available in `symcrypt-openssl` and FIPS Go.
4. **Cross-Architecture Support:** All PQC primitives and keygen operations must work across `amd64`, `arm64`, and `armhf` (32-bit ARM / low-power BMC and control-plane CPUs) within RPC timeout budgets.

### 5.3 Phased Transition Model

| Phase | Target Capability | Classical Baseline | PQC Algorithms |
| :--- | :--- | :--- | :--- |
| Phase 1: Transport KEX & Classical Floor | Remove hardcoded classical TLS curves in `sonic-gnmi`; update `sonic-ssh-server.yang` for `mlkem768x25519-sha256`; adopt P-384 / RSA-3072+ floor via key/cert deployment and `SSH_SERVER` policy; harden fallback self-signed cert and SSH host key generation; add P-384/RSA-3072 to gNSI `Credentialz` | TLS 1.3 preferred; ECDSA P-384 / RSA-3072+ floor; P-256 & RSA-2048 deprecated | `X25519MLKEM768`, `SecP384r1MLKEM1024`, SSH `mlkem768x25519-sha256` |
| Phase 2: PQC Signatures & Cert Lifecycle | Upgrade Go to 1.27+ across all repos; upgrade C++ gRPC >= v1.83+; implement ML-DSA-44/65/87 in gNSI `Certz`, gNMI/REST/P4RT/Redfish/OTel mTLS; add OpenSSL 3.5 CMS ML-DSA/SLH-DSA dual image signing; add TLS 1.3 for rsyslog/LDAP/RadSec/TACACS+ | Dual/hybrid migration window (classical P-384/RSA-3072+ alongside ML-DSA) | ML-DSA-65 / ML-DSA-87 (X.509 mTLS, CSR, CMS), SLH-DSA-128s/256s (firmware/image signing) |
| Phase 3: Full PQC & Strict Enforcement | Upgrade OpenSSH to 10.4+/10.6+ for hybrid ML-DSA SSH host/user auth; complete FIPS 140-3 PQC provider validation; coordinate UEFI/ODM PQC Secure Boot and GLOME v2; retire classical trust anchors, keys, and legacy SSH algorithms | Classical certs, keys, and legacy SSH algorithms removed | End-to-end PQ KEX + PQ Auth + PQ Image Verification + 256-bit symmetric |

### 5.4 Exemptions and Out-of-Scope Items

- **Hardware Silicon / BIOS UEFI Secure Boot ROM:** Changing ODM BIOS/UEFI firmware to natively parse ML-DSA or LMS/SLH-DSA in UEFI `PK`/`KEK`/`db` is outside SONiC OS software scope; SONiC addresses OS-layer image verification via dual CMS signatures until ODM UEFI 2.11+ PQC firmware is available.
- **Line-Rate Hardware MACsec Silicon Ciphers:** IEEE 802.1AE MACsec uses symmetric AES-GCM-256, which is already quantum-resistant; no new asymmetric SAI cipher is required.
- **Debian Bookworm / Bullseye Builds:** Full native PQC (OpenSSL 3.5+, Go 1.27+, OpenSSH 10.x) targets Debian Trixie (and later) builds only. Legacy Bookworm/Bullseye images are out of scope for native ML-DSA.

---

## 6. Architecture Design

SONiC's existing containerized architecture is preserved. Rather than introducing a new container or global policy table, PQC support reuses existing gNSI `Certz`/`Credentialz`, `CONFIG_DB`, `STATE_DB`, `hostcfgd`, and native toolchain defaults:

```mermaid
flowchart TB
    subgraph CP["Management & Control Interfaces"]
        CFG["CONFIG_DB / YANG / GCU<br/>(SSH, FIPS, TLS cert paths)"]
        GNSI["gNSI Certz & Credentialz<br/>(sonic-gnmi)"]
        OPS["External Controllers & PKI<br/>(TLS 1.3 ML-KEM + ML-DSA)"]
    end

    subgraph DB["Redis Databases (docker-database)"]
        CDB["CONFIG_DB (existing)<br/>SSH_SERVER | GNMI<br/>RESTAPI | FIPS | SYSLOG"]
        SDB["STATE_DB (existing)<br/>CREDENTIALS | FIPS_STATS"]
    end

    subgraph HOST["Host OS Services (Debian Trixie / OpenSSL 3.5+ / OpenSSH 10.x)"]
        HCFGD["hostcfgd<br/>(sshd, AAA & FIPS config)"]
        SSHD["sshd + host keygen<br/>(ML-KEM KEX + PQ/P-384 Host Keys)"]
        RSYS["rsyslogd (ossl TLS 1.3)<br/>AAA (TACACS-TLS/RadSec/LDAPS)"]
        INST["sonic-installer / image verifier<br/>(UEFI db + OpenSSL 3.5 CMS ML-DSA/SLH-DSA)"]
    end

    subgraph CONTAINERS["SONiC Service Containers (Go 1.27+ / C++ gRPC >= 1.83)"]
        GNMI["docker-sonic-gnmi<br/>(gNMI/gNOI/gNSI, Dialout, DPU Proxy)"]
        REST["docker-sonic-restapi &<br/>docker-sonic-mgmt-framework"]
        P4RT["docker-sonic-p4rt<br/>(C++ gRPC mTLS)"]
        AUX["docker-sonic-redfish &<br/>docker-sonic-otel"]
        MAC["docker-macsec & docker-fpm-frr<br/>(AES-256-GCM / TCP-AO)"]
    end

    CFG --> CDB
    OPS <--> GNSI
    GNSI --> SDB
    GNSI -.->|"certs / keys"| P4RT
    GNSI -.->|"SSH keys"| SSHD
    CDB --> HCFGD
    CDB --> GNMI
    CDB --> REST
    CDB --> MAC
    HCFGD --> SSHD
    HCFGD --> RSYS
    HCFGD --> SDB

    style CP fill:#f8f9fa,stroke:#dadce0,color:#202124
    style DB fill:#f8f9fa,stroke:#dadce0,color:#202124
    style HOST fill:#f8f9fa,stroke:#dadce0,color:#202124
    style CONTAINERS fill:#f8f9fa,stroke:#dadce0,color:#202124
    style CFG fill:#ffffff,stroke:#3c4043,color:#202124
    style GNSI fill:#ffffff,stroke:#3c4043,color:#202124
    style OPS fill:#ffffff,stroke:#3c4043,color:#202124
    style CDB fill:#ffffff,stroke:#3c4043,color:#202124
    style SDB fill:#ffffff,stroke:#3c4043,color:#202124
    style HCFGD fill:#ffffff,stroke:#3c4043,color:#202124
    style SSHD fill:#ffffff,stroke:#3c4043,color:#202124
    style RSYS fill:#ffffff,stroke:#3c4043,color:#202124
    style INST fill:#ffffff,stroke:#3c4043,color:#202124
    style GNMI fill:#ffffff,stroke:#3c4043,color:#202124
    style REST fill:#ffffff,stroke:#3c4043,color:#202124
    style P4RT fill:#ffffff,stroke:#3c4043,color:#202124
    style AUX fill:#ffffff,stroke:#3c4043,color:#202124
    style MAC fill:#ffffff,stroke:#3c4043,color:#202124
```

Key architectural principles:

- **Key/cert-driven auth and toolchain defaults:** Authentication algorithms are enforced by deployed certificates, trust bundles, and SSH keys (along with caller-chosen CSR suites and `Credentialz` key types). TLS key exchange and cipher selection rely on native toolchain defaults (OpenSSL 3.5+, Go 1.27+, C++ gRPC), while SSH KEX and signature restrictions use the existing `SSH_SERVER|POLICIES` table. Consistent with `sonic-fips.yang`, no global `CRYPTO_POLICY` table is added.
- **Library-native PQC:** Rather than bundling ad-hoc external C libraries (such as `liboqs`) into every container, SONiC relies on native PQC in system OpenSSL 3.5+ (Debian Trixie), Go 1.27+ standard library (`crypto/mlkem`, `crypto/mldsa`, `crypto/tls`, `crypto/x509`), C++ gRPC >= v1.83+, and OpenSSH 10.x.
- **Hot-reloadable credentials:** Certificate rotation continues without service interruption via existing atomic symlink-swap and credential file-watcher mechanisms; `SSH_SERVER` updates continue to trigger validated `sshd` reloads with zero impact on data-plane containers.

---

## 7. High-Level Design

### 7.1 Feature Type and Repository Impact

This design is a built-in SONiC core security capability (not a SONiC Application Extension).

| Repository | Scope of Modifications |
| :--- | :--- |
| `sonic-net/sonic-buildimage` | Upgrade Go toolchain to 1.27+ and OpenSSH to 10.4+/10.6+ (Phase 3); update SSH host key initialization; add dual CMS PQC image signing; update existing YANG models (`sonic-ssh-server`, plus optional `syslog`, `ldap`, `tacacs`, `radius`, and `snmp` where in scope; no new global policy model). |
| `sonic-net/sonic-gnmi` | Upgrade Go runtime to 1.27+ and `openconfig/gnsi` dependency; remove hardcoded classical TLS curves; rely on Go 1.27+ TLS defaults across standard gNMI, Certz-managed gNMI, DPU proxy, and dial-out TLS; implement ML-DSA-44/65/87 CSR/key lifecycle in gNSI `Certz` and P-384/RSA-3072/ML-DSA key types in gNSI `Credentialz`; expand JWT signing secret to 256 bits on a maintained JWT library. |
| `sonic-net/sonic-host-services` | Extend `hostcfgd` to map new `SSH_SERVER|POLICIES` auth leaves and `required_rsa_size` into `sshd_config`; extend SSH credential management for larger PQ keys and certs; add optional TLS 1.3 configuration support for LDAP, TACACS+, and RADIUS. |
| `sonic-net/sonic-restapi` | Upgrade to Go 1.27+ and validate TLS 1.3 ML-KEM key exchange and ML-DSA certificate loading using Go defaults (no new `CONFIG_DB` or `STATE_DB` fields). |
| `sonic-net/sonic-mgmt-framework` | Upgrade to Go 1.27+ and validate TLS 1.3 ML-KEM and ML-DSA certificate loading using Go defaults; upgrade fallback self-signed certificate generation from RSA-2048 to ECDSA P-384 (Phase 1) and ML-DSA-65 (Phase 2). |
| `sonic-net/sonic-pins` | Upgrade C++ gRPC to >= v1.83+ and validate TLS 1.3 ML-KEM and ML-DSA mTLS using gRPC/BoringSSL defaults (no new `CONFIG_DB` or `STATE_DB` fields). |
| `sonic-net/sonic-utilities` | Extend installer image verification for OpenSSL 3.5 dual CMS ML-DSA/SLH-DSA signatures; extend techsupport (`generate_dump`) to capture `sshd -T` algorithm directives and existing `STATE_DB` `CREDENTIALS`/`FIPS_STATS` metadata; optionally update existing SNMP user CLI validation if new SNMPv3 enum names are added. No new Click CLI commands are required; credentials and SSH settings are managed via gNSI, `CONFIG_DB`, YANG, and GCU. |
| `Azure/sonic-fips` | Upgrade `symcrypt-openssl` and FIPS Go to 1.27+ with FIPS 140-3 validated ML-KEM and ML-DSA modules; ensure FIPS mode preserves TLS session tickets and PQ groups without panic. |
| `sonic-net/sonic-mgmt` | Add pytest / PTF suites covering PQC TLS 1.3 handshake verification, gNSI `Certz` ML-DSA CSR/rotation, SSH ML-KEM KEX & PQ auth, dual-signed image verification, negative P-256/RSA-2048 rejection tests, and warmboot/fastboot regression tests. |

### 7.2 Base OS, Crypto Toolchains, and FIPS Integration

1. **Debian Trixie + OpenSSL 3.5+ Defaults:**
   - Debian Trixie ships OpenSSL 3.5, which implements ML-KEM-512/768/1024, `X25519MLKEM768`, `SecP256r1MLKEM768`, `SecP384r1MLKEM1024`, ML-DSA-44/65/87, and SLH-DSA natively in the default provider.
   - SONiC relies on OpenSSL 3.5's native defaults (preferring `X25519MLKEM768` in TLS 1.3 and supporting ML-DSA certificates) rather than rendering a global `CRYPTO_POLICY` file from `hostcfgd`. Operators who need stricter TLS group or minimum-version restrictions can configure OpenSSL system settings or service-level flags during deployment.
   - Every C/C++/Python process linked to system OpenSSL (rsyslog `ossl`, `bmcweb`/Redfish, OpenLDAP, RadSec/TACACS-TLS, `curl`/ZTP, CMS verification) inherits these defaults automatically.

2. **Go 1.27+ Upgrade:**
   - Upgrade Go from 1.26 to Go 1.27+ across SONiC build environments, FIPS builds, and Go-based management containers (`sonic-gnmi`, `sonic-restapi`, and `sonic-mgmt-framework`).
   - Go 1.27 adds native ML-DSA (FIPS 204), X.509 ML-DSA certificate/CSR handling, and TLS 1.3 ML-DSA handshake authentication on top of Go 1.24–1.26 ML-KEM support (`X25519MLKEM768`, `SecP384r1MLKEM1024`, `MLKEM1024`).
   - Go services rely on Go 1.27+ standard TLS defaults (once hardcoded classical curve lists are removed), while authentication enforcement is driven by the installed certificate chain and trust bundle.

3. **FIPS Coexistence (`INCLUDE_FIPS=y`):**
   - Existing `FIPS|global` (`enable` and `enforce`) handling in `hostcfgd` remains unchanged.
   - Until `Azure/sonic-fips` ships Go 1.27+ FIPS and FIPS 140-3 validated ML-KEM/ML-DSA modules in `symcrypt-openssl`, PQC algorithms cannot be required when FIPS enforcement is active. Once validated modules ship, operators can deploy ML-DSA certificates alongside `FIPS|global|enable=true` (preferring `SecP384r1MLKEM1024`, `MLKEM1024`, and `ML-DSA-87`).

### 7.3 Management and Telemetry Transport (gNMI, gNOI, gNSI, REST, P4RT, Redfish, OTel)

1. **`sonic-gnmi` TLS Transport Fixes:**
   - **Standard gNMI TLS listener:** Remove the hardcoded classical elliptic curve preference list, which actively disables Go's default `X25519MLKEM768` key exchange and advertises P-256. Once removed, the listener uses Go 1.27+ defaults (`X25519MLKEM768` preferred with TLS 1.3), and enforces client/server authentication through the installed certificate chain and trust bundle (rotating to P-384/ML-DSA-only certs and roots blocks legacy authentication without a separate policy table).
   - **gNSI Certz-managed gNMI TLS listener:** Remove any hardcoded classical curve restrictions and allow Go 1.27+ defaults (preferring `X25519MLKEM768`) with TLS 1.3 ML-DSA server and client authentication; existing `STATE_DB` `CREDENTIALS|CERT` metadata continues to track rotated certificate versions.
   - **DPU proxy and dial-out telemetry:** Ensure the SmartSwitch DPU proxy and dial-out telemetry client/server allow TLS 1.3 and do not hardcode classical-only curve lists, inheriting Go 1.27+ ML-KEM defaults and ML-DSA certificate handling.
   - **gNMI JWT authentication:** Expand the HMAC signing secret from 128 bits to 256 bits (for HS256/HS384 CNSA 2.0 symmetric margin) and migrate off the archived JWT library to a maintained alternative.

2. **gNSI `Certz` ML-DSA Support:**
   - Upgrade the `openconfig/gnsi` dependency to pull in the ML-DSA-44, ML-DSA-65, and ML-DSA-87 CSR suite definitions (`CSRSUITE_X509_KEY_TYPE_ML_DSA_44/65/87`).
   - Extend gNSI `Certz` CSR generation to generate ML-DSA-44/65/87 keypairs via Go 1.27, store private keys in RFC 9881 PKCS #8 seed format, and issue pure ML-DSA X.509 CSRs.
   - Ensure `CanGenerateCSR` validates requested CSR suites against supported algorithms (the caller/PKI selects P-384 vs ML-DSA via the requested CSR suite), and align RSA-3072/4096 SHA-256 CSR signature mapping with the requested digest.
   - Validate newly uploaded certificate and key pairs for structural validity and key/cert match before atomic activation so invalid rotations roll back cleanly without locking out controllers.

3. **`sonic-restapi`, `sonic-mgmt-framework`, `docker-sonic-p4rt`, `docker-sonic-redfish`, `docker-sonic-otel`:**
   - **`sonic-restapi`:** Upgrade to Go 1.27+ and rely on standard TLS defaults (TLS 1.3 and `X25519MLKEM768`) without hardcoded classical curves; validate ML-DSA server and client certificate loading.
   - **`sonic-mgmt-framework`:** Rely on Go 1.27+ TLS defaults (without hardcoded classical curves), and upgrade fallback self-signed certificate generation from RSA-2048 to ECDSA P-384 in Phase 1 and ML-DSA-65 in Phase 2.
   - **`docker-sonic-p4rt`:** Upgrade C++ gRPC to >= v1.83+ (built against OpenSSL 3.5+ or PQC-capable BoringSSL), rely on gRPC/BoringSSL defaults (TLS 1.3 with `X25519MLKEM768` preferred), and verify hot-reloading of ML-DSA PEM certificate and key pairs.
   - **`docker-sonic-redfish`:** Credential staging already uses algorithm-agnostic OpenSSL 3.5 verification compatible with ML-DSA; ensure `bmcweb` inherits system OpenSSL 3.5 defaults rather than hardcoding classical-only curve lists.
   - **`docker-sonic-otel`:** Rebuild OpenTelemetry Collector with Go 1.27+ and validate TLS 1.3 minimum version and ML-DSA mTLS credentials in its configuration.

### 7.4 SSH Transport and Credential Lifecycle

1. **Key Exchange (Phase 1 — Immediate):**
   - SONiC already packages OpenSSH 10.x, which negotiates `mlkem768x25519-sha256` by default.
   - Add `mlkem768x25519-sha256` (and forward-compatible `mlkem1024nistp384-sha384`) to `sonic-ssh-server.yang`'s `kex_algorithms` enumeration so operators can configure ML-KEM via `CONFIG_DB` without YANG validation failure.
   - When `SSH_SERVER|POLICIES|kex_algorithms` is unset, OpenSSH 10.x's default preference already selects `mlkem768x25519-sha256`; operators who want to block classical KEX configure `kex_algorithms` explicitly in `SSH_SERVER|POLICIES`, and `hostcfgd` validates syntax before atomically applying and reloading `sshd`.

2. **Host Key Generation:**
   - Replace the RSA-only initialization flow with multi-key generation that preserves valid existing keys across upgrades:
     - Phase 1: Generate ECDSA P-384 and RSA-3072 host keys without deleting sibling key types.
     - Phase 3 (OpenSSH 10.4+/10.6+ with PQ auth): Additionally generate hybrid ML-DSA host keys (such as `ssh-mldsa44-ed25519` or `ssh-mldsa87-nistp384` per finalized OpenSSH/IETF wire identifiers) and matching `HostKey` directives in `sshd_config`.

3. **SSH Authentication Policy (`hostcfgd` & `sonic-ssh-server.yang`):**
   - Add `host_key_algorithms`, `pubkey_accepted_algorithms`, `ca_signature_algorithms`, and `required_rsa_size` leaves to `sonic-ssh-server.yang` and map them in `hostcfgd` to `HostKeyAlgorithms`, `PubkeyAcceptedAlgorithms`, `CASignatureAlgorithms`, and `RequiredRSASize`.
   - This lets operators disable `ssh-rsa` (SHA-1) and `ecdsa-sha2-nistp256` via `SSH_SERVER|POLICIES` during Phase 1–2 while allowing `rsa-sha2-512`, `rsa-sha2-256` (with `RequiredRSASize 3072`), `ecdsa-sha2-nistp384`, and `ecdsa-sha2-nistp521` (plus hybrid ML-DSA once OpenSSH supports it).
   - In Phase 3, operators can restrict `SSH_SERVER|POLICIES` (and remove classical host/user keys and CAs) to require PQ KEX and PQ host/user/CA authentication.

4. **gNSI `Credentialz`:**
   - Upgrade `openconfig/gnsi` and extend gNSI `Credentialz` key handling to support:
     - `KEY_TYPE_RSA_3072` (enforcing >= 3072-bit RSA modulus)
     - `KEY_TYPE_ECDSA_P_384` (`ecdsa-sha2-nistp384`)
     - `KEY_TYPE_MLDSA44_ED25519` and `KEY_TYPE_MLDSA87_P384` (gated on runtime OpenSSH capability checks)
   - Implement the `CanGenerateKey` and `GetPublicKeys` RPCs to query runtime OpenSSH capability.
   - Update host SSH credential management to accommodate 4–16 KB PQ SSH public keys/certificates with syntax validation prior to atomic swap.

### 7.5 Secure Boot, Image Signing, and Supply-Chain Verification

Because deployed switch motherboards rely on vendor UEFI firmware whose `db` variable verification currently supports classical RSA/ECDSA Authenticode (`WIN_CERTIFICATE` PKCS #7), SONiC adopts a two-layer hybrid signing architecture:

1. **Build-Time Dual Signing:**
   - **Layer 1 (UEFI-compatible classical signature):** Continue Authenticode signing for `shim`, `grub`, and `vmlinuz` and generating the primary CMS signature using RSA-4096 (or RSA-3072+) + SHA-384/SHA-512 (banning RSA-2048 and P-256 signing keys).
   - **Layer 2 (PQC CMS signature):** Append a second detached CMS signature (`sig_pqc.cms`, or multi-SignerInfo CMS bundle per RFC 9882 / RFC 9814) signed with ML-DSA-87 or SLH-DSA-SHA2-128s/256s via OpenSSL 3.5 CMS signing. Store the PQC trust anchor certificate(s) in `/etc/sonic/pqc_image_trust/` (and mirror into UEFI `db` once hardware UEFI firmware supports PQC `EFI_CERT_X509_GUID` entries).
2. **Install-Time Verification:**
   - During transition, verify Layer 1 (existing UEFI `db` CMS check) and, if a Layer 2 PQC signature is present, verify via OpenSSL 3.5 CMS verification against the PQC trust store and log verification status.
   - Once dual-signed images and PQC trust anchors are deployed, require both Layer 1 (for UEFI chain compatibility) and Layer 2 (ML-DSA-87 / SLH-DSA) CMS verification via installer/build configuration before `sonic-installer install` proceeds.
3. **Kernel Modules & ORAS Containers:**
   - Extend kernel module signature verification to support OpenSSL 3.5 CMS ML-DSA/SLH-DSA signatures when enabled by kernel configuration.
   - Ensure gNOI ORAS container pulls use Go 1.27+ TLS defaults and verify SHA-256/SHA-512 OCI digests (plus optional ML-DSA artifact signatures).

### 7.6 AAA, Syslog, SNMP, ZTP, GLOME, Routing, and Dataplane Crypto

| Subsystem | Current Mechanism | Required PQC / Hardening Changes |
| :--- | :--- | :--- |
| Syslog (`rsyslog`) | Plaintext UDP/TCP remote forwarding; `rsyslog` on Trixie | Package `rsyslog-openssl`; optionally add `tls_enable`, `ca_cert`, `client_cert`, `client_key`, `permitted_peer` to `sonic-syslog.yang` (only if TLS syslog is in scope) and configure the OpenSSL TLS 1.3 stream driver inheriting OpenSSL 3.5 defaults. |
| TACACS+ | TACACS+ PAM/NSS with RFC 8907 MD5 obfuscation | Integrate TACACS+ over TLS 1.3 (RFC 9887) client support linked against system OpenSSL 3.5; optionally add `transport` (`tcp`/`tls`) and TLS cert leaves to `sonic-system-tacacs.yang` if in scope. |
| RADIUS | RADIUS PAM/NSS over UDP with MD5 shared secret | Add RadSec (RADIUS over TLS 1.3, RFC 6614) proxy/client support linked against OpenSSL 3.5; optionally add `transport` (`udp`/`tls`) and TLS cert leaves to `sonic-system-radius.yang` if in scope. |
| LDAP | Plaintext LDAP configuration without enforced TLS | Optionally add `tls_mode` (`none`/`starttls`/`ldaps`), `ca_cert`, `client_cert`, `client_key` to `sonic-system-ldap.yang` if in scope; configure StartTLS / LDAPS with strict certificate verification using OpenSSL 3.5. |
| SNMPv3 | `sonic-snmp.yang` permits `MD5`, `SHA`, `HMAC-SHA-2`, `DES`, `AES` | Optionally add explicit `HMAC-SHA-256`, `HMAC-SHA-512`, `AES-256` auth/priv enums in `sonic-snmp.yang` and `snmpd` config if in scope; migrate operators off `MD5`, `SHA` (SHA-1), and `DES`. |
| MACsec | `sonic-macsec.yang` defaults to `GCM-AES-128`; symmetric CAK/MKA | Symmetric 256-bit keys are quantum-resistant. `sonic-macsec.yang` already supports `GCM-AES-256` and `GCM-AES-XPN-256` (no schema change needed); configure 256-bit suites with 256-bit CAKs for PQC deployments. Upgrade `wpa_supplicant` if 802.1X EAP-TLS is enabled. |
| FRR / BGP | FRR; TCP-MD5 / TCP-AO (RFC 5925) | Prefer TCP-AO (HMAC-SHA-256 / AES-CMAC) over TCP-MD5 for BGP peers (symmetric, quantum-resistant). Ensure RPKI/RTR over SSH/TLS uses system OpenSSL 3.5 / OpenSSH 10.x. |
| ZTP | Python 3.13 + `curl` / OpenSSL 3.5 | Automatically inherits OpenSSL 3.5 TLS 1.3 defaults; verify ZTP certificate verification does not hardcode TLS 1.2 or P-256 curves. |
| GLOME | GLOME v1 emergency console auth (uses X25519) | Document as a classical 256-bit curve exception; disable GLOME v1 via existing `Credentialz`/host config when zero-P256/X25519 compliance is required, until GLOME v2 is standardized. |
| Redis IPC | Local Unix domain sockets (`docker-database`) | Local host-only Unix sockets require no TLS. Multi-chassis / SmartSwitch inter-card TCP connections (`dpuproxy`, cross-chassis DB) must use mTLS 1.3 with PQC-capable toolchains and deployed PQC certs/trust bundles. |

### 7.7 SwSS and Syncd Impact

- No changes required to `orchagent`, `syncd`, `APP_DB`, `ASIC_DB`, or `COUNTERS_DB`. All PQC management/control-plane operations execute in host services and management containers without altering ASIC programming flows.
- `sonic-macsec.yang` already allows `GCM-AES-256` and `GCM-AES-XPN-256`, so no SwSS or schema change is needed to configure 256-bit MACsec.

### 7.8 Sequence Diagram

#### 7.8.1 gNSI Certz ML-DSA Certificate Rotation

```mermaid
%%{init: {'theme': 'neutral'}}%%
sequenceDiagram
    participant CA as External PKI / Controller
    participant GNMI as sonic-gnmi (Certz)
    participant GO as Go 1.27 crypto/mldsa & x509
    participant FS as /keys/ (symlinks)
    participant SDB as STATE_DB

    CA->>GNMI: CanGenerateCSR(ML_DSA_87)
    GNMI->>GNMI: Check Go 1.27 ML-DSA support
    GNMI-->>CA: CanGenerateResponse(can_generate=true)
    CA->>GNMI: Rotate stream: GenerateCSRRequest(ML_DSA_87)
    GNMI->>GO: Generate ML-DSA-87 keypair + PKCS8 seed + X.509 CSR
    GO-->>GNMI: PEM CSR + staged private key
    GNMI-->>CA: GenerateCSRResponse(CSR)
    CA->>CA: Sign CSR with ML-DSA-87 CA
    CA->>GNMI: UploadRequest(cert chain, trust bundle, version)
    GNMI->>FS: Write staged cert/key/bundle & validate cert/key pair
    GNMI->>FS: Atomic symlink swap (server cert & key)
    GNMI-->>CA: UploadResponse(OK)
    CA->>GNMI: Verify new TLS 1.3 handshake (ML-KEM + ML-DSA-87)
    CA->>GNMI: FinalizeRequest
    GNMI->>SDB: Update CREDENTIALS|CERT
```

### 7.9 Scalability, Performance, and Wire-Size Impact

PQC algorithms introduce larger keys, signatures, and handshake payloads compared to classical ECC. The table below quantifies the impact on SONiC switches:

| Artifact / Operation | Classical Baseline (P-256 / P-384) | PQC Equivalent (ML-KEM-768/1024, ML-DSA-65/87) | SONiC Operational Impact |
| :--- | :--- | :--- | :--- |
| TLS 1.3 ClientHello / ServerHello KEX share | 65–97 bytes | ~1,184–1,664 bytes (`X25519MLKEM768` / `SecP384r1MLKEM1024`) | Fits within 2 TCP segments on standard 1500-byte MTU; negligible latency (< 1 ms on x86_64/arm64). Ensure management-port MTU and middlebox/CoPP rate-limiters allow 2-packet ClientHello. |
| X.509 Certificate Chain (Leaf + Intermediate) | ~1.5–2.5 KB | ~12–18 KB (ML-DSA-65/87 pubkey ~2.0–2.6 KB, sig ~3.3–4.6 KB each) | Still well below gRPC default 4 MB metadata/frame limits; adds ~1 extra RTT on initial handshake if TCP initial congestion window is small. Negligible for long-lived gNMI/P4RT streams. |
| SSH Public Key / Cert (`authorized_keys`, CA) | ~100–500 bytes | ~3–9 KB (hybrid ML-DSA) | Host SSH credential management and DBus string serialization must permit >= 16 KB per key entry; existing file-based storage has negligible disk impact. |
| Keypair + CSR Generation CPU Latency | ~0.5–5 ms (P-384) / ~100–400 ms (RSA-3072) | ~0.5–3 ms (ML-DSA-87 on x86_64/arm64); ~5–20 ms on ARM32 | Faster than RSA-3072/4096 keygen; does not risk gNSI `Certz` RPC timeouts even on low-power ARM CPUs. |
| Image CMS Verification (SLH-DSA / ML-DSA) | ~5 ms (RSA-4096) | ~2 ms (ML-DSA-87) / ~10–30 ms (SLH-DSA-128s) | Negligible relative to multi-second squashfs/image extraction during `sonic-installer`. |

### 7.10 Serviceability, Observability, and Debuggability

- **Existing `STATE_DB` metadata:** No new `STATE_DB` table is introduced. Credential and certificate rotation metadata continue to use existing `CREDENTIALS|CERT`, `CREDENTIALS|SSH_HOST`, `CREDENTIALS|SSH_ACCOUNT`, `CREDENTIALS|GLOME_CONFIG`, and `FIPS_STATS|state` entries. Fleet-wide negotiated TLS/SSH algorithm verification relies on external probing and standard service tooling (such as `sshd -T`).
- **Syslog telemetry:** Services log TLS/SSH handshake failures, certificate rotation errors, and dual CMS image-verification results via standard syslog.
- **Techsupport integration:** Extend `generate_dump` (`sonic-utilities`) to collect `sshd -T` algorithm lines and existing `STATE_DB` `CREDENTIALS` and `FIPS_STATS` metadata (never collecting private keys).

### 7.11 Platform and Build Dependencies

- **Linux / Build Dependencies:** Requires Debian Trixie (OpenSSL 3.5+, OpenSSH 10.x, Python 3.13), Go 1.27+ (both standard and `sonic-fips` builds), and C++ gRPC >= v1.83+ for `docker-sonic-p4rt`.
- **Docker Dependencies:** No new Docker containers are added. Existing images (`docker-base-trixie`, `docker-sonic-gnmi`, `docker-sonic-restapi`, `docker-sonic-mgmt-framework`, `docker-sonic-p4rt`, `docker-sonic-redfish`, `docker-sonic-otel`) pick up updated base libraries and Go 1.27+ binaries at build time.
- **Platform / Hardware Dependencies:**
  - All transport and OS-layer PQC features are platform-independent across x86_64, arm64, and armhf.
  - Hardware-rooted PQC Secure Boot (UEFI `db` verifying ML-DSA/SLH-DSA before `shim`/`grub` executes) depends on ODM UEFI firmware and hardware RoT updates; dual CMS signing bridges this gap in software until platform firmware catches up.

---

## 8. SAI API

No SAI API changes are required for this design.

- All asymmetric cryptographic operations (TLS 1.3, gRPC, SSH, gNSI, AAA, Syslog, and software image verification) execute in host Linux and SONiC control-plane/management containers, above SAI.
- For hardware line-rate link encryption, SAI already defines quantum-safe 256-bit symmetric MACsec cipher suites (`SAI_MACSEC_CIPHER_SUITE_GCM_AES_256` and `SAI_MACSEC_CIPHER_SUITE_GCM_AES_XPN_256`).

---

## 9. Configuration and Management

### 9.1 Manifest

Not applicable. PQC support is a built-in SONiC core feature, not a SONiC Application Extension.

### 9.2 YANG Model Enhancements

#### 9.2.1 Existing YANG Model Updates (No New Global Module)

- **`sonic-ssh-server.yang` (`SSH_SERVER|POLICIES`):**
  - Add `enum "mlkem768x25519-sha256"` and `enum "mlkem1024nistp384-sha384"` to `leaf-list kex_algorithms`.
  - Add `leaf-list host_key_algorithms`, `leaf-list pubkey_accepted_algorithms`, and `leaf-list ca_signature_algorithms` supporting `rsa-sha2-512`, `rsa-sha2-256`, `ecdsa-sha2-nistp384`, `ecdsa-sha2-nistp521`, `ssh-ed25519`, their `-cert-v01@openssh.com` variants, and OpenSSH hybrid ML-DSA identifiers.
  - Add `leaf required_rsa_size` (`uint32`, range `2048..8192`, default `3072`).
- **`sonic-gnmi.yang`, `sonic-restapi.yang`, and `sonic-telemetry.yang`:**
  - No schema changes required. These modules continue to hold certificate/key file paths and auth booleans, while TLS key exchange uses toolchain defaults and authentication is enforced by installed certs and trust bundles (consistent with `sonic-fips.yang` and `sonic-macsec.yang`, neither of which requires changes; P4RT has no YANG module today).
- **`sonic-syslog.yang` (`SYSLOG_SERVER`), `sonic-system-ldap.yang`, `sonic-system-tacacs.yang`, `sonic-system-radius.yang`:**
  - Add optional TLS 1.3 transport configuration leaves (`tls_enable` / `transport`, `ca_cert`, `client_cert`, `client_key`, `permitted_peer`), only for whichever encrypted transport protocols remain in scope.
- **`sonic-snmp.yang`:**
  - Add `HMAC-SHA-256`, `HMAC-SHA-512`, and `AES-256` options alongside legacy values for backward compatibility (optional, only if in scope).

#### 9.2.2 Configuration Interface (No New Click CLI Commands)

Consistent with existing SONiC practice for SSH algorithms, FIPS, gNMI, REST API, and MACsec, no new Click CLI commands are introduced. No new global `CRYPTO_POLICY` YANG module is added either. Authentication enforcement is driven by deployed certificates, trust bundles, and SSH keys (via gNSI `Certz`/`Credentialz` or configured cert paths), SSH algorithm restrictions use `SSH_SERVER|POLICIES` via `CONFIG_DB`/GCU/gNMI, and operational visibility uses existing `STATE_DB` `CREDENTIALS`/`FIPS_STATS` metadata, `sshd -T`, and external TLS/SSH probing.

### 9.3 Config DB and State DB Impact

#### 9.3.1 `CONFIG_DB` Example (`SSH_SERVER|POLICIES`)

```json
{
  "SSH_SERVER": {
    "POLICIES": {
      "kex_algorithms": [
        "mlkem768x25519-sha256",
        "sntrup761x25519-sha512@openssh.com",
        "ecdh-sha2-nistp384"
      ],
      "host_key_algorithms": [
        "ecdsa-sha2-nistp384",
        "rsa-sha2-512",
        "rsa-sha2-256"
      ],
      "required_rsa_size": "3072"
    }
  }
}
```

No new `CONFIG_DB` tables are added; only the optional `SSH_SERVER|POLICIES` fields above are added (plus optional syslog/AAA/SNMP leaves if in scope). Existing `config_db.json` files load without error or schema migration failure, and when `kex_algorithms` is unset OpenSSH 10.x defaults to `mlkem768x25519-sha256`.

#### 9.3.2 `STATE_DB` (No New Tables)

No new `STATE_DB` tables are added. Certificate and credential metadata continue to use existing `CREDENTIALS|CERT`, `CREDENTIALS|SSH_HOST`, `CREDENTIALS|SSH_ACCOUNT`, and `CREDENTIALS|GLOME_CONFIG` entries alongside `FIPS_STATS|state` and `MACSEC_*` tables.

---

## 10. Warmboot and Fastboot Design Impact

No impact. PQC operations and credential files live strictly in host services and management-plane containers, outside the ASIC forwarding and warmboot/fastboot recovery path (0 ms additional data-plane downtime). Existing non-RSA SSH host keys, certificates, and configuration files persist across warm, fast, and cold upgrades.

---

## 11. Memory Consumption

- **No new daemon or container:** No new daemon, container, or policy table is introduced; overhead comes solely from active PQC handshakes and cached ML-DSA certificates.
- **Active PQC steady-state overhead:**
  - **ML-KEM-768 / ML-KEM-1024 TLS 1.3 handshake state:** Ephemeral key shares and decapsulation contexts require ~3–5 KB per concurrent in-flight TLS handshake (freed immediately after handshake completion). At 100 concurrent gNMI connections, peak transient handshake memory is < 500 KB.
  - **ML-DSA-87 certificate and signing scratchpad:** Go 1.27 `crypto/mldsa` and OpenSSL 3.5 ML-DSA require ~50–120 KB transient stack/heap during keygen/sign/verify operations and ~20–30 KB persistent memory per cached certificate chain + trust bundle.
  - **Binary size delta:** Go 1.27 `crypto/mldsa` adds ~150–250 KB to static Go binaries (`telemetry`, `rest_server`, `sonic-restapi`).
  - **Total estimated steady-state RAM delta per switch:** < 2 MB across all management containers combined, with zero unbounded growth over time.

---

## 12. Restrictions/Limitations

1. **Hardware UEFI Secure Boot Firmware Dependency:** Most currently shipping switch BIOS/UEFI firmware implementations only verify classical RSA/ECDSA Authenticode signatures in UEFI `db`. Until ODMs ship UEFI 2.11+ PQC firmware, pre-OS boot (`BIOS -> shim -> grub -> vmlinuz`) remains classically verified while OS-layer `sonic-installer` upgrades enforce dual CMS (classical + ML-DSA/SLH-DSA) verification.
2. **OpenSSH Post-Quantum Authentication Standardization:** OpenSSH 10.0 (currently in `sonic-buildimage`) provides default hybrid PQ key exchange (`mlkem768x25519-sha256`) but not PQ host/user certificates. Full PQ SSH authentication is gated on upgrading the SONiC OpenSSH package to OpenSSH 10.4+/10.6+ (or the OpenSSH release finalizing IETF hybrid ML-DSA SSH key/cert wire formats).
3. **FIPS 140-3 PQC Validation Timeline:** `INCLUDE_FIPS=y` (`Azure/sonic-fips` / `symcrypt-openssl` + FIPS Go) can only enforce ML-KEM and ML-DSA simultaneously with FIPS mode once SymCrypt and FIPS Go ship FIPS 140-3 validated ML-KEM and ML-DSA modules.
4. **GLOME v1 Emergency Console Authentication:** GLOME v1 is protocol-bound to X25519. Until GLOME v2 specifies a PQ-safe mechanism, GLOME must be disabled via existing `Credentialz`/host configuration if strict zero-P256/X25519 compliance is mandated.
5. **Debian Bookworm / Bullseye Images:** Native PQC (OpenSSL 3.5+, Go 1.27+, OpenSSH 10.x) is supported on Debian Trixie (and newer) images only.
6. **Legacy Controller Interoperability:** Existing controllers that only support TLS 1.2, P-256 certs, or classical SSH KEX cannot connect once a switch moves to ML-DSA-only certificates/trust bundles or PQC-only `SSH_SERVER` policies; operators should keep P-384/RSA-3072+ trust anchors and keys during fleet transition.

---

## 13. Testing Requirements/Design

### 13.1 Unit Test Cases

- **`sonic-gnmi`:**
  - Verify both standard and Certz-managed gNMI TLS listeners do not hardcode classical-only curves and advertise Go 1.27+ `X25519MLKEM768` defaults.
  - Verify gNSI `Certz` CSR generation and `CanGenerateCSR` for ML-DSA-44/65/87, ECDSA P-384, and RSA-3072/4096 (including PKCS #8 seed round-trip).
  - Verify gNSI `Credentialz` key type handling for RSA-3072, ECDSA P-384, MLDSA44-ED25519, and MLDSA87-P384, plus `CanGenerateKey` and `GetPublicKeys`.
  - Verify 256-bit JWT secret generation and token validation.
- **`sonic-host-services`:**
  - Verify `hostcfgd` `sshd_config` rendering (`KexAlgorithms`, `HostKeyAlgorithms`, `PubkeyAcceptedAlgorithms`, `CASignatureAlgorithms`, `RequiredRSASize`), configuration rollback on invalid SSH directives, and SSH credential handling for 4–16 KB PQ keys.
- **`sonic-buildimage` YANG & Image Verification Tests:**
  - `sonic-yang-models` validation tests for `sonic-ssh-server.yang` (`mlkem768x25519-sha256` and auth leaves), plus `sonic-syslog.yang`, AAA, and `sonic-snmp.yang` where in scope.
  - Tests for SSH host key initialization (key preservation across upgrades, ECDSA P-384 and RSA-3072 generation) and installer image signature verification (valid, tampered, and missing ML-DSA-87 and SLH-DSA CMS dual signatures).
- **`sonic-restapi`, `sonic-mgmt-framework`, `sonic-pins`:**
  - Go and C++ TLS handshake unit tests asserting negotiated PQ key exchange group (`X25519MLKEM768` / `SecP384r1MLKEM1024`), TLS 1.3 enforcement, and ML-DSA mTLS client and server authentication.

### 13.2 System Test Cases

The following system test suites run in `sonic-mgmt` across virtual switch and hardware testbeds:

1. **TLS 1.3 PQC End-to-End Handshake Suite:**
   - Deploy ML-DSA-87 certificates and trust bundles.
   - Connect PQC-enabled gNMI, REST API, Management Framework, P4RT, Redfish, and OTel clients; inspect negotiated TLS 1.3 group (`X25519MLKEM768` / `SecP384r1MLKEM1024`) and ML-DSA-87 server/client certificate chains via external probing.
   - Verify existing `STATE_DB` `CREDENTIALS|CERT` metadata accurately reflects rotated certificates.
2. **Negative Security & Downgrade Prevention Tests:**
   - With ML-DSA-only trust bundles and server certs deployed, assert that P-256, RSA-2048, and classical-only client certificates (and TLS 1.2 clients) are rejected by gNMI, REST API, and P4RT.
   - With merged P-384/ML-DSA trust bundles during migration, assert that P-384/RSA-3072+ classical clients still interoperate.
3. **gNSI `Certz` & `Credentialz` Live Rotation Suite:**
   - Perform zero-downtime live rotation on a running switch from ECDSA P-384 to ML-DSA-87 via gNSI `Certz` (`GenerateCSR` -> `Upload` -> verify new mTLS session -> `Finalize`), and test rollback on malformed/mismatched key/cert.
   - Rotate SSH CA/account keys with P-384 and PQ/hybrid key types via gNSI `Credentialz`.
4. **SSH PQC Verification:**
   - Connect via OpenSSH 10.x client (`ssh -vvv`) and verify `kex: algorithm: mlkem768x25519-sha256` and host key algorithm negotiation (ECDSA P-384 / RSA-3072+ in Phase 1; hybrid ML-DSA in Phase 3).
   - Verify rejection of legacy KEX and disallowed signature algorithms when configured in `SSH_SERVER|POLICIES`.
5. **Dual-Signed Image Upgrade & Rollback Suite:**
   - Build a dual-signed SONiC image (RSA-4096 + ML-DSA-87 CMS), run `sonic-installer install` when mandatory PQC CMS verification is enabled, and verify acceptance.
   - Tamper with the PQC CMS signature (leaving classical signature intact) and verify `sonic-installer` rejects installation when mandatory PQC CMS verification is enabled.
6. **Warmboot, Fastboot, and Upgrade Compatibility Regression:**
   - Execute full `warm-reboot` and `fast-reboot` cycles with ML-DSA-87 certificates and PQC SSH config active; verify zero additional data-plane packet loss (meeting existing < 1 s / 0 s SLA), persistent SSH host keys, and immediate gNMI/P4RT/SSH reconnection post-reboot.
   - Upgrade from a prior SONiC image `config_db.json` and confirm seamless upgrade without schema changes or management lockout.

---

## 14. Open/Action Items

| # | Action Item | Owner / Community Group | Target Phase |
| :--- | :--- | :--- | :--- |
| 1 | Update `sonic-gnmi` to remove hardcoded classical TLS curve restrictions and validate supported suites in gNSI `Certz` capability checks | SONiC Telemetry / gNMI WG | Phase 1 |
| 2 | Update `sonic-buildimage` to add `mlkem768x25519-sha256` and auth algorithm leaves to `sonic-ssh-server.yang` and harden SSH host key and fallback self-signed cert generation | SONiC Security WG | Phase 1 |
| 3 | Coordinate Go 1.27+ toolchain upgrade across `sonic-buildimage`, `sonic-gnmi`, `sonic-restapi`, `sonic-mgmt-framework`, and `Azure/sonic-fips` | SONiC Build & Security WGs | Phase 2 |
| 4 | Upgrade `openconfig/gnsi` in `sonic-gnmi` and implement ML-DSA-44/65/87 in gNSI `Certz` plus RSA-3072, ECDSA P-384, and ML-DSA key types in gNSI `Credentialz` | SONiC Telemetry / Security WGs | Phase 2 |
| 5 | Upgrade C++ gRPC (>= v1.83+) and Python `grpcio` in `sonic-buildimage` and `sonic-pins` (`docker-sonic-p4rt`) | SONiC PINS / Build WGs | Phase 2 |
| 6 | Align with `Azure/sonic-fips` / SymCrypt maintainers on FIPS 140-3 validated ML-KEM and ML-DSA provider timelines and removal of the TLS session-ticket workaround | SONiC FIPS Maintainers | Phase 2–3 |
| 7 | Track OpenSSH 10.4+/10.6+ hybrid ML-DSA host/user authentication wire format finalization and upgrade the SONiC OpenSSH package | SONiC Security WG | Phase 3 |
| 8 | Define dual CMS (ML-DSA-87 / SLH-DSA) image-signing format and coordinate UEFI Forum / ODM roadmap for hardware UEFI `db` PQC Secure Boot | SONiC Secure Boot / Hardware WGs | Phase 2–3 |
| 9 | Align with GLOME maintainers on a PQ-safe GLOME v2 replacement for X25519 console recovery | SONiC Security WG | Phase 3 |

---

## 15. References

### SONiC High-Level Designs

- [SONiC OpenSSL FIPS 140-3 HLD](../fips/SONiC-OpenSSL-FIPS-140-3.md)
- [SONiC gNSI HLD](../mgmt/gnmi/gnsi.md)
- [SONiC SSH Configuration HLD](../ssh_config/ssh_config.md)
- [SONiC Secure Boot HLD](../secure_boot/hld_secure_boot.md)

### NIST and NSA PQC Standards and Guidance

- [NIST FIPS 203 — Module-Lattice-Based Key-Encapsulation Mechanism Standard (ML-KEM)](https://csrc.nist.gov/pubs/fips/203/final)
- [NIST FIPS 204 — Module-Lattice-Based Digital Signature Standard (ML-DSA)](https://csrc.nist.gov/pubs/fips/204/final)
- [NIST FIPS 205 — Stateless Hash-Based Digital Signature Standard (SLH-DSA)](https://csrc.nist.gov/pubs/fips/205/final)
- [NSA CNSA 2.0 — Announcing the Commercial National Security Algorithm Suite 2.0 (PDF)](https://media.defense.gov/2022/Sep/07/2003071834/-1/-1/0/CSA_CNSA_2.0_ALGORITHMS_.PDF)
- [NSA CNSA 2.0 and Quantum Computing FAQ (PDF)](https://media.defense.gov/2022/Sep/07/2003071836/-1/-1/0/CSI_CNSA_2.0_FAQ_.PDF)
- [NSA Cybersecurity Advisory PP-26-4956 — Immediate Actions to Push Toward Post-Quantum (PDF, Dec 2026)](https://media.defense.gov/2026/Dec/01/2004039413/-1/-1/0/CSA_Immediate_Actions_Push_Toward_PQC.PDF) ([NSA Press Release](https://www.nsa.gov/Press-Room/Press-Releases-Statements/Press-Release-View/Article/4662430/nsa-advises-immediate-transition-to-post-quantum-cryptography-to-protect-nation/))

### IETF RFCs

- [RFC 5652 — Cryptographic Message Syntax (CMS)](https://www.rfc-editor.org/rfc/rfc5652.html)
- [RFC 5925 — The TCP Authentication Option (TCP-AO)](https://www.rfc-editor.org/rfc/rfc5925.html)
- [RFC 6614 — Transport Layer Security (TLS) Encryption for RADIUS (RadSec)](https://www.rfc-editor.org/rfc/rfc6614.html)
- [RFC 8907 — The Terminal Access Controller Access-Control System Plus (TACACS+) Protocol](https://www.rfc-editor.org/rfc/rfc8907.html)
- [RFC 9814 — Use of the SLH-DSA Signature Algorithm in the Cryptographic Message Syntax (CMS)](https://www.rfc-editor.org/rfc/rfc9814.html)
- [RFC 9881 — Internet X.509 Public Key Infrastructure: Algorithm Identifiers for ML-DSA](https://www.rfc-editor.org/rfc/rfc9881.html)
- [RFC 9882 — Use of the ML-DSA Signature Algorithm in the Cryptographic Message Syntax (CMS)](https://www.rfc-editor.org/rfc/rfc9882.html)
- [RFC 9887 — Terminal Access Controller Access-Control System Plus (TACACS+) over TLS 1.3](https://www.rfc-editor.org/rfc/rfc9887.html)

### OpenConfig Specifications

- [OpenConfig gNSI Repository (`openconfig/gnsi`)](https://github.com/openconfig/gnsi)
- [OpenConfig gNSI Certz Specification](https://github.com/openconfig/gnsi/tree/main/certz)
- [OpenConfig gNSI Credentialz Specification](https://github.com/openconfig/gnsi/tree/main/credentialz)
