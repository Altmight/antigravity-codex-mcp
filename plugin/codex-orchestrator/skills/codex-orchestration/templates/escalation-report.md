```yaml
schema_version: 1
protocol: escalation
severity: medium # low | medium | high | critical
decision_owner: planner # planner | user
task_id: TASK-XXX
revision: 1
attempt: 1
thread_id: <thread-id-or-none>
job_id: <job-id-or-none>
```

# Escalation Report

## 1. Problem Statement
<Exact error, conflict, or boundary clash with `file:line` / command output.>

## 2. Why Plan Cannot Proceed
<Which specific Ownership boundary, constraint, or assumption conflicts with reality.>

## 3. Attempted Mitigations
- <In-scope checks/attempts + observed results, or "None — stopped at Preflight Gate">

## 4. Viable Options
- **Option A (Recommended)**: <Description>
- **Option B**: <Description>

## 5. Impact Analysis
| Option | Ownership / Scope Change | Interface / Compatibility Impact | Risk & Effort |
| :--- | :--- | :--- | :--- |
| Option A | <...> | <...> | <...> |
| Option B | <...> | <...> | <...> |

## 6. Decision Needed
- **Decision Owner**: `Planner` | `User`
- **Explicit Approval Required**: <Exact authorization or choice requested>

## 7. Current Workspace Safety State
- Can this scope be reassigned safely? `Yes / No / Unknown`. Give only the task-level reason and next action.
- Modified by this attempt: `No (clean)` | `Yes (<paths>)`
- Baseline tests passing: `Yes` | `No` | `Not run` | Rollback needed: `No` | `Yes (<how>)`
