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

from reviewer.contract import REQUEST_CHANGES, Answer

BLOCKING = ("critical", "high", "medium")
CLEAN = "approve"
NITS = "approve with remarks"
CHANGES = "request changes"
REACTIONS = {CLEAN: "+1", NITS: "confused", CHANGES: "-1"}


def of(answer: Answer) -> str:
    """The stricter of the findings and Claude's own verdict, which alone cannot approve anything."""
    if answer.verdict == REQUEST_CHANGES or any(finding.severity in BLOCKING for finding in answer.findings):
        return CHANGES
    return NITS if answer.findings else CLEAN
