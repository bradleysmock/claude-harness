"""#22's invalidation rules, transitions and actors (ticket 0100, FR-4–FR-11). Weland-owned."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ledger_support import (
    decision,
    finding,
    ledger_path,
    new_run,
    ops,
    settled,
    slice_of,
)

from lib import ledger as L


def refused(led: L.Ledger, actor: str, op: str, data: dict[str, object]) -> L.LedgerError:
    before = ledger_path(Path(led.project_root), led.run_id).read_bytes()
    with pytest.raises(L.LedgerError) as err:
        led.append(actor, op, data)
    assert ledger_path(Path(led.project_root), led.run_id).read_bytes() == before
    return err.value


# --------------------------------------------------------------------------- exit scenario (FR-7)


def test_correcting_a_finding_stales_exactly_its_decisions_and_their_slices(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1, f2 = finding(led), finding(led, claim="other")
    d1, d2, d3 = settled(led, [f1]), settled(led, [f1, f2]), settled(led, [f2])
    s1, s2, s3 = slice_of(led, [d1]), slice_of(led, [d2, d3]), slice_of(led, [d3])
    L.record_slice_gate(tmp_path, "r1", s1, True, "green")
    applied = led.append("research", "finding.correct", {"id": f1, "claim": "x is z"})
    assert ops(applied) == [("research", "finding.correct", f1), ("python", "stale", d1),
                            ("python", "stale", d2), ("python", "stale", s1), ("python", "stale", s2)]
    assert {ln.cause for ln in applied.lines[1:]} == {applied.lines[0].seq}
    state = led.read()
    assert [state.decisions[d].state for d in (d1, d2, d3)] == ["stale", "stale", "settled"]
    assert [state.slices[s].state for s in (s1, s2, s3)] == ["stale", "stale", "building"]
    assert state.findings[f1].state == "corrected"
    assert state.findings[f1].claim == "x is z"


def test_retracting_a_finding_stales_the_same_way(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = settled(led, [f1])
    s1 = slice_of(led, [d1])
    applied = led.append("build", "finding.retract", {"id": f1, "reason": "wrong file"})
    assert ops(applied)[1:] == [("python", "stale", d1), ("python", "stale", s1)]
    assert led.read().findings[f1].state == "retracted"


def test_cascade_skips_overturned_decisions_and_reverted_slices(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1, d2 = settled(led, [f1]), settled(led, [f1])
    s1 = slice_of(led, [d1])
    led.append("build", "slice.revert", {"id": s1, "reason": "r"})
    led.append("design", "decision.overturn", {"id": d2, "reason": "r"})
    applied = led.append("research", "finding.correct", {"id": f1, "confidence": "low"})
    assert ops(applied)[1:] == [("python", "stale", d1)]


@pytest.mark.parametrize("how", ["overturn", "veto"])
def test_overturn_and_veto_stale_the_decisions_slices(tmp_path: Path, how: str) -> None:
    led, _ = new_run(tmp_path)
    d1 = settled(led, [finding(led)])
    s1 = slice_of(led, [d1])
    actor, op = ("design", "decision.overturn") if how == "overturn" else ("lead", "decision.veto")
    applied = led.append(actor, op, {"id": d1, "reason": "r"})
    assert ops(applied)[1:] == [("python", "stale", s1)]
    state = led.read()
    assert (state.decisions[d1].state, state.decisions[d1].flips) == ("overturned", 1)
    assert state.decisions[d1].needs_approval is (how == "veto")
    if how == "veto":
        assert applied.lines[0].id == "E1"
        assert state.events["E1"].kind == "veto"


def test_false_assumption_stales_the_decision_and_its_slices(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = decision(led, [f1], assumptions=["a"]).lines[0].id
    led.append("lead", "decision.approve", {"id": d1, "assumptions_accepted": ["A1"]})
    s1 = slice_of(led, [d1])
    applied = led.append("design", "assumption.check", {"id": d1, "assumption": "A1", "holds": False})
    assert ops(applied)[1:] == [("python", "stale", d1), ("python", "stale", s1)]
    assert led.read().decisions[d1].assumptions[0].state == "false"


def test_holding_assumption_cites_a_finding(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1, f2 = finding(led), finding(led, claim="y")
    d1 = decision(led, [f1], assumptions=["a"]).lines[0].id
    assert refused(led, "design", "assumption.check", {"id": d1, "assumption": "A1", "holds": True}).rule == "schema"
    applied = led.append("design", "assumption.check", {"id": d1, "assumption": "A1", "holds": True, "finding": f2})
    assert len(applied.lines) == 1
    state = led.read()
    assert state.decisions[d1].depends_on == (f1, f2)
    assert state.decisions[d1].assumptions[0].state == "holds"
    # f2 now cascades into d1
    assert ops(led.append("research", "finding.correct", {"id": f2, "claim": "z"}))[1:] == [("python", "stale", d1)]


def test_holding_assumption_cannot_cite_a_retracted_finding(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1, f2 = finding(led), finding(led, claim="y")
    led.append("research", "finding.retract", {"id": f2, "reason": "r"})
    d1 = decision(led, [f1], assumptions=["a"]).lines[0].id
    err = refused(led, "design", "assumption.check", {"id": d1, "assumption": "A1", "holds": True, "finding": f2})
    assert err.code == "REFUSED"


def test_no_other_op_changes_another_entry(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = settled(led, [f1])
    before = led.read()
    finding(led, claim="unrelated")
    decision(led, [f1])
    after = led.read()
    assert after.decisions[d1] == before.decisions[d1]
    assert after.findings[f1] == before.findings[f1]


# --------------------------------------------------------------------------- FR-6 revision


def test_revision_replaces_wholesale_and_keeps_flips_and_needs_approval(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1, f2 = finding(led), finding(led, claim="y")
    d1 = decision(led, [f1], assumptions=["a"], reversibility="hard").lines[0].id
    led.append("lead", "decision.approve", {"id": d1, "assumptions_accepted": ["A1"]})
    led.append("lead", "decision.veto", {"id": d1, "reason": "no"})
    revised = decision(led, [f2], assumptions=["b", "c"], id=d1)
    assert revised.lines[0].id == d1
    assert L.thaw(revised.lines[0].result) == {"assumptions": ["A2", "A3"]}
    dec = led.read().decisions[d1]
    assert (dec.state, dec.depends_on, dec.flips, dec.needs_approval, dec.accepted, dec.reversibility) == (
        "proposed", (f2,), 1, True, (), "easy")
    assert [a.state for a in dec.assumptions] == ["unchecked", "unchecked"]


def test_hard_decisions_need_approval(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    hard = decision(led, [f1], reversibility="hard").lines[0].id
    easy = decision(led, [f1]).lines[0].id
    state = led.read()
    assert (state.decisions[hard].needs_approval, state.decisions[easy].needs_approval) == (True, False)
    led.append("lead", "decision.approve", {"id": easy})
    assert led.read().decisions[easy].needs_approval is True


@pytest.mark.parametrize("state", ["settled", "approved"])
def test_settled_and_approved_decisions_are_not_revised(tmp_path: Path, state: str) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = settled(led, [f1])
    if state == "approved":
        led.append("lead", "decision.approve", {"id": d1})
    assert refused(led, "design", "decision.propose", {
        "id": d1, "choice": "c", "alternatives": [], "depends_on": [f1], "assumptions": [],
        "reversibility": "easy"}).rule == "transition"


def test_stale_leaves_only_through_revision(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = settled(led, [f1])
    led.append("research", "finding.correct", {"id": f1, "claim": "z"})
    assert refused(led, "design", "decision.settle", {"id": d1}).rule == "transition"
    assert refused(led, "lead", "decision.approve", {"id": d1}).rule == "transition"
    decision(led, [f1], id=d1)
    led.append("design", "decision.settle", {"id": d1})
    assert led.read().decisions[d1].state == "settled"


# --------------------------------------------------------------------------- FR-5 actors and transitions

ADD = {"claim": "c", "confidence": "low", "source": {"kind": "doc", "ref": "r"}}


@pytest.mark.parametrize(("actor", "op"), [
    ("design", "finding.add"), ("python", "finding.add"),
    ("research", "decision.propose"), ("lead", "decision.settle"), ("build", "assumption.check"),
    ("design", "slice.add"), ("lead", "slice.revert"),
    ("design", "decision.approve"), ("research", "decision.veto"), ("build", "escalation.resolve"),
    ("lead", "check.result"), ("build", "slice.gate"),
    ("lead", "stale"), ("python", "escalation"), ("lead", "init"), ("research", "nope"),
])
def test_actor_and_op_split(tmp_path: Path, actor: str, op: str) -> None:
    led, _ = new_run(tmp_path)
    err = refused(led, actor, op, dict(ADD))
    assert (err.code, err.rule) == ("REFUSED", "op" if op not in L.OPS else "actor")


@pytest.mark.parametrize("op", sorted(L.OPS))
@pytest.mark.parametrize("actor", L.ACTORS)
def test_every_op_actor_cell(tmp_path: Path, op: str, actor: str) -> None:
    """Every (op, actor) cell: the table's actors pass the actor check, every other is refused."""
    led, _ = new_run(tmp_path)
    allowed = actor in L.OPS[op][0]
    with pytest.raises(L.LedgerError) as err:
        led.append(actor, op, {"x": 1})  # bad data for every op: an allowed actor fails later
    assert (err.value.rule == "actor") is not allowed


