"""Interleaved run order (FR-8).

Revisions alternate within each task in a seeded random order, so drift in the
model service over a session (load, rate limits, silent model updates) lands on
both revisions alike instead of on whichever ran second.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

from .model import Revision, Task


@dataclass(frozen=True)
class Slot:
    order: int
    repeat: int
    task: Task
    revision: Revision


def interleave(
    tasks: Sequence[Task], revisions: Sequence[Revision], repeats: int, seed: int
) -> list[Slot]:
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    rng = random.Random(seed)
    slots: list[Slot] = []
    for repeat in range(repeats):
        task_order = list(tasks)
        rng.shuffle(task_order)
        for task in task_order:
            revision_order = list(revisions)
            rng.shuffle(revision_order)
            for revision in revision_order:
                slots.append(Slot(len(slots), repeat, task, revision))
    return slots
