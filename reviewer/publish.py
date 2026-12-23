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

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from reviewer import bundle, identity, notes, reactions, records, render, verdict
from reviewer import start as start_job
from reviewer.bundle import Meta
from reviewer.contract import Answer
from reviewer.github import HTTP_UNPROCESSABLE, Api, GitHubError
from reviewer.identity import Identity
from reviewer.notes import Note
from reviewer.start import Plan, Request

OUTDATED = "outdated"
FAILED = "not-reviewed"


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
    """A finished review: what Claude found in which code."""

    answer: Answer
    meta: Meta
    reviewed: Identity
    command: int

    def body(self, *, inline: bool) -> str:
        return render.body(self.answer, self.meta, self.reviewed, inline=inline)


@dataclass(frozen=True)
class Context:
    """One publish job. stop_after_post is for the sandbox only."""

    api: Api
    repo: str
    app: str
    request: Request
    stop_after_post: bool = False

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
    return is_done


def _post(context: Context, job: Job, found: list[Note]) -> tuple[bool, str]:
    """Whether the review job did its work, and the reaction to its result."""
    plan, meta = job.plan, job.meta
    if job.result == "success" and plan is not None:
        if plan.status == start_job.MOVED:
            _moved(context, plan.command, found)
        if plan.status != start_job.RUN:
            return True, reactions.KEEP
        if meta is not None and plan.identity is not None:
            if meta.status != bundle.REVIEW:
                _not_reviewable(context, plan, meta, found)
                return True, reactions.NOTHING
            if job.answer is not None:
                is_current = _reviewed(context, Result(job.answer, meta, plan.identity, plan.command), found)
                return True, verdict.REACTIONS[verdict.of(job.answer)] if is_current else reactions.KEEP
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
    is_said = any(note.data.get("outcome") == meta.status for note in found if note.kind == notes.RESULT)
    if plan.command in records.served(found) or (is_said and not plan.command):
        return
    text = render.notice(meta, is_command=bool(plan.command))
    _finish(context, found, plan.command, _comment(context, text, _data(meta.status, plan.command, plan.identity)))


def _reviewed(context: Context, result: Result, found: list[Note]) -> bool:
    """Whether the review is now on the pull request's current code."""
    reviewed, command = result.reviewed, result.command
    is_posted = command in records.served(found) if command else start_job.is_reviewed(found, reviewed)
    if is_posted:
        return False
    pull = context.api.get(f"pulls/{context.pr}")
    url = _review(context, result) if identity.of(context.api, pull) == reviewed else None
    is_current = url is not None
    if url is None:
        again = _ask_again(context, command, found)
        text = f"Review of commit `{reviewed.head}` against `{reviewed.base}`. The pull request has changed since.{again}"
        url = _comment(context, f"{text}\n\n{result.body(inline=False)}", _data(OUTDATED, command, reviewed))
    _finish(context, found, command, url)
    return is_current


def _review(context: Context, result: Result) -> str | None:
    """Posts a review on the commit that was reviewed. None if GitHub no longer takes that commit.

    GitHub refuses the whole review for one comment on a line it does not know, so the second try
    has every finding in its text.
    """
    hidden = notes.hide(_data(start_job.REVIEWED, result.command, result.reviewed))
    comments = render.comments(result.answer)
    for inline in (True, False) if comments else (False,):
        body = f"{result.body(inline=inline)}\n\n{hidden}"
        # Without commit_id GitHub attaches a review to the newest commit.
        review = {"commit_id": result.reviewed.head, "event": "COMMENT", "body": body, "comments": comments if inline else []}
        try:
            posted = context.api.post(f"pulls/{context.pr}/reviews", review)
        except GitHubError as error:
            if error.status != HTTP_UNPROCESSABLE:
                raise
            print(f"::warning::GitHub refused the review {'with' if inline else 'without'} inline comments: {error}")
        else:
            return str(posted["html_url"])
    return None