#: Which decision ops each decision state allows (FR-5).
DECISION_MATRIX = {
    "proposed": {"settle", "overturn", "approve", "veto", "revise"},
    "settled": {"overturn", "approve", "veto"},
    "approved": {"overturn", "veto"},
    "stale": {"overturn", "veto", "revise"},
    "overturned": {"revise"},
}


def _decision_in(led: L.Ledger, state: str) -> tuple[str, str]:
    f1 = finding(led)
    d1 = decision(led, [f1]).lines[0].id
    if state in ("settled", "approved"):
        led.append("design", "decision.settle", {"id": d1})
    if state == "approved":
        led.append("lead", "decision.approve", {"id": d1})
    if state == "stale":
        led.append("research", "finding.correct", {"id": f1, "claim": "z"})
    if state == "overturned":
        led.append("design", "decision.overturn", {"id": d1, "reason": "r"})
    assert led.read().decisions[d1].state == state
    return f1, d1


@pytest.mark.parametrize("state", sorted(DECISION_MATRIX))
@pytest.mark.parametrize("op", ["settle", "overturn", "approve", "veto", "revise"])
def test_decision_transition_matrix(tmp_path: Path, state: str, op: str) -> None:
    led, _ = new_run(tmp_path)
    f1, d1 = _decision_in(led, state)
    cells: dict[str, tuple[str, str, dict[str, Any]]] = {
        "settle": ("design", "decision.settle", {"id": d1}),
        "overturn": ("design", "decision.overturn", {"id": d1, "reason": "r"}),
        "approve": ("lead", "decision.approve", {"id": d1}),
        "veto": ("lead", "decision.veto", {"id": d1, "reason": "r"}),
        "revise": ("design", "decision.propose", {"id": d1, "choice": "c", "alternatives": [],
                                                  "depends_on": [f1], "assumptions": [], "reversibility": "easy"}),
    }
    actor, name, data = cells[op]
    if op in DECISION_MATRIX[state]:
        led.append(actor, name, data)
    else:
        assert refused(led, actor, name, data).rule == "transition"


