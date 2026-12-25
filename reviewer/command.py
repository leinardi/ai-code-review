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
"""The `/review` command."""

from __future__ import annotations

from dataclasses import dataclass

NAME = "/review"
SCOPES = ("full", "incremental")
TIERS = ("strong", "weak")
EFFORTS = ("low", "medium", "high")
KINDS = {"scope": SCOPES, "tier": TIERS, "effort": EFFORTS}
ACCEPT = "accept"
LONGEST_REASON = 300
USAGE = "`/review [full|incremental] [strong|weak] [low|medium|high]`, or `/review accept <reason>` to accept what the last review has found"


class InvalidCommand(Exception):
    """A `/review` with options it does not have."""


@dataclass(frozen=True)
class Options:
    """What the command asked for; None is the repository's default."""

    scope: str | None = None
    tier: str | None = None
    effort: str | None = None

    def __str__(self) -> str:
        return ", ".join(value for value in (self.scope, self.tier, self.effort) if value) or "default options"


@dataclass(frozen=True)
class Accept:
    """Not a review: the findings of the last one stay as they are, for this reason."""

    reason: str


def parse(body: str) -> Options | Accept | None:
    """The options of a comment that is a `/review` command, or None for any other comment.

    The command is the whole comment: a line that only quotes or mentions it starts nothing.
    """
    lines = body.strip().splitlines()
    words = lines[0].split() if lines else []
    if not words or words[0] != NAME:
        return None
    if len(lines) > 1:
        raise InvalidCommand("the comment must hold the command only")
    if words[1:2] == [ACCEPT]:
        reason = " ".join(words[2:])
        if not reason:
            raise InvalidCommand("accept needs a reason")
        if len(reason) > LONGEST_REASON:
            raise InvalidCommand(f"the reason has {len(reason)} characters, and may have {LONGEST_REASON}")
        return Accept(reason)
    chosen: dict[str, str] = {}
    for word in words[1:]:
        kind = next((kind for kind, values in KINDS.items() if word in values), None)
        if kind is None:
            raise InvalidCommand("unknown option")
        if kind in chosen:
            raise InvalidCommand(f"{chosen[kind]} and {word} exclude each other")
        chosen[kind] = word
    return Options(**chosen)
