# SONiC 202611 Release Notes

This document captures the new features added and enhancements done on existing features/sub-features for the SONiC [202611](https://github.com/orgs/sonic-net/projects/46) release.



# Table of Contents

 * [Branch and Image Location](#branch-and-image-location)
 * [Dependency Version](#dependency-version)
 * [Security Updates](#security-updates)
 * [Feature List](#feature-list)
 * [SAI APIs](#sai-apis)
 * [Contributors](#contributors)


# Branch and Image Location  

Branch : https://github.com/Azure/sonic-buildimage/tree/202505 <br> 
Image  : https://sonic-build.azurewebsites.net/ui/sonic/pipelines  (Example - Image for Broadcom based platforms is [here](https://sonic-build.azurewebsites.net/ui/sonic/pipelines/138/builds/51255/artifacts/98637?branchName=master&artifactName=sonic-buildimage.broadcom))

# Dependency Version

|Feature                    | Version  |
| ------------------------- | --------------- |
| Linux kernel version      | linux_6.1.123  |
| SAI   version             | SAI v1.16.1    |
| FRR                       | 10.3.0   |
| LLDPD                     | 1.0.16-1+deb12u1 |
| TeamD                     | 1.31-1    |
| SNMPD                     | 5.9.3+dfsg-2 |
| Python                    | 3.11.2-6    |
| syncd                     | 1.0.0    |
| swss                      | 1.0.0    |
| radvd                     | 2.19-1+b1 |
| isc-dhcp                  | 4.4.3-P1-2  |
| sonic-telemetry           | 1.1    |
| redis-server/ redis-tools | 7.0.15-1~deb12u1   |
| Debian version			| Continuous to use Bookworm (Debian version 12)	|

Note : The kernel version is migrated to the version that is mentioned in the first row in the above 'Dependency Version' table.


# Security Updates

1. Kernel upgraded from 6.1.94-1 to 6.1.123 for SONiC release.<br>
   Change log: https://www.kernel.org/pub/linux/kernel/v6.x/ChangeLog-6.1.123

2. Docker is with 28.2.1-debian-stretch  <br>
   Change log: https://docs.docker.com/engine/release-notes/28/#2821


# Feature List

| Feature| Feature Description | HLD PR / PR tracking |	Quality |
| ------ | ------- | -----|-----|
| ***SONiC Console server support - enhancement*** | This feature enhances asynchronous port management by adding CLI commands for improved debuggability and supporting SONiC interface and router configuration on console server non-async ports without an NPU. | [2221] (https://github.com/sonic-net/SONiC/issues/2221#issue-3934201744)  | [Alpha] ()
| ***Address PR review comments for EVPN VxLAN Multihoming*** | This feature enhances forwarding resiliency by adding detailed LAG failure handling with bridge port switchover support and replacing mesh-bit references with standard SAI FDB attributes for improved MAC mobility and FDB management. | [2195] (https://github.com/sonic-net/SONiC/pull/2195)
| ***OpenConfig support for Network Instances*** | This PR adds High Level Design support for OpenConfig network-instance integration in SONiC, enabling configuration and retrieval of network instances, BGP, route aggregation, and table connections through RESTCONF and gNMI using the Management Framework. | [2145] (https://github.com/sonic-net/SONiC/pull/2145)
| ***Static SRv6 Steering Configuration in Bgpcfgd*** | This feature adds support for Static SRv6 traffic steering configuration in bgpcfgd, enabling SRv6 traffic steering in SONiC through the management framework instead of relying solely on the FRR CLI. | [2226] (https://github.com/orgs/sonic-net/projects/46/views/1?pane=issue&itemId=207060115&issue=sonic-net%7CSONiC%7C2226)
| ***Add image installation disk-space validation helper*** | This feature adds an image installation disk-space validation helper to verify available storage before installation, helping prevent failures caused by insufficient disk space and improving installation reliability. | [4661] (https://github.com/orgs/sonic-net/projects/46/views/1?pane=issue&itemId=207471031&issue=sonic-net%7Csonic-utilities%7C4661) | [Alpha](https://github.com/sonic-net/SONiC/blob/master/doc/SONiC%20feature%20quality%20definition.md)  |
| ***LLR - Link Layer Retry*** | This PR introduces HLD for the Link Layer Retry (LLR) feature | [2098] (https://github.com/sonic-net/SONiC/pull/2098)
| ***Local ARS*** | This document provides the High Level Design for Local Adaptive Routing and Switching (ARS), outlining the architecture, configuration, and operational workflow for adaptive traffic routing and switching to improve network resilience and load balancing. | [1958] (https://github.com/sonic-net/SONiC/pull/1958)
| ***Adds the High-Level Design document for Sampled Port Mirroring with Truncation*** | This PR adds the High-Level Design for Sampled Port Mirroring with Truncation in SONiC, enabling sampled traffic mirroring with packet truncation to improve monitoring efficiency while reducing bandwidth and storage overhead.| [2296] (https://github.com/sonic-net/SONiC/pull/2296)
| ***Label-port to Interfaces/Lanes mapping and status CLI*** | This feature adds the show interfaces label-port status CLI command, providing a consolidated view of front-panel label ports, their associated lanes, interface mappings, and operational status under the current breakout configuration for easier interface monitoring and troubleshooting. | [2315] (https://github.com/sonic-net/SONiC/pull/2315)
| ***BFD HW offload for BGP sessions*** | This feature enables hardware-offloaded BFD for BGP neighbor monitoring in SONiC, providing faster failure detection, lower CPU utilization, and greater scalability compared to software-based BFD while improving BGP route convergence. | [1599] (https://github.com/sonic-net/SONiC/pull/1599)
| ***Improve DPU robustness on SmartSwitch*** | This acts as a placeholder for DPU robustness related activities on MrFuji | [845] (https://github.com/orgs/sonic-net/projects/46/views/1?pane=issue&itemId=207472372&issue=sonic-net%7Csonic-platform-daemons%7C845)
| ***Improve Resiliency of Orchagent Route Programming*** | This PR adds a High-Level Design for orchagent route programming hot path redesign, improving route programming efficiency, scalability, and performance in SONiC by optimizing the route processing workflow within orchagent. | [2328] (https://github.com/sonic-net/SONiC/pull/2328)
| ***Add HLD for ASIC SerDes precoding configuration*** | This PR adds a High-Level Design for manual ASIC/SERDES TX/RX precoding configuration, enabling precoding settings to be defined in media_settings.json and propagated through APP_DB to SAI, with documented schema updates, attribute mappings, and validation coverage.| [2357] (https://github.com/sonic-net/SONiC/pull/2357)
| ***SSD Wipe*** | The feature documents the design for securely erasing a SONiC switch boot SSD through a standalone, irreversible ssd-erase command. | [2449] (https://github.com/sonic-net/SONiC/pull/2449)
| ***Routing scaling and performance improvement*** | This enhancement builds on the route programming optimization framework introduced in SONiC issue 2238, adding further route-programming improvements targeted for the 202611 release to enhance scalability, performance, and route processing efficiency | [2471] (https://github.com/orgs/sonic-net/projects/46/views/1?pane=issue&itemId=218128317&issue=sonic-net%7CSONiC%7C2471&sortedBy%5Bdirection%5D=asc&sortedBy%5BcolumnId%5D=351706959&sortedBy%5Bdirection%5D=asc&sortedBy%5BcolumnId%5D=Status)
| ***A cross-language platform API, declared once in a .pyi*** | his feature adds a platform API facade with generated Python and Rust bindings, providing a unified and type-safe interface for SONiC platform APIs through sonic_platform_api/facade.pyi to improve developer productivity and cross-language integration | [768] (https://github.com/sonic-net/sonic-platform-common/pull/768)
| ***Neighbor Next-hop optimization*** | This HLD proposes on-demand next-hop creation for neighbors, where next-hop objects are instantiated only when referenced and automatically released after a short grace period once all references are removed, improving resource efficiency and route programming scalability | [2547] (https://github.com/sonic-net/SONiC/pull/2547)
| ***L3VNI over default VRF** | This PR adds a High-Level Design for associating EVPN L3VNIs with the SONiC default VRF, enabling EVPN routes to integrate with the global routing table while defining configuration workflows, orchestration behavior, routing policies, operational constraints, and validation coverage | [2563] (https://github.com/sonic-net/SONiC/pull/2563)
| ***Openconfig Prefix list Support*** | This document describes the implementation of BGP Prefix Lists in SONiC using OpenConfig YANG models. The implementation provides support for creating, updating, and deleting IPv4 and IPv6 prefix lists through gNMI/REST APIs, with proper validation and database management. | [2140] (https://github.com/sonic-net/SONiC/pull/2140)
| ***MAC over FPM HLD documentation*** | This HLD proposes moving MAC (bridge FDB) state synchronization between SONiC and FRRouting from the Linux kernel/netlink path to the existing FPM (Forwarding Plane Manager) channel. | [2533] (https://github.com/sonic-net/SONiC/pull/2533)
| ***Update kernel to 6.12.94*** | This PR updatesy SONiC and all patched necessary to 6.12.94. | [2426] (https://github.com/orgs/sonic-net/projects/46/views/1?pane=issue&itemId=206985021&issue=sonic-net%7CSONiC%7C2426)
| ***High frequency telemetry support of MIXED tam tel type mode*** | The HLD Extends the existing High frequency telemetry HLD to add support for SAI_TAM_TEL_TYPE_MODE_MIXED_TYPE | [2379] (https://github.com/sonic-net/SONiC/pull/2379)
| ***Port thermalctld to Rust*** | Runs thermalctld in Rust while preserving its platform and STATE_DB contracts. | [915] (https://github.com/sonic-net/sonic-platform-daemons/pull/915) 
| ***Port psud to Rust*** | Runs psud in Rust while preserving its platform and STATE_DB contracts. | [916] (https://github.com/sonic-net/sonic-platform-daemons/pull/916)
| ***Port syseepromd to Rust*** | Runs syseepromd in Rust while preserving its platform and STATE_DB contracts.| [917] (https://github.com/sonic-net/sonic-platform-daemons/pull/917)
| ***Port pcied to Rust*** | Runs pcied in Rust while preserving its platform and STATE_DB contracts.[918] (https://github.com/sonic-net/sonic-platform-daemons/pull/918)
| ***Port stormond to Rust*** | Runs stormond in Rust while preserving its platform and STATE_DB contracts. | [919] (https://github.com/sonic-net/sonic-platform-daemons/pull/919)
| ***Add hotpatch HLD document*** | This PR adds the High-Level Design for the SONiC hotpatch feature, enabling software patches to be applied to a running system without requiring a full image upgrade or reboot, thereby reducing service disruption and maintenance downtime. | [2323] (https://github.com/sonic-net/SONiC/pull/2323)
| ***Port chassisd to Rust*** | This PR runs chassisd in Rust while preserving its platform and STATE_DB contracts. | [920] (https://github.com/sonic-net/sonic-platform-daemons/pull/920)
| ***Dropped Packet Notification (MOD) support*** | This feature adds support for Dropped Packet Notification (MOD) in SONiC, enabling efficient orchestration, monitoring, and management of dropped packet events through sFlow, with enhancements across SWSS, the YANG model, CLI, and management-plane validation. | [1786] (https://github.com/sonic-net/SONiC/pull/1786)
| ***Sonic-mgmt test added for sflow-yang*** | This feature adds CLI test coverage for the sFlow drop_monitor_limit configuration, validating acceptance of values from 0...500, ensuring correct storage in CONFIG_DB (SFLOW|global), and verifying that invalid or non-numeric inputs are rejected without modifying the existing configuration. | [26393] (https://github.com/sonic-net/sonic-mgmt/pull/26393)



Note : The HLD PR's have been updated in ""HLD PR / PR tracking"" coloumn. The code PR's part of the features are mentioned within the HLD PRs. The code PRs not mentioned in HLD PRs are updated in "HLD PR / PR tracking" coloumn along with HLD PRs.

# SAI APIs

Please find the list of API's classified along the newly added SAI features. For further details on SAI API please refer [SAI_1.16.1 Release Notes](https://github.com/opencomputeproject/SAI/blob/master/doc/SAI_1.16.1_ReleaseNotes.md)


# Contributors 

SONiC community would like to thank all the contributors from various companies and the individuals who has contributed for the release. 

<br> 



