"""FR-9: infrastructure and rate-limit errors are told apart from task failures."""

import pytest

from evalkit.agent import parse_result_json
from evalkit.classify import StepOutcome, grader_infra_reason, infra_reason
from evalkit.sandbox import ExecResult


@pytest.mark.parametrize(
    "text",
    [
        "API Error: 429 rate_limit_error",
        "Claude AI usage limit reached",
        "API Error: 529 Overloaded",
        "API Error: 500 Internal server error",
        "Invalid API key · Please run /login",
        "Connection error.",
    ],
)
def test_api_failures_are_infrastructure(text):
    assert infra_reason(StepOutcome(exit_code=1, is_error=True, result_text=text))


@pytest.mark.parametrize("code", [125, 126, 127])
def test_container_failures_are_infrastructure(code):
    assert infra_reason(StepOutcome(exit_code=code))


def test_unparseable_agent_output_is_infrastructure():
    outcome = parse_result_json(ExecResult(1, "Segmentation fault", ""))
    assert outcome.parse_error and infra_reason(outcome)


def test_timeouts_and_ordinary_errors_count_against_the_harness():
    assert infra_reason(StepOutcome(exit_code=124, timed_out=True)) is None
    assert infra_reason(StepOutcome(exit_code=1, is_error=True, subtype="error_max_turns")) is None
    assert infra_reason(StepOutcome(exit_code=0, result_text="Done; rate limiting added.")) is None


def test_grader_crashes_are_infrastructure_but_pass_and_fail_are_not():
    assert grader_infra_reason(0, "") is None
    assert grader_infra_reason(1, "FAIL") is None
    assert grader_infra_reason(3, "Traceback")
    assert grader_infra_reason(-1, "docker: not found")


def test_result_json_fields_are_read():
    stdout = (
        '{"type":"result","subtype":"success","is_error":false,"total_cost_usd":0.42,'
        '"session_id":"s1","result":"ok","modelUsage":{"claude-x":{},"claude-y":{}}}'
    )
    outcome = parse_result_json(ExecResult(0, "noise\n" + stdout, ""))
    assert outcome.cost_usd == 0.42
    assert outcome.session_id == "s1"
    assert outcome.model == "claude-x,claude-y"
