"""Ticket 0099 — the commit guard's release (FR-8) and its message (FR-9)."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from gh_support import claim, make_repo
from hook_support import load_hook

guard = load_hook("ticket_commit_guard", "0099")


def _run(project: Path, monkeypatch: pytest.MonkeyPatch, capsys, session: str | None) -> tuple[int, str]:
    payload = {"cwd": str(project), **({"session_id": session} if session else {})}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    code = guard.main()
    return code, capsys.readouterr().err


def test_the_message_says_not_to_work_around_another_hook() -> None:
    assert guard.NO_WORKAROUND == (
        "If another hook blocks the commit, stop and report to the lead; do not work around it.")


def test_a_repeated_block_is_released_and_a_change_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys,
) -> None:
    project = make_repo(tmp_path / "repo")
    slug, directory = claim(project)
    (directory / "problem.md").write_text("draft\n")
    code, err = _run(project, monkeypatch, capsys, "s1")
    assert code == 2 and guard.NO_WORKAROUND in err
    code, err = _run(project, monkeypatch, capsys, "s1")
    assert code == 0 and "notice" in err
    (directory / "solution.md").write_text("draft\n")
    assert _run(project, monkeypatch, capsys, "s1")[0] == 2
    assert _run(project, monkeypatch, capsys, None)[0] == 2
    assert _run(project, monkeypatch, capsys, None)[0] == 2
