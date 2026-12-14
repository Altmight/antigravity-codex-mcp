"""Persistent cross-process completion handoff queue for Codex MCP.

One JSON document per conversation lives at ``<root>/queues/<stem>.json`` with a
companion ``<stem>.lock`` file.  Mutations are guarded by a per-file
:class:`threading.Lock` plus an OS advisory lock (``msvcrt.locking`` on Windows,
``fcntl.flock`` on POSIX), and published by writing a temporary file in the same
directory and calling :func:`os.replace` (retried briefly on Windows sharing
violations).

Document layout (version 1)::

    {"version": 1, "conversation_id": "<raw id>", "next_seq": 1,
     "updated_at_ns": 0, "active_jobs": {}, "queue": [...], "history": [...]}

``queue`` keeps pending and delivered events ordered by
``(completed_at_ns, seq)``; ``history`` keeps the last 200 acknowledged events.
``next_seq`` only grows, including across :meth:`HandoffQueueStore.clear_queue`.
``*_at_ns`` values are integer nanoseconds and are never rescaled.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any, Callable, Iterable, Iterator
import uuid

__all__ = [
    "HandoffQueueStore",
    "queue_file_path",
]

STATE_VERSION = 1
MAX_HISTORY = 200
SUMMARY_LIMIT = 4000
DEFAULT_CONVERSATION_ID = "default"
MAX_STEM_LENGTH = 96
ENCODED_STEM_PREFIX = "_id_"

STATUSES = ("completed", "failed", "cancelled")
SOURCES = ("codex_mcp", "subagent", "codex_hook")

LOCK_TIMEOUT_S = 20.0
LOCK_POLL_S = 0.01
REPLACE_ATTEMPTS = 8
REPLACE_DELAY_S = 0.025

_EPOCH_UTC = datetime(1970, 1, 1, tzinfo=timezone.utc)
_SAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]")
_RESERVED_DEVICE_RE = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[0-9\u00b9\u00b2\u00b3]|LPT[0-9\u00b9\u00b2\u00b3])$")
_WINDOWS_RESERVED_NAMES = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"})
_DIGITS_RE = re.compile(r"[+-]?\d+")


# ---------------------------------------------------------------------------
# Conversation ids and paths
# ---------------------------------------------------------------------------


def _sanitize_conversation_id(conversation_id: str) -> str:
    """Map ``conversation_id`` to ``[A-Za-z0-9._-]``, empty ids to ``default``.

    Reserved Windows device names (``con``, ``aux.txt``, ``com1`` ...) are
    prefixed with ``_`` and trailing dots/spaces are stripped so the result is
    a usable file stem on Windows.
    """
    cleaned = _SAFE_CHARS_RE.sub("_", conversation_id).rstrip(".")
    if len(cleaned) > MAX_STEM_LENGTH:
        cleaned = cleaned[:MAX_STEM_LENGTH].rstrip(". ")
    if not cleaned:
        return DEFAULT_CONVERSATION_ID
    head = cleaned.split(".", 1)[0].upper()
    if head in _WINDOWS_RESERVED_NAMES or _RESERVED_DEVICE_RE.match(head):
        cleaned = f"_{cleaned}"
    return cleaned


def _raw_conversation_id(conversation_id: Any) -> str:
    """Conversation id as given, trimmed; ``""`` for ``None``."""
    return "" if conversation_id is None else str(conversation_id).strip()


def _display_conversation_id(conversation_id: Any) -> str:
    """Id recorded in the document and in events: the raw id, never a stem."""
    return _raw_conversation_id(conversation_id) or DEFAULT_CONVERSATION_ID


def _conversation_stem(conversation_id: Any) -> str:
    """File stem for ``conversation_id``.

    A clean lower-case id keeps its exact name.  Ids that sanitisation would
    rewrite (and upper-case ids, which would otherwise collide on Windows'
    case-insensitive filesystem) get a digest suffix so distinct ids stay in
    distinct files.
    """
    raw = _raw_conversation_id(conversation_id)
    if not raw:
        return DEFAULT_CONVERSATION_ID
    stem = _sanitize_conversation_id(raw)
    if stem == raw and raw == raw.lower() and not raw.startswith(ENCODED_STEM_PREFIX):
        return stem
    digest = hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()[:20]
    return f"{ENCODED_STEM_PREFIX}{stem.lower()}_{digest}"


def _resolve_root(root: Path | str | None) -> Path:
    if root is not None:
        return Path(root).expanduser()
    env_root = os.environ.get("CODEX_HANDOFF_DIR", "").strip()
    if env_root:
        return Path(env_root).expanduser()
    return Path.home() / ".gemini" / "config" / "codex-handoff"


def queue_file_path(root: Path | str | None, conversation_id: Any) -> Path:
    """Path of the JSON payload for ``conversation_id`` (no locking, no I/O)."""
    return _resolve_root(root) / "queues" / f"{_conversation_stem(conversation_id)}.json"


# ---------------------------------------------------------------------------
# Locking
# ---------------------------------------------------------------------------

_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


def _thread_lock_for(key: str) -> threading.Lock:
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = _THREAD_LOCKS[key] = threading.Lock()
        return lock


def _acquire_os_lock(handle: Any) -> None:
    """Hold the exclusive advisory lock on ``handle``, polling until timeout."""
    deadline = time.monotonic() + LOCK_TIMEOUT_S
    lock_byte = 1
    if os.name == "nt":  # pragma: no cover - platform specific
        import msvcrt

        while True:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, lock_byte)
                return
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError("timed out waiting for the handoff queue lock") from exc
                time.sleep(LOCK_POLL_S)
    else:
        import fcntl

        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError("timed out waiting for the handoff queue lock") from exc
                time.sleep(LOCK_POLL_S)


def _release_os_lock(handle: Any) -> None:
    with contextlib.suppress(OSError):
        if os.name == "nt":  # pragma: no cover - platform specific
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def _cross_process_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    # msvcrt can lock a byte beyond EOF, so all processes can open an empty lock file.
    with lock_path.open("a+b") as handle:
        _acquire_os_lock(handle)
        try:
            yield
        finally:
            _release_os_lock(handle)


# ---------------------------------------------------------------------------
# Atomic persistence
# ---------------------------------------------------------------------------


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Serialise ``payload`` and atomically publish it at ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f"{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(REPLACE_ATTEMPTS):
            try:
                os.replace(tmp_name, str(path))
                tmp_name = ""
                break
            except PermissionError:
                # Windows: a concurrent reader may still hold the target open.
                if os.name != "nt" or attempt == REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(REPLACE_DELAY_S * (attempt + 1))
    finally:
        if tmp_name:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)


def _new_state(conversation_id: str) -> dict[str, Any]:
    return {
        "version": STATE_VERSION,
        "conversation_id": conversation_id,
        "next_seq": 1,
        "updated_at_ns": time.time_ns(),
        "active_jobs": {},
        "queue": [],
        "history": [],
    }


def _load_state(path: Path, conversation_id: str) -> dict[str, Any]:
    """Read the document; a missing file is the only case that starts empty."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _new_state(conversation_id)
    try:
        state = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"handoff queue document is not valid JSON: {path}") from exc
    if not isinstance(state, dict):
        raise ValueError(f"handoff queue document is not a JSON object: {path}")
    if state.get("version") != STATE_VERSION:
        raise ValueError(f"unsupported handoff queue version {state.get('version')!r}: {path}")
    if state.get("conversation_id") != conversation_id:
        raise ValueError(f"handoff queue conversation_id does not match: {path}")
    if not (
        isinstance(state.get("active_jobs"), dict)
        and isinstance(state.get("queue"), list)
        and isinstance(state.get("history"), list)
        and type(state.get("next_seq")) is int
        and state["next_seq"] >= 1
        and type(state.get("updated_at_ns")) is int
    ):
        raise ValueError(f"invalid handoff queue state: {path}")
    return state


