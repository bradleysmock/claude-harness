"""Ticket 0110: one locked, atomic writer for `<common>/info/exclude`."""
from __future__ import annotations

import contextlib
import inspect
import multiprocessing
import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

from lib import git_exclude, retired_tests, worktrees
from lib.storage import exclude as storage_exclude
from lib.storage.base import StorageError

ROOT = Path(__file__).resolve().parent.parent


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                          check=True).stdout


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.com")
    _git(path, "config", "user.name", "t")
    _git(path, "config", "core.excludesFile", "/dev/null")  # no global ignores
    (path / "f").write_text("x\n", encoding="utf-8")
    _git(path, "add", "f")
    _git(path, "commit", "-q", "-m", "init")
    return path


def _exclude(repo: Path) -> Path:
    return repo / ".git" / "info" / "exclude"


# ── FR-1: add, remove, path ─────────────────────────────────────────────────

def test_add_creates_the_file_and_returns_what_it_added(repo: Path) -> None:
    _exclude(repo).unlink(missing_ok=True)
    assert git_exclude.add(repo, ["/a/", "/b/"]) == ["/a/", "/b/"]
    assert _exclude(repo).read_text(encoding="utf-8") == "/a/\n/b/\n"


def test_add_keeps_existing_lines_and_skips_duplicates(repo: Path) -> None:
    _exclude(repo).write_text("# comment\n/a/\n", encoding="utf-8")
    assert git_exclude.add(repo, ["/a/", "/c/", "/c/"]) == ["/c/"]
    assert _exclude(repo).read_text(encoding="utf-8") == "# comment\n/a/\n/c/\n"


def test_add_supplies_a_missing_trailing_newline(repo: Path) -> None:
    _exclude(repo).write_text("/a/", encoding="utf-8")
    git_exclude.add(repo, ["/b/"])
    assert _exclude(repo).read_text(encoding="utf-8") == "/a/\n/b/\n"


def test_add_creates_missing_directories_on_a_fresh_clone(repo: Path) -> None:
    info = repo / ".git" / "info"
    for child in info.iterdir():
        child.unlink()
    info.rmdir()
    assert not (repo / ".git" / "harness").exists()
    git_exclude.add(repo, ["/a/"])
    assert _exclude(repo).read_text(encoding="utf-8") == "/a/\n"
    assert (repo / ".git" / "harness" / "exclude.lock").exists()


def test_remove_drops_every_occurrence(repo: Path) -> None:
    _exclude(repo).write_text("/a/\n/b/\n/a/\n", encoding="utf-8")
    assert git_exclude.remove(repo, ["/a/", "/z/"]) == ["/a/"]
    assert _exclude(repo).read_text(encoding="utf-8") == "/b/\n"


def test_remove_without_a_file_is_not_an_error(repo: Path) -> None:
    _exclude(repo).unlink(missing_ok=True)
    assert git_exclude.remove(repo, ["/a/"]) == []
    assert not _exclude(repo).exists()


def test_the_path_is_the_same_from_a_linked_worktree(repo: Path, tmp_path: Path) -> None:
    linked = tmp_path / "linked"
    _git(repo, "worktree", "add", "-q", "-b", "other", str(linked))
    assert git_exclude.exclude_path(linked) == git_exclude.exclude_path(repo)
    assert git_exclude.exclude_path(repo) == _exclude(repo).resolve()


