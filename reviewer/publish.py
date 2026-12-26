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
"""Posts the result of a review job.

Runs one at a time per pull request, so no other publish job writes there in the meantime: that is
where a result that is already posted, and a pull request that has moved on, are recognised.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from reviewer import (
    acceptance,
    approval,
    bundle,
    checks,
    identity,
    ledger,
    notes,
    reactions,
    records,
    render,
    settings,
    summary,
    text,
    threads,
    verdict,
)
from reviewer import start as start_job
from reviewer.bundle import Meta
from reviewer.contract import Answer
from reviewer.github import HTTP_NOT_FOUND, HTTP_UNPROCESSABLE, Api, GitHubError
from reviewer.identity import Identity
from reviewer.ledger import Ledger, Notice, Report
from reviewer.notes import Note
from reviewer.settings import Settings
from reviewer.start import Plan, Request

OUTDATED = "outdated"
REUSED = "reused"
COMMENT = "COMMENT"
APPROVE = "APPROVE"
REQUEST_CHANGES = "REQUEST_CHANGES"
FAILED = "not-reviewed"
# Why a run has no review, by what it has found.
_NO_REVIEW = {
    bundle.TOO_LARGE: "the change is too large",
    bundle.NOTHING: "there is nothing to review",
    bundle.PAUSED: "the automatic reviews pause",
    bundle.UNCHANGED: "nothing is new since the last review",
}
_HIDE = "mutation($id: ID!) { minimizeComment(input: {subjectId: $id, classifier: OUTDATED}) { minimizedComment { isMinimized } } }"


class Stopped(Exception):
    """The sandbox test that ends a run between posting a review and closing its record."""


class Refused(Exception):
    """Nothing is accepted. The text is the answer, and empty when nobody waits for one."""


@dataclass(frozen=True)
class Job:
    """The review job as the publish job sees it. What it did not get to is None.

    limit_resets is when the Claude plan has usage again, if that is why it failed.
    """

    result: str
    plan: Plan | None
    meta: Meta | None
    answer: Answer | None
    run_url: str
    limit_resets: int | None = None


@dataclass(frozen=True)
class Result:
    """A finished review: what Claude found in which code, and the command it serves."""

    answer: Answer
    meta: Meta
    reviewed: Identity
    command: int


@dataclass(frozen=True)
class Outcome:
    """What one publish job came to. is_done is false when the review failed.

    The rest is for the reaction and the check. is_unreviewed: this version has no review. is_waiting: that is
    no failure. paused_after: this version waits because there were so many rounds. is_late: the pull request
    has a newer version, and only a run of that one may speak for it.
    """

    is_done: bool
    reaction: str
    is_unreviewed: bool = False
    is_waiting: bool = False
    paused_after: int = 0
    is_late: bool = False


@dataclass(frozen=True)
class Context:
    """One publish job. stop_after_post is for the sandbox only.

    policy is the settings as this job has found them. look reads them again: they decide right before and
    after something is approved. has_checks is false for an App that may not set any, which can be only
    while nobody can say what the settings are.
    """

    api: Api
    repo: str
    app: str
    request: Request
    policy: Settings
    look: checks.Look
    stop_after_post: bool = False
    has_checks: bool = True

    @property
    def basis(self) -> str | None:
        """That of the settings, or None when nothing can be approved."""
        return self.policy.basis if self.policy.approve == settings.ON else None

    @property
    def is_guarding(self) -> bool:
        """Whether outdated approvals are taken back. For that, nobody has to know the settings."""
        return self.policy.approve != settings.OFF

    @property
    def pr(self) -> int:
        return self.request.pr


def publish(context: Context, job: Job) -> bool:
    """Posts what there is to post. False when the review failed, so that the run fails too."""
    try:
        return _publish(context, job)
    except identity.Gone as gone:
        print(f"Nothing is left to do. {gone}")
        if job.result != "cancelled":
            reactions.finish(context.api, context.pr, context.app, reactions.KEEP)
        return job.result != "failure"


def _publish(context: Context, job: Job) -> bool:
    found, is_repaired = _recovered(context)
    if job.result == "cancelled":
        # GitHub gives no reason for a cancellation. A command stays open for the next run.
        current = ledger.read(found)
        if is_repaired or (current is not None and current.result == verdict.CHANGES):
            # The second case is also an acceptance that was taken back, and the check can still be green.
            _set_check(context, is_unreviewed=is_repaired, is_waiting=True)
        if is_repaired and (result := _last_result(context)):
            # The eyes can be those of the run that has cancelled this one.
            reactions.finish(context.api, context.pr, context.app, result, has_worked=False)
        return True
    done = _post(context, job, found)
    # Without a result of its own, this run shows the last one.
    shown = _last_result(context) if done.reaction in (reactions.KEEP, reactions.NOTHING) else ""
    reactions.finish(context.api, context.pr, context.app, shown or done.reaction)
    _set_check(context, is_unreviewed=done.is_unreviewed, is_waiting=done.is_waiting, paused_after=done.paused_after, is_late=done.is_late)
    return done.is_done


def _last_result(context: Context) -> str:
    """The reaction to the last round, or nothing when that is not about the pull request as it is now.

    The notes are read again: this run can have written the summary only now. It is about a reaction, so a call
    that fails changes nothing else.
    """
    try:
        pull, current = context.api.get(f"pulls/{context.pr}"), ledger.read(_notes(context))
        if pull["state"] != "open" or current is None or current.newest(context.basis) != identity.of(context.api, pull):
            return ""
    except identity.Gone:
        return ""
    except GitHubError as error:
        print(f"::warning::The last result is not known: {error}")
        return ""
    return verdict.REACTIONS[current.result]


def _set_check(context: Context, *, is_unreviewed: bool, is_waiting: bool = False, paused_after: int = 0, is_late: bool = False) -> bool:
    """Whether the check says all there is to say. is_unreviewed: without a round to go by, it is red.
    is_waiting: no review has failed, so it is red only for a reason to skip, which can be gone by now, or
    with paused_after, the number of rounds. is_late: this run is about an older version, so it only starts a check that is not there.
    """
    if not (context.is_guarding and context.has_checks):
        return True
    is_settled = checks.settle(context.api, context.repo, context.app, context.pr, context.look)
    if is_late and not is_settled:
        checks.start(context.api, context.app, context.pr)
    elif is_unreviewed and not is_settled:
        reason = context.policy.skip.reason(context.api.get(f"pulls/{context.pr}")) if is_waiting else ""
        why = checks.WAITING if is_waiting else None
        if reason:
            why = (checks.RED, "Skipped", f"No review, because {reason}. Comment `/review` to get one.")
        elif paused_after:
            why = (checks.RED, "Paused", render.paused(paused_after))
        checks.unreviewed(context.api, context.app, context.pr, why)
    return is_settled


def reconcile(context: Context, *, may_review: bool) -> None:
    """Looks at the check again, now that no other pull request shares it.

    may_review: whoever caused this may also start a review. Nobody else can spend usage this way.
    """
    try:
        _reconcile(context, may_review=may_review)
    except identity.Gone as gone:
        print(f"Nothing is left to do. {gone}")


def _reconcile(context: Context, *, may_review: bool) -> None:
    found, _ = _recovered(context)
    pull = context.api.get(f"pulls/{context.pr}")
    is_skipped = bool(context.policy.skip.reason(pull))
    is_paused = ledger.is_paused(found, context.policy.pause_after)
    paused_after = context.policy.pause_after if is_paused else 0
    if _set_check(context, is_unreviewed=True, is_waiting=True, paused_after=paused_after) or records.pending(found):
        return
    if pull["draft"] or is_skipped or is_paused:
        return
    why = "Another pull request had the same code, or the settings could not be used. This one has no valid review of its own"
    if may_review and not identity.is_fork(pull):
        hidden = notes.hide({"kind": notes.QUEUED})
        context.api.post(f"issues/{context.pr}/comments", {"body": f"/review\n\n{why}, so it is reviewed again.\n\n{hidden}"})
    else:
        context.api.post(f"issues/{context.pr}/comments", {"body": f"{why}. Comment `/review` to get one."})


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
    found, _ = _recovered(context)
    if context.api.get(f"pulls/{context.pr}")["state"] != "open":
        return
    if not any(receipt.command == context.request.command for receipt in acceptance.read(found)):
        try:
            _write_receipt(context, found, is_repeated=is_repeated)
        except Refused as refusal:
            print(f"Nothing was accepted. {refusal}")
            if str(refusal):
                _comment(context, f"Nothing was accepted. {refusal}", {"kind": notes.USAGE})
            _set_check(context, is_unreviewed=False)
            return
        found = _notes(context)
    current = ledger.read(found)
    reaction = reactions.KEEP
    if current is not None:
        if summary.is_stale(found, current):
            _save(context, found, current, summary.notice_of(found))
        _approve_again(context, current, found)
        if _is_valid(context, current):
            _take_request_back(context, current)
            reaction = verdict.REACTIONS[current.result]
    _set_check(context, is_unreviewed=False)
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
    body = acceptance.body(acceptance.of(request.command, request.by, request.reason, current), _links(context))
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
        _save(context, found, current, summary.notice_of(found))
        found = _notes(context)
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


def _is_late(context: Context, plan: Plan | None) -> bool:
    """Whether the pull request has another version than the one that this run is about. A plan without a
    version is no late one: nobody knows that then.
    """
    pull = context.api.get(f"pulls/{context.pr}")
    if plan is None:
        return bool(context.request.target) and pull["head"]["sha"] != context.request.target
    return plan.identity is not None and identity.of(context.api, pull) != plan.identity


def _without_round(job: Job) -> tuple[bool, str] | None:
    """Whether a run that has no review to publish did its work, and why it has none. None when it has one."""
    plan, meta = job.plan, job.meta
    if job.result == "success" and plan is not None:
        if plan.status != start_job.RUN:
            return True, plan.reason
        if meta is not None and meta.status in _NO_REVIEW:
            return True, _NO_REVIEW[meta.status]
        if meta is not None and (meta.is_exempt or job.answer is not None):
            return None
    return False, "the review failed" if job.limit_resets is None else "the Claude plan has no usage left"


def _post(context: Context, job: Job, found: list[Note]) -> Outcome:
    """Writes what this run has to say."""
    plan = job.plan
    is_late = _is_late(context, plan)
    if is_late and (missing := _without_round(job)):
        # The summary and the ledger are about a newer version by now, or will be soon.
        is_done, why = missing
        command = plan.command if plan else context.request.command
        answer = f"Not reviewed: {why} ([log]({job.run_url})). The pull request has a newer version.{_ask_again(context, command, found)}"
        _close(context, found, command, job.run_url, answer)
        return Outcome(is_done, reactions.KEEP, is_late=True)
    done = None
    if job.result == "success" and plan is not None:
        done = _planned(context, job, plan, found) if plan.status == start_job.RUN else _not_planned(context, job, plan, found)
    if done is None:
        _failed(context, job, found)
        return Outcome(False, reactions.NOTHING, is_unreviewed=True)
    return replace(done, is_late=is_late or done.is_late)


def _not_planned(context: Context, job: Job, plan: Plan, found: list[Note]) -> Outcome:
    """The end of a run in which there was no review to do."""
    if plan.status == start_job.SKIPPED:
        _drop(context, found, plan.command, plan.reason)
        is_open = context.api.get(f"pulls/{context.pr}")["state"] == "open"
        # An older reaction is about another version. A closed pull request keeps whatever it shows.
        return Outcome(True, reactions.NOTHING if is_open else reactions.KEEP, is_unreviewed=True, is_waiting=True)
    if plan.status == start_job.MOVED:
        _moved(context, plan.command, found, job.run_url)
        return Outcome(True, reactions.KEEP, is_late=True)
    return Outcome(True, _without_notice(context, found))


def _planned(context: Context, job: Job, plan: Plan, found: list[Note]) -> Outcome | None:
    """The end of a run that was to review something. None when it left nothing."""
    meta, answer = job.meta, job.answer
    if meta is None or plan.identity is None:
        return None
    if meta.status == bundle.PAUSED and _is_reviewed(context, plan.identity, found):
        # Another run has finished while this one was waiting.
        _drop(context, found, plan.command, "this version is reviewed")
        return Outcome(True, reactions.KEEP, is_unreviewed=True, is_waiting=True)
    if meta.status == bundle.UNCHANGED:
        return Outcome(True, _unchanged(context, meta, plan.identity, found))
    if meta.status not in (bundle.REVIEW, bundle.EXEMPT):
        _not_reviewable(context, plan, meta, found)
        if meta.status == bundle.PAUSED:
            return Outcome(True, reactions.NOTHING, is_unreviewed=True, is_waiting=True, paused_after=meta.limit)
        return Outcome(True, reactions.NOTHING, is_unreviewed=True)
    answer = render.EXEMPT if meta.is_exempt else answer
    return Outcome(True, _reviewed(context, Result(answer, meta, plan.identity, plan.command), found)) if answer else None


def _is_reviewed(context: Context, version: Identity, found: list[Note]) -> bool:
    current = ledger.read(found)
    return current is not None and current.newest(context.basis) == version


def _notes(context: Context) -> list[Note]:
    return notes.load(context.api, context.repo, context.pr, context.app)


def _recovered(context: Context) -> tuple[list[Note], bool]:
    """The notes, after finishing what a run left behind that ended too early, and whether that was a round.

    A posted review proves that the round took place, and not that its approval still holds.
    """
    pull = context.api.get(f"pulls/{context.pr}")
    if pull["state"] != "open":
        return _notes(context), False
    if context.is_guarding:
        approval.dismiss_outdated(context.api, context.repo, context.pr, context.app, identity.of(context.api, pull))
    found = _notes(context)
    if ledger.is_blind(found):
        approval.dismiss_approvals(context.api, context.pr, context.app)
    current = ledger.read(found)
    is_pending = current is not None and current.is_pending
    if current and current.result == verdict.CHANGES:
        # Can differ from what was posted, when the findings are lost, or the receipt that has accepted them.
        reason = approval.MAY_BE_LOST if current.is_blind else approval.ASKS
        approval.dismiss_approvals(context.api, context.pr, context.app, reason)
    if current and (is_pending or summary.is_stale(found, current)):
        _save(context, found, current, None if is_pending else summary.notice_of(found))
        found = _notes(context)
    if current:
        _confirm(context, found, current)
    done = records.served(found)
    left = [record.command for record in records.of(found) if record.is_open and record.command in done]
    for command in left:
        _close(context, _notes(context), command, done[command].url)
    return _notes(context) if left else found, is_pending


def _links(context: Context) -> dict[str, str]:
    """The conversations by finding."""
    return {thread.finding: thread.url for thread in _threads(context)}


def _save(context: Context, found: list[Note], current: Ledger, notice: Notice | None = None) -> str:
    """Writes the summary of a finished round, and returns its address."""
    links = _links(context)
    body = summary.page(summary.kept(current, links, summary.LARGEST_RECORD), links, notice)
    return str(summary.put(context.api, context.pr, summary.place(context.api, context.app, context.pr, found), body)["html_url"])


def _notify(context: Context, found: list[Note], notice: Notice, command: int) -> str:
    """Says in the summary why the newest version has no review, and returns its address."""
    current = ledger.read(found)
    body = summary.with_notice(current, _links(context) if current else {}, notice, command)
    return str(summary.put(context.api, context.pr, summary.place(context.api, context.app, context.pr, found), body)["html_url"])


def _finish(context: Context, found: list[Note], command: int, url: str) -> None:
    if context.stop_after_post:
        raise Stopped
    _close(context, found, command, url)


def _close(context: Context, found: list[Note], command: int, url: str, answer: str = "") -> None:
    """Closes the served record, and the ones that its result has replaced: older ones, and the App's own.
    That one never replaces what a person has asked for. answer is for a command without a result.

    A person's own answer stays visible when nothing else speaks for the newest version. No review of that may
    follow: a push to a draft or a fork starts none.
    """
    still_open = [record for record in records.of(found) if record.is_open]
    own = next((record for record in still_open if record.command == command), None)
    if own is None:
        return
    for record in still_open:
        if record.command == command:
            records.close(context.api, record, answer or f"Done: {url}")
        elif record.target == own.target and (record.is_own or (record.command < command and not own.is_own)):
            records.close(context.api, record, f"Replaced by a newer `/review`: {url}")
        else:
            continue
        if record.command != command or not answer or record.is_own or _is_answered(context, command, found):
            _fold(context, record.note.node)


def _is_answered(context: Context, command: int, found: list[Note]) -> bool:
    """Whether the summary or a newer command, which gets its own answer, speaks for the newest version."""
    return any(record.command > command for record in records.pending(found)) or _is_known(context, found)


def _drop(context: Context, found: list[Note], command: int, why: str) -> None:
    """Closes the App's own commands, when it does not serve the one it has."""
    for record in records.of(found):
        if record.is_open and command and record.is_own:
            records.close(context.api, record, f"Not reviewed: {why}.")
            _fold(context, record.note.node)


