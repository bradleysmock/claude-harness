# Requirements

**Ticket**: 0072
**Title**: Security gate silently swallows bandit findings when bandit's stdout progress bar breaks JSON parsing

## Functional Requirements

1. `gates/python.py::_parse_bandit_json` must extract findings when non-JSON text precedes the bandit report. This covers a prefix ending in `\n`, a prefix ending in `\r`, and a prefix on the same line as the opening `{`. The result must equal the parse of the same report without the prefix.
2. The parser must accept only a JSON object whose `results` value is a list as the bandit report. Any other JSON object in the output (a structured warning line, `{"errors": []}`, a nested result entry from a truncated report) must be skipped. When several objects qualify, the last one wins, because bandit writes its report last.
3. When stdout is non-empty and contains no qualifying report, the parser must return exactly one `GateError` with `code="PARSE_ERROR"` and `severity="error"`. Its message names bandit and quotes at most the first 200 characters of stdout.
4. A `results` entry that is not a dict, or lacks a required key (`filename`, `test_name`, `issue_text`, `test_id`), or has a required key whose value is not a string, or has a `line_number` that is not an `int` (a `bool` does not count), must be skipped without discarding the other entries. One `PARSE_ERROR` stating the skipped count is appended.
5. Empty or whitespace-only stdout, and a report with `results: []`, must keep returning `[]`.
6. `_security_gate` and `_security_gate_dir` must report `passed=False` whenever the parser returns a `PARSE_ERROR`, for exit codes 0 and 1.
7. On an exit code outside (0, 1), both gates must keep emitting the existing `TOOL_ERROR` (built from combined stdout and stderr) alongside any `PARSE_ERROR`. A crash must never be reported only as a parse problem.
8. The parser must never raise on any `str` input, including deeply nested input that makes the JSON decoder raise `RecursionError`.
9. When bandit exits non-zero and no real finding was parsed (for example, a qualifying report with `results: []` at exit 1), both gates must append one `TOOL_ERROR` quoting the output. `passed=False` must never come with an empty error list.

## Non-Functional Requirements

1. No new dependencies: standard library `json.JSONDecoder.raw_decode` only.
2. Existing tests in `tests/test_gate_output_parsers.py`, `tests/test_0017_override_wiring.py` and `tests/test_0036_parallel_gate.py` pass unmodified.
3. `-q` stays on both bandit invocations.

## Test Strategy

| Type | Rationale |
|------|-----------|
| Unit | Parser cases built from a real bandit 1.9.4 JSON report captured during design, with each prefix variant and each malformed shape. |
| Unit | Both gates with a mocked `_exec`/`_exec_dir` at rc 0, 1 and 2: verdict plus error codes. |

## Acceptance Criteria

- Every prefix variant parses to the same `GateError` list as the clean report.
- No input exists for which bandit stdout is non-empty, has no qualifying report, and yields `errors == []`.
- A bandit crash (rc 2) still yields a `TOOL_ERROR`.
- No input or exit code yields `passed=False` with `errors == []`.
- Clean JSON scans behave exactly as before.

## Open Questions

None.
