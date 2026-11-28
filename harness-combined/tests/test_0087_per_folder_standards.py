"""Ticket 0087: per-folder engineering standards."""

from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from lib import settings, standards, worktrees
from validators import standards_validator as validator

ROOT_DOC = """# Engineering Standards

Applies everywhere.

## Language

- English identifiers.

## Test strategy

- Tests run in CI.

## Security

- No shell strings.
"""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _repo(tmp_path: Path, offset: str = "", root_doc: str | None = ROOT_DOC) -> Path:
    top = tmp_path / "r"
    top.mkdir()
    _git(top, "init", "-q", "-b", "main")
    _git(top, "config", "user.email", "d@x.c")
    _git(top, "config", "user.name", "D")
    _git(top, "config", "commit.gpgsign", "false")
    project = top / offset if offset else top
    (project / ".tickets").mkdir(parents=True)
    if root_doc is not None:
        _write(project / ".tickets" / "_standards.md", root_doc)
    for name in ("api/a.py", "web/b.ts", "web/admin/c.ts", "tools/d.sh"):
        _write(project / name, "x\n")
    _git(top, "add", "-A")
    _git(top, "commit", "-qm", "seed")
    return project


def _map(project: Path, *entries: tuple[str, list[str]]) -> None:
    text = "".join(
        f'[[standards]]\npath = "{path}"\nfiles = {files!r}\n\n'.replace("'", '"')
        for path, files in entries
    )
    _write(project / ".harness.toml", text)


def _scoped(project: Path) -> None:
    _write(project / "docs/py.md", "# Python\n\n## Language\n\n- Python 3.12 only.\n")
    _write(project / "docs/ts.md", "# TS\n\n## Language\n\n- TypeScript strict.\n\n## Styling\n\n- CSS modules.\n")
    _map(project, ("api", ["docs/py.md"]), ("web", ["docs/ts.md"]))


# ── FR-1 entries ───────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "toml",
    [
        '[[standards]]\npath = "api"\nfiles = ["a.md"]\nextra = 1\n',
        '[standard]\npath = "api"\n',
        '[[standard]]\npath = "api"\n',
        '[standards]\npath = "api"\n',
        '[[standards]]\npath = "api"\nfiles = []\n',
        '[[standards]]\npath = "api"\n',
        '[[standards]]\npath = "/api"\nfiles = ["a.md"]\n',
        '[[standards]]\npath = "../x"\nfiles = ["a.md"]\n',
        '[[standards]]\npath = "."\nfiles = ["a.md"]\n',
        '[[standards]]\npath = "nope"\nfiles = ["a.md"]\n',
        '[[standards]]\npath = "API"\nfiles = ["a.md"]\n',
        '[[standards]]\npath = "api"\nfiles = ["a.md"]\n[[standards]]\npath = "api/"\nfiles = ["b.md"]\n',
    ],
)
def test_bad_entries_are_rejected(tmp_path: Path, toml: str) -> None:
    project = _repo(tmp_path)
    _write(project / ".harness.toml", toml)
    with pytest.raises(settings.SettingsError):
        settings.load_standards_entries(project)


def test_local_override_file_is_ignored(tmp_path: Path) -> None:
    project = _repo(tmp_path)
    _write(project / ".harness/local.toml", '[[standards]]\npath = "api"\nfiles = ["a.md"]\n')
    assert settings.load_standards_entries(project) == []


# ── FR-2 normalization and grouping ────────────────────────────────────────

def test_py_and_ts_yield_two_blocks(tmp_path: Path) -> None:
    project = _repo(tmp_path)
    _scoped(project)
    blocks = standards.resolve(project, ["api/a.py", "web/b.ts"])
    assert len(blocks) == 2
    ts = next(b for b in blocks if "web/b.ts" in b.files)
    assert "TypeScript strict" in ts.text and "Python 3.12" not in ts.text
    assert "No shell strings" in ts.text and "English identifiers" not in ts.text


def test_identical_chains_group(tmp_path: Path) -> None:
    project = _repo(tmp_path)
    _scoped(project)
    blocks = standards.resolve(project, ["web/b.ts", "web/admin/c.ts", "tools/d.sh"])
    assert [sorted(b.files) for b in blocks] == [["web/admin/c.ts", "web/b.ts"], ["tools/d.sh"]]


