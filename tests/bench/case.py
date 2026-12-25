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
"""A case: a small repository, a pull request for it, and what a review has to find.

Each is a folder in cases/ with case.json and the files in the txtar format of Go: "-- path --" on a
line of its own, then the content. base.txtar is the target branch, and change.txtar what the pull
request changes, each file in full. A case with first.txtar and "first" is in its second round.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CASES = Path(__file__).resolve().parent / "cases"
MARK = re.compile(r"^-- (.+) --\n", re.MULTILINE)
# Claude Code could take these for its configuration, which on a runner it does not.
FORBIDDEN = re.compile(r"(^|/)(CLAUDE(\.local)?\.md|AGENTS\.md|\.mcp\.json|\.claude/.*)$")
RIGHT, LEFT = "RIGHT", "LEFT"


@dataclass(frozen=True)
class Place:
    """Lines where a finding can be. text is in one of them, so that a test notices when they move."""

    path: str
    first: int
    last: int
    text: str
    side: str = RIGHT


@dataclass(frozen=True)
class Truth:
    """A planted bug, or a finding of the first round. Several places can cause one bug, such as a setting
    and the code that reads it. words: a finding that means this one has a word of every group.

    status is what became of a finding of the first round, and empty for a bug.
    """

    id: str
    about: str
    places: tuple[Place, ...]
    words: tuple[tuple[str, ...], ...]
    severity: str = ""
    blocks: bool = True
    status: str = ""

    @classmethod
    def read(cls, data: dict[str, Any]) -> Truth:
        places = tuple(Place(item["path"], item["lines"][0], item["lines"][1], item["text"], item.get("side", RIGHT)) for item in data["places"])
        words = tuple(tuple(group) for group in data["words"])
        return cls(data["id"], data["about"], places, words, data.get("severity", ""), data.get("blocks", True), data.get("status", ""))


@dataclass(frozen=True)
class Step:
    """One push: the message of its commit and the files in it."""

    message: str
    files: dict[str, str]


@dataclass(frozen=True)
class Case:
    """first is the push of the first round and answer what Claude is made to say about it, if there is one.
    verdicts are those that are right.
    """

    name: str
    title: str
    description: str
    base: dict[str, str]
    change: Step
    verdicts: tuple[str, ...]
    bugs: tuple[Truth, ...]
    first: Step | None = None
    answer: dict[str, Any] | None = None
    earlier: tuple[Truth, ...] = ()

    @property
    def steps(self) -> list[Step]:
        return [self.first, self.change] if self.first else [self.change]

    @property
    def head(self) -> dict[str, str]:
        """The files with the whole pull request applied."""
        found = dict(self.base)
        for step in self.steps:
            found |= step.files
        return found


def names() -> list[str]:
    return sorted(path.parent.name for path in CASES.glob("*/case.json"))


def load(name: str) -> Case:
    if name not in names():
        raise SystemExit(f"There is no case {name}. There are: {', '.join(names())}")
    folder = CASES / name
    data = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    first = data.get("first")
    return Case(
        name=name,
        title=data["title"],
        description=data["description"],
        base=_files(folder / "base.txtar"),
        change=Step(data["commit"], _files(folder / "change.txtar")),
        verdicts=tuple(data["verdicts"]),
        bugs=tuple(Truth.read(item) for item in data["bugs"]),
        first=Step(first["commit"], _files(folder / "first.txtar")) if first else None,
        answer=first["answer"] if first else None,
        earlier=tuple(Truth.read(item) for item in data.get("earlier", [])),
    )


def _files(path: Path) -> dict[str, str]:
    parts = MARK.split(path.read_text(encoding="utf-8"))[1:]
    found = dict(zip(parts[::2], parts[1::2], strict=True))
    if wrong := [name for name in found if FORBIDDEN.search(name)]:
        raise ValueError(f"{path}: Claude Code could load {', '.join(wrong)}")
    return found
