# Handoff Depth Routing, Independent Review & Full Git Verification

## 1. Compact vs Full Auto-Routing Matrix

**Highest priority**: Explicit user choice always wins. Otherwise Planner routes automatically by **risk and coupling** (not just file count). Regardless of whether a task started as `Compact` or `Full`, hitting a high-risk or public-interface red line immediately triggers authorization/escalation and independent review.

| Scenario | Depth | Planner Action |
| :--- | :--- | :--- |
| User explicitly requests Compact or Full | User's choice | Follow directly |
| Low-risk single-file or isolated module/unit-test task (no public API change) | `Compact` | Select automatically without interrupting user |
| ≥ 3 coupled modules, or relies on multiple prior architecture decisions | `Full` | Select automatically and state reason briefly |
| Cross-module architecture refactor or competing design trade-offs | `Full` | Present options & recommendation to user before dispatching |
| Public API, core data structures, DB schema/migration | `Full` | Mandatory Full brief; **require user approval** before breaking changes |
| High-risk or irreversible actions (bulk delete, prod config, release/deploy) | `Full` | **Pause and obtain explicit user authorization** |
| Parallel multi-agent writes (isolated Git worktrees) or multi-session relay | `Full` | Mandatory Full brief with explicit ownership & interface contracts |

## 2. Independent Read-Only Reviewer Policy

To avoid implementers rubber-stamping their own changes:
- **Standard tasks (`Compact` / low risk)**: GPT checks integration. Planner audits the actual changes and runs the agreed acceptance checks. Recheck module tests when evidence is missing, stale or suspect.
- **Complex or high-risk tasks** (security, auth, concurrency, public API, schema migrations, core state machines):
  - Dispatch a **fresh-thread (`thread_id: none`) `sandbox="read-only"` Reviewer**.
  - Provide only the objective, constraints, and real `git diff` / source file paths—do **not** feed the implementer's self-summary as ground truth.
  - Select Reviewer model (e.g. `gpt-6.2-astra` or `gpt-6.2-sol` at `high`) based on availability and risk.

## 3. Full Git Verification Checklist (Planner `VERIFIED` Gate)

For non-Git projects use the file baseline in task-boundary.md and perform the same ownership and acceptance checks. For Git projects follow the full checklist below.

Never rely solely on `changed_files` or `diff_stat` alone. At `VERIFIED`, independently check:
1. **Commit drift**: Compare `base_commit` against current `git rev-parse HEAD` (catches unauthorized clean-to-clean commits).
2. **Full working tree**: Inspect `git status --porcelain -uall` (catches untracked files, staged edits, and rename source paths).
3. **Staged + unstaged diffs**: Inspect both `git diff` and `git diff --cached` (plus inspect any modified files `> 2 MiB` and any `preexisting_dirty_overlap` warnings).
4. **Ownership compliance**: Confirm zero out-of-scope edits (and zero changes under `.handoff/`).
5. **Objective verification**: Execute the agreed acceptance commands and record exact exit codes.

## 4. Model & Reasoning Provenance Reporting

Always record and report `execution` metadata in `Task Return` and user updates:
- `execution_metadata`: Reported directly by completed Codex execution metadata.
- `dispatch_request`: Only the requested parameter is known; runtime did not independently confirm.
- `fallback_default`: Populated from configured/queued defaults rather than confirmed execution output.
- `unknown`: Not exposed by runtime—report `unknown` honestly and never guess.
