"""Weland never touches code-harness state (ticket 0094, FR-6). Weland-owned.

Two proofs: a token scan of the copied modules, the launcher and Weland's
commands, and an audited subprocess that runs Weland's tools on a sample repo
booby-trapped with ``.tickets/``, ``.harness.toml`` and ``.harness/memory.db``.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent

TOKENS = re.compile(r"\.tickets|\.harness[\w./-]*|harness-tickets|HARNESS_")

#: (file, stripped line) → why the token there is not a coupling.
ALLOWED: dict[tuple[str, str], str] = {
    ("lib/worktrees.py", "_HARNESS_PREFIXES = weland_paths.WORKTREE_BRANCH_PREFIXES"):
        "identifier kept from the copy; its value is Weland's own branch prefix",
    ("lib/worktrees.py", "and entry.branch.startswith(_HARNESS_PREFIXES)"):
        "use of the identifier above",
    ("lib/worktrees.py", "if not branch.startswith(_HARNESS_PREFIXES):"):
        "use of the identifier above",
    ("lib/worktrees.py", "harness = bool(entry.branch and entry.branch.startswith(_HARNESS_PREFIXES))"):
        "use of the identifier above",
}


def scanned_files() -> list[Path]:
    """The copied Python modules (from copied.toml), the launcher and Weland's commands."""
    manifest = tomllib.loads((PLUGIN_ROOT / "copied.toml").read_text(encoding="utf-8"))
    copied = [PLUGIN_ROOT / entry["dest"] for entry in manifest["file"]
              if entry["dest"].endswith(".py") and not entry["dest"].startswith("tests/")]
    # weland_paths.py names code-harness's state on purpose, to reserve it; the
    # other owned modules (the ledger) must not mention it.
    owned = [PLUGIN_ROOT / entry["path"] for entry in manifest["owned"]
             if entry["path"].startswith("lib/") and entry["path"].endswith(".py")
             and entry["path"] != "lib/weland_paths.py"]
    return sorted({*copied, *owned, PLUGIN_ROOT / "bin" / "weland-server", *PLUGIN_ROOT.glob("commands/*.md")})


def test_token_scan_finds_only_allowed_occurrences() -> None:
    found: list[str] = []
    used: set[tuple[str, str]] = set()
    for path in scanned_files():
        rel = path.relative_to(PLUGIN_ROOT).as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if TOKENS.search(line):
                key = (rel, line.strip())
                if key in ALLOWED:
                    used.add(key)
                else:
                    found.append(f"{rel}:{number}: {line.strip()}")
    assert found == []
    assert used == set(ALLOWED), "stale allow-list entries"
    assert all(reason for reason in ALLOWED.values())


# --------------------------------------------------------------------------- audit

AUDIT_SCRIPT = textwrap.dedent('''
    import json, os, sys
    from pathlib import Path

    plugin, sample, mode = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3]
    traps = [sample / ".tickets", sample / ".harness.toml", sample / ".harness"]
    hits = []

    def trapped(value):
        if isinstance(value, (bytes, bytearray)):
            value = os.fsdecode(bytes(value))
        if not isinstance(value, (str, os.PathLike)):
            return False
        text = os.fspath(value)
        if not text or "\\0" in text:
            return False
        try:
            path = Path(text)
            if not path.is_absolute():
                path = Path.cwd() / path
            resolved = Path(os.path.normpath(path))
        except (OSError, ValueError):
            return False
        return any(resolved == t or t in resolved.parents for t in traps)

    def hook(event, args):
        if event in ("open", "os.mkdir", "os.rename", "os.replace", "os.remove", "sqlite3.connect") \\
                or event.startswith("shutil."):
            values = list(args)
        elif event == "subprocess.Popen":
            executable, argv, cwd, _env = args
            values = [executable, cwd, *(argv if isinstance(argv, (list, tuple)) else [argv])]
        else:
            return
        for value in values:
            if trapped(value):
                hits.append(f"{event} {value!r}")

    sys.path.insert(0, plugin)
    sys.addaudithook(hook)
    if mode == "seed":
        try:
            open(sample / ".harness" / "memory.db", "rb").close()
        except OSError:
            pass
        import subprocess
        subprocess.run(["true", str(sample / ".tickets" / "x")], check=False)
    else:
        from lib import server, settings, worktrees
        gate = json.loads(server.gate_run_on_dir(str(sample), "auto", str(sample), fail_fast=False))
        assert "passed" in gate, gate
        assert server.memory("record", str(sample), errors_text="E1 boom", gate="lint",
                             spec_id="s", attempt=1, outcome="passed") == "recorded"
        server.memory("retrieve", str(sample), errors_text="boom", gate="lint")
        assert "output" in json.loads(server.doctor(str(sample)))
        settings.load_worktree_dir(sample)
        worktrees.worktree_root(sample)
        worktrees.scan_exclusions(sample)
        import asyncio
        from lib import ledger, ledger_tools
        _, tokens = ledger.Ledger(sample, "audit").init([{"covers": "c", "command": ["true"]}])
        added = json.loads(asyncio.run(ledger_tools.ledger_research(
            str(sample), "audit", tokens["research"], "finding.add",
            {"claim": "c", "source": {"kind": "file", "ref": "src/mod.py"}, "confidence": "low"})))
        assert added["ok"] is True, added
        view = json.loads(asyncio.run(ledger_tools.ledger_read(str(sample), "audit", tokens["design"])))
        assert [e["id"] for e in view["entries"]] == ["C1", "F1"], view
    print(json.dumps(hits))
''')


