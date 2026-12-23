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

from reviewer import approval, bundle, checks, identity, ledger, notes, reactions, records, render, threads, verdict
from reviewer import start as start_job
from reviewer.bundle import Meta
from reviewer.contract import Answer
from reviewer.github import HTTP_UNPROCESSABLE, Api, GitHubError
from reviewer.identity import Identity
from reviewer.ledger import Entry
from reviewer.notes import Note
from reviewer.start import Plan, Request

OUTDATED = "outdated"
REUSED = "reused"
COMMENT = "COMMENT"
APPROVE = "APPROVE"
REQUEST_CHANGES = "REQUEST_CHANGES"
FAILED = "not-reviewed"
_HIDE = "mutation($id: ID!) { minimizeComment(input: {subjectId: $id, classifier: OUTDATED}) { minimizedComment { isMinimized } } }"


class Stopped(Exception):
    """The sandbox test that ends a run between posting a review and closing its record."""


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
    """A finished review: what Claude found in which code, and what became of the earlier findings.

    round is 0 while it does not count as one, because the pull request has moved on. remark says why
    the review is no formal verdict, and is empty when it is one.
    """

    answer: Answer
    meta: Meta
    reviewed: Identity
    command: int
    round: int = 0
    earlier: tuple[Entry, ...] = ()
    remark: str = ""

    def body(self, *, inline: bool) -> str:
        return render.body(self.answer, self.meta, self.reviewed, inline=inline, earlier=self.earlier, remark=self.remark)


@dataclass(frozen=True)
class Context:
    """One publish job. stop_after_post is for the sandbox only. approve: formal verdicts are on."""

    api: Api
    repo: str
    app: str
    request: Request
    stop_after_post: bool = False
    approve: bool = False

    @property
    def pr(self) -> int:
        return self.request.pr


def publish(context: Context, job: Job) -> bool:
    """Posts what there is to post. False when the review failed, so that the run fails too."""
    if job.result == "cancelled":
        # GitHub gives no reason for a cancellation. A command stays open for the next run.
        return True
    found = _tidied(context)
    is_done, reaction = _post(context, job, found)
    reactions.finish(context.api, context.pr, context.app, reaction)
    if context.approve and not _settle(context) and reaction == reactions.NOTHING:
        checks.unreviewed(context.api, context.app, context.pr)
    return is_done


def _settle(context: Context) -> bool:
    return checks.settle(context.api, context.repo, context.app, context.pr)


def reconcile(context: Context, *, may_review: bool) -> None:
    """Looks at the check again, now that no other pull request shares it.

    may_review: whoever caused this may also start a review. Nobody else can spend usage this way.
    """
    if _settle(context):
        return
    checks.unreviewed(context.api, context.app, context.pr)
    if records.pending(_notes(context)):
        return
    pull = context.api.get(f"pulls/{context.pr}")
    if pull["draft"]:
        return
    why = "Another pull request had the same code and is gone. This one has no valid review of its own"
    if may_review and not identity.is_fork(pull):
        hidden = notes.hide({"kind": notes.QUEUED})
        context.api.post(f"issues/{context.pr}/comments", {"body": f"/review\n\n{why}, so it is reviewed again.\n\n{hidden}"})
    else:
        context.api.post(f"issues/{context.pr}/comments", {"body": f"{why}. Comment `/review` to get one."})


def _post(context: Context, job: Job, found: list[Note]) -> tuple[bool, str]:
    """Whether the review job did its work, and the reaction to its result."""
    plan, meta = job.plan, job.meta
    if job.result == "success" and plan is not None:
        if plan.status == start_job.MOVED:
            _moved(context, plan.command, found)
        if plan.status != start_job.RUN:
            return True, reactions.KEEP
        if meta is not None and plan.identity is not None:
            if meta.status == bundle.UNCHANGED:
                return True, _unchanged(context, meta, plan.identity, found)
            if meta.status != bundle.REVIEW:
                _not_reviewable(context, plan, meta, found)
                return True, reactions.NOTHING
            if job.answer is not None:
                return True, _reviewed(context, Result(job.answer, meta, plan.identity, plan.command), found)
    _failed(context, job, found)
    return False, reactions.NOTHING


def _notes(context: Context) -> list[Note]:
    return notes.load(context.api, context.repo, context.pr, context.app)


def _tidied(context: Context) -> list[Note]:
    """The notes, after closing what a run left open that ended between posting and closing."""
    found = _notes(context)
    done = records.served(found)
    left = [record.command for record in records.of(found) if record.is_open and record.command in done]
    for command in left:
        _close(context, _notes(context), command, done[command].url)
    return _notes(context) if left else found


def _finish(context: Context, found: list[Note], command: int, url: str) -> None:
    if context.stop_after_post:
        raise Stopped
    _close(context, found, command, url)


