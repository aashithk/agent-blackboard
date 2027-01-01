"""Write-time scrubbing interface and zero-dependency regex scrubber.

This module is a practical seatbelt, not full data loss prevention (DLP).
See docs/security-limits.md for known limits and how to plug in tools such
as Presidio or detect-secrets behind the Scrubber protocol.
"""

from __future__ import annotations

import re
from typing import Protocol


class Scrubber(Protocol):
    """Protocol for pluggable text scrubbers run before database writes."""

    def scrub(self, text: str) -> tuple[str, int]:
        """Return (scrubbed_text, redaction_count)."""
        ...


_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)(?!\[REDACTED_)[A-Za-z0-9._~+/=-]{8,}")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_KNOWN_TOKEN_RE = re.compile(
    r"\b(?:"
    r"sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{16,}"
    r"|sk_(?:live|test)_[A-Za-z0-9]{16,}"
    r"|gh[pousr]_[A-Za-z0-9_]{16,}"
    r"|github_pat_[A-Za-z0-9_]{16,}"
    r"|AKIA[0-9A-Z]{12,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|pk_(?:live|test)_[A-Za-z0-9]{16,}"
    r"|rk_(?:live|test)_[A-Za-z0-9]{16,}"
    r")\b"
)
# Covers quoted values (including spaces) and unquoted values >= 6 chars.
_ASSIGNED_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret|password|passwd|access[_-]?token|auth[_-]?token|client[_-]?secret|token)"
    r"(\s*[:=]\s*)"
    r"(?:"
    r"([\"'])(?!\[REDACTED_)([^\"'\n]{6,})\3"
    r"|(?!\[REDACTED_)([^\s\"',;}{]{6,})"
    r")"
)
_INTL_PHONE_RE = re.compile(
    r"(?<!\w)\+\d{1,3}[\s.-]?(?:\(\d{1,4}\)[\s.-]?)?(?:\d[\s.-]?){6,12}\d(?!\w)"
)
_PAREN_PHONE_RE = re.compile(r"(?<!\w)\(\d{3}\)[\s.-]?\d{3}[\s.-]?\d{4}(?!\w)")
_SEP_PHONE_RE = re.compile(r"(?<![\w/.-])\d{3}[\s.-]\d{3}[\s.-]\d{4}(?!\w)")


def _redact_assigned(match: re.Match[str]) -> str:
    key = match.group(1)
    sep = match.group(2)
    quote = match.group(3)
    if quote:
        return f"{key}{sep}{quote}[REDACTED_TOKEN]{quote}"
    return f"{key}{sep}[REDACTED_TOKEN]"


class DefaultRegexScrubber:
    """Zero-dependency regex scrubber for contact info and common secrets."""

    def scrub(self, text: str) -> tuple[str, int]:
        if not text:
            return text, 0

        total = 0
        out = text

        def _sub(pattern: re.Pattern[str], repl: object) -> None:
            nonlocal out, total
            out, count = pattern.subn(repl, out)  # type: ignore[arg-type]
            total += count

        _sub(_PEM_BLOCK_RE, "[REDACTED_TOKEN]")
        _sub(_BEARER_RE, r"\1[REDACTED_TOKEN]")
        _sub(_JWT_RE, "[REDACTED_TOKEN]")
        _sub(_KNOWN_TOKEN_RE, "[REDACTED_TOKEN]")
        _sub(_ASSIGNED_SECRET_RE, _redact_assigned)
        _sub(_EMAIL_RE, "[REDACTED_EMAIL]")
        _sub(_INTL_PHONE_RE, "[REDACTED_PHONE]")
        _sub(_PAREN_PHONE_RE, "[REDACTED_PHONE]")
        _sub(_SEP_PHONE_RE, "[REDACTED_PHONE]")

        return out, total
