"""Wake-up router draining outbox events to pluggable delivery adapters.

Official path in v1: WebhookWakeAdapter (HTTP POST with Idempotency-Key).
Single-router delivery marks each delivered event so re-drains send no
duplicates; if you run multiple concurrent routers, receivers should
deduplicate using the Idempotency-Key header.
SlackMentionWakeAdapter and WhatsAppWakeAdapter are stubs behind the same
interface and are labeled experimental/unofficial.
"""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable

from .store import Blackboard


class WakeAdapter(ABC):
    """Interface for delivering outbox wake events to an agent."""

    official: bool = False
    status_label: str = "experimental"

    @property
    @abstractmethod
    def name(self) -> str:
        """Short adapter name used in logs and dead-letter records."""

    @abstractmethod
    def deliver(self, event: dict[str, Any]) -> None:
        """Deliver one outbox event or raise an exception on failure."""


class WebhookWakeAdapter(WakeAdapter):
    """Official wake adapter: POST scrubbed JSON event with Idempotency-Key."""

    official = True
    status_label = "official"

    def __init__(
        self,
        url: str,
        *,
        timeout: float = 5.0,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.url = url
        self.timeout = timeout
        self.headers = dict(headers or {})

    @property
    def name(self) -> str:
        return "webhook"

    def deliver(self, event: dict[str, Any]) -> None:
        body = json.dumps(
            {
                "event_key": event["event_key"],
                "event_type": event["event_type"],
                "target": event["target"],
                "thread_id": event["thread_id"],
                "payload": event["payload"],
            },
            sort_keys=True,
            ensure_ascii=True,
        ).encode("utf-8")
        req_headers = {
            "Content-Type": "application/json",
            "Idempotency-Key": str(event["event_key"]),
            **self.headers,
        }
        req = urllib.request.Request(self.url, data=body, headers=req_headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            status = getattr(resp, "status", 200)
            if status >= 400:
                raise RuntimeError(f"Webhook returned HTTP {status}")


class SlackMentionWakeAdapter(WakeAdapter):
    """EXPERIMENTAL / UNOFFICIAL STUB for Slack mention wake-ups."""

    official = False
    status_label = "unofficial / experimental stub"

    def __init__(self, channel: str = "", *, dry_run: bool = False) -> None:
        self.channel = channel
        self.dry_run = dry_run
        self.stub_log: list[dict[str, Any]] = []

    @property
    def name(self) -> str:
        return "slack_mention_stub"

    def deliver(self, event: dict[str, Any]) -> None:
        if self.dry_run:
            self.stub_log.append(
                {
                    "adapter": self.name,
                    "official": False,
                    "channel": self.channel,
                    "event_key": event["event_key"],
                    "target": event["target"],
                }
            )
            return
        raise NotImplementedError(
            "SlackMentionWakeAdapter is an unofficial/experimental stub. "
            "Use WebhookWakeAdapter or heartbeat fallback for real delivery."
        )


class WhatsAppWakeAdapter(WakeAdapter):
    """EXPERIMENTAL / UNOFFICIAL STUB for WhatsApp bridge wake-ups."""

    official = False
    status_label = "unofficial / experimental stub"

    def __init__(self, bridge_target: str = "", *, dry_run: bool = False) -> None:
        self.bridge_target = bridge_target
        self.dry_run = dry_run
        self.stub_log: list[dict[str, Any]] = []

    @property
    def name(self) -> str:
        return "whatsapp_stub"

    def deliver(self, event: dict[str, Any]) -> None:
        if self.dry_run:
            self.stub_log.append(
                {
                    "adapter": self.name,
                    "official": False,
                    "bridge_target": self.bridge_target,
                    "event_key": event["event_key"],
                    "target": event["target"],
                }
            )
            return
        raise NotImplementedError(
            "WhatsAppWakeAdapter is an unofficial/experimental stub. "
            "Use WebhookWakeAdapter or heartbeat fallback for real delivery."
        )


class WakeRouter:
    """Drains outbox rows to target adapters with retries and dead-letter file."""

    def __init__(
        self,
        board: Blackboard,
        routes: dict[str, WakeAdapter] | None = None,
        *,
        default_adapter: WakeAdapter | None = None,
        dead_letter_path: str | Path | None = None,
        max_retries: int = 3,
        backoff_base: float = 0.05,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if isinstance(max_retries, bool) or max_retries < 1:
            raise ValueError("max_retries must be >= 1.")
        self.board = board
        self.routes = dict(routes or {})
        self.default_adapter = default_adapter
        self.dead_letter_path = Path(dead_letter_path) if dead_letter_path else None
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.sleep_fn = sleep_fn

    def _write_dead_letter(self, event: dict[str, Any], adapter_name: str, error: str) -> None:
        if self.dead_letter_path is None:
            return
        scrubbed_error, _ = self.board.scrubber.scrub(error)
        record = {
            "event_id": event["event_id"],
            "event_key": event["event_key"],
            "thread_id": event["thread_id"],
            "event_type": event["event_type"],
            "target": event["target"],
            "adapter": adapter_name,
            "error": scrubbed_error,
            "payload": event["payload"],
            "dead_lettered_at": self.board.clock(),
        }
        self.dead_letter_path.parent.mkdir(parents=True, exist_ok=True)
        with self.dead_letter_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True, ensure_ascii=True) + "\n")

    def drain_once(self, *, limit: int = 50) -> dict[str, Any]:
        # Only pull events that actually have a route when default_adapter is None,
        # so unrouted heartbeat events cannot starve routed webhook deliveries.
        if self.default_adapter is None:
            routed_targets = list(self.routes.keys())
            events = self.board.drain_outbox(targets=routed_targets, limit=limit)
            skipped_heartbeat = self.board.count_pending_outbox(exclude_targets=routed_targets)
        else:
            events = self.board.drain_outbox(limit=limit)
            skipped_heartbeat = 0

        delivered = 0
        dead_lettered = 0
        results: list[dict[str, Any]] = []

        for event in events:
            adapter = self.routes.get(event["target"]) or self.default_adapter
            assert adapter is not None

            last_error = ""
            sent = False
            attempts_made = 0
            for attempt in range(1, self.max_retries + 1):
                attempts_made = attempt
                try:
                    adapter.deliver(event)
                    sent = True
                    break
                except (
                    urllib.error.URLError,
                    http.client.HTTPException,
                    RuntimeError,
                    OSError,
                    NotImplementedError,
                ) as exc:
                    last_error = str(exc)
                    if isinstance(exc, NotImplementedError):
                        break
                    if attempt < self.max_retries:
                        self.sleep_fn(self.backoff_base * (2 ** (attempt - 1)))

            if sent:
                self.board.ack_outbox(event["event_id"], attempts=attempts_made)
                delivered += 1
                results.append(
                    {
                        "event_key": event["event_key"],
                        "target": event["target"],
                        "adapter": adapter.name,
                        "status": "delivered",
                        "attempts": attempts_made,
                    }
                )
            else:
                self.board.fail_outbox(
                    event["event_id"], last_error, dead_letter=True, attempts=attempts_made
                )
                self._write_dead_letter(event, adapter.name, last_error)
                dead_lettered += 1
                results.append(
                    {
                        "event_key": event["event_key"],
                        "target": event["target"],
                        "adapter": adapter.name,
                        "status": "dead_letter",
                        "attempts": attempts_made,
                        "error": last_error,
                    }
                )

        return {
            "delivered": delivered,
            "dead_lettered": dead_lettered,
            "skipped_heartbeat": skipped_heartbeat,
            "results": results,
        }
