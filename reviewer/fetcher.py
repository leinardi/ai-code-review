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
"""The one tool Claude gets besides reading: it fetches a related repository by its name.

An MCP server on standard input and output, one JSON message per line. It takes a name from the list
that was fixed before Claude started, and nothing else, so nothing Claude reads can make it fetch
something other than that. The files go into the data folder, where Claude can only read.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any, TextIO

from reviewer import related
from reviewer.related import Source

SERVER = "related"
FETCH = "fetch"
# The name Claude Code gives it.
TOOL = f"mcp__{SERVER}__{FETCH}"
PROTOCOL = "2025-06-18"
METHOD_NOT_FOUND = -32601


def config(run: Path, state: Path) -> dict[str, Any]:
    """The content of the file for --mcp-config."""
    server = {"command": sys.executable, "args": ["-I", str(run), "serve-related"], "env": {"RELATED_STATE": str(state)}}
    return {"mcpServers": {SERVER: server}}


class Server:
    """Answers the messages of one session."""

    def __init__(self, sources: list[Source], work: Path, data: Path) -> None:
        self._sources = {source.name: source for source in sources}
        self._work = work
        self._data = data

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
            "properties": {"name": {"type": "string", "enum": sorted(self._sources)}},
            "required": ["name"],
            "additionalProperties": False,
        }
        about = "Gets a copy of a related repository, to read its files. Takes some seconds."
        return {"tools": [{"name": FETCH, "description": about, "inputSchema": schema}]}

    def _call(self, params: dict[str, Any]) -> dict[str, Any]:
        arguments = params.get("arguments")
        name = arguments.get("name") if isinstance(arguments, dict) else None
        source = self._sources.get(name) if isinstance(name, str) and params.get("name") == FETCH else None
        if source is None:
            return _said("This is not one of the repositories the tool can fetch.", is_error=True)
        try:
            place = related.copy(source, self._work, self._data)
        except related.ERRORS as error:
            return _said(f"It could not be fetched ({type(error).__name__}). Go on without it.", is_error=True)
        return _said(f"Its files are in `{place}`.{related.about_omitted(source, self._data)}", is_error=False)


def _said(text: str, *, is_error: bool) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}
