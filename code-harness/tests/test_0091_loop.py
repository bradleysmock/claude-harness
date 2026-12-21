"""Ticket 0091: pinning, replay, ids, refusals, and persistence on real git
repositories (FR-2, FR-4..7, FR-9, FR-11..16, NFR-1, NFR-2)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from review_support import blocker, clean_round, report

from lib import review_loop, settings, ticket
from lib.review_loop import Loop, RecordRejected, ReviewError, ReviewNotReady

#: Delivery needs a gate stamp (ticket 0099); these tests are about review.
pytestmark = pytest.mark.usefixtures("gated")

SLUG = "0001-alpha"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _commit(tree: Path, files: dict[str, str], message: str = "change") -> str:
    for name, text in files.items():
        target = tree / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    _git(tree, "add", "-A")
    _git(tree, "commit", "-qm", message)
    return _git(tree, "rev-parse", "HEAD")


def _docs(slug: str) -> dict[str, str]:
    base = f".tickets/{slug}"
    status = f"status: review-ready\nticket: {slug[:4]}\ntitle: T\nbranch: ticket/{slug}\n"
    return {
        f"{base}/status.md": status,
        f"{base}/problem.md": "problem\n",
        f"{base}/requirements.md": "requirements\n",
        f"{base}/solution.md": "solution\n",
    }


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "d@x.c")
    _git(root, "config", "user.name", "d")
    lines = "".join(f"line {n}\n" for n in range(1, 41))
    _commit(root, {"base.py": lines, ".gitignore": ".worktrees/\n.harness/\n"}, "init")
    return root


@pytest.fixture
def tree(repo: Path) -> Path:
    """The ticket worktree, holding the design and one code commit."""
    path = repo / ".worktrees" / SLUG
    _git(repo, "worktree", "add", "-q", "-b", f"ticket/{SLUG}", str(path))
    _commit(path, _docs(SLUG), "design")
    _commit(path, {"a.py": "A = 1\n"}, "feat")
    return path


def _loop(repo: Path, loop: str = "code", **kwargs) -> Loop:
    return Loop(repo, SLUG, loop, **kwargs)


def _peek(repo: Path, loop: str = "code") -> dict:
    return _loop(repo, loop).next(peek=True)


def _review(repo: Path, *reports: str, loop: str = "code", panels=("Core",)) -> dict:
    step = _loop(repo, loop).next(list(panels))
    assert step["action"] == "review", step
    return _loop(repo, loop).record(step["token"], list(reports))


# ── pinning and parsing ────────────────────────────────────────────────────

def test_clean_round_is_ready_and_committed(repo: Path, tree: Path) -> None:
    _review(repo, report())
    assert _peek(repo)["action"] == "ready"
    assert _git(tree, "status", "--porcelain") == ""
    assert "review-record.json" in _git(tree, "ls-files", ".tickets")


@pytest.mark.parametrize("name", ["a.py", f".tickets/{SLUG}/solution.md"])
def test_edit_between_next_and_record_fails(repo: Path, tree: Path, name: str) -> None:
    token = _loop(repo).next(["Core"])["token"]
    _commit(tree, {name: "changed\n"})
    with pytest.raises(RecordRejected, match="changed"):
        _loop(repo).record(token, [report()])
    assert _peek(repo)["action"] == "review"


def test_token_is_single_use_and_pins_panels(repo: Path, tree: Path) -> None:
    token = _loop(repo).next(["Core", "Python"])["token"]
    with pytest.raises(RecordRejected, match="reports cover"):
        _loop(repo).record(token, [report()])
    _loop(repo).record(token, [report(), report(panels="Python")])
    with pytest.raises(RecordRejected, match="token"):
        _loop(repo).record(token, [report(), report(panels="Python")])


def test_second_rejection_escalates_and_keeps_the_reports(repo: Path, tree: Path) -> None:
    token = _loop(repo).next(["Core"])["token"]
    for _ in range(2):
        with pytest.raises(RecordRejected):
            _loop(repo).record(token, ["not a report"])
    step = _peek(repo)
    assert (step["action"], step["cause"]) == ("escalate", "rejected")
    assert len(list((repo / ".harness" / "review").glob("*/reason.txt"))) == 2
    with pytest.raises(ReviewError, match="recurrence or a cap"):
        _loop(repo).grant("auto")
    _loop(repo).grant("lead")
    assert _peek(repo)["action"] == "review"


@pytest.mark.parametrize("dirty", ["a.py", "new.py", f".tickets/{SLUG}/solution.md"])
def test_dirty_tree_yields_commit_first(repo: Path, tree: Path, dirty: str) -> None:
    (tree / dirty).write_text("dirty\n", encoding="utf-8")
    assert _loop(repo).next(["Core"])["action"] == "commit-first"
    assert not (tree / ".tickets" / SLUG / "review-record.json").exists()


# ── ids and marks ──────────────────────────────────────────────────────────

def test_still_present_with_zero_count_is_not_ready(repo: Path, tree: Path) -> None:
    assert _review(repo, report(blocker(), blocker=1))["new"] == ["F1"]
    assert _loop(repo).next(["Core"])["action"] == "repair"
    _commit(tree, {"a.py": "A = 2\n"})
    step = _loop(repo).next(["Core"])
    assert "### F1" in step["brief"] and "broken" in step["brief"]
    summary = _loop(repo).record(step["token"], [report("Still: F1")])
    assert summary["blocking"] and summary["persisted"] == ["F1"]
    assert _peek(repo)["action"] == "repair"


@pytest.mark.parametrize("text", [report(), report("Resolved: F1", "Still: F9")])
def test_missing_or_unknown_mark_records_nothing(repo: Path, tree: Path, text: str) -> None:
    _review(repo, report(blocker(), blocker=1))
    _commit(tree, {"a.py": "A = 2\n"})
    with pytest.raises(RecordRejected, match="F1|F9"):
        _review(repo, text)
    assert _peek(repo)["open"] == ["F1"]


def test_owner_panel_marks_and_still_wins(repo: Path, tree: Path) -> None:
    panels = ("Core", "Python")
    python = "**MAJOR** · Python / Idioms\nbad"
    _review(repo, report(), report(python, panels="Python", major=1), panels=panels)
    _commit(tree, {"a.py": "A = 2\n"})
    with pytest.raises(RecordRejected, match="Python report"):
        _review(repo, report("Resolved: F1"), report(panels="Python"), panels=panels)
    summary = _review(
        repo, report("Still: F1"), report("Resolved: F1", panels="Python"), panels=panels
    )
    assert summary["persisted"] == ["F1"]
    _commit(tree, {"a.py": "A = 3\n"})
    # The panel was dropped: Core's report has to mark it.
    assert _review(repo, report("Resolved: F1"))["fixed"] == ["F1"]


def test_returned_finding_escalates(repo: Path, tree: Path) -> None:
    _review(repo, report(blocker(), blocker=1))
    _commit(tree, {"a.py": "A = 2\n"})
    _review(repo, report("Resolved: F1"))
    _commit(tree, {"a.py": "A = 3\n"})
    _review(repo, report(blocker("again", "Recurs: F1"), blocker=1))
    step = _peek(repo)
    assert (step["action"], step["cause"]) == ("escalate", "recurrence")
    _loop(repo).grant("auto")
    assert _peek(repo)["action"] == "repair"
    with pytest.raises(ReviewError, match="already used"):
        _loop(repo).grant("auto")


def test_accept_retires_ids_and_refuses_a_stale_id(repo: Path, tree: Path) -> None:
    _review(repo, report(blocker(), blocker=1))
    content = _peek(repo)["content"]
    with pytest.raises(ReviewError, match="stale"):
        _loop(repo).accept("0" * 64)
    _loop(repo).accept(content)
    assert _peek(repo) == {"action": "ready", "cause": "", "content": content, "open": []}
    _commit(tree, {"a.py": "A = 2\n"})
    assert _review(repo, report())["blocking"] is False


def test_design_loop_takes_no_automatic_grant(repo: Path, tree: Path) -> None:
    with pytest.raises(ReviewError, match="design"):
        _loop(repo, "design").grant("auto")


def test_second_polish_is_refused(repo: Path, tree: Path) -> None:
    _loop(repo).polish()
    with pytest.raises(ReviewError, match="once"):
        _loop(repo).polish()


# ── scope and replay ───────────────────────────────────────────────────────

def test_scope_is_since_the_last_review_unless_a_document_changed(repo: Path, tree: Path) -> None:
    first = _loop(repo).next(["Core"])
    assert first["scope"]["mode"] == "full"
    _loop(repo).record(first["token"], [report()])
    _commit(tree, {"a.py": "A = 2\n"})
    since = _loop(repo).next(["Core"])
    assert since["scope"]["mode"] == "since"
    assert since["brief"].startswith("Mode: incremental") and "+A = 2" in since["brief"]
    _commit(tree, {f".tickets/{SLUG}/solution.md": "other\n"})
    full = _loop(repo).next(["Core"])
    assert full["scope"]["mode"] == "full" and "Mode: incremental" not in full["brief"]


def test_rewritten_history_gets_a_full_scope(repo: Path, tree: Path) -> None:
    _review(repo, report())
    (tree / "a.py").write_text("A = 9\n", encoding="utf-8")
    _git(tree, "add", "a.py")
    reviewed = _git(tree, "log", "--format=%H", "--grep=feat")
    _git(tree, "commit", "-qm", "tmp")
    _git(tree, "reset", "-q", "--soft", f"{reviewed}~1")
    _git(tree, "commit", "-qm", "rewritten")
    assert _loop(repo).next(["Core"])["scope"]["mode"] == "full"


def _edit_line(path: Path, number: int, text: str) -> None:
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    lines[number - 1] = text + "\n"
    path.write_text("".join(lines), encoding="utf-8")


def _reviewed_edit(repo: Path, tree: Path) -> None:
    for number in (30, 35):
        _edit_line(tree / "base.py", number, f"edited {number}")
        _git(tree, "commit", "-qam", f"edit {number}")
    _review(repo, report())


def test_multi_commit_clean_rebase_stays_ready(repo: Path, tree: Path) -> None:
    _reviewed_edit(repo, tree)
    _edit_line(repo / "base.py", 2, "sibling")
    _git(repo, "commit", "-qam", "sibling delivered")
    _git(tree, "rebase", "-q", "main")
    assert _peek(repo)["action"] == "ready"


def test_merge_of_the_base_stays_ready(repo: Path, tree: Path) -> None:
    _reviewed_edit(repo, tree)
    _commit(repo, {"other.py": "x\n"})
    _git(tree, "merge", "-q", "--no-edit", "main")
    assert _peek(repo)["action"] == "ready"


def test_moved_block_conflict_and_missing_object_are_stale(repo: Path, tree: Path) -> None:
    _reviewed_edit(repo, tree)
    text = (tree / "base.py").read_text(encoding="utf-8")
    (tree / "base.py").write_text(
        text.replace("edited 30\n", "").replace("line 5\n", "line 5\nedited 30\n"), encoding="utf-8"
    )
    _git(tree, "commit", "-qam", "moved")
    assert _peek(repo)["action"] == "review"
    _git(tree, "reset", "-q", "--hard", "HEAD~1")
    assert _peek(repo)["action"] == "ready"
    _edit_line(repo / "base.py", 30, "conflicting")
    _git(repo, "commit", "-qam", "conflict")
    _git(tree, "merge", "-q", "-X", "ours", "--no-edit", "main")
    assert _peek(repo)["action"] == "review"

    record = tree / ".tickets" / SLUG / "review-record.json"
    data = json.loads(record.read_text(encoding="utf-8"))
    for event in data["loops"]["code"]["events"]:
        event["snapshot"]["commit"] = "1" * 40
    record.write_text(json.dumps(data), encoding="utf-8")
    assert _peek(repo)["action"] == "review"


# ── fail closed ────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "text",
    ["not json", '{"version": 2, "loops": {}}',
     '{"version": 1, "loops": {"code": {"events": [{"type": "x"}], "pending": null}}}'],
)
def test_unknown_record_raises(repo: Path, tree: Path, text: str) -> None:
    _commit(tree, {f".tickets/{SLUG}/review-record.json": text})
    with pytest.raises(ReviewError):
        _peek(repo)


@pytest.mark.parametrize(
    "toml", ["max_rounds = 1", "max_rounds = true", 'max_rounds = "6"', "rounds = 3"]
)
def test_invalid_setting_raises(tmp_path: Path, toml: str) -> None:
    (tmp_path / ".harness.toml").write_text(f"[review]\n{toml}\n", encoding="utf-8")
    with pytest.raises(settings.SettingsError):
        settings.load_review_max_rounds(tmp_path)


def test_setting_defaults_to_six(tmp_path: Path) -> None:
    assert settings.load_review_max_rounds(tmp_path) == 6


def test_failed_git_command_exits_non_zero(repo: Path, tree: Path, monkeypatch) -> None:
    monkeypatch.chdir(repo)
    (repo / ".tickets").mkdir()
    assert review_loop.main(["next", SLUG, "--loop", "code", "--panels", "Core"]) == 0
    _git(tree, "checkout", "-q", "--detach")
    _git(repo, "branch", "-qM", f"ticket/{SLUG}", "gone")
    assert review_loop.main(["next", SLUG, "--loop", "code", "--panels", "Core"]) == 1


# ── enforcement ────────────────────────────────────────────────────────────

def _deliver(repo: Path) -> None:
    ticket.deliver_squash(repo, f"ticket/{SLUG}", SLUG, "Alpha")


def test_delivery_without_a_record_stages_nothing_until_accepted(repo: Path, tree: Path) -> None:
    head = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(ReviewNotReady, match="no code review"):
        _deliver(repo)
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "diff", "--cached", "--name-only") == ""
    _loop(repo).accept(_peek(repo)["content"])
    _deliver(repo)
    assert f".tickets/completed/{SLUG}/review-record.json" in _git(repo, "ls-files")


def test_delivery_of_an_unreviewed_tip_is_refused(repo: Path, tree: Path) -> None:
    _review(repo, report())
    _commit(tree, {"a.py": "A = 2\n"})
    with pytest.raises(ReviewNotReady):
        _deliver(repo)
    assert _git(repo, "diff", "--cached", "--name-only") == ""


def test_unpersisted_record_is_refused(repo: Path, tree: Path) -> None:
    _review(repo, report())
    record = tree / ".tickets" / SLUG / "review-record.json"
    record.write_text(record.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ReviewNotReady, match="persisted"):
        review_loop.require_ready(repo, "code", SLUG)


def test_approve_is_refused_until_the_design_is_reviewed(repo: Path, tree: Path, monkeypatch) -> None:
    (repo / ".tickets").mkdir()
    monkeypatch.chdir(repo)
    assert ticket._main(["approve", SLUG]) == 1
    _review(repo, report(), loop="design")
    assert ticket._main(["approve", SLUG]) == 0
    # Code commits do not make the design stale; a design edit does.
    _commit(tree, {"a.py": "A = 2\n"})
    review_loop.require_ready(repo, "design", SLUG)
    _commit(tree, {f".tickets/{SLUG}/problem.md": "new\n"})
    assert ticket._main(["approve", SLUG]) == 1


def test_reopen_drops_the_records(repo: Path, tree: Path) -> None:
    _review(repo, report())
    _deliver(repo)
    from lib import storage

    storage.get_backend(repo).reopen(repo, SLUG, "status: claimed\n", delivered=True, push=False)
    assert not (repo / ".worktrees" / SLUG / ".tickets" / SLUG / "review-record.json").exists()


# ── batch ──────────────────────────────────────────────────────────────────

MEMBERS = ["0001-alpha", "0002-beta"]
BATCH = "batch/0001-alpha"


@pytest.fixture
def batch(repo: Path) -> tuple[Path, list[dict]]:
    path = repo / ".worktrees" / "batch-0001-alpha"
    _git(repo, "worktree", "add", "-q", "-b", BATCH, str(path))
    members = []
    for slug in MEMBERS:
        head = _commit(path, {**_docs(slug), f"{slug}.py": "V = 1\n"}, f"feat: {slug}")
        members.append({"slug": slug, "title": slug, "head": head})
    return path, members


def _batch_review(repo: Path, text: str, members=MEMBERS) -> None:
    target = Loop(repo, MEMBERS[0], "batch", members=members)
    step = target.next(["Core"])
    target.record(step["token"], [text])


def test_non_lead_member_design_edit_changes_batch_content(repo: Path, batch) -> None:
    path, _ = batch
    _batch_review(repo, report())
    review_loop.require_ready(repo, "batch", MEMBERS[0], members=MEMBERS)
    _commit(path, {".tickets/0002-beta/solution.md": "other\n"})
    with pytest.raises(ReviewNotReady):
        review_loop.require_ready(repo, "batch", MEMBERS[0], members=MEMBERS)


def test_batch_with_repairs_delivers_and_archives_the_record(repo: Path, batch) -> None:
    path, members = batch
    _batch_review(repo, report(blocker(), blocker=1))
    members[-1]["head"] = _commit(path, {"0001-alpha.py": "V = 2\n"}, "fix")
    _batch_review(repo, report("Resolved: F1"))
    ticket.deliver_squash_batch(repo, BATCH, members)
    files = _git(repo, "ls-files")
    assert ".tickets/completed/0001-alpha/review-batch.json" in files
    first = _git(repo, "show", "--name-only", "--format=", "HEAD~1")
    assert "0002-beta" not in first and "review-batch.json" in first
    assert (repo / "0001-alpha.py").read_text(encoding="utf-8") == "V = 2\n"


@pytest.mark.parametrize("fault", ["stale", "chain", "members", "missing"])
def test_bad_batch_is_refused_with_nothing_staged(repo: Path, batch, fault: str) -> None:
    path, members = batch
    if fault == "stale":
        _commit(path, {"late.py": "x\n"}, "late")
    if fault != "missing":
        _batch_review(repo, report())
    if fault == "chain":
        members[0]["head"], members[1]["head"] = members[1]["head"], members[0]["head"]
    if fault == "members":
        members = members[:1]
    head = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError):
        ticket.deliver_squash_batch(repo, BATCH, members)
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "diff", "--cached", "--name-only") == ""


def test_clean_round_helper_is_idempotent(repo: Path, tree: Path) -> None:
    clean_round(repo, SLUG)
    clean_round(repo, SLUG)
    review_loop.require_ready(repo, "code", SLUG)


def test_a_binary_attachment_does_not_block_review(repo: Path, tree: Path) -> None:
    (tree / ".tickets" / SLUG / "shot.png").write_bytes(b"\x89PNG\xff\xfe")
    _commit(tree, {}, "attach")
    clean_round(repo, SLUG)
    review_loop.require_ready(repo, "code", SLUG)


# ── nested project, through the CLI ────────────────────────────────────────

def test_nested_project_cli_review_and_batch_delivery(tmp_path: Path) -> None:
    top = tmp_path / "mono"
    app = top / "app"
    app.mkdir(parents=True)
    _git(top, "init", "-q", "-b", "main")
    _git(top, "config", "user.email", "d@x.c")
    _git(top, "config", "user.name", "d")
    _commit(top, {"app/base.py": "x\n", "app/.tickets/.keep": "", ".gitignore": ".worktrees/\n.harness/\n"}, "init")
    path = app / ".worktrees" / "batch-0001-alpha"
    _git(top, "worktree", "add", "-q", "-b", BATCH, str(path))
    members = []
    for slug in MEMBERS:
        files = {f"app/{name}": text for name, text in _docs(slug).items()}
        head = _commit(path, {**files, f"app/{slug}.py": "V = 1\n"}, f"feat: {slug}")
        members.append({"slug": slug, "title": slug, "head": head})

    def cli(*args: str) -> subprocess.CompletedProcess[str]:
        script = Path(review_loop.__file__)
        return subprocess.run(
            [sys.executable, str(script), *args], cwd=path / "app",
            capture_output=True, text=True, check=False,
        )

    started = cli("next", MEMBERS[0], "--loop", "batch", "--panels", "Core",
                  "--members", ",".join(MEMBERS))
    assert started.returncode == 0, started.stderr
    step = json.loads(started.stdout)
    assert step["action"] == "review"
    file = tmp_path / "report.md"
    file.write_text("not a report", encoding="utf-8")
    rejected = cli("record", MEMBERS[0], "--loop", "batch", step["token"], str(file))
    assert rejected.returncode == review_loop.EXIT_REJECTED
    file.write_text(report(), encoding="utf-8")
    assert cli("record", MEMBERS[0], "--loop", "batch", step["token"], str(file)).returncode == 0

    ticket.deliver_squash_batch(app, BATCH, members)
    tracked = _git(top, "ls-files")
    assert "app/.tickets/completed/0001-alpha/review-batch.json" in tracked
    assert "app/0002-beta.py" in tracked


@pytest.mark.parametrize("had_findings", [False, True], ids=["new-file", "existing-file"])
def test_batch_delivers_after_the_flows_own_ticket_commits(repo: Path, batch, had_findings: bool) -> None:
    """The batch flow appends a critique pointer to every member's
    `critic-findings.md`, in the last member's range."""
    path, members = batch
    pointer = "## Critique pointers\n- report\n"
    if had_findings:
        _commit(path, {f".tickets/{slug}/critic-findings.md": "## Round 1\n" for slug in MEMBERS}, "x")
        members[-1]["head"] = _git(path, "rev-parse", "HEAD")
    _batch_review(repo, report())
    members[-1]["head"] = _commit(
        path, {f".tickets/{slug}/critic-findings.md": pointer for slug in MEMBERS}, "pointers"
    )
    ticket.deliver_squash_batch(repo, BATCH, members)
    for slug in MEMBERS:
        archived = repo / ".tickets" / "completed" / slug / "critic-findings.md"
        assert "Critique pointers" in archived.read_text(encoding="utf-8")
    assert not (repo / ".tickets" / MEMBERS[0]).exists()


