# Session Naming & Rename Recommendation Rules

## 1. Standard Format

```text
[项目名称]｜[核心目标]｜[阶段/交付物]
```

- The third segment (`阶段/交付物`) may be omitted when the first two segments are already specific and unambiguous.
- Target concise length: **≤ 28 Chinese characters** or **≤ 55 English characters**.

### Good Examples
- `Codex Orchestrator｜Context Governance｜设计定稿`
- `Codex Orchestrator｜Dashboard 视觉重设计`
- `订单导出服务｜分页性能优化与单测`
- `个人记账应用｜架构设计与初始化`

### Forbidden Anti-Patterns
- Generic placeholders: "新聊天", "继续工作", "问题排查", "代码修改", "New Chat", "Debug".
- Keyword dumps: "Python asyncio FastAPI Redis Lock Debug 2026".
- Unnecessary dates/version numbers (only append when distinguishing parallel tracks of the exact same project and phase).

## 2. Current-Session Rename Suggestion

- If the active session's title has drifted materially from its real Primary Goal (e.g., started as a quick side question and evolved into a core architecture effort), mention one concise rename suggestion inline without interrupting the main answer.
- **Consent required**: Never call `ConversationService.UpdateConversation` to change `annotations.title` until the user explicitly approves the rename.
