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
"""What a round looks at, on real git repositories."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from test_git import Repo, numbered

from reviewer import acceptance, bundle, diff, rounds, verdict
from reviewer.command import Options
from reviewer.diff import Git
from reviewer.identity import Identity
from reviewer.ledger import Entry, Ledger
from reviewer.start import RUN, Plan

ENTRY = Entry("r1.1", "a.txt", 5, "high", "tests", "t", "b", True)


class PullRequest:
    """A branch with one reviewed commit, on a main that goes on."""

    def __init__(self, root: Path) -> None:
        self.repo = Repo(root / "repo")
        self.repo.git("config", "uploadpack.allowAnySHA1InWant", "true")
        self.base = self.repo.commit({"a.txt": numbered(40), "helper.txt": "one\n"})
        self.repo.git("branch", "main-line")
        self.repo.git("switch", "--quiet", "--create", "change")
        self.reviewed = self.repo.commit({"a.txt": numbered(40, l5="five")})
        self.bare = Git(root / "objects.git")
        self.bare.create()

    def move_main(self, files: dict[str, str | bytes | None]) -> str:
        self.repo.git("switch", "--quiet", "main-line")
        commit = self.repo.commit(files)
        self.repo.git("switch", "--quiet", "change")
        return commit

    def news(self, base: str, branch: str = "main") -> list[str] | None:
        """The files with something new, or None when the last version is of no use."""
        now = Identity(self.repo.git("rev-parse", "HEAD"), branch, base)
        url = f"file://{self.repo.root}"
        self.bare.fetch(url, "token", now.head, now.merge_base)
        before = Identity(self.reviewed, "main", self.base)
        last = rounds.last_version(self.bare, url, "token", before, now)
        return None if last is None else [change.path for change in diff.files(self.bare, last, now.head)]


@pytest.fixture
def change(tmp_path: Path) -> PullRequest:
    return PullRequest(tmp_path)


def test_new_commit(change: PullRequest) -> None:
    change.repo.commit({"b.txt": "new\n"})
    assert change.news(change.base) == ["b.txt"]


def test_amended_message(change: PullRequest) -> None:
    change.repo.git("commit", "--quiet", "--amend", "--message=other")
    assert change.news(change.base) == []


@pytest.mark.parametrize("way", ["rebase", "merge"])
def test_new_base_alone_is_nothing_new(change: PullRequest, way: str) -> None:
    base = change.move_main({"helper.txt": "two\n", "a.txt": numbered(40, l30="thirty")})
    change.repo.git(way, "--quiet", "main-line")
    assert change.news(base) == []


def test_rebase_with_a_change_shows_only_that(change: PullRequest) -> None:
    base = change.move_main({"helper.txt": "two\n"})
    change.repo.git("rebase", "--quiet", "main-line")
    change.repo.commit({"b.txt": "new\n"})
    assert change.news(base) == ["b.txt"]


def test_a_change_of_white_space_is_new(change: PullRequest) -> None:
    change.repo.commit({"a.txt": numbered(40, l5="  five")})
    assert change.news(change.base) == ["a.txt"]


def test_rebase_over_the_same_lines_is_reviewed_in_full(change: PullRequest) -> None:
    base = change.move_main({"a.txt": numbered(40, l5="FIVE")})
    change.repo.git("reset", "--quiet", "--hard", "main-line")
    change.repo.commit({"a.txt": numbered(40, l5="five")})
    assert change.news(base) is None


def test_other_base_branch_is_reviewed_in_full(change: PullRequest) -> None:
    assert change.news(change.base, "other") is None


def test_lost_commit_is_reviewed_in_full(change: PullRequest) -> None:
    change.reviewed = "1" * 40
    assert change.news(change.base) is None


def test_only_the_news_count_for_the_size(change: PullRequest) -> None:
    head = change.repo.commit({"b.txt": "new\n", "go.sum": "x\n"})
    reviewed = Identity(head, "main", change.base)
    meta, changes = bundle.measure(change.repo.bare, reviewed, ["go.sum"], 1, change.reviewed)
    assert (meta.status, meta.size, meta.count, meta.excluded) == (bundle.REVIEW, 1, 1, ("go.sum",))
    # The data still names every excluded file of the whole change.
    change.repo.commit({"b.txt": "newer\n"})
    last = change.repo.git("rev-parse", "HEAD")
    assert bundle.measure(change.repo.bare, Identity(last, "main", change.base), ["go.sum"], 9, head)[0].excluded == ()
    assert bundle.excluded_files(change.repo.bare, change.base, last, ["go.sum"]) == ["go.sum"]
    # All lines of the pull request can still get a comment.
    assert [item.path for item in changes] == ["a.txt", "b.txt"]
    # A command for a version without news is a review all the same.
    assert bundle.measure(change.repo.bare, reviewed, [], 1, head)[0].status == bundle.REVIEW


@pytest.mark.parametrize(
    ("command", "asked", "facts", "expected"),
    [
        # facts: comparable with the last round, news since then, open findings
        (0, None, (False, False, True), rounds.FULL),
        (0, None, (True, True, False), rounds.INCREMENTAL),
        (0, None, (True, False, True), rounds.UNCHANGED),
        (5, None, (True, True, False), rounds.INCREMENTAL),
        (5, None, (True, False, True), rounds.INCREMENTAL),
        (5, None, (True, False, False), rounds.FULL),
        (5, "full", (True, True, True), rounds.FULL),
        (5, "incremental", (True, False, False), rounds.INCREMENTAL),
        (5, "incremental", (False, True, True), rounds.FULL),
    ],
)
def test_scope(command: int, asked: str | None, facts: tuple[bool, bool, bool], expected: str) -> None:
    is_comparable, has_news, has_open = facts
    now = Identity("a", "main", "b")
    plan = Plan(RUN, "", now, command, Options(asked))
    current = Ledger(1, now, verdict.CHANGES, (ENTRY,) if has_open else ())
    assert rounds.scope(plan, current, is_comparable=is_comparable, has_news=has_news) == expected


def test_prompt_has_the_parts_of_its_round() -> None:
    template = (Path(__file__).parents[2] / "prompts/review.md").read_text(encoding="utf-8")
    first = bundle.prompt(template, Path("/data"), {bundle.FULL_PART}, "", "")
    later = bundle.prompt(template, Path("/data"), {bundle.INCREMENTAL_PART, bundle.EARLIER_PART}, "", "")
    assert "<!--" not in first + later
    assert "{{" not in first + later
    assert "Read all of them" in first
    assert "`since/`" not in first
    assert "Start with the findings" not in first
    assert "`since/`" in later
    assert "Start with the findings" in later


def test_earlier_findings_in_the_data(tmp_path: Path) -> None:
    now = Identity("a", "main", "b")
    entries = (
        ENTRY,
        Entry("r1.2", "b", 1, "low", "tests", "wrong", "b", False, "withdrawn", "meant so"),
        Entry("r1.3", "c", 1, "low", "tests", "gone", "b", False, "fixed"),
    )
    bundle.write_earlier(tmp_path, Ledger(1, now, "", entries), {"r1.1": [{"author": "x", "text": "no"}]}, [])
    text = (tmp_path / "earlier.json").read_text(encoding="utf-8")
    assert '"text": "no"' in text
    assert "meant so" in text
    assert "gone" not in text
    assert (tmp_path / "since/001.txt").read_text(encoding="utf-8") == "(nothing)"
    assert set(json.loads(text)) == {"description", "open", "withdrawn"}


def test_accepted_findings_in_the_data_and_the_prompt(tmp_path: Path) -> None:
    now = Identity("a", "main", "b")
    item = acceptance.Item("r1.2", "b", 2, "high", "tests", "kept", "from the receipt")
    receipt = acceptance.Receipt(1, "owner", "It is meant so.", 1, now, "", False, (item,), "url")
    accepted = Entry("r1.2", "b", 2, "high", "tests", "kept", "", True, accepted="url")
    bundle.write_earlier(tmp_path, Ledger(1, now, "", (ENTRY, accepted), receipts=(receipt,)), {}, None)
    known = json.loads((tmp_path / "earlier.json").read_text(encoding="utf-8"))
    assert [entry["id"] for entry in known["open"]] == [ENTRY.id]
    place = {"path": "b", "line": 2, "severity": "high", "category": "tests", "title": "kept"}
    assert known["accepted"] == [{**place, "body": "from the receipt", "why": "It is meant so."}]
    template = (Path(__file__).parents[2] / "prompts/review.md").read_text(encoding="utf-8")
    parts = {bundle.INCREMENTAL_PART, bundle.EARLIER_PART}
    without, text = (bundle.prompt(template, Path("/data"), {*parts, *more}, "", "") for more in ((), (bundle.ACCEPTED_PART,)))
    # Without an acceptance, Claude gets what it got before there were any.
    bare = re.sub(r"<!-- if accepted -->\n.*?<!-- end accepted -->\n", "", template, flags=re.DOTALL)
    assert "accepted" not in bare
    assert without == bundle.prompt(bare, Path("/data"), parts, "", "")
    assert "The findings under `accepted` are decided." in text
    assert "<!--" not in text