def test_a_changed_member_list_can_be_recorded(repo: Path, batch) -> None:
    _batch_review(repo, report())
    _batch_review(repo, report(), members=MEMBERS[:1])
    review_loop.require_ready(repo, "batch", MEMBERS[0], members=MEMBERS[:1])
    with pytest.raises(ReviewNotReady, match="members"):
        review_loop.require_ready(repo, "batch", MEMBERS[0], members=MEMBERS)


def test_each_open_finding_names_who_marks_it(repo: Path, tree: Path) -> None:
    python = "**MAJOR** · Python / Idioms\nbad"
    _review(repo, report(), report(python, panels="Python", major=1), panels=("Core", "Python"))
    _commit(tree, {"a.py": "A = 2\n"})
    assert "To be marked by: Python" in _loop(repo).next(["Core", "Python"])["brief"]
    assert "To be marked by: Core" in _loop(repo).next(["Core"])["brief"]


def test_fresh_clone_reviews_the_full_change(repo: Path, tree: Path, tmp_path: Path) -> None:
    _review(repo, report())
    _commit(tree, {"a.py": "A = 2\n"})
    other = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(repo), str(other)], check=True)
    _git(other, "config", "user.email", "d@x.c")
    _git(other, "config", "user.name", "d")
    _git(other, "branch", f"ticket/{SLUG}", f"origin/ticket/{SLUG}")
    _git(other, "worktree", "add", "-q", str(other / ".worktrees" / SLUG), f"ticket/{SLUG}")
    step = Loop(other, SLUG, "code").next(["Core"])
    assert step["action"] == "review" and step["scope"]["mode"] == "since"


