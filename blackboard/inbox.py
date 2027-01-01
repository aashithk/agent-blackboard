"""Human approval inbox (not exposed over MCP)."""

from __future__ import annotations

from typing import Any

from .store import Blackboard


class ApprovalInbox:
    """Inspect paused threads and record human approve or reject decisions."""

    def __init__(self, board: Blackboard) -> None:
        self.board = board

    def list_pending(self) -> list[dict[str, Any]]:
        """List every thread currently waiting in needs_approval state."""
        items: list[dict[str, Any]] = []
        for thread in self.board.list_threads(status="needs_approval"):
            snapshot = self.board.read_thread(thread["thread_id"])
            latest_msg = snapshot["messages"][-1] if snapshot["messages"] else None
            matched_verdict = None
            if latest_msg and latest_msg["artifact_id"] is not None:
                for v in reversed(snapshot["verdicts"]):
                    if (
                        v["artifact_id"] == latest_msg["artifact_id"]
                        and v["artifact_sha256"] == latest_msg["artifact_sha256"]
                    ):
                        matched_verdict = v
                        break
            items.append(
                {
                    "thread_id": thread["thread_id"],
                    "title": thread["title"],
                    "approval_reason": thread["approval_reason"],
                    "turns": thread["turns"],
                    "max_turns": thread["max_turns"],
                    "spent_usd": thread["spent_usd"],
                    "budget_usd": thread["budget_usd"],
                    "latest_artifact_id": latest_msg["artifact_id"] if latest_msg else None,
                    "latest_artifact_version": latest_msg["artifact_version"] if latest_msg else None,
                    "latest_artifact_sha256": latest_msg["artifact_sha256"] if latest_msg else None,
                    "latest_verdict": (
                        {
                            "verdict_id": matched_verdict["verdict_id"],
                            "judge_id": matched_verdict["judge_id"],
                            "passed": matched_verdict["passed"],
                            "score": matched_verdict["score"],
                        }
                        if matched_verdict
                        else None
                    ),
                    "chain_valid": snapshot["chain_verification"]["valid"],
                }
            )
        return items

    def inspect(self, thread_id: str) -> dict[str, Any]:
        """Return full messages, verdicts, approvals, and chain verification."""
        return self.board.read_thread(thread_id)

    def approve(
        self,
        thread_id: str,
        reviewer: str,
        *,
        note: str = "",
        extra_turns: int = 6,
        extra_budget_usd: float = 0.0,
        next_actor: str | None = None,
    ) -> dict[str, Any]:
        return self.board.approve_thread(
            thread_id,
            reviewer,
            note=note,
            extra_turns=extra_turns,
            extra_budget_usd=extra_budget_usd,
            next_actor=next_actor,
        )

    def reject(self, thread_id: str, reviewer: str, *, note: str = "") -> dict[str, Any]:
        return self.board.reject_thread(thread_id, reviewer, note=note)
