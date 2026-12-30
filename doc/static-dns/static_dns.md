# Static DNS configuration #

## Table of Content 

### Revision

 |  Rev  |    Date    |       Author       | Change Description                   |
 | :---: | :--------: | :----------------: | ------------------------------------ |
 |  0.1  |            | Oleksandr Ivantsiv | Initial version                      |
 |  0.2  | 2026-12-27 | Brad House         | Add `DNS_OPTIONS\|GLOBAL`: search, ndots, timeout, attempts |

### Scope  

This document is the design document for static DNS configraion in SONiC.

### Definitions/Abbreviations 

| **Term** | **Meaning**        |
| -------- | ------------------ |
| DNS      | Domain Name System |


### Overview 

The access to the DNS in SONiC is organized via the resolver configuration file (/etc/resolv.conf). resolv.conf is the plain text file that contains the human-readable configuration. It is used across various subsystems in the SONiC to translate domain names into IP addresses. 

With the current implementation dynamic DNS configuration can be received from the DHCP server or static configuration can be set manually by the user. However, SONiC doesn't provide any protection for the static configuration. The configuration that is set by the user can be overwritten with the dynamic configuration at any time.

The proposed solution is to add support for static DNS configuration into Config DB. To be able to choose between dynamic and static DNS configurations `resolvconf` package should be used:

```
man resolvconf
The resolvconf package comprises a simple database for run-time nameserver information and a simple framework
for notifying applications of changes in that information. Resolvconf thus sets itself up as the intermediary
between programs that supply nameserver information and applications that use that information.
```

### Requirements

- Provide a possibility to configure static DNS entries via Config DB.
- The default behavior should be preserved if no static DNS entries are configured.
- New CLI command for static DNS configuration.
- DNS configuration should be updated in the host OS and all existing docker containers.

### Architecture Design 

1. CLI is responsible for putting DNS static configuration to Config DB.
2. hostcfgd should be extended to handle static DNS configuration by listening to changes in the `DNS_NAMESERVER` and `DNS_OPTIONS` Config DB tables.
3. A new resolv-config.service systemd service should be added to control recolvconf framework.
4. A new resolv.conf.j2 template file should be added to generate resolv.conf file with static DNS configuration.
5. A new resolvconf plugin ("update-containers") should be added to update the DNS configuration inside each existing docker container.

#### CLI flow

![static_dns_cli_flow](/doc/static-dns/images/static_dns_cli_flow.svg)

### Loading configuration from Config DB

![static_dns_init_flow](/doc/static-dns/images/static_dns_init_flow.svg)

### Runtime configuration
hostcfgd handles a change in `DNS_OPTIONS` the same way as the `DNS_NAMESERVER` change shown in the diagrams.

#### Hostcfgd initialization
![static_dns_init_hostcfgd](/doc/static-dns/images/static_dns_init_hostcfgd.svg)
#### Runtime configuration changes
![static_dns_runtime_config](/doc/static-dns/images/static_dns_runtime_config.svg)
#### Containers configuration update
`resolvconf` will call the `update-containers` plugin after the DNS configuration update, to notify about the configuration change. `update-containers` plugin will update the DNS configuration in each docker container by copying `/etc/resolv.conf` file into the container filesystem. The plugin will be called regardless if the information was received dynamically from the DHCP server or configured manually by the user via config command.

![static_dns_containers_update](/doc/static-dns/images/static_dns_containers_update.svg)
### High-Level Design 

Changes should be added to sonic-buildimage and sonic-utilities repositories. CLI changes of sonic-utilities will be covered in the chapter "Configuration and management".

#### resolv-config service

The resolv-config is systemd service that runs on the host side of SONiC OS. It is part of the sonic target and should run after "updategraph.service". The service has type "oneshot". The service can be run in the following cases:
1. It can be called once during the sonic target start. Sonic target start can be invoked on system boot or during the config reload.
2. It can be called in the runtime from hostcfgd when the changes are made in the `DNS_NAMESERVER` or `DNS_OPTIONS` table in Config DB.
3. It can be called by the user using systemctl restart command.

