# gNOI HLD for OS APIs #

# High Level Design Document

#### Rev 0.2

## Table of Contents
- [Table of Contents](#table-of-contents)
- [Revision](#revision)
- [Scope](#scope)
- [Definition/Abbreviation](#definitionabbreviation)
- [Overview](#overview)
- [Requirements](#2-requirements)
- [Architecture Design](#3-architecture-design)
- [High Level Design](#4-high-level-design)
- [SAI API](#sai-api)
- [Warmboot and Fastboot Design Impact](#warmboot-and-fastboot-design-impact)
- [Restrictions/Limitations](#restrictionslimitations)
- [Testing Requirements/Design](#testing-requirementsdesign)
- [Open/Action items - if any](#openaction-items---if-any)
- [References](#references)

### Revision

| Rev  | Rev Date   | Author(s)          | Change Description |
|------|------------|--------------------|--------------------|
| v0.1 | 01/07/2025 | Neha Das (Google)   | Initial version |
| v0.2 | 12/03/2026 | Wu Miao (Nokia)     | Install and Activate design: image staging, size limits, install checks and errors, default image and reboot on Activate; D-Bus endpoints as implemented |

## Scope

This document describes the high level design of adding the capability to support gNOI APIs for OS services in the gNMI server. 
It provides the definition as well as the front end and back end implementation for the gNOI services needed in the SONIC framework. The details of the underlying gNMI server design are captured [here](https://github.com/sonic-net/SONiC/blob/master/doc/mgmt/gnmi/SONiC_GNMI_Server_Interface_Design.md) and the host service DBUS communication is captured in a separate [HLD](https://github.com/sonic-net/SONiC/blob/master/doc/mgmt/Docker%20to%20Host%20communication.md).

The gNOI OS RPCs covered in this doc include: Activate, Install, Verify

## Definitions/Abbreviations

- [gNOI](https://github.com/openconfig/gnoi) : gRPC Network Operations Interface
- API : Application Programming Interface
- SONiC: Software for Open Networking in the Cloud
- UMF : Unified Management Framework
- SAI: Switch Abstraction Interface
- FE: Frontend
- BE: Backend

## Overview

gNOI defines a set of gRPC-based microservices for executing operational commands on network devices as an alternative to using CLI commands for the same. 
These RPC services are supported through OpenConfig and are defined through protobuf in [OpenConfig](https://github.com/openconfig/gnoi)
The target device will listen on a specific TCP port(s) to expose the collection of gNOI services. The standard port for gNOI is 9339, which is the same as the gNMI server.

## Requirements

Any client should be able to connect to these gNOI services at the IP of the target device and the port of the service, provided they have the necessary authentication and authorization privileges. 

## Architecture Design

This feature does not change the SONiC Architecture but leverages the existing gNMI server interface design. gNOI requests made by clients are verified and serviced by the gNMI UMF server after which they are sent to the corresponding Backend entity to process through DBUS communication to the host service. The details of the Docker to Host communication through DBUS are added [here](https://github.com/sonic-net/SONiC/blob/master/doc/mgmt/Docker%20to%20Host%20communication.md)

![gnoi_dbus](https://github.com/user-attachments/assets/2b33a978-36b7-439f-810f-65339d0355f7)

In the above picture “SONiC Host Service” and “DBUS” are entities executing directly on the host (as opposed to within a container). DBUS is a system daemon facilitating IPC between processes and is used for communication between containers and the SONiC Host Service. SONiC Host Service is a host process fulfilling container requests that require host access. The host service is python based and has a module plugin style architecture. The Redis database is used as an IPC mechanism between containers.

## High-Level Design


### gNOI OS

The [OS](https://github.com/openconfig/gnoi/blob/main/os/os.proto) proto is designed for switch software installation and defines APIs for OS services and provides an interface for OS installation on a Target.

```
// The OS service provides an interface for OS installation on a Target. The
// Client progresses through 3 RPCs:
//   1) Installation - provide the Target with the OS package.
//   2) Activation - activate an installed OS package.
//   3) Verification - verify that the Activation was successful.
//
...
service OS {
  // Install transfers an OS package into the Target. No concurrent Install RPCs
  // MUST be allowed to the same Target.
  ...
  rpc Install(stream InstallRequest) returns (stream InstallResponse);

  // Activate sets the requested OS version as the version which is used at the
  // next reboot, and reboots the Target if the 'no_reboot' flag is not set.
  // When booting the requested OS version fails, the Target recovers by
  // booting the previously running OS package.
  rpc Activate(ActivateRequest) returns (ActivateResponse);

  // Verify checks the running OS version. During reboot, gRPC client returns
  // the gRPC status code UNAVAILABLE while the Target is unreachable, which
  // should be retried by the client until successful. After the Target becomes
  // reachable, it should report all ready or error states normally through
  // VerifyResponse.
  //
  // On a dual Supervisor system, if the Standby Supervisor is rebooting, it
  // should be reported in the VerifyResponse via verify_standby as
  // StandbyState UNAVAILABLE.
  rpc Verify(VerifyRequest) returns (VerifyResponse);
}
```

#### gNOI OS Sequence Flow

![gnoi_install](https://github.com/user-attachments/assets/6f3c40b1-c0bc-4ea9-a991-8d0deea05a53)

The flow below covers a system with a standby supervisor. On a single-supervisor system only the steps for the primary supervisor apply; `standby_supervisor` is not handled yet, see [Restrictions/Limitations](#restrictionslimitations).

Step 1: OS Install on the primary and secondary controller cards.

	Install and activate a new software version on primary supervisor.
 
	a) Issue gnoi.os.Install RPC to the chassis with InstallRequest.TransferRequest message. The message should set the version to the desired new version image, and standby_supervisor to FALSE.
		* Wait for the switch to respond with InstallResponse. Expect it to return TransferReady.

	b) Transfer the content by issuing gnoi.os.Install rpc with InstallRequest.transfer_content message. 
  		* Expect it to return InstallResponse with a TransferProgress status asynchronously at certain intervals.

	c) End the transfer of software by issuing gnoi.os.Install rpc with InstallRequest.TransferEnd message. 
 		* Expect the switch to return InstallResponse with a Validated message. The version in the message should be set to the one which was transferred above.

	d) Activate the software by issuing gnoi.os.Activate rpc. 
 		* Set the version field of the ActivateRequest message to be the same as the version specified in the TransferRequest message above.
  		* Set the no_reboot flag to true.
  		* Set the standby_supervisor to FALSE.

Step 2: Install and activate the same new software version on standby supervisor:

	a) Repeat the above process of TransferRequest. This time set the standby_supervisor to TRUE.
		* Expect the switch to return a InstallResponse with a SyncProgress message. The switch should sync the software image from primary SUP to standby.
		* Expect the sync to return a value of 100 for percentage_transferred field.
		* At the end, expect the switch to return InstallResponse with a Validated message. The version in the message should be set to the one which was transferred above.

Step 3: Activate the software by issuing gnoi.os.Activate rpc as in the case of primary supervisor.

	a) Set the version field of the ActivateRequest message to be the same as the version specified in the TransferRequest message above.
 
	b) Set the no_reboot flag to true. This is done to first set the standby_supervisor to TRUE and then rebooting the switch through gNOI System Reboot.
 
	c) Set the standby_supervisor to TRUE this time.

Step 4: Reboot the switch.

	a) Issue gnoi.system.Reboot

Step 5: Verify that the supervisor image has moved to the new image.

	a) Verify that the supervisor has a valid image by issuing gnoi.os.Verify rpc.
		* Expect a VerifyResponse with the version field set to the version specified in messages above eventually.
		* Verify the standby supervisor version.
		* Expect that the VerifyResponse.verify_standby has the same version in messages above.

##### Configuration push verification post OS update.

Push a test configuration  using gNMI.Set() RPC with Set Replace operation.

- If the configuration push is successful, make a gNMI.Get() RPC call and compare the configuration received with the originally pushed configuration and check if the configuration is a match. 

- Test is a failure if either the gNMI.Get() operation fails or the configuration do not match with the one that was pushed.

#### DBUS Endpoints

There is an existing interface to sonic-installer https://github.com/sonic-net/sonic-host-services/blob/master/host_modules/image_service.py which can be used to consolidate all OS operations in one place. The front end calls the host service module `image_service` over D-Bus with the sonic-gnmi D-Bus client (`sonic_service_client`), which returns any error and the response body.

The RPCs use these host endpoints:

| RPC | Host endpoint | Request | Timeout |
|-----|---------------|---------|---------|
| Install | `image_service.gnoi_install_os` | The `InstallRequest` (`TransferRequest` or `TransferEnd`) as protojson. The reply is an `InstallResponse` as protojson. | 900 s, because `TransferEnd` waits for `sonic-installer install` |
| Activate | `image_service.set_default` | The version to activate | 60 s |
| Verify | none: `sonic-installer list` is run on the host through `nsenter` (`pkg/gnoi/os` in sonic-gnmi) | | |

#### OS.Install

The front end in the gnmi container drives the stream; the image bytes never go over D-Bus.

1. **TransferRequest.** The front end checks that a version is set, then calls `gnoi_install_os` with the request.
   - The version names the staged file, so the back end rejects a version that is not a plain file name (it contains `/` or is `.` or `..`) with `PARSE_FAIL`.
   - If the version is already installed (`sonic-installer list`), the back end answers `Validated` and the RPC ends: gNOI says the client then sends nothing more.
   - Otherwise the back end remembers the version and answers `TransferReady`. If `package_size` is set and the image would leave less than 1 GiB free in the staging directory, the front end answers `InstallError` `TOO_LARGE` instead.
2. **TransferContent.** The front end appends each chunk to `<img_dir>/<version>` and answers `TransferProgress` with the total bytes received so far in this RPC. A retried transfer counts from zero again.
   - A chunk beyond `package_size`, or one that would leave less than 1 GiB free, is answered with `TOO_LARGE`.
   - On any error, or if the stream ends before `TransferEnd`, the partial image is removed.
3. **TransferEnd.** The front end calls `gnoi_install_os` with `TransferEnd`. The back end checks the staged image, installs it with `sonic-installer install -y`, removes the staged file and answers `Validated` with the version the image holds (`sonic-installer binary-version`). That can differ from the requested version, which a client can check.

The gnmi container writes the image to `--img_dir /mnt/host/var/tmp`, the container side of the existing `/var/tmp:/mnt/host/var/tmp` mount, and the host's `image_service` reads it from `/var/tmp/<version>`. `/var/tmp` is on the partition that holds the installed images, which is why every transfer leaves 1 GiB free.

The back end checks the image before installing it, and maps `sonic-installer` failures to an `InstallError` type. Each error carries the tool's message as its detail:

| Condition | InstallError type |
|-----------|-------------------|
| The image version cannot be read (not a SONiC image) | `PARSE_FAIL` |
| The image is the running version | `INSTALL_RUN_PACKAGE` |
| The image's `installer/platforms_asic` list does not name this platform | `INCOMPATIBLE` |
| `sonic-installer`: different platform ASIC type, or different type than the running image | `INCOMPATIBLE` |
| `sonic-installer`: insufficient free disk space | `TOO_LARGE` |
| `sonic-installer`: checksum or signature verification failed | `INTEGRITY_FAIL` |
| Any other failure | `UNSPECIFIED` |

All handled outcomes, errors included, are returned with return code 0 and an `InstallResponse` body, because the front end only decodes the body when the return code is 0.

After it sends an `InstallError`, the front end ends the RPC with gRPC status `ABORTED`.

Only one Install runs at a time. A second Install is answered with `INSTALL_IN_PROGRESS`.

#### OS.Activate

1. The front end calls `image_service.set_default`, which runs `sonic-installer set-default <version>`. The activated image is used for every later boot, as `System.SetPackage` does when `activate` is set. A version that is not installed is answered with `ActivateError` `NON_EXISTENT_VERSION`; other failures with `UNSPECIFIED`.
2. If `no_reboot` is false, the front end then issues a COLD `System.Reboot` through the reboot back end, as gNOI requires. There is no reboot when the requested version is already running (gNOI answers with `ActivateOK` alone); if the running version cannot be read, the switch is rebooted. If the reboot request fails, the response is an `ActivateError` `UNSPECIFIED` saying that the image was activated but the reboot failed.

With `no_reboot` set, as in the sequence flow above, the client reboots the switch with `System.Reboot`.

### SAI API

No change in SAI API.


### Warmboot and Fastboot Design Impact

No effect on warm/fast boot

### Restrictions/Limitations

- `standby_supervisor` is not handled. Install and Activate act on the supervisor that serves the RPC.
- Install stages the whole image in `/var/tmp` before installing it, so the partition needs the image size plus 1 GiB free.
- The `Validated` version after `TransferEnd` is the version the image holds. Install does not reject an image whose version differs from the requested one.

### Testing Requirements/Design

In this section, we discuss both manual and automated testing strategies.

#### Manual Tests

- CLI
    - The gNMI server has a [gnoi_client](https://github.com/sonic-net/sonic-gnmi/tree/master/gnoi_client) CLI tool which can be used to invoke service RPCs on the switch. This would include adding support for both JSON and proto formats of requests.

#### Automated Tests

- Unit Tests
For gNOI logic implementation in UMF, we will use the existing unit test and component test infrastructure for testing by adding unit tests for individual API per supported gNOI service.
    - TestOSInstallSucceeds
    - TestOSInstallFailsIfTransferRequestIsMissingVersion
    - TestOSInstallFailsForConcurrentOperations
    - TestOSInstallFailsIfWrongMessageIsSent
    - TestOSInstallAbortedImmediately
    - TestOSInstallFailsIfImageExistsWhenTransferBegins
    - TestOSInstallFailsIfStreamClosesInTheMiddleOfTransfer
    - TestOSInstallFailsIfWrongMsgIsSentInTheMiddleOfTransfer
    - TestOSActivateSucceeds
    - TestOSActivateFailsWrongVersion
    - TestOSVerifySucceeds
    - TestOSVerifyFailsWrongVersion
    - TestInstall_AlreadyInstalledVersion
    - TestInstall_PackageSize: larger than the free space, eating into the reserve, fits, content beyond `package_size`
    - TestProcessTransferContent_KeepsReserveFree
    - TestInstall_RetryCountsFromZero
    - OSActivateReboots, OSActivateRunningImage, OSActivateRebootFails
- Host service unit tests (`tests/host_modules/image_service_test.py` in sonic-host-services)
    - gnoi_install_os TransferRequest: ready, already installed, `sonic-installer list` failure, missing or unsafe version
    - gnoi_install_os TransferEnd: success, install failure, rejected before install, missing staged image, no prior TransferRequest
    - Image checks: running version, platform list, images with and without `installer/platforms_asic`
    - set_default: success, image does not exist, other failure

- End-to-End Tests
These tests would invoke gNOI requests from the client to verify expected behaviour for gNOI services and are implemented on the Ondatra and Thinkit testing infrastructure.
    - Run an end-to-end workflow with the OS Sequence flow as detailed above with
    	1) Calling gNOI OS Install,
  	2) Activating the image by running gNOI OS Activate, and
  	3) Verifying the image by calling gNOI OS Verify.

### Open/Action items - if any

### References

- Install: [sonic-gnmi#903](https://github.com/sonic-net/sonic-gnmi/pull/903), [sonic-host-services#508](https://github.com/sonic-net/sonic-host-services/pull/508), [sonic-buildimage#30869](https://github.com/sonic-net/sonic-buildimage/pull/30869)
- Activate: [sonic-gnmi#904](https://github.com/sonic-net/sonic-gnmi/pull/904), [sonic-host-services#509](https://github.com/sonic-net/sonic-host-services/pull/509)