def _fold(context: Context, node: str) -> None:
    try:
        context.api.graphql(_HIDE, {"id": node})
    except GitHubError as error:
        # Only tidying up: everything that counts is written.
        print(f"::warning::An older comment is not hidden: {error}")


def _comment(context: Context, text: str, data: dict[str, Any]) -> str:
    answer = context.api.post(f"issues/{context.pr}/comments", {"body": f"{text}\n\n{notes.hide(data)}"})
    return str(answer["html_url"])


def _data(outcome: str, command: int, reviewed: Identity | None = None) -> dict[str, Any]:
    return {"kind": notes.RESULT, "outcome": outcome, "command": command or None, **(reviewed.as_dict() if reviewed else {})}


def _failed(context: Context, job: Job, found: list[Note]) -> None:
    command = job.plan.command if job.plan else context.request.command
    reviewed = job.plan.identity if job.plan else None
    if command in records.served(found):
        return
    if reviewed is None and _is_said_by_the_log(context, found):
        _without_notice(context, found)
        return
    # A run that a comment started belongs to the default branch, so only a repeated one takes the red
    # job of an automatic run off the pull request.
    again = "Comment `/review`" if context.request.command else "Choose **Re-run failed jobs** in the log, or comment `/review`,"
    reason = f"The review failed ([log]({job.run_url})). {again} to try again."
    if job.limit_resets is not None:
        until = f" until {datetime.fromtimestamp(job.limit_resets, UTC):%d %B, %H:%M} UTC" if job.limit_resets else ""
        reason = f"The Claude plan has no usage left{until} ([log]({job.run_url})). {again} after that."
    title = f"Not reviewed: {reviewed.head[:7]}" if reviewed else "Not reviewed"
    _finish(context, found, command, _notify(context, found, Notice(title, reason, FAILED, reviewed), command))


