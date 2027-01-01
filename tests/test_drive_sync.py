"""Tests for GoogleDriveSyncTransport snapshot hashing and stale-reply protection."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from blackboard import Blackboard, USER_REVIEW, ValidationError
from blackboard.drive_sync import GoogleDriveSyncTransport


class DriveSyncTests(unittest.TestCase):
    def test_export_pull_tamper_detection_and_conflict_checked_reply(self) -> None:
        fake_store: dict[str, str] = {}
        calls: list[list[str]] = []

        def fake_gdrive(args: list[str]) -> str:
            calls.append(args)
            if args[:2] == ["mutate", "upload"]:
                path = Path(args[2])
                fid = "1FAKE_DRIVE_FILE_ID_123456789"
                fake_store[fid] = path.read_text(encoding="utf-8")
                return json.dumps({"id": fid})
            if args[:2] == ["mutate", "update"]:
                fid, path = args[2], Path(args[3])
                fake_store[fid] = path.read_text(encoding="utf-8")
                return json.dumps({"id": fid})
            if args[:2] == ["readonly", "info"]:
                return json.dumps({"id": args[2], "modifiedTime": "2027-01-01T10:00:00Z"})
            if args[:2] == ["readonly", "download"]:
                fid = args[2]
                out = Path(args[args.index("--out") + 1])
                out.write_text(fake_store[fid], encoding="utf-8")
                return "ok"
            raise AssertionError(f"Unexpected gdrive call: {args}")

        key = "drive-sync-signing-key"
        transport = GoogleDriveSyncTransport(gdrive_runner=fake_gdrive, signing_key=key)

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "drive.db"
            snap_out = Path(tmp) / "snapshot.json"
            snap_pull = Path(tmp) / "pulled.json"

            with Blackboard(db, signing_key=key) as board:
                board.create_thread("Drive sync test", max_turns=6, requires_judge_pass=True, thread_id="drv_1")
                art = board.update_artifact("brief", "pika", "Draft v1 brief.", thread_id="drv_1")
                m1 = board.post_message(
                    "drv_1", "pika", "Please audit live feed.", "ag",
                    artifact_id=art["artifact_id"], artifact_version=art["version"],
                )
                meta = transport.export_snapshot(
                    board, "drv_1", local_path=snap_out, parent_folder_id="1PARENT"
                )
                self.assertEqual(meta["drive_file_id"], "1FAKE_DRIVE_FILE_ID_123456789")
                self.assertEqual(meta["head_hash"], m1["entry_hash"])
                self.assertTrue(meta["envelope_hmac_sha256"])

                pulled = transport.pull_snapshot(
                    meta["drive_file_id"], local_path=snap_pull, require_signature=True
                )
                self.assertEqual(pulled["head_hash"], m1["entry_hash"])

                # Tamper with pulled JSON on Drive; verification must fail.
                tampered = json.loads(fake_store[meta["drive_file_id"]])
                tampered["next_actor"] = "rogue"
                fake_store[meta["drive_file_id"]] = json.dumps(tampered)
                with self.assertRaises(ValidationError):
                    transport.pull_snapshot(meta["drive_file_id"], local_path=snap_pull, require_signature=True)

                # Stale in_reply_to_hash must be rejected.
                with self.assertRaises(ValidationError):
                    transport.ingest_peer_reply(
                        board,
                        {
                            "thread_id": "drv_1",
                            "author": "ag",
                            "in_reply_to_hash": "deadbeef" * 8,
                            "body": "Stale reply",
                            "next_actor": "pika",
                        },
                    )

                # Valid peer reply with matching head_hash + inline artifact + verdict commits cleanly.
                result = transport.ingest_peer_reply(
                    board,
                    {
                        "thread_id": "drv_1",
                        "author": "ag",
                        "in_reply_to_hash": m1["entry_hash"],
                        "body": "Audit verdict recorded; pausing for review.",
                        "next_actor": USER_REVIEW,
                        "action_type": "deliverable",
                        "verdict": {
                            "passed": True,
                            "score": 9.2,
                            "reasons": ["Matches brief."],
                            "artifact_id": "brief",
                            "artifact_version": 1,
                        },
                    },
                )
                self.assertEqual(result["message"]["status_after"], "needs_approval")
                verify = board.verify_thread_chain("drv_1", require_signature=True)
                self.assertTrue(verify["valid"])


if __name__ == "__main__":
    unittest.main()
