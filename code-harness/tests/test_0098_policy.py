"""Ticket 0098 — promotion blocks on unlisted failures, scope skips and untrusted config."""
from __future__ import annotations

from gates.policy import blocks, evaluate_promotion, load_policy
from lib.models import GateError, GateResult, LanguageResult, StackName


def _result(gate: str, passed: bool, skipped: bool = False) -> GateResult:
    errors = [] if passed else [GateError(
        message="boom", file=None, line=None, column=None, code="X", severity="error",
    )]
    return GateResult(gate=gate, passed=passed, errors=errors, duration_ms=1, skipped=skipped)


def _lang(language: StackName, results: list[GateResult]) -> LanguageResult:
    return LanguageResult(language=language, results=results)


# FR-7 — an unlisted failure is required with on_block = "fail"

def test_unlisted_language_gate_failure_blocks():
    policy = load_policy("")
    verdict = evaluate_promotion(
        [_lang(StackName.PYTHON, [_result("acme-scan", False)])], [], policy)
    assert verdict.outcome == "block"
    assert verdict.blocking_gates == ("python.acme-scan",)
    assert "python.acme-scan: fail (failed)" in verdict.reasons


def test_unlisted_global_gate_failure_blocks():
    verdict = evaluate_promotion([], [_result("release_notes", False)], load_policy(""))
    assert verdict.outcome == "block"
    assert verdict.blocking_gates == ("global.release_notes",)


def test_failed_external_gate_blocks_even_under_lenient_policy():
    text = '```gates\n[policy]\npython.lint.on_block = "warn"\n```'
    verdict = evaluate_promotion(
        [_lang(StackName.PYTHON, [_result("lint", False), _result("license-check", False)])],
        [], load_policy(text))
    assert verdict.outcome == "block"
    assert verdict.blocking_gates == ("python.license-check",)


def test_passed_or_skipped_unlisted_gate_promotes():
    verdict = evaluate_promotion(
        [_lang(StackName.PYTHON, [
            _result("acme-scan", True), _result("other", True, skipped=True)])],
        [], load_policy(""))
    assert verdict.outcome == "promote"
    assert verdict.blocking_gates == ()


# FR-8 — a changed_files scope skip blocks, naming each skipped gate

def test_scope_skipped_gates_block():
    verdict = evaluate_promotion(
        [_lang(StackName.PYTHON, [_result("test", True)])], [], load_policy(""),
        scope_skipped=("python.lint", "python.type_check"))
    assert verdict.outcome == "block"
    assert verdict.blocking_gates == ("python.lint", "python.type_check")
    assert any("python.lint" in r and "changed_files" in r for r in verdict.reasons)


def test_untrusted_configuration_blocks():
    verdict = evaluate_promotion(
        [_lang(StackName.PYTHON, [_result("test", True)])], [], load_policy(""),
        untrusted=True)
    assert verdict.outcome == "block"
    assert any("untrusted configuration" in r for r in verdict.reasons)


def test_default_arguments_keep_old_behaviour():
    verdict = evaluate_promotion(
        [_lang(StackName.PYTHON, [_result("lint", True)])], [], load_policy(""))
    assert verdict.outcome == "promote"


# blocks(language, result, policy) — the server's fail-fast predicate

def test_blocks_predicate_follows_policy():
    policy = load_policy(
        '```gates\n[policy]\npython.lint.on_block = "warn"\n'
        'python.security.required = false\n```')
    assert blocks("python", _result("lint", False), policy) is False
    assert blocks("python", _result("security", False), policy) is False
    assert blocks("python", _result("test", False), policy) is True
    assert blocks("python", _result("acme-scan", False), policy) is True
    assert blocks("python", _result("test", True), policy) is False
    assert blocks("python", _result("frozen-net", False), policy) is True
