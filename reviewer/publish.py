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
from typing import Any

from reviewer import identity, notes, records
from reviewer import start as start_job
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
    """The review job as the publish job sees it. plan is None when it ended before making one."""

    result: str
    plan: Plan | None
    text: str
    run_url: str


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
    if job.result != "success" or job.plan is None:
        _failed(context, job, found)
        return False
    if job.plan.status == start_job.RUN:
        _reviewed(context, job, job.plan, found)
    elif job.plan.status == start_job.MOVED:
        _moved(context, job.plan.command, found)
    return True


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
    text = f"**Not reviewed**: the review failed ([log]({job.run_url})). Comment `/review` to try again."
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


def _reviewed(context: Context, job: Job, plan: Plan, found: list[Note]) -> None:
    reviewed = plan.identity
    if reviewed is None:
        raise ValueError("a review without an identity")
    is_posted = plan.command in records.served(found) if plan.command else start_job.is_reviewed(found, reviewed)
    if is_posted:
        return
    pull = context.api.get(f"pulls/{context.pr}")
    url = _review(context, job.text, plan, reviewed) if identity.of(context.api, pull) == reviewed else None
    if url is None:
        again = _ask_again(context, plan.command, found)
        text = f"Review of commit `{reviewed.head}` against `{reviewed.base}`. The pull request has changed since.{again}"
        url = _comment(context, f"{text}\n\n{job.text}", _data(OUTDATED, plan.command, reviewed))
    _finish(context, found, plan.command, url)


def _review(context: Context, text: str, plan: Plan, reviewed: Identity) -> str | None:
    """Posts a review on the commit that was reviewed. None if GitHub no longer takes that commit."""
    body = f"{text}\n\n{notes.hide(_data(start_job.REVIEWED, plan.command, reviewed))}"
    try:
        # Without commit_id GitHub attaches a review to the newest commit.
        answer = context.api.post(f"pulls/{context.pr}/reviews", {"commit_id": reviewed.head, "event": "COMMENT", "body": body})
    except GitHubError as error:
        if error.status == HTTP_UNPROCESSABLE:
            return None
        raise
    return str(answer["html_url"])
