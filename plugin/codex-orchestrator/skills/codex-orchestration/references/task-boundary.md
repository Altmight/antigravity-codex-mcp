# Task Boundary, File Ownership & Workspace Isolation

## 1. Tiered Delegation Matrix

| Category | Owner | Rules |
| :--- | :--- | :--- |
| Explicit Antigravity + DSH collaboration without GPT | **Antigravity** | Load `dsh-direct`. Bypass all Codex dispatch, queue and callback steps. |
| Independent implementation, core algorithms/concurrency, comprehensive tests, large refactoring | **Codex** (`workspace-write`) | Planner writes `Task Brief`, assigns exclusive file ownership, verifies delivery before acceptance. |
| Independent code review, architecture second opinion, root-cause cross-check | **Codex** (`read-only`) | Always use a **fresh thread** (`thread_id: none`) for independent reviewers; never feed implementer's self-summary as ground truth. |
| Trivial local edits, small config tweaks, or work needing Antigravity-only runtime tools (Browser, IDE Debug, external DB/K8s/MCP) | **Antigravity Executor** | Execute directly without unnecessary delegation overhead, while respecting active Codex file ownership. |

Choose by coupling, risk, context cost and testability. File count alone never decides. For delegated work Codex owns technical decomposition and integration, Antigravity owns final acceptance. Restrict DSH to a subset of current Ownership. Parallel writers require separate authorized worktrees, otherwise serialize. A read-only Codex sandbox does not constrain external DSH. Never delegate read-only work to DSH.

## 2. Two-Layer Permission Isolation

Prompt constraints alone are soft guardrails. Enforce both layers:

| Layer | Mechanism | Enforcement |
| :--- | :--- | :--- |
| **Protocol Layer (Soft)** | `Task Brief` → `Ownership` (`Writable (Exclusive)` vs `Strictly Forbidden`) + `Stop Conditions` | Explicit file-level authorization; `.handoff/` is always forbidden for execution agents. |
| **Execution Layer (Hard)** | `sandbox="read-only"` / `sandbox="workspace-write"` + **Dedicated Git Worktree** | Physical isolation for parallel writers and read-only reviewers. |

## 3. Clean Worktree Default & Dirty Workspace Rule (v1 Policy A)

1. **Git write tasks require a clean worktree by default** (`git status --porcelain -uall` is empty).
2. **If the target worktree has uncommitted changes**:
   - **Default required action**: Create an isolated **Git Worktree** (`git worktree add ...`) for the Codex write task (`worktree_isolated: true`).
   - Do not rely on dirty-worktree overlap attribution in v1; if `git_audit` detects any overlap between `initial_dirty_files` and task changes (`preexisting_dirty_overlap`), treat attribution as compromised and audit manually before acceptance.

### Non-Git projects

Use a narrowly scoped project cwd, `base_commit: non-git` and `worktree_isolated: false`. Serialize writes. Capture a file baseline before changes, preserve unrelated files, then compare additions, edits and deletions with Ownership. The Codex client computes SHA-256 snapshots for writable non-git Briefs. Treat an incomplete baseline, inaccessible files or uncertain writer exit as BLOCKED. Never initialize Git just for dispatch.

## 4. Ownership Reclamation & Thread Boundary Hard Rules

- **Non-overlapping parallel work**: While Codex holds exclusive write ownership of its assigned files, Planner/Executor must **never** edit those files. Planner may perform non-overlapping read-only research, planning, or isolated-worktree tasks, provided same-worktree `git diff` attribution stays clean.
- **Safe ownership reclamation (P0 Hard Rule)**:
  - `codex_cancel_task` publishes `cancelled` before interrupt completion and does not wait for the background worker thread to exit.
  - **Cancellation is NOT ownership release.** Unless the runtime provides reliable proof that the old worker has fully terminated, **never take over writing in the same worktree**—open a fresh Git worktree instead. Do not treat a `cancelled` return value or brief file-inactivity observation as proof of safety.
- **Thread boundary invariant & Worktree separation (P0 Hard Rule)**:
  - Resuming a `thread_id` preserves the thread's original `cwd`, `sandbox`, and session model configuration.
  - The client rejects unknown or mismatched directory and sandbox metadata before turn/start. **Thread isolation NEVER replaces Git Worktree isolation**: two Codex tasks writing to the same worktree conflict even on distinct `thread_id`s.
  - Same-worktree write conflicts or unconfirmed termination of a prior worker are **hard blocks (`BLOCKED` / Escalation)**, never solved by merely spawning a fresh thread.

## 5. Codex Thread Lifecycle & Reuse (V1.1)

### 5.1 Decouple Three Independent Concepts

