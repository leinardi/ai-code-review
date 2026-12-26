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
"""The text of the comments: the summary, and one for each finding."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from reviewer import bundle, notes, text, verdict
from reviewer.bundle import Meta
from reviewer.contract import APPROVE, FIXED, LATE_BLOCKING, MOST_FINDINGS, WITHDRAWN, Answer, Finding
from reviewer.identity import Identity
from reviewer.ledger import Entry, Ledger, Notice, Report
from reviewer.settings import FILE

MOST_NITS = 5
MOST_LISTED = 20
LONGEST_PATH = 300
# From here on, minutes say it better.
LONG = 100
THOUSAND = 1000
OFF = "approvals are switched off"
BLOCKED = f"the settings in `{FILE}` on the default branch cannot be used as they are"
OTHER_SETTINGS = "the settings have changed since this review started"
WRONG_SETTINGS = f"This pull request brings mistakes into `{FILE}`. They have to go before the merge:"
UNUSED_SETTINGS = f"Mistakes in `{FILE}` on the default branch. What is wrong there was not used:"
LGTM = "LGTM ✅"
# In place of Claude's, for files that need no review.
EXEMPT = Answer("This pull request changes only files that the settings of this repository exempt from review.", APPROVE, ())
# When a script knows that Claude could not see all of it.
PARTLY_CLEAN = "No findings in what could be reviewed"
UNSEEN = "This review does not cover the content of these changed files:"
LGTM_AGAIN = f"{LGTM} Nothing new since the last review."
EXEMPT_AGAIN = "Approved without a review. Nothing new since the last round."
# In a later round these go into the summary, so that they start no new conversations.
MINOR = ("low", "nit")
SKETCH = "This shows the idea and cannot be applied with one click:"
# For an empty suggestion.
REMOVAL = "The fix removes this code."
# What only works at the start of a line.
_BLOCK = re.compile(r"[-*+#]\s|[>|]|\d+[.)]\s|```")
ICONS = {"critical": "🛑", "high": "🔴", "medium": "🟠", "low": "🟡", "nit": "⚪"}
HEADS = {verdict.CHANGES: "Changes needed", verdict.NITS: "Ready to merge, with remarks", verdict.CLEAN: "Ready to merge"}
ACCEPTED = "Ready to merge, with accepted findings"
ACCEPTED_REQUEST = "Ready to merge, with an accepted request for changes"
MOST_ACCEPTED = 10
LOST = (
    "The record of findings that block the merge is lost, so nothing is approved here any more. A person has to decide, or open a new pull request."
)
TEXT_LEFT_OUT = "The summary is too long for the details of every finding. Findings that have only their title here, and no conversation:"
CUT = (
    f"The review had more than {MOST_FINDINGS} findings that block the merge, and only that many are kept. "
    "The merge stays blocked until a full review has fewer. The next review looks at everything again."
)
SHORT = (
    "There were too many findings for one comment, so some that do not block the merge are missing here. The next review looks at everything again."
)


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
    body = "\n\n".join([_title(finding), *_parts(finding.problem, finding.impact, finding.fix), *_fix_code(finding), _label(finding)])
    if finding.id:
        # Ties the conversation to the finding in the record.
        body += f"\n\n{notes.hide({'kind': notes.FINDING, 'id': finding.id})}"
    return {**where, "body": body}


def _title(item: Finding | Entry) -> str:
    return f"{ICONS.get(item.severity, '')} **{text.line(item.title)}**"


def _label(item: Finding | Entry) -> str:
    return f"<sub>{item.severity} · {item.category}</sub>"


def _parts(problem: str, impact: str, fix: str) -> list[str]:
    """What is wrong, why it matters and how to fix it."""
    named = (("Problem", problem), ("Why it matters", impact), ("Fix", fix))
    return [f"**{label}:**{'\n\n' if _BLOCK.match(cleaned) else ' '}{cleaned}" for label, content in named if (cleaned := text.clean(content))]


def _fix_code(finding: Finding) -> list[str]:
    """The code of the fix: to apply where GitHub can do that, else only to look at."""
    if finding.suggestion is not None:
        return [text.block(finding.suggestion, "suggestion")]
    return [REMOVAL] if finding.code == "" and not finding.sketch else _code(finding.sketch, finding.code)


def _code(sketch: str | None, code: str | None) -> list[str]:
    if sketch:
        return [SKETCH, text.block(sketch, "diff")]
    return [text.block(code)] if code else []


def is_undecided(remark: str) -> bool:
    """Whether the reason against an approval speaks against a request for changes too."""
    return remark in (OFF, BLOCKED, OTHER_SETTINGS)


def accepted_text(now: Ledger, url: str = "") -> str:
    """The one line of an approval that needs an acceptance. It never says that all is well. url is that of the
    summary.
    """
    [*_, receipt] = now.acceptances
    what = "findings" if len(now.open) < len(now.standing) else "a request for changes"
    kind = " without a review" if now.report.is_exempt else " for what could be reviewed" if now.report.unseen else ""
    remarks = " There are open remarks too." if now.open else ""
    return f"Approved{kind}. The owner has [accepted {what}]({receipt.url}).{remarks}{f' See the [summary]({url}).' if url else ''}"


def approval_text(url: str, result: str, *, is_exempt: bool = False, is_partial: bool = False) -> str:
    """The one line of an approval. GitHub shows an empty row for a review without a text."""
    if is_exempt:
        return f"Approved without a review, see the [summary]({url})."
    if is_partial and result == verdict.CLEAN:
        return f"{LGTM} for what could be reviewed, see the [summary]({url})."
    return LGTM if result == verdict.CLEAN else f"{LGTM} with remarks, see the [summary]({url})."


def review_text(url: str, new: int) -> str:
    """The one line of any other review. new is the number of findings that come with it."""
    if not new:
        return f"The [summary]({url}) has the details."
    return f"{new} new finding{'' if new == 1 else 's'}, see also the [summary]({url})."


def _head(now: Ledger) -> str:
    is_partial = now.result == verdict.CLEAN and now.report.unseen
    title = PARTLY_CLEAN if is_partial else HEADS.get(now.result, now.result)
    if now.result != verdict.CHANGES and now.acceptances:
        title = ACCEPTED if len(now.open) < len(now.standing) else ACCEPTED_REQUEST
    return f"{_icon(now)} {title}"


def heading(now: Ledger, notice: Notice | None = None) -> str:
    """The least a summary can say."""
    return f"### {f'⚠️ {notice.title}' if notice else _head(now)}\n\n{_footer(now)}"


def summary(  # noqa: PLR0913
    now: Ledger | None,
    links: Mapping[str, str],
    *,
    notice: Notice | None = None,
    has_prompt: bool = True,
    most_rows: int | None = None,
    is_record: bool = True,
) -> str:
    """The one comment that is always up to date. links has the conversations by finding.

    most_rows: there is little room, so the table is cut and the closed findings are left out.
    """
    parts = [f"### ⚠️ {notice.title}", notice.text] if notice else []
    if now is None:
        return "\n\n".join(parts)
    version = text.code((now.checked or now.reviewed).head[:7])
    parts.append(f"#### Last review, of {version}: {_head(now)}" if notice else f"### {_head(now)}")
    report = now.report
    if report.description:
        parts.append(text.clean(report.description))
    if report.differs:
        parts.append(f"**Differs from the description:** {text.line(report.differs)}")
    parts += [text.clean(report.summary)] if report.summary else []
    parts += [*_warnings(now), *_accepted(now), *_table(now, links, most_rows), *_not_on_the_diff(now, links)]
    parts += _closed(now, links) if most_rows is None else []
    parts += _for_agents(now.open) if has_prompt else []
    return "\n\n".join([*parts, *_checked(now), _footer(now, is_record=is_record)])


def _icon(now: Ledger) -> str:
    if now.result != verdict.CHANGES:
        return "✅"
    return "🔴" if any(entry.is_blocking and entry.severity in LATE_BLOCKING for entry in now.open) else "🟠"


def _alert(kind: str, title: str, items: Sequence[str] = ()) -> str:
    return "\n".join([f"> [!{kind}]", f"> {title}", *([">"] if items else []), *(f"> - {item}" for item in items)])


def _about_settings(found: Report | Meta) -> list[str]:
    """The mistakes in the settings file, that of the pull request and that of the default branch."""
    texts = ((WRONG_SETTINGS, found.wrong_settings), (UNUSED_SETTINGS, found.problems))
    return [_alert("WARNING", title, _codes(problems)) for title, problems in texts if problems]


def _warnings(now: Ledger) -> list[str]:
    """What needs a person. Mostly found by a script, so it is here whatever Claude says about it."""
    report = now.report
    parts = [_alert("CAUTION", LOST)] if now.is_blind else []
    parts += [_alert("WARNING", CUT)] if now.is_cut else []
    parts += [_alert("WARNING", SHORT)] if now.is_short else []
    if report.remark and report.remark != OFF:
        if is_undecided(report.remark):
            parts.append(_alert("NOTE", f"This is neither an approval nor a request for changes: {text.line(report.remark)}."))
        elif now.result != verdict.CHANGES:
            parts.append(_alert("NOTE", f"This is no approval: {text.line(report.remark)}."))
    # As code, so that GitHub makes no link and tells nobody over there.
    if report.wrong_pins:
        parts.append(
            _alert("WARNING", "Pinned to another commit than the version says. This has to change before the merge:", _codes(report.wrong_pins))
        )
    if report.unmerged:
        parts.append(_alert("WARNING", "Not merged yet, and this pull request depends on it:", _codes(report.unmerged)))
    if report.unmerged and report.needs_release:
        needed = [text.line(item) for item in report.needs_release]
        parts.append(_alert("WARNING", "This works only once the change it depends on is released:", needed))
    parts += _about_settings(report)
    if report.unread_rules:
        parts.append(_alert("WARNING", "Not all review rules of this repository were used:", _codes(report.unread_rules)))
    if report.unseen:
        parts.append(_alert("NOTE", UNSEEN, _codes(report.unseen)))
    return parts


def _accepted(now: Ledger) -> list[str]:
    """What the owner has accepted, by whom and why. The receipt has the findings."""
    lines = []
    for receipt in now.acceptances:
        count = sum(entry.accepted == receipt.url for entry in now.standing)
        what = [f"{count} finding{'' if count == 1 else 's'}"] if count else []
        what += [f"the request for changes of round {receipt.round}"] if receipt.asks and receipt.round == now.round else []
        lines.append(f"[{' and '.join(what)}]({receipt.url}), by {text.code(receipt.by)}: {text.line(receipt.reason)}")
    more = [f"and {len(lines) - MOST_ACCEPTED} more"] if len(lines) > MOST_ACCEPTED else []
    return [_alert("NOTE", "Accepted by the owner, and not in the way of the merge:", [*lines[-MOST_ACCEPTED:], *more])] if lines else []


def _codes(items: Sequence[str]) -> list[str]:
    return [text.code(item) for item in items]


def _linked(entry: Entry, links: Mapping[str, str]) -> str:
    title = text.cell(entry.title)
    return f"[{title}]({links[entry.id]})" if entry.id in links else title


def worst_first(entries: Sequence[Entry]) -> list[Entry]:
    order = list(ICONS)
    return sorted(entries, key=lambda entry: order.index(entry.severity) if entry.severity in order else len(order))


def _table(now: Ledger, links: Mapping[str, str], most: int | None) -> list[str]:
    if not now.open:
        return []
    rows = []
    for entry in worst_first(now.open)[:most]:
        new = " · **new**" if entry.round == now.round > 1 else ""
        place = text.code(f"{entry.path}:{entry.line}" if entry.line else entry.path).replace("|", "\\|")
        rows.append(f"| {ICONS.get(entry.severity, '')} | {_linked(entry, links)}{new} | {place} |")
    more = [f"{len(now.open) - len(rows)} more open findings do not fit here."] if len(rows) < len(now.open) else []
    more += [f"{now.report.more_nits} more nits are not shown."] if now.report.more_nits else []
    return [*(["\n".join(["| | Open | Where |", "| --- | --- | --- |", *rows])] if rows else []), *more]


def _details(title: str, content: str) -> str:
    return f"<details>\n<summary>{title}</summary>\n\n{content}\n\n</details>"


def _not_on_the_diff(now: Ledger, links: Mapping[str, str]) -> list[str]:
    """The findings without a conversation, in full as far as that fits."""
    everything = [entry for entry in worst_first(now.open) if entry.id not in links]
    apart = [entry for entry in everything if entry.body]
    missing = len(everything) - len(apart)
    left_out = [_alert("WARNING", f"{TEXT_LEFT_OUT} {missing}.")] if missing else []
    if not apart:
        return left_out
    texts = [
        "\n\n".join(
            [
                _title(entry),
                *(_parts(entry.body, entry.impact, entry.fix) if entry.fix else [text.clean(entry.body)]),
                *_code(entry.sketch, entry.code),
                _label(entry),
            ]
        )
        for entry in apart
    ]
    return [*left_out, _details(f"Findings without a conversation ({len(apart)})", "\n\n---\n\n".join(texts))]


def _closed(now: Ledger, links: Mapping[str, str]) -> list[str]:
    counts = [(name, sum(entry.status == name for entry in now.entries)) for name in (FIXED, WITHDRAWN)]
    if not any(count for _, count in counts):
        return []
    lines = []
    for entry in now.entries:
        if not entry.is_closed:
            continue
        where = f" in {entry.closed[:7]}" if entry.closed else ""
        lines.append(f"- {_linked(entry, links)}, {entry.status}{where}{f'. {text.line(entry.note)}' if entry.note else ''}")
    return [_details("✅ " + ", ".join(f"{count} {name}" for name, count in counts if count), "\n".join(lines))]


def _for_agents(still_open: Sequence[Entry]) -> list[str]:
    """One text to paste into a coding agent. It is in a code block, so nothing in it acts."""
    if not still_open:
        return []
    lines = ["Check each of these review findings against the code first. Fix the ones that hold, and say why for the others.", ""]
    for number, entry in enumerate(worst_first(still_open), 1):
        code = [f"For example:\n{entry.sketch or entry.code}", ""] if entry.sketch or entry.code else []
        lines += [f"{number}. [{entry.severity}] {entry.path}:{entry.line or '?'}: {entry.title}", entry.text, "", *code]
    return [_details("Prompt for AI agents", text.block("\n".join(lines).strip()))]


def _checked(now: Ledger) -> list[str]:
    """What Claude says it checked, and what it was given. That nothing was run is said here, whatever
    it says itself.
    """
    report = now.report
    # A record of v0.7.0 does not say. In a review of lock files alone, the number of files is 0.
    if not report.effort and not report.is_exempt:
        return []
    # With findings, what was not found says little.
    lists = [("Looked for, and not found:", () if now.standing else report.looked_for), ("Could not be judged:", report.not_judged)]
    parts = [text.line(report.examined)] if report.examined else []
    parts += [_listed(title, [text.line(item) for item in items]) for title, items in lists if items]
    codes = (
        ("Excluded by configuration, not reviewed:", report.excluded),
        ("Not available in full to the reviewer:", report.partial),
        ("Pinned commits that could not be compared with their version:", report.unknown_pins),
        ("`Depends-On` without effect:", report.unused),
    )
    parts += [_listed(title, _codes(items)) for title, items in codes if items]
    scope = "Nobody has looked at these files." if report.is_exempt else f"{_scope(report)} By reading the code, nothing was run."
    return [_details("What was checked", "\n\n".join([*parts, scope]))]


def _listed(title: str, items: Sequence[str]) -> str:
    return "\n".join([title, "", *(f"- {item}" for item in items)])


def _scope(report: Report) -> str:
    files = "1 file" if report.files == 1 else f"{report.files} files"
    lines = "1 changed line" if report.lines == 1 else f"{report.lines} changed lines"
    kind = f"New since {text.code(report.since[:7])}" if report.since else "Full review"
    if report.has_new_base:
        kind += " and in the target branch" if report.since else ", with what is new in the target branch"
    return f"{kind}: {files}, {lines}, effort {text.line(report.effort)}."


def _usage(report: Report) -> str:
    """How long Claude took, and its tokens. Nothing in a record that does not say, such as an older one."""
    time = f"{report.seconds} s" if report.seconds < LONG else f"{round(report.seconds / 60)} min"
    thousands = round(report.tokens / 1000)
    tokens = f"{max(thousands, 1)}k tokens" if thousands < THOUSAND else f"{report.tokens / 1_000_000:.1f}M tokens"
    return (f" · {time}" if report.seconds else "") + (f" · {tokens}" if report.tokens else "")


def _footer(now: Ledger, *, is_record: bool = True) -> str:
    model = f" · {text.line(now.report.model)}" if now.report.model else ""
    warning = " · do not edit this comment, it is the reviewer's record" if is_record else ""
    # Without backticks, GitHub links the commit.
    done = "Not reviewed:" if now.report.is_exempt else "Reviewed"
    return f"<sub>{done} {now.reviewed.head[:7]} · round {now.round}{model}{_usage(now.report)}{warning}</sub>"


def paused(limit: int) -> str:
    return f"The automatic reviews pause after {'1 round' if limit == 1 else f'{limit} rounds'}. Comment `/review` for one more."


def notice(meta: Meta, version: Identity | None, *, is_command: bool) -> Notice:
    """For a pull request that is not reviewed because of its size or its files."""
    head = version.head if version else ""
    # Nothing else says so when there is no review.
    wrong = "".join(f"\n\n{alert}" for alert in _about_settings(meta))
    if meta.status == bundle.NOTHING:
        listed = "\n".join(f"- {item}" for item in _codes([path[:LONGEST_PATH] for path in meta.excluded[:MOST_LISTED]]))
        more = f"\n- and {len(meta.excluded) - MOST_LISTED} more" if len(meta.excluded) > MOST_LISTED else ""
        content = "Every changed file is excluded by configuration.\n\n" + _details(f"Excluded ({len(meta.excluded)})", listed + more)
        return Notice(f"Nothing to review in {head[:7]}", content + wrong, version)
    if meta.status == bundle.PAUSED:
        return Notice(f"Paused: {head[:7]} is not reviewed", f"{paused(meta.rounds)}{wrong}", version)
    again = "Split the pull request." if is_command else "Comment `/review` to have it reviewed anyway."
    return Notice(f"Not reviewed: {head[:7]}", f"{meta.size} changed lines are more than the limit of {meta.limit}. {again}{wrong}", version)
