"""
Welandes Smiððan MCP server (``weland``), copied from code-harness (ticket 0094).
Provides gates (directory mode, red check, text-mode repair), run artifacts,
failure memory, context fetch and doctor. Every path comes from lib/weland_paths.py.
"""
from __future__ import annotations

import functools
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Ensure the plugin root — this package's parent — is on the path, so both
# `lib.*` and its sibling `gates` package resolve when this file is exec'd
# as a script by `bin/harness-server` (where sys.path[0] is `lib/` itself).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp.server.fastmcp import FastMCP

import gates.python as python_gates
from gates import GateTimeoutConfig, _baseline, run_suite_for, run_suite_on_dir
from gates.config import (
    ConfigError,
    load_external_gates,
    load_gate_overrides,
    load_parallel_gate_limit,
)
from gates.doctor import DoctorError, format_report, run_doctor
from gates.policy import PolicyConfigError, PolicyRule, evaluate_promotion, load_policy
from gates.policy import blocks as policy_blocks
from gates.red_gate import RedGateError, check_red, next_action
from lib import ledger_tools, sarif_output, trusted_root, weland_paths
from lib.memory import SQLiteFailureMemory
from lib.models import (
    GateError,
    GateResult,
    LanguageResult,
    StackName,
)

mcp = FastMCP("weland")

#: Upper bound on the ``changed_files`` list gate_run_on_dir will scope with. A
#: larger diff degrades to "run all gates" (treated as None) so the
#: O(files × patterns) scope-match loop stays within the 10 ms budget (ticket 0030,
#: NFR-4). A real diff this large means "almost everything changed" anyway, so
#: running every gate is the correct safe-fail.
MAX_CHANGED_FILES = 10_000


# ── Helpers ───────────────────────────────────────────────────────────────────

def _db_path(project_root: str) -> str:
    return str(weland_paths.under(project_root, weland_paths.MEMORY_DB))


def _memory(project_root: str) -> SQLiteFailureMemory:
    db = _db_path(project_root)
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    return SQLiteFailureMemory(db)


def _find_artifact(run_id: str, project_root: str) -> Path | None:
    results_dir = weland_paths.under(project_root, weland_paths.RESULTS_DIR)
    exact = results_dir / f"{run_id}.json"
    if exact.exists():
        return exact
    matches = sorted(results_dir.glob(f"*{run_id}*.json"),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0] if matches else None


def _apply_patch(implementation: str, diff: str) -> tuple[str, str | None]:
    """Apply a unified diff via `patch`. Returns (patched_text, error_or_None)."""
    tmpdir = Path(tempfile.mkdtemp(prefix=weland_paths.TEMP_PREFIX + "patch_"))
    try:
        target = tmpdir / "implementation"
        target.write_text(implementation, encoding="utf-8")
        result = subprocess.run(
            ["patch", "--no-backup-if-mismatch", str(target)],
            input=diff, capture_output=True, text=True,
        )
        if result.returncode != 0:
            return implementation, result.stderr.strip() or result.stdout.strip()
        return target.read_text(encoding="utf-8"), None
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# Manifest files that mark each stack. Detection is manifest-only (FR-1): loose
# source files (e.g. bare *.py) no longer trigger a stack — operators declare a
# project descriptor. Order mirrors StackName's canonical ordering.
_STACK_MANIFESTS: dict[StackName, tuple[str, ...]] = {
    StackName.PYTHON: ("pyproject.toml", "setup.py", "setup.cfg"),
    StackName.TYPESCRIPT: ("package.json", "tsconfig.json"),
    StackName.GO: ("go.mod",),
    StackName.RUST: ("Cargo.toml",),
}

# Vendored / cache directories are never scanned for manifests — both for speed
# (NFR-2: node_modules alone holds thousands of package.json files) and to avoid
# false positives from a dependency's own manifests.
_SCAN_SKIP = {"node_modules", ".git", ".venv", "venv", "dist", "target", "__pycache__"}


def _scan_roots(directory: str) -> list[Path]:
    """The resolved root plus each immediate, contained, non-vendored subdirectory.

    Exactly one level deep is scanned (FR-1). A subdirectory is included only if it
    resolves to a path still under the resolved root — a symlink escaping the root
    is skipped (path-containment guard) so a link out of the worktree can't drag an
    unrelated project's manifests into detection.
    """
    root = Path(directory).resolve()
    roots = [root]
    try:
        children = sorted(root.iterdir())
    except OSError:
        return roots
    for child in children:
        if child.name in _SCAN_SKIP:
            continue
        try:
            if not child.is_dir():
                continue
            resolved = child.resolve()
            resolved.relative_to(root)  # containment: raises ValueError if it escapes
        except (OSError, ValueError):
            continue
        roots.append(resolved)
    return roots


