"""Connect Antigravity lifecycle hooks to the Codex completion queue."""

from __future__ import annotations

import json
import os
import shlex
import sys


def _nonempty(value):
    return bool(value.strip()) if isinstance(value, str) else bool(value)


def _pre_tool(payload):
    allow = {"decision": "allow"}
    conversation = payload.get("conversationId")
    if not isinstance(conversation, str) or not conversation.strip():
        return allow

    tool_call = payload.get("toolCall", {})
    name, args = tool_call.get("name", ""), tool_call.get("args", {})
    if name == "call_mcp_tool" and args.get("ToolName") == "codex_start_task":
        arguments = args.get("Arguments", {})
        if not _nonempty(arguments.get("parent_conversation_id")):
            updated_args = {**arguments, "parent_conversation_id": conversation}
            return {**allow, "overwrite": {"Arguments": updated_args}}
    elif name.endswith("codex_start_task") and not _nonempty(args.get("parent_conversation_id")):
        return {**allow, "overwrite": {"parent_conversation_id": conversation}}
    return allow


def _quote(argument):
    if os.name == "nt":
        return "'" + argument.replace("'", "''") + "'"
    return shlex.quote(argument)


def _cli_command(script_path, subcommand, conversation, *options):
    arguments = (script_path.as_posix(), subcommand, f"--conversation={conversation}", *options)
    return "python " + " ".join(map(_quote, arguments))


def _stop(payload):
    conversation = payload.get("conversationId")
    if payload.get("terminationReason") != "NO_TOOL_CALL":
        return {}
    if not isinstance(conversation, str) or not conversation.strip():
        return {}
    execution_num = int(payload.get("executionNum") or 0)
    if execution_num >= int(os.environ.get("CODEX_HANDOFF_MAX_STOP_CONTINUATIONS", "10")):
        return {}

    from codex_handoff import SCRIPT_PATH, format_handoff_card, load_handoff_queue

    store_type, _ = load_handoff_queue()
    store = store_type()
    status = store.status(conversation)
    if status["pending_count"] > 0:
        claim = store.claim_next(conversation)
        event = claim["event"]
        if event is not None:
            card = format_handoff_card(event, claim["remaining_pending"], claim["active_count"])
            ack = _cli_command(SCRIPT_PATH, "ack", conversation, f"--event-id={event['event_id']}")
            return {
                "decision": "continue",
                "reason": f"{card}\n\nReview the result and verify any changes. After handling the Handoff, acknowledge it with:\n{ack}",
            }
    elif status["active_count"] > 0 and payload.get("fullyIdle") is True and payload.get("continuationActive") is False:
        jobs = ", ".join(status["active_jobs"])
        wait = _cli_command(SCRIPT_PATH, "wait", conversation)
        return {
            "decision": "continue",
            "reason": (
                f"There are still {status['active_count']} active Codex background tasks. job_ids: {jobs}\n"
                f"Start the Handoff watcher using run_command with WaitMsBeforeAsync=500 and this command:\n{wait}"
            ),
        }
    return {}


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    fallback = {"decision": "allow"} if mode == "pre-tool" else {}
    try:
        handler = {"pre-tool": _pre_tool, "stop": _stop}[mode]
        response = handler(json.load(sys.stdin.buffer))
    except (Exception, KeyboardInterrupt):
        response = fallback
    print(json.dumps(response))


if __name__ == "__main__":
    main()
