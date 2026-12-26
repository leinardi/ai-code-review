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
"""A closed pull request whose target branch is deleted has nothing left to compare. No job fails for that."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_recovery import CLEAN, META, WRONG, A, B, Runs

from fakes import APP, BASIS, OWNER, REPO, FakeGitHub, pull
from reviewer import accept, checks, cli, identity, notes, publish, reactions, settings, start
from reviewer.contract import Answer
from reviewer.github import GitHubError


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Runs:
    return Runs(monkeypatch, tmp_path)


def close(github: FakeGitHub) -> None:
    """What GitHub does when somebody deletes the target branch."""
    github.pulls[7] = pull(state="closed")
    github.gone.add("main")


def close_before(github: FakeGitHub, what: str, number: int = 1) -> None:
    """Closes it right before a read, which can be the one after the pull request was read as open."""
    seen: list[str] = []

    def look(path: str) -> None:
        if path.startswith(what):
            seen.append(path)
            if len(seen) == number:
                close(github)

    github.on_read = look


def test_gone_before_the_start(runs: Runs) -> None:
    close_before(runs.github, "compare")
    plan = runs.plan()
    assert (plan.status, plan.reason, plan.identity) == (start.NOTHING_TO_DO, "the pull request is not open any more", None)
    assert runs.finish(plan)
    assert runs.github.comments == runs.github.checks == []


@pytest.mark.parametrize(
    ("result", "is_done", "left"), [("success", True, ["heart"]), ("failure", False, ["heart"]), ("cancelled", True, ["heart", "eyes"])]
)
def test_gone_between_the_review_and_publish(runs: Runs, result: str, is_done: bool, left: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    plan = runs.plan()
    runs.github.reactions.append({"id": 99, "content": "heart", "user": {"login": "owner"}})
    reactions.start(runs.github, 7)
    close(runs.github)
    assert runs.finish(plan, META, CLEAN if result == "success" else None, result=result) == is_done
    assert (runs.states, runs.reactions, runs.github.comments, runs.github.checks) == ([], left, [], [])
    assert ("#7 is closed, and its target branch is gone" in capsys.readouterr().out) == (result != "cancelled")


@pytest.mark.parametrize(("answer", "number"), [*((WRONG, number) for number in range(1, 5)), *((CLEAN, number) for number in range(1, 7))])
def test_gone_at_any_time_during_publish(runs: Runs, answer: Answer, number: int, capsys: pytest.CaptureFixture[str]) -> None:
    """The fourth comparison for a clean answer comes right after the approval."""
    plan = runs.plan()
    reactions.start(runs.github, 7)
    close_before(runs.github, "compare", number)
    assert runs.finish(plan, META, answer)
    assert runs.github.pulls[7]["state"] == "closed"
    assert "eyes" not in runs.reactions
    assert "::warning::" not in capsys.readouterr().out


def test_gone_between_two_reads_of_settle(runs: Runs) -> None:
    close_before(runs.github, "compare")
    assert checks.settle(runs.github, REPO, APP, 7, settings.Reader(runs.github))
    assert runs.github.checks == []


def test_gone_after_the_check_turned_green(runs: Runs) -> None:
    def look(_: str) -> None:
        if any(run["conclusion"] == checks.GREEN for run in runs.github.checks):
            close(runs.github)

    runs.github.on_write = look
    assert runs.finish(runs.plan(), META, CLEAN)
    assert (runs.states, runs.check, runs.reactions) == (["APPROVED"], checks.GREEN, ["+1"])


@pytest.mark.parametrize("number", range(1, 4))
def test_gone_during_the_other_ways_to_publish(runs: Runs, number: int) -> None:
    runs.publish(CLEAN)
    closing: list[Callable[[], None]] = [
        lambda: publish.reconcile(runs.context(), may_review=True),
        lambda: accept.accept(runs.context(50), is_repeated=False),
    ]
    for run in closing:
        runs.github.pulls[7] = pull()
        runs.github.gone.clear()
        close_before(runs.github, "compare", number)
        run()
        assert runs.github.pulls[7]["state"] == "closed"


@pytest.mark.parametrize("approve", [settings.ON, settings.BLOCKED])
@pytest.mark.parametrize("number", range(1, 4))
def test_gone_during_the_gate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, approve: str, number: int, capsys: pytest.CaptureFixture[str]) -> None:
    """The other pull request had the same code before the push, so its check needs a new look all the same."""
    github = FakeGitHub(pull(7, draft=True), pull(8, head=B))
    checks.block(github, APP, (A, "main"), settings.Settings(approve=settings.BLOCKED, problems=("approve: x",)))
    known = replace(settings.Settings(), approve=approve)
    event = {"action": "synchronize", "before": B, "pull_request": github.pulls[7], "sender": {"login": OWNER, "type": "User"}}
    (tmp_path / "event.json").write_text(json.dumps(event), encoding="utf-8")
    values = {"GITHUB_REPOSITORY": REPO, "APP_SLUG": APP, "SETTINGS": json.dumps(known.as_dict()), "HAS_CHECKS": "true"}
    values |= {"GITHUB_EVENT_PATH": str(tmp_path / "event.json"), "GITHUB_EVENT_NAME": "pull_request_target"}
    for name, value in {**values, "GITHUB_OUTPUT": str(tmp_path / "output")}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(cli, "_api", lambda: github)
    close_before(github, "compare", number)
    assert cli.run_gate() == 0
    assert "unshared=8\n" in (tmp_path / "output").read_text(encoding="utf-8")
    assert ("target branch is gone" in capsys.readouterr().out) == (github.pulls[7]["state"] == "closed")


def test_gone_before_the_check_is_unblocked(runs: Runs) -> None:
    checks.block(runs.github, APP, (A, "main"), settings.Settings(approve=settings.BLOCKED, problems=("approve: x",)))
    close_before(runs.github, "compare")
    assert not checks.unblock(runs.github, REPO, APP, 7, BASIS)
    assert runs.check == checks.RED


def fail(*_: Any) -> None:
    raise GitHubError(404, "Not Found")


@pytest.mark.parametrize("why", ["branch is there", "open"])
def test_comparison_that_fails_for_another_reason_still_does(runs: Runs, why: str) -> None:
    runs.github.gone.add("main")
    if why == "branch is there":
        runs.github.pulls[7] = pull(state="closed")
        # Only the comparison does not find it, as for a commit that is not there.
        runs.github.on_read = lambda path: runs.github.gone.clear() if path.startswith("git/") else None
    with pytest.raises(GitHubError) as raised:
        identity.of(runs.github, runs.github.pulls[7])
    assert not isinstance(raised.value, identity.Gone)
    runs.github.gone.add("main")
    with pytest.raises(GitHubError):
        runs.finish(start.Plan(start.RUN, "", identity.Identity(A, "main", "m" * 40)), META, CLEAN)


@pytest.mark.parametrize("what", ["pulls", "git"])
def test_error_of_the_second_look_does_not_replace_the_first(runs: Runs, what: str) -> None:
    close(runs.github)
    found = runs.github.pulls[7]

    def look(path: str) -> None:
        if path.startswith(what):
            raise GitHubError(502, "x")

    runs.github.on_read = look
    with pytest.raises(GitHubError) as raised:
        identity.of(runs.github, found)
    assert (raised.value.status, isinstance(raised.value, identity.Gone)) == (404, False)


@pytest.mark.parametrize("what", ["notes", "write"])
def test_other_things_that_are_missing_still_fail(runs: Runs, monkeypatch: pytest.MonkeyPatch, what: str) -> None:
    plan = runs.plan()
    close(runs.github)
    runs.github.gone.clear()
    where: Any = notes if what == "notes" else runs.github
    monkeypatch.setattr(where, "load" if what == "notes" else "post", fail)
    with pytest.raises(GitHubError):
        runs.finish(plan, META, CLEAN)


def test_branch_name_with_a_slash(runs: Runs) -> None:
    asked: list[str] = []
    runs.github.on_read = asked.append
    runs.github.pulls[7] = pull(base="feature/x y", state="closed")
    runs.github.gone.add("feature/x y")
    with pytest.raises(identity.Gone):
        identity.of(runs.github, runs.github.pulls[7])
    assert asked[-1] == "git/ref/heads/feature/x%20y"
