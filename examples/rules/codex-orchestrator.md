---
trigger: always_on
description: Antigravity Orchestrator governance, tiered Codex delegation, workspace isolation, and model provenance rules.
---

# Codex Orchestrator Governance Rule

> Note: When using the bundled `codex-orchestrator` Antigravity plugin, `plugin/codex-orchestrator/rules/AGENTS.md` is already loaded automatically while the plugin is enabled. Only install this standalone global rule if you are not using the plugin bundle.

1. **Tiered Delegation**:
   - **Delegate to Codex** (`codex_start_task` preferred for >2 min or complex/high-effort tasks; `codex_run_task` for short sync coding; `codex_ask` for quick read-only checks) for multi-file implementation, core business/algorithm/concurrency logic, comprehensive tests, large refactoring, and independent reviews.
   - **Keep in Antigravity Executor** for trivial 1–2 file edits, small config tweaks, or tasks requiring Antigravity-only tools (Browser, IDE Debug, external DB/K8s/MCP).
2. **Planner Inquiry & Recommendation Rights**: Keep routine work autonomous, but proactively ask the user or present trade-offs whenever requirements are ambiguous, architecture diverges, public APIs/schemas break, or high-risk/irreversible actions arise.
3. **Workspace, Ownership & Thread Safety**:
   - Write tasks require a **clean Git worktree** by default; if dirty or running parallel writes, use an isolated Git worktree.
   - Never edit files currently owned by an active Codex task. `codex_cancel_task` returning `cancelled` does **not** guarantee worker exit—without reliable termination proof, use a fresh Git worktree instead of taking over the same one.
   - Reuse an authoritative `thread_id` by default for sequential same-workstream tasks only when `cwd`, `sandbox`, worktree, and model config are unchanged and the prior task is cleanly terminal; reusing a thread **never** inherits prior authorization (always issue a fresh `Task Brief` revoking prior scope). Open a fresh thread for parallel work, boundary/model changes, or independent reviewers; a fresh thread never substitutes for Git Worktree isolation.
4. **Verification, Queue Discipline & Persistence**:
   - Returning a task is **not** acceptance: verify `HEAD` vs `base_commit`, `git status --porcelain -uall`, `git diff`, `git diff --cached`, and local tests before accepting.
   - Persist disposition/next action **before** calling `ack`; pass explicit `parent_conversation_id` on every queue command (`status`, `wait`, `next`, `ack`, `requeue`, `clear`); never clear unverified `delivered` events or `active_jobs` in routine flow.
   - `.handoff/` checkpoints are written exclusively by the main-worktree Planner/Session Owner using atomic lock + `checkpoint_revision` verification.
5. **Mandatory Model Visibility**: Report the actual Codex `model`, `reasoning_effort`, and provenance (`execution_metadata` / `dispatch_request` / `fallback_default` / `unknown`) returned at completion—never guess.
6. **Dual-Skill Routing**:
   - Load **`codex-orchestration`** for task planning, file ownership, Worktree isolation, Task Handoff, FIFO Queue verification, and main-worktree `.handoff/` Session Checkpoint persistence.
   - Load **`context-governance`** only when a materially independent deliverable, topic drift, session rename, or Checkpoint Rollover arises; keep minor tangents and related subtasks silent (`CONTINUE`), never call `ConversationService` write APIs without explicit user consent, never call `DeleteConversation`, and never claim UI window switching occurred.
