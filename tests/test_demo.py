"""End-to-end test running the deterministic bidirectional demo and replay check."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class BidirectionalDemoTests(unittest.TestCase):
    def test_demo_and_replay_from_clean_temp_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, "examples/demo.py", "--out-dir", tmp],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )
            summary = json.loads(proc.stdout)
            self.assertGreaterEqual(summary["forward_turns"], 6)
            self.assertGreaterEqual(summary["reverse_turns"], 6)
            self.assertGreaterEqual(summary["bidirectional_turns"], 14)
            self.assertEqual(summary["loop_breaker_turns"], 3)
            self.assertEqual(summary["budget_breaker_turns"], 1)
            self.assertGreaterEqual(summary["cli_inbox_pending_verified"], 1)
            self.assertEqual(summary["duplicate_webhook_events"], 0)
            self.assertEqual(summary["raw_db_secret_leaks"], 0)
            self.assertTrue(summary["all_hash_chains_valid"])
            self.assertLess(summary["p95_local_handoff_ms"], 1000.0)
            self.assertLess(summary["wall_runtime_seconds"], 30.0)

            transcript_path = Path(tmp) / "demo_transcript.json"
            self.assertTrue(transcript_path.exists())
            self.assertTrue((Path(tmp) / "demo_transcript.md").exists())

            replay = subprocess.run(
                [sys.executable, "examples/replay.py", str(transcript_path)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
            self.assertIn("REPLAY OK", replay.stdout)

            # Tampering a message must fail replay.
            data = json.loads(transcript_path.read_text(encoding="utf-8"))
            data["threads"]["demo_forward"]["messages"][0]["body"] = "Altered after export"
            tampered_path = Path(tmp) / "tampered.json"
            tampered_path.write_text(json.dumps(data), encoding="utf-8")
            bad_replay = subprocess.run(
                [sys.executable, "examples/replay.py", str(tampered_path)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(bad_replay.returncode, 0)
            self.assertIn("REPLAY FAIL", bad_replay.stderr)

            # Deleting a referenced artifact must fail replay.
            missing_art = json.loads(transcript_path.read_text(encoding="utf-8"))
            missing_art["artifacts"].pop("launch_checklist_v2")
            missing_art_path = Path(tmp) / "missing_art.json"
            missing_art_path.write_text(json.dumps(missing_art), encoding="utf-8")
            bad_art = subprocess.run(
                [sys.executable, "examples/replay.py", str(missing_art_path)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(bad_art.returncode, 0)
            self.assertIn("missing artifact", bad_art.stderr)

            # Tampering a verdict score must fail replay.
            bad_verdict = json.loads(transcript_path.read_text(encoding="utf-8"))
            bad_verdict["threads"]["demo_forward"]["verdicts"][0]["score"] = 9.5
            bad_verdict_path = Path(tmp) / "bad_verdict.json"
            bad_verdict_path.write_text(json.dumps(bad_verdict), encoding="utf-8")
            bad_v = subprocess.run(
                [sys.executable, "examples/replay.py", str(bad_verdict_path)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(bad_v.returncode, 0)
            self.assertIn("verdict", bad_v.stderr)


if __name__ == "__main__":
    unittest.main()
