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

from reviewer.contract import REQUEST_CHANGES, Answer, Finding

BLOCKING = ("critical", "high", "medium")
# For a new finding in code that an earlier round has already seen. Without this, a pull request
# could go on for ever.
LATE_BLOCKING = ("critical", "high")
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


def is_blocking(finding: Finding) -> bool:
    return finding.severity in (LATE_BLOCKING if finding.is_late else BLOCKING)


def of(answer: Answer, still_open: Sequence[Open] = (), *, is_refused: bool = False) -> str:
    """The stricter of the findings and Claude's own verdict, which alone cannot approve anything.

    is_refused: a script has found something that must change, whatever Claude thinks of it.

    Its request for changes does not count when a late finding explains it that must not block.
    """
    severities = [(finding.severity, is_blocking(finding)) for finding in answer.findings]
    severities += [(entry.severity, entry.is_blocking) for entry in still_open]
    is_explained = any(severity in BLOCKING and not blocks for severity, blocks in severities)
    if is_refused or any(blocks for _, blocks in severities) or (answer.verdict == REQUEST_CHANGES and not is_explained):
        return CHANGES
    return NITS if answer.findings or still_open else CLEAN
