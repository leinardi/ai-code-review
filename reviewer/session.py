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
"""Checks what a Claude Code session said it was allowed to do.

The flags in review/action.yaml are the isolation, and the isolation test proves them. This is the
second look: a session that started with anything else has its result thrown away.
"""

from __future__ import annotations

from typing import Any

from reviewer import fetcher

# StructuredOutput is how Claude Code returns the answer to --json-schema.
TOOLS = frozenset({"Glob", "Grep", "Read", "StructuredOutput"})
# Built into Claude Code. They cannot run without the Agent tool, which is not offered. Anthropic can switch
# one on from outside, for the same version of Claude Code: web-fetch appeared like that. An agent that
# is missing here costs every review, so add each one that is built in.
AGENTS = frozenset({"claude", "claude-code-guide", "Explore", "general-purpose", "Plan", "statusline-setup", "web-fetch"})
MODE = "dontAsk"
EMPTY = ("skills", "slash_commands")


def problems(messages: list[dict[str, Any]], data_dir: str, *, may_fetch: bool = False) -> list[str]:
    """Every difference between the session and the expected one; empty when there is none.

    may_fetch: it was given the tool for related repositories. A session without it is fine too: when
    the tool does not start, the review goes on.
    """
    starts = [message for message in messages if message.get("type") == "system" and message.get("subtype") == "init"]
    if not starts:
        return ["the session never said what it was started with"]
    return [problem for start in starts for problem in _differences(start, data_dir, may_fetch=may_fetch)]


def answer(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    """What Claude returned for --json-schema, or None."""
    found = [message.get("structured_output") for message in messages if message.get("type") == "result"]
    return found[-1] if found and isinstance(found[-1], dict) else None


def limit_resets(messages: list[dict[str, Any]]) -> int | None:
    """When the plan has usage again, if the session ended because it is used up.

    Claude Code repeats a request after a short rate limit by itself, so only this one remains.
    """
    if not any(message.get("type") == "result" and message.get("api_error") == "usage_limit_reached" for message in messages):
        return None
    infos = [message.get("rate_limit_info") or {} for message in messages if message.get("type") == "rate_limit_event"]
    times = [info["resetsAt"] for info in infos if info.get("status") == "rejected" and isinstance(info.get("resetsAt"), int)]
    return times[-1] if times else 0


def _differences(start: dict[str, Any], data_dir: str, *, may_fetch: bool) -> list[str]:
    found = []
    if set(start.get("tools", [])) - ({fetcher.TOOL} if may_fetch else set()) != TOOLS:
        found.append(f"tools: {start.get('tools')}")
    if start.get("permissionMode") != MODE:
        found.append(f"permission mode: {start.get('permissionMode')}")
    if start.get("additional_directories") != [data_dir]:
        found.append(f"additional directories: {start.get('additional_directories')}")
    if [server.get("name") for server in start.get("mcp_servers", [{}])] != ([fetcher.SERVER] if may_fetch else []):
        found.append(f"mcp_servers: {start.get('mcp_servers')}")
    found += [f"{name}: {start.get(name)}" for name in EMPTY if start.get(name) != []]
    if extra := set(start.get("agents", [])) - AGENTS:
        found.append(f"agents: {sorted(extra)}")
    if plugins := [plugin for plugin in start.get("plugins", []) if plugin.get("path") != "builtin"]:
        found.append(f"plugins: {plugins}")
    return found
