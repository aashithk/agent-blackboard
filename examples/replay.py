"""Independent replay verifier for demo_transcript.json.

Recomputes every SHA-256 artifact hash, spent_usd total, and hash-chain link
(messages, verdicts, and approvals) from scratch with zero imports from
blackboard.store.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

GENESIS_HASH = "GENESIS"


def _canonical_json(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _message_entry_hash(prev_hash: str, row: dict[str, Any]) -> str:
    return _sha256_text(
        _canonical_json(
            {
                "kind": "message",
                "prev_hash": prev_hash,
                "chain_seq": int(row["chain_seq"]),
                "thread_id": row["thread_id"],
                "turn_number": int(row["turn_number"]),
                "author": row["author"],
                "body": row["body"],
                "next_actor": row["next_actor"],
                "action_type": row["action_type"],
                "artifact_id": row["artifact_id"],
                "artifact_version": row["artifact_version"],
                "artifact_sha256": row["artifact_sha256"],
                "judge_verdict_id": row["judge_verdict_id"],
                "cost_usd": round(float(row["cost_usd"]), 8),
                "status_after": row["status_after"],
                "schema_version": row["schema_version"],
            }
        )
    )


def _verdict_entry_hash(prev_hash: str, row: dict[str, Any]) -> str:
    reasons = row["reasons"] if "reasons" in row else json.loads(row["reasons_json"])
    return _sha256_text(
        _canonical_json(
            {
                "kind": "verdict",
                "prev_hash": prev_hash,
                "chain_seq": int(row["chain_seq"]),
                "thread_id": row["thread_id"],
                "judge_id": row["judge_id"],
                "artifact_id": row["artifact_id"],
                "artifact_version": row["artifact_version"],
                "artifact_sha256": row["artifact_sha256"],
                "passed": bool(row["passed"]),
                "score": round(float(row["score"]), 4),
                "reasons": list(reasons),
            }
        )
    )


def _approval_entry_hash(prev_hash: str, row: dict[str, Any]) -> str:
    return _sha256_text(
        _canonical_json(
            {
                "kind": "approval",
                "prev_hash": prev_hash,
                "chain_seq": int(row["chain_seq"]),
                "thread_id": row["thread_id"],
                "decision": row["decision"],
                "reviewer": row["reviewer"],
                "note": row["note"],
                "extra_turns": int(row["extra_turns"]),
                "extra_budget_usd": round(float(row["extra_budget_usd"]), 8),
                "next_actor": row["next_actor"],
                "status_after": row["status_after"],
            }
        )
    )


def verify_transcript(data: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []

    artifact_hashes: dict[tuple[str, int], str] = {}
    for key, art in data.get("artifacts", {}).items():
        actual = _sha256_text(art["content"])
        if actual != art["content_sha256"]:
            errors.append(f"Artifact {key} content_sha256 mismatch.")
        artifact_hashes[(art["artifact_id"], int(art["version"]))] = actual

    for tid, snapshot in data.get("threads", {}).items():
        messages = snapshot.get("messages", [])
        verdicts = snapshot.get("verdicts", [])
        approvals = snapshot.get("approvals", [])

        combined: list[tuple[int, str, dict[str, Any]]] = []
        for m in messages:
            combined.append((int(m["chain_seq"]), "message", m))
        for v in verdicts:
            combined.append((int(v["chain_seq"]), "verdict", v))
        for a in approvals:
            combined.append((int(a["chain_seq"]), "approval", a))
        combined.sort(key=lambda item: item[0])

        prev = GENESIS_HASH
        for seq, (actual_seq, kind, row) in enumerate(combined, start=1):
            if actual_seq != seq:
                errors.append(f"{tid}: sequence gap at {seq} (got {actual_seq}).")
                break
            if row["prev_hash"] != prev:
                errors.append(f"{tid}: prev_hash mismatch at seq {seq}.")
                break
            if kind == "message":
                recomputed = _message_entry_hash(prev, row)
                if row["artifact_id"] is not None:
                    if row["artifact_version"] is None:
                        errors.append(f"{tid}: missing artifact_version at seq {seq}.")
                    else:
                        art_key = (row["artifact_id"], int(row["artifact_version"]))
                        if art_key not in artifact_hashes:
                            errors.append(f"{tid}: missing artifact {art_key} referenced by message at seq {seq}.")
                        elif artifact_hashes[art_key] != row["artifact_sha256"]:
                            errors.append(f"{tid}: artifact hash mismatch for {art_key} at seq {seq}.")
            elif kind == "verdict":
                recomputed = _verdict_entry_hash(prev, row)
                if row["artifact_id"] is not None:
                    if row["artifact_version"] is None:
                        errors.append(f"{tid}: missing verdict artifact_version at seq {seq}.")
                    else:
                        art_key = (row["artifact_id"], int(row["artifact_version"]))
                        if art_key not in artifact_hashes:
                            errors.append(f"{tid}: missing artifact {art_key} referenced by verdict at seq {seq}.")
                        elif artifact_hashes[art_key] != row["artifact_sha256"]:
                            errors.append(f"{tid}: verdict artifact hash mismatch for {art_key} at seq {seq}.")
            else:
                recomputed = _approval_entry_hash(prev, row)

            if row["entry_hash"] != recomputed:
                errors.append(f"{tid}: entry_hash mismatch for {kind} at seq {seq}.")
                break
            prev = recomputed

        thread = snapshot["thread"]
        expected_spent = round(sum(float(m["cost_usd"]) for m in messages), 8)
        if round(float(thread["spent_usd"]), 8) != expected_spent:
            errors.append(f"{tid}: spent_usd mismatch (thread={thread['spent_usd']}, sum={expected_spent}).")
        if int(thread["turns"]) != len(messages):
            errors.append(f"{tid}: turns count mismatch (thread={thread['turns']}, messages={len(messages)}).")
        if int(thread["chain_seq"]) != len(combined):
            errors.append(f"{tid}: chain_seq mismatch (thread={thread['chain_seq']}, entries={len(combined)}).")
        if thread["head_hash"] != prev:
            errors.append(f"{tid}: head_hash mismatch.")

    return not errors, errors


def main(argv: list[str] | None = None) -> int:
    path = Path(argv[0]) if argv else Path(__file__).resolve().parent / "demo_transcript.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    ok, errors = verify_transcript(data)
    if ok:
        print(f"REPLAY OK: {len(data.get('threads', {}))} threads and {len(data.get('artifacts', {}))} artifacts verified.")
        return 0
    for err in errors:
        print(f"REPLAY FAIL: {err}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
