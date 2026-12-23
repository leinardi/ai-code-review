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
"""A Claude API stand-in for the isolation test.

It never thinks: on each turn it asks for the next tool call of a fixed script, and records what
Claude Code sent, which is the list of tools it offers and the result of every call. No real
credential or usage is involved. Listens on 127.0.0.1 only.

    fake_api.py SCRIPT.json RECORD.json PORT_FILE

SCRIPT.json is a list of {"name": tool, "input": {...}}; {"hang": seconds} answers nothing for that
long instead. RECORD.json is rewritten on every request.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

CALL_ID = "toolu_script_"


class Script:
    """The scripted conversation and the record of what was sent."""

    def __init__(self, calls: list[dict[str, Any]], record: Path) -> None:
        self.calls = calls
        self.record = record
        self.requests: list[dict[str, Any]] = []
        self.results: dict[int, dict[str, Any]] = {}
        self.other: list[str] = []
        self.lock = threading.Lock()

    def answer(self, request: dict[str, Any]) -> list[dict[str, Any]]:
        """The content blocks of the next turn."""
        with self.lock:
            tools = [tool.get("name") for tool in request.get("tools", [])]
            self.requests.append(
                {"model": request.get("model"), "tools": tools, "system": request.get("system"), "messages": request.get("messages")}
            )
            self._collect(request)
            self._save()
            if not tools:
                return [{"type": "text", "text": "ok"}]
            step = 1 + max(self._asked(request), default=-1)
            if step >= len(self.calls):
                return [{"type": "text", "text": "done"}]
            call = self.calls[step]
        if "hang" in call:
            time.sleep(call["hang"])
        return [{"type": "tool_use", "id": f"{CALL_ID}{step}", **call}]

    def note(self, line: str) -> None:
        with self.lock:
            self.other.append(line)
            self._save()

    @staticmethod
    def _blocks(request: dict[str, Any], kind: str) -> list[dict[str, Any]]:
        found = []
        for message in request.get("messages", []):
            content = message.get("content")
            if isinstance(content, list):
                found += [block for block in content if block.get("type") == kind]
        return found

    def _asked(self, request: dict[str, Any]) -> list[int]:
        ids = [block["id"] for block in self._blocks(request, "tool_use")]
        return [int(call_id.removeprefix(CALL_ID)) for call_id in ids if call_id.startswith(CALL_ID)]

    def _collect(self, request: dict[str, Any]) -> None:
        for block in self._blocks(request, "tool_result"):
            call_id = block.get("tool_use_id", "")
            if call_id.startswith(CALL_ID):
                step = int(call_id.removeprefix(CALL_ID))
                self.results[step] = {**self.calls[step], "is_error": bool(block.get("is_error")), "content": block.get("content")}

    def _save(self) -> None:
        results = [self.results[step] for step in sorted(self.results)]
        self.record.write_text(json.dumps({"requests": self.requests, "results": results, "other": self.other}, indent=1), encoding="utf-8")


def events(model: str, blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The streaming form of one assistant message."""
    usage = {"input_tokens": 1, "output_tokens": 1}
    message: dict[str, Any] = {
        "id": "msg_fake",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": usage,
    }
    stream: list[dict[str, Any]] = [{"type": "message_start", "message": message}]
    start: dict[str, Any]
    for index, block in enumerate(blocks):
        if block["type"] == "text":
            start = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": block["text"]}
        else:
            start = {**block, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        stream += [
            {"type": "content_block_start", "index": index, "content_block": start},
            {"type": "content_block_delta", "index": index, "delta": delta},
            {"type": "content_block_stop", "index": index},
        ]
    reason = "tool_use" if any(block["type"] == "tool_use" for block in blocks) else "end_turn"
    stream.append({"type": "message_delta", "delta": {"stop_reason": reason, "stop_sequence": None}, "usage": {"output_tokens": 1}})
    stream.append({"type": "message_stop"})
    return stream


def handler(script: Script) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, status: int, kind: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, value: object) -> None:
            self._send(status, "application/json", json.dumps(value).encode())

        def do_GET(self) -> None:
            script.note(f"GET {self.path}")
            self._json(404, {"type": "error", "error": {"type": "not_found_error", "message": "not here"}})

        do_HEAD = do_GET

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            path = self.path.split("?")[0]
            if path == "/v1/messages/count_tokens":
                self._json(200, {"input_tokens": 1})
                return
            if path != "/v1/messages":
                script.note(f"POST {self.path}")
                self._json(404, {"type": "error", "error": {"type": "not_found_error", "message": "not here"}})
                return
            request = json.loads(body)
            blocks = script.answer(request)
            stream = events(str(request.get("model")), blocks)
            if request.get("stream"):
                text = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in stream)
                self._send(200, "text/event-stream", text.encode())
                return
            message = stream[0]["message"]
            self._json(200, {**message, "content": blocks, "stop_reason": stream[-2]["delta"]["stop_reason"]})

        def log_message(self, format: str, *args: object) -> None:
            """Quiet: the record says it all."""

    return Handler


def main() -> None:
    script_path, record, port_file = (Path(arg) for arg in sys.argv[1:4])
    script = Script(json.loads(script_path.read_text(encoding="utf-8")), record)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(script))
    port_file.write_text(str(server.server_address[1]), encoding="utf-8")
    server.serve_forever()


if __name__ == "__main__":
    main()
