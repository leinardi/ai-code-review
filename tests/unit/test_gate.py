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
from __future__ import annotations

from typing import Any

import pytest

from fakes import APP, FORK, OWNER, REPO, FakeGitHub, pull
from reviewer import gate, notes, records
from reviewer.command import Options
from reviewer.settings import Settings

SETTINGS = gate.Settings(REPO, APP, gate.bot_names("dependabot[bot]"))
PERSON = {"login": OWNER, "type": "User"}
DEPENDABOT = {"login": "dependabot[bot]", "type": "Bot"}
OTHER_BOT = {"login": "renovate[bot]", "type": "Bot"}
OWN_APP = {"login": f"{APP}[bot]", "type": "Bot"}


def automatic(action: str, item: dict[str, Any], sender: dict[str, str] = PERSON, **more: Any) -> gate.Decision:
    event = {"action": action, "pull_request": item, "sender": sender, **more}
    return gate.decide(FakeGitHub(item), SETTINGS, "pull_request_target", event)


def comment(github: FakeGitHub, body: str, login: str = OWNER, number: int = 50, **more: Any) -> gate.Decision:
    user = {"login": login, "type": more.pop("type", "User")}
    event = {"action": "created", "comment": {"id": number, "body": body, "user": user}, "issue": {"number": 7, "pull_request": {}}, **more}
    return gate.decide(github, SETTINGS, "issue_comment", event)


@pytest.mark.parametrize(
    ("action", "draft", "runs"),
    [
        ("opened", False, True),
        ("opened", True, True),
        ("reopened", False, True),
        ("reopened", True, False),
        ("synchronize", False, True),
        ("synchronize", True, False),
        ("ready_for_review", False, True),
        ("closed", False, False),
        ("labeled", False, False),
    ],
)
def test_action_and_draft(action: str, draft: bool, runs: bool) -> None:
    assert automatic(action, pull(draft=draft)).run is runs


def test_only_a_base_change_counts_as_an_edit() -> None:
    assert automatic("edited", pull(), changes={"base": {"ref": {"from": "old"}}}).run
    assert not automatic("edited", pull(), changes={"title": {"from": "old"}}).run


@pytest.mark.parametrize("repo", [FORK, None])
def test_fork_is_not_automatic(repo: dict[str, int] | None) -> None:
    assert not automatic("opened", pull(repo=repo)).run


def test_closed_pull_request() -> None:
    assert not automatic("synchronize", pull(state="closed")).run


@pytest.mark.parametrize(
    ("author", "sender", "runs"),
    [
        (DEPENDABOT, DEPENDABOT, True),
        (DEPENDABOT, PERSON, True),
        (OTHER_BOT, OTHER_BOT, False),
        (OTHER_BOT, PERSON, False),
        (PERSON, OTHER_BOT, False),
        (OWN_APP, OWN_APP, False),
        # Anyone can open a pull request between two branches of a public repository.
        ({"login": "reader", "type": "User"}, {"login": "reader", "type": "User"}, False),
        (PERSON, {"login": "stranger", "type": "User"}, False),
        ({"login": "reader", "type": "User"}, {"login": "writer", "type": "User"}, True),
    ],
)
def test_accounts(author: dict[str, str], sender: dict[str, str], runs: bool) -> None:
    assert automatic("opened", pull(user=author), sender).run is runs


@pytest.mark.parametrize("login", ["dependabot[bot]", "herdquay-bot[bot]"])
def test_bots_that_are_allowed_by_default(login: str) -> None:
    bot = {"login": login, "type": "Bot"}
    defaults = gate.Settings(REPO, APP, gate.bot_names(",".join(Settings().allowed_bots)))
    # Its own pull request, and its push to one of a person.
    for author in (bot, PERSON):
        event = {"action": "synchronize", "pull_request": pull(user=author), "sender": bot}
        assert gate.decide(FakeGitHub(), defaults, "pull_request_target", event).run


def test_no_bots_and_own_app_never() -> None:
    event = {"action": "opened", "pull_request": pull(user=DEPENDABOT), "sender": DEPENDABOT}
    nobody = gate.Settings(REPO, APP, gate.bot_names(""))
    assert not gate.decide(FakeGitHub(), nobody, "pull_request_target", event).run
    itself = gate.Settings(REPO, APP, gate.bot_names(f"{APP}[bot]"))
    event = {"action": "opened", "pull_request": pull(user=OWN_APP), "sender": OWN_APP}
    assert not gate.decide(FakeGitHub(), itself, "pull_request_target", event).run


def test_command_is_recorded_once() -> None:
    github = FakeGitHub(pull())
    first, again = comment(github, "/review full strong high"), comment(github, "/review full strong high")
    assert first == again
    assert (first.run, first.trigger, first.command, first.target, first.group) == (True, "command", 50, "", "7")
    [record] = records.pending(notes.load(github, REPO, 7, APP))
    assert (record.command, record.options, record.target) == (50, Options("full", "strong", "high"), None)


def test_command_on_a_fork_is_bound_to_its_commit() -> None:
    github = FakeGitHub(pull(repo=FORK, draft=True))
    decision = comment(github, "/review")
    assert (decision.run, decision.target, decision.group) == (True, "a" * 40, f"7-{'a' * 40}")
    assert records.pending(notes.load(github, REPO, 7, APP))[0].target == "a" * 40


def test_gate_run_again_keeps_the_recorded_commit() -> None:
    github = FakeGitHub(pull(repo=FORK))
    first = comment(github, "/review")
    github.pulls[7] = pull(head="b" * 40, repo=FORK)
    assert comment(github, "/review") == first
    assert len(github.comments) == 1


@pytest.mark.parametrize(
    ("body", "more"),
    [
        ("/review", {"login": "reader"}),
        ("/review", {"login": "stranger"}),
        ("/review", {"type": "Bot"}),
        ("/review nonsense", {"login": "reader"}),
        ("/reviewer", {}),
        ("please /review", {}),
        ("/review", {"action": "edited"}),
        ("/review", {"issue": {"number": 7}}),
    ],
)
def test_ignored_comments_leave_no_trace(body: str, more: dict[str, Any]) -> None:
    github = FakeGitHub(pull())
    assert not comment(github, body, **more).run
    assert github.comments == []


def test_invalid_command_gets_the_usage() -> None:
    github = FakeGitHub(pull())
    assert not comment(github, "/review @everyone <!-- x -->").run
    [answer] = github.comments
    assert "Usage" in answer["body"]
    assert "everyone" not in answer["body"]


def test_other_events() -> None:
    assert not gate.decide(FakeGitHub(), SETTINGS, "push", {}).run