def _detect_stacks(directory: str) -> list[StackName]:
    """Detect every language stack present via a uniform root + one-level manifest
    scan, so a polyglot worktree is never silently gated as a single language.

    Manifest-only (FR-1): a stack is present iff one of its manifest files sits in
    the root or an immediate (contained, non-vendored) subdirectory. Returns
    StackName members in canonical order, each at most once. Deeper trees, raw
    source files, and symlinked-out subdirectories are ignored.
    """
    roots = _scan_roots(directory)
    detected: list[StackName] = []
    for stack in StackName:  # canonical order
        manifests = _STACK_MANIFESTS[stack]
        if any((r / m).exists() for r in roots for m in manifests):
            detected.append(stack)
    return detected


# Manifests for stacks the harness recognises but does not (yet) gate. Detection
# names these in the unsupported-stack error so the operator sees *what* was found
# rather than a misleading Python tool error (FR-1). Glob patterns are matched
# per scan-root; the list is deliberately small and honest — an empty
# markers_found still yields a valid error naming the directory.
_UNSUPPORTED_MARKERS: tuple[str, ...] = (
    "pom.xml", "build.gradle", "build.gradle.kts",  # JVM
    "*.csproj", "*.sln", "*.fsproj",                # .NET
    "Gemfile", "*.gemspec",                          # Ruby
    "composer.json",                                 # PHP
    "mix.exs",                                        # Elixir
)


def _unsupported_stack_payload(directory: str) -> dict[str, Any]:
    """Structured error for an ``auto`` run that detected no supported stack (FR-1).

    Names the directory and any recognised-but-unsupported manifest markers found
    at the same one-level, non-vendored scan roots ``_detect_stacks`` uses (no full
    rglob — NFR-1), and states the remediation (NFR-2). Returns a JSON-serialisable
    dict with ``passed`` False and ``unsupported_stack`` True so callers can branch
    on it without string-matching the message.
    """
    roots = _scan_roots(directory)
    found: set[str] = set()
    for root in roots:
        for pattern in _UNSUPPORTED_MARKERS:
            for match in root.glob(pattern):
                if match.is_file():
                    found.add(match.name)
    markers = sorted(found)
    if markers:
        detail = f"found unrecognised marker(s): {', '.join(markers)}. "
    else:
        detail = "no python/typescript/go/rust manifest found. "
    message = (
        f"No supported stack detected in {directory}: {detail}"
        "Pass an explicit language (python|typescript|go|rust) or add gate "
        "support for this stack."
    )
    return {
        "passed": False,
        "unsupported_stack": True,
        "directory": directory,
        "markers_found": markers,
        "error": message,
    }


