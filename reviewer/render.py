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
"""The published text of a review."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from reviewer import ledger, notes, text, verdict
from reviewer.bundle import Meta
from reviewer.contract import Answer, Finding
from reviewer.diff import LEFT
from reviewer.identity import Identity
from reviewer.ledger import Entry

MOST_NITS = 5
OFF = "approvals are switched off"
# GitHub takes 65536 characters.
LONGEST = 60_000
LONGEST_LIST = 10_000
# In a later round these go into the summary, so that they start no new conversations.
MINOR = ("low", "nit")
SKETCH = "This shows the idea and cannot be applied with one click:"
# For an empty suggestion.
REMOVAL = "The fix removes this code."
# What only works at the start of a line.
_BLOCK = re.compile(r"[-*+#]\s|[>|]|\d+[.)]\s|```")
ICONS = {"critical": "🛑", "high": "🔴", "medium": "🟠", "low": "🟡", "nit": "⚪"}


def shown(answer: Answer) -> list[Finding]:
    """The findings that are published: all but the nits after the fifth."""
    nits = [finding for finding in answer.findings if finding.severity == "nit"]
    return [finding for finding in answer.findings if finding.severity != "nit"] + nits[:MOST_NITS]


def _is_inline(finding: Finding, meta: Meta) -> bool:
    return finding.is_inline and not (meta.since and finding.severity in MINOR)


def comments(answer: Answer, meta: Meta) -> list[dict[str, Any]]:
    """The inline comments, in the form of GitHub's API."""
    return [_comment(finding) for finding in shown(answer) if _is_inline(finding, meta)]


def _comment(finding: Finding) -> dict[str, Any]:
    where: dict[str, Any] = {"path": finding.path, "line": finding.line, "side": finding.side}
    if finding.start_line:
        where |= {"start_line": finding.start_line, "start_side": finding.side}
    body = _finding(finding, can_apply=True)
    if finding.id:
        # Ties the conversation to the finding in the ledger.
        body += f"\n\n{notes.hide({'kind': notes.FINDING, 'id': finding.id})}"
    return {**where, "body": body}


def _finding(finding: Finding, *, can_apply: bool = False) -> str:
    """What is wrong, why it matters and how to fix it. can_apply: GitHub offers a suggestion here."""
    title = f"{ICONS[finding.severity]} **{text.line(finding.title)}**"
    parts = [_part("Problem", finding.problem), _part("Why it matters", finding.impact), _part("Fix", finding.fix)]
    return "\n\n".join([title, *parts, *_fix_code(finding, can_apply=can_apply), f"<sub>{finding.severity} · {finding.category}</sub>"])


def _part(label: str, content: str) -> str:
    cleaned = text.clean(content)
    return f"**{label}:**{'\n\n' if _BLOCK.match(cleaned) else ' '}{cleaned}"


def _fix_code(finding: Finding, *, can_apply: bool) -> list[str]:
    """The code of the fix: to apply where GitHub can do that, else only to look at."""
    if finding.suggestion is not None and can_apply:
        return [text.block(finding.suggestion, "suggestion")]
    if finding.sketch:
        return [SKETCH, text.block(finding.sketch, "diff")]
    code = finding.suggestion if finding.code is None else finding.code
    if code is None:
        return []
    return [text.block(code) if code else REMOVAL]


def _place(finding: Finding) -> str:
    if not finding.line:
        return text.code(finding.path)
    old = " (old line)" if finding.side == LEFT else ""
    return f"{text.code(f'{finding.path}:{finding.line}')}{old}"


def body(  # noqa: PLR0913
    answer: Answer, meta: Meta, reviewed: Identity, *, inline: bool, earlier: Sequence[Entry] = (), remark: str = OFF
) -> str:
    """The review's own text. Without inline comments, it holds every finding.

    earlier has the findings that were open before this round, with what became of them. remark says
    why this is no formal verdict; empty when it is one.
    """
    found = shown(answer)
    apart = [finding for finding in found if not (inline and _is_inline(finding, meta))]
    head = f"### Review of {text.code(reviewed.head[:7])} against {text.code(reviewed.base)}"
    start = [head, text.clean(answer.summary), _result(answer, meta, earlier, remark), *_notes(meta), *_needs_release(answer, meta)]
    if earlier:
        start.append("\n".join(["#### Earlier findings", "", *(f"- {ledger.line(entry)}" for entry in earlier)]))
    title = "#### Not shown on the diff" if inline else "#### Findings"
    agents = _for_agents(found, [entry for entry in earlier if entry.is_open])
    end = [*_checked(answer), _scope(meta)]
    whole = "\n\n".join([*start, *_apart(title, apart, len(apart)), *end, *agents])
    # The prompt repeats the findings, so it goes first, and then the least severe findings.
    count = len(apart)
    while len(whole) > LONGEST and count >= 0:
        whole = "\n\n".join([*start, *_apart(title, apart, count), *end])
        count -= 1
    return whole if len(whole) <= LONGEST else "\n\n".join([*start[:3], *_notes(meta), _scope(meta)])


def _apart(title: str, findings: list[Finding], count: int) -> list[str]:
    """The first findings, which are the most severe ones, and how many are missing."""
    if not findings:
        return []
    missing = len(findings) - count
    more = [f"{missing} less severe findings do not fit here."] if missing else []
    return [title, *(f"{_place(finding)}\n\n{_finding(finding)}" for finding in findings[:count]), *more]


