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
"""Counts what a Claude Code session did, from its transcript.

line() goes into the log of a review, and that log can be public. The transcript holds everything
Claude read, so the line has only numbers, and names of tools from a fixed list.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Any

from reviewer import fetcher, session

READ, GREP, GLOB = "Read", "Grep", "Glob"
# How Claude returns its answer. Every review has it, so it is no work.
ANSWER = "StructuredOutput"
KNOWN = session.TOOLS | {fetcher.TOOL}
OTHER = "other"
UNKNOWN = "Claude: no numbers, because the transcript has another form."
# The last line of a read that asked for all of them.
END = 1 << 62


@dataclass(frozen=True)
class Call:
    """One tool call and what came of it. is_refused: it was not allowed, and so never ran. is_failed: it
    ran into an error. is_empty: a search without a result. is_cut: the tool gave less than was asked for.

    first and last are the lines that a read covers, and turn is the number of the request that led to it.
    """

    name: str
    input: dict[str, Any]
    result: str = ""
    is_refused: bool = False
    is_failed: bool = False
    is_empty: bool = False
    is_cut: bool = False
    first: int = 0
    last: int = 0
    turn: int = 0

    @property
    def path(self) -> str:
        return str(self.input.get("file_path", ""))


@dataclass(frozen=True)
class Numbers:
    """turns is how often the model was asked. Claude Code's own num_turns is higher: it also counts each of
    several tool calls in one answer. repeated is how many reads gave lines that an earlier one had given.
    """

    turns: int = 0
    tools: Counter[str] = field(default_factory=Counter)
    failed: int = 0
    refused: int = 0
    repeated: int = 0
    seconds: int = 0
    fresh: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0

    @property
    def tokens_in(self) -> int:
        return self.fresh + self.cache_read + self.cache_write


def line(messages: Any) -> str:
    """The session in one line. Whatever the transcript looks like, this does not fail."""
    try:
        return _line(numbers(messages))
    except Exception:  # noqa: BLE001
        return UNKNOWN


def usage(messages: Any) -> dict[str, int]:
    """What the summary says about the session, in and out together. Like line(), this does not fail: it is
    empty when there are no numbers.
    """
    try:
        found = numbers(messages)
    except Exception:  # noqa: BLE001
        return {}
    # Nothing is that large, and Python does not write every number.
    used = {"seconds": found.seconds, "tokens": found.tokens_in + found.output}
    return used if max(used.values()) < END else {}


def numbers(messages: Any) -> Numbers:
    done = calls(messages)
    end = _end(messages)
    usage = _dict(end.get("usage"))
    return Numbers(
        turns=len(_turns(messages)),
        tools=Counter(call.name if call.name in KNOWN else OTHER for call in done if call.name != ANSWER),
        failed=sum(call.is_failed for call in done),
        refused=sum(call.is_refused for call in done),
        repeated=len(repeated(done)),
        seconds=round(_number(end.get("duration_ms")) / 1000),
        fresh=_number(usage.get("input_tokens")),
        cache_read=_number(usage.get("cache_read_input_tokens")),
        cache_write=_number(usage.get("cache_creation_input_tokens")),
        output=_number(usage.get("output_tokens")),
    )


def calls(messages: Any) -> list[Call]:
    """Every tool call, in order."""
    results = {}
    for message in _dicts(messages):
        for block in _blocks(message, "tool_result"):
            results[str(block.get("tool_use_id"))] = (block, _dict(message.get("tool_use_result")))
    denied = {str(item.get("tool_use_id")) for item in _dicts(_end(messages).get("permission_denials"))}
    denied |= {str(message.get("tool_use_id")) for message in _dicts(messages) if message.get("subtype") == "permission_denied"}
    turns = _turns(messages)
    asked = {str(block.get("id")): (block, turns.get(_answer(message), 0)) for message in _dicts(messages) for block in _blocks(message, "tool_use")}
    return [replace(_call(block, *results.get(name, ({}, {})), is_refused=name in denied), turn=turn) for name, (block, turn) in asked.items()]


def _answer(message: dict[str, Any]) -> str:
    """The ID of the model's answer. One answer can come in several messages."""
    return str(_dict(message.get("message")).get("id"))


