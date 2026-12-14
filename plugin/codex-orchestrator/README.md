# Codex Orchestrator (Antigravity Plugin)

将本机 Codex 编排能力与四协议交接治理体系封装为一个独立可开关的 Antigravity 插件，统一管理：

- **Always-On Rule**：`rules/AGENTS.md`（插件级常驻路由与治理入口，严格精简在 40 行 / 4,500 bytes 预算内：顶层 Orchestrator 定位、分级委派、三边界红线与双 Skill 触发路由；仅在插件启用时生效，停用即关闭）
- **Skills（双平级独立技能，V1.1）**：
  - `/codex-orchestration`（任务编排者：`SKILL.md` + 5 份 `references/` + 5 份 YAML `templates/`，负责四协议交接、11 态/3 终态生命周期、Thread 生命周期与跨任务复用路由、`REUSE_THREAD` / `NEW_THREAD` / `ASK_USER`、Worktree 隔离、FIFO 队列与 `.handoff/` 持锁持久化）
  - `/context-governance`（会话管理者：`SKILL.md` + 5 份 `references/` + 2 份非协议用户 `templates/`，负责话题分类、五维 Context Fit、反打扰路由、窗口命名与选择性上下文迁移，复用 `Session Checkpoint` 不造第 5 协议）
- **Lifecycle Hooks**：`PreToolUse`（为 `codex_start_task` 自动注入 `parent_conversation_id`）+ `Stop`（按完成时间 FIFO 自动出队后续已完成的子任务，或提醒挂起反应式等待器）
- **MCP Server**：`codex`（桥接本机官方 `codex app-server --stdio`，支持异步回调入队、`codex_handoff_queue` 含手动 `requeue`、以及增强 Git 审计）
- **CLI 工具**：`scripts/codex_handoff.py`（支持 `wait` / `enqueue` / `status` / `next` / `ack` / `requeue` / `clear`）

## 三种协作入口

| 从哪里发起 | 示例 | 分工 |
| --- | --- | --- |
| Antigravity | “三方协作开发这个功能” | Antigravity 规划和验收。GPT 拆分、管理 DSH 并集成，只回传任务级结果。 |
| Codex | “你和 DSH 一起完成这个功能” | GPT 直接管理 DSH 并最终验收，不使用 Antigravity 队列。 |
| Antigravity | “你和 DSH 一起完成这个功能” 或 `/dsh-direct` | Antigravity 直接管理 DSH 并验收，不启动 GPT。 |

明确要求协作时必须实际参与。普通任务按需分工。讨论规则、引用旧任务或只读审视不会触发派单。由直接派单者独自保管 DSH 记录。中途切换入口须先确认旧任务停写，避免同一范围重复委派。

直派依赖独立安装的 dsh-direct 技能和 Antigravity 的 dsh-baton 服务。可在 codex-local-plugins 仓库执行 `.\sync_dsh_direct.ps1`。Codex 插件开关不影响这条路径。

可写的 v1 Task Brief 以 YAML 代码块开头，支持 `orchestrator: antigravity`、`delegation_policy: auto|required|forbidden` 和 `remaining_rework: 2`。旧版缺字段默认允许按需委派，余额为 3 减 attempt。PreToolUse 对允许 DSH 的异步任务补齐 4200 秒空闲超时与 -dsh 标签，Stop 在对应批次建议 4500 秒的等待器。标签表示可能使用 DSH，不能据此判断实际参与。新线程就绪后队列更新 thread_id。非 Git 可写任务用绝对项目目录和 `base_commit: non-git`，串行执行并核对文件 SHA-256 差异。取消父任务后必须对账，无法确认 DSH 退出时禁止接管原工作树。

## 插件开关行为

在 Antigravity 的 Customizations / Plugins 页面启用或停用 **Codex Orchestrator**（实时生效，无需重启）：
- **启用**：加载 `rules/AGENTS.md`、`/codex-orchestration` 与 `/context-governance` 双技能、回调 Hook 与 `codex` MCP 工具。
- **停用**：同时停用常驻规则、隐藏双技能、停用回调 Hook 与插件内托管的 `codex` MCP 服务。

## 重新同步 / 修复安装

在 `antigravity-codex-mcp` 仓库目录运行一键同步脚本即可恢复全部插件文件：

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_codex_mcp.ps1
```

> 提示：若你之前手工或通过旧版 `-WithRule` 在 `~/.gemini/config/rules/codex-orchestrator.md` 安装过全局规则，脚本**只会检测并提示**，绝不会未经你确认自动删除或覆盖你的自定义规则文件。
