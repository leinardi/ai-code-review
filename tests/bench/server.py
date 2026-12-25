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
"""The unit tests' GitHub behind HTTP, so that the scripts run as they do in a workflow."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from fakes import REPO, FakeGitHub
from reviewer.github import GitHubError

HOME = f"/repos/{REPO}"


@contextmanager
def serve(github: FakeGitHub) -> Iterator[str]:
    """Answers on a port of this computer. Gives the address."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(github, threading.Lock()))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _ask(github: FakeGitHub, method: str, path: str, body: Any) -> Any:
    if path == "/graphql":
        return {"data": github.graphql(body["query"], body["variables"])}
    # The fake knows the paths of its own repository as the client writes them.
    inside = path.removeprefix(f"{HOME}/")
    if method in ("GET", "DELETE"):
        return getattr(github, method.lower())(inside)
    return getattr(github, method.lower())(inside, body)


def _handler(github: FakeGitHub, lock: threading.Lock) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            status, answer = 200, None
            try:
                with lock:
                    answer = _ask(github, self.command, self.path, json.loads(raw) if raw else None)
            except GitHubError as error:
                status, answer = error.status, {"message": str(error)}
            except Exception as error:  # noqa: BLE001
                # Something the fake does not have. Not a temporary status: nobody should try again.
                status, answer = 400, {"message": f"the fake GitHub cannot do this: {self.command} {self.path}: {error!r}"}
            text = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(text)))
            self.end_headers()
            self.wfile.write(text)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _answer

        def log_message(self, format: str, *args: object) -> None:
            """Quiet: a call that fails is in the output of the script."""

    return Handler
