"""Tests for WakeRouter exactly-once webhook delivery, retries, dead-letter, and stubs."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from blackboard import Blackboard
from blackboard.router import (
    SlackMentionWakeAdapter,
    WakeRouter,
    WebhookWakeAdapter,
    WhatsAppWakeAdapter,
)


class _WebhookRecorder:
    def __init__(self, fail_first: int = 0) -> None:
        self.fail_first = fail_first
        self.attempts = 0
        self.received: list[dict] = []
        self.idempotency_keys: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                outer.attempts += 1
                if outer.attempts <= outer.fail_first:
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b"transient failure")
                    return
                outer.idempotency_keys.append(self.headers.get("Idempotency-Key", ""))
                outer.received.append(json.loads(raw.decode("utf-8")))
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


class WakeRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "router.db"
        self.dlq_path = Path(self.tmpdir.name) / "dead_letter.jsonl"
        self.board = Blackboard(self.db_path)

    def tearDown(self) -> None:
        self.board.close()
        self.tmpdir.cleanup()

    def test_exactly_once_webhook_delivery_and_no_duplicates(self) -> None:
        receiver = _WebhookRecorder(fail_first=0)
        try:
            thread = self.board.create_thread("Webhook wake", max_turns=4)
            msg = self.board.post_message(thread["thread_id"], "pika", "Go ahead", next_actor="ag")

            router = WakeRouter(
                self.board,
                routes={"ag": WebhookWakeAdapter(receiver.url)},
                dead_letter_path=self.dlq_path,
                sleep_fn=lambda _: None,
            )
            first = router.drain_once()
            second = router.drain_once()

            self.assertEqual(first["delivered"], 1)
            self.assertEqual(second["delivered"], 0)
            self.assertEqual(len(receiver.received), 1)
            self.assertEqual(receiver.received[0]["target"], "ag")
            self.assertEqual(receiver.idempotency_keys[0], msg["outbox_event"]["event_key"])
            self.assertFalse(self.dlq_path.exists())
        finally:
            receiver.close()

    def test_transient_failures_retry_and_succeed(self) -> None:
        receiver = _WebhookRecorder(fail_first=2)
        try:
            thread = self.board.create_thread("Retry wake", max_turns=4)
            self.board.post_message(thread["thread_id"], "pika", "Retry test", next_actor="ag")

            router = WakeRouter(
                self.board,
                routes={"ag": WebhookWakeAdapter(receiver.url)},
                dead_letter_path=self.dlq_path,
                max_retries=3,
                sleep_fn=lambda _: None,
            )
            summary = router.drain_once()
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["dead_lettered"], 0)
            self.assertEqual(receiver.attempts, 3)
            self.assertFalse(self.dlq_path.exists())
        finally:
            receiver.close()

    def test_permanent_failure_writes_dead_letter_file(self) -> None:
        receiver = _WebhookRecorder(fail_first=10)
        try:
            thread = self.board.create_thread("DLQ test", max_turns=4)
            self.board.post_message(thread["thread_id"], "pika", "Will fail", next_actor="ag")

            router = WakeRouter(
                self.board,
                routes={"ag": WebhookWakeAdapter(receiver.url)},
                dead_letter_path=self.dlq_path,
                max_retries=2,
                sleep_fn=lambda _: None,
            )
            summary = router.drain_once()
            self.assertEqual(summary["delivered"], 0)
            self.assertEqual(summary["dead_lettered"], 1)
            self.assertTrue(self.dlq_path.exists())
            lines = self.dlq_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            rec = json.loads(lines[0])
            self.assertEqual(rec["adapter"], "webhook")
            self.assertIn("500", rec["error"])

            events = self.board.get_outbox_events(thread_id=thread["thread_id"])
            self.assertEqual(events[0]["status"], "dead_letter")
        finally:
            receiver.close()

    def test_unrouted_events_stay_for_heartbeat_and_stubs_are_honestly_labelled(self) -> None:
        thread = self.board.create_thread("Fallback test", max_turns=4)
        self.board.post_message(thread["thread_id"], "pika", "Sleep check", next_actor="sleepy_bot")

        router = WakeRouter(self.board, routes={})
        summary = router.drain_once()
        self.assertEqual(summary["skipped_heartbeat"], 1)
        self.assertEqual(self.board.heartbeat("sleepy_bot")["waiting_wake_events"], 1)

        slack = SlackMentionWakeAdapter("#agents")
        whatsapp = WhatsAppWakeAdapter("ops-group")
        self.assertFalse(slack.official)
        self.assertFalse(whatsapp.official)
        self.assertIn("unofficial", slack.status_label)
        self.assertIn("unofficial", whatsapp.status_label)
        with self.assertRaises(NotImplementedError):
            slack.deliver({"event_key": "k1", "target": "ag"})
        with self.assertRaises(NotImplementedError):
            whatsapp.deliver({"event_key": "k2", "target": "ag"})

        slack_dry = SlackMentionWakeAdapter("#agents", dry_run=True)
        slack_dry.deliver({"event_key": "k3", "target": "ag"})
        self.assertEqual(len(slack_dry.stub_log), 1)

    def test_unrouted_events_never_starve_routed_webhook_and_attempts_are_exact(self) -> None:
        import http.client
        from blackboard.router import WakeAdapter

        class _FlakyDropAdapter(WakeAdapter):
            official = True
            status_label = "official"

            def __init__(self) -> None:
                self.calls = 0

            @property
            def name(self) -> str:
                return "drop_then_ok"

            def deliver(self, event: dict) -> None:
                self.calls += 1
                if self.calls == 1:
                    raise http.client.RemoteDisconnected("connection dropped")

        receiver = _WebhookRecorder(fail_first=2)
        try:
            thread = self.board.create_thread("Starvation check", max_turns=100)
            for i in range(55):
                self.board.post_message(thread["thread_id"], "pika", f"Unrouted {i}", next_actor="sleepy_bot")
            self.board.post_message(thread["thread_id"], "pika", "Routed urgent", next_actor="ag")

            router = WakeRouter(
                self.board,
                routes={"ag": WebhookWakeAdapter(receiver.url)},
                dead_letter_path=self.dlq_path,
                max_retries=3,
                sleep_fn=lambda _: None,
            )
            summary = router.drain_once(limit=50)
            self.assertEqual(summary["delivered"], 1)
            self.assertEqual(summary["skipped_heartbeat"], 55)
            self.assertEqual(len(receiver.received), 1)

            ag_events = [e for e in self.board.get_outbox_events() if e["target"] == "ag"]
            self.assertEqual(ag_events[0]["attempts"], 3)

            t2 = self.board.create_thread("Drop check", max_turns=4)
            self.board.post_message(t2["thread_id"], "pika", "Drop once", next_actor="flaky")
            drop_adapter = _FlakyDropAdapter()
            router2 = WakeRouter(self.board, routes={"flaky": drop_adapter}, sleep_fn=lambda _: None)
            s2 = router2.drain_once()
            self.assertEqual(s2["delivered"], 1)
            self.assertEqual(drop_adapter.calls, 2)
        finally:
            receiver.close()


if __name__ == "__main__":
    unittest.main()
