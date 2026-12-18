"""Ticket 0095: the directory-mode pytest gate can run across xdist workers."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

import gates._baseline as bl
import gates.python as pymod
from gates import GateTimeoutConfig, ProcessResult
from lib import server

ROOT = Path(__file__).resolve().parent.parent
SHA = "a" * 40


def _config(tmp_path: Path, body: str) -> GateTimeoutConfig:
    path = tmp_path / ".harness.toml"
    path.write_text(body, encoding="utf-8")
    return GateTimeoutConfig.load(path)


# ── FR-1: parsing test_workers ───────────────────────────────────────────────

@pytest.mark.parametrize(("raw", "expected"), [('"auto"', "auto"), ("4", 4)])
def test_valid_test_workers_parse(tmp_path: Path, raw: str, expected: object) -> None:
    assert _config(tmp_path, f"test_workers = {raw}\n").test_workers == expected


def test_absent_test_workers_is_none(tmp_path: Path) -> None:
    assert _config(tmp_path, "test_timeout_seconds = 60\n").test_workers is None


@pytest.mark.parametrize("raw", ["0", "-1", "true", "2.5", '"all"'],
                         ids=["zero", "negative", "bool", "float", "other-string"])
def test_invalid_test_workers_raise_naming_file_and_key(tmp_path: Path, raw: str) -> None:
    with pytest.raises(ValueError) as info:
        _config(tmp_path, f"test_workers = {raw}\n")
    assert ".harness.toml" in str(info.value)
    assert "test_workers" in str(info.value)


# ── FR-2, FR-3: argv ─────────────────────────────────────────────────────────

def test_argv_without_workers_is_unchanged(tmp_path: Path) -> None:
    assert pymod._pytest_dir_argv(tmp_path, None) == [
        sys.executable, "-m", "pytest", "-rA", "-q", "--tb=no", "-p", "no:cacheprovider",
    ]


@pytest.mark.parametrize(("workers", "tail"), [(4, ["-n", "4"]), ("auto", ["-n", "auto"])])
def test_argv_with_workers_appends_n(tmp_path: Path, workers: object, tail: list[str]) -> None:
    argv = pymod._pytest_dir_argv(tmp_path, workers)  # type: ignore[arg-type]  # parametrized
    assert argv[-2:] == tail
    assert argv[:-2] == pymod._pytest_dir_argv(tmp_path, None)


def test_gate_passes_workers_to_current_run_and_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs: list[list[str]] = []
    baselines: list[object] = []

    def fake_exec(command: list[str], directory: str, timeout: int = 60) -> ProcessResult:
        runs.append(command)
        return ProcessResult("PASSED tests/test_a.py::test_a\n", "", 0)

    def fake_baseline(directory: Path, base: str = "main", timeout: int = 180,
                      workers: object = None) -> None:
        baselines.append(workers)
        return None

    monkeypatch.setattr(pymod, "_exec_dir_group", fake_exec)
    monkeypatch.setattr(pymod, "_baseline", fake_baseline)
    pymod._test_gate_dir(str(tmp_path), GateTimeoutConfig(test_workers=3))
    assert runs[0][-2:] == ["-n", "3"]
    assert baselines == [3]


# ── FR-9: baseline cache identity per run mode ───────────────────────────────

def _seed_cache(path: Path) -> None:
    bl.write_collection_cache(path, SHA, bl.SuiteCollection.of(set(), {"t::serial"}))


def _spy_compute(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    calls: list[object] = []

    def fake_collect(root: Path, sha: str, timeout: int, workers: object = None
                     ) -> bl.SuiteCollection:
        calls.append(workers)
        return bl.SuiteCollection.of(set(), {"t::computed"})

    monkeypatch.setattr(pymod, "_collect_baseline", fake_collect)
    monkeypatch.setattr(pymod, "_merge_base_sha", lambda root, base: SHA)
    return calls


def test_serial_cache_is_not_reused_for_a_parallel_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _spy_compute(monkeypatch)
    _seed_cache(bl.baseline_cache_path(tmp_path, SHA))
    result = pymod._baseline(tmp_path, workers=4)
    assert calls == [4]
    assert result is not None and result.present == {"t::computed"}
    assert bl.baseline_cache_path(tmp_path, SHA, "xdist-4").exists()


def test_parallel_cache_is_not_reused_for_a_serial_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _spy_compute(monkeypatch)
    _seed_cache(bl.baseline_cache_path(tmp_path, SHA, "xdist-4"))
    result = pymod._baseline(tmp_path)
    assert calls == [None]
    assert result is not None and result.present == {"t::computed"}


def test_each_mode_reuses_its_own_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _spy_compute(monkeypatch)
    _seed_cache(bl.baseline_cache_path(tmp_path, SHA, "xdist-auto"))
    result = pymod._baseline(tmp_path, workers="auto")
    assert calls == []
    assert result is not None and result.present == {"t::serial"}


def test_serial_and_other_language_cache_names_are_unchanged(tmp_path: Path) -> None:
    assert bl.baseline_cache_path(tmp_path, SHA) == tmp_path / bl.BASELINE_SUBDIR / f"{SHA}.json"
    assert bl.baseline_cache_path(tmp_path, SHA, "xdist-2").name == f"{SHA}-xdist-2.json"


# ── FR-5: missing xdist is a fail-closed config payload ──────────────────────

def _python_project(tmp_path: Path, harness_toml: str) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    (tmp_path / ".harness.toml").write_text(harness_toml, encoding="utf-8")
    return tmp_path


def _no_gates(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    ran: list[object] = []

    def fake_suite(stack: object, directory: str, **kwargs: Any) -> list[object]:
        ran.append(stack)
        return []

    monkeypatch.setattr(server, "run_suite_on_dir", fake_suite)
    return ran


def test_missing_xdist_returns_config_payload_before_any_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _python_project(tmp_path, "test_workers = 2\n")
    ran = _no_gates(monkeypatch)
    monkeypatch.setattr(pymod, "xdist_available", lambda: False)
    payload = json.loads(server.gate_run_on_dir(str(project), "auto", str(project)))
    assert payload["passed"] is False
    (gate,) = payload["gates"]
    assert gate["gate"] == "config"
    (error,) = gate["errors"]
    assert error["code"] == "CONFIG_ERROR"
    for needle in (".harness.toml", "test_workers", "pytest-xdist", "install", "unset"):
        assert needle in error["message"] + (error.get("file") or "")
    assert ran == []


def test_xdist_check_skipped_for_non_python_stack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "go.mod").write_text("module x\n", encoding="utf-8")
    (tmp_path / ".harness.toml").write_text("test_workers = 2\n", encoding="utf-8")
    ran = _no_gates(monkeypatch)
    monkeypatch.setattr(pymod, "xdist_available", lambda: False)
    server.gate_run_on_dir(str(tmp_path), "auto", str(tmp_path))
    assert ran


def test_xdist_check_skipped_when_test_command_is_overridden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _python_project(tmp_path, "test_workers = 2\n")
    standards = project / ".tickets" / "_standards.md"
    standards.parent.mkdir()
    standards.write_text(
        "# Standards\n\n```\n[gates]\npython.test = \"pytest -x\"\n```\n", encoding="utf-8",
    )
    ran = _no_gates(monkeypatch)
    monkeypatch.setattr(pymod, "xdist_available", lambda: False)
    server.gate_run_on_dir(str(project), "auto", str(project))
    assert ran


# ── FR-10: the whole process group dies with the run ─────────────────────────

def _alive(pid: int) -> bool:
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        time.sleep(0.05)
    return True


def _grandchild_cmd(pidfile: Path) -> list[str]:
    return ["sh", "-c", f"sleep 30 & echo $! > {pidfile}; wait"]


def _pid(pidfile: Path) -> int:
    for _ in range(50):
        if pidfile.exists() and pidfile.read_text().strip():
            return int(pidfile.read_text())
        time.sleep(0.05)
    raise AssertionError("grandchild never started")


def test_timeout_kills_the_grandchild(tmp_path: Path) -> None:
    pidfile = tmp_path / "pid"
    with pytest.raises(subprocess.TimeoutExpired):
        pymod._exec_dir_group(_grandchild_cmd(pidfile), str(tmp_path), timeout=1)
    assert not _alive(_pid(pidfile))


class _Boom(Exception):
    pass


def test_interrupted_wait_kills_the_grandchild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    pidfile = tmp_path / "pid"
    real = subprocess.Popen.communicate
    state = {"first": True}

    def interrupted(self: subprocess.Popen[str], *a: Any, **k: Any) -> Any:
        if state["first"]:
            state["first"] = False
            _pid(pidfile)
            raise _Boom
        return real(self, *a, **k)

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    with pytest.raises(_Boom):
        pymod._exec_dir_group(_grandchild_cmd(pidfile), str(tmp_path), timeout=30)
    assert not _alive(_pid(pidfile))


def test_exited_unreaped_leader_does_not_mask_the_original_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The leader has exited but is not reaped (a zombie group): on Darwin killpg
    then raises PermissionError; it must not replace the original exception."""
    real = subprocess.Popen.communicate
    state = {"first": True}

    def interrupted(self: subprocess.Popen[str], *a: Any, **k: Any) -> Any:
        if state["first"]:
            state["first"] = False
            time.sleep(0.5)  # `true` has exited; nobody has waited on it
            raise _Boom
        return real(self, *a, **k)

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    with pytest.raises(_Boom):
        pymod._exec_dir_group(["true"], str(tmp_path), timeout=30)


