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

import base64

import pytest

from reviewer.leaks import has_credential, has_token

# Made up, and split so that no scanner takes them for real ones.
TOKEN = "sk-ant-" + "oat01-Zq8_x7Yw+4/kLmNoPq"


@pytest.mark.parametrize("before", ["", "a", "ab", "abc", "Authorization: "])
def test_every_form_is_found(before: str) -> None:
    encoded = base64.b64encode(f"{before}{TOKEN}!".encode()).decode()
    urlsafe = base64.urlsafe_b64encode(f"{before}{TOKEN}!".encode()).decode()
    for text in (TOKEN, " ".join(TOKEN), "\n".join(TOKEN), TOKEN[::-1], TOKEN.encode().hex(), encoded, urlsafe):
        assert has_token(f"text {text} text", [TOKEN])


def test_nothing_else_is() -> None:
    assert not has_token("an ordinary sentence", [TOKEN, ""])
    assert not has_token("short", ["short"])


@pytest.mark.parametrize(
    "text",
    [
        "ghp_" + "a" * 36,
        "github_pat_" + "A1" * 20,
        "AKIA" + "ABCDEFGH12345678",
        "-----BEGIN RSA " + "PRIVATE KEY-----",
        "sk-ant-" + "oat01-" + "Zq8_x7Yw" * 4,
    ],
)
def test_known_shapes(text: str) -> None:
    assert has_credential(f"key: {text}")


def test_talking_about_credentials_is_fine() -> None:
    assert not has_credential("The key on line 3 of config.py starts with sk- and is committed. Use GITHUB_TOKEN instead of ghp_ tokens.")
