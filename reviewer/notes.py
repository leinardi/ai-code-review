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
"""What the App has written on a pull request, and the hidden data in it.

GitHub is the only storage: a command's record is a comment, a result is a review or a comment. Each
ends with one HTML comment that holds JSON. People with write access can edit the App's comments, so
a note counts only when the App wrote it and nobody else edited it last.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass
from typing import Any

from reviewer.github import PAGE, Api

VERSION = 1
MARKER = re.compile(r"<!-- ai-code-review (\{[^\n]*\}) -->")
# Every other character that is not a letter, a digit or one of _.-~ is percent-encoded. That
# includes < and >, so the data cannot end its HTML comment.
READABLE = ' {}[]":,/'
COMMAND = "command"
RESULT = "result"
USAGE = "usage"
LEDGER = "ledger"
FINDING = "finding"
# The receipt of an acceptance, see acceptance.py.
ACCEPTED = "accepted"
QUEUED = "queued"
# A review of the App that somebody else has edited. Only that there is one counts, never its text.
EDITED = "edited"
# The outcome of a result that counts as a round.
REVIEWED = "reviewed"

_QUERY = """query($owner: String!, $name: String!, $pr: Int!, $size: Int!, $after: String) {
  repository(owner: $owner, name: $name) { pullRequest(number: $pr) { CONNECTION(first: $size, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { id databaseId url body isMinimized updatedAt author { __typename login } editor { __typename login } } } } } }"""


@dataclass(frozen=True)
class Note:
    """One trusted review or comment of the App, with its hidden data. node is its GraphQL ID, and updated the time
    of the last change, as GitHub writes it.
    """

    id: int
    url: str
    data: dict[str, Any]
    node: str = ""
    is_hidden: bool = False
    updated: str = ""

    @property
    def kind(self) -> str:
        return str(self.data.get("kind", ""))


def hide(data: dict[str, Any]) -> str:
    text = urllib.parse.quote(json.dumps({"v": VERSION, **data}, sort_keys=True), safe=READABLE)
    return f"<!-- ai-code-review {text} -->"


def reveal(body: str) -> dict[str, Any] | None:
    """The hidden data of a body, or None. Two of them are none: one would be an addition."""
    found = MARKER.findall(body)
    if len(found) != 1:
        return None
    try:
        data = json.loads(urllib.parse.unquote(found[0]))
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("v") == VERSION else None


def is_app(actor: dict[str, Any] | None, app: str) -> bool:
    """Whether a GraphQL actor is the App. A person can have its name as login, but is no Bot."""
    return actor is not None and actor["__typename"] == "Bot" and actor["login"] == app


def load(api: Api, repo: str, pr: int, app: str) -> list[Note]:
    """Every trusted note on the pull request, and that there are edited reviews."""
    found = []
    for connection in ("comments", "reviews"):
        for node in pages(api, repo, pr, _QUERY.replace("CONNECTION", connection), connection):
            if not is_app(node["author"], app):
                continue
            is_edited = node["editor"] and not is_app(node["editor"], app)
            if is_edited and connection != "reviews":
                continue
            data = {"kind": EDITED} if is_edited else reveal(node["body"])
            if data is not None:
                found.append(Note(node["databaseId"], node["url"], data, node["id"], node["isMinimized"], node["updatedAt"]))
    return found


def pages(api: Api, repo: str, pr: int, query: str, connection: str) -> list[dict[str, Any]]:
    """Every node of one of the pull request's connections."""
    owner, name = repo.split("/")
    nodes: list[dict[str, Any]] = []
    after = None
    while True:
        data = api.graphql(query, {"owner": owner, "name": name, "pr": pr, "size": PAGE, "after": after})
        page = data["repository"]["pullRequest"][connection]
        nodes += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return nodes
        after = page["pageInfo"]["endCursor"]
