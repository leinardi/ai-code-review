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
"""Writes the summary: which comment it is, and what fits into it."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Collection, Iterator, Mapping
from dataclasses import replace
from typing import Any

from reviewer import acceptance, ledger, notes, render, verdict
from reviewer.github import HTTP_NOT_FOUND, Api, GitHubError
from reviewer.identity import Identity
from reviewer.ledger import Ledger, Notice
from reviewer.notes import Note

# GitHub takes 65536 characters. The rest has room for the note about the next round.
LONGEST = 64_000
# For the record of a new round, which is percent-encoded. The text around it only gets what is left, so
# that a link or a notice more never costs a part of the record.
RECORD = 40_000
# What a record that is only written again may take. One of v0.7.0 can be larger.
LARGEST_RECORD = 60_000
ROWS = (20, 5, 0)
# In the hidden data: what the summary was written from, see acceptance.digest(), and whether its text shows
# everything that is open. An acceptance needs both.
VIEW = "view"
WHOLE = "whole"
# The text of a notice, for when the summary is written again below it. With a large record, it is left out.
WHY = "why"
MOST_WITH_WHY = 50_000


def _without_texts(whole: Ledger, linked: Collection[str]) -> Iterator[Ledger]:
    """The record with the texts of fewer and fewer findings. linked are the ones with a conversation,
    which has the text too, as has the receipt of an accepted one. The others have it only here, so theirs go last and one by one, the worst at the end.
    """
    current = replace(whole, entries=tuple(entry.short() if entry.is_closed else entry for entry in whole.entries))
    yield current
    current = replace(current, entries=tuple(entry.short() if entry.id in linked or entry.accepted else entry for entry in current.entries))
    yield current
    for least in reversed(render.worst_first([entry for entry in current.open if entry.body])):
        current = replace(current, entries=tuple(entry.short() if entry.id == least.id else entry for entry in current.entries))
        yield current


def _smaller(whole: Ledger, linked: Collection[str]) -> Iterator[Ledger]:
    """The record with less and less in it."""
    yield whole
    texts = whole
    for texts in _without_texts(whole, linked):
        yield texts
    bare = replace(texts, report=whole.report.bare())
    yield bare
    still_open = replace(bare, entries=tuple(bare.standing))
    yield still_open
    # From here on, findings are missing.
    blocking = tuple(replace(entry, note="") for entry in still_open.entries if entry.is_blocking)
    yield replace(still_open, entries=blocking, is_short=True)
    is_lost = whole.is_blind or bool(blocking)
    yield replace(still_open, entries=(), is_short=True, is_blind=is_lost, result=verdict.CHANGES if is_lost else whole.result)


def kept(whole: Ledger, linked: Collection[str] = (), most: int = RECORD) -> Ledger:
    """As much of the record as fits. linked are the findings with a conversation."""
    records = list(_smaller(whole, linked))
    fitting = bisect_left(records, True, key=lambda known: len(notes.hide(ledger.finished(known))) <= most)
    return records[min(fitting, len(records) - 1)]


def _text(now: Ledger, links: Mapping[str, str], room: int, notice: Notice | None = None, *, is_record: bool = True) -> tuple[str, bool]:
    """The summary with as much as fits, and whether it shows everything that is open. That is only about the
    text: the record stays as it is.
    """
    smaller = list(_without_texts(now, links))
    bare = replace(smaller[-1], report=now.report.bare())
    views: list[tuple[Ledger, dict[str, Any]]] = [(now, {}), *((view, {"has_prompt": False}) for view in (now, *smaller, bare))]
    views += [(bare, {"has_prompt": False, "most_rows": rows}) for rows in ROWS]

    def text(view: tuple[Ledger, dict[str, Any]]) -> str:
        return render.summary(view[0], links, notice=notice, is_record=is_record, **view[1])

    fitting = bisect_left(views, True, key=lambda view: len(text(view)) <= room)
    if fitting == len(views):
        return render.heading(now, notice), False
    view, options = views[fitting]
    return text(views[fitting]), _is_everything(view, links, options.get("most_rows"))


def _is_everything(view: Ledger, links: Mapping[str, str], most_rows: int | None) -> bool:
    """Whether a reader of this view knows all that they would accept: what Claude says, and each open finding,
    with its text here or in its conversation.
    """
    if view.is_incomplete or view.is_blind or not view.report.summary:
        return False
    if view.asks and len(view.report.summary) == ledger.LONGEST_SUMMARY:
        # It was cut, and is the only reason for the request.
        return False
    has_rows = most_rows is None or len(view.open) <= most_rows
    return has_rows and all(entry.id in links or entry.body for entry in view.open)


def _version(notice: Notice) -> dict[str, str] | bool:
    """What the hidden data says about a notice: the version it is about, if known."""
    return notice.version.as_dict() if notice.version else True


def _noted(data: dict[str, Any], notice: Notice, most: int = MOST_WITH_WHY) -> dict[str, Any]:
    """The hidden data with the notice, and with its text when there is room."""
    data = data | {"notice": _version(notice)}
    why = data | {WHY: [notice.title, notice.text]}
    return why if len(notes.hide(why)) <= most else data


def page(known: Ledger, links: Mapping[str, str], notice: Notice | None = None) -> str:
    """The summary of a finished round."""
    data = ledger.finished(known) | {VIEW: acceptance.digest(known)}
    data = _noted(data, notice) if notice else data
    hidden = notes.hide(data | {WHOLE: True})
    text, is_everything = _text(known, links, LONGEST - len(hidden), notice)
    return f"{text}\n\n{hidden if is_everything else notes.hide(data)}"


def _newest(found: list[Note]) -> Note | None:
    return max((note for note in found if note.kind == notes.LEDGER), key=lambda note: note.id, default=None)


def _data(found: list[Note]) -> dict[str, Any]:
    """The hidden data of the summary."""
    newest = _newest(found)
    return newest.data if newest else {}


def digest_before(found: list[Note], time: str) -> str:
    """What somebody could read at this time, or nothing when that is not known. GitHub's times have only
    seconds, so a summary of the same one does not count.
    """
    newest = _newest(found)
    return digest(found) if newest and newest.updated and newest.updated < time else ""


def digest(found: list[Note]) -> str:
    """What the summary was written from, or nothing when it does not show everything."""
    data = _data(found)
    return str(data.get(VIEW, "")) if data.get(WHOLE) is True else ""


def is_stale(found: list[Note], current: Ledger) -> bool:
    """Whether a receipt has come or gone since the summary was written. One of an older version does not say."""
    return VIEW in (data := _data(found)) and data[VIEW] != acceptance.digest(current)


def notice_of(found: list[Note]) -> Notice | None:
    """The notice in the summary."""
    data = _data(found)
    version = data.get("notice")
    if not version:
        return None
    title, text = data.get(WHY) or ("Not reviewed", "The newest version has no review.")
    return Notice(title, text, version=Identity.read(version) if isinstance(version, dict) else None)


def started(new: Ledger, old: Ledger | None, links: Mapping[str, str]) -> tuple[str, bool]:
    """The summary before the review is posted, and whether it has all of the new round.

    Whatever happens then, the old round is still in it.
    """
    hidden = notes.hide(ledger.pending(new, old))
    if len(hidden) <= LARGEST_RECORD:
        return f"{_text(new, links, LONGEST - len(hidden))[0]}\n\n{hidden}", True
    hidden = notes.hide(ledger.announced(new, old))
    text = _text(old, links, LONGEST - len(hidden))[0] if old else "### Review in progress"
    return f"{text}\n\n{hidden}", False


def outdated(now: Ledger, links: Mapping[str, str], notice: Notice) -> str:
    """The same text for a review that is no round, and therefore no record."""
    return _text(now, links, LONGEST, notice, is_record=False)[0]


def place(api: Api, app: str, pr: int, found: list[Note]) -> int:
    """The ID of the comment that is the summary, or 0. Only trusted data says which one it is."""
    own = [note.id for note in found if note.kind == notes.LEDGER]
    if own:
        return max(own)
    named = [note for note in found if note.kind == notes.RESULT and isinstance(note.data.get("summary"), int)]
    number = max(named, key=lambda note: note.id).data["summary"] if named else 0
    # The record of a command, for example.
    if not number or any(note.id == number for note in found):
        return 0
    try:
        comment = api.get(f"issues/comments/{number}")
    except GitHubError as error:
        if error.status == HTTP_NOT_FOUND:
            return 0
        raise
    user = comment["user"] or {}
    is_own = user.get("type") == "Bot" and user.get("login") == f"{app}[bot]" and comment["issue_url"].endswith(f"/issues/{pr}")
    return number if is_own else 0


def put(api: Api, pr: int, number: int, body: str) -> dict[str, Any]:
    """Writes the summary into its comment, or a new one."""
    written: dict[str, Any] = api.patch(f"issues/comments/{number}", {"body": body}) if number else api.post(f"issues/{pr}/comments", {"body": body})
    return written


def with_notice(current: Ledger | None, links: Mapping[str, str], notice: Notice, command: int) -> str:
    """The last round, if there is one, under the reason why the newest version has no review."""
    if current:
        return page(kept(replace(current, command=command or current.command), links, LARGEST_RECORD), links, notice)
    text = render.summary(None, links, notice=notice)
    hidden = notes.hide(_noted({"kind": notes.LEDGER, "command": command or None}, notice, min(MOST_WITH_WHY, LONGEST - len(text))))
    return f"{text}\n\n{hidden}"
