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
"""`/review accept` from the comment to the check, through the gate and the publish job."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_recovery import BUG, CLEAN, CUT, META, NEWS, SMALL, WRONG, A, B, C, Ended, Runs

from fakes import APP, FORK, OWNER
from reviewer import acceptance, approval, checks, cli, command, ledger, notes, reactions, records, render, settings, summary, verdict
from reviewer.contract import Answer
from reviewer.github import GitHubError

ACCOUNT = 11
SMELL = replace(BUG, title="Smell", severity="low")
OTHER = replace(BUG, title="Other")
MORE = Answer("Another.", "request_changes", (OTHER,))
BARE = Answer("I do not like it.", "request_changes", ())
ACCEPT = "/review accept It is meant so."


def owned(account: int = ACCOUNT, kind: str = "User", login: str = OWNER) -> dict[str, Any]:
    return {"owner": {"login": login, "id": account, "type": kind}}


class Owner(Runs):
    """The jobs of one pull request, and the owner of the repository who comments there."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
        super().__init__(monkeypatch, root)
        self.github.others["/repos/owner/repo"] = owned()

    def say(self, body: str = ACCEPT, login: str = OWNER) -> dict[str, Any]:
        return self.github.write(self.github.comments, body, author=self.github.actor(login, "User"))

    def gate(self, note: dict[str, Any], *, account: int = ACCOUNT, repository: dict[str, Any] | None = None) -> dict[str, str]:
        """The outputs of the gate job for this comment."""
        user = {"login": note["author"]["login"], "type": "User", "id": account}
        what = {"id": note["databaseId"], "body": note["body"], "user": user, "created_at": note["updatedAt"]}
        event = {"action": "created", "comment": what, "issue": {"number": 7, "pull_request": {}}, "repository": repository or owned()}
        path, output = self.output.with_name("event.json"), self.output.with_name("gate")
        path.write_text(json.dumps(event), encoding="utf-8")
        output.write_text("", encoding="utf-8")
        self.set(GITHUB_EVENT_PATH=str(path), GITHUB_EVENT_NAME="issue_comment", GITHUB_OUTPUT=str(output))
        assert cli.run_gate() == 0
        self.set(GITHUB_OUTPUT=str(self.output))
        return dict(line.split("=", maxsplit=1) for line in output.read_text(encoding="utf-8").splitlines())

    def set(self, **values: str) -> None:
        known = {"SETTINGS": json.dumps(settings.fetch(self.github).as_dict()), "HAS_CHECKS": "true"}
        for name, value in {**known, **values}.items():
            self.monkeypatch.setenv(name, value)

    def serve(self, gate: dict[str, str], *, attempt: int = 1) -> int:
        """The publish job. The review job was skipped, so it has no outputs. attempt: which run of the workflow this is."""
        assert (gate["run"], gate["accept"]) == ("false", "true")
        self.output.write_text("", encoding="utf-8")
        empty = dict.fromkeys(("PLAN", "META", "ANSWER", "LIMIT_RESETS"), "")
        self.set(REQUEST=gate["request"], REVIEW_RESULT="skipped", GITHUB_RUN_ATTEMPT=str(attempt), **empty)
        return cli.run_publish()

    def serve_until(self, gate: dict[str, str], is_end: Callable[[str], bool]) -> None:
        """A publish job whose runner ends right after a call that changes something."""

        def look(path: str) -> None:
            if is_end(path):
                raise Ended

        self.github.on_write = look
        with pytest.raises(Ended):
            self.serve(gate)
        self.github.on_write = lambda path: None

    def accept(self, body: str = ACCEPT) -> dict[str, Any]:
        note = self.say(body)
        assert self.serve(self.gate(note)) == 0
        return note

    @property
    def receipts(self) -> list[dict[str, Any]]:
        return [note for note in self.github.comments if '"kind": "accepted"' in note["body"]]

    @property
    def replies(self) -> list[str]:
        return [note["body"].partition("\n\n<!--")[0] for note in self.github.comments if '"kind": "usage"' in note["body"]]

    def delete(self, note: dict[str, Any]) -> None:
        self.github.comments = [item for item in self.github.comments if item is not note]

    @property
    def threads(self) -> list[str]:
        """The output for resolve.yaml."""
        [line] = [line for line in self.output.read_text(encoding="utf-8").splitlines() if line.startswith("threads=")]
        found: list[str] = json.loads(line.partition("=")[2])
        return found


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Owner:
    return Owner(monkeypatch, tmp_path)


