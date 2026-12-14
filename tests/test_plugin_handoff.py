"""Tests for the Antigravity plugin artifacts, queue CLI, and lifecycle hooks."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock
from xml.etree import ElementTree

from codex_mcp.checkpoint import CheckpointOwnerError, read_checkpoint_metadata, update_checkpoint
from codex_mcp.handoff_queue import HandoffQueueStore
from codex_mcp import handoff_queue


PLUGIN = Path(__file__).resolve().parents[1] / "plugin" / "codex-orchestrator"
CLI = PLUGIN / "scripts" / "codex_handoff.py"
HOOK = PLUGIN / "scripts" / "codex_handoff_hook.py"


def _load_cli():
    spec = spec_from_file_location("test_handoff_cli", CLI)
    cli = module_from_spec(spec)
    spec.loader.exec_module(cli)
    return cli


class TestPluginArtifacts(unittest.TestCase):
    def test_manifest(self):
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        prompts = manifest.pop("suggestedPrompts")
        self.assertEqual(manifest, {
            "name": "codex-orchestrator",
            "displayName": "Codex Orchestrator",
            "version": "1.1.0",
            "description": (
                "Delegate coding, review, and multi-subagent tasks to local Codex via "
                "CodexMCP with automatic callback wakeup and chronological FIFO handoff queuing."
            ),
            "logo": "assets/logo.svg",
            "author": "Altmight",
        })
        self.assertIsInstance(prompts, list)
        self.assertEqual(len(prompts), 3)
        for prompt in prompts:
            self.assertRegex(prompt, r"[\u4e00-\u9fff]")

    def test_hook_registration(self):
        hooks = json.loads((PLUGIN / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(hooks, {"codex-handoff-bridge": {
            "PreToolUse": [{
                "matcher": "call_mcp_tool|.*codex_start_task.*",
                "hooks": [{"type": "command", "command": "python scripts/codex_handoff_hook.py pre-tool", "timeout": 10}],
            }],
            "Stop": [{"type": "command", "command": "python scripts/codex_handoff_hook.py stop", "timeout": 10}],
        }})

    def test_logo_is_svg(self):
        logo = ElementTree.parse(PLUGIN / "assets" / "logo.svg").getroot()
        self.assertEqual(logo.tag, "{http://www.w3.org/2000/svg}svg")
        self.assertEqual((logo.get("width"), logo.get("height")), ("128", "128"))
        self.assertEqual(logo.get("viewBox").split(), ["0", "0", "128", "128"])
        self.assertGreater(len(logo), 0)

    def test_plugin_rule_has_no_frontmatter_and_fits_budget(self):
        rule_path = PLUGIN / "rules" / "AGENTS.md"
        self.assertTrue(rule_path.is_file())
        content = rule_path.read_text(encoding="utf-8")
        lines = content.splitlines()
        byte_len = len(content.encode("utf-8"))
        self.assertFalse(content.lstrip().startswith("---"))
        self.assertLessEqual(len(lines), 40, f"AGENTS.md exceeded 40-line Phase 5 budget: {len(lines)} lines")
        self.assertLessEqual(byte_len, 4500, f"AGENTS.md exceeded 4500-byte Phase 5 budget: {byte_len} bytes")
        # Dual-skill routing and clear ownership separation
        for token in (
            "codex-orchestration",
            "context-governance",
            "Checkpoint Rollover",
            "active_jobs",
            "ConversationService",
            "DeleteConversation",
            "CONTINUE",
            "sequential same-workstream",
            "never substitutes for Git Worktree isolation",
        ):
            self.assertIn(token, content, f"AGENTS.md missing dual-skill routing token {token!r}")
        # Must remain a lightweight router, NOT duplicate full 5-dimension evaluation tables
        self.assertNotIn("Goal Alignment", content)
        self.assertNotIn("Cognitive Separation", content)

    def test_dual_skill_checkpoint_rollover_end_to_end(self):
        """Simulate both skills collaborating on 'pause today, continue in a new window tomorrow'."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            queue_dir = root / "queue_store"
            repo = root / "workspace"
            repo.mkdir()
            conv_id = "conv-phase5-rollover"

            # Prepare a clean git repo representing main worktree
            for args in (
                ("init", "-q"),
                ("config", "user.email", "phase5@example.com"),
                ("config", "user.name", "Phase5"),
                ("config", "commit.gpgsign", "false"),
            ):
                subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
            (repo / "service.py").write_text("VALUE = 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "baseline"], check=True, capture_output=True)
            head_sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

            store = HandoffQueueStore(queue_dir)
            # Step 1 (codex-orchestration): active job still running -> queue audit MUST expose it before transfer
            store.register_active(conv_id, "job-live-1", agent_label="TASK-501-r1-a1-rollover", cwd=str(repo))
            pre_status = store.status(conv_id)
            self.assertEqual(pre_status["active_count"], 1)
            self.assertIn("job-live-1", pre_status["active_jobs"])

            # Step 2 (codex-orchestration): worker completes, planner verifies and acks before clean rollover
            evt = store.enqueue_completion(conv_id, job_id="job-live-1", status="completed", summary="Done")
            claimed = store.claim_next(conv_id)["event"]
            self.assertEqual(claimed["event_id"], evt["event_id"])
            self.assertTrue(store.ack_event(conv_id, evt["event_id"])["acked"])
            clean_status = store.status(conv_id)
            self.assertEqual((clean_status["active_count"], clean_status["pending_count"], clean_status["delivered_count"]), (0, 0, 0))

            # Step 3 (codex-orchestration): main-worktree Session Owner persists canonical Session Checkpoint under lock
            cp_path = repo / ".handoff" / "handoff.md"
            cp_body = (
                "```yaml\n"
                "schema_version: 1\n"
                "protocol: session-checkpoint\n"
                "tier: 1\n"
                "session_owner:\n"
                "  owner_id: planner-session-old\n"
                "  checkpoint_revision: 1\n"
                '  updated_at: "2026-12-06T00:00:00Z"\n'
                f"parent_conversation_id: {conv_id}\n"
                f"worktree_path: {repo.as_posix()}\n"
                "branch: master\n"
                f"head_commit: {head_sha}\n"
                "related_tasks:\n"
                "  - TASK-501\n"
                "```\n\n"
                "# Session Checkpoint\n"
                "- [VERIFIED] TASK-501 (ACCEPTED)\n"
                "- [ACCEPTED] DEC-501: Keep single canonical checkpoint under main worktree.\n"
            )
            created = update_checkpoint(cp_path, owner_id="planner-session-old", expected_revision=0, content=cp_body)
            self.assertEqual(created["checkpoint_revision"], 1)

            # Step 4 (context-governance): generate starter from template referencing canonical checkpoint only
            starter_tpl = (PLUGIN / "skills" / "context-governance" / "templates" / "new-session-starter.md").read_text(encoding="utf-8")
            recommended_title = "Codex Orchestrator｜Phase 5 联调｜新会话续接"
            rendered_starter = (
                starter_tpl
                .replace("<项目名称>｜<核心目标>｜<阶段/交付物>", recommended_title)
                .replace("<canonical-.handoff/handoff.md-path>", cp_path.as_posix())
            )
            self.assertNotIn("schema_version:", rendered_starter)
            self.assertNotIn("protocol:", rendered_starter)
            self.assertIn(cp_path.as_posix(), rendered_starter)
            self.assertIn("Resume & Verify", rendered_starter)
            self.assertIn("不继承旧会话的任何代码修改", rendered_starter)

            # Step 5 (New session Resume & Verify): cannot overwrite without explicit takeover; explicit takeover succeeds
            with self.assertRaises(CheckpointOwnerError):
                update_checkpoint(cp_path, owner_id="planner-session-new", expected_revision=1, content=cp_body)
            resumed_queue = store.status(conv_id)
            self.assertEqual(resumed_queue["history_count"], 1)
            takeover = update_checkpoint(
                cp_path, owner_id="planner-session-new", expected_revision=1, content=cp_body, allow_takeover=True
            )
            self.assertEqual(takeover["checkpoint_revision"], 2)
            self.assertEqual(read_checkpoint_metadata(cp_path)["owner_id"], "planner-session-new")

    def test_skill_references_and_yaml_templates(self):
        skill_dir = PLUGIN / "skills" / "codex-orchestration"
        skill_text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill_text.startswith("---"))
        self.assertIn("name: codex-orchestration", skill_text)

        expected_refs = (
            "task-boundary.md",
            "session-boundary.md",
            "handoff-protocol.md",
            "handoff-routing.md",
            "persistence.md",
        )
        for name in expected_refs:
            ref_path = skill_dir / "references" / name
            self.assertTrue(ref_path.is_file(), f"Missing reference: {name}")
            self.assertIn(f"references/{name}", skill_text)

        expected_templates = {
            "task-brief-compact.md": (
                "schema_version: 1", "protocol: task-brief", "depth: compact",
                "task_id:", "revision:", "attempt:", "thread_id:", "cwd:",
                "sandbox:", "base_commit:", "worktree_isolated:",
            ),
            "task-brief-full.md": (
                "schema_version: 1", "protocol: task-brief", "depth: full",
                "task_id:", "revision:", "attempt:", "thread_id:", "cwd:",
                "sandbox:", "base_commit:", "worktree_isolated:",
            ),
            "task-return.md": (
                "schema_version: 1", "protocol: task-return", "task_id:",
                "revision:", "attempt:", "thread_id:", "job_id:", "execution:",
                "requested_model:", "reported_model:", "model_provenance:",
                "requested_reasoning_effort:", "reported_reasoning_effort:", "reasoning_provenance:",
            ),
            "session-checkpoint.md": (
                "schema_version: 1", "protocol: session-checkpoint", "tier:",
                "session_owner:", "owner_id:", "checkpoint_revision:", "updated_at:",
                "parent_conversation_id:", "worktree_path:", "branch:", "head_commit:",
                "related_tasks:",
            ),
            "escalation-report.md": (
                "schema_version: 1", "protocol: escalation", "severity:",
                "decision_owner:", "task_id:", "revision:", "attempt:",
                "thread_id:", "job_id:",
            ),
        }
        for name, required_tokens in expected_templates.items():
            tpl_path = skill_dir / "templates" / name
            self.assertTrue(tpl_path.is_file(), f"Missing template: {name}")
            self.assertIn(f"templates/{name}", skill_text)
            text = tpl_path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("```yaml\n"), f"{name} must start with a YAML metadata block")
            yaml_block = text.split("```yaml\n", 1)[1].split("\n```", 1)[0]
            for token in required_tokens:
                self.assertIn(token, yaml_block, f"{name} missing YAML field {token!r}")
            if name.startswith("task-brief-"):
                self.assertNotIn("job_id: pending", yaml_block)
                self.assertIn(
                    "Previous task authorization is revoked. This Task Brief supersedes all previous task scopes "
                    "and permissions in this thread. Only the current Ownership declaration authorizes file modifications.",
                    text,
                )

    def test_v1_1_thread_lifecycle_contracts_and_isolation_guards(self):
        skill_dir = PLUGIN / "skills" / "codex-orchestration"
        task_boundary = (skill_dir / "references" / "task-boundary.md").read_text(encoding="utf-8")
        session_boundary = (skill_dir / "references" / "session-boundary.md").read_text(encoding="utf-8")
        checkpoint_tpl = (skill_dir / "templates" / "session-checkpoint.md").read_text(encoding="utf-8")
        compact_tpl = (skill_dir / "templates" / "task-brief-compact.md").read_text(encoding="utf-8")

        # 1. Three-state routing, decoupling, zero permission inheritance, authoritative lookup, Worktree separation
        for token in (
            "Codex Thread Lifecycle & Reuse",
            "REUSE_THREAD",
            "NEW_THREAD",
            "ASK_USER",
            "Previous task authorization is revoked.",
            "Authoritative `thread_id` Lookup",
            "Thread isolation NEVER replaces Git Worktree isolation",
            "incompatible_model_or_reasoning_change",
            "previous_thread_unavailable",
            "Completed Work",
        ):
            self.assertIn(token, task_boundary, f"task-boundary.md missing V1.1 contract token {token!r}")
        self.assertIn("async `thread/resume` failure", session_boundary)
        self.assertIn("prior task authorizations in the thread are treated as revoked", session_boundary)
        completed_work_section = checkpoint_tpl.split("## 3. Completed Work", 1)[1].split("## 4.", 1)[0]
        for cp_token in ("thread:<id>", "workstream:<slug>", "worktree:<path>", "cwd:<path>", "sandbox:<mode>", "model:<model>/<effort>"):
            self.assertIn(cp_token, completed_work_section, f"Completed Work missing cross-session reuse field {cp_token!r}")

        # 2. Active/unterminated or unconfirmed-cancel prior task blocks same-Worktree dispatch even with a brand-new Thread
        def check_worktree_dispatch_gate(store_obj: HandoffQueueStore, conversation_id: str, target_cwd: str, unconfirmed_cancelled_cwds: set[str]) -> str:
            status = store_obj.status(conversation_id)
            active_cwds = {job["cwd"] for job in status["active_jobs"].values()}
            if target_cwd in active_cwds or target_cwd in unconfirmed_cancelled_cwds:
                return "BLOCKED_WORKTREE_NOT_SAFE"
            return "ALLOW_DISPATCH"

        with TemporaryDirectory() as tmp:
            store = HandoffQueueStore(Path(tmp) / "queue")
            conv_id = "conv-v1-1-guard"
            main_wt = r"D:\MV_HALCON\mini_measure"
            parallel_wt = r"D:\MV_HALCON\mini_measure-wt-parallel"
            store.register_active(conv_id, "job-halcon-1", agent_label="TASK-001-r1-a1-kl", cwd=main_wt)

            # Active worker on main_wt blocks same-worktree dispatch even when requesting a fresh Thread
            self.assertEqual(check_worktree_dispatch_gate(store, conv_id, main_wt, set()), "BLOCKED_WORKTREE_NOT_SAFE")
            # Parallel isolated Git worktree is allowed with its own NEW_THREAD
            self.assertEqual(check_worktree_dispatch_gate(store, conv_id, parallel_wt, set()), "ALLOW_DISPATCH")

            # Cancelled worker without reliable termination proof STILL blocks same-worktree takeover
            evt_cancel = store.enqueue_completion(
                conv_id, job_id="job-halcon-1", status="cancelled", thread_id="th-halcon-A", cwd=main_wt, summary="cancelled"
            )
            store.claim_next(conv_id)
            store.ack_event(conv_id, evt_cancel["event_id"])
            self.assertEqual(check_worktree_dispatch_gate(store, conv_id, main_wt, {main_wt}), "BLOCKED_WORKTREE_NOT_SAFE")
            self.assertEqual(check_worktree_dispatch_gate(store, conv_id, parallel_wt, {main_wt}), "ALLOW_DISPATCH")

            # Cleanly completed & verified task on parallel_wt unlocks sequential reuse on parallel_wt
            store.register_active(conv_id, "job-halcon-2", agent_label="TASK-001-r1-a2-kl", cwd=parallel_wt)
            evt_ok = store.enqueue_completion(
                conv_id, job_id="job-halcon-2", status="completed", thread_id="th-halcon-B", cwd=parallel_wt, summary="KL done"
            )
            claimed = store.claim_next(conv_id)["event"]
            self.assertEqual(claimed["thread_id"], "th-halcon-B")
            self.assertTrue(store.ack_event(conv_id, evt_ok["event_id"])["acked"])
            self.assertEqual(check_worktree_dispatch_gate(store, conv_id, parallel_wt, {main_wt}), "ALLOW_DISPATCH")

        # 3. Reused Thread revokes old task authorization (TASK-001 auth/token.py) and Preflight blocks writes outside TASK-002 Ownership
        brief_task_002 = (
            compact_tpl
            .replace("task_id: TASK-XXX", "task_id: TASK-002")
            .replace("thread_id: none", "thread_id: th-halcon-B", 1)
            .replace("<path/to/file1>", "auth/refresh.py")
            .replace("<path/to/test_file>", "tests/test_refresh.py")
        )
        self.assertIn("Previous task authorization is revoked.", brief_task_002)
        ownership_section = brief_task_002.split("## 3. Ownership", 1)[1].split("## 4.", 1)[0]
        writable_block = ownership_section.split("- Writable (Exclusive):", 1)[1].split("- Strictly Forbidden:", 1)[0]
        writable_paths = {line.strip().lstrip("- ").strip("`") for line in writable_block.splitlines() if line.strip().startswith("-")}
        self.assertEqual(writable_paths, {"auth/refresh.py", "tests/test_refresh.py"})
        # Preflight check on reused thread MUST allow current Ownership and block revoked TASK-001 file
        self.assertIn("auth/refresh.py", writable_paths)
        self.assertNotIn("auth/token.py", writable_paths)
        self.assertIn("Preflight Gate", brief_task_002)

    def test_context_governance_skill_artifacts_and_non_protocol_templates(self):
        skill_dir = PLUGIN / "skills" / "context-governance"
        skill_text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill_text.startswith("---"))
        self.assertIn("name: context-governance", skill_text)
        for token in ("Priority 0", "Priority 1A", "Priority 1B", "Priority 1C", "DeleteConversation", "Resume & Verify"):
            self.assertIn(token, skill_text)

        expected_refs = (
            "context-classification.md",
            "session-boundary.md",
            "context-budget.md",
            "session-naming.md",
            "context-transfer.md",
        )
        for name in expected_refs:
            ref_path = skill_dir / "references" / name
            self.assertTrue(ref_path.is_file(), f"Missing context-governance reference: {name}")
            self.assertIn(f"references/{name}", skill_text)

        # Verify narrowed Priority 0, MEDIUM qualitative scale, Cooldown expiry, and rollover queue audit
        classification = (skill_dir / "references" / "context-classification.md").read_text(encoding="utf-8")
        self.assertIn("HIGH > MEDIUM > LOW", classification)
        self.assertIn("| `MEDIUM` |", classification)
        boundary = (skill_dir / "references" / "session-boundary.md").read_text(encoding="utf-8")
        self.assertIn("Same repo ≠ same worktree", boundary)
        self.assertIn("Priority 1C", boundary)
        self.assertIn("only within the current session", boundary)
        transfer = (skill_dir / "references" / "context-transfer.md").read_text(encoding="utf-8")
        for queue_token in ("active_jobs", "pending_queue", "delivered_queue", "DeleteConversation"):
            self.assertIn(queue_token, transfer)

        # User-facing templates must NOT masquerade as a 5th/6th handoff protocol
        for name, required_tokens in {
            "session-routing.md": ("Must Transfer", "Optional Context", "Must Exclude", "ConversationService"),
            "new-session-starter.md": ("Must Transfer", "Optional Context", "Must Exclude", "Resume & Verify"),
        }.items():
            tpl_path = skill_dir / "templates" / name
            self.assertTrue(tpl_path.is_file(), f"Missing context-governance template: {name}")
            self.assertIn(f"templates/{name}", skill_text)
            text = tpl_path.read_text(encoding="utf-8")
            self.assertNotIn("schema_version:", text, f"{name} must not declare schema_version protocol header")
            self.assertNotIn("protocol:", text, f"{name} must not declare protocol header")
            for token in required_tokens:
                self.assertIn(token, text, f"{name} missing expected guidance {token!r}")

    def test_setup_script_does_not_auto_delete_legacy_rule_and_prunes_stale_plugin_files(self):
        script = (PLUGIN.parents[1] / "setup_codex_mcp.ps1").read_text(encoding="utf-8")
        self.assertIn("Detected legacy global rule", script)
        self.assertIn("ForceOverwriteRule", script)
        self.assertNotIn("Remove-Item -Force $LegacyGlobalRulePath", script)
        self.assertIn("PreservedRelPaths", script)
        self.assertIn("SourceRelFiles", script)

        if os.name == "nt":
            with TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                src = tmp_path / "src_plugin"
                dst = tmp_path / "dst_plugin"
                (src / "skills" / "keep").mkdir(parents=True)
                (src / "skills" / "keep" / "SKILL.md").write_text("v2", encoding="utf-8")
                (dst / "skills" / "keep").mkdir(parents=True)
                (dst / "skills" / "keep" / "SKILL.md").write_text("v1", encoding="utf-8")
                (dst / "skills" / "stale_old_skill").mkdir(parents=True)
                (dst / "skills" / "stale_old_skill" / "SKILL.md").write_text("stale", encoding="utf-8")
                (dst / "scripts").mkdir(parents=True)
                (dst / "scripts" / "handoff_queue.py").write_text("keep-bundled", encoding="utf-8")
                (dst / "mcp_config.json").write_text("{}", encoding="utf-8")

                # Execute the exact in-place sync + stale-prune block from setup_codex_mcp.ps1
                start_marker = "# 1. Sync Antigravity plugin bundle"
                end_marker = "# Bundle a standalone copy"
                sync_block = start_marker + script.split(start_marker, 1)[1].split(end_marker, 1)[0]
                ps_code = (
                    f"$PluginSourceDir = '{src}'\n"
                    f"$PluginTargetDir = '{dst}'\n"
                    + sync_block
                )
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_code],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual((dst / "skills" / "keep" / "SKILL.md").read_text(encoding="utf-8"), "v2")
                self.assertFalse((dst / "skills" / "stale_old_skill" / "SKILL.md").exists())
                self.assertFalse((dst / "skills" / "stale_old_skill").exists())
                self.assertTrue((dst / "mcp_config.json").is_file())
                self.assertTrue((dst / "scripts" / "handoff_queue.py").is_file())


