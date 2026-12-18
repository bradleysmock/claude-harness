"""Ticket 0088: outside `lib/storage/` and the allow-list below, no shipped
document or source holds a per-ticket path, a branch-ref ticket read, a ticket
git command, or a raw push."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SHIPPED = ("agents", "bin", "commands", "context", "gates", "hooks", "lib", "skills", "validators")
TOP_LEVEL = ("CLAUDE.md",)
SUFFIXES = {".md", ".py", ".sh", ".json", ""}
STORAGE = "lib/storage/"

#: file → why it may keep a matching line, and the exact lines it may keep.
_FALLBACK = "report reader's fallback scan, used only when the engine is unreachable (NFR-1)"
ALLOWED: dict[str, tuple[str, tuple[str, ...]]] = {
    "commands/changelog.md": (_FALLBACK, ("ls .tickets/completed/*/status.md",)),
    "commands/export.md": (_FALLBACK, ('for base in (root, root / "completed"):',)),
    "commands/milestone.md": (
        _FALLBACK, ('for base in (tickets_root, tickets_root / "completed"):',),
    ),
    "commands/ticket-list.md": (
        _FALLBACK, ('base = tickets_root / "completed" if completed else tickets_root',),
    ),
    "lib/ticket.py": (
        "warning text naming the manual command for the lead; the delete itself"
        " goes through gitio.push (ticket 0071)",
        ('_MANUAL_REMOTE_DELETE = "remove it by hand with `git push origin --delete {}` once checked"',),
    ),
    "skills/suggest/eval-fixture.md": (
        "builds a throwaway fixture project; reads no real ticket",
        ("suggest-fixture/",),
    ),
}

#: A directory or file under `.tickets/` that is not a per-ticket artifact.
_SHARED = r"(?:_|\.active|\.ticket\.lock)"

PATTERNS = {
    "per-ticket path": re.compile(
        r"\.tickets/(?!" + _SHARED + r")(?:completed\b|XXXX|YYYY|NNNN|AAAA|BBBB|\d{4}|<|\{|\*|\$)"
        r"|[\"']\.tickets[\"']\s*/(?!\s*[\"']" + _SHARED + r")"
        r"|/\s*[\"']completed[\"']"
    ),
    "branch-ref ticket read": re.compile(
        r"git\b[^\n]*\b(?:show|cat-file|ls-tree)\b[^\n]*(?:\.tickets|status\.md|<ticket-dir>"
        r"|refine-touched|gate-findings|solution\.md|requirements\.md|problem\.md)"
    ),
    "ticket git command": re.compile(
        r"git\b[^\n]*\b(?:add|rm|mv|checkout|restore)\b[^\n]*(?:\.tickets/(?!" + _SHARED + r")"
        r"|<ticket-dir>|status\.md|refine-touched|gate-findings|critic-findings|solution\.md)"
        r"|git\b[^\n]*\bcommit\b[^\n]*chore\(ticket\)"
    ),
    "raw push": re.compile(
        r"\bgit\s+(?:-C\s+\S+\s+)?push\b(?!`? hooks)|[\"']git[\"'][^\n]*[\"']push[\"']"
    ),
}


def _sources() -> list[Path]:
    files = [ROOT / name for name in TOP_LEVEL]
    for directory in SHIPPED:
        files += [
            path for path in (ROOT / directory).rglob("*")
            if path.is_file() and path.suffix in SUFFIXES
            # Tool caches (`.ruff_cache`, `__pycache__`) are not shipped sources.
            and not any(
                part.startswith(".") or part == "__pycache__"
                for part in path.relative_to(ROOT).parts
            )
        ]
    return sorted(p for p in files if not p.relative_to(ROOT).as_posix().startswith(STORAGE))


def _violations(path: Path) -> list[tuple[int, str, str]]:
    rel = path.relative_to(ROOT).as_posix()
    allowed = ALLOWED.get(rel, ("", ()))[1]
    found = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        for label, pattern in PATTERNS.items():
            if pattern.search(line) and not any(snippet in line for snippet in allowed):
                found.append((number, label, line.strip()[:160]))
                break
    return found


def test_only_the_storage_layer_touches_tickets_directly() -> None:
    report = [
        f"{path.relative_to(ROOT).as_posix()}:{number}: {label}: {line}"
        for path in _sources()
        for number, label, line in _violations(path)
    ]
    assert not report, "\n".join(report)


def test_allow_list_entries_are_still_needed() -> None:
    """The list only shrinks: a stale entry fails."""
    stale = []
    for rel, (reason, snippets) in ALLOWED.items():
        assert reason, rel
        text = (ROOT / rel).read_text(encoding="utf-8")
        stale += [f"{rel}: {snippet}" for snippet in snippets if snippet not in text]
    assert not stale, "\n".join(stale)


@pytest.mark.parametrize(
    "line",
    [
        "Read `.tickets/XXXX-<slug>/status.md`.",
        "scan `.tickets/completed/`",
        'root / ".tickets" / slug',
        "git show <branch>:.tickets/x/refine-touched.md",
        "git -C <project> add .tickets/XXXX-<slug>/status.md",
        'git -C <worktree> commit -m "chore(ticket): XXXX approved"',
        "git -C <worktree> push",
        'git(repo, "git", "push")',
    ],
)
def test_patterns_catch_the_old_forms(line: str) -> None:
    assert any(pattern.search(line) for pattern in PATTERNS.values()), line


@pytest.mark.parametrize(
    "line",
    ["load `.tickets/_standards.md`", "echo 'x' > <worktree>/.tickets/.active"],
)
def test_patterns_ignore_shared_files(line: str) -> None:
    assert not any(pattern.search(line) for pattern in PATTERNS.values()), line