def is_nothing_accepted(runs: Owner) -> bool:
    return not runs.receipts and "APPROVED" not in runs.states and runs.check != checks.GREEN and not runs.github.comment_reactions


# What it does.


def test_acceptance_from_the_comment_to_the_check(runs: Owner) -> None:
    runs.publish(Answer("Two.", "request_changes", (BUG, SMELL)))
    assert (runs.states, runs.check) == (["CHANGES_REQUESTED"], checks.RED)
    note = runs.accept()
    [receipt] = acceptance.read(runs.notes)
    assert (receipt.command, receipt.by, receipt.reason) == (note["databaseId"], OWNER, "It is meant so.")
    assert [item.id for item in receipt.items] == ["r1.1", "r1.2"]
    assert "- [Bug](https://github.test/thread-1), `a.py:3`" in runs.receipts[0]["body"]
    assert (runs.states[-1], runs.check) == ("APPROVED", checks.GREEN)
    assert runs.github.summary.startswith("### ✅ Ready to merge, with accepted findings\n")
    # Their conversations are done.
    assert runs.threads == ["thread-1", "thread-2"]
    assert [item["content"] for item in runs.github.reactions] == ["confused"]
    assert [item["content"] for item in runs.github.comment_reactions[note["databaseId"]]] == [acceptance.MARK]
    assert runs.replies == []
    # A later round goes on from there.
    runs.push(B)
    runs.publish(CLEAN, meta=NEWS)
    assert (runs.states[-1], runs.check) == ("APPROVED", checks.GREEN)


def test_remarks_alone_and_a_request_alone_can_be_accepted(runs: Owner) -> None:
    runs.publish(BARE)
    runs.accept()
    assert (runs.states[-1], runs.check, runs.threads) == ("APPROVED", checks.GREEN, [])
    runs.push(B)
    runs.publish(Answer("One.", "approve", (SMELL,)), meta=NEWS)
    runs.accept()
    assert (len(runs.receipts), runs.record.open, runs.check) == (2, [], checks.GREEN)
    # Now there is nothing left.
    runs.accept()
    assert (len(runs.receipts), runs.check) == (2, checks.GREEN)
    assert runs.replies == ["Nothing was accepted. Nothing is open that can be accepted."]


@pytest.mark.parametrize("change", [{"user": {"login": "dependabot[bot]", "type": "Bot"}}, {"repo": FORK}, {}])
def test_where_the_app_may_not_approve_only_the_check_turns_green(runs: Owner, change: dict[str, Any]) -> None:
    runs.protect(is_safe=bool(change))
    runs.publish(WRONG)
    runs.push(A, **change)
    runs.accept()
    # Its request for changes would go on blocking.
    assert (runs.states, runs.check) == (["DISMISSED"], checks.GREEN)


def test_nothing_is_approved_with_approvals_off(runs: Owner) -> None:
    runs.github.files[settings.FILE] = "{}"
    runs.publish(WRONG)
    before = list(runs.states)
    runs.accept()
    assert (len(runs.receipts), runs.record.result, runs.states, runs.github.checks) == (1, verdict.NITS, before, [])


def test_wrong_pin_goes_on_blocking(runs: Owner) -> None:
    runs.publish(WRONG, meta=replace(META, wrong_pins=("a@b",)))
    runs.accept()
    assert (len(runs.receipts), runs.record.open) == (1, [])
    assert (runs.record.result, runs.states, runs.check) == (verdict.CHANGES, ["CHANGES_REQUESTED"], checks.RED)
    runs.accept()
    assert "Nothing is open" in runs.replies[-1]


# Who may.


@pytest.mark.parametrize(
    ("login", "account", "repository", "answer"),
    [
        (OWNER, ACCOUNT, owned(kind="Organization"), "not available in a repository of an organization"),
        ("writer", 12, owned(), "only the owner of this repository"),
        # The login of the owner, which somebody else has now.
        (OWNER, 12, owned(), "only the owner of this repository"),
        ("reader", 13, owned(), ""),
        ("stranger", 14, owned(), ""),
    ],
)
def test_only_the_owner_of_a_personal_repository(runs: Owner, login: str, account: int, repository: dict[str, Any], answer: str) -> None:
    runs.publish(WRONG)
    found = runs.gate(runs.say(login=login), account=account, repository=repository)
    assert (found["run"], found["accept"]) == ("false", "false")
    assert len(runs.replies) == bool(answer)
    assert not answer or answer in runs.replies[0]
    assert is_nothing_accepted(runs)


