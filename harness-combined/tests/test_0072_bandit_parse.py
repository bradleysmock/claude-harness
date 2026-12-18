"""Ticket 0072: the bandit security gate never fails without saying why.

`_parse_bandit_json` finds bandit's report behind any prefix, accepts only an
object with a list `results`, and turns output it cannot read into a
`PARSE_ERROR` finding. Both security gates add a `TOOL_ERROR` whenever bandit
exits non-zero and no real finding was parsed.

The fixture is a real bandit 1.9.4 report (`-r pkg -f json -q`), relative paths
only. The progress bar could not be reproduced with 1.9.4 piped or under a pty,
so every prefix boundary is covered instead of one guessed format.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import gates.python as pymod
from gates import ProcessResult
from gates.python import (
    ExecutionEnvironment,
    _parse_bandit_json,
    _security_gate,
    _security_gate_dir,
)

FIXTURE = Path(__file__).parent / "fixtures" / "bandit_1_9_4_report.json"
REPORT = FIXTURE.read_text(encoding="utf-8")
PROGRESS = "Working... ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 100% 0:00:01"


def _codes(errors: list[Any]) -> list[str]:
    return [e.code for e in errors]


def _shape(errors: list[Any]) -> list[tuple[Any, ...]]:
    return [(e.code, e.file, e.line, e.message) for e in errors]


def test_fixture_parses_to_real_findings() -> None:
    errors = _parse_bandit_json(REPORT)
    assert _codes(errors) == ["B602", "B307"]
    assert [e.line for e in errors] == [5, 9]
    assert {e.file for e in errors} == {"pkg/sample.py"}


# ── FR-1: any prefix boundary ───────────────────────────────────────────────

@pytest.mark.parametrize("separator", ["\n", "\r", "", "\r\n"])
def test_prefixed_report_parses_like_clean(separator: str) -> None:
    clean = _shape(_parse_bandit_json(REPORT))
    assert _shape(_parse_bandit_json(PROGRESS + separator + REPORT)) == clean


def test_prefix_with_midline_brace_parses_like_clean() -> None:
    noisy = "Working {stage 1/2} ... 100%\n" + REPORT
    assert _shape(_parse_bandit_json(noisy)) == _shape(_parse_bandit_json(REPORT))


# ── FR-2: only a report-shaped object qualifies; the last top-level one wins ─

def test_json_warning_line_before_report_is_skipped() -> None:
    noisy = '{"level": "warning", "msg": "plugin x deprecated"}\n' + REPORT
    assert _codes(_parse_bandit_json(noisy)) == ["B602", "B307"]


def test_report_shaped_decoy_before_real_report_loses() -> None:
    noisy = '{"results": []}\n' + REPORT
    assert _codes(_parse_bandit_json(noisy)) == ["B602", "B307"]


def test_lone_non_report_object_is_parse_error() -> None:
    assert _codes(_parse_bandit_json('{"errors": []}')) == ["PARSE_ERROR"]


def test_truncated_report_is_parse_error_never_empty() -> None:
    data = json.loads(REPORT)
    text = json.dumps(data, indent=2)
    cut = text.index('"test_name"', text.index('"results"'))  # inside the first result
    errors = _parse_bandit_json(text[:cut])
    assert _codes(errors) == ["PARSE_ERROR"]


def test_nested_report_shaped_object_does_not_beat_outer_report() -> None:
    data = json.loads(REPORT)
    data["results"][0]["extra"] = {"results": []}
    assert _codes(_parse_bandit_json(json.dumps(data))) == ["B602", "B307"]


def test_results_not_a_list_is_parse_error() -> None:
    assert _codes(_parse_bandit_json('{"results": {"a": 1}}')) == ["PARSE_ERROR"]


# ── FR-3: unparseable output is one visible PARSE_ERROR ─────────────────────

def test_garbage_is_one_parse_error_naming_bandit() -> None:
    (error,) = _parse_bandit_json("Traceback (most recent call last):\nboom")
    assert error.code == "PARSE_ERROR"
    assert error.severity == "error"
    assert error.file is None
    assert "bandit" in error.message.lower()
    assert "boom" in error.message


def test_parse_error_quotes_at_most_200_chars() -> None:
    garbage = "x" * 1000
    (error,) = _parse_bandit_json(garbage)
    assert "x" * 200 in error.message
    assert "x" * 201 not in error.message


# ── FR-4: malformed entries are skipped and counted ─────────────────────────

def test_malformed_entries_skipped_and_counted() -> None:
    data = json.loads(REPORT)
    good = data["results"][0]

    def variant(**changes: Any) -> dict[str, Any]:
        entry = dict(good)
        for key, value in changes.items():
            if value is _DROP:
                entry.pop(key)
            else:
                entry[key] = value
        return entry

    data["results"] = [
        good,
        variant(line_number=_DROP),
        "not a dict",
        variant(line_number="7"),
        variant(line_number=True),
        variant(filename=123),
        variant(filename=None),
    ]
    errors = _parse_bandit_json(json.dumps(data), root=Path("/project"))
    assert _codes(errors) == ["B602", "PARSE_ERROR"]
    assert "6" in errors[1].message


_DROP = object()


# ── FR-5: nothing found stays nothing ───────────────────────────────────────

@pytest.mark.parametrize("stdout", ["", "  \n", '{"results": []}', '{"results": [], "errors": []}'])
def test_empty_outputs_return_no_errors(stdout: str) -> None:
    assert _parse_bandit_json(stdout) == []


# ── FR-8: the parser never raises ───────────────────────────────────────────

@pytest.mark.parametrize("stdout", [
    "{", "{{{", "[]", "}", '{"results": [1, 2, 3]}', '{"results": null}',
    '{"a":' + "[" * 100_000, "{" * 50_000, PROGRESS + "\r{",
    '{"a": ' + "1" * 5000 + "}",
], ids=["brace", "braces", "list", "close", "int-results", "null-results",
        "deep-nesting", "many-braces", "progress-then-brace", "huge-integer"])
def test_parser_never_raises(stdout: str) -> None:
    for error in _parse_bandit_json(stdout, root=Path("/project")):
        assert error.code == "PARSE_ERROR" or (error.code or "").startswith("B")


# ── FR-6, FR-7, FR-9: the gates' verdicts ───────────────────────────────────

GARBAGE = "Traceback (most recent call last):\nboom"


def _run_dir(monkeypatch: pytest.MonkeyPatch, stdout: str, rc: int, stderr: str = "") -> Any:
    monkeypatch.setattr(pymod, "_exec_dir", lambda cmd, directory, timeout=60: ProcessResult(stdout, stderr, rc))
    return _security_gate_dir(".")


def _run_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stdout: str, rc: int,
              stderr: str = "") -> Any:
    monkeypatch.setattr(pymod, "_exec", lambda cmd, env, timeout=60: ProcessResult(stdout, stderr, rc))
    env = ExecutionEnvironment(
        root=tmp_path, implementation_file=tmp_path / "implementation.py",
        test_file=tmp_path / "test_implementation.py", pythonpath=[str(tmp_path)],
    )
    return _security_gate(env)


@pytest.fixture(params=["dir", "text"])
def run_gate(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    if request.param == "dir":
        return lambda stdout, rc, stderr="": _run_dir(monkeypatch, stdout, rc, stderr)
    return lambda stdout, rc, stderr="": _run_text(monkeypatch, tmp_path, stdout, rc, stderr)


@pytest.mark.parametrize("rc", [0, 1])
def test_gate_fails_on_parse_error(run_gate: Any, rc: int) -> None:
    result = run_gate(GARBAGE, rc)
    assert result.passed is False
    assert "PARSE_ERROR" in _codes(result.errors)


def test_gate_crash_keeps_tool_error_alongside_parse_error(run_gate: Any) -> None:
    result = run_gate(GARBAGE, 2, "bandit: error: unrecognized arguments")
    codes = _codes(result.errors)
    assert result.passed is False
    assert "TOOL_ERROR" in codes and "PARSE_ERROR" in codes


def test_gate_crash_tool_error_quotes_stderr_despite_long_stdout(run_gate: Any) -> None:
    result = run_gate("x" * 2000, 2, "bandit: error: unrecognized arguments: --bogus")
    tool = next(e for e in result.errors if e.code == "TOOL_ERROR")
    assert "unrecognized arguments: --bogus" in tool.message


def test_gate_exit_1_with_empty_results_fails_with_tool_error(run_gate: Any) -> None:
    result = run_gate('{"results": [], "errors": []}', 1)
    assert result.passed is False
    (error,) = result.errors
    assert error.code == "TOOL_ERROR"
    assert "exited 1 but reported no findings" in error.message


def test_gate_exit_1_with_findings_reports_findings_only(run_gate: Any) -> None:
    result = run_gate(REPORT, 1)
    assert result.passed is False
    assert _codes(result.errors) == ["B602", "B307"]


def test_gate_clean_report_passes(run_gate: Any) -> None:
    result = run_gate('{"results": [], "errors": []}', 0)
    assert result.passed is True
    assert result.errors == []


def test_gate_prefixed_findings_surface(run_gate: Any) -> None:
    result = run_gate(PROGRESS + "\n" + REPORT, 1)
    assert _codes(result.errors) == ["B602", "B307"]


# ── NFR-3 and doc hygiene ───────────────────────────────────────────────────

def test_quiet_flag_kept_on_both_invocations(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: list[list[str]] = []

    def capture_dir(cmd: list[str], directory: str, timeout: int = 60) -> ProcessResult:
        seen.append(cmd)
        return ProcessResult('{"results": []}', "", 0)

    def capture_text(cmd: list[str], env: Any, timeout: int = 60) -> ProcessResult:
        seen.append(cmd)
        return ProcessResult('{"results": []}', "", 0)

    monkeypatch.setattr(pymod, "_exec_dir", capture_dir)
    monkeypatch.setattr(pymod, "_exec", capture_text)
    _security_gate_dir(".")
    _security_gate(ExecutionEnvironment(
        root=tmp_path, implementation_file=tmp_path / "i.py",
        test_file=tmp_path / "t.py", pythonpath=[],
    ))
    assert len(seen) == 2 and all("-q" in cmd for cmd in seen)


def test_shared_helper_docstring_no_longer_cites_bandit_exit_1_as_success() -> None:
    import gates

    doc = gates.append_tool_error_if_silent.__doc__ or ""
    assert "bandit\n    uses ``(0, 1)``" not in doc and "bandit uses ``(0, 1)``" not in doc


def test_quiet_flag_comment_reworded() -> None:
    source = Path(pymod.__file__).read_text(encoding="utf-8")
    assert "breaks `json.loads`" not in source
