"""Weland-owned: put the plugin root on sys.path so ``lib``, ``gates`` and
``validators`` resolve to Weland's copies, never code-harness's (ticket 0094)."""

from __future__ import annotations

import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))