@pytest.mark.parametrize("now", [owned(12, login="other"), owned(kind="Organization"), owned(12), None])
def test_owner_is_asked_for_again_before_the_receipt(runs: Owner, now: dict[str, Any] | None) -> None:
    runs.publish(WRONG)
    gate = runs.gate(runs.say())
    if now is None:
        del runs.github.others["/repos/owner/repo"]
        with pytest.raises(GitHubError):
            runs.serve(gate)
        assert is_nothing_accepted(runs)
        # The job failed, so it can be repeated.
        runs.github.others["/repos/owner/repo"] = owned()
        runs.serve(gate)
        assert runs.check == checks.GREEN
        return
    runs.github.others["/repos/owner/repo"] = now
    runs.serve(gate)
    assert is_nothing_accepted(runs)
    assert "Only the owner of a personal repository" in runs.replies[0]


def test_app_and_bots_cannot_accept(runs: Owner) -> None:
    runs.publish(WRONG)
    note = runs.github.write(runs.github.comments, ACCEPT)
    event = {"id": 50, "body": note["body"], "user": {"login": f"{APP}[bot]", "type": "Bot", "id": ACCOUNT}, "created_at": note["updatedAt"]}
    path = runs.output.with_name("event.json")
    data = {"action": "created", "comment": event, "issue": {"number": 7, "pull_request": {}}, "repository": owned()}
    path.write_text(json.dumps(data), encoding="utf-8")
    runs.output.write_text("", encoding="utf-8")
    runs.set(GITHUB_EVENT_PATH=str(path), GITHUB_EVENT_NAME="issue_comment")
    cli.run_gate()
    assert "accept=false" in runs.output.read_text(encoding="utf-8")
    assert runs.replies == []


@pytest.mark.parametrize("body", ["/review accept", "/review accept   ", f"/review accept {'x' * 301}", "/review accept one\ntwo"])
def test_command_in_another_form_gets_the_usage(runs: Owner, body: str) -> None:
    runs.publish(WRONG)
    found = runs.gate(runs.say(body))
    assert (found["run"], found["accept"]) == ("false", "false")
    [reply] = runs.replies
    assert command.USAGE in reply


# What the owner has read.


def refused(runs: Owner, text: str) -> bool:
    return text in runs.replies[-1]


def test_comment_in_the_same_second_as_the_summary_is_refused(runs: Owner) -> None:
    runs.publish(WRONG)
    note = runs.say()
    summary_note = next(item for item in runs.github.comments if '"kind": "ledger"' in item["body"])
    summary_note["updatedAt"] = note["updatedAt"]
    runs.serve(runs.gate(note))
    assert is_nothing_accepted(runs)
    assert refused(runs, "Look at it again")
    runs.accept()
    assert runs.check == checks.GREEN


@pytest.mark.parametrize("when", ["gate", "publish"])
def test_newer_round_is_not_what_the_owner_has_read(runs: Owner, when: str) -> None:
    runs.publish(WRONG)
    note = runs.say()
    gate = runs.gate(note)
    runs.publish(MORE, command=runs.ask(50))
    runs.serve(runs.gate(note) if when == "gate" else gate)
    assert is_nothing_accepted(runs)
    assert refused(runs, "Look at it again")
    assert [entry.id for entry in runs.record.open] == ["r1.1", "r2.1"]


def test_push_needs_a_review_first(runs: Owner) -> None:
    runs.publish(WRONG)
    runs.push(B)
    runs.accept()
    assert is_nothing_accepted(runs)
    assert refused(runs, "no finished review of this version")


def test_summary_that_moved_to_a_new_commit_is_another_one(runs: Owner) -> None:
    runs.publish(WRONG)
    gate = runs.gate(runs.say())
    runs.push(B)
    runs.publish(None, meta=replace(NEWS, status="unchanged"))
    assert (runs.record.round, runs.record.reviewed.head) == (1, B)
    runs.serve(gate)
    assert is_nothing_accepted(runs)
    assert refused(runs, "Look at it again")


