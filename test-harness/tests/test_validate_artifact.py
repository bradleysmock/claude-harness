"""FR-2 and FR-4: path rules and scripts/validate_artifact.py."""

from __future__ import annotations

import builtins
import json
from pathlib import Path
from typing import Any

import pytest
import validate_artifact as va
from conftest import FIXTURES


def run(kind: str, path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, list[str]]:
    code = va.main([kind, str(path)], root=path.parent)
    return code, capsys.readouterr().out.splitlines()


def variant(tmp_path: Path, fixture: str, old: str, new: str) -> Path:
    text = (FIXTURES / fixture).read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    path = tmp_path / fixture
    path.write_text(text.replace(old, new), encoding="utf-8")
    return path


def line_of(path: Path, needle: str) -> int:
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if needle in line:
            return number
    raise AssertionError(needle)


# --------------------------------------------------------------------------- FR-2


def test_unit_covers_its_module_and_every_ancestor() -> None:
    module = va.split_unit("a/b.py::f")
    assert module == ("a/b.py", "f")
    for ancestor in ("a/b.py", "a", "."):
        assert va.lies_under(module[0], ancestor)


def test_sibling_prefix_does_not_cover() -> None:
    assert not va.lies_under("a/bc.py", "a/b")
    assert not va.lies_under("a/b", "a/b.py")


def test_lies_under_includes_equality() -> None:
    assert va.lies_under("a", "a")
    assert va.lies_under(".", ".")


def test_slugs() -> None:
    assert va.slug(".") == "_root"
    assert va.slug("a/b.py") == "a__b.py"


@pytest.mark.parametrize("text", ["./a", "a/", "/a", "a//b", "a/../b", "", "a::b"])
def test_module_form_rejects(text: str) -> None:
    assert not va.is_module(text)


@pytest.mark.parametrize(
    "fixture",
    ["seam-map.md", "risk-backlog.md", "oracle-ledger.yaml", "claims.yaml", "frozen-net.txt"],
)
def test_valid_fixtures_pass(fixture: str, capsys: pytest.CaptureFixture[str]) -> None:
    kind = {"seam-map.md": "seam-map", "risk-backlog.md": "risk-backlog",
            "oracle-ledger.yaml": "oracle-ledger", "claims.yaml": "claims",
            "frozen-net.txt": "frozen-net"}[fixture]
    assert run(kind, FIXTURES / fixture, capsys) == (0, [])


# --------------------------------------------------------------------------- seam-map


@pytest.mark.parametrize(
    ("old", "new", "needle", "rule"),
    [
        ("| IO | MODULE-MOCKABLE |", "| NETWORK | MODULE-MOCKABLE |", "db.session", "dependency class"),
        ("patch a \\| b | low |", "patch a \\| b | high |", "db.session", "requires refactor cost low"),
        ("| - | PURE | - | - | none |", "| - | PURE | - | - | low |", "::rebate", "requires refactor cost none"),
        ("| HIDDEN | REQUIRES-REFACTOR |", "| HIDDEN | - |", "datetime", "PURE pairs"),
        ("| ledger.post | IO | INJECTABLE | pass a fake | none | no |", "| ... |",
         "| ... |", "expected 7 cells"),
        ("| src/pay/api.py::handler |", "| lib/api.py::handler |", "lib/api.py", "does not lie under"),
        ("| src/pay/api.py::handler |", "| src/pay/api.py |", "| src/pay/api.py |", "<module>::<symbol>"),
        ("| medium | yes |", "| medium | maybe |", "datetime", "enabling point"),
    ],
)
def test_seam_map_rules(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                        old: str, new: str, needle: str, rule: str) -> None:
    path = variant(tmp_path, "seam-map.md", old, new)
    code, lines = run("seam-map", path, capsys)
    assert code == 1
    assert any(f":{line_of(path, needle)}: " in line and rule in line for line in lines), lines


def test_escaped_pipe_stays_one_cell() -> None:
    seam_map = va.load_seam_map(FIXTURES / "seam-map.md")
    assert seam_map.rows[1].substitution == "patch a | b"


