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

from reviewer.session import problems

START: dict[str, Any] = {
    "type": "system",
    "subtype": "init",
    "tools": ["Glob", "Grep", "Read", "StructuredOutput"],
    "permissionMode": "dontAsk",
    "additional_directories": ["/data"],
    "mcp_servers": [],
    "skills": [],
    "slash_commands": [],
    "agents": ["claude", "Explore"],
    "plugins": [{"name": "x", "path": "builtin", "source": "x@builtin"}],
}


def test_expected_session() -> None:
    assert problems([{"type": "assistant"}, START], "/data") == []


@pytest.mark.parametrize(
    "change",
    [
        {"tools": ["Glob", "Grep", "Read", "StructuredOutput", "Bash"]},
        {"permissionMode": "default"},
        {"additional_directories": ["/data", "/"]},
        {"mcp_servers": [{"name": "x"}]},
        {"skills": ["x"]},
        {"slash_commands": ["x"]},
        {"agents": ["claude", "planted"]},
        {"plugins": [{"name": "x", "path": "/data", "source": "x@planted"}]},
    ],
)
def test_any_difference_is_a_problem(change: dict[str, Any]) -> None:
    assert len(problems([START, {**START, **change}], "/data")) == 1


def test_built_in_agent_that_is_switched_on_from_outside() -> None:
    """It costs no review. Any other agent still does, whatever its name looks like."""
    assert problems([{**START, "agents": [*START["agents"], "web-fetch"]}], "/data") == []
    for name in ("planted", "web-fetch-2", "Web-Fetch", "planted:web-fetch"):
        [problem] = problems([{**START, "agents": [*START["agents"], "web-fetch", name]}], "/data")
        assert problem == f"agents: ['{name}']"


@pytest.mark.parametrize("status", ["connected", "failed"])
def test_session_with_the_fetch_tool(status: str) -> None:
    tools = [*START["tools"], "mcp__related__fetch"] if status == "connected" else START["tools"]
    start = {**START, "tools": tools, "mcp_servers": [{"name": "related", "status": status}]}
    assert problems([start], "/data", may_fetch=True) == []
    assert problems([start], "/data")
    assert problems([{**start, "tools": [*tools, "mcp__related__other"]}], "/data", may_fetch=True)
    assert problems([{**start, "mcp_servers": [*start["mcp_servers"], {"name": "planted"}]}], "/data", may_fetch=True)


def test_missing_start_or_field_is_a_problem() -> None:
    assert problems([], "/data")
    assert problems([{key: value for key, value in START.items() if key != "mcp_servers"}], "/data")