@pytest.mark.parametrize("file", [json.dumps({"approve": True, "exclude": ["!**/*.lock"]}), json.dumps({"approve": True, "exclud": []})])
def test_other_settings_need_another_review(runs: Owner, file: str) -> None:
    runs.publish(WRONG)
    gate = runs.gate(runs.say())
    runs.github.files[settings.FILE] = file
    runs.serve(gate)
    assert not runs.receipts
    assert "APPROVED" not in runs.states
    assert refused(runs, "with the settings as they are now")


def test_round_that_is_still_being_published_cannot_be_accepted(runs: Owner) -> None:
    runs.publish_until(lambda path: path.endswith("/reviews"), WRONG)
    runs.serve(runs.gate(runs.say()))
    assert is_nothing_accepted(runs)
    assert refused(runs, "Look at it again")
    runs.accept()
    assert runs.check == checks.GREEN


@pytest.mark.parametrize("change", ["deleted", "edited", "added"])
@pytest.mark.parametrize("when", ["gate", "publish"])
def test_receipt_that_came_or_went_unseen(runs: Owner, change: str, when: str) -> None:
    runs.publish(WRONG)
    runs.accept()
    runs.push(B)
    runs.publish(MORE, meta=NEWS)
    note = runs.say()
    gate = runs.gate(note)
    [first] = runs.receipts
    if change == "deleted":
        runs.delete(first)
    elif change == "edited":
        first["editor"] = runs.github.actor("writer", "User")
    else:
        body = acceptance.body(replace(acceptance.read(runs.notes)[0], command=1, reason="Another one."), {})
        runs.github.write(runs.github.comments, body)
    runs.serve(runs.gate(note) if when == "gate" else gate)
    # The command was about the other finding only.
    assert [receipt.command for receipt in acceptance.read(runs.notes) if receipt.command == note["databaseId"]] == []
    assert (runs.states[-1], runs.check) == ("CHANGES_REQUESTED", checks.RED)
    assert [entry.id for entry in runs.record.open] == (["r2.1"] if change == "added" else ["r1.1", "r2.1"])
    # The summary shows it, and the next command counts.
    assert ("| 🔴 | [Bug](" in runs.github.summary) is (change != "added")
    assert refused(runs, "Look at it again")
    runs.accept()
    assert (runs.record.open, runs.check) == ([], checks.GREEN)


def test_summary_of_an_older_version_is_written_again_first(runs: Owner) -> None:
    runs.publish(WRONG)
    [note] = [item for item in runs.github.comments if '"kind": "ledger"' in item["body"]]
    data = notes.reveal(note["body"])
    assert data is not None
    old = {name: value for name, value in data.items() if name not in ("view", "whole", "asks", "v")}
    note["body"] = f"### Changes needed\n\n{notes.hide(old)}"
    runs.accept()
    assert is_nothing_accepted(runs)
    assert refused(runs, "Look at it again")
    assert summary.digest(runs.notes)
    runs.accept()
    assert runs.check == checks.GREEN


def test_summary_that_cannot_show_everything(runs: Owner) -> None:
    long = replace(BUG, problem="é" * 900, impact="é" * 900, fix="é" * 900, is_inline=False)
    runs.publish(Answer("Many.", "request_changes", tuple(replace(long, title=f"Bug {number}") for number in range(15))))
    runs.accept()
    assert is_nothing_accepted(runs)
    assert refused(runs, "no room for everything")


@pytest.mark.parametrize("why", ["short", "cut", "blind"])
def test_missing_findings_cannot_be_accepted(runs: Owner, why: str) -> None:
    long = tuple(replace(BUG, title="é" * 200, is_inline=False) for _ in range(50))
    runs.publish({"short": Answer("Many.", "approve", (BUG, *SMALL)), "cut": CUT, "blind": Answer("Many.", "approve", long)}[why])
    assert (runs.record.is_short, runs.record.is_cut, runs.record.is_blind) == (why != "cut", why == "cut", why == "blind")
    runs.accept()
    assert is_nothing_accepted(runs)
    assert refused(runs, render.LOST if why == "blind" else "Findings are missing")


def test_without_a_review_there_is_nothing_to_accept(runs: Owner) -> None:
    runs.accept()
    assert is_nothing_accepted(runs)
    assert refused(runs, "no finished review yet")


