# Session Boundary, 11-State Task Lifecycle & Escalation

## 1. Stop Conditions & Preflight Gate

- **Preflight Gate (`ACKNOWLEDGED`)**: Before modifying any file, Codex must verify that target files exist, `base_commit` / preconditions hold, and the task is solvable strictly within `Writable (Exclusive)`. If Preflight fails, **edit nothing** and return `Task Return (status: BLOCKED)` + `Escalation Report`.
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
- **Same-scope rework or same-scope recovery from external `BLOCKED`**: keep `revision` unchanged, increment `attempt + 1`. Exhausting `attempt = 3` forbids further retry—transition to `BLOCKED` and escalate to Planner/user.
- **Authorized scope/constraint change** (re-authorization after `BLOCKED` or replanning): increment `revision + 1` and reset `attempt = 1` (record cumulative prior attempts in notes).

## 3. State Transition Table & Exception Branches

| From | Trigger / Condition | Owner | To | Metadata & Side Effects |
| :--- | :--- | :--- | :--- | :--- |
| `(init)` | Planner defines scope, verifies clean worktree (or creates isolated worktree) | Planner | `CREATED` | Assign `task_id`, `revision=1`, `attempt=1`, `base_commit`, `worktree_isolated` |
| `CREATED` | Dispatch `Task Brief` | Planner / Executor | `DISPATCHED` | Record real `job_id` & `thread_id` in Dispatch Receipt; start `wait` with explicit `parent_conversation_id` |
| `DISPATCHED` | Codex passes Preflight Gate | Codex (internal) | `ACKNOWLEDGED` | Internal gate only |
| `DISPATCHED` | Preflight Gate fails | Codex | `BLOCKED` | Edit nothing; return `Task Return (BLOCKED)` + `Escalation Report` |
| `ACKNOWLEDGED` | Begin authorized edits & self-audit | Codex | `RUNNING` | Respect Ownership & Constraints |
| `RUNNING` | Work finished (`COMPLETED` / `PARTIAL`) | Codex | `RETURNED` | Return `Task Return` with `execution` provenance (`<= 3500` chars) |
| `RUNNING` | Hit Stop Condition / blocker | Codex | `BLOCKED` | Return `Task Return (BLOCKED)` + `Escalation Report` (`<= 3500` chars combined) |
| `DISPATCHED` / `RUNNING` | **Exception A**: Crash, timeout, or transport failure (no `Task Return`) | Runtime / Planner | `BLOCKED` | Reconcile `codex_task_status` + full `git status`; assess workspace safety before retry or escalation |
| `RETURNED` | Planner performs full Git + test verification (+ independent reviewer if complex/high-risk) | Planner (+ Reviewer) | `VERIFIED` | Queue event remains `delivered` until disposition is persisted |
| `VERIFIED` | All criteria pass, zero out-of-scope edits | Planner | `ACCEPTED` | Persist outcome, then `ack` with explicit `parent_conversation_id` |
| `VERIFIED` | **Exception B**: `PARTIAL` split needed | Planner | `CLOSED_PARTIAL` → new `CREATED` | Verify completed subset, close parent as `CLOSED_PARTIAL`, `ack` event, then create a brand-new `task_id` for remainder |
| `VERIFIED` | Failed check & `attempt < 3` | Planner | `REWORK` | Persist disposition & dispatch rework (`attempt + 1`, same `revision`), **then** `ack` old event |
| `VERIFIED` | Failed check & `attempt == 3`, or severe boundary/assumption failure | Planner | `BLOCKED` | Persist block/escalation, then `ack` old event; escalate to Planner/user |
| `REWORK` | Dispatch rework (**Exception C**: `thread/resume` fails) | Planner / Executor | `DISPATCHED` | Reuse `thread_id` only if `cwd` & `sandbox` unchanged; if `thread/resume` fails, open fresh thread with full Brief + prior failure summary at `attempt + 1` |
| `BLOCKED` | Same-scope external blocker resolved (`attempt < 3`) | Planner | `REWORK` → `DISPATCHED` | Keep `revision`, increment `attempt + 1` |
| `BLOCKED` | Planner/user authorizes revised scope | Planner (+ User) | `CREATED` | Issue new Brief (`revision + 1`, `attempt = 1`); fresh thread if boundaries changed |
| `BLOCKED` | Authorized cancellation | Planner / User | `TERMINATED` | If still running, cancel & never reuse worktree without termination proof; log in Checkpoint |

### `Task Return` Status Mapping
- `COMPLETED` → `RETURNED` → `VERIFIED` → `ACCEPTED` / `REWORK (attempt < 3)` / `BLOCKED`
- `PARTIAL` → `RETURNED` → `VERIFIED` → `CLOSED_PARTIAL` (then split new `task_id`) / `REWORK (attempt < 3)` / `BLOCKED`
- `BLOCKED` → `BLOCKED` (never blindly retry) → same-scope `REWORK` / re-authorized `CREATED (rev+1)` / `TERMINATED`
