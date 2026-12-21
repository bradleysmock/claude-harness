"""The plugin scaffold (ticket 0094: FR-1..FR-5, FR-10, FR-11, NFR-1). Weland-owned."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
REPO = PLUGIN_ROOT.parent
SOURCE = REPO / "code-harness"
MANIFEST: dict[str, Any] = tomllib.loads((PLUGIN_ROOT / "copied.toml").read_text(encoding="utf-8"))
FILES = {entry["dest"]: entry for entry in MANIFEST["file"]}
OWNED = {entry["path"]: entry for entry in MANIFEST.get("owned", [])}
EXCLUDED = {entry["path"]: entry for entry in MANIFEST.get("test_exclude", [])}
FIRST_PARTY = ("lib", "gates", "validators", "hooks", "skills", "tools", "harness_core")
#: Required copies (FR-2), besides the wholly copied directories.
LISTED = {
    "lib/memory.py": "lib/memory.py", "lib/worktrees.py": "lib/worktrees.py",
    "lib/gitio.py": "lib/gitio.py", "lib/settings.py": "lib/settings.py",
    "lib/models.py": "lib/models.py", "lib/sarif_output.py": "lib/sarif_output.py",
    "lib/server.py": "lib/server.py",
    "validators/standards_validator.py": "validators/standards_validator.py",
    "bin/weland-server": "bin/harness-server",
}


def source_available() -> bool:
    probe = subprocess.run(["git", "-C", str(PLUGIN_ROOT), "rev-parse", "--verify", "--quiet",
                            "HEAD:code-harness"], capture_output=True, check=False)
    return probe.returncode == 0 and SOURCE.is_dir()


needs_source = pytest.mark.skipif(not source_available(), reason="source repository absent")


# --------------------------------------------------------------------------- FR-1


def test_plugin_manifest() -> None:
    data = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert (data["name"], data["displayName"], data["version"]) == ("welandes-smiddan", "Welandes Smiððan", "0.2.0")
    assert data["mcpServers"] == {"weland": {"command": "bash", "args": ["${CLAUDE_PLUGIN_ROOT}/bin/weland-server"]}}
    assert "hooks" not in data
    assert (PLUGIN_ROOT / "bin" / "weland-server").stat().st_mode & 0o111


def test_python_stack_files() -> None:
    pyproject = tomllib.loads((PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["name"] == "welandes-smiddan"
    assert "mypy" in pyproject["tool"] and "bandit" in pyproject["tool"]
    assert "mcp" in (PLUGIN_ROOT / "requirements.txt").read_text(encoding="utf-8")


@needs_source
def test_marketplace_entry() -> None:
    market = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    names = [p["name"] for p in market["plugins"]]
    assert len(names) == len(set(names))
    entry = next(p for p in market["plugins"] if p["name"] == "welandes-smiddan")
    plugin = json.loads((REPO / entry["source"] / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert (entry["name"], entry["version"]) == (plugin["name"], plugin["version"])
    other_keys = set(market["plugins"][0])
    assert set(entry) <= other_keys | {"name", "source", "version"}


# --------------------------------------------------------------------------- FR-2


def first_party_imports(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules |= {f"{node.module}.{alias.name}" for alias in node.names} | {node.module}
    return modules


def resolves(root: Path, module: str) -> bool:
    """``module`` (or ``package.name`` from a from-import) is a module or package under ``root``."""
    parts = module.split(".")
    for end in (len(parts), len(parts) - 1):
        if end < 1:
            continue
        base = root.joinpath(*parts[:end])
        if base.with_suffix(".py").is_file() or (base / "__init__.py").is_file():
            return True
    return False


#: Copied source files, as code-harness paths (``lib/memory.py``) and as modules (``lib.memory``).
COPIED_SOURCES = {entry["source"] for entry in MANIFEST["file"] if not entry["dest"].startswith("tests/")}
COPIED_MODULES = {s.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
                  for s in COPIED_SOURCES if s.endswith(".py")}
#: A path literal naming a code-harness file (``"hooks/x.py"``, ``'context/flows/a.md'``).
PATH_LITERAL = re.compile(r"(?:^|[\"'/])((?:lib|gates|validators|hooks|commands|context|skills|bin|agents|templates|tools)/[\w./-]*)")


#: Packages only partly copied: a name from them must be a copied module.
PACKAGES = ("lib", "validators")


def copied_module(module: str) -> bool:
    """``module`` is a copied module, or a name imported from one (``lib.memory.SQLiteFailureMemory``)."""
    parent = module.rsplit(".", 1)[0]
    return module in COPIED_MODULES or (parent in COPIED_MODULES and parent not in PACKAGES)


#: A path built with ``/`` from string parts: ``"hooks" / "x.py"`` or ``/ "commands" / f"{n}.md"``.
JOINED_PATH = re.compile(
    r"""["'](lib|gates|validators|hooks|commands|context|skills|bin|agents|templates|tools)["']\s*/\s*f?["']([^"']*)["']""")


#: ``... / "hooks"``: a directory Weland copies nothing from, joined onto a path.
UNCOPIED_DIR = re.compile(r"""/\s*["'](hooks|commands|skills|agents|templates|tools)["']""")


def joined_paths(text: str) -> list[str]:
    """``/``-joined path parts as ``dir/name`` (an f-string name keeps its braces)."""
    joined = [f"{m.group(1)}/{m.group(2)}" for m in JOINED_PATH.finditer(text)]
    return joined + [f"{m.group(1)}/" for m in UNCOPIED_DIR.finditer(text)]


def outside_paths(text: str) -> list[str]:
    """Path literals (slash-separated or ``/``-joined) naming code-harness files Weland did not copy."""
    found = []
    for path in [m.group(1) for m in PATH_LITERAL.finditer(text)] + joined_paths(text):
        if path in ("lib/", "validators/", "gates/", "context/panels/") or path.startswith(("gates/", "context/panels")):
            continue
        if path.startswith(("lib/", "validators/")) and any(path.startswith(s) for s in COPIED_SOURCES):
            continue
        if path.startswith("bin/") and "harness-server" not in path:
            continue  # a stand-in tool in a temp dir (``bin/npx``), not a plugin file
        found.append(f"path {path}")
    return found


def closure_problems(root: Path, test: Path, seen: frozenset[str] = frozenset()) -> tuple[list[str], bool]:
    """(problems, imports a copied module) for a code-harness test file under ``root``.

    A problem is an import of an uncopied first-party module, an importlib load,
    or a path literal naming an uncopied plugin file; helper modules in
    ``tests/`` are followed."""
    problems: list[str] = []
    uses_copied = False
    helpers = {p.stem for p in (root / "tests").glob("*.py") if not p.name.startswith("test_")}
    for module in sorted(first_party_imports(test)):
        top = module.split(".")[0]
        if top in FIRST_PARTY:
            if copied_module(module):
                uses_copied = uses_copied or not module.startswith("lib.weland_paths")
            elif module not in ("lib", "gates", "validators"):
                problems.append(f"import {module}")
        elif top in helpers and top not in seen and top != "conftest":
            sub, _ = closure_problems(root, root / "tests" / f"{top}.py", seen | {top})
            problems += [f"{top}: {p}" for p in sub]
    text = test.read_text(encoding="utf-8")
    if "import_module(" in text:
        problems.append("importlib.import_module")  # the module name is not a path to check
    # spec_from_file_location loads a file by path; the path checks below cover it.
    problems += [f"fixture {name}" for name in sorted(conftest_only_fixtures(root) & requested_fixtures(test))]
    return problems + outside_paths(text), uses_copied


def fixture_names(conftest: Path) -> set[str]:
    """Names of the ``@pytest.fixture`` functions a conftest defines."""
    if not conftest.is_file():
        return set()
    names = set()
    for node in ast.walk(ast.parse(conftest.read_text(encoding="utf-8"))):
        if isinstance(node, ast.FunctionDef) and any(
                "fixture" in ast.unparse(d) for d in node.decorator_list):
            names.add(node.name)
    return names


def conftest_only_fixtures(root: Path) -> set[str]:
    """Fixtures ``root``'s conftest files define that Weland's do not."""
    theirs = fixture_names(root / "conftest.py") | fixture_names(root / "tests" / "conftest.py")
    ours = fixture_names(PLUGIN_ROOT / "conftest.py") | fixture_names(PLUGIN_ROOT / "tests" / "conftest.py")
    return theirs - ours


def requested_fixtures(test: Path) -> set[str]:
    """Fixture names a test file asks for: test-function parameters and ``usefixtures`` strings."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(test.read_text(encoding="utf-8"))):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names |= {arg.arg for arg in node.args.args}
        elif isinstance(node, ast.Call) and ast.unparse(node.func).endswith("usefixtures"):
            names |= {a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)}
    return names


def test_copied_modules_import_only_copied_or_owned_modules() -> None:
    problems = []
    for dest in [*FILES, *OWNED]:
        path = PLUGIN_ROOT / dest
        if path.suffix != ".py" or dest.startswith("tests/") or not path.is_file():
            continue
        for module in first_party_imports(path):
            if module.split(".")[0] in ("lib", "gates", "validators") and not resolves(PLUGIN_ROOT, module):
                problems.append(f"{dest}: {module}")
    assert problems == []


def test_every_listed_source_is_copied() -> None:
    for dest, source in LISTED.items():
        assert FILES[dest]["source"] == source
    for row in MANIFEST["dir"]:
        assert row["source"] == row["dest"]
        assert all(e.get("reason") for e in row.get("exclude", []))


@needs_source
def test_copied_tests_are_exactly_the_qualifying_code_harness_tests() -> None:
    copied = {d for d in FILES if d.startswith("tests/test_")}
    expected = set()
    for test in sorted((SOURCE / "tests").glob("test_*.py")):
        problems, uses = closure_problems(SOURCE, test)
        dest = f"tests/{test.name}"
        if uses and not problems and dest not in EXCLUDED:
            expected.add(dest)
    assert copied == expected
    assert copied.isdisjoint(EXCLUDED)


def test_copied_tests_close_over_the_copied_set() -> None:
    for dest in (d for d in FILES if d.startswith("tests/test_")):
        problems, uses = closure_problems(PLUGIN_ROOT, PLUGIN_ROOT / dest)
        problems = [p for p in problems if not p.startswith("import lib.weland_paths")]
        assert uses and problems == [], (dest, problems)


def test_every_test_exclusion_has_a_reason_and_the_readme_lists_both_sets() -> None:
    assert all(entry.get("reason") for entry in EXCLUDED.values())
    readme = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")
    included = readme.split("### Included code-harness tests", 1)[1].split("###", 1)[0]
    excluded = readme.split("### Excluded code-harness tests", 1)[1]
    listed_in = set(re.findall(r"^- `(test_[\w.]+\.py)`$", included, re.M))
    listed_out = set(re.findall(r"^- `(test_[\w.]+\.py)`:", excluded, re.M))
    assert listed_in == {d.removeprefix("tests/") for d in FILES if d.startswith("tests/test_")}
    assert listed_out == {p.removeprefix("tests/") for p in EXCLUDED}


# --------------------------------------------------------------------------- FR-3


def test_manifest_schema_and_patches() -> None:
    assert MANIFEST["source_root"] == "code-harness"
    for dest, entry in FILES.items():
        assert set(entry) == {"dest", "source", "source_blob", "dest_sha256"}
        assert re.fullmatch(r"[0-9a-f]{40}", entry["source_blob"]), dest
        assert re.fullmatch(r"[0-9a-f]{64}", entry["dest_sha256"]), dest
    assert all(set(o) == {"path", "reason"} and o["reason"] for o in OWNED.values())
    patches = {p.relative_to(PLUGIN_ROOT / "copied" / "patches").as_posix().removesuffix(".patch")
               for p in (PLUGIN_ROOT / "copied" / "patches").rglob("*.patch")}
    assert patches <= set(FILES)
    for dest in patches:
        text = (PLUGIN_ROOT / "copied" / "patches" / f"{dest}.patch").read_text(encoding="utf-8")
        assert text.startswith(f"--- a/{FILES[dest]['source']}\n+++ b/{dest}\n")


# --------------------------------------------------------------------------- FR-4


LEDGER_TOOLS = {"ledger_research", "ledger_design", "ledger_build", "ledger_read"}


def test_server_exposes_exactly_seven_tools() -> None:
    """The seven phase-1 tools, beside the ledger's four (ticket 0100): eleven in all."""
    from lib import server

    assert server.mcp.name == "weland"
    names = {tool.name for tool in server.mcp._tool_manager.list_tools()}
    assert names - LEDGER_TOOLS == {"gate_run_on_dir", "gate_run_red_check", "repair_run", "artifact",
                                    "memory", "context_fetch", "doctor"}
    assert LEDGER_TOOLS <= names
    assert len(names) == 11
    text = (PLUGIN_ROOT / "lib" / "server.py").read_text(encoding="utf-8")
    assert "lib.dag" not in text and "spec_load" not in text


def test_artifact_save_then_repair_run(tmp_path: Path) -> None:
    from lib import server

    implementation = "def add(a: int, b: int) -> int:\n    return a - b\n"
    tests = "from implementation import add\n\n\ndef test_add() -> None:\n    assert add(1, 2) == 3\n"
    run_id = server.artifact("save", str(tmp_path), spec_id="add", implementation=implementation,
                             tests=tests, outcome="in_progress", attempts=1, gate_results=[])
    assert (tmp_path / ".weland" / "results" / f"{run_id}.json").is_file()
    diff = ("--- a/implementation\n+++ b/implementation\n@@ -1,2 +1,2 @@\n"
            " def add(a: int, b: int) -> int:\n-    return a - b\n+    return a + b\n")
    result = json.loads(server.repair_run(run_id, diff, "python", str(tmp_path)))
    assert "error" not in result, result
    stored = json.loads(server.artifact("load", str(tmp_path), run_id=run_id))
    assert "a + b" in stored["implementation"]


# --------------------------------------------------------------------------- FR-5


def test_weland_paths() -> None:
    from lib import weland_paths as wp

    assert (wp.CONFIG_FILE, wp.LOCAL_CONFIG_FILE, wp.STANDARDS_FILE, wp.THRESHOLDS_FILE) == (
        ".weland/config.toml", ".weland/local.toml", ".weland/_standards.md", ".weland/_thresholds.yaml")
    assert (wp.MEMORY_DB, wp.RESULTS_DIR, wp.SARIF_FILE, wp.GATE_LOGS_DIR, wp.TEST_BASELINES_DIR,
            wp.VALIDATORS_DIR) == (".weland/memory.db", ".weland/results", ".weland/results.sarif",
                                   ".weland/gate-logs", ".weland/test-baselines", ".weland/validators")
    assert wp.WORKTREE_ROOT != wp.WORKTREE_FALLBACK_ROOT
    assert wp.WORKTREE_ROOT.startswith(".weland-worktrees")
    assert wp.WORKTREE_FALLBACK_ROOT.startswith(".weland-worktrees")
    assert wp.worktree_folder("weland/X") == "X"
    assert {".git", ".weland", ".tickets", ".harness"} <= wp.RESERVED_NAMES
    assert (wp.LEDGER_BRANCH, wp.ENV_PYTHON, wp.ENV_ALLOW_MISSING_SECRETS_SCANNER) == (
        "weland-ledger", "WELAND_PYTHON", "WELAND_ALLOW_MISSING_SECRETS_SCANNER")


def test_copies_route_through_weland_paths() -> None:
    from gates import _baseline, secrets
    from lib import gitio, settings, worktrees

    assert gitio.TICKETS_BRANCH == "weland-ledger"
    assert settings.SETTINGS_FILE == ".weland/config.toml"
    assert worktrees.DEFAULT_ROOT == ".weland-worktrees"
    assert secrets._OPT_OUT_ENV == "WELAND_ALLOW_MISSING_SECRETS_SCANNER"
    assert _baseline.BASELINE_SUBDIR == Path(".weland/test-baselines")
    assert "--all-scopes" not in (PLUGIN_ROOT / "validators" / "standards_validator.py").read_text(encoding="utf-8")


def _coverage_project(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    (project / ".weland").mkdir(parents=True)
    (project / ".weland" / "_thresholds.yaml").write_text("min_coverage_python: 50\n")
    return project


@pytest.mark.parametrize("with_run_dir", [True, False])
def test_coverage_writes_sidecars_only_into_run_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                    with_run_dir: bool) -> None:
    from gates import coverage

    project = _coverage_project(tmp_path)
    monkeypatch.setattr(coverage, "_detect_tool", lambda language: "pytest")
    monkeypatch.setattr(coverage, "_compute_delta", lambda *args: None)

    def runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout="TOTAL 10 2 80%\n", stderr="")

    run_dir = tmp_path / "run" if with_run_dir else None
    result = coverage.run_coverage_gate(str(project), "python", str(project / ".weland" / "_standards.md"),
                                        "main", _runner=runner, run_dir=run_dir)
    assert result.passed
    written = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("gate-findings.*"))
    assert written == (["run/gate-findings.json", "run/gate-findings.md"] if with_run_dir else [])