# Runs that end too early, and are repeated.


def is_mark(path: str) -> bool:
    return path.startswith("issues/comments/") and path.endswith("/reactions")


def is_receipt(path: str) -> bool:
    return path == "issues/7/comments"


def is_page(path: str) -> bool:
    return path.startswith("issues/comments/") and not path.endswith("/reactions")


def is_approval(path: str) -> bool:
    return path.endswith("/reviews")


@pytest.mark.parametrize("is_whole", [False, True])
@pytest.mark.parametrize("then", ["nothing", "round", "notice"])
@pytest.mark.parametrize("end", [is_receipt, is_page, is_approval])
def test_repeated_run_only_does_what_is_left(runs: Owner, end: Callable[[str], bool], then: str, is_whole: bool) -> None:
    runs.publish(WRONG)
    note = runs.say()
    gate = runs.gate(note)
    runs.serve_until(gate, end)
    assert len(runs.receipts) == 1
    if then == "round":
        runs.publish(MORE, command=runs.ask(50))
    if then == "notice":
        runs.publish(None, command=runs.ask(50), result="failure")
    assert runs.serve(runs.gate(note) if is_whole else gate, attempt=2) == 0
    assert (len(runs.receipts), runs.replies) == (1, [])
    assert summary.digest(runs.notes) == acceptance.digest(runs.record)
    if then == "round":
        # What came later is not accepted, and its request for changes stays.
        assert [entry.id for entry in runs.record.open] == ["r2.1"]
        assert (runs.states[-1], runs.check) == ("CHANGES_REQUESTED", checks.RED)
        assert approval.is_requesting(runs.github, 7, APP)
    else:
        assert (runs.states[-1], runs.check) == ("APPROVED", checks.GREEN)
    assert (runs.github.summary.startswith("### ⚠️ Not reviewed")) is (then == "notice")


@pytest.mark.parametrize("change", [{"user": {"login": "dependabot[bot]", "type": "Bot"}}, {}])
def test_repeated_run_leaves_the_request_of_a_newer_round(runs: Owner, change: dict[str, Any]) -> None:
    runs.push(A, **change)
    runs.publish(WRONG)
    gate = runs.gate(runs.say())
    runs.serve_until(gate, is_receipt)
    runs.push(B, **change)
    runs.publish(MORE, meta=NEWS)
    runs.serve(gate)
    assert (runs.states[-1], runs.check) == ("CHANGES_REQUESTED", checks.RED)
    # Neither does it take one back that is about another version.
    runs.push(C, **change)
    runs.serve(gate)
    assert runs.states[-1] == "CHANGES_REQUESTED"
    assert runs.check != checks.GREEN


def test_repeated_run_takes_no_request_back_that_is_about_another_version(runs: Owner) -> None:
    bot = {"user": {"login": "dependabot[bot]", "type": "Bot"}}
    runs.push(A, **bot)
    runs.publish(WRONG)
    gate = runs.gate(runs.say())
    runs.serve_until(gate, is_receipt)
    runs.push(B, **bot)
    runs.serve(gate)
    assert (runs.states, runs.check == checks.GREEN) == (["CHANGES_REQUESTED"], False)
    assert [item["content"] for item in runs.github.reactions] == ["-1"]


def test_repeated_run_does_not_ask_again_who_may(runs: Owner) -> None:
    runs.publish(WRONG)
    note = runs.say()
    runs.serve_until(runs.gate(note), is_receipt)
    # The repository has gone to an organization since.
    runs.serve(runs.gate(note, repository=owned(kind="Organization")))
    assert (runs.replies, runs.check) == ([], checks.GREEN)


@pytest.mark.parametrize("is_whole", [False, True])
@pytest.mark.parametrize("end", [is_receipt, is_page, None])
def test_receipt_that_was_deleted_does_not_come_back(runs: Owner, end: Callable[[str], bool] | None, is_whole: bool) -> None:
    runs.publish(WRONG)
    note = runs.say()
    gate = runs.gate(note)
    if end:
        runs.serve_until(gate, end)
    else:
        runs.serve(gate)
    runs.delete(runs.receipts[0])
    runs.serve(runs.gate(note) if is_whole else gate)
    assert not runs.receipts
    assert ([entry.id for entry in runs.record.open], runs.check, "APPROVED" in runs.states) == (["r1.1"], checks.RED, False)
    assert len(runs.replies) == 1
    runs.accept()
    assert (len(runs.receipts), runs.check) == (1, checks.GREEN)