def _close(context: Context, found: list[Note], command: int, url: str) -> None:
    """Closes the served record, and the older ones that its result has replaced."""
    still_open = [record for record in records.of(found) if record.is_open]
    own = next((record for record in still_open if record.command == command), None)
    if own is None:
        return
    for record in still_open:
        if record.command == command:
            records.close(context.api, record, f"Done: {url}")
        elif record.command < command and record.target == own.target:
            records.close(context.api, record, f"Replaced by a newer `/review`: {url}")


def _comment(context: Context, text: str, data: dict[str, Any]) -> str:
    answer = context.api.post(f"issues/{context.pr}/comments", {"body": f"{text}\n\n{notes.hide(data)}"})
    return str(answer["html_url"])


def _data(outcome: str, command: int, reviewed: Identity | None = None) -> dict[str, Any]:
    return {"kind": notes.RESULT, "outcome": outcome, "command": command or None, **(reviewed.as_dict() if reviewed else {})}


def _failed(context: Context, job: Job, found: list[Note]) -> None:
    command = job.plan.command if job.plan else context.request.command
    if command in records.served(found):
        return
    reason = f"the review failed ([log]({job.run_url})). Comment `/review` to try again."
    if job.limit_resets is not None:
        until = f" until {datetime.fromtimestamp(job.limit_resets, UTC):%d %B, %H:%M} UTC" if job.limit_resets else ""
        reason = f"the Claude plan has no usage left{until}. Comment `/review` after that."
    text = f"**Not reviewed**: {reason}"
    url = _comment(context, text, _data(FAILED, command, job.plan.identity if job.plan else None))
    _finish(context, found, command, url)


def _ask_again(context: Context, command: int, found: list[Note]) -> str:
    """A fork's newer commit needs its own command, unless one is already waiting."""
    if not context.request.target or any(record.command > command for record in records.pending(found)):
        return ""
    return " Comment `/review` to have the newest commit reviewed."


def _moved(context: Context, command: int, found: list[Note]) -> None:
    if command in records.served(found):
        return
    text = f"**Not reviewed**: the pull request got a newer commit.{_ask_again(context, command, found)}"
    _finish(context, found, command, _comment(context, text, _data(FAILED, command)))


def _not_reviewable(context: Context, plan: Plan, meta: Meta, found: list[Note]) -> None:
    """Says so once: automatic runs do not repeat it on every push."""
    # A newer review hides the notice, and then it has to be said again.
    is_said = any(note.data.get("outcome") == meta.status and not note.is_hidden for note in found if note.kind == notes.RESULT)
    if plan.command in records.served(found) or (is_said and not plan.command):
        return
    text = render.notice(meta, is_command=bool(plan.command))
    _finish(context, found, plan.command, _comment(context, text, _data(meta.status, plan.command, plan.identity)))


def _unchanged(context: Context, meta: Meta, reviewed: Identity, found: list[Note]) -> str:
    """Notes that this version needs no review of its own, and shows the last result again."""
    current = ledger.read(found)
    last = current.last(approve=context.approve) if current else None
    if current is None or last is None or last.head != meta.since:
        # Another round came in between, and this comparison is not about its code.
        return reactions.KEEP
    if current.reviewed != reviewed or last != reviewed:
        # Nothing at all is new when the target branch is the same too.
        is_same = meta.is_complete and current.checked is not None and replace(current.checked, head=reviewed.head) == reviewed

        current = replace(current, reviewed=reviewed, checked=reviewed if is_same else current.checked)
        ledger.save(context.api, context.pr, current)
    if context.approve and current.checked == reviewed:
        _approve_again(context, current)
    return verdict.REACTIONS.get(current.result, reactions.KEEP)


def _approve_again(context: Context, current: ledger.Ledger) -> None:
    """Gives the approval to a commit in which only the message or the like is new."""
    now, pull = current.reviewed, context.api.get(f"pulls/{context.pr}")
    if current.result not in (verdict.CLEAN, verdict.NITS) or identity.of(context.api, pull) != now:
        return
    if approval.is_approved(context.api, context.repo, context.pr, context.app, now) or _remark(context, pull):
        return
    text = f"Nothing in the code is new after round {current.round}, so that review still counts."
    body = f"{text}\n\n{notes.hide(_data(REUSED, 0, now))}"
    posted = context.api.post(f"pulls/{context.pr}/reviews", {"commit_id": now.head, "event": APPROVE, "body": body, "comments": []})
    _withdraw_if_changed(context, posted["id"], now)


def _remark(context: Context, pull: dict[str, Any]) -> str:
    """Why a review of this pull request is no formal verdict, or nothing."""
    if not context.approve:
        return render.OFF
    number = checks.app_id(context.api, context.app, (pull["head"]["sha"], pull["base"]["ref"]))
    return approval.reason_against(context.api, number, pull)


def _withdraw_if_changed(context: Context, review: int, reviewed: Identity) -> None:
    """The pull request can change between the last look and the approval."""
    if identity.of(context.api, context.api.get(f"pulls/{context.pr}")) != reviewed:
        approval.dismiss(context.api, context.pr, context.app, review, "The pull request changed while it was being approved.")


