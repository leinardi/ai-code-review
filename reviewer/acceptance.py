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
"""What the owner of a repository has accepted: open findings that stay as they are, with the reason.

Each acceptance is a comment of the App, the receipt, and nothing copies it. The record of the rounds keeps
the findings as open, so without its receipt a finding is open again. ledger.read() puts the two together.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Any

from reviewer import notes, text, verdict
from reviewer.github import Api, get_all
from reviewer.identity import Identity
from reviewer.notes import Note

if TYPE_CHECKING:
    from reviewer.ledger import Entry, Ledger

# GitHub takes 65536 characters.
LONGEST = 64_000
# On the comment with the command, from before its receipt is written. Nobody else can take it away, so a
# command without a receipt is known to have had one, or to have ended in between.
MARK = "rocket"
TAKE_BACK = "To take it back, delete this comment and comment `/review`. Do not edit it, it is the reviewer's record"


@dataclass(frozen=True)
class Item:
    """An accepted finding, as it was then."""

    id: str
    path: str
    line: int
    severity: str
    category: str
    title: str
    problem: str = ""


@dataclass(frozen=True)
class Receipt:
    """One acceptance. command is the ID of the comment that asked for it, and by who wrote that.

    asks: the review of this round has requested changes, and that is accepted too. url is where the receipt
    is, and no part of it.
    """

    command: int
    by: str
    reason: str
    round: int
    reviewed: Identity
    basis: str
    asks: bool
    items: tuple[Item, ...]
    url: str = ""

    def covers(self, entry: Entry) -> bool:
        """Whether this is about that very finding. An ID alone can come back."""
        return any((item.id, item.path, item.title) == (entry.id, entry.path, entry.title) for item in self.items)

    def as_dict(self) -> dict[str, Any]:
        data = {name: value for name, value in asdict(self).items() if name not in ("reviewed", "url")}
        return {**data, "items": [asdict(item) for item in self.items], **self.reviewed.as_dict()}


def of(command: int, by: str, reason: str, current: Ledger) -> Receipt:
    """The receipt for everything that is open in the last round."""
    items = tuple(Item(entry.id, entry.path, entry.line, entry.severity, entry.category, entry.title, entry.body) for entry in current.open)
    asks = current.result == verdict.CHANGES
    return Receipt(command, by, reason, current.round, current.reviewed, current.basis, asks, items)


def read(found: list[Note]) -> tuple[Receipt, ...]:
    """The trusted receipts, the oldest first."""
    receipts = [(note.id, receipt) for note in found if note.kind == notes.ACCEPTED and (receipt := _read(note))]
    return tuple(receipt for _, receipt in sorted(receipts, key=lambda pair: pair[0]))


def _read(note: Note) -> Receipt | None:
    data, reviewed = note.data, Identity.read(note.data)
    if reviewed is None:
        return None
    try:
        items = tuple(Item(**item) for item in data["items"])
        who, where = (int(data["command"]), str(data["by"]), str(data["reason"])), (int(data["round"]), reviewed, str(data["basis"]))
        return Receipt(*who, *where, bool(data["asks"]), items, note.url)
    except (KeyError, TypeError, ValueError):
        return None


def body(receipt: Receipt, links: Mapping[str, str]) -> str:
    """The comment, or nothing when it does not fit. links has the conversations by finding."""
    bare = replace(receipt, items=tuple(replace(item, problem="") for item in receipt.items))
    texts = (f"{_visible(receipt, links)}\n\n{notes.hide({'kind': notes.ACCEPTED, **known.as_dict()})}" for known in (receipt, bare))
    return next((whole for whole in texts if len(whole) <= LONGEST), "")


def is_marked(api: Api, app: str, command: int) -> bool:
    """Whether a run has already served this command."""
    found = get_all(api, f"issues/comments/{command}/reactions")
    return any(item["content"] == MARK and item["user"] and item["user"]["login"] == f"{app}[bot]" for item in found)


def mark(api: Api, command: int) -> None:
    api.post(f"issues/comments/{command}/reactions", {"content": MARK})


def digest(current: Ledger) -> str:
    """Stands for all that the summary of this state shows: the record, the receipts, and what follows from both."""
    view = {"record": current.as_dict(), "receipts": [{**receipt.as_dict(), "url": receipt.url} for receipt in current.receipts]}
    view |= {"open": [entry.id for entry in current.open], "result": current.result}
    return hashlib.sha256(json.dumps(view, sort_keys=True).encode()).hexdigest()


def _visible(receipt: Receipt, links: Mapping[str, str]) -> str:
    lines = []
    for item in receipt.items:
        title = text.cell(item.title, is_table=False)
        linked = f"[{title}]({links[item.id]})" if item.id in links else title
        lines.append(f"- {linked}, {text.code(f'{item.path}:{item.line}' if item.line else item.path)}")
    if receipt.asks:
        lines.append(f"- {'and the' if lines else 'The'} request for changes of round {receipt.round}")
    parts = [f"**Accepted by {text.code(receipt.by)}:** {text.line(receipt.reason)}", "\n".join(lines), f"<sub>{TAKE_BACK}</sub>"]
    return "\n\n".join(part for part in parts if part)
