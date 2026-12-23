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

from typing import Any

from reviewer import approval, identity, ledger, notes, verdict
from reviewer.github import Api, get_all, quote
from reviewer.identity import Identity

GREEN = "success"
# "neutral" and "skipped" would count as passed.
RED = "failure"
WAITING = (RED, "Not reviewed yet", "There is no finished review of this commit.")


def _own(api: Api, app: str, code: tuple[str, str]) -> dict[str, Any] | None:
    """The newest check run of the App for (head, target)."""
    head, base = code
    runs = api.get(f"commits/{head}/check-runs?check_name={quote(approval.check_name(base))}&per_page=100")["check_runs"]
    return max((run for run in runs if run["app"]["slug"] == app), key=lambda run: int(run["id"]), default=None)


def app_id(api: Api, app: str, code: tuple[str, str]) -> int:
    """The number of the App, which the rules of a branch use. Only its own check run tells it: GitHub
    shows a private App to nobody else.
    """
    run = _own(api, app, code) or report(api, app, code, WAITING)
    return int(run["app"]["id"])


def report(api: Api, app: str, code: tuple[str, str], result: tuple[str, str, str]) -> dict[str, Any]:
    """Sets the check for (head, target) to (conclusion, title, summary)."""
    head, base = code
    conclusion, title, summary = result
    body: dict[str, Any] = {"name": approval.check_name(base), "status": "completed", "conclusion": conclusion}
    body["output"] = {"title": title, "summary": summary}
    own = _own(api, app, code)
    run: dict[str, Any] = api.patch(f"check-runs/{own['id']}", body) if own else api.post("check-runs", {**body, "head_sha": head})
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


def settle(api: Api, repo: str, app: str, pr: int) -> bool:
    """Sets the check from the last round, without a new review. False when there is nothing to go by."""
    pull = api.get(f"pulls/{pr}")
    if pull["state"] != "open":
        return True
    now = identity.of(api, pull)
    code = (now.head, now.base)
    current = ledger.read(notes.load(api, repo, pr, app))
    if current is None or current.checked != now:
        return False
    if current.result not in (verdict.CLEAN, verdict.NITS):
        report(api, app, code, (RED, "Changes requested", f"See the review in #{pr}."))
        return True
    if not approval.reason_against(api, app_id(api, app, code), pull) and not approval.is_approved(api, repo, pr, app, now):
        return False
    if not is_shared(api, app, *code):
        _turn_green(api, app, pr, now)
    return True


def _turn_green(api: Api, app: str, pr: int, now: Identity) -> None:
    """Looks once more afterwards: whatever came in the meantime has looked before this check was there."""
    code = (now.head, now.base)
    report(api, app, code, (GREEN, "Reviewed without blocking findings", f"See the review in #{pr}."))
    if not is_shared(api, app, *code) and identity.of(api, api.get(f"pulls/{pr}")) != now:
        report(api, app, code, (RED, "The pull request has changed", "A new review is needed."))


def unreviewed(api: Api, app: str, pr: int) -> None:
    """The newest code of the pull request has no valid review."""
    pull = api.get(f"pulls/{pr}")
    code = (pull["head"]["sha"], pull["base"]["ref"])
    if pull["state"] == "open" and not is_shared(api, app, *code):
        report(api, app, code, (RED, "Not reviewed", f"See #{pr} for the reason."))


def _reset(api: Api, repo: str, app: str, pr: int, now: Identity) -> None:
    """Takes back a green check from before, when a pull request returns to an older commit or target.

    What a review has found since then can hold there too. The check is read before the ledger, because
    publish writes them the other way round.
    """
    code = (now.head, now.base)
    run = _own(api, app, code)
    if run is None or run["conclusion"] != GREEN:
        return
    current = ledger.read(notes.load(api, repo, pr, app))
    if current is None or current.checked != now or current.result == verdict.CHANGES:
        report(api, app, code, WAITING)


def after_event(api: Api, repo: str, app: str, event: dict[str, Any]) -> int:
    """What a changed pull request means for the check and the approvals.

    Returns the pull request that has the code for itself again, or 0. Its check needs a new look.
    """
    action, pull = event["action"], event["pull_request"]
    head, base, before = pull["head"]["sha"], pull["base"]["ref"], event.get("changes", {}).get("base")
    old = {"closed": (head, base), "synchronize": (event.get("before", ""), base)}.get(action)
    if action == "edited" and before:
        old = (head, before["ref"]["from"])
    if action != "closed" and (old or action in ("opened", "reopened")):
        # As it is now: the event can be an old one, and must not take a newer approval away.
        now = identity.of(api, api.get(f"pulls/{pull['number']}"))
        if not is_shared(api, app, now.head, now.base):
            _reset(api, repo, app, pull["number"], now)
        approval.dismiss_outdated(api, repo, pull["number"], app, now)
    left = [number for number in sharing(api, *old) if number != pull["number"]] if old and old[0] else []
    return left[0] if len(left) == 1 else 0