def test_rebased_sibling_still_delivers(repo: Path, tree: Path) -> None:
    _review(repo, report())
    _commit(repo, {"sibling.py": "S = 1\n"})
    _git(tree, "rebase", "-q", "main")
    _deliver(repo)
    assert "sibling.py" in _git(repo, "ls-files") and "a.py" in _git(repo, "ls-files")


def test_the_brief_names_resolved_findings_so_a_return_can_be_reported(repo: Path, tree: Path) -> None:
    _review(repo, report(blocker(), blocker=1))
    _commit(tree, {"a.py": "A = 2\n"})
    _review(repo, report("Resolved: F1"))
    _commit(tree, {"a.py": "A = 3\n"})
    brief = _loop(repo).next(["Core"])["brief"]
    resolved = brief.split("## Resolved earlier", 1)[1]
    assert "F1" in resolved and "a.py:1" in resolved and "Recurs:" in resolved


def test_reports_from_real_critics_drive_the_loop(repo: Path, tree: Path) -> None:
    """Reports written by critics following the brief: fan-out, marks, a returned
    finding, and a clean one. The two fan-out reports are recorded verbatim. The
    other three get mark lines added or adjusted, because the findings they were
    written against differ from the ones open here."""
    fixtures = Path(__file__).parent / "fixtures" / "review_reports"

    def adjusted(text: str, anchor: str, replacement: str) -> str:
        assert anchor in text, anchor
        return text.replace(anchor, replacement)

    def run(*names: str, panels: tuple[str, ...]) -> dict:
        texts = [(fixtures / f"{name}.md").read_text(encoding="utf-8") for name in names]
        return _review(repo, *texts, panels=panels)

    first = run("fanout_core", "fanout_python", panels=("Core", "Python"))
    assert first["new"] == ["F1", "F2", "F3", "F4"]
    _commit(tree, {"a.py": "A = 2\n"})
    # The marks fixture was written against two open findings; accept the other two.
    step = _loop(repo).next(["Core", "Python"])
    marks = (fixtures / "marks.md").read_text(encoding="utf-8")
    marks = adjusted(marks, "Still: F2", "Still: F2\nResolved: F3\nResolved: F4")
    summary = _loop(repo).record(step["token"], [marks])
    assert summary["persisted"] == ["F2"] and summary["fixed"] == ["F1", "F3", "F4"]
    _commit(tree, {"a.py": "A = 3\n"})
    step = _loop(repo).next(["Core"])
    returned = (fixtures / "recurrence.md").read_text(encoding="utf-8")
    returned = adjusted(returned, "Recurs: F1", "Recurs: F1\n\nStill: F2")
    assert _loop(repo).record(step["token"], [returned])["returned"] == ["F1"]
    assert _peek(repo)["cause"] == "recurrence"
    _loop(repo).grant("lead")
    _commit(tree, {"a.py": "A = 4\n"})
    resolved = "\n".join(f"Resolved: {i}" for i in _peek(repo)["open"])
    clean = (fixtures / "clean.md").read_text(encoding="utf-8")
    step = _loop(repo).next(["Core"])
    _loop(repo).record(step["token"], [adjusted(clean, "No findings", f"{resolved}\n\nNo findings")])
    assert _peek(repo)["action"] == "ready"