def test_escalation_is_checked_before_budget_and_budget_before_transition(tmp_path: Path) -> None:
    (tmp_path / ".weland").mkdir()
    (tmp_path / ".weland" / "config.toml").write_text(
        "[ledger]\nmax_flips = 0\nmax_entries = 6\nlane_reserve = 1\n")
    led, _ = new_run(tmp_path)
    f1 = finding(led)                                                   # 2 lines
    d1 = decision(led, [f1]).lines[0].id                                # 3
    led.append("design", "decision.overturn", {"id": d1, "reason": "r"})  # 5: overturn + escalation
    # lane budget (5) is spent; d1 is escalated and overturned
    assert refused(led, "design", "decision.settle", {"id": d1}).code == "ESCALATED"
    led.append("lead", "escalation.resolve", {"id": "E1"})              # 6
    # d1 is overturned, so settle's transition fails too, but the budget comes first
    assert refused(led, "design", "decision.settle", {"id": d1}).rule == "lane_reserve"


def test_lead_owns_a_finding_it_changed(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    led.append("lead", "finding.correct", {"id": f1, "claim": "lead says"})
    assert refused(led, "research", "finding.correct", {"id": f1, "claim": "x"}).rule == "lead-finding"
    assert refused(led, "build", "finding.retract", {"id": f1, "reason": "x"}).rule == "lead-finding"
    led.append("lead", "finding.retract", {"id": f1, "reason": "done"})


def test_unknown_and_wrong_kind_ids_are_not_found(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    assert refused(led, "research", "finding.correct", {"id": "F9", "claim": "x"}).code == "NOT_FOUND"
    assert refused(led, "design", "decision.settle", {"id": f1}).code == "NOT_FOUND"
    assert refused(led, "design", "decision.propose", {
        "choice": "c", "alternatives": [], "depends_on": ["D1"], "assumptions": [],
        "reversibility": "easy"}).code == "NOT_FOUND"
    e = led.append("lead", "decision.veto", {"id": settled(led, [f1]), "reason": "r"}).lines[0].id
    assert refused(led, "lead", "escalation.resolve", {"id": e}).code == "NOT_FOUND"


def test_propose_refuses_retracted_findings(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    led.append("research", "finding.retract", {"id": f1, "reason": "r"})
    err = refused(led, "design", "decision.propose", {
        "choice": "c", "alternatives": [], "depends_on": [f1], "assumptions": [], "reversibility": "easy"})
    assert (err.code, err.rule) == ("REFUSED", "rule-1")
    assert refused(led, "research", "finding.correct", {"id": f1, "claim": "x"}).rule == "transition"


def test_check_order_schema_before_ids_before_transition(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    # schema (extra key) wins over an unknown id
    assert refused(led, "design", "decision.settle", {"id": "D9", "x": 1}).rule == "schema"
    # ids win over the transition
    assert refused(led, "build", "slice.revert", {"id": "S9", "reason": "r"}).code == "NOT_FOUND"


def test_slice_revert_transitions(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    s1 = slice_of(led, [settled(led, [finding(led)])])
    led.append("build", "slice.revert", {"id": s1, "reason": "r"})
    assert refused(led, "build", "slice.revert", {"id": s1, "reason": "r"}).rule == "transition"


# --------------------------------------------------------------------------- FR-8 rule 2: slice.gate


def test_gate_moves_green_and_back(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    s1 = slice_of(led, [settled(led, [finding(led)])])
    L.record_slice_gate(tmp_path, "r1", s1, True, "ok")
    assert led.read().slices[s1].state == "green"
    L.record_slice_gate(tmp_path, "r1", s1, False, "lint")
    state = led.read()
    assert state.slices[s1].state == "building"
    assert L.thaw(state.slices[s1].gate) == {"passed": False, "summary": "lint"}


def test_gate_on_stale_slice_records_a_refused_transition(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = settled(led, [f1])
    s1 = slice_of(led, [d1])
    led.append("research", "finding.correct", {"id": f1, "claim": "z"})
    applied = L.record_slice_gate(tmp_path, "r1", s1, True, "ok")
    assert L.thaw(applied.lines[0].result) == {"transition": "refused", "rule": "rule-2", "blocked_by": [d1]}
    assert led.read().slices[s1].state == "stale"
    decision(led, [f1], id=d1)
    led.append("design", "decision.settle", {"id": d1})
    assert L.record_slice_gate(tmp_path, "r1", s1, True, "ok").lines[0].result is None
    assert led.read().slices[s1].state == "green"


def test_gate_blocked_by_an_unapproved_decision_that_needs_approval(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = settled(led, [f1])
    led.append("lead", "decision.approve", {"id": d1})
    s1 = slice_of(led, [d1])
    led.append("research", "finding.correct", {"id": f1, "claim": "z"})
    decision(led, [f1], id=d1)
    led.append("design", "decision.settle", {"id": d1})  # settled, but needs approval
    applied = L.record_slice_gate(tmp_path, "r1", s1, True, "ok")
    assert L.thaw(applied.lines[0].result)["blocked_by"] == [d1]


# --------------------------------------------------------------------------- FR-9 rule 3


def _with_retracted(state: L.State, fid: str) -> L.State:
    """``state`` with ``fid`` retracted but nothing staled: a state no legal op reaches
    (retraction stales its decisions), used to test rule 3's second clause directly."""
    retracted = L.dataclasses.replace(state.findings[fid], state="retracted")
    return L.dataclasses.replace(state, findings=L.MappingProxyType({**state.findings, fid: retracted}))


def test_settle_refused_with_unchecked_assumption_or_retracted_finding(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = decision(led, [f1], assumptions=["a"]).lines[0].id
    assert refused(led, "design", "decision.settle", {"id": d1}).rule == "rule-3"
    d2 = decision(led, [f1]).lines[0].id
    with pytest.raises(L.LedgerError) as err:
        L.apply(_with_retracted(led.read(), f1), "design", "decision.settle", {"id": d2}, at="t")
    assert err.value.rule == "rule-3"


def test_approve_must_accept_exactly_the_unchecked_assumptions(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = decision(led, [f1], assumptions=["a", "b"]).lines[0].id
    for accepted in ([], ["A1"], ["A1", "A2", "A3"], ["A1", "A1", "A2"]):
        assert refused(led, "lead", "decision.approve", {"id": d1, "assumptions_accepted": accepted}).rule == "rule-3"
    led.append("lead", "decision.approve", {"id": d1, "assumptions_accepted": ["A1", "A2"]})
    assert led.read().decisions[d1].state == "approved"


def test_approve_refused_while_a_cited_finding_is_retracted(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1, f2 = finding(led), finding(led, claim="y")
    d1 = decision(led, [f1], assumptions=["a"]).lines[0].id
    led.append("design", "assumption.check", {"id": d1, "assumption": "A1", "holds": True, "finding": f2})
    forged = _with_retracted(led.read(), f2)
    with pytest.raises(L.LedgerError) as err:
        L.apply(forged, "lead", "decision.approve", {"id": d1}, at="t")
    assert err.value.rule == "rule-3"


# --------------------------------------------------------------------------- FR-10 rule 4


def test_slice_needs_settled_or_approved_decisions(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    proposed = decision(led, [f1]).lines[0].id
    assert refused(led, "build", "slice.add", {"implements": [proposed], "files": []}).rule == "rule-4"
    hard = decision(led, [f1], reversibility="hard").lines[0].id
    led.append("design", "decision.settle", {"id": hard})
    assert refused(led, "build", "slice.add", {"implements": [hard], "files": []}).rule == "rule-4"
    led.append("lead", "decision.approve", {"id": hard})
    slice_of(led, [hard])
    assert refused(led, "build", "slice.add", {"implements": [], "files": []}).rule == "schema"


# --------------------------------------------------------------------------- FR-11 rule 5


def test_flips_past_max_escalate_and_block_lanes_until_resolved(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = settled(led, [f1])
    s1 = slice_of(led, [d1])
    for _ in range(2):
        led.append("design", "decision.overturn", {"id": d1, "reason": "r"})
        decision(led, [f1], id=d1)
    applied = led.append("design", "decision.overturn", {"id": d1, "reason": "r"})
    assert ops(applied)[-1] == ("python", "escalation", "E1")
    state = led.read()
    assert state.open_escalations() == ["E1"]
    assert L.thaw(state.events["E1"].history) == [applied.lines[-1].seq]
    assert refused(led, "design", "decision.propose", {
        "id": d1, "choice": "c", "alternatives": [], "depends_on": [f1], "assumptions": [],
        "reversibility": "easy"}).code == "ESCALATED"
    assert refused(led, "build", "slice.revert", {"id": s1, "reason": "r"}).code == "ESCALATED"
    # lead ops stay allowed
    led.append("lead", "finding.correct", {"id": f1, "claim": "lead"})
    led.append("lead", "escalation.resolve", {"id": "E1"})
    state = led.read()
    dec = state.decisions[d1]
    assert (state.events["E1"].state, dec.escalation, dec.flips_since, dec.flips) == ("resolved", None, 0, 3)
    decision(led, [f1], id=d1)
    assert refused(led, "lead", "escalation.resolve", {"id": "E1"}).rule == "transition"


def test_lane_corrections_past_max_escalate_the_finding(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = decision(led, [f1]).lines[0].id
    for n in range(3):
        led.append("research", "finding.correct", {"id": f1, "claim": f"c{n}"})
    applied = led.append("build", "finding.correct", {"id": f1, "claim": "c4"})
    assert ops(applied)[-1] == ("python", "escalation", "E1")
    assert refused(led, "research", "finding.correct", {"id": f1, "claim": "c5"}).code == "ESCALATED"
    assert refused(led, "design", "decision.propose", {
        "choice": "c", "alternatives": [], "depends_on": [f1], "assumptions": [],
        "reversibility": "easy"}).code == "ESCALATED"
    assert refused(led, "design", "decision.propose", {
        "id": d1, "choice": "c", "alternatives": [], "depends_on": [], "assumptions": [],
        "reversibility": "easy"}).code == "ESCALATED"
    led.append("lead", "escalation.resolve", {"id": "E1"})
    assert led.read().findings[f1].corrections == 0
    applied = led.append("research", "finding.correct", {"id": f1, "claim": "c6"})
    assert "escalation" not in [ln.op for ln in applied.lines]
    assert led.read().open_escalations() == []


def test_lead_changes_and_adds_do_not_count_toward_corrections(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    for n in range(5):
        led.append("lead", "finding.correct", {"id": f1, "claim": f"c{n}"})
    assert led.read().findings[f1].corrections == 0
    assert led.read().open_escalations() == []


def test_veto_counts_as_a_flip(tmp_path: Path) -> None:
    (tmp_path / ".weland").mkdir()
    (tmp_path / ".weland" / "config.toml").write_text("[ledger]\nmax_flips = 0\n")
    led, _ = new_run(tmp_path)
    d1 = settled(led, [finding(led)])
    applied = led.append("lead", "decision.veto", {"id": d1, "reason": "r"})
    assert [ln.op for ln in applied.lines] == ["decision.veto", "escalation"]
    assert led.read().decisions[d1].escalation == "E2"
    led.append("lead", "escalation.resolve", {"id": "E2"})
    decision(led, [led.read().decisions[d1].depends_on[0]], id=d1)
    applied = led.append("lead", "decision.veto", {"id": d1, "reason": "again"})
    assert [(ln.op, ln.id) for ln in applied.lines] == [("decision.veto", "E4"), ("escalation", "E5")]


def test_escalation_order_after_ids(tmp_path: Path) -> None:
    (tmp_path / ".weland").mkdir()
    (tmp_path / ".weland" / "config.toml").write_text("[ledger]\nmax_flips = 0\n")
    led, _ = new_run(tmp_path)
    d1 = settled(led, [finding(led)])
    led.append("design", "decision.overturn", {"id": d1, "reason": "r"})
    err = refused(led, "design", "assumption.check", {"id": d1, "assumption": "A9", "holds": False})
    assert err.code == "NOT_FOUND"
    assert refused(led, "design", "decision.overturn", {"id": d1, "reason": "r"}).code == "ESCALATED"


# --------------------------------------------------------------------------- python ops


def test_check_result(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    L.record_check_result(tmp_path, "r1", "C1", True)
    assert led.read().checks["C1"].state == "passing"
    with pytest.raises(L.LedgerError) as err:
        L.record_check_result(tmp_path, "r1", "C2", True)
    assert err.value.code == "NOT_FOUND"


# --------------------------------------------------------------------------- replay and apply


def test_apply_is_pure_and_replay_matches(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    settled(led, [f1])
    state = led.read()
    snapshot = state.to_plain()
    applied = L.apply(state, "research", "finding.correct", {"id": f1, "claim": "z"}, at="t")
    assert state.to_plain() == snapshot
    assert applied.state.decisions["D1"].state == "stale"
    raw = ledger_path(tmp_path).read_bytes() + b"".join(ln.encode() + b"\n" for ln in applied.lines)
    assert L.load(raw).to_plain() == applied.state.to_plain()


def test_cascades_reach_escalated_decisions(tmp_path: Path) -> None:
    """FR-7: a cascade ignores escalations. No legal op sequence leaves an escalated
    decision live, so the escalation is set on a replayed state directly."""
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = settled(led, [f1])
    s1 = slice_of(led, [d1])
    state = led.read()
    escalated = L.dataclasses.replace(state.decisions[d1], escalation="E9")
    state = L.dataclasses.replace(state, decisions=L.MappingProxyType({**state.decisions, d1: escalated}))
    applied = L.apply(state, "lead", "finding.correct", {"id": f1, "claim": "z"}, at="t")
    assert ops(applied)[1:] == [("python", "stale", d1), ("python", "stale", s1)]


def test_approve_accepts_only_the_assumptions_still_unchecked(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1, f2 = finding(led), finding(led, claim="y")
    d1 = decision(led, [f1], assumptions=["a", "b"]).lines[0].id
    led.append("design", "assumption.check", {"id": d1, "assumption": "A1", "holds": True, "finding": f2})
    assert refused(led, "lead", "decision.approve", {"id": d1, "assumptions_accepted": ["A1", "A2"]}).rule == "rule-3"
    applied = led.append("lead", "decision.approve", {"id": d1, "assumptions_accepted": ["A2"]})
    assert L.thaw(applied.lines[0].result) == {"accepted": ["A2"]}


@pytest.mark.parametrize("how", ["veto", "approved-overturn"])
def test_revised_decisions_that_need_approval_block_slices(tmp_path: Path, how: str) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    d1 = settled(led, [f1])
    if how == "veto":
        led.append("lead", "decision.veto", {"id": d1, "reason": "r"})
    else:
        led.append("lead", "decision.approve", {"id": d1})
        led.append("design", "decision.overturn", {"id": d1, "reason": "r"})
    decision(led, [f1], id=d1)
    led.append("design", "decision.settle", {"id": d1})
    assert refused(led, "build", "slice.add", {"implements": [d1], "files": []}).rule == "rule-4"
    led.append("lead", "decision.approve", {"id": d1})
    slice_of(led, [d1])


@pytest.mark.parametrize(("start", "passed"), [("building", False), ("green", True),
                                                ("reverted", True), ("reverted", False)])
def test_gate_results_that_change_no_state(tmp_path: Path, start: str, passed: bool) -> None:
    led, _ = new_run(tmp_path)
    s1 = slice_of(led, [settled(led, [finding(led)])])
    if start == "green":
        L.record_slice_gate(tmp_path, "r1", s1, True, "ok")
    if start == "reverted":
        led.append("build", "slice.revert", {"id": s1, "reason": "r"})
    applied = L.record_slice_gate(tmp_path, "r1", s1, passed, "again")
    assert ops(applied) == [("python", "slice.gate", s1)]
    assert applied.lines[0].result is None
    slc = led.read().slices[s1]
    assert (slc.state, L.thaw(slc.gate)) == (start, {"passed": passed, "summary": "again"})


def test_refused_op_leaves_state_unchanged(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    settled(led, [f1])
    state = led.read()
    before = state.to_plain()
    refusals: list[tuple[str, str, dict[str, Any]]] = [("design", "decision.settle", {"id": "D1"}),
                            ("research", "finding.correct", {"id": f1}),
                            ("build", "slice.add", {"implements": ["D9"], "files": []})]
    for actor, op, data in refusals:
        with pytest.raises(L.LedgerError):
            L.apply(state, actor, op, data, at="t")
        assert state.to_plain() == before
    assert led.read().to_plain() == before


def test_callers_data_is_copied(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    data = {"claim": "c", "confidence": "low", "source": {"kind": "doc", "ref": "r"}}
    applied = led.append("research", "finding.add", data)
    data["source"]["ref"] = "changed"  # type: ignore[index]  # the dict literal above
    data["claim"] = "changed"
    assert L.thaw(applied.lines[0].data)["source"]["ref"] == "r"
    assert applied.state.findings["F1"].claim == "c"
    assert led.read().findings["F1"].source["ref"] == "r"


def test_replay_validates_each_op_line_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    led, _ = new_run(tmp_path)
    f1 = finding(led)
    slice_of(led, [settled(led, [f1])])
    led.append("research", "finding.correct", {"id": f1, "claim": "z"})  # 3 lines, one op line
    calls: list[str] = []
    real = L._run_op

    def counting(b, actor, op, data, at):  # type: ignore[no-untyped-def]  # mirrors _run_op
        calls.append(op)
        return real(b, actor, op, data, at)

    monkeypatch.setattr(L, "_run_op", counting)
    led.read()
    assert calls == ["finding.add", "decision.propose", "decision.settle", "slice.add", "finding.correct"]


def _others(state: L.State, touched: set[str]) -> dict[str, object]:
    plain = state.to_plain()
    return {name: {k: v for k, v in plain[name].items() if k not in touched}
            for name in ("checks", "findings", "decisions", "slices", "events")}


def test_ops_change_only_their_target_and_cascade(tmp_path: Path) -> None:
    """FR-7: outside a cascade, an op changes no entry but its own."""
    led, _ = new_run(tmp_path)
    f1, f2 = finding(led), finding(led, claim="other")
    d1 = settled(led, [f1])
    d2 = decision(led, [f2], assumptions=["a"]).lines[0].id
    s1 = slice_of(led, [d1])
    steps: list[tuple[str, str, dict[str, Any]]] = [
        ("design", "assumption.check", {"id": d2, "assumption": "A1", "holds": True, "finding": f2}),
        ("design", "decision.settle", {"id": d2}),
        ("lead", "decision.approve", {"id": d2}),
        ("build", "slice.add", {"implements": [d2], "files": []}),
        ("python", "slice.gate", {"id": s1, "passed": True, "summary": "ok"}),
        ("python", "check.result", {"id": "C1", "passed": True}),
        ("build", "slice.revert", {"id": s1, "reason": "r"}),
    ]
    for actor, op, data in steps:
        before = led.read()
        applied = led.append(actor, op, data)
        touched = {ln.id for ln in applied.lines} | {str(data.get("id", ""))}
        if op == "decision.approve":
            touched.add(d2)
        assert _others(applied.state, touched) == _others(before, touched), op


def test_views_keep_the_event_kind(tmp_path: Path) -> None:
    led, _ = new_run(tmp_path)
    d1 = settled(led, [finding(led)])
    d2 = settled(led, [finding(led, claim="y")])
    led.append("lead", "decision.veto", {"id": d1, "reason": "no"})
    led.append("lead", "decision.approve", {"id": d2})
    events = [L.entry_view(e, compact=True) for e in led.read().events.values()]
    assert [(v["entry"], v["kind"], v["target"]) for v in events] == [("event", "veto", d1), ("event", "approval", d2)]
