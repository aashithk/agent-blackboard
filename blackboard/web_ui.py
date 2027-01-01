"""Zero-dependency Web Approval Console and live audit board (strictly off-MCP)."""

from __future__ import annotations

import difflib
import hmac
import json
import re
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlparse

from .inbox import ApprovalInbox
from .models import BlackboardError, NotFoundError, SCHEMA_VERSION, ValidationError
from .store import Blackboard

MAX_BODY_BYTES = 262_144
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _compute_artifact_diffs(artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for art in artifacts:
        grouped.setdefault(art["artifact_id"], []).append(art)

    diffs: list[dict[str, Any]] = []
    for artifact_id, versions in sorted(grouped.items()):
        ordered = sorted(versions, key=lambda a: int(a["version"]))
        for idx in range(1, len(ordered)):
            prev = ordered[idx - 1]
            curr = ordered[idx]
            diff_lines = list(
                difflib.unified_diff(
                    prev["content"].splitlines(),
                    curr["content"].splitlines(),
                    fromfile=f"{artifact_id} v{prev['version']} ({prev['content_sha256'][:10]})",
                    tofile=f"{artifact_id} v{curr['version']} ({curr['content_sha256'][:10]})",
                    lineterm="",
                )
            )
            diffs.append(
                {
                    "artifact_id": artifact_id,
                    "from_version": int(prev["version"]),
                    "to_version": int(curr["version"]),
                    "from_sha256": prev["content_sha256"],
                    "to_sha256": curr["content_sha256"],
                    "lines": diff_lines,
                }
            )
    return diffs


def _thread_payload(board: Blackboard, thread_id: str, csrf_token: str) -> dict[str, Any]:
    snapshot = board.read_thread(thread_id)
    artifacts_by_key: dict[str, dict[str, Any]] = {}
    for art in board.list_artifacts(thread_id=thread_id):
        artifacts_by_key[f"{art['artifact_id']}@{art['version']}"] = art
    for msg in snapshot["messages"]:
        if msg["artifact_id"] is not None:
            key = f"{msg['artifact_id']}@{msg['artifact_version']}"
            if key not in artifacts_by_key:
                try:
                    artifacts_by_key[key] = board.read_artifact(msg["artifact_id"], msg["artifact_version"])
                except NotFoundError:
                    pass
    ordered_artifacts = sorted(
        artifacts_by_key.values(), key=lambda a: (a["artifact_id"], int(a["version"]))
    )
    return {
        **snapshot,
        "tasks": board.list_tasks(thread_id=thread_id),
        "artifacts": ordered_artifacts,
        "artifact_diffs": _compute_artifact_diffs(ordered_artifacts),
        "outbox_events": board.get_outbox_events(thread_id=thread_id),
        "csrf_token": csrf_token,
    }


def _overview_payload(board: Blackboard, csrf_token: str) -> dict[str, Any]:
    threads = board.list_threads()
    inbox = ApprovalInbox(board)
    pending = inbox.list_pending()
    outbox = board.get_outbox_events()
    outbox_summary = {"pending": 0, "delivered": 0, "dead_letter": 0, "total": len(outbox)}
    for ev in outbox:
        status = ev.get("status", "pending")
        if status in outbox_summary:
            outbox_summary[status] += 1

    total_spent = round(sum(float(t["spent_usd"]) for t in threads), 6)
    total_budget = round(sum(float(t["budget_usd"]) for t in threads), 6)
    enriched_threads = []
    for t in threads:
        chain = board.verify_thread_chain(t["thread_id"])
        enriched_threads.append({**t, "chain_verification": chain})

    return {
        "schema_version": SCHEMA_VERSION,
        "signed_mode": board.is_signed,
        "csrf_token": csrf_token,
        "stats": {
            "total_threads": len(threads),
            "pending_approvals": len(pending),
            "open_threads": sum(1 for t in threads if t["status"] == "open"),
            "rejected_threads": sum(1 for t in threads if t["status"] == "rejected"),
            "total_spent_usd": total_spent,
            "total_budget_usd": total_budget,
            "chains_valid": sum(1 for t in enriched_threads if t["chain_verification"]["valid"]),
            "chains_tampered": sum(1 for t in enriched_threads if not t["chain_verification"]["valid"]),
        },
        "threads": enriched_threads,
        "pending_approvals": pending,
        "outbox_summary": outbox_summary,
    }


def seed_demo_board(board: Blackboard) -> None:
    """Populate an empty board with realistic sample threads for --demo exploration."""
    if board.list_threads():
        return
    from .judge import evaluate_deliverable_rules
    from .models import USER_REVIEW

    t = board.create_thread(
        "Launch checklist handoff (demo)",
        max_turns=8,
        budget_usd=0.25,
        requires_judge_pass=True,
        thread_id="demo_launch_checklist",
    )
    tid = t["thread_id"]
    fake_email = "demo-ops" + "@" + "example.invalid"
    fake_key = "sk-proj-" + "DEMO" + "0" * 24
    brief = board.update_artifact(
        "launch_brief",
        "planner",
        f"Draft a short launch checklist. Contact {fake_email} and token {fake_key} must redact.",
        thread_id=tid,
    )
    task = board.create_task("Write launch checklist", thread_id=tid, task_id="task_demo_checklist")
    board.post_message(
        tid, "planner", "Brief v1 posted. Please claim and draft.", "builder",
        artifact_id=brief["artifact_id"], artifact_version=brief["version"], cost_usd=0.02,
    )
    claim = board.claim_task(task["task_id"], "builder", lease_seconds=600)
    d1 = board.update_artifact(
        "launch_checklist", "builder", "Draft v1: deploy when ready.", thread_id=tid,
    )
    board.post_message(
        tid, "builder", "Draft v1 submitted for review.", "judge",
        artifact_id=d1["artifact_id"], artifact_version=d1["version"],
        lease_token=claim["lease_token"], cost_usd=0.03,
    )
    p1, s1, r1 = evaluate_deliverable_rules(
        d1["content"], required_phrases=["backup check", "rollback steps", "owner sign-off"], min_words=16
    )
    board.record_verdict(
        tid, "judge", p1, s1, r1, artifact_id=d1["artifact_id"], artifact_version=d1["version"]
    )
    board.post_message(
        tid, "judge", f"FAIL ({s1}/10): missing backup check, rollback steps, owner sign-off.", "builder",
        artifact_id=d1["artifact_id"], artifact_version=d1["version"], cost_usd=0.02,
    )
    d2 = board.update_artifact(
        "launch_checklist",
        "builder",
        "Launch checklist v2:\n1. Run a backup check before upload.\n"
        "2. Keep written rollback steps ready for two-minute recovery.\n"
        "3. Wait for owner sign-off before flipping the public switch.",
        thread_id=tid,
    )
    board.post_message(
        tid, "builder", "Revised v2 covers all required checks.", "judge",
        artifact_id=d2["artifact_id"], artifact_version=d2["version"], cost_usd=0.04,
    )
    p2, s2, r2 = evaluate_deliverable_rules(
        d2["content"], required_phrases=["backup check", "rollback steps", "owner sign-off"], min_words=16
    )
    v2 = board.record_verdict(
        tid, "judge", p2, s2, r2, artifact_id=d2["artifact_id"], artifact_version=d2["version"]
    )
    board.post_message(
        tid, "judge", f"PASS ({s2}/10). Pausing at USER_REVIEW for human approval.", USER_REVIEW,
        action_type="deliverable", artifact_id=d2["artifact_id"], artifact_version=d2["version"],
        judge_verdict_id=v2["verdict_id"], cost_usd=0.02,
    )

    tb = board.create_thread(
        "Loop breaker stopped runaway pings (demo)",
        max_turns=3,
        budget_usd=0.10,
        thread_id="demo_breaker_paused",
    )
    board.post_message(tb["thread_id"], "agent_a", "Ping 1", "agent_b", cost_usd=0.01)
    board.post_message(tb["thread_id"], "agent_b", "Thanks, ping 2", "agent_a", cost_usd=0.02)
    board.post_message(tb["thread_id"], "agent_a", "Ping 3 trips turn limit.", "agent_b", cost_usd=0.02)


class WebApprovalServer:
    """Self-contained HTTP server for human approvals, diffs, and hash-chain checks."""

    def __init__(
        self,
        board: Blackboard,
        *,
        host: str = "127.0.0.1",
        port: int = 8787,
        admin_token: str | None = None,
    ) -> None:
        self.board = board
        self.admin_token = admin_token
        self.csrf_token = secrets.token_urlsafe(32)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def _common_headers(self, *, csp_nonce: str | None = None) -> None:
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                if csp_nonce:
                    csp = (
                        f"default-src 'none'; script-src 'nonce-{csp_nonce}'; "
                        f"style-src 'nonce-{csp_nonce}'; connect-src 'self'; "
                        "img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'"
                    )
                else:
                    csp = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"
                self.send_header("Content-Security-Policy", csp)

            def _send_json(
                self,
                status: int,
                body: dict[str, Any],
                *,
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                raw = json.dumps(body, indent=2, sort_keys=True, ensure_ascii=True).encode("utf-8")
                self.send_response(status)
                self._common_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _send_html(self, status: int, html_template: str) -> None:
                nonce = secrets.token_urlsafe(16)
                raw = html_template.replace("__CSP_NONCE__", nonce).encode("utf-8")
                self.send_response(status)
                self._common_headers(csp_nonce=nonce)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _authorized(self) -> bool:
                if not outer.admin_token:
                    return True
                header = self.headers.get("Authorization", "")
                expected = f"Bearer {outer.admin_token}"
                return hmac.compare_digest(header, expected)

            def _same_origin_ok(self) -> bool:
                origin = self.headers.get("Origin")
                if not origin:
                    return True
                parsed = urlparse(origin)
                host_hdr = self.headers.get("Host", "")
                return parsed.netloc == host_hdr

            def _csrf_ok(self) -> bool:
                token = self.headers.get("X-CSRF-Token", "")
                return hmac.compare_digest(token, outer.csrf_token)

            def _read_json_body(self) -> dict[str, Any]:
                ctype = self.headers.get("Content-Type", "").lower().split(";", 1)[0].strip()
                if ctype != "application/json":
                    raise ValidationError("Content-Type must be application/json.")
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError as exc:
                    raise ValidationError("Invalid Content-Length header.") from exc
                if length < 0 or length > MAX_BODY_BYTES:
                    raise ValidationError("Request body size out of bounds.")
                if length == 0:
                    return {}
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValidationError(f"Malformed JSON body: {exc}") from exc
                if not isinstance(data, dict):
                    raise ValidationError("JSON body must be an object.")
                return data

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path

                if path == "/healthz":
                    self._send_json(
                        200,
                        {"ok": True, "schema_version": SCHEMA_VERSION, "mode": "approval_console"},
                    )
                    return

                if path == "/favicon.ico":
                    self.send_response(204)
                    self._common_headers()
                    self.end_headers()
                    return

                if path == "/":
                    self._send_html(200, _HTML_TEMPLATE)
                    return

                if not self._authorized():
                    self._send_json(401, {"error": "Unauthorized: enter BLACKBOARD_ADMIN_TOKEN."})
                    return

                try:
                    if path == "/api/overview":
                        self._send_json(200, _overview_payload(outer.board, outer.csrf_token))
                        return

                    m_bundle = re.fullmatch(r"/api/threads/([^/]+)/audit-bundle", path)
                    if m_bundle:
                        tid = unquote(m_bundle.group(1))
                        bundle = outer.board.export_audit_bundle(tid)
                        safe_tid = _SAFE_FILENAME_RE.sub("_", tid)[:64] or "thread"
                        self._send_json(
                            200,
                            bundle,
                            extra_headers={
                                "Content-Disposition": f'attachment; filename="audit-{safe_tid}.json"'
                            },
                        )
                        return

                    m_thread = re.fullmatch(r"/api/threads/([^/]+)", path)
                    if m_thread:
                        tid = unquote(m_thread.group(1))
                        self._send_json(200, _thread_payload(outer.board, tid, outer.csrf_token))
                        return
                except NotFoundError as exc:
                    self._send_json(404, {"error": str(exc)})
                    return
                except BlackboardError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return

                self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path

                if not self._authorized():
                    self._send_json(401, {"error": "Unauthorized: enter BLACKBOARD_ADMIN_TOKEN."})
                    return
                if not self._same_origin_ok():
                    self._send_json(403, {"error": "Cross-origin POST rejected."})
                    return
                if not self._csrf_ok():
                    self._send_json(403, {"error": "Missing or invalid X-CSRF-Token."})
                    return

                m_action = re.fullmatch(r"/api/threads/([^/]+)/(approve|reject|verify)", path)
                if not m_action:
                    self._send_json(404, {"error": "Not found"})
                    return

                tid = unquote(m_action.group(1))
                action = m_action.group(2)

                try:
                    if action == "verify":
                        res = outer.board.verify_thread_chain(tid)
                        self._send_json(200, res)
                        return

                    body = self._read_json_body()
                    inbox = ApprovalInbox(outer.board)
                    reviewer = str(body.get("reviewer", "")).strip()
                    note = str(body.get("note", ""))

                    if action == "approve":
                        extra_turns = body.get("extra_turns", 6)
                        if isinstance(extra_turns, bool) or not isinstance(extra_turns, int):
                            raise ValidationError("extra_turns must be an integer.")
                        extra_budget = body.get("extra_budget_usd", 0.0)
                        next_actor = body.get("next_actor")
                        if next_actor is not None:
                            next_actor = str(next_actor).strip() or None
                        approval = inbox.approve(
                            tid,
                            reviewer,
                            note=note,
                            extra_turns=extra_turns,
                            extra_budget_usd=extra_budget,
                            next_actor=next_actor,
                        )
                    else:
                        approval = inbox.reject(tid, reviewer, note=note)

                    self._send_json(
                        200,
                        {"approval": approval, "thread_view": _thread_payload(outer.board, tid, outer.csrf_token)},
                    )
                except NotFoundError as exc:
                    self._send_json(404, {"error": str(exc)})
                except (BlackboardError, ValueError) as exc:
                    self._send_json(400, {"error": str(exc)})

        self._httpd = ThreadingHTTPServer((host, port), Handler)
        self.host, self.port = self._httpd.server_address[:2]

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def serve_forever(self) -> None:
        self._httpd.serve_forever()

    def shutdown(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Agent Blackboard — Approval Console</title>
<style nonce="__CSP_NONCE__">
:root {
  color-scheme: light dark;
  --bg: light-dark(#f6f6f2, #0d1117);
  --surface: light-dark(#ffffff, #151b23);
  --surface-alt: light-dark(#efefea, #1c2430);
  --border: light-dark(#d8d8ce, #2d3644);
  --text: light-dark(#171a1f, #e8edf4);
  --muted: light-dark(#565d68, #97a3b4);
  --accent: light-dark(#0f766e, #2dd4bf);
  --accent-bg: light-dark(#e6f4f1, #132c2a);
  --ok: light-dark(#065f46, #34d399);
  --ok-bg: light-dark(#e7f6ee, #102a21);
  --warn: light-dark(#92400e, #fbbf24);
  --warn-bg: light-dark(#fef3dc, #33250d);
  --bad: light-dark(#991b1b, #f87171);
  --bad-bg: light-dark(#fdeaea, #36171a);
  --redacted-bg: light-dark(#f1eefc, #27213d);
  --redacted-fg: light-dark(#5b21b6, #c4b5fd);
  --diff-add: light-dark(#e6f6ec, #122d1f);
  --diff-del: light-dark(#fdecec, #33191b);
  --radius: 10px;
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  --sans: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: var(--bg); color: var(--text); font-family: var(--sans); font-size: 14px; line-height: 1.5; }
body { min-height: 100vh; }
button, input, textarea { font: inherit; color: inherit; }
button { cursor: pointer; }
.topbar {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
  padding: 12px 20px; border-bottom: 1px solid var(--border); background: var(--surface);
  position: sticky; top: 0; z-index: 10;
}
.brand { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; font-weight: 700; font-size: 16px; letter-spacing: -0.01em; }
.brand-dot { width: 10px; height: 10px; border-radius: 50%; background: var(--accent); flex-shrink: 0; }
.brand-sub { font-weight: 500; font-size: 12px; color: var(--muted); border: 1px solid var(--border); padding: 2px 8px; border-radius: 999px; }
.topbar-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.btn {
  border: 1px solid var(--border); background: var(--surface); color: var(--text);
  padding: 7px 12px; border-radius: 8px; font-weight: 600; font-size: 13px;
  display: inline-flex; align-items: center; gap: 6px;
}
.btn:hover { background: var(--surface-alt); }
.btn:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.btn-approve { background: var(--ok); border-color: var(--ok); color: #ffffff; }
.btn-approve:hover { filter: brightness(1.06); background: var(--ok); }
.btn-reject { background: var(--bad); border-color: var(--bad); color: #ffffff; }
.btn-reject:hover { filter: brightness(1.06); background: var(--bad); }
.btn-sm { padding: 5px 10px; font-size: 12px; }
.shell { max-width: 1440px; margin: 0 auto; padding: 16px 20px 36px; }
.stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 16px; }
.stat { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); padding: 12px 14px; }
.stat-label { font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); font-weight: 600; }
.stat-val { font-size: 22px; font-weight: 700; font-variant-numeric: tabular-nums; margin-top: 2px; }
.stat-sub { font-size: 12px; color: var(--muted); margin-top: 2px; }
.layout { display: grid; grid-template-columns: 320px minmax(0, 1fr); gap: 16px; align-items: start; }
.panel { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; }
.panel-head { padding: 12px 14px; border-bottom: 1px solid var(--border); display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.panel-head h2, .panel-head h3 { margin: 0; font-size: 14px; font-weight: 700; }
.head-meta { color: var(--muted); margin-top: 2px; }
.thread-list { display: flex; flex-direction: column; }
.thread-item {
  width: 100%; text-align: left; border: 0; border-bottom: 1px solid var(--border); background: transparent;
  padding: 12px 14px; display: flex; flex-direction: column; gap: 6px;
}
.thread-item:last-child { border-bottom: 0; }
.thread-item:hover { background: var(--surface-alt); }
.thread-item[aria-current="true"] { background: var(--accent-bg); box-shadow: inset 3px 0 0 var(--accent); }
.thread-item-title { font-weight: 600; font-size: 13px; color: var(--text); word-break: break-word; }
.thread-item-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }
.badge {
  display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border-radius: 999px;
  font-size: 11px; font-weight: 700; letter-spacing: 0.02em; text-transform: uppercase; white-space: nowrap;
}
.badge-open { background: var(--accent-bg); color: var(--accent); }
.badge-pending { background: var(--warn-bg); color: var(--warn); }
.badge-ok { background: var(--ok-bg); color: var(--ok); }
.badge-bad { background: var(--bad-bg); color: var(--bad); }
.badge-neutral { background: var(--surface-alt); color: var(--muted); }
.detail-body { padding: 16px; display: flex; flex-direction: column; gap: 18px; }
.alert { padding: 10px 14px; border-radius: 8px; font-weight: 600; font-size: 13px; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.alert-ok { background: var(--ok-bg); color: var(--ok); border: 1px solid color-mix(in srgb, var(--ok) 30%, transparent); }
.alert-bad { background: var(--bad-bg); color: var(--bad); border: 1px solid color-mix(in srgb, var(--bad) 35%, transparent); }
.alert-warn { background: var(--warn-bg); color: var(--warn); border: 1px solid color-mix(in srgb, var(--warn) 30%, transparent); }
.meters { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
.meter-card { background: var(--surface-alt); border-radius: 8px; padding: 10px 12px; }
.meter-row { display: flex; justify-content: space-between; font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; margin-bottom: 6px; }
.bar { height: 8px; border-radius: 999px; background: var(--border); overflow: hidden; }
.bar-fill { height: 100%; background: var(--accent); border-radius: 999px; }
.bar-fill.warn { background: var(--warn); }
.bar-fill.bad { background: var(--bad); }
.section-title { margin: 0 0 8px; font-size: 13px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); }
.table-wrap { width: 100%; overflow-x: auto; border: 1px solid var(--border); border-radius: 8px; }
table { width: 100%; border-collapse: collapse; min-width: 720px; font-size: 13px; }
th, td { text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }
th { background: var(--surface-alt); font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); font-weight: 700; white-space: nowrap; }
th:nth-child(4), td:nth-child(4) { min-width: 260px; }
tr:last-child td { border-bottom: 0; }
.mono { font-family: var(--mono); font-size: 12px; }
.muted-note { color: var(--muted); font-size: 12px; margin-top: 4px; }
.reason-text { font-size: 12px; }
.chip-redacted { background: var(--redacted-bg); color: var(--redacted-fg); padding: 1px 5px; border-radius: 4px; font-family: var(--mono); font-size: 11px; font-weight: 600; }
.cards-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 10px; }
.subcard { border: 1px solid var(--border); border-radius: 8px; padding: 12px; background: var(--surface); }
.subcard-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 6px; font-weight: 700; font-size: 13px; }
.fold { border: 1px solid var(--border); border-radius: 8px; overflow: hidden; margin-top: 8px; background: var(--surface); }
.fold > summary {
  padding: 9px 12px; background: var(--surface-alt); cursor: pointer;
  display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-start; gap: 8px;
  font-family: var(--mono); font-size: 12px; font-weight: 600; list-style: none;
}
.fold > summary > span:last-child { margin-left: auto; }
.fold > summary::-webkit-details-marker { display: none; }
.fold > summary::before { content: "+ "; color: var(--accent); margin-right: 4px; }
.fold[open] > summary::before { content: "- "; }
.fold[open] > summary { border-bottom: 1px solid var(--border); }
.fold-body { max-height: 360px; overflow: auto; }
.diff-lines { margin: 0; padding: 8px 0; font-family: var(--mono); font-size: 12px; overflow-x: auto; white-space: pre; }
.diff-line { padding: 1px 10px; }
.diff-add { background: var(--diff-add); }
.diff-del { background: var(--diff-del); }
.diff-hdr { color: var(--muted); font-weight: 600; }
.artifact-body { white-space: pre-wrap; padding: 10px 12px; margin: 0; }
.artifact-redaction { padding: 8px 12px 0; }
.actions-bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.empty-state { padding: 28px 18px; text-align: center; color: var(--muted); }
.toast {
  position: fixed; bottom: 16px; right: 16px; max-width: 360px; padding: 10px 14px;
  border-radius: 8px; background: var(--surface); border: 1px solid var(--border);
  box-shadow: 0 8px 24px rgba(0,0,0,0.18); font-size: 13px; font-weight: 600; z-index: 50;
}
.toast-ok { border-color: var(--ok); }
.toast-err { border-color: var(--bad); }
.toast[hidden] { display: none; }
dialog {
  width: min(460px, calc(100vw - 24px)); border: 1px solid var(--border); border-radius: 12px;
  background: var(--surface); color: var(--text); padding: 0; box-shadow: 0 18px 48px rgba(0,0,0,0.28);
}
dialog:modal { overscroll-behavior: contain; }
dialog::backdrop { background: rgba(10, 14, 20, 0.56); overflow: hidden; overscroll-behavior: contain; }
.dlg-head { padding: 14px 18px; border-bottom: 1px solid var(--border); }
.dlg-head h1 { margin: 0; font-size: 16px; font-weight: 700; }
.dlg-body { padding: 14px 18px; display: flex; flex-direction: column; gap: 10px; }
.dlg-note { margin: 0; color: var(--muted); font-size: 13px; }
.dlg-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; font-weight: 600; }
.dlg-field input, .dlg-field textarea {
  border: 1px solid var(--border); border-radius: 8px; background: var(--bg);
  padding: 8px 10px; font-size: 13px; font-weight: 400;
}
.dlg-foot { padding: 12px 18px; border-top: 1px solid var(--border); display: flex; justify-content: flex-end; gap: 8px; }
@media (max-width: 900px) {
  .layout { grid-template-columns: 1fr; }
  .shell { padding: 12px 12px 28px; }
  .topbar { padding: 10px 12px; }
}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <span class="brand-dot" aria-hidden="true"></span>
    <span>Agent Blackboard</span>
    <span class="brand-sub" id="modeBadge">Off-MCP Approval Console</span>
  </div>
  <div class="topbar-actions">
    <button type="button" class="btn btn-sm" id="tokenBtn">Admin Token</button>
    <button type="button" class="btn btn-sm" id="refreshBtn">Refresh</button>
    <button type="button" class="btn btn-sm" id="themeBtn" aria-label="Toggle color theme">Theme</button>
  </div>
</header>

<main class="shell">
  <section aria-label="Board summary" class="stats-grid" id="statsGrid"></section>

  <div class="layout">
    <aside class="panel" aria-label="Threads">
      <div class="panel-head">
        <h2>Threads</h2>
        <span class="badge badge-neutral" id="pendingCountBadge">0 pending</span>
      </div>
      <div class="thread-list" id="threadList"></div>
    </aside>

    <section class="panel" aria-label="Selected thread details" id="detailPanel">
      <div class="empty-state">Select a thread to inspect handoffs, diffs, verdicts, and hash-chain proofs.</div>
    </section>
  </div>
</main>

<div class="toast" id="toast" role="status" aria-live="polite" hidden></div>

<dialog id="authDialog" aria-labelledby="authTitle">
  <form method="dialog" id="authForm">
    <div class="dlg-head"><h1 id="authTitle">Enter Admin Token</h1></div>
    <div class="dlg-body">
      <p class="dlg-note">This console requires <code>BLACKBOARD_ADMIN_TOKEN</code>. Stored only for this browser tab session.</p>
      <label class="dlg-field">Bearer token
        <input id="authTokenInput" type="password" autocomplete="off" placeholder="Paste BLACKBOARD_ADMIN_TOKEN">
      </label>
    </div>
    <div class="dlg-foot">
      <button type="submit" value="save" class="btn btn-approve" id="authSaveBtn">Unlock</button>
      <button type="submit" value="clear" class="btn" formnovalidate>Clear</button>
      <button type="submit" value="cancel" class="btn" formnovalidate>Cancel</button>
    </div>
  </form>
</dialog>

<dialog id="approveDialog" aria-labelledby="approveTitle">
  <form method="dialog" id="approveForm">
    <div class="dlg-head"><h1 id="approveTitle">Approve and Reopen Thread</h1></div>
    <div class="dlg-body">
      <p class="dlg-note">Recorded strictly outside MCP inside the thread's SHA-256 hash chain.</p>
      <label class="dlg-field">Reviewer handle
        <input id="approveReviewer" type="text" required value="owner" autocomplete="off">
      </label>
      <label class="dlg-field">Extra turns
        <input id="approveExtraTurns" type="number" min="0" step="1" value="6" required>
      </label>
      <label class="dlg-field">Extra budget (USD)
        <input id="approveExtraBudget" type="number" min="0" step="0.01" value="0.00" required>
      </label>
      <label class="dlg-field">Wake next actor (optional)
        <input id="approveNextActor" type="text" placeholder="e.g. ag" autocomplete="off">
      </label>
      <label class="dlg-field">Approval note
        <textarea id="approveNote" rows="2" placeholder="Approved after review."></textarea>
      </label>
    </div>
    <div class="dlg-foot">
      <button type="submit" value="cancel" class="btn" formnovalidate>Cancel</button>
      <button type="submit" value="confirm" class="btn btn-approve" id="approveConfirmBtn">Approve Thread</button>
    </div>
  </form>
</dialog>

<dialog id="rejectDialog" aria-labelledby="rejectTitle">
  <form method="dialog" id="rejectForm">
    <div class="dlg-head"><h1 id="rejectTitle">Reject and Keep Thread Stopped</h1></div>
    <div class="dlg-body">
      <p class="dlg-note">This locks the thread in rejected state so agents cannot post further turns.</p>
      <label class="dlg-field">Reviewer handle
        <input id="rejectReviewer" type="text" required value="owner" autocomplete="off">
      </label>
      <label class="dlg-field">Rejection note
        <textarea id="rejectNote" rows="2" placeholder="Explain what must change."></textarea>
      </label>
    </div>
    <div class="dlg-foot">
      <button type="submit" value="cancel" class="btn" autofocus formnovalidate>Cancel</button>
      <button type="submit" value="confirm" class="btn btn-reject" id="rejectConfirmBtn">Reject Thread</button>
    </div>
  </form>
</dialog>

<script nonce="__CSP_NONCE__">
(() => {
  const state = {
    overview: null,
    activeId: null,
    activeView: null,
    csrf: "",
    adminToken: sessionStorage.getItem("bb_admin_token") || "",
  };
  const REDACT_RE = /(\\[REDACTED_(?:EMAIL|PHONE|TOKEN)\\])/g;

  const savedTheme = localStorage.getItem("bb_theme");
  if (savedTheme === "dark" || savedTheme === "light") {
    document.documentElement.style.colorScheme = savedTheme;
  }
  document.getElementById("themeBtn").addEventListener("click", () => {
    const cur = document.documentElement.style.colorScheme;
    const isDark = cur === "dark" || (!cur && window.matchMedia("(prefers-color-scheme: dark)").matches);
    const next = isDark ? "light" : "dark";
    document.documentElement.style.colorScheme = next;
    localStorage.setItem("bb_theme", next);
  });

  function authHeaders(extra = {}) {
    const hdrs = { ...extra };
    if (state.adminToken) hdrs["Authorization"] = "Bearer " + state.adminToken;
    return hdrs;
  }

  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = String(v);
      else if (k === "open" && v) node.setAttribute("open", "");
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else if (v !== null && v !== undefined && v !== false) node.setAttribute(k, String(v));
    }
    for (const child of children) {
      if (child === null || child === undefined) continue;
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }

  function renderRedactedText(text) {
    const frag = document.createDocumentFragment();
    const parts = String(text || "").split(REDACT_RE);
    for (const part of parts) {
      if (!part) continue;
      if (part.startsWith("[REDACTED_") && part.endsWith("]")) {
        frag.appendChild(el("span", { class: "chip-redacted", text: part }));
      } else {
        frag.appendChild(document.createTextNode(part));
      }
    }
    return frag;
  }

  let toastTimer = null;
  function showToast(msg, isError = false) {
    const t = document.getElementById("toast");
    t.textContent = msg;
    t.className = "toast " + (isError ? "toast-err" : "toast-ok");
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 4000);
  }

  function statusBadge(status) {
    if (status === "needs_approval") return el("span", { class: "badge badge-pending", text: "Needs approval" });
    if (status === "open") return el("span", { class: "badge badge-open", text: "Open" });
    if (status === "rejected") return el("span", { class: "badge badge-bad", text: "Rejected" });
    return el("span", { class: "badge badge-neutral", text: status });
  }

  const authDlg = document.getElementById("authDialog");
  function promptAdminToken() {
    document.getElementById("authTokenInput").value = state.adminToken;
    if (!authDlg.open) authDlg.showModal();
  }

  async function apiGet(url) {
    const res = await fetch(url, { headers: authHeaders({ Accept: "application/json" }) });
    const data = await res.json();
    if (res.status === 401) {
      promptAdminToken();
      throw new Error(data.error || "Admin token required.");
    }
    if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
    return data;
  }

  async function apiPost(url, payload) {
    const res = await fetch(url, {
      method: "POST",
      headers: authHeaders({
        "Content-Type": "application/json",
        "X-CSRF-Token": state.csrf,
      }),
      body: JSON.stringify(payload || {}),
    });
    const data = await res.json();
    if (res.status === 401) {
      promptAdminToken();
      throw new Error(data.error || "Admin token required.");
    }
    if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
    return data;
  }

  async function downloadAuditBundle(tid) {
    try {
      const res = await fetch("/api/threads/" + encodeURIComponent(tid) + "/audit-bundle", {
        headers: authHeaders({ Accept: "application/json" }),
      });
      if (res.status === 401) {
        promptAdminToken();
        throw new Error("Admin token required.");
      }
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.error || ("HTTP " + res.status));
      }
      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = "audit-" + tid.replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 64) + ".json";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(objUrl), 2000);
      showToast("Audit bundle downloaded.");
    } catch (err) {
      showToast("Export failed: " + err.message, true);
    }
  }

  function renderStats(ov) {
    const s = ov.stats;
    const grid = document.getElementById("statsGrid");
    grid.replaceChildren(
      el("div", { class: "stat" },
        el("div", { class: "stat-label", text: "Pending Approvals" }),
        el("div", { class: "stat-val", text: String(s.pending_approvals) }),
        el("div", { class: "stat-sub", text: s.total_threads + " total threads" })
      ),
      el("div", { class: "stat" },
        el("div", { class: "stat-label", text: "Hash Chains" }),
        el("div", { class: "stat-val", text: s.chains_valid + "/" + s.total_threads }),
        el("div", { class: "stat-sub", text: s.chains_tampered > 0 ? (s.chains_tampered + " TAMPERED") : (ov.signed_mode ? "HMAC signed" : "SHA-256 verified") })
      ),
      el("div", { class: "stat" },
        el("div", { class: "stat-label", text: "Spend / Budget" }),
        el("div", { class: "stat-val", text: "$" + s.total_spent_usd.toFixed(2) }),
        el("div", { class: "stat-sub", text: "of $" + s.total_budget_usd.toFixed(2) + " capped" })
      ),
      el("div", { class: "stat" },
        el("div", { class: "stat-label", text: "Wake Outbox" }),
        el("div", { class: "stat-val", text: String(ov.outbox_summary.delivered) }),
        el("div", { class: "stat-sub", text: ov.outbox_summary.pending + " pending · " + ov.outbox_summary.dead_letter + " DLQ" })
      )
    );
    document.getElementById("pendingCountBadge").textContent = s.pending_approvals + " pending";
    document.getElementById("modeBadge").textContent = ov.signed_mode ? "HMAC-Signed Console" : "Off-MCP Approval Console";
  }

  function renderThreadList(ov) {
    const list = document.getElementById("threadList");
    if (!ov.threads.length) {
      list.replaceChildren(el("div", { class: "empty-state", text: "No threads in this SQLite board yet." }));
      return;
    }
    const items = ov.threads.map((t) => {
      const chainOk = t.chain_verification && t.chain_verification.valid;
      return el("button", {
        type: "button",
        class: "thread-item",
        "aria-current": t.thread_id === state.activeId ? "true" : "false",
        onclick: () => selectThread(t.thread_id),
      },
        el("div", { class: "thread-item-title", text: t.title }),
        el("div", { class: "thread-item-meta" },
          statusBadge(t.status),
          el("span", { class: "badge " + (chainOk ? "badge-ok" : "badge-bad"), text: chainOk ? "Chain OK" : "Tampered" }),
          el("span", { text: t.turns + "/" + t.max_turns + " turns" }),
          el("span", { text: "$" + Number(t.spent_usd).toFixed(2) })
        )
      );
    });
    list.replaceChildren(...items);
  }

  function renderDetail(view) {
    const t = view.thread;
    const ch = view.chain_verification;
    const panel = document.getElementById("detailPanel");
    const head = el("div", { class: "panel-head" },
      el("div", {},
        el("h2", { text: t.title }),
        el("div", { class: "mono head-meta", text: t.thread_id + " · head " + t.head_hash.slice(0, 14) })
      ),
      el("div", { class: "actions-bar" },
        statusBadge(t.status),
        el("button", { type: "button", class: "btn btn-sm", onclick: () => verifyActive() }, "Verify Hash Chain"),
        el("button", { type: "button", class: "btn btn-sm", id: "exportAuditBtn", onclick: () => downloadAuditBundle(t.thread_id) }, "Export Audit JSON")
      )
    );

    const body = el("div", { class: "detail-body" });

    if (ch.valid) {
      const sigNote = ch.signed
        ? (ch.signatures_verified ? "HMAC-SHA256 SIGNED & VERIFIED" : "SHA-256 VERIFIED (NO SIGNING KEY LOADED)")
        : "SHA-256 CHAIN VERIFIED";
      body.appendChild(el("div", { class: "alert alert-ok", id: "chainBanner" },
        el("span", { text: sigNote + " — " + ch.checked_entries + " entries intact." }),
        el("span", { class: "mono", text: (ch.head_hash || "GENESIS").slice(0, 16) })
      ));
    } else {
      body.appendChild(el("div", { class: "alert alert-bad", id: "chainBanner", role: "alert" },
        el("span", { text: "TAMPER DETECTED: " + (ch.error || "Chain verification failed.") })
      ));
    }

    if (t.status === "needs_approval") {
      body.appendChild(el("div", { class: "alert alert-warn" },
        el("span", { text: "Paused for human review (" + (t.approval_reason || "needs_approval") + "). Agents cannot approve via MCP." }),
        el("div", { class: "actions-bar" },
          el("button", { type: "button", class: "btn btn-approve btn-sm", id: "openApproveBtn", onclick: () => openApproveModal(view) }, "Approve & Reopen"),
          el("button", { type: "button", class: "btn btn-reject btn-sm", id: "openRejectBtn", onclick: () => openRejectModal() }, "Reject & Stop")
        )
      ));
    }

    const turnPct = Math.min(100, Math.round((t.turns / Math.max(1, t.max_turns)) * 100));
    const budPct = t.budget_usd > 0 ? Math.min(100, Math.round((t.spent_usd / t.budget_usd) * 100)) : (t.spent_usd > 0 ? 100 : 0);
    const turnFill = el("div", { class: "bar-fill" + (turnPct >= 100 ? " warn" : "") });
    turnFill.style.width = turnPct + "%";
    const budFill = el("div", { class: "bar-fill" + (t.spent_usd > t.budget_usd ? " bad" : (budPct >= 80 ? " warn" : "")) });
    budFill.style.width = budPct + "%";

    body.appendChild(el("div", { class: "meters" },
      el("div", { class: "meter-card" },
        el("div", { class: "meter-row" }, el("span", { text: "Turns" }), el("span", { text: t.turns + " / " + t.max_turns })),
        el("div", { class: "bar" }, turnFill)
      ),
      el("div", { class: "meter-card" },
        el("div", { class: "meter-row" }, el("span", { text: "Budget Spend" }), el("span", { text: "$" + Number(t.spent_usd).toFixed(2) + " / $" + Number(t.budget_usd).toFixed(2) })),
        el("div", { class: "bar" }, budFill)
      )
    ));

    const tWrap = el("div", { class: "table-wrap" });
    const tbody = el("tbody");
    const events = [];
    for (const m of view.messages) events.push({ seq: m.chain_seq, kind: "message", row: m });
    for (const v of view.verdicts) events.push({ seq: v.chain_seq, kind: "verdict", row: v });
    for (const a of view.approvals) events.push({ seq: a.chain_seq, kind: "approval", row: a });
    events.sort((x, y) => x.seq - y.seq);

    for (const ev of events) {
      const r = ev.row;
      if (ev.kind === "message") {
        const bodyCell = el("td");
        bodyCell.appendChild(renderRedactedText(r.body));
        tbody.appendChild(el("tr", {},
          el("td", { class: "mono", text: "#" + ev.seq }),
          el("td", {}, el("span", { class: "badge badge-open", text: "Turn " + r.turn_number })),
          el("td", { class: "mono", text: r.author + " -> " + r.next_actor }),
          bodyCell,
          el("td", { class: "mono", text: (r.artifact_id ? r.artifact_id + " v" + r.artifact_version + " " : "") + r.entry_hash.slice(0, 8) })
        ));
      } else if (ev.kind === "verdict") {
        const reasonCell = el("td");
        reasonCell.appendChild(renderRedactedText((r.reasons || []).join("; ")));
        tbody.appendChild(el("tr", {},
          el("td", { class: "mono", text: "#" + ev.seq }),
          el("td", {}, el("span", { class: "badge " + (r.passed ? "badge-ok" : "badge-bad"), text: (r.passed ? "Judge PASS " : "Judge FAIL ") + r.score + "/10" })),
          el("td", { class: "mono", text: r.judge_id }),
          reasonCell,
          el("td", { class: "mono", text: (r.artifact_id || "-") + (r.artifact_version ? " v" + r.artifact_version : "") + " " + r.entry_hash.slice(0, 8) })
        ));
      } else {
        const noteCell = el("td");
        noteCell.appendChild(renderRedactedText(r.note || r.decision));
        tbody.appendChild(el("tr", {},
          el("td", { class: "mono", text: "#" + ev.seq }),
          el("td", {}, el("span", { class: "badge " + (r.decision === "approved" ? "badge-ok" : "badge-bad"), text: r.decision })),
          el("td", { class: "mono", text: r.reviewer + (r.next_actor ? " -> " + r.next_actor : "") }),
          noteCell,
          el("td", { class: "mono", text: "+" + r.extra_turns + "t " + r.entry_hash.slice(0, 8) })
        ));
      }
    }
    const table = el("table", {},
      el("thead", {},
        el("tr", {},
          el("th", { scope: "col", text: "Seq" }),
          el("th", { scope: "col", text: "Event" }),
          el("th", { scope: "col", text: "Actor" }),
          el("th", { scope: "col", text: "Content" }),
          el("th", { scope: "col", text: "Artifact / Hash" })
        )
      ),
      tbody
    );
    tWrap.appendChild(table);
    body.appendChild(el("div", {}, el("h3", { class: "section-title", text: "Hash-Chained Timeline" }), tWrap));

    if (view.verdicts.length || view.tasks.length) {
      const grid = el("div", { class: "cards-grid" });
      for (const task of view.tasks) {
        grid.appendChild(el("div", { class: "subcard" },
          el("div", { class: "subcard-head" },
            el("span", { text: task.title }),
            el("span", { class: "badge " + (task.status === "completed" ? "badge-ok" : "badge-neutral"), text: task.status })
          ),
          el("div", { class: "mono muted-note", text: task.task_id + (task.claimed_by ? " · leased by " + task.claimed_by : " · unclaimed") })
        ));
      }
      for (const v of view.verdicts) {
        grid.appendChild(el("div", { class: "subcard" },
          el("div", { class: "subcard-head" },
            el("span", { text: "Judge: " + v.judge_id + " (" + v.score + "/10)" }),
            el("span", { class: "badge " + (v.passed ? "badge-ok" : "badge-bad"), text: v.passed ? "PASS" : "FAIL" })
          ),
          el("div", { class: "reason-text" }, renderRedactedText((v.reasons || []).join(" · "))),
          el("div", { class: "mono muted-note", text: (v.artifact_id || "-") + (v.artifact_version ? " v" + v.artifact_version : "") + " · " + (v.artifact_sha256 || "").slice(0, 12) })
        ));
      }
      body.appendChild(el("div", {}, el("h3", { class: "section-title", text: "Task Leases & Verdicts" }), grid));
    }

    if (view.artifacts.length) {
      const artSection = el("div", {}, el("h3", { class: "section-title", text: "Versioned Artifacts & Diffs" }));
      view.artifact_diffs.forEach((diff, idx) => {
        const pre = el("div", { class: "diff-lines" });
        for (const line of diff.lines) {
          let cls = "diff-line";
          if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) cls += " diff-hdr";
          else if (line.startsWith("+")) cls += " diff-add";
          else if (line.startsWith("-")) cls += " diff-del";
          pre.appendChild(el("div", { class: cls, text: line }));
        }
        artSection.appendChild(el("details", { class: "fold", open: idx === 0 },
          el("summary", {},
            el("span", { text: diff.artifact_id + " diff: v" + diff.from_version + " -> v" + diff.to_version }),
            el("span", { class: "muted-note", text: diff.lines.length + " diff lines" })
          ),
          el("div", { class: "fold-body" }, pre)
        ));
      });
      for (const art of view.artifacts) {
        const contentBox = el("div", { class: "mono artifact-body" });
        contentBox.appendChild(renderRedactedText(art.content));
        artSection.appendChild(el("details", { class: "fold" },
          el("summary", {},
            el("span", { text: art.artifact_id + " v" + art.version + " (" + art.author + ")" }),
            el("span", { class: "muted-note", text: art.content_sha256.slice(0, 14) })
          ),
          el("div", { class: "fold-body" },
            art.redaction_count > 0 ? el("div", { class: "artifact-redaction" }, el("span", { class: "chip-redacted", text: art.redaction_count + " secret/contact item(s) redacted on write" })) : null,
            contentBox
          )
        ));
      }
      body.appendChild(artSection);
    }

    panel.replaceChildren(head, body);
  }

  async function verifyActive() {
    if (!state.activeId) return;
    try {
      const res = await apiPost("/api/threads/" + encodeURIComponent(state.activeId) + "/verify", {});
      if (state.activeView) {
        state.activeView.chain_verification = res;
        renderDetail(state.activeView);
      }
      showToast(res.valid ? "Hash chain verified (" + res.checked_entries + " entries)." : "TAMPER DETECTED: " + res.error, !res.valid);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function selectThread(tid) {
    state.activeId = tid;
    try {
      const view = await apiGet("/api/threads/" + encodeURIComponent(tid));
      state.csrf = view.csrf_token;
      state.activeView = view;
      if (state.overview) renderThreadList(state.overview);
      renderDetail(view);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function loadOverview(keepSelection = true) {
    try {
      const ov = await apiGet("/api/overview");
      state.overview = ov;
      state.csrf = ov.csrf_token;
      renderStats(ov);
      if (!keepSelection || !state.activeId || !ov.threads.some((t) => t.thread_id === state.activeId)) {
        const pendingFirst = ov.threads.find((t) => t.status === "needs_approval") || ov.threads[0];
        state.activeId = pendingFirst ? pendingFirst.thread_id : null;
      }
      renderThreadList(ov);
      if (state.activeId) await selectThread(state.activeId);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  const approveDlg = document.getElementById("approveDialog");
  const rejectDlg = document.getElementById("rejectDialog");

  function openApproveModal(view) {
    const lastMsg = view.messages[view.messages.length - 1];
    document.getElementById("approveNextActor").value = lastMsg ? lastMsg.author : "";
    approveDlg.showModal();
  }
  function openRejectModal() {
    rejectDlg.showModal();
  }

  authDlg.addEventListener("close", async () => {
    const val = authDlg.returnValue;
    authDlg.returnValue = "";
    if (val === "save") {
      state.adminToken = document.getElementById("authTokenInput").value.trim();
      if (state.adminToken) sessionStorage.setItem("bb_admin_token", state.adminToken);
      else sessionStorage.removeItem("bb_admin_token");
      await loadOverview(false);
    } else if (val === "clear") {
      state.adminToken = "";
      sessionStorage.removeItem("bb_admin_token");
      showToast("Admin token cleared.");
    }
  });

  approveDlg.addEventListener("close", async () => {
    const val = approveDlg.returnValue;
    approveDlg.returnValue = "";
    if (val !== "confirm" || !state.activeId) return;
    try {
      const payload = {
        reviewer: document.getElementById("approveReviewer").value.trim(),
        extra_turns: parseInt(document.getElementById("approveExtraTurns").value || "6", 10),
        extra_budget_usd: parseFloat(document.getElementById("approveExtraBudget").value || "0"),
        next_actor: document.getElementById("approveNextActor").value.trim() || null,
        note: document.getElementById("approveNote").value.trim(),
      };
      await apiPost("/api/threads/" + encodeURIComponent(state.activeId) + "/approve", payload);
      showToast("Thread approved and reopened.");
      await loadOverview(true);
    } catch (err) {
      showToast("Approve failed: " + err.message, true);
    }
  });

  rejectDlg.addEventListener("close", async () => {
    const val = rejectDlg.returnValue;
    rejectDlg.returnValue = "";
    if (val !== "confirm" || !state.activeId) return;
    try {
      const payload = {
        reviewer: document.getElementById("rejectReviewer").value.trim(),
        note: document.getElementById("rejectNote").value.trim(),
      };
      await apiPost("/api/threads/" + encodeURIComponent(state.activeId) + "/reject", payload);
      showToast("Thread rejected and stopped.");
      await loadOverview(true);
    } catch (err) {
      showToast("Reject failed: " + err.message, true);
    }
  });

  document.getElementById("tokenBtn").addEventListener("click", promptAdminToken);
  document.getElementById("refreshBtn").addEventListener("click", () => loadOverview(true));
  loadOverview(false);
})();
</script>
</body>
</html>
"""