def _format_polyglot_findings(results: list[LanguageResult], directory: str) -> str:
    """Render aggregated gate results as the ``gate-findings.md`` body.

    Pure and independently unit-testable — the pinned reference for the heading
    format the critic reads. With more than one language it prefixes a
    ``**Languages detected**`` header and labels each section
    ``## {language} / {gate}``; with a single language it emits neither the plural
    header nor the language prefix (``## {gate}``), preserving the pre-polyglot
    single-language report shape (FR-8). ``directory`` is accepted for interface
    stability with callers that annotate the report with the gated path.
    """
    multi = len(results) > 1
    lines: list[str] = []
    if multi:
        langs = ", ".join(str(lr.language) for lr in results)
        lines += [f"**Languages detected**: {langs}", ""]
    for lr in results:
        for gr in lr.results:
            # A skipped gate is passing but never ran — it must render as SKIP with
            # its reason, not PASS/clean, so gate-findings.md is honest (FR-8).
            status = "SKIP" if gr.skipped else ("PASS" if gr.passed else "FAIL")
            lines.append(f"## {lr.language} / {gr.gate}" if multi else f"## {gr.gate}")
            lines += ["", f"**Status**: {status}",
                      f"**Duration**: {gr.duration_ms}ms"]
            # Test-gate run mode + baseline-excluded failures (ticket 0041):
            # informational — these pre-existing failures were already failing at
            # the merge base and are not counted against the ticket. ``mode`` is
            # None and the list empty for every non-test / skipped gate, so nothing
            # renders there.
            if gr.mode:
                lines.append(f"**Mode**: {gr.mode}")
            if gr.baseline_excluded:
                lines.append(
                    f"**Baseline-excluded** ({len(gr.baseline_excluded)} pre-existing "
                    "failure(s), not counted against this ticket):"
                )
                for tid in gr.baseline_excluded:
                    lines.append(f"- (baseline) `{tid}`")
            lines.append("")
            if gr.skipped:
                lines.append(f"**Reason**: {gr.skip_reason}")
            else:
                # TOOL_SKIPPED warnings ride on a *passing* gate (an absent optional
                # tool, ticket 0043); they are surfaced in the dedicated Skipped Tools
                # section below, not as per-gate findings — so a skipped-tool gate
                # still reads "clean" in its own section.
                real_errors = [e for e in gr.errors if e.code != "TOOL_SKIPPED"]
                if real_errors:
                    for e in real_errors:
                        where = e.file or "?"
                        loc = f"{where}:{e.line}" if e.line is not None else where
                        lines.append(f"- `{loc}` [`{e.code}`]: {e.message}")
                else:
                    lines.append("clean")
            lines.append("")
    # Skipped Tools section: emitted whenever any gate carried a TOOL_SKIPPED entry
    # (an optional tool that was not installed). Visible, non-blocking (ticket 0043).
    skipped_tools = [
        (lr.language, gr.gate, e)
        for lr in results for gr in lr.results for e in gr.errors
        if e.code == "TOOL_SKIPPED"
    ]
    if skipped_tools:
        lines += [
            "## Skipped Tools",
            "",
            "Optional tools not installed — their gates passed without running "
            "(provision via the ticket 0022 doctor):",
            "",
        ]
        for language, gate, e in skipped_tools:
            lines.append(f"- {language} / {gate}: {e.message}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _missing_xdist(
    config: GateTimeoutConfig | None,
    stacks: list[StackName],
    overrides_map: dict[str, dict[str, list[str]]],
    directory: str,
) -> ConfigError | None:
    """``test_workers`` asks for pytest-xdist the default Python test command will
    need; report it before any gate runs when it is not installed (ticket 0095).

    A ``[gates]`` python ``test`` override replaces that command, so it does not
    need xdist."""
    if config is None or config.test_workers is None:
        return None
    if StackName.PYTHON not in stacks or "test" in overrides_map.get("python", {}):
        return None
    if python_gates.xdist_available():
        return None
    return ConfigError(
        f"test_workers = {config.test_workers!r} in {weland_paths.under(directory, weland_paths.CONFIG_FILE)} "
        "runs the Python test gate with pytest-xdist, which is not installed in the "
        "gate interpreter. Fix: install pytest-xdist (the plugin's requirements.txt "
        "lists it), or unset test_workers to run the tests serially."
    )


def _config_error_payload(exc: ConfigError, config_path: str) -> str:
    """Fail-closed response for a malformed or unsatisfiable harness config: a bad
    ``[gates]`` override block, or ``test_workers`` without pytest-xdist.

    Returns ``passed: false`` with a single ``CONFIG_ERROR`` finding and does
    **not** fall back to the default gate commands — a misconfiguration must
    never silently pass as if it were absent.
    """
    finding = GateResult(
        gate="config", passed=False,
        errors=[GateError(
            message=str(exc), file=config_path, line=None, column=None,
            code="CONFIG_ERROR", severity="error",
        )],
        duration_ms=0,
    )
    return json.dumps(
        _no_verdict({"passed": False, "gates": [finding.to_dict()]}, "CONFIG_ERROR"), indent=2)


@functools.cache
def _anchor() -> trusted_root.Anchor:
    """The server's trust anchor (ticket 0098), computed once per process."""
    return trusted_root.anchor()


