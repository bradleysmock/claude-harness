"""Integration tests for the secrets gate wiring (ticket 0029).

The suite-ordering and short-circuit tests run unconditionally with mocked scanner
detection. The credential-detection tests build real temporary git worktrees and
are skipped via ``shutil.which`` guards when the scanner binary is absent, so this
file stays green on machines without gitleaks/trufflehog.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

import gates
from gates import secrets
from lib.models import GateError, GateResult

# Assembled from fragments so the AWS-key literal never appears in source.
_AKIA = "AKIA"
# AKIA + 16 chars of [A-Z2-7], no stopword: gitleaks 8.30 reports it as
# aws-access-token (an "EXAMPLE" key is deliberately ignored; ticket 0096 FR-4).
_FAKE_KEY = _AKIA + "QZ7RT4WJ" + "2LXM5VNB"
_AWS_RULE = "aws-access-token"
_LANGUAGES = ["python", "typescript", "go", "rust"]


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), check=True,
                   capture_output=True, text=True)


def _init_repo(root: Path) -> None:
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Test")


def _pass(gate: str) -> GateResult:
    return GateResult(gate=gate, passed=True, errors=[], duration_ms=0)


# ── suite ordering: secrets is index 0 for every language (FR-2, FR-8) ─────────

@pytest.mark.parametrize("language", _LANGUAGES)
def test_secrets_is_first_gate_for_every_language(language, tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "run_secrets_gate", lambda d: _pass("secrets"))
    monkeypatch.setattr(gates, "_language_suite_on_dir",
                        lambda *a, **k: [_pass(language)])
    results = gates.run_suite_on_dir(language, str(tmp_path), fail_fast=False)
    assert results[0].gate == "secrets"
    assert [r.gate for r in results][:2] == ["secrets", language]


def test_failing_secrets_short_circuits_before_language_gates(tmp_path, monkeypatch):
    failing = GateResult(
        gate="secrets", passed=False,
        errors=[GateError(message="leak", file="a.py", line=1, column=None,
                          code="aws-access-token", severity="error")],
        duration_ms=0,
    )
    monkeypatch.setattr(secrets, "run_secrets_gate", lambda d: failing)

    def _boom(*a, **k):  # must never run once secrets has failed in fail-fast mode
        raise AssertionError("language suite ran despite a failing secrets gate")

    monkeypatch.setattr(gates, "_language_suite_on_dir", _boom)
    results = gates.run_suite_on_dir("python", str(tmp_path), fail_fast=True)
    assert len(results) == 1 and results[0].gate == "secrets" and not results[0].passed


def test_tool_missing_opt_out_through_suite(tmp_path, monkeypatch):
    # Suite-level contract: with no scanner and the opt-out set, secrets is the
    # first gate, it passes, and it still carries the TOOL_MISSING signal. (The
    # gate-findings.md *file* write is a unit-level guarantee — proven by the unit
    # suite — because later phases such as dep-audit rewrite the file; see the
    # module-level note in test_0029_secrets_gate.py.)
    monkeypatch.setattr(secrets.shutil, "which", lambda name: None)  # no scanner
    monkeypatch.setenv(secrets._OPT_OUT_ENV, "1")
    monkeypatch.setattr(gates, "_language_suite_on_dir", lambda *a, **k: [_pass("python")])
    results = gates.run_suite_on_dir("python", str(tmp_path), fail_fast=False)
    assert results[0].gate == "secrets" and results[0].passed
    assert any(e.code == "TOOL_MISSING" for e in results[0].errors)


# ── real gitleaks worktree fixtures (skipped when gitleaks absent) ─────────────

_HAS_GITLEAKS = shutil.which("gitleaks") is not None
_HAS_TRUFFLEHOG = shutil.which("trufflehog") is not None


@pytest.mark.skipif(not _HAS_GITLEAKS, reason="gitleaks not installed")
def test_planted_key_blocked_gitleaks(tmp_path):
    _init_repo(tmp_path)
    (tmp_path / "config.py").write_text(f'AWS_KEY = "{_FAKE_KEY}"\n', encoding="utf-8")
    _git(tmp_path, "add", "config.py")
    _git(tmp_path, "commit", "-qm", "add config")
    result = secrets.run_secrets_gate(tmp_path)
    assert not result.passed
    assert any(e.file == "config.py" and e.code == _AWS_RULE for e in result.errors)


@pytest.mark.skipif(not _HAS_GITLEAKS, reason="gitleaks not installed")
def test_allowlist_suppresses_gitleaks(tmp_path):
    _init_repo(tmp_path)
    (tmp_path / "config.py").write_text(f'AWS_KEY = "{_FAKE_KEY}"\n', encoding="utf-8")
    (tmp_path / ".gitleaks.toml").write_text(
        f'[allowlist]\nregexes = ["{_FAKE_KEY}"]\n', encoding="utf-8")
    _git(tmp_path, "add", "config.py", ".gitleaks.toml")
    _git(tmp_path, "commit", "-qm", "add config with allowlist")
    result = secrets.run_secrets_gate(tmp_path)
    assert result.passed


@pytest.mark.skipif(not _HAS_GITLEAKS, reason="gitleaks not installed")
def test_untracked_file_not_flagged_gitleaks(tmp_path):
    _init_repo(tmp_path)
    (tmp_path / "keep.py").write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "keep.py")
    _git(tmp_path, "commit", "-qm", "init")
    # Untracked file with a fake key — must NOT be flagged (FR-7).
    (tmp_path / "untracked.py").write_text(f'AWS_KEY = "{_FAKE_KEY}"\n', encoding="utf-8")
    result = secrets.run_secrets_gate(tmp_path)
    assert result.passed


@pytest.mark.skipif(not _HAS_TRUFFLEHOG, reason="trufflehog not installed")
def test_untracked_file_not_flagged_trufflehog(tmp_path, monkeypatch):
    # Force the trufflehog path even if gitleaks is also installed.
    real_which = shutil.which
    monkeypatch.setattr(secrets.shutil, "which",
                        lambda name: None if name == "gitleaks" else real_which(name))
    _init_repo(tmp_path)
    (tmp_path / "keep.py").write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "keep.py")
    _git(tmp_path, "commit", "-qm", "init")
    (tmp_path / "untracked.py").write_text(f'AWS_KEY = "{_FAKE_KEY}"\n', encoding="utf-8")
    result = secrets.run_secrets_gate(tmp_path)
    assert result.passed  # untracked file excluded from the git ls-files list (FR-7)


# ── ticket 0096: only HEAD's history is scanned ───────────────────────────────

def _commit(root: Path, name: str, text: str, msg: str) -> None:
    (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", name)
    _git(root, "commit", "-qm", msg)


@pytest.mark.skipif(not _HAS_GITLEAKS, reason="gitleaks not installed")
def test_secret_on_another_branch_is_not_scanned(tmp_path):
    _init_repo(tmp_path)
    _commit(tmp_path, "keep.py", "x = 1\n", "init")
    _git(tmp_path, "switch", "-q", "-c", "other")
    _commit(tmp_path, "config.py", f'AWS_KEY = "{_FAKE_KEY}"\n', "secret elsewhere")
    _git(tmp_path, "switch", "-q", "-")
    result = secrets.run_secrets_gate(tmp_path)
    assert result.passed and result.errors == []  # FR-2


@pytest.mark.skipif(not _HAS_GITLEAKS, reason="gitleaks not installed")
def test_secret_removed_later_in_head_history_still_blocks(tmp_path):
    _init_repo(tmp_path)
    _commit(tmp_path, "config.py", f'AWS_KEY = "{_FAKE_KEY}"\n', "add secret")
    _commit(tmp_path, "config.py", "AWS_KEY = None\n", "remove secret")
    result = secrets.run_secrets_gate(tmp_path)
    assert not result.passed  # FR-3
    assert any(e.file == "config.py" and e.code == _AWS_RULE for e in result.errors)


@pytest.mark.skipif(not _HAS_GITLEAKS, reason="gitleaks not installed")
def test_repo_without_commits_does_not_pass(tmp_path):
    _init_repo(tmp_path)
    (tmp_path / "config.py").write_text(f'AWS_KEY = "{_FAKE_KEY}"\n', encoding="utf-8")
    result = secrets.run_secrets_gate(tmp_path)
    assert not result.passed  # FR-5: unborn HEAD fails closed
    assert any(e.code == "TOOL_ERROR" for e in result.errors)