On start, resolv-config service calls resolv-config.sh bash script with the `start` argument. 

#### resolv-config.sh

The script is responsible for controlling resolvconf framework and static DNS configuration rendering. Regardless of how resolv-config service is called the flow inside the bash script will always be the same:

- Get the `DNS_NAMESERVER` table and the static IP configuration of the management interface from Config DB.
- If neither is configured, enable resolvconf updates to receive dynamic DNS configuration.
- If either is configured, render static DNS configuration with resolv.conf.j2 template and disable resolvconf updates to not receive dynamic configuration updates.

`DNS_OPTIONS` is not part of this decision.

#### resolv.conf.j2

resolv.conf.j2 template file will be used to translate DNS configuration from Config DB into a format that resolvconf understands. For the example in "Config DB Enhancements" it generates:

```
nameserver 1.1.1.1
nameserver fe80:1000:2000:3000::1
search d1.example.com d2.example.com d3.example.com
options ndots:0 timeout:1 attempts:2
```

Only the fields present in Config DB are written; the YANG defaults are not. When none of `ndots`, `timeout` and `attempts` is set, there is no `options` line.

#### resolvconf

Resolvconf expects to find the DNS configuration in the `/run/resolvconf/interface/` directory. The dynamic configuration received from the DHCP server on the management interface is stored in `<mgmt-inft>.[ipv6.]dhclient` files. For the convenience, static configuration will be stored in `mgmt-intf.static` file. 

### SAI API 

N/A

### Configuration and management 
#### CLI change
Config static DNS nameservers:
```
config dns nameserver add <ip_address>
config dns nameserver del <ip_address>

Example:
config dns nameserver add 1.1.1.1
config dns nameserver del 1.1.1.1
config dns nameserver add fe80:1000:2000:3000::1
config dns nameserver del fe80:1000:2000:3000::1
```

Show static DNS nameservers:
```
show dns nameserver

Example:
show dns nameserver
NAMESERVER
-----------------------
1.1.1.1
fe80:1000:2000:3000::1
```

#### DNS options configuration
No CLI command sets or shows `DNS_OPTIONS`. It is configured in one of these ways:

- Add the table to `/etc/sonic/config_db.json` and run `config reload`.
- Run `config apply-patch <file>` with a JSON patch. This one creates the table, or replaces it if it exists:

```json
[
	{"op": "add", "path": "/DNS_OPTIONS", "value": {"GLOBAL": {"search": ["d1.example.com"], "ndots": "2"}}}
]
```

`sonic-db-cli CONFIG_DB hgetall "DNS_OPTIONS|GLOBAL"` shows the configured options.

#### Removing the last nameserver
The YANG model accepts `DNS_OPTIONS` only when at least one nameserver is configured, but `config dns nameserver del` does not check for it. Remove `DNS_OPTIONS` with `config apply-patch` before deleting the last nameserver:

```json
[
	{"op": "remove", "path": "/DNS_OPTIONS"}
]
```

If the last nameserver is deleted first, `DNS_OPTIONS|GLOBAL` stays in Config DB and the configuration is no longer valid:

- `config apply-patch` rejects every patch that leaves no nameserver configured, including one that only removes `DNS_OPTIONS`.
- `config reload` rejects a configuration file saved in this state. `config reload -f` with the default file skips the check.

To recover, use separate steps: add a nameserver with `config dns nameserver add`, remove `DNS_OPTIONS`, then delete the nameserver.

