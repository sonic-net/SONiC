# SONiC Release Maintainer: Operating Plan and Proposal

**Status:** Draft for community review; not adopted policy  
**Prepared:** 19 October 2026  
**Seed release:** SONiC 202605  
**Scope:** Branch readiness, six-month maintenance, and monthly execution reporting
**Revision:** Expanded operational playbook, including daily triage, SME mapping, and the trained scoring rubric.

## 1. Purpose and source boundary

The Release Maintainer owns the operational health of the release branch from feature freeze through qualification and the maintenance period. The role must produce three outcomes:

1. A coherent release baseline, a usable first build, correct submodule references, and Release Notes that connect included features to contributed tests.
2. Controlled cherry-pick decisions and continuous follow-up on branch stability, validation failures, and community P0/P1 issues.
3. Monthly reporting that explains changes, open issues, release impact, and decisions required, with the first three months focused on achieving high release quality.

This standalone proposal is based on the release manager's stated requirements, prior non-confidential operating learnings, and the public SONiC role definition. It does not reproduce protected presentation content, internal pipeline details, or personal information.

The proposal extends the unfinished Release Maintainer section of the existing community role definition. It preserves the distinction between Product Manager responsibilities for release content and Technical Lead/Release Maintainer responsibilities for branch execution. It does not claim that proposed responsibilities, service levels, or qualification criteria have already been approved.

Public references:

