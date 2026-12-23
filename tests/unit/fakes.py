# MIT License
#
# Copyright (c) 2026 Roberto Leinardi
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#
"""A GitHub that lives in memory: one repository, its pull requests and what was written on them."""

from __future__ import annotations

from typing import Any

from reviewer.github import GitHubError

APP = "reviewer-app"
REPO = "owner/repo"
OWNER = "owner"
HERE = {"id": 1}
FORK = {"id": 2}


def pull(number: int = 7, head: str = "a" * 40, base: str = "main", **changes: Any) -> dict[str, Any]:
    repo = changes.pop("repo", HERE)
    values = {
        "number": number,
        "state": "open",
        "draft": False,
        "user": {"login": OWNER, "type": "User"},
        "head": {"sha": head, "repo": repo},
        "base": {"ref": base, "repo": HERE},
    }
    return {**values, **changes}


class FakeGitHub:
    def __init__(self, *pulls: dict[str, Any]) -> None:
        self.pulls = {item["number"]: item for item in pulls}
        self.permissions = {OWNER: "admin", "writer": "write", "reader": "read"}
        self.merge_bases: dict[tuple[str, str], str] = {}
        self.comments: list[dict[str, Any]] = []
        self.reviews: list[dict[str, Any]] = []
        self.threads: list[dict[str, Any]] = []
        self.resolved: list[str] = []
        self.hidden: list[str] = []
        self.refuse_review = 0
        # Refuses only reviews with inline comments, as for a line that is not in the diff.
        self.refuse_inline = 0
        self.inline: list[dict[str, Any]] = []
        self.reactions: list[dict[str, Any]] = []

    def get(self, path: str) -> Any:
        kind, *rest = path.split("?", maxsplit=1)[0].split("/")
        if kind == "pulls":
            return self.pulls[int(rest[0])]
        if kind == "compare":
            base, head = rest[0].split("...")
            return {"merge_base_commit": {"sha": self.merge_bases.get((base, head), "m" * 40)}}
        if kind == "collaborators":
            if rest[0] not in self.permissions:
                raise GitHubError(404, "Not Found")
            return {"permission": self.permissions[rest[0]]}
        if kind == "issues" and rest[1] == "reactions":
            return self.reactions
        raise AssertionError(path)

    def post(self, path: str, body: dict[str, Any]) -> Any:
        if path.endswith("/reviews"):
            if self.refuse_review:
                raise GitHubError(self.refuse_review, "refused")
            if self.refuse_inline and body["comments"]:
                raise GitHubError(self.refuse_inline, "refused")
            self.inline = body["comments"]
            for comment in body["comments"]:
                self.threads.append(self.thread(f"thread-{len(self.threads) + 1}", comment["body"]))
            return self.write(self.reviews, body["body"], commit=body["commit_id"], event=body["event"])
        if path.endswith("/comments"):
            return self.write(self.comments, body["body"])
        if path.endswith("/reactions"):
            self.reactions.append({"id": len(self.reactions) + 1, "content": body["content"], "user": {"login": f"{APP}[bot]"}})
            return self.reactions[-1]
        raise AssertionError(path)

    def delete(self, path: str) -> Any:
        self.reactions = [item for item in self.reactions if item["id"] != int(path.rsplit("/", 1)[1])]

    def patch(self, path: str, body: dict[str, Any]) -> Any:
        note = next(note for note in self.comments if note["databaseId"] == int(path.rsplit("/", 1)[1]))
        note |= {"body": body["body"], "editor": self.actor(APP)}
        return note

    def graphql(self, query: str, variables: dict[str, Any]) -> Any:
        if "minimizeComment" in query:
            self.hidden.append(variables["id"])
            for note in [*self.comments, *self.reviews]:
                note["isMinimized"] |= note["id"] == variables["id"]
            return {}
        if query.startswith("mutation"):
            self.resolved.append(variables["id"])
            return {}
        names = {"comments(first: $size": self.comments, "reviews(first: $size": self.reviews, "reviewThreads(": self.threads}
        name, nodes = next((key.split("(")[0], value) for key, value in names.items() if key in query)
        # Two per page, so that every test with more notes also covers paging.
        first = int(variables["after"] or 0)
        info = {"hasNextPage": first + 2 < len(nodes), "endCursor": str(first + 2)}
        return {"repository": {"pullRequest": {name: {"pageInfo": info, "nodes": nodes[first : first + 2]}}}}

    def thread(self, name: str, body: str, *replies: dict[str, Any], author: dict[str, str] | None = None) -> dict[str, Any]:
        first = {"body": body, "author": author or self.actor(APP), "editor": None}
        return {"id": name, "isResolved": False, "comments": {"nodes": [first, *replies]}}

    def reply(self, login: str, body: str) -> dict[str, Any]:
        return {"body": body, "author": self.actor(login, "User"), "editor": None}

    @staticmethod
    def actor(login: str, kind: str = "Bot") -> dict[str, str]:
        return {"__typename": kind, "login": login}

    def write(self, where: list[dict[str, Any]], body: str, author: dict[str, str] | None = None, **more: Any) -> dict[str, Any]:
        number = 1000 + len(self.comments) + len(self.reviews)
        url = f"https://github.test/{number}"
        note = {
            "id": f"node-{number}",
            "isMinimized": False,
            "databaseId": number,
            "url": url,
            "html_url": url,
            "body": body,
            "author": author or self.actor(APP),
            "editor": None,
            **more,
        }
        where.append(note)
        return note
