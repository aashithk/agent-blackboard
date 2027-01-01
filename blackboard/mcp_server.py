"""Newline-delimited JSON-RPC 2.0 MCP server over stdio.

Exposes the 8 core tools from docs/spec.md plus complete_task and
record_verdict. Human approval tools (approve_thread / reject_thread) are
deliberately excluded so agents cannot approve their own work over MCP.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, TextIO

from .models import BlackboardError, SCHEMA_VERSION, ValidationError
from .store import Blackboard

PROTOCOL_VERSION = "2025-06-18"
SERVER_NAME = "agent-blackboard"
SERVER_VERSION = "0.2.0"

FORBIDDEN_MCP_TOOLS = frozenset({"approve_thread", "reject_thread"})

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "create_thread",
        "description": "Open a new guarded thread with turn and budget limits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short human-readable thread title."},
                "max_turns": {"type": "integer", "minimum": 1, "default": 12},
                "budget_usd": {"type": "number", "minimum": 0, "default": 1.0},
                "requires_judge_pass": {"type": "boolean", "default": False},
                "thread_id": {"type": "string"},
            },
            "required": ["title"],
        },
    },
    {
        "name": "post_message",
        "description": "Post a message and wake next_actor (or USER_REVIEW to pause for approval).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_id": {"type": "string"},
                "author": {"type": "string"},
                "body": {"type": "string"},
                "next_actor": {"type": "string", "description": "Agent handle or USER_REVIEW."},
                "action_type": {
                    "type": "string",
                    "default": "handoff",
                    "description": "handoff, question, answer, deliverable, spend, publish, or push_code.",
                },
                "artifact_id": {"type": "string"},
                "artifact_version": {"type": "integer", "minimum": 1},
                "lease_token": {"type": "string"},
                "judge_verdict_id": {"type": "integer"},
                "cost_usd": {"type": "number", "minimum": 0, "default": 0.0},
            },
            "required": ["thread_id", "author", "body", "next_actor"],
        },
    },
    {
        "name": "read_thread",
        "description": "Read a thread with messages, verdicts, approvals, and hash-chain verification.",
        "inputSchema": {
            "type": "object",
            "properties": {"thread_id": {"type": "string"}},
            "required": ["thread_id"],
        },
    },
    {
        "name": "update_artifact",
        "description": "Write a new immutable version of an artifact (scrubbed and SHA-256 hashed).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string"},
                "author": {"type": "string"},
                "content": {"type": "string"},
                "thread_id": {"type": "string"},
            },
            "required": ["artifact_id", "author", "content"],
        },
    },
    {
        "name": "read_artifact",
        "description": "Read the latest or a specific version of an artifact.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string"},
                "version": {"type": "integer", "minimum": 1},
            },
            "required": ["artifact_id"],
        },
    },
    {
        "name": "create_task",
        "description": "Create a claimable work item.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "thread_id": {"type": "string"},
                "task_id": {"type": "string"},
            },
            "required": ["title"],
        },
    },
    {
        "name": "claim_task",
        "description": "Atomically claim a task with an exclusive expiring lease.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "agent": {"type": "string"},
                "lease_seconds": {"type": "integer", "minimum": 1, "default": 300},
            },
            "required": ["task_id", "agent"],
        },
    },
    {
        "name": "complete_task",
        "description": "Mark a claimed task complete using the active claimer and lease token.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "agent": {"type": "string"},
                "lease_token": {"type": "string"},
                "result_artifact_id": {"type": "string"},
                "result_artifact_version": {"type": "integer", "minimum": 1},
            },
            "required": ["task_id", "agent", "lease_token"],
        },
    },
    {
        "name": "record_verdict",
        "description": "Record an independent non-author judge verdict bound to an artifact hash.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_id": {"type": "string"},
                "judge_id": {"type": "string"},
                "passed": {"type": "boolean"},
                "score": {"type": "number", "minimum": 0, "maximum": 10},
                "reasons": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ]
                },
                "artifact_id": {"type": "string"},
                "artifact_version": {"type": "integer", "minimum": 1},
            },
            "required": ["thread_id", "judge_id", "passed", "score", "reasons"],
        },
    },
    {
        "name": "heartbeat",
        "description": "Record agent liveness and return waiting wake-event count and expiring leases.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent": {"type": "string"},
                "expiring_within_seconds": {"type": "integer", "minimum": 1, "default": 60},
            },
            "required": ["agent"],
        },
    },
]


def _require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValidationError(f"{field} must be a JSON boolean (true or false).")
    return value


def _require_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be an integer.")
    return value


def _tool_result(payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    text = json.dumps(payload, sort_keys=True, ensure_ascii=True)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": payload if isinstance(payload, dict) else {"value": payload},
        "isError": is_error,
    }


def _jsonrpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def handle_mcp_request(board: Blackboard, request: Any) -> dict[str, Any] | None:
    """Process one parsed JSON-RPC message; return None for notifications."""
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        return _jsonrpc_error(None, -32600, "Invalid JSON-RPC 2.0 request object.")

    method = request.get("method")
    req_id = request.get("id")
    params = request.get("params")
    if params is None:
        params = {}
    if not isinstance(method, str):
        return _jsonrpc_error(req_id, -32600, "Missing or invalid method name.")
    if not isinstance(params, dict):
        return _jsonrpc_error(req_id, -32602, "params must be an object.")

    if method == "notifications/initialized":
        return None
    if method == "ping":
        return _jsonrpc_result(req_id, {})
    if method == "initialize":
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "serverInfo": {
                    "name": SERVER_NAME,
                    "version": SERVER_VERSION,
                    "schemaVersion": SCHEMA_VERSION,
                },
                "capabilities": {"tools": {"listChanged": False}},
            },
        )
    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": TOOL_DEFINITIONS})
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})
        if not isinstance(name, str) or not name.strip():
            return _jsonrpc_result(req_id, _tool_result({"error": "Tool name is required."}, is_error=True))
        if not isinstance(args, dict):
            return _jsonrpc_result(req_id, _tool_result({"error": "Tool arguments must be an object."}, is_error=True))
        return _jsonrpc_result(req_id, _call_tool(board, name.strip(), args))

    if req_id is None:
        return None
    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


def _call_tool(board: Blackboard, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name in FORBIDDEN_MCP_TOOLS:
        return _tool_result(
            {
                "error": "Human approval is out-of-band only; use the CLI approval inbox.",
                "tool": name,
            },
            is_error=True,
        )

    try:
        if name == "create_thread":
            data = board.create_thread(
                args["title"],
                max_turns=_require_int(args.get("max_turns", 12), "max_turns"),
                budget_usd=args.get("budget_usd", 1.0),
                requires_judge_pass=_require_bool(args.get("requires_judge_pass", False), "requires_judge_pass"),
                thread_id=args.get("thread_id"),
            )
        elif name == "post_message":
            verdict_id = args.get("judge_verdict_id")
            if verdict_id is not None:
                verdict_id = _require_int(verdict_id, "judge_verdict_id")
            art_ver = args.get("artifact_version")
            if art_ver is not None:
                art_ver = _require_int(art_ver, "artifact_version")
            data = board.post_message(
                args["thread_id"],
                args["author"],
                args["body"],
                args["next_actor"],
                action_type=args.get("action_type", "handoff"),
                artifact_id=args.get("artifact_id"),
                artifact_version=art_ver,
                lease_token=args.get("lease_token"),
                judge_verdict_id=verdict_id,
                cost_usd=args.get("cost_usd", 0.0),
            )
        elif name == "read_thread":
            data = board.read_thread(args["thread_id"])
        elif name == "update_artifact":
            data = board.update_artifact(
                args["artifact_id"],
                args["author"],
                args["content"],
                thread_id=args.get("thread_id"),
            )
        elif name == "read_artifact":
            art_ver = args.get("version")
            if art_ver is not None:
                art_ver = _require_int(art_ver, "version")
            data = board.read_artifact(args["artifact_id"], version=art_ver)
        elif name == "create_task":
            data = board.create_task(
                args["title"],
                thread_id=args.get("thread_id"),
                task_id=args.get("task_id"),
            )
        elif name == "claim_task":
            data = board.claim_task(
                args["task_id"],
                args["agent"],
                lease_seconds=_require_int(args.get("lease_seconds", 300), "lease_seconds"),
            )
        elif name == "complete_task":
            art_ver = args.get("result_artifact_version")
            if art_ver is not None:
                art_ver = _require_int(art_ver, "result_artifact_version")
            data = board.complete_task(
                args["task_id"],
                args["agent"],
                lease_token=args["lease_token"],
                result_artifact_id=args.get("result_artifact_id"),
                result_artifact_version=art_ver,
            )
        elif name == "record_verdict":
            art_ver = args.get("artifact_version")
            if art_ver is not None:
                art_ver = _require_int(art_ver, "artifact_version")
            data = board.record_verdict(
                args["thread_id"],
                args["judge_id"],
                _require_bool(args["passed"], "passed"),
                args["score"],
                args["reasons"],
                artifact_id=args.get("artifact_id"),
                artifact_version=art_ver,
            )
        elif name == "heartbeat":
            data = board.heartbeat(
                args["agent"],
                expiring_within_seconds=_require_int(
                    args.get("expiring_within_seconds", 60), "expiring_within_seconds"
                ),
            )
        else:
            return _tool_result({"error": f"Unknown tool: {name}"}, is_error=True)
    except KeyError as exc:
        return _tool_result({"error": f"Missing required argument: {exc}"}, is_error=True)
    except (BlackboardError, TypeError, ValueError) as exc:
        return _tool_result({"error": str(exc), "error_type": type(exc).__name__}, is_error=True)
    except Exception as exc:  # pragma: no cover - defensive loop protection
        return _tool_result({"error": f"Unexpected server error: {exc}"}, is_error=True)

    return _tool_result(data, is_error=False)


class MCPStdioServer:
    """Line-delimited JSON-RPC 2.0 loop over stdin/stdout streams."""

    def __init__(
        self,
        board: Blackboard,
        *,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> None:
        self.board = board
        self.stdin = stdin if stdin is not None else sys.stdin
        self.stdout = stdout if stdout is not None else sys.stdout

    def handle_line(self, raw_line: str) -> dict[str, Any] | None:
        line = raw_line.strip()
        if not line:
            return None
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError as exc:
            return _jsonrpc_error(None, -32700, f"Malformed JSON: {exc.msg}")
        return handle_mcp_request(self.board, parsed)

    def serve_forever(self) -> None:
        for line in self.stdin:
            response = self.handle_line(line)
            if response is not None:
                self.stdout.write(json.dumps(response, ensure_ascii=True) + "\n")
                self.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Agent Blackboard MCP server over stdio.")
    parser.add_argument("--db", default="blackboard.db", help="Path to SQLite database file.")
    parser.add_argument(
        "--signing-key-env",
        default="BLACKBOARD_SIGNING_KEY",
        help="Environment variable holding optional HMAC-SHA256 signing key.",
    )
    args = parser.parse_args(argv)
    signing_key = (os.environ.get(args.signing_key_env) or "").strip() or None

    with Blackboard(args.db, signing_key=signing_key) as board:
        MCPStdioServer(board).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