- [SONiC Community Release Manager Roles](https://github.com/sonic-net/SONiC/blob/master/tsc/SONiC_community_release_manager_role_definition.md)
- [Role-definition PR #2375](https://github.com/sonic-net/SONiC/pull/2375)

This is a process proposal, not a current status report. It makes no claim about today's PR counts, active issues, or build health.

### How the operating learnings are used

Sections 4.6-4.11 make the operating method explicit rather than leaving it at the level of role descriptions. They consolidate the retained `cherry-pick-readiness-scoring` v1 rubric, `release-cherry-pick-triage` v3 workflow, and subsequent release-manager corrections about complete scanning, approval provenance, change nature, and decision-ready reporting. These are trained working practices, not community-wide policy.

Where older defaults conflict with later corrections, use the corrections: discover the complete repository scope rather than a fixed shortlist; separate `sonic-mgmt`; discover direct-release PRs independently; and apply prerequisite gates before declaring readiness. Do not interpret a high score as permission to approve.

The change-to-SME workflow below makes the learned ownership requirement actionable. It is a proposed evidence-based resolution procedure, not a claim that a complete, validated roster of named SMEs was recovered from the historical chats.

## 2. Lifecycle and operating principles

For this proposal, **T0** means the agreed branch-cut date. The six-month window describes the requested operating responsibility; it does not establish an automatic end-of-life rule.

```mermaid
flowchart LR
    A["Planning handoff<br/>Scope, owners, known risks"]
    B["Branch onboarding<br/>Coherent baseline and usable build"]
    C["Months 1-3<br/>Achieve high branch quality"]
    D["Months 4-6<br/>Preserve quality through controlled maintenance"]
    E["Handoff and retrospective<br/>Evidence, outstanding work, lessons"]
    A --> B --> C --> D --> E
```

The operating principles are:

- A branch existing is not the same as a usable release baseline.
- An approved fix is not the same as an included fix.
- A merged component change is not necessarily consumed by the release image.
- SME/code approval and release-inclusion approval are distinct decisions.
- Green CI, a tested label, or a high readiness score cannot replace missing prerequisites.
- Feature quality must be explained through contributed test coverage and available evidence, not vendor execution claims alone.
- P0/P1 follow-up is continuous, not deferred to the monthly meeting.
- Unknown impact or missing evidence must remain visible rather than being reported as healthy.

## 3. Responsibility 1: Establish the branch and its first usable baseline

### 3.1 Preconditions

| Input | Required condition |
|---|---|
| Release-content handoff | Included, pending, deferred, and exception features are distinguishable. |
| Repository inventory | Participating repositories and submodules are listed, with owners and intended references. |
| Candidate baseline | Buildimage and component commits are recorded as a coherent set, not assumed compatible because each is recent. |
| Build dependencies | Artifact-producing and artifact-consuming pipelines are identified. |
| Build access | Required build inputs and artifact destinations are available to the responsible operators. |
| Operational ownership | Branch, build, review, test-gap, and escalation responsibilities have named role owners. |
| Workflow configuration | Applicable release labels, permissions, build triggers, PR requirements, and documentation are known. |
| Quality inventory | Each included feature has a test-coverage entry and any gaps have an owner. |

Missing inputs become explicit blockers or recorded exceptions. They must not be silently replaced by assumptions.

### 3.2 Detailed flow

**Step 1 - Reconcile the planning handoff.**  
Use the feature inventory and release-readiness decisions from planning. Identify what is actually included, what still needs implementation or review, and what is deferred. An unfinished feature must not become accepted release content simply because branch creation has begun.

**Step 2 - Select a coherent baseline.**  
Record the buildimage commit and exact submodule commits. Use available build and compatibility evidence to support the selected combination. Record OS, toolchain, SAI/SDK, or package assumptions only where relevant to that baseline; verify actual versions rather than carrying forward historical values.

**Step 3 - Map dependency order.**  
Identify producer artifacts required by dependent builds and tests. Establish which failures prevent later stages from running meaningfully. A missing artifact and a defect in a consuming component require different corrective actions.

**Step 4 - Create and reconcile branches.**  
Create the required release branches from the agreed commits. Compare actual repository coverage against the inventory. Confirm submodule URLs, references, and pinned commits. Document repositories intentionally using another reference; do not silently substitute master or a different release.

**Step 5 - Enable the release workflow.**  
Verify applicable build triggers, branch-specific request and test requirements, permissions, and operational documentation. Record confirmed automation entry points and owners. Do not invent commands or claim tooling is deployed without evidence.

**Step 6 - Build and publish in dependency order.**  
Produce required upstream artifacts before their consumers. Confirm publication and downstream retrieval, not only job completion. When a downstream job fails, investigate the dependency chain before repeatedly rerunning the consumer.

**Step 7 - Establish the first usable build.**  
Record the build identifier, source baseline, artifact locations, available validation results, and known limitations. Confirm that intended users and downstream pipelines can consume the artifacts.

**Step 8 - Prepare the initial Release Notes.**  
Document actual feature inclusion and contributed test coverage. Link known defects and unresolved coverage gaps. Keep planned content separate from shipped content.

**Step 9 - Review onboarding completion.**  
Present the baseline, repository reconciliation, usable artifacts, quality evidence, and remaining exceptions. Distinguish "branch created," "build available," and "qualified release" in any announcement.

```mermaid
flowchart TD
    A["Planning handoff and repository inventory"]
    B["Select baseline and map dependencies"]
    C["Create branches and reconcile submodules"]
    D["Enable workflows and build in dependency order"]
    E{"Baseline and artifacts usable?"}
    F["Assign blocker owner<br/>Correct source, configuration, or dependency"]
    G["Prepare Release Notes<br/>Features, tests, limitations"]
    H["Review readiness and record exceptions"]
    I["Branch available<br/>Qualification status remains explicit"]
    A --> B --> C --> D --> E
    E -- No --> F --> B
    E -- Yes --> G --> H --> I
```

The diagram summarizes the flow; a correction need not repeat unrelated completed work. Changes to the baseline require re-evaluating affected evidence and references.

### 3.3 Release Notes and feature-quality requirements

The quality statement must answer: **What tests were contributed, what behavior do they cover, and what remains unproven?**

| Field | Required content |
|---|---|
| Feature | Name, scope, and implementation references. |
| Inclusion | Actual release-branch status and the baseline/build containing the feature. |
| Contributed tests | Test PRs or locations, and whether the tests are merged or pending. |
| Coverage | Behaviors, negative cases, and failure modes covered where applicable. |
| Applicability | Platforms, configurations, and topologies for which the evidence applies. |
| Gaps | Missing scenarios or tests, responsible role, and next action. |
| Results | Available results tied to a release build and test revision; otherwise state that results are unavailable. |
| Known issues | Open defects and the feature or release limitations they cause. |

Vendor execution reports may supplement this record but cannot substitute for contributed tests. Conversely, tests existing in a repository do not establish that the release passed them.

### 3.4 Completion evidence

Onboarding is complete when the maintainer can identify the coherent baseline, account for participating repositories and submodules, demonstrate consumable artifacts, and provide Release Notes with visible quality evidence and gaps.

This is a readiness handoff, not an automatic declaration of qualification.

## 4. Responsibility 2: Maintain the branch for six months

### 4.1 Phase emphasis

| Period | Operating emphasis |
|---|---|
| Months 1-3 | Remove release-blocking impact, establish dependable builds, close important coverage gaps, and achieve high branch quality. |
| Months 4-6 | Preserve quality, prevent regressions, control maintenance risk, and prepare a complete handoff. |
| Throughout | Continuously address P0/P1 issues, reconcile backports, and keep decisions and evidence current. |

Elapsed time alone is not evidence of quality. Neither phase permits deferring a serious issue simply because the next reporting meeting is approaching.

### 4.2 Preconditions for a final inclusion decision

| Gate | Evidence required |
|---|---|
| Release need | A concrete problem and its impact on the target release. |
| Change identity | Source commits, target branch, and source/backport relationship are understood. |
| Technical approval | Applicable SME approval is present and its provenance is recorded. |
| Branch evidence | Relevant release-branch testing is available, or the appropriate authority has explicitly accepted a documented exception. An exception awaiting a decision is still a blocker. |
| Dependencies | Companion changes, ordering, artifact dependencies, and reference updates are understood. |
| Risk | Common-code, platform, compatibility, and regression effects have been assessed. |
| Current state | Existing backports, conflicts, review blockers, and CI state are reconciled. |

An important request missing these prerequisites is **important but blocked**, not approval-ready.

### 4.3 End-to-end cherry-pick flow

**Step 1 - Discover the complete queue.**  
Scan all relevant SONiC repositories with complete pagination. Include labeled requests and direct-to-release PRs. Report `sonic-mgmt` separately from other repositories. Link source PRs and backports so a logical fix is not double-counted.

**Step 2 - Inspect the actual change.**  
Determine what changes and why it matters to the release. Do not classify from title keywords alone. Distinguish must-have fixes, lower-priority fixes, platform changes, build/test infrastructure changes, dependency updates, SAI/SDK changes, and features.

**Step 3 - Establish source and approval provenance.**  
For a manual backport, identify corresponding source commits and any substantive differences. Record whether SME approval is on the source PR or the release-targeted PR and whether it applies to the proposed content. A referenced PR is not automatically valid approval provenance.

**Step 4 - Separate technical approval from release approval.**  
SME approval answers whether the implementation is technically acceptable. Release Maintainer approval answers whether that change should enter this release given need, evidence, timing, and risk. Comments and requested reviewers are not formal approvals.

**Step 5 - Assess branch-specific evidence and blast radius.**  
Inspect evidence behind testing labels. Record the branch/build tested, scenarios, results, and limitations. Master results do not automatically establish release-branch compatibility. A platform-motivated change touching common code requires broader impact assessment.

**Step 6 - Coordinate dependencies.**  
Track paired fixes, prerequisite changes, artifact production, and downstream reference updates. A component merge is not the end of the dependency chain if the release image still consumes an older commit.

**Step 7 - Make the inclusion decision.**  
Approve, reject, defer, or request specific missing evidence. Prioritize necessary fixes. Features on a stabilization branch require explicit justification and an exception decision rather than automatic inclusion.

**Step 8 - Apply authorized actions carefully.**  
Check identity, repository permissions, and current state. Preview exact actions and their automation effects, obtain required authorization, then act narrowly. A release-approval label may trigger immediate backport activity; it is not merely a reporting annotation.

**Step 9 - Follow the backport through review and merge.**  
For conflicts, identify a backport owner and review substantive resolution changes. For clean backports, follow the resulting PR through applicable checks and branch protections. Green CI alone does not establish merge readiness.

**Step 10 - Confirm release-build inclusion.**  
Confirm the merge reached the intended branch, required references were updated, and an identifiable release build contains the fix. Record applicable results and update issues, Release Notes, and accounting.

```mermaid
flowchart TD
    A["Discover request or direct-release PR"]
    B["Inspect change, impact, and source relationship"]
    C{"Applicable SME approval?"}
    D["Obtain technical review"]
    E{"Evidence, dependencies,<br/>and risk acceptable?"}
    F["Resolve specific gaps<br/>Keep blocked work visible"]
    G{"Release inclusion decision"}
    H["Reject or defer<br/>Record rationale"]
    I["Apply authorized approval action"]
    J{"Conflict?"}
    K["Manual backport<br/>Review substantive differences"]
    L["Complete backport checks and merge"]
    M["Update consumed references<br/>Build and assess the release"]
    N["Record inclusion and issue outcome"]
    A --> B --> C
    C -- No --> D --> C
    C -- Yes --> E
    E -- No --> F --> E
    E -- Yes --> G
    G -- Reject or defer --> H
    G -- Approve --> I --> J
    J -- Yes --> K --> L
    J -- No --> L
    L --> M --> N
```

An unsuccessful release-build assessment returns the affected issue to active work. It must not be counted as resolved merely because the backport merged.

### 4.4 Decision record and queue accounting

Use the learned minimum reporting columns in this order, followed by the additional decision fields:

| PR | Opened by | Reviewed by | Approved by | Type | Conf. | CP request age | Summary | Approval source | Gate status / blocker | Next owner / action |
|---|---|---|---|---|---:|---|---|---|---|---|
| Repository, PR link, and full title | Author and affiliation, with inference marked | Review/comment participants | Applicable formal approving reviewers only | Evidence-based change category | Score from section 4.9, or unknown | Days since the request-label event, or unknown / N/A | One-line release impact, not a repeated title | Source or backport PR, review link, and reviewed revision | Passed, failed, or unknown prerequisites | A specific role/person and the next requested action |

Do not omit a PR title when giving a technical impact summary. `Reviewed by` may include participants who only commented; `Approved by` must not. Record requested-but-not-yet-responded reviewers separately.

When profile affiliation is blank, obvious affiliation signals in the handle may be used as an explicitly marked inference. Do not infer affiliation from a weak name resemblance, and never use company affiliation as evidence of technical authority or safety.

Cherry-pick request age should use the request-label event rather than PR creation time. Retain the event timestamp and link used in the calculation. If the event cannot be retrieved, report age as unknown rather than substituting PR age. A direct-release PR without a request-label event has N/A for this metric; its PR age can be reported separately.

Readiness scoring may help order work, but it is not a probability and cannot override missing gates. Keep actionable approval candidates separate from high-value blocked requests.

Maintain separate accounting for:

- Awaiting technical review.
- Awaiting testing or other evidence.
- Ready for a maintainer decision.
- Approved but awaiting backport or merge.
- Conflicted or otherwise blocked.
- Merged but not yet confirmed in a usable release build.
- Included and assessed.
- Rejected, deferred, withdrawn, or superseded.

Do not retain abandoned or fully completed release work in the actionable queue. A merged source PR may still have outstanding release inclusion work: preserve it as source evidence and track that work once, rather than treating source merge as release completion. Where no backport exists yet, an outstanding inclusion request remains visible against its source record.

### 4.5 Continuous P0/P1 management

| Activity | Required output |
|---|---|
| Establish the failure | Affected release/build, configuration, symptoms, and available reproduction evidence. |
| Assess impact | Severity rationale and whether the issue blocks qualification, builds, a feature, a platform, or broader usability. |
| Assign ownership | Technical owner, reviewer/SME, validation owner, and next action. |
| Track the fix chain | Source fix, backport, companion changes, and release-build inclusion. |
| Escalate | The specific unresolved owner, evidence, dependency, or decision needed. |
| Resolve | Evidence of the outcome on an applicable release build and an updated impact assessment. |

Report uncertainty explicitly. A workaround or narrowed applicability may change impact, but does not by itself prove the underlying defect is fixed.

```mermaid
flowchart TD
    A["Community P0/P1 report"]
    B["Establish affected release and impact"]
    C["Assign technical and validation owners"]
    D["Track source fix, dependencies, and backport"]
    E{"Blocked?"}
    F["Escalate specific action or decision"]
    G["Assess fix on release build"]
    H{"Required outcome demonstrated?"}
    I["Update issue and release assessment"]
    A --> B --> C --> D --> E
    E -- Yes --> F --> D
    E -- No --> G --> H
    H -- No --> D
    H -- Yes --> I
```

### 4.6 Routine triage and staleness

Routine triage should lead with decisions needed, P0/P1 impact, and unblock actions. Follow-ups should state the actual blocker rather than send generic reminders.

The retained phase-based working policy is below. It is provided for review and explicit adoption/configuration per release, not asserted as a community standard:

| Days since agreed branch cut | PR age threshold | Inactivity threshold | Initial action |
|---|---:|---:|---|
| 0-30 | More than 60 days | More than 30 days | Draft a targeted heads-up. |
| 31-60 | More than 30 days | More than 15 days | Draft a targeted heads-up. |
| 61-90 | More than 21 days | More than 10 days | Draft a targeted heads-up. |
| More than 90 | More than 14 days | More than 7 days | Draft a targeted heads-up. |

Both thresholds must be exceeded. PR age in this historical cleanup rule is distinct from cherry-pick request age used for scoring. Record the agreed branch-cut date and timestamp basis before applying the table; do not silently choose between planned and actual branch-cut dates.

The learned follow-up interval is seven days after the heads-up. Before proposing request-label removal, inspect author responses and new commits since that notice. A substantive response or new work prevents treating the request as unanswered; reassess the blocker and inactivity period. A cleanup candidate still requires an authorized action, current-state readback, and updated accounting.

Closed-but-not-merged requests can be proposed for cleanup after checking replacement PRs. Do not remove a merged source's unresolved release request merely because GitHub represents merged PRs as closed.

A response SLA, a stale-request cleanup rule, and a release support/EOL policy address different questions and must be defined separately.

### 4.7 Daily triage: the scrum-manager and TPM operating loop

The requested digest cadence for this release is **every weekday at 09:00 America/Los_Angeles**. Use the named timezone so the schedule follows daylight saving changes. This is a reporting requirement, not evidence that any particular scheduled run completed successfully; the first run and subsequent delivery health must be observed separately.

The agent performs the investigation and brings prioritized decisions and owner-specific unblock actions to the maintainer. It must not substitute a label-filtered PR dump for triage.

| Stage | Work performed before the digest | Required output |
|---|---|---|
| 1. Establish scan coverage | Record target branch, repository scope, cutoff, agreed cut date, and prior snapshot. Discover relevant `sonic-net` repositories instead of relying only on a historical shortlist. | Coverage manifest and explicit exclusions or access failures. |
| 2. Fetch the complete queue | Paginate requests and direct-release PRs independently. Include outstanding release work linked to merged source PRs. Partition further if search limits prevent complete results. | Two reconciled inventories: all in-scope repositories except `sonic-mgmt`, and `sonic-mgmt`. |
| 3. Reconcile identities and state | Link source, generated backport, manual backport, replacement, and inclusion records. Check existing or superseded backports before proposing new ones. | One logical-fix record with separate lifecycle milestones. |
| 4. Inspect content and impact | Read body, relevant discussion, changed files, and substantive diff. Identify failure fixed, release applicability, category, dependencies, and blast radius. | A defensible one-line release impact and classification rationale. |
| 5. Map changes to SMEs | Resolve affected components, relevant technical owners, existing approvals, and gaps using section 4.8. | Required review coverage and precise next reviewer/owner action. |
| 6. Assess evidence and gates | Check applicable review state, source/backport differences, branch tests, CI revision, conflicts, dependencies, and exceptions. | Passed / failed / unknown gates with evidence links. |
| 7. Calculate score | Apply the explicit rubric in section 4.9 without hidden bonuses. Keep incomplete inputs visible. | Score breakdown, request-age basis, band, and gate disposition. |
| 8. Compare with previous snapshot | Identify new requests, resolutions, changed impact, approvals, review withdrawals, new commits, evidence changes, and band changes. | Changes since the last digest and reasons, not just new totals. |
| 9. Prepare actions | Draft the exact ask for the author, SME, maintainer, build owner, or governance role. Assess staleness and overdue follow-ups separately. | Decision queue, high-impact blocked queue, and follow-up queue. |
| 10. Persist and hand off | Preserve the scan evidence and derived decisions in an approved destination; read back any authorized mutations and reconcile totals. | A repeatable snapshot, concise digest, and updated action ledger. |

If a repository, review endpoint, timeline, or test result cannot be read, record a partial scan and the failed area. An API failure is not "no requests," "no approvals," or "no blockers." Historical snapshots are not current evidence.

#### Digest ordering and action structure

Lead with critical release impact and decisions required. Then present:

1. **Actionable decisions:** requests whose prerequisite gates have passed, with the recommended decision and rationale.
2. **High-impact blocked work:** important fixes that cannot yet be approved, including the missing SME review or evidence and the exact unblock owner.
3. **Follow-ups:** author, reviewer, conflict, test-gap, artifact, and stale-request actions.
4. **Watch-only work:** approved/backported changes awaiting normal progression, and completed work needing no new action.

Maintain separate management and non-management reports. Within each decision bucket, show must-have fixes before optional work and use the score to order comparable requests. Urgent P0/P1 impact remains prominent even when its request is old or its score is low. Do not allow a score sort to hide a severe blocker.

Each actionable entry answers: **What changed? Why does it matter to this release? What prevents progress? Who must do what next? What evidence or decision will close the action?**

Include accounting by repository and lifecycle state, new/resolved requests, test-evidence gaps, conflict counts, band changes, and request ages over 14 days as attention flags. That attention flag is not an invented SLA or automatic rejection deadline.

```mermaid
flowchart TD
    A["Complete scans<br/>Non-management and management separately"]
    B["Link logical fixes and inspect diffs"]
    C["Resolve SME coverage and evidence"]
    D["Apply gates and calculate explained score"]
    E{"Decision-ready?"}
    F["Actionable decision queue"]
    G["Blocked queue<br/>Impact, owner, and exact ask"]
    H["Compare snapshots and produce 09:00 digest"]
    I["Authorized actions and verified accounting"]
    A --> B --> C --> D --> E
    E -- Yes --> F --> H
    E -- No or unknown --> G --> H
    H --> I --> A
```

### 4.8 Mapping a change to the right SMEs

The core learning is that **the changed behavior and affected paths determine needed expertise**, not the PR title, author company, or presence of any approving review. Release-management approval cannot substitute for domain review.

#### Evidence-based mapping procedure

1. Read the changed paths and substantive diff. Identify components, interfaces, consumers, tests, and whether the behavior extends beyond a platform directory.
2. Inspect applicable `CODEOWNERS`, repository maintainer documentation, and documented feature ownership where available. Record the reference and branch used; do not assume every repository has a complete ownership map.
3. Inspect the corresponding source PR's substantive reviewers and formal approvals. Relevant review history can identify candidate SMEs, but a past reviewer is not automatically the current required approver.
4. Match each affected domain to review coverage. A multi-component or common-code change may need more than one SME.
5. Record each proposed SME or owner with the evidence supporting that mapping. If ownership is ambiguous, ask the repository maintainer to identify the correct reviewer; do not fabricate a name.
6. Evaluate whether existing approval covers the actual candidate content. Record source/backport PR, review state, reviewed revision, subsequent changes, and unresolved change requests.
7. If conflict resolution or additional commits materially alter the reviewed behavior, obtain review of those differences. Merely carrying a source PR link is insufficient.

The mapping record should contain:

| Changed component / path | Behavioral effect and consumers | Candidate SME / owner | Ownership evidence | Applicable approval and revision | Missing coverage | Next action |
|---|---|---|---|---|---|---|
| Derived from the diff | What can break and outside which platform | Verified person/team, or unresolved | Ownership file, maintainer document, source review, or confirmed assignment | Review link and whether it covers the candidate | Technical domain or backport difference needing review | Specific reviewer request or maintainer assignment |

#### Routing guide, not a named-SME roster

| Change nature | Expertise to establish | Additional scrutiny |
|---|---|---|
| Vendor/platform configuration or device code | Relevant platform maintainer | Confirm actual isolation; common helpers or APIs require broader ownership. |
| Shared service, networking behavior, or common library | Component SME and owners of affected interfaces/consumers | Non-target platforms, feature interactions, and regression coverage. |
| Build, packaging, dependency, or submodule update | Build/package owner plus owners of affected runtime consumers | Artifact availability, dependency compatibility, and final image consumption. |
| Test-only or test-infrastructure change | Test maintainer and affected feature SME where needed | Ensure the change does not mask a real defect or weaken assertions. |
| Routine SAI/SDK point or binary update | Applicable vendor/package owner | Determine API/header changes, feature activation, release-branch evidence, and source soak. |
| Feature-bearing SAI change | Feature SME in addition to vendor/package ownership | Vendor approval alone does not cover feature semantics. |
| Major SAI/API/header change | Broader SAI and affected component/header ownership | Cross-platform compatibility and release suitability. |
| Manual/direct-release change | Relevant domain SME plus backport owner | Source equivalence, branch-only differences, and rationale for missing source soak. |

The SAI routing distinctions are retained working guidance, not an assertion that a formal community SAI review policy exists. Vendor evidence remains supporting evidence; it does not replace required branch validation or feature-test coverage.

#### Approval provenance rules

`COMMENTED`, requested review, and affiliation are not approval. Interpret review history rather than counting any past `APPROVED` event: a dismissed approval, later blocking review, or material subsequent change must be accounted for. Record unknown applicability as unknown, not as a successful gate.

An applicable SME approval on the source PR can support an equivalent backport. Do not automatically demand a duplicate approval when the source approval demonstrably covers the candidate, and do not automatically inherit it when substantive differences remain.

```mermaid
flowchart LR
    A["Diff and affected behavior"]
    B["Components, interfaces, and consumers"]
    C["Ownership references and source reviewers"]
    D["Map required technical coverage"]
    E{"Applicable formal review?"}
    F["Record approval provenance"]
    G["Resolve owner or request missing review"]
    A --> B --> C --> D --> E
    E -- Yes --> F
    E -- No or uncertain --> G --> D
```

### 4.9 Confidence/readiness score: exact construction and limits

`Conf.` preserves the learned reporting column name. Its value is an **explainable prioritization/readiness score**, not a probability of correctness, a quality percentage, or an authorization to merge. Keep the numeric score, factual evidence uncertainty, and gate disposition separate.

#### A. Select one change category

| Category | Base points | Evidence needed to select it |
|---|---:|---|
| Must-have bug fix | 40 | Specific correctness, reliability, security, crash, regression, or release-blocking impact. |
| Nice-to-have bug fix | 30 | A demonstrated defect with lower urgency or release impact. |
| Platform/vendor configuration | 20 | Bounded platform/configuration scope established from actual files and behavior. |
| CI/build/test infrastructure | 15 | Infrastructure change and its effect on release validation are understood. |
| Dependency pin/upgrade | 15 | Dependency nature and compatibility impact are understood. |
| New feature/enhancement | 5 | Adds capability rather than repairing an established release requirement. |
| Major SAI/SDK version bump | 5 | Broad version/API/behavior change requiring heightened scrutiny. |

Use one category, not a sum of categories. A security-driven dependency change can justify a different category when its actual impact supports that classification; record the rationale. The retained rubric did not specify a numeric security bonus, so do not invent one.

Do not pick the highest category merely because a PR description contains "fix," "critical," or "security." Inspect the linked issue, actual change, and release applicability.

#### B. Select one test-evidence value

| Target-branch test state | Points |
|---|---:|
| Tested label plus substantive branch-specific evidence | 30 |
| Tested label only | 15 |
| Substantive branch-specific evidence without tested label | 10 |
| Neither | 0 |

The four values are alternatives. A checked template or the string "202605" near a testing heading is not substantive evidence. Inspect the actual build/branch, tested revision, scenarios, results, and limitations. A label-only score still leaves the testing gate unmet. Failed or inapplicable results cannot be converted into readiness points merely because results were attached.

#### C. Calculate health signals

| Signal | Points | Interpretation |
|---|---:|---|
| Actually merged to the source branch | 10 | Confirm merge state; targeting master is not being merged. |
| Still open | 2 | Alternative to the merged-source value, never additive. |
| Closed/abandoned | 0 | Not an actionable approval candidate unless replacement work is separately identified. |
| No target-release cherry-pick conflict label | 5 | A weak label signal, not proof that cherry-picking succeeds. |
| Approved or included in another release branch | 5 | Supporting precedent only; not target-branch testing or approval. |

Select one source-state value, then add the applicable independent signals. For a direct-release exception with no merged source, do not award merged-source points just because its target is the release branch.

Preserve the historical "no conflict label" signal when reporting this rubric, but expose actual known conflicts in the gate disposition even if the label is missing. Do not silently redefine the formula or treat label absence as a conflict-resolution result.

#### D. Apply request-age penalty

| Completed days since the target-release request event | Penalty |
|---|---:|
| Fewer than 7 | 0 |
| 7-14 | -3 |
| 15-30 | -5 |
| More than 30 | -10 |

Age penalizes stale request readiness; it must not reduce visibility of an urgent P0/P1 issue. If the request event is unknown or not applicable, do not substitute PR age or silently assume zero. Report the known subtotal with age adjustment unresolved, and withhold the final comparable score/band until an explicit age convention is agreed for that case.

#### E. Compute and explain

```text
Health = one source-state value + conflict-label signal + other-release signal
Raw score = Category + Test evidence + Health + Request-age penalty
Final score = max(0, min(100, Raw score))
Decision disposition = separate evaluation of mandatory prerequisites
```

No extra points are awarded for formal approval, number of reviewers, green CI, request-label presence, or author affiliation. Those facts are gates, context, or provenance, not undocumented bonuses.

With the listed weights, the highest ordinary raw score is **90**, not 100. The historical rubric clamps to 0-100 and uses 80-100 as its top band; do not rescale to 100 or add points to fill the unused range.

If API access or missing evidence makes an input unknown, a final score must not pretend completeness. Keep unavailable fields and any subtotal explicit.

#### F. Interpret bands only after gates

| Score | Triage interpretation | Guardrail |
|---|---|---|
| 80-100 | Highest numeric priority for an inclusion decision | Ready for a maintainer decision only if all required gates pass. |
| 60-79 | Investigate the remaining gap and prioritize useful follow-up | Do not assume there is only one small gap. |
| 40-59 | More evidence, review, or risk resolution needed | Explain the actual blocker, not just the band. |
| 20-39 | Lower numeric priority or materially blocked | Serious release impact can still require urgent attention. |
| 0-19 | Push back or defer absent compelling justification | A human exception must have an explicit rationale. |

Check appropriate SME approval, source-merge or justified direct-release status, applicable target-branch evidence, dependencies, unresolved review/CI/conflict concerns, and required exception decisions. A high score with a failed or unknown gate belongs in the blocked queue.

Source-branch testing, another release's inclusion, or a green backport job never substitutes for these prerequisites. Final approval remains a separate maintainer decision.

#### Worked examples

These are synthetic examples of the calculation, not assertions about current PRs.

| Scenario | Arithmetic | Score | Disposition |
|---|---|---:|---|
| Must-have fix; label and branch evidence; source merged; no conflict label; approved in another release; requested 10 days ago | 40 + 30 + 10 + 5 + 5 - 3 | 87 | Candidate for a decision only if SME, risk, and all other gates pass. |
| The same evidence, but no applicable SME approval | 40 + 30 + 10 + 5 + 5 - 3 | 87 | Important but blocked. Score does not change merely to hide the missing gate. |
| Must-have fix; tested label only; source merged; no conflict label; no other-release precedent; requested 10 days ago | 40 + 15 + 10 + 5 + 0 - 3 | 67 | Needs substantive branch evidence before final inclusion approval. |
| Feature; label and branch evidence; source merged; no conflict label; no other-release precedent; requested 5 days ago | 5 + 30 + 10 + 5 + 0 + 0 | 50 | Still requires a feature exception; testing does not establish release necessity. |

```mermaid
flowchart TD
    A["Inspect change and linked evidence"]
    B["Category + tests + health + request age"]
    C["Explain score and unknown inputs"]
    D{"SME, evidence, risk,<br/>and exception gates pass?"}
    E["Rank within actionable decision queue"]
    F["Keep in blocked queue<br/>Show impact and unblock owner"]
    G["Human release decision"]
    A --> B --> C --> D
    D -- Yes --> E --> G
    D -- No or unknown --> F
```

### 4.10 Label lifecycle, automation, and targeted follow-up

The following labels were observed in the 202605 operating history. Verify exact spellings and workflow behavior in the target repository before using them; they are examples of release-specific configuration, not proof of current deployment everywhere.

| Observed label | Meaning for triage | What it does not prove |
|---|---|---|
| `Request for 202605 Branch` | Release inclusion was requested. | Technical approval, tests, or release approval. |
| `Tested for 202605 branch` | A testing assertion exists. | Substantive, applicable branch evidence. |
| `Approved for 202605 Branch` | Release approval was recorded. | Backport completion or release-build inclusion. |
| `Cherry Pick Conflict_202605` | Conflict handling is required. | A conflict is fixed because later CI happened to pass. |
| `Created PR to 202605 Branch` | A backport PR is indicated. | The PR is merged or the fix is consumed. |
| `Included in 202605 Branch` | Inclusion is asserted. | The tested image contains the expected component revision. |
| `automerge` | Automation may act when its prerequisites are met. | Permission to ignore review, protection, or release requirements. |

Historically, `mssonicbld` could create backports and add automerge behavior after approval. Inspect actual resulting PRs rather than assuming labels are harmless. If approved, tested work has no backport, first inspect bot status, conflicts, and existing/closed replacements before creating another PR.

Use targeted asks:

| Observed blocker | Next owner | Content of the follow-up |
|---|---|---|
| Missing technical approval | Author and mapped SME | Identify the changed domain, applicable source/backport, and review needed; do not ask for release approval yet. |
| Tested label without evidence | Author / validation owner | Request target build/revision, scenarios, results, and limitations. |
| Common-code impact unclear | Component SME and author | Ask which non-target consumers/platforms are affected and what compatibility evidence exists. |
| Conflict or altered manual backport | Backport owner and affected SME | Request resolution and review of differences from the approved source. |
| Approved but not merged | Backport/repository owner | Identify the precise review, check, protection, or automation blocker. |
| Missing producer artifact | Build/artifact owner | Identify the producer, failed artifact, and blocked consumer chain. |
| Feature on stabilization branch | Author and Release Maintainer | Ask why the feature cannot wait, which release problem it solves, and what exception is requested. |
| Stale unanswered request | Author / request owner | State age and inactivity, ask whether it still targets the release, and follow the adopted notice process. |
| Regression with a test gap | Feature/test owner | Identify the missing prevention test or build-time check and track its contribution. |

Prepare the exact draft and evidence before requesting a decision. Do not claim a notification was sent, a label was changed, or an action closed until the operation is authorized, completed, and read back.

### 4.11 Core learnings and the controls they require

| Learning retained from operating history and later corrections | Required control in this proposal |
|---|---|
| A repository shortlist and a first-page fetch missed substantial work. | Complete organization-scope discovery, pagination, coverage accounting, and separate management reporting (4.7). |
| A tested-label list was mistaken for an approval-ready queue. | Inspect evidence and apply explicit gates; show blocked work separately (4.2, 4.9). |
| Title-keyword scoring overstated inclusion confidence. | Read diffs and release impact; expose the category rationale and point breakdown (4.7, 4.9). |
| An important fix was ranked as ready without demonstrated SME approval. | Distinguish importance from readiness and map review provenance before recommending final approval (4.8). |
| Manual/direct-release PRs can bypass label-only discovery and source-review assumptions. | Independent discovery plus source-to-backport equivalence and approval tracing (4.7, 4.8). |
| A source merge and a PR targeting master were conflated in scoring. | Award merged-source points only for actual merge state; open and merged values are alternatives (4.9). |
| Template text, missing API results, and PR creation dates produced misleading scores. | Use substantive test evidence, explicit unknowns, and request-event age (4.4, 4.9). |
| A paired fix can remain ineffective when only one component lands. | Track dependency chains and final consumed references through release-build inclusion (4.3). |
| An upstream packaging/runtime failure can block artifacts, then consumer validation, then reference updates. | Identify producer-to-consumer causality instead of repeatedly rerunning downstream jobs (3.2, 4.10). |
| Approval-label actions can immediately trigger bot-created backports and automerge. | Identity/permission checks, exact authorized mutations, side-effect awareness, and readback (4.3, 4.10). |
| CI green did not imply merge readiness. | Preserve technical review, blocking-review, protection, and inclusion gates (4.8-4.10). |
| Counts drifted when source PRs, backports, and decisions were mixed. | One logical-fix identity, distinct milestones, and reconciled snapshots after actions (4.4, 4.7). |
| Summaries omitted the information needed to assign action. | Retain title, impact, author/affiliation, reviewers, formal approvers, score, request age, blocker, and next owner (4.4). |
| Operational lessons remained scattered rather than transferable. | Preserve the rubric version, evidence conventions, ownership mappings, dependency patterns, and unresolved decisions at handoff (6, 8). |

These are learned failure-prevention rules. They are not a claim that current automation implements every control, that historical incident conditions still exist, or that every proposed process has been adopted.

### 4.12 Consolidated PR lifecycle: decisions, owners, and recovery paths

This detailed diagram complements the shorter flow in section 4.3. It follows a request from intake to verified release-build inclusion, with explicit negative paths, ownership, and re-evaluation loops.

**Legend:** Purple parallelograms are Release Maintainer actions; blue double-border boxes are agent/automation-assisted work; yellow boxes are author, SME, or build-owner work; diamonds are decision gates; green marks verified completion. Colors describe responsibility or outcome, **not implementation status**. Automated transitions remain subject to applicable permissions and repository rules.

```mermaid
flowchart TD
    START(["Source PR merged"])
    DIRECT(["Direct-release PR<br/>Exception justification supplied"])
    S1[["S1: Register target-release request<br/>Discover labeled and direct-release work"]]
    S2[["S2: Inspect change and release impact<br/>Link source, backport, dependencies, and SMEs"]]
    S3{"S3: Applicable SME approval present?"}
    S3B{"S3b: Branch test evidence sufficient?"}
    S3A["S3a: Author or SME supplies evidence<br/>Resolve ownership and review gaps"]
    S4[["S4: Calculate explained score<br/>Record gates, risk, and exceptions"]]
    S5{"S5: Release Maintainer decision"}
    S5A[/"S5a: Reject or defer with rationale<br/>Record disposition and next checkpoint"/]
    STOP(["No inclusion now<br/>Reassess only when justified"])
    S5B[["S5b: Pending decision<br/>Surface owner and blocker in daily digest"]]
    S6[/"S6: Authorized maintainer records approval<br/>Confirm identity, target, and bot effects"/]
    S7{"S7: Backport already exists<br/>or PR directly targets release?"}
    S8{"S8: Cherry-pick conflict?"}
    S8A["S8a: Author resolves manual backport<br/>Review substantive differences"]
    S9[["S9: Create or follow generated backport<br/>Record source-to-backport link"]]
    S10{"S10: Applicable reviews, checks,<br/>and merge requirements satisfied?"}
    S10A["S10a: Assign actual blocker<br/>Author, SME, build, or repository owner"]
    S10B{"Fix changes code, evidence,<br/>or release-risk assessment?"}
    S11[["S11: Merge under repository rules<br/>Record branch inclusion"]]
    S12[["S12: Update consumed references<br/>Build and publish release artifacts"]]
    S13{"S13: Correct revision consumed<br/>and applicable validation passes?"}
    S13A["S13a: Track failed outcome and impact<br/>Assign corrective work; do not close issue"]
    S14[["S14: Update issue, RN, and accounting<br/>Record build and validation evidence"]]
    DONE(["Verified release-build inclusion"])

    START --> S1
    DIRECT --> S1
    S1 --> S2 --> S3
    S3 -- No or unknown --> S3A --> S2
    S3 -- Yes --> S3B
    S3B -- No or unknown --> S3A
    S3B -- Explicit test exception requested --> S4
    S3B -- Yes --> S4
    S4 --> S5
    S5 -- Reject or defer --> S5A --> STOP
    S5 -- Pending --> S5B --> S5
    S5 -- Approve --> S6 --> S7
    S7 -- Yes --> S10
    S7 -- No --> S8
    S8 -- Yes --> S8A
    S8A -- Reassess changed candidate --> S2
    S8 -- No --> S9 --> S10
    S10 -- No or unknown --> S10A --> S10B
    S10B -- Yes --> S2
    S10B -- No, same approved candidate --> S10
    S10 -- Yes --> S11 --> S12 --> S13
    S13 -- No --> S13A
    S13A -- New or revised corrective request --> S2
    S13 -- Yes --> S14 --> DONE

    classDef assisted fill:#CFE4FA,stroke:#0078D4,color:#000000;
    classDef maintainer fill:#E8DAEF,stroke:#5C2D91,color:#000000;
    classDef owner fill:#FFF4CE,stroke:#B87800,color:#000000;
    classDef complete fill:#DFF6DD,stroke:#107C10,color:#000000;
    classDef decision fill:#FFFFFF,stroke:#495057,color:#000000;
    class S1,S2,S4,S5B,S9,S11,S12,S14 assisted;
    class S5A,S6 maintainer;
    class S3A,S8A,S10A,S13A owner;
    class DONE complete;
    class S3,S3B,S5,S7,S8,S10,S10B,S13 decision;
```

#### Reading the lifecycle correctly

| Stage | Required interpretation |
|---|---|
| S1-S3 | A direct-release PR is not missed for lacking a request label. Source review is traced, not blindly inherited. Important but unreviewed work stays blocked. |
| S4-S6 | The score informs ordering; it does not decide inclusion. The maintainer reviews all prerequisites and any requested exceptions before approval. Approval can trigger bots immediately. |
| S7-S9 | Reuse and inspect existing backports instead of creating duplicates. Substantive manual conflict resolution returns through technical and release reassessment. |
| S10 | Green CI is only one requirement. Blocking reviews, invalidated approval, branch protections, and merge permissions must also be satisfied. |
| S10a-S10b | Diagnose before retrying. An unchanged candidate with a resolved infrastructure or administrative blocker can be rechecked; changed content or invalidated evidence requires reassessment. |
| S11-S14 | Merge, image consumption, validation, and issue closure are separate milestones. A failed release outcome remains tracked even after the component PR merged. |

The routine backport path starts from a merged source PR. Requests on source PRs that are still open may be triaged before that point, but final inclusion requires source merge or an explicitly accepted direct-release exception. The test-exception path at S3b does not bypass SME approval at S3. It records a pending exception for explicit acceptance or rejection at S5, not a passing test result.

Pending decisions and blocked work feed the daily queues in section 4.7; P0/P1 impact is escalated continuously under section 4.5. Apply the agreed staleness and follow-up policy in section 4.6 rather than inventing retry deadlines or automatic closure behavior for this diagram. Notifications, reruns, approvals, and merges shown here are proposed work steps, not actions performed by publishing this document.

## 5. Responsibility 3: Monthly execution reporting

### 5.1 Preconditions

Each report requires:

- A reporting cutoff and a comparable prior snapshot.
- The release baseline and build being assessed.
- Reconciled issue and backport inventories.
- Available build, artifact, and test-coverage evidence.
- Recorded decisions, outstanding actions, and responsible roles.

Explain changes in scope or definitions before comparing counts. Missing data must not be presented as zero issues or successful execution.

### 5.2 Reporting flow

**Step 1 - Reconcile changes since the last meeting.**  
List material fixes, accepted exceptions, dependency/submodule updates, test additions, and Release Notes changes. Explain the effect on release behavior or risk.

**Step 2 - Reconcile issue movement.**  
Show opening issues, newly raised issues, reopened issues, resolved issues, and closing issues. Explain transfers, duplicates, or scope adjustments. Break out P0/P1 impact.

**Step 3 - Reconcile the inclusion pipeline.**  
Show requests awaiting review, evidence, or a decision; approved work not yet included; conflict/manual-backport work; and completed release-build inclusion. Keep approvals and completions distinct.

Roll up the daily snapshots rather than rebuilding the month from unrelated counts. Include request-age movement, score-band changes and their causes, SME/test-evidence gaps, and blocked-to-actionable transitions. A higher score distribution is not itself proof of release quality.

**Step 4 - Assess actual quality.**  
Summarize build reliability, artifact usability, contributed feature-test coverage, available release-build results, regressions, and important gaps. PR throughput alone is not a quality measure.

**Step 5 - Present decisions and next actions.**  
For each material blocker, state impact, responsible role, requested decision/action, and next checkpoint. Record meeting outcomes for reconciliation in the next report.

```mermaid
flowchart TD
    A["Current issue, backport, build,<br/>and coverage records"]
    B["Dated monthly snapshot"]
    C["Compare with previous snapshot"]
    D["Explain changes and open-issue movement"]
    E["Assess release impact and quality"]
    F["Decisions, owners, and next checkpoints"]
    G["Continuous execution and follow-up"]
    A --> B --> C --> D --> E --> F --> G --> A
```

P0/P1 escalation remains active outside this reporting cycle.

### 5.3 Monthly report template

| Section | Required questions |
|---|---|
| Overall assessment | What is the release's condition, and what evidence supports it? |
| Changes since last meeting | What entered the branch and why does it matter? |
| Baseline and artifacts | Which build is assessed? Are required artifacts usable? |
| Feature quality | What tests were contributed, what do they cover, and what remains unproven? |
| Open issues | How many remain, how did the count change, and which are P0/P1? |
| Release impact | What is blocked or limited, for which scope, and why? |
| Inclusion pipeline | What needs a decision, review, evidence, conflict resolution, or build inclusion? |
| Exceptions | Which risks were accepted, by whom in the applicable role, and under what conditions? |
| Next actions | What must happen next, who owns it, and when will progress be reviewed? |

Issue-count reconciliation should follow:

**Closing open issues = opening open issues + new + reopened - resolved + explained scope adjustments.**

Count an issue once in the total even when it affects multiple components. Keep PR counts, logical-fix counts, and issue counts distinct.

### 5.4 First-three-month quality objective

The objective is high release quality, not simply a polished report.

Evidence of progress includes a reproducible baseline, dependable artifacts, stronger coverage of included features, reduced unresolved release-blocking impact, and fewer fixes stalled between source merge and release-build inclusion.

The source requirements do not establish a numerical pass-rate threshold or a fixed date on which qualification is automatic. Qualification criteria, authority, and exception handling must be agreed through the appropriate community governance process.

## 6. Ownership and handoffs

| Role | Proposed responsibility |
|---|---|
| Product Manager | Release-content planning, feature-roadmap handoff, and content-documentation coordination. |
| Release Maintainer | Branch readiness, inclusion decisions, stability tracking, escalations, and execution reporting. |
| Repository maintainer / SME | Technical approval and review of substantive backport differences. |
| Change author / backport owner | Justification, dependency disclosure, evidence, and conflict resolution. |
| Build / automation owner | Pipeline behavior, artifact production/consumption, and automation failures. |
| Test / feature owner | Contributed coverage, applicability, release-build evidence, and gap closure. |
| TSC / designated governance | Policy agreement, qualification expectations, unresolved role boundaries, and escalated exceptions. |

This table proposes accountable roles; it does not claim current staffing or approval. Each release must identify actual owners and backup coverage. In particular, execution ownership and handoffs for `sonic-mgmt` must be explicit rather than assumed.

The maintainer handoff should preserve the baseline, artifact locations, outstanding P0/P1 issues, pending decisions, unresolved backports, coverage gaps, automation ownership, accepted exceptions, and lessons learned.

Also hand off the daily scan scope and cutoff conventions, rubric version and score breakdowns, change-to-SME evidence map, review-provenance rules, request-age basis, staleness notice ledger, and snapshot reconciliation method. Separate common reusable rules from release-specific labels, dates, owners, versions, and incident facts.

## 7. Actions and policy decisions needed before adoption

The following are proposed deliverables, not completed actions.

| Action | Proposed accountable role | Completion evidence |
|---|---|---|
| Agree role boundaries and backup coverage | Community governance and release leadership | Reviewed responsibility and handoff model. |
| Document branch onboarding | Release Maintainer with repository/build owners | Repository inventory, baseline procedure, and first-build acceptance evidence. |
| Document community-accessible tooling | Build/automation owners | Confirmed links, prerequisites, permissions, and supported operations. |
| Define backport execution ownership | Release Maintainer and repository owners | Explicit source-to-build workflow, including `sonic-mgmt`. |
| Agree phase-specific service expectations | Release leadership and participating owners | First-triage, decision, author-response, and escalation expectations without ambiguous clock definitions. |
| Agree qualification and declaration criteria | TSC / designated governance | Required evidence, decision authority, and exception process. |
| Define future maintainer selection and handoff | Community governance | Agreed qualification, nomination, backup, and transition expectations. |
| Adopt monthly reporting | Release Maintainer | Stable definitions, reproducible snapshots, and a decision/action record. |
| Implement daily triage and SME mapping | Release Maintainer with repository/feature owners | Complete split inventories, explained scores and gates, evidence-backed owner mappings, and decision-oriented weekday digests. |
| Consolidate the operating rule book | Release leadership | Reviewed common process with release-specific configuration kept separate. |

Do not invent numeric SLAs, quality thresholds, rerun commands, or automation guarantees. Record unresolved decisions visibly until they are agreed.

For operational tooling, the eventual guide should distinguish rerunning the same revision from resynchronizing changes or changing the baseline, identify the supported clean-build procedure, and explain side effects. Populate it only with verified community-accessible procedures.

## 8. Retrospective and transfer to the next release

At handoff, compare intended outcomes with evidence:

1. Was the initial baseline coherent, and were artifacts usable by downstream consumers?
2. Which feature-quality claims were supported by contributed tests and results?
3. Where did fixes stall between request, technical approval, release decision, backport, and build inclusion?
4. Which P0/P1 issues had the largest release impact, and what prevented earlier detection or resolution?
5. Did monthly reporting expose decisions and risks early enough to change outcomes?
6. Which repeatable lessons belong in the common process, and which facts belong only to this release?

Retain successes, failures, unresolved gaps, and evidence. Do not describe a planned process as a demonstrated success merely because it appears in this proposal.

---

**Diagram format:** The diagrams are editable Mermaid blocks embedded in this Markdown file. They render in GitHub and other Mermaid-capable Markdown viewers; no external image files are required.
