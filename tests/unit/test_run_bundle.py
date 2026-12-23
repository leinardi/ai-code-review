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
"""The step that prepares a round, from the pull request to Claude's prompt, on real repositories."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from test_git import numbered
from test_scope import PullRequest

from fakes import APP, REPO, FakeGitHub, pull
from reviewer import bundle, cli, ledger, verdict
from reviewer.identity import Identity
from reviewer.start import RUN, Plan


class Round:
    """One run of the step. The repository is where the server would have it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
        (root / "owner").mkdir()
        self.change = PullRequest(root / "owner")
        self.github = FakeGitHub(pull(title="T", body="D"))
        self.root = root
        self.count = 0
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(cli, "_api", lambda: self.github)
        monkeypatch.chdir(root)

    def reviewed(self, *, checked: Identity | None, entries: tuple[ledger.Entry, ...] = ()) -> None:
        now = Identity(self.change.reviewed, "main", self.change.base)
        ledger.save(self.github, 7, ledger.Ledger(1, now, verdict.CLEAN, entries, checked=checked))

    @property
    def first(self) -> Identity:
        return Identity(self.change.reviewed, "main", self.change.base)

    def run(self, base: str, *, approve: bool, **more: str) -> dict[str, Any]:
        self.count += 1
        temp = self.root / f"temp{self.count}"
        temp.mkdir()
        plan = Plan(RUN, "", Identity(self.change.repo.git("rev-parse", "HEAD"), "main", base))
        values = {
            "RUNNER_TEMP": str(temp),
            "GITHUB_OUTPUT": str(temp / "output"),
            "GITHUB_SERVER_URL": f"file://{self.root}",
            "GITHUB_REPOSITORY": REPO,
            "GH_TOKEN": "token",
            "APP_SLUG": APP,
            "APPROVE": "true" if approve else "false",
            "PLAN": json.dumps(plan.as_dict()),
            "REQUEST": json.dumps({"trigger": "auto", "action": "synchronize", "pr": 7, "command": 0, "target": ""}),
            "MAX_CHANGED_LINES": "10",
            "EXCLUDE": "*.lock",
            "MODEL": "opus",
            "LATE_MODEL": "sonnet",
            "EFFORT": "medium",
            "GUIDANCE_FILE": "",
            "EXTRA_PROMPT": "",
            **more,
        }
        for name, value in values.items():
            self.monkeypatch.setenv(name, value)
        assert cli.run_bundle() == 0
        text = (temp / "output").read_text(encoding="utf-8")
        meta = json.loads(next(line for line in text.splitlines() if line.startswith("meta=")).removeprefix("meta="))
        work = temp / "ai-code-review"
        state = work / "round.json"
        return {
            "meta": meta,
            "prompt": text,
            "data": sorted(item.name for item in (work / "data").iterdir()) if (work / "data").exists() else [],
            "base": (work / "data/base/001.txt").read_text(encoding="utf-8") if (work / "data/base").exists() else "",
            "state": json.loads(state.read_text(encoding="utf-8")) if state.exists() else {},
        }


@pytest.fixture
def rounds(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Round:
    return Round(monkeypatch, tmp_path)


@pytest.mark.parametrize("approve", [True, False])
def test_first_round_is_full(rounds: Round, approve: bool) -> None:
    done = rounds.run(rounds.change.base, approve=approve)
    assert (done["meta"]["status"], done["meta"]["since"], done["meta"]["model"]) == (bundle.REVIEW, "", "opus")
    assert done["meta"]["is_complete"]
    assert done["data"] == ["diff", "files.txt", "head", "pull-request.json"]
    assert "Read all of them" in done["prompt"]


@pytest.mark.parametrize("approve", [True, False])
def test_later_round_shows_what_is_new(rounds: Round, approve: bool) -> None:
    rounds.reviewed(checked=rounds.first)
    rounds.change.repo.commit({"b.txt": "new\n"})
    done = rounds.run(rounds.change.base, approve=approve)
    assert (done["meta"]["since"], done["meta"]["model"], done["meta"]["size"]) == (rounds.change.reviewed, "sonnet", 1)
    assert (done["meta"]["is_complete"], done["state"]["is_all_new"]) == (True, False)
    assert "earlier.json" in done["data"]
    assert "since" in done["data"]
    assert "base" not in done["data"]


def test_new_target_branch_is_looked_at_only_for_an_approval(rounds: Round) -> None:
    rounds.reviewed(checked=rounds.first)
    base = rounds.change.move_main({"helper.txt": "two\n"})
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    assert rounds.run(base, approve=False)["meta"]["status"] == bundle.UNCHANGED
    done = rounds.run(base, approve=True)
    assert (done["meta"]["status"], done["meta"]["since"]) == (bundle.REVIEW, rounds.change.reviewed)
    assert (done["meta"]["has_new_base"], done["meta"]["is_complete"], done["state"]["is_all_new"]) == (True, True, True)
    assert "helper.txt" in done["base"]
    assert "+two" in done["base"]
    assert "a.txt" not in done["base"]
    assert "Read `base/`" in done["prompt"].replace("base/` and", "base/`")


def test_target_branch_that_gained_a_lot_means_a_full_review(rounds: Round) -> None:
    rounds.reviewed(checked=rounds.first)
    base = rounds.change.move_main({"helper.txt": numbered(30)})
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    done = rounds.run(base, approve=True)
    assert (done["meta"]["since"], done["meta"]["model"], done["state"]["is_all_new"]) == ("", "opus", False)


@pytest.mark.parametrize("approve", [True, False])
def test_amended_message_needs_no_review(rounds: Round, approve: bool) -> None:
    rounds.reviewed(checked=rounds.first)
    rounds.change.repo.git("commit", "--quiet", "--amend", "--message=other")
    done = rounds.run(rounds.change.base, approve=approve)
    assert (done["meta"]["status"], done["meta"]["since"]) == (bundle.UNCHANGED, rounds.change.reviewed)
    assert done["meta"]["is_complete"]


def test_new_excluded_file_is_not_nothing_new_for_an_approval(rounds: Round) -> None:
    rounds.reviewed(checked=rounds.first)
    rounds.change.repo.commit({"x.lock": "new\n"})
    skipped = rounds.run(rounds.change.base, approve=False)["meta"]
    assert (skipped["status"], skipped["is_complete"]) == (bundle.UNCHANGED, False)
    done = rounds.run(rounds.change.base, approve=True)
    assert (done["meta"]["status"], done["meta"]["excluded"]) == (bundle.REVIEW, ["x.lock"])


def test_round_after_a_skipped_rebase_knows_that_something_is_missing(rounds: Round) -> None:
    base = rounds.change.move_main({"helper.txt": "two\n"})
    old = rounds.first
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    moved = Identity(rounds.change.repo.git("rev-parse", "HEAD"), "main", base)
    ledger.save(rounds.github, 7, ledger.Ledger(1, moved, verdict.CLEAN, checked=old))
    rounds.change.repo.commit({"b.txt": "new\n"})
    assert not rounds.run(base, approve=False)["meta"]["is_complete"]
    done = rounds.run(base, approve=True)
    assert (done["meta"]["is_complete"], done["meta"]["has_new_base"], done["meta"]["since"]) == (True, True, old.head)


def test_ledger_without_what_was_looked_at_means_a_full_review(rounds: Round) -> None:
    rounds.reviewed(checked=None)
    done = rounds.run(rounds.change.base, approve=True)
    assert (done["meta"]["status"], done["meta"]["since"]) == (bundle.REVIEW, "")
