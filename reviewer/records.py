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
"""The record of a `/review` command.

GitHub drops a run that a newer one replaces, so a command would get lost with it. The gate therefore
writes each authorised command into a reply, and only this record counts from then on.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from reviewer import notes
from reviewer.command import Options
from reviewer.github import Api
from reviewer.notes import Note


@dataclass(frozen=True)
class Command:
    """An authorised command as the gate read it. id is the ID of its comment. is_own: the App has asked for
    this review itself, and no person.
    """

    id: int
    options: Options
    target: str | None
    is_own: bool = False


@dataclass(frozen=True)
class Record:
    """An authorised command. target is the commit it is bound to, None for the newest one."""

    note: Note
    command: int
    options: Options
    target: str | None
    is_open: bool
    is_own: bool = False


def _read(note: Note) -> Record | None:
    data = note.data
    if note.kind != notes.COMMAND or not isinstance(data.get("command"), int):
        return None
    options = Options(data.get("scope"), data.get("tier"), data.get("effort"))
    return Record(note, data["command"], options, data.get("target"), data.get("state") == "open", data.get("own") is True)


def served(found: list[Note]) -> dict[int, Note]:
    """The commands that already have a posted result, by comment ID. A pending round is none yet."""
    results = [note for note in found if note.kind == notes.RESULT or (note.kind == notes.LEDGER and not {"before", "next"} & note.data.keys())]
    return {note.data["command"]: note for note in results if isinstance(note.data.get("command"), int)}


def of(found: list[Note]) -> list[Record]:
    """Every record, the newest command last."""
    return sorted((record for note in found if (record := _read(note))), key=lambda record: record.command)


def pending(found: list[Note]) -> list[Record]:
    """The records that still wait for a review. One with a posted result only waits to be closed."""
    done = served(found)
    return [record for record in of(found) if record.is_open and record.command not in done]


def _body(text: str, command: Command, state: str) -> str:
    options = command.options
    data: dict[str, Any] = {"kind": notes.COMMAND, "command": command.id, "state": state, "target": command.target}
    data |= {"scope": options.scope, "tier": options.tier, "effort": options.effort}
    data |= {"own": True} if command.is_own else {}
    return f"{text}\n\n{notes.hide(data)}"


def newest(found: list[Note], target: str | None) -> Record | None:
    """The newest command that waits for a review of this commit, or of the newest one for None. One of a
    person counts before the App's own.
    """
    waiting = [record for record in pending(found) if record.target == target]
    return max(waiting, key=lambda record: (not record.is_own, record.command), default=None)


def write(api: Api, pr: int, found: list[Note], command: Command) -> Command:
    """Writes the record and returns what counts from then on.

    The gate can run again for the same comment. The first record then stands, whatever the pull
    request looks like by now.
    """
    for record in of(found):
        if record.command == command.id:
            return Command(record.command, record.options, record.target, record.is_own)
    commit = f" for commit `{command.target[:7]}`" if command.target else ""
    text = f"Review queued: {command.options}{commit}."
    api.post(f"issues/{pr}/comments", {"body": _body(text, command, "open")})
    return command


def close(api: Api, record: Record, text: str) -> None:
    body = _body(text, Command(record.command, record.options, record.target, record.is_own), "closed")
    api.patch(f"issues/comments/{record.note.id}", {"body": body})
