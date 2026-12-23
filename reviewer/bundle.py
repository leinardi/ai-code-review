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
"""Prepares what Claude gets: a folder of data and a prompt.

The prompt holds only our own text and the default branch's guidance. Everything the pull request
says is in the folder.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from reviewer import diff
from reviewer.diff import Change, Git
from reviewer.github import Api
from reviewer.identity import Identity
from reviewer.staging import Staged

REVIEW = "review"
TOO_LARGE = "too-large"
NOTHING = "nothing"
# A command lifts the size limit, but not without end.
COMMAND_FACTOR = 5
CHUNK = 40_000
LONGEST_GUIDANCE = 40_000
MOST_LISTED = 200


@dataclass(frozen=True)
class Meta:
    """What the published review says about its scope."""

    status: str
    size: int
    limit: int
    count: int = 0
    excluded: tuple[str, ...] = ()
    model: str = ""
    effort: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {**self.__dict__, "excluded": list(self.excluded[:MOST_LISTED])}

    @classmethod
    def read(cls, data: dict[str, Any]) -> Meta:
        return cls(**{**data, "excluded": tuple(data["excluded"])})


def patterns(text: str) -> list[str]:
    """One pattern per line; empty lines and # comments do not count."""
    return [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]


def measure(git: Git, reviewed: Identity, excluded: list[str], limit: int) -> tuple[Meta, list[Change]]:
    """What is to review, and its lines unless there is nothing or too much."""
    base, head = reviewed.merge_base, reviewed.head
    kept = {change.path for change in diff.files(git, base, head, excluded)}
    left_out = tuple(change.path for change in diff.files(git, base, head) if change.path not in kept)
    size = diff.size(git, base, head, excluded)
    status = NOTHING if not kept else TOO_LARGE if size > limit else REVIEW
    changes = diff.read(git, base, head, excluded) if status == REVIEW else []
    return Meta(status, size, limit, len(kept), left_out), changes


def write(data: Path, staged: Staged, changes: list[Change], meta: Meta, about: dict[str, Any]) -> None:
    """Fills the data folder, next to the staged files."""
    (data / "pull-request.json").write_text(json.dumps(about, indent=1, ensure_ascii=False), encoding="utf-8")
    parts = _chunks(changes)
    (data / "diff").mkdir()
    for number, part in enumerate(parts, 1):
        (data / "diff" / f"{number:03}.txt").write_text(part, encoding="utf-8")
    sections = {
        f"Changed files, shown in diff/001.txt to diff/{len(parts):03}.txt": [change.title for change in changes],
        "Changed files left out of the diff by configuration": list(meta.excluded),
        "Not in head/": [f"{path}: {reason}" for path, reason in staged.omitted.items()],
    }
    lines = [line for title, items in sections.items() for line in (f"# {title}", *(_flat(items) or ["(none)"]), "")]
    (data / "files.txt").write_text("\n".join(lines), encoding="utf-8")


def _flat(items: list[str]) -> list[str]:
    more = [f"... and {len(items) - MOST_LISTED} more"] if len(items) > MOST_LISTED else []
    return [item.replace("\n", " ") for item in items[:MOST_LISTED]] + more


def description(api: Api, pr: int) -> dict[str, Any]:
    """What the pull request says about itself."""
    pull = api.get(f"pulls/{pr}")
    commits = api.get(f"pulls/{pr}/commits?per_page=100")
    return {
        "title": pull["title"],
        "description": pull["body"] or "",
        "author": pull["user"]["login"],
        "base branch": pull["base"]["ref"],
        "commit messages": [commit["commit"]["message"] for commit in commits],
    }


def _chunks(changes: list[Change]) -> list[str]:
    """The diff in files Claude can read in one go. A file that is cut repeats its title."""
    parts: list[str] = []
    current: list[str] = []
    length = 0
    for change in changes:
        title = f"=== {change.title}"
        for line in (title, *change.lines, ""):
            if length + len(line) > CHUNK and length:
                parts.append("\n".join(current))
                current = [] if line == title else [f"{title}, continued"]
                length = 0
            current.append(line)
            length += len(line) + 1
    return [*parts, "\n".join(current)]


def guidance(workspace: Path, name: str) -> str:
    """The repository's own review rules, from the checkout of the default branch. Empty without."""
    root = workspace.resolve()
    path = (root / name).resolve()
    if not name or not path.is_relative_to(root) or not path.is_file():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")[:LONGEST_GUIDANCE]


def prompt(template: str, data: Path, rules: str, extra: str) -> str:
    sections = []
    if rules.strip():
        sections.append(f"## This repository's review rules\n\n<rules>\n{rules.strip()}\n</rules>")
    if extra.strip():
        sections.append(f"## More from the maintainers\n\n{extra.strip()}")
    # The rules last, so that nothing in them is taken for a placeholder.
    return template.replace("{{data}}", str(data)).replace("{{rules}}", "\n\n".join(sections)).strip()