def make_sample(root: Path) -> Path:
    sample = root / "sample"
    (sample / "src").mkdir(parents=True)
    (sample / "pyproject.toml").write_text('[project]\nname = "sample"\nversion = "0"\n')
    (sample / "src" / "mod.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n")
    (sample / "tests").mkdir()
    (sample / "tests" / "test_mod.py").write_text(
        "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parent.parent / 'src'))\n"
        "from mod import add\n\n\ndef test_add() -> None:\n    assert add(1, 2) == 3\n")
    (sample / ".tickets").mkdir()
    (sample / ".tickets" / "_standards.md").write_text("## Language\npython\n")
    (sample / ".tickets" / "_thresholds.yaml").write_text("min_coverage_python: 99\n")
    (sample / ".harness.toml").write_text("[worktrees]\ndir = \".worktrees\"\ntest_timeout_seconds = 1\n")
    (sample / ".harness").mkdir()
    (sample / ".harness" / "memory.db").write_bytes(b"sentinel")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", "-b", "main", str(sample)], check=True)
    subprocess.run([*git, "-C", str(sample), "add", "-A"], check=True)
    subprocess.run([*git, "-C", str(sample), "commit", "-qm", "init"], check=True)
    return sample


def audit(sample: Path, mode: str) -> list[str]:
    result = subprocess.run(
        [sys.executable, "-c", AUDIT_SCRIPT, str(PLUGIN_ROOT), str(sample), mode],
        capture_output=True, text=True, timeout=900, check=False, cwd=sample,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    hits: list[str] = json.loads(result.stdout.strip().splitlines()[-1])
    return hits


def test_the_audit_catches_a_trapped_access(tmp_path: Path) -> None:
    hits = audit(make_sample(tmp_path), "seed")
    assert any(hit.startswith("open ") and "memory.db" in hit for hit in hits), hits
    assert any(hit.startswith("subprocess.Popen ") and ".tickets" in hit for hit in hits), hits


def test_weland_tools_never_touch_code_harness_state(tmp_path: Path) -> None:
    sample = make_sample(tmp_path)
    sentinel = sample / ".harness" / "memory.db"
    before = sentinel.stat()
    assert audit(sample, "run") == []
    after = sentinel.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    assert (sample / ".weland" / "memory.db").is_file()
    assert (sample / ".weland" / "runs" / "audit" / "ledger.jsonl").is_file()


def test_code_harness_worktrees_are_neither_adopted_nor_returned(tmp_path: Path) -> None:
    sys.path.insert(0, str(PLUGIN_ROOT))
    from lib import worktrees

    sample = make_sample(tmp_path)
    # .harness.toml stays: its `[worktrees] dir = ".worktrees"` is the bait.
    subprocess.run(["git", "-C", str(sample), "worktree", "add", "-q", "-b", "ticket/X",
                    str(sample / ".worktrees" / "X")], check=True, capture_output=True)
    assert worktrees.find(sample, "ticket/X") is None
    assert worktrees.project_dir(sample, "ticket/X") is None
    assert worktrees.relative_root(sample) == ".weland-worktrees"
    created = worktrees.create(sample, "weland/Y", "main")
    assert created.parent == (sample / ".weland-worktrees").resolve()
    assert worktrees.find(sample, "weland/Y") == created
    assert worktrees.relative_root(sample) == ".weland-worktrees"


@pytest.mark.parametrize("branch", ["ticket/X", "batch/X"])
def test_code_harness_branch_prefixes_are_not_weland_branches(branch: str) -> None:
    sys.path.insert(0, str(PLUGIN_ROOT))
    from lib import worktrees

    assert not branch.startswith(worktrees._HARNESS_PREFIXES)
