```yaml
schema_version: 1
protocol: task-brief
depth: full
task_id: TASK-XXX
revision: 1
attempt: 1
orchestrator: antigravity # optional v1 extension
delegation_policy: auto # auto | required | forbidden (read-only)
remaining_rework: 2 # shared across layers, at most 3 - attempt
thread_id: none # authoritative thread_id for REUSE_THREAD (sequential same workstream/cwd/sandbox/worktree/model), or none for NEW_THREAD
cwd: <absolute-path>
sandbox: workspace-write
base_commit: <git-head-sha-or-literal-non-git>
worktree_isolated: false # true only for a dedicated Git worktree
```

<!-- Record job_id at dispatch and thread_id when available. Omit this comment from the prompt. -->

# Task Brief (Full)

## 1. Objective
<Clear, independently verifiable goal.>

## 2. Scope (Target Module & Read-Only Context)
- Target module / area: `<module>`
- Read-only references: `<path/to/ref1>`

## 3. Ownership (Single Source of Truth)
> **Thread Reuse Authorization Notice (Mandatory when `thread_id != none`)**: Previous task authorization is revoked. This Task Brief supersedes all previous task scopes and permissions in this thread. Only the current Ownership declaration authorizes file modifications.
- Writable (Exclusive):
  - `<path/to/file1>`
- Strictly Forbidden:
  - Any path outside `Writable (Exclusive)`
  - `.handoff/` (Planner-owned only)
  - `<shared configs / public contracts / parallel agents' files>`

## 4. Constraints
- Use dsh-orchestrator within Ownership. Keep child operations private to GPT. Return task evidence and decisions to Antigravity. If required participation is impossible, return BLOCKED.
- <API / schema compatibility, dependency, security, and side-effect limits (no git commit/push/deploy).>

## 5. Acceptance Criteria
- <Functional & edge-case criteria>
- Required verification command(s): `<cmd1>`; `<cmd2>`

## 6. Stop Conditions & Preflight Gate
- **Preflight Gate (before editing any file)**: Confirm existing inputs, allowed new paths, assumptions, and dependencies fit strictly within `Writable (Exclusive)`. If not, edit NOTHING and return `status: BLOCKED` + `Escalation Report`.
- **Stop & Escalate immediately if**: public API/DB schema/out-of-ownership edits are needed without prior authorization, a high-risk/irreversible action is required, or repeated failures indicate an architectural flaw.

---
## 7. Architecture & Background
<Concise system context and why this change exists.>

## 8. Required Reading
- `<path/to/file>`: <what to inspect>

## 9. Dependencies & Interfaces
- Prerequisite tasks: `<TASK-IDs or none>`
- Contracts to honor: `<signatures / schemas / invariants>`

## 10. Historical Decisions & Do Not Repeat
- Accepted decisions to preserve: `<[ACCEPTED] decision + rationale>`
- Do Not Repeat: `<[VERIFIED] failed approach + why>`

## 11. Design Plan & Rationale
- Recommended approach & trade-offs: <concise steps and why>

## 12. Risk Analysis & Scope to Preserve
- Regression risks: `<list>`
- Existing behaviors that MUST remain intact: `<list>`

## 13. Detailed Verification Plan & Self-Audit
- Checks: <unit / integration / edge-case checks>
- Self-Audit before returning:
  - [ ] All changes are strictly inside `Writable (Exclusive)` with no forbidden git/deploy side effects.
  - [ ] Every reported check was actually executed with exact exit code recorded.

## Response Contract
Reply using `Task Return` (YAML header + 6 fixed sections, concise & evidence-first; `<= 3500` chars total including any attached `Escalation Report`).
