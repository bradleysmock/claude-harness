"""Ticket 0099 — releasing a repeated Stop-hook block (FR-8)."""
from __future__ import annotations

import os
import time
from pathlib import Path

from lib import stop_release


def test_same_message_twice_is_released(tmp_path: Path) -> None:
    assert stop_release.should_block("h", "s1", "broken", tmp_path)
    assert not stop_release.should_block("h", "s1", "broken", tmp_path)
    assert not stop_release.should_block("h", "s1", "broken", tmp_path)


def test_a_different_message_blocks_again(tmp_path: Path) -> None:
    assert stop_release.should_block("h", "s1", "broken", tmp_path)
    assert stop_release.should_block("h", "s1", "broken differently", tmp_path)
    assert not stop_release.should_block("h", "s1", "broken differently", tmp_path)


def test_a_pass_in_between_resets(tmp_path: Path) -> None:
    assert stop_release.should_block("h", "s1", "broken", tmp_path)
    stop_release.clear("h", "s1", tmp_path)
    assert stop_release.should_block("h", "s1", "broken", tmp_path)


def test_release_is_per_hook_and_per_session(tmp_path: Path) -> None:
    assert stop_release.should_block("h", "s1", "broken", tmp_path)
    assert stop_release.should_block("other", "s1", "broken", tmp_path)
    assert stop_release.should_block("h", "s2", "broken", tmp_path)


def test_no_session_or_no_store_always_blocks(tmp_path: Path) -> None:
    for _ in range(2):
        assert stop_release.should_block("h", "", "broken", tmp_path)
        assert stop_release.should_block("h", None, "broken", tmp_path)
        assert stop_release.should_block("h", "s1", "broken", None)


def test_a_hostile_session_id_stays_in_the_store(tmp_path: Path) -> None:
    common = tmp_path / "common"
    common.mkdir()
    stop_release.should_block("h", "../../escape", "broken", common)
    store = common / "harness" / "stop-hooks"
    assert [p.parent for p in store.iterdir()] == [store]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["common"]


def test_old_files_are_pruned_on_write(tmp_path: Path) -> None:
    stop_release.should_block("h", "old", "broken", tmp_path)
    store = tmp_path / "harness" / "stop-hooks"
    (stale,) = list(store.iterdir())
    week_ago = time.time() - 8 * 86400
    os.utime(stale, (week_ago, week_ago))
    stop_release.should_block("h", "new", "broken", tmp_path)
    assert stale not in list(store.iterdir())
    assert len(list(store.iterdir())) == 1
