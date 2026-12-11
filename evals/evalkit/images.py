"""Build (or reuse) the agent and grader images, tagged by content hash."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

from .sandbox import EVALS_ROOT, docker

DOCKER_DIR = EVALS_ROOT / "docker"
VENV_TARGET = "/opt/harness-venv"
_PROXY_ARGS = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")


def _digest(*parts: bytes) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(len(part).to_bytes(8, "big") + part)
    return h.hexdigest()[:12]


def _image_exists(tag: str) -> bool:
    return docker("image", "inspect", tag, check=False).returncode == 0


def _build(tag: str, dockerfile: Path, context: Path, build_args: dict[str, str]) -> str:
    if _image_exists(tag):
        return tag
    args = ["build", "-t", tag, "-f", str(dockerfile)]
    for key, value in build_args.items():
        args += ["--build-arg", f"{key}={value}"]
    for key in _PROXY_ARGS:
        if os.environ.get(key):
            args += ["--build-arg", key]
    docker(*args, str(context), timeout=1800)
    return tag


def revision_requirements(revision_dir: Path, plugins: tuple[str, ...]) -> str:
    texts = []
    for plugin in plugins:
        req = revision_dir / plugin / "requirements.txt"
        if req.is_file():
            texts.append(req.read_text())
    return "\n".join(texts)


def link_plugin_venvs(revision_dir: Path, plugins: tuple[str, ...]) -> None:
    """Point each Python plugin's `.venv` at the image's pre-built venv."""
    for plugin in plugins:
        root = revision_dir / plugin
        if (root / "requirements.txt").is_file() and not (root / ".venv").exists():
            (root / ".venv").symlink_to(VENV_TARGET)


def agent_image(requirements: str, cli_version: str) -> str:
    dockerfile = DOCKER_DIR / "agent.Dockerfile"
    tag = "evals-agent:" + _digest(dockerfile.read_bytes(), requirements.encode(), cli_version.encode())
    with tempfile.TemporaryDirectory() as tmp:
        context = Path(tmp)
        (context / "requirements.txt").write_text(requirements)
        return _build(tag, dockerfile, context, {"CLAUDE_CODE_VERSION": cli_version})


def grader_image() -> str:
    dockerfile = DOCKER_DIR / "grader.Dockerfile"
    tag = "evals-grader:" + _digest(dockerfile.read_bytes())
    with tempfile.TemporaryDirectory() as tmp:
        return _build(tag, dockerfile, Path(tmp), {})
