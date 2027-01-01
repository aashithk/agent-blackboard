"""Google Drive snapshot sync transport (stdlib wrapper around the gdrive CLI)."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

from .models import SCHEMA_VERSION, USER_REVIEW, VALID_ACTIONS, ValidationError
from .store import Blackboard, _canonical_json, _sha256_text

GDriveRunner = Callable[[list[str]], str]


def _default_gdrive_runner(args: list[str]) -> str:
    try:
        proc = subprocess.run(
            ["gdrive", *args],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ValidationError("The 'gdrive' CLI binary was not found on PATH.") from exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        raise ValidationError(f"gdrive command failed ({proc.returncode}): {err}")
    return proc.stdout


def _safe_cli_arg(value: str, field_name: str) -> str:
    clean = value.strip()
    if not clean or clean.startswith("-"):
        raise ValidationError(f"Invalid {field_name}: must be non-empty and cannot start with '-'.")
    return clean


def _extract_drive_id(output: str) -> str:
    text = output.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
            for key in ("id", "file_id", "fileId"):
                if isinstance(data.get(key), str) and data[key].strip():
                    return data[key].strip()
        except json.JSONDecodeError:
            pass
    for pat in (
        r'"id"\s*:\s*"([A-Za-z0-9_-]{15,})"',
        r'\bID\s*[:=]\s*([A-Za-z0-9_-]{15,})',
        r'\b([A-Za-z0-9_-]{25,})\b',
    ):
        match = re.search(pat, text)
        if match:
            return match.group(1)
    raise ValidationError(f"Could not parse Drive file ID from gdrive output: {text[:240]}")


def _extract_modified_time(output: str) -> str | None:
    text = output.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
            for key in ("modifiedTime", "modified_time", "updated_at"):
                if isinstance(data.get(key), str) and data[key].strip():
                    return data[key].strip()
        except json.JSONDecodeError:
            pass
    match = re.search(r"(?:modifiedTime|Modified)\s*[:=]\s*([0-9T:.Z+-]+)", text)
    return match.group(1) if match else None


class GoogleDriveSyncTransport:
    """Sync hash-verified blackboard snapshots and conflict-checked peer replies via Drive.

    Uses the local `gdrive` CLI with zero third-party Python dependencies.
    Pass `gdrive_runner` in tests to stub subprocess calls cleanly.
    """

    def __init__(
        self,
        *,
        gdrive_runner: GDriveRunner | None = None,
        signing_key: str | None = None,
    ) -> None:
        self._run: GDriveRunner = gdrive_runner if gdrive_runner is not None else _default_gdrive_runner
        if signing_key is not None and not signing_key.strip():
            raise ValidationError("signing_key cannot be empty or whitespace.")
        self._signing_key: bytes | None = signing_key.encode("utf-8") if signing_key is not None else None

    def _hmac(self, value: str) -> str | None:
        if self._signing_key is None:
            return None
        return hmac.new(self._signing_key, value.encode("utf-8"), hashlib.sha256).hexdigest()

    def build_snapshot(self, board: Blackboard, thread_id: str) -> dict[str, Any]:
        """Build a canonical, hash-verified snapshot envelope for a single thread."""
        snapshot = board.read_thread(thread_id)
        if not snapshot["chain_verification"]["valid"]:
            raise ValidationError(
                f"Refusing to export tampered thread {thread_id}: {snapshot['chain_verification'].get('error')}"
            )
        artifacts_by_key: dict[str, dict[str, Any]] = {}
        for art in board.list_artifacts(thread_id=thread_id):
            artifacts_by_key[f"{art['artifact_id']}@{art['version']}"] = art
        for msg in snapshot["messages"]:
            if msg["artifact_id"] is not None:
                key = f"{msg['artifact_id']}@{msg['artifact_version']}"
                if key not in artifacts_by_key:
                    artifacts_by_key[key] = board.read_artifact(msg["artifact_id"], msg["artifact_version"])

        messages = snapshot["messages"]
        last_msg = messages[-1] if messages else None
        thread = snapshot["thread"]
        pending_approvals = [
            {
                "thread_id": thread["thread_id"],
                "title": thread["title"],
                "approval_reason": thread["approval_reason"],
            }
        ] if thread["status"] == "needs_approval" else []

        body = {
            "schema_version": SCHEMA_VERSION,
            "thread": thread,
            "messages": messages,
            "verdicts": snapshot["verdicts"],
            "approvals": snapshot["approvals"],
            "tasks": board.list_tasks(thread_id=thread_id),
            "artifacts": sorted(artifacts_by_key.values(), key=lambda a: (a["artifact_id"], int(a["version"]))),
            "head_hash": thread["head_hash"],
            "next_actor": last_msg["next_actor"] if last_msg else None,
            "pending_approvals": pending_approvals,
            "chain_verification": snapshot["chain_verification"],
        }
        body_hash = _sha256_text(_canonical_json(body))
        envelope: dict[str, Any] = {**body, "envelope_sha256": body_hash}
        sig = self._hmac(body_hash)
        if sig is not None:
            envelope["envelope_hmac_sha256"] = sig
        return envelope

    def verify_snapshot(self, envelope: dict[str, Any], *, require_signature: bool = False) -> dict[str, Any]:
        """Verify outer SHA-256 hash (and optional HMAC-SHA256) of a pulled snapshot."""
        if not isinstance(envelope, dict):
            raise ValidationError("Snapshot envelope must be a JSON object.")
        expected_sha = envelope.get("envelope_sha256")
        if not isinstance(expected_sha, str) or not expected_sha:
            raise ValidationError("Snapshot envelope is missing envelope_sha256.")
        expected_sig = envelope.get("envelope_hmac_sha256")
        body = {
            k: v for k, v in envelope.items() if k not in ("envelope_sha256", "envelope_hmac_sha256")
        }
        actual_sha = _sha256_text(_canonical_json(body))
        if not hmac.compare_digest(actual_sha, expected_sha):
            raise ValidationError("Snapshot envelope SHA-256 mismatch (tampered or corrupted).")

        if self._signing_key is not None:
            computed_sig = self._hmac(actual_sha) or ""
            if not isinstance(expected_sig, str) or not hmac.compare_digest(expected_sig, computed_sig):
                raise ValidationError("Snapshot envelope HMAC signature invalid or missing.")
        elif require_signature:
            raise ValidationError("Snapshot signature verification requested, but signing_key is not set.")
        return envelope

    def export_snapshot(
        self,
        board: Blackboard,
        thread_id: str,
        *,
        local_path: str | Path,
        drive_file_id: str | None = None,
        parent_folder_id: str | None = None,
    ) -> dict[str, Any]:
        """Write canonical snapshot to disk, push to Drive, and read back metadata."""
        envelope = self.build_snapshot(board, thread_id)
        out_path = Path(local_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(envelope, indent=2, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8")

        if drive_file_id:
            safe_fid = _safe_cli_arg(drive_file_id, "drive_file_id")
            self._run(["mutate", "update", safe_fid, str(out_path)])
            file_id = safe_fid
        else:
            cmd = ["mutate", "upload", str(out_path)]
            if parent_folder_id:
                cmd.extend(["--parent", _safe_cli_arg(parent_folder_id, "parent_folder_id")])
            upload_out = self._run(cmd)
            file_id = _extract_drive_id(upload_out)

        info_out = self._run(["readonly", "info", file_id, "--json"])
        modified_time = _extract_modified_time(info_out)
        return {
            "drive_file_id": file_id,
            "modified_time": modified_time,
            "envelope_sha256": envelope["envelope_sha256"],
            "envelope_hmac_sha256": envelope.get("envelope_hmac_sha256"),
            "head_hash": envelope["head_hash"],
            "local_path": str(out_path),
        }

    def pull_snapshot(
        self,
        drive_file_id: str,
        *,
        local_path: str | Path,
        require_signature: bool = False,
    ) -> dict[str, Any]:
        """Download a snapshot JSON from Drive and verify its SHA-256 (and optional HMAC)."""
        safe_fid = _safe_cli_arg(drive_file_id, "drive_file_id")
        out_path = Path(local_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        self._run(["readonly", "download", safe_fid, "--out", str(out_path)])
        try:
            envelope = json.loads(out_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValidationError(f"Failed to parse snapshot JSON from {out_path}: {exc}") from exc
        return self.verify_snapshot(envelope, require_signature=require_signature)

    def ingest_peer_reply(self, board: Blackboard, reply_payload: dict[str, Any]) -> dict[str, Any]:
        """Validate and commit a remote peer agent reply against the current head_hash.

        Rejects stale replies whose `in_reply_to_hash` does not match the thread's
        current `head_hash`, preventing silent overwrites in shared-folder workflows.
        """
        if not isinstance(reply_payload, dict):
            raise ValidationError("Peer reply payload must be a JSON object.")

        thread_id = reply_payload.get("thread_id")
        author = reply_payload.get("author")
        in_reply_to = reply_payload.get("in_reply_to_hash")
        body = reply_payload.get("body")
        next_actor = reply_payload.get("next_actor")
        action_type = str(reply_payload.get("action_type", "handoff")).strip().lower()
        cost_usd = reply_payload.get("cost_usd", 0.0)

        for field_name, value in (
            ("thread_id", thread_id),
            ("author", author),
            ("in_reply_to_hash", in_reply_to),
            ("body", body),
            ("next_actor", next_actor),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValidationError(f"Peer reply missing required string field '{field_name}'.")

        if action_type not in VALID_ACTIONS:
            raise ValidationError(f"Unknown peer reply action_type '{action_type}'.")

        snapshot = board.read_thread(thread_id.strip())
        thread = snapshot["thread"]
        if thread["status"] != "open":
            raise ValidationError(f"Cannot ingest reply into thread {thread_id} (status={thread['status']}).")
        if thread["head_hash"] != in_reply_to.strip():
            raise ValidationError(
                f"Stale peer reply rejected: in_reply_to_hash '{in_reply_to}' does not match "
                f"current head_hash '{thread['head_hash']}'."
            )

        # Optional artifact update
        created_artifact: dict[str, Any] | None = None
        art_id: str | None = reply_payload.get("artifact_id")
        art_ver: int | None = reply_payload.get("artifact_version")
        inline_art = reply_payload.get("artifact")
        if inline_art is not None:
            if not isinstance(inline_art, dict):
                raise ValidationError("Peer reply 'artifact' must be an object.")
            inline_id = inline_art.get("artifact_id")
            inline_content = inline_art.get("content")
            if not isinstance(inline_id, str) or not inline_id.strip():
                raise ValidationError("Peer reply artifact.artifact_id is required.")
            if not isinstance(inline_content, str):
                raise ValidationError("Peer reply artifact.content must be a string.")
            created_artifact = board.update_artifact(
                inline_id.strip(),
                author.strip(),
                inline_content,
                thread_id=thread_id.strip(),
            )
            art_id = created_artifact["artifact_id"]
            art_ver = created_artifact["version"]

        # Optional independent verdict
        created_verdict: dict[str, Any] | None = None
        verdict_id: int | None = None
        verdict_spec = reply_payload.get("verdict")
        if verdict_spec is not None:
            if not isinstance(verdict_spec, dict):
                raise ValidationError("Peer reply 'verdict' must be an object.")
            v_art_id = verdict_spec.get("artifact_id", art_id)
            v_art_ver = verdict_spec.get("artifact_version", art_ver)
            created_verdict = board.record_verdict(
                thread_id.strip(),
                author.strip(),
                bool(verdict_spec.get("passed")),
                float(verdict_spec.get("score", 0.0)),
                verdict_spec.get("reasons", []),
                artifact_id=v_art_id,
                artifact_version=v_art_ver,
            )
            verdict_id = created_verdict["verdict_id"]
            if art_id is None and v_art_id is not None:
                art_id = v_art_id
                art_ver = v_art_ver

        # Optional task completion
        completed_task: dict[str, Any] | None = None
        task_spec = reply_payload.get("task_completion")
        if task_spec is not None:
            if not isinstance(task_spec, dict):
                raise ValidationError("Peer reply 'task_completion' must be an object.")
            t_id = task_spec.get("task_id")
            l_tok = task_spec.get("lease_token")
            if not isinstance(t_id, str) or not t_id.strip() or not isinstance(l_tok, str) or not l_tok.strip():
                raise ValidationError("Peer reply task_completion requires non-empty task_id and lease_token.")
            completed_task = board.complete_task(
                t_id.strip(),
                author.strip(),
                lease_token=l_tok.strip(),
                result_artifact_id=art_id,
                result_artifact_version=art_ver,
            )

        msg = board.post_message(
            thread_id.strip(),
            author.strip(),
            body.strip(),
            next_actor.strip() if next_actor.strip() != USER_REVIEW else USER_REVIEW,
            action_type=action_type,
            artifact_id=art_id,
            artifact_version=art_ver,
            judge_verdict_id=verdict_id,
            cost_usd=cost_usd,
        )
        return {
            "artifact": created_artifact,
            "verdict": created_verdict,
            "task": completed_task,
            "message": msg,
        }
