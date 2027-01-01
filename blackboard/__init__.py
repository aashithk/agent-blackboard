"""Agent Blackboard: local-first proof-carrying handoffs for AI agents."""

from .judge import JudgeGate, evaluate_deliverable_rules
from .models import (
    ApprovalError,
    BlackboardError,
    GENESIS_HASH,
    JUDGE_GATED_ACTIONS,
    JudgeGateError,
    LeaseError,
    NotFoundError,
    RESTRICTED_ACTIONS,
    SCHEMA_VERSION,
    TaskAlreadyClaimedError,
    ThreadNotOpenError,
    USER_REVIEW,
    ValidationError,
)
from .scrubber import DefaultRegexScrubber, Scrubber
from .store import Blackboard

__all__ = [
    "ApprovalError",
    "Blackboard",
    "BlackboardError",
    "DefaultRegexScrubber",
    "GENESIS_HASH",
    "JUDGE_GATED_ACTIONS",
    "JudgeGate",
    "JudgeGateError",
    "LeaseError",
    "NotFoundError",
    "RESTRICTED_ACTIONS",
    "SCHEMA_VERSION",
    "Scrubber",
    "TaskAlreadyClaimedError",
    "ThreadNotOpenError",
    "USER_REVIEW",
    "ValidationError",
    "evaluate_deliverable_rules",
]
