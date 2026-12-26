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
"""Runs that end too early, records that do not fit, and summaries that people change.

Everything goes through the entry points, with the environment that the actions set.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from fakes import APP, APP_ID, APPROVING, BASIS, OWNER, REPO, RULES, FakeGitHub, pull
from reviewer import (
    acceptance,
    approval,
    bundle,
    checks,
    cli,
    ledger,
    notes,
    publish,
    reactions,
    records,
    render,
    rounds,
    settings,
    start,
    summary,
    verdict,
)
from reviewer.bundle import Meta
from reviewer.command import Options
from reviewer.contract import Account, Answer, Finding
from reviewer.identity import Identity
from reviewer.ledger import Ledger
from reviewer.publish import Context
from reviewer.start import Request

A, B, C, D = "a" * 40, "b" * 40, "c" * 40, "d" * 40
NAME = "ai-code-review (main)"
META = Meta(bundle.REVIEW, 10, 100, 2, (), "opus", "medium", basis=BASIS)
BUG = Finding("a.py", 3, 0, "RIGHT", "high", "correctness", "Bug", "It fails.", "Data is lost.", "Do not fail.", None, is_inline=True)
CLEAN = Answer("Fine.", "approve", ())
WRONG = Answer("One.", "request_changes", (BUG,))
# Its hidden form is six times as long.
LONG = "é" * 200
# Not on the diff, so that they start no conversation.
SMALL = tuple(replace(BUG, title=LONG, severity="low", is_inline=False) for _ in range(49))
CLOSED = replace(CLEAN, earlier=(Account("r1.1", "fixed", "Gone."),))


class Ended(Exception):
    """The runner is gone."""


class Runs:
    """The jobs of one pull request, with approvals on."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
        self.monkeypatch = monkeypatch
        self.output = root / "output"
        self.github = FakeGitHub(pull())
        self.github.files[settings.FILE] = APPROVING
        self.protect()
        monkeypatch.setattr(cli, "_api", lambda: self.github)
        for name, value in {"GITHUB_REPOSITORY": REPO, "APP_SLUG": APP, "GITHUB_OUTPUT": str(self.output), "RUN_URL": "https://run.test"}.items():
            monkeypatch.setenv(name, value)

    def protect(self, *, is_safe: bool = True) -> None:
        check = {"context": NAME, "integration_id": APP_ID}
        needed = {"strict_required_status_checks_policy": True, "required_status_checks": [check]}
        rules = [{"type": "pull_request", "parameters": {"dismiss_stale_reviews_on_push": is_safe}}]
        self.github.rules = {"main": [*rules, {"type": "required_status_checks", "parameters": needed}]}

    def push(self, head: str, **changes: Any) -> None:
        self.github.pulls[7] = pull(head=head, **changes)

    def ask(self, number: int) -> int:
        records.write(self.github, 7, self.notes, records.Command(number, Options(), None))
        return number

    @property
    def notes(self) -> list[notes.Note]:
        return notes.load(self.github, REPO, 7, APP)

    def plan(self, command: int = 0) -> start.Plan:
        known = settings.fetch(self.github)
        return start.plan(self.github, REPO, APP, self.request(command), known.basis if known.approve == settings.ON else None)

    @staticmethod
    def request(command: int) -> Request:
        return Request("command" if command else "auto", "created" if command else "synchronize", 7, command, "")

    def publish(self, answer: Answer | None, *, command: int = 0, result: str = "success", meta: Meta = META) -> int:
        """The publish job. Without an answer, it belongs to a run that had nothing to review, or failed."""
        plan = self.plan(command)
        assert answer is None or plan.status == start.RUN
        values = {
            "REQUEST": json.dumps(self.request(command).__dict__),
            "REVIEW_RESULT": result,
            "PLAN": json.dumps(plan.as_dict()),
            "META": json.dumps(meta.as_dict()),
            "ANSWER": json.dumps(answer.as_dict()) if answer else "",
            "LIMIT_RESETS": "",
            "SETTINGS": json.dumps(settings.fetch(self.github).as_dict()),
            "HAS_CHECKS": "true",
        }
        for name, value in values.items():
            self.monkeypatch.setenv(name, value)
        code = cli.run_publish()
        known = ledger.read(self.notes)
        # What the summary says that it shows is what the next job reads.
        assert known is None or summary.digest(self.notes) in ("", acceptance.digest(known))
        return code

    def finish(
        self, plan: start.Plan | None, meta: Meta | None = None, answer: Answer | None = None, *, result: str = "success", target: str = ""
    ) -> bool:
        """A publish job with what its review job has left, however long ago that was."""
        context = self.context(plan.command if plan else 0, target)
        return publish.publish(context, publish.Job(result, plan, meta, answer, "https://run.test"))

    def context(self, command: int = 0, target: str = "") -> Context:
        look = settings.Reader(self.github)
        return Context(self.github, REPO, APP, replace(self.request(command), target=target), look(), look)

    def reconcile(self) -> None:
        for name, value in {
            "PR": "7",
            "MAY_REVIEW": "false",
            "SETTINGS": json.dumps(settings.fetch(self.github).as_dict()),
            "HAS_CHECKS": "true",
        }.items():
            self.monkeypatch.setenv(name, value)
        assert cli.run_reconcile() == 0

    def publish_until(self, is_end: Callable[[str], bool], answer: Answer, *, command: int = 0) -> None:
        """A publish job whose runner ends right after a call that changes something."""

        def look(path: str) -> None:
            if is_end(path):
                raise Ended

        self.github.on_write = look
        with pytest.raises(Ended):
            self.publish(answer, command=command)
        self.github.on_write = lambda path: None

    @property
    def record(self) -> Ledger:
        found = ledger.read(self.notes)
        assert found is not None
        return found

    @property
    def reactions(self) -> list[str]:
        return [item["content"] for item in self.github.reactions]

    @property
    def states(self) -> list[str]:
        return [item["state"] for item in self.github.reviews]

    @property
    def check(self) -> str:
        head = self.github.pulls[7]["head"]["sha"]
        name = approval.check_name(self.github.pulls[7]["base"]["ref"])
        return next(
            (run["conclusion"] or run["status"] for run in reversed(self.github.checks) if run["head_sha"] == head and run["name"] == name), ""
        )

    def edit_summary(self, text: str | None = None) -> None:
        note = next(note for note in self.github.comments if '"kind": "ledger"' in note["body"])
        note["editor"] = self.github.actor(OWNER, "User")
        note["body"] = note["body"] if text is None else text

    def delete_summary(self) -> None:
        self.github.comments = [note for note in self.github.comments if '"kind": "ledger"' not in note["body"]]


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Runs:
    return Runs(monkeypatch, tmp_path)


