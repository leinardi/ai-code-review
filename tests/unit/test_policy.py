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
"""What counts when the settings change, break or cannot be read while pull requests are open."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_recovery import CLEAN, META, WRONG, A, B, Ended, Runs

from fakes import APP, APPROVING, BASIS, FORK, OWNER, REPO, pull
from reviewer import bundle, checks, cli, identity, ledger, notes, publish, settings, start, verdict
from reviewer.bundle import Meta
from reviewer.github import GitHubError
from reviewer.identity import Identity
from reviewer.settings import FILE

BROKEN = json.dumps({"approve": True, "exclud": []})
# Valid too, but it wants more reviewed.
STRICTER = json.dumps({"approve": True, "exclude": ["!**/*.lock"]})
SKIPPED = Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A)


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Runs:
    return Runs(monkeypatch, tmp_path)


def gate(runs: Runs, action: str = "reopened", *, has_checks: bool = True, **more: Any) -> int:
    """The gate job for an event of the pull request."""
    event = {"action": action, "pull_request": runs.github.pulls[7], "sender": {"login": OWNER, "type": "User"}, **more}
    path = runs.output.with_name("event.json")
    path.write_text(json.dumps(event), encoding="utf-8")
    known = settings.fetch(runs.github)
    values = {"GITHUB_EVENT_PATH": str(path), "GITHUB_EVENT_NAME": "pull_request_target", "SETTINGS": json.dumps(known.as_dict())}
    for name, value in {**values, "HAS_CHECKS": "true" if has_checks else "false"}.items():
        runs.monkeypatch.setenv(name, value)
    return cli.run_gate()


def approved(runs: Runs) -> None:
    runs.publish(CLEAN)
    assert (runs.states, runs.check) == (["APPROVED"], checks.GREEN)


def test_broken_file_turns_a_green_check_red_until_it_is_repaired(runs: Runs) -> None:
    approved(runs)
    runs.github.files[FILE] = BROKEN
    assert gate(runs) == 0
    assert runs.check == checks.RED
    assert "exclud: there is no such setting" in runs.github.checks[0]["output"]["summary"]
    runs.publish(None)
    assert runs.check == checks.RED
    runs.github.files[FILE] = APPROVING
    # Exactly this version was reviewed under exactly these settings.
    runs.publish(None)
    assert (runs.states, runs.check) == (["APPROVED"], checks.GREEN)


def test_closed_with_its_target_branch(runs: Runs, monkeypatch: pytest.MonkeyPatch) -> None:
    """Deleting the target branch closes a pull request, and then GitHub cannot compare it any more."""
    approved(runs)
    runs.push(A, state="closed")

    def fail(*_: Any) -> None:
        raise GitHubError(404, "Not Found")

    monkeypatch.setattr(identity, "of", fail)
    assert gate(runs, "closed") == 0


def test_file_that_cannot_be_fetched_turns_it_red_until_somebody_can(runs: Runs) -> None:
    approved(runs)
    runs.github.outage = 502
    # No review, and a job to repeat.
    runs.output.unlink()
    assert gate(runs) == 1
    assert not runs.output.exists()
    assert runs.check == checks.RED
    assert runs.publish(None) == 1
    assert runs.check == checks.RED
    # An older run that can read the file decides for itself.
    runs.github.outage = 0
    assert runs.publish(None) == 0
    assert (runs.states, runs.check) == (["APPROVED"], checks.GREEN)


@pytest.mark.parametrize("has_checks", [True, False])
@pytest.mark.parametrize("why", ["broken", "outage"])
def test_outdated_approval_goes_whatever_the_settings_are(runs: Runs, why: str, has_checks: bool) -> None:
    approved(runs)
    runs.push(A, base="dev")
    if why == "broken":
        runs.github.files[FILE] = BROKEN
    else:
        runs.github.outage = 502
    before = len(runs.github.checks)
    gate(runs, "edited", has_checks=has_checks, changes={"base": {"ref": {"from": "main"}}})
    assert runs.states == ["DISMISSED"]
    # An App without checks sets none, and without the file nobody knows whether one is wanted.
    assert (len(runs.github.checks) > before) == (has_checks and why == "broken")


def test_publish_without_checks_sets_none(runs: Runs) -> None:
    runs.github.files[FILE] = BROKEN
    runs.github.rules = {}
    look = settings.Reader(runs.github)
    context = publish.Context(runs.github, REPO, APP, runs.request(0), look(), look, has_checks=False)
    plan = start.plan(runs.github, REPO, APP, runs.request(0))
    meta = replace(META, problems=look().problems)
    assert publish.publish(context, publish.Job("success", plan, meta, CLEAN, ""))
    assert (runs.states, runs.github.checks) == ([], [])
    publish.reconcile(context, may_review=True)
    assert runs.github.checks == []


def test_review_under_a_broken_file_is_advice(runs: Runs) -> None:
    runs.github.files[FILE] = BROKEN
    runs.publish(WRONG, meta=replace(META, problems=("exclud: there is no such setting",)))
    assert runs.states == ["COMMENTED"]
    assert "cannot be used as they are" in runs.github.summary
    assert "> - `exclud: there is no such setting`" in runs.github.summary
    assert ([entry.title for entry in runs.record.open], runs.record.checked) == (["Bug"], None)
    assert runs.check == checks.RED


def change(runs: Runs, text: str) -> None:
    runs.github.files[FILE] = text


def is_green(runs: Runs) -> Callable[[str], bool]:
    return lambda path: "check-runs" in path and runs.check == checks.GREEN


@pytest.mark.parametrize("text", [BROKEN, STRICTER, '{"approve": false}'])
@pytest.mark.parametrize("when", ["before", "after the approval", "after the check"])
def test_older_run_cannot_approve_under_newer_settings(runs: Runs, when: str, text: str) -> None:
    """The review has started with settings that were fine then."""
    moments = {"after the approval": lambda path: path.endswith("/reviews"), "after the check": is_green(runs)}
    if when == "before":
        change(runs, text)
        if text == BROKEN:
            gate(runs)
    else:
        runs.github.on_write = lambda path: change(runs, text) if moments[when](path) else None
    runs.publish(CLEAN)
    assert "APPROVED" not in runs.states
    assert runs.check != checks.GREEN
    # The other way round, too.
    gate(runs)
    assert runs.check != checks.GREEN


@pytest.mark.parametrize("text", [BROKEN, STRICTER])
@pytest.mark.parametrize("when", ["before", "after the check"])
def test_reconcile_asks_for_the_settings_too(runs: Runs, when: str, text: str) -> None:
    approved(runs)
    runs.github.checks[0]["conclusion"] = checks.RED
    if when == "before":
        change(runs, text)
    else:
        runs.github.on_write = lambda path: change(runs, text) if is_green(runs)(path) else None
    runs.reconcile()
    # An approval from before is taken back only when it has been relied on under other settings.
    expected = checks.PENDING if text == STRICTER else checks.RED
    assert (runs.states, runs.check) == (["APPROVED" if when == "before" else "DISMISSED"], expected)


def test_reconcile_with_approvals_off_does_nothing(runs: Runs) -> None:
    approved(runs)
    change(runs, "{}")
    runs.github.checks[0]["conclusion"] = checks.RED
    before = len(runs.github.comments)
    runs.reconcile()
    assert (runs.check, len(runs.github.comments)) == (checks.RED, before)


def test_older_run_after_an_outage_decides_only_under_the_same_settings(runs: Runs) -> None:
    approved(runs)
    runs.github.outage = 502
    gate(runs)
    runs.github.outage = 0
    change(runs, STRICTER)
    runs.publish(CLEAN)
    # No second approval, and the check that a merge needs waits for a review: the settings can be used again.
    assert (runs.states, runs.check) == (["APPROVED"], checks.PENDING)


def test_outage_in_the_middle_of_publish(runs: Runs) -> None:
    def fail(path: str) -> None:
        if path.endswith("/reviews"):
            runs.github.outage = 502

    runs.github.on_write = fail
    assert runs.publish(CLEAN) == 1
    assert (runs.states, runs.check) == (["DISMISSED"], checks.RED)
    runs.github.on_write = lambda path: None
    runs.github.outage = 0
    # The same job again: the round is there, and only its approval is missing.
    plan = start.Plan(start.RUN, "", runs.record.reviewed)
    look = settings.Reader(runs.github)
    context = publish.Context(runs.github, REPO, APP, runs.request(0), look(), look)
    publish.publish(context, publish.Job("success", plan, META, CLEAN, ""))
    assert (runs.states, runs.check) == (["DISMISSED", "APPROVED"], checks.GREEN)


def repaired(runs: Runs, text: str = APPROVING) -> None:
    """Nothing but a new review gives an approval now."""
    change(runs, text)
    look = settings.Reader(runs.github)
    basis = look().basis
    assert not checks.settle(runs.github, REPO, APP, 7, look)
    assert runs.check != checks.GREEN
    assert runs.record.newest(basis) is runs.record.last(runs.record.reviewed, basis) is None
    plan = start.plan(runs.github, REPO, APP, runs.request(0), basis)
    assert plan.status == start.RUN
    before = runs.states
    runs.reconcile()
    assert (runs.states, runs.check) == (before, checks.PENDING)
    # A rebase without news carries nothing over.
    runs.push(B)
    runs.publish(None, meta=replace(SKIPPED, basis=basis))
    assert ("APPROVED" in runs.states, runs.check == checks.GREEN) == (False, False)


def test_advice_is_no_basis_after_the_repair(runs: Runs) -> None:
    change(runs, BROKEN)
    runs.publish(CLEAN, meta=replace(META, problems=("x",)))
    assert runs.record.result == verdict.CLEAN
    repaired(runs)


def test_interrupted_advice_is_none_either(runs: Runs) -> None:
    change(runs, BROKEN)
    runs.publish_until(lambda path: path.endswith("/reviews"), WRONG)
    assert runs.record.is_pending
    change(runs, APPROVING)
    runs.publish(None)
    # The job had no word about the mistake in its answer, but it read the settings itself.
    assert (runs.record.is_pending, "APPROVED" in runs.states, runs.check) == (False, False, checks.RED)


def test_exclusion_that_is_taken_away_needs_a_new_review(runs: Runs) -> None:
    runs.publish(CLEAN)
    # Nothing starts by itself: the old result stays until the next run.
    change(runs, STRICTER)
    assert (runs.states, runs.check) == (["APPROVED"], checks.GREEN)
    assert runs.record.valid(settings.fetch(runs.github).basis) is None
    plan = start.plan(runs.github, REPO, APP, runs.request(0), settings.fetch(runs.github).basis)
    assert plan.status == start.RUN
    runs.publish(CLEAN, meta=replace(META, basis=settings.fetch(runs.github).basis))
    assert (runs.states[-1], runs.check) == ("APPROVED", checks.GREEN)


def test_record_of_v0_8_0_has_no_basis(runs: Runs) -> None:
    now = Identity(A, "main", "m" * 40)
    data = {name: value for name, value in ledger.finished(ledger.Ledger(1, now, verdict.CLEAN, checked=now)).items() if name != "basis"}
    runs.github.write(runs.github.comments, notes.hide(data))
    assert runs.record.checked == now
    repaired(runs)


def test_older_valid_round_does_not_count_after_a_later_one(runs: Runs) -> None:
    approved(runs)
    change(runs, BROKEN)
    runs.publish(CLEAN, command=runs.ask(50), meta=replace(META, problems=("x",)))
    assert (runs.states, runs.check) == (["DISMISSED"], checks.RED)
    repaired(runs)


def test_change_that_breaks_the_settings_is_refused(runs: Runs) -> None:
    """Whatever Claude thinks of it."""
    runs.publish(CLEAN, meta=replace(META, wrong_settings=("exclud: there is no such setting",)))
    assert (runs.states, runs.check) == (["CHANGES_REQUESTED"], checks.RED)
    assert "This pull request brings mistakes into `.ai-code-review.yaml`" in runs.github.summary
    runs.push(B)
    runs.publish(CLEAN)
    assert (runs.states[-1], runs.check) == ("APPROVED", checks.GREEN)


@pytest.mark.parametrize("status", [bundle.TOO_LARGE, bundle.NOTHING])
def test_it_is_said_without_a_review_too(runs: Runs, status: str) -> None:
    runs.publish(None, meta=Meta(status, 5000, 4000, 9, wrong_settings=("exclud: there is no such setting",)))
    assert "> - `exclud: there is no such setting`" in runs.github.summary
    assert runs.check == checks.RED


@pytest.mark.parametrize("status", [bundle.TOO_LARGE, bundle.NOTHING])
def test_notice_names_mistakes_on_the_default_branch(runs: Runs, status: str) -> None:
    """The limit in the notice can be there only because the one in the file was wrong."""
    change(runs, '{"approve": false, "review": {"max-changed-lines": "10000"}}')
    problems = settings.fetch(runs.github).problems
    runs.publish(None, meta=Meta(status, 6000, 4000, 9, problems=problems))
    assert problems
    assert "Mistakes in `.ai-code-review.yaml` on the default branch" in runs.github.summary
    assert f"> - `{problems[0]}`" in runs.github.summary


def test_only_a_look_can_turn_a_check_green() -> None:
    source = Path(checks.__file__).read_text(encoding="utf-8")
    assert source.count("(GREEN,") == 1
    assert "(GREEN," in source.partition("def _turn_green(")[2].partition("\ndef ")[0]
    others = [
        path for path in Path(checks.__file__).parent.glob("*.py") if path.name != "checks.py" and "checks.GREEN" in path.read_text(encoding="utf-8")
    ]
    assert others == []


@pytest.mark.parametrize("is_back", [False, True])
def test_event_takes_back_a_check_from_other_settings(runs: Runs, is_back: bool) -> None:
    """A fork starts no review by itself, so nothing else would."""
    approved(runs)
    if is_back:
        runs.push(B, repo=FORK)
        gate(runs, "synchronize", before=A)
    runs.push(A, repo=FORK)
    change(runs, STRICTER)
    gate(runs, "synchronize" if is_back else "reopened", before=B)
    assert runs.check == checks.PENDING


@pytest.mark.parametrize("why", ["broken", "outage"])
def test_gate_that_can_read_again_has_the_check_looked_at(runs: Runs, why: str) -> None:
    approved(runs)
    runs.push(A, repo=FORK)
    if why == "broken":
        change(runs, BROKEN)
    else:
        runs.github.outage = 502
    gate(runs)
    assert runs.check == checks.RED
    change(runs, APPROVING)
    runs.github.outage = 0
    runs.output.unlink(missing_ok=True)
    assert gate(runs) == 0
    assert "\nunshared=7\n" in runs.output.read_text(encoding="utf-8")
    runs.reconcile()
    assert runs.check == checks.GREEN
    runs.output.unlink()
    gate(runs)
    assert "\nunshared=\n" in runs.output.read_text(encoding="utf-8")


def test_outage_makes_no_check_where_there_was_none(runs: Runs) -> None:
    del runs.github.files[FILE]
    runs.github.outage = 502
    gate(runs)
    runs.publish(None)
    assert runs.github.checks == []


def job(runs: Runs, meta: Meta, reviewed: Identity | None) -> None:
    """The publish job of an automatic review, whatever the settings are by now."""
    look = settings.Reader(runs.github)
    context = publish.Context(runs.github, REPO, APP, runs.request(0), look(), look)
    publish.publish(context, publish.Job("success", start.Plan(start.RUN, "", reviewed), meta, WRONG, ""))


def test_finished_review_is_not_taken_for_an_older_one(runs: Runs) -> None:
    approved(runs)
    change(runs, STRICTER)
    basis, plan = settings.fetch(runs.github).basis, runs.plan()
    change(runs, BROKEN)
    job(runs, replace(META, basis=basis), plan.identity)
    assert (runs.states, [entry.title for entry in runs.record.open]) == (["DISMISSED", "COMMENTED"], ["Bug"])
    change(runs, APPROVING)
    runs.publish(None)
    assert runs.check == checks.RED


def test_review_is_posted_once_when_the_settings_change(runs: Runs) -> None:
    plan = runs.plan()
    change(runs, STRICTER)

    def end(path: str) -> None:
        if path.endswith("/reviews"):
            raise Ended

    runs.github.on_write = end
    with pytest.raises(Ended):
        job(runs, META, plan.identity)
    runs.github.on_write = lambda path: None
    job(runs, META, plan.identity)
    assert (len(runs.states), len(runs.record.open)) == (1, 1)


def test_review_after_the_repair_counts_under_the_same_basis(runs: Runs) -> None:
    """The dropped key has changed nothing that is left out, but nobody could know that."""
    change(runs, BROKEN)
    runs.publish(CLEAN, meta=replace(META, problems=("x",)))
    change(runs, APPROVING)
    runs.publish(CLEAN)
    assert (runs.states[-1:], runs.check) == (["APPROVED"], checks.GREEN)


def test_closed_pull_request_is_left_alone(runs: Runs) -> None:
    approved(runs)
    runs.github.pulls[7] = pull(state="closed")
    change(runs, BROKEN)
    gate(runs, "closed")
    assert runs.check == checks.GREEN
