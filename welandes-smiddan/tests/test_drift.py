"""tools/drift.py (ticket 0094, FR-3, FR-7, FR-8, FR-9). Weland-owned."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "tools"))

import drift  # noqa: E402  (after the path insert)

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]


def git(repo: Path, *args: str) -> str:
    return subprocess.run([*GIT, "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repo with a source tree ``src/`` and a plugin ``plug/`` holding a manifest."""
    root = tmp_path / "repo"
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "src" / "pkg" / "a.py").write_text("A = 1\n")
    (root / "src" / "pkg" / "b.py").write_text("B = 2\n")
    (root / "src" / "single.py").write_text("S = 3\n")
    plug = root / "plug"
    plug.mkdir()
    (plug / "copied.toml").write_text(
        'source_root = "src"\n\n[[dir]]\nsource = "pkg"\ndest = "pkg"\nexclude = [\n'
        '  { path = "pkg/b.py", reason = "not needed" },\n]\n'
    )
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


def plugin(repo: Path) -> Path:
    return repo / "plug"


def run(repo: Path, *args: str, capsys: pytest.CaptureFixture[str]) -> tuple[int, list[str]]:
    code = drift.main(list(args), plugin=plugin(repo))
    return code, capsys.readouterr().out.splitlines()


def imported(repo: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    assert run(repo, "import", "pkg/a.py", "single.py=lib/one.py", capsys=capsys)[0] == 0
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "copy")
    return plugin(repo)


# --------------------------------------------------------------------------- FR-8


