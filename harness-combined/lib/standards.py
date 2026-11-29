#!/usr/bin/env python3
"""Per-folder engineering standards (ticket 0087).

`.tickets/_standards.md` stays the base layer; `[[standards]]` entries in
`.harness.toml` add documents for folders. This module resolves, merges and
validates them deterministically and writes the result to a file the flows
load. Documents are always read from the *main* checkout, so a ticket branch
cannot author its own constraints. With no entries nothing here applies.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import (  # noqa: E402  (must follow the sys.path insert above)
    settings,
    worktrees,
)
from validators import standards_validator as validator  # noqa: E402  (same)

ROOT_DOC = ".tickets/_standards.md"
OUTPUT_DIR = ".harness/standards"
MAX_DOC_BYTES = 64 * 1024
MAX_OUTPUT_BYTES = 128 * 1024
BASE_LABEL = "base"
REST_LABEL = "(everything else)"

_FENCE = re.compile(r"^\s{0,3}(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_H2 = re.compile(r"^\s{0,3}##(?!#)\s+(?P<text>.*?)\s*#*\s*$")
_H1 = re.compile(r"^\s{0,3}#(?!#)\s+\S")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(?P<text>.*\S)\s*$")

#: Machine-read configuration that only the root document may carry. Consumers
#: of these read the root file alone, so a scoped copy would silently do nothing.
ROOT_ONLY_BLOCKS = ("gates", "policy", "external_gates")
ROOT_ONLY_HEADINGS = ("custom sections", "commit lint")
ROOT_ONLY_KEYS = re.compile(
    r"^\s*(parallel_gate_limit\s*=|sarif_output\s*:|smoke_test_\w+\s*:|"
    r"stale_threshold_days\s*:|language\s*:|framework\s*:|runtime\s*:)",
    re.IGNORECASE,
)

#: Manifests that mark a folder worth offering a mapping for (`/init`).
MANIFESTS = {
    "pyproject.toml", "setup.py", "package.json", "tsconfig.json",
    "go.mod", "Cargo.toml", "pom.xml", "build.gradle",
}
_VENDORED = {"node_modules", "venv", "dist", "target", "__pycache__", "vendor", "build"}


class StandardsError(RuntimeError):
    """The standards layout or a document is invalid — always fail closed."""


@dataclass
class Section:
    key: str
    title: str
    lines: list[str]


@dataclass
class Document:
    name: str
    preamble: list[str]
    sections: dict[str, Section]


@dataclass
class Block:
    label: str
    text: str
    files: list[str] = field(default_factory=list)


def _outside_fences(lines: list[str]):
    """Yield `(line, is_prose)`; fence markers and fenced lines are not prose."""
    fence = ""
    for line in lines:
        match = _FENCE.match(line)
        if fence:
            marker = match.group("fence") if match else ""
            if match and marker.startswith(fence) and not match.group("info").strip():
                fence = ""
            yield line, False
        elif match:
            fence = match.group("fence")
            yield line, False
        else:
            yield line, True


def heading_sections(text: str) -> list[tuple[str, list[str]]]:
    """Fence-aware `(heading, body)` pairs at any level, for validation."""
    sections: list[tuple[str, list[str]]] = []
    for line, prose in _outside_fences(text.splitlines()):
        match = _HEADING.match(line) if prose else None
        if match:
            sections.append((match.group("text"), []))
        elif sections:
            sections[-1][1].append(line)
    return sections


def parse(name: str, text: str) -> Document:
    """Split into preamble and `##` subtrees keyed by case-folded heading."""
    document = Document(name, [], {})
    current: Section | None = None
    for line, prose in _outside_fences(text.splitlines()):
        match = _H2.match(line) if prose else None
        if match:
            title = match.group("text")
            key = " ".join(title.split()).casefold()
            if key in document.sections:
                raise StandardsError(f"{name}: repeated section '## {title}'")
            current = document.sections[key] = Section(key, title, [line])
        elif current is None:
            document.preamble.append(line)
        else:
            current.lines.append(line)
    return document


def check_scoped(document: Document, text: str) -> None:
    """A folder document is sections only, and carries no root-only construct."""
    preamble = [line for line in document.preamble if line.strip()]
    if preamble and not (len(preamble) == 1 and _H1.match(preamble[0])):
        raise StandardsError(
            f"{document.name}: only one '#' title and blank lines may precede the first '##'"
        )
    for key in document.sections:
        if key in ROOT_ONLY_HEADINGS:
            raise StandardsError(
                f"{document.name}: '## {document.sections[key].title}' belongs in the root document"
            )
    expect_marker = inside = False
    for line, prose in _outside_fences(text.splitlines()):
        fence = _FENCE.match(line)
        stripped = line.strip().casefold()
        info = fence.group("info").strip().casefold() if fence else ""
        marker = stripped.strip("[]") if stripped.startswith("[") else ""
        if info in ROOT_ONLY_BLOCKS or (expect_marker and marker in ROOT_ONLY_BLOCKS):
            raise StandardsError(f"{document.name}: that block belongs in the root document")
        # only the first line after an *opening* fence can be a block marker
        expect_marker = bool(fence) and not prose and not inside
        if fence and not prose:
            inside = not inside
        found = ROOT_ONLY_KEYS.match(line)
        if found:
            raise StandardsError(
                f"{document.name}: '{found.group(1)}' belongs in the root document"
            )


# ── locating documents and inputs ──────────────────────────────────────────

def project_of(start: Path) -> Path:
    """The main checkout's project dir for a command run anywhere inside it."""
    current = start.resolve()
    for candidate in (current, *current.parents):
        if (candidate / ".tickets").is_dir() or (candidate / ".harness.toml").is_file():
            current = candidate
            break
    try:
        return worktrees.main_project_dir(current)
    except worktrees.WorktreeError:
        return current  # not a git checkout: there is only this one


