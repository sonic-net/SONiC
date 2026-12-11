# ACL Rule Extensions via sonic_ext — High Level Design

## Revision History

| Rev | Date | Author(s) | Changes |
|-----|------|-----------|---------|
| v0.1 | 12/08/2026 | Yue Gao (yuega2@cisco.com) | Initial draft. A single generic ACL plugin hook patch (rule extension index, hook table with `fill` / `match` / `action` / `hash_mask` / `hash_fill`, per-packet extension data) replaces the feature patches 0018 (ingress port), 0019 (mirror), 0025 (outer VLAN) and the proposed 0030 (VXLAN inner source MAC rewrite). Rule features, API, validation and storage move to `sonic_ext`, attached through the `sonic_acl_add_replace` wrapper; upstream `acl_types.api` is unchanged. Extension qualifiers join the tuplemerge hash by borrowing key bytes the rule's upstream mask leaves at 0, identified by an opaque layout ID (§5.6). 0030 becomes a single lookup in the ACL egress node (§7.1). |
| v0.2 | 12/08/2026 | Yue Gao (yuega2@cisco.com) | Rollout phases 1–5 implemented as one change set: hook patch `0016-acl-sonic-extension-hooks.patch`, `sonic_ext` ACL extension module, 0018/0019/0025 removed, sairedis on `sonic_acl_add_replace`. Design updated to the implementation: `validate_bind()` is called per extended rule, and the ACL plugin itself keeps `ACL_EXT_F_NO_REFLECT` / `ACL_EXT_F_MATCH` rules out of contexts with permit+reflect rules (§4.1.3, §5.3, §6.4); `ACL_EXT_PKT_F_NO_SESSION`, the per-worker `ext_cur_pkt` and the `ext_n_contexts` gate (§5.4); `acl_ext_get_list()` end-of-pool contract and hook registration at main-loop enter (§5.2); the API carries no VXLAN fields until phase 6 (§6.1); `sonic-ext { acl-ext off }` (§6.6); sairedis drops the deferred flag on egress tables (§8). |
| v0.3 | 12/09/2026 | Yue Gao (yuega2@cisco.com) | VXLAN rewrite rules are split into outer IPv4 and IPv6 rules by sairedis, not by `sonic_ext`, so SAI entry counters stay correct. `sonic_acl_add_replace` installs rules one to one and in order; `DERIVED` is removed (§6.2, §6.3, §6.5, §7.1, §8). Inner IP fields don't decide the outer family, so both outer families are emitted for any inner family (§7.1, §8). |
| v0.4 | 12/10/2026 | Yue Gao (yuega2@cisco.com) | Review feedback. `action()` receives the packet's `fill()` data as an explicit `pkt` argument, with a documented lifetime; the current-packet pointer stays private to the ACL plugin and is the per-worker `ext_cur_pkt` (§4.1.4, §5.3, §5.4, §5.5, §7.1). Every mask-type assignment path is listed, including `split_partition()`, with how borrowed bits behave in a split (§5.6.4); forced-split test EXT-15. §8 covers table-level family inference and the inner-to-outer prefix mapping, scoped to rewrite tables, with a sairedis unit case. |

## Table of Contents

