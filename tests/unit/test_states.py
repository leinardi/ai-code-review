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
"""What each state of a round leaves on the pull request, with approvals on and off.

The table "States of a round" in docs/internal/wiring.md has a row for each scenario here.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from test_recovery import BUG, CLEAN, META, WRONG, A, B, C, Ended, Runs, is_review

from fakes import APP, BASIS, FORK, OWNER
from reviewer import acceptance, bundle, checks, gate, publish, settings, start
from reviewer.bundle import Meta
from reviewer.contract import Account, Answer
from reviewer.identity import Identity
from reviewer.start import Plan

NITS = replace(CLEAN, findings=(replace(BUG, severity="nit"),))
FIXED = replace(CLEAN, earlier=(Account("r1.1", "fixed", "Gone."),))
SKIPPING = {"skip": {"titles": ["WIP"]}}


def of(head: str) -> Identity:
    return Identity(head, "main", "m" * 40)


def meta(status: str, **more: Any) -> Meta:
    return replace(Meta(status, 5000, 4000, 9, basis=BASIS), **more)


PLAN = Plan(start.RUN, "", of(B))


@dataclass(frozen=True)
class Job:
    """What the review job has left, however old it is."""

    plan: Plan | None = PLAN
    meta: Meta | None = None
    answer: Answer | None = None
    result: str = "success"


def planned(status: str, reason: str = "") -> Plan:
    return Plan(status, reason, of(B) if status == start.SKIPPED else None)


@dataclass(frozen=True)
class Scenario:
    """before is the round of A. live is the pull request when the job is published. do runs in place of that."""

    job: Job = field(default_factory=Job)
    before: Answer = CLEAN
    live: dict[str, Any] = field(default_factory=lambda: {"head": B})
    settings: dict[str, Any] = field(default_factory=dict)
    do: Callable[[Runs, Job], None] | None = None


def interrupted(runs: Runs, job: Job) -> None:
    """The runner ends after the review is posted, and a run without anything to do comes next."""

    def end(path: str) -> None:
        if is_review(path):
            raise Ended

    runs.github.on_write = end
    with pytest.raises(Ended):
        runs.finish(job.plan, job.meta, job.answer)
    runs.github.on_write = lambda path: None
    runs.finish(planned(start.NOTHING_TO_DO, "this code is already reviewed"))


def accepted(runs: Runs, _: Job) -> None:
    """The owner accepts the round of A."""
    runs.github.others["/repos/owner/repo"] = {"owner": {"id": 9, "type": "User"}}
    runs.github.write(runs.github.comments, "/review accept x", author=runs.github.actor(OWNER, "User"))
    number = runs.github.comments[-1]["databaseId"]
    request = start.Request(gate.ACCEPT, "created", 7, number, "", OWNER, 9, "x", acceptance.digest(runs.record))
    publish.accept(replace(runs.context(), request=request), is_repeated=False)


def late(runs: Runs, job: Job) -> None:
    """The run about C is faster than the one about B."""
    runs.finish(Plan(start.RUN, "", of(C)), META, WRONG)
    runs.finish(job.plan, job.meta, job.answer, result=job.result)


def early(runs: Runs, job: Job) -> None:
    """The run about B is faster, and C is there all the same."""
    runs.finish(job.plan, job.meta, job.answer, result=job.result)
    runs.finish(Plan(start.RUN, "", of(C)), META, WRONG)


FAILED = Job(result="failure")
# The names are those of the table in wiring.md.
SCENARIOS = {
    "clean": Scenario(Job(meta=META, answer=FIXED), before=WRONG),
    "remarks": Scenario(Job(meta=META, answer=NITS)),
    "changes": Scenario(Job(meta=META, answer=WRONG)),
    "exempt": Scenario(Job(meta=meta(bundle.EXEMPT))),
    "outdated": Scenario(Job(meta=META, answer=CLEAN), live={"head": C}),
    "unchanged": Scenario(Job(meta=meta(bundle.UNCHANGED, since=A))),
    "paused": Scenario(Job(meta=meta(bundle.PAUSED, rounds=1))),
    "too large": Scenario(Job(meta=meta(bundle.TOO_LARGE))),
    "nothing to review": Scenario(Job(meta=meta(bundle.NOTHING))),
    "failed": Scenario(FAILED),
    "failed before its plan": Scenario(Job(None, result="failure")),
    "skipped": Scenario(Job(planned(start.SKIPPED, "x")), live={"head": B, "title": "WIP"}, settings=SKIPPING),
    "already reviewed": Scenario(Job(planned(start.NOTHING_TO_DO, "this code is already reviewed")), live={"head": A}),
    "draft again": Scenario(Job(planned(start.NOTHING_TO_DO)), live={"head": B, "draft": True}),
    "closed": Scenario(Job(planned(start.NOTHING_TO_DO)), live={"head": B, "state": "closed"}),
    "fork without a command": Scenario(Job(planned(start.NOTHING_TO_DO)), live={"head": B, "repo": FORK}),
    "served command": Scenario(Job(planned(start.NOTHING_TO_DO)), live={"head": A, "repo": FORK}),
    "fork moved on": Scenario(Job(planned(start.MOVED)), live={"head": B, "repo": FORK}),
    "cancelled": Scenario(Job(result="cancelled")),
    "interrupted": Scenario(Job(meta=META, answer=WRONG), do=interrupted),
    "accepted": Scenario(before=WRONG, live={"head": A}, do=accepted),
    "settings blocked": Scenario(Job(meta=META, answer=CLEAN), settings={"unknown": 1}),
    "late, after the newer run": Scenario(FAILED, live={"head": C}, do=late),
    "late, before the newer run": Scenario(FAILED, live={"head": C}, do=early),
}


# Which scenarios show a status, because one of them can end in several ways.
PLANS = {
    start.RUN: ("clean", "remarks", "changes", "outdated", "failed"),
    start.NOTHING_TO_DO: ("already reviewed", "draft again", "closed", "fork without a command", "served command"),
    start.MOVED: ("fork moved on",),
    start.SKIPPED: ("skipped",),
}
BUNDLES = {
    bundle.REVIEW: ("clean", "remarks", "changes", "outdated"),
    bundle.EXEMPT: ("exempt",),
    bundle.UNCHANGED: ("unchanged",),
    bundle.PAUSED: ("paused",),
    bundle.TOO_LARGE: ("too large",),
    bundle.NOTHING: ("nothing to review",),
}
# The outcome of a posted result, and no status.
OTHER = {"REVIEWED"}
NO_CHECK = ("", "")
WAITING = (checks.PENDING, checks.WAITING[1])
REQUESTED = (checks.RED, "Changes requested")
GOOD = (checks.GREEN, "No blocking findings")
NOT_REVIEWED = (checks.RED, "Not reviewed")
REVIEWED = "round head checked"
MERGE = "✅ Ready to merge"
CHANGES = "🔴 Changes needed"


@dataclass(frozen=True)
class Seen:
    """What is on the pull request afterwards. older are the verdicts from before, and changes the fields of the
    ledger that are new, without the findings and the texts.
    """

    headline: str
    reaction: str
    changes: str
    event: str
    older: str
    check: tuple[str, str]


def on(headline: str, reaction: str, changes: str, event: str, check: tuple[str, str], older: str = "DISMISSED") -> Seen:  # noqa: PLR0913, PLR0917
    return Seen(headline, reaction, changes, event, older, check)


APPROVING = {
    "clean": on(MERGE, "+1", f"{REVIEWED} result", "APPROVE", GOOD, "CHANGES_REQUESTED"),
    "remarks": on(f"{MERGE}, with remarks", "confused", f"{REVIEWED} result", "APPROVE", GOOD),
    "changes": on(CHANGES, "-1", f"{REVIEWED} result", "REQUEST_CHANGES", REQUESTED),
    "exempt": on(MERGE, "+1", REVIEWED, "APPROVE", GOOD),
    "outdated": on(MERGE, "+1", "", "", WAITING),
    "unchanged": on(MERGE, "+1", "head checked", "APPROVE", GOOD),
    "paused": on("⚠️ Paused: bbbbbbb is not reviewed", "", "", "", (checks.RED, "Paused")),
    "too large": on("⚠️ Not reviewed: bbbbbbb", "", "", "", NOT_REVIEWED),
    "nothing to review": on("⚠️ Nothing to review in bbbbbbb", "", "", "", NOT_REVIEWED),
    "failed": on("⚠️ Not reviewed: bbbbbbb", "", "", "", NOT_REVIEWED),
    "failed before its plan": on("⚠️ Not reviewed", "", "", "", NOT_REVIEWED),
    "skipped": on(MERGE, "", "", "", (checks.RED, "Skipped")),
    "already reviewed": on(MERGE, "+1", "", "", GOOD, "APPROVED"),
    "draft again": on(MERGE, "+1", "", "", NO_CHECK),
    "closed": on(MERGE, "+1", "", "", NO_CHECK, "APPROVED"),
    "fork without a command": on(MERGE, "+1", "", "", NO_CHECK),
    "served command": on(MERGE, "+1", "", "", GOOD, "APPROVED"),
    "fork moved on": on("⚠️ Not reviewed", "+1", "", "", WAITING),
    "cancelled": on(MERGE, "+1", "", "", NO_CHECK),
    "interrupted": on(CHANGES, "-1", f"{REVIEWED} result", "REQUEST_CHANGES", REQUESTED),
    "accepted": on(f"{MERGE}, with accepted findings", "confused", "", "APPROVE", (checks.GREEN, checks.ACCEPTED), "CHANGES_REQUESTED"),
    "settings blocked": on(MERGE, "+1", REVIEWED, "", (checks.RED, checks.UNUSABLE)),
    "late, after the newer run": on(CHANGES, "-1", f"{REVIEWED} result", "REQUEST_CHANGES", REQUESTED),
    "late, before the newer run": on(CHANGES, "-1", f"{REVIEWED} result", "REQUEST_CHANGES", REQUESTED),
}
# With approvals off there is no check and no verdict, and a review is only posted for findings on the diff.
COMMENTED = ("remarks", "changes", "interrupted", "late, after the newer run", "late, before the newer run")


def commenting(name: str) -> Seen:
    older = "COMMENTED" if SCENARIOS[name].before == WRONG else ""
    return replace(APPROVING[name], event="COMMENT" if name in COMMENTED else "", older=older, check=NO_CHECK)


def play(runs: Runs, scenario: Scenario, *, approve: bool, check: tuple[str, str] | None = None) -> Seen:
    """check is what the live commit already has when the job is published."""
    runs.github.files[settings.FILE] = json.dumps({"approve": approve})
    runs.finish(Plan(start.RUN, "", of(A)), META, scenario.before)
    before, count = runs.record.as_dict(), len(runs.github.reviews)
    runs.github.files[settings.FILE] = json.dumps({"approve": approve, **scenario.settings})
    live, job = dict(scenario.live), scenario.job
    runs.push(live.pop("head"), **live)
    if check:
        checks.report(runs.github, APP, (scenario.live["head"], "main"), (*check, ""))
    if scenario.do:
        scenario.do(runs, job)
    else:
        runs.finish(job.plan, job.meta, job.answer, result=job.result)
    after, head = runs.record.as_dict(), runs.github.pulls[7]["head"]["sha"]
    title = next((run["output"]["title"] for run in reversed(runs.github.checks) if run["head_sha"] == head), "")
    return Seen(
        runs.github.summary.splitlines()[0].removeprefix("### "),
        " ".join(runs.reactions),
        " ".join(name for name in ("round", "head", "checked", "result") if before[name] != after[name]),
        " ".join(item["event"] for item in runs.github.reviews[count:]),
        " ".join(runs.states[:count]),
        (runs.check, title),
    )


@pytest.mark.parametrize("approve", [True, False])
@pytest.mark.parametrize("name", SCENARIOS)
def test_what_a_state_leaves(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, approve: bool) -> None:
    runs = Runs(monkeypatch, tmp_path)
    assert play(runs, SCENARIOS[name], approve=approve) == (APPROVING[name] if approve else commenting(name))


@pytest.mark.parametrize(
    ("name", "before", "after"),
    [
        ("draft again", REQUESTED, REQUESTED),
        ("draft again", GOOD, WAITING),
        ("draft again", (checks.RED, checks.UNUSABLE), WAITING),
        ("draft again", checks.PUBLISHING[:2], WAITING),
        ("fork without a command", NOT_REVIEWED, NOT_REVIEWED),
        ("closed", GOOD, GOOD),
        # It does not look at the check. The gate has done so, when the commit came.
        ("cancelled", NOT_REVIEWED, NOT_REVIEWED),
        ("cancelled", GOOD, GOOD),
        # A late run only starts one.
        ("outdated", NOT_REVIEWED, NOT_REVIEWED),
        ("outdated", GOOD, WAITING),
        ("fork moved on", REQUESTED, REQUESTED),
        ("failed", WAITING, NOT_REVIEWED),
        ("paused", NOT_REVIEWED, (checks.RED, "Paused")),
    ],
)
def test_check_that_is_there_already(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, before: tuple[str, str], after: tuple[str, str]
) -> None:
    runs = Runs(monkeypatch, tmp_path)
    assert play(runs, SCENARIOS[name], approve=True, check=before) == replace(APPROVING[name], check=after)


@pytest.mark.parametrize(
    ("job", "live", "headline", "check"),
    [
        (Job(meta=META, answer=NITS), {"head": B}, f"{MERGE}, with remarks", GOOD),
        (Job(meta=META, answer=CLEAN), {"head": C}, None, WAITING),
        (Job(meta=meta(bundle.TOO_LARGE)), {"head": B}, "⚠️ Not reviewed: bbbbbbb", NOT_REVIEWED),
        (Job(None, result="failure"), {"head": B}, "⚠️ Not reviewed", NOT_REVIEWED),
        (FAILED, {"head": C}, None, WAITING),
        (Job(planned(start.NOTHING_TO_DO)), {"head": B, "draft": True}, None, NO_CHECK),
    ],
)
def test_first_round(  # noqa: PLR0913, PLR0917
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, job: Job, live: dict[str, Any], headline: str | None, check: tuple[str, str]
) -> None:
    """Without a round before, there is no summary to fall back on."""
    runs = Runs(monkeypatch, tmp_path)
    runs.push(live.pop("head"), **live)
    runs.finish(job.plan, job.meta, job.answer, result=job.result)
    found = [note["body"] for note in runs.github.comments if '"kind": "ledger"' in note["body"]]
    assert [body.splitlines()[0].removeprefix("### ") for body in found] == ([headline] if headline else [])
    title = runs.github.checks[-1]["output"]["title"] if runs.github.checks else ""
    assert (runs.check, title) == check


def constants(module: ModuleType) -> set[str]:
    """The texts that a module defines itself."""
    tree = ast.parse(Path(str(module.__file__)).read_text(encoding="utf-8"))
    names = {target.id for item in tree.body if isinstance(item, ast.Assign) for target in item.targets if isinstance(target, ast.Name)}
    names = {name for name in names if not name.endswith("_PART")} - OTHER
    return {value for name in names if isinstance(value := getattr(module, name), str)}


def test_every_status_has_a_scenario() -> None:
    """A new constant in one of these modules is a status, or belongs in OTHER."""
    assert (constants(start), constants(bundle)) == (set(PLANS), set(BUNDLES))
    for status, names in PLANS.items():
        for name in names:
            plan = SCENARIOS[name].job.plan
            assert (name, plan and plan.status) == (name, status)
    for status, names in BUNDLES.items():
        for name in names:
            about = SCENARIOS[name].job.meta
            assert (name, about and about.status) == (name, status)


def test_every_scenario_is_in_the_table() -> None:
    text = (Path(__file__).resolve().parents[2] / "docs/internal/wiring.md").read_text(encoding="utf-8")
    table = text.partition("\n## States of a round\n")[2].partition("\n## ")[0]
    assert re.findall(r"^\| \*\*(.+?)\*\* \|", table, flags=re.MULTILINE) == list(SCENARIOS)