def test_seam_map_needs_target_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = variant(tmp_path, "seam-map.md", "Target: src/pay\n", "")
    code, lines = run("seam-map", path, capsys)
    assert code == 1 and any("Target: <module>" in line for line in lines)


def test_unit_with_no_collaborators_has_one_row(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = variant(tmp_path, "seam-map.md", "| src/pay/ledger.py::post | db.session",
                   "| src/pay/ledger.py::post | - | PURE | - | - | none | no |\n"
                   "| src/pay/ledger.py::post | db.session")
    code, lines = run("seam-map", path, capsys)
    assert code == 1 and any("has collaborator - and other rows" in line for line in lines)


def test_seam_map_marker_of_other_kind(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = variant(tmp_path, "seam-map.md", "seam-map/1", "risk-backlog/1")
    assert run("seam-map", path, capsys)[0] == 1


# --------------------------------------------------------------------------- risk-backlog


@pytest.mark.parametrize(
    ("old", "new", "needle", "rule"),
    [
        ("| 7.5 | 20 |", "| high | 20 |", "src/pay/api.py", "score 'high'"),
        ("| 7.5 | 20 |", "| -1 | 20 |", "src/pay/api.py", "non-negative number"),
        ("| 0 | 1 | 0 | 0 | 0 | unknown |", "| 0 | 1 | 0 | 0 | 0 | huge |", "| docs |", "seam cost 'huge'"),
        ("| 4 | docs |", "| 2 | docs |", "| docs |", "duplicate rank"),
        ("| 4 | docs |", "| 4 | src/pay |", "| src/pay |", "nests with"),
        ("| 10 | 1 | none |", "| 10 | 1 | high |", "src/pay/api.py", "Wave 1 needs"),
        ("| 0 | unknown |\n## Wave 3", "| 0 | low |\n## Wave 3", "src/util", "Wave 2 needs"),
        ("| 2 | src/pay/api.py |", "| 0 | src/pay/api.py |", "src/pay/api.py", "positive integer"),
    ],
)
def test_backlog_rules(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                       old: str, new: str, needle: str, rule: str) -> None:
    path = variant(tmp_path, "risk-backlog.md", old, new)
    code, lines = run("risk-backlog", path, capsys)
    assert code == 1
    assert any(f":{line_of(path, needle)}: " in line and rule in line for line in lines), lines


def test_empty_wave_table_is_valid_but_missing_table_is_not(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = (FIXTURES / "risk-backlog.md").read_text(encoding="utf-8")
    assert "## Wave 1" in text  # Wave 1 empty in this variant:
    empty = tmp_path / "empty.md"
    empty.write_text(text.replace("| 2 | src/pay/api.py | 7.5 | 20 | 4 | 10 | 1 | none |\n", "")
                     .replace("| 4 | docs |", "| 2 | docs |"), encoding="utf-8")
    assert run("risk-backlog", empty, capsys) == (0, [])
    header = "| rank | module | score | churn | blast radius | complexity | defect signal | seam cost |\n"
    missing = tmp_path / "missing.md"
    missing.write_text(text.replace("## Wave 3\n" + header + "|---|---|---|---|---|---|---|---|\n",
                                    "## Wave 3\n"), encoding="utf-8")
    code, lines = run("risk-backlog", missing, capsys)
    assert code == 1 and any("Wave 3 must hold exactly one table" in line for line in lines)


# --------------------------------------------------------------------------- ledgers


@pytest.mark.parametrize(
    ("old", "new", "rule"),
    [
        ("oc-src__pay__api.py-0003", "oc-api-0003", "must be oc-src__pay__api.py-NNNN"),
        ("oc-src__pay__api.py-0003", "oc-src__pay__api.py-3", "must be oc-src__pay__api.py-NNNN"),
        ("statement: rejects a missing order id with 400", "statement: [a, b]", "non-empty string"),
        ("statement: rejects a missing order id with 400", "statement: 2024-01-01", "non-empty string"),
        ("    status: mined", "    status: guessed", "status 'guessed'"),
        ("    status: mined", "    status: mined\n    notes: extra", "unknown claim key"),
        ("independence: medium", "independence: total", "oracle.independence"),
    ],
)
def test_ledger_rules(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                      old: str, new: str, rule: str) -> None:
    path = variant(tmp_path, "oracle-ledger.yaml", old, new)
    code, lines = run("oracle-ledger", path, capsys)
    assert code == 1
    assert any(rule in line for line in lines), lines
    assert all(line.startswith(f"{path}:") for line in lines)


def test_duplicate_id(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = variant(tmp_path, "oracle-ledger.yaml", "- id: oc-src__pay__api.py-0003\n    unit: src/pay/api.py::handler",
                   "- id: oc-src__pay__ledger.py-0001\n    unit: src/pay/ledger.py::post")
    code, lines = run("oracle-ledger", path, capsys)
    assert code == 1
    assert lines == [f"{path}:{line_of(path, 'ledger.py::post') - 1}: duplicate id oc-src__pay__ledger.py-0001"]


def test_ledger_violation_reports_the_claim_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = variant(tmp_path, "oracle-ledger.yaml", "    status: mined", "    status: guessed")
    code, lines = run("oracle-ledger", path, capsys)
    assert code == 1
    assert lines == [f"{path}:{line_of(path, 'oc-src__pay__api.py-0003')}: status 'guessed' not in "
                     + "|".join(va.STATUSES)]


def test_python_tag_is_a_violation_not_an_object(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = variant(tmp_path, "oracle-ledger.yaml", "statement: rejects a missing order id with 400",
                   "statement: !!python/object/apply:os.system ['true']")
    code, lines = run("oracle-ledger", path, capsys)
    assert code == 1
    assert lines and f":{line_of(path, '!!python')}: " in lines[0]


def test_duplicate_claim_triple_rejected_in_ledger(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = variant(tmp_path, "oracle-ledger.yaml", "unit: src/pay/api.py::handler\n    kind: error\n"
                   "    statement: rejects a missing order id with 400",
                   "unit: src/pay/ledger.py::rebate\n    kind: postcondition\n"
                   "    statement: rebate never exceeds the subtotal")
    old_id, new_id = (f"oc-src__pay__{name}-0003" for name in ("api.py", "ledger.py"))
    path.write_text(path.read_text().replace(old_id, new_id))
    code, lines = run("oracle-ledger", path, capsys)
    assert code == 1 and any("duplicate claim" in line for line in lines)


def test_claims_kind_rejects_an_id(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = variant(tmp_path, "claims.yaml", "  - unit: src/pay/ledger.py::post",
                   "  - id: oc-src__pay__ledger.py-0001\n    unit: src/pay/ledger.py::post")
    code, lines = run("claims", path, capsys)
    assert code == 1 and any("carry no id" in line for line in lines)


def test_claims_kind_rejects_duplicates_and_superseded(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = variant(tmp_path, "claims.yaml", "unit: src/pay/ledger.py::rebate", "unit: src/pay/ledger.py::post")
    path.write_text(path.read_text().replace("kind: postcondition", "kind: property").replace(
        "rebate never exceeds the subtotal", "posting then reversing restores the balance"))
    code, lines = run("claims", path, capsys)
    assert code == 1 and any("duplicate claim" in line for line in lines)
    path = variant(tmp_path, "claims.yaml", "    status: mined\n  - unit: src/pay/ledger.py::rebate",
                   "    status: superseded\n  - unit: src/pay/ledger.py::rebate")
    code, lines = run("claims", path, capsys)
    assert code == 1 and any("cannot be superseded" in line for line in lines)


def test_claims_list_required(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "c.yaml"
    path.write_text("format: claims/1\nclaims:\n", encoding="utf-8")
    assert run("claims", path, capsys)[0] == 1
    path.write_text("format: claims/1\nclaims: []\n", encoding="utf-8")
    assert run("claims", path, capsys) == (0, [])


# --------------------------------------------------------------------------- frozen-net


def test_frozen_net_without_marker_is_v1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = variant(tmp_path, "frozen-net.txt", "# format: frozen-net/1\n", "")
    assert run("frozen-net", path, capsys) == (0, [])


def test_frozen_net_bad_entry(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = variant(tmp_path, "frozen-net.txt", "/abs/tests/test_a.py\t", "tests/test_a.py\t")
    code, lines = run("frozen-net", path, capsys)
    assert code == 1 and lines[0].startswith(f"{path}:3: ")


# --------------------------------------------------------------------------- exit 2


@pytest.mark.parametrize(
    ("kind", "fixture", "old", "new"),
    [
        ("seam-map", "seam-map.md", "seam-map/1", "seam-map/2"),
        ("risk-backlog", "risk-backlog.md", "risk-backlog/1", "risk-backlog/7"),
        ("oracle-ledger", "oracle-ledger.yaml", "oracle-ledger/1", "oracle-ledger/2"),
        ("frozen-net", "frozen-net.txt", "frozen-net/1", "frozen-net/2"),
    ],
)
def test_unknown_version_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                 kind: str, fixture: str, old: str, new: str) -> None:
    assert run(kind, variant(tmp_path, fixture, old, new), capsys)[0] == 2


def test_missing_file_unknown_kind_and_usage_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("seam-map", tmp_path / "absent.md", capsys)[0] == 2
    assert run("sea-map", FIXTURES / "seam-map.md", capsys)[0] == 2
    assert va.main(["seam-map"]) == 2


def test_path_outside_the_project_root_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    code = va.main(["seam-map", str(FIXTURES / "seam-map.md")], root=root)
    assert code == 2
    assert "outside the project root" in capsys.readouterr().err
    assert va.main(["seam-map", "../x.md"], root=root) == 2


def test_missing_pyyaml_exits_2(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    real_import = builtins.__import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "yaml":
            raise ImportError("no yaml")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    code = va.main(["oracle-ledger", str(FIXTURES / "oracle-ledger.yaml")], root=FIXTURES)
    assert code == 2
    assert "PyYAML" in capsys.readouterr().err


# --------------------------------------------------------------------------- assessment


def _report() -> dict[str, Any]:
    return {
        "format": "assessment/1", "target": "src/pay", "head": None, "backlog_sha256": "a" * 64,
        "seams": {"units": 1, "by_dependency_class": {"PURE": 1, "IO": 0, "HIDDEN": 0},
                  "by_seam_type": {"INJECTABLE": 0, "MODULE-MOCKABLE": 0, "REQUIRES-REFACTOR": 0, "-": 1},
                  "enabling_points": []},
        "modules": [{"module": "src/pay/api.py", "wave": 1, "rank": 2, "score": 7.5, "coverage": {
            "status": "weak", "claims": 0,
            "by_status": {s: 0 for s in va.STATUSES}, "by_independence": {g: 0 for g in va.GRADES}}}],
        "artifacts": {"seam_map": "s", "risk_backlog": "r", "oracle_ledger": None},
    }


def test_assessment_json_shape(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "a.json"
    path.write_text(json.dumps(_report()), encoding="utf-8")
    assert run("assessment", path, capsys) == (0, [])
    broken = _report()
    del broken["modules"][0]["coverage"]["by_status"]["superseded"]
    path.write_text(json.dumps(broken), encoding="utf-8")
    code, lines = run("assessment", path, capsys)
    assert code == 1 and any("all six statuses" in line for line in lines)


def test_assessment_markdown_sections(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "a.md"
    path.write_text("<!-- test-harness-artifact: assessment/1 -->\n## Target\n## Seams\n## Risk\n"
                    "## Oracle coverage\n## Artifacts\n", encoding="utf-8")
    assert run("assessment", path, capsys) == (0, [])
    path.write_text("<!-- test-harness-artifact: assessment/1 -->\n## Target\n## Risk\n## Seams\n"
                    "## Oracle coverage\n## Artifacts\n", encoding="utf-8")
    assert run("assessment", path, capsys)[0] == 1