def _is_said_by_the_log(context: Context, found: list[Note]) -> bool:
    """Whether an automatic run that ended before anybody knew what it was about needs no notice: the pull
    request has a review as it is now, and the red job is there to see. A command still gets its answer.
    """
    if context.request.command:
        return False
    return _is_reviewed(context, identity.of(context.api, context.api.get(f"pulls/{context.pr}")), found)


def _ask_again(context: Context, command: int, found: list[Note]) -> str:
    """A fork's newer commit needs its own command, unless one is already waiting."""
    if not context.request.target or any(record.command > command for record in records.pending(found)):
        return ""
    return " Comment `/review` to have the newest commit reviewed."


def _moved(context: Context, command: int, found: list[Note], log: str) -> None:
    """Answers a command for a commit of a fork that is not the newest one any more."""
    if command in records.served(found):
        return
    text = f"The pull request got a newer commit.{_ask_again(context, command, found)}"
    if _is_known(context, found):
        _close(context, found, command, log, text)
    else:
        _finish(context, found, command, _notify(context, found, Notice("Not reviewed", text, FAILED), command))


def _is_known(context: Context, found: list[Note]) -> bool:
    """Whether the summary already says something about the pull request as it is now: its review, or a notice
    about it. One without a version can be that too.
    """
    now = identity.of(context.api, context.api.get(f"pulls/{context.pr}"))
    return _is_reviewed(context, now, found) or any(
        note.data.get("notice") in (True, now.as_dict(), now.head) for note in found if note.kind == notes.LEDGER
    )


