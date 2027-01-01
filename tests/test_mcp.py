"""Integration and adversarial tests for MCP stdio, HTTP MCP, and FileSync."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from blackboard import Blackboard
from blackboard.transports import FileSyncTransport, HTTPMCPServer


class StdioMCPClient:
    def __init__(self, db_path: Path) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "blackboard.mcp_server", "--db", str(db_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._next_id = 1

    def send_raw(self, line: str) -> dict:
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()
        resp = self.proc.stdout.readline()
        if not resp:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"MCP server closed unexpectedly. stderr={err}")
        return json.loads(resp)

    def notify(self, method: str, params: dict | None = None) -> None:
        assert self.proc.stdin
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict | None = None) -> dict:
        req_id = self._next_id
        self._next_id += 1
        return self.send_raw(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}))

    def call_tool(self, name: str, arguments: dict) -> dict:
        return self.request("tools/call", {"name": name, "arguments": arguments})

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=5)
        if self.proc.stdout:
            self.proc.stdout.close()
        if self.proc.stderr:
            self.proc.stderr.close()


class MCPAndTransportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "mcp.db"

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_stdio_round_trip_and_adversarial_errors_never_crash(self) -> None:
        client = StdioMCPClient(self.db_path)
        try:
            init = client.request("initialize", {"clientInfo": {"name": "test"}})
            self.assertEqual(init["result"]["serverInfo"]["name"], "agent-blackboard")
            client.notify("notifications/initialized")

            tools_resp = client.request("tools/list")
            names = {t["name"] for t in tools_resp["result"]["tools"]}
            expected = {
                "create_thread",
                "post_message",
                "read_thread",
                "update_artifact",
                "read_artifact",
                "create_task",
                "claim_task",
                "complete_task",
                "record_verdict",
                "heartbeat",
            }
            self.assertTrue(expected.issubset(names))
            self.assertNotIn("approve_thread", names)
            self.assertNotIn("reject_thread", names)

            # Malformed JSON and unknown method/tool must return errors without crashing.
            bad_json = client.send_raw("{not json")
            self.assertEqual(bad_json["error"]["code"], -32700)

            bad_method = client.request("does/not_exist")
            self.assertEqual(bad_method["error"]["code"], -32601)

            unknown_tool = client.call_tool("nope_tool", {})
            self.assertTrue(unknown_tool["result"]["isError"])

            # Valid create_thread -> update_artifact -> create_task -> claim -> post -> read -> heartbeat -> complete.
            created = client.call_tool("create_thread", {"title": "MCP flow", "max_turns": 6})
            self.assertFalse(created["result"]["isError"])
            tid = created["result"]["structuredContent"]["thread_id"]

            # Missing next_actor returns isError: true.
            missing_actor = client.call_tool(
                "post_message", {"thread_id": tid, "author": "pika", "body": "Oops"}
            )
            self.assertTrue(missing_actor["result"]["isError"])

            # Calling approve_thread or reject_thread over MCP is blocked.
            self.assertTrue(client.call_tool("approve_thread", {"thread_id": tid, "reviewer": "ag"})["result"]["isError"])
            self.assertTrue(client.call_tool("reject_thread", {"thread_id": tid, "reviewer": "ag"})["result"]["isError"])

            art = client.call_tool("update_artifact", {"artifact_id": "brief", "author": "pika", "content": "Spec v1", "thread_id": tid})
            self.assertEqual(art["result"]["structuredContent"]["version"], 1)

            task = client.call_tool("create_task", {"title": "Review brief", "thread_id": tid})
            task_id = task["result"]["structuredContent"]["task_id"]
            claim = client.call_tool("claim_task", {"task_id": task_id, "agent": "ag", "lease_seconds": 120})
            lease_token = claim["result"]["structuredContent"]["lease_token"]

            posted = client.call_tool(
                "post_message",
                {
                    "thread_id": tid,
                    "author": "pika",
                    "body": "Please review brief v1",
                    "next_actor": "ag",
                    "artifact_id": "brief",
                    "artifact_version": 1,
                },
            )
            self.assertFalse(posted["result"]["isError"])

            hb = client.call_tool("heartbeat", {"agent": "ag"})
            self.assertEqual(hb["result"]["structuredContent"]["waiting_wake_events"], 1)

            done = client.call_tool(
                "complete_task", {"task_id": task_id, "agent": "ag", "lease_token": lease_token}
            )
            self.assertEqual(done["result"]["structuredContent"]["status"], "completed")

            read = client.call_tool("read_thread", {"thread_id": tid})
            self.assertTrue(read["result"]["structuredContent"]["chain_verification"]["valid"])
            self.assertEqual(len(read["result"]["structuredContent"]["messages"]), 1)
        finally:
            client.close()

    def test_http_mcp_auth_and_file_sync_round_trip(self) -> None:
        with Blackboard(self.db_path) as board:
            server = HTTPMCPServer(board, port=0, auth_token="test-shared-local-token")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode("utf-8")
                unauth_req = urllib.request.Request(
                    server.url,
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(unauth_req, timeout=5)
                self.assertEqual(ctx.exception.code, 401)

                auth_req = urllib.request.Request(
                    server.url,
                    data=body,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer test-shared-local-token",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(auth_req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    parsed = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(len(parsed["result"]["tools"]), 10)

                t = board.create_thread("Sync test", max_turns=4)
                a = board.update_artifact("doc", "pika", "Hello synced world", thread_id=t["thread_id"])
                board.post_message(
                    t["thread_id"],
                    "pika",
                    "Sync this",
                    next_actor="ag",
                    artifact_id=a["artifact_id"],
                    artifact_version=a["version"],
                )
                sync_file = Path(self.tmpdir.name) / "sync.jsonl"
                transport = FileSyncTransport(sync_file)
                transport.export_thread(board, t["thread_id"])
                envelopes = transport.read_envelopes()
                self.assertEqual(len(envelopes), 1)
                self.assertEqual(envelopes[0]["schema_version"], "1.0")
                self.assertEqual(envelopes[0]["artifacts"][0]["content"], "Hello synced world")
            finally:
                server.shutdown()
                thread.join(timeout=3)

    def test_custom_adapter_example_runs_clean(self) -> None:
        proc = subprocess.run(
            [sys.executable, "examples/custom_agent_adapter.py"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        self.assertIn("needs_approval", proc.stdout)

    def test_mcp_strict_types_and_http_guards(self) -> None:
        client = StdioMCPClient(self.db_path)
        try:
            client.request("initialize", {"clientInfo": {"name": "strict-test"}})
            client.notify("notifications/initialized")

            # String "false" must NOT coerce to True.
            self.assertTrue(
                client.call_tool("create_thread", {"title": "Bad bool", "requires_judge_pass": "false"})["result"]["isError"]
            )
            self.assertTrue(
                client.call_tool("create_thread", {"title": "Bool max_turns", "max_turns": True})["result"]["isError"]
            )
            self.assertTrue(
                client.call_tool("create_thread", {"title": "Inf budget", "budget_usd": "inf"})["result"]["isError"]
            )
            # Non-dict arguments list must fail cleanly instead of turning into {}.
            bad_args = client.request("tools/call", {"name": "create_thread", "arguments": []})
            self.assertTrue(bad_args["result"]["isError"])

            t = client.call_tool("create_thread", {"title": "Strict thread", "requires_judge_pass": True})
            tid = t["result"]["structuredContent"]["thread_id"]
            client.call_tool("update_artifact", {"artifact_id": "a", "author": "pika", "content": "draft", "thread_id": tid})
            self.assertTrue(
                client.call_tool(
                    "record_verdict",
                    {"thread_id": tid, "judge_id": "judge", "passed": "false", "score": 1.0, "reasons": "fail", "artifact_id": "a"},
                )["result"]["isError"]
            )
            self.assertTrue(
                client.call_tool(
                    "record_verdict",
                    {"thread_id": tid, "judge_id": "judge", "passed": False, "score": "nan", "reasons": "fail", "artifact_id": "a"},
                )["result"]["isError"]
            )
        finally:
            client.close()

        with Blackboard(self.db_path) as board:
            server = HTTPMCPServer(board, port=0, auth_token=None, max_body_bytes=64)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                # Browser Origin header without token -> 403.
                req_origin = urllib.request.Request(
                    server.url,
                    data=b'{"jsonrpc":"2.0","id":1,"method":"ping"}',
                    headers={"Content-Type": "application/json", "Origin": "https://evil.example.invalid"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_origin, timeout=5)
                self.assertEqual(ctx.exception.code, 403)

                # Non-JSON Content-Type -> 415.
                req_ctype = urllib.request.Request(
                    server.url,
                    data=b'{"jsonrpc":"2.0","id":1,"method":"ping"}',
                    headers={"Content-Type": "text/plain"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_ctype, timeout=5)
                self.assertEqual(ctx.exception.code, 415)

                # Oversized body -> 413.
                req_big = urllib.request.Request(
                    server.url,
                    data=b'{"jsonrpc":"2.0","id":1,"method":"ping","pad":"' + b"x" * 100 + b'"}',
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_big, timeout=5)
                self.assertEqual(ctx.exception.code, 413)
            finally:
                server.shutdown()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