1. [Overview and Motivation](#1-overview-and-motivation)
2. [Goals and Non-Goals](#2-goals-and-non-goals)
3. [Current State](#3-current-state)
4. [Design Overview](#4-design-overview)
    - [4.1 ACL Processing Flow with Extension Callbacks](#41-acl-processing-flow-with-extension-callbacks)
5. [ACL Plugin Hook Patch](#5-acl-plugin-hook-patch)
    - [5.1 Rule and Lookup-Context State](#51-rule-and-lookup-context-state)
    - [5.2 Exported Functions](#52-exported-functions)
    - [5.3 Hook Table](#53-hook-table)
    - [5.4 Per-Packet Extension Data](#54-per-packet-extension-data)
    - [5.5 Dataplane Call Sites](#55-dataplane-call-sites)
    - [5.6 Hash Key Contribution](#56-hash-key-contribution)
6. [sonic_ext Extension Module](#6-sonic_ext-extension-module)
    - [6.1 Binary API](#61-binary-api)
    - [6.2 Add/Replace Handler and Atomicity](#62-addreplace-handler-and-atomicity)
    - [6.3 Extension Storage and Lifetime](#63-extension-storage-and-lifetime)
    - [6.4 Bind-Time Validation](#64-bind-time-validation)
    - [6.5 CLI and Dump](#65-cli-and-dump)
    - [6.6 Fallback Without sonic_ext](#66-fallback-without-sonic_ext)
7. [Migrating Existing ACL Patches](#7-migrating-existing-acl-patches)
    - [7.1 Patch 0030: VXLAN Inner Source MAC Rewrite](#71-patch-0030-vxlan-inner-source-mac-rewrite)
8. [Control Plane: SAI-VPP Changes](#8-control-plane-sai-vpp-changes)
9. [Performance](#9-performance)
10. [Rebase Impact](#10-rebase-impact)
11. [File Change Summary](#11-file-change-summary)
12. [Test Plan](#12-test-plan)
13. [Rollout Plan](#13-rollout-plan)

---

## 1. Overview and Motivation

SONiC-VPP keeps extending the VPP ACL plugin with features that SONiC SAI
ACL tables need but upstream VPP doesn't have. Each feature is carried as a
patch under `vppbld/patches/` and edits the same core ACL files:

| Patch | Feature | Files touched |
|---|---|---|
| 0018 | Match on ingress interface (`IN_PORTS`) | `acl.c`, `acl_types.api`, `hash_lookup.c`, `public_inlines.h`, `types.h` |
| 0019 | `PERMIT_MIRROR` action, deferred Everflow stamp | `acl.c`, `acl.h`, `acl_types.api`, `dataplane_node.c`, `types.h` |
| 0025 | Match on outer VLAN ID | 12 files, including `fa_node.h`, `hash_lookup.c`, `lookup_context.[ch]`, `dataplane_node.c` |
| 0030 (PR #358, proposed) | VXLAN inner match + inner source MAC rewrite | about 10 files, and renames a 0025 symbol |

Every new feature does the same things:

- adds fields to `vl_api_acl_rule_t` in `acl_types.api`, which changes the
  CRC of `acl_add_replace`, `acl_details` and related messages;
- adds fields to `acl_rule_t` and the API-to-rule copy code in `acl.c`;
- adds a qualifier check to both matchers in `public_inlines.h`;
- adds a per-lookup-context flag and a check in `dataplane_node.c`.

These are the most actively changed parts of upstream's ACL plugin, and the
patches overlap each other, so every VPP rebase hits conflicts across the
whole stack. Patch 0019 already shows a better pattern: the ACL plugin
exports `acl_register_deferred_mirror_stamp()`, and `sonic_ext` registers
a callback with `vlib_get_plugin_symbol()`, so neither plugin links
against the other.

This HLD generalizes that pattern. **One** small, stable ACL patch adds
generic extension hooks. All SONiC rule features, including their API, live
in `sonic_ext`, and are attached to ACL rules through a new
`sonic_acl_add_replace` message owned by `sonic_ext`. Upstream
`acl_types.api` and its message CRCs stay unchanged.

---

## 2. Goals and Non-Goals

### Goals

1. Replace patches 0018, 0019 and 0025, and the proposed 0030 (PR #358),
   with one ACL hook patch that does not change any `.api` file in
   `src/plugins/acl/`.
2. Adding a new rule qualifier or action touches only `sonic_ext` and
   sairedis, not the ACL plugin.
3. A rule and its extension become visible to workers in the same API
   handler, so no packet ever sees a rule without its extension.
4. Bindings with no extended rules pay no measurable cost.
5. Upstream ACL clients (VAT, `vpp_papi`, other plugins using the ACL
   exported methods) keep working unchanged.

### Non-Goals

- Changing ACL semantics such as first-match order or stateful sessions.
- Upstreaming. Generic match fields (ingress port, outer VLAN) remain good
  upstream candidates, and this design doesn't prevent that.

---

## 3. Current State

```
 sairedis (SwitchVppAcl.cpp)
     │  vpp_acl_add_replace()  ─ fills vl_api_acl_rule_t incl. SONiC fields
     ▼
 acl_add_replace  (acl_types.api, patched: in_sw_if_index,
     │             mirror_action, outer_vlan_id, outer_vlan_id_mask, ...)
     ▼
 acl.c: acl_add_list()  ─ copies SONiC fields into acl_rule_t
     │
     ├─ hash_lookup.c        ─ in_sw_if_index into hash mask
     ├─ lookup_context.c     ─ has_outer_vlan_rules, has_in_ports_rules
     ▼
 dataplane_node.c
     ├─ acl_fill_5tuple()           ─ outer VLAN into fa_5tuple_t.pkt
     ├─ single_rule_match_5tuple()  ─ acl_match_in_interface(),
     │  single_acl_match_5tuple()     acl_match_outer_vlan()
     └─ post-match                   ─ PERMIT_MIRROR clone or deferred stamp
```

`fa_5tuple_t` has no free space left. Patch 0025 already overlays
`outer_vlan_id` on `mask_type_index_lsb` and uses the last spare flag bits
in `fa_packet_info_t`. Any further per-packet field needs storage outside
the 5-tuple.

---

## 4. Design Overview

```
 sairedis (SwitchVppAcl.cpp)
     │  vpp_sonic_acl_add_replace()
     ▼
 sonic_ext: sonic_acl_add_replace handler      (sonic_ext_acl.api)
     │  1. validate each extension
     │  2. allocate ext entries  → ext[] (index, flags, fields)
     │  3. acl_ext_add_list(rules, ext[])                    ──┐ exported,
     │  4. on failure: free ext entries                          │ resolved via
     ▼                                                            │ vlib_get_plugin_symbol
 ACL plugin (one hook patch)  ◄───────────────────────────────────┘
     │  acl_rule_t gains ext_index, ext_flags, ext_fields
     │  lookup context gains ext_flags, ext_fields (OR of its rules)
     ▼
 dataplane_node.c
     ├─ if ctx->ext_fields:  hooks.fill(b, ctx->ext_fields, &ext_pkt)
     ├─ matcher: if r->ext_flags & MATCH:  hooks.match(r->ext_index, ...)
     └─ after decision: if r->ext_flags & ACTION:  hooks.action(b, ...)
                              │
                              ▼
                 sonic_ext: extension pool, fill/match/action code
```

The split of responsibilities:

| Concern | Owner |
|---|---|
| Upstream rule fields, hash lookup, sessions, first-match order | ACL plugin (unchanged) |
| Where hooks are called, rule `ext_index`, `ext_flags` and `ext_fields`, and their OR per ACL and per context | ACL hook patch |
| Meaning of `ext_fields` bits | `sonic_ext` (opaque to the ACL plugin) |
| Extension API, validation, storage, match/action logic | `sonic_ext` |
| Translating SAI attributes into extensions | sairedis |

### 4.1 ACL Processing Flow with Extension Callbacks

The diagrams below show the ACL plugin's existing processing steps, with
the extension callbacks inserted where they run. Notation:

- `[upstream]` is existing ACL plugin logic, unchanged by this design.
- `[new]` is a small addition made by the hook patch itself, not a callback.
- `◆ name()` is a callback into `sonic_ext`. The bracket after it names
  the flag that gates the call, and whose flag is checked: the rule's
  (`r->ext_flags`), the lookup context's (`ctx->ext_flags`), the ACL's
  (`acl->ext_flags`), or the hash mask type's (`mte->ext_layout`). `fill()`
  is gated by `ctx->ext_fields`, the OR of the context's per-packet field
  needs (see [Section 5.1](#51-rule-and-lookup-context-state)).

Every callback is skipped when its flag is clear. Without `sonic_ext`,
every flag is clear, so none of them run.

#### 4.1.1 ACL Add / Replace

Both entry points end in the same ACL plugin function. Upstream
`acl_add_replace` just passes no extensions.

```
 sonic_acl_add_replace (sonic_ext)          acl_add_replace (upstream API)
   sonic_acl_ext_validate() per rule          │
   allocate ext entries                       │  ext = NULL
     → ext[i] = { ext_index, ext_flags,       │
                  ext_fields }                │
   │                                          │
   └──────────────┬───────────────────────────┘
                  ▼                    (API handler, worker barrier held)
 acl_ext_add_list()
   ├─ validate upstream rule fields (prefixes, is_permit, ports)   [upstream]
   ├─ build acl_new_rules[] from the API rules                     [upstream]
   │    r->ext_index  = ext[i].ext_index   (~0 if none)            [new]
   │    r->ext_flags  = ext[i].ext_flags   (0 if none)             [new]
   │    r->ext_fields = ext[i].ext_fields  (0 if none)             [new]
   │    acl->ext_flags / ext_fields = OR over its rules            [new]
   ├─ replace only: for each OLD rule
   │    ◆ release(ext_index)                 [old rule: ext_index != ~0]
   │    vec_free(old rules)                                        [upstream]
   ├─ policy_notify_acl_change()  (if reclassify_sessions)         [upstream]
   ├─ validate_and_reset_acl_counters()                            [upstream]
   └─ acl_plugin_lookup_context_notify_acl_change()                [upstream]
        ├─ hash_acl_delete() old hash entries                      [upstream]
        ├─ hash_acl_add(): for each rule
        │    make_mask_and_match_from_rule()                       [upstream]
        │    ◆ hash_mask(ext_index, is_ip6, &mask, &match)
        │         → rule ext_layout                  [rule: ACL_EXT_F_HASH]
        │    assign mask type (tuplemerge)                         [upstream]
        │      only into a mask type with equal ext_layout;        [new]
        │      IPv4 pad bits compared as a subset                  [new]
        ├─ hash_acl_apply() for every context using this ACL       [upstream]
        └─ ctx->ext_flags / ext_fields = OR over the context's     [new]
             ACLs, for every context using this ACL
```

Workers resume only after the last step, so they see the rules, their
extensions, the hash entries and the context flags all at once.

#### 4.1.2 ACL Delete

```
 acl_del (upstream API)  →  acl_del_list()
   ├─ reject if the ACL is applied to any interface or context     [upstream]
   ├─ for each rule
   │    ◆ release(ext_index)                     [rule: ext_index != ~0]
   ├─ vec_free(rules), pool_put the ACL                            [upstream]
   └─ acl_plugin_lookup_context_notify_acl_change()                [upstream]
        hash_acl_delete() its hash entries
```

#### 4.1.3 Bind ACLs to an Interface

```
 acl_interface_set_acl_list (upstream API)
   → acl_interface_set_inout_acl_list(sw_if_index, is_input, acl_list)
   ├─ check every ACL in the list exists                           [upstream]
   ├─ acl_ext_validate_acl_vec(acl_list, sw_if_index, is_input)    [new]
   │    [hooks registered]
   │    ACL plugin rejects: an ACL_EXT_F_MATCH / NO_REFLECT rule and
   │      a permit+reflect rule anywhere in the list
   │    ◆ validate_bind(ext_index, sw_if_index, is_input)
   │        [each rule: ext_index != ~0]
   │        sonic_ext rejects IN_PORT or deferred mirror on egress
   │    non-zero → binding refused, nothing changed
   │    (acl_interface_set_acl_list checks both directions first)
   ├─ acl_plugin.set_acl_vec_for_context(lc_index, acl_list)       [upstream]
   │    hash_acl_unapply() / hash_acl_apply()                      [upstream]
   │    ctx->ext_flags / ext_fields = OR over the list's ACLs      [new]
   └─ enable / disable the ACL feature on the interface            [upstream]
```

#### 4.1.4 Dataplane, One Frame

Node: `acl-plugin-{in,out}-{ip4,ip6}-{fa,l2}`. The node processes each
frame in two passes over per-worker arrays indexed by packet position `i`.

```
 PASS 1  acl_fa_node_common_prepare_fn()              for each packet i
   ├─ get_sw_if_index_xN()                                         [upstream]
   ├─ fill_5tuple_xN()          → pw->fa_5tuples[i]                [upstream]
   ├─ ctx has ACL_EXT_F_MATCH:                                     [new]
   │    pw->ext_pkts[i].valid = 0, .acl_flags = 0
   ├─ ◆ fill(b, sw_if_index, is_input, is_l2, is_ip6,
   │         ctx->ext_fields, &pw->ext_pkts[i])   [ctx: ext_fields != 0]
   │        parses only the fields named in ext_fields
   │        (e.g. outer VLAN only if some bound rule matches on it),
   │        sets their bits in .valid, may set ACL_EXT_PKT_F_FORCE_LINEAR
   └─ make_session_hash_xN()    → pw->hashes[i]   (stateful nodes) [upstream]


 PASS 2  acl_fa_inner_node_fn()                       for each packet i
   ├─ lc_index = context bound to (sw_if_index, direction)         [upstream]
   │
   ├─ SESSION LOOKUP  (stateful nodes)                             [upstream]
   │    skipped when ctx has ACL_EXT_F_MATCH                       [new]
   │    hit → process_established_session() → action ─────────────┐
   │                                                               │
   ├─ RULE LOOKUP  (no session, or session lookup skipped)         │
   │    pw->ext_cur_pkt = &pw->ext_pkts[i]                         │ [new]
   │    acl_plugin_match_5tuple_inline()                           │
   │    │                                                          │
   │    ├─ choose LINEAR if                                        │
   │    │     !use_hash_acl_matching || is_nonfirst_fragment       │ [upstream]
   │    │     || ext_pkts[i] has ACL_EXT_PKT_F_FORCE_LINEAR        │ [new]
   │    │   otherwise HASH                                         │
   │    │                                                          │
   │    ├─ HASH: multi_acl_match_get_applied_ace_index()           │
   │    │    for each mask type applied to lc_index:               │
   │    │      key = fa_5tuples[i] & mask                          │ [upstream]
   │    │      key.pkt.mask_type_index_lsb = mask type             │ [upstream]
   │    │      ◆ hash_fill(pw->ext_cur_pkt, mte->ext_layout,       │
   │    │                  is_ip6, &mte->mask, &key)               │
   │    │               [mask type: ext_layout != 0]               │
   │    │          returns 0 → skip this mask type for the packet  │
   │    │      bihash search                                       │ [upstream]
   │    │      on hit, for each colliding rule that would beat     │
   │    │      the current best:                                   │
   │    │        single_rule_match_5tuple(rule, fa_5tuples[i])     │
   │    │          addresses, proto                                │ [upstream]
   │    │          ◆ match(r->ext_index, tuple, pw->ext_cur_pkt)   │
   │    │                              [rule: ACL_EXT_F_MATCH]     │
   │    │          non-first-fragment shortcut, ports, TCP flags   │ [upstream]
   │    │        best = lowest applied index                       │ [upstream]
   │    │               (earliest ACL, then earliest rule)         │
   │    │                                                          │
   │    └─ LINEAR: for each ACL in binding order,                  │
   │         single_acl_match_5tuple(): for each rule              │
   │           addresses, proto                                    │ [upstream]
   │           ◆ match(r->ext_index, tuple, pw->ext_cur_pkt)       │
   │                                  [rule: ACL_EXT_F_MATCH]      │
   │           non-first-fragment shortcut, ports, TCP flags       │ [upstream]
   │         first matching rule wins                              │ [upstream]
   │                                                               │
   │    result: action (0 deny / 1 permit / 2 permit+reflect),     │
   │            match_acl_in_index, match_rule_index               │
   │    pw->ext_cur_pkt = NULL                                     │ [new]
   │    ├─ per-ACE counters                                        │ [upstream]
   │    └─ action == 2: acl_fa_add_session(fa_5tuples[i])          │ [upstream]
   │                                                               │
   ├─ ◆ action(vm, b, r->ext_index, sw_if_index, is_input,         │
   │           action, &pw->ext_pkts[i])                           │
   │        [winning rule: ACL_EXT_F_ACTION;                       │
   │         only after a RULE LOOKUP, never for a session hit]    │
   │        e.g. mirror: deferred stamp or immediate clone;        │
   │        VXLAN inner source MAC rewrite                         │
   │        returns the final action (may turn permit into deny)   │
   │                                                               │
   └─ NEXT: action ? vnet_feature_next() : drop  ◄─────────────────┘ [upstream]
```

Notes on the dataplane flow:

- **Hash candidates carry the extension.** The hash path's collision list
  stores a copy of each `acl_rule_t`, so a hash candidate already has its
  `ext_index` and `ext_flags`. `match()` needs no extra lookup to find
  them.
- **First match is unchanged.** `match()` can only reject a candidate.
  The winner is still chosen by ACL position and then rule index.
- **`match()` runs before the non-first-fragment shortcut.** With the
  default `l4_match_nonfirst_fragment = 1`, upstream
  `single_rule_match_5tuple()` accepts a non-first fragment as soon as
  the protocol matches, and returns before the port checks. If `match()`
  ran after that shortcut, an extended rule that sets a protocol would
  match fragments without its qualifier. The hook patch therefore calls
  `match()` right after the protocol check.
- **The per-packet tuple is never changed by a callback.** `hash_fill()`
  writes only the temporary `key`, so session hashing, session lookup and
  session creation see exactly the upstream tuple (see
  [Section 5.6](#56-hash-key-contribution)).
- **Validation keeps the session paths safe.** It rejects
  `ACL_EXT_F_ACTION` on permit+reflect rules, so `action()` never runs on
  a packet that just created a session. It also keeps `ACL_EXT_F_MATCH`
  rules out of contexts with reflect rules, which is why skipping the
  session lookup in those contexts is safe.

#### 4.1.5 Callback Summary

| Callback | Gating flag | Flag checked on | Runs in | Frequency |
|---|---|---|---|---|
| `fill()` | `ext_fields != 0` (set by rules with `ACL_EXT_F_MATCH`) | lookup context | worker, pass 1 | once per packet; parses only the fields in `ctx->ext_fields` |
| `hash_fill()` | `ext_layout != 0`, the layout ID `hash_mask()` returned | hash mask type | worker, hash lookup | once per packet per mask type with a borrowed-byte layout; returning 0 skips that mask type |
| `match()` | `ACL_EXT_F_MATCH` | rule | worker, both matchers | once per candidate rule |
| `action()` | `ACL_EXT_F_ACTION` | winning rule | worker, after decision | once per packet that matched a rule |
| `hash_mask()` | `ACL_EXT_F_HASH` | rule | main thread, ACL add | once per rule |
| `validate_bind()` | `ext_index != ~0` | rule | main thread, bind and replace of a bound ACL | once per extended rule per binding |
| `release()` | `ext_index != ~0` | rule | main thread, replace / delete | once per extended rule |
| `format()` | `ext_index != ~0` | rule | main thread, CLI | per rule shown |

---

## 5. ACL Plugin Hook Patch

New patch: `vppbld/patches/0016-acl-sonic-extension-hooks.patch`. It
replaces 0018, 0019 and 0025. It touches `acl.c`, `acl.h`, `types.h`,
`lookup_context.[ch]`, `public_inlines.h`, `hash_lookup.c`, `fa_node.h`
and `dataplane_node.c`, and adds one new header, `acl_ext.h`. It does **not**
touch `acl.api` or `acl_types.api`.

### 5.1 Rule and Lookup-Context State

```c
/* types.h */
typedef struct
{
  /* ... upstream fields unchanged ... */
  u32 ext_index;   /* ~0 = no extension; index into the hook owner's pool */
  u8 ext_flags;    /* ACL_EXT_F_* set by the hook owner at add time */
  u16 ext_fields;  /* owner-defined: per-packet fields match() reads */
} acl_rule_t;

/* acl_ext.h */
#define ACL_EXT_F_MATCH      (1 << 0) /* qualifier: fill() + match(); implies NO_REFLECT */
#define ACL_EXT_F_ACTION     (1 << 1) /* post-match action: action()         */
#define ACL_EXT_F_HASH       (1 << 2) /* hash key bits: hash_mask(), hash_fill() */
#define ACL_EXT_F_NO_REFLECT (1 << 3) /* never in a context with reflect rules */
```

`ext_flags` tells the ACL plugin **which callbacks** a rule needs.
`ext_fields` tells `fill()` **which per-packet fields** the rule's
`match()` will read. The ACL plugin never interprets `ext_fields`; it only
stores it and ORs it upward. `sonic_ext` defines the bits, for example:

```c
/* sonic_ext acl_ext.h, owner-defined ext_fields bits */
#define SONIC_ACL_FIELD_RX_PORT    (1 << 0) /* full RX sw_if_index, bridged-subif parent */
#define SONIC_ACL_FIELD_OUTER_VLAN (1 << 1) /* outer VLAN after PVID / VTR */
#define SONIC_ACL_FIELD_VNI        (1 << 2) /* valid VXLAN packet: VNI, inner IPs, offsets */
```

`fill()` runs before matching, so it can't know which rules will be
candidates for a given packet. It doesn't need to: the context's
`ext_fields` is the union of what every rule bound to that interface and
direction can ask for, and `fill()` parses exactly that. A context whose
rules all match only on ingress port never pays for the outer-VLAN parse.

Three objects carry an OR of their rules' values, so each call site tests
a field it already has in cache:

| Field | Value | Used by |
|---|---|---|
| `acl_list_t.ext_flags`, `ext_fields` | OR over the ACL's rules, set in `acl_ext_add_list()` | gate for `validate_bind()`; input to the context OR |
| `acl_lookup_context_t.ext_flags`, `ext_fields` | OR over the context's ACLs, recomputed wherever 0025 recomputes `has_outer_vlan_rules` | `ext_flags`: skip the session lookup, reset `ext_pkts[i]`; `ext_fields`: gate for and argument to `fill()` |
| `ace_mask_type_entry_t.ext_layout` | Opaque borrowed-byte layout ID shared by every rule in the mask type (tuplemerge places rules only into a mask type with an equal layout ID) | gate for and argument to `hash_fill()` |

The context fields replace `has_outer_vlan_rules` and `has_in_ports_rules`.
`acl_main_t.ext_n_contexts` counts the contexts whose `ext_flags` is
non-zero; the dataplane tests it once per frame, so a system without
extended rules bound anywhere skips every per-packet extension step.

`ext_index`, `ext_flags` and `ext_fields` are stored in `acl_rule_t` and
not in a side table, so the matcher reads them from the cache line it already loaded for
the rule.

### 5.2 Exported Functions

All are `__clib_export` and resolved by `sonic_ext` with
`vlib_get_plugin_symbol ("acl_plugin.so", ...)`, as `sonic_ext.c` did
for 0019's `acl_register_deferred_mirror_stamp`.

```c
/* Register the hook table. One owner only; returns -1 if already set. */
int acl_ext_register (const acl_ext_hooks_t *hooks);

typedef struct
{
  u32 ext_index;   /* ~0 = none */
  u8 ext_flags;    /* ACL_EXT_F_* */
  u16 ext_fields;  /* owner-defined per-packet field needs */
} acl_ext_rule_t;

/* acl_add_list() with per-rule extensions. ext[i] is stored into rule i
 * BEFORE hash_acl_add() and the lookup-context notification, so the
 * context flags and hash entries are built with the extension in place.
 * ext == NULL behaves exactly like acl_add_list. */
int acl_ext_add_list (u32 count, vl_api_acl_rule_t rules[],
                      const acl_ext_rule_t ext[],
                      u32 *acl_list_index, u8 *tag);

/* Read back a list for dump: upstream-format rules plus ext indices.
 * VNET_API_ERROR_NO_SUCH_ENTRY for a free index, INVALID_VALUE past the
 * last ACL, so a dump of all ACLs walks indices until INVALID_VALUE. */
int acl_ext_get_list (u32 acl_list_index, vl_api_acl_rule_t **rules,
                      u32 **ext_index, u8 **tag);
```

`acl_init()` zeroes `acl_main`, hooks included, and plugin init order isn't
guaranteed, so `sonic_ext` registers from its main-loop-enter function,
after every init function has run.

`acl_add_list()` becomes a thin wrapper around `acl_ext_add_list()` with
`ext == NULL`, so the upstream `acl_add_replace` handler is
unchanged.

### 5.3 Hook Table

```c
typedef struct
{
  /* [ctx: ext_fields != 0] Once per packet, in pass 1. Parses only the
   * fields named in ctx_fields (the OR of ext_fields over every rule bound
   * to this context) and sets their bits in pkt->valid. May set
   * ACL_EXT_PKT_F_FORCE_LINEAR in pkt->acl_flags. */
  void (*fill) (vlib_buffer_t *b, u32 sw_if_index, int is_input,
                int is_l2_path, int is_ip6, u16 ctx_fields,
                acl_ext_pkt_t *pkt);

  /* [rule: ACL_EXT_F_MATCH] Once per candidate rule, in both matchers,
   * after the upstream address and protocol checks pass and before the
   * non-first-fragment shortcut. Non-zero = qualifier holds. pkt is NULL
   * for callers outside the ACL nodes (acl_plugin_match_5tuple from other
   * plugins); the owner must then fail closed. */
  int (*match) (u32 ext_index, const fa_5tuple_t *t,
                const acl_ext_pkt_t *pkt);

  /* [winning rule: ACL_EXT_F_ACTION] After a rule lookup decides, never
   * for a session hit. May modify the packet or take ownership of a
   * clone. Returns the final action: 0 = deny, 1 = permit. pkt is the
   * packet's fill () data (see 5.4): never NULL, valid == 0 if fill ()
   * didn't run for this context, and valid only during the call. */
  int (*action) (vlib_main_t *vm, vlib_buffer_t *b, u32 ext_index,
                 u32 sw_if_index, int is_input, int action,
                 const acl_ext_pkt_t *pkt);

  /* [rule: ACL_EXT_F_HASH] At ACL add, after the upstream mask is built.
   * Sets native and borrowed key bits; returns an opaque layout ID for the
   * borrowed bytes, or 0 if none were borrowed.
   * See 5.6. */
  u16 (*hash_mask) (u32 ext_index, int is_ip6, fa_5tuple_t *mask,
                    fa_5tuple_t *match);

  /* [mask type: ext_layout != 0] Per packet per mask type, on the temporary
   * lookup key only: writes each field of the layout as
   * key.bytes = encode (field) & mask.bytes. Returns 0 if no rule in this
   * mask type can match the packet (for example, it isn't VXLAN), and the
   * lookup skips the mask type. See 5.6. */
  int (*hash_fill) (const acl_ext_pkt_t *pkt, u16 ext_layout, int is_ip6,
                    const fa_5tuple_t *mask, fa_5tuple_t *key);

  /* [rule: ext_index != ~0] Before the rule is bound to an interface
   * direction: at bind, and at replace of an ACL that is already bound
   * (interface contexts and other users' contexts alike). Direction
   * limits only; the ACL plugin checks NO_REFLECT itself, because it
   * needs every ACL in the list. Non-zero rejects the bind or replace,
   * which then changes nothing. */
  int (*validate_bind) (u32 ext_index, u32 sw_if_index, int is_input);

  /* [rule: ext_index != ~0] Once per rule being freed by ACL replace or
   * delete, through ANY API, including upstream acl_add_replace. */
  void (*release) (u32 ext_index);

  /* [rule: ext_index != ~0] Optional: format the extension in
   * "show acl-plugin acl". */
  u8 *(*format) (u8 *s, va_list *args);
} acl_ext_hooks_t;
```

All hooks run with the worker barrier held, except `fill`, `match`,
`action` and `hash_fill`, which run on workers.

### 5.4 Per-Packet Extension Data

`fa_5tuple_t` is full (see [Section 3](#3-current-state)), so per-packet
extension data goes in a parallel per-worker array:

```c
/* acl_ext.h */
typedef struct
{
  u16 valid;      /* owner-defined bitmap of filled fields */
  u16 acl_flags;  /* ACL_EXT_PKT_F_*, read by the ACL plugin */
  u8 data[ACL_EXT_PKT_DATA_BYTES];  /* owner-defined layout; 60 */
} acl_ext_pkt_t;  /* 64 bytes, one cache line */

/* The hash key can't express this packet's qualifiers (for example an
 * ingress IN_PORT rule naming the parent of a bridged sub-interface, as
 * 0018/0025 handle today): match it with the linear matcher instead. */
#define ACL_EXT_PKT_F_FORCE_LINEAR (1 << 0)
/* Set by the ACL plugin after fill () in a context with MATCH rules: skip
 * the session cache for this packet. */
#define ACL_EXT_PKT_F_NO_SESSION (1 << 15)

/* fa_node.h, acl_fa_per_worker_data_t */
const acl_ext_pkt_t *ext_cur_pkt;   /* the packet in the rule lookup */
CLIB_CACHE_LINE_ALIGN_MARK (ext_pkts_start);
acl_ext_pkt_t ext_pkts[VLIB_FRAME_SIZE];
```

`acl_ext_pkt_t` lives in `fa_node.h` next to the per-worker data that
embeds it. The matchers reach the current entry through the per-worker
`ext_cur_pkt` rather than a new argument, so `acl_plugin_match_5tuple*()`
and the methods table other plugins use keep their upstream signatures;
outside the ACL nodes it is NULL.

`FORCE_LINEAR` is also copied into a reserved bit of the packet's own
5-tuple (`fa_packet_info_t.ext_force_linear`), because the matcher's
hash-or-linear choice reads only the tuple. The session key doesn't
include that word, so session hashing is unaffected.

The array is cache-line aligned, so each entry occupies exactly one cache
line and the owner's overlay may use 8-byte aligned fields.

`acl_fa_node_common_prepare_fn()` already fills `pw->fa_5tuples[i]` for
every packet in the frame. Right after, for a packet whose context has
`ACL_EXT_F_MATCH`, it clears `valid` and `acl_flags` in `pw->ext_pkts[i]`,
then calls `hooks.fill()` if the context's `ext_fields` is non-zero. The
clear matters because the array is reused across frames: without it,
`match()` could read another packet's data.

`valid` is how `fill()` and `match()` agree on what was parsed:

- `fill()` sets a field's `valid` bit only when it could determine the
  field. For example, the VLAN bit stays clear on an untagged packet that
  has no PVID.
- `match()` checks the `valid` bits for every field its rule needs. If one
  is missing, the rule doesn't match (fail-closed), as 0025's
  `acl_match_outer_vlan()` does today with `outer_vlan_valid`.

#### How sonic_ext lays out the 60 data bytes

The ACL plugin reads and writes only the 4-byte header (`valid`,
`acl_flags`). `sonic_ext` overlays its own struct on the whole entry:

```c
/* sonic_ext acl_ext.h */
typedef struct
{
  u16 valid;               /* SONIC_ACL_FIELD_* bits: same bits as ext_fields */
  u16 acl_flags;           /* ACL-owned, ACL_EXT_PKT_F_*                      */

  /* SONIC_ACL_FIELD_RX_PORT */
  u32 rx_sw_if_index;      /* full 32-bit RX interface                        */
  u32 rx_sup_sw_if_index;  /* parent if RX is a bridged sub-interface, else ~0 */

  /* SONIC_ACL_FIELD_OUTER_VLAN */
  u16 outer_vlan_id;       /* 12-bit VID after PVID / VTR, host byte order    */
  u16 _pad0;

  /* SONIC_ACL_FIELD_VNI (see 7.1) */
  ip6_address_t vxlan_inner_src;  /* inner IPv4 in bytes 0..3, rest zero     */
  ip6_address_t vxlan_inner_dst;
  u32 vxlan_vni;                  /* 24-bit VNI                              */
  u8 vxlan_inner_is_ip6;
  u8 _pad1;
  u16 vxlan_udp_offset;           /* outer UDP header, from current_data     */
  u16 vxlan_inner_eth_offset;     /* inner Ethernet header, from current_data */

  u8 spare[6];             /* future fields get fixed slots here              */
} sonic_acl_ext_pkt_t;

STATIC_ASSERT (sizeof (sonic_acl_ext_pkt_t) == sizeof (acl_ext_pkt_t),
               "sonic_acl_ext_pkt_t must overlay acl_ext_pkt_t exactly");
STATIC_ASSERT (STRUCT_OFFSET_OF (sonic_acl_ext_pkt_t, acl_flags) ==
               STRUCT_OFFSET_OF (acl_ext_pkt_t, acl_flags),
               "ACL-owned header must stay in place");
```

The packing rules:

- **Fixed slots, not packed by presence.** Every field has a constant
  offset whether or not other fields were filled. `match()` reads a known
  offset with no per-packet offset arithmetic. The cost is unused bytes,
  which is fine at one cache line per packet.
- **One `valid` bit per field, equal to its `ext_fields` bit.** `fill()`
  writes a slot only when that bit is in `ctx_fields`, and sets the `valid`
  bit only if it could determine the value. Slots that weren't requested
  hold stale data from an earlier frame, so readers must test `valid`
  first.
- **Host byte order, natural alignment.** Each slot is aligned to its own
  size, so reads are single aligned loads.
- **Resolve once in `fill()`, compare cheaply in `match()`.** Work that
  depends only on the packet goes in `fill()`, which runs once per packet.
  `match()` runs once per candidate rule, so it should only compare. For
  example, 0025's `acl_match_in_interface()` looks up the bridged parent
  with `vnet_get_sup_sw_interface()` on every candidate rule. Here
  `fill()` stores `rx_sup_sw_if_index` once. The full 32-bit
  `rx_sw_if_index` also removes the 16-bit `lsb_of_sw_if_index` compare
  as a correctness dependency; the hash key still uses the low 16 bits.

`fill()` and `match()` for the ingress-port and outer-VLAN fields (the
VXLAN field is in [Section 7.1](#71-patch-0030-vxlan-inner-source-mac-rewrite)):

```c
static void
sonic_acl_ext_fill (vlib_buffer_t *b, u32 sw_if_index, int is_input,
                    int is_l2_path, int is_ip6, u16 ctx_fields,
                    acl_ext_pkt_t *p)
{
  sonic_acl_ext_pkt_t *sp = (sonic_acl_ext_pkt_t *) p;

  if (ctx_fields & SONIC_ACL_FIELD_RX_PORT)
    {
      sp->rx_sw_if_index = sw_if_index;
      sp->rx_sup_sw_if_index = ~0;
      if (is_input && sonic_acl_is_bridged_subif (sw_if_index))
        {
          sp->rx_sup_sw_if_index = sonic_acl_sup_sw_if_index (sw_if_index);
          /* the hash key holds only the child's index */
          sp->acl_flags |= ACL_EXT_PKT_F_FORCE_LINEAR;
        }
      sp->valid |= SONIC_ACL_FIELD_RX_PORT;
    }

  if (ctx_fields & SONIC_ACL_FIELD_OUTER_VLAN)
    {
      u16 vid;
      if (sonic_acl_outer_vlan (b, sw_if_index, is_input, is_l2_path, &vid))
        {
          sp->outer_vlan_id = vid;
          sp->valid |= SONIC_ACL_FIELD_OUTER_VLAN;
        }
    }
}

static int
sonic_acl_ext_match (u32 ext_index, const fa_5tuple_t *t,
                     const acl_ext_pkt_t *p)
{
  const sonic_acl_ext_pkt_t *sp = (const sonic_acl_ext_pkt_t *) p;
  const sonic_acl_ext_entry_t *e;

  if (PREDICT_FALSE (!sp))       /* caller outside the ACL dataplane */
    return 0;
  e = pool_elt_at_index (sonic_ext_main.acl_exts, ext_index);
  if (e->flags & SONIC_ACL_EXT_IN_PORT)
    {
      if (!(sp->valid & SONIC_ACL_FIELD_RX_PORT))
        return 0;
      if (sp->rx_sw_if_index != e->in_sw_if_index &&
          sp->rx_sup_sw_if_index != e->in_sw_if_index)
        return 0;
    }
  if (e->flags & SONIC_ACL_EXT_OUTER_VLAN)
    {
      if (!(sp->valid & SONIC_ACL_FIELD_OUTER_VLAN))
        return 0;
      if ((sp->outer_vlan_id ^ e->outer_vlan_id) & e->outer_vlan_id_mask)
        return 0;
    }
  return 1;
}
```

**Adding a field** means adding a `SONIC_ACL_FIELD_*` bit, a slot in
`spare`, a block in `fill()` and a check in `match()`, all inside
`sonic_ext`. The ACL patch doesn't change. If `spare` runs out, the hook
patch raises the data size constant in `acl_ext.h`. That is a one-line
change, at 16 KiB more per worker for every 64 bytes per packet.

#### Alternative considered: dense packing ordered by `ext_fields`

Instead of fixed slots, each field type could have a fixed size, and
`fill()` could append only the requested fields, in `ext_fields` bit
order. A context using few fields would then use few bytes, so the
combined size of all defined fields could exceed the data area.

Doing this correctly requires:

- **Packing by the requested set, not the valid set.** The layout must be
  decided by `ctx_fields`. A field that `fill()` couldn't determine (for
  example no VLAN on an untagged packet) still keeps its slot, with its
  `valid` bit clear. Otherwise later fields shift on that packet only.
- **Recording the layout in each entry.** One frame can hold packets from
  different contexts, and `match()` gets no context index, so each entry
  stores its own `ctx_fields` (2 bytes taken from the data area).
- **Cheap offsets.** `match()` runs once per candidate rule. With one
  uniform 4-byte unit, and fields larger than a unit taking several
  consecutive bits, a field's offset is
  `4 * count_set_bits (layout & (bit - 1))`. Mixed unit sizes would need a
  per-layout offset table instead.

| | Fixed slots (chosen) | Dense packing |
|---|---|---|
| Offset in `match()` | Constant, known at compile time | Popcount and shift per candidate rule |
| Space | Sum of all defined fields | Sum of the context's fields |
| Per-entry layout header | None | About 2 bytes |
| Type checking, debugger, trace | Plain struct fields | Manual offset math |
| Failure mode | Hard to get wrong | Off-by-one slot silently reads another field |

**Decision: fixed slots.** The ingress-port, outer-VLAN and VXLAN fields
use 54 of the 60 data bytes; the VXLAN field alone needs 42, for an inner
IPv6 address pair, the VNI, the inner family and two offsets. Dense packing helps only
when the combined size of all fields exceeds the data area but no single
context's fields do. Both layouts live entirely inside `sonic_ext`, because
the ACL plugin touches only the 4-byte header. So `sonic_ext` can switch to
dense packing later, using the uniform-unit form above, with no change to
the ACL hook patch. Until then, running out of space is handled by raising
`ACL_EXT_PKT_DATA_BYTES`.

The matchers in `public_inlines.h` don't take a buffer or a per-worker
pointer, and changing their signatures would break other plugins that use
the ACL exported methods. The dataplane loop therefore publishes the
current packet's data through a pointer in the worker's state,
`pw->ext_cur_pkt`, set just around the lookup:

```c
/* fa_node.h, acl_fa_per_worker_data_t */
const acl_ext_pkt_t *ext_cur_pkt;

/* dataplane_node.c, around acl_plugin_match_5tuple_inline() */
pw->ext_cur_pkt = &ext_pkt[0];
is_match = acl_plugin_match_5tuple_inline (...);
pw->ext_cur_pkt = 0;
```

The pointer is `NULL` for callers outside the ACL dataplane, such as other
plugins using `acl_plugin_match_5tuple`. In that case a rule with
`ACL_EXT_F_MATCH` **fails closed**: it does not match. That is the safe
choice for qualifiers, because matching without them would over-match.

The pointer is private to the ACL plugin and only set during the lookup,
so owners never read it. `match()` and `hash_fill()` get it as their `pkt`
argument; `action()` gets the same data explicitly, as its own `pkt`
argument, after the pointer is cleared.

**Lifetime.** `pkt` points into the worker's `ext_pkts[]`, which the next
frame overwrites. It is valid only for the duration of the callback, and
the owner must not keep it. When extensions are on, the ACL plugin clears
`valid` and `acl_flags` for every packet before `fill()`, so a context
whose rules read no fields (a mirror-only context) still passes defined
data, with `valid == 0`. Offsets stored by `fill()` refer to the buffer as
pass 1 saw it; `current_data` doesn't move between pass 1 and `action()`.

### 5.5 Dataplane Call Sites

All call sites are behind a flag that is zero for non-extended bindings.

| Location | Condition | Call |
|---|---|---|
| `acl_fa_node_common_prepare_fn` | `ctx->ext_flags & ACL_EXT_F_MATCH` | clear `ext_pkts[i].valid` and `.acl_flags` |
| same | `ctx->ext_fields != 0` | `fill(..., ctx->ext_fields, &ext_pkts[i])` |
| `acl_plugin_match_5tuple_inline`, matcher choice | `pkt_5tuple->pkt.ext_force_linear`, set in pass 1 when `fill()` returned `ACL_EXT_PKT_F_FORCE_LINEAR` | use linear matcher |
| `multi_acl_match_get_applied_ace_index`, per mask type | `mte->ext_layout != 0` | `hash_fill()` on the temporary lookup key; skip the mask type if `pw->ext_cur_pkt` is `NULL` or `hash_fill()` returns 0 |
| `single_rule_match_5tuple` (hash verify) | `r->ext_flags & ACL_EXT_F_MATCH` | `match()`, after the protocol check and before the non-first-fragment shortcut |
| `single_acl_match_5tuple` (linear) | `r->ext_flags & ACL_EXT_F_MATCH` | `match()`, at the same point |
| `acl_fa_inner_node_fn`, session shortcut | `ctx->ext_flags & ACL_EXT_F_MATCH` | skip cached-session fast path |
| `acl_fa_inner_node_fn`, after decision | winning `r->ext_flags & ACL_EXT_F_ACTION` | `action(..., &ext_pkts[i])` |

The session-cache rule is the same one 0025 uses for VLAN today: a cached
session doesn't remember the qualifier, so contexts with qualifiers always
classify. `validate_bind` rejects permit+reflect rules in such contexts,
which keeps that safe.

`action()` only runs after a completed rule lookup. Like the 0019 code
today, it requires `match_acl_in_index != ~0 && match_rule_index != ~0`
because established stateful sessions return a permit without a lookup.

### 5.6 Hash Key Contribution

Qualifiers checked only in `match()` are verify-only: rules that differ
only in that qualifier share one hash entry and are walked one by one. That
is fine for outer VLAN (0025 already works this way), but not for
ingress-port scoping with many ports, which 0018 handles by putting the
port into `l4.lsb_of_sw_if_index` in the hash mask.

The optional `ACL_EXT_F_HASH` path lets an extension field take part in
the hash key.

#### 5.6.1 Background: how the hash matcher uses masks

- **At rule add,** each rule becomes a `mask` and a `match` over the
  48-byte `fa_5tuple_t`. Tuplemerge puts the rule in a mask type whose
  mask is equal to or coarser than the rule's mask. The stored key is
  built by `fill_applied_hash_ace_kv()`:
  `key = match & masktype.mask`, plus `lc_index` and `mask_type_index`.
- **Per packet,** for each mask type in the context,
  `multi_acl_match_get_applied_ace_index()` builds a temporary key,
  `key = tuple & masktype.mask`, and looks it up.
- **On a hit,** every rule on the entry's collision list is verified with
  `single_rule_match_5tuple()`, and the lowest applied index wins.

A field can only enter the hash if both sides compute it the same way:
the rule side as `match & masktype.mask`, and the packet side as
`packet value & the same mask`.

#### 5.6.2 Two kinds of key bytes an extension can use

| Kind | Example | `hash_mask()` | `hash_fill()` |
|---|---|---|---|
| **Native**: a key field the packet tuple already carries, with the same meaning | ingress port in `l4.lsb_of_sw_if_index`, which upstream fills with the RX interface | Sets mask and match bits | Not needed; the layout ID is 0 |
| **Borrowed**: key bytes the rule leaves unused, given a new meaning | outer VLAN in the IPv4 `l3_zero_pad`; VXLAN inner IPs in the address area and the VNI in a port and `lsb_of_sw_if_index` ([Section 7.1](#71-patch-0030-vxlan-inner-source-mac-rewrite)) | Sets mask and match bits and returns a layout ID | Writes the packet's values into the temporary key where the layout says |

A byte range can be borrowed whenever the rule's own upstream mask over it
is 0. The temporary key is built per mask type, so the outer header's
address family doesn't matter. What matters is whether the rule itself
uses those bytes:

| Bytes | Usable when | Size |
|---|---|---|
| `l3_zero_pad[6]` | IPv4 rule; for IPv6 these bytes hold the source address | 24 bytes |
| Whole address area (`ip6_addr[0..1]`, which overlays the IPv4 padding and addresses) | Source and destination prefix lengths are both 0, in either family | 32 bytes |
| `l4.port[0]`, `l4.port[1]`, each on its own | That port's own mask is 0: `proto == 0`, or the full range 0–65535 | 2 bytes each |
| `l4.lsb_of_sw_if_index` | Rule has no ingress-port qualifier | 2 bytes |

`lc_index`, `mask_type_index_lsb`, `is_ip6` and `l4.l4_flags` belong to
the lookup or to session handling and are never borrowed. A rule that
matches outer IPv6 addresses has no address bytes to borrow, so its
qualifiers usually stay verify-only unless a port or
`lsb_of_sw_if_index` is free.

**`ext_layout` is an opaque layout ID.** It tells `hash_fill()` which
extension fields sit in which borrowed key bytes. The ACL plugin never
interprets it. It only tests it for zero, compares it for equality, and
passes it back to `hash_fill()`. Tuplemerge places rules only into mask
types with an equal `ext_layout`, so within one mask type the same bytes
always have the same meaning. Different layouts may reuse the same bytes
for different fields; for example `SONIC_ACL_LAYOUT_OUTER_VLAN` and
`SONIC_ACL_LAYOUT_VXLAN` both use `l3_zero_pad[0]`.

`sonic_ext` decides how layouts are chosen. This design uses fixed
layouts, one hand-written layout per kind of borrowing rule: outer VLAN
and the VXLAN rewrite of
[Section 7.1](#71-patch-0030-vxlan-inner-source-mac-rewrite). Assigning
bytes dynamically is a documented alternative
([Section 5.6.9](#569-alternative-dynamic-placement)); the hook patch is
the same for both.

#### 5.6.3 Interfaces

```c
/* [rule: ACL_EXT_F_HASH] At ACL add, after make_mask_and_match_from_rule().
 * May set bits in native fields, and in bytes where the upstream mask is 0.
 * Returns the owner-defined layout ID of the borrowed bytes; 0 for
 * native-only, or when there is no room (the qualifier then stays
 * verify-only). */
u16 (*hash_mask) (u32 ext_index, int is_ip6, fa_5tuple_t *mask,
                  fa_5tuple_t *match);

/* [mask type: ext_layout != 0] Per packet, per mask type. For each field
 * of the layout:  key.bytes = encode (packet field) & mask.bytes
 * Returns 0 to skip the mask type when no rule in it can match. */
int (*hash_fill) (const acl_ext_pkt_t *pkt, u16 ext_layout, int is_ip6,
                  const fa_5tuple_t *mask, fa_5tuple_t *key);
```

New state:

- `hash_ace_info_t.ext_layout`: the rule's layout ID, as returned by `hash_mask()`.
- `ace_mask_type_entry_t.ext_layout`: the mask type's layout ID. All rules
  in a mask type have the same value.

`hash_fill()` needs every one of its inputs:

| Input | What goes wrong without it |
|---|---|
| `mask` | The rule may sit in a coarser mask type, or `relax_tuple()` may have dropped bits. The stored key holds only the mask type's bits, so the packet value must be masked the same way |
| `ext_layout` | The same bytes hold real ports in ordinary mask types and a VNI in borrowing ones. Without the layout ID, `hash_fill()` wouldn't know which fields go where, and would overwrite real ports |
| `is_ip6` | The IPv4 pad bytes are part of the IPv6 source address and must not be written for IPv6 packets by a layout that is only valid for IPv4 rules |

#### 5.6.4 Rule side: changes to tuplemerge

1. `hash_acl_add()` calls `hash_mask()` and creates the rule's base mask
   type with the returned `ext_layout`, so the layout travels with
   `base_mask_type_index`.
2. **Placement requires an equal layout.** `tm_assign_mask_type_index()` may
   put a rule in an existing mask type only if the mask type's
   `ext_layout` equals the rule's. Without this, an ordinary TCP-port rule
   could land in a mask type created by a VNI rule (port mask set, proto
   mask 0). `hash_fill()` would then overwrite the packet's ports with
   the VNI for that mask type, and the TCP rule would never be found.
3. **Pad bits are compared as a subset.** Upstream
   `first_mask_contains_second_mask()` rejects any IPv4 mask with
   non-zero pad bits. Unchanged, every IPv4 rule that borrows pad bytes
   would create another mask-type entry in the context, which costs one
   more lookup per packet. The hook patch compares pad bits as a subset,
   the same way it compares addresses.
4. **Mask-type identity includes the layout.** `find_mask_type_index()`
   compares `ext_layout` as well as the mask bytes, because the same bytes
   can mean real ports in one mask type and a VNI in another.
5. `fill_applied_hash_ace_kv()` is unchanged: `key = match & masktype.mask`.
6. **`relax_tuple()` stays as is.** When tuplemerge creates a new mask
   type, it relaxes the rule's mask, treating the address masks as source
   and destination prefixes, and may clear a port mask. If the relaxed
   mask isn't contained in the original, `relax_tuple()` reverts it. So a
   relaxed mask only ever drops bits, which costs candidates that
   `match()` rejects, never a missed rule. Borrowed layouts should still
   be prefix-shaped where they can be (for example, an inner IPv4 address
   written from the first byte of its 16-byte half), so the relaxation
   heuristics stay meaningful.

**Every mask-type assignment path.** A rule's mask type is chosen in four
places, and each one must carry `ext_layout`. A rebase that adds or
changes a path must keep it:

| Path | Layout handling |
|---|---|
| `hash_acl_add()` | `assign_mask_type_index(mask, ext_layout)` for the base mask type, with the layout `hash_mask()` returned |
| `assign_mask_type_index_to_pae()` (apply) | reads the layout from the base mask type, and passes it to `tm_assign_mask_type_index()`, or to `assign_mask_type_index()` when tuplemerge is off |
| `tm_assign_mask_type_index()` | reuses an applied mask type only if the layouts are equal; otherwise relaxes the mask and creates a mask type with the rule's layout |
| `split_partition()` | the narrower mask type gets the layout of the mask type that overflowed |

`find_mask_type_index()` compares the layout as part of mask-type identity
(item 4), so no path can reuse a mask type with equal mask bytes but a
different layout. `remake_hash_applied_mask_info_vec()`,
`move_applied_ace_hash_entry()` and `deactivate_applied_ace_hash_entry()`
copy or clear an existing `mask_type_index` and assign nothing new.

**Collision splits.** When a collision list grows past
`tuple_merge_split_threshold`, `split_partition()` builds a narrower mask
from the colliding rules' base masks and moves the rules whose own mask
contains it. All colliding rules are in one mask type, so they share its
layout, and the new mask type takes that layout; the layout doesn't depend
on the computed mask. Two details matter for extensions:

- The narrower mask is reduced field by field over upstream fields only:
  addresses, ports, protocol, and `pkt` as one word. Borrowed bits in the
  IPv4 pads and in `l4.lsb_of_sw_if_index` keep the first colliding rule's
  mask instead of the intersection. A rule is moved only if
  `first_mask_contains_second_mask()` holds, which compares the pads bit
  by bit (item 3) and `l4` and `pkt` as whole words. So a rule without
  those bits stays in the old mask type, with a correct key. A split can
  be less effective, but never makes a lookup miss.
- The split chooses its dimension among upstream fields only, and builds
  the narrower address with `ensure_ip6_min_addr()` / IPv4 shifts, which
  assume prefix-shaped masks. That is another reason for item 6.

#### 5.6.5 Packet side: the lookup loop

In `multi_acl_match_get_applied_ace_index()`, after the existing
`key = tuple & mask` step:

```c
if (PREDICT_FALSE (mte->ext_layout))
  {
    /* caller outside the ACL dataplane, or no rule in this mask type can
     * match the packet: skip the mask type (fail-closed) */
    if (PREDICT_FALSE (!pw->ext_cur_pkt) ||
        !am->ext_hooks.hash_fill (pw->ext_cur_pkt, mte->ext_layout,
                                  match->pkt.is_ip6, &mte->mask, kv_key))
      continue;
  }
/* then set mask_type_index_lsb and search, as upstream */
```

`sonic_ext`'s side, with the outer-VLAN layout shown (the VXLAN layout is
in [Section 7.1](#71-patch-0030-vxlan-inner-source-mac-rewrite)):

```c
static int
sonic_acl_ext_hash_fill (const acl_ext_pkt_t *p, u16 ext_layout, int is_ip6,
                         const fa_5tuple_t *mask, fa_5tuple_t *key)
{
  const sonic_acl_ext_pkt_t *sp = (const sonic_acl_ext_pkt_t *) p;

  switch (ext_layout)
    {
    case SONIC_ACL_LAYOUT_OUTER_VLAN:   /* IPv4 rules only */
      {
        u32 v = (sp->valid & SONIC_ACL_FIELD_OUTER_VLAN) ?
                  0x8000 | sp->outer_vlan_id : 0;
        key->l3_zero_pad[0] = v & mask->l3_zero_pad[0];
        return 1;
      }
    case SONIC_ACL_LAYOUT_VXLAN:
      return sonic_acl_vxlan_hash_fill (sp, mask, key);
    default:
      return 0;   /* unknown layout: fail-closed */
    }
}
```

The matching `hash_mask()` for an IPv4 outer-VLAN rule:

```c
mask->l3_zero_pad[0]  = 0x8000 | e->outer_vlan_id_mask;   /* valid bit + VID */
match->l3_zero_pad[0] = 0x8000 | e->outer_vlan_id;
return SONIC_ACL_LAYOUT_OUTER_VLAN;
```

#### 5.6.6 Invariants

1. **One layout per layout ID.** A given `ext_layout` value always means
   the same fields in the same bytes, for as long as any mask type uses it.
2. **The same encoding on both sides,** including byte order and the
   masking by the mask type's mask.
3. **A valid bit in the encoding, or a skip.** A packet whose field
   couldn't be determined either encodes as 0, which never equals a
   rule's stored value (for example `0x8000 | vid`), or makes
   `hash_fill()` return 0 so the mask type is skipped. Either way it
   misses those entries, the same fail-closed result `match()` would give.
4. **Only the temporary key is written,** never `pw->fa_5tuples[i]` (see
   below).
5. **A mismatch is a correctness bug, not a slowdown.** A mask that is
   too loose only costs speed, because `match()` rechecks every
   candidate. But if `hash_fill()` produces a value that doesn't equal
   the rule's stored value, the rule's entry is never found. Nothing
   rechecks a miss, so the packet falls through to a later rule. Test
   EXT-10 compares hash and linear matching to catch this.

#### 5.6.7 Cost

- **Mask types without a layout:** one test of `mte->ext_layout`, in the
  entry the lookup has already loaded.
- **Mask types with a layout:** one indirect call and a few masked stores
  per packet. In return, rules that differ only in VLAN or VNI stop
  sharing one collision list.
- **More mask types:** because placement requires an equal layout,
  borrowing rules form their own mask types, at least one per layout.
  Each one is one more hash lookup per packet in that context.

Defaults: ingress port uses its native field. Outer VLAN stays
verify-only unless profiling shows long collision walks, and then it uses
the IPv4 pad. The VXLAN rewrite borrows the address area, `l4.port[0]`
and `lsb_of_sw_if_index` ([Section 7.1](#71-patch-0030-vxlan-inner-source-mac-rewrite)).

#### 5.6.8 Alternative: folding several fields into one slot

When borrowed space is short, several extension fields could share one
slot through a deterministic function, for example
`slot = crc32 (vlan, vni)`. This works as a **lossy key with an exact
recheck**:

- The hash lookup must never miss a matching rule. That holds if both
  sides apply the same function to the same inputs: `hash_mask()` to the
  rule's values, `hash_fill()` to the packet's values.
- Collisions are allowed. If two different inputs fold to the same
  value, unrelated rules share an entry or a collision list, and
  `single_rule_match_5tuple()` / `match()` rejects the wrong ones. That
  costs speed, not correctness.

That is how, for example, a 12-bit VLAN and a 24-bit VNI (36 bits) could
fit in the 32-bit ports slot of an IPv6 `proto == 0` rule.

**Restriction: only fields matched exactly or not at all.** Bitwise masks
let `(packet & mask) == (rule & mask)` express "these bits matter". A
fold destroys that: `f(10.1.2.5)` and `f(10.1.0.0)` are unrelated, so a
prefix, a port range or an arbitrary VLAN mask can't be found by folding
the packet's value. Partial masks could only work if applied before the
fold, identically for every rule in the mask type. Each distinct mask
would then be its own variant and its own mask type. So:

- A field may be folded only when the rule matches it exactly or not at
  all. Rules with a partial mask on that field stay verify-only for it.
- Which fields a rule includes is its **variant**, one bit per field. The
  variant is encoded in the layout ID returned by `hash_mask()`. Because
  tuplemerge places rules only into mask types with equal `ext_layout`,
  rules with different variants never share a mask type.
- The slot's mask is all-ones over the folded value. `relax_tuple()`
  doesn't touch borrowed bytes, and dropping bits of a folded value would
  only add collisions.
- If the packet lacks a field that the variant includes (for example an
  untagged packet), `hash_fill()` writes a reserved value that no rule
  can produce, or the mask type is skipped for that packet.

Sketch for VLAN and VNI folded into the ports slot:

```c
/* hash_mask(): only an exact or absent VLAN / VNI is foldable */
u32 variant = (vlan_exact ? FOLD_VLAN : 0) | (vni_exact ? FOLD_VNI : 0);
u32 v = crc32_u32 (crc32_u32 (variant, vlan_exact ? e->vlan : 0),
                   vni_exact ? e->vni : 0);
match->l4.port[0] = v >> 16;  match->l4.port[1] = v & 0xffff;
mask->l4.port[0] = mask->l4.port[1] = 0xffff;
return sonic_acl_fold_layout (variant);   /* one layout ID per variant */

/* hash_fill(): the same function, with the variant taken from ext_layout */
u32 variant = sonic_acl_fold_variant (ext_layout);
u32 v = crc32_u32 (crc32_u32 (variant, (variant & FOLD_VLAN) ? pkt_vlan : 0),
                   (variant & FOLD_VNI) ? pkt_vni : 0);
key->l4.port[0] = (v >> 16) & mask->l4.port[0];
key->l4.port[1] = (v & 0xffff) & mask->l4.port[1];
```

| | Separate borrowed bytes (5.6.2) | Folded slot |
|---|---|---|
| Space | Sum of the field widths | One slot for several fields |
| Partial masks (prefix, range, VLAN mask) | Supported, bitwise | Not supported; verify-only |
| Collisions | Only from coarse mask types | Also from the fold |
| Mask types | One per layout | One per layout and variant |
| Per-packet cost | Masked stores | One CRC per folded mask type (hardware CRC instruction) |

**Native fields are never folded.** Addresses, ports, protocol and
`lsb_of_sw_if_index` stay bitwise, for three reasons:

- tuplemerge's containment check and `relax_tuple()` depend on their
  bitwise layout;
- `fill_applied_hash_ace_kv()` computes their stored key as
  `match & mask` with no extension hook;
- prefixes and port ranges, the common case, can't be folded.

**Decision: not used for today's features.** Ingress port is native, and
outer VLAN is verify-only or uses the IPv4 pad. Folding is kept in
reserve for cases where several exact-match extension fields compete for
too little borrowed space, such as VLAN plus VNI on IPv6 rules. It
changes only `sonic_ext`'s `hash_mask()` and `hash_fill()`, and the
layout IDs; the ACL hook patch is the same as for separate borrowed bytes.

#### 5.6.9 Alternative: dynamic placement

Instead of hand-writing a layout for each kind of borrowing rule,
`hash_mask()` could place a rule's extension fields in whatever key bytes
that rule leaves free:

1. **Find the free bytes.** These are the bytes where the rule's upstream
   mask is 0, minus the bytes that are never borrowed (`lc_index`,
   `mask_type_index_lsb`, `is_ip6`, `l4_flags`).
2. **Place the fields deterministically.** Take the rule's extension
   fields in a fixed order, first fit. Keep 16-byte prefix fields at the
   start of a 16-byte half, so their masks stay prefix-shaped for
   `relax_tuple()`. Wider fields may be split across free ranges. Fields
   that don't fit stay verify-only.
3. **Intern the layout.** Look up the resulting descriptor list
   (field, key offset, width) in a `sonic_ext` table, adding it if new,
   and return its index as `ext_layout`. Entries are never freed, so an ID
   stays valid for as long as any mask type uses it; the table stays
   small, because it grows only with the number of distinct layouts.
4. **`hash_fill()`** looks up the descriptors for `ext_layout` and copies
   each field from `acl_ext_pkt_t` into the key at its offset, masked.

| | Fixed layouts (chosen) | Dynamic placement |
|---|---|---|
| Combining features in one rule (VNI + VLAN + ingress port) | Each combination designed by hand | Automatic, using whatever bytes are free |
| `hash_fill()` | Straight-line code per layout | Table-driven loop over field descriptors; a few more cycles per probe |
| Mask-type sharing | Rules with the same features share a layout | Rules with the same fields but different free bytes get different layouts; they usually also differ in their upstream masks |
| Debugging | Layout readable from the code | Layout printed from the table (`show sonic-ext acl-ext`) |
| Risk | Low | The placement function must be deterministic, and IDs must never be reused for a different layout |

**Decision: fixed layouts.** Only the VXLAN rewrite borrows bytes today;
outer VLAN is verify-only and ingress port is native. Dynamic placement
pays off once rules combine several borrowed fields. It changes only
`sonic_ext`; the ACL hook patch is the same.

#### 5.6.10 The per-packet tuple stays untouched

The per-packet tuple is also the stateful session key, so it must stay
exactly as upstream filled it. The session hash is computed from it in
`make_session_hash_xN()` before classification, session lookup compares
it in full, new sessions copy it, and reflect sessions derive the reverse
key from it. Writing an extension value into it would make sessions miss,
or be stored under a key that the reverse direction never produces. 0025
uses the same rule: the packet's `outer_vlan_id` shares space with
`mask_type_index_lsb`, which is written only into the temporary key.

`hash_lookup.c` asserts in debug builds that `hash_mask()` set bits only
where the upstream mask was 0, apart from native fields, and that it
returned a non-zero `ext_layout` if it borrowed any bytes. The ACL plugin
can check both itself, without knowing the layout.

---

## 6. sonic_ext Extension Module

New files under `vppbld/plugins/src/sonic_ext/`: `sonic_ext_acl.api`,
`acl_ext.c` (registration, pool, hooks), `acl_ext_api.c` (handlers),
`acl_ext.h` (extension layout, shared with sairedis through the generated
API header).

### 6.1 Binary API

```c
/* sonic_ext_acl.api */
option version = "1.0.0";

import "plugins/acl/acl_types.api";
import "vnet/ethernet/ethernet_types.api";

enum sonic_acl_ext_flags : u32
{
  SONIC_ACL_EXT_IN_PORT    = 0x1,
  SONIC_ACL_EXT_OUTER_VLAN = 0x2,
  SONIC_ACL_EXT_MIRROR     = 0x4,
  SONIC_ACL_EXT_VXLAN_INNER_SMAC = 0x8, /* see 7.1 */
};

typedef sonic_acl_ext
{
  vl_api_sonic_acl_ext_flags_t flags;  /* which fields below are valid */
  vl_api_interface_index_t in_sw_if_index;
  u16 outer_vlan_id;
  u16 outer_vlan_id_mask;
  vl_api_interface_index_t mirror_sw_if_index;
  u32 mirror_flags;                     /* SONIC_ACL_MIRROR_F_DEFERRED ... */
  /* SONIC_ACL_EXT_VXLAN_INNER_SMAC; a UDP destination port, if any, is in
   * the upstream rule */
  u32 vxlan_vni;
  u32 vxlan_vni_mask;                   /* 0 = any VNI */
  bool has_inner_src;
  bool has_inner_dst;
  vl_api_prefix_t inner_src;
  vl_api_prefix_t inner_dst;
  vl_api_mac_address_t inner_src_mac;   /* replacement inner source MAC */
  /* New features append fields here; only this file's CRCs change. */
};

typedef sonic_acl_rule
{
  vl_api_acl_rule_t rule;               /* upstream type, untouched */
  vl_api_sonic_acl_ext_t ext;
};

define sonic_acl_add_replace
{
  u32 client_index;
  u32 context;
  u32 acl_index;                        /* ~0 = create */
  string tag[64];
  u32 count;
  vl_api_sonic_acl_rule_t r[count];
};

define sonic_acl_add_replace_reply
{
  u32 context;
  u32 acl_index;
  i32 retval;
};

define sonic_acl_dump
{
  u32 client_index;
  u32 context;
  u32 acl_index;                        /* ~0 = all */
};

define sonic_acl_details
{
  u32 context;
  u32 acl_index;
  string tag[64];
  u32 count;
  vl_api_sonic_acl_rule_t r[count];
};
```

Phases 1–5 ship the API without the `SONIC_ACL_EXT_VXLAN_INNER_SMAC` flag
and the VXLAN fields; phase 6 appends them. Both flag types are declared
`enumflag`, so clients can combine bits. The C macros in `sonic_ext`'s
`acl_ext.h` are named `SONIC_ACL_F_*` and `SONIC_ACL_MIRROR_*`, so they
don't clash with the generated enum constants.

Binding ACLs to interfaces and deleting them still use upstream
`acl_interface_set_acl_list` and `acl_del`. No wrapper is needed, because
the ACL plugin calls `validate_bind` and `release` for those paths itself.

### 6.2 Add/Replace Handler and Atomicity

```
vl_api_sonic_acl_add_replace_t_handler (mp):
  for i in 0..count-1:
    rv = sonic_acl_ext_validate (&mp->r[i].rule, &mp->r[i].ext)
    if rv: reply rv; return
  for i in 0..count-1:
    rules[i] = mp->r[i].rule
    if mp->r[i].ext.flags == 0:
      ext[i] = { ~0, 0, 0 }
    else:
      ext[i].ext_index  = pool_get (sem->acl_exts)  ← decoded, host byte order
      ext[i].ext_flags  = sonic_acl_ext_to_acl_flags (ext)
                          (IN_PORT → MATCH|HASH, OUTER_VLAN → MATCH|NO_REFLECT,
                           MIRROR → ACTION,
                           VXLAN_INNER_SMAC → MATCH|HASH|ACTION|NO_REFLECT)
      ext[i].ext_fields = sonic_acl_ext_to_fields (ext)
                          (IN_PORT → RX_PORT, OUTER_VLAN → OUTER_VLAN,
                           VXLAN_INNER_SMAC → VXLAN)
  rv = acl_ext_add_list (count, rules[], ext, &acl_index, tag)
  if rv:
    free every ext[i].ext_index != ~0
  reply rv, acl_index
```

The handler installs exactly the rules it receives, in order: request rule
`i` is VPP rule `i` of the ACL. `sonic_ext` never adds, drops or reorders
rules. sairedis relies on this to read per-entry counters (see
[Section 8](#8-control-plane-sai-vpp-changes)): a SAI entry that needs
several VPP rules is expanded by sairedis into contiguous rules, and its
counter is the sum over them.

The handler isn't marked thread-safe, so VPP runs it with the worker
barrier held. Workers resume only after the rules, their `ext_index`
values, the hash entries and the context `ext_flags` are all in place, so
no packet ever sees a rule without its extension.

On replace, `acl_ext_add_list()` frees the old rule vector and calls
`release()` for each old `ext_index` under the same barrier.

Validation in `sonic_acl_ext_validate()` includes the checks that are
currently scattered through 0018, 0019 and 0025:

- `in_sw_if_index` is a valid interface;
- `outer_vlan_id` and `outer_vlan_id_mask` fit in 12 bits;
- the mirror flags are known, and a mirror extension requires `is_permit == 1`;
- a rule with a qualifier doesn't use `is_permit == 2` (permit+reflect);
- a VXLAN rewrite rule sets no upstream match field except an optional
  destination port, and a protocol of 17 if it has a destination port,
  else 0 (sairedis sets it, see 7.1). Outer
  prefixes and the source port are rejected, because their key bytes carry
  the inner IPs and the VNI. The rule has no other extension, a VNI and
  VNI mask within 24 bits, and inner prefixes of one family.

### 6.3 Extension Storage and Lifetime

```c
typedef struct
{
  u32 flags;                 /* SONIC_ACL_EXT_* */
  u32 in_sw_if_index;
  u16 outer_vlan_id;
  u16 outer_vlan_id_mask;
  u32 mirror_sw_if_index;
  u32 mirror_flags;
  /* SONIC_ACL_EXT_VXLAN_INNER_SMAC */
  u32 vxlan_vni;
  u32 vxlan_vni_mask;
  ip6_address_t inner_src, inner_src_mask;  /* layout of 7.1 */
  ip6_address_t inner_dst, inner_dst_mask;
  u8 inner_family;           /* 0 = any, 4, 6 */
  u8 inner_src_mac[6];
} sonic_acl_ext_entry_t;     /* sonic_ext_main.acl_exts: pool */
```

| Event | Effect on extensions |
|---|---|
| `sonic_acl_add_replace` create | New entries allocated and attached |
| `sonic_acl_add_replace` replace | New entries attached; old ones freed through `release()` |
| upstream `acl_add_replace` on an ACL with extensions | Old entries freed through `release()`; new rules have none; warning logged once per ACL |
| upstream `acl_del` | Entries freed through `release()` |
| `sonic_ext` not loaded | `acl_ext_register()` never called; `ext_index` is always `~0`; ACL plugin behaves exactly like upstream |

Because each entry belongs to exactly one rule and is freed by the ACL
plugin when that rule goes away, there is no `(acl_index, rule_index)`
bookkeeping in `sonic_ext` and no stale entry after a replace.

### 6.4 Bind-Time Validation

`acl_ext_validate_acl_vec()` runs before a bind
(`acl_interface_set_inout_acl_list()`, both directions of
`acl_interface_set_acl_list` first), before `set_acl_vec_for_context()` for
other users' contexts, and before a replace of an ACL that is already bound,
for every context that uses it. It changes nothing on failure. The ACL
plugin itself rejects a context that mixes an `ACL_EXT_F_MATCH` or
`ACL_EXT_F_NO_REFLECT` rule with any permit+reflect rule, in any ACL of
that direction (currently in 0025's `lookup_context.c`); it needs the whole
list, which a per-rule hook doesn't see. `validate_bind()` then runs per
extended rule, and `sonic_ext` rejects:

- `SONIC_ACL_EXT_IN_PORT` on an egress binding, where the ingress port is
  not meaningful;
- deferred mirror on an egress binding;
- `SONIC_ACL_EXT_VXLAN_INNER_SMAC` on an ingress binding. The rewrite is
  an egress action, as in 0030.

### 6.5 CLI and Dump

- `show acl-plugin acl` appends the output of `format()` for rules that
  have an extension, for example `in-port Ethernet0 outer-vlan 100/0xfff`.
- `show sonic-ext acl-ext` prints the pool size and per-feature rule
  counts.
- `sonic_acl_dump` uses `acl_ext_get_list()` and fills in `ext` from the
  pool. Rules are installed as sent, so the dump round-trips what sairedis
  sent, rule for rule. Upstream `acl_dump` keeps working and shows the same
  rules without their extensions.

### 6.6 Fallback Without sonic_ext

The ACL plugin with the hook patch behaves as upstream whenever no hooks
are registered:

| Case | ACL plugin | Rules with extensions |
|---|---|---|
| `sonic_ext` not loaded | `acl_ext_register()` never called | None can exist: only `sonic_acl_add_replace` sets `ext_index`, and that message isn't registered |
| `sonic_ext` loaded, ACL extensions disabled (`sonic-ext { acl-ext off }` in startup.conf; a VPP-owned entry in `foreach_sonic_ext_feature`, so `show sonic-ext` and `sonic_ext_feature_get` report it) | `sonic_ext` doesn't register hooks | `sonic_acl_add_replace` accepts rules with `ext.flags == 0` and rejects any rule with an extension (`VNET_API_ERROR_FEATURE_DISABLED`) |
| ACL plugin not loaded | n/a | `vlib_get_plugin_symbol()` returns NULL; `sonic_ext` logs a warning and rejects `sonic_acl_add_replace` |

Invariants that make this safe:

- `acl_ext_add_list()` fails if a caller passes extensions and no hooks
  are registered. A rule with non-zero `ext_flags` therefore implies
  registered hooks, and the dataplane needs no NULL check on the hook
  pointers (debug builds `ASSERT` it).
- There is no unregister. VPP loads plugins only at startup, so the hooks
  live as long as the process.
- With no hooks, every rule has `ext_flags == 0` and every context has
  `ext_flags == 0`, so no hook call site runs. What remains is one
  predicted branch per packet, 8 bytes more per `acl_rule_t`, and the
  unused 16 KiB `ext_pkts[]` array per worker.

**sairedis** treats the `sonic_ext_acl` API as optional, like the NAT and
subnet-decap APIs today (`*_msg_id_base == (u16) ~0` when the plugin isn't
loaded):

- ACLs whose rules carry no SONiC fields are sent with upstream
  `acl_add_replace`, so ordinary ACLs keep working.
- ACL entries that need an extension fail with `SAI_STATUS_NOT_SUPPORTED`.
  sairedis must not drop the field and program the rule without it,
  because a rule without its qualifier matches more traffic than intended:
  a deny scoped to VLAN 100 would become a deny on every VLAN.

---

## 7. Migrating Existing ACL Patches

| Patch | After migration | Hook flags |
|---|---|---|
| 0018 ingress port | `SONIC_ACL_EXT_IN_PORT`; port compare in `match()`, including the bridged sub-interface case from 0025's `acl_match_in_interface()`; `fill()` resolves the bridged parent once per packet into `rx_sup_sw_if_index` instead of once per candidate rule, and sets `ACL_EXT_PKT_F_FORCE_LINEAR` as 0025 forces linear matching today; low 16 bits into the `l4.lsb_of_sw_if_index` mask through `hash_mask`, as a native field (the tuple already carries the RX interface, so `ext_layout` is 0 and there is no `hash_fill`) | `MATCH \| HASH` |
| 0019 mirror | `SONIC_ACL_EXT_MIRROR`; rule becomes plain `is_permit = 1`. `action()` does both the deferred stamp and the immediate clone, including the `VNET_BUFFER_F_SPAN_CLONE` guard, the interface liveness check and the L2 rewind. `acl_register_deferred_mirror_stamp()` goes away | `ACTION` |
| 0025 outer VLAN | `SONIC_ACL_EXT_OUTER_VLAN`; `outer_vlan.h` moves to `sonic_ext`; `fill()` computes the VLAN (PVID, post-VTR QinQ) into `acl_ext_pkt_t`; `match()` compares under the mask. `fa_packet_info_t` returns to upstream layout | `MATCH \| NO_REFLECT` |
| 0030 VXLAN rewrite (PR #358) | `SONIC_ACL_EXT_VXLAN_INNER_SMAC`; one lookup in the egress ACL node. `fill()` accepts only VXLAN packets (outer UDP, I flag set, complete headers); a UDP destination port is matched only if the SONiC rule configures one; and the key carries the VNI and inner IPs in bytes the rule doesn't otherwise use. `action()` rewrites the inner source MAC. See [Section 7.1](#71-patch-0030-vxlan-inner-source-mac-rewrite) | `MATCH \| HASH \| ACTION \| NO_REFLECT` |

`test/test_acl_outer_vlan.py` from 0025 and the VXLAN rewrite tests from
PR #358 move to `vppbld/plugins/tests/sonic_ext/` and are rewritten against
`sonic_acl_add_replace`.

### 7.1 Patch 0030: VXLAN Inner Source MAC Rewrite

**What 0030 does.** PR #358 adds a `SET_INNER_SRC_MAC` rule action for
egress VXLAN traffic. A rewrite rule's prefixes refer to the inner IP
header, and it carries a VNI, a VNI mask and the replacement MAC. In the
dataplane:

- Rewrite rules sit in the port's egress ACL list together with the
  ordinary rules, so they share one lookup context.
- Every packet gets the normal lookup on its outer headers. For a VXLAN
  packet in an egress context with rewrite rules, the node builds a
  second tuple (inner IPs in the address fields, VNI in the port fields,
  an `is_vxlan_inner` bit) and runs a second lookup in the same context.
  It applies the rewrite if that match comes before the outer match by
  ACL position and rule index.
- `is_vxlan_inner` is in every rule's mask, to keep outer rules and
  rewrite rules from matching each other's tuples.
- Contexts with rewrite rules skip the session fast path.
- A packet counts as VXLAN only if its UDP destination port is
  registered to `vxlan4-input` / `vxlan6-input`. On a transit switch that
  doesn't terminate VXLAN, or terminates it on a different port, nothing
  is registered and the rewrite never happens.
- It patches `acl_types.api`, `acl.c`, `hash_lookup.c`,
  `public_inlines.h`, `fa_node.h` and `dataplane_node.c`, and adds
  `vxlan_rewrite.h`.

**After migration: one lookup.** A rewrite rule becomes an extended rule
in the same egress list. Its hash key carries the inner fields in bytes
that the rule doesn't otherwise use, so the ordinary lookup on the outer
tuple finds rewrite rules and ordinary rules in one pass, with first match
as usual. There's no second lookup, no `is_vxlan_inner` bit, no winner
comparison, and no ACL plugin change beyond the hook patch.

#### Rule derivation

sairedis translates the SONiC ACL rule as it does any other rule. The
VXLAN fields (VNI, inner IPs, replacement MAC) go into a
`SONIC_ACL_EXT_VXLAN_INNER_SMAC` extension. A destination port from the
SONiC rule (`L4_DST_PORT`, `SAI_ACL_ENTRY_ATTR_FIELD_L4_DST_PORT`) goes into
the upstream rule's destination port range, through the existing
translation. sairedis matches no field that isn't in the SONiC rule. Like
any rule without an outer family, the entry is expanded by sairedis, in
`expandAclRuleVariants()`, into two adjacent VPP rules, one per outer
family, each with its own copy of the extension. This keeps the rule order,
and keeps the entry on a contiguous range of VPP rules for its counter.
`sonic_ext` installs both as sent. The outer and inner families are
independent (an outer IPv6 tunnel can carry inner IPv4, and the reverse),
so the inner IP fields go only into the extension and don't decide the
outer family; both outer rules are always emitted, whatever the inner
family:

| VPP rule field | Value | Reason |
|---|---|---|
| `is_ipv6` | 0 in the first rule, 1 in the second | A rule only matches packets of its own outer family |
| Source and destination prefix | `0/0` | Outer addresses aren't matched, which frees the address area |
| `proto` | 17 if the SONiC rule has a destination port, else 0 | `fill()` already requires outer UDP. Upstream compares ports only for rules that set a protocol, so 17 is needed only to make the configured port count. sairedis sets 17 here instead of fanning a port-only entry out into a TCP and a UDP rule, as it does for other rules |
| Source port | 0–65535 | The VXLAN source port is flow entropy; a zero mask frees `l4.port[0]` |
| Destination port | As configured in the SONiC rule; 0–65535 if not configured | A native field when present |
| `is_permit` | 1 | Rewrite, then permit, as in 0030 |
| `ext_flags` | `MATCH \| HASH \| ACTION \| NO_REFLECT` | |
| `ext_fields` | `SONIC_ACL_FIELD_VNI` | |

So a rewrite rule only ever matches a packet that `fill()` accepted as
VXLAN (outer UDP, the I flag set, complete headers), plus whatever the
SONiC rule defines: VNI, inner IPs, and the UDP destination port if one
is configured. Neither the outer protocol nor the I flag needs to be in
the key: a packet that fails those checks has no valid VXLAN field, so
`hash_fill()` skips the rewrite mask types and `match()` rejects the rule
in the linear matcher. Nothing depends on whether this switch
terminates VXLAN, or on which port its own `vxlan-input` registered, so
the rewrite also works on a transit switch.

Without a destination port, any outer UDP packet whose payload parses as a
VXLAN header with the I flag set, followed by an inner Ethernet and IP
header, is a candidate. The VNI and inner IPs then decide. Configuring
`L4_DST_PORT` narrows the rule to real VXLAN traffic, and is recommended
when the rule has no VNI or inner prefix.

#### Key layout in a rewrite mask type

The layout ID is `SONIC_ACL_LAYOUT_VXLAN`:

| Key bytes | Packet value | Rule mask |
|---|---|---|
| `ip6_addr[0]` (address area bytes 0–15) | Inner source: IPv6, or IPv4 in bytes 0–3 followed by zeros | Inner source prefix, or 0 |
| `ip6_addr[1]` (bytes 16–31) | Inner destination, same layout | Inner destination prefix, or 0 |
| `l4.port[0]` | VNI bits 0–15 | VNI mask bits 0–15 |
| `l4.port[1]` | Outer UDP destination port (native, upstream) | `0xffff` if the rule has a destination port, else 0 |
| `l4.proto` | Outer protocol (native, upstream) | `0xff` if the rule has a destination port, else 0 |
| `l4.lsb_of_sw_if_index` | Bit 14: inner header is IPv6; bits 0–7: VNI bits 16–23 | Bit 14 if the rule has an inner prefix; VNI mask bits 16–23 |

- **One layout for both outer families.** The address area is the same 32
  bytes in both (for an outer IPv4 rule it overlays `l3_zero_pad` and
  `ip4_addr`), so both rule copies use one layout. All four combinations
  of outer and inner family keep prefixes and VNI masks in the hash.
- **No valid bit in the key.** If `fill()` didn't accept the packet as
  VXLAN, `hash_fill()` returns 0 and the mask type is skipped, so the key
  never has to encode "not VXLAN".
- **Prefix-shaped masks.** An inner IPv4 address sits at the start of its
  16-byte half, so its mask is prefix-shaped. `relax_tuple()` shortens it
  like any prefix, and its `/128 → /64` rule doesn't collapse an inner
  `/32`.
- **Family bit.** The inner-family bit stops an inner IPv4 rule from
  hitting an inner IPv6 packet whose first bytes happen to match.
- **No clash with outer VLAN.** `SONIC_ACL_LAYOUT_OUTER_VLAN` covers some of
  the same bytes, but a rewrite rule can't carry an outer VLAN, and the
  equal-layout rule keeps the two in separate mask types.

#### fill()

When `ctx_fields` includes `SONIC_ACL_FIELD_VNI`, `fill()` runs 0030's
parser, moved into `sonic_ext` as `vxlan_inner.h`. It starts at the same
outer offset as 0030: the Ethernet header size on the L2 path,
`vnet_buffer (b)->ip.save_rewrite_length` on the routed path. The packet
must have:

1. an outer IPv4 header that isn't a fragment, or an IPv6 header, with UDP
   as the next protocol;
2. a consistent UDP length, and a buffer holding UDP, the 8-byte VXLAN
   header, the inner Ethernet header with any VLAN tags, and the inner IP
   header;
3. the VXLAN I flag set.

There's no UDP port check, which replaces 0030's `vxlan-input`
registration check. The destination port, when configured, is matched by
the rule. `fill()` therefore parses every outer UDP packet in a context
with rewrite rules. That's a few bounds checks and loads per packet.

`fill()` then stores the VNI, the inner addresses in the layout above, the
inner family, and the UDP and inner Ethernet offsets, and sets
`SONIC_ACL_FIELD_VNI` in `valid`. If any check fails, the bit stays
clear and no rewrite rule can match the packet.

#### hash_mask() and hash_fill()

```c
/* hash_mask(), rule side. Stored values are pre-masked. */
mask->ip6_addr[0] = e->inner_src_mask;  match->ip6_addr[0] = e->inner_src;
mask->ip6_addr[1] = e->inner_dst_mask;  match->ip6_addr[1] = e->inner_dst;
mask->l4.port[0]  = e->vxlan_vni_mask & 0xffff;
match->l4.port[0] = e->vxlan_vni & 0xffff;
mask->l4.lsb_of_sw_if_index =
  (e->inner_family ? 0x4000 : 0) | (e->vxlan_vni_mask >> 16);
match->l4.lsb_of_sw_if_index =
  (e->inner_family == 6 ? 0x4000 : 0) | (e->vxlan_vni >> 16);
return SONIC_ACL_LAYOUT_VXLAN;

/* hash_fill(), packet side */
static int
sonic_acl_vxlan_hash_fill (const sonic_acl_ext_pkt_t *sp,
                           const fa_5tuple_t *mask, fa_5tuple_t *key)
{
  if (!(sp->valid & SONIC_ACL_FIELD_VNI))
    return 0;
  for (int i = 0; i < 2; i++)
    {
      key->ip6_addr[0].as_u64[i] =
        sp->vxlan_inner_src.as_u64[i] & mask->ip6_addr[0].as_u64[i];
      key->ip6_addr[1].as_u64[i] =
        sp->vxlan_inner_dst.as_u64[i] & mask->ip6_addr[1].as_u64[i];
    }
  key->l4.port[0] = (sp->vxlan_vni & 0xffff) & mask->l4.port[0];
  key->l4.lsb_of_sw_if_index =
    ((sp->vxlan_inner_is_ip6 ? 0x4000 : 0) | (sp->vxlan_vni >> 16)) &
    mask->l4.lsb_of_sw_if_index;
  return 1;
}
```

`hash_mask()` touches none of the bits the upstream mask sets
(for a rule with a destination port: `proto`, `l4.port[1]`, `l4_valid`,
`is_nonfirst_fragment`), so the
debug assertion in [Section 5.6.10](#5610-the-per-packet-tuple-stays-untouched)
holds.

#### match() and action()

Upstream checks the outer family before `match()`. For a rule with a
destination port, it also checks `proto == 17` before `match()` and the
port after it. `match()` checks the rest, in both matchers:

- `SONIC_ACL_FIELD_VNI` is valid. This covers outer UDP, the I flag and
  complete headers, and also rejects non-first fragments, which `fill()`
  never accepts, and callers with `pw->ext_cur_pkt == NULL`;
- `(vni ^ e->vxlan_vni) & e->vxlan_vni_mask == 0`;
- the inner family, if the rule has an inner prefix, and the masked inner
  source and destination.

`action()` runs only for the winning rule, after a rule lookup. It reads
the offsets that `fill()` stored from its `pkt` argument (see
[Section 5.4](#54-per-packet-extension-data) for its lifetime), and checks
`SONIC_ACL_FIELD_VNI` in `pkt->valid` before using them. The offsets are
valid because `current_data` doesn't move between pass 1 and the action. It
updates the outer UDP checksum incrementally unless the checksum is 0 or
offloaded, writes the new inner source MAC (0030's
`acl_vxlan_rewrite_inner_src_mac()`), and returns 1. Matched rewrite rules
show up in the per-rule ACL counters like any other rule. The SAI entry's
counter sums its two outer-family rules, through the existing
base index and rule count that sairedis keeps per entry.

#### Behavior compared with 0030

| | 0030 | One lookup |
|---|---|---|
| Lookups per VXLAN packet | 2 (outer, then inner) | 1 |
| Lookups per non-VXLAN packet | 1 | 1; rewrite mask types are skipped |
| VXLAN detection | UDP destination port registered to `vxlan-input` | Outer UDP plus the VXLAN I flag, plus the UDP destination port if the SONiC rule configures one; works on a transit switch |
| VXLAN I flag | Checked by the parser | Checked by `fill()`; a packet without it never reaches the rewrite rules |
| VNI | Bitwise mask | Bitwise mask, in the hash |
| Inner IPv6 | Supported | Supported, in the hash, under either outer family |
| Session fast path | Off for contexts with rewrite rules | Off for contexts with `MATCH` rules; no cost today, because SONiC creates no sessions |
| Order against other rules | First match across both lookups, by winner comparison | First match in one lookup |
| ACL plugin changes | About 10 files, including `acl_types.api` | None beyond the hook patch |

**Semantics.** A rewrite rule is an ordinary member of the port's egress
list, so first match decides. If a rewrite rule matches first, the packet
is rewritten and permitted, and later rules aren't evaluated. If an
earlier rule matches, there is no rewrite. That is 0030's result as well.
It relies on SONiC not programming contradicting actions for the same
traffic in different tables bound to one port. With SAI `PARALLEL` table
groups, the outcome of contradicting actions is undefined anyway.

#### Control plane

sairedis maps `SAI_ACL_ENTRY_ATTR_FIELD_TUNNEL_VNI`,
`SAI_ACL_ENTRY_ATTR_FIELD_INNER_SRC_IP` / `_INNER_SRC_IPV6`,
`SAI_ACL_ENTRY_ATTR_FIELD_INNER_DST_IP` / `_INNER_DST_IPV6` and
`SAI_ACL_ENTRY_ATTR_ACTION_SET_INNER_SRC_MAC` into the extension. Fields
the rule doesn't configure are left unset. `SAI_ACL_ENTRY_ATTR_FIELD_L4_DST_PORT`,
if configured, goes into the upstream destination port range as it does
for any rule. sairedis doesn't add a UDP port or any other match field of
its own; it only splits the entry by outer family and sets `proto` to 17
when a port is configured, as described above. The outer UDP and I flag
requirements come from `fill()`, not from rule fields.

#### Alternatives considered

1. **A separate `sonic_ext` node with its own lookup context.** A node on
   `ip4-output` / `ip6-output`, after `acl-plugin-out-*-fa`, builds a
   tuple from the inner IPs and the VNI and calls
   `acl_plugin_match_5tuple_inline()` on a context it owns, then runs the
   same `action()`. It keeps the rewrite table independent of the port's
   other tables, and leaves ordinary contexts untouched. But it adds a
   second lookup and a feature node for VXLAN packets, plus its own
   per-port binding (feature enable and a lookup context per port). It is
   kept as a fallback if the one-lookup form turns out to be costly on
   ports with large ordinary ACLs.
2. **A second lookup context inside the ACL node,** through an
   "alternate tuple" hook. Rejected: it adds per-interface state, bind
   plumbing and call sites in `dataplane_node.c`, the file upstream
   changes most, for a single user.
3. **Keep 0030.** Rejected: two lookups, `acl_types.api` changes, and no
   rewrite on a transit switch.

---

## 8. Control Plane: SAI-VPP Changes

**`src/sonic-sairedis/vslib/vpp/vppxlate/SaiVppXlate.[ch]`**

- `vpp_acl_rule_t` keeps `in_hwif_name` and `outer_vlan_id[_mask]`. The
  packed `mirror_action` and `VPP_ACL_ACTION_PERMIT_MIRROR` are replaced by
  `mirror`, `mirror_sw_if_index` and `mirror_flags`
  (`VPP_ACL_MIRROR_F_DEFERRED`); a mirror rule is a plain permit.
- `vpp_acl_add_replace()` sends `sonic_acl_add_replace`. Each rule maps to
  `rule` (upstream fields) plus `ext`, whose flags are set only for the
  fields in use; the ext is zeroed first, since the message allocator
  clears only the fixed part. Without the API (see
  [Section 6.6](#66-fallback-without-sonic_ext)) it sends upstream
  `acl_add_replace` if no rule needs an extension, and otherwise returns
  `-ENOTSUP`, which the SAI layer reports as `SAI_STATUS_NOT_SUPPORTED`.
- `vpp_sonic_acl_dump()` is deferred until a consumer (warm-boot
  reconciliation) needs it.
- Interface binding and ACL delete keep using the existing calls.

**`src/sonic-sairedis/vslib/vpp/SwitchVppAcl.cpp`**

- No change in attribute translation for existing features.
- Remove the encoding of mirror destination and flags into one packed
  `mirror_action` word. The extension has separate fields.
- An egress table already drops `IN_PORTS` entries. It now also clears the
  deferred flag of `MIRROR_EGRESS` entries, because VPP rejects a deferred
  mirror on an egress binding (NEG-02): there the ACL node already sees the
  post-rewrite packet, so an immediate clone gives the same copy, and only
  ingress deferred mirrors count toward enabling `sonic-ext-egress-mirror`.
- VXLAN rewrite entries: map the tunnel VNI, inner IP and
  `ACTION_SET_INNER_SRC_MAC` attributes into
  `SONIC_ACL_EXT_VXLAN_INNER_SMAC`. A configured `L4_DST_PORT` uses the
  existing upstream translation with `proto` 17. `expandAclRuleVariants()`
  splits the entry into an outer IPv4 and an outer IPv6 rule, each with
  the extension (see
  [Section 7.1](#71-patch-0030-vxlan-inner-source-mac-rewrite)).
  The existing translation treats inner IP fields as outer fields in three
  places, and each must change for rewrite tables and entries:
  - **Table-level family.** `acl_table_get_ip_version()` counts
    `SAI_ACL_TABLE_ATTR_FIELD_INNER_SRC_IP` / `_INNER_DST_IP` as IPv4 and
    their IPv6 variants as IPv6. A rewrite table that enables only inner
    IPv4 fields would get `has_v4 = 1, has_v6 = 0`, and
    `expandAclRuleVariants()` would emit only the outer IPv4 rule for an
    entry with no outer family. For a rewrite table, the inner fields don't
    count toward the table's family, so the table admits both outer
    families.
  - **Entry-level family.** `getAclRuleIpFamily()` treats the inner entry
    fields the same way. For a rewrite entry they are excluded, so an inner
    IPv4 prefix still gets an outer IPv6 rule and vice versa.
  - **Prefix mapping.** `acl_ip_field_to_vpp_acl()` writes
    `INNER_SRC_IP` / `INNER_DST_IP` (and the IPv6 variants) into the VPP
    rule's outer `src_prefix` / `dst_prefix`. For a rewrite entry they go
    into the extension; the outer prefixes stay `0/0`, as `sonic_ext`
    validation requires.

  The current behavior serves the tunnel-termination and regular ACL
  tables, so the change is scoped to rewrite tables (action list includes
  `SET_INNER_SRC_MAC`) and rewrite entries (`ACTION_SET_INNER_SRC_MAC`).
  `proto` 17 is set before `expandAclRuleVariants()`, so the port-only
  TCP/UDP fan-out doesn't add a TCP rule.

  The table-field classification moves out of `acl_table_get_ip_version()`,
  which reads the table through `get_max()`, into a free function in
  `SwitchVppAclRules.cpp` that takes the attribute list, like
  `getAclRuleIpFamily()`. A `TestSwitchVppAclRules` case then covers the
  whole translation step: a rewrite table with only inner IPv4 fields and
  an entry with an inner IPv4 prefix, a VNI and `L4_DST_PORT` must produce
  exactly two rules, outer IPv4 then outer IPv6, each with outer prefixes
  `0/0`, `proto` 17, the configured port, and the inner prefix in its
  extension. The VPP dual-stack test (EXT-11) can't check this, because it
  programs VPP directly.
- **Counters.** All expansion stays in sairedis. An entry's VPP rules are
  contiguous from `vpp_rule_base_index`, and `getAclEntryStats()` sums the
  per-rule counters over `num_rules`. This already covers the IPv4/IPv6,
  TCP/UDP and `IN_PORTS` fan-outs. It holds because VPP installs the rules
  of `sonic_acl_add_replace` one to one and in order
  ([Section 6.2](#62-addreplace-handler-and-atomicity)). A design in which
  `sonic_ext` expanded rules itself would shift the indices of the
  expanded entry and of every later entry in the ACL, and sairedis would
  report wrong counters for them.

**Version coupling**

sairedis and the VPP package already move in lockstep through
`VPP_VERSION`. After this change, only `sonic_ext_acl.api` CRCs couple
them for ACL features. Upstream `acl_types.api` stays at upstream's
version.

---

## 9. Performance

These are estimates from code reading; [Section 12](#12-test-plan)
describes how to measure them.

**Bindings with no extended rules.** The only new per-packet work is one
test of `ctx->ext_flags`, in the lookup-context entry the node already
reads. The branch is always predicted correctly. Expected cost: not
measurable.

**Bindings with extended rules.**

| Cost | Size | Notes |
|---|---|---|
| `fill()` | once per packet, indirect call plus the parse | Parses only the fields the bound rules need; the VLAN parse is the same work 0025 does today |
| `match()` per candidate | indirect call plus one pool load | 5 to 20 cycles per checked rule; the compiler can't inline it |
| `action()` | once per packet whose winning rule has an action | Mirror clone cost dominates |
| `ext_pkts[]` | 64 bytes per packet, 16 KiB per worker | Written and read within one frame, stays in L1/L2 |
| VXLAN rewrite | `fill()` parse of every outer UDP packet in contexts with rewrite rules; at least one more mask type for the rewrite layout | Packets that aren't VXLAN skip the rewrite mask types (`hash_fill()` returns 0); see [Section 7.1](#71-patch-0030-vxlan-inner-source-mac-rewrite) |

Against a typical ACL hash lookup of about 100 to 200 cycles per packet,
expect a few percent slower on extended bindings.

**Collision walks.** A verify-only qualifier makes rules that differ only
in that qualifier share one hash entry. Outer VLAN is unchanged from
0025. Ingress port keeps its hash contribution through `ACL_EXT_F_HASH`.
Any new high-cardinality qualifier should use `ACL_EXT_F_HASH` as well.

**Control plane.** The wrapper handler adds validation and pool allocation
per rule. Both are negligible compared to building the ACL's hash entries.
Barrier hold time is unchanged, because it is still a single API handler.

---

## 10. Rebase Impact

| | Today (0018 + 0019 + 0025, plus 0030 if merged) | With this design |
|---|---|---|
| ACL patches | 3, about 1,550 lines, overlapping; 4 with 0030 | 1, estimated 300 to 400 lines |
| `.api` files patched | `acl_types.api` (3 times; 4 with 0030) | none |
| ACL files touched | 12 | 10, including the new `acl_ext.h` |
| ACL patch changes per new SONiC ACL feature | yes | no, unless a new hook type is needed |
| Conflict surface | rule copy, API types, matchers, mask build, contexts, dataplane | a few call sites behind `ext_flags` checks |

The remaining patch changes only stable, narrow places:

- three fields in `acl_rule_t`, and their OR in the ACL and the context;
- one array in per-worker data;
- around six call sites;
- three exported functions;
- an opaque layout ID on hash rules and mask types, used by tuplemerge's
  placement and identity checks.

The tuplemerge part (layout-ID equality and the pad-subset comparison in
`first_mask_contains_second_mask()` and `find_mask_type_index()`) is the
only piece inside upstream's mask logic. It is needed only if an
extension borrows key bytes. The 0030 migration borrows key bytes, so it
requires this part. Without it, the VXLAN rewrite could still work with
the inner fields verify-only, at the cost of a collision walk over every
rewrite rule for each VXLAN packet.

---

## 11. File Change Summary

| File | Change |
|---|---|
| `vppbld/patches/0016-acl-sonic-extension-hooks.patch` | **New**: hooks, exports, `acl_ext.h` |
| `vppbld/patches/0018-*.patch`, `0019-*.patch`, `0025-acl-*.patch` | **Removed** |
| `vppbld/patches/0030-acl-rewrite-vxlan-inner-source-mac.patch` (PR #358) | **Not merged**; replaced by the extension in [Section 7.1](#71-patch-0030-vxlan-inner-source-mac-rewrite) |
| `vppbld/patches/series` | Replace three entries with one |
| `rules/vpp.mk` | Bump `VPP_VERSION` |
| `vppbld/plugins/src/sonic_ext/sonic_ext_acl.api` | **New** API |
| `vppbld/plugins/src/sonic_ext/acl_ext.[ch]` | **New**: registration, pool, `fill` / `match` / `action` / `hash_*` / `validate_bind` / `release` |
| `vppbld/plugins/src/sonic_ext/acl_ext_api.c` | **New**: `sonic_acl_add_replace`, `sonic_acl_dump` handlers |
| `vppbld/plugins/src/sonic_ext/outer_vlan.h` | Moved from 0025 |
| `vppbld/plugins/src/sonic_ext/vxlan_inner.h` | From PR #358's `vxlan_rewrite.h`: VXLAN parser without the `vxlan-input` registration check, and the inner MAC rewrite with incremental UDP checksum |
| `vppbld/plugins/src/sonic_ext/sonic_ext.c` | Replace deferred-mirror registration with `acl_ext_register()` at main-loop enter; keep the deferred stamp logic, now called from `action()` |
| `vppbld/plugins/src/sonic_ext/sonic_ext.h` | `acl-ext` startup feature; extension pool and resolved ACL plugin symbols |
| `vppbld/plugins/src/sonic_ext/acl_ext.c` | Also `show sonic-ext acl-ext` |
| `vppbld/plugins/src/sonic_ext/CMakeLists.txt` | Add new sources and API file |
| `vppbld/plugins/tests/sonic_ext/test_sonic_acl_ext.py` | **New**; absorbs `test_acl_outer_vlan.py` |
| `vppbld/plugins/tests/sonic_ext/test_sonic_ext_everflow.py`, `test_native_vlan_filter.py`, `test_sonic_ext_trim.py` | Use `sonic_acl_add_replace` |
| `src/sonic-sairedis/vslib/vpp/vppxlate/SaiVppXlate.[ch]` | Use `sonic_acl_add_replace`, upstream `acl_add_replace` when the API is absent; unpacked mirror fields |
| `src/sonic-sairedis/vslib/vpp/SwitchVppAcl.cpp` | Drop packed `mirror_action` encoding; phase 6: map VXLAN rewrite attributes and split the entry into outer IPv4 and IPv6 rules |
| `src/sonic-sairedis/unittest/vslib/TestSwitchVppAclRules.cpp` | Unpacked mirror fields; phase 6: rewrite table with only inner IPv4 fields expands into outer IPv4 and IPv6 rules |

---

## 12. Test Plan

### 12.1 Functional (VPP `make test`, sonic_ext test dir)

| ID | Description | Expected |
|---|---|---|
| EXT-01 | Rule with `IN_PORT`, hash and linear matching modes | Matches only on the given port, including a bridged sub-interface |
| EXT-02 | 1,000 rules differing only in `IN_PORT` | Hash entries distinct (`show acl-plugin tables`), no collision walk |
| EXT-03 | Outer VLAN rules: tagged, PVID untagged, QinQ post-VTR, mask 0 | Same results as the current `test_acl_outer_vlan.py` |
| EXT-04 | Mirror, deferred and immediate, ingress | Clone produced once; `SPAN_CLONE` guard holds; dead mirror interface skipped |
| EXT-05 | Earlier upstream deny before a later extended permit | Earlier rule wins |
| EXT-06 | Replace an ACL with different extensions while traffic runs | No packet matches the new rules without their extension; pool size steady |
| EXT-07 | Upstream `acl_add_replace` on an ACL with extensions | Extensions released, warning logged, rules behave as upstream |
| EXT-08 | `acl_del` of an extended ACL | Pool returns to its previous size |
| EXT-09 | `sonic_acl_dump` after add and replace | Round-trips all fields |
| EXT-10 | Random rule sets mixing native, borrowed-byte and plain rules (including TCP-port rules next to `proto == 0` borrowed-port rules, any-port UDP rules next to VXLAN rewrite rules, and rewrite rules under both outer families with inner IPv4 and IPv6 prefixes and VNI masks) and random packets; classify each packet with hash matching and with linear matching | Identical ACL index, rule index and action for every packet; tuplemerge never mixes `ext_layout` values in one mask type |
| EXT-11 | VXLAN rewrite on egress: all four outer/inner family combinations (a rule with an inner IPv4 prefix also matches under outer IPv6, and the reverse), inner VLAN tags, exact VNI, VNI mask, any VNI, inner prefix and no inner prefix | Inner source MAC replaced only on matching packets; outer UDP checksum valid (zero, computed and offloaded cases); rule counter increments; `sonic_acl_dump` returns the rules as sent; the SAI entry counter sums outer IPv4 and IPv6 hits |
| EXT-12 | VXLAN rewrite on a switch with no local VTEP (`vxlan-input` not registered); rules with and without `L4_DST_PORT`; VXLAN on 4789 and on another port | Rewrite applies to transit VXLAN. A rule with `L4_DST_PORT` matches only that port; a rule without it matches VXLAN on any UDP port |
| EXT-13 | Packets that must not be rewritten: VXLAN with the I flag clear, plain UDP to the VXLAN port with too short a payload, other UDP and TCP traffic, non-first IPv4 fragments of a VXLAN packet | No rewrite; ordinary rules in the same list still match as before |
| EXT-14 | Rewrite rule before and after an ordinary rule that matches the same VXLAN packet | First match wins in both orders, same as PR #358 |
| EXT-15 | Forced collision split: `acl-plugin { tuple merge split threshold 2 }`, nested source prefixes that collide in the shortest prefix's relaxed mask type, mixing VLAN, ingress-port and plain rules (phase 6: rewrite rules too); classify packets with hash and linear matching | The rules occupy more than one mask type after the split; identical rule hit, counters and forwarding in both modes; the hit is counted on the hash path. Implemented in phases 1–5 as `TestSonicAclExtSplit` |

### 12.2 Negative

| ID | Description | Expected |
|---|---|---|
| NEG-01 | Qualifier rule plus permit+reflect in the same binding | `validate_bind` rejects the binding |
| NEG-02 | `IN_PORT` or deferred mirror on an egress binding | Rejected |
| NEG-03 | Invalid VLAN, unknown interface, unknown mirror flag | `sonic_acl_add_replace` fails; no ACL created; no pool leak |
| NEG-04 | `sonic_ext` plugin disabled | Upstream ACL tests pass; `sonic_acl_*` messages absent |
| NEG-05 | Another plugin calls `acl_plugin_match_5tuple` on a context with a qualifier rule | That rule does not match (fail-closed) |
| NEG-06 | VXLAN rewrite rule with outer prefixes, a source port, a protocol other than 17, an outer VLAN or ingress port, a VNI above 24 bits, or mixed inner families | `sonic_acl_add_replace` fails; no ACL created |
| NEG-07 | ACL with a VXLAN rewrite rule bound on ingress | `validate_bind` rejects the binding |

### 12.3 Regression and Performance

- Upstream `test/test_acl_plugin*.py` pass unchanged.
- sonic-mgmt `acl`, `everflow` and `vlan` suites pass on VPP KVM.
- `show runtime` clocks per packet on `acl-plugin-in-ip4-fa` and
  `acl-plugin-out-ip4-fa`, comparing three setups: the current patch
  series; this design with no extended rules (should be within noise); and
  this design with VLAN, port and mirror rule sets at scale-test size.
- `show runtime` on `acl-plugin-out-ip4-fa` and `acl-plugin-out-ip6-fa`
  with VXLAN rewrite rules bound, for VXLAN and non-VXLAN traffic,
  compared with PR #358.

---

## 13. Rollout Plan

Each phase is one PR to sonic-platform-vpp with its matching sairedis PR,
and each bumps `VPP_VERSION`. Phases 1–5 were delivered together as a
single change set (v0.2); phase 6 follows separately.

1. **Hooks and API.** Add the hook patch and `sonic_ext_acl.api`, with no
   features migrated yet. 0018, 0019 and 0025 stay in place and the hook
   patch is applied on top of them. sairedis is unchanged. This proves out
   the hooks with zero behavior change.
2. **Outer VLAN.** Migrate 0025, the simplest case because it is
   verify-only. sairedis switches to `sonic_acl_add_replace`.
3. **Mirror.** Migrate 0019 to `action()`.
4. **Ingress port.** Migrate 0018 using `ACL_EXT_F_HASH`.
5. **Cleanup.** Remove 0018, 0019 and 0025 from `series`. `acl_types.api`
   is back to upstream.
6. **VXLAN rewrite.** Rework PR #358 as `SONIC_ACL_EXT_VXLAN_INNER_SMAC`
   ([Section 7.1](#71-patch-0030-vxlan-inner-source-mac-rewrite)). It
   needs the tuplemerge part of the hook patch and the larger
   `ext_pkts[]` entry, both in place from phase 1. It doesn't depend on
   phases 2 to 5, so it can land any time after phase 1.

---

