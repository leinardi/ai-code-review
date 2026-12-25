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
"""What a review amounts to, computed from its findings."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from reviewer.contract import BLOCKING, REQUEST_CHANGES, Answer

CLEAN = "approve"
NITS = "approve with remarks"
CHANGES = "request changes"
REACTIONS = {CLEAN: "+1", NITS: "confused", CHANGES: "-1"}


class Open(Protocol):
    """An open finding of an earlier round, as the ledger has it."""

    @property
    def severity(self) -> str: ...
    @property
    def is_blocking(self) -> bool: ...


def asks(answer: Answer, still_open: Sequence[Open] = ()) -> bool:
    """Whether only Claude's own verdict requests changes, and no finding of it or before it explains that.

    A late finding that must not block explains it too, and then the request does not count.
    """
    severities = [finding.severity for finding in answer.findings] + [entry.severity for entry in still_open]
    return answer.verdict == REQUEST_CHANGES and not any(severity in BLOCKING for severity in severities)


def of(answer: Answer, still_open: Sequence[Open] = (), *, is_refused: bool = False) -> str:
    """The stricter of the findings and Claude's own verdict, which alone cannot approve anything.

    is_refused: a script has found something that must change, or findings that block are missing, whatever
    Claude thinks of it.
    """
    if is_refused or asks(answer, still_open) or any(item.is_blocking for item in (*answer.findings, *still_open)):
        return CHANGES
    return NITS if answer.findings or still_open else CLEAN
