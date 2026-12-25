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
import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any

from reviewer import staging
from reviewer.diff import LEFT, RIGHT, Change

# The lines of a file.
Look = Callable[[str], Sequence[str]]
REMOVED = re.compile(r"L(\d+) -(.*)", re.DOTALL)
SEVERITIES = ("critical", "high", "medium", "low", "nit")
CATEGORIES = ("correctness", "security", "contract", "regression", "tests", "performance", "maintainability", "documentation")
APPROVE = "approve"
REQUEST_CHANGES = "request_changes"
OPEN = "open"
FIXED = "fixed"
WITHDRAWN = "withdrawn"
STATUSES = (OPEN, FIXED, WITHDRAWN)
BLOCKING = ("critical", "high", "medium")
# For a new finding in code that an earlier round has already seen. Without this, a pull request
# could go on for ever.
LATE_BLOCKING = ("critical", "high")
MOST_FINDINGS = 50
LONGEST_TITLE = 200
LONGEST_TEXT = 4000
LONGEST_PART = 1500
LONGEST_PATH = 500
MOST_CHECKED = 5
LONGEST_DESCRIPTION = 1000
LONGEST_EXAMINED = 600
LONGEST_CHECKED = 300


class InvalidAnswer(Exception):
    """An answer that cannot be used. The review then counts as failed."""


@dataclass(frozen=True)
class Finding:
    """line is 0 when there is none. is_inline: GitHub can attach a comment there.

    is_late: an earlier round has already seen this code. id is empty until it is published.

    sketch shows a fix that is no suggestion, as a diff. code is a suggestion that GitHub could not
    apply at this place, so it is only shown.
    """

    path: str
    line: int
    start_line: int
    side: str
    severity: str
    category: str
    title: str
    problem: str
    impact: str
    fix: str
    suggestion: str | None
    sketch: str | None = None
    code: str | None = None
    is_inline: bool = False
    is_late: bool = False
    id: str = ""

    @property
    def is_blocking(self) -> bool:
        return self.severity in (LATE_BLOCKING if self.is_late else BLOCKING)


@dataclass(frozen=True)
class Account:
    """What became of a finding of an earlier round."""

    id: str
    status: str
    note: str


@dataclass(frozen=True)
class Checked:
    """What Claude says it examined, looked for without finding it, and could not judge, and what works
    only with a pull request elsewhere that is not merged. Information only: nothing decides anything
    by it.
    """

    examined: str = ""
    looked_for: tuple[str, ...] = ()
    not_judged: tuple[str, ...] = ()
    needs_release: tuple[str, ...] = ()

    @classmethod
    def read(cls, data: Any) -> Checked:
        """Whatever has the right form. The schema takes anything here, so that this fails no review."""
        if not isinstance(data, dict):
            return cls()
        examined = data.get("examined")
        lists = {name: _texts(data.get(name)) for name in ("looked_for", "not_judged", "needs_release")}
        return cls(examined.strip()[:LONGEST_EXAMINED] if isinstance(examined, str) else "", **lists)


def _texts(value: Any) -> tuple[str, ...]:
    items = [item.strip()[:LONGEST_CHECKED] for item in value if isinstance(item, str) and item.strip()] if isinstance(value, list) else []
    return tuple(items[:MOST_CHECKED])


@dataclass(frozen=True)
class Answer:
    """description is what the whole pull request does, and differs where its own text says something else.
    summary is about the result. is_cut: some findings that block are missing, because there were too many.
    """

    summary: str
    verdict: str
    findings: tuple[Finding, ...]
    earlier: tuple[Account, ...] = ()
    checked: Checked = Checked()
    description: str = ""
    differs: str = ""
    is_cut: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def read(cls, data: dict[str, Any]) -> Answer:
        """The form as_dict wrote, on the other side of a job boundary."""
        try:
            findings = tuple(Finding(**item) for item in data["findings"])
            earlier = tuple(Account(**item) for item in data["earlier"])
            texts = (data["description"], data["differs"])
            return cls(data["summary"], data["verdict"], findings, earlier, Checked.read(data.get("checked")), *texts, bool(data.get("is_cut")))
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


def _code(data: dict[str, Any], name: str) -> str | None:
    """Code that is shown or applied as it is. One that is too long is left out: half of it would mislead."""
    value = data.get(name)
    if value is not None and not isinstance(value, str):
        raise InvalidAnswer(f"{name} is not a text")
    return value if value is None or len(value) <= LONGEST_TEXT else None


def _finding(data: Any, changes: dict[str, Change]) -> Finding:
    if not isinstance(data, dict):
        raise InvalidAnswer("a finding is not an object")
    return Finding(
        path=_path(_string(data, "path", LONGEST_PATH), changes),
        line=_line(data, "line"),
        start_line=_line(data, "start_line"),
        side=_choice(data, "side", (RIGHT, LEFT)),
        severity=_choice(data, "severity", SEVERITIES),
        category=_choice(data, "category", CATEGORIES),
        title=_string(data, "title", LONGEST_TITLE),
        problem=_string(data, "problem", LONGEST_PART),
        impact=_string(data, "impact", LONGEST_PART),
        fix=_string(data, "fix", LONGEST_PART),
        suggestion=_code(data, "suggestion"),
        sketch=_code(data, "sketch"),
    )


def _plain(line: str) -> str:
    return " ".join(line.split())