def _forbidden_roots(project: Path) -> list[Path]:
    roots = [project / ".git", project / ".harness"]
    try:
        roots.append(worktrees.worktree_root(project))
        roots += worktrees.scan_exclusions(project)
    except worktrees.WorktreeError as exc:
        if _in_git(project):
            raise StandardsError(str(exc)) from exc
    return roots


def _in_git(project: Path) -> bool:
    """A nested project has no `.git` of its own, so ask git."""
    try:
        worktrees.project_offset(project)
    except worktrees.WorktreeError:
        return False
    return True


def _document_path(project: Path, rel: str) -> Path:
    """The location rules every document obeys, whether or not it exists yet."""
    path = (project / rel).resolve()
    if not path.is_relative_to(project) or path == project:
        raise StandardsError(f"{rel}: resolves outside the project")
    if path.suffix != ".md":
        raise StandardsError(f"{rel}: not a .md file")
    for root in _forbidden_roots(project):
        if path.is_relative_to(root):
            raise StandardsError(f"{rel}: documents may not live under {root.name}/")
    return path


def _read_document(project: Path, rel: str) -> str:
    path = _document_path(project, rel)
    if not path.is_file():
        raise StandardsError(f"{rel}: not a regular .md file")
    if path.stat().st_size >= MAX_DOC_BYTES:
        raise StandardsError(f"{rel}: larger than {MAX_DOC_BYTES // 1024} KiB")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise StandardsError(f"{rel}: unreadable ({exc})") from exc


class _Layout:
    """The entries plus every document they name, parsed and checked once."""

    def __init__(
        self,
        project: Path,
        entries: list[settings.StandardsEntry] | None = None,
        overlay: dict[str, str] | None = None,
    ) -> None:
        self.project = project.resolve()
        self.entries = (
            settings.load_standards_entries(self.project) if entries is None else entries
        )
        root_path = self.project / ROOT_DOC
        if not root_path.is_file():
            if self.entries:
                raise StandardsError(f"[[standards]] entries need a root {ROOT_DOC}")
            raise StandardsError(f"no {ROOT_DOC}")
        self.root = parse(ROOT_DOC, _read_document(self.project, ROOT_DOC))
        self.documents: dict[str, Document] = {}
        overlay = overlay or {}
        for entry in self.entries:
            seen: dict[str, str] = {}
            for rel in dict.fromkeys(entry.files):
                if rel not in self.documents:
                    text = overlay[rel] if rel in overlay else _read_document(self.project, rel)
                    document = parse(rel, text)
                    check_scoped(document, text)
                    self.documents[rel] = document
                for key in self.documents[rel].sections:
                    if key in seen:
                        raise StandardsError(
                            f"'## {key}' is defined by both {seen[key]} and {rel} "
                            f"for [[standards]] {entry.path!r}"
                        )
                    seen[key] = rel

    def chain(self, rel: str) -> tuple[str, ...]:
        """Documents applying to a project-relative path, shallow to deep."""
        matching = sorted(
            (e for e in self.entries if rel == e.path or rel.startswith(e.path + "/")),
            key=lambda e: e.path.count("/"),
        )
        names = [name for entry in matching for name in entry.files]
        # A repeated document counts once, at its deepest position.
        return tuple(reversed(list(dict.fromkeys(reversed(names)))))

    def merge(self, chain: tuple[str, ...]) -> dict[str, Section]:
        merged = dict(self.root.sections)
        for name in chain:
            merged.update(self.documents[name].sections)
        return merged


