# Session Boundary, 11-State Task Lifecycle & Escalation

## 1. Stop Conditions & Preflight Gate

- **Preflight Gate (`ACKNOWLEDGED`)**: Before modifying any file (including when executing a new `task_id` on a reused `thread_id`), Codex must verify that existing inputs are present, planned new paths are authorized, `base_commit` / preconditions hold, prior task authorizations in the thread are treated as revoked, and the task is solvable strictly within the current `Writable (Exclusive)`. If Preflight fails, **edit nothing** and return `Task Return (status: BLOCKED)` + `Escalation Report`.
  - Note: `ACKNOWLEDGED` is an internal preflight gate, **not** an external event observed by FIFO Queue or Hooks.
- **Execution Stop Red Lines**: Immediately stop and escalate if continuing requires:
  - Editing any file outside `Writable (Exclusive)` (including `.handoff/`);
  - Breaking or altering public APIs, shared schemas, or database migrations without prior authorization;
  - Executing irreversible/high-risk actions (destructive cleanup, `git commit` / `git push`, deployment, data deletion);
  - Fighting repeated unexpected test failures that contradict the brief's assumptions.

## 2. Task Lifecycle (8 Non-Terminal + 3 Official Terminal States)

- **Non-terminal (8)**: `CREATED`, `DISPATCHED`, `ACKNOWLEDGED` (Preflight Gate), `RUNNING`, `RETURNED`, `BLOCKED`, `VERIFIED`, `REWORK`.
- **Official Terminal (3)**:
  - `ACCEPTED`: All acceptance criteria verified and passed.
  - `CLOSED_PARTIAL`: Completed subset verified and accepted; parent task formally closed so remaining work spawns a new `task_id` without ownership overlap.
  - `TERMINATED`: Authorized cancellation/stop; task will not continue.

### Revision & Attempt Budget Rules
- Each authorized scope `(task_id, revision)` has an attempt budget of **`1..3`**:
  - `attempt = 1`: initial execution
  - `attempt = 2`: rework round 1
  - `attempt = 3`: rework round 2 (final)
- Share two correction rounds across both layers. Start with `remaining_rework = min(3 - attempt, supplied balance)`, using 3 minus attempt when omitted. The layer initiating a correction decrements once before dispatch. A parallel batch for the same issue counts once. Persist returned balance before ack, never replenish on thread/session changes. If unknown after an interruption, reconcile before retrying.
- Advance attempt for a new Planner repair round only. Receiving a charged repair, resuming a pending question, waiting or recovering a failed transport without new execution never consumes another round. At zero balance or attempt 3, finish the current round, then escalate unresolved failures.
- **Authorized scope/constraint change** (re-authorization after `BLOCKED` or replanning): increment `revision + 1` and reset `attempt = 1` (record cumulative prior attempts in notes).

## 3. State Transition Table & Exception Branches

