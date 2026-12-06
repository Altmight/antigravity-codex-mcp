"""Claim Codex completions, or wait for the next queue update."""

from __future__ import annotations

import argparse
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
import json
import math
import os
from pathlib import Path
import sys
import time


SCRIPT_PATH = Path(__file__).resolve()


def _queue_module_paths():
    yield SCRIPT_PATH.with_name("handoff_queue.py")

    repo = os.environ.get("CODEX_MCP_REPO", "").strip()
    if repo:
        yield Path(repo).expanduser() / "codex_mcp" / "handoff_queue.py"

    config_path = SCRIPT_PATH.parents[1] / "mcp_config.json"
    try:
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
        entry_point = Path(config["mcpServers"]["codex"]["args"][0]).expanduser()
    except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError):
        pass
    else:
        repo = (config_path.parent / entry_point).resolve().parent
        yield repo / "codex_mcp" / "handoff_queue.py"

    if len(SCRIPT_PATH.parents) > 3:
        yield SCRIPT_PATH.parents[3] / "codex_mcp" / "handoff_queue.py"


@lru_cache(maxsize=1)
def load_handoff_queue():
    for path in _queue_module_paths():
        if path.is_file():
            spec = spec_from_file_location("_codex_handoff_queue", path)
            module = module_from_spec(spec)
            spec.loader.exec_module(module)
            return module.HandoffQueueStore, module.queue_file_path
    raise ImportError("Cannot find handoff_queue.py. Install the bundled copy or set CODEX_MCP_REPO.")


def format_handoff_card(event, remaining_pending, active_count):
    fields = (
        "event_id", "seq", "status", "source", "job_id", "thread_id",
        "agent_label", "model", "reasoning_effort", "sandbox", "cwd",
        "completed_at", "duration_ms", "changed_files", "diff_stat",
    )
    lines = ["Codex Handoff"]
    for key in fields:
        value = event.get(key)
        if isinstance(value, (list, dict)):
            value = json.dumps(value, ensure_ascii=False)
        lines.append(f"{key}: {'-' if value is None else value}")
    for key in ("summary", "error"):
        if event.get(key):
            lines.append(f"{key}: {event[key]}")
    lines.append(f"remaining_pending: {remaining_pending} | active_count: {active_count}")
    return "\n".join(lines)


def _file_signature(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_mtime_ns, stat.st_size


def _wait_for_event(store, path, conversation, job_ids, timeout, poll_seconds):
    deadline = time.monotonic() + timeout
    # Take the baseline before claiming so a write after the claim stays visible.
    signature = _file_signature(path)
    result = store.claim_next(conversation, job_ids)
    retry_at = time.monotonic() + 2
    while result["event"] is None:
        now = time.monotonic()
        if now >= deadline:
            return None
        time.sleep(min(poll_seconds, deadline - now, max(0, retry_at - now)))
        now = time.monotonic()
        if now >= deadline:
            return None
        current = _file_signature(path)
        if current != signature or now >= retry_at:
            signature = current
            result = store.claim_next(conversation, job_ids)
            retry_at = time.monotonic() + 2
    return result


def _print_result(result, as_json):
    if as_json:
        print(json.dumps(result))
    elif result.get("event") is not None:
        print(format_handoff_card(result["event"], result["remaining_pending"], result["active_count"]))
    else:
        print(f"No matching pending Handoff. remaining_pending: {result['remaining_pending']} "
              f"| active_count: {result['active_count']}")


def _parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    for name in ("wait", "enqueue", "status", "next", "ack", "requeue", "clear"):
        command = commands.add_parser(name)
        command.add_argument("--conversation")
        command.add_argument("--handoff-dir", type=Path)
        command.add_argument("--json", action="store_true")
        if name in ("wait", "next"):
            command.add_argument("--jobs", help="Comma-separated job IDs")
        if name == "wait":
            command.add_argument("--timeout", type=float, default=3600)
            command.add_argument("--poll-ms", type=int, default=200)
        elif name == "enqueue":
            command.add_argument("--status", choices=("completed", "failed", "cancelled"), required=True)
            command.add_argument("--source", choices=("subagent", "codex_hook", "codex_mcp"), default="codex_mcp")
            for field in ("job-id", "thread-id", "model", "sandbox", "cwd", "summary", "error"):
                command.add_argument(f"--{field}")
            command.add_argument("--label", dest="agent_label")
            command.add_argument("--reasoning", dest="reasoning_effort")
            command.add_argument("--completed-at-ns", type=int)
        elif name == "ack":
            command.add_argument("--event-id", required=True)
        elif name == "requeue":
            command.add_argument("--event-id", required=True)
            command.add_argument("--requeued-by")
            command.add_argument("--reason", dest="requeue_reason")
        elif name == "clear":
            command.add_argument("--include-active", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "wait":
        if not math.isfinite(args.timeout) or args.timeout < 0:
            parser.error("--timeout must be finite and non-negative")
        if args.poll_ms <= 0:
            parser.error("--poll-ms must be positive")
    return args


def _run(args):
    store_type, queue_file_path = load_handoff_queue()
    store = store_type(args.handoff_dir)
    conversation = (args.conversation or "").strip() or os.environ.get(
        "ANTIGRAVITY_CONVERSATION_ID", ""
    ).strip() or "default"

    if args.command in ("wait", "next"):
        job_ids = None if args.jobs is None else [job.strip() for job in args.jobs.split(",") if job.strip()]
        if args.command == "wait":
            result = _wait_for_event(
                store, queue_file_path(store.root, conversation), conversation, job_ids,
                args.timeout, args.poll_ms / 1000,
            )
            if result is None:
                message = f"Timed out waiting for a Handoff in conversation {conversation!r}."
                if args.json:
                    print(json.dumps({"event": None, "timed_out": True, "error": message}))
                else:
                    print(message, file=sys.stderr)
                return 124
        else:
            result = store.claim_next(conversation, job_ids)
        _print_result(result, args.json)
        return 0

    if args.command == "enqueue":
        result = store.enqueue_completion(
            conversation, status=args.status, source=args.source, job_id=args.job_id,
            thread_id=args.thread_id, agent_label=args.agent_label, model=args.model,
            reasoning_effort=args.reasoning_effort, sandbox=args.sandbox, cwd=args.cwd,
            summary=args.summary, error=args.error, completed_at_ns=args.completed_at_ns,
        )
        message = f"Queued Handoff {result['event_id']} (seq {result['seq']}, {result['status']})."
    elif args.command == "ack":
        result = store.ack_event(conversation, args.event_id)
        message = f"Handoff {args.event_id} acknowledged: {result['acked']}"
    elif args.command == "requeue":
        result = store.requeue_event(
            conversation,
            args.event_id,
            requeued_by=args.requeued_by,
            requeue_reason=args.requeue_reason,
        )
        message = f"Handoff {args.event_id} requeued: {result['requeued']} ({result['reason']})"
    elif args.command == "clear":
        result = store.clear_queue(conversation, include_active=args.include_active)
        message = f"Removed {result['queue_removed']} queued events and {result['active_removed']} active jobs."
    else:
        result = store.status(conversation)
        message = json.dumps(result, indent=2, ensure_ascii=False)
    print(json.dumps(result) if args.json else message)
    return 0


def main(argv=None):
    try:
        return _run(_parse_args(argv))
    except KeyboardInterrupt:
        return 130
    except (ImportError, OSError, ValueError) as exc:
        print(f"codex_handoff: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
