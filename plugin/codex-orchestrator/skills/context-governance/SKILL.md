---
name: context-governance
description: Session and context governance playbook for deciding whether a topic belongs in the current conversation, classifying topic drift, evaluating 5-dimension context fit, applying anti-nagging cooldowns, naming sessions, and preparing selective context transfers or Checkpoint rollovers without inventing a 5th handoff protocol.
---

# context-governance: 会话边界与上下文自治管理手册

本技能作为 `codex-orchestrator` 插件中与 `codex-orchestration` **平级独立**的会话治理能力，负责回答 **“当前话题应该在哪个窗口思考、应该带走什么、排除什么”**；任务拆解、文件所有权、Worktree 隔离与 `.handoff/` 持锁持久化仍严格归属 `codex-orchestration`。

> **按需加载原则**：以下 `references/` 与 `templates/` 按需读取，避免空耗上下文。

| 场景 | 按需读取文档 | 对应模板 |
| :--- | :--- | :--- |
| 识别当前意图、五分类话题与五维 Context Fit 评估 | `references/context-classification.md` | — |
| 4 级优先级路由、反打扰与目标级 Cooldown 生命周期 | `references/session-boundary.md` | `templates/session-routing.md` |
| 上下文纯净度评估与轮数/长度辅助信号判据 | `references/context-budget.md` | — |
| `[项目名称]｜[核心目标]｜[阶段/交付物]` 命名与重命名建议 | `references/session-naming.md` | — |
| 三类裁剪清单、Checkpoint Rollover 队列核查与 `ConversationService` 权限红线 | `references/context-transfer.md` | `templates/new-session-starter.md` |

---

## 1. 核心原则与双 Skill 分工红线

1. **绝不造第 5 种交接协议**：`templates/session-routing.md` 与 `templates/new-session-starter.md` 仅为面向用户的轻量卡片与可复制提示词（不含 `schema_version` / `protocol:` 头）。延续未完成工作时直接复用 `codex-orchestration` 的 **`Session Checkpoint`**（状态可继承，执行写权限绝不自动继承）。
2. **绝不因切窗绕过硬隔离**：对话窗口选择不能替代 Git Worktree 隔离。只有**同 Worktree 且 Ownership 重叠**、**旧 Worker 未确认终止而准备同 Worktree 接管**，或**无法证明隔离安全**时才触发 Priority 0 硬阻塞；不同 Worktree 且文件所有权不重叠的任务交由 `codex-orchestration` 正常规划。
3. **克制反打扰**：`CONTINUE` 保持完全静默；`ASK_USER` 控制在 ≤ 4 行；`RECOMMEND_NEW_SESSION` 最多输出 1 张短卡 + 1 份可复制启动词。

---

## 2. 六大能力与 4 级优先级决策速查

按 **Priority 0 → 1 → 2 → 3** 自上而下首次命中即定案（详细判据见 `references/context-classification.md` 与 `references/session-boundary.md`）：

- **Priority 0（硬隔离阻塞）**：同 Worktree 且 Ownership 重叠 / 旧 Worker 未确认终止拟同 Worktree 接管 / 无法证明隔离安全 → 交由 `codex-orchestration` 的 `Escalation` 或阻塞处理。
- **Priority 1A（显式暂停 / Checkpoint Rollover）**：用户要求暂停未完成工作并换窗继续 → 先显式传 `parent_conversation_id` 核查 `active_jobs` / `pending_queue` / `delivered_queue`（旧 Worker 未确认终止不得宣称写权已转移）→ 由主工作区 `Session Owner`（`codex-orchestration`）持锁落盘 `.handoff/handoff.md` → 输出仅引用该 Checkpoint 路径的短卡与启动词（强制新会话先 `Resume & Verify`）。
- **Priority 1B（显式用户否决）**：用户明确要求留在当前窗口 → `CONTINUE` 并绑定目标级 Cooldown（仅当前会话有效；用户要求重评、目标完成/放弃或实质目标变化时解除；全新 `NEW_PROJECT` 自动重评）。
- **Priority 1C（显式用户授权创建新窗口）**：用户明确要求创建新窗口 → 进入已授权 `ConversationService` 流程（创建空白窗口省略 `prompt`；仅明确要求创建并立即启动时才传 `prompt`；`projectId` 仅在目标项目明确且实际可用时传入，严禁猜测）。
- **Priority 2A / 2B / 2C（五维 Context Fit 常规路由，定性序 `HIGH > MEDIUM > LOW`）**：
  - `CONTINUE`：短暂偏题（`Pollution == LOW`），或同项目直接/相关子任务且 `Goal >= MEDIUM AND Project >= MEDIUM` 且无独立新交付物；
  - `RECOMMEND_NEW_SESSION`：`INDEPENDENT_TASK` / `NEW_PROJECT` 且 `Dependency == LOW` 且 `(Project == LOW OR (Goal == LOW AND (Pollution == HIGH OR Cognitive == HIGH)))`；
  - `ASK_USER`：`Project == HIGH` 且 `Dependency >= MEDIUM` 且具独立交付物或显著角色/污染分离。
- **Priority 3（默认兜底）**：未命中组合一律静默 `CONTINUE`。

---

## 3. `ConversationService` 两步授权与诚实汇报红线

1. **默认只推荐，0 写调用**：未经用户明确同意，严禁调用 `CreateConversation` / `UpdateConversation`。
2. **永久禁止 `DeleteConversation`**：本技能任何场景下均不得调用删除接口。
3. **两步授权分离**：仅同意“创建新窗口”时调用 `CreateConversation` **必须省略 `prompt`**（保持 idle）；仅当用户额外明确批准“立即启动/发送提示词”时才传 `"prompt": [{"text": "..."}]`。
4. **沙箱拦截与无切窗接口诚实汇报**：若命令被终端沙箱拒绝，仅允许对被拒的单条命令在获用户批准后沙箱外重试。`ConversationService` 不支持自动切换 UI 窗口焦点，创建成功仅在收到 200 并解析出真实 `conversation.id` 后回报 `id` 与 `title`，并明确提示用户在侧边栏手动打开，绝不虚报“已切换”。
