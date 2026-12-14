```yaml
schema_version: 1
protocol: session-checkpoint
tier: 1
session_owner:
  owner_id: <planner-session-id>
  checkpoint_revision: 1
  updated_at: "<YYYY-MM-DDTHH:MM:SSZ|±HH:MM>"
parent_conversation_id: <originating-conversation-id>
worktree_path: <canonical-main-worktree-path>
branch: <git-branch>
head_commit: <git-sha>
related_tasks:
  - TASK-001
  - TASK-002
```

# Session Checkpoint

> **Authorization Notice**: Transfers **project state only**; execution authority is NOT inherited automatically. Complete `Resume & Verify` and re-confirm current task scope before modifying files or dispatching write tasks.
> **Fact Trust Tags**: `[VERIFIED]` tested · `[OBSERVED]` seen directly in code/git · `[REPORTED]` claimed, not yet re-verified · `[ASSUMED]` unverified hypothesis.
> **Decision Status Tags**: `[PROPOSED]` · `[ACCEPTED]` · `[SUPERSEDED]` · `[REJECTED]`.

## 1. Current Goal
<Overall project or milestone goal.>

## 2. Current State
- `[OBSERVED]` <Concise snapshot of current progress.>

## 3. Completed Work
- `[VERIFIED]` `TASK-001` (`ACCEPTED`, `commit:<sha>`, `thread:<id>`, `workstream:<slug>`, `worktree:<path>`, `cwd:<path>`, `sandbox:<mode>`, `model:<model>/<effort>`): <deliverable + test evidence>

## 4. Active Work
- `[OBSERVED]` `TASK-002` (`rev:1`, `attempt:1`, `thread:<id>`, `job:<id>`, `event:<id-or-none>`, `worktree:<path>`, `ownership:<paths>`, `remaining_rework:<0..2>`): <status>
  - Next action: <decision needed or resume through Codex>. Keep ownership locked until Codex confirms it is safe to resume.

## 5. Key Decisions
- `[ACCEPTED]` `DEC-001`: <Decision + rationale> *(Tier 2: full log in `.handoff/decisions.md`)*

## 6. Constraints & Guardrails
- <Non-negotiable API, technical, security, and workflow rules>

## 7. Blockers & Open Questions
- `[OBSERVED]` <Blocker / pending decision + owner (`planner` or `user`), or "None">

## 8. Do Not Repeat
- `[VERIFIED]` <Approach tried -> why it failed -> do not repeat unless condition X changes>

## 9. Exact Next Action
1. <Concrete file/command/decision-level next action>

## 10. Resume & Verify Checklist (Mandatory before any edits)
- [ ] Run `git status --porcelain -uall` and `git rev-parse --short HEAD` to verify `head_commit` and dirty state.
- [ ] Query `codex_handoff_queue(action="status", parent_conversation_id="<parent_conversation_id>")` — inspect `delivered_queue`, `pending_queue`, and `active_jobs` BEFORE starting any new `wait`.
- [ ] Acquire checkpoint lock and check `session_owner.checkpoint_revision` before any `.handoff/` update (re-read and merge if changed).
- [ ] Read `<key file 1>` directly; re-verify any `[REPORTED]` or `[ASSUMED]` items above and run `<baseline test command>`.
- [ ] Re-confirm current task authorization scope before editing files or dispatching Codex.
