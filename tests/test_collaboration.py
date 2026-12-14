"""Boundary and recovery tests without starting models or delegating work."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from codex_mcp.client import CodexAppServerClient, _task_brief
from codex_mcp.git_audit import snapshot_non_git
from codex_mcp.telemetry import TelemetryStore


SKILL = Path(__file__).resolve().parents[1] / "plugin/codex-orchestrator/skills/codex-orchestration"


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.cwd = root / "project"
        self.cwd.mkdir()
        self.other = root / "other"
        self.other.mkdir()
        self.client = CodexAppServerClient(handoff_queue_dir=root / "queue")
        self.addCleanup(self.client.shutdown)
        self.client.telemetry = TelemetryStore(root / "test.jsonl")
        self.enterContext(patch.object(self.client, "ensure_started"))

    def brief(self, depth="compact", policy="auto", sandbox="workspace-write"):
        template = (SKILL / "templates" / f"task-brief-{depth}.md").read_text(encoding="utf-8")
        return (template.replace("<absolute-path>", str(self.cwd))
                .replace("<git-head-sha-or-literal-non-git>", "non-git")
                .replace("delegation_policy: auto", "delegation_policy: " + policy)
                .replace("sandbox: workspace-write", "sandbox: " + sandbox))

    def test_reject_wrong_or_unknown_boundary_before_turn_start(self):
        for cached in (True, False):
            for cwd, mode in ((str(self.other), "readOnly"), (None, "readOnly"),
                              (str(self.cwd), "workspaceWrite"), (str(self.cwd), None),
                              (str(self.cwd), "dangerFullAccess")):
                with self.subTest(cached=cached, cwd=cwd, mode=mode):
                    self.client._threads.clear()
                    if cached:
                        self.client._threads["old"] = {"cwd": cwd, "sandbox": mode}
                    reply = {"cwd": cwd, "sandbox": {"type": mode}}
                    with patch.object(self.client, "_request", return_value=reply) as rpc:
                        with self.assertRaisesRegex(RuntimeError, "cwd|sandbox"):
                            self.client.ask(prompt="review", cwd=str(self.cwd), thread_id="old")
                        self.assertEqual([c.args[0] for c in rpc.call_args_list],
                                         [] if cached else ["thread/resume"])
                        if not cached:
                            self.assertNotIn("old", self.client._threads)

    def test_matching_resumed_and_cached_boundaries(self):
        for requested, actual in (("read-only", "readOnly"), ("workspace-write", "workspaceWrite")):
            with self.subTest(mode=actual):
                reply = {"cwd": str(self.cwd), "sandbox": {"type": actual}}
                with patch.object(self.client, "_request", return_value=reply) as rpc:
                    for _ in range(2):
                        tid, _ = self.client._start_or_resume_thread(
                            cwd=str(self.cwd) + "/.", sandbox=requested, thread_id=actual,
                            model=None, reasoning_effort=None)
                        self.assertEqual(tid, actual)
                    rpc.assert_called_once()

    def test_direct_entry_and_quoted_briefs_do_not_select_delegation(self):
        for message in ("GPT + DSH", "Review this example\n" + self.brief(),
                        self.brief().replace("orchestrator: antigravity", "orchestrator: another")):
            self.assertEqual(_task_brief(message, str(self.cwd), "workspace-write"), {})

    def test_brief_conflicts_stop_before_execution(self):
        with patch.object(self.client, "_execute_turn") as turn:
            for prompt, mode in ((self.brief(policy="required", sandbox="read-only"), "read-only"),
                                 (self.brief(), "read-only"),
                                 (self.brief("full").replace(str(self.cwd), str(self.other)), "workspace-write"),
                                 (self.brief(policy="invalid"), "workspace-write")):
                with self.assertRaises(ValueError):
                    self.client.run_task(prompt=prompt, cwd=str(self.cwd), sandbox=mode)
            turn.assert_not_called()

    def test_non_git_audit_includes_out_of_scope_edits(self):
        (self.cwd / "keep.txt").write_text("same")
        (self.cwd / "forbidden.txt").write_text("old")
        (self.cwd / "obsolete").write_text("remove")

        def execute(**kwargs):
            (self.cwd / "forbidden.txt").write_text("new")
            (self.cwd / "obsolete").unlink()
            (self.cwd / "new").mkdir()
            (self.cwd / "new/result.txt").write_text("ok")
            return {"text": "done"}

        with patch.object(self.client, "_execute_turn", side_effect=execute):
            result = self.client.run_task(prompt=self.brief("full"), cwd=str(self.cwd))
        self.assertFalse(result["is_git_repo"])
        self.assertEqual(result["changed_files"], [
            {"path": "forbidden.txt", "status": "M"},
            {"path": "new/result.txt", "status": "A"},
            {"path": "obsolete", "status": "D"},
        ])

    def test_non_git_snapshot_does_not_traverse_nested_repos(self):
        (self.cwd / ".git").mkdir()
        with self.assertRaisesRegex(ValueError, "Nested"):
            snapshot_non_git(str(self.cwd))

    def test_non_git_nested_writer_rejected_then_released(self):
        nested = self.cwd / "nested"
        nested.mkdir()
        with self.client._non_git_scope(str(nested), True):
            with patch.object(self.client, "_execute_turn") as turn:
                with self.assertRaisesRegex(RuntimeError, "overlapping"):
                    self.client.run_task(prompt=self.brief(), cwd=str(self.cwd))
                turn.assert_not_called()
        with self.client._non_git_scope(str(self.cwd), True):
            self.assertEqual(self.client._non_git_writers, {self.cwd.resolve()})

    def test_quoted_cwd_and_legacy_v1(self):
        directory = self.cwd / "My #1 project"
        directory.mkdir()
        text = self.brief().replace(str(self.cwd), f"'{directory}' # path")
        legacy = "\n".join(line for line in text.splitlines()
                           if not line.startswith(("delegation_policy:", "orchestrator:", "remaining_rework:")))
        brief = _task_brief(legacy, str(directory), "workspace-write")
        self.assertEqual(brief["cwd"], str(directory))
        self.assertNotIn("delegation_policy", brief)

    def test_planner_templates_only_expect_codex_level_evidence(self):
        rules = (SKILL.parents[1] / "rules/AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("dsh-direct", rules)
        self.assertIn("bypasses Codex", rules)
        self.assertIn("三方协作只由 GPT 调 DSH", (SKILL / "SKILL.md").read_text(encoding="utf-8"))
        for name in ("task-return", "escalation-report", "session-checkpoint"):
            body = (SKILL / "templates" / (name + ".md")).read_text(encoding="utf-8")
            self.assertNotRegex(body, r"session_id|run_id|dsh_wait|dsh_status|dsh_answer|dsh_cancel")
            self.assertIn("task_id" if name != "session-checkpoint" else "TASK-002", body)
        for depth in ("full", "compact"):
            self.assertIn("Keep child operations private to GPT", self.brief(depth))
