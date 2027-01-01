"""Tests for the zero-dependency Web Approval Console."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from blackboard import Blackboard
from blackboard.mcp_server import TOOL_DEFINITIONS
from blackboard.web_ui import WebApprovalServer, seed_demo_board


def _req(url: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if body is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read().decode("utf-8")


class WebApprovalConsoleTests(unittest.TestCase):
    def test_console_csrf_approve_reject_diff_export_and_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "ui.db"
            with Blackboard(db, signing_key="ui-test-key") as board:
                seed_demo_board(board)
                server = WebApprovalServer(board, host="127.0.0.1", port=0)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    base = server.url

                    # Approvals remain strictly off MCP.
                    mcp_names = {t["name"] for t in TOOL_DEFINITIONS}
                    self.assertNotIn("approve_thread", mcp_names)
                    self.assertNotIn("reject_thread", mcp_names)

                    st, hdrs, health = _req(f"{base}/healthz")
                    self.assertEqual(st, 200)
                    self.assertTrue(json.loads(health)["ok"])

                    st, hdrs, html = _req(f"{base}/")
                    self.assertEqual(st, 200)
                    self.assertIn("Agent Blackboard", html)
                    csp = hdrs.get("Content-Security-Policy", "")
                    self.assertIn("script-src 'nonce-", csp)
                    self.assertNotIn("'unsafe-inline'", csp)

                    st, _, ov_raw = _req(f"{base}/api/overview")
                    self.assertEqual(st, 200)
                    ov = json.loads(ov_raw)
                    self.assertTrue(ov["signed_mode"])
                    self.assertEqual(ov["stats"]["pending_approvals"], 2)
                    csrf = ov["csrf_token"]

                    st, _, detail_raw = _req(f"{base}/api/threads/demo_launch_checklist")
                    self.assertEqual(st, 200)
                    detail = json.loads(detail_raw)
                    self.assertTrue(detail["chain_verification"]["valid"])
                    self.assertTrue(detail["artifact_diffs"])
                    self.assertEqual(detail["artifact_diffs"][0]["artifact_id"], "launch_checklist")

                    # Missing CSRF header must be rejected with 403.
                    st, _, _ = _req(
                        f"{base}/api/threads/demo_launch_checklist/approve",
                        method="POST",
                        body={"reviewer": "owner", "extra_turns": 2},
                    )
                    self.assertEqual(st, 403)

                    # Approve with valid CSRF succeeds.
                    st, _, app_raw = _req(
                        f"{base}/api/threads/demo_launch_checklist/approve",
                        method="POST",
                        body={"reviewer": "owner", "extra_turns": 4, "note": "Ship it", "next_actor": "builder"},
                        headers={"X-CSRF-Token": csrf},
                    )
                    self.assertEqual(st, 200)
                    app_data = json.loads(app_raw)
                    self.assertEqual(app_data["thread_view"]["thread"]["status"], "open")

                    # Reject second paused thread.
                    st, _, rej_raw = _req(
                        f"{base}/api/threads/demo_breaker_paused/reject",
                        method="POST",
                        body={"reviewer": "owner", "note": "Too noisy"},
                        headers={"X-CSRF-Token": csrf},
                    )
                    self.assertEqual(st, 200)
                    self.assertEqual(json.loads(rej_raw)["thread_view"]["thread"]["status"], "rejected")

                    # Download audit bundle JSON.
                    st, bhdrs, bundle_raw = _req(f"{base}/api/threads/demo_launch_checklist/audit-bundle")
                    self.assertEqual(st, 200)
                    self.assertIn("attachment;", bhdrs.get("Content-Disposition", ""))
                    bundle = json.loads(bundle_raw)
                    self.assertIn("bundle_hmac_sha256", bundle)

                    # Tamper directly in SQLite and verify live endpoint reports invalid.
                    conn = sqlite3.connect(db)
                    try:
                        conn.execute(
                            "UPDATE messages SET body = 'Tampered body!' WHERE thread_id = 'demo_launch_checklist' AND turn_number = 1"
                        )
                        conn.commit()
                    finally:
                        conn.close()

                    st, _, ver_raw = _req(
                        f"{base}/api/threads/demo_launch_checklist/verify",
                        method="POST",
                        body={},
                        headers={"X-CSRF-Token": csrf},
                    )
                    self.assertEqual(st, 200)
                    ver = json.loads(ver_raw)
                    self.assertFalse(ver["valid"])
                finally:
                    server.shutdown()
                    thread.join(timeout=3)

    def test_admin_token_guards_api_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "auth_ui.db"
            with Blackboard(db) as board:
                seed_demo_board(board)
                server = WebApprovalServer(board, host="127.0.0.1", port=0, admin_token="secret-admin")
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    st, _, _ = _req(f"{server.url}/api/overview")
                    self.assertEqual(st, 401)
                    st, _, _ = _req(f"{server.url}/api/threads/demo_launch_checklist/audit-bundle")
                    self.assertEqual(st, 401)
                    st, _, _ = _req(
                        f"{server.url}/api/overview",
                        headers={"Authorization": "Bearer secret-admin"},
                    )
                    self.assertEqual(st, 200)
                    st, _, raw = _req(
                        f"{server.url}/api/threads/demo_launch_checklist/audit-bundle",
                        headers={"Authorization": "Bearer secret-admin"},
                    )
                    self.assertEqual(st, 200)
                    self.assertIn("bundle_sha256", json.loads(raw))
                finally:
                    server.shutdown()
                    thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
