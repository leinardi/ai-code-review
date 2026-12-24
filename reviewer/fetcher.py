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
"""The one tool Claude gets besides reading: it fetches a related repository, also at a tag.

An MCP server on standard input and output, one JSON message per line. It takes a name from the list
that was fixed before Claude started, and nothing else decides which repository is read. The version
can come from the pull request, so it only ever names a tag there: GitHub also serves commits of forks
under the address of a repository, but only somebody who can write to it can make a tag. A commit is
compared and never fetched. The files go into the data folder, where Claude can only read.
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any, TextIO

from reviewer import related
from reviewer.related import Budget, Copy, OtherCommit, Source

SERVER = "related"
FETCH = "fetch"
# The name Claude Code gives it.
TOOL = f"mcp__{SERVER}__{FETCH}"
PROTOCOL = "2025-06-18"
METHOD_NOT_FOUND = -32601
# Of a file in bytes. A slash in a tag needs three of them.
LONGEST_NAME = 240
# What Claude must not do with a version it did not get.
WITHOUT = "No other copy stands for it, so do not judge the change by one: say under not_judged that this version could not be read."


def config(run: Path, state: Path) -> dict[str, Any]:
    """The content of the file for --mcp-config."""
    server = {"command": sys.executable, "args": ["-I", str(run), "serve-related"], "env": {"RELATED_STATE": str(state)}}
    return {"mcpServers": {SERVER: server}}


class Refused(Exception):
    """A request that is answered with an error, and the text of it."""


class Server:
    """Answers the messages of one session."""

    def __init__(self, sources: list[Source], work: Path, data: Path, budget: Budget | None = None) -> None:
        self._sources = {source.name: source for source in sources}
        self._work = work
        self._data = data
        self._budget = budget or Budget()
        # By their folder. Each knows its commit, which a later request can expect to be another one.
        self._copies: dict[str, Copy] = {}

    def serve(self, lines: Iterable[str], out: TextIO) -> None:
        for line in lines:
            answer = self.answer(json.loads(line))
            if answer is not None:
                out.write(f"{json.dumps(answer)}\n")
                out.flush()

    def answer(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """The answer to a request, and nothing to a notification."""
        if "id" not in message:
            return None
        params = message.get("params") or {}
        results = {"initialize": self._start, "ping": lambda _: {}, "tools/list": self._list, "tools/call": self._call}
        method = results.get(message.get("method", ""))
        if method is None:
            return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": METHOD_NOT_FOUND, "message": "no such method"}}
        return {"jsonrpc": "2.0", "id": message["id"], "result": method(params)}

    @staticmethod
    def _start(params: dict[str, Any]) -> dict[str, Any]:
        version = params.get("protocolVersion", PROTOCOL)
        return {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": {"name": SERVER, "version": "1"}}

    def _list(self, _: dict[str, Any]) -> dict[str, Any]:
        schema = {
            "type": "object",
            "properties": {
                "name": {"type": "string", "enum": sorted(self._sources)},
                "version": {"type": "string", "description": "A tag, as that repository writes it, such as v1.2.3. Without it: the newest code"},
                "commit": {"type": "string", "description": "The full hash that this repository pins, if it has one. Only with version"},
            },
            "required": ["name"],
            "additionalProperties": False,
        }
        about = "Gets a copy of a related repository, to read its files, also at a tag. Takes some seconds."
        return {"tools": [{"name": FETCH, "description": about, "inputSchema": schema}]}

    def _call(self, params: dict[str, Any]) -> dict[str, Any]:
        arguments = params.get("arguments")
        try:
            if params.get("name") != FETCH or not isinstance(arguments, dict):
                raise Refused("There is no such tool.")
            return _said(self._fetch(**{name: arguments.get(name) for name in ("name", "version", "commit")}), is_error=False)
        except Refused as error:
            return _said(str(error), is_error=True)

    def _fetch(self, name: Any, version: Any, commit: Any) -> str:
        source = self._sources.get(name) if isinstance(name, str) else None
        if source is None:
            raise Refused("This is not one of the repositories the tool can fetch.")
        if version is None and commit is None:
            copy = self._copy(source, "", "It could not be fetched ({}). Go on without it.")
            return f"Its files are in `{copy.place}`.{related.about_omitted(source, self._data)}"
        if not isinstance(version, str) or not related.VERSION.fullmatch(version):
            raise Refused(f"A version is a tag, such as v1.2.3. {WITHOUT}")
        if commit is not None and (not isinstance(commit, str) or not related.COMMIT.fullmatch(commit)):
            raise Refused(f"A commit is a full hash, in small letters. {WITHOUT}")
        source = replace(source, version=version)
        if len(Path(source.omitted).name) > LONGEST_NAME:
            raise Refused(f"This version is too long. {WITHOUT}")
        problem = f"The tag `{version}` could not be fetched ({{}}). It may have another name there, such as v1.2.3 for 1.2.3. {WITHOUT}"
        copy = self._copy(source, commit or "", problem)
        same = "the commit that is pinned" if commit else "not compared with a pinned commit"
        kind = "floating" if not commit and related.is_floating(version) else "fixed"
        about = f"This is `{name}` at the tag `{version}`, commit {copy.commit}, {same}. The version is {kind}."
        return f"{about} Its files are in `{copy.place}`.{related.about_omitted(source, self._data)}"

    def _copy(self, source: Source, commit: str, problem: str) -> Copy:
        """The copy, from before or a new one. Whatever is asked for, its commit is compared again."""
        known = self._copies.get(source.folder)
        if known is None:
            known = self._new(source, commit, problem)
            self._copies[source.folder] = known
        if commit and known.commit != commit:
            raise Refused(f"{_other(source, known.commit, commit)} What is in `{known.place}` is not what this repository uses. {WITHOUT}")
        return known

    def _new(self, source: Source, commit: str, problem: str) -> Copy:
        budget = self._budget
        # What was copied before Claude started costs nothing.
        if not (self._data / source.folder).exists() and (budget.left <= 0 or budget.space <= 0 or (source.version and budget.versions <= 0)):
            raise Refused(f"Nothing more can be fetched in this review. {WITHOUT}")
        budget.versions -= 1 if source.version else 0
        start = time.monotonic()
        try:
            copy = related.copy(source, self._work, self._data, expected=commit, seconds=budget.left, space=budget.space)
        except OtherCommit as error:
            raise Refused(f"{_other(source, error.commit, commit)} {WITHOUT}") from None
        except related.ERRORS as error:
            raise Refused(problem.format(type(error).__name__)) from None
        finally:
            budget.seconds -= time.monotonic() - start
        budget.space -= copy.size
        return copy


def _other(source: Source, found: str, commit: str) -> str:
    return f"The tag `{source.version}` is commit {found} now, and not {commit}. Another tag may be it, such as the exact version."


def _said(text: str, *, is_error: bool) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}
