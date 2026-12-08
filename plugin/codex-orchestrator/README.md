# Codex Orchestrator (Antigravity Plugin)

将本机 Codex 编排能力与四协议交接治理体系封装为一个独立可开关的 Antigravity 插件，统一管理：

- **Always-On Rule**：`rules/AGENTS.md`（插件级常驻路由与治理入口，严格精简在 40 行 / 4,500 bytes 预算内：顶层 Orchestrator 定位、分级委派、三边界红线与双 Skill 触发路由；仅在插件启用时生效，停用即关闭）
- **Skills（双平级独立技能，V1.1）**：
  - `/codex-orchestration`（任务编排者：`SKILL.md` + 5 份 `references/` + 5 份 YAML `templates/`，负责四协议交接、11 态/3 终态生命周期、Thread 生命周期与跨任务复用路由、`REUSE_THREAD` / `NEW_THREAD` / `ASK_USER`、Worktree 隔离、FIFO 队列与 `.handoff/` 持锁持久化）
  - `/context-governance`（会话管理者：`SKILL.md` + 5 份 `references/` + 2 份非协议用户 `templates/`，负责话题分类、五维 Context Fit、反打扰路由、窗口命名与选择性上下文迁移，复用 `Session Checkpoint` 不造第 5 协议）
- **Lifecycle Hooks**：`PreToolUse`（为 `codex_start_task` 自动注入 `parent_conversation_id`）+ `Stop`（按完成时间 FIFO 自动出队后续已完成的子任务，或提醒挂起反应式等待器）
- **MCP Server**：`codex`（桥接本机官方 `codex app-server --stdio`，支持异步回调入队、`codex_handoff_queue` 含手动 `requeue`、以及增强 Git 审计）
- **CLI 工具**：`scripts/codex_handoff.py`（支持 `wait` / `enqueue` / `status` / `next` / `ack` / `requeue` / `clear`）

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