def _turns(messages: Any) -> dict[str, int]:
    """The number of each answer."""
    found = dict.fromkeys(_answer(message) for message in _dicts(messages) if message.get("type") == "assistant")
    return {name: number for number, name in enumerate(found, 1)}


def repeated(done: list[Call]) -> list[Call]:
    """The reads of lines that an earlier read has given. Reading a long file in parts is none."""
    seen: dict[str, list[Call]] = {}
    found = []
    for call in done:
        if call.name != READ or call.is_failed or call.is_refused:
            continue
        before = seen.setdefault(call.path, [])
        if any(call.first <= other.last and other.first <= call.last for other in before):
            found.append(call)
        before.append(call)
    return found


def _line(found: Numbers) -> str:
    tools = ", ".join(f"{name} {count}" for name, count in sorted(found.tools.items(), key=lambda item: (-item[1], item[0])))
    parts = [
        f"{found.turns} turns",
        f"{found.tools.total()} tool calls{f' ({tools})' if tools else ''}",
        f"{found.failed} failed",
        f"{found.repeated} repeated reads",
        f"{found.refused} refused",
        f"{found.seconds} s",
        f"{_short(found.tokens_in)} tokens in",
        f"{_short(found.output)} out",
    ]
    return f"Claude: {', '.join(parts)}"


def _short(count: int) -> str:
    return f"{round(count / 1000)}k" if count >= 1000 else str(count)


def _call(block: dict[str, Any], result: dict[str, Any], details: dict[str, Any], *, is_refused: bool) -> Call:
    name, given = str(block.get("name")), _dict(block.get("input"))
    text = _text(result.get("content"))
    is_failed = result.get("is_error") is True and not is_refused
    call = Call(name, given, text, is_refused, is_failed)
    if is_failed or is_refused or not result:
        return call
    if name == READ:
        return _read(call, _dict(details.get("file")))
    if name in (GREP, GLOB):
        is_cut = (
            text.startswith("<persisted-output>")
            or bool(details.get("appliedLimit") and not given.get("head_limit"))
            or details.get("truncated") is True
        )
        return Call(name, given, text, is_empty=text.startswith(("No files found", "No matches found")), is_cut=is_cut)
    return call


def _read(call: Call, file: dict[str, Any]) -> Call:
    """With the lines the tool says it gave, or else those that were asked for."""
    first, limit = _number(call.input.get("offset")) or 1, _number(call.input.get("limit"))
    wanted = first + limit - 1 if limit else END
    if "numLines" not in file:
        return Call(call.name, call.input, call.result, first=first, last=wanted)
    first = _number(file.get("startLine")) or first
    last = first + _number(file.get("numLines")) - 1
    return Call(call.name, call.input, call.result, is_cut=last < min(wanted, _number(file.get("totalLines"))), first=first, last=last)


def _end(messages: Any) -> dict[str, Any]:
    """What Claude Code says about the whole session, or nothing."""
    return next((message for message in reversed(list(_dicts(messages))) if message.get("type") == "result"), {})


def _blocks(message: dict[str, Any], kind: str) -> Iterator[dict[str, Any]]:
    return (block for block in _dicts(_dict(message.get("message")).get("content")) if block.get("type") == kind)


def _text(content: Any) -> str:
    return content if isinstance(content, str) else "\n".join(str(part.get("text", "")) for part in _dicts(content))


def _dicts(value: Any) -> Iterator[dict[str, Any]]:
    return (item for item in value if isinstance(item, dict)) if isinstance(value, list) else iter(())


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _number(value: Any) -> int:
    """A count from the transcript. Anything else there counts as none."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0