def _not_reviewable(context: Context, plan: Plan, meta: Meta, found: list[Note]) -> None:
    if plan.command in records.served(found):
        return
    notice = render.notice(meta, plan.identity, is_command=bool(plan.command))
    _finish(context, found, plan.command, _notify(context, found, notice, plan.command))


def _unchanged(context: Context, meta: Meta, reviewed: Identity, found: list[Note]) -> str:
    """Notes that this version needs no review of its own, and shows the last result again."""
    current = ledger.read(found)
    last = current.last(reviewed, context.basis) if current else None
    is_old = _has_old_notice(context, found, reviewed)
    if current is None or last is None or last.head != meta.since:
        # Another round came in between, and this comparison is not about its code.
        return reactions.KEEP
    if current.reviewed != reviewed or last != reviewed or is_old:
        # Nothing at all is new when the target branch is the same too.
        is_same = meta.is_basis and current.checked is not None and replace(current.checked, head=reviewed.head) == reviewed
        is_same = is_same and meta.basis == current.basis

        current = replace(current, reviewed=reviewed, checked=reviewed if is_same else current.checked)
        _save(context, found, current)
    _approve_again(context, current, found)
    return verdict.REACTIONS.get(current.result, reactions.KEEP)


def _without_notice(context: Context, found: list[Note]) -> str:
    """After a push back to the version that was reviewed last, a notice about the one in between is not true
    any more. Such a run has nothing else to do.
    """
    current = ledger.read(found)
    if current is None or not _has_old_notice(context, found, current.reviewed):
        return reactions.KEEP
    pull = context.api.get(f"pulls/{context.pr}")
    if pull["state"] != "open" or identity.of(context.api, pull) != current.reviewed:
        return reactions.KEEP
    _save(context, found, current)
    return verdict.REACTIONS.get(current.result, reactions.KEEP)