def _read_text(path: Path) -> str:
    """A configuration file's text; absent means empty (the defaults)."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _no_verdict(payload: dict[str, Any], cause: str) -> dict[str, Any]:
    """Attach a blocking ``promotion`` to a payload that carries no gate verdict."""
    payload["promotion"] = {
        "outcome": "block", "blocking_gates": [],
        "reasons": [f"{cause}: no gate verdict was produced"],
    }
    return payload


def _policy_is_lenient(policy: list[PolicyRule]) -> bool:
    """True when some rule lets a failure through (``required = false`` or ``warn``)."""
    return any(not rule.required or rule.on_block == "warn" for rule in policy)


def _with_promotion(
    payload: dict[str, Any],
    lang_results: list[LanguageResult],
    policy: list[PolicyRule],
    *,
    untrusted: bool,
) -> dict[str, Any]:
    """Attach the server's promotion verdict (ticket 0098) to ``payload``.

    A gate a ``changed_files`` run skipped was not graded, so it blocks.
    """
    scope_skipped = tuple(
        f"{lr.language}.{r.gate}" for lr in lang_results for r in lr.results if r.skipped)
    verdict = evaluate_promotion(
        lang_results, [], policy, scope_skipped=scope_skipped, untrusted=untrusted)
    payload["promotion"] = {
        "outcome": verdict.outcome,
        "blocking_gates": list(verdict.blocking_gates),
        "reasons": list(verdict.reasons),
    }
    return payload


# ── Tools ─────────────────────────────────────────────────────────────────────

@mcp.tool()
def gate_run_on_dir(
    directory: str,
    language: str,
    project_root: str,
    fail_fast: bool = True,
    changed_files: list[str] | None = None,
    emit_sarif: bool = False,
    run_dir: str | None = None,
) -> str:
    """
    Run gates against a project directory (worktree or project root).
    language: "auto" to detect from marker files, or "python"/"typescript"/"go"/"rust".
    fail_fast=True (default): stop at first failure — use during /build repair loop.
    fail_fast=False: run all gates regardless — use for /gate to write gate-findings.md.
    emit_sarif=True: after a full run, also write `.weland/results.sarif` (SARIF
    2.1.0) anchored on `directory`. A write failure is non-fatal and surfaces as
    `sarif_write_failed: true` in the JSON. Only meaningful with fail_fast=False.
    run_dir (Weland): directory where the coverage gate writes gate-findings.json
    and gate-findings.md; None (the default) writes neither.

    changed_files (ticket 0030): optional list of changed relative paths (e.g. from
    `git diff --name-only HEAD`). When provided, a gate whose file-scope patterns
    do not overlap the list is skipped (a passing, skipped result) rather than run.
    None (the default) or an empty list runs every gate — identical to prior
    behaviour. A list longer than MAX_CHANGED_FILES (10,000) is treated as None
    (run all gates) so the O(files × patterns) match loop stays within the perf
    budget. server.py never calls git; the caller computes the diff.

    Returns JSON. Pass: {"passed": true, "language": ...}.
    Fail+fast: the failing gate result. Fail+full: {"passed": false, "language": ..., "gates": [...]}.
    When any gate was skipped, the outer response also carries "any_skipped": true.
    """
    try:
        try:
            trust = trusted_root.resolve(_anchor(), directory)
        except trusted_root.TrustError as exc:
            return _config_error_payload(ConfigError(str(exc)), str(Path(directory)))
        # Ticket 0098: every piece of grading configuration comes from the
        # trusted directory T (the graded directory's counterpart in the main
        # checkout), never from the graded tree and never from `project_root`.
        # Outputs (the coverage sidecar, SARIF) still go to `directory`.
        trusted_dir = str(trust.t)
        config_dir = trusted_dir if trust.t != trust.directory else None
        # Cap the diff set: an oversize list degrades to None (run all gates) — a
        # safe-fail that pays full gate time rather than risking a slow match loop.
        if changed_files is not None and len(changed_files) > MAX_CHANGED_FILES:
            changed_files = None
        config = GateTimeoutConfig.from_directory(trust.t)
        # The coverage gate reads its thresholds from `.weland/_thresholds.yaml`
        # in the trusted directory T, and writes its sidecar only into `run_dir`.
        # The same `_standards.md` also carries the operator's [gates] command
        # overrides. A malformed override block fails closed (CONFIG_ERROR) — it
        # must never silently fall back to the default commands.
        standards_path = str(weland_paths.under(trust.t, weland_paths.STANDARDS_FILE))
        try:
            overrides_map = load_gate_overrides(standards_path)
            # parallel_gate_limit caps concurrent gates (ticket 0036). None => no
            # explicit limit => all independent gates run concurrently (FR-5). A
            # malformed value fails closed via ConfigError, same as the overrides.
            parallel_limit = load_parallel_gate_limit(standards_path)
            # [external_gates] (ticket 0077) is parsed here, not inside
            # run_suite_on_dir, so a malformed entry reuses this exact
            # fail-closed CONFIG_ERROR path.
            external_gates = load_external_gates(standards_path)
            policy = load_policy(_read_text(Path(standards_path)))
        except (ConfigError, PolicyConfigError) as exc:
            return _config_error_payload(ConfigError(str(exc)), standards_path)

        # Normalise to StackName so detected and explicit stacks share one type.
        # An unknown explicit language raises ValueError here (caught below), the
        # same fail path as an unsupported language reaching the suite dispatch.
        if language == "auto":
            stacks: list[StackName] = _detect_stacks(directory)
            # Fail honest: an unrecognised worktree returns an explicit
            # unsupported-stack error naming what was found, never a silent
            # Python default that would emit misleading mypy/pytest errors (FR-1).
            if not stacks:
                return json.dumps(_no_verdict(
                    _unsupported_stack_payload(directory), "unsupported stack"), indent=2)
        else:
            stacks = [StackName(language)]
        missing = _missing_xdist(config, stacks, overrides_map, trusted_dir)
        if missing is not None:
            return _config_error_payload(missing, str(weland_paths.under(trust.t, weland_paths.CONFIG_FILE)))
        lenient = _policy_is_lenient(policy)

        def promoted(payload: dict[str, Any]) -> dict[str, Any]:
            return _with_promotion(payload, lang_results, policy, untrusted=not trust.trusted)

        # Gate every detected stack; a polyglot worktree must not pass by
        # gating only one language (FR-2/FR-4). A single explicit language keeps
        # the original response shape for back-compat with /build (FR-8).
        lang_results: list[LanguageResult] = []
        token = _baseline.TRUST.set(trust)
        try:
            for stack in stacks:
                def blocking(result: GateResult, lang: str = str(stack)) -> bool:
                    return policy_blocks(lang, result, policy)

                overrides = overrides_map.get(str(stack))
                kwargs: dict[str, Any] = dict(
                    fail_fast=fail_fast, standards_path=standards_path,
                    base_ref="main", config=config,
                )
                # Forward optional settings only when present so suites and test
                # fakes lacking those parameters keep working (the "forward only
                # when set" contract). Parallel gate execution is opt-in: absent
                # parallel_gate_limit the suite stays sequential.
                if overrides:
                    kwargs["overrides"] = overrides
                if changed_files is not None:
                    kwargs["changed_files"] = changed_files
                if parallel_limit is not None:
                    kwargs["max_workers"] = parallel_limit
                if external_gates:
                    kwargs["external_gates"] = external_gates
                if config_dir is not None:
                    kwargs["config_dir"] = config_dir
                if run_dir is not None:
                    kwargs["run_dir"] = run_dir
                # Under the default policy every failure blocks, which is the
                # suites' own fail-fast rule, so the predicate is only sent when
                # the policy lets some failure through (FR-9).
                if lenient:
                    kwargs["blocking"] = blocking
                results = run_suite_on_dir(stack, directory, **kwargs)
                lang_results.append(LanguageResult(stack, results))
                first_block = next((r for r in results if blocking(r)), None)
                if fail_fast and first_block is not None:
                    payload = first_block.to_dict()
                    payload["language"] = str(stack)
                    # Surface any_skipped so a fail-fast run that skipped a prior gate
                    # still tells the caller a scope skip happened (FR-7).
                    if any(r.skipped for lr in lang_results for r in lr.results):
                        payload["any_skipped"] = True
                    return json.dumps(promoted(payload), indent=2)
        finally:
            _baseline.TRUST.reset(token)

        tagged = [(lr.language, r) for lr in lang_results for r in lr.results]
        single = len(stacks) == 1
        # any_skipped distinguishes an all-skipped run from an all-passed one, and
        # is added only when a skip actually occurred so the response shape is
        # byte-for-byte unchanged for every caller that omits changed_files (FR-7).
        any_skipped = any(r.skipped for _, r in tagged)
        # A TOOL_SKIPPED warning (an absent optional tool, ticket 0043) is distinct
        # from a ticket-0030 scope skip (``GateResult.skipped``). No directory-mode
        # gate emits one today, but if one ever does, the single-language all-pass
        # branch below must still emit ``findings_md`` so the ``## Skipped Tools``
        # section can surface — otherwise the warning would be computed and dropped.
        has_tool_skipped = any(
            e.code == "TOOL_SKIPPED" for _, r in tagged for e in r.errors
        )

        # Opt-in SARIF emission (FR-2 + FR-10). Two independent triggers: the
        # explicit `emit_sarif` argument (the /gate --sarif flag), OR a
        # `sarif_output: true` line in the trusted `.weland/_standards.md` (T,
        # code-harness ticket 0098 -- a worktree's own _standards.md has no authority
        # to enable emission). The SARIF file is anchored on the gated `directory`
        # (like the coverage sidecar) and covers every finding from every detected
        # stack. A write failure never fails the gate -- it only adds a
        # `sarif_write_failed` marker to whichever payload is returned below.
        sarif_write_failed = False
        if emit_sarif or sarif_output.sarif_optin_enabled(trusted_dir):
            all_results = [r for lr in lang_results for r in lr.results]
            out_path = weland_paths.under(directory, weland_paths.SARIF_FILE)
            doc = sarif_output.build_sarif(all_results, directory)
            sarif_write_failed = not sarif_output.write_sarif(doc, out_path)

        if all(r.passed for _, r in tagged):
            if single:
                payload = {"passed": True, "language": str(stacks[0])}
                if any_skipped:
                    payload["any_skipped"] = True
                if any_skipped or has_tool_skipped:
                    # A single-language run shares one scope across its gates, so an
                    # all-pass run with scope skips means every gate was skipped; a
                    # TOOL_SKIPPED warning (ticket 0043) likewise needs a body to
                    # carry its `## Skipped Tools` section. The bare payload carries
                    # no per-gate data, so add the rendered body -- otherwise /gate
                    # cannot write the required SKIP / Skipped Tools entries (FR-8).
                    payload["findings_md"] = _format_polyglot_findings(lang_results, directory)
                if sarif_write_failed:
                    payload["sarif_write_failed"] = True
                return json.dumps(promoted(payload))
            payload = {
                "passed": True,
                "languages": [str(s) for s in stacks],
                "findings_md": _format_polyglot_findings(lang_results, directory),
            }
            if any_skipped:
                payload["any_skipped"] = True
            if sarif_write_failed:
                payload["sarif_write_failed"] = True
            return json.dumps(promoted(payload))
        if single:
            payload = {
                "language": str(stacks[0]),
                "gates": [r.to_dict() for _, r in tagged],
                "passed": False,
            }
            if any_skipped:
                payload["any_skipped"] = True
            if sarif_write_failed:
                payload["sarif_write_failed"] = True
            return json.dumps(promoted(payload), indent=2)
        payload = {
            "languages": [str(s) for s in stacks],
            "gates": [{**r.to_dict(), "language": str(st)} for st, r in tagged],
            "passed": False,
            "findings_md": _format_polyglot_findings(lang_results, directory),
        }
        if any_skipped:
            payload["any_skipped"] = True
        if sarif_write_failed:
            payload["sarif_write_failed"] = True
        return json.dumps(promoted(payload), indent=2)
    except ValueError as e:
        return json.dumps(_no_verdict({"error": str(e)}, "error"))
    except (OSError, ImportError, RuntimeError) as e:
        return json.dumps(_no_verdict({"error": f"Gate execution failed: {e}"}, "error"))


@mcp.tool()
def gate_run_red_check(
    directory: str,
    language: str,
    test_file: str,
    node_ids: list[str],
    attempt: int,
    max_attempts: int,
    timeout: int = 60,
) -> str:
    """
    Run only a spec's newly-written test(s) (never the full suite) and classify
    the pre-implementation result, then decide the next action.

    directory: the worktree root. test_file: the test file (relative to
    directory, or absolute) — must resolve inside directory. node_ids is
    per-language: Python — full pytest node id(s) ("path::test"); Go — bare
    test function name(s); Rust — fully-qualified test name(s) ("mod::test");
    TypeScript — the full jest fullName (describe-path-qualified; a bare title
    only equals the fullName when the test has no enclosing describe() block).
    attempt/max_attempts drive the retry/escalate decision (see next_action's
    docstring).

    Returns JSON: {"classification": "red"|"blocking"|"tool_error",
    "node_ids": [...], "detail": "...", "action": "proceed"|"retry"|"escalate_skip"}.
    Any exception from check_red or next_action — including caller-misuse
    errors (unsupported language, empty node_ids, a test_file outside
    directory) — is caught here and reported as classification="tool_error",
    action="escalate_skip" rather than propagating or defaulting to "proceed".
    """
    try:
        result = check_red(directory, language, test_file, node_ids, timeout=timeout)
        action = next_action(result.classification, attempt, max_attempts)
        return json.dumps({
            "classification": result.classification,
            "node_ids": list(result.node_ids),
            "detail": result.detail,
            "action": action,
        })
    except (
        RedGateError, ValueError, TypeError, AttributeError,
        KeyError, IndexError, OSError, RuntimeError,
    ) as e:
        # This tool's entire contract is that a broken check never masquerades
        # as (or crashes into) an unhandled state — RedGateError (caller misuse)
        # and any bug surfacing from check_red/next_action as one of these
        # concrete exception types are both contained here and reported as
        # tool_error/escalate_skip rather than propagating.
        return json.dumps({
            "classification": "tool_error",
            "node_ids": node_ids,
            "detail": str(e),
            "action": "escalate_skip",
        })


@mcp.tool()
def context_fetch(reference_files: list[str], target_file: str, project_root: str) -> str:
    """
    Read reference_files and the directory listing adjacent to target_file.
    Returns concatenated file contents, each section prefixed with its path.
    Files larger than 50 KB are truncated.
    """
    root = Path(project_root)
    chunks: list[str] = []
    MAX_BYTES = 50_000

    for ref in reference_files:
        path = Path(ref) if Path(ref).is_absolute() else root / ref
        if path.exists() and path.is_file():
            content = path.read_text(encoding="utf-8", errors="replace")
            if len(content) > MAX_BYTES:
                content = content[:MAX_BYTES] + f"\n... [truncated at {MAX_BYTES} bytes]"
            chunks.append(f"=== {ref} ===\n{content}")
        else:
            chunks.append(f"=== {ref} === [NOT FOUND]")

    if target_file:
        target = Path(target_file) if Path(target_file).is_absolute() else root / target_file
        target_dir = target.parent
        if target_dir.exists():
            files = sorted(f.name for f in target_dir.iterdir() if f.is_file())
            chunks.append(f"=== {target_dir.relative_to(root)} (directory) ===\n" + "\n".join(files))

    return "\n\n".join(chunks) if chunks else "No context files found."


@mcp.tool()
def artifact(
    action: str,
    project_root: str,
    run_id: str = "",
    spec_id: str = "",
    implementation: str = "",
    tests: str = "",
    outcome: str = "",
    attempts: int = 0,
    gate_results: list[dict[str, Any]] | None = None,
    notes: str = "",
) -> str:
    """
    CRUD for run artifacts in .weland/results/.

    action="save": persist a run. Required: spec_id, implementation, tests, outcome, attempts, gate_results. Returns run_id.
    action="load": read artifact by run_id. Returns full artifact JSON.
    action="escalate": mark a run as escalated. Required: run_id. Returns "escalated".

    outcome values: 'in_progress' | 'passed' | 'escalated'.
    """
    if action == "save":
        ts = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        new_run_id = f"{spec_id}-{ts}"
        results_dir = weland_paths.under(project_root, weland_paths.RESULTS_DIR)
        results_dir.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = {
            "run_id": new_run_id,
            "spec_id": spec_id,
            "outcome": outcome,
            "attempts": attempts,
            "gate_results": gate_results or [],
            "implementation": implementation,
            "tests": tests,
            "notes": notes,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        (results_dir / f"{new_run_id}.json").write_text(json.dumps(data, indent=2))
        return new_run_id
    if action == "load":
        results_dir = weland_paths.under(project_root, weland_paths.RESULTS_DIR)
        exact = results_dir / f"{run_id}.json"
        if exact.exists():
            return exact.read_text()
        for f in sorted(results_dir.glob(f"*{run_id}*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            return f.read_text()
        return json.dumps({"error": f"Run not found: {run_id}"})
    if action == "escalate":
        artifact_file = _find_artifact(run_id, project_root)
        if not artifact_file:
            return json.dumps({"error": f"Artifact not found: {run_id}"})
        data = json.loads(artifact_file.read_text())
        data["outcome"] = "escalated"
        artifact_file.write_text(json.dumps(data, indent=2))
        return "escalated"
    return json.dumps({"error": f"Unknown action: {action}. Use save|load|escalate."})


@mcp.tool()
def repair_run(run_id: str, diff: str, language: str, project_root: str) -> str:
    """
    Apply a unified diff to the stored implementation, run gates, and update the artifact.

    The implementation stays server-side — only the diff and gate results travel through
    the context window. On full pass returns {"passed": true, "run_id": ...}.
    On failure returns the failing gate results. On patch error returns {"error": ...,
    "fallback": "rewrite"} so the caller can fall back to a full rewrite.
    """
    artifact_file = _find_artifact(run_id, project_root)
    if not artifact_file:
        return json.dumps({"error": f"Artifact not found: {run_id}"})

    artifact: dict[str, Any] = json.loads(artifact_file.read_text())
    patched, patch_err = _apply_patch(artifact["implementation"], diff)
    if patch_err:
        return json.dumps({"error": patch_err, "fallback": "rewrite"})

    try:
        results = run_suite_for(language, patched, artifact["tests"], project_root)
    except Exception as e:
        return json.dumps({"error": f"Gate execution failed: {e}"})

    artifact["implementation"] = patched
    artifact["attempts"] = artifact.get("attempts", 1) + 1
    artifact["gate_results"] = [r.to_dict() for r in results]

    all_passed = all(r.passed for r in results)
    if all_passed:
        artifact["outcome"] = "passed"
    artifact_file.write_text(json.dumps(artifact, indent=2))

    if all_passed:
        return json.dumps({"passed": True, "run_id": run_id})

    failed = next(r for r in results if not r.passed)
    return json.dumps(failed.to_dict(), indent=2)


@mcp.tool()
def memory(
    action: str,
    project_root: str,
    errors_text: str = "",
    gate: str = "",
    spec_id: str = "",
    attempt: int = 0,
    outcome: str = "",
    limit: int = 3,
    resolution: str = "",
    target_file: str = "",
    description: str = "",
    language: str = "",
) -> str:
    """
    Gate failure memory.

    action="record": save a failure/resolution. Required: spec_id, gate, errors_text, attempt, outcome ('passed'|'escalated'). Optional: resolution — a one-line summary of HOW a passed failure was fixed, surfaced in future retrievals; target_file — the spec's target file, so the record is retrievable proactively via action="gotchas".
    action="retrieve": BM25 search for similar past failures (reactive; during repair). Required: errors_text, gate. Optional: limit (default 3).
    action="gotchas": proactive, pre-generation lookup of resolved past failures in a target area. Required: target_file, description, language. Optional: limit (default 3). Returns a "Known gotchas" block (with each failure's known fix) to inject before the first gate, or an empty string when nothing is relevant.

    Returns "recorded", formatted failure narratives, or a gotchas block.
    """
    try:
        if action == "record":
            _memory(project_root).record(
                spec_id, gate, errors_text, attempt, outcome,
                resolution or None, target_file or None,
            )
            return "recorded"
        if action == "retrieve":
            narratives = _memory(project_root).retrieve_similar(errors_text, gate, limit)
            return "\n---\n".join(narratives) if narratives else "No similar past failures found."
        if action == "gotchas":
            gotchas = _memory(project_root).retrieve_gotchas(
                target_file, description, language, limit
            )
            if not gotchas:
                return ""
            return (
                "Known gotchas in this area (resolved past failures):\n"
                + "".join(f"  {g}" for g in gotchas)
            )
        return json.dumps({"error": f"Unknown action: {action}. Use record|retrieve|gotchas."})
    except Exception as e:
        return f"memory failed: {e}"


@mcp.tool()
def doctor(project_root: str = "") -> str:
    """
    Diagnose gate-tool readiness for a project (ticket 0022).

    Scans `project_root` (default: the current working directory) for language
    manifests, then probes each detected language's required gate tools with
    `<tool> --version` under a 5-second timeout. Never modifies the project or
    installs anything.

    Returns JSON `{"output": str, "any_missing": bool}` — `output` is the
    human-readable per-language table; `any_missing` is True when any required
    tool is missing or timed out, so the caller can signal non-zero status for
    CI preflight. On an invalid `project_root` (not a directory, or outside the
    allowed root) returns `{"error": str}` before any probe runs.
    """
    try:
        report = run_doctor(project_root)
    except DoctorError as e:
        return json.dumps({"error": str(e)})
    return json.dumps({"output": format_report(report), "any_missing": report.any_missing})


# The run ledger's tools (Weland ticket 0100): one write tool per lane and a read tool.
for _ledger_tool in ledger_tools.TOOLS:
    mcp.tool()(_ledger_tool)


if __name__ == "__main__":
    mcp.run()
