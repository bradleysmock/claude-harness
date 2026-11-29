"""The `gh` transport (ticket 0090): every call names its host and repository.

Writes are REST, reads are GraphQL. REST list endpoints were probed to lag a
create by six to eleven seconds; GraphQL did not. Bodies go on stdin, never in
the argument list."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from lib.storage.base import StorageError

TIMEOUT_SECONDS = 60
_RATE_ATTEMPTS = 4
_RATE_BASE_SECONDS = 5.0
_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*(:\d+)?")
_PART = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
_REPO = re.compile(rf"{_PART}/{_PART}")
_LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*(\[bot\])?")
_HTTP = re.compile(r"\(HTTP (\d{3})\)")
WRITERS = ("admin", "write")
#: The HTTP method that removes a resource.
_REMOVE = "DELETE"

_NODE = "body author{login} editor{login}"
ISSUES_QUERY = (
    "query HarnessIssues($owner:String!,$name:String!,$cursor:String){"
    "repository(owner:$owner,name:$name){issues(first:100,after:$cursor,"
    "orderBy:{field:CREATED_AT,direction:DESC}){pageInfo{hasNextPage endCursor} "
    f"nodes{{number {_NODE}}}}}}}}}"
)
ISSUE_QUERY = (
    "query HarnessIssue($owner:String!,$name:String!,$number:Int!,$cursor:String){"
    f"repository(owner:$owner,name:$name){{issue(number:$number){{number title state {_NODE} "
    "comments(first:100,after:$cursor){pageInfo{hasNextPage endCursor} "
    f"nodes{{fullDatabaseId {_NODE}}}}}}}}}}}"
)


class GhError(StorageError):
    """A `gh` call failed; the operation fails with it."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Item:
    """An issue body or a comment, with who wrote and last edited it."""

    id: int  # 0 for the issue body
    body: str
    author: str | None
    editor: str | None


@dataclass(frozen=True)
class Issue:
    number: int
    state: str  # "OPEN" | "CLOSED"
    body: Item
    comments: tuple[Item, ...]


@dataclass(frozen=True)
class IssueHead:
    number: int
    body: str
    author: str | None


def _login(node: dict, key: str) -> str | None:
    return (node.get(key) or {}).get("login")


