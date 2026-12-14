"""Fail on superseded doc phrases outside decisions.md (quoted history)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

_SKIP_REL = frozenset(
    {
        "docs/decisions.md",
        "docs/amastan-wiring-report.md",
    }
)

FORBIDDEN_PHRASES = (
    "Never wire Goblin as",
    "never `verdict=rbi`",
    "Goblin is **not** Amastan",
    "Do not edit `swg-project`",
)

# Other slices: phrase must stay until fixed; test fails if phrase disappears without removing the entry.
KNOWN_PENDING: dict[str, str] = {
    "docs/api-sketch.md": "never `verdict=rbi`",  # api-sketch slice owner
    "docs/security.md": "never `verdict=rbi`",  # security slice owner
}


def _tracked_markdown() -> list[Path]:
    if not (REPO_ROOT / ".git").exists():
        pytest.skip("not a git work tree — git ls-files is unavailable on plain deploy copies")
    try:
        out = subprocess.check_output(
            ["git", "ls-files", "*.md"],
            cwd=REPO_ROOT,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 128:
            pytest.skip("not a git work tree — git ls-files exited 128")
        raise
    return [REPO_ROOT / line.strip() for line in out.splitlines() if line.strip()]


def _find_phrases(text: str) -> list[str]:
    folded = text.casefold()
    return [p for p in FORBIDDEN_PHRASES if p.casefold() in folded]


def test_no_superseded_phrases_in_tracked_markdown() -> None:
    violations: list[str] = []
    for path in _tracked_markdown():
        rel_s = path.relative_to(REPO_ROOT).as_posix()
        if rel_s in _SKIP_REL:
            continue
        found = _find_phrases(path.read_text(encoding="utf-8"))
        pending = KNOWN_PENDING.get(rel_s)
        for phrase in found:
            if pending and phrase.casefold() == pending.casefold():
                continue
            violations.append(f"{rel_s}: contains {phrase!r}")
    assert not violations, "Superseded doc phrases found:\n" + "\n".join(violations)


def test_known_pending_still_documents_debt() -> None:
    for rel_s, phrase in KNOWN_PENDING.items():
        path = REPO_ROOT / rel_s
        text = path.read_text(encoding="utf-8")
        assert phrase.casefold() in text.casefold(), (
            f"{rel_s}: expected pending phrase {phrase!r} — fix the doc or remove KNOWN_PENDING entry"
        )


def test_decisions_quotes_superseded_phrases() -> None:
    text = (REPO_ROOT / "docs" / "decisions.md").read_text(encoding="utf-8")
    folded = text.casefold()
    for phrase in FORBIDDEN_PHRASES:
        assert phrase.casefold() in folded, f"decisions.md should quote superseded phrase {phrase!r}"