def _has_old_notice(context: Context, found: list[Note], now: Identity) -> bool:
    """Whether the summary has a notice about another version. One about this version stays: a review that
    somebody asked for has failed, for example. The same commit against another branch is another version. A
    notice of v0.8.0 names only the commit. One that names nothing goes with the next automatic run: a repeated
    run of a command would take its own answer away.
    """
    versions = [note.data.get("notice") for note in found if note.kind == notes.LEDGER]
    if True in versions and not context.request.command:
        return True
    return any(version not in (now.as_dict(), now.head) for version in versions if isinstance(version, (dict, str)))


def _approve_again(context: Context, current: Ledger, found: list[Note]) -> None:
    """Gives the approval to a commit in which only the message or the like is new, or whose approval is gone."""
    if context.basis is None or current.valid(context.basis) != current.reviewed:
        return
    now, pull = current.reviewed, context.api.get(f"pulls/{context.pr}")
    if current.result not in (verdict.CLEAN, verdict.NITS) or identity.of(context.api, pull) != now:
        return
    if approval.is_approved(context.api, context.repo, context.pr, context.app, now) or _remark(context, pull, current.basis):
        return
    place = summary.place(context.api, context.app, context.pr, found)
    visible = render.EXEMPT_AGAIN if current.report.is_exempt else render.LGTM_AGAIN
    visible = render.accepted_text(current) if current.acceptances else visible
    body = f"{visible}\n\n{notes.hide(_data(REUSED, 0, now) | {'summary': place})}"
    posted = context.api.post(f"pulls/{context.pr}/reviews", {"commit_id": now.head, "event": APPROVE, "body": body, "comments": []})
    _withdraw_if_changed(context, posted["id"], now, current.basis)
    _hide(context, current)


