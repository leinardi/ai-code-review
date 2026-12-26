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
"""The last step before an answer leaves the job that knows the tokens."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

import pytest

from reviewer import bundle, cli, prepare, settings
from reviewer.bundle import Meta
from reviewer.diff import Change

CLAUDE = "claude-token-0123456789"
JOB = "job-token-9876543210"
RELATED = "related-token-5555555555"
GOOGLE = "AIza" + "b" * 35


@pytest.fixture
def output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "output"
    path.touch()
    (tmp_path / "ai-code-review").mkdir()
    (tmp_path / "ai-code-review/round.json").write_text(
        json.dumps({"since": "", "known": [], "is_all_new": False, "locked": [], "excluded": []}), encoding="utf-8"
    )
    tokens = {"CLAUDE_TOKEN": CLAUDE, "GH_TOKEN": JOB, "RELATED_TOKEN": RELATED}
    where = {"GITHUB_SERVER_URL": "https://github.test", "GITHUB_REPOSITORY": "o/r", "SETTINGS": json.dumps(settings.Settings().as_dict())}
    for name, value in {**tokens, **where, "GITHUB_OUTPUT": str(path), "RUNNER_TEMP": str(tmp_path)}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(cli, "_plan", lambda: None)
    monkeypatch.setattr(
        prepare, "_measured", lambda task, git, since, excluded: (Meta(bundle.REVIEW, 1, 1), [Change("a.py", "modified", right={1: 1})])
    )
    return path


def check(monkeypatch: pytest.MonkeyPatch, checked: Any = None, **changes: str) -> int:
    finding = {"path": "a.py", "line": 1, "start_line": None, "side": "RIGHT", "severity": "low", "category": "security", "title": "T"}
    finding |= {"problem": "P", "impact": "I", "fix": "F", "sketch": None}
    answer = {
        "description": "D",
        "differs": "",
        "summary": "S",
        "verdict": "approve",
        "earlier": [],
        "findings": [{**finding, "suggestion": None, **changes}],
        "checked": checked,
    }
    path = Path(os.environ["RUNNER_TEMP"]) / "answer.json"
    path.write_text(json.dumps(answer), encoding="utf-8")
    monkeypatch.setenv("ANSWER_FILE", str(path))
    return cli.run_check_answer()


def test_ordinary_answer_leaves(output: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert check(monkeypatch, problem="Line one.\n\nLine two.") == 0
    assert output.read_text(encoding="utf-8").startswith("answer=")


@pytest.mark.parametrize("name", ["path", "title", "problem", "impact", "fix", "sketch", "suggestion"])
@pytest.mark.parametrize(
    "text",
    [
        CLAUDE,
        JOB,
        RELATED,
        f"{CLAUDE[:9]}\n{CLAUDE[9:]}",
        "\n".join(CLAUDE),
        "\N{ZERO WIDTH SPACE}".join(CLAUDE),
        "\n".join(base64.b64encode(CLAUDE.encode()).decode()),
        "`".join(CLAUDE),
        "\r".join(CLAUDE),
        GOOGLE,
        "\r".join(GOOGLE),
        "\N{LINE SEPARATOR}".join(GOOGLE),
        f"{GOOGLE[:9]}`{GOOGLE[9:]}",
        f"{GOOGLE[:9]}\n    {GOOGLE[9:]}",
        "\N{ZERO WIDTH SPACE}".join(GOOGLE),
    ],
)
def test_secret_does_not(output: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str) -> None:
    assert check(monkeypatch, **{name: f"see {text} here"}) == 1
    assert output.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize("checked", [{"examined": JOB}, {"looked_for": [GOOGLE]}, {"not_judged": ["x", CLAUDE]}, {JOB: 1}, [[RELATED]], RELATED])
def test_secret_in_what_was_checked_does_not(output: Path, monkeypatch: pytest.MonkeyPatch, checked: Any) -> None:
    assert check(monkeypatch, checked) == 1
    assert output.read_text(encoding="utf-8") == ""


def test_quoted_line_can_hold_a_key_of_the_change(output: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The finding about it is what the author needs. The job's own tokens have no place there either."""
    monkeypatch.setattr(prepare, "_lines", lambda *_: [f'KEY = "{GOOGLE}"'])
    assert check(monkeypatch, quote=f'KEY = "{GOOGLE}"') == 0
    assert GOOGLE not in output.read_text(encoding="utf-8")
    assert check(monkeypatch, quote=JOB) == 1
