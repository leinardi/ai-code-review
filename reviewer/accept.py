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
"""Accepts what is open in the last review, for `/review accept`.

It runs as a publish job, one at a time per pull request, and needs no review. acceptance.py has the receipt.
"""

from __future__ import annotations

from reviewer import acceptance, approval, identity, ledger, notes, publish, reactions, render, settings, summary, verdict
from reviewer.github import HTTP_NOT_FOUND, GitHubError
from reviewer.ledger import Ledger
from reviewer.notes import Note
from reviewer.publish import Context


class Refused(Exception):
    """Nothing is accepted. The text is the answer, and empty when nobody waits for one."""


def accept(context: Context, *, is_repeated: bool) -> None:
    """Accepts what is open in the review that the owner has read, or says why not.

    The receipt comes first, and everything else follows from it. is_repeated: somebody has started this run
    again. It then only does what follows.
    """
    try:
        _accept(context, is_repeated=is_repeated)
    except identity.Gone as gone:
        print(f"Nothing is left to do. {gone}")


def _accept(context: Context, *, is_repeated: bool) -> None:
    found, _ = publish.recovered(context)
    if context.api.get(f"pulls/{context.pr}")["state"] != "open":
        return
    if not any(receipt.command == context.request.command for receipt in acceptance.read(found)):
        try:
            _write_receipt(context, found, is_repeated=is_repeated)
        except Refused as refusal:
            print(f"Nothing was accepted. {refusal}")
            if str(refusal):
                publish.post_comment(context, f"Nothing was accepted. {refusal}", {"kind": notes.USAGE})
            publish.set_check(context, is_unreviewed=False)
            return
        found = publish.load_notes(context)
    current = ledger.read(found)
    reaction = reactions.KEEP
    if current is not None:
        if summary.is_stale(found, current):
            publish.save_summary(context, found, current, summary.notice_of(found))
        publish.approve_again(context, current, found)
        if _is_valid(context, current):
            _take_request_back(context, current)
            reaction = verdict.REACTIONS[current.result]
    publish.set_check(context, is_unreviewed=False)
    reactions.finish(context.api, context.pr, context.app, reaction, has_worked=False)


def _write_receipt(context: Context, found: list[Note], *, is_repeated: bool) -> None:
    """Writes the receipt for everything that is open, unless something speaks against it."""
    if is_repeated:
        # Everybody with write access can start a run again, much later too. The owner has only said it once.
        raise Refused("This run was started again, and a command counts only in its first run. Comment again to accept what is open now.")
    api, request, current = context.api, context.request, _acceptable(context, found)
    owner = api.get(f"/repos/{context.repo}")["owner"]
    # As it is now: an event can wait, or be sent again, while the repository goes to somebody else.
    if owner["type"] != "User" or not request.account or owner["id"] != request.account:
        raise Refused("Only the owner of a personal repository can accept findings.")
    body = acceptance.body(acceptance.of(request.command, request.by, request.reason, current), publish.links_of(context))
    if not body:
        raise Refused("The findings are too many for one receipt. Fix some of them first.")
    try:
        is_marked = acceptance.is_marked(api, context.app, request.command)
    except GitHubError as error:
        if error.status == HTTP_NOT_FOUND:
            # Whoever deletes the command does not want it any more.
            raise Refused from None
        raise
    if is_marked:
        raise Refused("This comment was served before, and its receipt is gone. Comment again to accept what is open now.")
    acceptance.mark(api, request.command)
    api.post(f"issues/{context.pr}/comments", {"body": body})


def _acceptable(context: Context, found: list[Note]) -> Ledger:
    """The last round, when it is the one that the owner has read, it is still valid, and something is open."""
    current, wanted = ledger.read(found), context.request.digest
    if current is None:
        raise Refused("There is no finished review yet.")
    if current.is_blind:
        raise Refused(render.LOST)
    if current.is_incomplete:
        raise Refused("Findings are missing in the record. Comment `/review` to have everything looked at again.")
    if not wanted or not wanted == summary.digest(found) == acceptance.digest(current):
        raise Refused(_read_again(context, found, current))
    if not _is_valid(context, current):
        raise Refused("There is no finished review of this version with the settings as they are now.")
    if not current.open and not current.is_requested:
        raise Refused("Nothing is open that can be accepted.")
    return current


def _read_again(context: Context, found: list[Note], current: Ledger) -> str:
    """Why the owner has to look at the summary again. One that does not show the state of now is written anew."""
    if summary.digest(found) != acceptance.digest(current):
        publish.save_summary(context, found, current, summary.notice_of(found))
        found = publish.load_notes(context)
    if not summary.digest(found):
        return "The summary has no room for everything that is open. Fix some of the findings first."
    return "The summary has changed since you could read it, or in the same second. Look at it again, and repeat the command if it still holds."


def _is_valid(context: Context, current: Ledger) -> bool:
    """Whether the last round is about the pull request and the settings as they are now."""
    rules = context.look()
    if rules.approve == settings.BLOCKED:
        return False
    now = identity.of(context.api, context.api.get(f"pulls/{context.pr}"))
    return current.newest(rules.basis if rules.approve == settings.ON else None) == now


def _take_request_back(context: Context, current: Ledger) -> None:
    """Where the App may not approve, its request for changes would go on blocking."""
    if current.result == verdict.CHANGES or not current.acceptances:
        return
    if not approval.is_approved(context.api, context.repo, context.pr, context.app, current.reviewed):
        approval.dismiss_requests(context.api, context.pr, context.app, approval.ACCEPTED)