def is_summary(path: str) -> bool:
    return path.startswith("issues/") and "comments" in path


def is_review(path: str) -> bool:
    return path.endswith("/reviews")


# Interruptions.


def test_run_that_ends_before_the_review_never_happened(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.push(B)
    runs.publish_until(is_summary, replace(CLOSED, findings=(replace(BUG, title="New"),)))
    [entry] = runs.record.open
    assert (entry.id, entry.is_blocking, entry.note, entry.text) == (
        "r1.1",
        True,
        "",
        "It fails.\n\nWhy it matters: Data is lost.\n\nFix: Do not fail.",
    )
    assert (runs.record.round, runs.record.reviewed.head, runs.record.result) == (1, A, verdict.CHANGES)
    # The same version is reviewed again, and gets the same number.
    assert runs.plan().status == start.RUN
    runs.publish(CLOSED)
    assert (runs.record.round, runs.record.open, runs.check) == (2, [], checks.GREEN)


def test_first_run_that_ends_before_the_review_leaves_one_summary(runs: Runs) -> None:
    runs.publish_until(is_summary, WRONG)
    assert ledger.read(runs.notes) is None
    assert runs.plan().status == start.RUN
    runs.publish(WRONG)
    assert (len(runs.github.comments), len(runs.github.reviews), runs.record.round) == (1, 1, 1)


def test_run_that_ends_after_the_review_is_finished_without_its_answer(runs: Runs) -> None:
    command = runs.ask(50)
    runs.publish_until(is_review, WRONG, command=command)
    assert "https://github.test/thread-1" not in runs.github.summary
    assert runs.plan().status == start.NOTHING_TO_DO
    assert runs.publish(None) == 0
    assert (runs.record.is_pending, [entry.id for entry in runs.record.open]) == (False, ["r1.1"])
    assert "[Bug](https://github.test/thread-1)" in runs.github.summary
    assert (runs.states, runs.check) == (["CHANGES_REQUESTED"], checks.RED)
    assert not records.of(runs.notes)[0].is_open


def test_cancelled_run_finishes_the_round_and_leaves_a_command_open(runs: Runs) -> None:
    runs.publish_until(is_review, CLEAN)
    command = runs.ask(50)
    assert runs.check == checks.PENDING
    assert runs.publish(None, command=command, result="cancelled") == 0
    assert (runs.record.is_pending, runs.check) == (False, checks.GREEN)
    assert records.of(runs.notes)[0].is_open


def test_cancelled_run_with_nothing_left_behind_changes_nothing(runs: Runs) -> None:
    runs.publish(None, result="cancelled")
    assert runs.github.comments == runs.github.checks == []


# The reaction is the last thing that a run writes, so it is what gets lost first.


@pytest.mark.parametrize("how", ["automatic", "cancelled", "failed command"])
def test_reaction_follows_a_round_that_another_run_has_finished(runs: Runs, how: str) -> None:
    runs.publish(CLEAN)
    runs.push(B)
    runs.publish_until(is_review, WRONG)
    reactions.start(runs.github, 7)
    assert runs.reactions == ["+1", "eyes"]
    command = runs.ask(50) if how == "failed command" else 0
    runs.publish(None, command=command, result={"automatic": "success", "cancelled": "cancelled"}.get(how, "failure"))
    # The eyes belong to the run that has cancelled the other one.
    assert sorted(runs.reactions) == (["-1", "eyes"] if how == "cancelled" else ["-1"])


def test_failed_command_keeps_the_result_of_the_same_version(runs: Runs) -> None:
    runs.publish(CLEAN)
    runs.publish(None, command=runs.ask(50), result="failure")
    assert (runs.reactions, runs.states, runs.check) == (["+1"], ["APPROVED"], checks.GREEN)
    runs.push(B)
    runs.publish(None, result="failure")
    assert runs.reactions == []


def test_repeated_run_finds_the_reaction_of_the_summary_it_writes_again(runs: Runs) -> None:
    plan = runs.plan()
    runs.finish(plan, META, WRONG)
    runs.delete_summary()
    runs.github.reactions.clear()
    runs.finish(plan, META, WRONG)
    assert (len(runs.github.reviews), runs.record.result, runs.reactions) == (1, verdict.CHANGES, ["-1"])


def test_skipped_run_on_a_closed_pull_request_leaves_the_reaction(runs: Runs) -> None:
    runs.publish(CLEAN)
    runs.push(A, state="closed")
    runs.finish(start.Plan(start.SKIPPED, "x", Identity(A, "main", "m" * 40)))
    assert runs.reactions == ["+1"]


def test_run_without_a_review_ends_the_check_about_unusable_settings(runs: Runs) -> None:
    checks.block(runs.github, APP, (A, "main"), settings.Settings(approve=settings.BLOCKED, problems=("approve: x",)))
    assert runs.check == checks.RED
    runs.finish(start.Plan(start.NOTHING_TO_DO, "the pull request is a draft again"))
    assert (runs.check, runs.github.checks[-1]["output"]["title"]) == (checks.PENDING, checks.WAITING[1])


# An approval can be outdated by the time the round is finished.


@pytest.mark.parametrize("how", ["skipped", "cancelled", "reconcile"])
@pytest.mark.parametrize("change", ["merge base", "base", "head"])
def test_recovery_looks_at_the_approval_again(runs: Runs, how: str, change: str) -> None:
    runs.publish_until(is_review, CLEAN)
    assert runs.states == ["APPROVED"]
    if change == "merge base":
        runs.github.merge_bases[("main", A)] = "n" * 40
    else:
        runs.push(B) if change == "head" else runs.push(A, base="dev")
    if how == "reconcile":
        runs.reconcile()
    else:
        runs.publish(None, result="cancelled" if how == "cancelled" else "failure")
    assert runs.states == ["DISMISSED"]
    assert runs.check == (checks.RED if how == "skipped" else checks.PENDING)
    assert (runs.record.is_pending, runs.record.reviewed.head) == (False, A)


def test_approval_that_cannot_be_dismissed_keeps_the_round_pending(runs: Runs, monkeypatch: pytest.MonkeyPatch) -> None:
    runs.publish_until(is_review, CLEAN)
    runs.github.merge_bases[("main", A)] = "n" * 40

    def fail(*_: Any) -> None:
        raise Ended

    monkeypatch.setattr(runs.github, "put", fail)
    for _ in range(2):
        with pytest.raises(Ended):
            runs.publish(None, result="cancelled")
        assert (runs.record.is_pending, runs.check) == (True, checks.PENDING)


def test_approval_of_unchanged_code_is_looked_at_again(runs: Runs) -> None:
    runs.publish(CLEAN)
    runs.push(B)
    runs.github.reviews[0]["state"] = "DISMISSED"
    runs.github.on_write = lambda path: (_ for _ in ()).throw(Ended()) if is_review(path) else None
    with pytest.raises(Ended):
        runs.publish(None, meta=Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A))
    runs.github.on_write = lambda path: None
    assert runs.states == ["DISMISSED", "APPROVED"]
    runs.github.merge_bases[("main", B)] = "n" * 40
    runs.reconcile()
    assert (runs.states, runs.check) == (["DISMISSED", "DISMISSED"], checks.PENDING)


