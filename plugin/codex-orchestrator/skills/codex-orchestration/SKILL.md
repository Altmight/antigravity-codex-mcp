---
name: codex-orchestration
description: Playbook for Antigravity Orchestrator (Planner & Executor) to autonomously delegate coding, refactoring, testing, and second-opinion review tasks to local Codex via CodexMCP with sequential workspace safety, explicit model visibility, reactive callback wakeup, and chronological FIFO handoff queuing.
---

# codex-orchestration: Orchestrator 自主分派 Codex 执行规范

本规范用于指导 Antigravity 的 Planner 与 Executor 如何在不打扰用户的前提下，把合适的研发子任务自主分派给本机 Codex，并保证**当前工作区串行安全**、**每次调用的模型透明可见**、**异步任务零轮询回调唤醒**以及**多子智能体按完成时间严格排队**。

## 1. 先选定本机 Codex 模型与推理等级

首次派发或不确定可用模型时，先调用 `codex_list_models` 获取本机最新可用模型列表与默认配置，按任务复杂度选择 `model` 与 `reasoning_effort`：

- **常规编码 / 单测 / 中等重构**：优先使用本机默认主力编码模型（如 `gpt-6.2-sol`）+ `medium`（简单清晰改动可用 `low`）。
- **复杂架构 / 疑难 Bug / 跨模块重构 / 深度评审**：显式指定更强模型或提升推理等级（如 `gpt-6.2-astra` 或 `gpt-6.2-sol` + `high` / `xhigh`）。
- **严禁盲猜不存在的模型 ID**：必须使用 `codex_list_models` 返回列表中的 `id`（或省略以使用 `configured_default_model`）。

## 2. Planner 规划契约

当 Planner 判断某步骤适合交给 Codex 时，必须在执行计划中显式写明：
- 调用工具：`codex_run_task`（短耗时同步编码，注意单次 MCP 通道超时约 3 分钟，复杂任务不要用它）、`codex_start_task`（推荐用于常规/复杂编码、`gpt-6.2-astra` 或 `high` 及以上深度只读方案设计，可传 `sandbox="read-only"`，支持完成回调自动入队与零轮询唤醒）、或 `codex_ask`（轻量快速只读问答/二审）。
- 建议的 `model` 与 `reasoning_effort`（凡预计耗时超过 2 分钟或可能触发二级调度的任务，一律使用 `codex_start_task` + Handoff 唤醒监听）。
- 允许改动的目录/文件范围与禁止越界项。
- Codex 完成后 Executor 要执行的本地验收命令（如单测、编译、lint）。

## 3. 编写高质量 Task Brief（不要倾倒对话全文）

Codex 可以直接读取 `cwd` 下的代码文件，因此 `prompt` 应简洁结构化：
- **目标**：要实现或修复什么行为。
- **范围**：重点涉及的文件或模块路径，明确不要改动的区域。
- **约束**：遵循项目代码规范、保持现有公共接口兼容。
- **验收**：需要满足的边界条件，以及交付前需自测的命令。

## 4. 串行工作区安全与多轮返工闭环

1. **串行写入原则**：在 `codex_run_task`（或 `codex_start_task` 运行期间）对目标 `cwd` 执行 `workspace-write` 时，Antigravity Executor **不得同时修改同一工作区文件**。
2. **多任务并发前提**：只有在目标工作区互不重叠（如不同仓库、不同 git worktree，或均为 `sandbox="read-only"` 只读评审）时，才可并发派发多个 `codex_start_task`。
3. **结果审计与本地验收**：
   - 检查返回的 `changed_files` 与 `diff_stat`，确认没有越界修改。
   - 在本地运行计划指定的测试或编译命令验证结果。
4. **返工闭环（最多 2 轮）**：
   - 若本地测试/编译失败，将关键报错信息通过**同一个 `thread_id`** 发回 Codex 修复，无需从头开新会话。
   - 若连续 2 轮仍未通过，或发现需求超出原计划假设，停止重试并交回 Planner 重新规划。

## 5. 强制模型可见性汇报格式

每次调用 Codex 完成后，工具输出首行会明确给出：
`[Codex Model: <model> | Reasoning: <reasoning_effort> | Sandbox: <sandbox> | Thread: <thread_id>]`

Executor 和最终回复给用户时，**必须明确标出本次实际使用的 Codex 模型与推理等级**，例如：
- `已委派本机 Codex（模型：gpt-6.2-sol，推理等级：medium，thread：<id>）完成修改：...`
- 若同一对话中多次调用了不同 Codex 模型，需分别列出各步骤对应的模型。

## 6. Codex → DeepSeek Harness（`dsh-baton`）二级联动适配

