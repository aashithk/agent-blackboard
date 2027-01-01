"""Unit and adversarial tests for the Agent Blackboard core."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from blackboard import (
    ApprovalError,
    Blackboard,
    JudgeGateError,
    LeaseError,
    TaskAlreadyClaimedError,
    ThreadNotOpenError,
    USER_REVIEW,
    ValidationError,
    evaluate_deliverable_rules,
)


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class BlackboardCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "board.db"
        self.clock = FakeClock()
        self.board = Blackboard(self.db_path, clock=self.clock)

    def tearDown(self) -> None:
        self.board.close()
        self.tmpdir.cleanup()

    def test_handoff_emits_exactly_one_wake_event(self) -> None:
        thread = self.board.create_thread("Brief handoff", max_turns=6)
        msg = self.board.post_message(
            thread["thread_id"],
            author="pika",
            body="Please draft the checklist.",
            next_actor="ag",
        )
        events = self.board.drain_outbox()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_type"], "wake")
        self.assertEqual(events[0]["target"], "ag")
        self.assertEqual(events[0]["payload"]["message_id"], msg["message_id"])
        self.assertEqual(events[0]["payload"]["entry_hash"], msg["entry_hash"])

    def test_missing_next_actor_is_rejected(self) -> None:
        thread = self.board.create_thread("Reject empty next_actor")
        for bad in ("", "   ", None):
            with self.assertRaises(ValidationError):
                self.board.post_message(
                    thread["thread_id"],
                    author="pika",
                    body="Hello",
                    next_actor=bad,  # type: ignore[arg-type]
                )
        self.assertEqual(len(self.board.drain_outbox()), 0)

    def test_max_turns_trips_needs_approval_and_reopens(self) -> None:
        thread = self.board.create_thread("Loop test", max_turns=2)
        tid = thread["thread_id"]
        self.board.post_message(tid, "agent_a", "Turn 1", next_actor="agent_b")
        m2 = self.board.post_message(tid, "agent_b", "Turn 2", next_actor="agent_a")
        self.assertEqual(m2["status_after"], "needs_approval")
        self.assertEqual(m2["approval_reason"], "max_turns_reached")

        with self.assertRaises(ThreadNotOpenError):
            self.board.post_message(tid, "agent_a", "Should fail", next_actor="agent_b")

        approval = self.board.approve_thread(
            tid,
            reviewer="owner",
            note="Allow two more turns",
            extra_turns=2,
            next_actor="agent_a",
        )
        self.assertEqual(approval["max_turns"], 4)

        m3 = self.board.post_message(tid, "agent_a", "Turn 3", next_actor="agent_b")
        self.assertEqual(m3["status_after"], "open")
        m4 = self.board.post_message(tid, "agent_b", "Turn 4", next_actor="agent_a")
        self.assertEqual(m4["status_after"], "needs_approval")

    def test_budget_breaker_trips_and_reopens_with_extra_budget(self) -> None:
        thread = self.board.create_thread("Budget cap", max_turns=10, budget_usd=0.25)
        tid = thread["thread_id"]
        m1 = self.board.post_message(tid, "ag", "Step 1", next_actor="pika", cost_usd=0.15)
        self.assertEqual(m1["status_after"], "open")
        m2 = self.board.post_message(tid, "pika", "Step 2", next_actor="ag", cost_usd=0.20)
        self.assertEqual(m2["status_after"], "needs_approval")
        self.assertEqual(m2["approval_reason"], "budget_exceeded")

        with self.assertRaises(ThreadNotOpenError):
            self.board.post_message(tid, "ag", "Blocked spend", next_actor="pika")

        self.board.approve_thread(tid, "owner", extra_turns=2, extra_budget_usd=0.50, next_actor="ag")
        m3 = self.board.post_message(tid, "ag", "Step 3", next_actor="pika", cost_usd=0.10)
        self.assertEqual(m3["status_after"], "open")

    def test_user_review_and_restricted_actions_pause_thread(self) -> None:
        thread = self.board.create_thread("Approval rules")
        tid = thread["thread_id"]

        for action in ("spend", "publish", "push_code"):
            with self.assertRaises(ValidationError):
                self.board.post_message(
                    tid,
                    "ag",
                    f"Try {action} directly",
                    next_actor="pika",
                    action_type=action,
                )

        paused = self.board.post_message(
            tid,
            "ag",
            "Ready to publish",
            next_actor=USER_REVIEW,
            action_type="publish",
        )
        self.assertEqual(paused["status_after"], "needs_approval")
        self.assertEqual(paused["approval_reason"], USER_REVIEW)

        with self.assertRaises(ThreadNotOpenError):
            self.board.post_message(tid, "ag", "Extra turn while paused", next_actor="pika")

        self.board.reject_thread(tid, "owner", note="Needs revisions first")
        with self.assertRaises(ThreadNotOpenError):
            self.board.post_message(tid, "ag", "After reject", next_actor="pika")
        with self.assertRaises(ApprovalError):
            self.board.approve_thread(tid, "owner")

    def test_artifact_versions_increment_and_old_versions_stay_readable(self) -> None:
        thread = self.board.create_thread("Artifacts")
        v1 = self.board.update_artifact("brief", "pika", "Draft one", thread_id=thread["thread_id"])
        v2 = self.board.update_artifact("brief", "pika", "Draft two with budget", thread_id=thread["thread_id"])
        self.assertEqual(v1["version"], 1)
        self.assertEqual(v2["version"], 2)
        self.assertNotEqual(v1["content_sha256"], v2["content_sha256"])

        old = self.board.read_artifact("brief", version=1)
        latest = self.board.read_artifact("brief")
        self.assertEqual(old["content"], "Draft one")
        self.assertEqual(latest["version"], 2)
        self.assertEqual(latest["content"], "Draft two with budget")

    def test_task_claim_exclusive_and_lease_expiry_reclaim(self) -> None:
        task = self.board.create_task("Write summary")
        tid = task["task_id"]

        c1 = self.board.claim_task(tid, "ag", lease_seconds=60)
        with self.assertRaises(TaskAlreadyClaimedError):
            self.board.claim_task(tid, "rogue_worker", lease_seconds=60)
        with self.assertRaises(LeaseError):
            self.board.complete_task(tid, "rogue_worker", lease_token=c1["lease_token"])

        self.clock.advance(61)
        with self.assertRaises(LeaseError):
            self.board.complete_task(tid, "ag", lease_token=c1["lease_token"])

        c2 = self.board.claim_task(tid, "pika", lease_seconds=60)
        self.assertNotEqual(c1["lease_token"], c2["lease_token"])
        with self.assertRaises(LeaseError):
            self.board.complete_task(tid, "ag", lease_token=c1["lease_token"])

        done = self.board.complete_task(tid, "pika", lease_token=c2["lease_token"])
        self.assertEqual(done["status"], "completed")

    def test_scrubber_redacts_email_phone_and_tokens_on_write(self) -> None:
        thread = self.board.create_thread("Contact ops-test@example.invalid")
        raw = (
            "Reach ops-test@example.invalid or +1-555-019-9999 "
            "with sk-proj-FAKE0000000000000000000000000000"
        )
        msg = self.board.post_message(thread["thread_id"], "pika", raw, next_actor="ag")
        self.assertEqual(msg["redaction_count"], 3)
        self.assertNotIn("ops-test@example.invalid", msg["body"])
        self.assertNotIn("+1-555-019-9999", msg["body"])
        self.assertNotIn("sk-proj-FAKE0000000000000000000000000000", msg["body"])
        self.assertIn("[REDACTED_EMAIL]", msg["body"])
        self.assertIn("[REDACTED_PHONE]", msg["body"])
        self.assertIn("[REDACTED_TOKEN]", msg["body"])
        self.assertNotIn("ops-test@example.invalid", thread["title"])

    def test_independent_judge_gate_blocks_self_grade_fail_and_stale_hash(self) -> None:
        thread = self.board.create_thread("Judged handoff", requires_judge_pass=True)
        tid = thread["thread_id"]

        d1 = self.board.update_artifact("deliverable", "ag", "Short rough draft.", thread_id=tid)

        # Self-grading is blocked.
        with self.assertRaises(JudgeGateError):
            self.board.record_verdict(tid, "ag", True, 9.5, "Looks good to me", artifact_id="deliverable", artifact_version=1)

        # Skipping the judge straight to USER_REVIEW is blocked.
        with self.assertRaises(JudgeGateError):
            self.board.post_message(
                tid,
                "ag",
                "Submitting v1 without review",
                next_actor=USER_REVIEW,
                action_type="deliverable",
                artifact_id="deliverable",
                artifact_version=1,
            )

        passed1, score1, reasons1 = evaluate_deliverable_rules(
            d1["content"], required_phrases=["budget", "rollback"], min_words=10
        )
        self.assertFalse(passed1)
        v_fail = self.board.record_verdict(
            tid, "judge", passed1, score1, reasons1, artifact_id="deliverable", artifact_version=1
        )
        with self.assertRaises(JudgeGateError):
            self.board.post_message(
                tid,
                "ag",
                "Submitting failed v1",
                next_actor=USER_REVIEW,
                action_type="deliverable",
                artifact_id="deliverable",
                artifact_version=1,
                judge_verdict_id=v_fail["verdict_id"],
            )

        d2 = self.board.update_artifact(
            "deliverable",
            "ag",
            "This revised plan covers the budget cap, rollback steps, owner approval pause, and local tests.",
            thread_id=tid,
        )
        passed2, score2, reasons2 = evaluate_deliverable_rules(
            d2["content"], required_phrases=["budget", "rollback"], min_words=10
        )
        self.assertTrue(passed2)

        # Passing verdict on v1 (none here) or mismatched verdict on v2 must fail.
        with self.assertRaises(JudgeGateError):
            self.board.post_message(
                tid,
                "ag",
                "Trying stale verdict on v2",
                next_actor=USER_REVIEW,
                action_type="deliverable",
                artifact_id="deliverable",
                artifact_version=2,
                judge_verdict_id=v_fail["verdict_id"],
            )

        v_pass = self.board.record_verdict(
            tid, "judge", passed2, score2, reasons2, artifact_id="deliverable", artifact_version=2
        )
        submitted = self.board.post_message(
            tid,
            "ag",
            "Submitting judge-passed v2",
            next_actor=USER_REVIEW,
            action_type="deliverable",
            artifact_id="deliverable",
            artifact_version=2,
            judge_verdict_id=v_pass["verdict_id"],
        )
        self.assertEqual(submitted["status_after"], "needs_approval")
        self.assertEqual(submitted["judge_verdict_id"], v_pass["verdict_id"])

        # Confirm passing verdict from v2 cannot be reused for a new v3.
        self.board.approve_thread(tid, "owner", extra_turns=2, next_actor="ag")
        self.board.update_artifact("deliverable", "ag", "Unreviewed v3 edit.", thread_id=tid)
        with self.assertRaises(JudgeGateError):
            self.board.post_message(
                tid,
                "ag",
                "Reusing v2 verdict for v3",
                next_actor=USER_REVIEW,
                action_type="deliverable",
                artifact_id="deliverable",
                artifact_version=3,
                judge_verdict_id=v_pass["verdict_id"],
            )

    def test_hash_chain_detects_direct_sqlite_tampering(self) -> None:
        thread = self.board.create_thread("Chain check")
        tid = thread["thread_id"]
        art = self.board.update_artifact("spec", "pika", "Initial spec text", thread_id=tid)
        self.board.post_message(
            tid,
            "pika",
            "Spec attached",
            next_actor="ag",
            artifact_id=art["artifact_id"],
            artifact_version=art["version"],
        )
        self.assertTrue(self.board.verify_thread_chain(tid)["valid"])

        conn = sqlite3.connect(self.db_path)
        conn.execute("UPDATE messages SET body = ? WHERE thread_id = ?", ("Tampered text", tid))
        conn.commit()
        conn.close()

        verification = self.board.verify_thread_chain(tid)
        self.assertFalse(verification["valid"])
        self.assertIn("Tampered", verification["error"])

    def test_heartbeat_reports_waiting_events_and_expiring_leases(self) -> None:
        thread = self.board.create_thread("Heartbeat check")
        self.board.post_message(thread["thread_id"], "pika", "Wake ag", next_actor="ag")
        task = self.board.create_task("Short task", thread_id=thread["thread_id"])
        self.board.claim_task(task["task_id"], "ag", lease_seconds=45)

        hb = self.board.heartbeat("ag")
        self.assertEqual(hb["waiting_wake_events"], 1)
        self.assertEqual(len(hb["expiring_leases"]), 1)
        self.assertEqual(hb["expiring_leases"][0]["task_id"], task["task_id"])


if __name__ == "__main__":
    unittest.main()
