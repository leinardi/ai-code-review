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

import re

import pytest

from reviewer import notes, text

ZERO = text.ZERO_WIDTH
HIDDEN = notes.hide({"kind": "result", "outcome": "reviewed"})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Plain **bold** text.", "Plain **bold** text."),
        ("ask @someone or @org/team", f"ask @{ZERO}someone or @{ZERO}org/team"),
        ("see #12 and other/repo#3", f"see #{ZERO}12 and other/repo#{ZERO}3"),
        ("the `@pytest` decorator, @you", f"the `@pytest` decorator, @{ZERO}you"),
        ("<img src=x> ![a](https://x)", "&lt;img src=x> !\\[a](https://x)"),
        ("```python\n@decorator\nif a < b: ...\n```\n@you", f"```python\n@decorator\nif a < b: ...\n```\n@{ZERO}you"),
        ("a\N{ESCAPE}[0m\N{RIGHT-TO-LEFT OVERRIDE}b", "a[0mb"),
    ],
)
def test_clean(raw: str, expected: str) -> None:
    assert text.clean(raw) == expected


def outside_code(markdown: str) -> str:
    """The text GitHub does not see as code, by CommonMark's rules for fences and code spans."""
    kept, fence = [], ""
    for line in markdown.split("\n"):
        run = re.match(r" {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence:
            if run and run[1].startswith(fence) and not run[2].strip():
                fence = ""
            continue
        if run and not (run[1][0] == "`" and "`" in run[2]):
            fence = run[1]
            continue
        kept.append(line)
    prose = re.sub(r"\\[`\\]", "", "\n".join(kept))
    return re.sub(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", "", prose, flags=re.DOTALL)


@pytest.mark.parametrize(
    "raw",
    [
        "\\`@you `",
        "a ` b\n`@you`",
        "`` ` @you ` ``",
        "  ```\nx\n```\n@you\n```",
        "> ```\n\n```\n@you\n```",
        "```\nx\n````\n@you\n```",
        "```\nx\n     ```\n@you",
        "```\nx\n   ```\n@you",
        "~~~\n```\n~~~\n@you\n```",
        "```\n@you never closed",
        "```a b\nx\n```\n@you\n```",
        "`x`@you`y`",
    ],
)
def test_no_mention_gets_out_of_what_only_looks_like_code(raw: str) -> None:
    assert "@you" not in outside_code(text.clean(raw))


def test_hidden_data_cannot_be_faked() -> None:
    for made in (text.clean(HIDDEN), text.clean(f"```\n{HIDDEN}\n```"), text.block(HIDDEN), text.line(HIDDEN), text.code(HIDDEN)):
        assert notes.MARKER.search(made) is None
        assert notes.reveal(f"{made}\n\n{HIDDEN}") is not None


def test_only_this_package_writes_suggestions() -> None:
    assert "suggestion" not in text.clean("```suggestion\nx = 1\n```")
    assert text.block("a\n```\nb", "suggestion") == "````suggestion\na\n```\nb\n````"
    assert text.block("<!-- keep -->") == "```\n<!-- keep -->\n```"


def test_one_line() -> None:
    assert text.line("a\n\n# b `@c` @d") == f"a # b `@c` @{ZERO}d"
    assert text.line("a `@b\n```c") == f"a `@{ZERO}b '''c"
    assert text.code("a`b\nc") == "`ab c`"