@pytest.mark.parametrize("with_run_dir", [True, False])
def test_gate_run_on_dir_threads_run_dir_to_the_coverage_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                              with_run_dir: bool) -> None:
    from gates import coverage
    from lib import server

    project = _coverage_project(tmp_path)
    (project / "pyproject.toml").write_text('[project]\nname = "p"\nversion = "0"\n')
    (project / ".weland" / "_standards.md").write_text("# standards\n")
    monkeypatch.setattr(coverage, "_detect_tool", lambda language: "pytest")
    monkeypatch.setattr(coverage, "_compute_delta", lambda *args: None)
    real = coverage.run_coverage_gate

    def measured(directory: str, language: str, standards_path: Any, base_ref: str, **kwargs: Any) -> Any:
        def runner(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 0, stdout="TOTAL 10 2 80%\n", stderr="")
        return real(directory, language, standards_path, base_ref, _runner=runner,
                    run_dir=kwargs.get("run_dir"))

    monkeypatch.setattr(coverage, "run_coverage_gate", measured)
    import gates

    monkeypatch.setattr(gates, "_language_suite_on_dir",
                        lambda *a, **k: [gates.GateResult("test", True, [], 1)])
    monkeypatch.setattr("gates.secrets.run_secrets_gate", lambda d: gates.GateResult("secrets", True, [], 0))
    run_dir = tmp_path / "run"
    kwargs = {"run_dir": str(run_dir)} if with_run_dir else {}
    payload = json.loads(server.gate_run_on_dir(str(project), "python", str(project), fail_fast=False, **kwargs))
    assert "passed" in payload, payload
    sidecars = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("gate-findings.json"))
    assert sidecars == (["run/gate-findings.json"] if with_run_dir else [])


