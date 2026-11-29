#!/usr/bin/env python3
"""A stand-in for the `gh` CLI, for ticket 0090's tests.

It reproduces what the real API did when probed (see `fixtures/gh/`): bodies are
stored byte for byte, a blank body is a 422, NUL is altered, an over-long
comment is a 422, an over-long issue PATCH reports success and stores nothing,
and titles are capped at 256 characters.

State is one JSON file named by `FAKE_GH_STATE`. Faults are listed in
`state["faults"]`: `{"match": "POST comments", "kind": "fail" | "lose" |
"rate-limit", "skip": 0, "times": 1}` where `lose` applies the write and then
fails the call.
"""
from __future__ import annotations

import json
import os
import re
import sys

MAX_BYTES = 262144
PAGE = 2  # small, so every caller has to paginate


class Fail(Exception):
    def __init__(self, status: int, message: str) -> None:
        self.status, self.message = status, message


def load() -> dict:
    with open(os.environ["FAKE_GH_STATE"], encoding="utf-8") as handle:
        return json.load(handle)


def save(state: dict) -> None:
    path = os.environ["FAKE_GH_STATE"]
    with open(path + ".tmp", "w", encoding="utf-8") as handle:
        json.dump(state, handle)
    os.replace(path + ".tmp", path)


def clean(body: str) -> str:
    if not body.strip():
        raise Fail(422, "Body cannot be blank")
    return body.replace("\x00", "^@")


def node(item: dict) -> dict:
    return {
        "author": {"login": item["author"]},
        "editor": {"login": item["editor"]} if item.get("editor") else None,
        "body": item["body"],
    }


def page(items: list, cursor: str | None) -> tuple[list, dict]:
    start = int(cursor or 0)
    end = start + PAGE
    return items[start:end], {"hasNextPage": end < len(items), "endCursor": str(end)}


def graphql(state: dict, payload: dict) -> dict:
    query, variables = payload["query"], payload["variables"]
    full = f"{variables['owner']}/{variables['name']}"
    repo = state["repos"].get(full)
    if repo is None:
        raise Fail(200, f"Could not resolve to a Repository with the name '{full}'.")
    issues = repo["issues"]
    if "HarnessIssues" in query:
        lagging = state.get("hidden_from_search", [])  # created, not yet listed
        ordered = sorted(
            (i for i in issues.values() if i["number"] not in lagging), key=lambda i: -i["number"]
        )
        found, info = page(ordered, variables.get("cursor"))
        nodes = [{"number": i["number"], **node(i)} for i in found]
        return {"data": {"repository": {"issues": {"pageInfo": info, "nodes": nodes}}}}
    issue = issues.get(str(variables["number"]))
    if issue is None:
        raise Fail(200, "Could not resolve to an Issue with the number.")
    comments = sorted(
        (c for c in repo["comments"].values() if c["issue"] == issue["number"]),
        key=lambda c: c["id"],
    )
    found, info = page(comments, variables.get("cursor"))
    nodes = [{"fullDatabaseId": str(c["id"]), **node(c)} for c in found]
    return {"data": {"repository": {"issue": {
        "number": issue["number"], "title": issue["title"], "state": issue["state"].upper(),
        **node(issue), "comments": {"pageInfo": info, "nodes": nodes},
    }}}}


