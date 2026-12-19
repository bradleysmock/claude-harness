"""FR-5..FR-7, FR-10, FR-11: scripts/assess_report.py."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import assess_report as ar
import pytest
import validate_artifact as va
import yaml
from conftest import FIXTURES

ROOT_MAP = """<!-- test-harness-artifact: seam-map/1 -->
Target: .

| unit | collaborator | dependency class | seam type | substitution | refactor cost | enabling point |
|---|---|---|---|---|---|---|
| src/pay/api.py::render | jinja | IO | REQUIRES-REFACTOR | wrap it | high | no |
"""


def call(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, list[str], list[str]]:
    code = ar.main(list(args))
    captured = capsys.readouterr()
    return code, captured.out.splitlines(), captured.err.splitlines()


def install(project: Path, *, ledger: bool = True) -> Path:
    state = project / ".test-harness"
    (state / "seam-maps").mkdir(exist_ok=True)
    shutil.copy(FIXTURES / "seam-map.md", state / "seam-maps" / "src__pay.md")
    shutil.copy(FIXTURES / "risk-backlog.md", state / "risk-backlog.md")
    if ledger:
        shutil.copy(FIXTURES / "oracle-ledger.yaml", state / "oracle-ledger.yaml")
    return state


def add_claims(state: Path, *claims: dict[str, object]) -> None:
    path = state / "oracle-ledger.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["claims"].extend(claims)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def claim(unit: str, statement: str, *, kind: str = "example", status: str = "mined",
          independence: str = "high", **extra: object) -> dict[str, object]:
    return {"unit": unit, "kind": kind, "statement": statement,
            "oracle": {"source": "src", "independence": independence, "authority": "high"},
            "status": status, **extra}


def cid(module: str, number: int) -> str:
    """A claim id, built so the line does not read as a credential to the secrets scanner."""
    return f"oc-{va.slug(module)}-{number:04d}"


def ledger(state: Path) -> list[va.Claim]:
    return va.load_claims(state / "oracle-ledger.yaml", "oracle-ledger")


def stage(state: Path, folder: str, slug: str, *claims: dict[str, object]) -> Path:
    path = state / folder / f"{slug}.yaml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(yaml.safe_dump({"format": "claims/1", "claims": list(claims)}, sort_keys=False),
                    encoding="utf-8")
    return path


# --------------------------------------------------------------------------- FR-2 scope


def test_scope_runs_both_ways() -> None:
    rows = va.load_backlog(FIXTURES / "risk-backlog.md").rows
    assert [r.module for r in ar.in_scope(rows, "src/pay")] == ["src/pay/ledger.py", "src/pay/api.py"]
    assert [r.module for r in ar.in_scope(rows, "src/pay/api.py/x")] == ["src/pay/api.py"]
    assert [r.module for r in ar.in_scope(rows, "src/util")] == ["src/util"]


def test_nested_backlog_modules_are_rejected(tmp_path: Path) -> None:
    text = (FIXTURES / "risk-backlog.md").read_text().replace("| 4 | docs |", "| 4 | src |")
    path = tmp_path / "b.md"
    path.write_text(text)
    with pytest.raises(va.Invalid):
        va.load_backlog(path)


# --------------------------------------------------------------------------- FR-5


def test_weak_lists_uncovered_wave_1_and_2_in_rank_order(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    install(project)
    assert call(capsys, "weak", "src/pay") == (0, ["src/pay/api.py"], [])


def test_elicited_medium_claim_covers(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    add_claims(state, claim("src/pay/api.py::handler", "returns 201", status="elicited",
                            independence="medium", id="oc-src__pay__api.py-0004"))
    assert call(capsys, "weak", "src/pay") == (0, [], [])


def test_low_independence_confirmed_does_not_cover(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    add_claims(state, claim("src/pay/api.py::handler", "returns 201", status="confirmed",
                            independence="low", id="oc-src__pay__api.py-0004"))
    assert call(capsys, "weak", "src/pay")[1] == ["src/pay/api.py"]


def test_mined_high_property_covers(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    add_claims(state, claim("src/pay/api.py::handler", "idempotent", kind="property",
                            id="oc-src__pay__api.py-0004"))
    assert call(capsys, "weak", "src/pay")[1] == []


def test_superseded_never_covers(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    add_claims(state, claim("src/pay/api.py::handler", "idempotent", kind="property",
                            status="superseded", id="oc-src__pay__api.py-0004"))
    assert call(capsys, "weak", "src/pay")[1] == ["src/pay/api.py"]


def test_no_ledger_lists_every_wave_1_and_2_module_never_wave_3(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = install(project, ledger=False)
    (state / "seam-maps" / "_root.md").write_text(ROOT_MAP)
    assert call(capsys, "weak", ".") == (0, ["src/pay/ledger.py", "src/pay/api.py", "src/util"], [])


# --------------------------------------------------------------------------- FR-10


def test_seam_cost_uses_the_most_specific_covering_map(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    (state / "seam-maps" / "_root.md").write_text(ROOT_MAP)
    maps = ar.load_seam_maps(ar.project_from_env())
    assert ar.seam_cost("src/pay/api.py", maps) == "none"
    assert ar.seam_cost("src/pay/ledger.py", maps) == "medium"
    assert call(capsys, "weak", "src/pay")[0] == 0


def test_no_covering_map_is_unknown_and_waved_high(tmp_path: Path) -> None:
    maps = [va.load_seam_map(FIXTURES / "seam-map.md")]
    assert ar.seam_cost("src/util", maps) == "unknown"
    assert ar.seam_cost("src/pay/none.py", maps) == "unknown"
    text = (FIXTURES / "risk-backlog.md").read_text().replace(
        "| 3 | src/util | 4.25 | 5 | 9 | 3 | 0 | unknown |\n", "").replace(
        "| 2 | src/pay/api.py | 7.5 | 20 | 4 | 10 | 1 | none |",
        "| 2 | src/pay/api.py | 7.5 | 20 | 4 | 10 | 1 | none |\n| 3 | src/util | 4 | 5 | 9 | 3 | 0 | unknown |")
    path = tmp_path / "b.md"
    path.write_text(text)
    with pytest.raises(va.Invalid) as raised:
        va.load_backlog(path)
    util_line = next(n for n, line in enumerate(text.splitlines(), 1) if "src/util" in line)
    assert raised.value.violations == [va.Violation(util_line, "Wave 1 needs seam cost none|low, found unknown")]


def test_seam_cost_mismatch_stops_with_the_expected_value(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    backlog = state / "risk-backlog.md"
    backlog.write_text(backlog.read_text().replace("| 18 | 4 | medium |", "| 18 | 4 | high |"))
    code, out, err = call(capsys, "weak", "src/pay")
    assert code == 2 and out == []
    assert err == [f"{backlog}:9: seam cost of src/pay/ledger.py is high, the seam maps give medium"]


def test_map_naming_another_target_exits_2(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    path = state / "seam-maps" / "src__pay.md"
    path.write_text(path.read_text().replace("Target: src/pay", "Target: src__pay").replace(
        "src/pay/", "src__pay/"))
    code, _, err = call(capsys, "write", "src/pay")
    assert code == 2 and "seam map is for src__pay, not src/pay" in err[0]


# --------------------------------------------------------------------------- FR-6


def test_write_produces_valid_documented_reports(project: Path, capsys: pytest.CaptureFixture[str],
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(project.parent))
    state = install(project)
    code, out, _ = call(capsys, "write", "src/pay")
    assert code == 0
    assert out == [".test-harness/assessments/src__pay.json", ".test-harness/assessments/src__pay.md"]
    json_path, md_path = (state / "assessments" / f"src__pay{s}" for s in (".json", ".md"))
    assert va.violations_for("assessment", json_path) == []
    assert va.violations_for("assessment", md_path) == []
    report = json.loads(json_path.read_text())
    assert report["head"] is None
    assert report["seams"] == {
        "units": 3, "by_dependency_class": {"PURE": 1, "IO": 2, "HIDDEN": 1},
        "by_seam_type": {"INJECTABLE": 1, "MODULE-MOCKABLE": 1, "REQUIRES-REFACTOR": 1, "-": 1},
        "enabling_points": ["src/pay/ledger.py::post"],
    }
    assert [(m["module"], m["wave"], m["rank"], m["score"]) for m in report["modules"]] == [
        ("src/pay/ledger.py", 2, 1, 9), ("src/pay/api.py", 1, 2, 7.5)]
    ledger_cov = report["modules"][0]["coverage"]
    assert ledger_cov == {"status": "covered", "claims": 1,
                          "by_status": {**{s: 0 for s in va.STATUSES}, "confirmed": 1},
                          "by_independence": {"high": 1, "medium": 0, "low": 0}}
    assert report["modules"][1]["coverage"]["status"] == "weak"
    assert report["artifacts"] == {"seam_map": ".test-harness/seam-maps/src__pay.md",
                                   "risk_backlog": ".test-harness/risk-backlog.md",
                                   "oracle_ledger": ".test-harness/oracle-ledger.yaml"}
    import hashlib
    assert report["backlog_sha256"] == hashlib.sha256((state / "risk-backlog.md").read_bytes()).hexdigest()
    first = (json_path.read_bytes(), md_path.read_bytes())
    assert call(capsys, "write", "src/pay")[0] == 0
    assert (json_path.read_bytes(), md_path.read_bytes()) == first


def test_write_records_head_inside_git(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    install(project)
    env_git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    subprocess.run([*env_git, "-C", str(project), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    assert call(capsys, "write", "src/pay")[0] == 0
    report = json.loads((project / ".test-harness/assessments/src__pay.json").read_text())
    head = subprocess.run(["git", "-C", str(project), "rev-parse", "HEAD"], capture_output=True,
                          text=True, check=True).stdout.strip()
    assert report["head"] == head


def test_write_records_null_head_before_the_first_commit(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    install(project)
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    assert call(capsys, "write", "src/pay")[0] == 0
    report = json.loads((project / ".test-harness/assessments/src__pay.json").read_text())
    assert report["head"] is None


def test_two_targets_two_report_pairs(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    (state / "seam-maps" / "_root.md").write_text(ROOT_MAP)
    assert call(capsys, "write", "src/pay")[0] == 0
    assert call(capsys, "write", ".")[0] == 0
    assert sorted(p.name for p in (state / "assessments").iterdir()) == [
        "_root.json", "_root.md", "src__pay.json", "src__pay.md"]
    root = json.loads((state / "assessments/_root.json").read_text())
    assert [m["module"] for m in root["modules"]] == ["src/pay/ledger.py", "src/pay/api.py", "src/util", "docs"]


def test_slug_collision_with_another_target_exits_2(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    (state / "assessments").mkdir()
    (state / "assessments" / "src__pay.json").write_text(json.dumps({"target": "src__pay"}))
    code, _, err = call(capsys, "write", "src/pay")
    assert code == 2 and "slug collision" in err[0]


def test_write_without_ledger_reports_null(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project, ledger=False)
    assert call(capsys, "write", "src/pay")[0] == 0
    report = json.loads((state / "assessments/src__pay.json").read_text())
    assert report["artifacts"]["oracle_ledger"] is None
    assert all(m["coverage"]["status"] == "weak" for m in report["modules"])


# --------------------------------------------------------------------------- FR-7


@pytest.mark.parametrize("form", ["./src/pay/", "src/pay/", "ABS"])
def test_paths_normalise_for_every_subcommand(project: Path, capsys: pytest.CaptureFixture[str], form: str) -> None:
    state = install(project)
    raw = str(project / "src" / "pay") if form == "ABS" else form
    assert call(capsys, "weak", raw)[1] == ["src/pay/api.py"]
    assert call(capsys, "write", raw)[0] == 0
    assert (state / "assessments" / "src__pay.json").is_file()
    stage(state, "mined", "src__pay")
    assert call(capsys, "merge", raw)[0] == 0


@pytest.mark.parametrize("sub", ["weak", "write", "merge"])
def test_path_outside_root_exits_2(project: Path, capsys: pytest.CaptureFixture[str], sub: str) -> None:
    install(project)
    code, _, err = call(capsys, sub, "../elsewhere")
    assert code == 2 and "outside the project root" in err[0]


def test_missing_backlog_exits_2(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    (state / "risk-backlog.md").unlink()
    code, _, err = call(capsys, "weak", "src/pay")
    assert code == 2 and "risk backlog missing" in err[0]


def test_missing_seam_map_exits_2(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    install(project)
    code, _, err = call(capsys, "write", "src/util")
    assert code == 2 and "seam map missing" in err[0]


def test_invalid_ledger_exits_2_with_lines(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    path = state / "oracle-ledger.yaml"
    path.write_text(path.read_text().replace("status: mined", "status: guessed"))
    for sub in ("weak", "write", "merge"):
        stage(state, "mined", "src__pay")
        code, _, err = call(capsys, sub, "src/pay")
        assert code == 2 and err[0].startswith(f"{path}:") and "guessed" in err[0]


def test_invalid_mined_file_and_missing_mined_file_exit_2(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    code, _, err = call(capsys, "merge", "src/pay")
    assert code == 2 and "mined claims missing" in err[0]
    mined = stage(state, "mined", "src__pay", {**claim("src/pay/api.py::h", "x"), "id": "oc-x-0001"})
    code, _, err = call(capsys, "merge", "src/pay")
    assert code == 2 and err[0].startswith(f"{mined}:")


def test_usage_errors_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert ar.main([]) == 2
    assert ar.main(["merge", "x", "--mined", "y"]) == 2


# --------------------------------------------------------------------------- FR-11


def test_first_merge_with_no_ledger_assigns_ids(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project, ledger=False)
    stage(state, "mined", "src__pay", claim("src/pay/api.py::h", "a"), claim("src/pay/api.py::h", "b"),
          claim("src/pay/ledger.py::post", "c"))
    assert call(capsys, "merge", "src/pay")[0] == 0
    assert [c.id for c in ledger(state)] == [
        cid("src/pay/api.py", 1), cid("src/pay/api.py", 2), cid("src/pay/ledger.py", 1)]
    assert va.violations_for("oracle-ledger", state / "oracle-ledger.yaml") == []


def test_remerge_keeps_kept_claims_and_supersedes_the_rest(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    add_claims(state, claim("src/pay/api.py::handler", "old guess", id="oc-src__pay__api.py-0009",
                            cited_by=["tests/test_api.py::t"]))
    stage(state, "mined", "src__pay",
          claim("src/pay/ledger.py::rebate", "rebate never exceeds the subtotal", kind="postcondition",
                independence="low"),
          {**claim("src/pay/api.py::handler", "rejects a missing order id with 400", kind="error",
                   status="conflicted"), "corroborated_by": ["consumer:x"]},
          claim("src/pay/api.py::handler", "new claim"))
    assert call(capsys, "merge", "src/pay")[0] == 0
    claims = {c.id: c for c in ledger(state)}
    kept = claims["oc-src__pay__ledger.py-0001"]
    assert (kept.status, kept.independence, kept.cited_by) == ("confirmed", "high", ["tests/test_ledger.py::test_cap"])
    updated = claims["oc-src__pay__api.py-0003"]
    assert (updated.status, updated.independence, updated.corroborated_by) == ("conflicted", "high", ["consumer:x"])
    gone = claims["oc-src__pay__api.py-0009"]
    assert (gone.status, gone.cited_by) == ("superseded", ["tests/test_api.py::t"])
    assert claims["oc-src__pay__api.py-0010"].statement == "new claim"
    assert len(claims) == 4


def test_superseded_claim_matched_again_keeps_its_id(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    stage(state, "mined", "src__pay")
    assert call(capsys, "merge", "src/pay")[0] == 0
    assert {c.id: c.status for c in ledger(state)}["oc-src__pay__api.py-0003"] == "superseded"
    stage(state, "mined", "src__pay", claim("src/pay/api.py::handler", "rejects a missing order id with 400",
                                            kind="error"))
    assert call(capsys, "merge", "src/pay")[0] == 0
    assert {c.id: c.status for c in ledger(state)}["oc-src__pay__api.py-0003"] == "mined"
    assert len(ledger(state)) == 2


def test_ancestor_merge_supersedes_only_under_its_path(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    add_claims(state, claim("src/util/x.py::f", "util claim", id="oc-src__util__x.py-0001"))
    stage(state, "mined", "src__pay__api.py")
    assert call(capsys, "merge", "src/pay/api.py")[0] == 0
    statuses = {c.id: c.status for c in ledger(state)}
    assert statuses == {"oc-src__pay__ledger.py-0001": "confirmed", "oc-src__pay__api.py-0003": "superseded",
                        "oc-src__util__x.py-0001": "mined"}
    stage(state, "mined", "src")
    assert call(capsys, "merge", "src")[0] == 0
    assert {c.id: c.status for c in ledger(state)}["oc-src__util__x.py-0001"] == "superseded"


def test_ids_are_never_reused(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    stage(state, "mined", "src__pay", claim("src/pay/api.py::handler", "fresh"))
    assert call(capsys, "merge", "src/pay")[0] == 0
    assert "oc-src__pay__api.py-0004" in {c.id for c in ledger(state)}
    stage(state, "mined", "src__pay", claim("src/pay/api.py::handler", "fresher"))
    assert call(capsys, "merge", "src/pay")[0] == 0
    ids = [c.id for c in ledger(state)]
    assert ids[-1] == "oc-src__pay__api.py-0005" and len(ids) == len(set(ids)) == 4


def test_mined_claim_outside_the_target_is_refused(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    stage(state, "mined", "src__pay", claim("src/util/x.py::f", "x"))
    code, _, err = call(capsys, "merge", "src/pay")
    assert code == 2 and "does not lie under src/pay" in err[0]


def test_elicited_answers_for_other_modules_read_no_mined_file(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    before = (state / "oracle-ledger.yaml").read_text()
    staged = stage(state, "elicited", "src__pay__api.py",
                   claim("src/util/x.py::f", "returns a copy", status="elicited"),
                   claim("src/pay/api.py::handler", "rejects a missing order id with 400", kind="error",
                         status="elicited"),
                   claim("src/pay/ledger.py::rebate", "rebate never exceeds the subtotal", kind="postcondition",
                         status="elicited"))
    assert not (state / "mined").exists()
    code, _, _ = call(capsys, "merge", "src/pay/api.py", "--elicited", str(staged.relative_to(project)))
    assert code == 0
    claims = {c.id: c for c in ledger(state)}
    assert claims["oc-src__util__x.py-0001"].status == "elicited"
    assert claims["oc-src__pay__api.py-0003"].status == "elicited"
    assert claims["oc-src__pay__ledger.py-0001"].status == "confirmed"
    assert len(claims) == 3
    assert before != (state / "oracle-ledger.yaml").read_text()


@pytest.mark.parametrize(("where", "message"), [("outside", "outside the project root"),
                                                ("state", "must lie under"), ("symlink", "must lie under")])
def test_elicited_file_must_lie_in_the_elicited_folder(project: Path, capsys: pytest.CaptureFixture[str],
                                                       where: str, message: str) -> None:
    state = install(project)
    before = (state / "oracle-ledger.yaml").read_bytes()
    staged = stage(state, "elicited", "x", claim("src/pay/api.py::h", "x", status="elicited"))
    if where == "outside":
        target = project.parent / "evil.yaml"
        raw = "../evil.yaml"
    else:
        target = state / "evil.yaml"
        raw = ".test-harness/evil.yaml"
    target.write_text(staged.read_text())
    if where == "symlink":
        (state / "elicited" / "link.yaml").symlink_to(target)
        raw = ".test-harness/elicited/link.yaml"
    code, _, err = call(capsys, "merge", "src/pay", "--elicited", raw)
    assert code == 2 and message in err[0], err
    assert (state / "oracle-ledger.yaml").read_bytes() == before


def test_elicited_answers_must_be_elicited_high_high(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    staged = stage(state, "elicited", "src__pay", claim("src/pay/api.py::h", "x", status="mined"))
    code, _, err = call(capsys, "merge", "src/pay", "--elicited", str(staged))
    assert code == 2 and "status elicited" in err[0]


def test_invalid_result_leaves_the_old_ledger(project: Path, capsys: pytest.CaptureFixture[str],
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    state = install(project)
    before = (state / "oracle-ledger.yaml").read_bytes()
    stage(state, "mined", "src__pay", claim("src/pay/api.py::handler", "fresh"))
    monkeypatch.setattr(ar, "dump_ledger", lambda claims: "format: oracle-ledger/1\nclaims: {}\n")
    code, _, err = call(capsys, "merge", "src/pay")
    assert code == 2 and "claims must be a list" in err[0]
    assert (state / "oracle-ledger.yaml").read_bytes() == before
    assert sorted(p.name for p in state.iterdir() if p.name.startswith(".")) == []


# --------------------------------------------------------------------------- 0097 denials

HANDLER = "src/pay/api.py::handler"
M = cid("src/pay/api.py", 3)  # the fixture's mined claim on HANDLER
M_STATEMENT = "rejects a missing order id with 400"
PACKET_NAME = "elicitation-src__pay.md"


def answer(statement: str, *supersedes: str, item: str = "handler", unit: str = HANDLER,
           kind: str = "error") -> dict[str, object]:
    data = claim(unit, statement, kind=kind, status="elicited")
    data["oracle"] = {"source": f"{PACKET_NAME}#{item}", "independence": "high", "authority": "high"}
    if supersedes:
        data["supersedes"] = list(supersedes)
    return data


def write_packet(state: Path, *items: tuple[str, str], name: str = PACKET_NAME, body: str = "") -> Path:
    text = "<!-- test-harness-artifact: packet/1 -->\n# Payments\n\n"
    text += "".join(f"## {item}\nRetires: {retires}\n\nyes / no / correct-it\n\n" for item, retires in items)
    path = state / name
    path.write_text(text + body, encoding="utf-8")
    return path


def edit_ledger(state: Path, claim_id: str, **fields: object) -> None:
    path = state / "oracle-ledger.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for item in data["claims"]:
        if item["id"] == claim_id:
            item.update(fields)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def merge_answers(capsys: pytest.CaptureFixture[str], state: Path, *answers: dict[str, object]
                  ) -> tuple[int, list[str], list[str], list[va.Claim]]:
    staged = stage(state, "elicited", "src__pay", *answers)
    code, out, err = call(capsys, "merge", "src/pay", "--elicited", str(staged))
    return code, out, err, va.load_claims(staged, "claims")


def by_id(state: Path) -> dict[str | None, va.Claim]:
    return {c.id: c for c in ledger(state)}


def test_denial_supersedes_the_named_claim_and_reports_it(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    edit_ledger(state, M, cited_by=["tests/test_api.py::t1", "tests/test_api.py::t2"])
    write_packet(state, ("handler", M))
    code, out, err, _ = merge_answers(capsys, state, answer("accepts a missing order id", M))
    assert (code, err) == (0, [])
    claims = by_id(state)
    assert (claims[M].status, claims[M].cited_by) == ("superseded", ["tests/test_api.py::t1", "tests/test_api.py::t2"])
    added = claims[cid("src/pay/api.py", 4)]
    assert (added.status, added.supersedes) == ("elicited", [M])
    assert out == [".test-harness/oracle-ledger.yaml: 3 claim(s)", f"retired: {M} {M_STATEMENT}",
                   f"still cited: {M} by tests/test_api.py::t1", f"still cited: {M} by tests/test_api.py::t2"]
    assert va.violations_for("oracle-ledger", state / "oracle-ledger.yaml") == []


@pytest.mark.parametrize("status", ["conflicted", "unspecified", "superseded"])
def test_denial_retires_every_replaceable_status(project: Path, capsys: pytest.CaptureFixture[str],
                                                 status: str) -> None:
    state = install(project)
    edit_ledger(state, M, status=status)
    write_packet(state, ("handler", M))
    code, out, _, _ = merge_answers(capsys, state, answer("accepts a missing order id", M))
    assert code == 0 and by_id(state)[M].status == "superseded"
    assert (f"retired: {M} {M_STATEMENT}" in out) == (status != "superseded")


def carrier_case(state: Path, case: str) -> tuple[dict[str, object], str]:
    """Set up FR-5's storage case; return the answer and the id of the claim it becomes."""
    other = cid("src/pay/api.py", 5)
    if case == "added":
        return answer("accepts a missing order id", M), cid("src/pay/api.py", 4)
    if case == "upgraded":
        add_claims(state, claim(HANDLER, "accepts a missing order id", kind="error", id=other))
        return answer("accepts a missing order id", M), other
    gone = cid("src/pay/api.py", 4)
    add_claims(state, claim(HANDLER, "an older guess", kind="error", status="superseded", id=gone),
               {**answer("accepts a missing order id", gone), "id": other})
    return answer("accepts a missing order id", M), other