def test_import_then_check_is_clean(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plug = imported(repo, capsys)
    assert (plug / "lib" / "one.py").read_text() == "S = 3\n"
    manifest = drift.load_manifest(plug)
    entry = manifest.by_dest()["lib/one.py"]
    assert entry.source == "single.py"
    assert entry.source_blob == git(repo, "rev-parse", "HEAD:src/single.py")
    assert run(repo, "check", capsys=capsys) == (0, [])


def test_import_copies_the_head_blob_not_the_working_tree(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "src" / "pkg" / "a.py").write_text("A = 'uncommitted'\n")
    assert run(repo, "import", "pkg/a.py", capsys=capsys)[0] == 0
    assert (plugin(repo) / "pkg" / "a.py").read_text() == "A = 1\n"


def test_record_clears_source_changed_and_writes_a_stable_patch(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plug = imported(repo, capsys)
    (repo / "src" / "single.py").write_text("S = 4\n")
    git(repo, "commit", "-qam", "upstream")
    assert run(repo, "check", capsys=capsys) == (1, ["SOURCE_CHANGED lib/one.py"])
    (plug / "lib" / "one.py").write_text("S = 4\nWELAND = True\n")
    assert run(repo, "record", "lib/one.py", capsys=capsys)[0] == 0
    patch = (plug / "copied" / "patches" / "lib" / "one.py.patch").read_text()
    assert patch == "--- a/single.py\n+++ b/lib/one.py\n@@ -1 +1,2 @@\n S = 4\n+WELAND = True\n"
    assert run(repo, "check", capsys=capsys) == (0, [])
    assert run(repo, "record", "lib/one.py", capsys=capsys)[0] == 0
    assert (plug / "copied" / "patches" / "lib" / "one.py.patch").read_text() == patch


def test_crlf_copy_records_a_patch_check_accepts(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plug = imported(repo, capsys)
    (plug / "lib" / "one.py").write_bytes(b"S = 3\r\nWELAND = True\r\n")
    assert run(repo, "record", "lib/one.py", capsys=capsys)[0] == 0
    assert b"\r\n" in (plug / "copied" / "patches" / "lib" / "one.py.patch").read_bytes()
    assert run(repo, "check", capsys=capsys) == (0, [])


def test_patch_shows_a_final_newline_difference() -> None:
    patch = drift.make_patch("s.py", "d.py", b"x = 1\n", b"x = 1")
    assert patch.endswith("+x = 1\n\\ No newline at end of file\n")
    assert drift.make_patch("s.py", "d.py", b"same\n", b"same\n") == ""


# --------------------------------------------------------------------------- FR-7


def test_every_kind_sorted_and_exit_1(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plug = imported(repo, capsys)
    (repo / "src" / "pkg" / "a.py").write_text("A = 2\n")          # SOURCE_CHANGED pkg/a.py
    (repo / "src" / "pkg" / "c.py").write_text("C = 1\n")          # SOURCE_ADDED pkg/c.py
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "upstream")
    (plug / "pkg" / "a.py").write_text("A = 'local'\n")           # LOCAL_EDIT + PATCH_STALE
    (plug / "lib" / "one.py").unlink()                            # MISSING
    (plug / "pkg" / "stray.py").write_text("")                    # UNRECORDED (untracked)
    code, lines = run(repo, "check", capsys=capsys)
    assert code == 1
    assert lines == sorted(lines)
    assert lines == [
        "LOCAL_EDIT pkg/a.py", "MISSING lib/one.py", "PATCH_STALE pkg/a.py",
        "SOURCE_ADDED pkg/c.py", "SOURCE_CHANGED pkg/a.py", "UNRECORDED pkg/stray.py",
    ]


def test_source_missing(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    imported(repo, capsys)
    git(repo, "rm", "-q", "src/single.py")
    git(repo, "commit", "-qm", "gone")
    assert run(repo, "check", capsys=capsys) == (1, ["SOURCE_MISSING lib/one.py"])


def test_owned_and_ignored_files_are_not_unrecorded(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plug = imported(repo, capsys)
    (plug / "pkg" / "mine.py").write_text("")
    (plug / ".gitignore").write_text("*.pyc\n")
    (plug / "pkg" / "x.pyc").write_text("")
    text = (plug / "copied.toml").read_text()
    (plug / "copied.toml").write_text(text + '\n[[owned]]\npath = "pkg/mine.py"\nreason = "ours"\n')
    assert run(repo, "check", capsys=capsys) == (0, [])


def test_unresolvable_baseline_prints_everything_and_exits_3(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plug = imported(repo, capsys)
    text = (plug / "copied.toml").read_text()
    blob = git(repo, "rev-parse", "HEAD:src/single.py")
    (plug / "copied.toml").write_text(text.replace(blob, "0" * 40))
    (plug / "pkg" / "a.py").write_text("A = 'local'\n")
    code, lines = run(repo, "check", capsys=capsys)
    assert code == 3
    assert lines == ["BASELINE_UNRESOLVABLE lib/one.py", "LOCAL_EDIT pkg/a.py", "PATCH_STALE pkg/a.py",
                     "SOURCE_CHANGED lib/one.py"]


def test_outside_the_source_repository_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    plug = tmp_path / "plug"
    plug.mkdir()
    (plug / "copied.toml").write_text('source_root = "src"\n')
    assert drift.main(["check"], plugin=plug) == 2
    assert "not inside the source repository" in capsys.readouterr().err


def test_source_root_absent_at_head_exits_2(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = (plugin(repo) / "copied.toml").read_text()
    (plugin(repo) / "copied.toml").write_text(text.replace('source_root = "src"', 'source_root = "nowhere"'))
    assert run(repo, "check", capsys=capsys)[0] == 2


@pytest.mark.parametrize("spec", ["single.py=../escape.py", "single.py=/tmp/abs.py"])
def test_import_refuses_a_destination_outside_the_plugin(repo: Path, capsys: pytest.CaptureFixture[str],
                                                         spec: str) -> None:
    assert run(repo, "import", spec, capsys=capsys)[0] == 2
    assert not (repo / "escape.py").exists()


def test_manifest_destination_outside_the_plugin_exits_2(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plug = imported(repo, capsys)
    text = (plug / "copied.toml").read_text()
    (plug / "copied.toml").write_text(text.replace('dest = "lib/one.py"', 'dest = "../one.py"'))
    assert run(repo, "check", capsys=capsys)[0] == 2
    assert run(repo, "record", "../one.py", capsys=capsys)[0] == 2


def test_reimport_keeps_a_recorded_patch_so_check_reports_it(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plug = imported(repo, capsys)
    (plug / "lib" / "one.py").write_text("S = 3\nWELAND = True\n")
    assert run(repo, "record", "lib/one.py", capsys=capsys)[0] == 0
    assert run(repo, "import", "single.py=lib/one.py", capsys=capsys)[0] == 0
    assert (plug / "copied" / "patches" / "lib" / "one.py.patch").exists()
    assert run(repo, "check", capsys=capsys) == (1, ["PATCH_STALE lib/one.py"])


def test_usage_exits_2() -> None:
    assert drift.main([]) == 2
    assert drift.main(["import"]) == 2


# --------------------------------------------------------------------------- FR-9


def test_this_repository_has_no_drift() -> None:
    probe = subprocess.run(["git", "-C", str(PLUGIN_ROOT), "rev-parse", "--verify", "--quiet",
                            "HEAD:code-harness"], capture_output=True, check=False)
    if probe.returncode != 0:
        pytest.skip("source repository absent (an installed plugin)")
    result = subprocess.run([sys.executable, str(PLUGIN_ROOT / "tools" / "drift.py"), "check"],
                            capture_output=True, text=True, check=False)
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