def _corrected(finding: Finding, quote: Any, change: Change | None, look: Look) -> tuple[Finding, bool]:
    """The finding on the line it quotes, and whether that is certain. Claude gets a number wrong now and
    then, and a comment on another line misleads, or a suggestion there breaks the code.
    """
    wanted = _plain(quote.strip().rpartition("\n")[2]) if isinstance(quote, str) else ""
    if not finding.line or not any(char.isalnum() for char in wanted):
        return finding, True
    if finding.side == RIGHT:
        lines = {number: _plain(line) for number, line in enumerate(look(finding.path), 1)}
    else:
        lines = {int(match[1]): _plain(match[2]) for line in (change.lines if change else ()) if (match := REMOVED.match(line))}
    if not lines or wanted in lines.get(finding.line, ""):
        return finding, True
    found = [number for number, line in lines.items() if line == wanted] or [number for number, line in lines.items() if wanted in line]
    if not found:
        return finding, False
    # A line of the diff is more likely than one that has not changed.
    number = min(found, key=lambda item: (change is None or change.hunk(finding.side, item) is None, abs(item - finding.line)))
    start = max(1, finding.start_line + number - finding.line) if finding.start_line else 0
    # With several, the nearest is a guess: good enough for a comment, and not for a suggestion.
    return replace(finding, line=number, start_line=start), len(found) == 1


def _placed(finding: Finding, changes: dict[str, Change], *, is_certain: bool = True) -> Finding:
    """Ties a finding to the diff, or marks it as outside.

    A suggestion only works on new lines, and only on the right ones. Elsewhere its code is still worth
    showing.
    """
    change = changes.get(finding.path)
    hunk = change.hunk(finding.side, finding.line) if change else None
    if change is None or hunk is None:
        return replace(finding, start_line=0, suggestion=None, code=finding.suggestion, is_inline=False)
    start = finding.start_line
    is_range = 0 < start < finding.line and change.hunk(finding.side, start) == hunk
    # With another range, it would replace lines that Claude did not mean.
    can_apply = is_certain and finding.side == RIGHT and (is_range or start in (0, finding.line))
    usable, code = (finding.suggestion, None) if can_apply else (None, finding.suggestion)
    return replace(finding, start_line=start if is_range else 0, suggestion=usable, code=code, is_inline=True)


def without_quotes(raw: str) -> Any:
    """The answer as Claude wrote it, but for what only helps to find a line. For one that parse has taken."""
    data = json.loads(raw)
    return {**data, "findings": [{name: value for name, value in item.items() if name != "quote"} for item in data["findings"]]}


def _located(data: Any, changes: dict[str, Change], look: Look) -> Finding:
    finding = _finding(data, changes)
    corrected, is_certain = _corrected(finding, data.get("quote"), changes.get(finding.path), look)
    return _placed(corrected, changes, is_certain=is_certain)


def _is_late(finding: Finding, since: dict[str, Change] | None) -> bool:
    """Whether nothing around the finding changed since the last round. None: everything is new."""
    if since is None:
        return False
    change = since.get(finding.path)
    if change is None:
        return True
    if not finding.line or finding.side == LEFT:
        return False
    return not any(line in change.right for line in range(finding.start_line or finding.line, finding.line + 1))


def _accounts(items: Any, known: Collection[str]) -> tuple[Account, ...]:
    """One account per known finding. When there are two, the finding stays open."""
    if not isinstance(items, list):
        raise InvalidAnswer("no list of earlier findings")
    found: dict[str, Account] = {}
    for item in items:
        if not isinstance(item, dict):
            raise InvalidAnswer("an earlier finding is not an object")
        account = Account(_string(item, "id", LONGEST_TITLE), _choice(item, "status", STATUSES), _string(item, "note", LONGEST_TEXT))
        if account.id not in known:
            continue
        if account.id in found and found[account.id].status != account.status:
            account = replace(account, status=OPEN)
        found[account.id] = account
    return tuple(found.values())


def parse(  # noqa: PLR0913, PLR0917
    raw: str,
    changes: list[Change],
    since: list[Change] | None = None,
    known: Collection[str] = (),
    locked: Collection[tuple[str, str, int]] = (),
    look: Look = lambda _: (),
) -> Answer:
    """The answer, with its findings sorted by severity and tied to the diff.

    since is what changed after the last round, and known has the IDs that were open then. locked has
    the lines that this round changed in lock files, which are not in the other two: a finding on
    exactly such a line is about something new. look gives the lines of a file with the change applied.
    """
    try:
        data = json.loads(raw)
    except ValueError:
        raise InvalidAnswer("not JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        raise InvalidAnswer("no list of findings")
    if not isinstance(data.get("differs"), str):
        raise InvalidAnswer("differs is not a text")
    by_path = {change.path: change for change in changes}
    news = None if since is None else {change.path: change for change in since}
    placed = [_located(item, by_path, look) for item in data["findings"]]
    judged = (replace(item, is_late=(item.path, item.side, item.line) not in locked and _is_late(item, news)) for item in placed)
    # Those that block come first, whatever their severity: a late medium does not, and must not push out one that does.
    ranked = sorted(judged, key=lambda item: (not item.is_blocking, SEVERITIES.index(item.severity)))
    findings = sorted(ranked[:MOST_FINDINGS], key=lambda item: SEVERITIES.index(item.severity))
    return Answer(
        summary=_string(data, "summary", LONGEST_TEXT),
        verdict=_choice(data, "verdict", (APPROVE, REQUEST_CHANGES)),
        findings=tuple(findings),
        earlier=_accounts(data.get("earlier"), known),
        checked=Checked.read(data.get("checked")),
        description=_string(data, "description", LONGEST_DESCRIPTION),
        differs=data["differs"].strip()[:LONGEST_DESCRIPTION],
        is_cut=any(item.is_blocking for item in ranked[MOST_FINDINGS:]),
    )
