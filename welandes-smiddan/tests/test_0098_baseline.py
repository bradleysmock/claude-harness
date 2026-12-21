"""Ticket 0098 FR-4 — the merge-base baseline is resolved, run and cached through M."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from repo_support import git, make_repo, worktree

from gates import _baseline as bl
from gates import go as go_gates
from gates import python as py_gates
from lib import trusted_root as tr


@pytest.fixture
def app(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo")


def _trust(app: Path, directory: Path) -> tr.Trust:
    return tr.resolve(tr.anchor(app), directory)


def _collection(failing: set[str]) -> bl.SuiteCollection:
    return bl.SuiteCollection.of(failing, failing | {"t::ok"})


def _load(trust: tr.Trust | None, root: Path, language: str, compute, variant: str = ""):
    token = bl.TRUST.set(trust)
    try:
        return bl.load_baseline(
            root, "main", 30, language=language,
            merge_base_fn=lambda r, b: "f" * 40, compute_fn=compute,
            read_cache=bl.read_collection_cache, write_cache=bl.write_collection_cache,
            cache_variant=variant,
        )
    finally:
        bl.TRUST.reset(token)


def test_planted_worktree_cache_is_never_read(app: Path) -> None:
    wt = worktree(app)
    seed = git(app, "rev-parse", "main")
    planted = wt / ".weland" / "test-baselines" / f"{seed}.json"
    planted.parent.mkdir(parents=True)
    planted.write_text(json.dumps({"sha": seed, "failing": ["t::new"], "present": ["t::new"]}))
    got = _load(_trust(app, wt), wt, "python", lambda r, s, t: _collection(set()))
    assert got is not None and got.failing == frozenset()


def test_merge_base_comes_from_main_not_the_redirected_git(app: Path, tmp_path: Path) -> None:
    wt = worktree(app)
    seed = git(app, "rev-parse", "main")
    fake = make_repo(tmp_path / "fake").parent
    (wt.parent / ".git").write_text(f"gitdir: {fake / '.git'}\n")
    seen: list[str] = []

    def compute(root: Path, sha: str, timeout: int) -> bl.SuiteCollection:
        seen.append(sha)
        return _collection(set())

    _load(_trust(app, wt), wt, "python", compute)
    assert seen == [seed]


def test_cache_lives_under_the_common_dir_and_is_reused(app: Path) -> None:
    wt = worktree(app)
    trust = _trust(app, wt)
    calls: list[int] = []

    def compute(root: Path, sha: str, timeout: int) -> bl.SuiteCollection:
        calls.append(1)
        return _collection({"t::old"})

    _load(trust, wt, "python", compute)
    _load(trust, wt, "python", compute)
    assert calls == [1]
    assert trust.common_dir is not None
    files = list((trust.common_dir / "weland" / "test-baselines").rglob("*.json"))
    assert len(files) == 1
    assert not (wt / ".weland" / "test-baselines").exists()
    assert not (app / ".weland" / "test-baselines").exists()


def test_offsets_languages_and_variants_get_separate_caches(app: Path) -> None:
    other = app.parent / "weland"
    other.mkdir()
    (other / "m.py").write_text("Y = 1\n")
    git(app.parent, "add", "-A")
    git(app.parent, "commit", "-qm", "second project")
    calls: list[str] = []

    def compute_as(tag: str):
        def compute(root: Path, sha: str, timeout: int) -> bl.SuiteCollection:
            calls.append(tag)
            return _collection({f"t::{tag}"})
        return compute

    a = _load(_trust(app, app), app, "python", compute_as("app"))
    b = _load(_trust(app, other), other, "python", compute_as("weland"))
    c = _load(_trust(app, app), app, "go", compute_as("go"))
    d = _load(_trust(app, app), app, "python", compute_as("xdist"), variant="xdist-4")
    assert calls == ["app", "weland", "go", "xdist"]
    assert {x.failing for x in (a, b, c, d) if x} == {
        frozenset({"t::app"}), frozenset({"t::weland"}), frozenset({"t::go"}), frozenset({"t::xdist"})}


def test_no_checkout_record_is_strict_without_cache(app: Path, tmp_path: Path) -> None:
    other = make_repo(tmp_path / "other")
    trust = _trust(app, other)
    assert not trust.trusted
    assert _load(trust, other, "python", lambda r, s, t: _collection(set())) is None
    assert not (other / ".weland" / "test-baselines").exists()


def test_without_trust_old_behaviour_is_kept(app: Path) -> None:
    got = _load(None, app, "python", lambda r, s, t: _collection({"t::x"}))
    assert got is not None and got.failing == frozenset({"t::x"})


def test_cache_write_is_atomic(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    trust = _trust(app, app)
    replaced: list[tuple[str, str]] = []
    real = bl.os.replace

    def spy(src: str, dst: str) -> None:
        replaced.append((str(src), str(dst)))
        real(src, dst)

    monkeypatch.setattr(bl.os, "replace", spy)
    _load(trust, app, "python", lambda r, s, t: _collection(set()))
    assert len(replaced) == 1 and replaced[0][1].endswith(".json")


def test_detached_baseline_runs_from_main_at_the_trusted_offset(app: Path, tmp_path: Path) -> None:
    wt = worktree(app)
    web = wt / "web"
    web.mkdir()
    fake = make_repo(tmp_path / "fake").parent
    (wt.parent / ".git").write_text(f"gitdir: {fake / '.git'}\n")
    (app / "web").mkdir()
    (app / "web" / "marker.txt").write_text("from main\n")
    git(app.parent, "add", "-A")
    git(app.parent, "commit", "-qm", "web")
    seed = git(app, "rev-parse", "main")
    seen: list[Path] = []

    def run(base_root: Path) -> str:
        seen.append(base_root)
        return (base_root / "marker.txt").read_text()

    token = bl.TRUST.set(_trust(app, wt))
    try:
        got = bl.run_in_detached_baseline_worktree(web, seed, run)
    finally:
        bl.TRUST.reset(token)
    assert got == "from main\n"
    assert seen[0].parts[-2:] == ("app", "web")
    assert not seen[0].exists()


@pytest.mark.parametrize("module,language", [(py_gates, "python"), (go_gates, "go")])
def test_language_gates_pass_their_language(module, language: str, app: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_load(root: Path, base: str, timeout: int, **kwargs: object) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(module._bl, "load_baseline", fake_load)
    module._baseline(app)
    assert captured["language"] == language



@pytest.mark.parametrize("module,language", [(py_gates, "python"), (go_gates, "go")])
def test_language_baseline_ignores_planted_cache(module, language: str, app: Path,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    wt = worktree(app)
    seed = git(app, "rev-parse", "main")
    planted = wt / ".weland" / "test-baselines" / f"{seed}.json"
    planted.parent.mkdir(parents=True)
    planted.write_text(json.dumps({"sha": seed, "failing": ["t::new"], "present": ["t::new"]}))
    monkeypatch.setattr(module, "_collect_baseline",
                        lambda root, sha, timeout, *a: _collection(set()))
    token = bl.TRUST.set(_trust(app, wt))
    try:
        got = module._baseline(wt)
    finally:
        bl.TRUST.reset(token)
    assert got is not None and got.failing == frozenset()


def test_typescript_jest_subdir_gets_its_own_cache(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from gates import typescript as ts_gates
    wt = worktree(app)
    (wt / "web").mkdir()
    roots: list[Path] = []

    def compute(root: Path, sha: str, timeout: int) -> set[str]:
        roots.append(root)
        return {f"t::{root.name}"}

    monkeypatch.setattr(ts_gates, "_compute_baseline_at", compute)
    token = bl.TRUST.set(_trust(app, wt))
    try:
        assert ts_gates._baseline(wt / "web") == {"t::web"}
        assert ts_gates._baseline(wt) == {f"t::{wt.name}"}
    finally:
        bl.TRUST.reset(token)
    assert roots == [wt / "web", wt]