def _text(preamble: list[str], sections) -> str:
    lines = list(preamble)
    for section in sections:
        lines += section.lines
    return "\n".join(lines).strip("\n") + "\n"


def normalize(project: Path, value: str, *, git_relative: bool = False) -> str:
    """`value` as a project-relative posix path.

    Accepts project-relative (default), git-relative (only when declared),
    absolute, and ticket-worktree-prefixed forms; raises when outside."""
    project = project.resolve()
    entries: list[worktrees.Entry] = []
    offset = Path(".")
    top = project
    try:
        entries = worktrees.branch_map(project)
        offset = worktrees.project_offset(project)
        top = entries[0].path.resolve()
    except worktrees.WorktreeError:
        pass  # not a git checkout: only project-relative and absolute forms exist
    base = top if git_relative else project
    raw = Path(value) if os.path.isabs(value) else base / value
    path = raw.resolve()
    for entry in entries[1:]:
        inner = entry.path.resolve() / offset
        if path.is_relative_to(inner):
            return path.relative_to(inner).as_posix()
    if not path.is_relative_to(project) or path == project:
        raise StandardsError(f"{value}: outside the project")
    return path.relative_to(project).as_posix()


def resolve(
    project: Path,
    files: list[str],
    *,
    git_relative: bool = False,
    skipped: list[str] | None = None,
) -> list[Block]:
    """One block per distinct chain among `files`.

    An outside path raises, unless `skipped` is given to collect it instead."""
    project = project_of(project)
    layout = _Layout(project)
    groups: dict[tuple[str, ...], list[str]] = {}
    for value in files:
        try:
            rel = normalize(project, value, git_relative=git_relative)
        except StandardsError:
            if skipped is None:
                raise
            skipped.append(value)
            continue
        group = groups.setdefault(layout.chain(rel), [])
        if rel not in group:
            group.append(rel)
    return [
        Block(
            ", ".join(members),
            _text(layout.root.preamble, layout.merge(chain).values()),
            members,
        )
        for chain, members in groups.items()
    ]


def _scopes(layout: _Layout) -> dict[tuple[str, ...], str]:
    """Every distinct chain, root-only included, with its label."""
    labels: dict[tuple[str, ...], list[str]] = {}
    for entry in layout.entries:
        labels.setdefault(layout.chain(entry.path), []).append(entry.path + "/")
    scopes = {chain: ", ".join(names) for chain, names in labels.items()}
    scopes[()] = REST_LABEL
    return scopes


def resolve_all(project: Path) -> list[Block]:
    """A base block (never overridden) plus one block per scope with its version
    of every overridden section and every section its chain adds."""
    layout = _Layout(project_of(project))
    scopes = _scopes(layout)
    overridden = {
        key
        for chain in scopes
        for name in chain
        for key in layout.documents[name].sections
        if key in layout.root.sections
    }
    base = [s for key, s in layout.root.sections.items() if key not in overridden]
    blocks = [Block(BASE_LABEL, _text(layout.root.preamble, base))]
    for chain, label in scopes.items():
        own = [
            section
            for key, section in layout.merge(chain).items()
            if key in overridden or key not in layout.root.sections
        ]
        blocks.append(Block(label, _text([], own)))
    return blocks


def validate_all(layout_or_project: "_Layout | Path", required: list[str]) -> None:
    """Check the required sections against the merged result of every scope."""
    layout = (
        layout_or_project
        if isinstance(layout_or_project, _Layout)
        else _Layout(layout_or_project)
    )
    failures: list[str] = []
    for chain, label in _scopes(layout).items():
        merged = _text(layout.root.preamble, layout.merge(chain).values())
        try:
            validator.validate_sections(heading_sections(merged), required)
        except validator.StandardsValidationError as exc:
            failures.append(f"scope {label}: {exc}")
    if failures:
        raise StandardsError("\n".join(failures))


