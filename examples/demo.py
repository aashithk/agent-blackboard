"""Reproducible two-way demo: pika <-> ag with hashes, breakers, judge, and scrubber.

Run from a fresh clone (Python 3.11+ stdlib only, no live accounts or API keys):
    python3 examples/demo.py

In this demo, `pika` and `ag` are sample agent handles. `judge` is a
deterministic rule checker (word count and required phrases), not an LLM.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from blackboard import (
    Blackboard,
    SCHEMA_VERSION,
    USER_REVIEW,
    evaluate_deliverable_rules,
)
from blackboard.inbox import ApprovalInbox
from blackboard.router import WakeRouter, WebhookWakeAdapter


def _build_fake_secrets() -> dict[str, str]:
    """Assemble fake contact and token strings at runtime for scrubber checks."""
    return {
        "email": "ops-test" + "@" + "example.invalid",
        "phone": "+1-555-019-9999",
        "api_key": "sk-proj-" + "FAKE" + "0" * 28,
    }


class _StdioMCPClient:
    def __init__(self, db_path: Path) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "blackboard.mcp_server", "--db", str(db_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=str(REPO_ROOT),
        )
        self._id = 1
        self.timings_ms: list[float] = []
        self.request("initialize", {"clientInfo": {"name": "demo-client"}})
        self.notify("notifications/initialized")

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params or {}}) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin and self.proc.stdout
        req_id = self._id
        self._id += 1
        start = time.perf_counter()
        self.proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}) + "\n"
        )
        self.proc.stdin.flush()
        raw = self.proc.stdout.readline()
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        if not raw:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"MCP subprocess closed unexpectedly: {err}")
        if method == "tools/call":
            self.timings_ms.append(elapsed_ms)
        return json.loads(raw)

    def call_ok(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        resp = self.request("tools/call", {"name": tool, "arguments": args})
        result = resp["result"]
        if result.get("isError"):
            raise RuntimeError(f"Unexpected MCP error from {tool}: {result['structuredContent']}")
        return result["structuredContent"]

    def call_expect_error(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        resp = self.request("tools/call", {"name": tool, "arguments": args})
        result = resp["result"]
        if not result.get("isError"):
            raise AssertionError(f"Expected MCP error from {tool}, but it succeeded.")
        return result["structuredContent"]

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=5)
        if self.proc.stdout:
            self.proc.stdout.close()
        if self.proc.stderr:
            self.proc.stderr.close()


class _LocalWebhookSink:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.keys: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                outer.keys.append(self.headers.get("Idempotency-Key", ""))
                outer.events.append(payload)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host, self.port = self.httpd.server_address[:2]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/wake"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, math.ceil((pct / 100.0) * len(ordered)) - 1)
    return round(ordered[idx], 2)


def run_demo() -> dict[str, Any]:
    wall_start = time.perf_counter()
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}"
    fake_secrets = _build_fake_secrets()
    blocked_events: list[str] = []

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "demo_board.db"
        dlq_path = Path(tmp) / "dead_letter.jsonl"
        sink = _LocalWebhookSink()
        client = _StdioMCPClient(db_path)

        try:
            with Blackboard(db_path) as board:
                inbox = ApprovalInbox(board)
                router = WakeRouter(
                    board,
                    default_adapter=WebhookWakeAdapter(sink.url),
                    dead_letter_path=dlq_path,
                    sleep_fn=lambda _: None,
                )

                # --- Scenario A (Forward, 8 turns: pika -> ag -> judge -> owner -> ag) ---
                t_fwd = client.call_ok(
                    "create_thread",
                    {
                        "thread_id": "demo_forward",
                        "title": "Forward handoff: draft launch checklist",
                        "max_turns": 10,
                        "budget_usd": 0.25,
                        "requires_judge_pass": True,
                    },
                )
                fwd_id = t_fwd["thread_id"]

                brief_v1_raw = (
                    "Draft a plain-English launch checklist for a small static site. "
                    f"Synthetic secret test (must redact): {fake_secrets['email']}, "
                    f"{fake_secrets['phone']}, {fake_secrets['api_key']}."
                )
                brief_v1 = client.call_ok(
                    "update_artifact",
                    {"artifact_id": "launch_brief", "author": "pika", "content": brief_v1_raw, "thread_id": fwd_id},
                )
                redacted_count = int(brief_v1["redaction_count"])
                task_fwd = client.call_ok(
                    "create_task",
                    {"task_id": "task_forward", "title": "Write launch checklist", "thread_id": fwd_id},
                )
                client.call_ok(
                    "post_message",
                    {
                        "thread_id": fwd_id,
                        "author": "pika",
                        "body": "Brief v1 posted with budget $0.25 and human review gate. Please claim the task.",
                        "next_actor": "ag",
                        "artifact_id": brief_v1["artifact_id"],
                        "artifact_version": brief_v1["version"],
                        "cost_usd": 0.02,
                    },
                )

                ag_claim = client.call_ok("claim_task", {"task_id": task_fwd["task_id"], "agent": "ag", "lease_seconds": 300})
                err_double = client.call_expect_error(
                    "claim_task", {"task_id": task_fwd["task_id"], "agent": "rogue_worker", "lease_seconds": 300}
                )
                blocked_events.append(f"Double-claim blocked: {err_double['error']}")

                client.call_ok(
                    "post_message",
                    {
                        "thread_id": fwd_id,
                        "author": "ag",
                        "body": "Should the checklist require backup verification and a rollback step before publish?",
                        "next_actor": "pika",
                        "action_type": "question",
                        "lease_token": ag_claim["lease_token"],
                        "cost_usd": 0.01,
                    },
                )

                brief_v2 = client.call_ok(
                    "update_artifact",
                    {
                        "artifact_id": "launch_brief",
                        "author": "pika",
                        "content": (
                            "Draft a plain-English launch checklist for a small static site. "
                            "Include: backup check, rollback steps, mobile test, and owner sign-off."
                        ),
                        "thread_id": fwd_id,
                    },
                )
                client.call_ok(
                    "post_message",
                    {
                        "thread_id": fwd_id,
                        "author": "pika",
                        "body": "Yes. Updated brief to v2 with backup check, rollback steps, and mobile test.",
                        "next_actor": "ag",
                        "action_type": "answer",
                        "artifact_id": brief_v2["artifact_id"],
                        "artifact_version": brief_v2["version"],
                        "cost_usd": 0.02,
                    },
                )

                deliv_v1 = client.call_ok(
                    "update_artifact",
                    {
                        "artifact_id": "launch_checklist",
                        "author": "ag",
                        "content": "Quick draft: push the site live when ready.",
                        "thread_id": fwd_id,
                    },
                )
                err_skip = client.call_expect_error(
                    "post_message",
                    {
                        "thread_id": fwd_id,
                        "author": "ag",
                        "body": "Skipping judge straight to owner.",
                        "next_actor": USER_REVIEW,
                        "action_type": "deliverable",
                        "artifact_id": deliv_v1["artifact_id"],
                        "artifact_version": deliv_v1["version"],
                    },
                )
                blocked_events.append(f"Judge-skip blocked: {err_skip['error']}")

                client.call_ok(
                    "post_message",
                    {
                        "thread_id": fwd_id,
                        "author": "ag",
                        "body": "Draft deliverable v1 ready for rule-checker review.",
                        "next_actor": "judge",
                        "artifact_id": deliv_v1["artifact_id"],
                        "artifact_version": deliv_v1["version"],
                        "cost_usd": 0.03,
                    },
                )

                passed_1, score_1, reasons_1 = evaluate_deliverable_rules(
                    deliv_v1["content"],
                    required_phrases=["backup check", "rollback steps", "mobile test", "owner sign-off"],
                    min_words=18,
                )
                client.call_ok(
                    "record_verdict",
                    {
                        "thread_id": fwd_id,
                        "judge_id": "judge",
                        "passed": passed_1,
                        "score": score_1,
                        "reasons": reasons_1,
                        "artifact_id": deliv_v1["artifact_id"],
                        "artifact_version": deliv_v1["version"],
                    },
                )
                client.call_ok(
                    "post_message",
                    {
                        "thread_id": fwd_id,
                        "author": "judge",
                        "body": f"FAIL ({score_1}/10): missing required checks. Revise and resubmit.",
                        "next_actor": "ag",
                        "artifact_id": deliv_v1["artifact_id"],
                        "artifact_version": deliv_v1["version"],
                        "cost_usd": 0.02,
                    },
                )

                deliv_v2 = client.call_ok(
                    "update_artifact",
                    {
                        "artifact_id": "launch_checklist",
                        "author": "ag",
                        "content": (
                            "Launch checklist v2: run a backup check before upload, verify the mobile test on a small "
                            "screen, keep rollback steps written down so the previous build restores in two minutes, "
                            "and wait for owner sign-off before flipping the live link."
                        ),
                        "thread_id": fwd_id,
                    },
                )
                client.call_ok(
                    "post_message",
                    {
                        "thread_id": fwd_id,
                        "author": "ag",
                        "body": "Revised deliverable v2 addresses every judge finding.",
                        "next_actor": "judge",
                        "artifact_id": deliv_v2["artifact_id"],
                        "artifact_version": deliv_v2["version"],
                        "cost_usd": 0.03,
                    },
                )

                passed_2, score_2, reasons_2 = evaluate_deliverable_rules(
                    deliv_v2["content"],
                    required_phrases=["backup check", "rollback steps", "mobile test", "owner sign-off"],
                    min_words=18,
                )
                verdict_2 = client.call_ok(
                    "record_verdict",
                    {
                        "thread_id": fwd_id,
                        "judge_id": "judge",
                        "passed": passed_2,
                        "score": score_2,
                        "reasons": reasons_2,
                        "artifact_id": deliv_v2["artifact_id"],
                        "artifact_version": deliv_v2["version"],
                    },
                )
                paused_fwd = client.call_ok(
                    "post_message",
                    {
                        "thread_id": fwd_id,
                        "author": "judge",
                        "body": f"PASS ({score_2}/10): pausing at USER_REVIEW for owner approval.",
                        "next_actor": USER_REVIEW,
                        "action_type": "deliverable",
                        "artifact_id": deliv_v2["artifact_id"],
                        "artifact_version": deliv_v2["version"],
                        "judge_verdict_id": verdict_2["verdict_id"],
                        "cost_usd": 0.02,
                    },
                )
                assert paused_fwd["status_after"] == "needs_approval"

                err_paused = client.call_expect_error(
                    "post_message",
                    {"thread_id": fwd_id, "author": "ag", "body": "Trying to keep going", "next_actor": "pika"},
                )
                blocked_events.append(f"Post while paused blocked: {err_paused['error']}")
                err_self_approve = client.call_expect_error(
                    "approve_thread", {"thread_id": fwd_id, "reviewer": "ag"}
                )
                blocked_events.append(f"Agent MCP self-approval blocked: {err_self_approve['error']}")

                # Verify CLI inbox lists the paused thread before human approval.
                cli_proc = subprocess.run(
                    [sys.executable, "-m", "blackboard", "inbox", "list", "--db", str(db_path)],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=True,
                )
                cli_pending = json.loads(cli_proc.stdout)["pending"]
                assert any(item["thread_id"] == fwd_id and item["chain_valid"] for item in cli_pending)

                inbox.approve(
                    fwd_id,
                    reviewer="owner",
                    note="Looks complete. Finalize and hand back.",
                    extra_turns=2,
                    next_actor="ag",
                )

                client.call_ok(
                    "complete_task",
                    {
                        "task_id": task_fwd["task_id"],
                        "agent": "ag",
                        "lease_token": ag_claim["lease_token"],
                        "result_artifact_id": deliv_v2["artifact_id"],
                        "result_artifact_version": deliv_v2["version"],
                    },
                )
                client.call_ok(
                    "post_message",
                    {
                        "thread_id": fwd_id,
                        "author": "ag",
                        "body": "Task completed. Final checklist v2 ready for owner publish confirmation.",
                        "next_actor": USER_REVIEW,
                        "action_type": "publish",
                        "artifact_id": deliv_v2["artifact_id"],
                        "artifact_version": deliv_v2["version"],
                        "judge_verdict_id": verdict_2["verdict_id"],
                        "cost_usd": 0.01,
                    },
                )

                # --- Scenario B (Reverse, 6 turns: ag -> pika -> ag -> owner -> pika) ---
                t_rev = client.call_ok(
                    "create_thread",
                    {
                        "thread_id": "demo_reverse",
                        "title": "Reverse handoff: verify docs and examples",
                        "max_turns": 8,
                        "budget_usd": 0.20,
                        "requires_judge_pass": True,
                    },
                )
                rev_id = t_rev["thread_id"]
                spec_v1 = client.call_ok(
                    "update_artifact",
                    {
                        "artifact_id": "qa_spec",
                        "author": "ag",
                        "content": "Check README run commands and confirm cost notes are listed.",
                        "thread_id": rev_id,
                    },
                )
                task_rev = client.call_ok(
                    "create_task",
                    {"task_id": "task_reverse", "title": "Run fresh-clone QA check", "thread_id": rev_id},
                )
                client.call_ok(
                    "post_message",
                    {
                        "thread_id": rev_id,
                        "author": "ag",
                        "body": "QA spec v1 posted. Please claim and verify from a clean checkout.",
                        "next_actor": "pika",
                        "artifact_id": spec_v1["artifact_id"],
                        "artifact_version": spec_v1["version"],
                        "cost_usd": 0.01,
                    },
                )
                pika_claim = client.call_ok(
                    "claim_task", {"task_id": task_rev["task_id"], "agent": "pika", "lease_seconds": 300}
                )
                client.call_ok(
                    "post_message",
                    {
                        "thread_id": rev_id,
                        "author": "pika",
                        "body": "Should I also verify the unofficial wake-path labels in the report?",
                        "next_actor": "ag",
                        "action_type": "question",
                        "lease_token": pika_claim["lease_token"],
                        "cost_usd": 0.01,
                    },
                )
                spec_v2 = client.call_ok(
                    "update_artifact",
                    {
                        "artifact_id": "qa_spec",
                        "author": "ag",
                        "content": "Check README commands, cost notes, and unofficial wake-path labels.",
                        "thread_id": rev_id,
                    },
                )
                client.call_ok(
                    "post_message",
                    {
                        "thread_id": rev_id,
                        "author": "ag",
                        "body": "Yes. Updated QA spec to v2.",
                        "next_actor": "pika",
                        "action_type": "answer",
                        "artifact_id": spec_v2["artifact_id"],
                        "artifact_version": spec_v2["version"],
                        "cost_usd": 0.01,
                    },
                )
                qa_report = client.call_ok(
                    "update_artifact",
                    {
                        "artifact_id": "qa_report",
                        "author": "pika",
                        "content": (
                            "Verified README commands, hosting cost note, BYO model keys note, and confirmed "
                            "Slack and WhatsApp stubs are labeled unofficial and experimental."
                        ),
                        "thread_id": rev_id,
                    },
                )
                client.call_ok(
                    "post_message",
                    {
                        "thread_id": rev_id,
                        "author": "pika",
                        "body": "QA report v1 delivered. Please review as independent verifier.",
                        "next_actor": "ag",
                        "artifact_id": qa_report["artifact_id"],
                        "artifact_version": qa_report["version"],
                        "cost_usd": 0.02,
                    },
                )
                rev_passed, rev_score, rev_reasons = evaluate_deliverable_rules(
                    qa_report["content"],
                    required_phrases=["README commands", "cost note", "unofficial"],
                    min_words=15,
                )
                rev_verdict = client.call_ok(
                    "record_verdict",
                    {
                        "thread_id": rev_id,
                        "judge_id": "ag",
                        "passed": rev_passed,
                        "score": rev_score,
                        "reasons": rev_reasons,
                        "artifact_id": qa_report["artifact_id"],
                        "artifact_version": qa_report["version"],
                    },
                )
                client.call_ok(
                    "post_message",
                    {
                        "thread_id": rev_id,
                        "author": "ag",
                        "body": f"Independent check PASS ({rev_score}/10). Pausing for owner approval.",
                        "next_actor": USER_REVIEW,
                        "action_type": "deliverable",
                        "artifact_id": qa_report["artifact_id"],
                        "artifact_version": qa_report["version"],
                        "judge_verdict_id": rev_verdict["verdict_id"],
                        "cost_usd": 0.01,
                    },
                )
                inbox.approve(
                    rev_id,
                    reviewer="owner",
                    note="QA report looks accurate. Finalize.",
                    extra_turns=2,
                    next_actor="pika",
                )
                client.call_ok(
                    "complete_task",
                    {
                        "task_id": task_rev["task_id"],
                        "agent": "pika",
                        "lease_token": pika_claim["lease_token"],
                        "result_artifact_id": qa_report["artifact_id"],
                        "result_artifact_version": qa_report["version"],
                    },
                )
                client.call_ok(
                    "post_message",
                    {
                        "thread_id": rev_id,
                        "author": "pika",
                        "body": "QA task completed. Final report paused for owner publish confirmation.",
                        "next_actor": USER_REVIEW,
                        "action_type": "publish",
                        "artifact_id": qa_report["artifact_id"],
                        "artifact_version": qa_report["version"],
                        "judge_verdict_id": rev_verdict["verdict_id"],
                        "cost_usd": 0.01,
                    },
                )

                # --- Scenario C (Loop breaker firing at max_turns=3) ---
                t_loop = client.call_ok(
                    "create_thread",
                    {
                        "thread_id": "demo_loop_breaker",
                        "title": "Loop breaker test (max_turns=3)",
                        "max_turns": 3,
                        "budget_usd": 0.10,
                    },
                )
                loop_id = t_loop["thread_id"]
                client.call_ok("post_message", {"thread_id": loop_id, "author": "agent_a", "body": "Ping 1", "next_actor": "agent_b"})
                client.call_ok("post_message", {"thread_id": loop_id, "author": "agent_b", "body": "Thanks, ping 2", "next_actor": "agent_a"})
                m_trip = client.call_ok("post_message", {"thread_id": loop_id, "author": "agent_a", "body": "Ping 3 trips breaker", "next_actor": "agent_b"})
                assert m_trip["status_after"] == "needs_approval"
                assert m_trip["approval_reason"] == "max_turns_reached"
                err_loop = client.call_expect_error(
                    "post_message",
                    {"thread_id": loop_id, "author": "agent_b", "body": "Blocked ping 4", "next_actor": "agent_a"},
                )
                blocked_events.append(f"Loop turn 4 blocked: {err_loop['error']}")

                # --- Scenario D (Budget breaker firing at budget_usd=0.05) ---
                t_budget = client.call_ok(
                    "create_thread",
                    {
                        "thread_id": "demo_budget_breaker",
                        "title": "Budget breaker test ($0.05 cap)",
                        "max_turns": 6,
                        "budget_usd": 0.05,
                    },
                )
                budget_id = t_budget["thread_id"]
                m_budget = client.call_ok(
                    "post_message",
                    {
                        "thread_id": budget_id,
                        "author": "agent_a",
                        "body": "Expensive tool call ($0.06 > $0.05 cap).",
                        "next_actor": "agent_b",
                        "cost_usd": 0.06,
                    },
                )
                assert m_budget["status_after"] == "needs_approval"
                assert m_budget["approval_reason"] == "budget_exceeded"
                err_budget = client.call_expect_error(
                    "post_message",
                    {"thread_id": budget_id, "author": "agent_b", "body": "Blocked after budget trip", "next_actor": "agent_a"},
                )
                blocked_events.append(f"Over-budget turn blocked: {err_budget['error']}")

                # Drain all wake events via WebhookWakeAdapter; verify zero duplicates on second drain.
                total_outbox = len(board.get_outbox_events())
                drain_1 = router.drain_once(limit=100)
                drain_2 = router.drain_once(limit=100)
                duplicate_events = len(sink.events) - len(set(sink.keys))
                assert drain_1["delivered"] == total_outbox
                assert drain_2["delivered"] == 0
                assert duplicate_events == 0

                # Flush WAL and inspect raw SQLite file bytes for secret leaks.
                board.wal_checkpoint()
                raw_db = db_path.read_bytes()
                leaks = [label for label, value in fake_secrets.items() if value.encode("utf-8") in raw_db]
                assert not leaks, f"Scrubber leak detected in raw DB bytes: {leaks}"

                threads_data = {}
                for tid in (fwd_id, rev_id, loop_id, budget_id):
                    threads_data[tid] = board.read_thread(tid)
                all_chains_valid = all(data["chain_verification"]["valid"] for data in threads_data.values())
                assert all_chains_valid

                artifacts_data = {
                    "launch_brief_v1": board.read_artifact("launch_brief", 1),
                    "launch_brief_v2": board.read_artifact("launch_brief", 2),
                    "launch_checklist_v1": board.read_artifact("launch_checklist", 1),
                    "launch_checklist_v2": board.read_artifact("launch_checklist", 2),
                    "qa_spec_v1": board.read_artifact("qa_spec", 1),
                    "qa_spec_v2": board.read_artifact("qa_spec", 2),
                    "qa_report_v1": board.read_artifact("qa_report", 1),
                }
        finally:
            client.close()
            sink.close()

    wall_s = round(time.perf_counter() - wall_start, 3)
    p50_ms = _percentile(client.timings_ms, 50)
    p95_ms = _percentile(client.timings_ms, 95)
    total_turns = sum(len(data["messages"]) for data in threads_data.values())
    bi_turns = len(threads_data["demo_forward"]["messages"]) + len(threads_data["demo_reverse"]["messages"])

    return {
        "schema_version": SCHEMA_VERSION,
        "python_version": py_ver,
        "summary": {
            "forward_turns": len(threads_data["demo_forward"]["messages"]),
            "reverse_turns": len(threads_data["demo_reverse"]["messages"]),
            "bidirectional_turns": bi_turns,
            "loop_breaker_turns": len(threads_data["demo_loop_breaker"]["messages"]),
            "budget_breaker_turns": len(threads_data["demo_budget_breaker"]["messages"]),
            "total_turns": total_turns,
            "cli_inbox_pending_verified": len(cli_pending),
            "webhook_events_delivered": len(sink.events),
            "duplicate_webhook_events": duplicate_events,
            "scrubber_redacted_fields": redacted_count,
            "raw_db_secret_leaks": len(leaks),
            "all_hash_chains_valid": all_chains_valid,
            "mcp_tool_calls_timed": len(client.timings_ms),
            "p50_local_handoff_ms": p50_ms,
            "p95_local_handoff_ms": p95_ms,
            "wall_runtime_seconds": wall_s,
            "estimated_cost_note": (
                "Local SQLite demo cost: $0.00 (no model API calls). "
                "Single-node hosted board estimate: ~$5 to $10/mo on a tiny VM or container; "
                "model calls stay on each user's own keys."
            ),
        },
        "blocked_events": blocked_events,
        "threads": threads_data,
        "artifacts": artifacts_data,
    }


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    py_ver = report.get("python_version", "3.11+")
    lines = [
        "# Two-Way Demo Transcript (pika <-> ag)",
        "",
        f"Reproducible demo flow (live timings and lease tokens vary per run) built by `python3 examples/demo.py` on Python {py_ver} stdlib only. It runs a real MCP stdio subprocess, a local `127.0.0.1` webhook receiver, a CLI inbox check, and direct `ApprovalInbox` approvals. No live accounts, real personal data, or real tokens are used.",
        "",
        "Sample handles in this run: `pika` and `ag` are dummy agent names, `owner` is the human reviewer, and `judge` is a deterministic word-count and keyword rule checker (not an LLM).",
        "",
        "## Metrics",
        "",
        f"- **Forward turns (`pika -> ag -> judge -> owner -> ag`):** {s['forward_turns']}",
        f"- **Reverse turns (`ag -> pika -> ag -> owner -> pika`):** {s['reverse_turns']}",
        f"- **Loop-breaker thread turns (`max_turns=3`):** {s['loop_breaker_turns']}",
        f"- **Budget-breaker thread turns (`budget_usd=0.05`):** {s['budget_breaker_turns']}",
        f"- **Webhook wake events delivered:** {s['webhook_events_delivered']} ({s['duplicate_webhook_events']} duplicates on re-drain)",
        f"- **Scrubber check:** {s['scrubber_redacted_fields']} synthetic secrets redacted; **{s['raw_db_secret_leaks']}** leaks found in raw SQLite bytes",
        f"- **Hash-chain verification:** {'PASS (all 4 threads, including verdicts and approvals)' if s['all_hash_chains_valid'] else 'FAIL'}",
        f"- **Local MCP handoff latency:** p50 `{s['p50_local_handoff_ms']} ms`, p95 `{s['p95_local_handoff_ms']} ms` (target `< 1000 ms`, {s['mcp_tool_calls_timed']} timed calls)",
        f"- **Total runtime:** `{s['wall_runtime_seconds']} s` (target `< 180 s`)",
        f"- **Cost:** {s['estimated_cost_note']}",
        "",
        "## Blocked unsafe actions",
        "",
    ]
    for item in report["blocked_events"]:
        lines.append(f"- {item}")

    for tid, heading in [
        ("demo_forward", "Scenario A: Forward handoff (`pika -> ag -> judge -> owner -> ag`)"),
        ("demo_reverse", "Scenario B: Reverse handoff (`ag -> pika -> ag -> owner -> pika`)"),
        ("demo_loop_breaker", "Scenario C: Loop breaker (`max_turns=3`)"),
        ("demo_budget_breaker", "Scenario D: Budget breaker (`budget_usd=0.05`)"),
    ]:
        data = report["threads"][tid]
        lines.extend(["", f"## {heading}", ""])
        lines.append("| Turn | Author | Next | Action | Artifact (SHA-256 prefix) | Status after | Message |")
        lines.append("|---|---|---|---|---|---|---|")
        for m in data["messages"]:
            art = "-"
            if m["artifact_id"]:
                art = f"`{m['artifact_id']}` v{m['artifact_version']} (`{m['artifact_sha256'][:10]}`)"
            body = m["body"].replace("|", "\\|")
            lines.append(
                f"| {m['turn_number']} | `{m['author']}` | `{m['next_actor']}` | `{m['action_type']}` | {art} | `{m['status_after']}` | {body} |"
            )

        if data["verdicts"]:
            lines.extend(["", "**Judge verdicts (deterministic rule checker):**"])
            for v in data["verdicts"]:
                label = "PASS" if v["passed"] else "FAIL"
                reasons = "; ".join(r.strip().rstrip(".") for r in v["reasons"]) + "."
                lines.append(
                    f"- `{v['judge_id']}` -> **{label}** ({v['score']}/10) on `{v['artifact_id']}` v{v['artifact_version']} (`{v['artifact_sha256'][:10]}`): {reasons}"
                )

        if data["approvals"]:
            lines.extend(["", "**Human approvals (ApprovalInbox, recorded right before the final turn):**"])
            for a in data["approvals"]:
                lines.append(
                    f"- `{a['reviewer']}` **{a['decision']}** (+{a['extra_turns']} turns, next=`{a['next_actor']}`): {a['note']}"
                )

    lines.extend(
        [
            "",
            "## Scrubber check (brief v1 stored text)",
            "",
            "```text",
            report["artifacts"]["launch_brief_v1"]["content"],
            "```",
            "",
            "## Replay check",
            "",
            "```bash",
            "python3 examples/replay.py examples/demo_transcript.json",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the reproducible Agent Blackboard two-way demo.")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "examples"), help="Directory for transcript outputs.")
    parser.add_argument("--no-write", action="store_true", help="Run demo and print JSON summary without writing files.")
    args = parser.parse_args(argv)

    report = run_demo()
    if not args.no_write:
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "demo_transcript.json").write_text(
            json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
            encoding="utf-8",
        )
        (out_dir / "demo_transcript.md").write_text(render_markdown(report), encoding="utf-8")

    print(json.dumps(report["summary"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