# ---------------------------------------------------------------------------
# Value helpers
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iso_from_ns(value_ns: int) -> str:
    """Format nanoseconds as UTC ISO-8601 independently of platform time APIs."""
    return (_EPOCH_UTC + timedelta(microseconds=value_ns // 1000)).isoformat()


def _as_ns(value: Any) -> int | None:
    """Integer nanoseconds from an ``*_at_ns`` int, epoch seconds, or ISO text.

    Integers are already nanoseconds and are kept verbatim.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value * 1_000_000_000)
    text = str(value).strip()
    if not text:
        return None
    if _DIGITS_RE.fullmatch(text):
        return int(text)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp() * 1_000_000_000)


def _choice(value: Any, allowed: tuple[str, ...], field: str, default: str | None = None) -> str:
    if value is None and default is not None:
        return default
    text = str(value).strip().lower() if value is not None else ""
    if text not in allowed:
        raise ValueError(f"{field} must be one of {list(allowed)}, got {value!r}")
    return text


def _changed_files(value: Any) -> list[Any] | None:
    """Keep file records as received (paths or ``{"path": ...}`` dicts)."""
    if value is None:
        return None
    if isinstance(value, str):
        return [value]
    return list(value)


def _event_key(event: dict[str, Any]) -> tuple[int, int]:
    return (int(event.get("completed_at_ns") or 0), int(event.get("seq") or 0))


def _find_event_by_job_id(state: dict[str, Any], job_id: str) -> dict[str, Any] | None:
    for bucket in (state["queue"], state["history"]):
        for event in bucket:
            if event.get("job_id") == job_id:
                return event
    return None


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


class HandoffQueueStore:
    """Process-safe, thread-safe handoff queue persisted as one JSON file per conversation."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = _resolve_root(root)

    @staticmethod
    def leading_brief(prompt: str) -> dict[str, str]:
        """Read only the flat v1 header shared by the dispatch hook and client."""
        if not isinstance(prompt, str):
            return {}
        header = re.match(r"\s*```yaml\s*\n(.*?)\n```", prompt, re.DOTALL)
        if not header:
            return {}
        fields = {}
        for line in header.group(1).splitlines():
            key, sep, value = line.partition(":")
            if sep and not line.lstrip().startswith("#"):
                key = key.strip()
                if key in fields:
                    return {}
                value = value.strip()
                if value.startswith(("'", '"')) and value[0] in value[1:]:
                    fields[key] = value[1:value.rindex(value[0])]
                else:
                    fields[key] = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        if (fields.get("protocol") != "task-brief" or fields.get("schema_version") != "1"
                or fields.get("orchestrator", "antigravity") != "antigravity"):
            return {}
        return fields

    def bind_thread(self, conversation_id: Any, job_id: str, thread_id: str) -> None:
        """Publish the actual thread before turn/start, without resurrecting cancelled jobs."""
        with self._transaction(conversation_id) as (state, save):
            job = state["active_jobs"].get(job_id)
            if not job or job.get("thread_id") not in (None, thread_id):
                raise RuntimeError("Handoff job missing or bound to another thread.")
            if job.get("thread_id") is None:
                job["thread_id"] = thread_id
                save()

    @contextlib.contextmanager
    def _transaction(
        self, conversation_id: Any
    ) -> Iterator[tuple[dict[str, Any], Callable[[], None]]]:
        path = queue_file_path(self.root, conversation_id)
        key = os.path.normcase(os.path.abspath(str(path)))
        with _thread_lock_for(key):
            with _cross_process_lock(path.with_suffix(".lock")):
                state = _load_state(path, _display_conversation_id(conversation_id))

                def save() -> None:
                    state["updated_at_ns"] = time.time_ns()
                    _atomic_write_json(path, state)

                yield state, save

    def register_active(
        self,
        conversation_id: Any,
        job_id: str,
        *,
        agent_label: str | None = None,
        cwd: str | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        sandbox: str | None = None,
        thread_id: str | None = None,
        started_at: str | None = None,
        started_at_ns: int | None = None,
    ) -> None:
        """Record an in-flight job, keeping the metadata a later event needs."""
        job_key = "" if job_id is None else str(job_id)
        if not job_key:
            raise ValueError("job_id must be a non-empty string")
        started_ns = _as_ns(started_at_ns) if started_at_ns is not None else _as_ns(started_at)
        if started_ns is None:
            started_ns = time.time_ns()
        if not started_at:
            started_at = _iso_from_ns(started_ns)
        with self._transaction(conversation_id) as (state, save):
            state["active_jobs"][job_key] = {
                "job_id": job_key,
                "thread_id": thread_id,
                "parent_conversation_id": _display_conversation_id(conversation_id),
                "agent_label": agent_label,
                "started_at": started_at,
                "started_at_ns": started_ns,
                "cwd": cwd,
                "model": model,
                "reasoning_effort": reasoning_effort,
                "sandbox": sandbox,
            }
            save()

    def enqueue_completion(
        self,
        conversation_id: Any,
        *,
        status: str,
        source: str = "codex_mcp",
        job_id: str | None = None,
        thread_id: str | None = None,
        agent_label: str | None = None,
        started_at: str | None = None,
        completed_at: str | None = None,
        completed_at_ns: int | None = None,
        duration_ms: int | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        sandbox: str | None = None,
        cwd: str | None = None,
        changed_files: Iterable[str | dict[str, Any]] | str | None = None,
        diff_stat: Any = None,
        summary: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        """Enqueue a completion event, merging and clearing its active record.

        Idempotent per ``job_id`` across ``queue`` and ``history``: a repeat call
        returns the stored event unchanged and allocates no new ``seq``.
        """
        job_key = None if job_id is None else str(job_id)
        status_value = _choice(status, STATUSES, "status")
        source_value = _choice(source, SOURCES, "source", default="codex_mcp")
        completed_ns = _as_ns(completed_at_ns) if completed_at_ns is not None else _as_ns(completed_at)
        if completed_ns is None:
            completed_ns = time.time_ns()
        with self._transaction(conversation_id) as (state, save):
            if job_key:
                existing = _find_event_by_job_id(state, job_key)
                if existing is not None:
                    return existing
            active = state["active_jobs"].pop(job_key, {}) if job_key else {}
            active = active if isinstance(active, dict) else {}

            def pick(explicit: Any, key: str) -> Any:
                return explicit if explicit is not None else active.get(key)

            started_text = pick(started_at, "started_at")
            started_ns = _as_ns(active.get("started_at_ns"))
            if started_ns is None:
                started_ns = _as_ns(started_text)
            if duration_ms is None and started_ns is not None:
                duration_ms = max(0, (completed_ns - started_ns) // 1_000_000)
            seq = int(state["next_seq"])
            state["next_seq"] = seq + 1
            summary_text = None if summary is None else str(summary)[:SUMMARY_LIMIT]
            event = {
                "event_id": f"evt_{uuid.uuid4().hex[:12]}",
                "seq": seq,
                "state": "pending",
                "status": status_value,
                "source": source_value,
                "job_id": job_key,
                "thread_id": pick(thread_id, "thread_id"),
                "parent_conversation_id": pick(None, "parent_conversation_id")
                or _display_conversation_id(conversation_id),
                "agent_label": pick(agent_label, "agent_label"),
                "started_at": started_text,
                "completed_at": completed_at
                if isinstance(completed_at, str) and completed_at.strip()
                else _iso_from_ns(completed_ns),
                "completed_at_ns": int(completed_ns),
                "duration_ms": None if duration_ms is None else int(duration_ms),
                "model": pick(model, "model"),
                "reasoning_effort": pick(reasoning_effort, "reasoning_effort"),
                "sandbox": pick(sandbox, "sandbox"),
                "cwd": pick(cwd, "cwd"),
                "changed_files": _changed_files(changed_files),
                "diff_stat": diff_stat,
                "summary": summary_text,
                "error": error,
                "delivered_at": None,
                "acked_at": None,
            }
            state["queue"].append(event)
            state["queue"].sort(key=_event_key)
            save()
            return event

    def claim_next(
        self, conversation_id: Any, job_ids: Iterable[str] | None = None
    ) -> dict[str, Any]:
        """Claim the earliest pending event; an empty ``job_ids`` matches nothing.

        Returns ``{"event": event | None, "remaining_pending": int,
        "active_count": int}`` where ``remaining_pending`` covers the whole queue.
        """
        wanted = None if job_ids is None else {str(item) for item in job_ids}
        with self._transaction(conversation_id) as (state, save):
            state["queue"].sort(key=_event_key)
            claimed = None
            for event in state["queue"]:
                if event.get("state") != "pending":
                    continue
                if wanted is not None and event.get("job_id") not in wanted:
                    continue
                event["state"] = "delivered"
                event["delivered_at"] = _now_iso()
                claimed = event
                break
            if claimed is not None:
                save()
            return {
                "event": claimed,
                "remaining_pending": sum(1 for event in state["queue"] if event.get("state") == "pending"),
                "active_count": len(state["active_jobs"]),
            }

    def requeue_event(
        self,
        conversation_id: Any,
        event_id: str,
        *,
        requeued_by: str | None = None,
        requeue_reason: str | None = None,
    ) -> dict[str, Any]:
        """Manually return a ``delivered`` event to ``pending`` with audit metadata.

        Strict safety rules:
        - Requires exact ``conversation_id`` and non-empty ``event_id``.
        - Only transitions ``delivered -> pending``; ``pending`` returns idempotent no-op.
        - Acknowledged events in ``history`` are strictly rejected (never re-enqueued).
        - Runs inside the per-conversation thread + OS file lock so concurrent requeues are atomic.
        """
        target_id = "" if event_id is None else str(event_id).strip()
        if not target_id:
            raise ValueError("event_id must be a non-empty string")
        actor = ("" if requeued_by is None else str(requeued_by).strip()) or "manual"
        reason = ("" if requeue_reason is None else str(requeue_reason).strip()) or "manual_recovery"
        with self._transaction(conversation_id) as (state, save):
            for event in state["queue"]:
                if event.get("event_id") != target_id:
                    continue
                if event.get("state") == "pending":
                    return {"requeued": False, "reason": "already_pending", "event": event}
                if event.get("state") != "delivered":
                    return {"requeued": False, "reason": f"invalid_state:{event.get('state')}", "event": event}
                record = {
                    "event_id": target_id,
                    "requeued_by": actor,
                    "requeue_reason": reason,
                    "requeued_at": _now_iso(),
                }
                event["state"] = "pending"
                event["delivered_at"] = None
                event["requeue"] = record
                history_entries = event.get("requeue_history")
                if not isinstance(history_entries, list):
                    history_entries = []
                    event["requeue_history"] = history_entries
                history_entries.append(record)
                state["queue"].sort(key=_event_key)
                save()
                return {"requeued": True, "reason": "requeued", "event": event}
            for event in state["history"]:
                if event.get("event_id") == target_id:
                    return {"requeued": False, "reason": "already_acked", "event": event}
            return {"requeued": False, "reason": "not_found", "event": None}

    def ack_event(self, conversation_id: Any, event_id: str) -> dict[str, Any]:
        """Move ``event_id`` from ``queue`` into ``history``."""
        with self._transaction(conversation_id) as (state, save):
            for index, event in enumerate(state["queue"]):
                if event.get("event_id") != event_id:
                    continue
                state["queue"].pop(index)
                event["state"] = "acked"
                event["acked_at"] = _now_iso()
                state["history"].append(event)
                del state["history"][:-MAX_HISTORY]
                save()
                return {"acked": True, "event": event}
            for event in state["history"]:
                if event.get("event_id") == event_id:
                    return {"acked": False, "event": event}
            return {"acked": False, "event": None}

    def clear_queue(self, conversation_id: Any, include_active: bool = False) -> dict[str, Any]:
        """Drop queued events (optionally active jobs); history and seq survive."""
        with self._transaction(conversation_id) as (state, save):
            removed = len(state["queue"])
            state["queue"] = []
            active_removed = 0
            if include_active:
                active_removed = len(state["active_jobs"])
                state["active_jobs"] = {}
            if removed or active_removed:
                save()
            return {"queue_removed": removed, "active_removed": active_removed}

    def status(self, conversation_id: Any) -> dict[str, Any]:
        """Counts plus the active, pending and delivered collections."""
        with self._transaction(conversation_id) as (state, _save):
            pending = [event for event in state["queue"] if event.get("state") == "pending"]
            delivered = [event for event in state["queue"] if event.get("state") == "delivered"]
            return {
                "conversation_id": state["conversation_id"],
                "active_count": len(state["active_jobs"]),
                "pending_count": len(pending),
                "delivered_count": len(delivered),
                "history_count": len(state["history"]),
                "active_jobs": state["active_jobs"],
                "pending_queue": pending,
                "delivered_queue": delivered,
            }
