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
"""When the App may approve, and its approvals and requests for changes that are in force.

An approval is only as good as the rules of the target branch. Without them, code that nobody has
looked at could be merged under it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from reviewer import identity, notes
from reviewer.github import Api, GitHubError, get_all, quote
from reviewer.identity import Identity

APPROVED = "APPROVED"
CHANGES_REQUESTED = "CHANGES_REQUESTED"
DISMISSED = "DISMISSED"
MAY_BE_LOST = "Findings that block the merge may be lost, so a person has to decide."
ASKS = "The last review asks for changes, and that is not accepted, or not any more."
ACCEPTED = "The owner has accepted what this review has found."
REPLACED = "A newer review has replaced this one."
OTHER_SETTINGS = "The settings changed while it was being approved."


def check_name(base: str) -> str:
    """The check that proves the review. The branch is in the name, so it does not count for another."""
    return f"ai-code-review ({base})"


def reason_against(api: Api, app_id: int, pull: dict[str, Any]) -> str:
    """Why the App must not approve this pull request, or nothing."""
    if pull["user"]["type"] == "Bot":
        return "a pull request of a bot is never approved"
    if identity.is_fork(pull):
        return "a pull request from a fork is never approved"
    try:
        missing = _missing_rules(api, app_id, pull["base"]["ref"])
    except GitHubError as error:
        return f"the rules of the target branch cannot be read ({error})"
    return f"the rules of the target branch do not make an approval safe: {'; '.join(missing)}" if missing else ""


def _missing_rules(api: Api, app_id: int, base: str) -> list[str]:
    rules = get_all(api, f"rules/branches/{quote(base)}")
    reviews = [rule["parameters"] for rule in rules if rule["type"] == "pull_request"]
    checks = [rule["parameters"] for rule in rules if rule["type"] == "required_status_checks"]
    wanted = {"context": check_name(base), "integration_id": app_id}
    # From this App only: any workflow can report a check of the same name.
    has_check = any(wanted.items() <= check.items() for item in checks for check in item["required_status_checks"])
    facts = {
        "a push does not dismiss approvals": any(item["dismiss_stale_reviews_on_push"] for item in reviews),
        "a branch need not be up to date before the merge": any(item["strict_required_status_checks_policy"] for item in checks),
        f"the check `{check_name(base)}` from this App is not required": has_check,
    }
    return [problem for problem, is_met in facts.items() if not is_met]


@dataclass(frozen=True)
class Formal:
    """A review of the App that counts for the merge. reviewed is None if that cannot be told
    for sure.
    """

    id: int
    state: str
    reviewed: Identity | None


def _in_force(api: Api, pr: int, app: str) -> dict[int, str]:
    """The App's verdicts that count for the merge: the state by the ID of the review."""
    found = [item for item in get_all(api, f"pulls/{pr}/reviews") if item["user"] and item["user"]["login"] == f"{app}[bot]"]
    return {item["id"]: item["state"] for item in found if item["state"] in (APPROVED, CHANGES_REQUESTED)}


def formal(api: Api, repo: str, pr: int, app: str) -> list[Formal]:
    states = _in_force(api, pr, app)
    # What a review is about is only believed when nobody else has edited it.
    trusted = {note.id: Identity.read(note.data) for note in notes.load(api, repo, pr, app)} if states else {}
    return [Formal(number, state, trusted.get(number)) for number, state in states.items()]


def is_approved(api: Api, repo: str, pr: int, app: str, now: Identity) -> bool:
    return any(item.state == APPROVED and item.reviewed == now for item in formal(api, repo, pr, app))


def dismiss(api: Api, pr: int, app: str, review: int, reason: str) -> None:
    try:
        api.put(f"pulls/{pr}/reviews/{review}/dismissals", {"message": reason, "event": "DISMISS"})
    except GitHubError:
        # After a push, GitHub dismisses approvals too, and refuses to do it twice.
        if review in _in_force(api, pr, app):
            raise


def dismiss_all(api: Api, pr: int, app: str) -> None:
    """After a review that is only a comment. That replaces no verdict, so an older one would go on counting."""
    for review in _in_force(api, pr, app):
        dismiss(api, pr, app, review, REPLACED)


def is_requesting(api: Api, pr: int, app: str) -> bool:
    """Whether the App's newest verdict is a request for changes. One that an approval has replaced does
    not come back when that is dismissed.
    """
    own = [item for item in get_all(api, f"pulls/{pr}/reviews") if item["user"] and item["user"]["login"] == f"{app}[bot]"]
    verdicts = [item["state"] for item in own if item["state"] in (APPROVED, CHANGES_REQUESTED, DISMISSED)]
    return verdicts[-1:] == [CHANGES_REQUESTED]


def dismiss_approvals(api: Api, pr: int, app: str, reason: str = MAY_BE_LOST) -> None:
    """Every one, also for the newest version. A request for changes stays."""
    for review, state in _in_force(api, pr, app).items():
        if state == APPROVED:
            dismiss(api, pr, app, review, reason)


def dismiss_requests(api: Api, pr: int, app: str, reason: str) -> None:
    """Every request for changes. An approval stays."""
    for review, state in _in_force(api, pr, app).items():
        if state == CHANGES_REQUESTED:
            dismiss(api, pr, app, review, reason)


def dismiss_outdated(api: Api, repo: str, pr: int, app: str, now: Identity) -> None:
    """GitHub keeps an approval when the diff stays the same, and after a change of the base branch."""
    for item in formal(api, repo, pr, app):
        if item.state == APPROVED and item.reviewed != now:
            dismiss(api, pr, app, item.id, "The pull request has changed since this approval.")
