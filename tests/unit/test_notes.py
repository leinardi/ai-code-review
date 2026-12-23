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

import pytest

from fakes import APP, OWNER, REPO, FakeGitHub
from reviewer import notes

HIDDEN = notes.hide({"kind": notes.RESULT})


def test_round_trip() -> None:
    data = {"kind": "result", "base": 'a--> <!-- b%3E "é\n', "command": 5}
    hidden = notes.hide(data)
    assert hidden.count(">") == 1
    assert "\n" not in hidden
    assert notes.reveal(f"text\n\n{hidden}") == {"v": 1, **data}


@pytest.mark.parametrize("body", ["", HIDDEN + HIDDEN, "<!-- ai-code-review {broken} -->", HIDDEN.replace('"v": 1', '"v": 2')])
def test_no_data(body: str) -> None:
    assert notes.reveal(body) is None


def test_only_what_the_app_wrote_and_nobody_edited_counts() -> None:
    github = FakeGitHub()
    github.write(github.comments, HIDDEN)
    github.write(github.comments, HIDDEN, author=github.actor(OWNER, "User"))
    github.write(github.comments, HIDDEN, author=github.actor(APP, "User"))
    github.write(github.comments, HIDDEN, author=github.actor("other-app"))
    github.write(github.comments, HIDDEN)["editor"] = github.actor(OWNER, "User")
    kept = github.write(github.comments, HIDDEN)
    kept["editor"] = github.actor(APP)
    github.write(github.comments, HIDDEN)["author"] = None
    review = github.write(github.reviews, HIDDEN)
    expected = [github.comments[0]["databaseId"], kept["databaseId"], review["databaseId"]]
    assert [note.id for note in notes.load(github, REPO, 7, APP)] == expected
