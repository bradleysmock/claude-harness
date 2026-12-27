"""Ticket 0106 FR-8..FR-10: the mutation gate measures the changed code or fails."""
from __future__ import annotations

import os
import stat
from pathlib import Path

import mutation_score as ms
import pytest
from net_support import PLUGIN, git, make_repo, script

FIX = Path(__file__).resolve().parent / "fixtures" / "mutation"


@pytest.mark.parametrize(("engine", "report", "detected", "total"), [
    ("mutmut", "mutmut-80.xml", 4, 5),
    ("stryker", "stryker.json", 2, 4),
    ("pit", "pit.xml", 2, 3),
])
def test_reports_are_scored(engine: str, report: str, detected: int, total: int) -> None:
    assert ms.ENGINES[engine](FIX / report) == ms.Score(detected, total)


def test_zero_mutants_fail() -> None:
    code, message = ms.gate("mutmut", FIX / "mutmut-zero.xml", 75)
    assert code == 1 and "zero mutants" in message


@pytest.mark.parametrize(("engine", "text"), [
    ("mutmut", "not xml"), ("stryker", "{}"), ("stryker", "not json"), ("pit", "<other/>"),
])
def test_an_unparseable_report_fails(tmp_path: Path, engine: str, text: str) -> None:
    report = tmp_path / "report"
    report.write_text(text)
    code, message = ms.gate(engine, report, 75)
    assert code == 1 and "cannot read" in message


def test_a_missing_report_fails(tmp_path: Path) -> None:
    assert ms.gate("pit", tmp_path / "absent.xml", 75)[0] == 1


def test_the_target_is_a_percentage() -> None:
    assert ms.gate("mutmut", FIX / "mutmut-80.xml", 80)[0] == 0
    assert ms.gate("mutmut", FIX / "mutmut-80.xml", 90)[0] == 1
    code, message = ms.gate("mutmut", FIX / "mutmut-80.xml", 0.9)  # a forgotten x 100
    assert code == 1 and "looks like a fraction" in message


def test_mutmut_scores_only_the_changed_files() -> None:
    assert ms.mutmut(FIX / "mutmut-80.xml", {"src.py"}) == ms.Score(4, 5)
    assert ms.mutmut(FIX / "mutmut-80.xml", {"other.py"}) == ms.Score(0, 0)
    assert ms.gate("mutmut", FIX / "mutmut-80.xml", 75, {"other.py"})[0] == 1  # zero mutants


def test_pit_classes_come_from_the_changed_paths() -> None:
    paths = ["svc/src/main/java/com/acme/Foo.java", "src/main/kotlin/a/B.kt", "src/test/java/T.java", "README.md"]
    assert ms.pit_classes(paths) == "com.acme.Foo,a.B"


# ── mutation-diff.sh ─────────────────────────────────────────────────────────

FAKE_MUTMUT = """#!/bin/sh
if [ "$1" = run ]; then echo "$@" >> "$FAKE_LOG"; exit "${FAKE_RUN_EXIT:-2}"; fi
if [ "$1" = junitxml ]; then echo "$@" >> "$FAKE_LOG.junit"; cat "$FAKE_REPORT"; exit 0; fi
exit 9
"""


@pytest.fixture
def py_repo(tmp_path: Path) -> Path:
    top = make_repo(tmp_path / "repo")
    (top / "pyproject.toml").write_text("[project]\nname='x'\n")
    git(top, "add", "-A")
    git(top, "commit", "-qm", "py")
    git(top, "checkout", "-q", "-b", "work")
    return top


def run_gate(top: Path, tmp_path: Path, *args: str, report: str = "mutmut-80.xml", kill: str = "75",
             run_exit: str = "2"):
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "mutmut"
    fake.write_text(FAKE_MUTMUT)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "FAKE_LOG": str(tmp_path / "log"),
           "FAKE_REPORT": str(FIX / report), "KILL_TARGET": kill, "FAKE_RUN_EXIT": run_exit}
    return script("mutation-diff.sh", *args, cwd=top, env=env)


def test_an_untracked_source_is_mutated(py_repo: Path, tmp_path: Path) -> None:
    (py_repo / "new.py").write_text("Y = 1\n")
    (py_repo / "src.py").write_text("X = 2\n")
    out = run_gate(py_repo, tmp_path, ".", "main")
    assert out.returncode == 0, out.stderr
    assert (tmp_path / "log").read_text().split() == ["run", "--paths-to-mutate", "new.py,src.py"]
    assert (tmp_path / "log.junit").read_text().split() == [
        "junitxml", "--untested-policy=failure", "--suspicious-policy=failure"]


def test_a_fatal_mutmut_error_fails_even_with_a_cached_score(py_repo: Path, tmp_path: Path) -> None:
    (py_repo / "src.py").write_text("X = 2\n")
    out = run_gate(py_repo, tmp_path, ".", "main", run_exit="3")
    assert out.returncode == 1 and "mutmut run failed" in out.stderr


