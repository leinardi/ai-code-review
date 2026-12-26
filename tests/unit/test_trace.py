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
"""The line about a session. It goes into a log that can be public."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from reviewer import cli, fetcher, trace

SECRET = "private-text"


def use(number: int, name: str, answer: str = "", /, **given: Any) -> dict[str, Any]:
    """A message with one tool call. Those with the same answer belong to one turn."""
    block = {"type": "tool_use", "id": f"call{number}", "name": name, "input": given}
    return {"type": "assistant", "message": {"id": answer or f"answer{number}", "content": [block]}}


def back(number: int, text: Any = "text", *, is_error: bool = False, **details: Any) -> dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": f"call{number}", "content": text, "is_error": is_error}
    return {"type": "user", "message": {"content": [block]}, "tool_use_result": details}


def lines(first: int, count: int, total: int) -> dict[str, Any]:
    return {"file": {"startLine": first, "numLines": count, "totalLines": total}}


def end(*denied: int) -> dict[str, Any]:
    usage = {"input_tokens": 400, "cache_read_input_tokens": 100_000, "cache_creation_input_tokens": 20_000, "output_tokens": 5_700}
    return {
        "type": "result",
        "num_turns": 99,
        "duration_ms": 45_100,
        "usage": usage,
        "permission_denials": [{"tool_use_id": f"call{number}"} for number in denied],
    }


SESSION = [
    {"type": "system", "subtype": "init"},
    use(1, "Read", "first", file_path=f"/data/{SECRET}"),
    use(2, "Grep", "first", pattern=SECRET),
    back(1, SECRET, **lines(1, 10, 10)),
    back(2, "No files found"),
    use(3, "Read", file_path=f"/data/{SECRET}"),
    back(3, SECRET, **lines(1, 10, 10)),
    use(4, "Read", file_path="/none"),
    back(4, SECRET, is_error=True),
    use(5, "Read", file_path="/etc/passwd"),
    back(5, SECRET, is_error=True),
    use(6, SECRET),
    back(6, SECRET, is_error=True),
    use(7, "StructuredOutput", summary=SECRET),
    back(7),
    end(5),
]


def test_line_of_a_session() -> None:
    assert trace.line(SESSION) == (
        "Claude: 6 turns, 6 tool calls (Read 4, Grep 1, other 1), 2 failed, 1 repeated reads, 1 refused, 45 s, 120k tokens in, 6k out"
    )


def test_usage_of_a_session() -> None:
    assert trace.usage(SESSION) == {"seconds": 45, "tokens": 126_100}


def test_fetch_tool_has_its_name() -> None:
    assert f"({fetcher.TOOL} 1)" in trace.line([use(1, fetcher.TOOL, name=SECRET), back(1)])


@pytest.mark.parametrize("place", ["type", "id", "name", "input", "content", "usage", "num_turns", "duration_ms", "input_tokens", "tool_use_id"])
@pytest.mark.parametrize("value", [SECRET, [SECRET], {SECRET: SECRET}, None, -1, 1.5, True, pytest.param(10**5000, id="huge"), [[[]]]])
def test_nothing_of_the_transcript_gets_out(place: str, value: Any) -> None:
    """Whatever is in any field, the line has only numbers and known names, and there is one."""

    def changed(item: Any) -> Any:
        if isinstance(item, list):
            return [changed(part) for part in item]
        if isinstance(item, dict):
            return {name: value if name == place else changed(part) for name, part in item.items()}
        return item

    line = trace.line(changed(SESSION))
    assert len(json.dumps(trace.usage(changed(SESSION)))) < 100
    assert line.startswith("Claude: ")
    assert SECRET not in line
    assert "\n" not in line
    assert len(line) < 300


@pytest.mark.parametrize("messages", [None, SECRET, 1, {}, [], [SECRET], [None], [[]], [{"type": "assistant", "message": SECRET}]])
def test_other_transcripts_do_not_fail(messages: Any) -> None:
    assert SECRET not in trace.line(messages)
    assert set(trace.usage(messages).values()) <= {0}


def test_surprise_does_not_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(messages: Any) -> None:
        raise RecursionError(SECRET)

    monkeypatch.setattr(trace, "numbers", broken)
    assert trace.line(SESSION) == trace.UNKNOWN
    assert trace.usage(SESSION) == {}


def test_step_prints_the_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Also when the session is discarded: then it is of interest too."""
    path = tmp_path / "transcript.json"
    path.write_text(json.dumps(SESSION), encoding="utf-8")
    for name, value in {"EXECUTION_FILE": str(path), "DATA_DIR": "/data", "MCP_CONFIG": ""}.items():
        monkeypatch.setenv(name, value)
    assert cli.run_check_session() == 1
    assert capsys.readouterr().out.startswith(f"{trace.line(SESSION)}\n::error::")


def read(number: int, path: str, first: int, count: int, total: int, **given: int) -> list[dict[str, Any]]:
    return [use(number, "Read", file_path=path, **given), back(number, **lines(first, count, total))]


def test_long_file_in_parts_is_not_read_again() -> None:
    parts = [*read(1, "/a", 1, 100, 250), *read(2, "/a", 101, 100, 250, offset=101), *read(3, "/b", 1, 10, 10)]
    assert trace.repeated(trace.calls(parts)) == []
    [again] = trace.repeated(trace.calls([*parts, *read(4, "/a", 200, 51, 250, offset=200)]))
    assert (again.first, again.last) == (200, 250)


def test_reads_without_details_go_by_what_was_asked_for() -> None:
    asked = [{"offset": 1, "limit": 10}, {"offset": 11, "limit": 10}, {"offset": 20}]
    found = trace.calls([message for number, given in enumerate(asked) for message in (use(number, "Read", file_path="/a", **given), back(number))])
    assert [call.first for call in trace.repeated(found)] == [20]


@pytest.mark.parametrize(
    ("given", "details", "expected"),
    [
        ({}, lines(1, 100, 250), True),
        ({}, lines(1, 250, 250), False),
        ({"limit": 100}, lines(1, 100, 250), False),
        ({"limit": 200}, lines(1, 100, 250), True),
        ({"offset": 300}, lines(300, 0, 250), False),
    ],
)
def test_read_that_was_cut(given: dict[str, int], details: dict[str, Any], expected: bool) -> None:
    [call] = trace.calls([use(1, "Read", file_path="/a", **given), back(1, **details)])
    assert call.is_cut == expected


def test_searches() -> None:
    found = trace.calls(
        [
            *(use(number, "Grep", pattern="x") for number in range(4)),
            back(0, "No matches found\n\nFound 0 total occurrences across 0 files."),
            back(1, "<persisted-output>\nOutput too large (52.3KB)."),
            back(2, [{"type": "text", "text": "a:1:x"}], appliedLimit=250),
            back(3, "a:1:No matches found"),
        ]
    )
    assert [(call.is_empty, call.is_cut) for call in found] == [(True, False), (False, True), (False, True), (False, False)]