def test_relocated_files_are_read_from_weland_paths() -> None:
    from lib import weland_paths as wp
    from validators import standards_validator

    assert standards_validator.CONFIG_PATH == Path(wp.STANDARDS_VALIDATOR_CONFIG)
    # The coverage gate reads its floors beside the standards file it is given.
    assert (Path(wp.STANDARDS_FILE).parent / "_thresholds.yaml").as_posix() == wp.THRESHOLDS_FILE
    assert '"_thresholds.yaml"' in (PLUGIN_ROOT / "gates" / "coverage.py").read_text(encoding="utf-8")


def test_push_consults_no_ticket_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    from lib import gitio

    calls: list[tuple[str, ...]] = []

    def fake_git(repo: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(gitio, "git", fake_git)
    gitio.push(Path("."), "origin", "main")
    assert calls == [("push", "origin", "main")]
    assert "storage" not in (PLUGIN_ROOT / "lib" / "gitio.py").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- FR-10


def _sample(tmp_path: Path) -> Path:
    sample = tmp_path / "sample"
    sample.mkdir()
    (sample / "pyproject.toml").write_text('[project]\nname = "sample"\nversion = "0"\n')
    (sample / "mod.py").write_text("def one() -> int:\n    return 1\n")
    return sample


def test_doctor_and_gate_tools_on_a_plain_python_repo(tmp_path: Path) -> None:
    from lib import server

    sample = _sample(tmp_path)
    report = json.loads(server.doctor(str(sample)))
    assert "output" in report and "python" in report["output"].lower()
    gate = json.loads(server.gate_run_on_dir(str(sample), "auto", str(sample), fail_fast=False))
    assert "passed" in gate, gate
    assert not (sample / ".tickets").exists() and not (sample / ".harness").exists()


@pytest.mark.parametrize(("name", "tool"), [("weland-doctor", "doctor"), ("weland-gate", "gate_run_on_dir")])
def test_commands_use_only_weland_tools(name: str, tool: str) -> None:
    text = (PLUGIN_ROOT / "commands" / f"{name}.md").read_text(encoding="utf-8")
    assert f"`weland` MCP server's `{tool}` tool" in text
    for forbidden in ("ticket", "policy", "flaky", "comment", "/gate ", "harness"):
        assert forbidden not in text.lower()


# --------------------------------------------------------------------------- NFR-1


@needs_source
def test_code_harness_is_unchanged_on_this_branch() -> None:
    """Code-harness changes on this branch reach Weland only as synced copies.

    0094 itself changed nothing under code-harness. Later branches may, but
    every copied file must then be re-imported or recorded on the same branch,
    so no copied source differs from its recorded blob."""
    import sys

    result = subprocess.run([sys.executable, str(PLUGIN_ROOT / "tools" / "drift.py"), "check"],
                            capture_output=True, text=True, check=False)
    source_kinds = ("SOURCE_CHANGED", "SOURCE_ADDED", "SOURCE_MISSING", "BASELINE_UNRESOLVABLE")
    assert [line for line in result.stdout.splitlines() if line.startswith(source_kinds)] == []


def test_imports_resolve_to_weland() -> None:
    import gates
    import lib

    assert Path(gates.__file__).resolve().is_relative_to(PLUGIN_ROOT)
    assert Path(lib.__file__).resolve().is_relative_to(PLUGIN_ROOT)
    readme = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")
    assert "suites run separately" in readme
