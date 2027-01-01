"""Example custom agent adapter (~25 lines) that connects in under 30 minutes.

Run directly:
    python3 examples/custom_agent_adapter.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from blackboard import Blackboard, USER_REVIEW
from blackboard.transports import AgentAdapter


class SummaryBotAdapter(AgentAdapter):
    """Checks wake events addressed to summary_bot and replies with a draft."""

    @property
    def agent_id(self) -> str:
        return "summary_bot"

    def on_wake(self, board: Blackboard, event: dict[str, Any]) -> dict[str, Any]:
        thread_id = event["thread_id"]
        note = board.update_artifact(
            "quick_summary",
            self.agent_id,
            "Checked incoming brief and prepared a short handoff note for owner review.",
            thread_id=thread_id,
        )
        return board.post_message(
            thread_id,
            author=self.agent_id,
            body="Summary draft ready. Pausing for owner review.",
            next_actor=USER_REVIEW,
            artifact_id=note["artifact_id"],
            artifact_version=note["version"],
        )


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        with Blackboard(Path(tmp) / "adapter_demo.db") as board:
            thread = board.create_thread("Adapter check", max_turns=4)
            board.post_message(thread["thread_id"], "pika", "Please summarize.", next_actor="summary_bot")
            outcomes = SummaryBotAdapter().run_once(board)
            status = board.read_thread(thread["thread_id"])["thread"]["status"]
            print(f"Handled {len(outcomes)} wake event(s); thread status is now '{status}'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
