# Solution

**Ticket**: 0072
**Title**: Security gate silently swallows bandit findings when bandit's stdout progress bar breaks JSON parsing

## Approach

Replace `json.loads` with a schema-aware scan. `_find_bandit_report(text)` tries `json.JSONDecoder().raw_decode` at every `{` offset, left to right. It returns the last decoded object that is a `dict` with a list `results`, or `None`. Bandit writes its report last, so a report-shaped decoy in a prefix cannot win. Because a candidate must match bandit's report shape, scanning every offset cannot latch onto a stray or nested object, so no line-boundary heuristic is needed. The parser turns "no report" and malformed entries into `PARSE_ERROR` findings instead of swallowing them. Both gates route their tool-error decision through the shared `append_tool_error_if_silent`, with `success_codes=(0,)` and only the real findings counted. That single rule gives a crash its `TOOL_ERROR` alongside any `PARSE_ERROR`, and gives exit 1 with no parsed findings a `TOOL_ERROR` too.

## Components

| Component | Change |
|-----------|--------|
| `gates/python.py::_find_bandit_report(text) -> dict[str, Any] \| None` (new, private) | For each `{` index, `raw_decode(text, i)`. Skip on `JSONDecodeError` or `RecursionError`, or when the object is not a dict or has no list `results`. After a qualifying match, record it and resume scanning at the returned `end`, so nested objects never compete. The last top-level match wins. |
| `gates/python.py::_parse_bandit_json` | Blank input → `[]`. No report → `[PARSE_ERROR]`. Per entry: validate dict, required keys holding `str`, and `type(line_number) is int`; skip and count failures; append one `PARSE_ERROR` if any were skipped. The broad `except … pass` is removed. |
| `gates/python.py::_append_bandit_tool_error(errors, rc, output)` (new, private) | Calls `append_tool_error_if_silent` on the non-`PARSE_ERROR` subset with `success_codes=(0,)`, then appends any `TOOL_ERROR` it added to `errors`, with a bandit-specific message ("bandit exited <rc> but reported no findings", then the quoted output). This is the one place the rule lives. |
| `_security_gate`, `_security_gate_dir` | The inline `TOOL_ERROR` block (python.py:305) and the dir gate's helper call (`success_codes=(0, 1)`) both become `_append_bandit_tool_error(...)`. The shared helper in `gates/__init__.py` is not changed. |
| Comment above `bandit_cmd` (python.py:578) | Reworded: `-q` keeps stdout lean. Prefix tolerance and fail-closed parsing live in `_find_bandit_report` and `_parse_bandit_json`. |
| `tests/test_gate_output_parsers.py` | New red tests plus a fixture: a real bandit 1.9.4 report captured during design, scrubbed to relative paths. |

## Tech Choices

| Choice | Rationale |
|--------|-----------|
| Shape validation plus all-offset scan, over line-anchored scanning | The critic showed line anchoring misses same-line and `\r` prefixes, and that any-dict acceptance reopens the swallow. Requiring a list `results` mirrors `gates/sast_bandit.py:133`. |
| Synthetic prefixes on a real report | I could not reproduce the progress bar with bandit 1.9.4, either piped or under a pty (`script`): only stderr INFO lines appear. Fixtures therefore cover all three boundary variants rather than one guessed format. |
| Scan cost | Linear for a valid report, because the scan resumes after each match. Quadratic only for long runs of non-JSON `{`; bandit output is kilobytes, so no cap is added. |

## Test Plan

| Requirement | Test Type | Scenario(s) |
|-------------|-----------|-------------|
| FR-1 | Unit | The real report with prefixes `"Working... ━━ 100% 0:00:01\n"`, the same ending in `\r`, and the same with no separator: each equals the clean parse. |
| FR-2 | Unit | `{"level":"warning"}\n` followed by the report → report findings. A `{"results": []}` decoy line followed by the real report → the real findings. Lone `{"errors": []}` → `PARSE_ERROR`. Report truncated after the first result (indent=2) → `PARSE_ERROR`, never `[]`. |
| FR-3 | Unit | `"Traceback…\nboom"` → one `PARSE_ERROR`. 1 KB of garbage → message quotes ≤200 characters. |
| FR-4 | Unit | Mixed entries: one valid, one missing `line_number`, one a string, one with `line_number: "7"`, one with `line_number: true`, one with `filename: 123` and one with `filename: null` (with `root` set) → one finding plus a `PARSE_ERROR` naming 6. A result entry carrying a nested `{"results": []}` → the outer report's findings. `results` given as a dict → `PARSE_ERROR` (FR-2 path). |
| FR-5 | Unit | `""`, `"  \n"` and `{"results": []}` each → `[]`. |
| FR-6 | Unit | Both gates, garbage stdout at rc 0 and rc 1 → `passed is False` and a `PARSE_ERROR` present. |
| FR-7 | Unit | Both gates, garbage stdout at rc 2 → both `TOOL_ERROR` and `PARSE_ERROR`. |
| FR-8 | Unit | A parametrised sweep of the shapes above plus `"{"`, `"{{{"`, `"[]"` and `'{"a":' + "[" * 100_000` raises nothing. |
| FR-9 | Unit | Both gates, `{"results": []}` at rc 1 → `passed is False` and one `TOOL_ERROR`. Real findings at rc 1 → findings only, no `TOOL_ERROR`. Clean report at rc 0 → passes. |
| NFR-2 | Regression | The named suites run unmodified. |

## Tradeoffs

- **Fail closed on garbage at rc 0**: a clean bandit run always emits a report, so this is a real anomaly. A rare false failure is visible and diagnosable from the quoted output.
- **Not fixing `_parse_ruff_json`** or bandit's top-level `errors` (files bandit skipped). Both are the same class of problem; I'll propose them as follow-up tickets.

## Risks

- Other tests may rely on non-JSON input returning `[]`. The NFR-2 run happens first, and any such test is reviewed as a possible silent swallow, not edited blindly.

## Implementation Order

0. Baseline: run the NFR-2 suites and `tests/` before any change.
1. Capture and scrub the fixture report; write red tests for FR-1 to FR-9.
2. Add `_find_bandit_report`.
3. Rewrite `_parse_bandit_json`.
4. Add `_append_bandit_tool_error`, route both gates through it, and reword the `-q` comment.
5. Run the gate tests, then the full `tests/` suite against the `main` baseline.
