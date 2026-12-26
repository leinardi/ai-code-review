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
"""What a round has used: from the review job's transcript to the last line of the summary."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from test_recovery import CLEAN, META, WRONG, B, Runs
from test_trace import SESSION

from reviewer import cli, render, session


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Runs:
    return Runs(monkeypatch, tmp_path)


def footer(runs: Runs) -> str:
    return next(line for line in runs.github.summary.splitlines() if line.startswith("<sub>"))


def test_step_passes_on_what_claude_has_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, output = tmp_path / "transcript.json", tmp_path / "output"
    path.write_text(json.dumps(SESSION), encoding="utf-8")
    values = {"EXECUTION_FILE": str(path), "DATA_DIR": "/data", "MCP_CONFIG": "", "GITHUB_OUTPUT": str(output), "RUNNER_TEMP": str(tmp_path)}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(session, "problems", lambda *_, **__: [])
    monkeypatch.setattr(session, "answer", lambda _: {})
    assert cli.run_check_session() == 0
    assert 'usage={"seconds": 45, "tokens": 126100}' in output.read_text(encoding="utf-8").splitlines()


def test_summary_says_what_the_last_round_has_used(runs: Runs, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USAGE", '{"seconds": 30, "tokens": 201800}')
    runs.publish(WRONG)
    assert " · 30 s · 202k tokens · do not edit" in footer(runs)
    assert (runs.record.report.seconds, runs.record.report.tokens) == (30, 201_800)
    runs.push(B)
    monkeypatch.setenv("USAGE", '{"seconds": 31, "tokens": 1000}')
    runs.publish(CLEAN)
    assert " · round 2 · " in footer(runs)
    assert " · 31 s · 1k tokens · do not edit" in footer(runs)


@pytest.mark.parametrize("usage", [None, "", "{}", '{"seconds": 0, "tokens": 0}'])
def test_summary_without_numbers_says_nothing_about_them(runs: Runs, monkeypatch: pytest.MonkeyPatch, usage: str | None) -> None:
    """An older review job passes on none."""
    if usage is not None:
        monkeypatch.setenv("USAGE", usage)
    runs.publish(CLEAN)
    assert "tokens" not in footer(runs)
    assert " s ·" not in footer(runs)


@pytest.mark.parametrize(
    ("seconds", "tokens", "shown"),
    [
        (99, 400, "99 s · 1k tokens"),
        (100, 999_499, "2 min · 999k tokens"),
        (600, 999_500, "10 min · 1.0M tokens"),
        (1, 12_340_000, "1 s · 12.3M tokens"),
    ],
)
def test_numbers_are_short(runs: Runs, seconds: int, tokens: int, shown: str) -> None:
    runs.finish(runs.plan(), replace(META, seconds=seconds, tokens=tokens), CLEAN)
    assert f" · {shown} · " in footer(runs)
    assert f" · {shown}" in render._usage(runs.record.report.bare())
