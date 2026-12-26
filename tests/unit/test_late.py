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
"""Runs that publish after the pull request has got a newer version. D is reviewed before, A is the version of the
late run, and B is there when it publishes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_recovery import CLEAN, META, WRONG, A, B, D, Runs

from fakes import BASIS, FORK
from reviewer import bundle, checks, notes, publish, records, start
from reviewer.bundle import Meta
from reviewer.command import Options
from reviewer.github import GitHubError
from reviewer.identity import Identity
from reviewer.start import Plan

LARGE = Meta(bundle.TOO_LARGE, 5000, 4000, 9, basis=BASIS)
NOTHING = Meta(bundle.NOTHING, 0, 0, basis=BASIS)
PAUSED = Meta(bundle.PAUSED, 0, 0, rounds=1, basis=BASIS)
UNCHANGED = Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=D)


def of(head: str) -> Identity:
    return Identity(head, "main", "m" * 40)


def planned(head: str, status: str = start.RUN, command: int = 0) -> Plan:
    return Plan(status, "it has the label `x`" if status == start.SKIPPED else "", of(head), command)


def late(runs: Runs, how: str) -> None:
    """The run about A."""
    plan = planned(A, start.SKIPPED if how == "skipped" else start.RUN)
    metas = {"too large": LARGE, "nothing": NOTHING, "paused": PAUSED, "unchanged": UNCHANGED, "outdated": META}
    if how == "failed":
        assert not runs.finish(plan, result="failure")
    elif how == "moved":
        assert runs.finish(Plan(start.MOVED, "the fork has a newer commit"), target=A)
    else:
        assert runs.finish(plan, metas.get(how), WRONG if how == "outdated" else None)


def newer(runs: Runs, how: str) -> None:
    """The run about B, if it is there yet."""
    if how == "reviewed":
        runs.finish(planned(B), META, WRONG)
    elif how == "paused":
        runs.finish(planned(B), PAUSED)
    elif how == "skipped":
        runs.finish(planned(B, start.SKIPPED))
    elif how != "nothing":
        runs.finish(planned(B) if how == "failed" else None, result="failure")


def seen(runs: Runs) -> dict[str, Any]:
    """What a reader of the pull request sees. The records of commands are not in it."""
    found = runs.notes
    summaries = [note["body"].partition("<!--")[0] for note in runs.github.comments if '"kind": "ledger"' in note["body"]]
    check = next((run for run in reversed(runs.github.checks) if run["head_sha"] == B), None)
    return {
        "summary": summaries,
        "check": (runs.check, check and check["output"]["title"]),
        "reactions": runs.reactions,
        "reviews": runs.states,
        "is reviewed": start.is_reviewed(found, of(B), BASIS),
    }


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Runs:
    return Runs(monkeypatch, tmp_path)


@pytest.fixture
def make(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[str], Runs]:
    def made(before: str) -> Runs:
        runs = Runs(monkeypatch, tmp_path)
        if before == "reviewed":
            runs.push(D)
            runs.finish(planned(D), META, CLEAN)
            # As GitHub does it with a push.
            runs.github.reviews[0]["state"] = "DISMISSED"
        runs.push(B)
        return runs

    return made


@pytest.mark.parametrize("before", ["nothing", "reviewed"])
@pytest.mark.parametrize("other", ["nothing", "reviewed", "paused", "skipped", "failed", "failed without a plan"])
@pytest.mark.parametrize("how", ["failed", "too large", "nothing", "paused", "skipped", "unchanged", "moved", "outdated"])
@pytest.mark.parametrize("is_last", [True, False])
def test_late_run_changes_nothing_that_the_newer_one_says(make: Callable[[str], Runs], before: str, other: str, how: str, is_last: bool) -> None:
    alone = make(before)
    newer(alone, other)
    both = make(before)
    steps: list[Callable[[], None]] = [lambda: newer(both, other), lambda: late(both, how)]
    for step in steps if is_last else reversed(steps):
        step()
    expected, found = seen(alone), seen(both)
    if other == "nothing":
        # Nobody has looked at B yet, and the check that a merge needs says so.
        expected["check"] = (checks.PENDING, checks.WAITING[1])
    if how == "moved" and other in ("nothing", "skipped"):
        # The only thing that anybody can say about a fork's newer commit.
        assert found["summary"][0].startswith("### ⚠️ Not reviewed\n\nThe pull request got a newer commit.")
        del expected["summary"], found["summary"]
    assert found == expected


def test_versions_of_a_late_unchanged_run_are_not_recorded(make: Callable[[str], Runs]) -> None:
    runs = make("reviewed")
    late(runs, "unchanged")
    assert (runs.record.reviewed.head, runs.record.round) == (D, 1)


@pytest.mark.parametrize("is_own", [False, True])
@pytest.mark.parametrize(("how", "why"), [("failed", "the review failed"), ("too large", "the change is too large"), ("unchanged", "nothing is new")])
def test_command_of_a_late_run_gets_its_answer(make: Callable[[str], Runs], how: str, why: str, is_own: bool) -> None:
    runs = make("reviewed")
    records.write(runs.github, 7, runs.notes, records.Command(50, Options(), None, is_own))
    plan = planned(A, command=50)
    metas = {"too large": LARGE, "unchanged": UNCHANGED}
    assert runs.finish(plan, metas.get(how), result="failure" if how == "failed" else "success") == (how != "failed")
    [record] = records.of(runs.notes)
    text = runs.github.comments[-1]["body"]
    # Nobody knows whether a run for the newer version follows, so a person's answer stays visible.
    assert (record.is_open, record.note.is_hidden) == (False, is_own)
    assert text.startswith(f"Not reviewed: {why}")
    assert "([log](https://run.test)). The pull request has a newer version." in text


@pytest.mark.parametrize("kind", ["draft", "fork"])
@pytest.mark.parametrize("other", ["nothing", "reviewed", "paused", "asked"])
def test_answer_is_visible_unless_something_speaks_for_the_newer_version(make: Callable[[str], Runs], kind: str, other: str) -> None:
    """A push to a draft or a fork starts no review."""
    runs = make("reviewed")
    runs.push(B, **({"draft": True} if kind == "draft" else {"repo": FORK}))
    records.write(runs.github, 7, runs.notes, records.Command(50, Options(), A if kind == "fork" else None))
    if other == "asked":
        records.write(runs.github, 7, runs.notes, records.Command(60, Options(), B if kind == "fork" else None))
    elif other != "nothing":
        newer(runs, other)
    assert not runs.finish(planned(A, command=50), result="failure", target=A if kind == "fork" else "")
    [answer] = [record for record in records.of(runs.notes) if record.command == 50]
    assert (answer.is_open, answer.note.is_hidden) == (False, other != "nothing")


def test_late_command_on_a_fork_needs_another_one(make: Callable[[str], Runs]) -> None:
    runs = make("nothing")
    runs.push(B, repo=FORK)
    records.write(runs.github, 7, runs.notes, records.Command(50, Options(), A))
    plan = planned(A, command=50)
    assert not runs.finish(plan, result="failure", target=A)
    assert "Comment `/review` to have the newest commit reviewed." in runs.github.comments[0]["body"]
    assert len(runs.github.comments) == 1


@pytest.mark.parametrize("is_known", [True, False])
def test_moved_command_is_answered_where_there_is_room(make: Callable[[str], Runs], is_known: bool) -> None:
    runs = make("reviewed")
    if is_known:
        newer(runs, "reviewed")
    records.write(runs.github, 7, runs.notes, records.Command(50, Options(), A))
    runs.finish(Plan(start.MOVED, "", None, 50), target=A)
    [record] = records.of(runs.notes)
    assert not record.is_open
    assert ("got a newer commit" in runs.github.summary) != is_known
    assert ("got a newer commit" in runs.github.comments[-1]["body"]) == is_known


def test_unchanged_run_that_ends_after_the_newer_one_failed(make: Callable[[str], Runs]) -> None:
    runs = make("reviewed")
    newer(runs, "failed")
    late(runs, "unchanged")
    assert runs.github.summary.startswith("### ⚠️ Not reviewed: bbbbbbb\n\nThe review failed ([log](https://run.test)).")
    assert (runs.check, runs.reactions) == (checks.RED, [])


def test_run_that_is_repeated_keeps_the_notice_of_the_newer_one(runs: Runs) -> None:
    plan = runs.plan()
    runs.finish(plan, META, WRONG)
    runs.delete_summary()
    runs.push(B)
    newer(runs, "failed")
    runs.finish(plan, META, WRONG)
    text = runs.github.summary
    assert text.startswith("### ⚠️ Not reviewed: bbbbbbb\n\nThe review failed ([log](https://run.test)).")
    assert "#### Last review, of `aaaaaaa`" in text
    assert ([entry.id for entry in runs.record.open], len(runs.github.reviews)) == (["r1.1"], 1)
    # At the same version, the notice is not true any more.
    runs.push(A)
    runs.publish(None)
    assert runs.github.summary.startswith("### 🔴 Changes needed\n")


@pytest.mark.parametrize("is_late", [False, True])
def test_repeated_run_ends_a_notice_about_its_own_version(runs: Runs, is_late: bool) -> None:
    plan = runs.plan()
    runs.finish(plan, META, WRONG)
    runs.delete_summary()
    runs.finish(plan, result="failure")
    assert runs.github.summary.startswith("### ⚠️ Not reviewed: aaaaaaa\n")
    if is_late:
        runs.push(B)
    runs.finish(plan, META, WRONG)
    assert runs.github.summary.startswith("### 🔴 Changes needed\n")


def test_notice_without_a_round_leaves_out_its_text_for_want_of_room(runs: Runs) -> None:
    excluded = tuple(f"{index}{'ö' * 290}" for index in range(200))
    runs.finish(planned(A), Meta(bundle.NOTHING, 0, 1, 0, excluded))
    assert "Nothing to review" in runs.github.summary
    assert len(runs.github.summary) <= 65_536


@pytest.mark.parametrize("is_reviewed", [True, False])
def test_failure_without_a_plan_names_no_commit(make: Callable[[str], Runs], is_reviewed: bool) -> None:
    """It can have been about D: the pull request has moved before anybody could say so."""
    runs = make("reviewed")
    if is_reviewed:
        newer(runs, "reviewed")
    before = runs.github.summary
    assert not runs.finish(None, result="failure")
    if is_reviewed:
        assert (runs.github.summary, runs.reactions, runs.check) == (before, ["-1"], checks.RED)
    else:
        assert runs.github.summary.startswith("### ⚠️ Not reviewed\n\nThe review failed")
        assert "#### Last review, of `ddddddd`" in runs.github.summary
        assert (runs.reactions, runs.check) == ([], checks.RED)


def test_failure_without_a_plan_keeps_no_notice_about_another_commit(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.push(B)
    newer(runs, "failed")
    runs.push(A)
    runs.finish(None, result="failure")
    assert runs.github.summary.startswith("### 🔴 Changes needed\n")


def test_failed_command_without_a_plan_gets_its_answer(runs: Runs) -> None:
    runs.publish(CLEAN)
    command = runs.ask(50)
    assert not publish.publish(runs.context(command), publish.Job("failure", None, None, None, "https://run.test"))
    assert runs.github.summary.startswith("### ⚠️ Not reviewed\n\nThe review failed")
    assert not records.of(runs.notes)[0].is_open
    # The run is repeated, and finds the command served. Only an automatic one takes the answer away.
    assert publish.publish(runs.context(command), publish.Job("success", Plan(start.NOTHING_TO_DO, ""), None, None, ""))
    assert runs.github.summary.startswith("### ⚠️ Not reviewed\n")
    assert runs.finish(Plan(start.NOTHING_TO_DO, ""))
    assert runs.github.summary.startswith("### ✅")


def test_push_back_ends_a_notice_that_names_no_commit(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.push(B)
    runs.finish(None, result="failure")
    assert runs.github.summary.startswith("### ⚠️ Not reviewed\n")
    runs.push(A)
    plan = runs.plan()
    assert (plan.status, plan.identity) == (start.NOTHING_TO_DO, None)
    runs.finish(plan)
    assert runs.github.summary.startswith("### 🔴 Changes needed\n")
    assert (runs.reactions, runs.check) == (["-1"], checks.RED)


def test_outdated_review_ends_only_its_own_start(runs: Runs) -> None:
    plan = runs.plan()
    many = replace(WRONG, findings=tuple(replace(WRONG.findings[0], title=f"{'é' * 200}{index}") for index in range(49)))
    runs.publish_until(lambda path: path.endswith("/comments"), many)
    runs.github.comments[0]["body"] = f"### Review in progress\n\n{notes.hide({'kind': notes.LEDGER, 'next': {}})}"
    runs.push(B)
    runs.finish(plan, META, WRONG)
    assert "The pull request has changed during the review." in runs.github.summary


def test_reaction_that_cannot_be_looked_up_does_not_keep_the_check_waiting(runs: Runs, monkeypatch: pytest.MonkeyPatch) -> None:
    runs.publish(CLEAN)
    runs.github.checks.clear()
    load, calls = notes.load, []

    def fail(*given: Any) -> list[notes.Note]:
        calls.append(given)
        # The first two find what other runs left behind.
        if len(calls) == 3:
            raise GitHubError(502, "x")
        return load(*given)

    monkeypatch.setattr(notes, "load", fail)
    assert runs.finish(Plan(start.NOTHING_TO_DO, ""))
    assert (runs.check, runs.reactions) == (checks.GREEN, ["+1"])
