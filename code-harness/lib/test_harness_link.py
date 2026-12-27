#!/usr/bin/env python3
"""Advisory handoff from code-harness to test-harness (ticket 0093, FR-8..FR-10).

    python3 lib/test_harness_link.py handoff <ticket-dir> <project-dir>

Prints a Markdown block, or nothing, and always exits 0: the handoff never
blocks a checkpoint or a build. It prints nothing unless test-harness is
installed (a ``test-harness@*`` key in the plugin registry). The block lists
the ticket's touched files that no test references, with the test-harness
command to assess them, and what test-harness's assessments say about each
touched file. Formats follow test-harness ``docs/ARTIFACTS.md``; nothing is
imported from test-harness.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import (
    test_harness_paths as thp,  # noqa: E402  (must follow the sys.path insert above)
)

TEST_DIRS = frozenset({"tests", "test", "__tests__", "spec"})
GENERIC_STEMS = frozenset({
    "__init__", "index", "main", "utils", "util", "models", "types", "constants",
    "config", "helpers", "common", "base",
})
#: Directories never searched for tests: VCS, caches, dependencies, harness state.
SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".ruff_cache",
    ".pytest_cache", ".tox", "dist", "build", "target", ".test-harness",
})
#: A test file larger than this is not searched (generated fixtures, bundles).
MAX_TEST_BYTES = 1 << 20
_BACKTICKED = re.compile(r"`([^`\s]+)`")


def plugin_installed(config_dir: Path) -> bool:
    """Whether the plugin registry has a ``test-harness@*`` key (FR-8)."""
    registry = config_dir / "plugins" / "installed_plugins.json"
    try:
        data = json.loads(registry.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    plugins = data.get("plugins", data) if isinstance(data, dict) else {}
    if not isinstance(plugins, dict):
        raise ValueError(f"{registry} has no plugin table")
    return any(isinstance(key, str) and key.startswith("test-harness@") for key in plugins)


def config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


# --------------------------------------------------------------------------- FR-9


def components_paths(solution: str) -> list[str]:
    """Backticked paths in the first column of ``solution.md``'s Components table."""
    lines = solution.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip().lower() == "## components")
    except StopIteration:
        return []
    paths: list[str] = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        cells = line.strip().strip("|").split("|")
        if not line.lstrip().startswith("|") or len(cells) < 2:
            continue
        for path in _BACKTICKED.findall(cells[0]):
            if path not in paths:
                paths.append(path)
    return paths


def is_test_file(rel: Path) -> bool:
    name = rel.name
    return (
        any(part in TEST_DIRS for part in rel.parts[:-1])
        or name.startswith("test_")
        or re.search(r"_test\.[^.]+$", name) is not None
        or ".test." in name
        or ".spec." in name
    )


def find_test_files(project: Path) -> list[Path]:
    found: list[Path] = []
    for root, dirs, files in os.walk(project):
        # A directory holding a `.git` file or folder is another checkout (a
        # linked worktree or a nested repo): its tests are not this project's.
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (Path(root) / d / ".git").exists())
        for name in sorted(files):
            path = Path(root) / name
            if is_test_file(path.relative_to(project)):
                found.append(path)
    return found


def touched_files(solution: str, project: Path) -> list[str]:
    """Components paths that are existing files inside the project, project-relative."""
    root = project.resolve()
    touched = []
    for raw in components_paths(solution):
        path = (root / raw).resolve()
        if path.is_file() and root in path.parents:
            touched.append(path.relative_to(root).as_posix())
    return touched


