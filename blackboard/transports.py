"""Pluggable transports and minimal AgentAdapter interface.

Transports included in stdlib:
- HTTPMCPServer: JSON-RPC 2.0 over HTTP POST /mcp with optional Bearer token.
- FileSyncTransport: append-only scrubbed JSONL envelope export and
  hash-verified reading for local shared folders or Drive-synced folders.
- AgentAdapter: small base class for wiring a Python worker directly to a
  local Blackboard instance. (For technical isolation from approve_thread,
  connect untrusted agents over MCP instead of passing Blackboard directly.)
"""

from __future__ import annotations

import hmac
import json
from abc import ABC, abstractmethod
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .mcp_server import handle_mcp_request
from .models import SCHEMA_VERSION, ValidationError
from .store import Blackboard, _canonical_json, _sha256_text

MAX_HTTP_BODY_BYTES = 1_048_576  # 1 MiB


class AgentAdapter(ABC):
    """Minimal contract for connecting a Python agent worker to a local board."""

    @property
    @abstractmethod
    def agent_id(self) -> str:
        """Stable handle used in next_actor, author, and heartbeat calls."""

    @abstractmethod
    def on_wake(self, board: Blackboard, event: dict[str, Any]) -> dict[str, Any] | None:
        """Handle one wake event and return an optional result payload."""

    def run_once(self, board: Blackboard) -> list[dict[str, Any]]:
        """Check pending wake events via heartbeat and handle each independently."""
        hb = board.heartbeat(self.agent_id)
        results: list[dict[str, Any]] = []
        for event in hb["pending_events"]:
            try:
                outcome = self.on_wake(board, event)
                board.ack_outbox(event["event_id"])
                results.append({"event_id": event["event_id"], "status": "ok", "outcome": outcome})
            except Exception as exc:
                board.fail_outbox(event["event_id"], str(exc), dead_letter=False)
                results.append({"event_id": event["event_id"], "status": "error", "error": str(exc)})
        return results


class HTTPMCPServer:
    """Thin stdlib HTTP transport wrapping the same MCP JSON-RPC handler."""

    def __init__(
        self,
        board: Blackboard,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        auth_token: str | None = None,
        max_body_bytes: int = MAX_HTTP_BODY_BYTES,
    ) -> None:
        self.board = board
        self.auth_token = auth_token
        self.max_body_bytes = max_body_bytes
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def _send_json(self, status: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body, ensure_ascii=True).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _authorized(self) -> bool:
                if not outer.auth_token:
                    return True
                header = self.headers.get("Authorization", "")
                expected = f"Bearer {outer.auth_token}"
                return hmac.compare_digest(header, expected)

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/healthz":
                    self._send_json(200, {"ok": True, "schema_version": SCHEMA_VERSION})
                    return
                self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None:  # noqa: N802
                if self.path != "/mcp":
                    self._send_json(404, {"error": "Not found"})
                    return
                if not self._authorized():
                    self._send_json(401, {"error": "Unauthorized"})
                    return
                if not outer.auth_token and self.headers.get("Origin"):
                    self._send_json(403, {"error": "Cross-origin browser requests require auth_token."})
                    return
                content_type = self.headers.get("Content-Type", "")
                if not content_type.lower().split(";", 1)[0].strip() == "application/json":
                    self._send_json(415, {"error": "Content-Type must be application/json."})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json(400, {"error": "Invalid Content-Length"})
                    return
                if length < 0:
                    self._send_json(400, {"error": "Invalid Content-Length"})
                    return
                if length > outer.max_body_bytes:
                    self._send_json(413, {"error": f"Request body exceeds {outer.max_body_bytes} bytes."})
                    return
                raw = self.rfile.read(length)
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._send_json(
                        400,
                        {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}},
                    )
                    return
                response = handle_mcp_request(outer.board, parsed)
                if response is None:
                    self.send_response(204)
                    self.end_headers()
                    return
                self._send_json(200, response)

        self._httpd = ThreadingHTTPServer((host, port), Handler)
        self.host, self.port = self._httpd.server_address[:2]

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/mcp"

    def serve_forever(self) -> None:
        self._httpd.serve_forever()

    def shutdown(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


class FileSyncTransport:
    """Append-only scrubbed JSONL envelope export and hash-verified reader."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def export_thread(self, board: Blackboard, thread_id: str) -> dict[str, Any]:
        """Append a schema-versioned, scrubbed snapshot envelope to the JSONL file."""
        snapshot = board.read_thread(thread_id)
        if not snapshot["chain_verification"]["valid"]:
            raise ValidationError(f"Refusing to export tampered thread {thread_id}.")
        artifacts: dict[str, dict[str, Any]] = {}
        for msg in snapshot["messages"]:
            if msg["artifact_id"] is not None:
                key = f"{msg['artifact_id']}@{msg['artifact_version']}"
                if key not in artifacts:
                    artifacts[key] = board.read_artifact(msg["artifact_id"], msg["artifact_version"])

        body = {
            "schema_version": SCHEMA_VERSION,
            "thread": snapshot["thread"],
            "messages": snapshot["messages"],
            "verdicts": snapshot["verdicts"],
            "approvals": snapshot["approvals"],
            "artifacts": list(artifacts.values()),
        }
        body_hash = _sha256_text(_canonical_json(body))
        envelope = {**body, "envelope_sha256": body_hash}

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(_canonical_json(envelope) + "\n")
        return envelope

    def read_envelopes(self) -> list[dict[str, Any]]:
        """Read and verify the outer envelope_sha256 of every line in the JSONL file."""
        if not self.path.exists():
            return []
        envelopes: list[dict[str, Any]] = []
        for idx, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValidationError(f"Malformed JSON envelope at line {idx} in {self.path}: {exc.msg}") from exc
            if not isinstance(item, dict):
                raise ValidationError(f"Envelope at line {idx} in {self.path} must be a JSON object.")
            expected = item.get("envelope_sha256")
            body = {k: v for k, v in item.items() if k != "envelope_sha256"}
            actual = _sha256_text(_canonical_json(body))
            if expected != actual:
                raise ValidationError(f"Envelope hash mismatch at line {idx} in {self.path}.")
            envelopes.append(item)
        return envelopes
