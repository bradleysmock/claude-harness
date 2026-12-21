"""The README documents the ledger (ticket 0100, FR-16). Weland-owned."""

from __future__ import annotations

from pathlib import Path

import pytest

from lib import ledger as L

README = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
LEDGER = README.split("## The run ledger", 1)[1].split("\n## ", 1)[0]


def test_the_ledger_section_exists() -> None:
    assert "`.weland/runs/<run-id>/ledger.jsonl`" in LEDGER


@pytest.mark.parametrize("name", ["ledger_research", "ledger_design", "ledger_build", "ledger_read"])
def test_names_each_tool(name: str) -> None:
    assert f"`{name}`" in LEDGER


@pytest.mark.parametrize("code", sorted(L.EXIT_CODES))
def test_names_each_error_code(code: str) -> None:
    assert f"`{code}`" in LEDGER


@pytest.mark.parametrize("op", sorted(L.OPS))
def test_names_each_op(op: str) -> None:
    assert f"`{op}`" in LEDGER


@pytest.mark.parametrize("phrase", [
    "tamper-evidence, not authentication",                       # FR-3's chain
    "exactly one ledger write tool",                             # lane separation
    "A process with Bash can run the lead CLI or import the Python ops",
    "cites a finding, not that the finding supports it",         # rule 3
    "The server's gate tools still block its event loop",
    "tokens land in its session transcript and never expire",
    "`project_root` can name a copy of the ledger",
    "phase 5 must pin an approved head outside the file",
    "means a new run",                                           # lost tokens, exhausted budget
    "Torn tail",
    "removing the torn bytes after the last newline",
    "Lane-written text reaches whoever runs `show` or `ledger_read`, including the lead",
    "both name the model-written fields in `untrusted`",
    "human checks only when a human runs the CLI",
    "Paths in `files` and `source.ref` are model text, checked only as strings",
    "in hook `tool_input` and in any tool-call telemetry",
    "a token written into a text field stays in the chain for good",
    "`ledger I/O error (<errno>)` and no path",
    "`max_bytes` counts UTF-8 bytes",
    "`entry` is the entry's kind and an event keeps its own `kind`",
    "assume no other process rewrites `.weland/`",
])
def test_states_each_trust_limit_and_recovery(phrase: str) -> None:
    assert phrase in LEDGER


@pytest.mark.parametrize("exit_line", ["0 ok", "1 `REFUSED`/`ESCALATED`", "2 usage or `INVALID`",
                                       "3 `CORRUPT`", "4 `NOT_FOUND`", "5 `BUSY`"])
def test_states_the_exit_codes(exit_line: str) -> None:
    assert exit_line in LEDGER
