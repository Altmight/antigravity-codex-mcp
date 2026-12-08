```yaml
schema_version: 1
protocol: task-brief
depth: compact
task_id: TASK-XXX
revision: 1
attempt: 1
thread_id: none # authoritative thread_id for REUSE_THREAD (sequential same workstream/cwd/sandbox/worktree/model), or none for NEW_THREAD
cwd: <absolute-path>
sandbox: workspace-write
base_commit: <git-head-sha-or-non-git>
worktree_isolated: true
```

<!-- Immutable pre-dispatch authorization snapshot. Record real job_id & thread_id in the separate Dispatch Receipt after codex_start_task returns. -->

# Task Brief (Compact)

## 1. Objective
<Single, independently verifiable goal.>

## 2. Scope (Target Module & Read-Only Context)
- Target module / context: `<module-or-feature-area>`
- Read-only references (optional): `<path/to/ref1>`

## 3. Ownership (Single Source of Truth)
> **Thread Reuse Authorization Notice (Mandatory when `thread_id != none`)**: Previous task authorization is revoked. This Task Brief supersedes all previous task scopes and permissions in this thread. Only the current Ownership declaration authorizes file modifications.
- Writable (Exclusive):
  - `<path/to/file1>`
  - `<path/to/test_file>`
- Strictly Forbidden:
  - Any path outside `Writable (Exclusive)`
  - `.handoff/` (Planner-owned only)
  - `<other explicit forbidden paths>`

## 4. Constraints
- Keep public interfaces backward-compatible; no unauthorized third-party dependencies.
- Do NOT run `git commit`, `git push`, destructive cleanup, or deployment commands.
- <Task-specific technical constraints.>

## 5. Acceptance Criteria
- <Observable functional / edge-case condition 1>
- <Observable functional / edge-case condition 2>
- Required verification command(s): `<exact test / lint / build command>`

## 6. Stop Conditions & Preflight Gate
- **Preflight Gate (before editing any file)**: Verify target files exist, `base_commit` and assumptions hold, and task fits strictly within `Writable (Exclusive)`. If not, edit NOTHING and return `status: BLOCKED` + `Escalation Report`.
- **Stop & Escalate immediately if**: solving requires out-of-ownership edits, public API/schema changes, high-risk irreversible actions, or an unresolvable environment blocker.

## Response Contract
Reply using `Task Return` (YAML header + 6 fixed sections, concise & evidence-first; `<= 3500` chars total including any attached `Escalation Report`).
