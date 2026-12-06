```yaml
schema_version: 1
protocol: task-return
task_id: TASK-XXX
revision: 1
attempt: 1
thread_id: <thread-id>
job_id: <job-id-or-none>
execution:
  requested_model: <model-or-default>
  reported_model: <actual-model-or-unknown>
  model_provenance: execution_metadata # execution_metadata | dispatch_request | fallback_default | unknown
  requested_reasoning_effort: <effort-or-default>
  reported_reasoning_effort: <actual-effort-or-unknown>
  reasoning_provenance: execution_metadata # execution_metadata | dispatch_request | fallback_default | unknown
```

# Task Return

## 1. Execution Status
`COMPLETED` | `PARTIAL` | `BLOCKED`

## 2. Summary of Work
- Completed: <concrete deliverables mapped to Acceptance Criteria>
- Not completed: <item + reason, or "None">

## 3. File Changes & Ownership Audit
- Modified: `<paths or None>` | Created: `<paths or None>` | Deleted: `<paths or None>`
- Out-of-Scope Changes: `None` (or exact paths + reason)

## 4. Verification Evidence
- `<exact command>` -> exit `<code>`, `<key metrics: e.g. 18 passed, 0 failed>`
- Not executed: `<command + reason, or "None">`
- Sub-delegation evidence (`dsh-baton`/subagents): `<session_id, file:line, exit codes, or "N/A">`

## 5. Risks & Residual Issues
- <Known limitation, edge case, potential side effect, or "None">

## 6. Recommended Next Step
- <Ready for Planner verification / Needs independent read-only review / Blocked: see Escalation Report below>