| Concept | Responsibility | Reuse Policy |
| :--- | :--- | :--- |
| **`task_id`** | Task identity, authorization scope, acceptance criteria, `attempt 1..3` budget | Always freshly generated for every new task |
| **`thread_id`** | Codex conversational & codebase understanding context | Reusable across sequential related tasks in the same workstream |
| **`worktree`** | Physical filesystem & Git write isolation boundary | Shared sequentially when clean; isolated per parallel writer or unconfirmed cancel |

> **Core Invariant — Zero Permission Inheritance**: Reusing a `thread_id` transfers **conversational context ONLY**. It **never** reuses a `Task Brief` and **never** inherits prior task file ownership, constraints, or `attempt` budget. Every new `task_id` dispatched on a reused thread MUST:
> 1. Generate a brand-new `task_id` (`revision: 1`, `attempt: 1`);
> 2. Issue a brand-new `Task Brief` explicitly stating:
>    `Previous task authorization is revoked. This Task Brief supersedes all previous task scopes and permissions in this thread. Only the current Ownership declaration authorizes file modifications.`
> 3. Re-declare `Ownership` (`Writable (Exclusive)` vs `Strictly Forbidden`), `Constraints`, and `Acceptance Criteria`;
> 4. Re-execute the `Preflight Gate` before modifying any file.

### 5.2 Three-State Thread Routing Policy

```yaml
thread_routing:
  default: reuse_related_workstream

  outcomes:
    - REUSE_THREAD   # Default for sequential tasks in the same workstream
    - NEW_THREAD     # Mandatory when isolation, scope, or runtime boundaries change
    - ASK_USER       # Uncertain association or disputed context benefit vs pollution

  reuse_conditions:
    - same_project
    - same_workstream
    - same_cwd
    - same_sandbox
    - same_worktree
    - previous_task_terminal       # Cleanly ACCEPTED or CLOSED_PARTIAL (never unconfirmed cancel or active/BLOCKED)
    - no_write_conflict
    - compatible_model_config      # Requested model & reasoning_effort match the existing thread
    - authoritative_thread_record  # Verified from Task Return / Dispatch Receipt / Session Checkpoint
    - existing_thread_healthy

  force_new_thread:
    - independent_reviewer
    - different_project
    - different_cwd
    - different_sandbox
    - different_worktree
    - parallel_execution
    - incompatible_model_or_reasoning_change
    - context_contaminated
    - previous_thread_unavailable  # Includes thread/resume failure fallback
    - no_authoritative_thread_record
```

- **`REUSE_THREAD` (Default for sequential related tasks)**: Use when all `reuse_conditions` hold (e.g., consecutive feature/fix/tuning tasks in the same HALCON or repo workstream on the same clean worktree).
- **`NEW_THREAD`**: Mandatory whenever any `force_new_thread` trigger applies. If `REUSE_THREAD` fails at runtime because `thread/resume` returns unavailable/expired, fall back cleanly to `NEW_THREAD` with a complete `Task Brief` (never guess another `thread_id`).
- **`ASK_USER`**: Use when the new task is in the same project but has weak workstream coupling, where prior conversation history may either help or introduce noise/bias.

### 5.3 Authoritative `thread_id` Lookup (No Guessing)

Never rely on vague LLM memory or fabricate a `thread_id`:
1. **Within the current Antigravity session**: Read `thread_id` strictly from the accepted `Task Return` or recorded `Dispatch Receipt` of the latest cleanly completed task in that workstream.
2. **Across Antigravity sessions**: Recover `thread_id` strictly from the canonical `Session Checkpoint` (`.handoff/handoff.md` → `Completed Work` history record).
3. **Mandatory match check**: Before passing `thread_id`, verify exact match on project, `worktree`, `cwd`, `sandbox`, workstream, and compatible model/reasoning configuration.
4. **Missing or unverifiable record**: Default to `NEW_THREAD` (`thread_id: none`).

### 5.4 Thread Isolation vs Worktree Isolation Matrix

| Execution Pattern | Thread Policy | Worktree Policy |
| :--- | :--- | :--- |
| Sequential related workstream tasks (prior task cleanly terminal) | `REUSE_THREAD` (default) | Same clean worktree |
| Sequential unrelated project / different `cwd`, `sandbox`, or incompatible model | `NEW_THREAD` | Target project's clean worktree |
| Independent `read-only` Reviewer | `NEW_THREAD` (mandatory) | Same or read-only inspection target |
| Parallel write tasks (even in the same repo/project) | `NEW_THREAD` (mandatory) | **Dedicated Git Worktree per writer (mandatory)** |
| Prior worker cancelled without reliable termination proof | `NEW_THREAD` (mandatory) | **Fresh Git Worktree (never take over old worktree)** |
| Same-worktree overlapping file ownership with active worker | **Hard `BLOCKED` / Escalation** | **Forbidden** (a new Thread does NOT resolve write conflict) |
