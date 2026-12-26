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
"""What a round looks at: everything, only what is new since the last round, or nothing."""

from __future__ import annotations

import subprocess

from reviewer import bundle, diff
from reviewer.diff import Git
from reviewer.identity import Identity
from reviewer.ledger import Ledger
from reviewer.start import Plan

FULL = "full"
INCREMENTAL = "incremental"
UNCHANGED = bundle.UNCHANGED


def last_version(git: Git, url: str, token: str, before: Identity | None, reviewed: Identity) -> str | None:
    """The tree of the version the last round has seen, moved to today's merge base.

    None when there is none to compare with: a first round, another base branch, a commit GitHub no
    longer has, or a rebase over changes in the same place. The review is then full.
    """
    if before is None or before.base != reviewed.base:
        return None
    try:
        git.fetch(url, token, before.head, before.merge_base)
    except subprocess.CalledProcessError:
        return None
    return diff.replay(git, (before.merge_base, before.head), reviewed.merge_base)


def scope(plan: Plan, current: Ledger | None, *, is_comparable: bool, has_news: bool) -> str:
    """An automatic run skips a version with nothing new. A command always gets a review."""
    if not is_comparable:
        return FULL
    if not plan.command and not has_news:
        return UNCHANGED
    if current and current.is_incomplete:
        # Findings are missing, so the same version is looked at again as a whole.
        return FULL
    if plan.options.scope:
        return plan.options.scope
    # Without news, there is still something to check when findings are open: the replies to them.
    return INCREMENTAL if has_news or (current and current.open) else FULL
