"""CLI approval inbox tests and raw SQLite binary scrubber verification."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from blackboard import ApprovalError, Blackboard, ThreadNotOpenError, USER_REVIEW


def _build_synthetic_secrets() -> dict[str, str]:
    """Assemble synthetic secret shapes at runtime so static scanners stay clean."""
    return {
        "email": "ops+alerts" + "@" + "sub.example.invalid",
        "phone_us_intl": "+1-555-019-9999",
        "phone_paren": "(555) 010-2233",
        "phone_uk": "+44 20 7946 0958",
        "phone_dot": "555.019.8821",
        "openai": "sk-proj-" + "FAKE" + "0" * 28,
        "anthropic": "sk-ant-api03-" + "FAKE" + "0" * 18,
        "stripe_like": "sk_" + "live_" + "FAKE" + "0" * 20,
        "github_classic": "gh" + "p_" + "FAKE" + "0" * 34,
        "github_pat": "github_" + "pat_" + "FAKE" + "0" * 22,
        "aws_key": "AK" + "IA" + "FAKE" + "0" * 12,
        "google_key": "AI" + "za" + "SyFAKE" + "0" * 25,
        "slack_key": "xox" + "b-" + "0" * 10 + "-" + "0" * 10 + "-FAKEFAKEFAKE",
        "jwt": "eyJhbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiJmYWtlIn0" + "." + "FAKEsignature123456",
        "bearer": "fakeBearerValue987654",
        "inline_pass": "FAKE_INLINE_PASS_999",
        "pem_body": "FAKEPRIVATEKEYBODY12345",
    }


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "blackboard", *args],
        capture_output=True,
        text=True,
        timeout=10,
    )


class ApprovalInboxAndScrubberTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "inbox.db"

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_cli_inbox_list_show_approve_reject_and_verify(self) -> None:
        with Blackboard(self.db_path) as board:
            t1 = board.create_thread("Publish checklist", max_turns=6)
            t2 = board.create_thread("Risky spend request", max_turns=6)
            board.post_message(t1["thread_id"], "ag", "Ready for sign-off", next_actor=USER_REVIEW, action_type="publish")
            board.post_message(t2["thread_id"], "ag", "Spend check", next_actor=USER_REVIEW, action_type="spend")

        listed = _run_cli("inbox", "list", "--db", str(self.db_path))
        self.assertEqual(listed.returncode, 0, listed.stderr)
        pending = json.loads(listed.stdout)["pending"]
        self.assertEqual(len(pending), 2)
        self.assertTrue(all(item["chain_valid"] for item in pending))

        shown = _run_cli("inbox", "show", t1["thread_id"], "--db", str(self.db_path))
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertEqual(json.loads(shown.stdout)["thread"]["status"], "needs_approval")

        approved = _run_cli(
            "inbox",
            "approve",
            t1["thread_id"],
            "--reviewer",
            "owner",
            "--extra-turns",
            "3",
            "--next-actor",
            "ag",
            "--note",
            "Go ahead with one final check",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(approved.returncode, 0, approved.stderr)
        self.assertEqual(json.loads(approved.stdout)["status_after"], "open")

        rejected = _run_cli(
            "inbox",
            "reject",
            t2["thread_id"],
            "--reviewer",
            "owner",
            "--note",
            "Not approved",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(rejected.returncode, 0, rejected.stderr)
        self.assertEqual(json.loads(rejected.stdout)["status_after"], "rejected")

        verify1 = _run_cli("verify", t1["thread_id"], "--db", str(self.db_path))
        verify2 = _run_cli("verify", t2["thread_id"], "--db", str(self.db_path))
        self.assertEqual(verify1.returncode, 0, verify1.stderr)
        self.assertEqual(verify2.returncode, 0, verify2.stderr)
        self.assertTrue(json.loads(verify1.stdout)["valid"])
        self.assertTrue(json.loads(verify2.stdout)["valid"])

        with Blackboard(self.db_path) as board:
            with self.assertRaises(ApprovalError):
                board.approve_thread(t1["thread_id"], "owner")
            with self.assertRaises(ThreadNotOpenError):
                board.post_message(t2["thread_id"], "ag", "Try anyway", next_actor="pika")

    def test_zero_raw_secrets_persist_in_sqlite_file_bytes(self) -> None:
        secrets = _build_synthetic_secrets()
        pem = (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            f"{secrets['pem_body']}\n"
            "-----END RSA PRIVATE KEY-----"
        )
        combined = (
            f"email={secrets['email']} "
            f"phones: {secrets['phone_us_intl']} / {secrets['phone_paren']} / "
            f"{secrets['phone_uk']} / {secrets['phone_dot']} "
            f"keys: {secrets['openai']} {secrets['anthropic']} {secrets['stripe_like']} "
            f"{secrets['github_classic']} {secrets['github_pat']} {secrets['aws_key']} "
            f"{secrets['google_key']} {secrets['slack_key']} {secrets['jwt']} "
            f"Authorization: Bearer {secrets['bearer']} "
            f"password={secrets['inline_pass']}\n"
            f"{pem}"
        )

        with Blackboard(self.db_path) as board:
            t = board.create_thread(f"Title {combined}", max_turns=6)
            tid = t["thread_id"]
            art = board.update_artifact("secret_art", "pika", combined, thread_id=tid)
            board.create_task(f"Task {combined}", thread_id=tid)
            board.record_verdict(tid, "judge", False, 3.0, [combined], artifact_id=art["artifact_id"], artifact_version=1)
            board.post_message(tid, "pika", combined, next_actor=USER_REVIEW)
            board.approve_thread(tid, "owner", note=combined, extra_turns=2, next_actor="ag")
            board.wal_checkpoint()

        raw_bytes = self.db_path.read_bytes()
        for label, secret in secrets.items():
            self.assertNotIn(secret.encode("utf-8"), raw_bytes, f"Leaked synthetic secret ({label}) in DB")

    def test_scrubber_preserves_hashes_timestamps_versions_and_clean_urls(self) -> None:
        sample = (
            "hash=4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945 "
            "at=2027-01-01T08:30:00Z version=v1.2.3 url=https://agentowl.org/guide"
        )
        with Blackboard(self.db_path) as board:
            t = board.create_thread("Clean text")
            msg = board.post_message(t["thread_id"], "pika", sample, next_actor="ag")
            self.assertEqual(msg["redaction_count"], 0)
            self.assertEqual(msg["body"], sample)

    def test_bare_token_and_quoted_secret_with_spaces_are_scrubbed(self) -> None:
        raw_tok = "FAKE_TOKEN_123456"
        raw_pass = "my fake secret pass"
        with Blackboard(self.db_path) as board:
            t = board.create_thread("Inline token check")
            msg = board.post_message(
                t["thread_id"],
                "pika",
                f'token={raw_tok} password="{raw_pass}"',
                next_actor="ag",
            )
            self.assertEqual(msg["redaction_count"], 2)
            board.wal_checkpoint()
        raw_bytes = self.db_path.read_bytes()
        self.assertNotIn(raw_tok.encode("utf-8"), raw_bytes)
        self.assertNotIn(raw_pass.encode("utf-8"), raw_bytes)

    def test_readonly_cli_does_not_create_empty_db_and_inbox_matches_verdict_hash(self) -> None:
        from blackboard.inbox import ApprovalInbox

        missing_db = Path(self.tmpdir.name) / "does_not_exist.db"
        res = _run_cli("inbox", "list", "--db", str(missing_db))
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse(missing_db.exists())

        with Blackboard(self.db_path) as board:
            t = board.create_thread("Verdict pairing", max_turns=6)
            tid = t["thread_id"]
            a1 = board.update_artifact("draft", "ag", "Draft v1", thread_id=tid)
            board.record_verdict(tid, "judge", True, 9.0, "OK", artifact_id=a1["artifact_id"], artifact_version=1)
            a2 = board.update_artifact("draft", "ag", "Draft v2 unjudged", thread_id=tid)
            board.post_message(
                tid,
                "ag",
                "Sending v2 without new verdict",
                next_actor=USER_REVIEW,
                artifact_id=a2["artifact_id"],
                artifact_version=2,
            )
            pending = ApprovalInbox(board).list_pending()
            self.assertEqual(len(pending), 1)
            self.assertIsNone(pending[0]["latest_verdict"])


if __name__ == "__main__":
    unittest.main()
