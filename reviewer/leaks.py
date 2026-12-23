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
"""Finds a credential in text that is about to leave the review job."""

from __future__ import annotations

import base64
import re
import urllib.parse
from collections.abc import Iterable
from typing import Any

# What the well-known credentials look like. A review never has to quote one.
SHAPES = re.compile(
    r"gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-ant-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9]{32,}"
    r"|A[KS]IA[A-Z0-9]{16}|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{35}|glpat-[A-Za-z0-9_-]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\."
)
SHORTEST = 8


def _forms(token: str) -> set[str]:
    """The token as it is, reversed, and in the encodings a model can write by hand."""
    raw = token.encode()
    found = {token, token[::-1], raw.hex(), raw.hex().upper(), urllib.parse.quote(token, safe="")}
    for before in range(3):
        # Base64 depends on what comes before: these are the characters no neighbour can change.
        encoded = base64.b64encode(b"x" * before + raw).decode().rstrip("=")
        middle = encoded[(before * 8 + 5) // 6 : (before + len(raw)) * 8 // 6]
        found |= {middle, middle.replace("+", "-").replace("/", "_")}
    return found


def texts(value: Any) -> list[str]:
    """Every text in a JSON value. In its serialised form, a line break is no line break."""
    if isinstance(value, str):
        return [value]
    items = [*value, *value.values()] if isinstance(value, dict) else value if isinstance(value, list | tuple) else []
    return [text for item in items for text in texts(item)]


def _visible(text: str) -> str:
    """Without the characters that text.py drops: they must not hide what comes out in the end."""
    return "".join(char for char in text if char.isprintable() or char in "\n\t")


def has_token(text: str, tokens: Iterable[str]) -> bool:
    """Whether one of the tokens is in the text. Spaces and line breaks do not hide it."""
    dense = re.sub(r"[\s`]+", "", _visible(text))
    return any(form in dense for token in tokens if len(token) >= SHORTEST for form in _forms(token))


def has_credential(text: str) -> bool:
    """Whether something in the text looks like a credential, also when a line break splits it."""
    seen = _visible(text)
    # text.code takes backticks out of a path.
    forms = (seen, seen.replace("`", ""), re.sub(r"\s*\n\s*", "", seen.replace("`", "")))
    return any(SHAPES.search(form) for form in forms)
