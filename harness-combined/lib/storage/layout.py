"""Where ticket files sit on disk and the `status.md` field format.

Private to `lib.storage`: everything else asks a backend."""
from __future__ import annotations

from datetime import date
from pathlib import Path

TICKETS_DIR = ".tickets"
COMPLETED = "completed"
#: Untracked home of `local` mode tickets; never a ticket directory itself.
LOCAL = "local"
#: Gitignored cache of `github` mode tickets; likewise never a ticket directory.
GITHUB = "github"
REFINE_MARKER = "refine-touched.md"
#: The review helper's records (ticket 0091); a reopened ticket starts without them.
REVIEW_RECORDS = ("review-record.json", "review-batch.json")


def tickets_root(project: Path) -> Path:
    return project / TICKETS_DIR


def active_dir(project: Path, slug: str) -> Path:
    return project / TICKETS_DIR / slug


def completed_root(project: Path) -> Path:
    return project / TICKETS_DIR / COMPLETED


def completed_dir(project: Path, slug: str) -> Path:
    return completed_root(project) / slug


def join_ticket_dir(worktree: Path, offset: Path, slug: str) -> Path:
    return worktree / offset / TICKETS_DIR / slug


def parse_fields(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            result[key.strip()] = value.strip()
    return result


def rewrite_field(text: str, key: str, value: str) -> str:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith(f"{key}:"):
            lines[i] = f"{key}: {value}"
            break
    else:
        lines.append(f"{key}: {value}")
    return "\n".join(lines) + "\n"


def remove_field(text: str, key: str) -> str:
    return "".join(
        f"{line}\n" for line in text.splitlines() if not line.startswith(f"{key}:")
    )


def stamp_status(text: str, status: str) -> str:
    text = rewrite_field(text, "status", status)
    return rewrite_field(text, "updated", date.today().isoformat())


def local_root(project: Path) -> Path:
    return project / TICKETS_DIR / LOCAL