[sonic-buildimage#31296](https://github.com/sonic-net/sonic-buildimage/pull/31296) proposes to accept `DNS_OPTIONS` without a static nameserver. This document describes the behavior without that change.

#### YANG model Enhancements 

```yang
/* table for static DNS nameservers configuration */
    container sonic-dns {

        container DNS_NAMESERVER {

            description "DNS_NAMESERVER part of config_db.json";

            list DNS_NAMESERVER_LIST {
                max-elements 3;
                description "List of nameservers IPs";

                key "ip";

                leaf ip {
                    description "IP as DHCP_SERVER";
                    type inet:ip-address;
                }
            } /* end of list DNS_NAMESERVER_LIST */

        } /* end of container DNS_NAMESERVER */

        container DNS_OPTIONS {
            description "DNS_OPTIONS requires at least one DNS_NAMESERVER to be set.";

            container GLOBAL {
                leaf-list search {
                    description "Configure the DNS search suffix list";
                    type inet:host;
                }

                leaf ndots {
                    description "Sets a threshold for the number of dots which must appear in a name given before an initial absolute query will be made";
                    type uint8 {
                        range "0..15";
                    }
                    default 1;
                }

                leaf timeout {
                    description "Sets the amount of time in seconds the resolver will wait for a response from a remote name server before retrying the query via a different name server.";
                    type uint8 {
                        range "1..30";
                    }
                    default 5;
                }

                leaf attempts {
                    description "Sets the number of times the resolver will send a query to its name servers before giving up and returning an error to the calling application.";
                    type uint8 {
                        range "1..5";
                    }
                    default 2;
                }
            } /* end of container GLOBAL */

            when "count(../DNS_NAMESERVER/DNS_NAMESERVER_LIST/ip) > 0";
        } /* end of container DNS_OPTIONS */

    } /* end of container sonic-dns */

```

#### Config DB Enhancements  

Config DB will be extended with the following tables:
```json
{
	"DNS_NAMESERVER": {
		"1.1.1.1": {},
		"fe80:1000:2000:3000::1": {}
	},
	"DNS_OPTIONS": {
		"GLOBAL": {
			"search": [ "d1.example.com", "d2.example.com", "d3.example.com" ],
			"ndots": 0,
			"timeout": 1,
			"attempts": 2
		}
	}
}
```

#### Minigraph Config Enhancements

A new "DnsNameserverResources" property will be added to the Minigraph

```xml
<a:DeviceProperty>
	<a:Name>DnsNameserverResources</a:Name>
	<a:Reference i:nil="true"/>
	<a:Value>"IP addresses list"</a:Value>
</a:DeviceProperty>
```

`sonic-cfggen` will be extended to translate configuration specified in "DnsNameserverResources" property into "DNS_NAMESERVER" Config DB table.

### Warmboot and Fastboot Design Impact  
The feature has no impact on the warmboot and fastboot.

### Config migration
The feature doesn't require special handling during the config migration.

### Restrictions/Limitations  
- Dynamic DNS configuration will not work if management interface uses static IP configuration
- `DNS_OPTIONS` is applied only with static DNS configuration. It is not combined with the nameservers received from the DHCP server. [sonic-buildimage#31296](https://github.com/sonic-net/sonic-buildimage/pull/31296) proposes to combine them.

### Testing Requirements/Design  

#### Unit Test cases
1. Verify command "config dns nameserver add"
2. Verify command "config dns nameserver del"
3. Verify command "show dns nameserver"
4. Verify the configuration generated by resolv.conf.j2 template
5. Verify the configuration generated from minigraph
6. Verify the YANG model accepts `DNS_OPTIONS` with a nameserver configured, and rejects it without one
7. Verify the YANG model rejects an invalid `search`, `ndots`, `timeout` and `attempts`
8. Verify hostcfgd restarts the resolv-config service when `DNS_OPTIONS` changes

#### System Test cases
System test cases are implemented in sonic-mgmt under `tests/dns/static_dns`. The [test plan](https://github.com/sonic-net/sonic-mgmt/blob/master/docs/testplan/dns/static-dns-test-plan.md) describes the `DNS_NAMESERVER` cases.

The `DNS_OPTIONS` cases are proposed in [sonic-mgmt#24997](https://github.com/sonic-net/sonic-mgmt/pull/24997). They check `/etc/resolv.conf` on the host and in every running container:
1. Set `search`, `ndots`, `timeout` and `attempts` one at a time, then all together
2. Update all four options
3. Remove `DNS_OPTIONS` and verify that the nameserver remains

Cases 2 and 3 do not restart the resolv-config service, so they also verify that hostcfgd applies the change.

### Open/Action items - if any 
N/A