def _is_posted(context: Context, result: Result, found: list[Note]) -> bool:
    """Whether an earlier run has already posted this review. Writes down what it did not get to."""
    reviewed, command = result.reviewed, result.command
    if not (command in records.served(found) if command else start_job.is_reviewed(found, reviewed, approve=context.approve)):
        return False
    note = start_job.unrecorded(found, reviewed)
    number = note.data.get("round") if note else None
    if note and isinstance(number, int) and note.data.get("command") == (command or None):
        answer = ledger.numbered(result.answer, number)
        done = ledger.Round(number, reviewed, result.meta.is_complete, bool(result.meta.wrong_pins))
        ledger.save(context.api, context.pr, ledger.after(ledger.read(found), done, answer, render.shown(answer)))
    return True


def _reviewed(context: Context, result: Result, found: list[Note]) -> str:
    """Posts the review, and returns the reaction to it."""
    reviewed, command, current = result.reviewed, result.command, ledger.read(found)
    if _is_posted(context, result, found):
        return reactions.KEEP
    number = ledger.last_round(found) + 1
    answer = ledger.numbered(result.answer, number)
    now = ledger.after(current, ledger.Round(number, reviewed, result.meta.is_complete, bool(result.meta.wrong_pins)), answer, render.shown(answer))
    before = {entry.id for entry in current.open} if current else set()
    earlier = tuple(entry for entry in now.entries if entry.id in before)
    pull = context.api.get(f"pulls/{context.pr}")
    is_same = identity.of(context.api, pull) == reviewed
    remark = _remark(context, pull)
    event = COMMENT if remark else (REQUEST_CHANGES if now.result == verdict.CHANGES else APPROVE)
    posted = _review(context, replace(result, answer=answer, round=number, earlier=earlier, remark=remark), event) if is_same else None
    if posted is None:
        again = _ask_again(context, command, found)
        text = f"Review of commit `{reviewed.head}` against `{reviewed.base}`. The pull request has changed since.{again}"
        body = replace(result, earlier=earlier, remark="the pull request has changed").body(inline=False)
        url = _comment(context, f"{text}\n\n{body}", _data(OUTDATED, command, reviewed))
        _finish(context, found, command, url)
        return reactions.KEEP
    ledger.save(context.api, context.pr, now)
    if event == APPROVE:
        _withdraw_if_changed(context, posted["id"], reviewed)
    if event == COMMENT:
        approval.dismiss_all(context.api, context.pr, context.app)

    _finish(context, found, command, posted["html_url"])
    _hide(context, found, now)
    return verdict.REACTIONS[now.result]


def _hide(context: Context, found: list[Note], now: ledger.Ledger) -> None:
    """Folds older results away, except a review that still waits for a change it asked for."""
    try:
        resolved = {thread.finding for thread in _threads(context) if thread.is_resolved}
        waiting = {entry.round for entry in now.open if entry.is_blocking and entry.id not in resolved}
        for note in found:
            is_waiting = note.data.get("outcome") == start_job.REVIEWED and note.data.get("round") in waiting
            if note.kind == notes.RESULT and not note.is_hidden and not is_waiting:
                context.api.graphql(_HIDE, {"id": note.node})
    except GitHubError as error:
        # Only tidying up: the review itself is posted.
        print(f"::warning::An older review is not hidden: {error}")


def _threads(context: Context) -> list[threads.Thread]:
    return threads.of(context.api, context.repo, context.pr, context.app)


def finished_threads(context: Context) -> list[str]:
    """The open conversations about findings that are fixed or withdrawn, for resolve.yaml."""
    try:
        current = ledger.read(_notes(context))
        closed = {entry.id for entry in current.entries if not entry.is_open} if current else set()
        return [thread.id for thread in _threads(context) if thread.finding in closed and not thread.is_resolved] if closed else []
    except GitHubError as error:
        print(f"::warning::The finished conversations are not known: {error}")
        return []


def _review(context: Context, result: Result, event: str) -> dict[str, Any] | None:
    """Posts a review on the commit that was reviewed. None if GitHub no longer takes that commit.

    GitHub refuses the whole review for one comment on a line it does not know, so the second try
    has every finding in its text.
    """
    hidden = notes.hide(_data(start_job.REVIEWED, result.command, result.reviewed) | {"round": result.round})
    comments = render.comments(result.answer, result.meta)
    for inline in (True, False) if comments else (False,):
        body = f"{result.body(inline=inline)}\n\n{hidden}"
        # Without commit_id GitHub attaches a review to the newest commit.
        review = {"commit_id": result.reviewed.head, "event": event, "body": body, "comments": comments if inline else []}
        try:
            posted: dict[str, Any] = context.api.post(f"pulls/{context.pr}/reviews", review)
        except GitHubError as error:
            if error.status != HTTP_UNPROCESSABLE:
                raise
            print(f"::warning::GitHub refused the review {'with' if inline else 'without'} inline comments: {error}")
        else:
            return posted
    return None