def _remark(context: Context, pull: dict[str, Any], basis: str, *, is_sound: bool = True) -> str:
    """Why a review of this pull request cannot approve it, or nothing. basis is that of the review, and
    is_sound is false when its settings had mistakes.
    """
    now = context.look() if context.is_guarding else context.policy
    if settings.OFF in (context.policy.approve, now.approve):
        return render.OFF
    if settings.BLOCKED in (context.policy.approve, now.approve):
        return render.BLOCKED
    if now.basis != basis or not is_sound:
        return render.OTHER_SETTINGS
    number = checks.app_id(context.api, context.app, (pull["head"]["sha"], pull["base"]["ref"]))
    return approval.reason_against(context.api, number, pull)


def _withdraw_if_changed(context: Context, review: int, reviewed: Identity, basis: str) -> None:
    """The pull request and the settings can change between the last look and the approval."""
    now = context.look()
    if identity.of(context.api, context.api.get(f"pulls/{context.pr}")) != reviewed:
        approval.dismiss(context.api, context.pr, context.app, review, "The pull request changed while it was being approved.")
    elif now.approve != settings.ON or now.basis != basis:
        approval.dismiss(context.api, context.pr, context.app, review, approval.OTHER_SETTINGS)


def _is_posted(result: Result, found: list[Note]) -> bool:
    """Whether an earlier run has already posted this review. What it had for settings decides, not what they
    are now. A review that saw everything is not replaced by one that did not.
    """
    if result.command:
        return result.command in records.served(found)
    current, meta = ledger.read(found), result.meta
    if (note := start_job.unrecorded(found, result.reviewed)) is not None:
        # Two reviews of the same code can overlap. A request for changes has no ID, so only its round says
        # that the owner has accepted this one and not the other.
        return not (verdict.asks(result.answer) and any(receipt.round == note.data["round"] for receipt in acceptance.read(found)))
    if current is None or current.reviewed != result.reviewed or current.basis != meta.basis or _objects_otherwise(result.answer, current):
        return False
    return current.checked == result.reviewed or not meta.is_basis


def _objects_otherwise(answer: Answer, current: Ledger) -> bool:
    """Whether a second review of the same code blocks for something that the first one, which the owner has
    accepted, did not have. Without an acceptance, the first one still blocks, and one round is enough.
    """
    if not any(receipt.round == current.round for receipt in current.receipts):
        return False
    known = {(entry.path, entry.title) for entry in current.entries}
    if any(finding.is_blocking and (finding.path, finding.title) not in known for finding in answer.findings):
        return True
    return verdict.asks(answer) and answer.summary != current.report.summary


