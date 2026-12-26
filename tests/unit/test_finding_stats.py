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
"""scripts/finding_stats.py, on the records that the publish job writes."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from test_recovery import CLEAN, META, WRONG, Runs

import finding_stats
from fakes import APP, REPO, FakeGitHub, pull
from finding_stats import Stats
from reviewer import notes, verdict
from reviewer.contract import FIXED, OPEN, WITHDRAWN
from reviewer.identity import Identity
from reviewer.ledger import Entry, Ledger

PLACE = Identity("a" * 40, "main", "m" * 40)


def test_a_reviewed_pull_request_is_counted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runs = Runs(monkeypatch, tmp_path)
    runs.finish(runs.plan(), META, WRONG)
    stats = finding_stats.count(runs.github, REPO, APP, 100)
    assert (stats.reviewed, stats.rounds) == (1, 1)
    assert stats.found["open"] == stats.blocking["open"] == len(WRONG.findings)


def test_every_status_is_counted() -> None:
    def entry(number: int, **changes: Any) -> Entry:
        return Entry(f"r1.{number}", "a.py", 1, "low", "tests", f"T{number}", "", is_blocking=number % 2 == 1, **changes)

    entries = (entry(1), entry(2, status=FIXED), entry(3, status=WITHDRAWN), entry(4, accepted="https://github.test/1"), entry(5, status=FIXED))
    stats = Stats()
    stats.add("o/a#1", Ledger(3, PLACE, verdict.CHANGES, entries))
    stats.add("o/a#2", Ledger(1, PLACE, verdict.CHANGES, is_short=True))
    stats.add("o/a#3", Ledger(1, PLACE, verdict.CHANGES, is_blind=True))
    stats.add("o/a#4", Ledger(1, PLACE, verdict.CHANGES, is_cut=True))
    assert (stats.reviewed, stats.rounds) == (4, 6)
    assert stats.found == {OPEN: 1, FIXED: 2, WITHDRAWN: 1, finding_stats.ACCEPTED: 1}
    assert +stats.blocking == {OPEN: 1, FIXED: 1, WITHDRAWN: 1}
    assert stats.look_at == [
        "o/a#1: withdrawn, low: T3",
        "o/a#1: accepted, low: T4",
        "o/a#2: findings are or were missing in its record",
        "o/a#3: findings are or were missing in its record",
        "o/a#4: findings are or were missing in its record",
    ]


def test_repository_of_another_app_is_named(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: subprocess.CompletedProcess([], 0, "token"))
    monkeypatch.setattr(finding_stats, "count", lambda _api, repo, _app, _limit: Stats(1, 1) if repo == "o/a" else Stats())
    assert finding_stats.main(["--app", "x", "o/a"]) == 0
    assert finding_stats.main(["--app", "x", "o/a", "o/b"]) == 1
    printed = capsys.readouterr()
    assert printed.err == "o/b: no pull request with a record of the App x\n"
    assert "| o/a | 1 | 1 |" in printed.out


@pytest.mark.parametrize(("limit", "expected"), [(100, [1, 2, 3, 4, 5]), (4, [1, 2, 3, 4]), (3, [1, 2, 3]), (0, [])])
def test_every_page_is_read_once(monkeypatch: pytest.MonkeyPatch, limit: int, expected: list[int]) -> None:
    asked: list[int] = []

    def load(_api: Any, _repo: str, number: int, _app: str) -> list[Any]:
        asked.append(number)
        return []

    monkeypatch.setattr(finding_stats, "PAGE", 2)
    monkeypatch.setattr(notes, "load", load)
    assert finding_stats.count(FakeGitHub(*(pull(number) for number in range(1, 6))), REPO, APP, limit) == Stats()
    assert sorted(asked) == expected


def test_the_limit_counts_pull_requests(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runs = Runs(monkeypatch, tmp_path)
    runs.finish(runs.plan(), META, CLEAN)
    assert finding_stats.count(runs.github, REPO, APP, 0).reviewed == 0


def test_report_adds_up_and_names_what_did_not_hold() -> None:
    first, second = Stats(2, 3), Stats(1, 1)
    first.found["fixed"], first.blocking["fixed"] = 4, 1
    second.found["fixed"], second.found[WITHDRAWN] = 1, 1
    second.look_at.append("o/b#1: withdrawn, low: T")
    lines = finding_stats.report([("o/a", first), ("o/b", second), ("o/none", Stats())]).splitlines()
    assert lines[2:] == [
        "| o/a | 2 | 3 | 4 (1) | 0 (0) | 0 (0) | 0 (0) |",
        "| o/b | 1 | 1 | 1 (0) | 0 (0) | 0 (0) | 1 (0) |",
        "| all | 3 | 4 | 5 (1) | 0 (0) | 0 (0) | 1 (0) |",
        "",
        "- o/b#1: withdrawn, low: T",
    ]
