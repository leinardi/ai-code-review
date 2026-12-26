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
"""Pull requests without an automatic review: by a label, by the title, and after enough rounds."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_recovery import CLEAN, META, WRONG, A, B, Runs
from test_run_bundle import SETTINGS, Round

from fakes import APP, BASIS, FORK, OWNER, REPO, FakeGitHub, pull
from reviewer import bundle, checks, cli, gate, notes, publish, records, settings, start
from reviewer.bundle import Meta
from reviewer.command import Options
from reviewer.identity import Identity
from reviewer.settings import FILE
from reviewer.skipping import Skip

SKIP = Skip(("No-Review",), ("WIP", "[draft]"))
LABEL = {"labels": [{"name": "no-review"}]}


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Runs:
    found = Runs(monkeypatch, tmp_path)
    found.github.files[FILE] = json.dumps({"approve": True, "skip": {"labels": ["No-Review"], "titles": ["WIP"]}})
    return found


@pytest.mark.parametrize(
    ("title", "is_skipped"),
    [
        ("WIP: x", True),
        ("[wip] x", True),
        ("x (Wip)", True),
        ("swipe", False),
        ("wip_x", False),
        ("[Draft] x", True),
        ("draft", False),
        ("", False),
        ("[DRAFT]x", True),
    ],
)
def test_title(title: str, is_skipped: bool) -> None:
    assert bool(SKIP.reason({"title": title, "labels": []})) == is_skipped


def test_label_is_the_whole_name() -> None:
    assert SKIP.reason({"title": "x", "labels": [{"name": "a"}, {"name": "NO-review"}]}) == "it has the label `No-Review`"
    assert SKIP.reason({"title": "x", "labels": [{"name": "no-review-needed"}]}) == ""


def decide(action: str, skip: Skip = SKIP, **more: Any) -> bool:
    changes: dict[str, Any] = {name: more.pop(name) for name in ("changes", "label") if name in more}
    more.setdefault("title", "x")
    event: dict[str, Any] = {"action": action, "pull_request": pull(**more), "sender": {"login": OWNER, "type": "User"}, **changes}
    known = gate.Settings(REPO, APP, frozenset(), skip)
    return gate.decide(FakeGitHub(), known, "pull_request_target", event).run


def test_review_starts_when_the_reason_goes_away() -> None:
    assert decide("unlabeled", label={"name": "no-review"})
    assert not decide("unlabeled", label={"name": "bug"})
    assert not decide("unlabeled", Skip(), label={"name": "no-review"})
    # The label itself can be deleted.
    assert [decide("unlabeled"), decide("unlabeled", label=None), decide("unlabeled", Skip())] == [True, True, False]
    assert not decide("unlabeled", label={"name": "no-review"}, draft=True)
    assert not decide("unlabeled", label={"name": "no-review"}, repo=FORK)
    assert decide("edited", changes={"title": {"from": "WIP: x"}})
    assert not decide("edited", changes={"title": {"from": "y"}})
    assert not decide("edited", changes={"title": {"from": "WIP: x"}}, title="wip x")
    assert not decide("edited", changes={"body": {"from": "WIP: x"}})
    assert decide("edited", changes={"base": {"ref": {"from": "dev"}}}, title="WIP: x")


def plan(runs: Runs, action: str = "synchronize") -> start.Plan:
    known = settings.fetch(runs.github)
    request = start.Request("auto", action, 7, 0, "")
    return start.plan(runs.github, REPO, APP, request, known.basis, known.skip)


def finish(runs: Runs, found: start.Plan, meta: Meta | None = None) -> None:
    look = settings.Reader(runs.github)
    known = look()
    context = publish.Context(runs.github, REPO, APP, runs.request(0), known, look)
    publish.publish(context, publish.Job("success", found, meta, None, ""))


@pytest.mark.parametrize("action", ["opened", "reopened", "synchronize", "ready_for_review", "edited", "unlabeled"])
@pytest.mark.parametrize("more", [LABEL, {"title": "WIP: x"}])
def test_every_automatic_trigger(runs: Runs, action: str, more: dict[str, Any]) -> None:
    runs.push(A, **more)
    assert plan(runs, action).status == start.SKIPPED
    # An event that has just cancelled the run of a command serves it.
    runs.ask(50)
    found = plan(runs, action)
    assert (found.status, found.command, found.is_asked) == (start.RUN, 50, True)
    assert start.Plan.read(found.as_dict()) == found


def test_skipped_version_is_red_with_the_reason(runs: Runs) -> None:
    runs.push(A, **LABEL)
    finish(runs, plan(runs))
    assert (runs.check, runs.github.checks[0]["output"]["title"], runs.github.comments, runs.states) == (checks.RED, "Skipped", [], [])
    assert "it has the label `No-Review`" in runs.github.checks[0]["output"]["summary"]


def test_without_approvals_nothing_happens(runs: Runs) -> None:
    runs.github.files[FILE] = '{"skip": {"titles": ["WIP"]}}'
    runs.push(A, title="WIP")
    finish(runs, plan(runs))
    assert (runs.github.checks, runs.github.comments) == ([], [])


def test_reviewed_version_stays_reviewed(runs: Runs) -> None:
    runs.publish(CLEAN)
    runs.push(A, **LABEL)
    assert plan(runs).status == start.NOTHING_TO_DO
    finish(runs, plan(runs))
    assert (runs.states, runs.check) == (["APPROVED"], checks.GREEN)


@pytest.mark.parametrize("is_label_gone", [True, False])
def test_review_that_finishes_before_a_late_skipped_run(runs: Runs, is_label_gone: bool) -> None:
    """After the label is gone an automatic one, and with it one that somebody asked for."""
    runs.push(A, **LABEL)
    late = plan(runs)
    if is_label_gone:
        runs.push(A)
    runs.publish(CLEAN, command=0 if is_label_gone else runs.ask(50))
    assert (runs.states, runs.check) == (["APPROVED"], checks.GREEN)
    finish(runs, late)
    assert (runs.states, runs.check) == (["APPROVED"], checks.GREEN)


def test_label_that_is_gone_is_no_reason_any_more(runs: Runs) -> None:
    runs.push(A, **LABEL)
    late = plan(runs)
    runs.push(A)
    finish(runs, late)
    assert (runs.check, runs.github.checks[0]["output"]["title"]) == (checks.PENDING, "Not reviewed yet")


def test_earlier_approval_does_not_count_when_it_is_gone(runs: Runs) -> None:
    runs.publish(CLEAN)
    runs.github.reviews[0]["state"] = "DISMISSED"
    runs.push(A, **LABEL)
    found = plan(runs)
    assert found.status == start.SKIPPED
    finish(runs, found)
    assert runs.check == checks.RED


def test_steps_use_the_rules(runs: Runs, tmp_path: Path) -> None:
    """The gate and the start of the review job, as the workflow calls them."""
    runs.push(A, **LABEL)
    known = settings.fetch(runs.github)
    event = {"action": "unlabeled", "pull_request": pull(), "label": {"name": "no-review"}, "sender": {"login": OWNER, "type": "User"}}
    (tmp_path / "event.json").write_text(json.dumps(event), encoding="utf-8")
    values = {"SETTINGS": json.dumps(known.as_dict()), "HAS_CHECKS": "true", "GITHUB_EVENT_NAME": "pull_request_target"}
    values |= {"GITHUB_EVENT_PATH": str(tmp_path / "event.json"), "REQUEST": json.dumps(runs.request(0).__dict__)}
    for name, value in values.items():
        runs.monkeypatch.setenv(name, value)
    assert cli.main(["gate"]) == 0
    assert "run=true\n" in runs.output.read_text(encoding="utf-8")
    assert cli.main(["start"]) == 0
    assert "status=skipped\n" in runs.output.read_text(encoding="utf-8")


@pytest.mark.parametrize("approve", [True, False])
def test_reaction_to_an_older_version_goes(runs: Runs, approve: bool) -> None:
    runs.github.files[FILE] = json.dumps({"approve": approve, "skip": {"titles": ["WIP"]}})
    runs.publish(CLEAN)
    assert [item["content"] for item in runs.github.reactions] == ["+1"]
    finish(runs, start.Plan(start.SKIPPED, "x", Identity(A, "main", "m" * 40)))
    assert [item["content"] for item in runs.github.reactions] == ["+1"]
    runs.push(B, title="WIP")
    finish(runs, start.Plan(start.SKIPPED, "x", Identity(B, "main", "m" * 40)))
    assert runs.github.reactions == []


def test_app_never_closes_the_command_of_a_person(runs: Runs) -> None:
    """The gate of that one was slow, so nobody knew it when this run was planned."""
    queue(runs, 60)
    queue(runs, 80)
    late = plan(runs)
    runs.ask(70)
    finish(runs, late, PAUSE)
    assert is_open(runs) == {60: False, 70: True, 80: False}


def test_skip_closes_all_of_the_apps_own(runs: Runs) -> None:
    queue(runs, 60)
    queue(runs, 61)
    runs.push(A, **LABEL)
    finish(runs, plan(runs))
    assert is_open(runs) == {60: False, 61: False}


def queue(runs: Runs, number: int = 60) -> None:
    """As the gate records a comment of the App itself."""
    records.write(runs.github, 7, runs.notes, records.Command(number, Options(), None, is_own=True))


def is_open(runs: Runs) -> dict[int, bool]:
    return {record.command: record.is_open for record in records.of(runs.notes)}


def test_command_of_the_app_overrides_no_label(runs: Runs) -> None:
    queue(runs)
    assert (plan(runs).status, plan(runs).command, plan(runs).is_asked) == (start.RUN, 60, False)
    runs.push(A, **LABEL)
    found = plan(runs)
    assert (found.status, found.command) == (start.SKIPPED, 60)
    finish(runs, found)
    assert is_open(runs) == {60: False}
    assert any("Not reviewed: it has the label" in note["body"] for note in runs.github.comments)


def test_command_of_the_app_reviews_no_draft(runs: Runs) -> None:
    queue(runs)
    runs.push(A, draft=True)
    found = plan(runs, "created")
    assert (found.status, found.reason, found.command) == (start.SKIPPED, "it is a draft", 60)
    finish(runs, found)
    assert (is_open(runs), runs.states, runs.check) == ({60: False}, [], checks.PENDING)
    assert any(note["body"].startswith("Not reviewed: it is a draft.") for note in runs.github.comments)
    # A person can have one.
    runs.ask(70)
    assert (plan(runs, "created").status, plan(runs, "created").command) == (start.RUN, 70)


@pytest.mark.parametrize("person", [50, 70])
def test_command_of_a_person_counts_before_it(runs: Runs, person: int) -> None:
    queue(runs)
    runs.ask(person)
    runs.push(A, **LABEL)
    found = plan(runs)
    assert (found.status, found.command, found.is_asked) == (start.RUN, person, True)
    runs.publish(CLEAN, command=person)
    assert is_open(runs) == {60: False, person: False}


def test_record_of_the_app_stays_its_own(runs: Runs) -> None:
    body = notes.hide({"kind": notes.QUEUED})
    comment = {"id": 60, "body": f"/review\n\n{body}", "user": {"login": f"{APP}[bot]", "type": "Bot"}}
    event = {"action": "created", "comment": comment, "issue": {"number": 7, "pull_request": {}}}
    known = gate.Settings(REPO, APP, frozenset())
    # The gate can run twice for it.
    assert [gate.decide(runs.github, known, "issue_comment", event).is_own for _ in range(2)] == [True, True]
    [record] = records.of(runs.notes)
    assert record.is_own
    records.close(runs.github, record, "x")
    assert records.of(runs.notes)[0].is_own


@pytest.mark.parametrize("why", ["label", "pause", "nothing"])
def test_reconcile_queues_no_unwanted_review(runs: Runs, why: str) -> None:
    runs.publish(CLEAN)
    runs.github.reviews[0]["state"] = "DISMISSED"
    runs.push(B, **(LABEL if why == "label" else {}))
    if why == "pause":
        runs.github.files[FILE] = '{"approve": true, "review": {"pause-after": 1}}'
    look = settings.Reader(runs.github)
    publish.reconcile(publish.Context(runs.github, REPO, APP, runs.request(0), look(), look), may_review=True)
    assert any(note["body"].startswith("/review") for note in runs.github.comments) == (why == "nothing")
    assert runs.check == (checks.PENDING if why == "nothing" else checks.RED)
    texts = {"label": "it has the label", "pause": "pause after 1 round. Comment `/review` for one more.", "nothing": "There is no finished review"}
    assert texts[why] in runs.github.checks[-1]["output"]["summary"]


@pytest.fixture
def rounds(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Round:
    return Round(monkeypatch, tmp_path)


@pytest.mark.parametrize("approve", [True, False])
def test_pause_after_enough_rounds(rounds: Round, approve: bool) -> None:
    rounds.reviewed(checked=rounds.first)
    # A rebase or an amended message without news needs no review, so it is no matter of the pause.
    assert rounds.run(rounds.change.base, approve=approve, pause_after=1)["meta"]["status"] == bundle.UNCHANGED
    rounds.change.repo.commit({"b.txt": "x\n"})
    done = rounds.run(rounds.change.base, approve=approve, pause_after=1)
    assert (done["meta"]["status"], done["meta"]["rounds"], done["data"]) == (bundle.PAUSED, 1, [])
    assert rounds.run(rounds.change.base, approve=approve, pause_after=2)["meta"]["status"] == bundle.REVIEW
    assert rounds.run(rounds.change.base, approve=approve, pause_after=0)["meta"]["status"] == bundle.REVIEW
    assert rounds.run(rounds.change.base, approve=approve, pause_after=1, command=50)["meta"]["status"] == bundle.REVIEW
    # The App's own command is no wish of a person.
    done = rounds.run(rounds.change.base, approve=approve, pause_after=1, command=60, is_asked=False)
    assert done["meta"]["status"] == bundle.PAUSED


def test_pause_counts_the_rounds_of_a_lost_summary(rounds: Round) -> None:
    data = {"kind": notes.RESULT, "outcome": notes.REVIEWED, "round": 2, "result": "approve", **rounds.first.as_dict()}
    rounds.github.write(rounds.github.reviews, notes.hide(data), state="APPROVED", pr=7)
    rounds.change.repo.commit({"b.txt": "x\n"})
    assert rounds.run(rounds.change.base, approve=True, pause_after=2)["meta"]["status"] == bundle.PAUSED
    assert rounds.run(rounds.change.base, approve=True, pause_after=3)["meta"]["status"] == bundle.REVIEW


def test_reconcile_counts_the_rounds_of_a_lost_summary(runs: Runs) -> None:
    runs.github.files[FILE] = '{"approve": true, "review": {"pause-after": 1}}'
    runs.publish(CLEAN)
    runs.delete_summary()
    runs.push(B)
    publish.reconcile(runs.context(), may_review=True)
    assert (runs.check, runs.github.checks[-1]["output"]["title"], runs.github.comments) == (checks.RED, "Paused", [])


def test_files_that_need_no_review_do_not_pause(rounds: Round) -> None:
    known: dict[str, Any] = {"exclude": ("art/**",), "approvable": ("art/**",), "pause_after": 1}
    rounds.change.repo.git("reset", "--quiet", "--hard", "main-line")
    rounds.change.reviewed = rounds.change.repo.commit({"art/a": "x\n"})
    basis = settings.Settings(exclude=("art/**",), approvable=("art/**",)).basis
    rounds.reviewed(checked=rounds.first, basis=basis)
    # Something is new for the App's own command, whatever that is.
    assert rounds.run(rounds.change.base, approve=True, command=60, is_asked=False, **known)["meta"]["status"] == bundle.EXEMPT
    rounds.change.repo.commit({"art/b": "x\n"})
    assert rounds.run(rounds.change.base, approve=True, **known)["meta"]["status"] == bundle.EXEMPT
    assert SETTINGS.pause_after == 0


PAUSE = Meta(bundle.PAUSED, 0, 0, rounds=2, basis=BASIS)


def test_paused_version_gets_a_notice(runs: Runs) -> None:
    runs.publish(CLEAN)
    runs.push(B)
    queue(runs)
    finish(runs, plan(runs), PAUSE)
    text = runs.github.summary
    assert text.startswith("### ⚠️ Paused: bbbbbbb is not reviewed\n\nThe automatic reviews pause after 2 rounds. Comment `/review` for one more.")
    assert "#### Last review, of `aaaaaaa`" in text
    assert (runs.check, is_open(runs)) == (checks.RED, {60: False})
    # That is what /review is for.
    runs.publish(CLEAN, command=runs.ask(70))
    assert (runs.states[-1], runs.check, "Paused" in runs.github.summary) == ("APPROVED", checks.GREEN, False)


def test_check_of_a_paused_version_says_so_whoever_sets_it(runs: Runs) -> None:
    runs.github.files[FILE] = '{"approve": true, "review": {"pause-after": 1}}'
    runs.publish(CLEAN)
    runs.push(B)
    finish(runs, plan(runs), replace(PAUSE, rounds=1))
    published = runs.github.checks[-1]["output"]
    assert (runs.check, published["title"]) == (checks.RED, "Paused")
    assert "pause after 1 round. Comment `/review` for one more." in published["summary"]
    runs.reconcile()
    assert (runs.check, runs.github.checks[-1]["output"]) == (checks.RED, published)


@pytest.mark.parametrize("is_pushed", [True, False])
def test_late_paused_run_says_nothing(runs: Runs, is_pushed: bool) -> None:
    late = plan(runs)
    if is_pushed:
        runs.push(B)
    runs.publish(CLEAN, command=runs.ask(50))
    finish(runs, late, PAUSE)
    assert (runs.states, runs.check, "Paused" in runs.github.summary) == (["APPROVED"], checks.GREEN, False)


def test_late_pause_with_a_lost_approval_is_not_green(runs: Runs) -> None:
    runs.publish(CLEAN)
    runs.github.reviews[0]["state"] = "DISMISSED"
    runs.github.checks.clear()
    finish(runs, start.Plan(start.RUN, "", Identity(A, "main", "m" * 40)), PAUSE)
    assert runs.check == checks.PENDING


def test_paused_version_with_findings_stays_red(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.push(B)
    finish(runs, start.Plan(start.RUN, "", Identity(B, "main", "m" * 40)), PAUSE)
    assert (runs.check, META.status) == (checks.RED, bundle.REVIEW)