def test_run_that_ends_before_the_receipt_asks_for_another_comment(runs: Owner) -> None:
    runs.publish(WRONG)
    note = runs.say()
    gate = runs.gate(note)
    runs.serve_until(gate, is_mark)
    runs.serve(gate)
    assert (runs.receipts, runs.check) == ([], checks.RED)
    assert refused(runs, "Comment again")


@pytest.mark.parametrize("is_whole", [False, True])
def test_refused_command_cannot_be_started_again(runs: Owner, is_whole: bool) -> None:
    runs.publish(WRONG)
    note = runs.say()
    gate = runs.gate(note)
    runs.push(B)
    runs.serve(gate)
    assert refused(runs, "no finished review of this version")
    # Somebody with write access goes back to what the owner has read, and starts the run again.
    runs.push(A)
    runs.serve(runs.gate(note) if is_whole else gate, attempt=2)
    assert is_nothing_accepted(runs)
    assert refused(runs, "counts only in its first run")


def test_command_that_was_never_served_does_not_undo_a_take_back(runs: Owner) -> None:
    runs.publish(WRONG)
    gate = runs.gate(runs.say())
    # Its publish job was cancelled before it began.
    runs.accept()
    runs.delete(runs.receipts[0])
    runs.serve(gate, attempt=2)
    assert not runs.receipts
    assert ([entry.id for entry in runs.record.open], runs.check, "APPROVED" in runs.states) == (["r1.1"], checks.RED, False)


def test_deleted_command_is_withdrawn_unless_it_has_its_receipt(runs: Owner) -> None:
    runs.publish(WRONG)
    note = runs.say()
    gate = runs.gate(note)
    runs.delete(note)
    runs.serve(gate)
    assert is_nothing_accepted(runs)
    assert runs.replies == []
    note = runs.say()
    gate = runs.gate(note)
    runs.serve_until(gate, is_receipt)
    runs.delete(note)
    runs.serve(gate)
    assert (len(runs.receipts), runs.check) == (1, checks.GREEN)


def test_mark_that_github_does_not_give_or_take_accepts_nothing(runs: Owner, monkeypatch: pytest.MonkeyPatch) -> None:
    runs.publish(WRONG)
    gate = runs.gate(runs.say())
    for name in ("is_marked", "mark"):
        with monkeypatch.context() as patch:

            def fail(*_: object) -> None:
                raise GitHubError(502, "Bad Gateway")

            patch.setattr(acceptance, name, fail)
            with pytest.raises(GitHubError):
                runs.serve(gate)
        assert is_nothing_accepted(runs)
    runs.serve(gate)
    assert runs.check == checks.GREEN


def test_mark_of_somebody_else_means_nothing(runs: Owner) -> None:
    runs.publish(WRONG)
    note = runs.say()
    runs.github.comment_reactions[note["databaseId"]] = [{"content": acceptance.MARK, "user": {"login": name}} for name in (OWNER, *("x" * 150))]
    runs.serve(runs.gate(note))
    assert runs.check == checks.GREEN
    # Behind the first page too.
    runs.github.comment_reactions[note["databaseId"]] = [
        *({"content": "+1", "user": None} for _ in range(150)),
        {"content": acceptance.MARK, "user": {"login": f"{APP}[bot]"}},
    ]
    assert acceptance.is_marked(runs.github, APP, note["databaseId"])


def test_push_during_the_approval_takes_it_back(runs: Owner) -> None:
    runs.publish(WRONG)
    gate = runs.gate(runs.say())

    def push(path: str) -> None:
        if is_approval(path):
            runs.push(B)

    runs.github.on_write = push
    runs.serve(gate)
    assert (runs.states[-1], runs.check == checks.GREEN) == ("DISMISSED", False)


def test_settings_that_change_during_the_approval_take_it_back(runs: Owner) -> None:
    runs.publish(WRONG)
    gate = runs.gate(runs.say())

    def change(path: str) -> None:
        if is_approval(path):
            runs.github.files[settings.FILE] = json.dumps({"approve": True, "exclude": ["!**/*.lock"]})

    runs.github.on_write = change
    runs.serve(gate)
    assert (runs.states[-1], runs.check == checks.GREEN) == ("DISMISSED", False)


