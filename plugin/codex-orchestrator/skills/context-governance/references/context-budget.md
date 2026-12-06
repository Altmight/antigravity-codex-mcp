# Context Purity & Auxiliary Length Signals

## 1. Purity Over Raw Length

Conversation length (turn count or token size) is an **auxiliary pressure signal**, never a standalone split trigger:
- A 50-turn conversation focused tightly on a single architecture/implementation milestone is healthy (`CONTINUE`).
- A 10-turn conversation mixing 4 unrelated repositories and long stack traces is already polluted (`RECOMMEND_NEW_SESSION` on the next distinct task).

## 2. Concrete Pollution Indicators

Only cite context pollution when at least one observable symptom is present:
- Multiple unrelated codebases, tool outputs, or long terminal logs competing in context;
- Conflicting conventions or personas (e.g., strict backend lock debugging vs frontend design exploration vs personal travel planning);
- Stale, closed task failures and superseded assumptions risking confusion with current requirements.

## 3. Concise Output Budgets by Decision

Keep governance overhead lightweight so the governance layer itself never pollutes context:
- **`CONTINUE`**: 0 lines of governance boilerplate (completely silent).
- **`ASK_USER`**: ≤ 4 lines stating trade-offs and a suggested title.
- **`RECOMMEND_NEW_SESSION`**: At most **1 short routing card** + **1 copyable starter prompt**.
- **Never manufacture urgency**: Never push the user to open a new window solely because "the chat is getting long" without concrete topic drift or pollution evidence.
