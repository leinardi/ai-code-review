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
"""What the gate job tells the other jobs."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from fakes import APP, OWNER, REPO, RULES, FakeGitHub, pull
from reviewer import approval, checks, cli, notes, settings

A, B = "a" * 40, "b" * 40
QUEUED = f"/review\n\n{notes.hide({'kind': notes.QUEUED})}"


class Gate:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
        self.monkeypatch = monkeypatch
        self.root = root

    def run(self, fake: FakeGitHub, event: dict[str, Any], *, approve: bool = True, bots: tuple[str, ...] = ("dependabot[bot]",)) -> dict[str, str]:
        output, path = self.root / "output", self.root / "event.json"
        output.write_text("", encoding="utf-8")
        path.write_text(json.dumps(event), encoding="utf-8")
        values = {
            "GITHUB_REPOSITORY": REPO,
            "GITHUB_EVENT_NAME": "issue_comment" if "comment" in event else "pull_request_target",
            "GITHUB_EVENT_PATH": str(path),
            "GITHUB_OUTPUT": str(output),
            "APP_SLUG": APP,
            "SETTINGS": json.dumps(replace(RULES, allowed_bots=bots, approve=settings.ON if approve else settings.OFF).as_dict()),
            "HAS_CHECKS": "true",
        }
        for key, value in values.items():
            self.monkeypatch.setenv(key, value)
        self.monkeypatch.setattr(cli, "_api", lambda: fake)
        assert cli.run_gate() == 0
        return dict(line.split("=", maxsplit=1) for line in output.read_text(encoding="utf-8").splitlines())


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Gate:
    return Gate(monkeypatch, tmp_path)


def closed(login: str, kind: str = "User") -> dict[str, Any]:
    return {"action": "closed", "pull_request": pull(8, state="closed"), "sender": {"login": login, "type": kind}}


def comment(login: str, kind: str, body: str) -> dict[str, Any]:
    what = {"id": 50, "body": body, "user": {"login": login, "type": kind}}
    return {"action": "created", "comment": what, "issue": {"number": 7, "pull_request": {}}}


@pytest.mark.parametrize(
    ("login", "kind", "may_review"),
    [
        (OWNER, "User", "true"),
        ("writer", "User", "true"),
        ("dependabot[bot]", "Bot", "true"),
        ("reader", "User", "false"),
        ("stranger", "User", "false"),
        ("other[bot]", "Bot", "false"),
        (f"{APP}[bot]", "Bot", "false"),
    ],
)
def test_only_who_may_start_a_review_can_queue_one(gate: Gate, login: str, kind: str, may_review: str) -> None:
    found = gate.run(FakeGitHub(pull(7), pull(8, state="closed")), closed(login, kind))
    assert (found["run"], found["unshared"], found["may-review"]) == ("false", "7", may_review)


def test_nobody_is_left_so_nothing_is_queued(gate: Gate) -> None:
    found = gate.run(FakeGitHub(pull(7, head=B), pull(8, state="closed")), closed(OWNER))
    assert (found["unshared"], found["may-review"]) == ("", "false")


@pytest.mark.parametrize("approve", [True, False])
def test_checks_and_approvals_are_touched_only_with_approvals_on(gate: Gate, approve: bool) -> None:
    fake = FakeGitHub(pull(7), pull(8))
    old = notes.hide({"kind": notes.RESULT, "outcome": "reviewed", "head": B, "base": "main", "merge_base": "m" * 40})
    fake.write(fake.reviews, old, state=approval.APPROVED, pr=8)
    event = {"action": "synchronize", "before": B, "pull_request": pull(8), "sender": {"login": "stranger", "type": "User"}}
    # Taking something away needs no permission.
    assert gate.run(fake, event, approve=approve)["run"] == "false"
    assert fake.reviews[0]["state"] == ("DISMISSED" if approve else approval.APPROVED)
    assert len(fake.checks) == (1 if approve else 0)


@pytest.mark.parametrize(("event", "is_repaired"), [("edited", True), ("converted_to_draft", True), ("synchronize", False)])
def test_settings_that_can_be_used_again_leave_no_old_check(gate: Gate, event: str, is_repaired: bool) -> None:
    """No review starts for these events, so no other job of the run looks at the check."""
    fake = FakeGitHub(pull(draft=True))
    broken = settings.Settings(approve=settings.BLOCKED, problems=("approve: x",))
    checks.block(fake, APP, (A, "main"), broken)
    assert fake.checks[-1]["output"]["title"] == checks.UNUSABLE
    what = {"action": event, "pull_request": fake.pulls[7], "changes": {}, "sender": {"login": OWNER, "type": "User"}}
    if not is_repaired:
        fake.checks[-1]["output"]["title"] = "Changes requested"
    found = gate.run(fake, what)
    assert (found["run"], found["unshared"], fake.comments) == ("false", "", [])
    last = fake.checks[-1]
    assert (last["conclusion"] or last["status"], last["output"]["title"]) == (
        (checks.PENDING, checks.WAITING[1]) if is_repaired else (checks.RED, "Changes requested")
    )


def test_newer_check_is_not_replaced(gate: Gate) -> None:
    fake = FakeGitHub(pull(draft=True))
    checks.block(fake, APP, (A, "main"), settings.Settings(approve=settings.BLOCKED, problems=("approve: x",)))

    def publish(path: str) -> None:
        # The last read before the check is looked at again.
        if path.startswith("pulls?"):
            fake.checks[-1]["output"] = {"title": "Changes requested"}

    fake.on_read = publish
    gate.run(fake, {"action": "edited", "pull_request": fake.pulls[7], "changes": {}, "sender": {"login": OWNER, "type": "User"}})
    assert (len(fake.checks), fake.checks[-1]["output"]["title"]) == (1, "Changes requested")


def test_nobody_is_named_with_approvals_off(gate: Gate) -> None:
    assert gate.run(FakeGitHub(pull(7), pull(8, state="closed")), closed(OWNER), approve=False)["unshared"] == ""


@pytest.mark.parametrize(
    ("login", "kind", "body", "run", "bots"),
    [
        (f"{APP}[bot]", "Bot", QUEUED, "true", f"dependabot[bot],{APP}"),
        (f"{APP}[bot]", "Bot", "/review", "false", "dependabot[bot]"),
        ("dependabot[bot]", "Bot", QUEUED, "false", "dependabot[bot]"),
        ("stranger", "User", QUEUED, "false", "dependabot[bot]"),
        (OWNER, "User", "/review", "true", "dependabot[bot]"),
    ],
)
def test_the_app_reaches_claude_only_for_what_it_queued(  # noqa: PLR0913, PLR0917
    gate: Gate, login: str, kind: str, body: str, run: str, bots: str
) -> None:
    found = gate.run(FakeGitHub(pull()), comment(login, kind, body))
    assert (found["run"], found["allowed-bots"]) == (run, bots)


def test_no_allowed_bots_stays_none(gate: Gate) -> None:
    assert gate.run(FakeGitHub(pull()), comment(OWNER, "User", "/review"), bots=())["allowed-bots"] == ""
    assert gate.run(FakeGitHub(pull()), comment(f"{APP}[bot]", "Bot", QUEUED), bots=())["allowed-bots"] == APP


@pytest.mark.parametrize(
    ("client_id", "hint"),
    [
        ("", "Its client ID is empty,"),
        ("Iv23liABCDEFGHIJKLM", "Its client ID has 19 characters,"),
        ("1234567", "Its client ID has 7 characters,"),
        ("Iv23liABCDEFGHIJKLMN", "is the private key complete"),
        ("Iv1.0123456789abcdef", "is the private key complete"),
    ],
)
def test_missing_token_is_explained(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], client_id: str, hint: str) -> None:
    monkeypatch.setenv("CLIENT_ID", client_id)
    assert cli.main(["explain-token"]) == 0
    [line] = capsys.readouterr().out.splitlines()
    assert line.startswith("::error::")
    assert hint in line
    assert not client_id or client_id not in line
