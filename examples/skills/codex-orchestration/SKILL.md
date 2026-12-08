---
name: codex-orchestration
description: Playbook for Antigravity Orchestrator (Planner & Executor) governing task boundaries, four structured handoff protocols (Task Brief, Task Return, Session Checkpoint, Escalation), 11-state lifecycle, sequential/worktree isolation, explicit model provenance, reactive FIFO callback wakeup, and cross-session persistence.
---

# codex-orchestration: 顶层规划与四协议编排执行手册

> 本文件为独立安装示例；推荐通过 `setup_codex_mcp.ps1` 安装完整插件包 `plugin/codex-orchestrator`（内置常驻 `rules/AGENTS.md`、完整 `references/` 与 5 份 YAML 元数据块 `templates/`、以及 `PreToolUse` / `Stop` Hooks）。

## 1. 模型选择与强制 Provenance 汇报
- 首次派发或不确定模型时先调 `codex_list_models`，严禁盲猜不存在的模型 ID。
- 常规编码/单测优先默认主力编码模型 + `medium`；复杂架构/并发/跨模块重构/独立二审优先强模型（如 `gpt-6.2-astra`）或 `high` 以上推理等级。
- 汇报时必须以执行完成返回元数据为准，并明确来源（`execution_metadata` / `dispatch_request` / `fallback_default` / `unknown`），未知如实标 `unknown`。

## 2. 四协议分离与 11 态/3 终态生命周期
- **四协议**：`Task Brief`（不可变执行授权快照，YAML 头 + 6 核心字段；Full 扩展背景/依赖/风险/测试）、`Task Return`（固定 6 段 + `execution` 模型元数据，合集 `<= 3500` 字符）、`Session Checkpoint`（跨会话状态恢复，含 `session_owner`、`parent_conversation_id`、`Do Not Repeat`、`Exact Next Action`、`Resume & Verify`；状态可继承，执行权限不自动继承）、`Escalation Report`（7 要素阻塞索权单）。
- **状态机**：8 非终态（`CREATED`, `DISPATCHED`, `ACKNOWLEDGED` [内部 Preflight Gate], `RUNNING`, `RETURNED`, `BLOCKED`, `VERIFIED`, `REWORK`）+ 3 正式终态（`ACCEPTED`, `CLOSED_PARTIAL`, `TERMINATED`）。
- **预算与版本**：每个授权范围 `(task_id, revision)` 拥有 `attempt 1..3`（初跑 + 最多 2 轮返工）；耗尽则转 `BLOCKED` 升级。授权范围变更时 `revision + 1`、`attempt` 重置为 `1`。

## 3. 工作区隔离、线程边界与全量核验
- 写任务默认要求**干净 Git Worktree**；若脏或并行写，默认创建独立 Git Worktree。
- `codex_cancel_task` 返回 `cancelled` 不等于旧 Worker 退出；无法可靠确认退出时禁止同 Worktree 接管，改用新 Worktree。
- **Thread 生命周期与复用（V1.1）**：`task_id` ≠ `thread_id` ≠ `worktree`。同项目、同工作流、同 `cwd`/`sandbox`/Worktree/兼容模型配置且前序任务干净终态时默认 `REUSE_THREAD`（`thread_id` 仅取自已验收 `Task Return`/`Dispatch Receipt` 或权威 `Session Checkpoint` 的 `Completed Work`，禁止猜测）；并行写、跨项目、边界/模型不兼容变化或独立 Reviewer 强制 `NEW_THREAD`；不确定时 `ASK_USER`。若 `thread/resume` 失败（同步报错或异步任务开跑前失败），核验零改动并落盘/`ack` 失败事件后安全降级为 `NEW_THREAD` + 完整 Brief。复用 Thread 绝不继承旧任务授权，每次必须签发新 `Task Brief` 声明旧授权失效并重跑 Preflight；仅开新 Thread 不替代 Git Worktree 隔离。
- **返回 ≠ 验收**：核验 `HEAD` vs `base_commit`、`git status --porcelain -uall`、`git diff` + `git diff --cached` 与本地测试；先落盘处置再 `ack`。

## 4. 异步回调唤醒、显式会话 ID 与安全 `requeue`
- 耗时 >2 分钟、高推理或可能触发 `dsh-baton` 的任务一律使用 `codex_start_task(handoff_callback=True)`，随即挂起后台 `codex_handoff.py wait --conversation "<parent_conversation_id>"` 零轮询休眠（严禁循环轮询 `codex_task_status`）。
- 所有队列操作（`status` / `wait` / `next` / `ack` / `requeue` / `clear`）必须显式传入 `parent_conversation_id`。
- 仅当可靠确认旧消费者已终止或放弃时才允许按精确 `event_id` 手动 `requeue`（`delivered -> pending`）；日常流程严禁清理 `delivered` 与 `active_jobs`。
- 若任务已整体委派给启用 `dsh-orchestrator` 的 Codex，Antigravity 不重复调用 `dsh-baton`，并要求 Codex 在 `Task Return` 中保真回传子任务证据。
