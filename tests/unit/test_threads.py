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

from fakes import APP, REPO, FakeGitHub
from reviewer import threads


def thread(name: str, author: dict[str, str] | None, resolved: bool = False) -> dict[str, Any]:
    return {"id": name, "isResolved": resolved, "comments": {"nodes": [{"author": author}]}}


def test_only_the_apps_own_open_threads_are_resolved() -> None:
    github = FakeGitHub()
    app = github.actor(APP)
    github.threads = [
        thread("own", app),
        thread("done", app, resolved=True),
        thread("person", github.actor(APP, "User")),
        thread("deleted", None),
        thread("unwanted", app),
    ]
    assert threads.resolve(github, REPO, 7, APP, ["own", "done", "person", "deleted", "elsewhere"]) == ["own"]
    assert github.resolved == ["own"]