# When a review is posted.


def test_quiet_rounds_post_no_review(runs: Runs) -> None:
    runs.publish(Answer("Two.", "approve", (BUG, replace(BUG, title="Other"))))
    runs.push(B)
    runs.publish(CLOSED)
    # One is still open, and the request for changes is in force.
    assert (runs.states, runs.record.round, runs.check) == (["CHANGES_REQUESTED"], 2, checks.RED)
    runs.push(C)
    runs.publish(replace(CLEAN, earlier=(Account("r1.2", "fixed", "Gone."),)))
    assert (runs.states, runs.check) == (["CHANGES_REQUESTED", "APPROVED"], checks.GREEN)
    # An approval is no request, so a new one is needed.
    runs.push(D)
    runs.publish(replace(CLEAN, verdict="request_changes"))
    assert runs.states[-1] == "CHANGES_REQUESTED"
    assert len(runs.github.comments) == 1


@pytest.mark.parametrize("first", [WRONG, CLEAN])
def test_old_verdict_goes_without_a_new_review(runs: Runs, first: Answer) -> None:
    runs.publish(first)
    runs.protect(is_safe=False)
    runs.push(B)
    runs.publish(CLOSED)
    assert runs.states == ["DISMISSED"]
    assert "a push does not dismiss approvals" in runs.github.summary