@pytest.mark.parametrize("offset", ["", "app"], ids=["flat", "nested"])
def test_batch_delivers_after_status_commits_that_follow_the_last_head(
    tmp_path: Path, offset: str
) -> None:
    """The flow's own order: review, commit the pointers, take the last head,
    then commit every member's `review-ready` status, then deliver."""
    top = tmp_path / "repo"
    project = top / offset
    project.mkdir(parents=True)
    _git(top, "init", "-q", "-b", "main")
    _git(top, "config", "user.email", "d@x.c")
    _git(top, "config", "user.name", "d")
    prefix = f"{offset}/" if offset else ""
    _commit(top, {f"{prefix}.tickets/.keep": "", ".gitignore": ".worktrees/\n.harness/\n"}, "init")
    tree = project / ".worktrees" / "batch-0001-alpha"
    _git(top, "worktree", "add", "-q", "-b", BATCH, str(tree))

    def commit(files: dict[str, str], message: str) -> str:
        return _commit(tree, {f"{prefix}{name}": text for name, text in files.items()}, message)

    members = []
    for slug in MEMBERS:
        docs = _docs(slug)
        status = f".tickets/{slug}/status.md"
        docs[status] = docs[status].replace("review-ready", "implementing")
        head = commit({**docs, f"{slug}.py": "V = 1\n"}, f"feat: {slug}")
        members.append({"slug": slug, "title": slug, "head": head})
    _batch_review(project, report())
    members[-1]["head"] = commit(
        {f".tickets/{slug}/critic-findings.md": "pointer\n" for slug in MEMBERS}, "pointers"
    )
    for slug in MEMBERS:
        status = f".tickets/{slug}/status.md"
        commit({status: _docs(slug)[status]}, f"{slug} review-ready")

    ticket.deliver_squash_batch(project, BATCH, members)

    for slug in MEMBERS:
        archived = project / ".tickets" / "completed" / slug
        assert "status: done" in (archived / "status.md").read_text(encoding="utf-8")
        assert (archived / "critic-findings.md").is_file()
        assert (project / f"{slug}.py").is_file()
        assert not (project / ".tickets" / slug).exists()