def test_outside_git_the_path_raises(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(git_exclude.GitExcludeError):
        git_exclude.exclude_path(plain)


def test_a_missing_git_binary_raises(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise FileNotFoundError("git")
    monkeypatch.setattr(git_exclude.subprocess, "run", boom)
    with pytest.raises(git_exclude.GitExcludeError):
        git_exclude.exclude_path(repo)


def test_a_git_timeout_raises(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(*_a: object, **_k: object) -> None:
        raise subprocess.TimeoutExpired("git", 30)
    monkeypatch.setattr(git_exclude.subprocess, "run", slow)
    with pytest.raises(git_exclude.GitExcludeError):
        git_exclude.exclude_path(repo)


# ── FR-2: the lock ──────────────────────────────────────────────────────────

def _hold_lock(common: str, ready: object, release: object) -> None:
    with git_exclude._locked(Path(common)):
        ready.set()  # type: ignore[attr-defined]  # multiprocessing.Event
        release.wait(30)  # type: ignore[attr-defined]  # same


def test_add_waits_for_a_held_lock(repo: Path) -> None:
    ctx = multiprocessing.get_context("spawn")
    ready, release = ctx.Event(), ctx.Event()
    holder = ctx.Process(target=_hold_lock, args=(str(repo / ".git"), ready, release))
    holder.start()
    try:
        assert ready.wait(30)
        done: list[float] = []

        def later() -> None:
            time.sleep(0.5)
            done.append(time.monotonic())
            release.set()

        import threading
        thread = threading.Thread(target=later)
        thread.start()
        git_exclude.add(repo, ["/waited/"])
        finished = time.monotonic()
        thread.join()
        assert done and finished >= done[0]
    finally:
        release.set()
        holder.join(30)
    assert "/waited/" in _exclude(repo).read_text(encoding="utf-8").splitlines()


def test_the_lock_is_not_gits_own_lock_name(repo: Path) -> None:
    git_exclude.add(repo, ["/a/"])
    assert not (repo / ".git" / "info" / "exclude.lock").exists()


# ── FR-3: atomic replace, mode, symlinks ────────────────────────────────────

def test_an_unchanged_file_is_not_rewritten(repo: Path) -> None:
    _exclude(repo).write_text("/a/\n", encoding="utf-8")
    before = os.stat(_exclude(repo))
    time.sleep(0.01)
    assert git_exclude.add(repo, ["/a/"]) == []
    after = os.stat(_exclude(repo))
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_removing_absent_lines_does_not_rewrite(repo: Path) -> None:
    _exclude(repo).write_text("/a/\n", encoding="utf-8")
    before = os.stat(_exclude(repo))
    time.sleep(0.01)
    assert git_exclude.remove(repo, ["/z/"]) == []
    after = os.stat(_exclude(repo))
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_untouched_lines_come_back_byte_for_byte(repo: Path) -> None:
    _exclude(repo).write_bytes(b"/keep/\r\n/odd\x0cname/\n/drop/\n")
    assert git_exclude.remove(repo, ["/drop/"]) == ["/drop/"]
    assert _exclude(repo).read_bytes() == b"/keep/\r\n/odd\x0cname/\n"
    git_exclude.add(repo, ["/new/"])
    assert _exclude(repo).read_bytes() == b"/keep/\r\n/odd\x0cname/\n/new/\n"


def test_crlf_lines_match_as_git_reads_them(repo: Path) -> None:
    _exclude(repo).write_bytes(b"/a/\r\n/b/\r\n")
    assert git_exclude.add(repo, ["/a/"]) == []
    assert git_exclude.remove(repo, ["/b/"]) == ["/b/"]
    assert _exclude(repo).read_bytes() == b"/a/\r\n"


def test_a_non_utf8_line_survives(repo: Path) -> None:
    _exclude(repo).write_bytes(b"# caf\xe9\n/a/\n")
    git_exclude.add(repo, ["/b/"])
    assert _exclude(repo).read_bytes() == b"# caf\xe9\n/a/\n/b/\n"
    git_exclude.remove(repo, ["/a/"])
    assert _exclude(repo).read_bytes() == b"# caf\xe9\n/b/\n"


def test_a_failed_replace_keeps_the_old_file(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _exclude(repo).write_text("/a/\n", encoding="utf-8")

    def fail(*_a: object) -> None:
        raise OSError("disk full")
    monkeypatch.setattr(git_exclude.os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        git_exclude.add(repo, ["/b/"])
    info = _exclude(repo).parent
    assert _exclude(repo).read_text(encoding="utf-8") == "/a/\n"
    assert sorted(p.name for p in info.iterdir()) == ["exclude"]


def test_the_file_keeps_its_mode(repo: Path) -> None:
    _exclude(repo).write_text("/a/\n", encoding="utf-8")
    _exclude(repo).chmod(0o664)
    git_exclude.add(repo, ["/b/"])
    assert stat.S_IMODE(os.stat(_exclude(repo)).st_mode) == 0o664


def test_a_new_file_gets_the_umask_mode(repo: Path) -> None:
    _exclude(repo).unlink(missing_ok=True)
    old = os.umask(0o022)
    try:
        git_exclude.add(repo, ["/a/"])
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(_exclude(repo)).st_mode) == 0o644


def test_a_symlinked_file_stays_a_symlink(repo: Path, tmp_path: Path) -> None:
    target = tmp_path / "shared-exclude"
    target.write_text("/a/\n", encoding="utf-8")
    _exclude(repo).unlink(missing_ok=True)
    _exclude(repo).symlink_to(target)
    git_exclude.add(repo, ["/b/"])
    assert _exclude(repo).is_symlink()
    assert target.read_text(encoding="utf-8") == "/a/\n/b/\n"


# ── FR-4: invalid lines ─────────────────────────────────────────────────────

@pytest.mark.parametrize("line", ["a\nb", "a\rb", ""])
def test_an_invalid_line_is_refused_before_writing(repo: Path, line: str) -> None:
    _exclude(repo).write_text("/a/\n", encoding="utf-8")
    with pytest.raises(ValueError):
        git_exclude.add(repo, ["/ok/", line])
    with pytest.raises(ValueError):
        git_exclude.remove(repo, [line])
    assert _exclude(repo).read_text(encoding="utf-8") == "/a/\n"


# ── concurrency ─────────────────────────────────────────────────────────────

def _racer(repo: str, common: str, line: str, barrier: object, locked: bool) -> None:
    real_read = git_exclude._read
    git_exclude._common_dir = lambda _repo: Path(common)  # type: ignore[assignment]  # no git call between barrier and read

    def slow_read(path: Path) -> str:
        text = real_read(path)
        time.sleep(0.05)  # widen the read-to-write window
        return text
    git_exclude._read = slow_read  # type: ignore[assignment]  # patched in this worker only
    if not locked:
        git_exclude._locked = lambda _common: contextlib.nullcontext()  # type: ignore[assignment,return-value]  # control: no lock
    barrier.wait(30)  # type: ignore[attr-defined]  # multiprocessing.Barrier
    git_exclude.add(Path(repo), [line])


def _race(repo: Path, *, locked: bool) -> set[str]:
    _exclude(repo).write_text("", encoding="utf-8")
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(8)
    lines = [f"/line-{n}/" for n in range(8)]
    common = str(git_exclude._common_dir(repo))
    procs = [ctx.Process(target=_racer, args=(str(repo), common, line, barrier, locked))
             for line in lines]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
    assert all(p.exitcode == 0 for p in procs)
    return set(lines) - set(_exclude(repo).read_text(encoding="utf-8").splitlines())


def test_concurrent_adds_keep_every_line(repo: Path) -> None:
    assert _race(repo, locked=True) == set()


def test_without_the_lock_the_same_race_loses_lines(repo: Path) -> None:
    assert _race(repo, locked=False), "the race test cannot detect a missing lock"


# ── FR-5, FR-6: the callers ─────────────────────────────────────────────────

def _calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, list[str]]]:
    seen: list[tuple[Path, list[str]]] = []
    real = git_exclude.add

    def spy(repo: Path, lines: list[str]) -> list[str]:
        seen.append((Path(repo), list(lines)))
        return real(repo, lines)
    monkeypatch.setattr(git_exclude, "add", spy)
    return seen


def test_worktrees_write_through_the_helper(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _calls(monkeypatch)
    worktrees._exclude(repo, ".worktrees")
    worktrees._exclude(repo, ".worktrees")
    assert seen and all(lines == ["/.worktrees/"] for _, lines in seen)
    assert _exclude(repo).read_text(encoding="utf-8").splitlines().count("/.worktrees/") == 1


def test_storage_writes_through_the_helper(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _calls(monkeypatch)
    storage_exclude.add(repo)
    storage_exclude.add(repo)
    assert seen and all(lines == ["/.tickets/local/"] for _, lines in seen)
    assert _exclude(repo).read_text(encoding="utf-8").splitlines().count("/.tickets/local/") == 1
    storage_exclude.remove(repo)
    assert "/.tickets/local/" not in _exclude(repo).read_text(encoding="utf-8").splitlines()


def test_retired_tests_write_through_the_helper(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _calls(monkeypatch)
    retired_tests.ensure_ignored(repo)
    assert seen and seen[0][1] == ["/.harness/"]
    assert "/.harness/" in _exclude(repo).read_text(encoding="utf-8").splitlines()


def test_retired_tests_still_refuses_a_tracked_harness(repo: Path) -> None:
    (repo / ".harness").mkdir()
    (repo / ".harness" / "probe").write_text("x", encoding="utf-8")
    _git(repo, "add", "-f", ".harness/probe")
    with pytest.raises(retired_tests.RetiredTestsError):
        retired_tests.ensure_ignored(repo)


def _no_common(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_repo: Path) -> Path:
        raise git_exclude.GitExcludeError("git rev-parse failed")
    monkeypatch.setattr(git_exclude, "_common_dir", fail)


def test_each_caller_maps_a_helper_failure_to_its_own_error(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_common(monkeypatch)
    with pytest.raises(worktrees.WorktreeError):
        worktrees._exclude(repo, ".worktrees")
    with pytest.raises(StorageError):
        storage_exclude.add(repo)
    with pytest.raises(StorageError):
        storage_exclude.remove(repo)
    with pytest.raises(retired_tests.RetiredTestsError):
        retired_tests.ensure_ignored(repo)


def test_an_os_error_from_the_replace_propagates_through_a_caller(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_a: object) -> None:
        raise PermissionError("read-only")
    monkeypatch.setattr(git_exclude.os, "replace", fail)
    with pytest.raises(PermissionError):
        storage_exclude.add(repo)


def test_the_callers_no_longer_write_the_file_themselves() -> None:
    for rel in ("lib/worktrees.py", "lib/storage/exclude.py", "lib/retired_tests.py"):
        source = (ROOT / rel).read_text(encoding="utf-8")
        assert "--git-path" not in source, rel
        assert '"info" / "exclude"' not in source, rel
        assert "git_exclude" in source, rel
    for function in (worktrees._exclude, storage_exclude.add, storage_exclude.remove,
                     retired_tests.ensure_ignored):
        body = inspect.getsource(function)
        for banned in ("write_text(", "open(", "os.replace", "--git-common-dir", "rev-parse"):
            if function is retired_tests.ensure_ignored and banned == "rev-parse":
                continue  # it still reads --show-prefix for the entry
            assert banned not in body, (function.__qualname__, banned)


# ── Ticket 0111: git's normalization of a line ─────────────────────────────

def _write_bytes(repo: Path, text: str) -> None:
    _exclude(repo).write_bytes(text.encode("utf-8"))


def _read_bytes(repo: Path) -> str:
    return _exclude(repo).read_bytes().decode("utf-8")


def test_unescaped_trailing_spaces_match(repo: Path) -> None:  # AC-1
    _write_bytes(repo, "/x/  \n")
    assert git_exclude.add(repo, ["/x/"]) == []
    assert git_exclude.remove(repo, ["/x/"]) == ["/x/"]
    assert _read_bytes(repo) == ""


def test_a_bom_on_the_first_line_matches_and_is_kept(repo: Path) -> None:  # AC-2
    _write_bytes(repo, "\ufeff/x/\n/y/\n")
    assert git_exclude.add(repo, ["/x/"]) == []
    assert git_exclude.remove(repo, ["/y/"]) == ["/y/"]
    assert _read_bytes(repo) == "\ufeff/x/\n"


def test_removing_the_bom_line_leaves_exactly_the_rest(repo: Path) -> None:  # AC-2
    _write_bytes(repo, "\ufeff/x/\n/y/\n")
    assert git_exclude.remove(repo, ["/x/"]) == ["/x/"]
    assert _read_bytes(repo) == "/y/\n"


@pytest.mark.parametrize(("line", "wanted", "matches"), [
    ("/x/\\ ", "/x/", False),        # an escaped space stays  (AC-3)
    ("/x/\\  ", "/x/\\ ", True),     # ... and only the unescaped one goes
    ("foo\\\\ ", "foo\\\\", True),   # an escaped backslash does not escape the space
    ("/x/ \r", "/x/", True),         # the CR goes first, then the spaces  (AC-4)
    ("/x/\r ", "/x/", False),        # a space after the CR is not trailing whitespace before it
    ("/x/\t", "/x/", False),         # git trims spaces only
])
def test_trailing_whitespace_follows_git(repo: Path, line: str, wanted: str, matches: bool) -> None:
    _write_bytes(repo, f"/keep/\n{line}\n")
    assert git_exclude.add(repo, [wanted]) == ([] if matches else [wanted])
    _write_bytes(repo, f"/keep/\n{line}\n")
    assert git_exclude.remove(repo, [wanted]) == ([wanted] if matches else [])


def test_a_bom_after_the_first_line_is_part_of_the_line(repo: Path) -> None:  # AC-5
    _write_bytes(repo, "/y/\n\ufeff/x/\n")
    assert git_exclude.add(repo, ["/x/"]) == ["/x/"]
    _write_bytes(repo, "/y/\n\ufeff/x/\n")
    assert git_exclude.remove(repo, ["/y/"]) == ["/y/"]
    # Kept as written, though git now reads it without the BOM (documented).
    assert _read_bytes(repo) == "\ufeff/x/\n"


@pytest.mark.parametrize("line", ["/x/ ", "\ufeff/x/"])
def test_a_line_git_would_normalize_is_refused(repo: Path, line: str) -> None:  # AC-6
    _write_bytes(repo, "/a/\n")
    with pytest.raises(ValueError):
        git_exclude.add(repo, [line])
    with pytest.raises(ValueError):
        git_exclude.remove(repo, [line])
    assert _read_bytes(repo) == "/a/\n"


def test_nothing_matching_does_not_rewrite(repo: Path) -> None:
    _write_bytes(repo, "\ufeff/a/  \n/b/\\ \n")
    before = os.stat(_exclude(repo)).st_ino
    assert git_exclude.remove(repo, ["/c/"]) == []
    assert os.stat(_exclude(repo)).st_ino == before
    assert _read_bytes(repo) == "\ufeff/a/  \n/b/\\ \n"
