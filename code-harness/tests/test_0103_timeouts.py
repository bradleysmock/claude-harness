"""Ticket 0103 FR-6: ledger fetches and pushes are bounded, and a timeout is a
clean RuntimeError rather than a hang or a raw subprocess error."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from claim_0103_support import make_repo

from lib import gitio

pytestmark = pytest.mark.usefixtures("reviewed")


def recording(monkeypatch: pytest.MonkeyPatch, fail_on: str | None = None) -> list[tuple]:
    calls: list[tuple] = []
    real = gitio.git

    def git(repo, *args, timeout=None, **kwargs):
        calls.append((args[0], timeout))
        if args[0] == fail_on:
            raise subprocess.TimeoutExpired(["git", "-C", str(repo), *args], timeout)
        return real(repo, *args, timeout=timeout, **kwargs)

    monkeypatch.setattr(gitio, "git", git)
    return calls


def append(repo: Path) -> None:
    gitio.ledger_txn(repo, lambda records: ({"ledger.jsonl": "{}\n"}, None, "chore: x"))


def test_ledger_fetches_and_pushes_carry_timeouts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path / "repo")
    gitio.ensure_ledger(repo)
    calls = recording(monkeypatch)
    append(repo)
    network = [(cmd, t) for cmd, t in calls if cmd in ("fetch", "push")]
    assert ("fetch", gitio.FETCH_TIMEOUT_SECONDS) in network
    assert ("push", gitio.PUSH_TIMEOUT_SECONDS) in network
    assert all(t is not None for _, t in network)


@pytest.mark.parametrize("fail_on", ["fetch", "push"])
def test_a_timeout_is_a_runtime_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_on: str) -> None:
    repo = make_repo(tmp_path / "repo")
    gitio.ensure_ledger(repo)
    recording(monkeypatch, fail_on)
    with pytest.raises(RuntimeError, match=f"git {fail_on} timed out"):
        append(repo)


def test_ensure_ledger_times_out_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path / "repo")
    recording(monkeypatch, "fetch")
    with pytest.raises(RuntimeError, match="ensure_ledger: git fetch timed out"):
        gitio.ensure_ledger(repo)
