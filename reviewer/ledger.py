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
"""The rounds of a pull request and their findings, kept in the summary, which is a comment of the App.

It is a record, not a rule engine. notes.py gives it only when the App wrote the comment and nobody
else edited it last; without it the next review is full.

A round is written down before its review is posted, and is pending until the summary is finished. A
run can end in between, so read() decides from the reviews whether a pending round took place.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, fields, replace
from typing import TYPE_CHECKING, Any

from reviewer import acceptance, notes, verdict
from reviewer.acceptance import Receipt
from reviewer.contract import OPEN, Account, Answer, Finding
from reviewer.identity import Identity
from reviewer.notes import Note

if TYPE_CHECKING:
    from reviewer.bundle import Meta

# Of each part of a finding, and of the code of its fix. Half of the code would mislead, so more is left out.
LONGEST_PART = 800
LONGEST_CODE = 1_500
LONGEST_NOTE = 300
LONGEST_SUMMARY = 1_500
LONGEST_ITEM = 300
MOST_ITEMS = 20
MOST_BARE = 5
# The other version of a pending record. BEFORE: this is the new round, and that the one it replaces.
# NEXT: this is still the old round, because both together do not fit.
BEFORE = "before"
NEXT = "next"
# Of a review: the summary did not have the findings yet.
PROVISIONAL = "provisional"


@dataclass(frozen=True)
class Entry:
    """A published finding. line is where it was then. is_blocking: it asks for a change.

    body is the problem, or everything in a record of v0.7.0. closed is the commit that closed it. accepted is
    the address of the receipt when the owner has accepted it. The record does not say so: there it is open.
    """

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
    impact: str = ""
    fix: str = ""
    sketch: str = ""
    code: str = ""
    closed: str = ""
    closed_round: int = 0
    accepted: str = ""

    @property
    def is_open(self) -> bool:
        return self.status == OPEN and not self.accepted

    @property
    def is_closed(self) -> bool:
        """Fixed or withdrawn. An accepted finding is neither open nor closed."""
        return self.status != OPEN

    @property
    def round(self) -> int:
        return int(self.id[1:].partition(".")[0])

    @property
    def text(self) -> str:
        """The finding as one text, for agents."""
        return f"{self.body}\n\nWhy it matters: {self.impact}\n\nFix: {self.fix}" if self.fix else self.body

    def short(self) -> Entry:
        """Without its texts."""
        return replace(self, body="", impact="", fix="", sketch="", code="")


def _items(values: Iterable[str]) -> tuple[str, ...]:
    found = [value[:LONGEST_ITEM] for value in values]
    return tuple(found) if len(found) <= MOST_ITEMS else (*found[:MOST_ITEMS], f"and {len(found) - MOST_ITEMS} more")


@dataclass(frozen=True)
class Report:
    """What the summary says about the last round, besides its findings. remark says why it is no
    approval. The lists are those of Checked and Meta. is_exempt: nobody has reviewed this, because
    the settings want no review of these files.
    """

    description: str = ""
    differs: str = ""
    summary: str = ""
    remark: str = ""
    examined: str = ""
    looked_for: tuple[str, ...] = ()
    not_judged: tuple[str, ...] = ()
    needs_release: tuple[str, ...] = ()
    more_nits: int = 0
    model: str = ""
    effort: str = ""
    since: str = ""
    files: int = 0
    lines: int = 0
    has_new_base: bool = False
    excluded: tuple[str, ...] = ()
    wrong_pins: tuple[str, ...] = ()
    unknown_pins: tuple[str, ...] = ()
    unmerged: tuple[str, ...] = ()
    unused: tuple[str, ...] = ()
    unread_rules: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()
    wrong_settings: tuple[str, ...] = ()
    unseen: tuple[str, ...] = ()
    partial: tuple[str, ...] = ()
    is_exempt: bool = False
    seconds: int = 0
    tokens: int = 0

    @classmethod
    def of(cls, answer: Answer, meta: Meta, *, remark: str, more_nits: int) -> Report:
        return cls(
            description=answer.description,
            differs=answer.differs,
            summary=answer.summary[:LONGEST_SUMMARY],
            remark=remark[:LONGEST_SUMMARY],
            **asdict(answer.checked),
            more_nits=more_nits,
            model=meta.model,
            effort=meta.effort,
            since=meta.since,
            files=meta.count,
            lines=meta.size,
            has_new_base=meta.has_new_base,
            excluded=_items(meta.excluded),
            wrong_pins=_items(meta.wrong_pins),
            unknown_pins=_items(meta.unknown_pins),
            unmerged=_items(meta.unmerged),
            unused=_items(meta.unused),
            unread_rules=_items(meta.unread_rules),
            problems=_items(meta.problems),
            wrong_settings=_items(meta.wrong_settings),
            unseen=_items(meta.unseen),
            partial=_items(meta.partial),
            is_exempt=meta.is_exempt,
            seconds=meta.seconds,
            tokens=meta.tokens,
        )

    @classmethod
    def read(cls, data: Any) -> Report:
        """Records of v0.7.0 have none."""
        known = {field.name for field in fields(cls)}
        given = data if isinstance(data, dict) else {}
        values: dict[str, Any] = {name: tuple(value) if isinstance(value, list) else value for name, value in given.items() if name in known}
        return cls(**values)

    def bare(self) -> Report:
        """Only what a reader cannot do without."""
        summary = self.summary[:LONGEST_SUMMARY]
        kept = Report(self.description, self.differs, summary, self.remark, model=self.model, effort=self.effort, since=self.since)
        return replace(
            kept,
            files=self.files,
            lines=self.lines,
            wrong_pins=self.wrong_pins[:MOST_BARE],
            unmerged=self.unmerged[:MOST_BARE],
            needs_release=self.needs_release[:MOST_BARE],
            unread_rules=self.unread_rules[:MOST_BARE],
            problems=self.problems[:MOST_BARE],
            wrong_settings=self.wrong_settings[:MOST_BARE],
            unseen=self.unseen[:MOST_BARE],
            is_exempt=self.is_exempt,
            seconds=self.seconds,
            tokens=self.tokens,
        )


@dataclass(frozen=True)
class Notice:
    """Why the newest version has no review. It is shown above the last one. version is that one, if known."""

    title: str
    text: str
    version: Identity | None = None


@dataclass(frozen=True)
class Ledger:
    """round is the last one, and reviewed the newest code that needs no other review.

    checked is the version that result and entries are about, looked at together with the state of the
    target branch. It stays behind when something was skipped, and only it can carry an approval. None
    when a round has built on a skipped version: with approvals, the next review is then full. basis
    stands for the settings that decided what this round left out, see valid().

    command is the last one this record has served. is_short: findings did not fit, so the next review
    has to be full. is_cut: the same, because Claude had more findings that block than an answer may have.
    is_blind: findings that block may be lost, so nothing is ever approved again.
    is_pending: the summary does not show this state yet.

    asks: Claude has requested changes in this round, and no open finding explains it. result is what counts,
    with what the owner has accepted. receipts are for this, and in no record.
    """

    round: int
    reviewed: Identity
    result: str
    entries: tuple[Entry, ...] = ()
    checked: Identity | None = None
    report: Report = Report()
    command: int = 0
    is_short: bool = False
    is_cut: bool = False
    is_blind: bool = False
    is_pending: bool = False
    notice: Notice | None = None
    basis: str = ""
    asks: bool = False
    receipts: tuple[Receipt, ...] = ()

    def valid(self, basis: str) -> Identity | None:
        """The version that can carry an approval under these settings. Under others, something can have been
        left out of the review that they want reviewed. Nothing else tells whether checked counts.
        """
        return self.checked if self.basis == basis else None

    def newest(self, basis: str | None) -> Identity | None:
        """The version that needs no review. basis is None when nothing can be approved."""
        return self.reviewed if basis is None else self.valid(basis)

    def last(self, now: Identity, basis: str | None) -> Identity | None:
        """The version to compare this one with. When findings are missing, that is only the same one."""
        newest = self.newest(basis)
        return newest if newest == now or not self.is_incomplete else None

    @property
    def is_incomplete(self) -> bool:
        """Whether findings are missing that only a full review can find again."""
        return self.is_short or self.is_cut

    @property
    def open(self) -> list[Entry]:
        return [entry for entry in self.entries if entry.is_open]

    @property
    def standing(self) -> list[Entry]:
        """What nobody has fixed or withdrawn, accepted or not."""
        return [entry for entry in self.entries if not entry.is_closed]

    @property
    def is_requested(self) -> bool:
        """Whether changes are requested without a finding, and nobody has accepted that."""
        return self.asks and not any(receipt.asks and receipt.round == self.round for receipt in self.receipts)

    @property
    def acceptances(self) -> list[Receipt]:
        """The receipts that still make a difference."""
        used = {entry.accepted for entry in self.standing if entry.accepted}
        return [receipt for receipt in self.receipts if receipt.url in used or (receipt.asks and receipt.round == self.round)]

    @property
    def recorded(self) -> str:
        """The result without anything the owner has accepted."""
        is_covered = self.asks or any(entry.accepted and entry.is_blocking for entry in self.standing)
        return verdict.CHANGES if is_covered else self.result

    def as_dict(self) -> dict[str, Any]:
        """The record. Only what differs from the default, to save room."""
        data = {"round": self.round, "result": self.recorded, "asks": self.asks, **self.reviewed.as_dict()}
        data["checked"] = self.checked.as_dict() if self.checked else None
        data["entries"] = [_sparse(replace(entry, accepted="")) for entry in self.entries]
        data |= {"report": _sparse(self.report), "command": self.command or None, "short": self.is_short, "blind": self.is_blind}
        data |= {"cut": True} if self.is_cut else {}
        data["basis"] = self.basis
        return data


def _sparse(item: Entry | Report) -> dict[str, Any]:
    defaults = {field.name: field.default for field in fields(item)}
    return {name: value for name, value in asdict(item).items() if value != defaults[name]}


def read(found: list[Note]) -> Ledger | None:
    """The newest record that is complete, with what the owner has accepted, or None."""
    newest = _newest(found)
    if newest is None:
        return None
    if _is_blind(found, newest):
        newest = replace(newest, is_blind=True, result=verdict.CHANGES)
    return _accepted(newest, acceptance.read(found))


def _accepted(known: Ledger, receipts: tuple[Receipt, ...]) -> Ledger:
    """The record with these receipts over it, and the result that this makes."""

    def marked(entry: Entry) -> Entry:
        url = next((receipt.url for receipt in receipts if receipt.covers(entry)), "")
        return replace(entry, accepted="" if entry.is_closed else url)

    now = replace(known, entries=tuple(marked(entry) for entry in known.entries), receipts=receipts)
    is_covered = any(receipt.asks and receipt.round == known.round for receipt in receipts)
    if not is_covered and not any(entry.accepted for entry in now.standing):
        return now
    # What a script has found is not for the owner to accept, and neither is what is missing.
    is_refused = now.is_blind or now.is_cut or bool(now.report.wrong_pins or now.report.wrong_settings)
    is_blocked = is_refused or (now.asks and not is_covered) or any(entry.is_blocking for entry in now.open)
    return replace(now, result=verdict.CHANGES if is_blocked else verdict.NITS)


def is_blind(found: list[Note]) -> bool:
    """Whether findings that block may be lost. The reviews know it too: unlike the summary, nobody can
    delete them, and an edited one is not trusted, but still there.
    """
    return _is_blind(found, _newest(found))


def _is_blind(found: list[Note], newest: Ledger | None) -> bool:
    if (newest and newest.is_blind) or any(note.data.get("blind") for note in _reviews(found)):
        return True
    if newest is None and any(note.kind == notes.EDITED for note in found):
        return True
    known = newest.round if newest else 0
    # A round whose findings did not fit, or were not written down when its review was posted, and whose
    # record is gone.
    return any(
        (note.data.get("short") or note.data.get(PROVISIONAL)) and note.data.get("result") == verdict.CHANGES and note.data["round"] > known
        for note in _reviews(found)
    )


def _reviews(found: list[Note]) -> list[Note]:
    """The trusted reviews that are rounds."""
    return [
        note for note in found if note.kind == notes.RESULT and note.data.get("outcome") == notes.REVIEWED and isinstance(note.data.get("round"), int)
    ]


def _newest(found: list[Note]) -> Ledger | None:
    ledgers = [ledger for note in found if note.kind == notes.LEDGER and (ledger := _read(note.data, found))]
    return max(ledgers, key=lambda ledger: ledger.round, default=None)


def _read(data: dict[str, Any], found: list[Note]) -> Ledger | None:
    """The state that counts: that of a pending round when its review was posted, else the one before."""
    try:
        if BEFORE in data:
            new = _plain(data)
            if new and _is_posted(new, found):
                return replace(new, is_pending=True)
            before = data[BEFORE]
            # The round never happened.
            entries = [_reopened(entry, new.round) for entry in new.entries if entry.round != new.round] if new else []
            old = _plain({**before, "entries": []}) if before else None
            return replace(old, entries=tuple(entries), is_pending=True) if old else None
        old = _plain(data)
        if NEXT not in data:
            return old
        new = _plain({**data[NEXT], "entries": []})
        if new and _is_posted(new, found):
            return _without_findings(new, old)
        return replace(old, is_pending=True) if old else None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _plain(data: dict[str, Any]) -> Ledger | None:
    reviewed = Identity.read(data)
    if reviewed is None or "round" not in data:
        return None
    entries = tuple(Entry(**item) for item in data["entries"])
    checked = Identity.read(data.get("checked") or {})
    known = Ledger(int(data["round"]), reviewed, str(data["result"]), entries, checked, Report.read(data.get("report")))
    # One from before v1.3.0 does not say who has requested the changes.
    asks = bool(data.get("asks", known.result == verdict.CHANGES))
    is_short, is_cut, is_blind = (bool(data.get(mark)) for mark in ("short", "cut", "blind"))
    basis = str(data.get("basis", ""))
    return replace(known, command=data.get("command") or 0, is_short=is_short, is_cut=is_cut, is_blind=is_blind, basis=basis, asks=asks)


def _is_posted(pending: Ledger, found: list[Note]) -> bool:
    return any(note.data["round"] == pending.round and Identity.read(note.data) == pending.reviewed for note in _reviews(found))


def _reopened(entry: Entry, number: int) -> Entry:
    return replace(entry, status=OPEN, note="", closed="", closed_round=0) if entry.closed_round == number else entry


def _without_findings(new: Ledger, old: Ledger | None) -> Ledger:
    """A round that took place, but whose findings nobody wrote down. The old ones stay open."""
    entries = old.entries if old else ()
    is_lost = new.result == verdict.CHANGES or bool(old and old.is_blind)
    result = verdict.CHANGES if is_lost or any(entry.is_open and entry.is_blocking for entry in entries) else new.result
    return replace(new, entries=entries, result=result, is_short=True, is_blind=is_lost, is_pending=True)


def pending(new: Ledger, old: Ledger | None) -> dict[str, Any]:
    """The record of a round before its review is posted. Nothing of the old one is missing in it."""
    before = {name: value for name, value in old.as_dict().items() if name != "entries"} if old else None
    return {"kind": notes.LEDGER, **new.as_dict(), BEFORE: before}


def announced(new: Ledger, old: Ledger | None) -> dict[str, Any]:
    """The old record as it is, and a note of fixed size about the new round."""
    # With what the owner has accepted: that is in the old record, so nothing is lost with this round.
    small = {name: value for name, value in new.as_dict().items() if name not in ("entries", "report")} | {"result": new.result}
    return {"kind": notes.LEDGER, **(old.as_dict() if old else {}), NEXT: small}


def finished(ledger: Ledger) -> dict[str, Any]:
    return {"kind": notes.LEDGER, **ledger.as_dict()}


def last_round(found: list[Note]) -> int:
    """The highest round of any trusted result or receipt. A lost ledger must not make IDs come back."""
    current = _newest(found)
    others = [*(int(note.data["round"]) for note in _reviews(found)), *(receipt.round for receipt in acceptance.read(found))]
    return max([current.round if current else 0, *others])


def is_paused(found: list[Note], pause_after: int) -> bool:
    """Whether the automatic reviews wait after this many rounds. 0 is never. The rounds of a lost ledger count."""
    return 0 < pause_after <= last_round(found)


def numbered(answer: Answer, number: int) -> Answer:
    """The answer with an ID for each new finding."""
    return replace(answer, findings=tuple(replace(finding, id=f"r{number}.{index}") for index, finding in enumerate(answer.findings, 1)))


@dataclass(frozen=True)
class Round:
    """A review that goes into the ledger. is_full: it looked at the whole pull request, and not only at what
    was new. is_complete: it knew everything the target branch gained.
    is_refused: a script has found something that must change. command is the one it serves. basis is that
    of the settings it had. receipts are all there are, also when the record they were for is gone.
    """

    number: int
    reviewed: Identity
    is_full: bool
    is_complete: bool = True
    is_refused: bool = False
    is_blind: bool = False
    command: int = 0
    report: Report = Report()
    basis: str = ""
    receipts: tuple[Receipt, ...] = ()


def after(current: Ledger | None, done: Round, answer: Answer, shown: list[Finding]) -> Ledger:
    """The ledger after a review. An open finding the answer does not account for stays open.

    What was missing before is still missing after a review of only the news. That one can have started before
    anybody knew.
    """
    accounts = {account.id: account for account in answer.earlier}
    entries = [_accounted(entry, accounts.get(entry.id), done) for entry in current.entries] if current else []
    entries += [_entry(finding) for finding in shown]
    # Never the older version: the result is not about that one any more.
    checked = done.reviewed if done.is_complete else None
    new = Ledger(done.number, done.reviewed, "", tuple(entries), checked, done.report, done.command, is_blind=done.is_blind, basis=done.basis)
    if current and not done.is_full:
        new = replace(new, is_short=current.is_short, is_cut=current.is_cut)
    new = replace(new, is_cut=new.is_cut or answer.is_cut, asks=verdict.asks(answer, new.open))
    if new.asks:
        # Then this text is the only reason there is. Where there is no room, bare() cuts it.
        new = replace(new, report=replace(new.report, summary=answer.summary))
    result = verdict.of(answer, new.open, is_refused=done.is_refused or done.is_blind or new.is_cut)
    # A round that is only written down again can have receipts of its own.
    return _accepted(replace(new, result=result), done.receipts)


def _accounted(entry: Entry, account: Account | None, done: Round) -> Entry:
    if entry.is_closed or account is None:
        return entry
    known = replace(entry, status=account.status, note=account.note[:LONGEST_NOTE])
    return known if not known.is_closed else replace(known, closed=done.reviewed.head, closed_round=done.number)


def _entry(finding: Finding) -> Entry:
    where = (finding.id, finding.path, finding.line, finding.severity, finding.category)
    problem, impact, fix = (part[:LONGEST_PART] for part in (finding.problem, finding.impact, finding.fix))
    codes = (finding.sketch, finding.code if finding.suggestion is None else finding.suggestion)
    sketch, code = (code if code and len(code) <= LONGEST_CODE else "" for code in codes)
    return Entry(*where, finding.title, problem, finding.is_blocking, impact=impact, fix=fix, sketch=sketch, code=code)
