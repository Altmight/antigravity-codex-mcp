# Codex Orchestrator (Antigravity Plugin)

将本机 Codex 编排能力封装为一个独立可开关的 Antigravity 插件，统一管理：

- **Skill**：`/codex-orchestration`（仅在插件启用时可见，关闭即隐藏）
- **Lifecycle Hooks**：`PreToolUse`（自动注入 `parent_conversation_id`）+ `Stop`（按完成时间 FIFO 自动出队后续已完成的子任务，或提醒挂起反应式等待器）
- **MCP Server**：`codex`（桥接本机官方 `codex app-server --stdio`，支持异步回调入队与 `codex_handoff_queue` 队列管理）
- **CLI 工具**：`scripts/codex_handoff.py`（支持 `wait` / `enqueue` / `status` / `next` / `ack` / `clear`）

## 插件开关行为

在 Antigravity 的 Customizations / Plugins 页面启用或停用 **Codex Orchestrator**（实时生效，无需重启）：
- **启用**：加载 `/codex-orchestration` 技能、回调 Hook 与 `codex` MCP 工具。
- **停用**：隐藏 `/codex-orchestration` 技能，并停用回调 Hook 与插件内托管的 `codex` MCP 服务。

## 重新同步 / 修复安装

在 `antigravity-codex-mcp` 仓库目录运行一键同步脚本即可恢复全部插件文件：

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_codex_mcp.ps1
```
