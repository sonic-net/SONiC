# gNSI HLD #

_Rev v0.3_

## Table of Contents
- [gNSI HLD](#gnsi-hld)
  - [Table of Contents](#table-of-contents)
    - [Revision](#revision)
    - [Scope](#scope)
    - [Definitions/Abbreviations](#definitionsabbreviations)
    - [Overview](#overview)
    - [Requirements](#requirements)
    - [Architecture Design](#architecture-design)
    - [High-Level Design](#high-level-design)
      - [Certz](#certz)
        - [Certz.Rotate](#certzrotate)
        - [Profiles](#profiles)
        - [Certificate Signing Request](#certificate-signing-request)
        - [Credential files](#credential-files)
        - [Serving rotated credentials](#serving-rotated-credentials)
        - [Selecting the served profile](#selecting-the-served-profile)
        - [Certificate upload validation](#certificate-upload-validation)
        - [Host SSL profile install](#host-ssl-profile-install)
      - [Authz](#authz)
      - [Pathz](#pathz)
      - [Credentialz](#credentialz)
        - [Console Mgmt (users/passwords)](#console-mgmt-userspasswords)
          - [Create checkpoint](#create-checkpoint)
          - [Restore from checkpoint](#restore-from-checkpoint)
          - [Delete checkpoint](#delete-checkpoint)
          - [Set credentials](#set-credentials)
        - [SSH Mgmt](#ssh-mgmt)
          - [Create checkpoint](#create-checkpoint-1)
          - [Restore from checkpoint](#restore-from-checkpoint-1)
          - [Delete checkpoint](#delete-checkpoint-1)
          - [Set credentials](#set-credentials-1)
    - [SAI API](#sai-api)
    - [Configuration and management](#configuration-and-management)
      - [gNMI](#gnmi)
      - [Image changes](#image-changes)
      - [Manifest (if the feature is an Application Extension)](#manifest-if-the-feature-is-an-application-extension)
      - [CLI/YANG model Enhancements](#cliyang-model-enhancements)
      - [Config DB Enhancements](#config-db-enhancements)
    - [Warmboot and Fastboot Design Impact](#warmboot-and-fastboot-design-impact)
    - [Restrictions/Limitations](#restrictionslimitations)
    - [Testing Requirements/Design](#testing-requirementsdesign)
      - [Unit Test cases](#unit-test-cases)
        - [Authz](#authz-1)
        - [Certz](#certz-1)
        - [Pathz](#pathz-1)
      - [System Test cases](#system-test-cases)
    - [Open/Action items - if any](#openaction-items---if-any)

### Revision

| Rev  | Rev Date   | Author(s)          | Change Description |
|------|------------|--------------------|--------------------|
| v0.1 | 11/10/2023 | Ryan Lucus (Google) | Initial version |
| v0.2 | 12/03/2026 | Wu Miao (Nokia)     | Certz: credential files, serving rotated credentials without restarting gNMI, gnmi container mount |
| v0.3 | 12/17/2026 | Govindaraj Haridass (Nokia) | Certz: custom SSL profiles (AddProfile, DeleteProfile, GetProfileList, Rotate), serving the profile bound by `certificate_id`, certificate upload validation, host install through the `ssl_profile` host module with the `notify_profile_update` entry point for consumers, `ssl-certs` and `certz_profiles` image changes. Builds on the v0.2 serving design. |

### Scope

Add the microservice for supporting gNSI APIs. Add related gNMI telemetry paths.

### Definitions/Abbreviations

- [gNMI](https://github.com/openconfig/reference/blob/master/rpc/gnmi/gnmi-specification.md) - gRPC Network Management Interface
- [gNSI](https://github.com/openconfig/gnsi/tree/main) gRPC Network Security Interface
- PKI - Public Key Infrastructure
- CRL - Certificate Revocation List
- CSR - Certificate Signing Request

### Overview

gRPC Network Security Interface is a set of microservices to provides a management layer for security credentials of multiple types. Each service shares a similiar design of `Rotate()` which takes in the new payload, creates a backup of the current state, and rolls back the state if it isn't finalized.

### Requirements

This feature should implement support for the gNSI APIs.

### Architecture Design

This feature does not change the SONiC Architecture

### High-Level Design

- Is it a built-in SONiC feature or a SONiC Application Extension?
  - built-in SONiC feature
- What are the modules and sub-modules that are modified for this design?
  - gNMI Server
  - Host service module `ssl_profile` (installs custom SSL profiles on the host and has the entry point that tells TLS consumers a profile changed)
  - Image build (the `ssl-certs` group and directory, the `certz_profiles` directory and the gnmi container mounts)
- What are the repositories that would be changed?
  - [sonic-gnmi](https://github.com/sonic-net/sonic-gnmi)
  - [sonic-mgmt-common](https://github.com/sonic-net/sonic-mgmt-common)
  - [sonic-host-services](https://github.com/sonic-net/sonic-host-services)
  - [sonic-buildimage](https://github.com/sonic-net/sonic-buildimage)
- Module/sub-module interfaces and dependencies.
  - Add some flags to the gNMI module that point to default PKI elements.
  - Add flags to point to metadata files for each service
  - Certz calls the host service D-Bus module `org.SONiC.HostService.ssl_profile`, see [Host SSL profile install](#host-ssl-profile-install).
- SWSS and Syncd changes in detail
  - N/A
- DB and Schema changes (APP_DB, ASIC_DB, COUNTERS_DB, LOGLEVEL_DB, CONFIG_DB, STATE_DB)
  - Adds entries to STATE_DB for state and freshness of policies. See [Openconfig Models](https://github.com/openconfig/public/tree/master/release/models/gnsi)
  - Adds `STATE_DB` `SSL_PROFILE|<profile_id>` with the field `installed` (`true` or `false`) for every custom SSL profile, see [Host SSL profile install](#host-ssl-profile-install).
  - Reads `CONFIG_DB` `GNMI|gnmi` field `certificate_id`, see [Selecting the served profile](#selecting-the-served-profile).
- Sequence diagram if required.
 See [Certz.Rotate](#certzrotate)
- Linux dependencies and interface
  - N/A
- Warm reboot requirements/dependencies
  - None
- Fastboot requirements/dependencies
  - None
- Scalability and performance requirements/impact
  - There is a linear requirement for the numbers of profiles and the number of certificate revocation list rotations. The golang version of gRPC requires a complete history of CRL files since the last startup.
- Memory requirements
  - A map containing a few details for each profile.
- Docker dependency
  - The gnmi container needs `/etc/sonic/telemetry` and `/etc/sonic/certz_profiles` read-write, see [Credential files](#credential-files), and access to the host services over D-Bus.
- Build dependency if any
  - [gNSI](https://github.com/openconfig/gnsi/tree/main) gRPC Network Security Interface
- Management interfaces - SNMP, CLI, RestAPI, etc.,
  - [Configuration and management](#configuration-and-management)
- Is this change specific to any platform? Are there dependencies for platforms to implement anything to make this feature work? If yes, explain in detail and inform community in advance.
  - Any Platform
- SAI API requirements, CLI requirements, ConfigDB requirements. Design is covered in following sections.

#### Certz

##### Certz.Rotate

The Certz service definition provides the API to be used for rotating and testing PKI primitives used on network systems. The PKI primitives are grouped by SSL profiles and the service can manage multiple profiles beyond the default.

The Rotate() function is a bidirectional streaming RPC which permits mutating Certificates, Root Certificate Bundles, Certificate Revocation Lists and Authentication Policies of a given profile. In a Rotate() stream it is possible to mutate one or more of the elements, and to send a Finalize message once the in-flight change has been verified to be operational. Failure to send the Finalize message will result in the candidate element being discarded and the original element being used instead.

Certz.Rotate() will permit rotation, and verification of function, of any of the PKI elements. The normal use-case would be to:
- send a PKI element to a network system as a RotateCertificateRequest.
- verify that the services which will use the new certificate bundle continue to operate normally.
- send a FinalizeRequest to finish the rotation process.

The Certz Rotate Flow Diagram
![Rotate Flow Chart](images/gnsi_certz_rotate.png)

##### Profiles

SSL profiles logically group the PKI primitives together and any gRPC Server may be configured to use a given profile. There is a default profile with the `gnxi` id that gNMI/gNOI/gNSI use. If no profile is specified, this is the profile that will be referenced.

There are 3 RPC for profiles:
- Certz.GetProfileList() - Existing profiles on a target can be discovered.
- Certz.AddProfile() - An SSL profile can be added.
- Certz.DeleteProfile() - When a profile is no longer needed it can be removed. Note that the gnxi SSL profile cannot be removed.

On SONiC there are two kinds of profile:

- **The default profile, `gnxi`.** Its credentials are the ones the gNMI server presents unless another profile is bound to it, see [Credential files](#credential-files), [Serving rotated credentials](#serving-rotated-credentials) and [Selecting the served profile](#selecting-the-served-profile).
- **Custom profiles**, any other id. They are managed with the same Rotate flow. Certz keeps their files in the certificate directory like those of `gnxi`, and installs the finalized credentials on the host for the TLS consumers that use the profile id. See [Host SSL profile install](#host-ssl-profile-install). A custom profile is presented by the gNMI server only when it is selected as described in [Selecting the served profile](#selecting-the-served-profile).

A profile id must match `[A-Za-z0-9._-]+` and must not be `.` or `..`.

| RPC | Behavior on SONiC |
|-----|-------------------|
| `AddProfile` | Fails with `InvalidArgument` for an empty id, an id with other characters, `.` or `..`, and with `AlreadyExists` if Certz already has a profile with this id (`gnxi` included). Otherwise it creates the profile's directory `certz_profiles/<id>/` next to the `.lnk` files and records the profile in `grpc-version.json` with nothing active. If the directory or the metadata cannot be written it fails with `Internal` and undoes what it did. It then calls `ssl_profile.add_profile`, which creates `STATE_DB` `SSL_PROFILE|<id>` with `installed=false`. |
| `DeleteProfile` | Fails with `InvalidArgument` for `gnxi` and `NotFound` for an unknown id. Otherwise it removes the profile record, the files of the active and the previous credentials, the profile directory, the persisted copy of the trust bundle and the freshness entries in the database. It then calls `ssl_profile.delete_profile`, which removes the host copy and the `SSL_PROFILE|<id>` key. If the profile is the one bound by `certificate_id`, the binding is cleared. Certz does not check whether a host consumer still refers to the profile. |
| `GetProfileList` | Returns the ids of all profiles Certz knows, `gnxi` included, sorted. |
| `Rotate` | The `ssl_profile_id` of the first request selects the profile, `gnxi` if it is empty. An id Certz does not know fails with `InvalidArgument`. Rotate does not create profiles. |

For a custom profile, Rotate handles the certificate, the trust bundle, the CRL bundle and the authentication policy as for `gnxi`: a candidate is activated, rolled back if the stream ends without FinalizeRotation or a request fails, and the previous version is kept until FinalizeRotation. Only the certificate with its key and the trust bundle are installed on the host.

##### Certificate Signing Request

The server can optionally support generating a Certificate Signing Request. This allows the client to open a Certz.Rotate() stream, request a CSR and then have the Certificate signed externally.

- Certz.CanGenerateCSR()
- Certz.Rotate(GenerateCSRRequest)

##### Credential files

The gNMI server is started with the certificate, key and CA bundle configured for it (`--server_crt`, `--server_key`, `--ca_crt`). On SONiC devices they are configured in CONFIG_DB `GNMI|certs` and normally kept in `/etc/sonic/telemetry`. Certz works on files in the same directory:

| File | Written by | Content |
|------|------------|---------|
| `server_cert.lnk`, `server_key.lnk` | gNMI server at start, Certz on Rotate | Symlinks to the certificate and key in use |
| `ca_cert.lnk` | gNMI server at start, Certz on Rotate | Symlink to the CA bundle in use |
| `<profile>_<version>_<ns>_cert.pem`, `<profile>_<version>_<ns>_key.pem` | Certz on Rotate | A rotated certificate and key |
| `ca_<profile>_<version>_<ns>_bundle.pem` | Certz on Rotate | A rotated trust bundle |
| `certz_profiles/<profile>/cert`, `.../key`, `.../ca` | Certz on Rotate | For a custom profile, symlinks to its certificate, key and trust bundle in use. The rotated files they point to are in the same directory and are named as above. These are the custom profile's counterparts of the `.lnk` files and follow the same rules on Rotate. |
| `grpc-version.json` | Certz at start, on AddProfile, DeleteProfile and FinalizeRotation | The active and previous credentials of each profile, custom profiles included: version, creation time and file paths. Read back when the server starts. A profile whose files are missing is dropped. |

`<ns>` is the time the server received the upload, in nanoseconds. The `.lnk` paths default to the directory of the configured files (`--server_cert_lnk`, `--server_key_lnk`, `--ca_cert_lnk` override them). `grpc-version.json` also defaults to the directory of `--server_crt`; `--grpc_meta` overrides it.

On Rotate, Certz writes the new files and repoints the symlinks while it holds the server's credential lock. If the stream ends without FinalizeRotation, or a request in it fails, the symlinks are pointed back at the previous files. FinalizeRotation records the new version in `grpc-version.json` and removes the previous files.

For a custom profile, Certz also keeps a copy of the trust bundle in `/etc/sonic/certz_profiles/<profile>/ca`. It writes the copy each time it saves a trust bundle for the profile, and removes the directory when the profile is deleted. At start, a directory in `/etc/sonic/certz_profiles/` that has no entry in `grpc-version.json` is turned into a profile again, from the symlinks in `certz_profiles/<profile>/` and from that copy of the trust bundle. If writing the copy fails, it is logged and the Rotate still succeeds.

The gnmi container mounts `/etc/sonic` read-only, and `/etc/sonic/telemetry` and `/etc/sonic/certz_profiles` read-write on top of it, so that Certz can write these files. The rest of `/etc/sonic` stays read-only.

##### Serving rotated credentials

A rotated certificate or trust bundle is used from the next TLS connection, without restarting the gNMI server. This lets a client follow the Certz flow: open a new connection with the new credentials while the Rotate stream is open, and only then send FinalizeRotation.

- The listener's `tls.Config` has a `GetConfigForClient` callback. On every handshake it loads the certificate, key and CA bundle through the symlinks, under the credential lock. The symlinks are those of the profile selected as described in [Selecting the served profile](#selecting-the-served-profile). Every other TLS setting (client authentication policy, minimum version, cipher suites, curves, disabled session tickets) is the one the server was started with.
- Connections that are already open keep the credentials they were set up with.
- The server does not watch the certificate files while it runs. It only watches them while it waits for certificates that are missing at start, and in the fallback below.

At start, the server points the symlinks at the configured files, with one exception: a symlink that points at an existing Certz rotation (a file named as in the table above) is kept, so that a rotation survives a restart of gNMI. A symlink that points at any other file, such as a previously configured certificate, or that is missing or dangling, is moved to the configured file.

If the symlinks cannot be written, for example because the directory is read-only, the configured files are read on every handshake instead. Replacing them then takes effect on the next connection, but Certz rotations are not served, and neither is a profile bound by `certificate_id`. If the credentials cannot be loaded this way at all, the server serves the certificates it loaded at start and restarts the listener when the files change.

##### Selecting the served profile

On every handshake, while the symlinks are in use, the listener presents the profile named by the field `certificate_id` of `CONFIG_DB` `GNMI|gnmi`. If the field is not set, it presents `gnxi`, so a device that never sets it behaves as described above. This HLD does not define how the field is set.

- The profile is chosen once for its certificate, key and CA bundle together, never for each of them separately. This keeps the identity and the CA that verifies clients from coming from different profiles.
- The bound profile is used only if its certificate and key load and, when a CA bundle is configured for the server, its CA bundle loads too. Otherwise the server logs it and presents `gnxi`. A wrong id or a half-rotated profile therefore cannot lock operators out of the device.
- Only the choice is cached, for 2 seconds. The cached values are the profile's symlinks, which every new connection still follows, so a Certz rotation of the bound profile is served from the next connection, and a change of `certificate_id` within a few seconds.
- If CONFIG_DB cannot be read, the last choice is kept, and checked again. If it was never made, `gnxi` is presented.
- DeleteProfile on the bound profile clears `certificate_id`, so the server returns to `gnxi` instead of pointing at files that are gone.

##### Certificate upload validation

For every profile, a Rotate that uploads a certificate:

- takes the certificate and the key from the `raw_certificate` and `raw_private_key` fields of gnsi v1.9, and from the deprecated `certificate` and `private_key` fields only if the raw fields are empty (the trust bundle is read the same way);
- accepts only X.509 certificates in PEM encoding;
- uses the key generated by the last GenerateCSR for the profile if the upload has no key;
- rejects with `InvalidArgument`, before anything is written, a leaf certificate that does not match the key, and a certificate in the chain that is not signed by its parent. An activated certificate is presented to new connections at once, so a bad one would break all of them until it is fixed on the console.

GenerateCSR leaves out the subject attributes the request does not set. An empty attribute, such as a country that is not two letters, makes the CSR invalid X.509 and CAs reject it.

##### Host SSL profile install

Certz keeps the files of a custom profile with mode 0600 in the certificate directory, where only the gNMI server reads them. TLS consumers on the host, such as rsyslog, run as unprivileged users and look for the profile's PEM files in one directory per profile id:

```
/etc/sonic/ssl-certs/<profile_id>/
    cert.pem
    key.pem
    ca-bundle.pem
```

The gnmi container mounts `/etc/sonic` read-only, so Certz does not write there. It asks the host service module `ssl_profile` (`host_modules/ssl_profile.py` in `sonic-host-services`, registered in `sonic-host-server`) to copy the files. The module is also the place where consumers are notified.

| D-Bus method (`org.SONiC.HostService.ssl_profile.`) | Behavior |
|---|---|
| `add_profile(profile_id)` | Creates `STATE_DB` `SSL_PROFILE|<profile_id>` with `installed=false`. |
| `install_profile(profile_id, cert_src, key_src, ca_src)` | Copies the given files to `cert.pem`, `key.pem` and `ca-bundle.pem` in the profile's directory. An empty source is skipped, and at least one is required. Each source must exist and, after resolving symlinks, be a file below `certz_profiles/<profile_id>/` in `/etc/sonic/telemetry/`, `/etc/sonic/certz_profiles/` or `/keys/`, so a profile cannot install another profile's files or arbitrary files. Each file is copied to a temporary name and renamed over the target. Sets `installed=true`, then notifies the consumers. |
| `delete_profile(profile_id)` | Removes the profile's directory, deletes `SSL_PROFILE|<profile_id>` and notifies the consumers. It succeeds if the directory is already gone. |
| `create_checkpoint(profile_id)` | Saves the host files of the profile, if any, in `/tmp/ssl_profile_checkpoint/<profile_id>/`, replacing an earlier checkpoint. |
| `restore_checkpoint(profile_id)` | Puts the saved files back. If the checkpoint was empty, which is the case for the first Rotate of a profile, the profile's directory is removed. Sets `installed` to whether all three files exist, then notifies the consumers. The checkpoint stays. |
| `delete_checkpoint(profile_id)` | Removes the checkpoint. |
| `notify_profile_update(profile_id)` | Notifies the consumers that the PEM files of the profile were installed, replaced or removed. It does not touch any file or `STATE_DB` entry. |

Every method returns `(0, message)` on success and `(1, error)` on failure. The profile id is validated with the rule given in [Profiles](#profiles), and `gnxi` is rejected because it is the gNMI server's identity and not a host profile.

The directory is created with mode `0750` and the files with mode `0640`, owner `root` and group `ssl-certs`, so users in that group can read them. If the group does not exist, or the owner cannot be changed, the modes become `0755` and `0644` instead so the consumers can still read the files. The image creates the group and the parent directory, see [Image changes](#image-changes).

**Notifying consumers.** `notify_profile_update` is the entry point that tells host consumers a profile changed. After `install_profile`, `delete_profile` and `restore_checkpoint`, the module also calls the same hook, `_notify_consumers(profile_id)`, itself. `add_profile`, `create_checkpoint` and `delete_checkpoint` do not call it. A failed install or checkpoint call does not notify.

The hook is a stub: it has no consumer and only logs at debug level. A consumer (syslog, RADIUS, OpenSSH and so on) adds its own check and reload to `_notify_consumers()`: look up whether the profile id is bound in CONFIG_DB, and if so restart the service that renders its configuration. A consumer's change therefore stays in `sonic-host-services` and needs no change in Certz. The `notify_profile_update` entry point lets another host component, or an operator with `busctl`, trigger the same reload.

Certz in `sonic-gnmi` does not call `notify_profile_update`. The D-Bus calls it makes (`add_profile`, `install_profile`, `delete_profile` and the three checkpoint methods) already notify consumers on the host when the files change.

**How Certz uses it.**

1. AddProfile calls `add_profile`.
2. The first request of a Rotate stream for a custom profile calls `create_checkpoint`.
3. Activating a candidate changes only Certz's own files and the symlinks. The host copy does not change, so host consumers never see material that was not finalized.
4. FinalizeRotation calls `install_profile` with the active certificate, key and trust bundle, and then `delete_checkpoint`.
5. If the stream ends without FinalizeRotation, or a request fails, the symlinks go back to the previous files, and Certz calls `restore_checkpoint` and `delete_checkpoint`.
6. DeleteProfile calls `delete_profile`.

A failed D-Bus call is logged and does not change the result of the RPC. Certz has already stored the profile, and a consumer can read the host copy the next time it is rendered, for example when it restarts. The gNMI server never calls the module for `gnxi`.

```mermaid
sequenceDiagram
    participant C as gNSI client
    participant Z as Certz (gnmi container)
    participant H as ssl_profile (host service)
    participant D as ssl-certs profile directory
    participant S as Consumer (added in _notify_consumers)
    C->>Z: Rotate(ssl_profile_id=ID, certificate)
    Z->>H: create_checkpoint(ID)
    H->>D: save the current files
    Z->>Z: write the files, repoint cert, key, ca links
    alt FinalizeRotation
        C->>Z: FinalizeRotation
        Z->>H: install_profile(ID, cert, key, ca)
        H->>D: copy the files, mode 0640, group ssl-certs
        H->>S: _notify_consumers(ID)
        Z->>H: delete_checkpoint(ID)
    else stream ends or request fails
        Z->>Z: repoint the links to the previous files
        Z->>H: restore_checkpoint(ID)
        H->>D: put the saved files back
        H->>S: _notify_consumers(ID)
        Z->>H: delete_checkpoint(ID)
    end
```

#### Authz
Authz is policy based authorization for gRPC access. The policy is enforced by the gRPC server by registering a file watcher with a gRPC Interceptor in the options. The policy is managed by the gNSI Authz service running in the gNMI server. \

The policy to be enforced is defined in the form of a JSON string whose schema can be found [here](https://github.com/grpc/proposal/blob/master/A43-grpc-authorization-api.md).

- Authz.Rotate()
  - upload a new policy - same flow as Certz diagram
- Authz.Probe()
  - test the current policy

#### Pathz

Pathz is policy based authorization for gNMI access that is tunable for read/write at any level in the tree. The policy must be enforced by the gnmi server. A policy processor will be added as a new library to authorize gnmi requests. A call to the policy processor will be placed at the start of any gNMI request.

- Pathz.Rotate()
  - upload a new policy - same flow as Certz diagram
- Pathz.Probe()
  - test the current policy

#### Credentialz

Credentialz is for managing SSH and Console access. Changes are made through dbus calls to appropiate host service modules. The expected calls and behavior of the host service modules are defined in the next sections.

- Credentialz.RotateAccountCredentials()
  - Modify users' keys, passwords, and certificates
- Credentialz.RotateHostParameters()
  - Modify host's keys and certificates

##### Console Mgmt (users/passwords)
This describes the API and expected behavior of a host service module to be named console_mgmt. This handles the backend tasks needed for Credentialz.

The APIs may be called in any logical order (Create must be called before Restore or Delete).
###### Create checkpoint
When the console_mgmt.create_checkpoint message is received the back-end will make a copy of all password-related files. This copy will be used to restore the state of the system account credential configuration to the state it was when this message was received.
Files to be copied:
- /etc/passwd
- /etc/shadow

There will be only one transaction in progress, so only one copy is needed.
###### Restore from checkpoint
When the system account credential mutation session finishes without the Finalize message the state of the system account credential configuration has to be reverted to the state it was before the session started. To perform this action the front-end will send the console_mgmt.restore_checkpoint message to the backend that will overwrite all password-related files with the copy that was made when handling the console_mgmt.create_checkpoint message.
Files to be restored: \
- /etc/passwd
- /etc/shadow

After the files are restored the checkpoint should be destroyed. \

###### Delete checkpoint
The final step of a system account credential mutation transaction is to delete the checkpoint that has been created at the beginning of the transaction. This operation is requested by sending the console_mgmt.delete_checkpoint message.
###### Set credentials
Changes of the system account credentials are requested by sending the console_mgmt.set message.
That differs from the other DBUS calls as it has a parameter - a string that contains a JSON-encoded structure that provides all details about the requested change.

```json
{
 "ConsolePasswords": [
   { "name": "alice", "password" : "password-alice" },
   { "name": "bob", "password" : "password-bob" }
 ]
}
```

When this type of message is received the back-end will replace the content of /etc/passwd and /etc/shadow files.

##### SSH Mgmt
This describes the API and expected behavior of a host service module to be named ssh_mgmt. This handles the backend tasks needed for Credentialz.
###### Create checkpoint
When ssh_mgmt.create_checkpoint message is received the backend will make a copy of all SSH-related files. This copy will be used to restore the state of the SSH configuration to the state it was when this message was received.
Files to be copied:
- /etc/sshd/sshd_config
- /etc/sshd/ssh_ca_pub_key
- /etc/sshd/ssh_host_*_cert.pub
- /etc/sshd/ssh_host_openssh_*_key
- /home/*/.ssh/authorized_keys
- /home/*/.ssh/authorized_users
- /root/.ssh/authorized_keys
- /root/.ssh/authorized_users

There will be only one transaction in progress, so only one copy is needed.
###### Restore from checkpoint
When the SSH credentials mutation session finishes without the Finalize message the state of the SSH has to be reverted to the state it was before the session started. To perform this action the Front End will send the ssh_mgmt.restore_checkpoint message to the backend that will overwrite all SSH-related files with the copy that was made when handling the ssh_mgmt.create_checkpoint message.
Files to be restored:
- /etc/sshd/sshd_config
- /etc/sshd/ssh_ca_pub_key
- /etc/sshd/ssh_host_*_cert.pub
- /etc/sshd/ssh_host_openssh_*_key
- /home/*/.ssh/authorized_keys
- /home/*/.ssh/authorized_users
- /root/.ssh/authorized_keys
- /root/.ssh/authorized_users

After the files are restored the checkpoint should be destroyed.

###### Delete checkpoint
The final step of a SSH credential mutation transaction is to delete the checkpoint that has been created at the beginning of the transaction. This operation is requested by sending the ssh_mgmt.delete_checkpoint message.

###### Set credentials
Changes of the SSH credentials are requested by sending the ssh_mgmt.set message.
That differs from the other DBUS calls as it has a parameter - a string that contains a JSON-encoded structure that provides all details about the requested change.

The structure is used to represent all types of requests and the details are shown below.
Set authorized keys
```json
{ "SshAccountKeys":
  [
    { "account": "root",
      "keys": [
        { "key" : "Authorized-key #1",
          "options": [
            { "name": "from",
              "value" : "*.sales.example.net,!pc.sales.example.net"
            }
          ]
        },
        { "key" : "Authorized-key #2",
          "options": [
          ]
        }
      ]
    }
  ]
}
```

When this type of message is received the back-end will replace the content of `/home/<account>/.ssh/authorized_keys` file and restart the sshd daemon.
Set authorized users
```json
{ "SshAccountUsers":
  [
    { "account": "root",
      "users": [
        { "name" : "alice",
          "options": [
            { "name": "from",
              "value" : "*.sales.example.net,!pc.sales.example.net"
            }
          ]
        },
        { "name" : "bob", "options": [] }
      ]
    }
  ]
}
```

When this type of message is received the back-end will replace the content of `/home/<account>/.ssh/authorized_users` file and restart the sshd daemon.
Set CA public key
```json
{ "SshCaPublicKey": [ "TEST-CERT #1", "TEST-CERT #2" ] }
```

When this type of message is received the back-end will replace the content of `/etc/sshd/ssh_ca_pub_key` file and restart the sshd daemon.

### SAI API

No change in SAI API.

### Configuration and management

#### gNMI

New flags for gnmi server:
- EnableAuthzPolicy     bool   // Enable authz policy.
- AuthzPolicyFile string // Path to JSON file with authz policies.
- EnablePathzPolicy     bool   // Enable gNMI pathz policy.
- PathzPolicyFile string // Path to gNMI pathz policy file.
- CertCRLConfig        string // Path to the CRL directory. Disable if empty.
- SshCredMetaFile      string // Path to JSON file with SSH server credential metadata.
- ConsoleCredMetaFile  string // Path to JSON file with console credential metadata.
- CredEntitiesMetaFile string // Path to JSON file with gRPC credential metadata.
- AuthzMetaFile        string // Path to JSON file with authz metadata.
- PathzMetaFile        string // Path to JSON file with pathz metadata.

The `--grpc_meta` flag sets the Certz metadata file. If it is left at its default (`/keys/grpc-version.json`) and `--server_crt` is set, the file is `grpc-version.json` in the directory of `--server_crt`; see [Credential files](#credential-files).

Custom SSL profiles add no flag. The host directory `/etc/sonic/ssl-certs` is a constant of the `ssl_profile` host module.

#### Image changes

- `build_debian.sh` creates the directory `/etc/sonic/ssl-certs` and the group `ssl-certs`, and sets the directory to `root:ssl-certs` with mode `0750`. It does not add any user to the group: a TLS consumer adds its own user, for example the Remote Syslog over TLS feature adds `syslog`, so that the consumer's daemon can read the keys.
- `build_debian.sh` creates the directory `/etc/sonic/certz_profiles`, where Certz keeps the copy of the trust bundle of each custom profile.
- `sonic-host-server` registers the `ssl_profile` module.
- The gnmi container mounts `/etc/sonic` read-only, `/etc/sonic/telemetry` read-write on top of it, and `/etc/sonic/certz_profiles` read-write on top of it as well (`rules/docker-gnmi.mk`). The first is needed for every Rotate, the second for the trust bundle copies of custom profiles.

#### Manifest (if the feature is an Application Extension)

Not an app extension.

#### CLI/YANG model Enhancements

Adds YANG model paths as defined here in: \
  [gnsi-certz.yang](https://github.com/openconfig/public/blob/master/release/models/gnsi/openconfig-gnsi-certz.yang) \
  [gnsi-credentialz.yang](https://github.com/openconfig/public/blob/master/release/models/gnsi/openconfig-gnsi-credentialz.yang) \
  [gnsi-pathz.yang](https://github.com/openconfig/public/blob/master/release/models/gnsi/openconfig-gnsi-pathz.yang) \
  [gnsi-authz.yang](https://github.com/openconfig/public/blob/master/release/models/gnsi/openconfig-gnsi-authz.yang)

#### Config DB Enhancements

None by Certz. The gNMI server reads the optional field `certificate_id` of `GNMI|gnmi`, see [Selecting the served profile](#selecting-the-served-profile). The schema of that field and the way it is set are not part of this HLD.

### Warmboot and Fastboot Design Impact

No effect on warm/fast boot

### Restrictions/Limitations

- Certz: custom profiles are installed on the host only at FinalizeRotation. Until then, host consumers use the previous host copy, so a candidate certificate of a custom profile cannot be tested through a host consumer before it is finalized.
- Certz: `_notify_consumers()` in the `ssl_profile` module has no consumer. Until a consumer adds its reload there, a host service has to pick up a changed profile by itself, for example when it restarts.
- Certz: Certz does not know which host consumers use a custom profile. DeleteProfile succeeds even if a consumer, such as a `SYSLOG_SERVER` row, still refers to the profile, and the consumer reports the material as missing.
- Certz: the authentication policy entity of a custom profile is written to the same policy file as that of `gnxi` (the federation policy file of the server configuration), not to a file of the profile.
- Certz: a rotation applies to new connections only. Open connections, including the Rotate stream, keep the credentials they were set up with.
- Certz: if the certificate directory is not writable, Rotate fails, and the server reads the configured files on every handshake, ignoring `certificate_id`; see [Serving rotated credentials](#serving-rotated-credentials).
- Certz: certificate revocation is checked when the client certificate is authenticated (`--enable_crl`), not in the TLS handshake. Serving rotated credentials does not change it.

### Testing Requirements/Design

#### Unit Test cases

##### Authz
- Rotate - Open and Close
- Rotate - Send Empty Request
- Rotate - Send Incomplete Upload Request
- Rotate - Send Invalid Policy Request
- Rotate - Rollback policy
- Rotate - Finalize Valid Policy
- Rotate - Force Overwrite
- Rotate - Reject Concurrent Requests
- Probe - Successful Request
- Probe - Reject Request

##### Certz
- Rotate - Open and Close
- Rotate - Send Empty Request
- Rotate - Send Incomplete Upload Request
- Rotate - Send Invalid Certificate/TB/CRL/AuthPol
- Rotate - Send Valid Certificate/TB/CRL/AuthPol
- Rotate - Rollback Certificate/TB/CRL/AuthPol
- Rotate - Finalize Certificate/TB/CRL/AuthPol
- Rotate - Rollback non-default profile Certificate/TB/CRL/AuthPol
- Rotate - Finalize non-default profile Certificate/TB/CRL/AuthPol
- Rotate - Force Overwrite
- Rotate - Reject Concurrent Requests
- Rotate - Generate CSR Request
- Profile - Add a profile, and reject adding it again
- Profile - Add rejects an empty id and an id with an invalid character
- Profile - Add removes the profile again if its metadata cannot be saved
- Profile - Delete a profile
- Profile - Delete rejects `gnxi`, an unknown id and an empty id
- Profile - GetProfileList lists the added profiles
- Profile - the links and files of a custom profile are separate from those of `gnxi`
- Profile - Rotate of a custom profile does not change the `gnxi` links
- Upload - `raw_certificate` and `raw_private_key` are used, and the deprecated fields are used if they are empty
- Upload - a certificate that does not match the key, and a chain whose certificate is not signed by its parent, are rejected with `InvalidArgument`
- Upload - GenerateCSR omits the subject attributes that are not set
- Serving - a TLS handshake before and after a rotation gets the old and then the new certificate
- Serving - a rotated certificate and trust bundle are used for new connections
- Serving - a rotation is kept across a restart
- Serving - a symlink to a previously configured certificate is moved to the configured one
- Serving - the configured files are read when the symlinks cannot be written
- Serving - an invalid certificate or CA bundle is reported at start
- Serving - which symlink targets count as a Certz rotation
- Flags - the Certz metadata file defaults to the directory of `--server_crt`

##### sonic_service_client
- `AddSslProfile`, `InstallSslProfile`, `DeleteSslProfile` and `SslProfileCheckpoint` call the matching `org.SONiC.HostService.ssl_profile` method with the profile id and the paths

##### ssl_profile host module
- add_profile creates `SSL_PROFILE|<id>` with `installed=false`, and rejects `gnxi`
- install_profile copies the files with mode `0640`, sets `installed=true`, and installs a CA-only profile
- install_profile rejects an empty id, `gnxi`, a source outside the allowed paths, a source of another profile, a missing source and no sources
- Two profiles are kept apart
- create_checkpoint and restore_checkpoint round-trip; an empty checkpoint removes the profile's directory; a missing checkpoint is an error; a new checkpoint replaces the old one; checkpoints are per profile
- delete_checkpoint of a missing checkpoint is an error
- delete_profile removes the directory and `SSL_PROFILE|<id>`, and succeeds if the profile is already gone
- install_profile, delete_profile and restore_checkpoint call `_notify_consumers()`; create_checkpoint, delete_checkpoint and a failed install do not
- notify_profile_update calls `_notify_consumers()` and returns `(0, message)`, without touching any file or `STATE_DB` entry
- notify_profile_update rejects an empty id, `.`, `..`, an invalid character and `gnxi` with `(1, error)`
- `_notify_consumers()` as shipped does not raise
- the module is registered in `sonic-host-server`

##### Pathz
- Rotate - Open and Close
- Rotate - Send Empty Request
- Rotate - Send Incomplete Upload Request
- Rotate - Send Invalid Policy Request
- Rotate - Rollback policy
- Rotate - Finalize Valid Policy
- Rotate - Force Overwrite
- Rotate - Reject Concurrent Requests

#### System Test cases

##### Certz custom profiles
- AddProfile, Rotate of the profile with FinalizeRotation: `/etc/sonic/ssl-certs/<id>/` has `cert.pem`, `key.pem` and `ca-bundle.pem`, group `ssl-certs`, mode `0640`, and `SSL_PROFILE|<id>` has `installed=true`.
- Rotate without FinalizeRotation: the host files and `installed` are as before.
- DeleteProfile removes the host directory, `SSL_PROFILE|<id>` and the directory `/etc/sonic/certz_profiles/<id>/`.
- A trust bundle rotated for a custom profile is copied to `/etc/sonic/certz_profiles/<id>/ca` from inside the gnmi container. After the entry of the profile is removed from `grpc-version.json` and gNMI is restarted, the profile is listed again by GetProfileList.
- `busctl call org.SONiC.HostService.ssl_profile /org/SONiC/HostService/ssl_profile org.SONiC.HostService.ssl_profile notify_profile_update s <id>` returns `(0, ...)` for a custom profile id and `(1, ...)` for `gnxi`.
- Setting `GNMI|gnmi` `certificate_id` to a profile with a certificate, key and CA makes new gNMI connections get that certificate. With a name that has no credentials they keep getting `gnxi`. Deleting the bound profile removes `certificate_id`.
- The image has the group `ssl-certs`, `/etc/sonic/ssl-certs` with owner `root:ssl-certs` and mode `0750`, and the directory `/etc/sonic/certz_profiles`.

### Open/Action items - if any
