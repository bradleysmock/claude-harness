"""Docker isolation for agent runs (FR-1).

Each run gets its own container that can see exactly two host paths: a copy of
the task fixture (`/work`) and the stripped harness revision (`/harness`,
read-only). It runs as an unprivileged user with every capability dropped, on
an internal network whose only way out is an egress proxy that forwards
CONNECT to an allowlist of model-API hosts. The lead's git config, GitHub
credentials, SSH keys and the source repository are never mounted, and the
only secret passed in is the model credential named in `credential_env`.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

SANDBOX_USER = "1000:1000"
WORK_MOUNT = "/work"
HARNESS_MOUNT = "/harness"
PROXY_PORT = 3128
EVALS_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_ALLOWED_HOSTS = ("api.anthropic.com",)
DEFAULT_CREDENTIAL_ENV = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")


class SandboxError(RuntimeError):
    """The sandbox itself failed; the run is an infrastructure error."""


@dataclass(frozen=True)
class ExecResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False


class RunSession(Protocol):
    def exec(self, argv: Sequence[str], timeout_s: float) -> ExecResult: ...


class Sandbox(Protocol):
    def run_session(
        self, workspace: Path, harness_dir: Path, image: str
    ) -> AbstractContextManager[RunSession]:
        """Yield a session bound to one run's workspace; tear it down on exit."""
        ...


def docker(*args: str, timeout: float = 120, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            ["docker", *args], capture_output=True, text=True, timeout=timeout
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SandboxError(f"docker {args[0]}: {exc}") from exc
    if check and proc.returncode != 0:
        raise SandboxError(f"docker {' '.join(args[:2])}: {proc.stderr.strip()}")
    return proc


def docker_available() -> bool:
    try:
        return docker("info", timeout=20, check=False).returncode == 0
    except SandboxError:
        return False


def make_world_writable(root: Path) -> None:
    """Let the unprivileged sandbox user write a host-owned tree."""
    for path in [root, *root.rglob("*")]:
        if not path.is_symlink():
            path.chmod(path.stat().st_mode | 0o777 if path.is_dir() else path.stat().st_mode | 0o666)


@dataclass
class DockerRunSession:
    container: str

    def exec(self, argv: Sequence[str], timeout_s: float) -> ExecResult:
        try:
            proc = subprocess.run(
                ["docker", "exec", self.container, *argv],
                capture_output=True,
                text=True,
                timeout=max(timeout_s, 1),
            )
        except subprocess.TimeoutExpired as exc:
            docker("kill", self.container, check=False)
            return ExecResult(124, _text(exc.stdout), _text(exc.stderr), timed_out=True)
        return ExecResult(proc.returncode, proc.stdout, proc.stderr)


def _text(value: bytes | str | None) -> str:
    if value is None:
        return ""
    return value.decode(errors="replace") if isinstance(value, bytes) else value


@dataclass
class DockerSandbox:
    """One network and egress proxy per eval session, one container per run.

    Use as a context manager: entering creates the network and proxy, leaving
    removes them.
    """

    allowed_hosts: Sequence[str] = DEFAULT_ALLOWED_HOSTS
    credential_env: Sequence[str] = DEFAULT_CREDENTIAL_ENV
    proxy_image: str = "python:3.12-slim"
    memory: str = "4g"
    pids_limit: int = 1024
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)
    _tag: str = field(default_factory=lambda: secrets.token_hex(4))

    @property
    def network(self) -> str:
        return f"evals-{self._tag}-net"

    @property
    def proxy_name(self) -> str:
        return f"evals-{self._tag}-egress"

    def __enter__(self) -> DockerSandbox:
        docker("network", "create", "--internal", self.network)
        try:
            self._start_proxy()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *_exc: object) -> None:
        docker("rm", "-f", self.proxy_name, check=False)
        docker("network", "rm", self.network, check=False)

    def _start_proxy(self) -> None:
        upstream = self.environ.get("EVALS_UPSTREAM_PROXY", "")
        docker(
            "run", "-d", "--name", self.proxy_name,
            "--network", self.network,
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--user", SANDBOX_USER, "--read-only",
            "-v", f"{EVALS_ROOT / 'sandbox'}:/proxy:ro",
            "-e", f"ALLOWED_HOSTS={','.join(self.allowed_hosts)}",
            "-e", f"UPSTREAM_PROXY={upstream}",
            "-e", f"PORT={PROXY_PORT}",
            self.proxy_image, "python", "/proxy/egress_proxy.py",
        )
        # The proxy alone also sits on the default bridge, so it can reach out.
        docker("network", "connect", "bridge", self.proxy_name)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            logs = docker("logs", self.proxy_name, check=False)
            if "listening" in logs.stdout + logs.stderr:
                return
            time.sleep(0.2)
        raise SandboxError("egress proxy did not start")

    def _credential_args(self) -> list[str]:
        args: list[str] = []
        for name in self.credential_env:
            if self.environ.get(name):
                # `-e NAME` copies the value from docker's own environment,
                # so the secret never appears in a command line.
                args += ["-e", name]
        return args

    @contextmanager
    def run_session(self, workspace: Path, harness_dir: Path, image: str) -> Iterator[RunSession]:
        name = f"evals-{self._tag}-{secrets.token_hex(4)}"
        make_world_writable(workspace)
        proxy_url = f"http://{self.proxy_name}:{PROXY_PORT}"
        env_args = [
            "-e", "HOME=/home/agent",
            "-e", f"HTTPS_PROXY={proxy_url}", "-e", f"HTTP_PROXY={proxy_url}",
            "-e", f"https_proxy={proxy_url}", "-e", f"http_proxy={proxy_url}",
            "-e", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1",
            "-e", "DISABLE_AUTOUPDATER=1",
            "-e", "GIT_CONFIG_COUNT=1",
            "-e", "GIT_CONFIG_KEY_0=safe.directory", "-e", "GIT_CONFIG_VALUE_0=*",
        ]
        subprocess_env = {k: v for k, v in self.environ.items() if k in self.credential_env}
        cmd = [
            "docker", "run", "-d", "--name", name,
            "--network", self.network,
            "--user", SANDBOX_USER,
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", str(self.pids_limit), "--memory", self.memory,
            "--tmpfs", "/home/agent:uid=1000,gid=1000,mode=0700",
            "--tmpfs", "/tmp:mode=1777",
            "-v", f"{workspace.resolve()}:{WORK_MOUNT}",
            "-v", f"{harness_dir.resolve()}:{HARNESS_MOUNT}:ro",
            "-w", WORK_MOUNT,
            *env_args, *self._credential_args(),
            image, "sleep", "infinity",
        ]
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=120,
            env={**os.environ, **subprocess_env},
        )
        if proc.returncode != 0:
            raise SandboxError(f"could not start run container: {proc.stderr.strip()}")
        try:
            yield DockerRunSession(name)
        finally:
            docker("rm", "-f", name, check=False)
