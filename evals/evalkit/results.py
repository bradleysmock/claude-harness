"""On-disk layout of one eval session: manifest.json plus runs.jsonl.

Records are appended as each run finishes, so an interrupted session still
leaves every completed run scoreable.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .model import RunRecord

MANIFEST = "manifest.json"
RUNS = "runs.jsonl"


class SessionWriter:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def write_manifest(self, manifest: dict[str, Any]) -> None:
        tmp = self.root / (MANIFEST + ".tmp")
        tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        tmp.replace(self.root / MANIFEST)

    def append(self, record: RunRecord) -> None:
        with (self.root / RUNS).open("a") as fh:
            fh.write(json.dumps(record.to_json(), sort_keys=True) + "\n")


def load_session(root: Path) -> tuple[dict[str, Any], list[RunRecord]]:
    manifest = json.loads((root / MANIFEST).read_text())
    runs_path = root / RUNS
    records = (
        [RunRecord.from_json(json.loads(line)) for line in runs_path.read_text().splitlines() if line]
        if runs_path.exists()
        else []
    )
    return manifest, records
