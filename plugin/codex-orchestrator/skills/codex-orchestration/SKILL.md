---
name: codex-orchestration
description: Antigravity 向 Codex 委派、验收、返工、恢复或交接任务时使用。讨论协作方式、引用旧任务时不派单。
---

# Antigravity 与 Codex 协作

## 1. 先定责任和委派策略

讨论模式、举例或审视技能时不派单。**直派优先识别**。在 Antigravity 说“你和 DSH 一起做”“Antigravity + DSH”“让 DSH 实现”或调用 `/dsh-direct`，且未要求 GPT 参与时，加载 `dsh-direct`。由 Antigravity 直接管理 DSH 与验收，跳过以下 Codex 流程。三方协作只由 GPT 调 DSH。现有任务不得中途重复派单。

Antigravity 负责澄清需求、总体规划和最终验收。GPT 负责技术方案、拆分实现、管理下游和集成验证。由 GPT 管理子任务运行记录，Antigravity 只跟踪自己派出的 Codex 任务。用户直接在 Codex 发起的工作由 GPT 总控，无需这里的队列。

| 当前意图 | 处理 |
| --- | --- |
| 讨论技能、引用示例或历史 Brief | 不派单，不改变职责 |
| 普通任务、允许 GPT 按需使用 DSH、优先让 DSH 多做 | `auto`。小事本地完成，技术工作交给 GPT。偏好写入目标 |
| 明确要求三方协作、让 GPT 和 DSH 一起完成 | `required`。要求实际参与，无法满足时由 GPT 报 BLOCKED |
| 只让 GPT 执行、禁止下派、只读任务 | `forbidden`。若同时要求实际参与，先澄清冲突 |
| 只让 Antigravity 做 | 本地执行，不委派 |

明确指定 Orca 或已有 Orca Dispatch ID 时仅走 Orca。已给 GPT 的范围禁止重复直派。

## 2. 选择任务单

- 按 `references/handoff-routing.md` 选择。低风险单一交付使用 `templates/task-brief-compact.md`，耦合、跨会话、并行写或高风险任务使用 `templates/task-brief-full.md`。只传本轮必要信息，删除示例和占位注释。
- 按 `references/task-boundary.md` 定义 Ownership、基线与线程。串行同工作流且目录、权限、工作树及模型配置一致，前任务已安全结束时可复用线程。每个新任务都要重新授权。并行、边界改变或独立二审另开线程。并行写需分工作树，非 Git 项目串行。
- 任务单以 v1 YAML 代码块开头，使用绝对 cwd，正文要求 GPT 遵循 dsh-orchestrator。旧 v1 缺策略按 auto，缺余额按 3 减 attempt。首次派单或配置不确定时用 `codex_list_models` 核对可用模型及推理等级。常规任务用默认配置，复杂任务按需提升。
- 需求、架构或公共接口存在重大分歧，高风险不可逆操作缺少授权时，先给出推荐方案并征询用户。

## 3. 派单与验收

1. **派发异步任务**
   - 预计超过两分钟、高推理或可调用 DSH 的任务使用 `codex_start_task(handoff_callback=True)`。标签为 `<task_id>-r<rev>-a<attempt>-<slug>`，允许下派时加 `-dsh` 和 `timeout_sec: 4200`。标签仅用于选择等待时长。先记真实 job_id，新线程就绪后从 active_jobs 或完成事件补齐 thread_id。
   - `PreToolUse` Hook 仅对 `codex_start_task` 补齐缺失的 `parent_conversation_id` 及可识别的 DSH 等待配置。**其余所有队列命令（`status`、`wait`、`next`、`ack`、`requeue`、`clear`）必须显式传入 `parent_conversation_id`**。
2. **等待完成事件**
   启动异步任务后，立即通过 `run_command`（`WaitMsBeforeAsync=500`、`IsDaemon=false`）启动后台等待器并结束本轮等待唤醒。
   ```powershell
   python "$env:USERPROFILE/.gemini/config/plugins/codex-orchestrator/scripts/codex_handoff.py" wait --conversation "<parent_conversation_id>"
   ```
   （可能调用 DSH 时附加 `--timeout 4500`，等待指定批次时附加 `--jobs <job1>,<job2>`）。
3. **独立验收**。依据 `templates/task-return.md` 核对结果、实际改动、越界风险、集成验证和剩余返工次数。独立运行约定的关键验收检查。模块测试已有可信证据时按风险复查。高风险任务另开只读 GPT 二审。
4. **处置队列**。先记录处置与下一步，再对已领取的事件执行 `ack`。按 `references/handoff-protocol.md` 处理 pending、delivered、超时和安全重投。执行模型和推理等级仅在独立确认时标为 execution_metadata，否则实际值写 unknown。

## 4. 仅在异常或交接时加载

- 返工、取消或用户决策见 `references/session-boundary.md` 和 `templates/escalation-report.md`。同一授权共享两次返工，由发起纠错的一层扣减。仅答疑、等待和恢复不扣减。取消或超时后未确认停写前冻结原范围，由 GPT 对账。
- 切换会话见 `references/persistence.md` 和 `templates/session-checkpoint.md`。仅主工作区 Session Owner 在锁下更新 `.handoff/`，交接状态不授予写权限。