def _reviewed(context: Context, result: Result, found: list[Note]) -> str:
    """Writes the summary, posts a review if there is something to tell, and returns the reaction to it."""
    reviewed, command, current = result.reviewed, result.command, ledger.read(found)
    if _is_posted(result, found):
        _repair(context, result, found)
        if current:
            # A run that is repeated because the settings could not be read had no approval to give.
            _approve_again(context, current, found)
        return reactions.KEEP
    pull = context.api.get(f"pulls/{context.pr}")
    remark = _remark(context, pull, result.meta.basis, is_sound=not result.meta.problems)
    now, answer = _round(result, current, remark, number=ledger.last_round(found) + 1, found=found)
    if identity.of(context.api, pull) != reviewed:
        return _outdated(context, result, now, found)
    known = summary.kept(now)
    event = COMMENT if remark else APPROVE
    # GitHub refuses a request for changes from the author.
    is_own = pull["user"]["login"] == f"{context.app}[bot]"
    if known.result == verdict.CHANGES and not is_own and not render.is_undecided(remark):
        # Also where nothing may be approved: this can only stop a merge.
        event = REQUEST_CHANGES
    if remark and (known.is_blind or event == REQUEST_CHANGES):
        reason = approval.MAY_BE_LOST if known.is_blind else approval.REPLACED
        approval.dismiss_approvals(context.api, context.pr, context.app, reason)
    elif remark:
        # A comment replaces no verdict, so an older one would go on counting.
        approval.dismiss_all(context.api, context.pr, context.app)
    if _is_worth_a_review(context, event, known, found, has_comments=bool(render.comments(answer, result.meta))):
        body, is_whole = summary.started(now, current, _links(context))
        place = summary.put(context.api, context.pr, summary.place(context.api, context.app, context.pr, found), body)
        known = replace(known, is_pending=not is_whole)
        posted = _review(context, replace(result, answer=answer), known, event, place)
        if posted is None:
            return _outdated(context, result, now, _notes(context))
        if context.stop_after_post:
            raise Stopped
        if event == APPROVE:
            _withdraw_if_changed(context, posted["id"], reviewed, result.meta.basis)
        found = _notes(context)
    # Which findings have a conversation is only known now, and the others need their text most.
    known = summary.kept(now, _links(context))
    url = _save(context, found, known)
    _confirm(context, found, known)
    _finish(context, found, command, url)
    _hide(context, known)
    return verdict.REACTIONS[known.result]


def _repair(context: Context, result: Result, found: list[Note]) -> None:
    """Writes the summary again when it is gone and this run still has the answer for the posted review."""
    note = start_job.unrecorded(found, result.reviewed)
    if note is None or note.data.get("command") != (result.command or None):
        return
    pull = context.api.get(f"pulls/{context.pr}")
    remark = _remark(context, pull, result.meta.basis, is_sound=not result.meta.problems)
    now, _ = _round(result, ledger.read(found), remark, number=note.data["round"], found=found)
    # A notice about a newer version is still true, and one about this version is not.
    notice = summary.notice_of(found) if identity.of(context.api, pull) != result.reviewed else None
    is_own = notice is not None and notice.version == result.reviewed
    _save(context, found, summary.kept(now, _links(context)), None if is_own else notice)


def _round(result: Result, current: Ledger | None, remark: str, *, number: int, found: list[Note]) -> tuple[Ledger, Answer]:
    """The state after this review, and the answer with its new IDs."""
    answer, meta = ledger.numbered(result.answer, number), result.meta
    shown = render.shown(answer)
    report = Report.of(answer, meta, remark=remark, more_nits=len(answer.findings) - len(shown))
    is_refused = bool(meta.wrong_pins or meta.wrong_settings)
    # In an exempt change, nobody has looked at anything.
    is_full = not meta.since and not meta.is_exempt
    is_blind, receipts = ledger.is_blind(found), acceptance.read(found)
    done = ledger.Round(number, result.reviewed, is_full, meta.is_basis, is_refused, is_blind, result.command, report, meta.basis, receipts)
    return ledger.after(current, done, answer, shown), answer


def _confirm(context: Context, found: list[Note], known: Ledger) -> None:
    """Takes the provisional mark from the reviews whose rounds are in the summary now. When their findings
    were lost before that, the mark for this takes its place.
    """
    for note in found:
        if not note.data.get(ledger.PROVISIONAL) or note.data["round"] > known.round:
            continue
        data = {name: value for name, value in note.data.items() if name != ledger.PROVISIONAL} | ({"blind": True} if known.is_blind else {})
        path = f"pulls/{context.pr}/reviews/{note.id}"
        visible = context.api.get(path)["body"].partition("<!--")[0]
        context.api.put(path, {"body": f"{visible}{notes.hide(data)}"})


