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
"""The findings of all rounds, kept in one comment of the App.

It is a record, not a rule engine. notes.py gives it only when the App wrote the comment and nobody
else edited it last; without it the next review is full.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

from reviewer import notes, text, verdict
from reviewer.contract import FIXED, OPEN, Account, Answer, Finding
from reviewer.github import Api
from reviewer.identity import Identity
from reviewer.notes import Note

ICONS = {OPEN: "⬜", FIXED: "✅"}
WITHDRAWN_ICON = "\N{HEAVY MINUS SIGN}"
# GitHub takes 65536 characters, and the hidden data is percent-encoded.
LONGEST = 60_000
# Of each part of a finding.
LONGEST_PART = 800
LONGEST_NOTE = 300


@dataclass(frozen=True)
class Entry:
    """A published finding. line is where it was then. is_blocking: it asks for a change."""

    id: str
    path: str
    line: int
    severity: str
    category: str
    title: str
    body: str
    is_blocking: bool
    status: str = OPEN
    note: str = ""

    @property
    def is_open(self) -> bool:
        return self.status == OPEN

    @property
    def round(self) -> int:
        return int(self.id[1:].partition(".")[0])


@dataclass(frozen=True)
class Ledger:
    """round is the last one, and reviewed the newest code that needs no other review.

    checked is the version that result and entries are about, looked at together with the state of the
    target branch. It stays behind when something was skipped, and only it can carry an approval. None
    when a round has built on a skipped version: with approvals, the next review is then full.
    """

    round: int
    reviewed: Identity
    result: str
    entries: tuple[Entry, ...] = ()
    note: int = 0
    checked: Identity | None = None

    def last(self, *, approve: bool) -> Identity | None:
        """The version to compare a new one with."""
        return self.checked if approve else self.reviewed

    @property
    def open(self) -> list[Entry]:
        return [entry for entry in self.entries if entry.is_open]


def read(found: list[Note]) -> Ledger | None:
    """The newest ledger that is complete, or None."""
    ledgers = [ledger for note in found if note.kind == notes.LEDGER and (ledger := _read(note))]
    return max(ledgers, key=lambda ledger: ledger.round, default=None)


def _read(note: Note) -> Ledger | None:
    data = note.data
    reviewed = Identity.read(data)
    try:
        entries = tuple(Entry(**item) for item in data["entries"])
        checked = Identity.read(data.get("checked") or {})
        return Ledger(int(data["round"]), reviewed, str(data["result"]), entries, note.id, checked) if reviewed else None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def last_round(found: list[Note]) -> int:
    """The highest round of any trusted result. A lost ledger must not make IDs come back."""
    rounds = [note.data.get("round") for note in found if note.kind in (notes.LEDGER, notes.RESULT)]
    return max((number for number in rounds if isinstance(number, int)), default=0)


def numbered(answer: Answer, number: int) -> Answer:
    """The answer with an ID for each new finding."""
    return replace(answer, findings=tuple(replace(finding, id=f"r{number}.{index}") for index, finding in enumerate(answer.findings, 1)))


@dataclass(frozen=True)
class Round:
    """A review that goes into the ledger. is_complete: it knew everything the target branch gained.
    is_refused: a script has found something that must change.
    """

    number: int
    reviewed: Identity
    is_complete: bool = True
    is_refused: bool = False


def after(current: Ledger | None, done: Round, answer: Answer, shown: list[Finding]) -> Ledger:
    """The ledger after a review. An open finding the answer does not account for stays open."""
    accounts = {account.id: account for account in answer.earlier}
    entries = [_accounted(entry, accounts.get(entry.id)) for entry in current.entries] if current else []
    entries += [_entry(finding) for finding in shown]
    # Never the older version: the result is not about that one any more.
    checked = done.reviewed if done.is_complete else None
    new = Ledger(done.number, done.reviewed, "", tuple(entries), current.note if current else 0, checked)
    return replace(new, result=verdict.of(answer, new.open, is_refused=done.is_refused))


def _accounted(entry: Entry, account: Account | None) -> Entry:
    if not entry.is_open or account is None:
        return entry
    return replace(entry, status=account.status, note=account.note[:LONGEST_NOTE])


def _entry(finding: Finding) -> Entry:
    where = (finding.id, finding.path, finding.line, finding.severity, finding.category)
    return Entry(*where, finding.title, finding.joined(LONGEST_PART), verdict.is_blocking(finding))


def save(api: Api, pr: int, ledger: Ledger) -> None:
    """Writes the ledger into its comment, or a new one."""
    body = _fitting(ledger)
    if body is None:
        # The old one stays: the next round then looks at everything since that.
        print("::warning::The findings do not fit into one comment, so the record of the rounds is not updated.")
    elif ledger.note:
        api.patch(f"issues/comments/{ledger.note}", {"body": body})
    else:
        api.post(f"issues/{pr}/comments", {"body": body})


def _fitting(ledger: Ledger) -> str | None:
    """The comment, with less about finished findings, and then about open ones, until it fits."""
    closed = tuple(entry if entry.is_open else replace(entry, body="") for entry in ledger.entries)
    short = tuple(replace(entry, body="") for entry in closed)
    for entries in (closed, short, tuple(entry for entry in short if entry.is_open)):
        body = _body(replace(ledger, entries=entries))
        if len(body) <= LONGEST:
            return body
    return None


def _body(ledger: Ledger) -> str:
    data = {"kind": notes.LEDGER, "round": ledger.round, "result": ledger.result, **ledger.reviewed.as_dict()}
    data["checked"] = ledger.checked.as_dict() if ledger.checked else None
    hidden = notes.hide({**data, "entries": [asdict(entry) for entry in ledger.entries]})
    lines = [f"- {line(entry)}" for entry in ledger.entries] or ["None so far."]
    head = f"**Findings after round {ledger.round}**, up to commit {text.code(ledger.reviewed.head[:7])}"
    listed = "\n".join(lines)
    note = "<sub>The reviewer keeps its record in this comment. If somebody edits it, the next review starts over.</sub>"
    return f"{head}\n\n<details>\n<summary>{len(ledger.open)} open, {len(ledger.entries)} in all</summary>\n\n{listed}\n\n</details>\n\n{note}\n\n{hidden}"


def line(entry: Entry) -> str:
    """One finding as an item of a list, with what the last round said about it."""
    icon = ICONS.get(entry.status, WITHDRAWN_ICON)
    reason = f" ({text.line(entry.note)})" if entry.note else ""
    return f"{icon} {entry.status} · {entry.severity} · {entry.id} · {text.code(entry.path)}: {text.line(entry.title)}{reason}"