def test_a_marker_committed_after_the_head_still_stops_batch_delivery(repo: Path, batch) -> None:
    path, members = batch
    _batch_review(repo, report())
    _commit(path, {".tickets/0001-alpha/refine-touched.md": "refined\n"}, "marker")
    head = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match="refine-touched"):
        ticket.deliver_squash_batch(repo, BATCH, members)
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "diff", "--cached", "--name-only") == ""


def test_a_non_utf8_change_does_not_block_the_next_review(repo: Path, tree: Path) -> None:
    _review(repo, report())
    (tree / "latin.py").write_bytes(b"# caf\xe9\n")
    _commit(tree, {}, "latin-1")
    step = _loop(repo).next(["Core"])
    assert step["action"] == "review" and "latin.py" in step["brief"]


def test_only_the_projects_ticket_root_is_outside_the_content(repo: Path, tree: Path) -> None:
    _review(repo, report())
    _commit(tree, {"fixtures/.tickets/case.py": "X = 1\n"}, "fixture")
    step = _loop(repo).next(["Core"])
    assert step["action"] == "review" and "fixtures/.tickets/case.py" in step["brief"]
    (tree / "fixtures" / ".tickets" / "case.py").write_text("X = 2\n", encoding="utf-8")
    assert _peek(repo)["action"] == "commit-first"


@pytest.mark.parametrize("had_record", [False, True], ids=["first-write", "rewrite"])
def test_a_failed_save_leaves_the_working_copy_as_it_was(
    repo: Path, tree: Path, monkeypatch: pytest.MonkeyPatch, had_record: bool
) -> None:
    """Any failure to persist, not only a storage refusal, restores the record."""
    from lib.storage.committed import CommittedStorage

    record = tree / ".tickets" / SLUG / "review-record.json"
    if had_record:
        _loop(repo).polish()
    before = record.read_bytes() if had_record else None

    def fail(*args: object) -> None:
        raise RuntimeError("push rejected")

    monkeypatch.setattr(CommittedStorage, "save_record", fail)
    with pytest.raises(RuntimeError, match="push rejected"):
        _loop(repo).next(["Core"])
    assert (record.read_bytes() if record.exists() else None) == before
