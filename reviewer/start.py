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
"""The start of the review job: decides what is reviewed, from the pull request as it is now.

Events can arrive out of order, so an automatic review never takes the commit from its event. The
newest open command decides the options, whichever event started the job.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from reviewer import approval, gate, identity, ledger, notes, records, verdict
from reviewer.command import Options
from reviewer.github import Api
from reviewer.identity import Identity
from reviewer.notes import Note
from reviewer.skipping import NEVER, Skip

RUN = "run"
# The pull request is closed or a draft again, or its code is reviewed, for example. Its value goes from job to job.
NOTHING_TO_DO = "skip"
MOVED = "moved"
# Nobody wants an automatic review of this pull request: the settings, by its label or title, or it is a draft.
SKIPPED = "skipped"
REVIEWED = notes.REVIEWED


@dataclass(frozen=True)
class Request:
    """What the gate authorised. The last four are for an acceptance, see gate.Accepting."""

    trigger: str
    action: str
    pr: int
    command: int
    target: str
    by: str = ""
    account: int = 0
    reason: str = ""
    digest: str = ""


@dataclass(frozen=True)
class Plan:
    """What the review job does, passed on to the publish job. command is the record it serves, and
    is_asked whether a person wants this review.
    """

    status: str
    reason: str
    identity: Identity | None = None
    command: int = 0
    options: Options = field(default_factory=Options)
    is_asked: bool = False

    def as_dict(self) -> dict[str, Any]:
        options = {"scope": self.options.scope, "tier": self.options.tier, "effort": self.options.effort}
        reviewed = self.identity.as_dict() if self.identity else None
        plain = {name: getattr(self, name) for name in ("status", "reason", "command", "is_asked")}
        return {**plain, "identity": reviewed, "options": options}

    @classmethod
    def read(cls, data: dict[str, Any]) -> Plan:
        reviewed = Identity.read(data["identity"]) if data["identity"] else None
        return cls(data["status"], data["reason"], reviewed, data["command"], Options(**data["options"]), data["is_asked"])


CLOSED = Plan(NOTHING_TO_DO, "the pull request is not open any more")


def is_reviewed(found: list[Note], wanted: Identity, basis: str | None = None) -> bool:
    """Whether exactly this code needs no other review. A comment about an outdated one is none.

    With a ledger, only the last version counts: after a push back to an older one, its findings and
    their state are those of the version in between.
    """
    current = ledger.read(found)
    return (current is not None and current.newest(basis) == wanted) or unrecorded(found, wanted) is not None


def unrecorded(found: list[Note], wanted: Identity) -> Note | None:
    """A review of this code that the ledger, if there is one, does not have yet."""
    current = ledger.read(found)
    for note in found:
        number = note.data.get("round")
        is_newer = current is None or (isinstance(number, int) and number > current.round)
        if note.kind == notes.RESULT and note.data.get("outcome") == REVIEWED and Identity.read(note.data) == wanted and is_newer:
            return note
    return None


def plan(api: Api, repo: str, app: str, request: Request, basis: str | None = None, skip: Skip = NEVER) -> Plan:  # noqa: PLR0913, PLR0917
    """basis is that of the settings, or None when nothing can be approved. skip has their rules for that."""
    try:
        return _open(api, repo, app, request, basis, skip)
    except identity.Gone:
        return CLOSED


def _open(api: Api, repo: str, app: str, request: Request, basis: str | None, skip: Skip) -> Plan:  # noqa: PLR0913, PLR0917
    pull = api.get(f"pulls/{request.pr}")
    if pull["state"] != "open":
        return CLOSED
    found = notes.load(api, repo, request.pr, app)
    waiting = records.newest(found, request.target or None)
    if request.target:
        return _fork(api, pull, waiting, request.target)
    if identity.is_fork(pull):
        return Plan(NOTHING_TO_DO, "the head is in a fork, which needs its own /review")
    now = identity.of(api, pull)
    if waiting and not waiting.is_own:
        return Plan(RUN, "/review", now, waiting.command, waiting.options, is_asked=True)
    # A late command that another run has served is no reason to stop: this run may just have
    # cancelled the review of a newer push, and then has to do it itself.
    is_draft = request.trigger == gate.AUTO and pull["draft"] and request.action != "opened"
    if not waiting and (is_draft or (is_reviewed(found, now, basis) and not (basis and _lacks_approval(api, repo, app, pull, found)))):
        return Plan(NOTHING_TO_DO, "the pull request is a draft again" if is_draft else "this code is already reviewed")
    command, options = (waiting.command, waiting.options) if waiting else (0, Options())
    # The App's own command is no wish of a person, and a draft is only reviewed on one, or when it is opened.
    why = "it is a draft" if waiting and pull["draft"] and request.action != "opened" else skip.reason(pull)
    return Plan(SKIPPED if why else RUN, why or ("queued by the App" if waiting else "automatic review"), now, command, options)


def _lacks_approval(api: Api, repo: str, app: str, pull: dict[str, Any], found: list[Note]) -> bool:
    """Whether the last review still counts, and only its approval is gone.

    That happens when a pull request goes to another branch and back. The run then has nothing to show
    Claude, and publish gives the approval again if the rules allow it.
    """
    current = ledger.read(found)
    if current is None or current.checked is None or current.result == verdict.CHANGES or pull["user"]["type"] == "Bot":
        return False
    return not approval.is_approved(api, repo, pull["number"], app, current.checked)


def _fork(api: Api, pull: dict[str, Any], waiting: records.Record | None, target: str) -> Plan:
    """Only the commit that was authorised, with the newest command for it."""
    if waiting is None:
        return Plan(NOTHING_TO_DO, "every command for this commit is served")
    if pull["head"]["sha"] != target:
        return Plan(MOVED, "the fork has a newer commit", None, waiting.command, waiting.options)
    return Plan(RUN, "/review", identity.of(api, pull), waiting.command, waiting.options, is_asked=not waiting.is_own)