class Gh:
    def __init__(
        self,
        host: str,
        repo: str,
        *,
        before_write: Callable[[], None] = lambda: None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(host, str) or not _HOST.fullmatch(host):
            raise StorageError(f"invalid GitHub host {host!r}")
        if not isinstance(repo, str) or not _REPO.fullmatch(repo) or ".." in repo:
            raise StorageError(f"invalid GitHub repository {repo!r}: expected owner/name")
        self.host, self.repo = host, repo
        self._before_write = before_write
        self._sleep = sleep
        self._writers: dict[str, bool] = {}

    # ── plumbing ──────────────────────────────────────────────────────────

    def _run(self, method: str, path: str, payload: dict | None) -> object:
        argv = ["gh", "api", "--hostname", self.host, "-X", method, path]
        if payload is not None:
            argv += ["--input", "-"]
        env = {k: v for k, v in os.environ.items() if k not in ("GH_HOST", "GH_REPO")}
        for attempt in range(_RATE_ATTEMPTS):
            try:
                proc = subprocess.run(
                    argv,
                    input=None if payload is None else json.dumps(payload),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=TIMEOUT_SECONDS,
                    env=env,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise GhError(f"gh {method} {path} timed out") from exc
            except (OSError, UnicodeDecodeError) as exc:
                raise GhError(f"cannot run gh: {exc}") from exc
            if proc.returncode == 0:
                break
            found = _HTTP.search(proc.stderr)
            status = int(found[1]) if found else None
            detail = (proc.stderr.strip() or proc.stdout.strip())[:400]
            limited = status in (403, 429) and "rate limit" in (proc.stdout + proc.stderr).lower()
            # A rate-limited request was rejected, so sending it again is safe.
            if limited and attempt < _RATE_ATTEMPTS - 1:
                self._sleep(_RATE_BASE_SECONDS * 2**attempt)
                continue
            raise GhError(f"gh {method} {path} failed: {detail}", status)
        if not proc.stdout.strip():
            return None
        try:
            return json.loads(proc.stdout)
        except ValueError as exc:
            raise GhError(f"gh {method} {path} returned something that is not JSON") from exc

    def _write(self, method: str, resource: str, payload: dict | None = None) -> object:
        self._before_write()
        return self._run(method, f"repos/{self.repo}/{resource}", payload)

    def _created(self, resource: str, payload: dict, key: str) -> int:
        """POST `resource` and return the new item's `key`."""
        data = self._write("POST", resource, payload)
        if not isinstance(data, dict) or not isinstance(data.get(key), int):
            raise GhError(f"gh POST {resource} returned no {key}")
        return data[key]

    def _query(self, query: str, variables: dict) -> dict:
        owner, name = self.repo.split("/")
        payload = {"query": query, "variables": {"owner": owner, "name": name, **variables}}
        data = self._run("POST", "graphql", payload)
        if not isinstance(data, dict) or data.get("errors"):
            raise GhError(f"GraphQL query on {self.repo} failed: {str(data)[:400]}")
        repository = (data.get("data") or {}).get("repository")
        if repository is None:
            raise GhError(f"cannot see the repository {self.repo}")
        return repository

    # ── reads ─────────────────────────────────────────────────────────────

    def issues(self) -> Iterator[IssueHead]:
        cursor = None
        while True:
            page = self._query(ISSUES_QUERY, {"cursor": cursor})["issues"]
            for node in page["nodes"]:
                yield IssueHead(node["number"], node["body"] or "", _login(node, "author"))
            if not page["pageInfo"]["hasNextPage"]:
                return
            cursor = page["pageInfo"]["endCursor"]

    def issue(self, number: int) -> Issue:
        cursor, comments = None, []
        while True:
            node = self._query(ISSUE_QUERY, {"number": int(number), "cursor": cursor})["issue"]
            if node is None:
                raise GhError(f"issue #{number} of {self.repo} does not exist", 404)
            page = node["comments"]
            comments += [
                Item(int(c["fullDatabaseId"]), c["body"] or "", _login(c, "author"), _login(c, "editor"))
                for c in page["nodes"]
            ]
            if not page["pageInfo"]["hasNextPage"]:
                break
            cursor = page["pageInfo"]["endCursor"]
        body = Item(0, node["body"] or "", _login(node, "author"), _login(node, "editor"))
        return Issue(node["number"], node["state"], body, tuple(comments))

    def permission(self, login: str) -> str:
        try:
            data = self._run("GET", f"repos/{self.repo}/collaborators/{login}/permission", None)
        except GhError as exc:
            if exc.status == 404:  # not a user
                return "none"
            raise
        return str(data.get("permission", "none")) if isinstance(data, dict) else "none"

    def is_writer(self, login: str | None) -> bool:
        if login is None or not _LOGIN.fullmatch(login):
            return False
        if login not in self._writers:
            self._writers[login] = self.permission(login) in WRITERS
        return self._writers[login]

    def repository(self) -> dict:
        data = self._run("GET", f"repos/{self.repo}", None)
        if not isinstance(data, dict):
            raise GhError(f"cannot read the repository {self.repo}")
        return data

    def visibility(self) -> str:
        """`private`, `internal`, or `public`; anything else is a failure."""
        found = self.repository().get("visibility")
        if found not in ("private", "internal", "public"):
            raise GhError(f"cannot determine the visibility of {self.repo}")
        return found

    # ── writes ────────────────────────────────────────────────────────────

    def create_issue(self, title: str, body: str) -> int:
        return self._created("issues", {"title": title[:256], "body": body}, "number")

    def update_issue(self, number: int, **fields: str) -> None:
        """The response is not evidence: an over-long body is "accepted" and
        dropped. Callers read back what they wrote."""
        self._write("PATCH", f"issues/{int(number)}", fields)

    def comment(self, number: int, body: str) -> int:
        return self._created(f"issues/{int(number)}/comments", {"body": body}, "id")

    def remove_comment(self, identifier: int) -> None:
        resource = f"issues/comments/{int(identifier)}"
        try:
            self._write(_REMOVE, resource)
        except GhError as exc:
            if exc.status != 404:  # already gone
                raise
