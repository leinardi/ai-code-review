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
"""The review and publish jobs together, over the orders GitHub can run them in."""

from __future__ import annotations

from typing import Any

import pytest

from fakes import APP, FORK, REPO, FakeGitHub, pull
from reviewer import bundle, cli, notes, publish, reactions, records, start
from reviewer.bundle import Meta
from reviewer.command import Options
from reviewer.contract import Account, Answer, Finding
from reviewer.github import GitHubError
from reviewer.settings import Settings
from reviewer.start import Plan, Request

A, B = "a" * 40, "b" * 40
PUSH = Request("auto", "synchronize", 7, 0, "")
STRONG = Options("full", "strong", "high")
META = Meta(bundle.REVIEW, 10, 100, 2, ("go.sum",), "opus", "medium")
FINDING = Finding("a.py", 3, 0, "RIGHT", "high", "correctness", "Title", "Problem", "Impact", "Fix", None, is_inline=True)
ANSWER = Answer("Summary.", "approve", (FINDING,))


def command(number: int, target: str = "") -> Request:
    return Request("command", "created", 7, number, target)


def ask(github: FakeGitHub, number: int, options: Options = STRONG, target: str | None = None) -> Request:
    """What the gate does for an authorised command."""
    records.write(github, 7, notes.load(github, REPO, 7, APP), records.Command(number, options, target))
    return command(number, target or "")


def begin(github: FakeGitHub, request: Request = PUSH) -> Plan:
    return start.plan(github, REPO, APP, request)


def end(github: FakeGitHub, plan: Plan | None, request: Request = PUSH, result: str = "success", **more: Any) -> bool:
    given: dict[str, Any] = {"meta": META, "answer": ANSWER, "limit_resets": None} | {
        key: more.pop(key) for key in list(more) if key != "stop_after_post"
    }
    if result != "success":
        given["answer"] = None
    context = publish.Context(github, REPO, APP, request, Settings(), Settings, **more)
    return publish.publish(context, publish.Job(result, plan, run_url="https://run.test", **given))


def is_open(github: FakeGitHub, number: int) -> bool:
    [record] = [record for record in records.of(notes.load(github, REPO, 7, APP)) if record.command == number]
    return record.is_open


def test_automatic_review_takes_the_newest_commit_and_runs_once() -> None:
    github = FakeGitHub(pull(head=B))
    plan = begin(github)
    assert plan.status == start.RUN
    assert plan.identity is not None
    assert plan.identity.head == B
    assert end(github, plan)
    assert [(review["commit"], review["event"]) for review in github.reviews] == [(B, "COMMENT")]
    assert begin(github).status == start.NOTHING_TO_DO
    # A second publish of the same review, as two jobs that both started before either posted.
    assert end(github, plan)
    assert len(github.reviews) == 1
    assert len(github.comments) == 1


@pytest.mark.parametrize("change", ["base", "merge base", "head"])
def test_changed_identity_is_reviewed_again_and_never_attached(change: str) -> None:
    github = FakeGitHub(pull(head=A))
    done = begin(github)
    end(github, done)
    running = begin(github, ask(github, 50))
    if change == "base":
        github.pulls[7] = pull(head=A, base="other")
    elif change == "head":
        github.pulls[7] = pull(head=B)
    else:
        github.merge_bases[("main", A)] = "n" * 40
    end(github, running, command(50))
    assert len(github.reviews) == 1
    assert "### ⚠️ Outdated review\n\nThis is about commit aaaaaaa against `main`." in github.comments[-1]["body"]
    assert begin(github).status == start.RUN


def test_inline_comments_github_refuses_go_into_the_text() -> None:
    github = FakeGitHub(pull())
    end(github, begin(github))
    assert [(item["path"], item["line"]) for item in github.inline] == [("a.py", 3)]
    assert "**Problem:** Problem" not in github.summary
    github = FakeGitHub(pull())
    github.refuse_inline = 422
    end(github, begin(github))
    assert github.inline == []
    assert "**Problem:** Problem" in github.summary.partition("Findings without a conversation (1)")[2]
    assert len(github.reviews) == 1


def test_size_notice_is_said_once_but_always_answers_a_command() -> None:
    github = FakeGitHub(pull(head=A))
    large = Meta(bundle.TOO_LARGE, 5000, 4000, 9)
    assert end(github, begin(github), meta=large, answer=None)
    github.pulls[7] = pull(head=B)
    plan = begin(github)
    assert plan.status == start.RUN
    end(github, plan, meta=large, answer=None)
    assert len(github.comments) == 1
    assert "Comment `/review`" in github.comments[0]["body"]
    request = ask(github, 50)
    end(github, begin(github, request), request, meta=large, answer=None)
    assert not is_open(github, 50)
    assert "Split the pull request" in github.summary
    assert github.reviews == []


def test_missing_answer_is_a_failure() -> None:
    github = FakeGitHub(pull())
    assert not end(github, begin(github), answer=None)
    assert not end(github, begin(github), meta=None)
    assert github.reviews == []


