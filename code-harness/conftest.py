from __future__ import annotations

import os
import sys

import pytest

# The gate runner's code lives in two packages at the plugin root: `gates` and
# `lib` (which holds `lib.server`, `lib.models`, and the rest). Put that root on
# sys.path so the test suite can import both by their qualified names.
sys.path.insert(0, os.path.dirname(__file__))


@pytest.fixture(autouse=True)
def _silence_desktop_notifications(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the suite from firing real OS notifications.

    Ticket 0082 made `autopilot_watch.run_tick` notify on a needs-attention
    outcome, which several ticket-0078 `run_tick` tests now reach incidentally —
    without this, running the suite on a desktop pops a notification per test.
    Tests that exercise the notifier itself hold a module-level reference to the
    real function captured at import time and call that instead.
    """
    from lib import autopilot_watch

    monkeypatch.setattr(autopilot_watch, "_notify_desktop", lambda number, reason: None)


@pytest.fixture
def reviewed(monkeypatch: pytest.MonkeyPatch, gated: None) -> None:
    """Review and gate whatever is about to be approved or delivered (tickets 0091, 0099).

    For tests about storage and delivery rather than review: just before the real
    enforcement runs, a clean round is recorded through the real helper, and a
    passing gate stamp is written for the delivered worktree.
    """
    from review_support import clean_round

    from lib import review_loop

    enforce = review_loop.require_ready

    def review_first(repo, loop, slug, branch=None, members=None):
        clean_round(repo, slug, loop, branch=branch, members=members)
        enforce(repo, loop, slug, branch, members)

    monkeypatch.setattr(review_loop, "require_ready", review_first)


@pytest.fixture
def gated(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stamp whatever is about to be delivered (ticket 0099), then enforce for real.

    The stamp is written as a passing ``gate_run_on_dir`` would write it, for the
    worktree's current files; a dirty or moved worktree is still refused. Many
    delivery tests deliver a bare branch with no worktree; for those there is no
    checkout to gate, and the check is skipped (``tests/test_0099_delivery.py``
    covers that refusal)."""
    from lib import gate_stamp, ticket, trusted_root, worktrees

    enforce = ticket.delivery_problems

    def gate_first(repo, branch, tip=None):
        checkout = worktrees.find(repo, branch)
        if checkout is None:
            return []
        project_dir = checkout / worktrees.project_offset(repo)
        main = worktrees.main_project_dir(repo)
        trust = trusted_root.resolve(trusted_root.anchor(main), project_dir)
        gate_stamp.record(project_dir, trust.t, gate_stamp.digest(project_dir), "promote", [])
        return enforce(repo, branch, tip)

    monkeypatch.setattr(ticket, "delivery_problems", gate_first)
