# Selective Context Transfer, Checkpoint Rollover & ConversationService Boundaries

## 1. Three-List Selective Context Transfer

Never dump the full conversation transcript into a new window. Curate transfer material strictly into three buckets:

| Bucket | What Belongs Here | Rules |
| :--- | :--- | :--- |
| **Must Transfer** | Minimal essential context required on Turn 1 | • **Independent new task**: core objective, target repo/path, explicit boundaries.<br>• **Unfinished work rollover**: point **only** to the canonical main-worktree `Session Checkpoint` path and require its full `Resume & Verify` checklist—**never copy decisions or `Do Not Repeat` into a second static snapshot that can drift stale**. |
| **Optional Context** | Helpful non-blocking references | File or doc paths to inspect on demand (paths only, no full file dumps). |
| **Must Exclude** | Pollution and unsafe authority leakage | 1. Prior session's code-write, Git, or high-risk execution authority (never inherited);<br>2. Closed/obsolete task logs and resolved error traces;<br>3. Unverified `[REPORTED]` or `[ASSUMED]` claims dressed up as facts or instructions;<br>4. Unrelated module or queue implementation details. |

## 2. Hardened Checkpoint Rollover Preconditions (Priority 1A)

When handing off unfinished project work to a future/new session:
1. **Mandatory queue audit before Checkpoint update**: Explicitly pass `parent_conversation_id` to inspect `active_jobs`, `pending_queue`, and `delivered_queue` (`codex_handoff_queue(action="status", parent_conversation_id=...)`).
2. **Unconfirmed worker safety rule**: If any prior background worker has **not** been reliably confirmed terminated, **never claim write ownership has safely transferred**—record its live/unconfirmed status honestly in the Checkpoint and require fresh-worktree isolation if needed.
3. **Single-writer boundary**: Only the main-worktree **Planner / Session Owner** (`codex-orchestration`) may persist `.handoff/handoff.md` under atomic lock + `checkpoint_revision` verification.
4. **Mandatory `Resume & Verify`**: The generated starter prompt must direct the new session to execute the Checkpoint's full `Resume & Verify` checklist and re-confirm execution scope before any edits.

## 3. `ConversationService` Verified Capabilities & Two-Step Consent

Grounded in Antigravity's built-in `conversations` skill (`product.v1.ConversationService`):
- **Default mode**: Recommendation only (**0 write calls**).
- **Step 1 — Creation consent (blank/idle)**: When user approves creating a new window (without asking to run it immediately), call `CreateConversation` **omitting `prompt`** so the conversation starts empty and idle.
- **Step 2 — Execution consent**: Include `"prompt": [{"text": "..."}]` **only** when the user explicitly asks to create **and immediately start/submit** the starter prompt.
- **`projectId` & `environmentId`**: Server never infers `projectId`. Pass `projectId` (e.g., `$ANTIGRAVITY_PROJECT_ID`) **only** when the target project is clear and available—never guess; `environmentId` is valid only when `projectId` is also set.
- **Tags & Model defaults**: Creation `tags` write to `metadata.tags`; `UpdateConversation` `tags` replace `annotations.tags`; `CreateConversation` `model` defaults to `"flash"`; `ListConversations` omits `archived` and agent-started children by default.
- **Rename consent**: Call `UpdateConversation` (`annotations.title`) only after explicit user approval.
- **Permanent prohibition**: **Never** call `DeleteConversation` (`0` calls allowed).
- **Sandbox-blocked retry**: If the terminal sandbox blocks a request (connection refused / HTTP 403 / port blocked), retry **only** that blocked command outside the sandbox, subject to user approval.
- **Honest post-create reporting**: `ConversationService` has **no** UI focus-switching RPC and no documented clickable switch link. Only after receiving HTTP 200 with a real `conversation.id`, report the returned `id` and `title` and explicitly tell the user to open it manually from the sidebar.
