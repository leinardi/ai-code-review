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
"""Decides whether an event starts a review.

This job alone authorises: it runs before anything enters the shared concurrency group, so nobody can
cancel a running review without being allowed to start one.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from reviewer import acceptance, command, notes, records, summary
from reviewer.github import HTTP_NOT_FOUND, Api, GitHubError, quote
from reviewer.identity import is_fork
from reviewer.skipping import NEVER, Skip

AUTO = "auto"
COMMAND = "command"
ACCEPT = "accept"
PULL_EVENTS = ("pull_request_target", "pull_request")
ACTIONS = ("opened", "reopened", "synchronize", "ready_for_review", "edited", "unlabeled")


@dataclass(frozen=True)
class Settings:
    """What the caller configured. app is the App's name, without [bot]."""

    repo: str
    app: str
    allowed_bots: frozenset[str]
    skip: Skip = NEVER


@dataclass(frozen=True)
class Accepting:
    """What the owner wants to accept, and why. account is the number of by, because a login can go to somebody
    else. digest is what the summary said when they wrote it, or empty when that is not known.
    """

    by: str
    account: int
    reason: str
    digest: str


@dataclass(frozen=True)
class Decision:
    """run is false when there is no review; reason says why, for the log. is_own: the App asked for it.
    accepting is set for an acceptance, which needs no review, only publishing.
    """

    run: bool
    reason: str
    trigger: str = ""
    action: str = ""
    pr: int = 0
    command: int = 0
    target: str = ""
    is_own: bool = False
    accepting: Accepting | None = None

    @property
    def request(self) -> dict[str, Any]:
        """What start.Request is made of, in another job."""
        names = ("trigger", "action", "pr", "command", "target")
        return {name: getattr(self, name) for name in names} | (asdict(self.accepting) if self.accepting else {})

    @property
    def group(self) -> str:
        """The review job's concurrency group: one per pull request, and per commit on a fork."""
        return f"{self.pr}-{self.target}" if self.target else str(self.pr)


def bot_names(text: str) -> frozenset[str]:
    """Names from a comma-separated list, compared as claude-code-action compares them."""
    return frozenset(name for part in text.split(",") if (name := _bot_name(part)))


def _bot_name(login: str) -> str:
    return login.strip().lower().removesuffix("[bot]")


def _refusal(api: Api, settings: Settings, account: dict[str, Any]) -> str | None:
    """Why this account may not start an automatic review, or None if it may."""
    login = account["login"]
    if account["type"] != "Bot":
        return None if can_write(api, login) else "an account without write access"
    name = _bot_name(login)
    if name == settings.app.lower():
        return "the reviewer's own App"
    return None if name in settings.allowed_bots else "a bot that is not in allowed-bots"


def may_start(api: Api, settings: Settings, account: dict[str, Any]) -> bool:
    return _refusal(api, settings, account) is None


def can_write(api: Api, login: str) -> bool:
    """Asks GitHub: author_association does not prove write access."""
    try:
        answer = api.get(f"collaborators/{quote(login)}/permission")
    except GitHubError as error:
        if error.status == HTTP_NOT_FOUND:
            return False
        raise
    return answer["permission"] in ("admin", "write")


def decide(api: Api, settings: Settings, event_name: str, event: dict[str, Any]) -> Decision:
    if event_name in PULL_EVENTS:
        reason = _automatic(api, settings, event)
        if reason:
            return Decision(False, reason)
        return Decision(True, "authorised", AUTO, event["action"], event["pull_request"]["number"])
    if event_name == "issue_comment":
        return _command(api, settings, event)
    return Decision(False, f"event {event_name} starts no review")