def test_used_up_plan_is_explained() -> None:
    github = FakeGitHub(pull())
    end(github, begin(github), result="failure", limit_resets=1798058298)
    assert "no usage left until 23 December, 20:38 UTC" in github.comments[0]["body"]


def test_failure_of_an_automatic_review_recommends_to_repeat_the_run() -> None:
    github = FakeGitHub(pull())
    end(github, begin(github), result="failure")
    assert "Choose **Re-run failed jobs** in the log, or comment `/review`, to try again." in github.summary
    # What started the run counts, and not that it serves a command that a push has cancelled.
    ask(github, 50)
    plan = begin(github)
    assert plan.command == 50
    end(github, plan, result="failure")
    assert "**Re-run failed jobs**" in github.summary
    request = ask(github, 51)
    end(github, begin(github, request), request, result="failure")
    assert "log](https://run.test)). Comment `/review` to try again." in github.summary


def test_reaction_shows_the_newest_result() -> None:
    github = FakeGitHub(pull(head=A))
    github.reactions.append({"id": 99, "content": "heart", "user": {"login": "owner"}})

    def own() -> list[str]:
        return [item["content"] for item in github.reactions if item["id"] != 99]

    reactions.start(github, 7)
    end(github, begin(github))
    assert own() == ["-1"]
    github.pulls[7] = pull(head=B)
    reactions.start(github, 7)
    end(github, begin(github), result="cancelled")
    assert own() == ["-1", "eyes"]
    end(github, begin(github), answer=Answer("Fine.", "approve", (), (Account("r1.1", "fixed", "Gone."),)))
    assert own() == ["+1"]
    assert len(github.reactions) == 2