def test_command_without_a_review_is_served_once(runs: Runs) -> None:
    runs.publish(WRONG)
    command = runs.ask(50)
    runs.publish(replace(CLEAN, earlier=(Account("r1.1", "open", "Still there."),)), command=command)
    assert len(runs.github.reviews) == 1
    [record] = records.of(runs.notes)
    assert not record.is_open
    assert record.note.is_hidden
    assert runs.plan(command).status == start.NOTHING_TO_DO


# Which comment is the summary.


@pytest.mark.parametrize("text", [None, "Mine now."])
def test_edited_summary_is_written_over_when_a_review_names_it(runs: Runs, text: str | None) -> None:
    runs.publish(WRONG)
    runs.edit_summary(text)
    runs.push(B)
    runs.publish(CLEAN)
    assert len(runs.github.comments) == 1
    assert "Ready to merge" in runs.github.summary


def test_edited_summary_that_no_review_names_is_left_alone(runs: Runs) -> None:
    runs.protect(is_safe=False)
    runs.publish(CLEAN)
    assert runs.github.reviews == []
    runs.edit_summary()
    runs.push(B)
    runs.publish(CLEAN)
    assert len(runs.github.comments) == 2


def test_deleted_summary_is_replaced(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.delete_summary()
    runs.push(B)
    runs.publish(CLEAN)
    assert (len(runs.github.comments), runs.record.round) == (1, 2)


@pytest.mark.parametrize("who", ["person", "command"])
def test_only_the_app_s_own_summary_is_a_target(runs: Runs, who: str) -> None:
    command = runs.ask(50)
    [receipt] = runs.github.comments
    if who == "person":
        receipt = runs.github.write(runs.github.comments, "Hello.", author=runs.github.actor(OWNER, "User"))
    data = {"kind": "result", "outcome": "reused", "command": None, "summary": receipt["databaseId"], "head": B, "base": "main", "merge_base": C}
    runs.github.write(runs.github.reviews, notes.hide(data), state="COMMENTED", pr=7)
    assert summary.place(runs.github, APP, 7, runs.notes) == 0
    runs.publish(None, command=command, result="failure")
    assert notes.LEDGER not in receipt["body"]
    assert ("Hello." if who == "person" else '"kind": "command"') in receipt["body"]


def test_a_copied_marker_does_not_make_a_summary(runs: Runs) -> None:
    runs.ask(50)
    [receipt] = runs.github.comments
    receipt |= {"body": notes.hide({"kind": notes.LEDGER, "command": None}), "editor": runs.github.actor(OWNER, "User")}
    before = receipt["body"]
    runs.publish(WRONG)
    assert receipt["body"] == before
    assert len(runs.github.comments) == 2


# A record that does not fit.


def overflow(runs: Runs, *, blockers: int = 1, is_inline: bool = False, earlier: tuple[Account, ...] = ()) -> Answer:
    del runs
    first = tuple(replace(BUG, title=f"Blocker {number}", is_inline=is_inline) for number in range(blockers))
    return Answer("Many.", "request_changes", (*first, *SMALL), earlier)


@pytest.mark.parametrize("end", [is_summary, None])
def test_overflow_that_is_never_posted_loses_nothing(runs: Runs, end: Callable[[str], bool] | None) -> None:
    runs.publish(WRONG)
    runs.push(B)
    many = overflow(runs, earlier=(Account("r1.1", "fixed", "Gone."),))
    if end:
        runs.publish_until(end, many)
    else:
        runs.github.refuse_review = 422
        runs.publish(many)
        runs.github.refuse_review = 0
    [entry] = runs.record.open
    assert (entry.id, entry.is_blocking, entry.text.startswith("It fails.")) == ("r1.1", True, True)
    assert (runs.record.round, runs.record.is_short, runs.record.is_blind) == (1, False, False)
    assert runs.plan().status == start.RUN


def test_overflow_that_ends_after_the_review_needs_a_person(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.push(B)
    runs.publish_until(is_review, overflow(runs, earlier=(Account("r1.1", "fixed", "Gone."),)))
    runs.publish(None)
    assert (runs.record.round, runs.record.is_short, runs.record.is_blind, runs.record.is_pending) == (2, True, True, False)
    assert [entry.id for entry in runs.record.open] == ["r1.1"]
    assert render.LOST in runs.github.summary


def test_overflow_keeps_the_blockers_and_asks_for_a_full_review(runs: Runs) -> None:
    runs.publish(overflow(runs))
    assert [(entry.title, entry.body) for entry in runs.record.entries] == [("Blocker 0", "")]
    assert (runs.record.is_short, runs.record.is_blind) == (True, False)
    assert render.SHORT in runs.github.summary
    # Nothing to compare with, whether approvals are on or not.
    other = replace(runs.record.reviewed, head=B)
    assert runs.record.last(other, BASIS) is runs.record.last(other, None) is None
    # The same version is done.
    assert runs.plan().status == start.NOTHING_TO_DO
    runs.push(B)
    assert runs.plan().status == start.RUN


def test_clean_answer_after_an_overflow_does_not_clear_the_blocker(runs: Runs) -> None:
    runs.publish(overflow(runs))
    runs.publish(CLEAN, command=runs.ask(50))
    assert ([entry.id for entry in runs.record.open], runs.check) == (["r1.1"], checks.RED)
    assert "APPROVED" not in runs.states
    runs.publish(CLOSED, command=runs.ask(60))
    assert (runs.states[-1], runs.check, runs.record.is_short) == ("APPROVED", checks.GREEN, False)


NEWS = replace(META, since=A)
# More findings that block than an answer may have. The record has room for these.
CUT = Answer("Many.", "request_changes", tuple(replace(BUG, title=f"Blocker {number}", is_inline=False) for number in range(50)), is_cut=True)


def test_missing_blockers_keep_the_merge_blocked(runs: Runs) -> None:
    runs.publish(CUT)
    assert (len(runs.record.open), runs.record.is_short, runs.record.is_cut, runs.record.is_blind) == (50, False, True, False)
    assert render.CUT in runs.github.summary
    assert (runs.states, runs.check) == (["CHANGES_REQUESTED"], checks.RED)
    # All that anybody knows of is gone, and the missing ones are not.
    fixed = replace(CLEAN, earlier=tuple(Account(entry.id, "fixed", "Gone.") for entry in runs.record.open))
    runs.publish(fixed, command=runs.ask(50), meta=NEWS)
    assert (runs.record.open, runs.record.result, runs.record.is_cut) == ([], verdict.CHANGES, True)
    runs.reconcile()
    assert (runs.check, "APPROVED" in runs.states) == (checks.RED, False)
    # The next review is full, whatever it was asked for.
    assert runs.record.last(replace(runs.record.reviewed, head=B), BASIS) is None
    asked = replace(runs.plan(runs.ask(60)), options=Options("incremental"))
    assert rounds.scope(asked, runs.record, is_comparable=True, has_news=True) == rounds.FULL
    runs.publish(CLEAN, command=60)
    assert (runs.record.is_cut, runs.states[-1], runs.check) == (False, "APPROVED", checks.GREEN)


@pytest.mark.parametrize("mark", ["is_cut", "is_short"])
def test_review_of_the_news_that_ran_meanwhile_does_not_bring_back_what_is_missing(runs: Runs, mark: str) -> None:
    runs.publish(CUT if mark == "is_cut" else overflow(runs))
    # It has started before the round above was published.
    runs.publish(CLEAN, command=runs.ask(50), meta=NEWS)
    assert (runs.record.round, getattr(runs.record, mark)) == (2, True)
    assert runs.record.last(replace(runs.record.reviewed, head=B), BASIS) is None
    # Nobody has looked at an exempt change either.
    exempt = replace(META, status=bundle.EXEMPT)
    runs.publish(CLEAN, command=runs.ask(60), meta=exempt)
    assert (runs.record.round, getattr(runs.record, mark)) == (3, True)
    runs.publish(CLEAN, command=runs.ask(70))
    assert (runs.record.round, getattr(runs.record, mark)) == (4, False)


def lose(runs: Runs) -> None:
    """More blockers than fit even without their texts."""
    runs.publish(Answer("Many.", "request_changes", tuple(replace(BUG, title=LONG, is_inline=False) for _ in range(50))))
    assert (runs.record.is_blind, runs.record.entries) == (True, ())
    assert render.LOST in runs.github.summary


@pytest.mark.parametrize("change", ["nothing", "edited", "deleted", "edited review"])
def test_lost_blockers_are_never_approved(runs: Runs, change: str) -> None:
    lose(runs)
    if change.startswith("edited"):
        runs.edit_summary("Gone.")
    if change == "edited review":
        runs.github.reviews[0] |= {"editor": runs.github.actor(OWNER, "User"), "body": "Gone."}
    if change == "deleted":
        runs.delete_summary()
    for number in (50, 60):
        runs.publish(CLEAN, command=runs.ask(number))
        assert (runs.record.is_blind, runs.check) == (True, checks.RED)
        assert "APPROVED" not in runs.states
        assert render.LOST in runs.github.summary


def test_mark_of_lost_blockers_survives_a_run_that_ends(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.push(B)
    runs.publish_until(is_review, overflow(runs))
    runs.delete_summary()
    runs.publish(CLEAN, command=runs.ask(50))
    assert (runs.record.is_blind, runs.check) == (True, checks.RED)


def test_silent_overflow_leaves_a_review_too(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.push(B)
    # Nothing on the diff, every blocker fits, and a request for changes is in force.
    runs.publish(overflow(runs))
    assert (len(runs.github.reviews), runs.record.is_short, runs.record.is_blind) == (2, True, False)
    runs.delete_summary()
    runs.publish(CLEAN, command=runs.ask(50))
    assert "APPROVED" not in runs.states
    assert (runs.record.is_blind, runs.check) == (True, checks.RED)


def test_old_approval_goes_when_blockers_may_be_lost(runs: Runs) -> None:
    runs.protect(is_safe=False)
    runs.publish(replace(WRONG, findings=(replace(BUG, severity="nit"),), verdict="approve"))
    runs.protect()
    runs.publish(None, meta=Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A))
    assert runs.states == ["COMMENTED", "APPROVED"]
    runs.github.reviews[0]["editor"] = runs.github.actor(OWNER, "User")
    runs.delete_summary()
    runs.protect(is_safe=False)
    runs.publish(None, result="failure")
    assert (runs.states, runs.check) == (["COMMENTED", "DISMISSED"], checks.RED)


def test_round_that_loses_its_blockers_keeps_the_older_request(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.protect(is_safe=False)
    runs.push(B)
    runs.publish(Answer("Many.", "request_changes", tuple(replace(BUG, title=LONG, is_inline=False) for _ in range(50))))
    assert (runs.record.is_blind, runs.states) == (True, ["CHANGES_REQUESTED", "CHANGES_REQUESTED"])


def big(name: str, number: int = 8) -> tuple[Finding, ...]:
    """Findings that fit alone, but not next to as many others."""
    text = "é" * 500
    return tuple(replace(BUG, title=f"{name} {index}", problem=text, is_inline=False) for index in range(number))


def test_round_that_only_fits_alone_is_not_forgotten(runs: Runs) -> None:
    runs.publish(Answer("Many.", "request_changes", big("old")))
    assert runs.record.open[0].body
    runs.push(B)
    runs.publish_until(is_review, Answer("More.", "request_changes", (BUG, *big("new"))))
    runs.publish(None)
    assert (runs.record.round, runs.record.is_blind) == (2, True)
    runs.delete_summary()
    runs.publish(CLEAN, command=runs.ask(50))
    assert (runs.record.is_blind, runs.check) == (True, checks.RED)
    assert "APPROVED" not in runs.states


def is_kept(path: str) -> bool:
    return is_summary(path) or is_review(path)


@pytest.mark.parametrize("change", ["edited", "deleted"])
@pytest.mark.parametrize("is_late", [False, True])
def test_round_that_was_finished_is_no_loss(runs: Runs, change: str, is_late: bool) -> None:
    """is_late: the run ends when everything is written, but the review still has its provisional mark."""
    runs.publish(Answer("Many.", "request_changes", big("old")))
    runs.push(B)
    more = Answer("More.", "request_changes", (BUG, *big("new")))
    if is_late:
        # The pending summary, the review, the finished summary.
        calls = iter([False, False, True])
        runs.publish_until(lambda path: is_kept(path) and next(calls), more)
        assert ledger.PROVISIONAL in runs.github.reviews[-1]["body"]
        runs.publish(None)
    else:
        runs.publish(more)
    assert ledger.PROVISIONAL not in runs.github.reviews[-1]["body"]
    assert (runs.record.round, runs.record.is_blind, len(runs.record.open)) == (2, False, 17)
    runs.edit_summary("Gone.") if change == "edited" else runs.delete_summary()
    runs.publish(CLEAN, command=runs.ask(50))
    assert (runs.states[-1], runs.check) == ("APPROVED", checks.GREEN)


@pytest.mark.parametrize("is_recovered", [False, True])
def test_loss_is_on_the_review_before_and_after_the_recovery(runs: Runs, is_recovered: bool) -> None:
    runs.publish(Answer("Many.", "request_changes", big("old")))
    runs.push(B)
    runs.publish_until(is_review, Answer("More.", "request_changes", (BUG, *big("new"))))
    if is_recovered:
        runs.publish(None)
        assert '"blind": true' in runs.github.reviews[-1]["body"]
    runs.delete_summary()
    runs.publish(CLEAN, command=runs.ask(50))
    assert (runs.record.is_blind, runs.check) == (True, checks.RED)


def test_first_summary_states_no_result_that_nobody_has(runs: Runs) -> None:
    runs.publish_until(is_summary, Answer("Many.", "approve", big("new", 30)))
    assert runs.github.summary.startswith("### Review in progress\n")


def test_a_notice_is_the_last_thing_to_go() -> None:
    known = Ledger(1, Identity(A, "main", C), verdict.CLEAN)
    text = render.heading(known, ledger.Notice("Not reviewed: bbbbbbb", "x" * 90_000))
    assert text.startswith("### ⚠️ Not reviewed: bbbbbbb\n")
    assert summary.page(known, {}, ledger.Notice("Not reviewed: bbbbbbb", "x" * 90_000)).startswith(text)


@pytest.mark.parametrize("many", [big("bug"), (BUG, *SMALL), tuple(replace(BUG, title=f"{LONG[:60]}{index}") for index in range(50))])
def test_notice_takes_nothing_from_the_record(runs: Runs, many: tuple[Finding, ...]) -> None:
    runs.publish(Answer("Many.", "request_changes", many))
    before = runs.record
    runs.push(B)
    excluded = tuple(f"{index}{'ö' * 900}" for index in range(200))
    runs.publish(None, meta=Meta(bundle.NOTHING, 0, 1, 0, excluded))
    assert "Nothing to review" in runs.github.summary
    assert replace(runs.record, command=0) == before
    assert len(runs.github.summary) <= 65_536


def test_approval_comes_back_after_an_overflow_without_blockers(runs: Runs) -> None:
    runs.publish(Answer("Many.", "approve", SMALL))
    assert (runs.states, runs.record.is_short) == (["APPROVED"], True)
    runs.github.reviews[0]["state"] = "DISMISSED"
    plan = runs.plan()
    assert (plan.status, plan.identity) == (start.RUN, runs.record.reviewed)
    # An automatic run finds nothing new, and a command gets a full review.
    assert runs.record.last(runs.record.reviewed, BASIS) == runs.record.reviewed
    assert rounds.scope(plan, runs.record, is_comparable=True, has_news=False) == rounds.UNCHANGED
    asked = replace(plan, command=50, options=Options("incremental"))
    assert rounds.scope(asked, runs.record, is_comparable=True, has_news=False) == rounds.FULL
    runs.publish(None, meta=Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A))
    assert (runs.states, runs.check) == (["DISMISSED", "APPROVED"], checks.GREEN)


def test_request_for_changes_stays_when_blockers_are_lost(runs: Runs) -> None:
    lose(runs)
    runs.protect(is_safe=False)
    runs.publish(CLEAN, command=runs.ask(50))
    assert runs.states[0] == "CHANGES_REQUESTED"


@pytest.mark.parametrize("change", ["edited", "deleted"])
def test_summary_without_an_overflow_starts_over(runs: Runs, change: str) -> None:
    runs.publish(WRONG)
    runs.edit_summary("Gone.") if change == "edited" else runs.delete_summary()
    runs.publish(CLEAN, command=runs.ask(50))
    assert (runs.states[-1], runs.record.is_blind, runs.check) == ("APPROVED", False, checks.GREEN)


def test_every_record_fits_and_leaves_room_for_the_next(runs: Runs) -> None:
    runs.publish(WRONG)
    for head, answer in ((B, overflow(runs)), (C, overflow(runs, blockers=1)), (D, CLEAN)):
        runs.push(head)
        sizes: list[int] = []

        def measure(_: str, sizes: list[int] = sizes) -> None:
            sizes.append(max(len(note["body"]) for note in runs.github.comments))

        runs.github.on_write = measure
        runs.publish(answer)
        assert max(sizes) <= 65_536
        assert len(runs.github.summary) <= summary.LONGEST


def test_way_back_to_the_reviewed_version_ends_a_notice(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.push(B)
    runs.publish(None, meta=Meta(bundle.TOO_LARGE, 5000, 4000, 9))
    assert runs.github.summary.startswith("### ⚠️ Not reviewed: bbbbbbb\n")
    # Another version that is skipped for another reason keeps it.
    runs.push(C, draft=True)
    assert runs.plan().status == start.NOTHING_TO_DO
    runs.publish(None)
    assert runs.github.summary.startswith("### ⚠️ Not reviewed: bbbbbbb\n")
    runs.push(A)
    assert runs.plan().status == start.NOTHING_TO_DO
    runs.publish(None)
    assert runs.github.summary.startswith("### 🔴 Changes needed\n")
    assert "Not reviewed" not in runs.github.summary
    assert [item["content"] for item in runs.github.reactions] == [verdict.REACTIONS[verdict.CHANGES]]
    assert (runs.check, len(runs.github.comments)) == (checks.RED, 1)


def test_way_back_to_the_reviewed_branch_ends_a_notice(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.push(A, base="dev")
    runs.publish(None, meta=Meta(bundle.TOO_LARGE, 5000, 4000, 9))
    assert runs.github.summary.startswith("### ⚠️ Not reviewed: aaaaaaa\n")
    runs.push(A)
    assert runs.plan().status == start.NOTHING_TO_DO
    runs.publish(None)
    assert runs.github.summary.startswith("### 🔴 Changes needed\n")
    assert "Not reviewed" not in runs.github.summary


@pytest.mark.parametrize(("head", "is_old"), [(A, False), (B, True)])
def test_notice_of_v0_8_0_names_only_the_commit(runs: Runs, head: str, is_old: bool) -> None:
    runs.publish(WRONG)
    runs.push(B)
    runs.publish(None, meta=Meta(bundle.TOO_LARGE, 5000, 4000, 9))
    note = next(note for note in runs.github.comments if '"kind": "ledger"' in note["body"])
    written = json.dumps(Identity(B, "main", "m" * 40).as_dict(), sort_keys=True)
    assert f'"notice": {written}' in note["body"]
    note["body"] = note["body"].replace(f'"notice": {written}', f'"notice": "{head}"')
    runs.push(A)
    runs.publish(None)
    assert runs.github.summary.startswith("### 🔴 Changes needed\n") is is_old


def test_notice_about_the_reviewed_version_stays(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.publish(None, command=runs.ask(50), result="failure")
    assert runs.github.summary.startswith("### ⚠️ Not reviewed: aaaaaaa\n")
    # The run is started again, and finds the version reviewed.
    assert runs.plan().status == start.NOTHING_TO_DO
    runs.publish(None)
    assert runs.github.summary.startswith("### ⚠️ Not reviewed: aaaaaaa\n")


def test_closed_pull_request_keeps_its_notice(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.push(B)
    runs.publish(None, meta=Meta(bundle.TOO_LARGE, 5000, 4000, 9))
    runs.push(A, state="closed")
    runs.publish(None)
    assert runs.github.summary.startswith("### ⚠️ Not reviewed: bbbbbbb\n")


@pytest.mark.parametrize("is_repaired", [False, True])
def test_large_record_drops_the_text_that_a_conversation_has(runs: Runs, is_repaired: bool) -> None:
    long = "x" * 750
    apart = [replace(BUG, title=f"Apart {number}", problem=long, impact=long, fix=long, is_inline=False) for number in range(16)]
    many = Answer("Many.", "request_changes", (replace(BUG, title="Inline", severity="critical", problem=long, impact=long, fix=long), *apart))
    runs.publish(many)
    if is_repaired:
        plan = start.Plan(start.RUN, "", runs.record.reviewed)
        runs.delete_summary()
        context = publish.Context(runs.github, REPO, APP, runs.request(0), RULES, settings.Reader(runs.github))
        publish.publish(context, publish.Job("success", plan, META, many, "https://run.test"))
    texts = {entry.title: bool(entry.body) for entry in runs.record.open}
    assert len(texts) == 17
    assert not texts["Inline"]
    assert sum(texts.values()) == 16
