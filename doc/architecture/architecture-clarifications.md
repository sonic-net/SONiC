# Proposed Corrections to the SONiC Architecture Wiki

This document proposes clarifications to the SONiC Architecture Wiki based on the documentation issue raised in [sonic-net/sonic-buildimage#30496](https://github.com/sonic-net/sonic-buildimage/issues/30496).

## Container Architecture

SONiC follows a modular, container-based architecture in which related networking services are organized into Docker containers according to their functionality. A container can host multiple related processes, while certain components, such as the SONiC CLI and `sonic-cfggen`, run directly on the Linux host.

This organization groups related services and provides boundaries for managing and troubleshooting them. However, containers may share resources and dependencies, including the Redis database infrastructure, Linux kernel, and hardware interfaces.

The following list provides an illustrative overview of the main functional containers in SONiC:

- Dhcp-relay
- Pmon
- Snmp
- Lldp
- Bgp
- Teamd
- Database
- Swss
- Syncd

## Configuration and Startup Persistence

SONiC uses Redis ConfigDB to hold the running configuration. This runtime configuration is distinct from the saved startup configuration stored in `/etc/sonic/config_db.json`.

During system boot, the configuration in `/etc/sonic/config_db.json` is loaded into ConfigDB. Changes made to ConfigDB are NOT automatically written back to this file. To save the running configuration for subsequent startups, execute the `config save` command from the SONiC CLI.

Other Redis databases serve different purposes, including application-generated state, operational state, ASIC-related state, and counters. These runtime databases should not be confused with the saved startup configuration.

For more details, refer to the [SONiC Configuration documentation](https://github.com/sonic-net/SONiC/wiki/Configuration).

## Release and Deployment Scope

The container list and architecture diagram provide a general overview of SONiC's main functional components. They are not intended to represent a fixed list for every SONiC deployment. Container composition and component placement may vary depending on the SONiC release, hardware platform, deployment configuration, and enabled features. Multi-ASIC deployments and feature-specific architectures may introduce additional differences.