def _checked(answer: Answer) -> list[str]:
    """What Claude says it checked. That nothing was run is said here, whatever it says itself."""
    checked = answer.checked
    # With findings, what was not found says little.
    lists = {"Looked for, and not found:": () if answer.findings else checked.looked_for, "Could not be judged:": checked.not_judged}
    parts = [text.line(checked.examined)] if checked.examined else []
    parts += ["\n".join([title, "", *(f"- {text.line(item)}" for item in items)]) for title, items in lists.items() if items]
    return ["#### What was checked", *parts, "<sub>By reading the code. Nothing was run.</sub>"] if parts else []


def _needs_release(answer: Answer, meta: Meta) -> list[str]:
    """What works with the pull request this one depends on, but not yet with what is used today."""
    if not meta.unmerged or not answer.checked.needs_release:
        return []
    listed = "\n".join(f"> - {text.line(item)}" for item in answer.checked.needs_release)
    return [f"> [!WARNING]\n> This works only once the change it depends on is released:\n>\n{listed}"]


def _notes(meta: Meta) -> list[str]:
    """What a script found, so it is here whatever Claude says about it."""
    parts = []
    if meta.unmerged:
        # As code, so that GitHub makes no link and tells nobody over there.
        named = ", ".join(text.code(item) for item in meta.unmerged)
        parts.append(f"> [!WARNING]\n> Not merged yet, and this pull request depends on it: {named}")
    if meta.unread_rules:
        listed = "\n".join(f"> - {text.code(line)}" for line in meta.unread_rules)
        parts.append(f"> [!WARNING]\n> Not all review rules of this repository were used:\n>\n{listed}")
    if meta.unused:
        parts.append(f"#### `Depends-On` without effect\n\n{_list(meta.unused)}")
    if meta.wrong_pins:
        parts.append(f"#### Pinned to another commit than the version says\n\nThis has to change before the merge.\n\n{_list(meta.wrong_pins)}")
    if meta.unknown_pins:
        parts.append(f"#### Pinned commits that could not be compared with their version\n\n{_list(meta.unknown_pins)}")
    return parts


def _result(answer: Answer, meta: Meta, earlier: Sequence[Entry], remark: str) -> str:
    counts = [(name, sum(finding.severity == name for finding in answer.findings)) for name in ICONS]
    listed = ", ".join(f"{count} {name}" for name, count in counts if count) or "none"
    hidden = len(answer.findings) - len(shown(answer))
    more = f" ({hidden} more nits not shown)" if hidden else ""
    still_open = [entry for entry in earlier if entry.is_open]
    if earlier:
        listed = f"{listed} new, {len(still_open)} of {len(earlier)} earlier ones still open"
    word, end = ("Would", f" This is only a comment: {remark}.") if remark else ("Result", "")
    return f"**{word}: {verdict.of(answer, still_open, is_refused=bool(meta.wrong_pins))}.** Findings: {listed}{more}.{end}"


def _scope(meta: Meta) -> str:
    files = "1 file" if meta.count == 1 else f"{meta.count} files"
    lines = "1 changed line" if meta.size == 1 else f"{meta.size} changed lines"
    kind = f"New since {text.code(meta.since[:7])}" if meta.since else "Full review"
    if meta.has_new_base:
        kind += " and in the target branch"
    scope = f"{kind}: {files}, {lines}, {text.line(meta.model)}, effort {meta.effort}."
    return f"<sub>{scope}</sub>" + (f"\n\n{_excluded(meta)}" if meta.excluded else "")


def _excluded(meta: Meta) -> str:
    title = f"Not reviewed, excluded by configuration ({len(meta.excluded)})"
    return f"<details>\n<summary>{title}</summary>\n\n{_list(meta.excluded)}\n\n</details>"


def _list(lines: Sequence[str]) -> str:
    whole = "\n".join(f"- {text.code(line)}" for line in lines)
    return whole if len(whole) <= LONGEST_LIST else whole[:LONGEST_LIST].rpartition("\n")[0] + "\n- ..."


def _for_agents(found: list[Finding], still_open: list[Entry]) -> list[str]:
    """One text to paste into a coding agent. It is in a code block, so nothing in it acts."""
    if not found and not still_open:
        return []
    lines = ["Check each of these review findings against the code first. Fix the ones that hold, and say why for the others.", ""]
    listed = [(entry.severity, f"{entry.path} (an earlier finding)", entry.title, entry.body) for entry in still_open]
    listed += [(finding.severity, f"{finding.path}:{finding.line or '?'}", finding.title, finding.body) for finding in found]
    for number, (severity, place, title, body_text) in enumerate(listed, 1):
        lines += [f"{number}. [{severity}] {place}: {title}", body_text, ""]
    return [f"<details>\n<summary>Prompt for AI agents</summary>\n\n{text.block('\n'.join(lines).strip())}\n\n</details>"]


def notice(meta: Meta, *, is_command: bool) -> str:
    """The text for a pull request that is not reviewed because of its size or its files."""
    if meta.status == "nothing":
        return "**Nothing to review**: every changed file is excluded by configuration.\n\n" + _excluded(meta)
    again = "Split the pull request." if is_command else "Comment `/review` to have it reviewed anyway."
    return f"**Not reviewed**: {meta.size} changed lines are more than the limit of {meta.limit}. {again}"