def _is_worth_a_review(context: Context, event: str, known: Ledger, found: list[Note], *, has_comments: bool) -> bool:
    """Whether a review tells something that the summary alone does not, or is its lasting record."""
    is_new_loss = known.is_blind and not any(note.data.get("blind") for note in found if note.kind == notes.RESULT)
    if has_comments or event == APPROVE or known.is_short or is_new_loss:
        return True
    return event == REQUEST_CHANGES and not approval.is_requesting(context.api, context.pr, context.app)


def _outdated(context: Context, result: Result, now: Ledger, found: list[Note]) -> str:
    """A review of a version that was replaced meanwhile. It is no round, so it gets a comment of its own."""
    reviewed = result.reviewed
    again = _ask_again(context, result.command, found)
    why = f"This is about commit {reviewed.head[:7]} against {text.code(reviewed.base)}. The pull request has changed since.{again}"
    body = summary.outdated(now, _links(context), Notice("Outdated review", why))
    before = ledger.read(found)
    if before and before.is_pending:
        _save(context, found, before)
    elif before is None and any(note.kind == notes.LEDGER for note in found) and summary.notice_of(found) is None:
        # Only the start of this review is there, and no notice of a newer run.
        _notify(context, found, Notice("Not reviewed", f"The pull request has changed during the review.{again}", OUTDATED), 0)
    url = _comment(context, body, _data(OUTDATED, result.command, reviewed))
    _finish(context, found, result.command, url)
    return reactions.KEEP


def _hide(context: Context, now: Ledger) -> None:
    """Folds older results away, so that the newest review stands out. An older one stays while one of its
    conversations is not resolved, because GitHub folds that away with it. Those of findings that the
    ledger has as closed, or that are accepted, do not count: they are resolved only after this.
    """
    closed = {entry.id for entry in now.entries if not entry.is_open}
    try:
        found = _notes(context)
        waiting = [thread.finding for thread in _threads(context) if not thread.is_resolved and thread.finding not in closed]
    except GitHubError as error:
        print(f"::warning::Older reviews are not hidden: {error}")
        return
    # Only reviews name their summary, and those of v0.7.0 and the comments do not.
    newest = max((note.id for note in found if note.kind == notes.RESULT and "summary" in note.data), default=0)
    for note in found:
        is_waiting = any(finding.startswith(f"r{note.data.get('round')}.") for finding in waiting)
        if note.kind == notes.RESULT and not note.is_hidden and not is_waiting and note.id != newest:
            _fold(context, note.node)


def _threads(context: Context) -> list[threads.Thread]:
    return threads.of(context.api, context.repo, context.pr, context.app)


def finished_threads(context: Context) -> list[str]:
    """The open conversations about findings that are fixed, withdrawn or accepted, for resolve.yaml."""
    try:
        current = ledger.read(_notes(context))
        closed = {entry.id for entry in current.entries if not entry.is_open} if current else set()
        return [thread.id for thread in _threads(context) if thread.finding in closed and not thread.is_resolved] if closed else []
    except GitHubError as error:
        print(f"::warning::The finished conversations are not known: {error}")
        return []


def _review(context: Context, result: Result, known: Ledger, event: str, place: dict[str, Any]) -> dict[str, Any] | None:
    """Posts a review on the commit that was reviewed. None if GitHub no longer takes that commit.

    GitHub refuses the whole review for one comment on a line it does not know. The second try has none,
    and the summary then shows those findings in full.
    """
    data = _data(start_job.REVIEWED, result.command, result.reviewed) | {"round": known.round, "summary": place["id"], "result": known.result}
    # What must not get lost with the summary.
    marks = (("short", known.is_short), ("blind", known.is_blind), (ledger.PROVISIONAL, known.is_pending))
    data |= {name: True for name, is_set in marks if is_set}
    comments = render.comments(result.answer, result.meta)
    for inline in (comments, []) if comments else ([],):
        url = place["html_url"]
        visible = render.review_text(url, len(inline))
        if event == APPROVE and known.acceptances:
            visible = render.accepted_text(known, url)
        elif event == APPROVE:
            visible = render.approval_text(url, known.result, is_exempt=result.meta.is_exempt, is_partial=bool(result.meta.unseen))
        # Without commit_id GitHub attaches a review to the newest commit.
        review = {"commit_id": result.reviewed.head, "event": event, "body": f"{visible}\n\n{notes.hide(data)}", "comments": inline}
        try:
            posted: dict[str, Any] = context.api.post(f"pulls/{context.pr}/reviews", review)
        except GitHubError as error:
            if error.status != HTTP_UNPROCESSABLE:
                raise
            print(f"::warning::GitHub refused the review {'with' if inline else 'without'} inline comments: {error}")
        else:
            return posted
    return None
