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
"""Claude's answer: read, checked and tied to lines of the diff.

Everything in it is untrusted. This checks its form; reviewer/text.py makes its text harmless.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from typing import Any

from reviewer import staging
from reviewer.diff import LEFT, RIGHT, Change

SEVERITIES = ("critical", "high", "medium", "low", "nit")
CATEGORIES = ("correctness", "security", "contract", "regression", "tests", "performance", "maintainability", "documentation")
APPROVE = "approve"
REQUEST_CHANGES = "request_changes"
MOST_FINDINGS = 50
LONGEST_TITLE = 200
LONGEST_TEXT = 4000
LONGEST_PATH = 500


class InvalidAnswer(Exception):
    """An answer that cannot be used. The review then counts as failed."""


@dataclass(frozen=True)
class Finding:
    """line is 0 when there is none. is_inline: GitHub can attach a comment there."""

    path: str
    line: int
    start_line: int
    side: str
    severity: str
    category: str
    title: str
    body: str
    suggestion: str | None
    is_inline: bool = False


@dataclass(frozen=True)
class Answer:
    summary: str
    verdict: str
    findings: tuple[Finding, ...]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def read(cls, data: dict[str, Any]) -> Answer:
        """The form as_dict wrote, on the other side of a job boundary."""
        try:
            return cls(data["summary"], data["verdict"], tuple(Finding(**item) for item in data["findings"]))
        except (KeyError, TypeError) as error:
            raise InvalidAnswer(f"unexpected form: {error}") from None


def _string(data: dict[str, Any], name: str, longest: int) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value.strip():
        raise InvalidAnswer(f"{name} is not a text")
    return value.strip()[:longest]


def _choice(data: dict[str, Any], name: str, values: tuple[str, ...]) -> str:
    value = data.get(name)
    if value not in values:
        raise InvalidAnswer(f"{name} is not one of {', '.join(values)}")
    return str(value)


def _line(data: dict[str, Any], name: str) -> int:
    value = data.get(name)
    if value is None:
        return 0
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise InvalidAnswer(f"{name} is not a line number")
    return value


def _path(value: str, changes: dict[str, Change]) -> str:
    """The repository path. Claude sees the staged one and may write it either way.

    A repository can have a folder head/ or a file *.inert of its own, so a changed file's exact path
    comes first.
    """
    path = value.replace("\n", " ").removeprefix("./").lstrip("/")
    inside = path.removeprefix("head/")
    forms = (path, inside, staging.original(path), staging.original(inside))
    return next((form for form in forms if form in changes), forms[-1])


def _finding(data: Any, changes: dict[str, Change]) -> Finding:
    if not isinstance(data, dict):
        raise InvalidAnswer("a finding is not an object")
    suggestion = data.get("suggestion")
    if suggestion is not None and not isinstance(suggestion, str):
        raise InvalidAnswer("suggestion is not a text")
    if suggestion is not None and len(suggestion) > LONGEST_TEXT:
        # A cut one would delete code.
        suggestion = None
    return Finding(
        path=_path(_string(data, "path", LONGEST_PATH), changes),
        line=_line(data, "line"),
        start_line=_line(data, "start_line"),
        side=_choice(data, "side", (RIGHT, LEFT)),
        severity=_choice(data, "severity", SEVERITIES),
        category=_choice(data, "category", CATEGORIES),
        title=_string(data, "title", LONGEST_TITLE),
        body=_string(data, "body", LONGEST_TEXT),
        suggestion=suggestion,
    )


def _placed(finding: Finding, changes: dict[str, Change]) -> Finding:
    """Ties a finding to the diff, or marks it as outside. A suggestion only works on new lines."""
    change = changes.get(finding.path)
    hunk = change.hunk(finding.side, finding.line) if change else None
    if change is None or hunk is None:
        return replace(finding, start_line=0, suggestion=None, is_inline=False)
    start = finding.start_line
    is_range = 0 < start < finding.line and change.hunk(finding.side, start) == hunk
    # With another range, it would replace lines that Claude did not mean.
    can_apply = finding.side == RIGHT and (is_range or start in (0, finding.line))
    return replace(finding, start_line=start if is_range else 0, suggestion=finding.suggestion if can_apply else None, is_inline=True)


def parse(raw: str, changes: list[Change]) -> Answer:
    """The answer, with its findings sorted by severity and tied to the diff."""
    try:
        data = json.loads(raw)
    except ValueError:
        raise InvalidAnswer("not JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        raise InvalidAnswer("no list of findings")
    by_path = {change.path: change for change in changes}
    findings = sorted((_placed(_finding(item, by_path), by_path) for item in data["findings"]), key=lambda item: SEVERITIES.index(item.severity))
    return Answer(
        summary=_string(data, "summary", LONGEST_TEXT),
        verdict=_choice(data, "verdict", (APPROVE, REQUEST_CHANGES)),
        findings=tuple(findings[:MOST_FINDINGS]),
    )
