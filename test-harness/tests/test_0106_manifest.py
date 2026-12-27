"""Ticket 0106 FR-6: the one test-harness manifest parser, on the same cases as
code-harness's ``gates/frozen_net.parse_manifest``."""
from __future__ import annotations

from pathlib import Path

import frozen_net_manifest as fnm
import pytest

SHA = "0" * 64


def test_entries_resolve_under_the_project(tmp_path: Path) -> None:
    (tmp_path / "t.py").write_text("x")
    text = f"# format: frozen-net/1\n# a comment\n\n{tmp_path / 't.py'}\t{SHA}\n"
    assert fnm.parse(text, tmp_path) == [((tmp_path / "t.py").resolve(), SHA)]


def test_no_format_line_is_v1(tmp_path: Path) -> None:
    assert fnm.parse(f"{tmp_path / 'a.py'}\t{SHA}\n", tmp_path)[0][1] == SHA


@pytest.mark.parametrize(("body", "problem"), [
    ("not a valid line\n", "entry must be"),
    ("/etc/passwd\t" + SHA + "\n", "outside the project"),
    ("relative/path.py\t" + SHA + "\n", "entry must be"),
    ("{p}\t" + "0" * 63 + "\n", "entry must be"),
    ("{p}\t" + "A" * 64 + "\n", "entry must be"),
    ("{p}\t" + SHA + "\n{p}\t" + SHA + "\n", "duplicate path"),
    ("# format: frozen-net/2\n", "a second, different format line"),
])
def test_bad_manifests_are_refused(tmp_path: Path, body: str, problem: str) -> None:
    text = "# format: frozen-net/1\n" + body.replace("{p}", str(tmp_path / "a.py"))
    with pytest.raises(fnm.ManifestError, match=problem):
        fnm.parse(text, tmp_path)


def test_two_spellings_of_one_file_are_a_duplicate(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    text = f"{tmp_path / 'a.py'}\t{SHA}\n{tmp_path / 'sub' / '..' / 'a.py'}\t{SHA}\n"
    with pytest.raises(fnm.ManifestError, match="listed twice"):
        fnm.parse(text, tmp_path)


def test_an_unknown_format_is_refused(tmp_path: Path) -> None:
    with pytest.raises(fnm.ManifestError, match="unknown manifest format"):
        fnm.parse("# format: frozen-net/2\n", tmp_path)


def test_an_undecodable_manifest_is_refused(tmp_path: Path) -> None:
    manifest = tmp_path / ".test-harness" / "frozen-net.txt"
    manifest.parent.mkdir()
    manifest.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(fnm.ManifestError, match="cannot be read"):
        fnm.read(manifest)


def test_render_round_trips(tmp_path: Path) -> None:
    entries = [((tmp_path / "a.py").resolve(), SHA), ((tmp_path / "b c.py").resolve(), "1" * 64)]
    assert fnm.parse(fnm.render(entries), tmp_path) == entries