| From | Trigger / Condition | Owner | To | Metadata & Side Effects |
| :--- | :--- | :--- | :--- | :--- |
| `(init)` | Planner defines scope, verifies the Git or non-Git baseline | Planner | `CREATED` | Assign `task_id`, `revision=1`, `attempt=1`, `base_commit`, `worktree_isolated` |
| `CREATED` | Dispatch `Task Brief` | Planner / Executor | `DISPATCHED` | Resolve `thread_id` via `task-boundary.md` §5 (`REUSE_THREAD` / `NEW_THREAD` / `ASK_USER`); for sync calls (`codex_run_task` / `codex_ask`), immediate `thread/resume` failure falls back to `NEW_THREAD`; for async `codex_start_task`, record `job_id` immediately and `thread_id` once confirmed in Dispatch Receipt and start `wait` with explicit `parent_conversation_id` |
| `DISPATCHED` | Codex passes Preflight Gate | Codex (internal) | `ACKNOWLEDGED` | Internal gate only |
| `DISPATCHED` | Preflight Gate fails | Codex | `BLOCKED` | Edit nothing; return `Task Return (BLOCKED)` + `Escalation Report` |
| `ACKNOWLEDGED` | Begin authorized edits & self-audit | Codex | `RUNNING` | Respect Ownership & Constraints |
| `RUNNING` | Work finished (`COMPLETED` / `PARTIAL`) | Codex | `RETURNED` | Return `Task Return` with `execution` provenance (`<= 3500` chars) |
| `RUNNING` | Hit Stop Condition / blocker | Codex | `BLOCKED` | Return `Task Return (BLOCKED)` + `Escalation Report` (`<= 3500` chars combined) |
| `DISPATCHED` / `RUNNING` | **Exception A**: Crash, timeout, transport failure, or async `thread/resume` failure (no `Task Return`) | Runtime / Planner | `BLOCKED` | Reconcile `codex_task_status` + FIFO completion event + full `git status` or non-Git file baseline; if async `thread/resume` failed before starting a turn (zero edits), persist disposition, `ack` the failed event, and re-dispatch with `NEW_THREAD` (`thread_id: none`) + full Brief; otherwise assess workspace safety before retry or escalation |
| `RETURNED` | Planner audits real changes and runs acceptance checks (+ independent reviewer if complex/high-risk) | Planner (+ Reviewer) | `VERIFIED` | Queue event remains `delivered` until disposition is persisted |
| `VERIFIED` | All criteria pass, zero out-of-scope edits | Planner | `ACCEPTED` | Persist outcome, then `ack` with explicit `parent_conversation_id` |
| `VERIFIED` | **Exception B**: `PARTIAL` split needed | Planner | `CLOSED_PARTIAL` → new `CREATED` | Verify completed subset, close parent as `CLOSED_PARTIAL`, `ack` event, then create a brand-new `task_id` for remainder |
| `VERIFIED` | Failed check & `attempt < 3` and balance > 0 | Planner | `REWORK` | Persist disposition & dispatch rework (`attempt + 1`, same `revision`), **then** `ack` old event |
| `VERIFIED` | Failed check & (zero balance or `attempt == 3`), or severe boundary/assumption failure | Planner | `BLOCKED` | Persist block/escalation, then `ack` old event; escalate to Planner/user |
| `REWORK` | Dispatch rework (**Exception C**: `thread/resume` fails) | Planner / Executor | `DISPATCHED` | Reuse `thread_id` if `cwd`, `sandbox`, worktree, and model config are unchanged; if `thread/resume` fails, open fresh thread with full Brief + prior failure summary at the already allocated attempt |
| `BLOCKED` | Same-scope blocker resolved, new correction required (attempt < 3, balance > 0) | Planner | `REWORK` → `DISPATCHED` | Keep `revision`, increment `attempt + 1` |
| `BLOCKED` | Pending user decision resolved | Planner → Codex | `DISPATCHED` | Return the decision to GPT under the same task and budget, without repeating work |
| `BLOCKED` | Planner/user authorizes revised scope | Planner (+ User) | `CREATED` | Issue new Brief (`revision + 1`, `attempt = 1`); fresh thread if boundaries changed |
| `BLOCKED` | Authorized cancellation | Planner / User | `TERMINATED` | If still running, cancel & never reuse worktree without termination proof; log in Checkpoint |

### `Task Return` Status Mapping
- `COMPLETED` → `RETURNED` → `VERIFIED` → `ACCEPTED` / `REWORK (attempt < 3 and balance > 0)` / `BLOCKED`
- `PARTIAL` → `RETURNED` → `VERIFIED` → `CLOSED_PARTIAL` (then split new `task_id`) / `REWORK (attempt < 3 and balance > 0)` / `BLOCKED`
- `BLOCKED` → Escalation, resume a pending decision without a retry charge, or rework only within the remaining budget.

## Recovery through GPT

- Only GPT manages child execution. When BLOCKED, persist the task-level question, action required, write safety and remaining budget before ack. Obtain the user decision, including any action needed in Harness. Pass it back to GPT with the current task identity and authorization. GPT verifies the pending request before resuming.
- Watcher exit 124 only ends the watcher. Reconcile delivered, pending and active jobs against codex_task_status. Resume wait for a running job.
- Cancellation, missing jobs or a failed parent leave ownership locked. Ask GPT to reconcile without starting work. Keep the original scope frozen until GPT confirms safe release. Never reissue work or charge a correction for checking status.
