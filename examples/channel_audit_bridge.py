"""Generic live YouTube RSS + website audit bridge for Agent Blackboard (zero mocks).

Reads any public YouTube channel Atom feed and an optional live site URL,
checks titles and descriptions against caller-supplied search-phrase and
forbidden-domain rules, commits verified artifacts into a local SQLite
blackboard over MCP stdio, and optionally syncs the hash-verified snapshot
to Google Drive via the local `gdrive` CLI.

Example:
    python3 examples/channel_audit_bridge.py \\
      --channel-id UC_YOUR_CHANNEL_ID \\
      --site-url https://example.com \\
      --search-phrase "tutorial for beginners" \\
      --suffix-pattern " | Channel Name" \\
      --db /tmp/channel_audit.db
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from blackboard import Blackboard
from blackboard.drive_sync import GoogleDriveSyncTransport

ATOM_NS = {
    "a": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "m": "http://search.yahoo.com/mrss/",
}
_CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{10,40}$")


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"URL must use http:// or https://: {url}")
    return url


def fetch_channel_feed(channel_id: str, *, timeout: int = 20) -> list[dict[str, Any]]:
    if not _CHANNEL_ID_RE.match(channel_id):
        raise ValueError(f"Invalid YouTube channel ID format: {channel_id}")
    url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    req = urllib.request.Request(url, headers={"User-Agent": "agent-blackboard-audit/0.2"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        xml_bytes = resp.read()
    root = ET.fromstring(xml_bytes)
    videos: list[dict[str, Any]] = []
    for entry in root.findall("a:entry", ATOM_NS):
        video_id = entry.findtext("yt:videoId", "", ATOM_NS).strip()
        title = entry.findtext("a:title", "", ATOM_NS).strip()
        published = entry.findtext("a:published", "", ATOM_NS).strip()
        desc = entry.findtext(".//m:description", "", ATOM_NS) or ""
        stats = entry.find(".//m:statistics", ATOM_NS)
        views = int(stats.attrib.get("views", "0")) if stats is not None else 0
        videos.append(
            {
                "video_id": video_id,
                "title": title,
                "published": published,
                "views": views,
                "description": desc,
            }
        )
    return videos


def audit_videos(
    videos: list[dict[str, Any]],
    *,
    search_phrases: list[str],
    suffix_patterns: list[str],
    forbidden_domains: list[str],
) -> dict[str, Any]:
    phrases_low = [p.lower() for p in search_phrases if p.strip()]
    suffixes_low = [s.lower() for s in suffix_patterns if s.strip()]
    domains_low = [d.lower() for d in forbidden_domains if d.strip()]

    findings: list[dict[str, Any]] = []
    for v in videos:
        title_low = v["title"].lower()
        non_empty_lines = [line.strip() for line in v["description"].splitlines() if line.strip()]
        first_two = " ".join(non_empty_lines[:2]).lower()
        issues: list[str] = []

        if suffixes_low and any(s in title_low for s in suffixes_low):
            issues.append("suffix_bloat_in_title")
        if phrases_low and not any(p in title_low for p in phrases_low):
            issues.append("missing_search_phrase_in_title")
        if phrases_low and not any(p in first_two for p in phrases_low):
            issues.append("missing_search_phrase_in_first_two_lines")
        for domain in domains_low:
            if domain in v["description"].lower():
                issues.append(f"forbidden_domain:{domain}")

        if issues:
            findings.append(
                {
                    "video_id": v["video_id"],
                    "title": v["title"],
                    "views": v["views"],
                    "published": v["published"][:10],
                    "issues": issues,
                    "first_two_lines": " | ".join(non_empty_lines[:2])[:180],
                }
            )
    return {
        "total_videos_checked": len(videos),
        "videos_with_findings": len(findings),
        "findings": findings,
    }


def audit_site(
    site_url: str,
    *,
    watch_terms: list[str],
    forbidden_domains: list[str],
    timeout: int = 20,
) -> dict[str, Any]:
    safe_url = _validate_http_url(site_url)
    req = urllib.request.Request(safe_url, headers={"User-Agent": "agent-blackboard-audit/0.2"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        html = resp.read().decode("utf-8", errors="replace")
        status = int(resp.status)
    term_counts = {term: len(re.findall(re.escape(term), html, re.I)) for term in watch_terms}
    bad_links = [d for d in forbidden_domains if d.lower() in html.lower()]
    return {
        "site_url": safe_url,
        "http_status": status,
        "html_bytes": len(html),
        "term_counts": term_counts,
        "forbidden_domains": bad_links,
    }


class _MCPSubprocessClient:
    def __init__(self, db_path: Path, *, signing_key_env: str = "BLACKBOARD_SIGNING_KEY") -> None:
        cmd = [
            sys.executable,
            "-m",
            "blackboard.mcp_server",
            "--db",
            str(db_path),
            "--signing-key-env",
            signing_key_env,
        ]
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=str(REPO_ROOT),
        )
        self._id = 1
        self.request("initialize", {"clientInfo": {"name": "live-channel-bridge"}})
        self.notify("notifications/initialized")

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params or {}}) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin and self.proc.stdout
        req_id = self._id
        self._id += 1
        self.proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}) + "\n"
        )
        self.proc.stdin.flush()
        raw = self.proc.stdout.readline()
        if not raw:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"MCP server closed unexpectedly: {err}")
        return json.loads(raw)

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        res = self.request("tools/call", {"name": name, "arguments": args})["result"]
        if res.get("isError"):
            raise RuntimeError(f"MCP tool {name} failed: {res['structuredContent']}")
        return res["structuredContent"]

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=5)
        if self.proc.stdout:
            self.proc.stdout.close()
        if self.proc.stderr:
            self.proc.stderr.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Live YouTube RSS + site audit bridge for Agent Blackboard.")
    parser.add_argument("--channel-id", required=True, help="Public YouTube channel ID (UC...).")
    parser.add_argument("--site-url", default=None, help="Optional http(s) site URL to inspect.")
    parser.add_argument("--search-phrase", action="append", default=[], help="Required search phrase (repeatable).")
    parser.add_argument("--suffix-pattern", action="append", default=[], help="Disallowed title suffix (repeatable).")
    parser.add_argument("--forbidden-domain", action="append", default=[], help="Forbidden link domain (repeatable).")
    parser.add_argument("--watch-term", action="append", default=[], help="HTML term to count on --site-url.")
    parser.add_argument("--db", required=True, help="Path to SQLite blackboard database.")
    parser.add_argument("--thread-id", default="live_channel_audit")
    parser.add_argument("--signing-key-env", default="BLACKBOARD_SIGNING_KEY")
    parser.add_argument("--out-json", default=None, help="Optional path to save audit JSON.")
    parser.add_argument("--sync-drive", action="store_true", help="Push hash-verified snapshot via gdrive CLI.")
    parser.add_argument("--drive-file-id", default=os.environ.get("BLACKBOARD_DRIVE_FILE_ID"))
    parser.add_argument("--drive-folder-id", default=os.environ.get("BLACKBOARD_DRIVE_FOLDER_ID"))
    parser.add_argument("--snapshot-out", default="/tmp/channel_blackboard_snapshot.json")
    args = parser.parse_args()

    videos = fetch_channel_feed(args.channel_id)
    yt_audit = audit_videos(
        videos,
        search_phrases=args.search_phrase,
        suffix_patterns=args.suffix_pattern,
        forbidden_domains=args.forbidden_domain,
    )
    site_audit = (
        audit_site(args.site_url, watch_terms=args.watch_term, forbidden_domains=args.forbidden_domain)
        if args.site_url
        else None
    )
    report: dict[str, Any] = {"youtube": yt_audit, "site": site_audit}

    if args.out_json:
        Path(args.out_json).write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")

    db_path = Path(args.db)
    signing_key = os.environ.get(args.signing_key_env) or None
    client = _MCPSubprocessClient(db_path, signing_key_env=args.signing_key_env)
    try:
        try:
            client.call_tool("read_thread", {"thread_id": args.thread_id})
        except RuntimeError:
            client.call_tool(
                "create_thread",
                {
                    "thread_id": args.thread_id,
                    "title": f"Live channel audit: {args.channel_id}",
                    "max_turns": 12,
                    "budget_usd": 0.50,
                    "requires_judge_pass": True,
                },
            )
        art = client.call_tool(
            "update_artifact",
            {
                "artifact_id": "live_channel_audit_report",
                "author": "auditor",
                "content": json.dumps(report, indent=2, ensure_ascii=True),
                "thread_id": args.thread_id,
            },
        )
        site_note = f"site HTTP {site_audit['http_status']}" if site_audit else "no site check"
        summary_msg = (
            f"Live audit completed: {yt_audit['total_videos_checked']} videos checked, "
            f"{yt_audit['videos_with_findings']} with findings; {site_note}."
        )
        client.call_tool(
            "post_message",
            {
                "thread_id": args.thread_id,
                "author": "auditor",
                "body": summary_msg,
                "next_actor": "publisher",
                "artifact_id": art["artifact_id"],
                "artifact_version": art["version"],
            },
        )
    finally:
        client.close()

    sync_meta = None
    if args.sync_drive:
        with Blackboard(db_path, signing_key=signing_key) as board:
            sync = GoogleDriveSyncTransport(signing_key=signing_key)
            sync_meta = sync.export_snapshot(
                board,
                args.thread_id,
                local_path=args.snapshot_out,
                drive_file_id=args.drive_file_id,
                parent_folder_id=args.drive_folder_id,
            )

    out = {
        "thread_id": args.thread_id,
        "artifact_sha256": art["content_sha256"],
        "report_sha256": hashlib.sha256(json.dumps(report, sort_keys=True).encode("utf-8")).hexdigest(),
        "videos_checked": yt_audit["total_videos_checked"],
        "videos_with_findings": yt_audit["videos_with_findings"],
        "drive_sync": sync_meta,
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
