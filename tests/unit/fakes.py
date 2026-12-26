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

import base64
import json
import urllib.parse
from collections.abc import Callable
from typing import Any

from reviewer import ledger, render
from reviewer.bundle import Meta
from reviewer.contract import Answer
from reviewer.github import GitHubError
from reviewer.identity import Identity
from reviewer.settings import ON, Settings

APP = "reviewer-app"
APP_ID = 77
REPO = "owner/repo"
OWNER = "owner"
HERE = {"id": 1}
# The settings with approvals on, as the file and as a job gets them, and what makes a review count.
APPROVING = json.dumps({"approve": True})
RULES = Settings(approve=ON)
BASIS = RULES.basis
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


def summary_of(answer: Answer, meta: Meta, *, inline: bool = True, remark: str = "") -> str:
    """The summary after a first round with this answer. inline: the conversations are there."""
    known = ledger.numbered(answer, 1)
    found = render.shown(known)
    report = ledger.Report.of(known, meta, remark=remark, more_nits=len(known.findings) - len(found))
    done = ledger.Round(1, Identity("a" * 40, "main", "m" * 40), is_full=True, is_refused=bool(meta.wrong_pins or meta.wrong_settings), report=report)
    links = {finding.id: f"https://github.test/{finding.id}" for finding in found if finding.is_inline and inline}
    return render.summary(ledger.after(None, done, known, found), links)


