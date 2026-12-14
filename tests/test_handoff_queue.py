from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest import mock

from codex_mcp import (
    CheckpointConflictError,
    CheckpointOwnerError,
    CodexAppServerClient,
    HandoffQueueStore,
    read_checkpoint_metadata,
    update_checkpoint,
)
from codex_mcp.handoff_queue import queue_file_path
import run_server


class TestHandoffQueueStore(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = HandoffQueueStore(self.root)

    def test_completion_order_and_persistence(self):
        for job_id, timestamp in (("late", 300), ("first", 100), ("tie", 100), ("middle", 200)):
            self.store.enqueue_completion(
                "conversation", job_id=job_id, status="completed", completed_at_ns=timestamp
            )
        path = queue_file_path(self.root, "conversation")
        self.assertEqual(path, self.root / "queues" / "conversation.json")
        state = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(state["version"], 1)
        self.assertEqual(state["next_seq"], 5)
        self.assertIsInstance(state["updated_at_ns"], int)
        reopened = HandoffQueueStore(self.root)
        claimed = [reopened.claim_next("conversation") for _ in range(4)]
        self.assertEqual([item["event"]["job_id"] for item in claimed], ["first", "tie", "middle", "late"])
        self.assertEqual([item["event"]["seq"] for item in claimed], [2, 3, 4, 1])
        self.assertEqual([item["remaining_pending"] for item in claimed], [3, 2, 1, 0])
        self.assertIsNone(self.store.claim_next("conversation")["event"])
        self.assertEqual(self.store.status("another-conversation")["delivered_count"], 0)

    def test_threaded_enqueue_and_claim_across_store_instances(self):
        def enqueue(i):
            return HandoffQueueStore(self.root).enqueue_completion(
                "shared", job_id=str(i), status="completed", completed_at_ns=50 - i
            )

        def claim(_):
            return HandoffQueueStore(self.root).claim_next("shared")["event"]

        with ThreadPoolExecutor(max_workers=8) as executor:
            events = list(executor.map(enqueue, range(50)))
            pending = self.store.status("shared")["pending_queue"]
            self.assertEqual([event["completed_at_ns"] for event in pending], list(range(1, 51)))
            claimed = list(executor.map(claim, range(56)))

        self.assertCountEqual(
            [event["event_id"] for event in claimed if event is not None],
            [event["event_id"] for event in events],
        )
        self.assertEqual(claimed.count(None), 6)
        self.assertEqual(self.store.status("shared")["delivered_count"], 50)

    def test_cross_process_enqueue_and_claim(self):
        script = """
import json
from pathlib import Path
import sys
from codex_mcp import HandoffQueueStore

store = HandoffQueueStore(Path(sys.argv[1]))
worker = sys.argv[3]
if sys.argv[2] == "enqueue":
    for index in range(12):
        store.enqueue_completion("processes", job_id=f"{worker}-{index}", status="completed")
else:
    events = []
    while event := store.claim_next("processes")["event"]:
        events.append(event["job_id"])
    print(json.dumps(events))
"""

        def run_worker(action, worker):
            result = subprocess.run(
                [sys.executable, "-c", script, str(self.root), action, str(worker)],
                cwd=Path(__file__).resolve().parents[1],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        with ThreadPoolExecutor(max_workers=3) as executor:
            list(executor.map(lambda worker: run_worker("enqueue", worker), range(3)))
            outputs = list(executor.map(lambda worker: run_worker("claim", worker), range(3)))

        claimed = [job_id for output in outputs for job_id in json.loads(output)]
        self.assertCountEqual(claimed, [f"{worker}-{index}" for worker in range(3) for index in range(12)])
        self.assertEqual(self.store.status("processes")["pending_count"], 0)

    def test_idempotency_active_metadata_and_event_fields(self):
        self.store.register_active(
            "parent", "job", agent_label="reviewer", cwd="project", model="model",
            reasoning_effort="high", sandbox="read-only", thread_id="thread", started_at_ns=0,
        )
        active = self.store.status("parent")["active_jobs"]["job"]
        self.assertEqual(active["parent_conversation_id"], "parent")
        self.assertEqual(active["started_at_ns"], 0)
        self.assertTrue(active["started_at"])
        original = self.store.enqueue_completion(
            "parent", job_id="job", status="completed", source="subagent",
            completed_at_ns=10_000_000, summary="界" * 5000, changed_files=["test.py"],
            diff_stat="1 file changed",
        )
        self.assertRegex(original["event_id"], r"^evt_[0-9a-f]{12}$")
        self.assertEqual(original["summary"], "界" * 4000)
        self.assertEqual(original["duration_ms"], 10)
        self.assertEqual(original["started_at"], active["started_at"])
        for field in ("agent_label", "cwd", "model", "reasoning_effort", "sandbox", "thread_id"):
            self.assertEqual(original[field], active[field])

        def duplicate():
            return self.store.enqueue_completion("parent", job_id="job", status="failed")

        self.assertEqual(duplicate(), original)
        delivered = self.store.claim_next("parent")["event"]
        self.assertEqual(duplicate(), delivered)
        acked = self.store.ack_event("parent", original["event_id"])["event"]
        self.assertEqual(duplicate(), acked)
        self.assertEqual(self.store.status("parent")["active_count"], 0)
        self.assertEqual(self.store.status("parent")["history_count"], 1)

    def test_empty_job_ids_do_not_deduplicate(self):
        events = [
            self.store.enqueue_completion("parent", status="completed", job_id="")
            for _ in range(2)
        ]
        self.assertNotEqual(events[0]["event_id"], events[1]["event_id"])
        self.assertEqual(self.store.status("parent")["pending_count"], 2)

    def test_filtered_claim_ack_and_clear(self):
        for job_id, timestamp in (("earliest", 1), ("later", 2), ("last", 3)):
            self.store.enqueue_completion("parent", job_id=job_id, status="completed", completed_at_ns=timestamp)
        self.store.register_active("parent", "active")
        empty_filter = self.store.claim_next("parent", job_ids=[])
        self.assertIsNone(empty_filter["event"])
        self.assertEqual(empty_filter["remaining_pending"], 3)

        claim = self.store.claim_next("parent", job_ids=["last", "later"])
        self.assertEqual(claim["event"]["job_id"], "later")
        self.assertEqual(claim["remaining_pending"], 2)
        self.assertEqual(claim["active_count"], 1)
        self.assertEqual(claim["event"]["state"], "delivered")
        self.assertTrue(claim["event"]["delivered_at"])
        event_id = claim["event"]["event_id"]
        self.assertIsNone(self.store.claim_next("parent", job_ids=["later"])["event"])
        ack = self.store.ack_event("parent", event_id)
        self.assertTrue(ack["acked"])
        self.assertEqual(ack["event"]["state"], "acked")
        self.assertTrue(ack["event"]["acked_at"])
        self.assertFalse(self.store.ack_event("parent", event_id)["acked"])

        self.store.claim_next("parent")
        self.store.clear_queue("parent")
        status = self.store.status("parent")
        self.assertEqual(
            (status["active_count"], status["pending_count"], status["delivered_count"], status["history_count"]),
            (1, 0, 0, 1),
        )
        self.store.clear_queue("parent", include_active=True)
        self.assertEqual(self.store.status("parent")["active_count"], 0)
        event = self.store.enqueue_completion("parent", status="completed")
        self.assertEqual(event["seq"], 4)

    def test_history_retains_the_last_200_acknowledgments(self):
        for index in range(202):
            event = self.store.enqueue_completion(None, status="completed", job_id=str(index))
            claimed = self.store.claim_next(None)["event"]
            self.assertEqual(claimed["event_id"], event["event_id"])
            self.store.ack_event(None, event["event_id"])
        path = queue_file_path(self.root, "default")
        history = json.loads(path.read_text(encoding="utf-8"))["history"]
        self.assertEqual([event["job_id"] for event in history], [str(index) for index in range(2, 202)])

    def test_safe_path_and_default_conversation(self):
        self.assertEqual(queue_file_path(self.root, None), queue_file_path(self.root, ""))
        unsafe = queue_file_path(self.root, "../example\\参数")
        self.assertEqual(unsafe.parent, self.root / "queues")
        self.assertRegex(unsafe.stem, r"^[A-Za-z0-9._-]+$")
        self.store.enqueue_completion("../example\\参数", status="completed")
        self.assertTrue(unsafe.is_file())

    def test_conversation_ids_with_the_same_cleaned_stem_are_isolated(self):
        generated_stem = queue_file_path(self.root, "parent/child").stem
        conversation_ids = ("parent/child", "parent?child", "parent_child", "PARENT_CHILD", generated_stem)
        for conversation_id in conversation_ids:
            self.store.enqueue_completion(conversation_id, job_id=conversation_id, status="completed")
        for conversation_id in conversation_ids:
            status = self.store.status(conversation_id)
            self.assertEqual(status["conversation_id"], conversation_id)
            event, = status["pending_queue"]
            self.assertEqual(event["parent_conversation_id"], conversation_id)
            self.assertEqual(event["job_id"], conversation_id)

    def test_invalid_state_is_preserved(self):
        self.store.register_active("parent", "job")
        path = queue_file_path(self.root, "parent")
        for invalid in (b"{", b'{"version": 2}'):
            path.write_bytes(invalid)
            with self.assertRaises((ValueError, RuntimeError)):
                self.store.enqueue_completion("parent", job_id="job", status="completed")
            self.assertEqual(path.read_bytes(), invalid)

    @unittest.skipUnless(os.name == "nt", "Windows rename retry")
    def test_windows_atomic_replace_retries_sharing_violation(self):
        replace = os.replace
        attempts = 0

        def replace_with_transient_failure(source, target):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise OSError(13, "sharing violation", str(target), 32)
            replace(source, target)

        with mock.patch("codex_mcp.handoff_queue.os.replace", side_effect=replace_with_transient_failure):
            event = self.store.enqueue_completion("parent", status="completed")
        self.assertEqual(attempts, 2)
        self.assertEqual(self.store.status("parent")["pending_queue"], [event])
        self.assertEqual(list((self.root / "queues").glob("*.tmp")), [])

    def test_requeue_safety_rules_isolation_and_audit_fields(self):
        event_a = self.store.enqueue_completion("conv-a", job_id="job-a", status="completed", completed_at_ns=100)
        event_b = self.store.enqueue_completion("conv-b", job_id="job-b", status="completed", completed_at_ns=100)

        # 1. pending event cannot be duplicated or mutated by requeue
        pending_res = self.store.requeue_event("conv-a", event_a["event_id"], requeued_by="p1", requeue_reason="noop")
        self.assertFalse(pending_res["requeued"])
        self.assertEqual(pending_res["reason"], "already_pending")
        self.assertEqual(self.store.status("conv-a")["pending_count"], 1)

        # Claim both events
        claimed_a = self.store.claim_next("conv-a")["event"]
        claimed_b = self.store.claim_next("conv-b")["event"]
        self.assertEqual(claimed_a["state"], "delivered")
        self.assertEqual(claimed_b["state"], "delivered")

        # 5. Cross-conversation isolation: conv-b cannot requeue conv-a's event
        cross = self.store.requeue_event("conv-b", claimed_a["event_id"], requeued_by="p2", requeue_reason="wrong_conv")
        self.assertFalse(cross["requeued"])
        self.assertEqual(cross["reason"], "not_found")
        self.assertEqual(self.store.status("conv-a")["delivered_count"], 1)

        # 2. delivered event can be requeued by exact event_id + conversation_id with audit metadata
        requeued = self.store.requeue_event(
            "conv-a",
            claimed_a["event_id"],
            requeued_by="planner-session-002",
            requeue_reason="previous_claimant_confirmed_terminated",
        )
        self.assertTrue(requeued["requeued"])
        self.assertEqual(requeued["reason"], "requeued")
        self.assertEqual(requeued["event"]["state"], "pending")
        self.assertIsNone(requeued["event"]["delivered_at"])
        self.assertEqual(requeued["event"]["seq"], event_a["seq"])
        self.assertEqual(requeued["event"]["requeue"]["requeued_by"], "planner-session-002")
        self.assertEqual(requeued["event"]["requeue"]["requeue_reason"], "previous_claimant_confirmed_terminated")
        self.assertTrue(requeued["event"]["requeue"]["requeued_at"])
        self.assertEqual(len(requeued["event"]["requeue_history"]), 1)

        # 4. Repeated requeue is idempotent and does not duplicate events or bump seq
        repeat = self.store.requeue_event(
            "conv-a",
            claimed_a["event_id"],
            requeued_by="planner-session-002",
            requeue_reason="duplicate_call",
        )
        self.assertFalse(repeat["requeued"])
        self.assertEqual(repeat["reason"], "already_pending")
        self.assertEqual(self.store.status("conv-a")["pending_count"], 1)
        self.assertEqual(len(repeat["event"]["requeue_history"]), 1)

        # Re-claim and ack conv-a, then verify acked events are strictly rejected
        reclaimed = self.store.claim_next("conv-a")["event"]
        self.assertEqual(reclaimed["event_id"], event_a["event_id"])
        self.assertTrue(self.store.ack_event("conv-a", event_a["event_id"])["acked"])

        # 3. Already acked event cannot be requeued
        acked_res = self.store.requeue_event("conv-a", event_a["event_id"], requeued_by="p3", requeue_reason="too_late")
        self.assertFalse(acked_res["requeued"])
        self.assertEqual(acked_res["reason"], "already_acked")
        self.assertEqual(self.store.status("conv-a")["pending_count"], 0)
        self.assertEqual(self.store.status("conv-b")["delivered_count"], 1)

    def test_concurrent_requeue_on_same_delivered_event_is_atomic(self):
        event = self.store.enqueue_completion("race", job_id="job-race", status="completed", completed_at_ns=10)
        self.store.claim_next("race")
        barrier = threading.Barrier(6)

        def worker(idx: int):
            store = HandoffQueueStore(self.root)
            barrier.wait(timeout=5)
            return store.requeue_event(
                "race",
                event["event_id"],
                requeued_by=f"planner-{idx}",
                requeue_reason="confirmed_terminated",
            )

        with ThreadPoolExecutor(max_workers=6) as executor:
            results = list(executor.map(worker, range(6)))

        succeeded = [res for res in results if res["requeued"]]
        already = [res for res in results if not res["requeued"] and res["reason"] == "already_pending"]
        self.assertEqual(len(succeeded), 1)
        self.assertEqual(len(already), 5)
        status = self.store.status("race")
        self.assertEqual(status["pending_count"], 1)
        self.assertEqual(status["delivered_count"], 0)
        self.assertEqual(len(status["pending_queue"][0]["requeue_history"]), 1)

    def test_concurrent_checkpoint_updates_allow_only_one_writer_and_force_merge(self):
        checkpoint = self.root / ".handoff" / "handoff.md"
        base_template = (
            "```yaml\n"
            "schema_version: 1\n"
            "protocol: session-checkpoint\n"
            "tier: 1\n"
            "session_owner:\n"
            "  owner_id: planner-a\n"
            "  checkpoint_revision: 1\n"
            '  updated_at: "2026-12-06T00:00:00Z"\n'
            "```\n\n"
            "# Session Checkpoint\n"
            "State: {note}\n"
        )
        created = update_checkpoint(
            checkpoint,
            owner_id="planner-a",
            expected_revision=0,
            content=base_template.format(note="init"),
        )
        self.assertEqual(created["checkpoint_revision"], 1)

        # Non-owner without allow_takeover is rejected
        with self.assertRaises(CheckpointOwnerError):
            update_checkpoint(
                checkpoint,
                owner_id="planner-b",
                expected_revision=1,
                content=base_template.format(note="unauthorized"),
            )

        # Two Planners concurrently read revision=1 and race to update with takeover enabled
        barrier = threading.Barrier(2)

        def concurrent_writer(owner: str):
            meta = read_checkpoint_metadata(checkpoint)
            self.assertEqual(meta["checkpoint_revision"], 1)
            barrier.wait(timeout=5)
            try:
                res = update_checkpoint(
                    checkpoint,
                    owner_id=owner,
                    expected_revision=meta["checkpoint_revision"],
                    content=base_template.format(note=f"by-{owner}"),
                    allow_takeover=True,
                )
                return ("ok", res)
            except CheckpointConflictError as exc:
                return ("conflict", str(exc))

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(concurrent_writer, ["planner-a", "planner-b"]))

        statuses = sorted(item[0] for item in outcomes)
        self.assertEqual(statuses, ["conflict", "ok"])
        after_race = read_checkpoint_metadata(checkpoint)
        self.assertEqual(after_race["checkpoint_revision"], 2)

        # Losing planner re-reads revision=2 and merges cleanly to revision=3
        loser = "planner-a" if after_race["owner_id"] == "planner-b" else "planner-b"
        merged = update_checkpoint(
            checkpoint,
            owner_id=loser,
            expected_revision=after_race["checkpoint_revision"],
            content=base_template.format(note="merged"),
            allow_takeover=True,
        )
        self.assertEqual(merged["checkpoint_revision"], 3)
        self.assertEqual(read_checkpoint_metadata(checkpoint)["owner_id"], loser)

    def test_cross_process_requeue_on_same_delivered_event_is_atomic(self):
        event = self.store.enqueue_completion("mp-race", job_id="job-mp", status="completed", completed_at_ns=10)
        self.store.claim_next("mp-race")
        go_file = self.root / "go.flag"
        ready_dir = self.root / "ready"
        ready_dir.mkdir()
        script = """
import json
from pathlib import Path
import sys
import time
from codex_mcp import HandoffQueueStore

root, event_id, worker, go_flag, ready_dir = sys.argv[1:6]
(Path(ready_dir) / worker).write_text("ready", encoding="utf-8")
while not Path(go_flag).exists():
    time.sleep(0.005)
store = HandoffQueueStore(Path(root))
res = store.requeue_event("mp-race", event_id, requeued_by=f"proc-{worker}", requeue_reason="confirmed_terminated")
print(json.dumps({"requeued": res["requeued"], "reason": res["reason"]}))
"""
        repo_root = Path(__file__).resolve().parents[1]
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", script, str(self.root), event["event_id"], str(i), str(go_file), str(ready_dir)],
                cwd=repo_root,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for i in range(2)
        ]
        try:
            deadline = time.monotonic() + 10
            while len(list(ready_dir.iterdir())) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            go_file.write_text("go", encoding="utf-8")
            results = []
            for proc in procs:
                out, err = proc.communicate(timeout=20)
                self.assertEqual(proc.returncode, 0, err)
                results.append(json.loads(out))
        finally:
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()

        self.assertEqual(sum(1 for item in results if item["requeued"]), 1)
        self.assertEqual(sum(1 for item in results if not item["requeued"] and item["reason"] == "already_pending"), 1)
        status = self.store.status("mp-race")
        self.assertEqual(status["pending_count"], 1)
        self.assertEqual(len(status["pending_queue"][0]["requeue_history"]), 1)

    def test_cross_process_checkpoint_updates_and_crash_recovery_and_atomicity(self):
        checkpoint = self.root / ".handoff" / "handoff.md"
        template = (
            "```yaml\n"
            "schema_version: 1\n"
            "protocol: session-checkpoint\n"
            "tier: 1\n"
            "session_owner:\n"
            "  owner_id: init-owner\n"
            "  checkpoint_revision: 1\n"
            '  updated_at: "2026-12-06T00:00:00Z"\n'
            "```\n\n"
            "# Session Checkpoint\n"
            "Body: {body}\n"
        )
        update_checkpoint(checkpoint, owner_id="init-owner", expected_revision=0, content=template.format(body="v1"))

        # 1. Two independent OS processes race to update revision 1 -> only one succeeds
        go_file = self.root / "cp_go.flag"
        ready_dir = self.root / "cp_ready"
        ready_dir.mkdir()
        race_script = """
import json
from pathlib import Path
import sys
import time
from codex_mcp import CheckpointConflictError, read_checkpoint_metadata, update_checkpoint

cp_path, owner, go_flag, ready_dir, content = sys.argv[1:6]
meta = read_checkpoint_metadata(cp_path)
(Path(ready_dir) / owner).write_text("ready", encoding="utf-8")
while not Path(go_flag).exists():
    time.sleep(0.005)
try:
    res = update_checkpoint(cp_path, owner_id=owner, expected_revision=meta["checkpoint_revision"], content=content, allow_takeover=True)
    print(json.dumps({"outcome": "ok", "rev": res["checkpoint_revision"]}))
except CheckpointConflictError:
    print(json.dumps({"outcome": "conflict"}))
"""
        repo_root = Path(__file__).resolve().parents[1]
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", race_script, str(checkpoint), owner, str(go_file), str(ready_dir), template.format(body=owner)],
                cwd=repo_root,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for owner in ("proc-planner-1", "proc-planner-2")
        ]
        try:
            deadline = time.monotonic() + 10
            while len(list(ready_dir.iterdir())) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            go_file.write_text("go", encoding="utf-8")
            outcomes = []
            for proc in procs:
                out, err = proc.communicate(timeout=20)
                self.assertEqual(proc.returncode, 0, err)
                outcomes.append(json.loads(out)["outcome"])
        finally:
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()

        self.assertEqual(sorted(outcomes), ["conflict", "ok"])
        self.assertEqual(read_checkpoint_metadata(checkpoint)["checkpoint_revision"], 2)

        # 2. A process holding the OS lock crashes abruptly via os._exit(1) -> OS releases lock and next writer succeeds
        lock_path = checkpoint.parent / f".{checkpoint.name}.lock"
        crash_script = """
import os
from pathlib import Path
import sys
from codex_mcp.handoff_queue import _acquire_os_lock

lock_path = Path(sys.argv[1])
lock_path.parent.mkdir(parents=True, exist_ok=True)
handle = lock_path.open("a+b")
_acquire_os_lock(handle)
os._exit(1)
"""
        crashed = subprocess.run([sys.executable, "-c", crash_script, str(lock_path)], cwd=repo_root, timeout=15)
        self.assertEqual(crashed.returncode, 1)
        recovered = update_checkpoint(
            checkpoint,
            owner_id="proc-planner-recovery",
            expected_revision=2,
            content=template.format(body="recovered-after-crash"),
            allow_takeover=True,
        )
        self.assertEqual(recovered["checkpoint_revision"], 3)

        # 3. Mid-update replace failure preserves original checkpoint intact with zero leftover .tmp files
        before_bytes = checkpoint.read_bytes()
        with mock.patch("codex_mcp.checkpoint.os.replace", side_effect=OSError("simulated crash during replace")):
            with self.assertRaises(OSError):
                update_checkpoint(
                    checkpoint,
                    owner_id="proc-planner-recovery",
                    expected_revision=3,
                    content=template.format(body="corrupted-attempt"),
                )
        self.assertEqual(checkpoint.read_bytes(), before_bytes)
        self.assertEqual(read_checkpoint_metadata(checkpoint)["checkpoint_revision"], 3)
        self.assertEqual(list(checkpoint.parent.glob("*.tmp")), [])


