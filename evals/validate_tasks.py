#!/usr/bin/env python3
"""Thin entry point; see evalkit/cli.py and README.md."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evalkit.cli import validate_main  # noqa: E402

if __name__ == "__main__":
    sys.exit(validate_main())