class TestPluginHandoff(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = HandoffQueueStore(self.root)
        self.env = {
            **os.environ,
            "CODEX_HANDOFF_DIR": str(self.root),
            "CODEX_MCP_REPO": "",
            "ANTIGRAVITY_CONVERSATION_ID": "",
            "CODEX_HANDOFF_MAX_STOP_CONTINUATIONS": "10",
        }

    def _run(self, script, *args, stdin=None, exit_code=0):
        result = subprocess.run(
            [sys.executable, str(script), *args], input=stdin, capture_output=True,
            encoding="utf-8", env=self.env, cwd=PLUGIN, timeout=15,
        )
        self.assertEqual(result.returncode, exit_code, result.stderr)
        return result

    def _cli(self, *args, exit_code=0):
        return json.loads(self._run(CLI, *args, "--json", exit_code=exit_code).stdout)

    def _hook(self, mode, payload):
        return json.loads(self._run(HOOK, mode, stdin=json.dumps(payload)).stdout)

    def _complete(self, job_id, completed_at_ns, conversation="parent"):
        return self.store.enqueue_completion(
            conversation, job_id=job_id, status="completed", completed_at_ns=completed_at_ns,
        )

    def test_queue_module_resolution_order(self):
        cli = _load_cli()
        plugin = self.root / "source" / "plugin" / "codex-orchestrator"
        script = plugin / "scripts" / CLI.name
        env_repo = self.root / "env repo"
        config_repo = self.root / "configured repo"
        candidates = [
            script.with_name("handoff_queue.py"),
            env_repo / "codex_mcp" / "handoff_queue.py",
            config_repo / "codex_mcp" / "handoff_queue.py",
            script.parents[3] / "codex_mcp" / "handoff_queue.py",
        ]
        for path in candidates:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(handoff_queue.__file__, path)
        config = {"mcpServers": {"codex": {"args": [(config_repo / "run_server.py").as_posix()]}}}
        (plugin / "mcp_config.json").write_text(json.dumps(config), encoding="utf-8")
        with mock.patch.object(cli, "SCRIPT_PATH", script), mock.patch.dict(os.environ, {"CODEX_MCP_REPO": str(env_repo)}):
            for path in candidates:
                with self.subTest(path=path):
                    cli.load_handoff_queue.cache_clear()
                    _, queue_file_path = cli.load_handoff_queue()
                    self.assertEqual(Path(queue_file_path.__code__.co_filename), path)
                    path.unlink()

    def test_cli_enqueue_status_next_ack_and_clear(self):
        self.store.register_active("parent", "running")
        late = self._cli("enqueue", "--conversation", "parent", "--status", "completed",
                         "--job-id", "late", "--completed-at-ns", "300")
        early = self._cli(
            "enqueue", "--conversation", "parent", "--status", "failed", "--source", "subagent",
            "--job-id", "early", "--thread-id", "thread", "--label", "reviewer", "--model", "test-model",
            "--reasoning", "high", "--sandbox", "read-only", "--cwd", "workspace", "--summary", "二审",
            "--error", "review failed", "--completed-at-ns", "100",
        )
        for key, value in {
            "status": "failed", "source": "subagent", "thread_id": "thread", "agent_label": "reviewer",
            "model": "test-model", "reasoning_effort": "high", "sandbox": "read-only", "cwd": "workspace",
            "summary": "二审", "error": "review failed", "completed_at_ns": 100,
        }.items():
            self.assertEqual(early[key], value)
        status = self._cli("status", "--conversation", "parent")
        self.assertEqual([event["job_id"] for event in status["pending_queue"]], ["early", "late"])
        self.assertEqual(status["active_count"], 1)

        selected = self._cli("next", "--conversation", "parent", "--jobs", "other, late")
        self.assertEqual(selected["event"]["event_id"], late["event_id"])
        self.assertEqual(selected["event"]["state"], "delivered")
        self.assertEqual(selected["remaining_pending"], 1)
        requeued = self._cli(
            "requeue", "--conversation", "parent", "--event-id", late["event_id"],
            "--requeued-by", "planner-cli", "--reason", "confirmed_terminated",
        )
        self.assertTrue(requeued["requeued"])
        self.assertEqual(requeued["event"]["requeue"]["requeued_by"], "planner-cli")
        selected = self._cli("next", "--conversation", "parent", "--jobs", "other, late")
        self.assertEqual(selected["event"]["event_id"], late["event_id"])
        ack_args = ("ack", "--conversation", "parent", "--event-id", late["event_id"])
        self.assertTrue(self._cli(*ack_args)["acked"])
        self.assertFalse(self._cli(*ack_args)["acked"])
        acked_requeue = self._cli("requeue", "--conversation", "parent", "--event-id", late["event_id"])
        self.assertFalse(acked_requeue["requeued"])
        self.assertEqual(acked_requeue["reason"], "already_acked")

        self.assertEqual(self._cli("clear", "--conversation", "parent"), {"queue_removed": 1, "active_removed": 0})
        status = self._cli("status", "--conversation", "parent")
        self.assertEqual((status["pending_count"], status["active_count"], status["history_count"]), (0, 1, 1))
        self.assertEqual(self._cli("clear", "--conversation", "parent", "--include-active"),
                         {"queue_removed": 0, "active_removed": 1})

    def test_wait_wakes_on_out_of_order_writes(self):
        cli = _load_cli()
        waiter_polling = threading.Event()

        def write_completions():
            self.assertTrue(waiter_polling.wait(5))
            self._complete("late", 300)
            return self._complete("early", 100)

        with ThreadPoolExecutor(max_workers=1) as executor:
            writer = executor.submit(write_completions)

            def poll_sleep(_seconds):
                waiter_polling.set()
                writer.result(timeout=5)

            clock = SimpleNamespace(monotonic=time.monotonic, sleep=poll_sleep)
            output = StringIO()
            with mock.patch.dict(os.environ, self.env), mock.patch.object(cli, "time", clock), redirect_stdout(output):
                exit_code = cli.main(["wait", "--conversation", "parent", "--timeout", "10", "--json"])
            early = writer.result()

        self.assertEqual(exit_code, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["event"]["event_id"], early["event_id"])
        self.assertEqual(result["remaining_pending"], 1)
        self.assertEqual(self._cli("next", "--conversation", "parent")["event"]["job_id"], "late")

    def test_wait_immediate_result_with_default_conversations_and_explicit_directory(self):
        self.env["ANTIGRAVITY_CONVERSATION_ID"] = "from-env"
        self._complete("env-job", 1, "from-env")
        self.assertEqual(self._cli("wait", "--timeout", "0")["event"]["job_id"], "env-job")

        self.env["ANTIGRAVITY_CONVERSATION_ID"] = ""
        self._complete("default-job", 1, "default")
        self.env["CODEX_HANDOFF_DIR"] = str(self.root / "unused")
        result = self._cli("wait", "--handoff-dir", str(self.root), "--timeout", "0")
        self.assertEqual(result["event"]["job_id"], "default-job")

    def test_wait_timeout_preserves_unmatched_event(self):
        self._complete("other-job", 1)
        result = self._cli("wait", "--conversation", "parent", "--jobs", "wanted",
                           "--timeout", "0.05", "--poll-ms", "10", exit_code=124)
        self.assertTrue(result["timed_out"])
        self.assertEqual(self.store.status("parent")["pending_count"], 1)

    def test_wait_retries_unchanged_signature_after_two_seconds(self):
        cli = _load_cli()
        event = {"event_id": "fallback"}
        store = mock.Mock()
        store.claim_next.side_effect = [{"event": None}, {"event": event}]
        elapsed = 0

        def advance(seconds):
            nonlocal elapsed
            elapsed += seconds

        clock = SimpleNamespace(monotonic=lambda: elapsed, sleep=advance)
        with mock.patch.object(cli, "time", clock):
            result = cli._wait_for_event(store, self.root / "absent.json", "parent", None, 3, 5)
        self.assertEqual(result["event"], event)
        self.assertEqual(elapsed, 2)
        self.assertEqual(store.claim_next.call_count, 2)

    def test_wait_keyboard_interrupt_returns_130(self):
        cli = _load_cli()
        with mock.patch.object(cli, "_wait_for_event", side_effect=KeyboardInterrupt), mock.patch.dict(os.environ, self.env):
            self.assertEqual(cli.main(["wait", "--conversation", "parent"]), 130)

    def test_pre_tool_rewrites_only_missing_parent_ids(self):
        cases = (
            ("call_mcp_tool", {"ToolName": "codex_start_task", "Arguments": {"prompt": "review"}},
             {"Arguments": {"prompt": "review", "parent_conversation_id": "parent"}}),
            ("codex_start_task", {"prompt": "review", "parent_conversation_id": ""},
             {"parent_conversation_id": "parent"}),
            ("mcp__codex__codex_start_task", {}, {"parent_conversation_id": "parent"}),
            ("call_mcp_tool", {"ToolName": "codex_start_task", "Arguments": {"parent_conversation_id": "original"}}, None),
            ("codex_start_task", {"parent_conversation_id": "original"}, None),
            ("call_mcp_tool", {"ToolName": "codex_status", "Arguments": {}}, None),
            ("run_command", {}, None),
        )
        for name, args, overwrite in cases:
            with self.subTest(name=name, args=args):
                expected = {"decision": "allow"}
                if overwrite is not None:
                    expected["overwrite"] = overwrite
                payload = {"conversationId": "parent", "toolCall": {"name": name, "args": args}}
                self.assertEqual(self._hook("pre-tool", payload), expected)
        self.assertEqual(self._hook("pre-tool", {"toolCall": {"name": "codex_start_task", "args": {}}}),
                         {"decision": "allow"})

    def test_dsh_timeout_routes_only_current_writable_briefs(self):
        templates = PLUGIN / "skills" / "codex-orchestration" / "templates"
        for depth in ("compact", "full"):
            prompt = (templates / f"task-brief-{depth}.md").read_text(encoding="utf-8")
            legacy = "\n".join(line for line in prompt.splitlines() if not line.startswith(
                ("orchestrator:", "delegation_policy:", "remaining_rework:")
            ))
            for body, sandbox, expected in (
                (prompt, "workspace-write", True),
                (legacy, "workspace-write", True),
                (prompt.replace("policy: auto", "policy: required"), "workspace-write", True),
                (prompt.replace("policy: auto", "policy: forbidden"), "workspace-write", False),
                (prompt.replace("sandbox: workspace-write", "sandbox: read-only"), "workspace-write", False),
                (prompt, "read-only", False),
                ("Discuss this example:\n" + prompt, "workspace-write", False),
                ("GPT + DSH", "workspace-write", False),
            ):
                with self.subTest(depth=depth, sandbox=sandbox, expected=expected):
                    args = {"prompt": body, "sandbox": sandbox, "agent_label": "task"}
                    response = self._hook("pre-tool", {
                        "conversationId": "parent",
                        "toolCall": {"name": "codex_start_task", "args": args},
                    })
                    patch = response["overwrite"]
                    self.assertEqual(patch["parent_conversation_id"], "parent")
                    if expected:
                        self.assertEqual(patch["timeout_sec"], 4200)
                        self.assertTrue(patch["handoff_callback"])
                        self.assertEqual(patch["agent_label"], "task-dsh")
                    else:
                        self.assertEqual(patch, {"parent_conversation_id": "parent"})

        args = {"prompt": prompt, "timeout_sec": 5100, "parent_conversation_id": "original"}
        payload = {"conversationId": "parent", "toolCall": {"name": "call_mcp_tool", "args": {
            "ToolName": "codex_start_task", "Arguments": args,
        }}}
        updated = self._hook("pre-tool", payload)["overwrite"]["Arguments"]
        self.assertEqual(updated, {**args, "handoff_callback": True, "agent_label": "codex-dsh"})
        payload["toolCall"]["args"]["Arguments"] = updated
        self.assertEqual(self._hook("pre-tool", payload), {"decision": "allow"})

    def test_dsh_watcher_timeout_and_blocked_recovery(self):
        self.store.register_active("parent", "plain", agent_label="regular")
        stop = {"terminationReason": "NO_TOOL_CALL", "conversationId": "parent",
                "fullyIdle": True, "continuationActive": False}
        self.assertNotIn("4500", self._hook("stop", stop)["reason"])
        self.store.register_active("parent", "child", agent_label="task-dsh")
        self.assertIn("4500", self._hook("stop", stop)["reason"])
        self._run(CLI, "wait", "--conversation", "parent", "--timeout", "0", exit_code=124)
        self.assertEqual(set(self.store.status("parent")["active_jobs"]), {"plain", "child"})
        summary = "BLOCKED user decision required, ownership locked, remaining_rework=0"
        self.store.enqueue_completion("parent", job_id="child", status="completed", summary=summary)
        self.assertIn(summary, self._hook("stop", stop)["reason"])
        state = self.store.status("parent")
        self.assertEqual(set(state["active_jobs"]), {"plain"})
        self.assertEqual(state["delivered_queue"][0]["summary"], summary)
        self.assertNotIn("4500", self._hook("stop", stop)["reason"])

    def test_stop_delivers_cards_in_completion_order_and_suggests_ack(self):
        late = self._complete("late", 400)
        early = self.store.enqueue_completion(
            "parent", status="failed", job_id="early", completed_at_ns=100, thread_id="thread",
            agent_label="reviewer", model="test-model", reasoning_effort="high", sandbox="read-only",
            cwd="workspace", duration_ms=0, changed_files=["example.py"], diff_stat={"insertions": 1},
            error="review failed",
        )
        payload = {"terminationReason": "NO_TOOL_CALL", "conversationId": "parent"}
        for execution_num, event, remaining in ((1, early, 1), (2, late, 0)):
            response = self._hook("stop", {**payload, "executionNum": execution_num})
            self.assertEqual(response["decision"], "continue")
            reason = response["reason"]
            self.assertIn(f"event_id: {event['event_id']}", reason)
            self.assertIn(f"remaining_pending: {remaining} | active_count: 0", reason)
            self.assertIn(f"--event-id={event['event_id']}", reason)
            if event == early:
                for field, value in {
                    "seq": 2, "status": "failed", "source": "codex_mcp", "job_id": "early",
                    "thread_id": "thread", "agent_label": "reviewer", "model": "test-model",
                    "reasoning_effort": "high", "sandbox": "read-only", "cwd": "workspace",
                    "completed_at": early["completed_at"], "duration_ms": 0, "changed_files": '["example.py"]',
                    "diff_stat": '{"insertions": 1}', "error": "review failed",
                }.items():
                    self.assertIn(f"{field}: {value}", reason)
        self.assertEqual(self._hook("stop", payload), {})
        self.assertEqual(self.store.status("parent")["delivered_count"], 2)

    def test_stop_starts_watcher_only_when_fully_idle(self):
        for job_id in ("first", "second"):
            self.store.register_active("parent", job_id)
        payload = {"terminationReason": "NO_TOOL_CALL", "conversationId": "parent",
                   "fullyIdle": True, "continuationActive": False, "executionNum": 1}
        response = self._hook("stop", payload)
        self.assertEqual(response["decision"], "continue")
        for token in ("2 active Codex background tasks", "first", "second", "run_command", "WaitMsBeforeAsync=500",
                      CLI.as_posix(), "wait", "--conversation=parent"):
            self.assertIn(token, response["reason"])
        self.assertEqual(self._hook("stop", {**payload, "continuationActive": True}), {})
        self.assertEqual(self._hook("stop", {**payload, "fullyIdle": False}), {})

    def test_stop_skips_other_reasons_and_caps(self):
        self._complete("waiting", 1)
        payload = {"terminationReason": "NO_TOOL_CALL", "conversationId": "parent"}
        for reason in ("USER_CANCELED", "ERROR", "MAX_INVOCATIONS"):
            with self.subTest(reason=reason):
                self.assertEqual(self._hook("stop", {**payload, "terminationReason": reason}), {})
        self.assertEqual(self._hook("stop", {**payload, "executionNum": 10}), {})
        self.env["CODEX_HANDOFF_MAX_STOP_CONTINUATIONS"] = "2"
        self.assertEqual(self._hook("stop", {**payload, "executionNum": "2"}), {})
        self.assertEqual(self._hook("stop", {**payload, "conversationId": ""}), {})
        self.assertEqual(self.store.status("parent")["pending_count"], 1)

    def test_hook_fails_open_on_invalid_stdin(self):
        for mode, expected in (("stop", {}), ("pre-tool", {"decision": "allow"})):
            for stdin in ("{bad json", "null", ""):
                with self.subTest(mode=mode, stdin=stdin):
                    self.assertEqual(json.loads(self._run(HOOK, mode, stdin=stdin).stdout), expected)
