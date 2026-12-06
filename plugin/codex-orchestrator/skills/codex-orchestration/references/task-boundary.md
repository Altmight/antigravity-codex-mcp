# Task Boundary, File Ownership & Workspace Isolation

## 1. Tiered Delegation Matrix

| Category | Owner | Rules |
| :--- | :--- | :--- |
| Multi-file feature implementation, core business/algorithm/concurrency logic, comprehensive tests, large refactoring | **Codex** (`workspace-write`) | Planner writes `Task Brief`, assigns exclusive file ownership, verifies delivery before acceptance. |
| Independent code review, architecture second opinion, root-cause cross-check | **Codex** (`read-only`) | Always use a **fresh thread** (`thread_id: none`) for independent reviewers; never feed implementer's self-summary as ground truth. |
| Trivial 1–2 file edits, small config tweaks, or work needing Antigravity-only runtime tools (Browser, IDE Debug, external DB/K8s/MCP) | **Antigravity Executor** | Execute directly without unnecessary delegation overhead, while respecting active Codex file ownership. |

## 2. Two-Layer Permission Isolation

Prompt constraints alone are soft guardrails. Enforce both layers:

| Layer | Mechanism | Enforcement |
| :--- | :--- | :--- |
| **Protocol Layer (Soft)** | `Task Brief` → `Ownership` (`Writable (Exclusive)` vs `Strictly Forbidden`) + `Stop Conditions` | Explicit file-level authorization; `.handoff/` is always forbidden for execution agents. |
| **Execution Layer (Hard)** | `sandbox="read-only"` / `sandbox="workspace-write"` + **Dedicated Git Worktree** | Physical isolation for parallel writers and read-only reviewers. |

## 3. Clean Worktree Default & Dirty Workspace Rule (v1 Policy A)

1. **Write tasks require a clean Git worktree by default** (`git status --porcelain -uall` is empty).
2. **If the target worktree has uncommitted changes**:
   - **Default required action**: Create an isolated **Git Worktree** (`git worktree add ...`) for the Codex write task (`worktree_isolated: true`).
   - Do not rely on dirty-worktree overlap attribution in v1; if `git_audit` detects any overlap between `initial_dirty_files` and task changes (`preexisting_dirty_overlap`), treat attribution as compromised and audit manually before acceptance.

## 4. Ownership Reclamation & Thread Boundary Hard Rules

- **Non-overlapping parallel work**: While Codex holds exclusive write ownership of its assigned files, Planner/Executor must **never** edit those files. Planner may perform non-overlapping read-only research, planning, or isolated-worktree tasks, provided same-worktree `git diff` attribution stays clean.
- **Safe ownership reclamation (P0 Hard Rule)**:
  - `codex_cancel_task` publishes `cancelled` before interrupt completion and does not wait for the background worker thread to exit.
  - **Cancellation is NOT ownership release.** Unless the runtime provides reliable proof that the old worker has fully terminated, **never take over writing in the same worktree**—open a fresh Git worktree instead. Do not treat a `cancelled` return value or brief file-inactivity observation as proof of safety.
- **Thread boundary invariant (P0 Hard Rule)**:
  - Resuming a `thread_id` preserves the thread's original `cwd` and `sandbox`.
  - Reuse `thread_id` **only** for same-task rework when `cwd` and `sandbox` are **strictly unchanged**.
  - Whenever `cwd` or `sandbox` changes, or when launching an independent `read-only` reviewer, **always start a fresh thread** (`thread_id: none`).
