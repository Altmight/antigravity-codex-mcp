# Session Intent, Topic Classification & 5-Dimension Context Fit

## 1. Session Intent Anchor (Internal Tracking)

Maintain a lightweight internal anchor for the active conversation (do not spam it every turn; evaluate silently unless routing triggers):
- **Primary Goal**: One-sentence deliverable currently being pursued in this window.
- **Project Scope**: Repository, workspace, or domain this session belongs to.
- **Active Workstream**: Whether there are uncommitted changes, active local edits, or in-flight async Codex jobs.
- **Current Title Fitness**: Whether the conversation's visible title still reflects its actual goal.

## 2. Five-Class Topic Classification

Classify each new user request into exactly one class before checking Context Fit:

| Class | Definition | Example (while refactoring `Codex Orchestrator`) |
| :--- | :--- | :--- |
| `DIRECT_SUBTASK` | Direct sub-step, fix, review, or verification of the current Primary Goal | "Add a rename unit test for `git_audit`" |
| `RELATED_SUPPORT` | Closely related discussion, design extension, or supporting question in the same project | "How should `context-governance` coordinate with `codex-orchestration`?" |
| `BRIEF_TANGENT` | One-off, low-pollution side question answerable in 1–2 turns with no separate deliverable | "How do I check listening ports in PowerShell?" |
| `INDEPENDENT_TASK` | Distinct deliverable expected to span multiple turns, even if inside the same repo/domain | "Redesign the React dashboard UI", "Optimize an unrelated Python CLI" |
| `NEW_PROJECT` | Completely separate project, repository, or knowledge domain | "Build a standalone React budgeting app", "Plan a 5-day Tokyo trip" |

## 3. Five-Dimension Context Fit (Strict Qualitative Order: `HIGH > MEDIUM > LOW`)

Do **not** invent arbitrary numeric scores. Assess each dimension qualitatively using the strict ordering **`HIGH > MEDIUM > LOW`**:

| Dimension | Core Question | `HIGH` | `MEDIUM` | `LOW` |
| :--- | :--- | :--- | :--- | :--- |
| **1. Goal Alignment** | Does this directly serve the current Primary Goal? | Advances the exact same deliverable | Adjacent/supporting goal in the same milestone, not identical to the primary deliverable | Independent deliverable with no direct parent-child link to the Primary Goal |
| **2. Project Alignment** | Same repo, project, or workflow? | Same repo and same subsystem/workflow | Same project/repo but a distinct subsystem or tech layer (e.g., backend runtime vs frontend UI) | Different repository, project, or unrelated life/knowledge domain |
| **3. Context Dependency** | Does executing this depend on this window's prior discussion or state? | Separating loses crucial decisions/context and incurs high transfer cost | References a few conventions/decisions here, easily passed via brief context or Checkpoint ref | Nearly zero dependency; can start cleanly in a fresh window |
| **4. Cognitive Separation** | Does this require a very different expert role, stack, or mindset? | Requires a totally different role/stack/evaluation mode | Adjacent role shift within the same project (minor mental context switch) | Same expert role and reasoning mode |
| **5. Context Pollution** | Will pursuing this inject unrelated files, logs, or multi-turn clutter? | Multi-turn work pulling in unrelated code, diffs, or long error logs that dilute attention | Adds moderate adjacent context over ~2–3 turns without overwhelming the main goal | 1–2 turn self-contained exchange with negligible clutter |
