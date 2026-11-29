"""Ticket 0090 — the `gh` transport and the chunk codec."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from gh_support import HOST, REPO, install

from lib.storage import codec, gh
from lib.storage.base import StorageError

FIXTURES = Path(__file__).parent / "fixtures" / "gh"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


# ── what the real API did ────────────────────────────────────────────────────

def test_the_captured_responses_say_what_the_backend_relies_on() -> None:
    assert fixture("comment_empty")["status"] == 422
    assert fixture("comment_too_long")["status"] == 422
    assert fixture("issue_update_oversize_reports_success")["status"] == 200
    assert not fixture("issue_after_oversize")["body"]["body"].startswith("bbbb")
    assert fixture("issue_get")["body"]["body"] == fixture("issue_create")["body"]["body"]
    assert fixture("permission_none")["body"]["permission"] == "none"
    nodes = fixture("graphql_issues_page")["body"]["data"]["repository"]["issues"]["nodes"]
    assert {"number", "title", "body", "state", "author", "editor"} <= set(nodes[0])


# ── transport ────────────────────────────────────────────────────────────────

def test_every_call_names_host_and_repo_and_sends_bodies_on_stdin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = install(tmp_path, monkeypatch)
    monkeypatch.setenv("GH_HOST", "evil.example")
    monkeypatch.setenv("GH_REPO", "evil/repo")
    client = gh.Gh(HOST, REPO)
    number = client.create_issue("t", "the-body-text")
    client.comment(number, "second-body-text")
    client.issue(number)
    calls = hub.read()["calls"]
    assert calls and all(call["host"] == HOST for call in calls)
    assert all(
        call["path"] == "graphql" or call["path"].startswith(f"repos/{REPO}") for call in calls
    )
    argv = [part for call in calls for part in call["argv"]]
    assert not any("body-text" in part for part in argv)


@pytest.mark.parametrize("host, repo", [
    ("-oops", REPO), (HOST, "-x/y"), (HOST, "owner"), (HOST, "a/b/c"), (HOST, "a/.."),
])
def test_a_malformed_host_or_repo_is_refused(host: str, repo: str) -> None:
    with pytest.raises(StorageError):
        gh.Gh(host, repo)


def test_comments_and_issues_are_read_past_the_first_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(tmp_path, monkeypatch)
    client = gh.Gh(HOST, REPO)
    numbers = [client.create_issue(f"t{i}", f"body {i}") for i in range(5)]
    for i in range(5):
        client.comment(numbers[0], f"comment {i}")
    assert sorted(item.number for item in client.issues()) == numbers
    assert [c.body for c in client.issue(numbers[0]).comments] == [f"comment {i}" for i in range(5)]


def test_a_failed_call_raises_with_its_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = install(tmp_path, monkeypatch)
    hub.fault("POST issues", "fail")
    with pytest.raises(gh.GhError) as caught:
        gh.Gh(HOST, REPO).create_issue("t", "b")
    assert caught.value.status == 502


def test_a_rate_limit_is_retried_with_backoff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = install(tmp_path, monkeypatch)
    hub.fault("POST issues", "rate-limit", times=2)
    waits: list[float] = []
    assert gh.Gh(HOST, REPO, sleep=waits.append).create_issue("t", "b") == 1
    assert len(waits) == 2 and waits[1] > waits[0]


def test_the_write_check_runs_before_every_mutation_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(tmp_path, monkeypatch)
    checks: list[int] = []
    client = gh.Gh(HOST, REPO, before_write=lambda: checks.append(1))
    number = client.create_issue("t", "b")
    identifier = client.comment(number, "c")
    client.issue(number)
    list(client.issues())
    client.permission("writer")
    client.update_issue(number, body="b2")
    client.remove_comment(identifier)
    assert len(checks) == 4


def test_permissions_and_visibility(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = install(tmp_path, monkeypatch)
    hub.edit(lambda s: s.__setitem__("ghosts", ["gone"]))
    client = gh.Gh(HOST, REPO)
    assert client.is_writer("lead") and client.is_writer("writer")
    assert not client.is_writer("reader") and not client.is_writer("gone")
    assert not client.is_writer(None) and not client.is_writer("../../x")
    assert client.visibility() == "private"
    hub.edit(lambda s: s["repos"][REPO].pop("visibility"))
    with pytest.raises(StorageError, match="visibility"):
        client.visibility()


# ── codec ────────────────────────────────────────────────────────────────────

def test_chunks_fit_the_limit_and_join_back() -> None:
    text = ("é😀line\r\n" * 30000) + "tail without newline"
    chunks = codec.split(text)
    assert len(chunks) > 1
    assert all(len(c) <= codec.CHUNK and len(c.encode()) < 262144 for c in chunks)
    assert "".join(chunks) == text.replace("\r\n", "\n")
    assert codec.split("") == [""]


def test_a_body_round_trips_even_after_a_web_edit() -> None:
    body = codec.body(codec.Marker(REPO, "0001-x", "solution.md", 1, 2, "ep", "abc"), "a\nb\n\n")
    parsed = codec.parse(body)
    assert parsed is not None
    marker, content = parsed
    assert (marker.ticket, marker.doc, marker.index, marker.total) == ("0001-x", "solution.md", 1, 2)
    assert content == "a\nb\n\n"
    edited = body.replace("\n", "\r\n")
    assert codec.content(edited) == "a\nb\n\n"
    assert codec.digest(codec.content(edited)) == codec.digest("a\nb\n\n")
    assert codec.body(marker, "").strip()  # never blank


@pytest.mark.parametrize("body", ["no marker", "", "x\n<!-- harness:v1 repo=a/b -->", "<!-- harness:v1 junk -->\nx"])
def test_a_body_without_a_marker_is_not_a_chunk(body: str) -> None:
    assert codec.parse(body) is None


@pytest.mark.parametrize("data", [b"a\x00b", b"\xff\xfe"])
def test_text_the_api_would_alter_is_refused(data: bytes) -> None:
    with pytest.raises(StorageError):
        codec.decode("problem.md", data)