@pytest.mark.parametrize("offset", ["", "proj"])
def test_inputs_from_absolute_worktree_and_git_relative_paths(tmp_path: Path, offset: str) -> None:
    project = _repo(tmp_path, offset)
    _scoped(project)
    _write(project / ".harness.toml",
           (project / ".harness.toml").read_text() + '[worktrees]\ndir = ".custom/wt"\n')
    checkout = worktrees.create(project, "ticket/0001-a", "main")
    inner = checkout / offset if offset else checkout
    prefix = f"{offset}/" if offset else ""
    assert standards.normalize(project, str(inner / "api/a.py")) == "api/a.py"
    assert standards.normalize(project, str(project / "api/a.py")) == "api/a.py"
    assert standards.normalize(project, ".custom/wt/0001-a/" + prefix + "api/a.py") == "api/a.py"
    assert standards.normalize(project, prefix + "api/a.py", git_relative=True) == "api/a.py"


def test_outside_inputs_fail_or_are_skipped(tmp_path: Path) -> None:
    project = _repo(tmp_path, "proj")
    _scoped(project)
    with pytest.raises(standards.StandardsError, match="outside"):
        standards.resolve(project, ["../elsewhere.py"])
    with pytest.raises(standards.StandardsError, match="outside"):
        standards.resolve(project, ["sibling/x.py"], git_relative=True)
    skipped: list[str] = []
    blocks = standards.resolve(project, ["api/a.py", "../x.py"], skipped=skipped)
    assert skipped == ["../x.py"] and [b.files for b in blocks] == [["api/a.py"]]


# ── FR-3/4 merge ───────────────────────────────────────────────────────────

def test_merge_unit_is_the_h2_subtree_and_fences_are_not_headings(tmp_path: Path) -> None:
    root = ROOT_DOC + "\n```\n## not a heading\n```\n\n# smoke note kept\n"
    project = _repo(tmp_path, root_doc=root)
    _write(project / "d.md", "# T\n\n## language\n\n- scoped\n\n### Detail\n\n- deeper\n")
    _map(project, ("api", ["d.md"]))
    text = standards.resolve(project, ["api/a.py"])[0].text
    assert "- scoped" in text and "### Detail" in text and "English identifiers" not in text
    assert "## not a heading" in text and "# smoke note kept" in text
    assert "Applies everywhere." in text and text.index("language") < text.index("## Test strategy")


@pytest.mark.parametrize("doc", ["intro\n## A\n- x\n", "# T\n# U\n## A\n- x\n", "### early\n## A\n- x\n"])
def test_scoped_preamble_is_rejected(tmp_path: Path, doc: str) -> None:
    project = _repo(tmp_path)
    _write(project / "d.md", doc)
    _map(project, ("api", ["d.md"]))
    with pytest.raises(standards.StandardsError, match="d.md"):
        standards.resolve(project, ["api/a.py"])


def test_duplicate_headings_fail_and_name_both_documents(tmp_path: Path) -> None:
    project = _repo(tmp_path)
    _write(project / "one.md", "## A\n- x\n")
    _write(project / "two.md", "## a\n- y\n")
    _map(project, ("api", ["one.md", "two.md"]))
    with pytest.raises(standards.StandardsError, match=r"one\.md.*two\.md"):
        standards.resolve(project, ["api/a.py"])
    _write(project / "one.md", "## A\n- x\n## A\n- z\n")
    _map(project, ("api", ["one.md"]))
    with pytest.raises(standards.StandardsError, match="one.md"):
        standards.resolve(project, ["api/a.py"])


def test_repeated_document_counts_once_at_its_deepest_position(tmp_path: Path) -> None:
    project = _repo(tmp_path)
    _write(project / "shared.md", "## A\n- shared\n")
    _write(project / "mid.md", "## A\n- mid\n")
    _map(project, ("web", ["shared.md"]), ("web/admin", ["mid.md"]))
    assert "- mid" in standards.resolve(project, ["web/admin/c.ts"])[0].text
    _map(project, ("web", ["shared.md", "mid.md"]), ("web/admin", ["shared.md"]))
    with pytest.raises(standards.StandardsError):
        standards.resolve(project, ["web/b.ts"])  # same entry: both define A
    _map(project, ("web", ["shared.md"]), ("web/admin", ["shared.md"]))
    assert standards.resolve(project, ["web/admin/c.ts"])[0].text.count("- shared") == 1


