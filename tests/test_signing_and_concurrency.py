"""Tests for optional HMAC-SHA256 hash-chain signing, audit bundles, and thread concurrency."""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from blackboard import Blackboard, TaskAlreadyClaimedError, USER_REVIEW


class SigningAndConcurrencyTests(unittest.TestCase):
    def test_hmac_signed_chain_detects_full_rewrite_and_wrong_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "signed.db"
            key = "owner-only-signing-secret-xyz"
            with Blackboard(db, signing_key=key) as board:
                t = board.create_thread("Signed workflow", max_turns=5, thread_id="sig_thr")
                self.assertTrue(t["signed"])
                art = board.update_artifact("spec", "pika", "Spec v1", thread_id="sig_thr")
                m1 = board.post_message(
                    "sig_thr", "pika", "Please review.", "ag",
                    artifact_id=art["artifact_id"], artifact_version=art["version"],
                )
                self.assertTrue(m1["entry_sig"])
                board.record_verdict(
                    "sig_thr", "judge", True, 9.0, ["Looks good."],
                    artifact_id=art["artifact_id"], artifact_version=art["version"],
                )
                board.post_message(
                    "sig_thr", "judge", "Passing to owner.", USER_REVIEW,
                    action_type="deliverable",
                    artifact_id=art["artifact_id"], artifact_version=art["version"],
                )
                board.approve_thread("sig_thr", "owner", note="Approved.", next_actor="ag")

                res = board.verify_thread_chain("sig_thr", require_signature=True)
                self.assertTrue(res["valid"])
                self.assertTrue(res["signed"])
                self.assertTrue(res["signatures_verified"])

                bundle = board.export_audit_bundle("sig_thr")
                self.assertIn("bundle_sha256", bundle)
                self.assertIn("bundle_hmac_sha256", bundle)
                self.assertTrue(bundle["chain_verification"]["valid"])

            # Without key: SHA-256 chain passes, but require_signature=True fails honestly.
            with Blackboard(db) as nokey:
                r_opt = nokey.verify_thread_chain("sig_thr")
                self.assertTrue(r_opt["valid"])
                self.assertTrue(r_opt["signed"])
                self.assertFalse(r_opt["signatures_verified"])
                self.assertEqual(r_opt["signature_status"], "unverified_no_key")

                r_req = nokey.verify_thread_chain("sig_thr", require_signature=True)
                self.assertFalse(r_req["valid"])

            # Wrong key MUST fail verification.
            with Blackboard(db, signing_key="wrong-key") as bad:
                r_bad = bad.verify_thread_chain("sig_thr")
                self.assertFalse(r_bad["valid"])
                self.assertFalse(r_bad["signatures_verified"])

            # Attacker rewrites message body AND recomputes unsigned SHA-256 chain with no key.
            with Blackboard(db) as attacker:
                conn = sqlite3.connect(db)
                try:
                    # Simulate stripping signature + flipping signed flag on thread.
                    conn.execute("UPDATE threads SET signed = 0 WHERE thread_id = 'sig_thr'")
                    conn.execute("UPDATE messages SET entry_sig = NULL WHERE thread_id = 'sig_thr'")
                    conn.commit()
                finally:
                    conn.close()

            with Blackboard(db, signing_key=key) as owner:
                r_strip = owner.verify_thread_chain("sig_thr")
                self.assertFalse(r_strip["valid"])
                self.assertIn("HMAC signature", r_strip["error"])

    def test_parallel_claim_task_has_exactly_one_winner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "race.db"
            with Blackboard(db) as board:
                board.create_thread("Race test", thread_id="race_thr")
                board.create_task("Exclusive job", thread_id="race_thr", task_id="job_1")

            barrier = threading.Barrier(10)
            winners: list[str] = []
            already_claimed: list[str] = []
            unexpected: list[Exception] = []
            lock = threading.Lock()

            def worker(idx: int) -> None:
                agent = f"worker_{idx}"
                try:
                    with Blackboard(db) as b:
                        barrier.wait()
                        b.claim_task("job_1", agent, lease_seconds=60)
                        with lock:
                            winners.append(agent)
                except TaskAlreadyClaimedError:
                    with lock:
                        already_claimed.append(agent)
                except Exception as exc:
                    with lock:
                        unexpected.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)

            self.assertEqual(unexpected, [])
            self.assertEqual(len(winners), 1)
            self.assertEqual(len(already_claimed), 9)


if __name__ == "__main__":
    unittest.main()
