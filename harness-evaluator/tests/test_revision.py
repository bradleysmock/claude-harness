"""FR-3 stripped-revision inventory and FR-4 comparable plugin layouts."""

import subprocess
from pathlib import Path

import pytest

from evalkit.agent import ClaudeAgent
from evalkit.config import DEFAULT_STRIP_DIRS, load_plugin_set
from evalkit.model import Step
from evalkit.revision import RevisionError, export_revision

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "harness-evaluator" / "configs" / "code-harness.toml"


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, check=True, capture_output=True
    )


def write(root: Path, files: dict[str, str]):
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    write(root, {
        "alpha/commands/build.md": "build",
        "alpha/lib/core.py": "x = 1",
        "alpha/tests/test_core.py": "assert True",
        "alpha/lib/test_inline.py": "",
        "alpha/conftest.py": "",
        "alpha/docs/design.md": "",
        "alpha/README.md": "",
        "alpha/.tickets/0001-x/problem.md": "answer",
        "alpha/skills/s/fixtures/case/problem.md": "answer",
        "harness-evaluator/tasks/task-01/grader/grade.py": "secret",
        "other/commands/x.md": "",
    })
    git(root, "add", "-A")
    git(root, "commit", "-qm", "layout a")
    return root


def plugin_set(tmp_path, name, plugins, commands):
    cfg = tmp_path / f"{name}.toml"
    lines = [f'name = "{name}"', f"plugins = {plugins!r}".replace("'", '"'), "[commands]"]
    lines += [f'"{k}" = "{v}"' for k, v in commands.items()]
    cfg.write_text("\n".join(lines) + "\n")
    return load_plugin_set(cfg)


def test_inventory_keeps_runtime_files_and_drops_tickets_tests_docs(repo, tmp_path):
    ps = plugin_set(tmp_path, "a", ["alpha"], {"build.generate": "/alpha:build"})
    inventory = export_revision(repo, "HEAD", ps, tmp_path / "out")
    assert inventory == ["alpha/commands/build.md", "alpha/lib/core.py"]


def test_only_committed_plugin_directories_are_exported(repo, tmp_path):
    (repo / "alpha" / "commands" / "uncommitted.md").write_text("dirty")
    ps = plugin_set(tmp_path, "a", ["alpha"], {"build.generate": "/alpha:build"})
    inventory = export_revision(repo, "HEAD", ps, tmp_path / "out")
    assert not any(p.startswith(("harness-evaluator/", "other/")) for p in inventory)
    assert "alpha/commands/uncommitted.md" not in inventory


def test_missing_plugin_directory_is_an_error(repo, tmp_path):
    ps = plugin_set(tmp_path, "z", ["nope"], {})
    with pytest.raises(RevisionError):
        export_revision(repo, "HEAD", ps, tmp_path / "out")


def test_real_repository_revision_has_no_tickets_tests_or_docs(tmp_path):
    ps = load_plugin_set(CONFIG)
    inventory = export_revision(REPO, "HEAD", ps, tmp_path / "out")
    parts = {part for path in inventory for part in Path(path).parts[:-1]}
    assert not parts & set(DEFAULT_STRIP_DIRS)
    assert not any(Path(p).name.startswith("test_") or Path(p).name == "conftest.py" for p in inventory)
    assert "code-harness/commands/build.md" in inventory
    assert "test-harness/commands/characterize.md" in inventory


def test_two_plugin_layouts_map_the_same_logical_steps(repo, tmp_path):
    # Layout B splits the plugin in two and renames the commands.
    write(repo, {"gates/commands/check.md": "", "delivery/commands/make.md": ""})
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "layout b")
    a = plugin_set(tmp_path, "a", ["alpha"], {"build.generate": "/alpha:build"})
    b = plugin_set(tmp_path, "b", ["gates", "delivery"], {"build.generate": "/delivery:make"})
    assert export_revision(repo, "HEAD~1", a, tmp_path / "a")
    inv_b = export_revision(repo, "HEAD", b, tmp_path / "b")
    assert {p.split("/")[0] for p in inv_b} == {"gates", "delivery"}

    step = Step("build.generate", "add slugify")
    agent = ClaudeAgent()
    argv_a = agent.step_argv(a.slash_command(step), a.plugins, 5.0, None)
    argv_b = agent.step_argv(b.slash_command(step), b.plugins, 5.0, None)
    assert argv_a[-1] == "/alpha:build add slugify"
    assert argv_b[-1] == "/delivery:make add slugify"
    assert argv_b.count("--plugin-dir") == 2 and "/harness/delivery" in argv_b


def test_unmapped_logical_command_is_reported(tmp_path):
    ps = plugin_set(tmp_path, "a", ["alpha"], {})
    with pytest.raises(KeyError, match="design.spec"):
        ps.slash_command(Step("design.spec"))