def _automatic(api: Api, settings: Settings, event: dict[str, Any]) -> str | None:
    """Why the event starts no review, or None if it does."""
    action, pull = event["action"], event["pull_request"]
    rules = (
        (action not in ACTIONS, f"action {action} starts no review"),
        (
            ((action == "edited" and "base" not in event.get("changes", {})) or action == "unlabeled") and not settings.skip.is_lifted(event),
            "of all edits, only a new base branch starts a review, or one that ends the reason to skip it",
        ),
        (pull["state"] != "open", "the pull request is not open"),
        (is_fork(pull), "a pull request from a fork needs /review"),
        (pull["draft"] and action != "opened", "a draft is reviewed when it is opened, marked ready, or on /review"),
    )
    for applies, reason in rules:
        if applies:
            return reason
    # A person can update an allowed bot's pull request, and anyone can open one from a branch that
    # is already in the repository. So the author counts if it is a bot, and the sender always.
    if pull["user"]["type"] == "Bot" and (refusal := _refusal(api, settings, pull["user"])):
        return f"the author is {refusal}"
    if refusal := _refusal(api, settings, event["sender"]):
        return f"the event comes from {refusal}"
    return None


def _command(api: Api, settings: Settings, event: dict[str, Any]) -> Decision:
    comment, issue = event["comment"], event["issue"]
    if event["action"] != "created" or "pull_request" not in issue:
        return Decision(False, "not a new comment on a pull request")
    problem = ""
    options = None
    is_own = _is_queued(settings, comment)
    try:
        options = command.Options() if is_own else command.parse(comment["body"])
    except command.InvalidCommand as error:
        problem = str(error)
    if options is None and not problem:
        return Decision(False, "the comment is not a command")
    # Before anything is answered, so that nobody else can make the App write comments.
    if not is_own and (comment["user"]["type"] != "User" or not can_write(api, comment["user"]["login"])):
        return Decision(False, "/review comes from an account without write access")
    pr = issue["number"]
    pull = api.get(f"pulls/{pr}")
    if pull["state"] != "open":
        return Decision(False, "the pull request is not open")
    if not isinstance(options, command.Options):
        return _accept(api, settings, event, options.reason) if options else _usage(api, pr, problem)
    target = pull["head"]["sha"] if is_fork(pull) else None
    found = notes.load(api, settings.repo, pr, settings.app)
    recorded = records.write(api, pr, found, records.Command(comment["id"], options, target, is_own))
    return Decision(True, "authorised", COMMAND, event["action"], pr, recorded.id, recorded.target or "", recorded.is_own)


def _reply(api: Api, pr: int, text: str) -> None:
    api.post(f"issues/{pr}/comments", {"body": f"{text}\n\n{notes.hide({'kind': notes.USAGE})}"})


def _usage(api: Api, pr: int, problem: str) -> Decision:
    _reply(api, pr, f"`/review` was not understood: {problem}. Usage: {command.USAGE}")
    return Decision(False, f"invalid command: {problem}")


def _accept(api: Api, settings: Settings, event: dict[str, Any], reason: str) -> Decision:
    """An acceptance, of somebody with write access. publish decides whether it still holds."""
    comment, pr = event["comment"], event["issue"]["number"]
    found = notes.load(api, settings.repo, pr, settings.app)
    # A run that is repeated only brings everything in line with the receipt, however much is newer by then.
    is_done = any(receipt.command == comment["id"] for receipt in acceptance.read(found))
    if not is_done and (why := _not_the_owner(event["repository"]["owner"], comment["user"])):
        _reply(api, pr, f"Nothing was accepted: {why}.")
        return Decision(False, why)
    digest = summary.digest_before(found, comment["created_at"])
    accepting = Accepting(comment["user"]["login"], comment["user"]["id"], reason, digest)
    why = "an acceptance that has its receipt" if is_done else "an acceptance needs no review"
    return Decision(False, why, ACCEPT, event["action"], pr, comment["id"], accepting=accepting)


def _not_the_owner(owner: dict[str, Any], account: dict[str, Any]) -> str:
    """Why this account may not accept anything, or nothing. In an organization, a ruleset can bind its admins
    too, and an acceptance would let them approve their own pull request.
    """
    if owner["type"] != "User":
        return "`/review accept` is not available in a repository of an organization"
    return "" if owner["id"] == account["id"] else "only the owner of this repository can accept findings"


def _is_queued(settings: Settings, comment: dict[str, Any]) -> bool:
    """Whether the App itself asks for this review. Only publish.reconcile writes such a comment."""
    is_app = comment["user"]["type"] == "Bot" and comment["user"]["login"] == f"{settings.app}[bot]"
    return is_app and (notes.reveal(comment["body"]) or {}).get("kind") == notes.QUEUED