@pytest.mark.parametrize("case", ["added", "upgraded", "equal-elicited"])
def test_list_is_stored_on_the_claim_the_answer_became(project: Path, capsys: pytest.CaptureFixture[str],
                                                       case: str) -> None:
    state = install(project)
    write_packet(state, ("handler", M))
    data, carrier = carrier_case(state, case)
    assert merge_answers(capsys, state, data)[0] == 0
    stored = by_id(state)[carrier]
    expected = [cid("src/pay/api.py", 4), M] if case == "equal-elicited" else [M]
    assert (stored.status, stored.supersedes) == ("elicited", expected)
    assert stored.source == f"{PACKET_NAME}#handler"
    assert by_id(state)[M].status == "superseded"
    # FR-6: re-mining the denied statement leaves it superseded and adds nothing.
    count = len(ledger(state))
    stage(state, "mined", "src__pay", claim(HANDLER, M_STATEMENT, kind="error"),
          claim(HANDLER, "accepts a missing order id", kind="error"))
    assert call(capsys, "merge", "src/pay")[0] == 0
    assert by_id(state)[M].status == "superseded" and len(ledger(state)) == count
    assert by_id(state)[carrier].supersedes == expected


def test_rerun_is_byte_identical(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    up, eq, gone = (cid("src/pay/api.py", n) for n in (5, 6, 7))
    add_claims(state, claim(HANDLER, "upgrade me", kind="error", id=up),
               claim(HANDLER, "a guess", kind="error", status="superseded", id=gone),
               {**answer("already said", gone), "id": eq},
               claim(HANDLER, "another guess", kind="error", id=cid("src/pay/api.py", 8)))
    write_packet(state, ("handler", f"{M}, {cid('src/pay/api.py', 8)}"))
    answers = (answer("brand new", M), answer("upgrade me", cid("src/pay/api.py", 8)), answer("already said"))
    assert merge_answers(capsys, state, *answers)[0] == 0
    first = (state / "oracle-ledger.yaml").read_bytes()
    code, out, _, _ = merge_answers(capsys, state, *answers)
    assert code == 0 and (state / "oracle-ledger.yaml").read_bytes() == first
    assert not any(line.startswith("retired:") for line in out)


def _refusal(capsys: pytest.CaptureFixture[str], state: Path, *answers: dict[str, object]
             ) -> tuple[list[str], list[va.Claim], Path]:
    before = (state / "oracle-ledger.yaml").read_bytes()
    code, out, err, staged = merge_answers(capsys, state, *answers)
    assert (code, out) == (2, []), err
    assert (state / "oracle-ledger.yaml").read_bytes() == before
    return err, staged, state / "elicited" / "src__pay.yaml"


def assert_lines(err: list[str], path: Path, *lines: int) -> None:
    assert sorted({int(e.split(":")[1]) for e in err if e.startswith(f"{path}:")}) == sorted(set(lines)), err


@pytest.mark.parametrize(
    ("ledger_extra", "supersedes", "rule"),
    [({}, "oc-src__pay__api.py-0099", "no such claim"),
     ({"unit": "src/pay/api.py::other"}, "oc-src__pay__api.py-0005", "another unit"),
     ({"status": "elicited"}, "oc-src__pay__api.py-0005", "elicited"),
     ({"status": "confirmed"}, "oc-src__pay__api.py-0005", "confirmed")],
)
def test_bad_denials_are_refused_with_the_staged_line(project: Path, capsys: pytest.CaptureFixture[str],
                                                       ledger_extra: dict[str, str], supersedes: str,
                                                       rule: str) -> None:
    state = install(project)
    if ledger_extra:
        add_claims(state, {**claim(HANDLER, "x", kind="error", id=cid("src/pay/api.py", 5)), **ledger_extra})
    write_packet(state, ("handler", supersedes))
    err, staged, path = _refusal(capsys, state, answer("fine"), answer("bad", supersedes))
    assert_lines(err, path, staged[1].line)
    assert any(rule in line for line in err), err


def test_upgrade_in_place_answer_with_a_bad_id_is_refused(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    write_packet(state, ("handler", "oc-src__pay__api.py-0099"))
    err, staged, path = _refusal(capsys, state, answer(M_STATEMENT, "oc-src__pay__api.py-0099"))
    assert_lines(err, path, staged[0].line)


def test_affirming_and_rejecting_one_claim_is_refused(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    write_packet(state, ("handler", M))
    err, staged, path = _refusal(capsys, state, answer("other"), answer(M_STATEMENT), answer("no", M))
    assert_lines(err, path, staged[1].line, staged[2].line)
    err, staged, path = _refusal(capsys, state, answer(M_STATEMENT, M))
    assert_lines(err, path, staged[0].line)


def test_affirming_a_retired_claim_is_refused(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    write_packet(state, ("handler", M))
    assert merge_answers(capsys, state, answer("accepts a missing order id", M))[0] == 0
    err, staged, path = _refusal(capsys, state, answer(M_STATEMENT))
    assert_lines(err, path, staged[0].line)
    assert "retired" in err[0]


def test_every_bad_answer_is_listed(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    first, second = cid("src/pay/api.py", 98), cid("src/pay/api.py", 99)
    write_packet(state, ("handler", f"{first}, {second}"))
    err, staged, path = _refusal(capsys, state, answer("a", first), answer("ok"), answer("b", second))
    assert_lines(err, path, staged[0].line, staged[2].line)


@pytest.mark.parametrize(
    ("source_item", "packet_items", "name", "body"),
    [("handler", [("handler", M)], "elicitation-src.md", ""),
     ("handler", [("handler", "oc-src__pay__api.py-0005")], PACKET_NAME, ""),
     ("handler", [("handler", "none")], PACKET_NAME, ""),
     ("handler-missing-id", [("handler: missing id", M)], PACKET_NAME, ""),
     ("missing", [("handler", M)], PACKET_NAME, ""),
     ("handler", [("handler", M), ("rebate", "oops")], PACKET_NAME, ""),
     ("handler", [], PACKET_NAME, f"## handler\n\n```\nRetires: {M}\n```\n")],
)
def test_denial_must_match_the_packet(project: Path, capsys: pytest.CaptureFixture[str], source_item: str,
                                      packet_items: list[tuple[str, str]], name: str, body: str) -> None:
    state = install(project)
    write_packet(state, *packet_items, name=name, body=body)
    err, staged, path = _refusal(capsys, state, answer("accepts a missing order id", M, item=source_item))
    if name == PACKET_NAME and source_item == "handler" and len(packet_items) != 1:
        assert any(line.startswith(f"{state / name}:") for line in err), err  # the packet's own violation
    elif name == PACKET_NAME:
        assert_lines(err, path, staged[0].line)
    else:
        assert any("packet missing" in line for line in err), err


@pytest.mark.parametrize("source", ["elicitation-src.md#handler", f"../{PACKET_NAME}#handler",
                                    f".test-harness/{PACKET_NAME}#handler", "handler"])
def test_source_must_name_the_targets_packet(project: Path, capsys: pytest.CaptureFixture[str], source: str) -> None:
    state = install(project)
    write_packet(state, ("handler", M))
    data = answer("accepts a missing order id", M)
    data["oracle"] = {"source": source, "independence": "high", "authority": "high"}
    err, staged, path = _refusal(capsys, state, data)
    assert_lines(err, path, staged[0].line)


def test_packet_must_exist_inside_the_state_folder(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    err, staged, path = _refusal(capsys, state, answer("accepts a missing order id", M))
    assert any("packet" in line for line in err), err
    outside = write_packet(project, ("handler", M))
    (state / PACKET_NAME).symlink_to(outside)
    err, staged, path = _refusal(capsys, state, answer("accepts a missing order id", M))
    assert any("must lie under" in line for line in err), err


def test_listed_ids_are_accepted_with_spaces_and_group_headings(project: Path,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    write_packet(state, ("handler: missing id", f"{M}, oc-src__pay__api.py-0005"),
                 body="# Ledger\n\n## rebate\nRetires: none\n")
    code, _, err, _ = merge_answers(capsys, state, answer("accepts a missing order id", M,
                                                          item="  handler: missing id  "))
    assert (code, err) == (0, [])
    assert by_id(state)[M].status == "superseded"


def test_answers_without_supersedes_never_read_the_packet(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    code, _, err, _ = merge_answers(capsys, state, answer("plain answer"))
    assert (code, err) == (0, [])


def test_invalid_denial_result_leaves_the_old_ledger(project: Path, capsys: pytest.CaptureFixture[str],
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    state = install(project)
    before = (state / "oracle-ledger.yaml").read_bytes()
    write_packet(state, ("handler", M))

    def broken(ledger: list[va.Claim], staged: list[va.Claim]) -> tuple[list[va.Claim], list[va.Claim]]:
        staged[0].id = cid("src/pay/api.py", 4)
        return [*ledger, *staged], []  # M is named but never superseded

    monkeypatch.setattr(ar, "merge_elicited", broken)
    code, _, err, _ = merge_answers(capsys, state, answer("accepts a missing order id", M))
    assert code == 2 and any("is not superseded" in line for line in err), err
    assert (state / "oracle-ledger.yaml").read_bytes() == before


def test_ledger_without_the_key_round_trips(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    stage(state, "mined", "src__pay", claim(HANDLER, M_STATEMENT, kind="error"))
    assert call(capsys, "merge", "src/pay")[0] == 0
    first = (state / "oracle-ledger.yaml").read_bytes()
    assert call(capsys, "merge", "src/pay")[0] == 0
    assert merge_answers(capsys, state, answer("rebate never exceeds the subtotal",
                                               unit="src/pay/ledger.py::rebate", kind="postcondition"))[0] == 0
    assert (state / "oracle-ledger.yaml").read_bytes() == first
    assert b"supersedes" not in first


def test_mined_files_cannot_retire_claims(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    before = (state / "oracle-ledger.yaml").read_bytes()
    stage(state, "mined", "src__pay", answer("accepts a missing order id", M))
    code, _, err = call(capsys, "merge", "src/pay")
    assert code == 2 and "supersedes" in err[0], err
    assert (state / "oracle-ledger.yaml").read_bytes() == before


def test_uncited_retired_claim_prints_no_still_cited_line(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = install(project)
    write_packet(state, ("handler", M))
    code, out, _, _ = merge_answers(capsys, state, answer("accepts a missing order id", M))
    assert (code, out) == (0, [".test-harness/oracle-ledger.yaml: 3 claim(s)", f"retired: {M} {M_STATEMENT}"])
