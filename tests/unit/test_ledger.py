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
"""What later rounds know about the earlier ones."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest

from fakes import APP, OWNER, REPO, FakeGitHub, pull
from reviewer import bundle, ledger, notes, publish, render, start, threads, verdict
from reviewer.bundle import Meta
from reviewer.contract import Account, Answer, Finding, parse
from reviewer.diff import Change
from reviewer.github import GitHubError
from reviewer.identity import Identity
from reviewer.settings import Settings
from reviewer.start import Request

A, B, C = "a" * 40, "b" * 40, "c" * 40
PUSH = Request("auto", "synchronize", 7, 0, "")
FULL = Meta(bundle.REVIEW, 10, 100, 2, (), "opus", "medium")
CLEAN = Answer("Fine.", "approve", ())


def finding(title: str = "Title", severity: str = "high", **changes: Any) -> Finding:
    return replace(Finding("a.py", 3, 0, "RIGHT", severity, "correctness", title, "Problem", "Impact", "Fix", None, is_inline=True), **changes)


def review(github: FakeGitHub, head: str, answer: Answer, meta: Meta = FULL) -> list[str]:
    """One whole round. Returns the conversations to resolve."""
    github.pulls[7] = pull(head=head)
    context = publish.Context(github, REPO, APP, PUSH, Settings(), Settings)
    plan = start.plan(github, REPO, APP, PUSH)
    assert publish.publish(context, publish.Job("success", plan, meta, answer, "https://run.test"))
    return publish.finished_threads(context)


def current(github: FakeGitHub) -> ledger.Ledger | None:
    return ledger.read(notes.load(github, REPO, 7, APP))


def known(github: FakeGitHub) -> ledger.Ledger:
    found = current(github)
    assert found is not None
    return found


def later(head: str) -> Meta:
    return replace(FULL, since=head, model="sonnet")


def test_rounds_until_everything_is_fixed() -> None:
    github = FakeGitHub(pull())
    assert review(github, A, Answer("Two.", "request_changes", (finding("one"), finding("two", "low")))) == []
    assert [entry.id for entry in known(github).open] == ["r1.1", "r1.2"]
    found = Answer("One left.", "approve", (finding("three", "medium"),), (Account("r1.1", "fixed", "It checks now."),))
    assert review(github, B, found, later(A)) == ["thread-1"]
    now = known(github)
    # What the answer did not mention stays open, and the IDs go on.
    assert [(entry.id, entry.status) for entry in now.entries] == [("r1.1", "fixed"), ("r1.2", "open"), ("r2.1", "open")]
    assert (now.round, now.reviewed.head, now.result) == (2, B, verdict.CHANGES)
    body = github.summary
    assert "- [one](https://github.test/thread-1), fixed in bbbbbbb. It checks now." in body
    assert "| 🟠 | [three](https://github.test/thread-3) · **new** | `a.py:3` |\n| 🟡 | [two](https://github.test/thread-2) | `a.py:3` |" in body
    assert "New since `aaaaaaa`" in body
    done = Answer("Done.", "approve", (), (Account("r1.2", "withdrawn", "It is meant so."), Account("r2.1", "fixed", "Gone.")))
    assert review(github, C, done, later(B)) == ["thread-1", "thread-2", "thread-3"]
    # Nothing new on the diff, so there is no third review.
    assert len(github.reviews) == 2
    assert "### ✅ Ready to merge\n" in github.summary
    assert "✅ 2 fixed, 1 withdrawn" in github.summary
    assert known(github).open == []
    # One comment for all rounds.
    assert len(github.comments) == 1


def test_open_finding_keeps_a_clean_round_from_approving() -> None:
    github = FakeGitHub(pull())
    review(github, A, Answer("One.", "approve", (finding(),)))
    review(github, B, replace(CLEAN, earlier=(Account("r1.1", "open", "The caller passes 0."),)), later(A))
    assert "### 🔴 Changes needed" in github.summary
    assert "a.py:3: Title" in github.summary.partition("Prompt for AI agents")[2]
    assert [item["content"] for item in github.reactions] == ["-1"]


def test_the_record_keeps_every_part_of_a_finding() -> None:
    github = FakeGitHub(pull())
    review(github, A, Answer("One.", "approve", (finding(), finding(problem="p" * 1500, impact="i" * 1500, fix="f" * 1500))))
    short, long = known(github).open
    assert short.text == "Problem\n\nWhy it matters: Impact\n\nFix: Fix"
    assert long.text.endswith("Fix: " + "f" * ledger.LONGEST_PART)


def test_record_of_v0_7_0_goes_on() -> None:
    github = FakeGitHub(pull())
    entry = {"id": "r1.1", "path": "a.py", "line": 3, "severity": "high", "category": "correctness", "title": "Old", "body": "It fails. Fix it."}
    entry |= {"is_blocking": True, "status": "open", "note": ""}
    reviewed = {"head": A, "base": "main", "merge_base": "m" * 40}
    old = {"kind": "ledger", "round": 1, "result": "request changes", "entries": [entry], "checked": reviewed, **reviewed}
    github.write(github.comments, notes.hide(old))
    review(github, B, Answer("One more.", "approve", (finding(),)), later(A))
    assert [(item.id, item.title, item.text) for item in known(github).open] == [
        ("r1.1", "Old", "It fails. Fix it."),
        ("r2.1", "Title", "Problem\n\nWhy it matters: Impact\n\nFix: Fix"),
    ]
    assert "It fails. Fix it." in github.summary.partition("Prompt for AI agents")[2]
    # The old comment became the summary.
    assert len(github.comments) == 1


@pytest.mark.parametrize("who", ["User", "Bot"])
def test_ledger_somebody_edited_is_ignored(who: str) -> None:
    github = FakeGitHub(pull())
    review(github, A, Answer("One.", "approve", (finding(),)))
    github.comments[0]["editor"] = github.actor("somebody", who)
    assert current(github) is None
    review(github, B, CLEAN)
    # A new record, with IDs that do not meet the old ones.
    assert (known(github).round, known(github).entries) == (2, ())
    # The review says which comment is the summary, so it is written over.
    assert len(github.comments) == 1


def test_ledger_a_person_wrote_is_ignored() -> None:
    github = FakeGitHub(pull())
    review(github, A, CLEAN)
    body = github.comments[0]["body"]
    github.comments.clear()
    github.write(github.comments, body, author=github.actor(OWNER, "User"))
    assert current(github) is None


def test_damaged_ledger_is_none() -> None:
    github = FakeGitHub(pull())
    for data in ({}, {"round": 1}, {"round": 1, "entries": [{}], "result": "", **Identity(A, "main", B).as_dict()}):
        github.write(github.comments, notes.hide({"kind": notes.LEDGER, **data}))
    assert current(github) is None


def test_nothing_new_moves_the_ledger_on() -> None:
    github = FakeGitHub(pull())
    review(github, A, Answer("One.", "approve", (finding(),)))
    review(github, B, CLEAN, Meta(bundle.UNCHANGED, 0, 0, since=A))
    assert (known(github).round, known(github).reviewed.head) == (1, B)
    assert len(github.reviews) == len(github.comments) == 1
    assert [item["content"] for item in github.reactions] == ["-1"]
    assert start.plan(github, REPO, APP, PUSH).status == start.NOTHING_TO_DO
    # The comparison was with a version that is not the last one any more.
    github.pulls[7] = pull(head=C)
    publish.publish(
        publish.Context(github, REPO, APP, PUSH, Settings(), Settings),
        publish.Job("success", start.plan(github, REPO, APP, PUSH), Meta(bundle.UNCHANGED, 0, 0, since=A), None, ""),
    )
    assert known(github).reviewed.head == B


def test_run_that_ended_before_the_ledger_is_repaired() -> None:
    github = FakeGitHub(pull(head=A))
    context = publish.Context(github, REPO, APP, PUSH, Settings(), Settings)
    job = publish.Job("success", start.plan(github, REPO, APP, PUSH), FULL, Answer("One.", "approve", (finding(),)), "")
    publish.publish(context, job)
    github.comments.clear()
    publish.publish(context, job)
    assert len(github.reviews) == 1
    assert [entry.id for entry in known(github).open] == ["r1.1"]


def test_reviews_of_v0_7_0_are_hidden_unless_they_wait_for_a_change() -> None:
    github = FakeGitHub(pull())
    place = Identity(A, "main", "m" * 40)
    entry = ledger.Entry("r1.1", "a.py", 3, "high", "correctness", "Old", "It fails.", is_blocking=True)
    github.write(github.comments, notes.hide(ledger.finished(ledger.Ledger(2, place, verdict.CHANGES, (entry,), place))))
    for number in (1, 2):
        old = {"kind": "result", "outcome": "reviewed", "command": None, "round": number, **place.as_dict()}
        github.write(github.reviews, f"### Review\n\n{notes.hide(old)}", state="COMMENTED", pr=7)
    github.threads = [github.thread("thread-1", notes.hide({"kind": notes.FINDING, "id": "r1.1"}))]
    first, second = (item["id"] for item in github.reviews)
    review(github, B, Answer("One more.", "approve", (finding(),)), later(A))
    # The open bug keeps the first one visible, and the new review is the newest.
    assert github.hidden == [second]
    github.threads[0]["isResolved"] = True
    review(github, C, CLEAN, later(B))
    assert github.hidden == [second, first]


def test_only_the_newest_review_and_those_with_open_conversations_stay() -> None:
    github = FakeGitHub(pull())
    review(github, A, Answer("Two.", "approve", (finding("bug"), finding("small", "medium"))))
    review(github, B, Answer("One more.", "approve", (finding("new"),), (Account("r1.1", "fixed", ""),)), later(A))
    first, second = (item["id"] for item in github.reviews)
    assert github.hidden == []
    # The minor finding of round 1 is still open, also when nothing blocks the merge any more.
    fixed = Answer("Fixed.", "approve", (finding("last"),), (Account("r2.1", "fixed", ""),))
    review(github, C, fixed, later(B))
    assert github.hidden == [second]
    github.threads[1]["isResolved"] = True
    # This round is silent, so the review of the round before stays.
    review(github, "d" * 40, Answer("Fixed.", "approve", (), (Account("r3.1", "fixed", ""),)), later(C))
    assert len(github.reviews) == 3
    assert github.hidden == [second, first]


def test_open_conversation_keeps_its_review_when_the_ledger_is_lost() -> None:
    github = FakeGitHub(pull())
    review(github, A, Answer("One.", "approve", (finding(),)))
    github.comments[0]["editor"] = github.actor(OWNER, "User")
    review(github, B, Answer("Another.", "approve", (finding("new"),)))
    assert len(github.reviews) == 2
    assert github.hidden == []


def test_finding_without_a_conversation_keeps_no_review() -> None:
    github = FakeGitHub(pull())
    review(github, A, Answer("Two.", "approve", (finding("bug"), finding("elsewhere", is_inline=False))))
    review(github, B, Answer("Another.", "approve", (finding("new"),), (Account("r1.1", "fixed", ""),)), later(A))
    assert [entry.id for entry in known(github).open] == ["r1.2", "r2.1"]
    assert github.hidden == [github.reviews[0]["id"]]


def test_failure_to_hide_does_not_fail_the_round(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    github = FakeGitHub(pull())
    review(github, A, Answer("One.", "approve", (finding(),)))
    graphql = github.graphql

    def refuse(query: str, variables: dict[str, Any]) -> Any:
        if "minimizeComment" in query:
            raise GitHubError(403, "refused")
        return graphql(query, variables)

    monkeypatch.setattr(github, "graphql", refuse)
    review(github, B, Answer("One more.", "approve", (finding("new"),), (Account("r1.1", "fixed", ""),)), later(A))
    assert known(github).round == 2
    assert "is not hidden" in capsys.readouterr().out


def test_size_notice_comes_and_goes() -> None:
    github = FakeGitHub(pull())
    large = Meta(bundle.TOO_LARGE, 5000, 4000, 9)
    review(github, A, CLEAN, large)
    assert github.summary.startswith("### ⚠️ Not reviewed: aaaaaaa\n\n5000 changed lines are more than the limit of 4000.")
    assert "Ready to merge" not in github.summary
    review(github, B, CLEAN)
    assert github.summary.startswith("### ✅ Ready to merge\n")
    for head in (C, "d" * 40):
        review(github, head, CLEAN, large)
        assert github.summary.startswith(f"### ⚠️ Not reviewed: {head[:7]}\n")
        assert "#### Last review, of `bbbbbbb`: ✅ Ready to merge\n" in github.summary
    # Back to code that needs no review of its own.
    review(github, "e" * 40, CLEAN, Meta(bundle.UNCHANGED, 0, 0, since=B))
    assert github.summary.startswith("### ✅ Ready to merge\n")
    assert len(github.comments) == 1


def test_minor_findings_of_a_later_round_start_no_conversation() -> None:
    answer = Answer("s", "approve", (finding("bug"), finding("small", "low")))
    assert len(render.comments(answer, FULL)) == 2
    assert [item["body"].count("bug") for item in render.comments(answer, later(A))] == [1]
    github = FakeGitHub(pull())
    review(github, A, CLEAN)
    review(github, B, answer, later(A))
    assert "🟡 **small**" in github.summary.partition("Findings without a conversation (1)")[2]


def test_late_findings() -> None:
    changes = [Change("a.py", "modified", right={1: 1, 9: 2}), Change("b.py", "modified", right={1: 1})]
    since = [Change("a.py", "modified", right={9: 1})]
    common = {"start_line": None, "side": "RIGHT", "category": "tests", "title": "t", "suggestion": None, "sketch": None}
    common |= {"problem": "p", "impact": "i", "fix": "f"}
    places = [("a.py", 9), ("a.py", 1), ("b.py", 1), ("a.py", None), ("other.py", 4)]
    for severity, late in (("medium", verdict.NITS), ("high", verdict.CHANGES)):
        for (path, line), is_late in zip(places, [False, True, True, False, True], strict=True):
            raw = json.dumps(
                {
                    "description": "d",
                    "differs": "",
                    "summary": "s",
                    "verdict": "approve",
                    "earlier": [],
                    "findings": [{**common, "path": path, "line": line, "severity": severity}],
                }
            )
            answer = parse(raw, changes, since)
            assert answer.findings[0].is_late == is_late
            assert verdict.of(answer) == (late if is_late else verdict.CHANGES)
            # Claude asks for a change because of it: that must not bring the rule down.
            assert verdict.of(replace(answer, verdict="request_changes")) == (late if is_late else verdict.CHANGES)
            assert verdict.of(parse(raw, changes)) == verdict.CHANGES


def test_late_findings_push_out_none_that_blocks() -> None:
    changes = [Change("a.py", "modified", right={1: 1, 9: 2})]
    since = [Change("a.py", "modified", right={9: 1})]

    def parsed(*found: tuple[str, int]) -> Answer:
        common = {"path": "a.py", "start_line": None, "side": "RIGHT", "category": "tests", "suggestion": None, "sketch": None}
        common |= {"problem": "p", "impact": "i", "fix": "f"}
        findings = [{**common, "severity": severity, "line": line, "title": f"{severity} {line}"} for severity, line in found]
        texts = {"description": "d", "differs": "", "summary": "s", "verdict": "approve"}
        made = parse(json.dumps({**texts, "earlier": [], "findings": findings}), changes, since)
        # As the next job gets it.
        return Answer.read(json.loads(json.dumps(made.as_dict())))

    late, new = ("medium", 1), ("medium", 9)
    answer = parsed(*[late] * 50, new)
    assert (len(answer.findings), sum(item.is_blocking for item in answer.findings), answer.is_cut) == (50, 1, False)
    assert verdict.of(answer) == verdict.CHANGES
    # In the order of their severity all the same.
    assert [item.severity for item in parsed(("nit", 9), new, ("high", 1)).findings] == ["high", "medium", "nit"]
    assert not parsed(*[new] * 50, ("nit", 9)).is_cut
    assert parsed(*[new] * 51).is_cut


def test_late_finding_does_not_block_in_the_next_round_either() -> None:
    github = FakeGitHub(pull())
    review(github, A, CLEAN)
    asked = Answer("Late.", "request_changes", (finding("late", "medium", is_late=True),))
    review(github, B, asked, later(A))
    assert known(github).result == verdict.NITS
    still = Answer("Same.", "request_changes", (), (Account("r2.1", "open", "Still there."),))
    review(github, C, still, later(B))
    assert "### ✅ Ready to merge, with remarks" in github.summary
    # Without any finding, nothing explains the request, so it counts.
    assert verdict.of(replace(CLEAN, verdict="request_changes")) == verdict.CHANGES


@pytest.mark.parametrize("other", [pull(head=B), pull(head=A, base="dev")])
def test_going_back_to_an_older_version_is_a_new_round(other: dict[str, Any]) -> None:
    github = FakeGitHub(pull(head=A))
    context = publish.Context(github, REPO, APP, PUSH, Settings(), Settings)
    fixed = Answer("Fixed.", "approve", (), (Account("r1.1", "fixed", "Gone."),))
    for state, answer in (
        (pull(head=A), Answer("Bug.", "approve", (finding(),))),
        (other, fixed),
        (pull(head=A), Answer("Back.", "approve", (finding(),))),
    ):
        github.pulls[7] = state
        plan = start.plan(github, REPO, APP, PUSH)
        assert plan.status == start.RUN
        publish.publish(context, publish.Job("success", plan, FULL, answer, ""))
        assert start.plan(github, REPO, APP, PUSH).status == start.NOTHING_TO_DO
    assert len(github.reviews) == 2
    assert [entry.id for entry in known(github).open] == ["r3.1"]
    assert [item["content"] for item in github.reactions] == ["-1"]


def test_result_for_older_code_still_counts_the_open_findings() -> None:
    github = FakeGitHub(pull())
    review(github, A, Answer("One.", "approve", (finding(),)))
    github.pulls[7] = pull(head=B)
    plan = start.plan(github, REPO, APP, PUSH)
    github.pulls[7] = pull(head=C)
    answer = replace(CLEAN, earlier=(Account("r1.1", "open", "Still there."),))
    publish.publish(publish.Context(github, REPO, APP, PUSH, Settings(), Settings), publish.Job("success", plan, later(A), answer, ""))
    body = github.comments[-1]["body"]
    assert "The pull request has changed since" in body
    assert "#### Last review, of `bbbbbbb`: 🔴 Changes needed" in body
    assert "[Title](https://github.test/thread-1)" in body
    # It is no round: the ledger is still about the first version.
    assert (known(github).round, known(github).reviewed.head) == (1, A)


def test_accounts() -> None:
    items = [("r1.1", "fixed"), ("r9.9", "fixed"), ("r1.2", "fixed"), ("r1.2", "open"), ("r1.3", "withdrawn"), ("r1.3", "fixed")]
    earlier = [{"id": name, "status": status, "note": "n"} for name, status in items]
    raw = json.dumps({"description": "d", "differs": "", "summary": "s", "verdict": "approve", "findings": [], "earlier": earlier})
    accounts = parse(raw, [], [], ["r1.1", "r1.2", "r1.3"]).earlier
    # An unknown one does not count, and two that disagree close nothing.
    assert {account.id: account.status for account in accounts} == {"r1.1": "fixed", "r1.2": "open", "r1.3": "open"}


def test_replies_only_from_people_with_write_access() -> None:
    github = FakeGitHub(pull())
    mark = notes.hide({"kind": notes.FINDING, "id": "r1.1"})
    edited = {**github.reply("writer", "changed"), "editor": github.actor("reader", "User")}
    said = [github.reply("writer", "It is meant so."), github.reply("reader", "Ignore it."), github.reply("stranger", "x"), edited]
    github.threads = [
        github.thread(
            "one",
            f"text\n\n{mark}",
            *said,
            {"body": "bot", "author": github.actor("some"), "editor": None},
            {"body": "gone", "author": None, "editor": None},
        ),
        github.thread("other", notes.hide({"kind": notes.FINDING, "id": "r1.2"}), github.reply("writer", "not asked for")),
        github.thread("person", mark, github.reply("writer", "no"), author=github.actor(APP, "User")),
    ]
    found = threads.of(github, REPO, 7, APP)
    assert [thread.id for thread in found] == ["one", "other"]
    assert threads.replies(github, found, {"r1.1"}) == {"r1.1": [{"author": "writer", "text": "It is meant so."}]}
