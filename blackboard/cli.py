"""Command-line interface for Agent Blackboard."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

from .inbox import ApprovalInbox
from .mcp_server import MCPStdioServer
from .models import BlackboardError
from .router import WakeRouter, WebhookWakeAdapter
from .store import Blackboard
from .transports import HTTPMCPServer


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m blackboard",
        description="Agent Blackboard CLI (approval inbox, chain verifier, MCP server, wake router).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    inbox_p = sub.add_parser("inbox", help="Inspect, approve, or reject paused threads.")
    inbox_sub = inbox_p.add_subparsers(dest="inbox_cmd", required=True)

    p_list = inbox_sub.add_parser("list", help="List threads waiting in needs_approval.")
    p_list.add_argument("--db", default="blackboard.db")

    p_show = inbox_sub.add_parser("show", help="Show full thread audit record.")
    p_show.add_argument("thread_id")
    p_show.add_argument("--db", default="blackboard.db")

    p_approve = inbox_sub.add_parser("approve", help="Approve and reopen a paused thread.")
    p_approve.add_argument("thread_id")
    p_approve.add_argument("--reviewer", required=True)
    p_approve.add_argument("--extra-turns", type=int, default=6)
    p_approve.add_argument("--extra-budget", type=float, default=0.0)
    p_approve.add_argument("--next-actor", default=None)
    p_approve.add_argument("--note", default="")
    p_approve.add_argument("--db", default="blackboard.db")

    p_reject = inbox_sub.add_parser("reject", help="Reject and keep a paused thread stopped.")
    p_reject.add_argument("thread_id")
    p_reject.add_argument("--reviewer", required=True)
    p_reject.add_argument("--note", default="")
    p_reject.add_argument("--db", default="blackboard.db")

    p_verify = sub.add_parser("verify", help="Verify hash chain and artifact hashes for a thread.")
    p_verify.add_argument("thread_id")
    p_verify.add_argument("--db", default="blackboard.db")

    p_mcp = sub.add_parser("serve-mcp", help="Run JSON-RPC 2.0 MCP server over stdio.")
    p_mcp.add_argument("--db", default="blackboard.db")

    p_http = sub.add_parser("serve-http", help="Run local HTTP JSON-RPC MCP transport.")
    p_http.add_argument("--db", default="blackboard.db")
    p_http.add_argument("--host", default="127.0.0.1")
    p_http.add_argument("--port", type=int, default=8765)
    p_http.add_argument(
        "--token-env",
        default="BLACKBOARD_TOKEN",
        help="Environment variable holding optional shared Bearer token.",
    )

    p_drain = sub.add_parser("drain", help="Drain pending outbox wake events to a webhook URL.")
    p_drain.add_argument("--db", default="blackboard.db")
    p_drain.add_argument("--webhook", required=True)
    p_drain.add_argument("--dead-letter", default="dead_letter.jsonl")
    p_drain.add_argument("--max-retries", type=int, default=3)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    requires_existing_db = args.command == "verify" or args.command == "inbox"
    if requires_existing_db and args.db != ":memory:" and not Path(args.db).exists():
        print(json.dumps({"error": f"Database file not found: {args.db}", "error_type": "FileNotFoundError"}), file=sys.stderr)
        return 1

    try:
        with Blackboard(args.db) as board:
            if args.command == "inbox":
                inbox = ApprovalInbox(board)
                if args.inbox_cmd == "list":
                    _print_json({"pending": inbox.list_pending()})
                elif args.inbox_cmd == "show":
                    _print_json(inbox.inspect(args.thread_id))
                elif args.inbox_cmd == "approve":
                    _print_json(
                        inbox.approve(
                            args.thread_id,
                            args.reviewer,
                            note=args.note,
                            extra_turns=args.extra_turns,
                            extra_budget_usd=args.extra_budget,
                            next_actor=args.next_actor,
                        )
                    )
                elif args.inbox_cmd == "reject":
                    _print_json(inbox.reject(args.thread_id, args.reviewer, note=args.note))
                return 0

            if args.command == "verify":
                result = board.verify_thread_chain(args.thread_id)
                _print_json(result)
                return 0 if result["valid"] else 1

            if args.command == "serve-mcp":
                MCPStdioServer(board).serve_forever()
                return 0

            if args.command == "serve-http":
                token = os.environ.get(args.token_env) or None
                server = HTTPMCPServer(board, host=args.host, port=args.port, auth_token=token)
                print(f"Listening on {server.url}", file=sys.stderr)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    server.shutdown()
                return 0

            if args.command == "drain":
                router = WakeRouter(
                    board,
                    default_adapter=WebhookWakeAdapter(args.webhook),
                    dead_letter_path=args.dead_letter,
                    max_retries=args.max_retries,
                )
                _print_json(router.drain_once())
                return 0
    except (BlackboardError, ValueError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc), "error_type": type(exc).__name__}), file=sys.stderr)
        return 1

    return 0