def render(blocks: list[Block]) -> str:
    parts = [
        "Engineering standards. A block applies only to the files or folders it names;",
        "'base' applies everywhere, and the deepest matching folder wins.",
        "",
    ]
    for block in blocks:
        parts += [f"=== STANDARDS for {block.label} ===", block.text,
                  f"=== END STANDARDS for {block.label} ===", ""]
    return "\n".join(parts)


def write_output(project: Path, blocks: list[Block]) -> Path:
    """Write a uniquely named file under the main checkout's `.harness/`."""
    data = render(blocks).encode("utf-8")
    if len(data) > MAX_OUTPUT_BYTES:
        raise StandardsError(
            f"resolved standards exceed {MAX_OUTPUT_BYTES // 1024} KiB; trim the documents"
        )
    directory = project_of(project) / OUTPUT_DIR
    directory.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=directory, prefix="standards-", suffix=".md")
    with os.fdopen(handle, "wb") as stream:
        stream.write(data)
    return Path(name)


# ── /init support ──────────────────────────────────────────────────────────

def discover(project: Path) -> list[str]:
    """Folders below the project root that hold a language manifest."""
    project = project.resolve()
    skip = set(worktrees.scan_exclusions(project))
    found: list[str] = []
    for directory, names, files in os.walk(project):
        here = Path(directory)
        names[:] = [
            n for n in names
            if not n.startswith(".") and n not in _VENDORED and here / n not in skip
        ]
        if here != project and MANIFESTS.intersection(files):
            found.append(here.relative_to(project).as_posix())
    return sorted(found)


def add_mapping(project: Path, folder: str, files: list[str], *, write: bool) -> bool:
    """Check (and with `write`, persist) one candidate mapping.

    Missing documents are created title-only; the root document must already
    satisfy the required sections."""
    project = project_of(project)
    required = validator.load_required_sections(project / validator.CONFIG_PATH)
    try:
        validator.validate(ROOT_DOC, required, root=project)
    except validator.StandardsValidationError as exc:
        raise StandardsError(f"{exc}. Fill those sections in {ROOT_DOC}, then re-run /init.") from exc
    entry = settings.StandardsEntry(
        settings.normalize_entry_path(project, folder), tuple(files)
    )
    current = settings.load_standards_entries(project)
    existing = {item.path: item for item in current}
    if entry.path in existing and existing[entry.path] != entry:
        raise StandardsError(f"[[standards]] already maps {entry.path!r}; edit .harness.toml by hand")
    overlay: dict[str, str] = {}
    for rel in files:
        if not _document_path(project, rel).exists():
            overlay[rel] = f"# {entry.path} standards\n"
    candidate = [item for item in current if item.path != entry.path] + [entry]
    validate_all(_Layout(project, candidate, overlay), required)
    if not write:
        return False
    for rel, text in overlay.items():
        (project / rel).parent.mkdir(parents=True, exist_ok=True)
        (project / rel).write_text(text, encoding="utf-8")
    return settings.add_standards_entry(project, entry)


# ── CLI ────────────────────────────────────────────────────────────────────

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="standards")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("mode", help="print 'scoped' or 'root-only'")
    commands.add_parser("discover", help="list folders with a manifest")
    run = commands.add_parser("resolve", help="write the standards file and print its path")
    run.add_argument("files", nargs="*")
    run.add_argument("--all", action="store_true")
    run.add_argument("--git-relative", action="store_true")
    run.add_argument("--skip-outside", action="store_true")
    for name in ("check", "write"):
        mapping = commands.add_parser(name)
        mapping.add_argument("--path", required=True)
        mapping.add_argument("--file", action="append", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        project = project_of(Path.cwd())
        if args.command == "mode":
            print("scoped" if settings.load_standards_entries(project) else "root-only")
        elif args.command == "discover":
            print(json.dumps(discover(project)))
        elif args.command == "resolve":
            skipped: list[str] | None = [] if args.skip_outside else None
            if args.all:
                blocks = resolve_all(project)
            elif args.files:
                blocks = resolve(
                    project, args.files, git_relative=args.git_relative, skipped=skipped
                )
            else:
                raise StandardsError("name the files to resolve, or pass --all")
            for value in skipped or []:
                sys.stderr.write(f"standards: skipped (outside the project): {value}\n")
            print(write_output(project, blocks))
        else:
            wrote = add_mapping(project, args.path, args.file, write=args.command == "write")
            print("wrote" if wrote else "ok")
    except (StandardsError, settings.SettingsError, worktrees.WorktreeError) as exc:
        sys.stderr.write(f"standards: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
