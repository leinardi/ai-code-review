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
"""The identity of a review: exactly which code was reviewed, and against what."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from reviewer.github import HTTP_NOT_FOUND, Api, GitHubError, quote


class Gone(GitHubError):
    """The pull request is closed, and its target branch is not there any more. Nothing is left to compare."""


@dataclass(frozen=True)
class Identity:
    """A commit alone is not enough: the same one can be aimed at another branch."""

    head: str
    base: str
    merge_base: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def read(cls, data: dict[str, Any]) -> Identity | None:
        head, base, merge_base = data.get("head"), data.get("base"), data.get("merge_base")
        if not (isinstance(head, str) and isinstance(base, str) and isinstance(merge_base, str)):
            return None
        return cls(head, base, merge_base)


def of(api: Api, pull: dict[str, Any]) -> Identity:
    """The identity of the pull request as it was read. Raises Gone when it can have none any more."""
    head, base = pull["head"]["sha"], pull["base"]["ref"]
    try:
        merge_base = api.get(f"compare/{quote(base)}...{head}?per_page=1")["merge_base_commit"]["sha"]
    except GitHubError as error:
        if error.status == HTTP_NOT_FOUND and _is_gone(api, pull["number"], base):
            raise Gone(error.status, f"#{pull['number']} is closed, and its target branch is gone") from error
        raise
    return Identity(head, base, merge_base)


def _is_gone(api: Api, pr: int, base: str) -> bool:
    """Deleting the target branch closes a pull request, so it can have been open when it was read. When this
    look fails, nobody knows, and the error before it counts.
    """
    try:
        if api.get(f"pulls/{pr}")["state"] == "open":
            return False
    except GitHubError:
        return False
    try:
        api.get(f"git/ref/heads/{'/'.join(quote(part) for part in base.split('/'))}")
    except GitHubError as error:
        return error.status == HTTP_NOT_FOUND
    return False


def is_fork(pull: dict[str, Any]) -> bool:
    """Whether the head is in another repository. A deleted fork has none, and counts as one."""
    head = pull["head"].get("repo")
    return not head or head["id"] != pull["base"]["repo"]["id"]
