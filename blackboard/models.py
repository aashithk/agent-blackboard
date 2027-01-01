"""Shared constants and typed errors for Agent Blackboard."""

SCHEMA_VERSION = "1.0"
USER_REVIEW = "USER_REVIEW"
GENESIS_HASH = "GENESIS"
RESTRICTED_ACTIONS = frozenset({"spend", "publish", "push_code"})
JUDGE_GATED_ACTIONS = frozenset({"deliverable", "spend", "publish", "push_code"})
VALID_ACTIONS = frozenset({"handoff", "question", "answer", "deliverable", "spend", "publish", "push_code"})


class BlackboardError(Exception):
    """Base error for all blackboard rule violations."""


class ValidationError(BlackboardError):
    """Raised when input violates protocol or safety rules."""


class NotFoundError(BlackboardError):
    """Raised when a requested thread, artifact, or task does not exist."""


class ThreadNotOpenError(BlackboardError):
    """Raised when attempting to write to a paused, rejected, or closed thread."""


class TaskAlreadyClaimedError(BlackboardError):
    """Raised when claiming a task that holds an active unexpired lease."""


class LeaseError(BlackboardError):
    """Raised when completing or renewing a task without a valid active lease."""


class JudgeGateError(BlackboardError):
    """Raised when a deliverable handoff lacks a passing independent verdict."""


class ApprovalError(BlackboardError):
    """Raised when an approval or rejection action is invalid for the thread state."""
