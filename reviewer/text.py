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
"""Makes text written by the model harmless in a GitHub comment.

It could carry whatever a pull request told the model to write: hidden data that looks like ours,
mentions that notify people, HTML, images that call another server.
"""

from __future__ import annotations

import re

ZERO_WIDTH = "\N{ZERO WIDTH SPACE}"
_FENCE = re.compile(r"^(`{3,})([\w+-]*)$")
_SPAN = re.compile(r"`[^`\n]+`")
_CODE = re.compile(r"(`[^`]*`)")
_MENTION = re.compile(r"@(?=[A-Za-z0-9])")
_REFERENCE = re.compile(r"#(?=\d)")


def _defang(text: str) -> str:
    text = text.replace("<", "&lt;").replace("![", "!\\[")
    return _REFERENCE.sub(f"#{ZERO_WIDTH}", _MENTION.sub(f"@{ZERO_WIDTH}", text))


def _prose(text: str) -> str:
    """Leaves inline code alone, but only when it is plain where GitHub sees code.

    One odd backtick anywhere can pair up differently there, so then nothing counts as code. What
    looks like the edge of a code block here is indented or quoted, and must not become one there.
    """
    text = text.replace("```", "'''")
    is_plain = "``" not in text and "\\`" not in text and all(line.count("`") % 2 == 0 for line in text.split("\n"))
    if not is_plain:
        return _defang(text)
    spans = _SPAN.findall(text)
    pieces = [_defang(piece) for piece in _SPAN.split(text)]
    return "".join(piece + span for piece, span in zip(pieces, [*spans, ""], strict=True))


def clean(text: str) -> str:
    """Markdown from the model, with working code blocks and nothing else that acts."""
    text = "".join(char for char in text.replace("\r\n", "\n") if char in "\n\t" or char.isprintable())
    text = text.replace("<!--", "< !--").replace("~~~", "~ ~ ~")
    done: list[str] = []
    prose: list[str] = []
    code: list[str] = []
    fence = ""
    for line in text.split("\n"):
        if fence:
            # GitHub ends a block at a longer run too, and at an indented one.
            is_end = len(line.strip()) >= len(fence) and set(line.strip()) == {"`"}
            code.append(fence if is_end else line)
            if is_end:
                done.append("\n".join(code))
                fence, code = "", []
        elif match := _FENCE.match(line):
            # Another kind of block would be a suggestion, which only this package may write.
            fence = match[1]
            done.append(_prose("\n".join(prose)))
            prose, code = [], [fence if match[2] == "suggestion" else line]
        else:
            prose.append(line)
    # A block that never ends is no block.
    done.append(_prose("\n".join([*code, *prose])) if fence else _prose("\n".join(prose)))
    return "\n".join(part for part in done if part).strip()


def line(text: str) -> str:
    """One line of text. Inline code in it stays code."""
    return _prose(" ".join(clean_controls(text).split()).replace("<!--", "< !--"))


def cell(content: str, *, is_table: bool = True) -> str:
    """One line as the text of a link, in a table or not. A bar would end the cell, and a bracket the link."""
    names = {"\\": "&#92;", "|": "&#124;", "[": "&#91;", "]": "&#93;"}
    pieces = []
    for piece in _CODE.split(line(content)):
        if piece.startswith("`") and not is_table:
            pieces.append(piece)
        elif piece.startswith("`"):
            # In code, only the bar matters. A backslash in front of it would take its own one away.
            pieces.append(piece.replace("\\|", f"\\{ZERO_WIDTH}|").replace("|", "\\|"))
        else:
            pieces.append("".join(names.get(char, char) for char in piece))
    return "".join(pieces)


def clean_controls(text: str) -> str:
    return "".join(char if char.isprintable() else " " for char in text)


def code(text: str) -> str:
    """Inline code, such as a path."""
    # Taking "<!--" out could join its neighbours to a new one. A space cannot.
    return f"`{' '.join(clean_controls(text).replace('`', '').replace('<!', '< !').split())}`"


def block(text: str, kind: str = "") -> str:
    """A code block that its content cannot close."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    # Code is shown as it is, except for what notes.py would read as our own data.
    return f"{fence}{kind}\n{text.replace('<!-- ai-code-review', '< !-- ai-code-review')}\n{fence}"
