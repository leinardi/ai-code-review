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

from reviewer.command import LONGEST_REASON, Accept, InvalidCommand, Options, parse


@pytest.mark.parametrize(
    ("body", "options"),
    [
        ("/review", Options()),
        (" /review \r\n", Options()),
        ("/review high", Options(effort="high")),
        ("/review weak full", Options("full", "weak")),
        ("/review incremental strong low", Options("incremental", "strong", "low")),
        ("/review accept it is  meant so", Accept("it is meant so")),
        (f"/review accept {'x' * LONGEST_REASON}", Accept("x" * LONGEST_REASON)),
        ("/review accept accept", Accept("accept")),
        ("/reviews accept x", None),
        ("", None),
        ("/reviews", None),
        ("/Review", None),
        ("> /review", None),
        ("see /review", None),
        ("text\n/review", None),
    ],
)
def test_parse(body: str, options: Options | Accept | None) -> None:
    assert parse(body) == options


@pytest.mark.parametrize(
    "body",
    [
        "/review fast",
        "/review low high",
        "/review full full",
        "/review\nfull",
        "/review accept",
        "/review accept a\nb",
        "/review low accept x",
        "/review FULL",
    ],
)
def test_invalid(body: str) -> None:
    with pytest.raises(InvalidCommand):
        parse(body)