class FakeGitHub:
    def __init__(self, *pulls: dict[str, Any]) -> None:
        self.pulls = {item["number"]: item for item in pulls}
        # On the default branch. outage is the answer to whoever asks for one of them.
        self.files: dict[str, str] = {}
        self.outage = 0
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
        # Those on comments, by the ID of the comment.
        self.comment_reactions: dict[int, list[dict[str, Any]]] = {}
        # Seconds. Every change takes one.
        self.clock = 0
        self.checks: list[dict[str, Any]] = []
        # Other repositories: the answer by path, without the query.
        self.others: dict[str, Any] = {}
        self.rules: dict[str, list[dict[str, Any]]] = {}
        # Called after each change, for what happens at the same time.
        self.messages = ["x"]
        self.written = -1
        self.on_write: Callable[[str], None] = lambda path: None
        # Called before each read of the REST API.
        self.on_read: Callable[[str], None] = lambda path: None
        # The branches that somebody has deleted.
        self.gone: set[str] = set()

    @property
    def summary(self) -> str:
        """The newest summary, with its hidden data."""
        return next(str(note["body"]) for note in reversed(self.comments) if '"kind": "ledger"' in note["body"])

    def get(self, path: str) -> Any:
        self.on_read(path)
        if path.startswith("/"):
            asked = dict(urllib.parse.parse_qsl(path.partition("?")[2]))
            found = self._other(path.partition("?")[0])
            return self.page(found, asked) if "page" in asked else found
        kind, *rest = path.split("?", maxsplit=1)[0].split("/")
        asked = dict(urllib.parse.parse_qsl(path.partition("?")[2]))
        if kind == "pulls":
            return self._pulls(rest, asked)

        if kind in ("rules", "commits"):
            return self._protection(kind, rest, asked)

        if kind in ("contents", "compare", "git"):
            return self._code(kind, rest)
        if kind == "collaborators":
            if rest[0] not in self.permissions:
                raise GitHubError(404, "Not Found")
            return {"permission": self.permissions[rest[0]]}
        if kind == "issues":
            return self._issue(rest, asked)
        raise AssertionError(path)

    def _issue(self, rest: list[str], asked: dict[str, str]) -> Any:
        if rest[0] != "comments":
            return self.reactions
        note = self._comment(int(rest[1]))
        return self.page(self.comment_reactions.get(note["id"], []), asked) if rest[2:] else note

    def _code(self, kind: str, rest: list[str]) -> dict[str, Any]:
        if kind == "compare":
            base, head = rest[0].split("...")
            if urllib.parse.unquote(base) in self.gone:
                raise GitHubError(404, "Not Found")
            return {"merge_base_commit": {"sha": self.merge_bases.get((base, head), "m" * 40)}}
        path = "/".join(rest)
        if kind == "git":
            branch = urllib.parse.unquote(path.removeprefix("ref/heads/"))
            if branch in self.gone:
                raise GitHubError(404, "Not Found")
            return {"ref": f"refs/heads/{branch}"}
        if self.outage or path not in self.files:
            raise GitHubError(self.outage or 404, "Not Found")
        raw = self.files[path].encode()
        return {"type": "file", "size": len(raw), "content": base64.b64encode(raw).decode()}

    def _comment(self, number: int) -> dict[str, Any]:
        """A comment as the REST API gives it. All of them are on the one pull request."""
        for note in self.comments:
            if note["databaseId"] == number:
                user = {"login": f"{note['author']['login']}[bot]", "type": "Bot"}
                if note["author"]["__typename"] != "Bot":
                    user = {"login": note["author"]["login"], "type": "User"}
                return {"id": number, "body": note["body"], "user": user, "issue_url": "https://api.github.test/repos/owner/repo/issues/7"}
        raise GitHubError(404, "Not Found")

    def _other(self, path: str) -> Any:
        if path not in self.others:
            raise GitHubError(404, "Not Found")
        return self.others[path]

    def _protection(self, kind: str, rest: list[str], asked: dict[str, str]) -> Any:
        if kind == "rules":
            return self.page(self.rules.get(urllib.parse.unquote(rest[1]), []), asked)
        return {"check_runs": [run for run in self.checks if run["head_sha"] == rest[0] and run["name"] == asked["check_name"]]}

    def _pulls(self, rest: list[str], asked: dict[str, str]) -> Any:
        if not rest:
            if asked.get("state") == "all":
                return self.page(list(self.pulls.values()), asked)
            return self.page([item for item in self.pulls.values() if item["state"] == "open" and item["base"]["ref"] == asked["base"]], asked)
        if rest[1:2] == ["reviews"] and rest[2:]:
            return next(self.rest(item) for item in self.reviews if item["databaseId"] == int(rest[2]))
        if rest[1:] == ["reviews"]:
            return self.page([self.rest(item) for item in self.reviews if item["pr"] == int(rest[0])], asked)
        return [{"commit": {"message": text}} for text in self.messages] if rest[1:] == ["commits"] else self.pulls[int(rest[0])]

    @staticmethod
    def page(items: list[Any], asked: dict[str, str]) -> list[Any]:
        size, number = int(asked["per_page"]), int(asked["page"])
        return items[size * (number - 1) : size * number]

    @staticmethod
    def rest(review: dict[str, Any]) -> dict[str, Any]:
        """A review as the REST API gives it."""
        author = review["author"]
        login = f"{author['login']}[bot]" if author["__typename"] == "Bot" else author["login"]
        return {"id": review["databaseId"], "state": review["state"], "body": review["body"], "user": {"login": login}}

    def post(self, path: str, body: dict[str, Any]) -> Any:
        answer = self._post(path, body)
        self.on_write(path)
        return answer

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        if path == "check-runs":
            self.checks.append({"conclusion": None, **body, "id": len(self.checks) + 1, "app": {"id": APP_ID, "slug": APP}})
            return self.checks[-1]
        if path.endswith("/reviews"):
            if self.refuse_review:
                raise GitHubError(self.refuse_review, "refused")
            if self.refuse_inline and body["comments"]:
                raise GitHubError(self.refuse_inline, "refused")
            self.inline = body["comments"]
            for comment in body["comments"]:
                self.threads.append(self.thread(f"thread-{len(self.threads) + 1}", comment["body"]))
            state = {"APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED", "COMMENT": "COMMENTED"}[body["event"]]
            pr = int(path.split("/")[1])
            if body["event"] != "COMMENT" and self.pulls[pr]["user"]["login"] == f"{APP}[bot]":
                raise GitHubError(422, "Can not approve or request changes on your own pull request")
            note = self.write(self.reviews, body["body"], commit=body["commit_id"], event=body["event"], state=state, pr=pr)
            return {**self.rest(note), "html_url": note["html_url"]}
        if path.endswith("/comments"):
            note = self.write(self.comments, body["body"])
            return {**note, "id": note["databaseId"]}
        if path.startswith("issues/comments/") and path.endswith("/reactions"):
            number = self._comment(int(path.split("/")[2]))["id"]
            self.comment_reactions.setdefault(number, []).append({"content": body["content"], "user": {"login": f"{APP}[bot]"}})
            return self.comment_reactions[number][-1]
        if path.endswith("/reactions"):
            self.reactions.append({"id": len(self.reactions) + 1, "content": body["content"], "user": {"login": f"{APP}[bot]"}})
            return self.reactions[-1]
        raise AssertionError(path)

    def delete(self, path: str) -> Any:
        self.reactions = [item for item in self.reactions if item["id"] != int(path.rsplit("/", 1)[1])]

    def put(self, path: str, body: dict[str, Any]) -> Any:
        if not path.endswith("/dismissals"):
            [review] = [item for item in self.reviews if path == f"pulls/{item['pr']}/reviews/{item['databaseId']}"]
            review |= {"body": body["body"], "editor": self.actor(APP)}
            self.on_write(path)
            return
        assert body["event"] == "DISMISS"
        [review] = [item for item in self.reviews if path == f"pulls/{item['pr']}/reviews/{item['databaseId']}/dismissals"]
        if review["state"] not in ("APPROVED", "CHANGES_REQUESTED"):
            raise GitHubError(422, "Can not dismiss a dismissed pull request review")
        review |= {"state": "DISMISSED", "reason": body["message"]}

    def patch(self, path: str, body: dict[str, Any]) -> Any:
        if path.startswith("check-runs/"):
            [run] = [run for run in self.checks if path == f"check-runs/{run['id']}"]
            # As GitHub does it: a finished run stays finished.
            run |= {**body, "status": "completed"} if run["conclusion"] else body
            self.on_write(path)
            return run
        note = next(note for note in self.comments if note["databaseId"] == int(path.rsplit("/", 1)[1]))
        note |= {"body": body["body"], "editor": self.actor(APP), "updatedAt": self.time()}
        self.on_write(path)
        return {**note, "id": note["databaseId"]}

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
        first = {"body": body, "author": author or self.actor(APP), "editor": None, "url": f"https://github.test/{name}"}
        return {"id": name, "isResolved": False, "comments": {"nodes": [first, *replies]}}

    def reply(self, login: str, body: str) -> dict[str, Any]:
        return {"body": body, "author": self.actor(login, "User"), "editor": None}

    @staticmethod
    def actor(login: str, kind: str = "Bot") -> dict[str, str]:
        return {"__typename": kind, "login": login}

    def time(self) -> str:
        self.clock += 1
        return f"2026-01-01T{self.clock // 3600:02}:{self.clock // 60 % 60:02}:{self.clock % 60:02}Z"

    def write(self, where: list[dict[str, Any]], body: str, author: dict[str, str] | None = None, **more: Any) -> dict[str, Any]:
        self.written += 1
        number = 1000 + self.written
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
            "updatedAt": self.time(),
            **more,
        }
        where.append(note)
        return note