def test_cancelled_run_takes_only_the_eyes_of_the_app(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    github = FakeGitHub(pull())
    for name, value in {"PR": "7", "APP_SLUG": APP}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(cli, "_api", lambda: github)
    github.reactions.append({"id": 99, "content": "eyes", "user": {"login": "owner"}})
    end(github, begin(github))
    reactions.start(github, 7)
    for text in ("The App's 👀 is removed.", "The App has no 👀 there."):
        assert cli.main(["cancelled"]) == 0
        assert [item["content"] for item in github.reactions] == ["eyes", "-1"]
        assert capsys.readouterr().out == f"{text}\n"

    def fail(_: str) -> None:
        raise GitHubError(403, "x")

    # Only decoration, so the job does not fail. It says that it did nothing.
    github.on_read = fail
    assert cli.main(["cancelled"]) == 0
    assert capsys.readouterr().out.startswith("::warning::The App's 👀 may still be there: ")


def test_no_reaction_for_older_code() -> None:
    github = FakeGitHub(pull(head=A))
    clean = Answer("Fine.", "approve", ())
    end(github, begin(github), answer=clean)
    assert [item["content"] for item in github.reactions] == ["+1"]
    # The review of B ends after a push to C: it says nothing about C.
    github.pulls[7] = pull(head=B)
    plan = begin(github)
    github.pulls[7] = pull(head="c" * 40)
    end(github, plan)
    assert [item["content"] for item in github.reactions] == ["+1"]
    end(github, begin(github), result="failure")
    assert github.reactions == []


def test_commit_github_refuses_becomes_a_comment() -> None:
    github = FakeGitHub(pull())
    github.refuse_review = 422
    assert end(github, begin(github))
    first, second = (note["body"] for note in github.comments)
    assert "### ⚠️ Not reviewed" in first
    assert "### ⚠️ Outdated review" in second
    assert github.reviews == []


def test_outdated_comment_does_not_count_as_reviewed() -> None:
    github = FakeGitHub(pull(head=A))
    plan = begin(github)
    github.pulls[7] = pull(head=B)
    end(github, plan)
    github.pulls[7] = pull(head=A)
    assert begin(github).status == start.RUN


def test_automatic_run_takes_over_a_cancelled_command() -> None:
    github = FakeGitHub(pull())
    request = ask(github, 50)
    assert end(github, begin(github, request), request, "cancelled")
    assert is_open(github, 50)
    plan = begin(github)
    assert (plan.command, plan.options) == (50, STRONG)
    end(github, plan)
    assert not is_open(github, 50)
    assert begin(github, request).status == start.NOTHING_TO_DO


def test_late_run_of_a_served_command_reviews_the_newer_push_it_cancelled() -> None:
    github = FakeGitHub(pull(head=A))
    request = ask(github, 50)
    end(github, begin(github, request), request)
    github.pulls[7] = pull(head=B)
    plan = begin(github, request)
    assert (plan.status, plan.command) == (start.RUN, 0)
    end(github, plan, request)
    assert begin(github, request).status == start.NOTHING_TO_DO


def test_late_run_of_a_served_command_reviews_a_draft_too() -> None:
    github = FakeGitHub(pull(head=A, draft=True))
    request = ask(github, 50)
    end(github, begin(github, request), request)
    github.pulls[7] = pull(head=B, draft=True)
    assert begin(github, request).status == start.RUN


def test_command_runs_on_code_already_reviewed() -> None:
    github = FakeGitHub(pull())
    end(github, begin(github))
    request = ask(github, 50)
    plan = begin(github, request)
    assert plan.status == start.RUN
    end(github, plan, request)
    assert len(github.reviews) == 2


def test_newest_command_wins_and_replaces_the_older_one() -> None:
    github = FakeGitHub(pull())
    ask(github, 50)
    ask(github, 60, Options("incremental"))
    plan = begin(github, command(50))
    assert plan.command == 60
    end(github, plan, command(50))
    assert not is_open(github, 50)
    assert not is_open(github, 60)
    assert "Replaced" in github.comments[0]["body"]


def test_command_that_came_during_the_review_stays_open() -> None:
    github = FakeGitHub(pull())
    request = ask(github, 50)
    plan = begin(github, request)
    ask(github, 60)
    end(github, plan, request)
    assert is_open(github, 60)


def test_run_stopped_after_posting_is_recognised() -> None:
    github = FakeGitHub(pull())
    request = ask(github, 50)
    with pytest.raises(publish.Stopped):
        end(github, begin(github, request), request, stop_after_post=True)
    assert is_open(github, 50)
    plan = begin(github)
    assert plan.status == start.NOTHING_TO_DO
    end(github, plan)
    assert not is_open(github, 50)
    assert len(github.reviews) == 1


def test_older_commands_are_closed_too_after_a_stopped_run() -> None:
    github = FakeGitHub(pull())
    ask(github, 40)
    request = ask(github, 50)
    with pytest.raises(publish.Stopped):
        end(github, begin(github, request), request, stop_after_post=True)
    ask(github, 60)
    end(github, begin(github), PUSH)
    assert [is_open(github, number) for number in (40, 50, 60)] == [False, False, False]
    assert len(github.reviews) == 2


@pytest.mark.parametrize("has_plan", [True, False])
def test_failure_is_said_once_and_closes_the_record(has_plan: bool) -> None:
    github = FakeGitHub(pull())
    request = ask(github, 50)
    plan = begin(github, request) if has_plan else None
    assert not end(github, plan, request, "failure")
    assert not end(github, plan, request, "failure")
    assert not is_open(github, 50)
    assert sum("Not reviewed" in note["body"] for note in github.comments) == 1
    assert github.reviews == []


def test_failure_does_not_count_as_reviewed() -> None:
    github = FakeGitHub(pull())
    end(github, begin(github), result="failure")
    assert begin(github).status == start.RUN


def test_edited_record_is_ignored() -> None:
    github = FakeGitHub(pull())
    request = ask(github, 50)
    github.comments[0]["editor"] = github.actor("owner", "User")
    plan = begin(github, request)
    assert (plan.command, plan.options) == (0, Options())


def test_rules_are_checked_again_at_the_start() -> None:
    github = FakeGitHub(pull(draft=True))
    assert begin(github).status == start.NOTHING_TO_DO
    assert begin(github, Request("auto", "opened", 7, 0, "")).status == start.RUN
    github.pulls[7] = pull(state="closed")
    assert begin(github).status == start.NOTHING_TO_DO
    github.pulls[7] = pull(repo=FORK)
    assert begin(github).status == start.NOTHING_TO_DO


def test_fork_commit_that_is_still_the_head() -> None:
    github = FakeGitHub(pull(head=A, repo=FORK))
    request = ask(github, 50, target=A)
    plan = begin(github, request)
    assert (plan.status, plan.options) == (start.RUN, STRONG)
    end(github, plan, request)
    assert github.reviews[0]["commit"] == A
    assert not is_open(github, 50)


def test_fork_commit_nobody_authorised_is_not_reviewed() -> None:
    github = FakeGitHub(pull(head=B, repo=FORK))
    request = ask(github, 50, target=A)
    plan = begin(github, request)
    assert plan.status == start.MOVED
    end(github, plan, request)
    assert "Comment `/review`" in github.summary
    assert not is_open(github, 50)


def test_fork_with_a_newer_command_is_not_asked_for_another() -> None:
    github = FakeGitHub(pull(head=B, repo=FORK))
    old, new = ask(github, 50, target=A), ask(github, 60, target=B)
    end(github, begin(github, old), old)
    assert "Comment `/review`" not in github.summary
    assert is_open(github, 60)
    plan = begin(github, new)
    assert plan.identity is not None
    assert plan.identity.head == B


def test_newest_command_for_the_same_fork_commit_wins() -> None:
    github = FakeGitHub(pull(head=A, repo=FORK))
    old = ask(github, 50, Options(), target=A)
    ask(github, 60, STRONG, target=A)
    plan = begin(github, old)
    assert (plan.command, plan.options) == (60, STRONG)
    end(github, plan, old)
    assert not is_open(github, 50)
    assert not is_open(github, 60)


def test_plan_survives_the_trip_between_jobs() -> None:
    github = FakeGitHub(pull())
    plan = begin(github, ask(github, 50))
    assert Plan.read(plan.as_dict()) == plan
    skipped = Plan(start.NOTHING_TO_DO, "reason")
    assert Plan.read(skipped.as_dict()) == skipped
