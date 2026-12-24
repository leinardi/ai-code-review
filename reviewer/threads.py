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
"""Review threads: which ones the App started, and resolving them."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from reviewer.gate import can_write
from reviewer.github import Api
from reviewer.notes import FINDING, is_app, pages, reveal

_THREADS = """query($owner: String!, $name: String!, $pr: Int!, $size: Int!, $after: String) {
  repository(owner: $owner, name: $name) { pullRequest(number: $pr) { reviewThreads(first: $size, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { id isResolved comments(first: 50) { nodes {
      url body author { __typename login } editor { __typename login } } } } } } } }"""
_RESOLVE = "mutation($id: ID!) { resolveReviewThread(input: {threadId: $id}) { thread { isResolved } } }"

LONGEST_REPLY = 2000


@dataclass(frozen=True)
class Thread:
    """The conversation about one finding."""

    id: str
    finding: str
    is_resolved: bool
    replies: list[dict[str, Any]]
    url: str = ""


def of(api: Api, repo: str, pr: int, app: str) -> list[Thread]:
    """The threads of the App's findings. The ID is in the App's own comment, if nobody edited it."""
    found = []
    for thread in pages(api, repo, pr, _THREADS, "reviewThreads"):
        first, *replies = thread["comments"]["nodes"] or [None]
        if first is None or not is_app(first["author"], app) or (first["editor"] and not is_app(first["editor"], app)):
            continue
        data = reveal(first["body"]) or {}
        if data.get("kind") == FINDING and isinstance(data.get("id"), str):
            found.append(Thread(thread["id"], data["id"], thread["isResolved"], replies, first.get("url", "")))
    return found


def replies(api: Api, threads: list[Thread], wanted: Collection[str]) -> dict[str, list[dict[str, str]]]:
    """What people with write access answered to the wanted findings."""
    allowed: dict[str, bool] = {}
    found: dict[str, list[dict[str, str]]] = {}
    for thread in threads:
        for reply in thread.replies if thread.finding in wanted else []:
            author = reply["author"]
            if author is None or author["__typename"] != "User" or _is_edited_by_another(reply):
                continue
            login = author["login"]
            if login not in allowed:
                allowed[login] = can_write(api, login)
            if allowed[login]:
                found.setdefault(thread.finding, []).append({"author": login, "text": reply["body"][:LONGEST_REPLY]})
    return found


def _is_edited_by_another(reply: dict[str, Any]) -> bool:
    return reply["editor"] is not None and reply["editor"]["login"] != reply["author"]["login"]


def unresolved(api: Api, repo: str, pr: int, app: str) -> list[str]:
    """The IDs of the open threads that the App started on the pull request."""
    threads = pages(api, repo, pr, _THREADS, "reviewThreads")
    return [thread["id"] for thread in threads if not thread["isResolved"] and _is_from(thread, app)]


def _is_from(thread: dict[str, Any], app: str) -> bool:
    return any(is_app(comment["author"], app) for comment in thread["comments"]["nodes"][:1])


def resolve(api: Api, repo: str, pr: int, app: str, wanted: list[str]) -> list[str]:
    """Resolves the wanted threads, but only the App's own on this pull request."""
    done = [thread for thread in unresolved(api, repo, pr, app) if thread in wanted]
    for thread in done:
        api.graphql(_RESOLVE, {"id": thread})
    return done