class TestHandoffClientAndMcp(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        env = mock.patch.dict(
            os.environ,
            {"CODEX_HANDOFF_DIR": str(self.root), "CODEX_TELEMETRY_FILE": str(self.root / "telemetry.jsonl")},
        )
        env.start()
        self.addCleanup(env.stop)
        defaults = mock.patch(
            "codex_mcp.client.read_codex_defaults",
            return_value={"default_model": "codex-model", "default_reasoning_effort": "high"},
        )
        defaults.start()
        self.addCleanup(defaults.stop)
        self.client = CodexAppServerClient()
        self.addCleanup(self.client.shutdown)

    def wait_for_task(self, job_id):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            snapshot = self.client.task_status(job_id)
            if snapshot["status"] != "running":
                return snapshot
            time.sleep(0.01)
        self.fail(f"Job {job_id} did not finish")

    def test_completed_job_is_registered_before_worker_and_enqueued(self):
        def run(**kwargs):
            job = self.client.handoff_queue.status("parent")["active_jobs"][kwargs["_job_id"]]
            self.assertEqual(job["model"], "codex-model")
            self.assertEqual(job["reasoning_effort"], "high")
            self.assertEqual(job["agent_label"], "implementation")
            return {
                "thread_id": "thread", "turn_id": "turn", "model": "actual-model",
                "reasoning_effort": "medium", "text": "Implemented",
                "changed_files": [{"path": "app.py"}], "diff_stat": "1 file changed", "duration_ms": 7,
            }

        with mock.patch.object(self.client, "run_task", side_effect=run):
            started = self.client.start_task(
                prompt="Implement", cwd=str(self.root), parent_conversation_id="parent",
                agent_label="implementation", sandbox="read-only",
            )
            snapshot = self.wait_for_task(started["job_id"])

        self.assertEqual(snapshot["status"], "completed", snapshot.get("error"))
        status = self.client.handoff_queue.status("parent")
        self.assertEqual(status["active_count"], 0)
        event, = status["pending_queue"]
        self.assertEqual(event["event_id"], snapshot["handoff_event_id"])
        self.assertEqual(event["status"], "completed")
        self.assertEqual(event["thread_id"], "thread")
        self.assertEqual(event["model"], "actual-model")
        self.assertEqual(event["summary"], "Implemented")
        self.assertEqual(event["changed_files"], [{"path": "app.py"}])
        self.assertEqual(event["diff_stat"], "1 file changed")
        self.assertEqual(event["duration_ms"], 7)
        self.assertTrue(queue_file_path(self.root, "parent").exists())

    def test_failed_job_uses_default_conversation(self):
        with mock.patch.object(self.client, "run_task", side_effect=RuntimeError("failed to run")):
            started = self.client.start_task(prompt="Fail", cwd=str(self.root))
            snapshot = self.wait_for_task(started["job_id"])
        status = self.client.handoff_queue.status("default")
        self.assertEqual(status["active_count"], 0)
        event, = status["pending_queue"]
        self.assertEqual(snapshot["status"], "failed")
        self.assertEqual(event["status"], "failed")
        self.assertEqual(event["error"], "failed to run")
        self.assertEqual(event["event_id"], snapshot["handoff_event_id"])

    def test_cancelled_job_is_enqueued_once_when_worker_returns(self):
        ready = threading.Event()
        release = threading.Event()
        workers = []

        def run(**kwargs):
            workers.append(threading.current_thread())
            kwargs["progress_cb"]("thread", "turn", "model", None, "inProgress", "running")
            ready.set()
            release.wait(5)
            return {"text": "Finished after cancellation"}

        with mock.patch.object(self.client, "run_task", side_effect=run):
            started = self.client.start_task(prompt="Cancel", cwd=str(self.root), parent_conversation_id="parent")
            job_id = started["job_id"]
            try:
                self.assertTrue(ready.wait(5))
                with mock.patch.object(self.client, "_try_interrupt") as interrupt:
                    cancelled = self.client.cancel_task(job_id)
                    interrupt.assert_called_once_with("thread", "turn")
                self.assertEqual(cancelled["status"], "cancelled")
                self.assertEqual(self.client.cancel_task(job_id)["handoff_event_id"], cancelled["handoff_event_id"])
            finally:
                release.set()
                for worker in workers:
                    worker.join(5)
                    self.assertFalse(worker.is_alive())

        status = self.client.handoff_queue.status("parent")
        self.assertEqual(status["active_count"], 0)
        event, = status["pending_queue"]
        self.assertEqual(event["status"], "cancelled")
        self.assertEqual(event["thread_id"], "thread")
        self.assertEqual(event["event_id"], cancelled["handoff_event_id"])
        self.assertEqual(self.client.task_status(job_id)["status"], "cancelled")

    def test_callback_opt_out_and_explicit_directory(self):
        explicit = self.root / "explicit"
        self.client = CodexAppServerClient(handoff_queue_dir=explicit)
        self.addCleanup(self.client.shutdown)
        with mock.patch.object(self.client, "run_task", return_value={"text": "Done"}):
            skipped = self.client.start_task(prompt="Skip callback", cwd=str(self.root), handoff_callback=False)
            self.assertNotIn("handoff_event_id", self.wait_for_task(skipped["job_id"]))
            self.assertFalse(explicit.exists())
            enabled = self.client.start_task(prompt="Enable callback", cwd=str(self.root))
            self.assertIn("handoff_event_id", self.wait_for_task(enabled["job_id"]))
        self.assertTrue(queue_file_path(explicit, None).exists())
        self.assertFalse(queue_file_path(self.root, None).exists())

    def test_cancellation_interrupts_turn_when_its_id_arrives_late(self):
        ready = threading.Event()
        release = threading.Event()
        interrupted = threading.Event()

        def run(**kwargs):
            progress = kwargs["progress_cb"]
            progress("thread", None, None, None, "inProgress", "thread ready")
            ready.set()
            release.wait(5)
            progress("thread", "turn", None, None, "inProgress", "running")
            return {}

        with (
            mock.patch.object(self.client, "run_task", side_effect=run),
            mock.patch.object(self.client, "_try_interrupt", side_effect=lambda *_: interrupted.set()) as interrupt,
        ):
            started = self.client.start_task(prompt="Cancel", cwd=str(self.root))
            try:
                self.assertTrue(ready.wait(5))
                self.assertIsNone(started["thread_id"])
                active = HandoffQueueStore(self.root).status(None)["active_jobs"]
                self.assertEqual(active[started["job_id"]]["thread_id"], "thread")
                self.assertEqual(self.client.cancel_task(started["job_id"])["status"], "cancelled")
                with self.assertRaisesRegex(RuntimeError, "missing"):
                    self.client.handoff_queue.bind_thread(None, started["job_id"], "late")
                interrupt.assert_not_called()
            finally:
                release.set()
            self.assertTrue(interrupted.wait(5))
            interrupt.assert_called_once_with("thread", "turn")
        self.assertEqual(self.client.handoff_queue.status(None)["pending_count"], 1)

    def test_mcp_tools_list_and_call(self):
        listed = run_server.handle_message(self.client, {"method": "tools/list"})["tools"]
        schemas = {tool["name"]: tool["inputSchema"]["properties"] for tool in listed}
        self.assertEqual(schemas["codex_handoff_queue"]["action"]["enum"], ["status", "next", "ack", "requeue", "clear"])
        self.assertTrue(schemas["codex_start_task"]["handoff_callback"]["default"])

        def call(action, **kwargs):
            return run_server.handle_message(self.client, {
                "method": "tools/call",
                "params": {"name": "codex_handoff_queue", "arguments": {
                    "action": action, "parent_conversation_id": "mcp", **kwargs,
                }},
            })

        with mock.patch.object(self.client, "run_task", return_value={"text": "MCP result"}):
            started = run_server.handle_message(self.client, {
                "method": "tools/call",
                "params": {"name": "codex_start_task", "arguments": {
                    "prompt": "MCP", "cwd": str(self.root),
                    "parent_conversation_id": "mcp", "agent_label": "mcp-agent", "handoff_callback": True,
                }},
            })["structuredContent"]
            self.wait_for_task(started["job_id"])

        status = call("status")
        self.assertIn("[Codex Handoff Queue | Action: status | Pending: 1 | Active: 0]", status["content"][0]["text"])
        self.assertIsNone(call("next", job_ids=["unrelated"])["structuredContent"]["event"])
        event = call("next", job_ids=[started["job_id"]])["structuredContent"]["event"]
        self.assertEqual(event["agent_label"], "mcp-agent")
        self.assertTrue(call("requeue")["isError"])
        requeued = call(
            "requeue",
            event_id=event["event_id"],
            requeued_by="planner-mcp",
            requeue_reason="confirmed_terminated",
        )["structuredContent"]
        self.assertTrue(requeued["requeued"])
        self.assertEqual(requeued["pending_count"], 1)
        event = call("next", job_ids=[started["job_id"]])["structuredContent"]["event"]
        self.assertTrue(call("ack")["isError"])
        self.assertTrue(call("ack", event_id=event["event_id"])["structuredContent"]["acked"])
        self.client.handoff_queue.register_active("mcp", "active")
        cleared = call("clear", include_active=True)["structuredContent"]
        self.assertEqual(cleared["active_count"], 0)
        self.assertEqual(call("status")["structuredContent"]["history_count"], 1)


if __name__ == "__main__":
    unittest.main()