def rest(state: dict, method: str, path: str, payload: dict) -> object:
    match = re.fullmatch(r"repos/([^/]+/[^/]+)(?:/(.*))?", path)
    if not match or match[1] not in state["repos"]:
        raise Fail(404, "Not Found")
    repo, rest_path = state["repos"][match[1]], match[2] or ""
    if method == "GET" and not rest_path:
        return {k: repo[k] for k in ("private", "visibility", "has_issues") if k in repo}
    user = re.fullmatch(r"collaborators/([^/]+)/permission", rest_path)
    if method == "GET" and user:
        if user[1] in state.get("ghosts", []):
            raise Fail(404, f"{user[1]} is not a user")
        return {"permission": repo["permissions"].get(user[1], "none")}
    viewer = state["viewer"]
    if method == "POST" and rest_path == "issues":
        if len(payload["title"]) > 256:
            raise Fail(422, "title is too long (maximum is 256 characters)")
        body = clean(payload.get("body", ""))
        if len(body.encode()) > MAX_BYTES:
            raise Fail(422, "Body is too long (maximum is 65536 characters)")
        state["next_issue"] += 1
        number = state["next_issue"]
        repo["issues"][str(number)] = {
            "number": number, "title": payload["title"], "body": body,
            "state": "open", "author": viewer,
        }
        return {"number": number}
    issue_path = re.fullmatch(r"issues/(\d+)", rest_path)
    if method == "PATCH" and issue_path:
        issue = repo["issues"].get(issue_path[1])
        if issue is None:
            raise Fail(404, "Not Found")
        for key in ("title", "state", "state_reason"):
            if key in payload:
                issue[key] = payload[key]
        if "body" in payload:
            body = clean(payload["body"])
            if len(body.encode()) <= MAX_BYTES:  # else: "200 OK", nothing stored
                issue["body"], issue["editor"] = body, viewer
        return {"number": issue["number"], **{k: payload[k] for k in payload}}
    create = re.fullmatch(r"issues/(\d+)/comments", rest_path)
    if method == "POST" and create:
        body = clean(payload["body"])
        if len(body.encode()) > MAX_BYTES:
            raise Fail(422, "Body is too long (maximum is 65536 characters)")
        state["next_comment"] += 1
        identifier = state["next_comment"]
        repo["comments"][str(identifier)] = {
            "id": identifier, "issue": int(create[1]), "body": body, "author": viewer,
        }
        return {"id": identifier}
    comment = re.fullmatch(r"issues/comments/(\d+)", rest_path)
    if comment:
        found = repo["comments"].get(comment[1])
        if found is None:
            raise Fail(404, "Not Found")
        if method == "DELETE":
            del repo["comments"][comment[1]]
            return None
        if method == "PATCH":
            found["body"], found["editor"] = clean(payload["body"]), viewer
            return {"id": found["id"]}
    raise Fail(404, "Not Found")


def label(method: str, path: str) -> str:
    kind = "comments" if "comments" in path else "issues" if "issues" in path else path
    return f"{method} {kind}"


def fault(state: dict, name: str) -> str | None:
    for item in state.get("faults", []):
        if item["match"] != name:
            continue
        if item.get("skip", 0) > 0:
            item["skip"] -= 1
            continue
        if item.get("times", 1) > 0:
            item["times"] = item.get("times", 1) - 1
            return item["kind"]
    return None


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "api":
        sys.stderr.write("fake gh: only `api` is supported\n")
        return 1
    method, path, host, data = "GET", None, None, False
    rest_args = iter(argv[1:])
    for arg in rest_args:
        if arg == "--hostname":
            host = next(rest_args)
        elif arg == "-X":
            method = next(rest_args)
        elif arg == "--input":
            next(rest_args)
            data = True
        else:
            path = arg
    payload = json.loads(sys.stdin.read()) if data else {}
    if path is None:
        sys.stderr.write("fake gh: no path\n")
        return 1
    state = load()
    name = "POST graphql" if path == "graphql" else label(method, path)
    state.setdefault("calls", []).append({"host": host, "method": method, "path": path, "argv": argv})
    kind = fault(state, name)
    try:
        if host != state["host"]:
            raise Fail(401, "unknown host")
        if kind == "fail":
            raise Fail(502, "Server Error")
        if kind == "rate-limit":
            raise Fail(403, "API rate limit exceeded")
        result = graphql(state, payload) if path == "graphql" else rest(state, method, path, payload)
        if kind == "lose":
            save(state)
            raise Fail(502, "Server Error")
    except Fail as failure:
        save(state)
        sys.stdout.write(json.dumps({"message": failure.message, "status": str(failure.status)}))
        sys.stderr.write(f"gh: {failure.message} (HTTP {failure.status})\n")
        return 1
    save(state)
    if result is not None:
        sys.stdout.write(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