def test_closed_pull_request_and_a_waiting_review_are_left_alone(runs: Owner) -> None:
    runs.publish(WRONG)
    runs.ask(50)
    reactions.start(runs.github, 7)
    runs.accept()
    assert sorted(item["content"] for item in runs.github.reactions) == ["confused", "eyes"]
    # A review that somebody has asked for still comes.
    assert [record.is_open for record in records.of(runs.notes)] == [True]
    runs.push(A, state="closed")
    found = runs.gate(runs.say())
    assert found["accept"] == "false"
    assert len(runs.receipts) == 1


def test_receipt_that_does_not_fit_is_not_written(runs: Owner, monkeypatch: pytest.MonkeyPatch) -> None:
    runs.publish(WRONG)
    monkeypatch.setattr(acceptance, "LONGEST", 100)
    runs.accept()
    assert is_nothing_accepted(runs)
    assert refused(runs, "too many for one receipt")


def test_cancelled_run_takes_it_back_too(runs: Owner) -> None:
    runs.publish(WRONG)
    runs.accept()
    runs.delete(runs.receipts[0])
    runs.publish(None, command=runs.ask(50), result="cancelled")
    assert ([entry.id for entry in runs.record.open], runs.check) == (["r1.1"], checks.RED)
    assert "APPROVED" not in runs.states


@pytest.mark.parametrize("is_deleted", [False, True])
@pytest.mark.parametrize("first", [BARE, WRONG])
@pytest.mark.parametrize("second", [replace(BARE, summary="Something else."), MORE])
def test_receipt_does_not_cover_another_review_of_the_same_code(
    runs: Owner, monkeypatch: pytest.MonkeyPatch, first: Answer, second: Answer, is_deleted: bool
) -> None:
    # Both have started before one of them was published.
    plan = runs.plan()
    runs.publish(first)
    runs.accept()
    if is_deleted:
        runs.delete_summary()
    monkeypatch.setattr(runs, "plan", lambda command=0: plan)
    runs.publish(second)
    if is_deleted and second == MORE:
        # Written down as the round whose summary is gone, and its finding is not the one of the receipt.
        assert (runs.record.result, runs.check) == (verdict.CHANGES, checks.RED)
        return
    assert (runs.record.round, runs.record.result, runs.check) == (2, verdict.CHANGES, checks.RED)
    assert runs.states[-1] == "CHANGES_REQUESTED"


@pytest.mark.parametrize("answer", [BARE, WRONG])
def test_publish_job_that_is_started_again_changes_nothing(runs: Owner, monkeypatch: pytest.MonkeyPatch, answer: Answer) -> None:
    plan = runs.plan()
    runs.publish(answer)
    runs.accept()
    monkeypatch.setattr(runs, "plan", lambda command=0: plan)
    runs.publish(answer)
    assert (runs.record.round, runs.states[-1], runs.check) == (1, "APPROVED", checks.GREEN)


def test_long_reason_of_a_request_without_findings_is_shown_in_full(runs: Owner) -> None:
    runs.publish(replace(BARE, summary=f"{'word ' * 700}and this is why"))
    assert "and this is why" in runs.github.summary
    runs.accept()
    assert runs.check == checks.GREEN


def test_reason_that_had_to_be_cut_cannot_be_accepted(runs: Owner) -> None:
    # In the hidden data, each of these takes nine characters.
    many = tuple(replace(SMELL, title="界" * 200, is_inline=False) for _ in range(20))
    runs.publish(Answer("界" * 4_000, "request_changes", many))
    assert (runs.record.result, runs.record.is_blind, len(runs.record.report.summary)) == (verdict.CHANGES, False, ledger.LONGEST_SUMMARY)
    runs.accept()
    assert is_nothing_accepted(runs)


def test_taking_it_back(runs: Owner) -> None:
    runs.publish(WRONG)
    runs.accept()
    runs.delete(runs.receipts[0])
    runs.publish(replace(CLEAN, summary="Same."), command=runs.ask(50), meta=NEWS)
    assert ([entry.id for entry in runs.record.open], runs.check) == (["r1.1"], checks.RED)
    assert "APPROVED" not in runs.states
