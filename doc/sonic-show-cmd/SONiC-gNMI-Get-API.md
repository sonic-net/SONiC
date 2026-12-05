SONiC on-demand show command execution via gNMI
=============================================

# Table of contents
- [Goals](#goals)
- [Problems to solve](#problems-to-solve)
- [What we bring in](#what-we-bring-in)
- [Use case](#use-case)
- [CLI on gNMI client](#cli-on-gnmi-client)
- [New design (HLD)](#new-design-hld)
- [Stop the Bleeding](#stop-the-bleeding-enforcing-gnmi-first-for-show-commands)
- [Test](#test)
- [Rollout plan](#rollout-plan)
- [Future plan](#future-plan)
- [Other approaches](#other-approaches-considered)

# Goals
1. Provide a gNMI based API as a read only interface for retrieving SONiC device metadata (equivalent to show cli commands), which can allow remote invocation without interactive user login.
2. Provide a way to implement show CLI commands using gNMI APIs.
3. Provide a structured response that can be consumed by application.
4. Support Rate limiting using configurable parameters. For instance:
   - Up to 32 parallel command executions per device.
   - Up to 100 maximum concurrent connections.

# Problems to solve
Existing tools (or new tools) that require device metadata OR diagnostic data for lifecycle workflows uses CLI.
1. Log in to the device and run CLI commands.
   - Requires user account/password based authentication, instead of certificate based authentication
   - Introduces overhead for constructing the input and parsing the output of the CLI commands when used by application/automation.

Below is the diagram for current execution paths.

## Current flow diagram
![Current Flow](CurrentFlow.jpg)

# What we bring in
1. Enable gNMI APIs to provide device metadata and diagnostic data in structured format(json).
2. Enable certificate-based authentication and authorization for data retrieval, leveraging the same authentication mechanism currently supported by gNMI.
3. Provide native gNMI benefits such as parallel streams and secure transport.
4. Enable show CLI(Read-Only) to use gNMI APIs for future CLI implementation.
5. Plan to migrate existing show CLIs to use gNMI based framework.

## New flow (desired) diagram
![New Flow](NewFlow.jpg)

# Use case
A system issue is detected (reactive or proactive signal). As a first-level check, operators commonly run commands such as:
- `show version`
- `show reboot-cause`

With this design, automation/agents can fetch equivalent output through gNMI APIs.

For `show reboot-cause`:

### Current CLI output
$ show reboot-cause history

| Name                | Cause  | Time                              | User  | Comment |
|---------------------|--------|-----------------------------------|-------|---------|
| 2026_03_06_23_22_55 | reboot | Fri Mar 6 11:20:41 PM UTC 2026    | admin | N/A     |
| 2026_03_06_23_12_54 | reboot | Fri Mar 6 11:10:42 PM UTC 2026    | admin | N/A     |

### gNMI output

The `SHOW/reboot-cause/history` response is an object keyed by reboot ID. The `user` field is redacted by default.

```json
{
  "2025_07_10_20_06_34": {
    "cause": "reboot",
    "comment": "N/A",
    "time": "Thu Jul 10 08:05:33 PM UTC 2025",
    "user": "$USER$"
  },
  "2025_07_10_20_12_49": {
    "cause": "fast-reboot",
    "comment": "N/A",
    "time": "Thu Jul 10 08:10:49 PM UTC 2025",
    "user": "$USER$"
  }
}
```

The original user value can be requested with:

```text
SHOW/reboot-cause/history[redact=false]
```

# CLI on gNMI client
CLI with thin gNMI Client can be used to query the metadata OR diagnostic data from SONiC Device.

On device, Telemetry container runs the gNMI server using server certificate and trusted CA roots. A client certificate can be:
- Issued by a CA already present in SONiC trusted root, or
- Issued by a new CA that is explicitly added to SONiC trusted root.

The on-device CLI wrapper connects to the gNMI server through the Unix-domain socket `/var/run/gnmi/gnmi.sock`. Remote automation clients use the authenticated TLS/TCP endpoint.
Paths designated as local-only, such as `SHOW/bgp/running-config`, are accepted over the Unix-domain socket and rejected over TCP.

```mermaid
flowchart LR
    U([SONiC User])

    subgraph DEVICE["SONiC Device"]
        W["Show CLI Wrapper"]
        IC["Show CLI<br/>Input Converter"]
        G["gNMI"]
        OC["Show CLI<br/>Output Converter"]

        W -->|"CLI request"| IC
        IC -->|"gNMI Get request<br/>target: SHOW<br/>path: reboot-cause"| G

        G -->|"Structured response<br/>reboot_cause history"| OC
        OC -->|"CLI-formatted response"| W
    end

    U -->|"show reboot-cause"| W
    W -->|"User issued reboot command<br/>User: admin<br/>Time: Mon Jun 30 05:18 AM UTC 2025"| U

    classDef user fill:#eaf2f8,stroke:#1f618d,color:#17202a,stroke-width:2px;
    classDef wrapper fill:#e8f6f3,stroke:#148f77,color:#17202a,stroke-width:2px;
    classDef converter fill:#fef5e7,stroke:#b9770e,color:#3d2b0b,stroke-width:2px;
    classDef gnmi fill:#f5eef8,stroke:#7d3c98,color:#2e1538,stroke-width:2px;

    class U user;
    class W wrapper;
    class IC,OC converter;
    class G gnmi;
```

## CLI Command to gNMI Path Conversion
The gNMI path structure cab be directly drived from the existing SONiC CLI commands to preserve consistency and simplify adoption. Instead of introducing a new schema, a deterministic transformation model can be used to convert CLI commands into hierarchical gNMI paths.
The mapping is 1:1 with CLI behavior to ensure predictable conversion, easy debugging, and CLI to gNMI parity.

**Key Design Points**
- CLI as source of truth: The existing show CLI structure cab be used as-is to define the gNMI path hierarchy.
- Hierarchical mapping: Each CLI token (command/sub-command) maps to a corresponding segment in the gNMI path.
```
show <cmd1> <cmd2> <cmd3> → <cmd1>/<cmd2>/<cmd3>
```
- Options mapped as key filters: CLI options can be translated into gNMI path key-value selectors.
Options with value → [key=value]
Boolean flags → [key=True]

- Argument Normalization: CLI arguments are normalized before gNMI path generation. This ensures that equivalent short-form and long-form options, such as `-v` and `--verbose`, are resolved to a common internal representation. The normalized representation is then used to generate a deterministic gNMI path. This preserves compatibility with the existing SONiC CLI behavior while ensuring that different forms of the same command generate an identical gNMI request.
```bash
show interfaces status -v
show interfaces status --verbose
```

**SONiC CLI to gNMI Path Conversion Utility**
* A CLI utility tool has been developed to translate legacy `show` commands into their corresponding gNMI paths using long-form options. 
* Options accepting values must use an explicit `=` separator (e.g., `--interface=Ethernet0`), which the utility maps directly into gNMI path keys (e.g., `[interface=Ethernet0]`). 
* Valueless long-form options are treated as booleans and explicitly mapped as true (e.g., `--verbose` becomes `[verbose=True]`).

    **Example:** `show interfaces counters --period=5 detailed --verbose` translates to `interface/counters[period=5]/detailed[verbose=True]`

### Examples with output
### Unary Get Example: Interface Counters

`gnmi_get` issues a unary gNMI Get request. The following command can be used for local validation; production clients must use the configured TLS credentials.

```bash
gnmi_get \
  -insecure \
  -target_addr 127.0.0.1:8080 \
  -xpath_target SHOW \
  -xpath "/interface/counters[period=5]"
```

The equivalent gNMI request is:

```text
GetRequest {
  prefix {
    target: "SHOW"
  }
  path {
    elem {
      name: "interface"
    }
    elem {
      name: "counters"
      key {
        key: "period"
        value: "5"
      }
    }
  }
  encoding: JSON_IETF
}
```

The server returns the counter difference calculated over the requested period:

```json
{
  "Ethernet0": {
    "State": "U",
    "RxOk": "11658",
    "RxBps": "21.39 B/s",
    "RxUtil": "0.00%",
    "RxErr": "0",
    "RxDrp": "76",
    "RxOvr": "0",
    "TxOk": "11270",
    "TxBps": "634.00 KB/s",
    "TxUtil": "0.01%",
    "TxErr": "0",
    "TxDrp": "0",
    "TxOvr": "0"
  }
}
```

## gNMI Response to CLI Output Formatter

The output formatter converts the structured response returned by a `SHOW` gNMI API into the human-readable output expected from an existing SONiC `show` command.

The formatter is a presentation layer. It does not retrieve device data and does not parse the output of the existing CLI command. Data retrieval and business logic are implemented by the server-side gNMI handler, while the formatter converts the resulting structured data into tables, lists, or text.

## Processing Flow

```mermaid
flowchart LR
    A["SONiC CLI command<br/>show interfaces status"]
    B["CLI input parser"]
    C["gNMI Get request<br/>target: SHOW"]
    D["Server-side handler"]
    E["Structured JSON response"]
    F["JSON decoder"]
    G["Command registry"]
    H["Selected formatter"]
    I["SONiC CLI output"]

    A --> B
    B --> C
    C --> D
    D --> E
    E --> F
    F --> G
    G --> H
    H --> I
```

The formatter performs the following operations:

1. Receives the original CLI command and gNMI response.
2. Extracts the JSON payload from the gNMI `TypedValue`.
3. Decodes the payload into a dictionary or list.
4. Parses the CLI command into its command, subcommand, arguments, and options.
5. Looks up the command's registered formatter configuration.
6. Applies a generic or command-specific formatter.
7. Returns output compatible with the existing SONiC CLI presentation.

# New design (HLD)
![HLD](HLD-Image.jpg)

# Details
Show commands retrieve data from multiple backends:
- Redis
- System files
- Shell commands
- vtysh
- Hardware sysfs
- Streaming/system command sources

A Go-based library is implemented to collect data from these sources and is linked with gNMI server in Telemetry container.

Query path analysis resulted in two virtual path types for gNMI Get APIs. As captured in CLI section with example of parameter based query and without parameter.

**Reusing Existing Language-Specific Libraries-**
There are use cases where we may want to leverage existing Python implementations (for example, Platform APIs) instead of reimplementing the functionality in Go. Similarly, future requirements may involve integrating libraries written in other languages such as Rust. In such scenarios, we can use cgo-based bindings to invoke the underlying libraries through their C ABI interfaces.
The integrations execute within the same process, which keeps the invocation overhead minimal while enabling code reuse and multi-language extensibility. This approach allows us to incrementally adopt existing components without impacting the overall architecture.

**Security and Command Execution Safeguards-**
To ensure safe command execution through vtysh, the implementation incorporates multiple layers of validation and protection against command injection and unintended command chaining. First, only a predefined and explicitly approved set of commands can be executed through vtysh. Any command outside this whitelist is rejected, preventing arbitrary command execution on the device. Second, in scenarios where the output of one command is used as input for a subsequent command, the intermediate data is sanitized before further processing. Potentially hazardous characters and shell-specific symbols, such as @, ;, |, `, $, &, and other command-injection patterns, are filtered or removed to ensure that only validated data is propagated. These safeguards significantly reduce the risk of command injection attacks and help maintain a secure and predictable execution environment.

# Stop the Bleeding: Enforcing gNMI-first for Show Commands

To prevent further divergence between CLI and gNMI implementations, all `show` command development will follow a **gNMI-first approach**. Direct additions to CLI (`sonic-utilities`) without corresponding gNMI APIs will be restricted.

## Overview

```mermaid
flowchart LR
    subgraph P1["Phase 1: Support and Readiness"]
        A["Publish Go reference implementations<br/>for supported data-access flows"]
        B["Provide development utilities,<br/>frameworks, and test tooling"]
        C["Create an SME support group<br/>for design and migration assistance"]
        D["Validate developer readiness<br/>and implementation guidance"]

        A --> B --> C --> D
    end

    G{{"Governance Enforcement Gate<br/><br/>Enable repository policy:<br/>No new Python-only show commands"}}

    subgraph P2["Phase 2: Migration and Adoption"]
        E["Implement gNMI APIs<br/>for existing show commands"]
        F["Validate API and CLI<br/>functional parity"]
        H["Modify existing CLI commands<br/>to call the new gNMI APIs"]
        I["Complete staged migration<br/>and retire duplicated Python logic"]

        E --> F --> H --> I
    end

    D --> G --> E

    classDef readiness fill:#e8f4fd,stroke:#2878b5,color:#17202a,stroke-width:2px;
    classDef governance fill:#fff2cc,stroke:#b8860b,color:#3d2b00,stroke-width:3px;
    classDef migration fill:#e8f6ef,stroke:#238b57,color:#17202a,stroke-width:2px;

    class A,B,C,D readiness;
    class G governance;
    class E,F,H,I migration;
```

## Phase Details

| Stage | Objective | Deliverables | Exit Criteria |
|---|---|---|---|
| **Phase 1: Support and Readiness** | Make gNMI-first development practical before enforcing it. | Go reference implementations covering supported data sources and execution flows; CLI-to-gNMI path and output-conversion utilities; development and test guidance; SME support group for design reviews, implementation assistance, and migration support. | Developers have documented examples, usable tooling, test coverage, and an identified support channel. |
| **Governance Enforcement Gate** | Stop further growth of Python-only `show` command implementations. | Enable the repository governance policy and mandatory review gate. New or materially modified `show` commands must include a corresponding gNMI API and CLI-to-gNMI path mapping. | Python-only implementations are blocked unless an explicitly approved temporary exception is granted. |
| **Phase 2A: Existing API Migration** | Provide gNMI API coverage for the existing `show` command inventory. | Implement the server-side Go handlers and structured response contracts for existing commands. Validate behavior, error handling, security, scale, and output compatibility. | Each migrated command has a supported gNMI path, a defined response contract, and passing functional-parity tests. |
| **Phase 2B: CLI Adoption** | Make the SONiC CLI consume the new gNMI APIs instead of executing duplicated Python business logic. | Convert the CLI into a thin client that performs input parsing, gNMI path generation, local gNMI invocation, and output formatting. Remove obsolete Python implementations after successful rollout. | The gNMI path is the default execution path, operational parity is confirmed, and duplicated Python logic can be retired safely. |

## Governance: Mandatory Review Gate

- Introduce a **reviewer group for `sonic-utilities` repository**
- Any new `show` CLI command:
  - **Requires mandatory approval** from the reviewer group
  - Must include:
    - Corresponding **gNMI API implementation**
    - Valid **CLI → gNMI path mapping**
- CLI-only implementations will be **rejected**
- Only read-only and side-effect-free command and option combinations are eligible for the generic `SHOW` Get framework.
- Commands that modify state, create diagnostic artifacts, or stop/restart processes require a separate design and are excluded from generic Get migration. For example, `show techsupport` is excluded because it creates diagnostic dumps and may interrupt processes.

## Developer Workflow

All new `show` functionality must follow:
`Implementation → gNMI API → CLI Integration`
> **Note:** Developers may initially implement a gNMI API in Go that invokes existing Python scripts for data retrieval. However, this adds execution overhead and should be considered a temporary approach. The preferred long-term direction is to migrate the Python implementation to native Go.

## Developing gNMI APIs

A **Golang-based library** will be provided for implementing all new functionality.

### Key Points

- Developers implement logic in **Golang**, not in CLI Python
- The library handles:
  - Data retrieval
  - Business logic
  - JSON response generation

- Existing CLI implementations will be:
  - Converted into **Golang reference examples**
  - Provided as **working samples** for reuse

### Example (Conceptual)

```go
func GetFoo(ctx context.Context, params FooParams) (FooResponse, error) {
    // business logic (migrated from CLI)
}
```

## Calling gNMI API from CLI

The CLI acts as a thin client layer over gNMI.

### Flow

1. CLI parses user input  
   show interfaces counters --period=5  

2. Convert CLI → gNMI path. For this we will provide the utility. 
   interface/counters[period=5]  

3. Connect to the local gNMI server through `/var/run/gnmi/gnmi.sock`.

4. Execute the gNMI Get request:
   `prefix.target: SHOW`  
   `path: interface/counters[period=5]`

5. Receive JSON response  

6. Convert JSON → human-readable CLI output  
   - Use existing Python tabular formatting utilities 
   - For this also we will provide utility but this will require enhancements for new commands. 

### Caller-Specific Counter Baseline

The caller-specific counter baseline can be handled in either of the following layers:

1. **CLI compatibility layer:** The gNMI API returns the raw counter snapshot, and the CLI applies the invoking user's existing saved baseline before formatting the output. This requires fewer server changes, but non-CLI gNMI clients do not receive the same counter semantics.

2. **gNMI server:** The server identifies the caller, reads the caller-specific saved baseline, and returns the counter difference. This provides consistent behavior for CLI and other gNMI clients and centralizes the counter calculation in the API.

The **gNMI server approach is preferred**. Baselines must be isolated by authenticated caller identity and cache tag. The existing `sonic-clear counters` operation must update a baseline store accessible to the server. Requests with `period` continue to use snapshots collected during that request.

## Migration of Existing CLI Commands

- All existing show CLI commands will be gradually migrated to the same model:
  - Move core logic → Golang gNMI library  
  - CLI becomes consumer of gNMI API  

- Migration approach:  
  Existing CLI → Extract logic → Implement in gNMI → Rewire CLI to gNMI  

- This migration is expected to be phased over ~1 year:
  - No disruption to existing workflows  
  - Incremental validation and rollout  

- Tracking the CLI command migration:
  - We will be using a document to track the commands migration and ETA.

## Responsibilities Split

| Layer        | Responsibility                          |
|--------------|----------------------------------------|
| gNMI Server  | Core logic, data retrieval, API surface, and preferred caller-specific counter-baseline handling |
| Golang Lib   | Feature implementation                  |
| CLI (Python) | Input parsing, path generation, output formatting, and transitional client-side baseline handling if required |



  # Test
  Tests are required to keep behavior stable across releases and to validate concurrency, reliability, and output consistency.  
  From below list #1, #2 are already taken care.

  1. Unit tests
    - Validate path-to-handler mapping for non-parameterized and parameterized queries.
    - Validate JSON output schema for each supported show command.
    - Validate failure paths (invalid parameter, unsupported path, backend timeout).
  2. Functional tests
    - Run representative commands (`show reboot-cause`, `show interface status`) and compare against expected output.
    - Validate certificate-based client authentication and authorization behavior.
    - Validate counter-baseline isolation using two authenticated users who execute `sonic-clear counters` at different times.
  3. CLI test
    - Existing CLI tests will be utilized to validate the functionality and correctness of the output.
    - With the formatter in place, the gNMI API JSON payload combined with the formatter output must satisfy these existing test cases.
    - Validate the reboot-history formatter using the server fixture format, including both the default redacted response and the `redact=false` response.
  4. Nightly test
    - A nightly end-to-end test suite will validate the complete execution path, including CLI-to-gNMI path translation by utility, gNMI API execution, and output formatting utility. The tests ensure that JSON responses generated by the gNMI APIs are correctly transformed into the expected human-readable CLI format, providing continuous validation of functional correctness and regression coverage.

# Rollout Plan

We can roll out in two ways:

## 1. Full Cut Rollout

- Once commands are developed and tested, we switch the execution path for all commands to retrieve data using gNMI APIs.

## 2. Compare and Move [Recommended]

- For existing commands only, a temporary fallback flag allows switching between the gNMI path and the existing Python/CLI implementation.
- **Fallback Option:** For existing commands, a fallback flag allows switching from the gNMI path back to the Python/existing CLI path.
- **Flag Behavior:** Set to `false` by default to execute the gNMI API path. This flag support will be removed later.

### Essential Diagnostic Fallback

The following commands are initially classified as essential local diagnostics:

- `show version`
- `show reboot-cause`
- `show system-health`
- `show services`
- `show processes summary`
- `show processes cpu`
- `show processes memory`
- `show interfaces status`
- `show ip interfaces`
- `show platform summary`
- `show logging`

These commands must remain available when the Telemetry container or gNMI server is unavailable or not installed.

This is an initial list and may be extended through design review when additional commands are required for device health assessment, service recovery, basic connectivity diagnosis, or collection of failure evidence. Essential commands retain a local fallback until console testing confirms their availability during a gNMI outage.

# Future plan
1. We will have versioning in gNMI Response which is default concept for gNMI to track response changes.
2. We should have generic gNMI stats to provide each query level latency, status as well as QPS and other summarized statistics.
3. Migrate existing show CLI commands to use gNMI based infra.
4. Add schema validation for output consistency across releases.
5. Add unit and scale tests for concurrency and throttling behavior.
6. Publish API/query path catalog for automation consumers.

# Other Approaches Considered
| Key comparison / target | Option 1: CLI as a thin gNMI client | Option 2: CLI integration with gNMI interface via library |
|---|---|---|
| Contract enforcement | **Strong** | **Moderate** |
| Efficiency | **Moderate** | **Strong** |
| Robustness | **Strong** | **Moderate** |
| Maintainability | **Strong** | **Moderate** |
| Security and policy consistency | **Strong** | **Moderate** |
| Local and remote behavior consistency | **Strong** | **Weak** |

**Rating scale:** Strong = clear advantage; Moderate = acceptable with trade-offs; Weak = significant architectural or operational disadvantage.