def unreferenced(touched: list[str], project: Path) -> list[str]:
    """Touched files no test file mentions by path or by a distinctive stem."""
    stems = [Path(rel).stem for rel in touched]
    texts = []
    for path in find_test_files(project):
        try:
            if path.stat().st_size <= MAX_TEST_BYTES:
                texts.append(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    missing = []
    for rel, stem in zip(touched, stems):
        if any(rel in text for text in texts):
            continue
        distinctive = stem not in GENERIC_STEMS and stems.count(stem) == 1
        word = re.compile(rf"(?<![\w]){re.escape(stem)}(?![\w])")
        if distinctive and any(word.search(text) for text in texts):
            continue
        missing.append(rel)
    return missing


# --------------------------------------------------------------------------- FR-10


@dataclass(frozen=True)
class Placement:
    file: str
    target: str
    head: str | None
    module: dict | None


def lies_under(path: str, module: str) -> bool:
    """test-harness's naming rule: X lies under M when X equals M or starts with ``M/``."""
    return module == "." or path == module or path.startswith(module + "/")


def well_formed(report: dict) -> bool:
    """The fields the handoff reads have the types assessment/1 documents."""
    modules = report.get("modules", [])
    head = report.get("head")
    return (
        isinstance(report.get("target"), str)
        and (head is None or isinstance(head, str))
        and isinstance(modules, list)
        and all(_module_well_formed(m) for m in modules)
    )


def _module_well_formed(module: object) -> bool:
    """A module row as ARTIFACTS.md fixes it, so nothing else reaches the block."""
    if not isinstance(module, dict) or not isinstance(module.get("module"), str):
        return False
    coverage = module.get("coverage", {})
    wave, rank, score = module.get("wave"), module.get("rank"), module.get("score")
    return (
        isinstance(coverage, dict)
        and coverage.get("status", "covered") in ("covered", "weak")
        and isinstance(wave, int) and not isinstance(wave, bool) and 1 <= wave <= 3
        and isinstance(rank, int) and not isinstance(rank, bool) and rank >= 1
        and isinstance(score, (int, float)) and not isinstance(score, bool) and score >= 0
    )


def load_assessments(directory: Path) -> tuple[list[dict], int]:
    """(``assessment/1`` reports, count of reports in any other format)."""
    reports, skipped = [], 0
    for path in sorted((directory / ".test-harness" / "assessments").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            skipped += 1
            continue
        if isinstance(data, dict) and data.get("format") == "assessment/1" and well_formed(data):
            reports.append(data)
        else:
            skipped += 1
    return reports, skipped


def place(rel: str, reports: list[dict]) -> Placement | None:
    """The longest assessed target containing ``rel`` and its most specific covering module."""
    holding = [r for r in reports if lies_under(rel, r["target"])]
    if not holding:
        return None
    report = max(holding, key=lambda r: (0 if r["target"] == "." else len(r["target"]), r["target"]))
    modules = [m for m in report.get("modules", []) if isinstance(m, dict)
               and isinstance(m.get("module"), str) and lies_under(rel, m["module"])]
    module = max(modules, key=lambda m: (0 if m["module"] == "." else len(m["module"]))) if modules else None
    return Placement(rel, report["target"], report.get("head"), module)


def assessment_lines(touched: list[str], project: Path, candidates: list[Path],
                     gated_top: Path, main: Path) -> list[str]:
    """One line per touched file an assessment places. ``candidates`` lie under
    the main checkout ``main``; a touched file in a worktree (``gated_top``) is
    mapped onto the same path there before it is placed."""
    lines: list[str] = []
    skipped = False
    for rel in touched:
        absolute = main / (project / rel).resolve().relative_to(gated_top)
        for directory in candidates:
            try:
                local = absolute.relative_to(directory).as_posix()
            except ValueError:
                continue
            reports, bad = load_assessments(directory)
            skipped = skipped or bad > 0
            found = place(local, reports)
            if found is None:
                continue
            head = (found.head or "none")[:12]
            if found.module is None:
                lines.append(f"- `{rel}`: assessed target `{found.target}` (head {head}) has no module for it")
            else:
                m = found.module
                status = (m.get("coverage") or {}).get("status", "unknown")
                lines.append(f"- `{rel}`: wave {m.get('wave')}, rank {m.get('rank')}, score {m.get('score')}, "
                             f"oracle coverage {status} (target `{found.target}`, head {head})")
            break
    if skipped:
        lines.append("- assessment skipped: unsupported format")
    return lines


# --------------------------------------------------------------------------- CLI


def handoff(ticket_dir: Path, project: Path, config: Path) -> str:
    if not plugin_installed(config):
        return ""
    solution_path = ticket_dir / "solution.md"
    solution = solution_path.read_text(encoding="utf-8") if solution_path.is_file() else ""
    project = project.resolve()
    touched = touched_files(solution, project)
    if not touched:
        return ""
    try:
        layout = thp.resolve(project)
        candidates, gated_top, main = list(layout.candidates), layout.gated_top, layout.main
    except thp.LayoutError as exc:
        if exc.top is not None:
            # Inside git but not a checkout the trusted repository lists
            # (ticket 0104, FR-5): its own artifacts are not to be trusted.
            return ("### test-harness handoff (advisory)\n\n"
                    f"test-harness assessments skipped: {exc}\n")
        # Outside git: the project alone; ancestors may be unrelated (NFR-2).
        candidates, gated_top, main = [project], project, project
    missing = unreferenced(touched, project)
    assessed = assessment_lines(touched, project, candidates, gated_top, main)
    if not missing and not assessed:
        return ""
    out = ["### test-harness handoff (advisory)", ""]
    if missing:
        out.append("No test references these touched files:")
        out += [f"- `{rel}`: `/test-harness:assess {rel}` or `/test-harness:run-module {rel}`" for rel in missing]
        out.append("")
    if assessed:
        out.append("test-harness assessments:")
        out += assessed
        out.append("")
    return "\n".join(out)


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[0] != "handoff":
        print("handoff check skipped: usage: test_harness_link.py handoff <ticket-dir> <project-dir>")
        return 0
    try:
        block = handoff(Path(argv[1]), Path(argv[2]), config_dir())
    # The handoff never blocks (FR-8): any failure, including an unexpected
    # shape in a file another plugin wrote, becomes one skip line.
    except (OSError, ValueError, UnicodeDecodeError, TypeError, AttributeError, KeyError) as exc:
        print(f"handoff check skipped: {exc}")
        return 0
    if block:
        print(block, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
