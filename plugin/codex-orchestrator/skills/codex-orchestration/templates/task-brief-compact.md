```yaml
schema_version: 1
protocol: task-brief
depth: compact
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

# Task Brief (Compact)

## 1. Objective
<One verifiable outcome>

## 2. Scope
<Module and necessary read-only context>

## 3. Ownership
Previous task authorization is revoked. This Task Brief supersedes all previous task scopes and permissions in this thread. Only the current Ownership declaration authorizes file modifications.
- Writable (Exclusive):
  - `<path/to/file1>`
  - `<path/to/test_file>`
- Strictly Forbidden: .handoff/ and all other paths.

## 4. Constraints
Use dsh-orchestrator within Ownership. Keep child operations private to GPT. No commits, pushes, destructive cleanup, deployments or unapproved API changes.

## 5. Acceptance Criteria
<Expected behavior and exact acceptance check>

## 6. Stop Conditions & Preflight Gate
Before editing, check cwd, sandbox, baseline, inputs and planned new paths. Return BLOCKED for conflicts, unmet required participation or decisions beyond scope.

## Response Contract
Return Task Return (YAML + six sections, including any escalation within 3500 characters). Only include task-level evidence.