# ── FR-5 validation ────────────────────────────────────────────────────────

def test_scoped_document_with_only_language_validates(tmp_path: Path, monkeypatch) -> None:
    project = _repo(tmp_path)
    _write(project / "d.md", "## Language\n\n- Go.\n")
    _map(project, ("api", ["d.md"]))
    monkeypatch.chdir(project)
    assert validator.main(["--all-scopes"]) == 0


def test_deeper_stub_over_good_section_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _repo(tmp_path)
    _write(project / "d.md", "## Language\n\nTODO\n")
    _map(project, ("api", ["d.md"]))
    monkeypatch.chdir(project)
    assert validator.main(["--all-scopes"]) == 1
    assert "api" in capsys.readouterr().err


def test_entries_without_root_fail_naming_it(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _repo(tmp_path, root_doc=None)
    _write(project / "d.md", "## Language\n\n- Go.\n")
    _map(project, ("api", ["d.md"]))
    monkeypatch.chdir(project)
    assert validator.main(["--all-scopes"]) == 1
    assert ".tickets/_standards.md" in capsys.readouterr().err


def test_all_scopes_reads_operator_config_from_main_checkout(tmp_path: Path, monkeypatch) -> None:
    project = _repo(tmp_path)
    _scoped(project)
    _write(project / ".harness/validators/standards_config.toml", 'required_sections = ["styling"]\n')
    checkout = worktrees.create(project, "ticket/0001-a", "main")
    monkeypatch.chdir(checkout)
    assert validator.main(["--all-scopes"]) == 1


# ── FR-6 document rules ────────────────────────────────────────────────────

@pytest.mark.parametrize("target", ["missing.md", "doc.txt", ".git/x.md", ".harness/x.md",
                                    ".worktrees/x.md", "big.md", "escape.md"])
def test_bad_documents_fail_with_no_output(tmp_path: Path, monkeypatch, capsys, target: str) -> None:
    project = _repo(tmp_path)
    for name in ("doc.txt", ".git/x.md", ".harness/x.md", ".worktrees/x.md"):
        _write(project / name, "## A\n- x\n")
    _write(project / "big.md", "## A\n" + "x" * (64 * 1024))
    outside = _write(tmp_path / "outside.md", "## A\n- x\n")
    (project / "escape.md").symlink_to(outside)
    _map(project, ("api", [target]))
    monkeypatch.chdir(project)
    assert standards.main(["resolve", "api/a.py"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and target in captured.err
    assert not (project / ".harness/standards").exists()


def test_documents_come_from_the_main_checkout(tmp_path: Path) -> None:
    project = _repo(tmp_path)
    _scoped(project)
    checkout = worktrees.create(project, "ticket/0001-a", "main")
    _write(checkout / "docs/py.md", "## Language\n\n- branch edit\n")
    text = standards.resolve(checkout, ["api/a.py"])[0].text
    assert "branch edit" not in text


# ── FR-7 root-only constructs ──────────────────────────────────────────────

@pytest.mark.parametrize(
    "body",
    [
        "```gates\nlint = \"x\"\n```", "```\n[gates]\n```", "```policy\n```",
        "```\n[external_gates]\n```", "parallel_gate_limit = 2", "sarif_output: true",
        "smoke_test_command: x", "smoke_test_mode: warn-only", "stale_threshold_days: 3",
        "language: Go", "framework: x", "runtime: x",
    ],
)
def test_root_only_constructs_rejected(tmp_path: Path, body: str) -> None:
    project = _repo(tmp_path)
    _write(project / "d.md", f"## A\n\n{body}\n")
    _map(project, ("api", ["d.md"]))
    with pytest.raises(standards.StandardsError, match="root"):
        standards.resolve(project, ["api/a.py"])


@pytest.mark.parametrize("heading", ["Custom Sections", "Commit Lint"])
def test_root_only_headings_rejected(tmp_path: Path, heading: str) -> None:
    project = _repo(tmp_path)
    _write(project / "d.md", f"## {heading}\n\n- x\n")
    _map(project, ("api", ["d.md"]))
    with pytest.raises(standards.StandardsError, match="root"):
        standards.resolve(project, ["api/a.py"])


def test_prose_mentions_are_allowed(tmp_path: Path) -> None:
    project = _repo(tmp_path)
    _write(project / "d.md", "## A\n\n- Never set sarif_output: here.\n# smoke_test_command: x\n")
    _map(project, ("api", ["d.md"]))
    standards.resolve(project, ["api/a.py"])


# ── FR-9 output files ──────────────────────────────────────────────────────

def test_all_scope_output_covers_every_chain(tmp_path: Path) -> None:
    project = _repo(tmp_path)
    _scoped(project)
    base, *scopes = standards.resolve_all(project)
    assert "No shell strings" in base.text and "Applies everywhere." in base.text
    assert "English identifiers" not in base.text
    by_label = {b.label: b.text for b in scopes}
    assert set(by_label) == {"api/", "web/", "(everything else)"}
    assert "English identifiers" in by_label["(everything else)"]
    assert "CSS modules" in by_label["web/"] and "Python 3.12" in by_label["api/"]
    assert "CSS modules" not in by_label["api/"]


def test_resolve_prints_a_unique_file_under_the_main_checkout(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _repo(tmp_path)
    _scoped(project)
    checkout = worktrees.create(project, "ticket/0001-a", "main")
    monkeypatch.chdir(checkout)

    def run(_: int) -> Path:
        return standards.write_output(project, standards.resolve(project, ["api/a.py"]))

    with ThreadPoolExecutor(4) as pool:
        paths = list(pool.map(run, range(8)))
    assert len(set(paths)) == 8
    assert standards.main(["resolve", "api/a.py"]) == 0
    printed = Path(capsys.readouterr().out.strip())
    assert printed.parent == project.resolve() / ".harness" / "standards"
    assert "Python 3.12" in printed.read_text(encoding="utf-8")


def test_oversized_output_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _repo(tmp_path)
    for index in range(3):
        _write(project / f"d{index}.md", f"## S{index}\n" + "y" * 50_000 + "\n")
    _map(project, ("api", ["d0.md", "d1.md", "d2.md"]))
    monkeypatch.chdir(project)
    assert standards.main(["resolve", "api/a.py"]) == 1
    assert capsys.readouterr().out == ""


def test_mode_command(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _repo(tmp_path)
    monkeypatch.chdir(project)
    assert standards.main(["mode"]) == 0
    assert capsys.readouterr().out.strip() == "root-only"
    _scoped(project)
    assert standards.main(["mode"]) == 0
    assert capsys.readouterr().out.strip() == "scoped"
    _write(project / ".harness.toml", "[standard]\n")
    assert standards.main(["mode"]) == 1


# ── FR-12 /init support ────────────────────────────────────────────────────

def test_discover_skips_vendored_and_worktrees(tmp_path: Path) -> None:
    project = _repo(tmp_path)
    for name in ("api/pyproject.toml", "web/package.json", "node_modules/p/package.json",
                 "pyproject.toml", ".hidden/go.mod"):
        _write(project / name, "x\n")
    checkout = worktrees.create(project, "ticket/0001-a", "main")
    _write(checkout / "svc/go.mod", "x\n")
    assert standards.discover(project) == ["api", "web"]


def test_write_asks_for_rerun_while_root_is_a_stub(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _repo(tmp_path, root_doc="## Language\n\n- (e.g.) x\n")
    monkeypatch.chdir(project)
    assert standards.main(["write", "--path", "api", "--file", ".tickets/standards/py.md"]) == 1
    assert "re-run" in capsys.readouterr().err
    assert not (project / ".harness.toml").exists()


def test_check_writes_nothing_and_write_is_idempotent(tmp_path: Path, monkeypatch) -> None:
    project = _repo(tmp_path)
    _write(project / ".harness.toml", "[gates]\ntimeout = 5\n")
    monkeypatch.chdir(project)
    args = ["--path", "api", "--file", ".tickets/standards/py.md"]
    assert standards.main(["check", *args]) == 0
    assert not (project / ".tickets/standards").exists()
    assert standards.main(["write", *args]) == 0
    first = (project / ".harness.toml").read_text()
    assert standards.main(["write", *args]) == 0
    assert (project / ".harness.toml").read_text() == first and "[gates]" in first
    assert validator.main(["--all-scopes"]) == 0
    assert standards.main(["write", "--path", "api", "--file", "other.md"]) == 1


# ── NFR ────────────────────────────────────────────────────────────────────

def test_output_independent_of_declaration_order(tmp_path: Path) -> None:
    project = _repo(tmp_path)
    _scoped(project)
    first = standards.render(standards.resolve_all(project))
    _map(project, ("web", ["docs/ts.md"]), ("api", ["docs/py.md"]))
    assert standards.render(standards.resolve_all(project)) == first


def test_no_entries_leaves_positional_validator_unchanged(tmp_path: Path, monkeypatch) -> None:
    project = _repo(tmp_path)
    monkeypatch.chdir(project)
    assert validator.main([".tickets/_standards.md"]) == 0
    assert validator.main(["--all-scopes"]) == 0
    assert validator.main([]) == 2


def test_cli_runs_as_a_script(tmp_path: Path) -> None:
    import sys

    project = _repo(tmp_path)
    root = Path(__file__).resolve().parent.parent
    for argv in ([str(root / "lib/standards.py"), "mode"],
                 [str(root / "validators/standards_validator.py"), "--all-scopes"]):
        proc = subprocess.run([sys.executable, *argv], cwd=project, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr


# ── FR-8/10/11/12 content ──────────────────────────────────────────────────

_ROOT = Path(__file__).resolve().parent.parent


def _doc(rel: str) -> str:
    return (_ROOT / rel).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "rel,target",
    [
        ("commands/problem.md", "resolve --all"),
        ("context/flows/build-ticket.md", "resolve <target_file>"),
        ("context/flows/build-spec.md", "resolve <target_file>"),
        ("context/flows/write-spec-ticket.md", "resolve --all"),
        ("context/flows/write-spec-spec.md", "resolve --all"),
        ("context/flows/repair-escalation.md", "resolve <target files>"),
        ("context/flows/autopilot-batch.md", "--git-relative --skip-outside"),
        ("skills/review/SKILL.md", "--git-relative --skip-outside"),
        ("skills/critique/SKILL.md", "resolve <reviewed files> --skip-outside"),
    ],
)
def test_flows_validate_resolve_and_halt(rel: str, target: str) -> None:
    text = _doc(rel)
    block = next(line for line in text.splitlines() if line.startswith("**Scoped standards.**"))
    assert 'standards.py" mode' in block and "--all-scopes" in block and target in block
    assert "`root-only`: nothing changes" in block and "**skip** the `_standards.md` include" in block
    assert "**halts**" in block


@pytest.mark.parametrize("rel", ["commands/problem.md", "context/flows/build-ticket.md"])
def test_scoped_branch_precedes_the_include(rel: str) -> None:
    text = _doc(rel)
    assert text.index("**Scoped standards.**") < text.index("load it via")


def test_agent_briefs_receive_blocks() -> None:
    assert "standards block" in _doc("agents/craft.md")
    assert "=== STANDARDS for" in _doc("context/critic-brief.md")
    build = _doc("context/flows/build-ticket.md")
    assert build.count("When standards are `scoped`") == 2


def test_init_checks_confirms_then_writes() -> None:
    text = _doc("commands/init.md")
    step = text.split("### 5a", 1)[1].split("### 6", 1)[0]
    assert step.index("discover") < step.index(" check --path") < step.index("confirmation") < step.index(" write --path")
    assert "re-run /init" in step


# ── critic round 1 ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("target", [".harness/standards/py.md", ".worktrees/py.md", ".git/py.md"])
def test_new_documents_obey_the_location_rules(tmp_path: Path, monkeypatch, target: str) -> None:
    project = _repo(tmp_path)
    monkeypatch.chdir(project)
    assert standards.main(["write", "--path", "api", "--file", target]) == 1
    assert not (project / target).exists() and not (project / ".harness.toml").exists()


def test_bad_worktree_setting_fails_in_a_nested_project(tmp_path: Path) -> None:
    project = _repo(tmp_path, "proj")
    _scoped(project)
    _write(project / ".harness.toml",
           (project / ".harness.toml").read_text() + '[worktrees]\ndir = "../x"\n')
    with pytest.raises(standards.StandardsError):
        standards.resolve(project, ["api/a.py"])


def test_agent_briefs_name_a_runnable_command() -> None:
    build = _doc("context/flows/build-ticket.md")
    for line in build.splitlines():
        if "When standards are `scoped`" in line:
            assert 'python3 "${CLAUDE_PLUGIN_ROOT}/lib/standards.py" resolve <' in line
            assert "contents of the printed file" in line and "halt" in line
    assert "standards file" in _doc("commands/problem.md").split("### The shared brief", 1)[1][:1500]
