---
name: codex-orchestration
description: Playbook for Antigravity Orchestrator (Planner & Executor) governing task boundaries, four structured handoff protocols (Task Brief, Task Return, Session Checkpoint, Escalation), 11-state lifecycle, sequential/worktree isolation, explicit model provenance, reactive FIFO callback wakeup, and cross-session persistence.
---

# codex-orchestration: 顶层规划与四协议编排执行手册

本手册指导 Antigravity 的 **Planner（顶层规划者）** 与 **Executor（执行/验收者）** 如何与本机官方 Codex（以及 Codex 内部的 `dsh-baton`）进行可授权、可约束、可审计、可接替的协同开发。

> **按需加载原则**：以下 `references/` 与 `templates/` 按需读取，避免一次性将所有模板灌入上下文。

| 场景 | 按需读取文档 | 对应模板 |
| :--- | :--- | :--- |
| 划分委派范围、文件所有权、脏工作区与 Thread 复用路由 | `references/task-boundary.md` | `templates/task-brief-compact.md` / `templates/task-brief-full.md` |
| 定义停止点、Preflight Gate、11 态转移与异常分支 | `references/session-boundary.md` | `templates/escalation-report.md` |
| 四协议字段、YAML Schema、4 态队列与安全 `requeue` | `references/handoff-protocol.md` | `templates/task-return.md` |
| Compact/Full 路由、风险索权与独立 Read-only Reviewer | `references/handoff-routing.md` | — |
| Tier 1/2 跨会话落盘、Session Owner 原子锁与标签分离 | `references/persistence.md` | `templates/session-checkpoint.md` |

---

## 1. 先选定本机 Codex 模型与推理等级

首次派发或不确定可用模型时，先调用 `codex_list_models` 获取本机可用模型列表与默认配置：
- **常规编码 / 单测 / 中等重构**：优先本机默认主力编码模型（如 `gpt-6.2-sol`）+ `medium`（极简改动可用 `low`）。
- **复杂架构 / 疑难 Bug / 跨模块重构 / 独立深度二审**：显式指定更强模型或提升推理等级（如 `gpt-6.2-astra` 或 `gpt-6.2-sol` + `high` / `xhigh`）。
- **严禁盲猜模型 ID**：仅使用 `codex_list_models` 返回的 `id`（或省略以沿用本机默认配置）。

---

## 2. 五层职责速查与 Planner 主动询问权

- **Layer 1 · Governance**（`rules/AGENTS.md` + `task-boundary.md`）：谁有权做什么。常规任务自主闭环，但遇**需求模糊、架构路线分叉、公共 API/Schema 破坏性变更、高风险不可逆操作或触发升级红线**时，Planner 必须主动询问用户或给出方案对比。
- **Layer 2 · Protocol**（4 种独立协议，不共用模板）：
  - `Task Brief`（Planner → Codex）：不可变执行授权快照（`Compact` / `Full` 共享 YAML 元数据 + 6 项核心字段）；派发返回的真实 `job_id` / `thread_id` 记入独立 Dispatch Receipt。
  - `Task Return`（Codex → Planner）：固定 6 段交付 + `execution` 模型与 provenance 元数据；含内嵌 `Escalation Report` 时总预算 `<= 3500` 字符（适配队列 `4000` 字符上限）。
  - `Session Checkpoint`（旧会话 → 新会话）：跨会话状态恢复入口，含 `session_owner` 原子锁版本、`parent_conversation_id`、`Do Not Repeat`、`Exact Next Action`、`Resume & Verify`。**状态可继承，执行权限不自动继承**。
  - `Escalation Report`（执行者 → Planner/用户）：7 要素阻塞上报与决策索权单。
- **Layer 3 · Runtime**（MCP + Async Callback + FIFO Queue + Hooks + Sandbox/Worktree）：仅做派发、隔离、通知与待验收完成事件按时间排队；不做 DAG、优先级调度或长期项目记忆。
- **Layer 4 · Persistence**（Tier 1 `.handoff/handoff.md` / Tier 2 `.handoff/*`）：主工作区 Planner / Session Owner 唯一写入。
- **Layer 5 · Verification**：Self-Audit + 全量 Git 核验 + 本地测试 + 复杂/高风险任务独立新线程 Read-only Reviewer。

---

## 3. 任务生命周期（8 非终态 + 3 正式终态）与硬红线

