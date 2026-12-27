"""Ticket 0106 FR-11/FR-12: commands call plugin scripts by the plugin root, the
scripts are committed executable, and unfreezing is the lead's."""
from __future__ import annotations

import re
import subprocess

from net_support import PLUGIN

COMMANDS = PLUGIN / "commands"


def test_no_command_calls_a_script_by_a_relative_path() -> None:
    for command in COMMANDS.glob("*.md"):
        text = command.read_text()
        for match in re.finditer(r"scripts/[\w.-]+\.(?:sh|py)", text):
            before = text[max(0, match.start() - 22):match.start()]
            assert before.endswith("${CLAUDE_PLUGIN_ROOT}/"), (command.name, match.group(0))


def test_every_script_is_committed_executable() -> None:
    listing = subprocess.run(["git", "-C", str(PLUGIN), "ls-files", "-s", "scripts"],
                             capture_output=True, text=True, check=True).stdout
    modes = {line.split("\t")[1]: line.split()[0] for line in listing.splitlines()}
    scripts = [p for p in modes if p.endswith((".sh", ".py"))]
    assert scripts
    assert {p: modes[p] for p in scripts if modes[p] != "100755"} == {}


def test_unfreezing_is_not_model_invocable() -> None:
    text = (COMMANDS / "unfreeze-net.md").read_text()
    assert "disable-model-invocation: true" in text.split("---")[1]
    assert '"${CLAUDE_PLUGIN_ROOT}/scripts/unfreeze-net.sh"' in text
