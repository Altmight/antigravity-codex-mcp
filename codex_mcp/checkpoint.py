"""Atomic, cross-process locked Session Checkpoint persistence with optimistic revision checks."""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any

from codex_mcp.handoff_queue import (
    REPLACE_ATTEMPTS,
    REPLACE_DELAY_S,
    _cross_process_lock,
    _thread_lock_for,
)

__all__ = [
    "CheckpointConflictError",
    "CheckpointOwnerError",
    "read_checkpoint_metadata",
    "update_checkpoint",
]


class CheckpointConflictError(RuntimeError):
    """Raised when disk ``checkpoint_revision`` diverges from ``expected_revision``."""


class CheckpointOwnerError(RuntimeError):
    """Raised when a non-owner attempts to update a checkpoint without explicit takeover."""


_YAML_BLOCK_RE = re.compile(r"\A```yaml\r?\n(.*?)\r?\n```", re.DOTALL)
_OWNER_ID_RE = re.compile(r"^([ \t]+owner_id:[ \t]*)(.+?)[ \t]*$", re.MULTILINE)
_REVISION_RE = re.compile(r"^([ \t]+checkpoint_revision:[ \t]*)(\d+)[ \t]*$", re.MULTILINE)
_UPDATED_AT_RE = re.compile(r"^([ \t]+updated_at:[ \t]*)(.+?)[ \t]*$", re.MULTILINE)


def _strip_quotes(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _parse_yaml_owner(content: str) -> dict[str, Any]:
    match = _YAML_BLOCK_RE.search(content)
    if not match:
        raise ValueError("Checkpoint file does not start with a fenced ```yaml metadata block.")
    yaml_text = match.group(1)
    owner_match = _OWNER_ID_RE.search(yaml_text)
    rev_match = _REVISION_RE.search(yaml_text)
    updated_match = _UPDATED_AT_RE.search(yaml_text)
    if not owner_match or not rev_match:
        raise ValueError("Checkpoint YAML block must contain session_owner.owner_id and session_owner.checkpoint_revision.")
    return {
        "owner_id": _strip_quotes(owner_match.group(2)),
        "checkpoint_revision": int(rev_match.group(2)),
        "updated_at": _strip_quotes(updated_match.group(2)) if updated_match else None,
    }


def read_checkpoint_metadata(path: Path | str) -> dict[str, Any] | None:
    """Read ``session_owner`` metadata from a Session Checkpoint markdown file."""
    target = Path(path)
    if not target.is_file():
        return None
    return _parse_yaml_owner(target.read_text(encoding="utf-8"))


def _rewrite_owner_block(content: str, *, owner_id: str, revision: int, updated_at: str) -> str:
    match = _YAML_BLOCK_RE.search(content)
    if not match:
        raise ValueError("New checkpoint content must start with a fenced ```yaml metadata block.")
    yaml_text = match.group(1)
    if not _OWNER_ID_RE.search(yaml_text) or not _REVISION_RE.search(yaml_text):
        raise ValueError("New checkpoint YAML block must include session_owner.owner_id and checkpoint_revision.")
    yaml_text = _OWNER_ID_RE.sub(rf"\g<1>{owner_id}", yaml_text, count=1)
    yaml_text = _REVISION_RE.sub(rf"\g<1>{revision}", yaml_text, count=1)
    if _UPDATED_AT_RE.search(yaml_text):
        yaml_text = _UPDATED_AT_RE.sub(rf'\g<1>"{updated_at}"', yaml_text, count=1)
    return f"```yaml\n{yaml_text}\n```" + content[match.end():]


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")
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
                if os.name != "nt" or attempt == REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(REPLACE_DELAY_S * (attempt + 1))
    finally:
        if tmp_name:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)


def update_checkpoint(
    path: Path | str,
    *,
    owner_id: str,
    expected_revision: int,
    content: str,
    allow_takeover: bool = False,
) -> dict[str, Any]:
    """Atomically update a Session Checkpoint under an OS + thread lock.

    - For initial creation of a missing file, pass ``expected_revision=0`` (writes revision ``1``).
    - For updates, verifies disk ``checkpoint_revision == expected_revision`` and
      ``owner_id`` match (unless ``allow_takeover=True``) while holding the lock,
      then writes ``expected_revision + 1`` atomically via ``os.replace``.
    """
    actor = str(owner_id).strip()
    if not actor:
        raise ValueError("owner_id must be a non-empty string.")
    if expected_revision < 0:
        raise ValueError("expected_revision must be >= 0.")

    target = Path(path)
    lock_path = target.parent / f".{target.name}.lock"
    key = os.path.normcase(os.path.abspath(str(target)))

    with _thread_lock_for(key):
        with _cross_process_lock(lock_path):
            if target.is_file():
                current = _parse_yaml_owner(target.read_text(encoding="utf-8"))
                disk_rev = current["checkpoint_revision"]
                disk_owner = current["owner_id"]
                if disk_rev != expected_revision:
                    raise CheckpointConflictError(
                        f"Checkpoint revision conflict on {target}: expected {expected_revision}, found {disk_rev} (owner={disk_owner})."
                    )
                if disk_owner != actor and not allow_takeover:
                    raise CheckpointOwnerError(
                        f"Checkpoint owned by {disk_owner!r}; {actor!r} must pass allow_takeover=True after confirming prior owner exited."
                    )
            else:
                if expected_revision != 0:
                    raise CheckpointConflictError(
                        f"Checkpoint {target} does not exist, cannot update expected_revision={expected_revision}."
                    )

            next_revision = expected_revision + 1
            updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            rendered = _rewrite_owner_block(
                content,
                owner_id=actor,
                revision=next_revision,
                updated_at=updated_at,
            )
            _atomic_write_text(target, rendered)
            return {
                "path": str(target),
                "owner_id": actor,
                "checkpoint_revision": next_revision,
                "updated_at": updated_at,
            }
