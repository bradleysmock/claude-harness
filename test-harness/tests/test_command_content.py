"""FR-1, FR-3, FR-8, FR-9, FR-12 and NFR-2: command and document content."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import validate_artifact as va
from conftest import PLUGIN

COMMANDS = PLUGIN / "commands"
ARTIFACTS = (PLUGIN / "docs" / "ARTIFACTS.md").read_text(encoding="utf-8")


def command(name: str) -> str:
    return (COMMANDS / f"{name}.md").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- FR-1


@pytest.mark.parametrize("kind", ["seam-map", "risk-backlog", "oracle-ledger", "claims", "frozen-net", "assessment",
                                  "packet"])
def test_artifacts_documents_every_kind(kind: str) -> None:
    assert f"{kind}/1" in ARTIFACTS


@pytest.mark.parametrize(
    "token",
    [*va.DEPENDENCY_CLASSES, *va.SEAM_TYPES[:-1], *va.SEAM_COSTS, *va.CLAIM_KINDS, *va.STATUSES,
     "<!-- test-harness-artifact: <kind>/1 -->", "# format: frozen-net/1", "`_root`", "`__`",
     "relative to the project root", "Lies under", "In scope", "backlog_sha256",
     "`PURE` ⇔ seam type `-`", "`MODULE-MOCKABLE` → `low`", "`REQUIRES-REFACTOR` → `medium|high`",
     "`INJECTABLE` → `none`", "\\|", "superseded", "One writer at a time"],
)
def test_artifacts_names_rules(token: str) -> None:
    assert token in ARTIFACTS


def test_artifacts_headers_match_the_validator() -> None:
    assert "| " + " | ".join(va.SEAM_HEADER) + " |" in ARTIFACTS
    assert "| " + " | ".join(va.BACKLOG_HEADER) + " |" in ARTIFACTS


def test_design_points_to_artifacts() -> None:
    design = (PLUGIN / "docs" / "DESIGN.md").read_text(encoding="utf-8")
    section = design.split("### Claim schema", 1)[1][:600]
    assert "ARTIFACTS.md" in section
    assert "claim:\n" not in section


# --------------------------------------------------------------------------- FR-3


@pytest.mark.parametrize(
    ("name", "marker"),
    [("seam-map", "seam-map/1"), ("risk-rank", "risk-backlog/1"), ("oracle-extract", "claims/1"),
     ("elicit", "claims/1")],
)
def test_producers_name_artifacts_and_their_format(name: str, marker: str) -> None:
    text = command(name)
    assert "${CLAUDE_PLUGIN_ROOT}/docs/ARTIFACTS.md" in text
    assert marker in text


def test_seam_map_writes_per_target_and_validates_before_sign_off() -> None:
    text = command("seam-map")
    assert ".test-harness/seam-maps/<slug>.md" in text and "Target: <module>" in text
    assert "never overwrite" in text
    validate = text.index('validate_artifact.py" seam-map')
    assert validate < text.index("sign off")


def test_risk_rank_ranks_the_root_and_derives_seam_cost() -> None:
    text = command("risk-rank")
    assert "whole project root" in text and "never a sub-path" in text
    assert ".test-harness/seam-maps/*.md" in text and "`unknown`" in text
    assert 'validate_artifact.py" risk-backlog' in text


def test_oracle_extract_writes_mined_claims_and_merges() -> None:
    text = command("oracle-extract")
    assert ".test-harness/mined/<slug>.yaml" in text and "`claims: []` when none" in text
    assert "**no id**" in text and "oc-<module slug>-NNNN" in text
    assert text.index('validate_artifact.py" claims') < text.index('assess_report.py" merge $ARGUMENTS')
    assert "Never edit `.test-harness/oracle-ledger.yaml` directly" in text
    assert "Every claim's unit must lie under `$ARGUMENTS`" in text


def test_superseded_claims_cannot_be_cited() -> None:
    assert "status other than `superseded`" in command("unit-tests")
    assert "status not `superseded`" in (PLUGIN / "agents" / "generator.md").read_text(encoding="utf-8")
    assert "a Phase 4 assertion may not cite one" in ARTIFACTS


def test_elicit_records_high_high_elicited_claims_through_merge() -> None:
    text = command("elicit")
    assert "status: elicited" in text and "independence: high, authority: high" in text
    assert ".test-harness/elicited/<target slug>.yaml" in text
    assert 'assess_report.py" merge <target> --elicited' in text


def test_freeze_net_writes_a_valid_marked_manifest(tmp_path: Path) -> None:
    if shutil.which("bash") is None:
        pytest.skip("bash not available")
    (tmp_path / "t_a.py").write_text("x = 1\n")
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)}
    subprocess.run(["bash", str(PLUGIN / "scripts" / "freeze-net.sh"), str(tmp_path / "t_a.py")],
                   cwd=tmp_path, env=env, check=True, capture_output=True)
    manifest = tmp_path / ".test-harness" / "frozen-net.txt"
    assert manifest.read_text().splitlines()[0] == "# format: frozen-net/1"
    assert va.violations_for("frozen-net", manifest) == []


def test_freeze_net_keeps_one_entry_per_file(tmp_path: Path) -> None:
    if shutil.which("bash") is None:
        pytest.skip("bash not available")
    (tmp_path / "t_a.py").write_text("x = 1\n")
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(tmp_path)}
    subprocess.run(["bash", str(PLUGIN / "scripts" / "freeze-net.sh"), "t_*.py", "t_a.py"],
                   cwd=tmp_path, env=env, check=True, capture_output=True)
    manifest = tmp_path / ".test-harness" / "frozen-net.txt"
    entries = [line for line in manifest.read_text().splitlines() if not line.startswith("#")]
    assert len(entries) == 1
    assert va.violations_for("frozen-net", manifest) == []


# --------------------------------------------------------------------------- FR-8


def test_assess_runs_the_steps_in_order_with_validation() -> None:
    text = command("assess")
    steps = [
        "/test-harness:seam-map $ARGUMENTS",
        "pause for human seam sign-off",
        "/test-harness:risk-rank",
        "validate_artifact.py risk-backlog",
        "assess_report.py weak $ARGUMENTS` as a check only",
        "/test-harness:harvest $ARGUMENTS",
        "/test-harness:oracle-extract $ARGUMENTS",
        "validate_artifact.py oracle-ledger",
        "4. `assess_report.py weak $ARGUMENTS`",
        "/test-harness:elicit --target $ARGUMENTS",
        "pause for the human's answers",
        "validate_artifact.py oracle-ledger .test-harness/oracle-ledger.yaml` again",
        "assess_report.py write $ARGUMENTS",
        "validate_artifact.py assessment <each printed path>",
    ]
    positions = [text.index(step) for step in steps]
    assert positions == sorted(positions)
    assert "Only when it prints at least one module" in text
    assert "<exactly those modules>" in text
    assert "any non-zero exit stops assess" in text
    assert '"${CLAUDE_PLUGIN_ROOT}/scripts/<script>"' in text


@pytest.mark.parametrize("forbidden", ["/test-harness:infra", "/test-harness:characterize",
                                       "/test-harness:unit-tests", "/test-harness:contract-tests",
                                       "/test-harness:mutation-gate", "scripts/freeze-net.sh"])
def test_assess_never_runs_test_writing_steps(forbidden: str) -> None:
    assert forbidden not in command("assess")


# --------------------------------------------------------------------------- FR-9


def test_elicit_takes_a_module_list_and_selects_none() -> None:
    text = command("elicit")
    assert 'argument-hint: "--target <assessed path> <module> [<module> ...]"' in text
    assert "exactly** the modules listed" in text
    assert "never select, add or drop modules yourself" in text
    assert "high-risk units under" not in text


# --------------------------------------------------------------------------- FR-12


def test_run_module_delegates_discovery_to_assess() -> None:
    text = command("run-module")
    assert "1. `/test-harness:assess <module path>` — pass the module path only." in text
    for gone in ("/test-harness:seam-map", "/test-harness:harvest", "/test-harness:oracle-extract",
                 "/test-harness:elicit"):
        assert gone not in text
    assert re.findall(r"`/test-harness:[a-z-]+ <module path> \[kill_target\]`", text) == [
        "`/test-harness:mutation-gate <module path> [kill_target]`"]
    for later in ("characterize", "unit-tests", "contract-tests", "mutation-gate", "quality-audit"):
        assert f"/test-harness:{later} <module path>" in text
    assert "pause for human oracle review (Q3)" in text


# --------------------------------------------------------------------------- NFR-2


def test_readme_lists_assess_and_prerequisites() -> None:
    readme = (PLUGIN / "README.md").read_text(encoding="utf-8")
    assert "`assess`" in readme and "docs/ARTIFACTS.md" in readme
    assert "Python 3.10" in readme and "PyYAML" in readme


# --------------------------------------------------------------------------- 0097


@pytest.mark.parametrize(
    "token",
    ["<!-- test-harness-artifact: packet/1 -->", "`## <item>`", "Retires: none", "Retires: <id>, <id>, ...",
     "`#` headings", "supersedes", "copied exactly, not an anchor slug",
     'validate_artifact.py" packet .test-harness/elicitation-<target slug>.md',
     "only when the human confirms the opposite holds", "records nothing"],
)
def test_elicit_states_the_denial_rules(token: str) -> None:
    assert token in command("elicit")


def test_elicit_validates_the_packet_before_pausing() -> None:
    text = command("elicit")
    assert text.index("validate_artifact.py\" packet") < text.index("pause for the human's answers")


@pytest.mark.parametrize(
    "token",
    ["## packet/1", "`supersedes`", "Retires:", "elicited` or `confirmed`", "same `unit`",
     "status `superseded`", "keeps its own `oracle.source`", "retired: <claim id> <statement>",
     "still cited: <claim id> by <test id>", "never changes the status of a claim that a ledger claim lists",
     "byte-identical", "computed from the target"],
)
def test_artifacts_documents_denials(token: str) -> None:
    assert token in ARTIFACTS