- **非终态**：`CREATED` → `DISPATCHED` → `ACKNOWLEDGED`（Codex 写文件前内部 Preflight Gate，非 Hook 监听事件）→ `RUNNING` → `RETURNED` / `BLOCKED` → `VERIFIED` / `REWORK`。
- **正式终态**：`ACCEPTED`（全部达标）、`CLOSED_PARTIAL`（部分接受并关闭父任务，剩余另建新 `task_id`）、`TERMINATED`（经授权终止）。
- **返工与版本规则**：每个授权范围 `(task_id, revision)` 拥有 `attempt = 1..3`（初跑 `1`、两轮返工 `2..3`）；达 `3` 仍不通过则转 `BLOCKED` 升级。范围/授权变更时 `revision + 1`、`attempt` 重置为 `1`。
- **所有权与线程铁律**：
  1. 写任务默认要求**干净 Git Worktree**；若目标目录有脏文件或需并行写，默认创建独立 Git Worktree。
  2. `codex_cancel_task` 返回 `cancelled` 不等于旧 Worker 已退出；无法可靠确认旧 Worker 退出时，**严禁同 Worktree 接管，必须切换新 Worktree**。
  3. **三概念解耦与 Thread 路由（V1.1）**：`task_id`（任务身份与授权）≠ `thread_id`（对话上下文）≠ `worktree`（物理写入隔离）。同项目、同工作流、同 `cwd` / `sandbox` / Worktree / 兼容模型配置且前序任务干净终态时，默认 `REUSE_THREAD`（`thread_id` 仅从当前会话已验收 `Task Return` / `Dispatch Receipt` 或权威 `Session Checkpoint` 的 `Completed Work` 查找，严禁猜测）；并行任务、跨项目、边界/模型不兼容变化、上下文污染或独立 Reviewer 强制 `NEW_THREAD`；不确定时 `ASK_USER`。
  4. **权限不继承与隔离边界**：复用 Thread **绝不继承**旧任务的 `Task Brief`、文件所有权或 `attempt` 预算——每个新 `task_id` 必须签发新 Brief、显式声明旧授权失效、重新声明 Ownership 并重跑 Preflight Gate；**仅开新 Thread 不构成安全隔离**，并行写或旧 Worker 未确认终止时仍须使用独立 Git Worktree（或阻塞升级）。

---

## 4. 异步回调唤醒、FIFO 排队与安全对账（严禁循环轮询）

1. **派发异步任务**：
   - 凡预计耗时超过 2 分钟、使用 `gpt-6.2-astra` / `high` 及以上推理，或可能触发 `dsh-baton` 二级调度的任务，一律使用 `codex_start_task`（`handoff_callback=True`），并采用 `agent_label="<task_id>-r<rev>-a<attempt>-<slug>"`。
   - `PreToolUse` Hook 仅对 `codex_start_task` 自动注入 `parent_conversation_id`；**其余所有队列命令（`status`、`wait`、`next`、`ack`、`requeue`、`clear`）必须显式传入 `parent_conversation_id`**。
2. **零轮询休眠与唤醒**：
   启动异步任务后，立即通过 `run_command`（`WaitMsBeforeAsync=500`、`IsDaemon=false`）启动后台等待器并结束本轮休眠：
   ```powershell
   python "$env:USERPROFILE/.gemini/config/plugins/codex-orchestrator/scripts/codex_handoff.py" wait --conversation "<parent_conversation_id>"
   ```
   （等待指定批次时附加 `--jobs <job1>,<job2>`）。
3. **全量核验、先落盘再 `ack`**：
   - **返回 ≠ 验收**：唤醒后先独立核验 `HEAD` vs `base_commit`（防偷提交）、`git status --porcelain -uall`（含 rename 与 untracked）、`git diff` + `git diff --cached`（含 staged）及本地测试命令。
   - **先落盘处置（或发出返工任务），再 `ack` 队列事件**（严禁直接 `ack` 未领取的 `pending` 事件）：
     ```powershell
     python "$env:USERPROFILE/.gemini/config/plugins/codex-orchestrator/scripts/codex_handoff.py" ack --conversation "<parent_conversation_id>" --event-id "<event_id>"
     ```
   - 处理完当前卡片准备结束本轮时，`Stop` Hook 会在队列仍有 `pending` 事件时自动按完成时间出队下一条，或在仍有 `active_jobs` 且完全空闲时提醒挂起 `wait`。
4. **超时对账与安全手动 `requeue`**：
   - `wait` 超时（默认 3600s，退出码 `124`）或跨会话恢复时，显式传 `parent_conversation_id` 调用 `status`（先查 `delivered_queue` 再查 `pending_queue` 与 `active_jobs`）并与 `codex_task_status(job_id)` 对账。
   - **手动 `requeue`**（`delivered -> pending`）仅可在**可靠确认旧消费者已终止或放弃**时按精确 `event_id` + `parent_conversation_id` 执行，并填写 `requeued_by` 与 `requeue_reason`；无法确认则禁止重投并升级处理。日常流程**严禁清理 `delivered` 与 `active_jobs`**。

---

## 5. 强制模型可见性汇报（含 Provenance）

每次调用 Codex 完成后，优先以执行完成返回元数据（首行 `[Codex Model: <model> | Reasoning: <reasoning_effort> | Sandbox: <sandbox> | Thread: <thread_id>]`）为准汇报，并明确来源（`execution_metadata` / `dispatch_request` / `fallback_default` / `unknown`）：
- 示例：`已委派本机 Codex（模型：gpt-6.2-sol，推理等级：medium [execution_metadata]，thread：<id>）完成 TASK-001……`
- 若运行时未暴露推理等级或模型，如实标为 `unknown`，严禁凭请求参数臆测。

---

## 6. Codex → DeepSeek Harness（`dsh-baton`）二级联动适配

当本机 Codex 启用了 `dsh-orchestrator` 插件时：
- **必须异步 `codex_start_task` + Handoff 唤醒**：规避同步 MCP 通道超时。
- **透传绝对路径 `cwd`**：便于 Codex 传给 `dsh_send`。
- **不重复拆给 `dsh-baton`**：任务已整体委派给 Codex 时由 Codex 统筹拆分与验收，Antigravity 不重复调用 `dsh-baton`。
- **保真回传**：要求 Codex 在 `Task Return` 中原样保留 `dsh` 子任务的 `session_id`、`file:line` 证据、测试退出码及任何失败/接管事实。