def test_test_files_are_not_mutated(py_repo: Path, tmp_path: Path) -> None:
    (py_repo / "src.py").write_text("X = 2\n")
    (py_repo / "tests" / "test_new.py").write_text("def test_n():\n    pass\n")
    assert run_gate(py_repo, tmp_path, ".", "main").returncode == 0
    assert (tmp_path / "log").read_text().split()[-1] == "src.py"


def test_a_python_change_beside_a_package_json_is_measured(py_repo: Path, tmp_path: Path) -> None:
    (py_repo / "package.json").write_text("{}")
    git(py_repo, "add", "package.json")
    git(py_repo, "commit", "-qm", "tooling")
    (py_repo / "src.py").write_text("X = 2\n")
    out = run_gate(py_repo, tmp_path, ".", "main", report="mutmut-zero.xml")
    assert out.returncode == 1 and "zero mutants" in out.stderr


def test_changed_source_without_its_engine_exits_3(tmp_path: Path) -> None:
    top = make_repo(tmp_path / "repo")  # no pyproject.toml
    (top / "src.py").write_text("X = 2\n")
    out = script("mutation-diff.sh", ".", "main", cwd=top)
    assert out.returncode == 3 and "no pyproject.toml" in out.stderr


def test_changed_source_with_zero_mutants_fails(py_repo: Path, tmp_path: Path) -> None:
    (py_repo / "src.py").write_text("X = 2\n")
    out = run_gate(py_repo, tmp_path, ".", "main", report="mutmut-zero.xml")
    assert out.returncode == 1 and "zero mutants" in out.stderr


def test_a_score_below_the_target_fails(py_repo: Path, tmp_path: Path) -> None:
    (py_repo / "src.py").write_text("X = 2\n")
    out = run_gate(py_repo, tmp_path, ".", "main", kill="90")
    assert out.returncode == 1 and "80.0%" in out.stderr


def test_nothing_changed_passes(py_repo: Path, tmp_path: Path) -> None:
    out = run_gate(py_repo, tmp_path, ".", "main")
    assert out.returncode == 0 and "No mutable changes" in out.stdout


def test_non_source_changes_go_to_no_engine(py_repo: Path, tmp_path: Path) -> None:
    (py_repo / "README.md").write_text("docs\n")
    (py_repo / "config.toml").write_text("x = 1\n")
    (py_repo / "tests" / "test_more.py").write_text("def test_m():\n    pass\n")
    out = run_gate(py_repo, tmp_path, ".", "main")
    assert out.returncode == 0 and "No mutable changes" in out.stdout
    assert not (tmp_path / "log").exists()


def test_a_base_ref_with_no_shared_history_exits_3(py_repo: Path, tmp_path: Path) -> None:
    git(py_repo, "checkout", "-q", "--orphan", "unrelated")
    git(py_repo, "rm", "-rqf", ".")
    (py_repo / "src.py").write_text("X = 3\n")
    git(py_repo, "add", "-A")
    git(py_repo, "commit", "-qm", "unrelated")
    out = run_gate(py_repo, tmp_path, ".", "main")
    assert out.returncode == 3 and "share no history" in out.stderr


def test_a_missing_target_or_base_ref_exits_3(py_repo: Path, tmp_path: Path) -> None:
    out = run_gate(py_repo, tmp_path, "nowhere", "main")
    assert out.returncode == 3 and "nowhere" in out.stderr
    out = run_gate(py_repo, tmp_path, ".")
    assert out.returncode == 3 and "origin/main" in out.stderr


def test_gradle_only_exits_3(tmp_path: Path) -> None:
    top = make_repo(tmp_path / "repo")
    (top / "build.gradle").write_text("")
    git(top, "add", "-A")
    git(top, "commit", "-qm", "gradle")
    (top / "src" / "main" / "java" / "a").mkdir(parents=True)
    (top / "src" / "main" / "java" / "a" / "B.java").write_text("class B {}\n")
    out = script("mutation-diff.sh", ".", "main", cwd=top)
    assert out.returncode == 3 and "Gradle" in out.stderr


def test_a_broken_net_fails_the_gate(py_repo: Path, tmp_path: Path) -> None:
    git(py_repo, "checkout", "-q", "main")
    assert script("freeze-net.sh", "tests/test_net.py", cwd=py_repo).returncode == 0
    git(py_repo, "add", "-A")
    git(py_repo, "commit", "-qm", "net")
    git(py_repo, "checkout", "-q", "-b", "work2")
    (py_repo / "tests" / "test_net.py").write_text("weakened\n")
    (py_repo / "src.py").write_text("X = 2\n")
    out = run_gate(py_repo, tmp_path, ".", "main")
    assert out.returncode == 1 and "frozen net does not verify" in out.stderr


def test_the_command_converts_the_kill_target() -> None:
    text = (PLUGIN / "commands" / "mutation-gate.md").read_text()
    assert "[base ref, default origin/main]" in text
    assert "KILL_TARGET=<kill target × 100>" in text
    assert '"${CLAUDE_PLUGIN_ROOT}/scripts/mutation-diff.sh"' in text
