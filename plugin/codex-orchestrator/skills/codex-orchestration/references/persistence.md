# Cross-Session Persistence (Tier 1 / Tier 2) & Concurrency Control

## 1. Orthogonality & Single-Writer Authority
- **Orthogonal dimensions**: `Compact / Full` governs **task brief depth**; `Tier 1 / Tier 2` governs **cross-session persistence**. They vary independently.
- **Canonical single writer**: Across single or multiple Git worktrees, only the main-worktree **Planner / Session Owner** maintains the authoritative `.handoff/` directory. Execution agents (Codex / subagents) must **never** modify `.handoff/`.
- Recommend adding `.handoff/` to the target repository's `.gitignore` unless the user explicitly wants checkpoints versioned.

## 2. Atomic Concurrency Protection (`session_owner`)

`checkpoint_revision` detects conflicts but is **not** an atomic lock by itself. Every `.handoff/handoff.md` update MUST follow:
1. Acquire an exclusive cross-process file lock (`.handoff/.checkpoint.lock`)—or, where lock tooling is unavailable, enforce strict single-active-Planner serialization.
2. While holding the lock, re-read `.handoff/handoff.md` and verify:
   - Current session is the valid `session_owner.owner_id` (or is executing an explicit takeover of a confirmed-terminated prior owner);
   - Disk `session_owner.checkpoint_revision` matches the expected revision read before planning edits.
3. If disk `checkpoint_revision` changed, **abort overwrite**, release the lock, re-read and merge the newer state, then retry with incremented revision.
4. Atomically write a temp file and replace `.handoff/handoff.md` (`os.replace`), incrementing `checkpoint_revision + 1` and setting ISO-8601 `updated_at` with timezone.
5. Release the lock.

## 3. Tier 1 vs Tier 2 Structure & Authority

| Tier | Files | Write Rules & Authority |
| :--- | :--- | :--- |
| **Tier 1 (Default)** | `.handoff/handoff.md` | Single canonical resume entry point; atomically updated in place at session pause/end. |
| **Tier 2 (On-Demand Upgrade)** | `.handoff/handoff.md`<br>`.handoff/decisions.md`<br>`.handoff/validation.md`<br>`.handoff/archive/<YYYYMMDD-HHMM>-handoff.md` | • **`handoff.md`**: Canonical current snapshot & `Resume & Verify` entry (updated in place; tracks all active worktrees).<br>• **`decisions.md`**: Authoritative decision log (**append-only**; changing an old decision appends a new entry marking the old one `[SUPERSEDED]`).<br>• **`validation.md`**: Authoritative verification & risk log (appended with `task_id`, `commit`, command, exit code).<br>• **`archive/`**: Archived snapshots from prior milestones/upgrades. |

### Tier 1 → Tier 2 Upgrade Criteria (Semantics First)
- Reaching ~180–200 lines in `.handoff/handoff.md` is a **warning signal only**, not an automatic trigger.
- Recommend upgrading to Tier 2 (or upgrade immediately if user requests) when any of these hold:
  1. Current state snapshot and historical logs have become entangled;
  2. Resuming a new session requires reading substantial irrelevant history;
  3. Multiple long-lived architecture decisions need independent append-only tracking;
  4. Multiple agents or Git worktrees must report into one canonical checkpoint.

## 4. Separating Fact Trust Tags from Decision Lifecycle Tags

- **Fact Trust Tags** (used in `Current State`, `Completed Work`, `Active Work`, `Blockers`, `Do Not Repeat`):
  - `[VERIFIED]` — proven by executed tests/commands on current code
  - `[OBSERVED]` — seen directly in current source files or Git output
  - `[REPORTED]` — claimed by a prior agent, not yet independently re-verified
  - `[ASSUMED]` — unverified hypothesis
- **Decision Lifecycle Tags** (used exclusively in `Key Decisions` and `decisions.md`):
  - `[PROPOSED]` — suggested, not yet approved
  - `[ACCEPTED]` — approved by Planner/user
  - `[SUPERSEDED]` — replaced by a newer decision (cite replacement ID)
  - `[REJECTED]` — explicitly ruled out