def test_stuck_pipes_are_closed_and_the_leader_reaped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A descendant that left the group keeps the pipes open: the bounded drain
    times out, so the pipes are closed and the leader reaped with wait()."""
    real = subprocess.Popen.communicate
    seen: list[subprocess.Popen[str]] = []

    def stuck(self: subprocess.Popen[str], *a: Any, **k: Any) -> Any:
        seen.append(self)
        if len(seen) == 1:
            raise _Boom
        if len(seen) == 2:
            assert k.get("timeout") == 5  # the drain after killpg is bounded
            raise subprocess.TimeoutExpired(self.args, 5)
        return real(self, *a, **k)

    monkeypatch.setattr(subprocess.Popen, "communicate", stuck)
    with pytest.raises(_Boom):
        pymod._exec_dir_group(["sleep", "30"], str(tmp_path), timeout=30)
    assert len(seen) == 2  # the bounded drain ran and fell back to wait()
    proc = seen[0]
    assert proc.stdout is not None and proc.stdout.closed
    assert proc.stderr is not None and proc.stderr.closed
    assert proc.returncode is not None


def test_normal_run_returns_output(tmp_path: Path) -> None:
    result = pymod._exec_dir_group(["sh", "-c", "echo out; echo err >&2; exit 3"],
                                   str(tmp_path), timeout=30)
    assert (result.stdout.strip(), result.stderr.strip(), result.returncode) == ("out", "err", 3)


# ── FR-4: same verdict serial and parallel (real xdist, never skipped) ───────

def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _suite_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "proj"
    (repo / "tests").mkdir(parents=True)
    _git(repo.parent, "init", "-q", "-b", "main", str(repo))
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "tests" / "test_s.py").write_text(
        "def test_keep():\n    pass\n\n"
        "def test_gone():\n    pass\n\n"
        "def test_oldfail():\n    assert False\n", encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "switch", "-q", "-c", "work")
    (repo / "tests" / "test_s.py").write_text(
        "def test_keep():\n    pass\n\n"
        "def test_oldfail():\n    assert False\n\n"
        "def test_newfail():\n    assert False\n", encoding="utf-8",
    )
    _git(repo, "commit", "-q", "-am", "change")
    return repo


Verdict = tuple[bool, list[tuple[str | None, str]], str | None, list[str]]


def _verdict(result: Any) -> Verdict:
    """Everything the gate decided: the full node id of each error, not just its file."""
    errors = sorted((e.code, e.message.split(": ", 1)[0]) for e in result.errors)
    return result.passed, errors, result.mode, sorted(result.baseline_excluded)


def test_xdist_report_parses_to_the_same_sets_as_serial(tmp_path: Path) -> None:
    assert importlib.util.find_spec("xdist") is not None, "pytest-xdist must be installed"
    repo = _suite_repo(tmp_path)
    serial = pymod._exec_dir_group(pymod._pytest_dir_argv(repo, None), str(repo), 300)
    parallel = pymod._exec_dir_group(pymod._pytest_dir_argv(repo, 2), str(repo), 300)
    ok_s, present_s, failing_s = pymod._parse_pytest_report(serial.output, serial.returncode)
    ok_p, present_p, failing_p = pymod._parse_pytest_report(parallel.output, parallel.returncode)
    assert ok_s and ok_p
    assert present_p == present_s == {
        "tests/test_s.py::test_keep", "tests/test_s.py::test_oldfail",
        "tests/test_s.py::test_newfail",
    }
    assert set(failing_p) == set(failing_s) == {
        "tests/test_s.py::test_oldfail", "tests/test_s.py::test_newfail",
    }


def test_parallel_verdict_equals_serial_and_baseline_runs_parallel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert importlib.util.find_spec("xdist") is not None, "pytest-xdist must be installed"
    assert shutil.which("git")
    repo = _suite_repo(tmp_path)
    argvs: list[list[str]] = []
    real = pymod._exec_dir_group

    def spy(command: list[str], directory: str, timeout: int = 60) -> ProcessResult:
        argvs.append(command)
        return real(command, directory, timeout)

    monkeypatch.setattr(pymod, "_exec_dir_group", spy)
    serial = pymod._test_gate_dir(str(repo), GateTimeoutConfig(test_timeout_seconds=300))
    parallel = pymod._test_gate_dir(
        str(repo), GateTimeoutConfig(test_timeout_seconds=300, test_workers=2),
    )
    assert _verdict(parallel) == _verdict(serial)
    _, errors, mode, excluded = _verdict(parallel)
    assert parallel.passed is False
    assert ("TEST_REMOVED", "tests/test_s.py::test_gone") in errors
    assert any(tid == "tests/test_s.py::test_newfail" for _, tid in errors)
    assert excluded == ["tests/test_s.py::test_oldfail"]
    parallel_runs = [a for a in argvs if a[-2:] == ["-n", "2"]]
    assert len(parallel_runs) == 2  # the current tree and the merge-base baseline


# ── FR-6: dependency and launcher ────────────────────────────────────────────

def test_requirements_list_pytest_xdist() -> None:
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    assert any(line.startswith("pytest-xdist") for line in lines)


def _fake_venv_launcher(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "plugin"
    (root / "bin").mkdir(parents=True)
    shutil.copy(ROOT / "bin" / "harness-server", root / "bin" / "harness-server")
    (root / "lib").mkdir()
    (root / "lib" / "server.py").write_text("", encoding="utf-8")
    (root / "requirements.txt").write_text("", encoding="utf-8")
    log = tmp_path / "pip.log"
    fake = root / ".venv" / "bin" / "python"
    fake.parent.mkdir(parents=True)
    fake.write_text(
        "#!/bin/sh\n"
        'case "$1 $2" in\n'
        '  "-c from mcp.server.fastmcp import FastMCP") exit 0 ;;\n'
        '  "-c import xdist") exit 1 ;;\n'
        f'  "-m pip") echo "$@" >> {log}; exit 1 ;;\n'
        "esac\n"
        "echo SERVER-STARTED\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    return root, log


def test_failed_xdist_install_still_launches_promptly(tmp_path: Path) -> None:
    root, log = _fake_venv_launcher(tmp_path)
    start = time.monotonic()
    done = subprocess.run(["bash", str(root / "bin" / "harness-server")],
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0
    assert done.stdout.strip() == "SERVER-STARTED"
    assert "pytest-xdist" in done.stderr and "warning" in done.stderr.lower()
    assert time.monotonic() - start < 10
    pip_args = log.read_text(encoding="utf-8").split()
    assert "pytest-xdist>=3.5" in pip_args
    assert pip_args[pip_args.index("--retries") + 1] == "0"
    assert pip_args[pip_args.index("--timeout") + 1] == "10"
    assert "-r" not in pip_args


# ── FR-7, FR-8 ───────────────────────────────────────────────────────────────

def test_this_repo_opts_in() -> None:
    config = GateTimeoutConfig.from_directory(ROOT)
    assert config is not None and config.test_workers == "auto"


def test_reference_documents_test_workers() -> None:
    text = (ROOT / "context" / "harness-reference.md").read_text(encoding="utf-8")
    section = text[text.index("test_workers"):]
    for needle in ("auto", "CONFIG_ERROR", "pytest-xdist", "collected", "override"):
        assert needle in section