当本机 Codex 启用了 `dsh-orchestrator@local-plugins` 插件时，Codex 可能会根据任务规模把多文件或可并行的子任务进一步拆分委派给 DeepSeek Harness（`dsh-baton`）：
- **必须使用异步 `codex_start_task` + 回调唤醒**：避免同步 `codex_run_task` 触发 3 分钟 MCP 通道超时。
- **透传明确的工作区 `cwd`**：确保传给 Codex 的 `cwd` 为目标项目根目录的绝对路径，便于 Codex 直接传递给 `dsh_send`。
- **禁止并发改文件**：在 Codex（及其下属 `dsh` 会话）完成并返回前，Antigravity 不要同时修改同一工作区文件。
- **不要重复拆给 `dsh`**：若任务已整体交给 Codex 且 `dsh-orchestrator` 插件已开启，由 Codex 统筹拆分与验收即可，Antigravity 无需再自行调用 `dsh-baton` 造成双重调度。

## 7. 异步回调唤醒与多子智能体按时间排队（Handoff Queue + Hooks）

本插件内置持久化跨进程时间队列（严格按 `(completed_at_ns, seq)` 升序 FIFO）与 Antigravity 生命周期 Hook（`PreToolUse` + `Stop`），实现**零轮询休眠唤醒**与**多子智能体有序验收**。

### 7.1 派发异步任务（单任务 / 多子任务）
调用 `codex_start_task` 时：
- `handoff_callback` 默认 `true`，任务完成、失败或取消时自动写入本会话的 Handoff 队列。
- `parent_conversation_id` 由本插件 `PreToolUse` Hook 自动注入当前 `conversationId`（也可显式传入）。
- 派发多个子任务时，务必为每个任务提供清晰的 `agent_label`（例如 `"backend-api"`、`"unit-tests"`、`"arch-review"`），便于唤醒后一眼识别来源。

### 7.2 零轮询休眠与反应式唤醒（严禁循环轮询 `codex_task_status`）
启动 1 个或多个异步 `codex_start_task` 后，立即通过 `run_command`（设置 `WaitMsBeforeAsync=500`、`IsDaemon=false`）启动后台等待器，然后**结束本轮进入休眠等待系统通知**：

```powershell
python "$env:USERPROFILE/.gemini/config/plugins/codex-orchestrator/scripts/codex_handoff.py" wait --conversation "$env:ANTIGRAVITY_CONVERSATION_ID"
```

- 如只需等待指定批次任务，可加 `--jobs <job1>,<job2>`。
- 一旦最早完成的子任务入队，等待器会原子领取该事件（`pending -> delivered`）、输出完整 Handoff 卡片（含 `event_id`、模型/推理等级、`thread_id`、`changed_files`、`diff_stat`、`summary`/`error` 及队列剩余数量）并退出 `0`，**由 Antigravity 原生后台任务通知自动唤醒上级智能体**。

### 7.3 多子智能体按完成时间顺序排队与验收闭环
1. **逐条验收并 `ack`**：处理并验收完当前唤醒的 Handoff 后，调用 MCP 工具或 CLI 确认归档：
   - MCP：`codex_handoff_queue(action="ack", parent_conversation_id="<conversation_id>", event_id="<event_id>")`
   - CLI：`python "$env:USERPROFILE/.gemini/config/plugins/codex-orchestrator/scripts/codex_handoff.py" ack --conversation "$env:ANTIGRAVITY_CONVERSATION_ID" --event-id "<event_id>"`
2. **自动按时间续接下一条（`Stop` Hook）**：在验收第 1 个子任务期间，若第 2、3 个子智能体陆续完成，它们会自动按完成时间戳排入 FIFO 队列。当本轮处理完毕准备结束（`NO_TOOL_CALL`）时，插件的 `Stop` Hook 会：
   - 若队列中还有待处理完成事件：自动按最早完成时间出队下一条并返回 `decision: "continue"`，无缝唤醒上级继续验收，直至队列清空。
   - 若待处理队列为空、仍有运行中的 Codex 后台任务且当前无活跃等待器（`fullyIdle == true`）：提醒重新挂起一次 `codex_handoff.py wait` 后再休眠。
3. **其他子智能体 / 外部 Hook 统一入队**：除 `codex_start_task` 自动回调外，任何子智能体或外部脚本都可通过以下指令把完成结果压入同一时间队列统一排队：
   ```powershell
   python "$env:USERPROFILE/.gemini/config/plugins/codex-orchestrator/scripts/codex_handoff.py" enqueue --conversation "$env:ANTIGRAVITY_CONVERSATION_ID" --status completed --source subagent --label "<agent-name>" --summary "<交付摘要>"
   ```
4. **队列查看与清理**：随时可通过 `codex_handoff_queue(action="status" | "next" | "ack" | "clear")` 或 `codex_handoff.py status / next / ack / clear` 检查或维护当前会话队列。
