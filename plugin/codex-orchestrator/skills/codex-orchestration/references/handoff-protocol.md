# Four Handoff Protocols, Schema Versioning & FIFO Queue Rules

## 1. Protocol Responsibility Separation

Never merge these four protocols into a single generic template:

| Protocol | Direction | Purpose | Template |
| :--- | :--- | :--- | :--- |
| **Task Brief** | Planner → Codex | Immutable execution authorization snapshot (YAML header + 6 core fields; Full adds sections 7–13) | `templates/task-brief-compact.md` / `task-brief-full.md` |
| **Task Return** | Codex → Planner | Structured result, model provenance (`execution`), and independently verifiable evidence (`<= 3500` chars) | `templates/task-return.md` |
| **Session Checkpoint** | Old Session → New Session | Project state snapshot with trust/decision tags and `Resume & Verify` (never grants automatic write authority) | `templates/session-checkpoint.md` |
| **Escalation Report** | Executor → Planner / User | 7-part structured blocker and decision request (combined with `Task Return: BLOCKED` within `<= 3500` chars) | `templates/escalation-report.md` |

## 2. Immutable Brief vs Dispatch Receipt
- A pre-dispatch `Task Brief` is an **immutable authorization snapshot** and must **not** fabricate a fake `job_id: pending` runtime ID.
- Record the actual `job_id` immediately in the **Dispatch Receipt**. A new thread initially has no ID. Fill it from active_jobs or the completion event once confirmed. Never reuse a placeholder.
- A worker may use none for Codex IDs unavailable inside its turn. Planner correlates using the actual Dispatch Receipt and event.
- Recommend naming async `agent_label` as `<task_id>-r<revision>-a<attempt>-<slug>` (e.g. `TASK-101-r1-a1-token-leeway`).

- For DSH-capable Briefs use codex_start_task with handoff_callback=true, timeout_sec=4200, agent_label ending in -dsh and watcher --timeout 4500. Retain ordinary defaults otherwise.
- Optional v1 extensions: orchestrator (antigravity), delegation_policy (auto, required or forbidden), remaining_rework (0..2). Legacy Antigravity Briefs default to antigravity, auto and 3 minus attempt. Read-only always precludes DSH. GPT retains child execution records. Planner tracks Codex only, including task outcome, remaining budget, verification and any unresolved decisions.
- Keep status, errors, ownership violations, file:line, exit codes and Codex IDs in the 3500-character return. Use an authorized evidence path or retrievable Codex result reference for overflow, never an invented link. If the queue truncates, fetch codex_task_status(job_id).result.text while available. If critical evidence is missing, request it before acceptance.

## 3. `schema_version` Compatibility & Migration
- Current version: `schema_version: 1`. Files lacking `schema_version` are treated as `schema_version: 0` (legacy).
- Missing optional fields on compatible versions default to `unknown` and are marked `[ASSUMED]` for verification.
- Only the active `Session Owner` may upgrade a `Session Checkpoint` in place during a normal update, after archiving the prior file under `.handoff/archive/` and preserving all decisions and `Do Not Repeat` items.
- Unknown newer versions (`schema_version > 1`) or missing core fields must never be overwritten or guessed—pause and escalate to the user.

## 4. FIFO Queue 4-State Lifecycle & Requeue Hard Rules

FIFO Queue manages **only chronological ordering of completed async events** (for `codex_start_task(..., handoff_callback=True)`). It does **not** manage DAG dependencies, priorities, or long-term project state.

| Logical State | Runtime State (`handoff_queue.py`) | Rule |
| :--- | :--- | :--- |
| **1. ENQUEUED** | `pending` | Created on async completion; deduplicated by `job_id` across `queue` + last 200 `history`. Never `ack` a `pending` event directly. |
| **2. CLAIMED** | `delivered` | Atomically claimed by `wait` / `next` / `Stop` hook; stays in `queue[]` (never deleted on claim). |
| **3. VERIFIED** | `delivered` (semantic) | Planner independently verifies Git state, code, and tests and **persists disposition / next action BEFORE `ack`**. |
| **4. ACKNOWLEDGED** | `acked` | Moved atomically into `history[]` (last 200 retained). Terminal and irreversible. |

### Mandatory Explicit Conversation ID
- `PreToolUse` injects `parent_conversation_id` **only** on `codex_start_task`.
- **Every queue operation** (`status`, `wait`, `next`, `ack`, `requeue`, `clear`) MUST explicitly pass `parent_conversation_id`.

### Manual `requeue` Rules (7 Hard Constraints — No Auto-Lease)
Until fencing tokens / `lease_id` exist, automatic lease requeue is forbidden. Manual `requeue` (`delivered → pending`) is allowed **only** when all 7 rules hold:
1. Exact `event_id` is provided.
2. Exact `parent_conversation_id` is provided (strict per-conversation isolation).
3. Target event is in `delivered` state (`pending` returns idempotent no-op `requeued: false`).
4. **Reliable proof** exists that the previous claimant terminated or explicitly abandoned handling; if uncertain, **do NOT requeue**—pause and escalate.
5. Audit fields (`requeued_by`, `requeue_reason`, `requeued_at`) are recorded on the event.
6. Repeated or concurrent `requeue` calls for the same event are atomic and idempotent (no duplicate events, no new `seq`).
7. Already `acked` events in `history` are strictly rejected (`requeued: false`).

### `clear` Safety Boundary
- Routine workflows must **never** clear unverified `delivered` events or `active_jobs`. Use `clear` (especially `--include-active`) only after verifying all queued items are handled or explicitly confirmed orphaned by the user/Planner.

## 5. Wait Timeout & Reconciliation SOP
- If `codex_handoff.py wait` exits with `124` (ordinary 3600s, DSH 4500s) or an error:
  1. Call `codex_handoff_queue(action="status", parent_conversation_id="<conv_id>")` and inspect `delivered_queue`, `pending_queue`, and `active_jobs`.
  2. Cross-check each active `job_id` via `codex_task_status(job_id)`:
     - Terminal job with `handoff_error`: verify directly from `task_status` result/error.
     - Still `running`: resume `wait`.
     - `Unknown job_id` (server restarted leaving orphan `active_jobs`): enter BLOCKED. Ask GPT to confirm workspace safety and reconcile queued events. Retain unverified active records. Never redispatch on a missing parent ID.
