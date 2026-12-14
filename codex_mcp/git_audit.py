"""Git workspace fingerprinting, commit-drift detection, and changed-file delta audit."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import subprocess
from typing import Any


_STREAM_CHUNK_BYTES = 256 * 1024
_FULL_HASH_MAX_BYTES = 64 * 1024 * 1024
_SAMPLE_BYTES = 1024 * 1024

_FileFingerprint = tuple[int, int, str | None]
_EntryState = tuple[str, _FileFingerprint | None, str | None, str | None]
_GitStatusMap = dict[str, Any]


class _GitStatusSnapshot(dict[str, _EntryState]):
    """Dict-compatible git dirty-file snapshot that also tracks ``base_commit``."""

    def __init__(self, *args: Any, base_commit: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.base_commit = base_commit


def _run_git(cwd: str, args: list[str], timeout_sec: float = 10.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", "-C", cwd, *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _file_fingerprint(path: Path) -> _FileFingerprint | None:
    """Compute `(mtime_ns, size, sha1)` using streaming I/O so files >2 MiB are never skipped."""
    try:
        info = path.lstat()
    except OSError:
        return None
    if stat.S_ISDIR(info.st_mode):
        return None

    digest = None
    if stat.S_ISREG(info.st_mode):
        try:
            hasher = hashlib.sha1(usedforsecurity=False)
            with path.open("rb") as stream:
                if info.st_size <= _FULL_HASH_MAX_BYTES:
                    while chunk := stream.read(_STREAM_CHUNK_BYTES):
                        hasher.update(chunk)
                else:
                    # Extremely large files (>64 MiB): sample head, middle, and tail windows.
                    hasher.update(stream.read(_SAMPLE_BYTES))
                    mid_offset = max(0, (info.st_size // 2) - (_SAMPLE_BYTES // 2))
                    stream.seek(mid_offset)
                    hasher.update(stream.read(_SAMPLE_BYTES))
                    tail_offset = max(0, info.st_size - _SAMPLE_BYTES)
                    stream.seek(tail_offset)
                    hasher.update(stream.read(_SAMPLE_BYTES))
            digest = hasher.hexdigest()
        except OSError:
            pass
    return info.st_mtime_ns, info.st_size, digest


def _git_root(cwd: str) -> str | None:
    probe = _run_git(cwd, ["rev-parse", "--show-toplevel"])
    return probe.stdout.rstrip("\n") if probe and probe.returncode == 0 else None


def snapshot_non_git(cwd: str) -> dict[str, str]:
    """Hash a deliberately scoped non-Git project. Never follow links or junctions."""
    root = Path(cwd).resolve(strict=True)
    if root == Path(root.anchor) or root == Path.home().resolve():
        raise ValueError("Select a project directory for a non-Git audit.")
    files: dict[str, str] = {}

    def visit(directory: Path) -> None:
        for path in directory.iterdir():
            name = path.relative_to(root).as_posix()
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                files[name] = "link:" + os.readlink(path)
            elif stat.S_ISDIR(info.st_mode):
                if path.name == ".git":
                    raise ValueError("Nested Git repository. Select the intended project directory.")
                visit(path)
            elif stat.S_ISREG(info.st_mode):
                with path.open("rb") as stream:
                    files[name] = hashlib.file_digest(stream, "sha256").hexdigest()
            else:
                raise ValueError(f"Unsupported project entry: {name}")

    visit(root)
    return files


def non_git_delta(cwd: str, before: dict[str, str]) -> dict[str, Any]:
    after = snapshot_non_git(cwd)
    changes = [
        {"path": name, "status": "A" if name not in before else "D" if name not in after else "M"}
        for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)
    ]
    return {"is_git_repo": False, "changed_files": changes,
            "diff_stat": f"Non-Git SHA-256 audit: {len(changes)} changed paths"}


def _git_head(root: str) -> str | None:
    probe = _run_git(root, ["rev-parse", "--verify", "HEAD"])
    if probe and probe.returncode == 0:
        sha = probe.stdout.strip()
        return sha or None
    return None


def _staged_blob_map(root: str, paths: list[str]) -> dict[str, str]:
    """Return index blob SHAs for staged paths so index-only changes are detected."""
    if not paths:
        return {}
    proc = _run_git(root, ["--literal-pathspecs", "ls-files", "--stage", "-z", "--", *paths])
    if proc is None or proc.returncode != 0:
        return {}
    blobs: dict[str, str] = {}
    for entry in proc.stdout.split("\0"):
        if not entry or "\t" not in entry:
            continue
        meta, path = entry.split("\t", 1)
        parts = meta.split()
        if len(parts) >= 2:
            blobs[path] = parts[1]
    return blobs


def get_git_status_map(cwd: str) -> _GitStatusSnapshot | None:
    """Snapshot repo-relative dirty paths (with streaming fingerprint, index blob, rename source) and ``HEAD``."""
    root = _git_root(cwd)
    if root is None:
        return None
    base_commit = _git_head(root)
    status_proc = _run_git(root, ["status", "--porcelain", "-uall", "-z"])
    if status_proc is None or status_proc.returncode != 0:
        return None

    parsed: list[tuple[str, str, str | None]] = []
    staged_candidates: list[str] = []
    entries = iter(status_proc.stdout.split("\0"))
    for line in entries:
        if len(line) < 4:
            continue
        code = line[:2]
        path = line[3:]
        old_path: str | None = None
        if "R" in code or "C" in code:
            old_path = next(entries, None) or None
        parsed.append((code, path, old_path))
        if code[0] not in (" ", "?"):
            staged_candidates.append(path)

    staged_blobs = _staged_blob_map(root, staged_candidates)
    result = _GitStatusSnapshot(base_commit=base_commit)
    root_path = Path(root)
    for code, path, old_path in parsed:
        result[path] = (code, _file_fingerprint(root_path / path), staged_blobs.get(path), old_path)
    return result


def _committed_changes(root: str, base_commit: str | None, end_commit: str | None) -> list[dict[str, str]]:
    """Collect file changes introduced by commits between ``base_commit`` and ``end_commit``."""
    if not end_commit or base_commit == end_commit:
        return []
    if base_commit is None:
        args = ["diff-tree", "--no-commit-id", "--name-status", "-r", "--root", "-M", "-z", end_commit]
    else:
        args = ["diff", "--name-status", "-M", "-z", base_commit, end_commit]
    proc = _run_git(root, args)
    if proc is None or proc.returncode != 0:
        return []

    tokens = [tok for tok in proc.stdout.split("\0") if tok]
    items: list[dict[str, str]] = []
    idx = 0
    while idx < len(tokens):
        status_tok = tokens[idx]
        idx += 1
        kind = status_tok[0]
        if kind in ("R", "C") and idx + 1 < len(tokens):
            old_path = tokens[idx]
            new_path = tokens[idx + 1]
            idx += 2
            items.append({"path": new_path, "status": f"committed:{status_tok}", "renamed_from": old_path})
        elif idx < len(tokens):
            path = tokens[idx]
            idx += 1
            items.append({"path": path, "status": f"committed:{status_tok}"})
    return items


def _untracked_stat_lines(root: str, paths: list[str]) -> list[str]:
    lines: list[str] = []
    root_path = Path(root)
    for rel in paths:
        target = root_path / rel
        try:
            size = target.stat().st_size
            with target.open("rb") as stream:
                if size <= 4 * 1024 * 1024:
                    line_count = sum(1 for _ in stream)
                    lines.append(f" {rel} | {line_count} + (untracked)")
                else:
                    lines.append(f" {rel} | {size} bytes (untracked)")
        except OSError:
            lines.append(f" {rel} | (untracked)")
    return lines


def compute_git_delta(
    cwd: str,
    before_map: _GitStatusMap | dict[str, str] | None,
) -> dict[str, Any]:
    """Compare git status and HEAD before/after a task, reporting full changed files, commits, and overlap."""
    if before_map is None:
        return {"is_git_repo": False, "changed_files": [], "diff_stat": ""}

    after_map = get_git_status_map(cwd)
    if after_map is None:
        return {"is_git_repo": False, "changed_files": [], "diff_stat": ""}

    root = _git_root(cwd)
    base_commit = getattr(before_map, "base_commit", None)
    end_commit = after_map.base_commit
    head_changed = bool(end_commit != base_commit and (base_commit is not None or end_commit is not None))

    changed_files: list[dict[str, str]] = []
    seen_paths: set[str] = set()
    unstaged_paths: list[str] = []
    staged_paths: list[str] = []
    untracked_paths: list[str] = []

    for path, after_state in sorted(after_map.items()):
        after_code, _fp, _blob, renamed_from = after_state
        previous = before_map.get(path)
        changed = previous != (after_code if isinstance(previous, str) else after_state)
        if not changed:
            continue
        item: dict[str, str] = {"path": path, "status": after_code.strip() or after_code}
        if renamed_from:
            item["renamed_from"] = renamed_from
        changed_files.append(item)
        seen_paths.add(path)
        if after_code == "??":
            untracked_paths.append(path)
        else:
            if after_code[0] not in (" ", "?"):
                staged_paths.append(path)
                if renamed_from:
                    staged_paths.append(renamed_from)
            if after_code[1] not in (" ", "?"):
                unstaged_paths.append(path)

    for path in sorted(before_map):
        if path not in after_map:
            # Avoid duplicate marker when a path was renamed into a tracked new path.
            if any(item.get("renamed_from") == path for item in changed_files):
                continue
            changed_files.append({"path": path, "status": "reverted_or_committed"})
            seen_paths.add(path)

    if head_changed and root:
        for committed_item in _committed_changes(root, base_commit, end_commit):
            if committed_item["path"] not in seen_paths:
                changed_files.append(committed_item)
                seen_paths.add(committed_item["path"])
        changed_files.sort(key=lambda entry: entry["path"])

    diff_sections: list[str] = []
    if root:
        if unstaged_paths:
            proc = _run_git(root, ["--literal-pathspecs", "diff", "--stat", "--", *sorted(set(unstaged_paths))])
            if proc and proc.returncode == 0 and proc.stdout.strip():
                diff_sections.append(proc.stdout.strip())
        if staged_paths:
            proc = _run_git(root, ["--literal-pathspecs", "diff", "--cached", "--stat", "--", *sorted(set(staged_paths))])
            if proc and proc.returncode == 0 and proc.stdout.strip():
                diff_sections.append(f"[staged]\n{proc.stdout.strip()}")
        if head_changed:
            if base_commit is None and end_commit is not None:
                proc = _run_git(root, ["show", "--stat", "--format=", end_commit])
            elif base_commit is not None and end_commit is not None:
                proc = _run_git(root, ["diff", "--stat", base_commit, end_commit])
            else:
                proc = None
            if proc and proc.returncode == 0 and proc.stdout.strip():
                diff_sections.append(f"[committed {base_commit or 'root'}..{end_commit}]\n{proc.stdout.strip()}")
        if untracked_paths:
            ut_lines = _untracked_stat_lines(root, sorted(set(untracked_paths)))
            if ut_lines:
                diff_sections.append("[untracked]\n" + "\n".join(ut_lines))

    initial_dirty_files = sorted(before_map.keys())
    initial_dirty_set = set(initial_dirty_files)
    overlap: set[str] = set()
    for item in changed_files:
        if item["path"] in initial_dirty_set:
            overlap.add(item["path"])
        src = item.get("renamed_from")
        if src and src in initial_dirty_set:
            overlap.add(src)

    return {
        "is_git_repo": True,
        "base_commit": base_commit,
        "end_commit": end_commit,
        "head_changed": head_changed,
        "initial_dirty_files": initial_dirty_files,
        "preexisting_dirty_overlap": sorted(overlap),
        "changed_files": changed_files,
        "diff_stat": "\n".join(diff_sections),
    }
