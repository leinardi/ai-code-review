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
"""The required check: this commit, merged into this branch, was reviewed without blocking findings.

GitHub ties a check to a commit, so all pull requests with the same head and target share it. It
therefore says nothing about one pull request, and never turns green while there are two.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from reviewer import approval, identity, ledger, notes, settings, text, verdict
from reviewer.github import Api, get_all, quote
from reviewer.identity import Identity
from reviewer.settings import Settings

GREEN = "success"
# "neutral" and "skipped" would count as passed.
RED = "failure"
# No conclusion: the check is still running, which blocks a merge as well. For whatever is no error.
PENDING = "in_progress"
ACCEPTED = "With accepted findings"
# The titles UNUSABLE and PUBLISHING are how a check run is recognised on GitHub, also one of a released version.
# So they must not be reworded.
UNUSABLE = "The settings cannot be used"
WAITING = (PENDING, "Not reviewed yet", "There is no finished review of this commit. If none is running, comment `/review`.")
PUBLISHING = (PENDING, "Publishing the review", "If this does not change, publishing has failed. Comment `/review` then.")
# Reads the settings as they are at that moment. A run can have started long before.
Look = Callable[[], Settings]


def _own(api: Api, app: str, code: tuple[str, str]) -> dict[str, Any] | None:
    """The newest check run of the App for (head, target)."""
    head, base = code
    runs = api.get(f"commits/{head}/check-runs?check_name={quote(approval.check_name(base))}&per_page=100")["check_runs"]
    return max((run for run in runs if run["app"]["slug"] == app), key=lambda run: int(run["id"]), default=None)


def app_id(api: Api, app: str, code: tuple[str, str]) -> int:
    """The number of the App, which the rules of a branch use. Only its own check run tells it: GitHub
    shows a private App to nobody else.
    """
    run = _own(api, app, code) or report(api, app, code, PUBLISHING)
    return int(run["app"]["id"])


def report(api: Api, app: str, code: tuple[str, str], result: tuple[str, str, str]) -> dict[str, Any]:
    """Sets the check for (head, target) to (conclusion, title, summary). The conclusion can be PENDING."""
    head, base = code
    conclusion, title, summary = result
    state = {"status": PENDING} if conclusion == PENDING else {"status": "completed", "conclusion": conclusion}
    body: dict[str, Any] = {"name": approval.check_name(base), **state, "output": {"title": title, "summary": summary}}
    own = _own(api, app, code)
    # GitHub keeps the conclusion of a finished run, whatever its new status: a green one would stay green.
    # Only the newest run of a name counts.
    if own is None or (conclusion == PENDING and own["status"] == "completed"):
        run: dict[str, Any] = api.post("check-runs", {**body, "head_sha": head})
    else:
        run = api.patch(f"check-runs/{own['id']}", body)
    return run


def sharing(api: Api, head: str, base: str) -> list[int]:
    """The open pull requests with this head and target."""
    return sorted(pull["number"] for pull in get_all(api, f"pulls?state=open&base={quote(base)}") if pull["head"]["sha"] == head)


def is_shared(api: Api, app: str, head: str, base: str) -> bool:
    """Whether several pull requests share the check, which then says so instead of anything else."""
    numbers = sharing(api, head, base)
    if len(numbers) < 2:
        return False
    listed = ", ".join(f"#{number}" for number in numbers)
    report(api, app, (head, base), (RED, "Two pull requests with the same code", f"{listed} have the same head and target. Close all but one."))
    return True


def settle(api: Api, repo: str, app: str, pr: int, look: Look) -> bool:
    """Sets the check from the last round, without a new review. False when there is nothing to go by. The
    settings of now decide, whatever those were that this run has started with.
    """
    try:
        return _settle(api, repo, app, pr, look)
    except identity.Gone:
        # It was closed in the meantime.
        return True


def _settle(api: Api, repo: str, app: str, pr: int, look: Look) -> bool:
    pull = api.get(f"pulls/{pr}")
    if pull["state"] != "open":
        return True
    now = identity.of(api, pull)
    code = (now.head, now.base)
    rules = look()
    if rules.approve != settings.ON:
        if rules.approve == settings.BLOCKED:
            block(api, app, code, rules)
        return True
    current = ledger.read(notes.load(api, repo, pr, app))
    if current is None or current.valid(rules.basis) != now:
        _take_back(api, app, code)
        return False
    if current.result not in (verdict.CLEAN, verdict.NITS):
        report(api, app, code, (RED, "Changes requested", f"See the review in #{pr}."))
        return True
    if not approval.reason_against(api, app_id(api, app, code), pull) and not approval.is_approved(api, repo, pr, app, now):
        _take_back(api, app, code)
        return False
    if not is_shared(api, app, *code):
        texts = ("No blocking findings", f"See the summary in #{pr}.")
        if current.acceptances:
            texts = (ACCEPTED, f"The summary in #{pr} says what the owner has accepted, and which remarks are open.")
        _turn_green(api, app, pr, now, rules.basis, look, texts)
    return True


def _turn_green(  # noqa: PLR0913, PLR0917
    api: Api, app: str, pr: int, now: Identity, basis: str, look: Look, texts: tuple[str, str]
) -> None:
    """The only place that does. Looks once more afterwards: whatever came in the meantime has looked before
    this check was there. basis is that of the review it stands for.
    """
    code = (now.head, now.base)
    report(api, app, code, (GREEN, *texts))
    if is_shared(api, app, *code):
        return
    rules = look()
    if rules.approve != settings.ON or rules.basis != basis:
        if rules.approve == settings.BLOCKED:
            block(api, app, code, rules)
        else:
            report(api, app, code, (PENDING, "The settings have changed", "A new review is needed. Comment `/review` to get one."))
        # It was given under the same settings as the check.
        approval.dismiss_approvals(api, pr, app, approval.OTHER_SETTINGS)
    elif identity.of(api, api.get(f"pulls/{pr}")) != now:
        report(api, app, code, (PENDING, "The pull request has changed", "A new review is needed. If none is running, comment `/review`."))


def block(api: Api, app: str, code: tuple[str, str], rules: Settings) -> None:
    """Nobody can say what the settings are, so nothing counts as reviewed.

    When only GitHub did not give the file, no new check is made: maybe this repository wants none, and a
    required one that is missing blocks the merge as well.
    """
    if not rules.is_fetched and _own(api, app, code) is None:
        return
    listed = "\n".join(f"- {text.code(problem)}" for problem in rules.problems)
    report(api, app, code, (RED, UNUSABLE, f"In `{settings.FILE}` on the default branch:\n\n{listed}"))


def unblock(api: Api, repo: str, app: str, pr: int, basis: str) -> bool:
    """Ends the check that is red only because the settings could not be used, now that they can. True when the
    last review counts under those of now, and the check needs a new look. If not, there is no review yet.
    """
    pull = api.get(f"pulls/{pr}")
    if pull["state"] != "open":
        # Its branches can be gone: deleting the target branch closes a pull request.
        return False
    try:
        now = identity.of(api, pull)
    except identity.Gone:
        return False
    code = (now.head, now.base)
    if not _is_unusable(api, app, code):
        return False
    current = ledger.read(notes.load(api, repo, pr, app))
    if current is not None and current.valid(basis) == now:
        return True
    # Another run can publish at the same time, and its result says more.
    if not is_shared(api, app, *code) and _is_unusable(api, app, code):
        report(api, app, code, WAITING)
    return False


def _is_unusable(api: Api, app: str, code: tuple[str, str]) -> bool:
    run = _own(api, app, code)
    return run is not None and run["output"]["title"] == UNUSABLE


def _take_back(api: Api, app: str, code: tuple[str, str]) -> None:
    """A green check stands for a review that counts. Nothing is being published any more, and whoever is here
    has settings that can be used.
    """
    run = _own(api, app, code)
    if run is not None and (run["conclusion"] == GREEN or run["output"]["title"] in (PUBLISHING[1], UNUSABLE)):
        report(api, app, code, WAITING)


def unreviewed(api: Api, app: str, pr: int, why: tuple[str, str, str] | None = None) -> None:
    """The newest code of the pull request has no valid review. why is what the check says then."""
    pull = api.get(f"pulls/{pr}")
    code = (pull["head"]["sha"], pull["base"]["ref"])
    if pull["state"] == "open" and not is_shared(api, app, *code):
        report(api, app, code, why or (RED, "Not reviewed", f"See #{pr} for the reason."))


def start(api: Api, app: str, pr: int) -> None:
    """Sets the check of code that has none yet. Whoever comes from an older version knows no more than that."""
    pull = api.get(f"pulls/{pr}")
    if _own(api, app, (pull["head"]["sha"], pull["base"]["ref"])) is None:
        unreviewed(api, app, pr, WAITING)


def _reset(api: Api, repo: str, app: str, pr: int, now: Identity, basis: str) -> None:  # noqa: PLR0913, PLR0917
    """Takes back a green check from before, when a pull request returns to an older commit or target, or when
    its review had other settings.

    What a review has found since then can hold there too. The check is read before the ledger, because
    publish writes them the other way round.
    """
    code = (now.head, now.base)
    run = _own(api, app, code)
    if run is None or run["conclusion"] != GREEN:
        return
    current = ledger.read(notes.load(api, repo, pr, app))
    if current is None or current.valid(basis) != now or current.result == verdict.CHANGES:
        report(api, app, code, WAITING)


def after_event(api: Api, repo: str, app: str, event: dict[str, Any], basis: str) -> int:
    """What a changed pull request means for the check and the approvals. basis is that of the settings.

    Returns the pull request that has the code for itself again, or 0. Its check needs a new look.
    """
    action, pull = event["action"], event["pull_request"]
    head, base, before = pull["head"]["sha"], pull["base"]["ref"], event.get("changes", {}).get("base")
    old = {"closed": (head, base), "synchronize": (event.get("before", ""), base)}.get(action)
    if action == "edited" and before:
        old = (head, before["ref"]["from"])
    if action != "closed" and (old or action in ("opened", "reopened")):
        try:
            # As it is now: the event can be an old one, and must not take a newer approval away.
            now = identity.of(api, api.get(f"pulls/{pull['number']}"))
            if not is_shared(api, app, now.head, now.base):
                _reset(api, repo, app, pull["number"], now, basis)
            approval.dismiss_outdated(api, repo, pull["number"], app, now)
        except identity.Gone as gone:
            # Another pull request can still have the old code for itself.
            print(f"Nothing is left to take back. {gone}")
    left = [number for number in sharing(api, *old) if number != pull["number"]] if old and old[0] else []
    return left[0] if len(left) == 1 else 0
