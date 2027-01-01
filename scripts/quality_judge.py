"""Plain-human language, link hygiene, secret leak, and doc-vs-code consistency check."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from blackboard.scrubber import DefaultRegexScrubber

DOCS_TO_CHECK = [
    "README.md",
    "docs/competitors.md",
    "docs/reuse.md",
    "docs/security-limits.md",
    "docs/adapter-guide.md",
    "docs/commercial-readiness.md",
    "docs/spec.md",
    "docs/harness.md",
    "docs/heartbeat.md",
    "docs/dreaming.md",
    "docs/youtube-link-plan.md",
    "examples/demo_transcript.md",
]

# Inflected/stem regex patterns for stock LLM, hype, and deck phrasing.
BANNED_PATTERNS = [
    r"\bdelv(?:e|ed|es|ing)\b",
    r"\btapestr(?:y|ies)\b",
    r"\bleverag(?:e|ed|es|ing)\b",
    r"\butiliz(?:e|ed|es|ing)\b",
    r"\bunpack(?:ed|s|ing)?\b",
    r"\bhigh-output\b",
    r"\bworkstreams?\b",
    r"\brisk-tiered\b",
    r"\bcleanly\b",
    r"\bfully delegate\b",
    r"\bsynthesized programmatically\b",
    r"\boriginal editorial work\b",
    r"\bseamless(?:ly)?\b",
    r"\bgame-chang(?:er|ing)\b",
    r"\btransformativ(?:e|ely)\b",
    r"\btransformational\b",
    r"\bparadigms?\b",
    r"\bever-evolving\b",
    r"\bfast-paced\b",
    r"\bdive in\b",
    r"\bwithout further ado\b",
    r"\bat the end of the day\b",
    r"\bin conclusion\b",
    r"\bunderscor(?:e|ed|es|ing)\b",
    r"\bfoster(?:ed|s|ing)?\b",
    r"\belevat(?:e|ed|es|ing)\b",
    r"\bintricat(?:e|ely)\b",
    r"\btestament\b",
    r"\brealms?\b",
    r"\bembark(?:ed|s|ing)?\b",
    r"\bbeacons?\b",
    r"\bsymphon(?:y|ies)\b",
    r"\bunleash(?:ed|es|ing)?\b",
    r"\bmultifaceted\b",
    r"\bnuanc(?:ed|es)\b",
    r"\btrajector(?:y|ies)\b",
    r"\brevolutionar(?:y|ies)\b",
    r"\bbattle-tested\b",
    r"\bcutting-edge\b",
    r"\bholistic\b",
    r"\bstreamlin(?:e|ed|es|ing)\b",
    r"\bempower(?:ed|s|ing)?\b",
    r"\beffortless(?:ly)?\b",
    r"\bhere's the thing\b",
    r"\bscope discipline\b",
    r"\badjacent layer\b",
    r"\bsecurity invariant\b",
    r"\bnovelty verdict\b",
    r"\bclaim carefully\b",
    r"\bpivot decision\b",
    r"\bdual-judge\b",
]

CONTRASTIVE_RE = re.compile(
    r"(?:\bnot just\b.{1,60}\bit(?:'s| is)\b|\bdoesn't just\b|\bnot only\b.{1,120}\bbut also\b|\bmore than (?:a|just)\b)",
    re.I | re.DOTALL,
)
INTERNAL_CODE_RE = re.compile(
    r"\b(?:OT-\d+|AP-\d+|PW-\d+|QA-(?:GOOD|BAD)-\d+|QA-\d+|SEQ\s+\d+|Steps?\s+1\s+to\s+5|prior market notes|L[1-8])\b"
)
BAD_LINK_RE = re.compile(
    r"drive\.google\.com|docs\.google\.com|drive\.usercontent\.google\.com|muse\.ai|linkedin\.com|lnkd\.in",
    re.I,
)
REAL_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@(?!example\.invalid\b|example\.com\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
REL_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
SECRET_PREFIX_RE = re.compile(r"\b(?:sk-proj-|sk-ant-|ghp_|github_pat_|AKIA|AIza)[A-Za-z0-9_-]{12,}\b")


def run_check() -> dict[str, object]:
    score = 10.0
    criticals: list[str] = []
    warnings: list[str] = []

    for rel in DOCS_TO_CHECK:
        path = REPO_ROOT / rel
        if not path.exists():
            criticals.append(f"Missing expected doc: {rel}")
            score -= 2.0
            continue
        text = path.read_text(encoding="utf-8")

        for pat in BANNED_PATTERNS:
            hits = re.findall(pat, text, flags=re.I)
            if hits:
                criticals.append(f"{rel}: banned phrasing {sorted(set(h.lower() for h in hits))}")
                score -= 1.0

        c_hits = CONTRASTIVE_RE.findall(text)
        if c_hits:
            warnings.append(f"{rel}: contrastive negation phrasing ({len(c_hits)} hit(s))")
            score -= 0.5

        em_dashes = text.count("—")
        word_count = max(1, len(text.split()))
        if em_dashes > max(2, word_count // 180):
            warnings.append(f"{rel}: {em_dashes} em-dashes in {word_count} words")
            score -= 0.5

        code_hits = INTERNAL_CODE_RE.findall(text)
        if code_hits:
            criticals.append(f"{rel}: internal label/code leaked ({sorted(set(code_hits))})")
            score -= 2.0

        bad_links = BAD_LINK_RE.findall(text)
        if bad_links:
            criticals.append(f"{rel}: forbidden external link ({sorted(set(bad_links))})")
            score -= 2.0

        emails = REAL_EMAIL_RE.findall(text)
        if emails:
            criticals.append(f"{rel}: non-synthetic email found ({sorted(set(emails))})")
            score -= 2.0

        secret_hits = SECRET_PREFIX_RE.findall(text)
        if secret_hits:
            criticals.append(f"{rel}: literal secret-like token found ({sorted(set(secret_hits))})")
            score -= 2.0

        # Verify relative markdown links resolve.
        for target in REL_LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target_path = (path.parent / target.split("#", 1)[0]).resolve()
            if not target_path.exists():
                criticals.append(f"{rel}: broken relative link '{target}'")
                score -= 1.0

    # README required proof items and limits disclosures.
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    readme_checks = {
        "wedge": r"local-first shared room",
        "test_cmd": r"python3 -m unittest discover -s tests -v",
        "demo_cmd": r"python3 examples/demo\.py",
        "replay_cmd": r"python3 examples/replay\.py",
        "transcript_link": r"examples/demo_transcript\.md",
        "cost_monthly": r"\$\d+.*\/mo",
        "byo_keys": r"\bBYO\b",
        "unofficial_label": r"\bunofficial\b",
        "scrubber_limit": r"seatbelt.*not.*data loss prevention|not full data loss prevention",
        "unsigned_chain_limit": r"unsigned",
        "own_domain": r"https://agentowl\.org",
    }
    for name, pat in readme_checks.items():
        if not re.search(pat, readme, flags=re.I):
            criticals.append(f"README.md missing required item '{name}'")
            score -= 1.0

    # Cross-file consistency: README metrics must match examples/demo_transcript.json.
    transcript_file = REPO_ROOT / "examples" / "demo_transcript.json"
    if transcript_file.exists():
        data = json.loads(transcript_file.read_text(encoding="utf-8"))
        summary = data["summary"]
        v1_verdict = data["threads"]["demo_forward"]["verdicts"][0]
        v1_score_str = f"{v1_verdict['score']}/10"
        if not re.search(rf"(?<!\d){re.escape(v1_score_str)}", readme):
            criticals.append(f"README.md does not match demo draft v1 judge score ({v1_score_str})")
            score -= 2.0
        if f"`{summary['webhook_events_delivered']}` webhook wake events" not in readme:
            criticals.append(
                f"README.md webhook count does not match transcript ({summary['webhook_events_delivered']})"
            )
            score -= 1.0
        if f"`{summary['bidirectional_turns']}` two-way turns" not in readme:
            criticals.append(
                f"README.md two-way turn count does not match transcript ({summary['bidirectional_turns']})"
            )
            score -= 1.0

    # Doc-vs-code check: every inline secret key named in docs/security-limits.md must actually scrub.
    sec_doc = (REPO_ROOT / "docs" / "security-limits.md").read_text(encoding="utf-8")
    scrubber = DefaultRegexScrubber()
    inline_line = next((line for line in sec_doc.splitlines() if "Inline assignments for" in line), "")
    if not inline_line:
        criticals.append("docs/security-limits.md missing 'Inline assignments for' line for scrubber drift check")
        score -= 1.0
    for key in re.findall(r"`([a-z_]+)`", inline_line):
        sample = f"{key}=FAKE_TEST_VALUE_123"
        scrubbed, count = scrubber.scrub(sample)
        if count == 0 or "FAKE_TEST_VALUE_123" in scrubbed:
            criticals.append(f"docs/security-limits.md claims '{key}=' is scrubbed, but DefaultRegexScrubber missed it")
            score -= 2.0

    score = max(0.0, round(score, 2))
    passed = score >= 8.0 and not criticals
    return {
        "score_out_of_10": score,
        "passed": passed,
        "criticals": criticals,
        "warnings": warnings,
        "files_checked": DOCS_TO_CHECK,
    }


def main() -> int:
    result = run_check()
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
