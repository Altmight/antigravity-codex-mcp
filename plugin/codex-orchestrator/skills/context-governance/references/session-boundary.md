# Session Routing Precedence & Anti-Nagging Cooldown Lifecycle

## 1. Top-Down First-Match Precedence Table

Evaluate strictly from **Priority 0 → 1 → 2 → 3** and apply the first matching rule:

| Priority | Condition | Decision / Flow | Required Behavior |
| :--- | :--- | :--- | :--- |
| **Priority 0 · Hard Isolation Block (Narrowed)** | **Only** when at least one holds:<br>1. Same Git worktree **and** overlapping file Ownership;<br>2. Unconfirmed termination of a prior writer before same-worktree takeover;<br>3. Write-isolation safety cannot be proven (or hard security/permission clash).<br>*(Same repo ≠ same worktree: different worktrees with disjoint file ownership do NOT trigger Priority 0; hand off to `codex-orchestration` for normal planning.)* | Hard Block / `Escalation` | Never use conversation-window switching as a substitute for Git Worktree isolation. Defer write-isolation and ownership reclamation strictly to `codex-orchestration`. |
| **Priority 1A · Explicit Pause / Rollover** | User explicitly asks to pause unfinished work and continue later in a new session | **Checkpoint Rollover** | Check `active_jobs`, `pending_queue`, `delivered_queue` (explicit `parent_conversation_id`) → never claim write authority transferred if prior worker exit is unconfirmed → let main-worktree Session Owner (`codex-orchestration`) persist `.handoff/handoff.md` under lock → output short card + starter pointing to that Checkpoint (`Resume & Verify` required). |
| **Priority 1B · Explicit User Override** | User explicitly says to stay in the current window (and no Priority 0 clash) | **`CONTINUE`** + Goal Cooldown | Respect user immediately; suppress repeat split advice for this goal. |
| **Priority 1C · Explicit User Creation Consent** | User explicitly instructs to create a new window (blank or create-and-start) | **Authorized `ConversationService` Flow** | Omit `prompt` for blank/idle creation; include `prompt: [{"text": "..."}]` only when user explicitly approves immediate execution. Pass `projectId` only when the target project is clear and available (`$ANTIGRAVITY_PROJECT_ID` non-empty and same project)—never guess. Report returned `id` and `title` honestly; remind user to open it manually. |
| **Priority 2A · Ordinary Continue** | `(topic_class == BRIEF_TANGENT AND Context Pollution == LOW)` **OR** `(topic_class in {DIRECT_SUBTASK, RELATED_SUPPORT} AND Goal Alignment >= MEDIUM AND Project Alignment >= MEDIUM AND no independent new deliverable)` | **`CONTINUE`** | Completely silent; answer/execute directly with zero routing card. |
| **Priority 2B · Recommend New Session** | `topic_class in {INDEPENDENT_TASK, NEW_PROJECT}` **AND** `Context Dependency == LOW` **AND** `(Project Alignment == LOW OR (Goal Alignment == LOW AND (Context Pollution == HIGH OR Cognitive Separation == HIGH)))` | **`RECOMMEND_NEW_SESSION`** | Brief direct acknowledgment + **1 short card + 1 copyable starter** (`templates/session-routing.md` & `templates/new-session-starter.md`). Zero write calls to `ConversationService`. |
| **Priority 2C · Ambiguous Boundary** | `Project Alignment == HIGH` **AND** `Context Dependency >= MEDIUM` **AND** new request has an independent deliverable or high separation `(Cognitive Separation == HIGH OR Context Pollution == HIGH)` | **`ASK_USER`** | Concise ≤ 4-line trade-off summary + suggested window title; ask user to pick in one line. |
| **Priority 3 · Default Fallback** | Any unmatched intermediate combination | **`CONTINUE`** | Err on the side of staying quiet rather than nagging. |

## 2. Anti-Nagging Guardrails & Goal-Scoped Cooldown Lifecycle

1. **Tangent Escalation Criterion**: Turn count alone (e.g., 5 brief Q&A turns) never forces a split. Reassess a `BRIEF_TANGENT` **only** when it acquires an explicit independent deliverable or begins accumulating unrelated source files / long error logs (`Context Pollution -> HIGH`).
2. **Goal-Scoped Cooldown**:
   - When the user declines or ignores a routing recommendation for Goal X, bind a cooldown to Goal X.
   - While active, suppress **both** repeat `RECOMMEND_NEW_SESSION` cards and equivalent `ASK_USER` nudges on follow-ups to Goal X.
3. **Cooldown Scope & Expiry**:
   - **Scope**: Valid **only within the current session** by default (never persisted across sessions).
   - **Release conditions**: Cleared when (a) user explicitly asks to re-evaluate, (b) Goal X completes or is abandoned, or (c) Goal X undergoes a material scope/goal shift.
   - **Cross-project reset**: A distinct, unrelated `NEW_PROJECT` is never blocked by Goal X's cooldown and is evaluated afresh.
4. **Multi-Topic Burst Throttling**: Never emit repeated cards across consecutive small side questions; wait until a topic genuinely crystallizes into a multi-turn independent deliverable.
