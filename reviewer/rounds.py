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
from collections.abc import Sequence
from dataclasses import dataclass, replace

from reviewer import bundle, dependencies, diff, exclusions, ledger, locks, settings, verdict
from reviewer.diff import Git
from reviewer.identity import Identity
from reviewer.ledger import Ledger
from reviewer.notes import Note
from reviewer.start import Plan
from reviewer.task import Task

FULL = "full"
INCREMENTAL = "incremental"
UNCHANGED = bundle.UNCHANGED
YAML = ("**/*.yml", "**/*.yaml")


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


def version_before(task: Task, current: Ledger | None) -> Identity | None:
    """The version to compare with. One that was reviewed under other settings is none: what they left out
    would not show up as new.
    """
    return current.last(task.reviewed, task.basis) if current and current.basis == task.known.basis else None


@dataclass(frozen=True)
class Scope:
    """What this run compares. last is the tree of the last version, or None when there is none to compare
    with, and gained what the target branch got since then, if that has to be looked at.

    excluded is left out of the pull request, and usual is what the settings leave out. They differ when
    nothing but files that need no review has changed, and it needs one all the same.
    """

    last: str | None
    has_news: bool
    gained: tuple[str, str] | None
    excluded: tuple[str, ...]
    usual: tuple[str, ...]

    @property
    def is_unusual(self) -> bool:
        return self.excluded != self.usual


def compared(task: Task, git: Git, before: Identity | None, last: str | None, *, is_update: bool) -> Scope:
    """is_update: a bot updates dependencies. Its lock files count under any name."""
    known, reviewed = task.known, task.reviewed
    whole = (reviewed.merge_base, reviewed.head)
    marks = exclusions.Marks(task.work / "attributes.git", known.generated)
    gained = (before.merge_base, reviewed.merge_base) if last and before else None
    others = [(last, reviewed.head), gained] if last and gained else []
    usual = exclusions.of(git, whole, known.exclude, marks, others)
    for pattern in known.exclude:
        if pattern not in usual:
            print(f"::warning::The pattern {pattern} of exclude is also a folder here, so it does not count. A folder needs /** at its end.")
    excluded = () if exclusions.are_all_approvable(git, whole, known.approvable) else usual
    nothing = Scope(None, False, None, excluded, usual)
    if last is None or before is None or gained is None:
        return nothing
    is_new = bool(diff.files(git, last, reviewed.head))
    is_moved = gained[0] != gained[1]
    if (is_new or is_moved or task.plan.command) and exclusions.is_back(git, (before.merge_base, before.head), whole, excluded, known.exclude, marks):
        # Nobody has looked at that. What the target branch gained is still worth a look.
        last = None
    if task.basis is None:
        has_news = last is None or bool(diff.files(git, last, reviewed.head, () if is_update else excluded))
        # Another version in a lock file can break code that nobody touched.
        has_news = has_news or bool(last and locks.changed(git, last, reviewed.head, excluded))
        return replace(nothing, last=last, has_news=has_news)
    # An approval counts only for a look at the new state of the target branch too: that can break the
    # change. And it is given again only when nothing at all is new, not even an excluded file.
    if is_moved and diff.size(git, *gained, usual) > known.max_changed_lines:
        return nothing
    return replace(nothing, last=last, has_news=is_new, gained=gained if is_moved else None)


def changes_settings(git: Git, reviewed: Identity) -> bool:
    return any(diff.blob(git, reviewed.merge_base, name) != diff.blob(git, reviewed.head, name) for name in settings.FILES)


def is_exempt(task: Task, git: Git, current: Ledger | None, unmerged: Sequence[str]) -> bool:
    """Whether this change needs no review: the settings want none of these files, and nothing else speaks
    for one.
    """
    known, reviewed = task.known, task.reviewed
    whole = (reviewed.merge_base, reviewed.head)
    if task.plan.is_asked or known.problems or unmerged or not exclusions.are_all_approvable(git, whole, known.approvable):
        return False
    if current and (current.open or current.is_incomplete or current.is_blind or current.result == verdict.CHANGES):
        return False
    # What the target branch gained can break the change. Without approvals, that is never looked at.
    checked = current.checked if current and task.basis else None
    if checked and checked.merge_base != reviewed.merge_base:
        return False
    if changes_settings(git, reviewed):
        return False
    # Pins are in workflows and actions. Everything else in these files can be of any size.
    if diff.size(git, *whole, (), YAML) > known.max_changed_lines:
        return False
    return dependencies.are_sound(task.api, diff.read(git, *whole, (), YAML))


def is_gapless(task: Task, current: Ledger | None) -> bool:
    """Without approvals, a round only follows the last one, which may have skipped something."""
    if task.basis is not None:
        return True
    seen_all = current.checked if current and current.checked == current.reviewed else None
    return seen_all is not None and seen_all.merge_base == task.reviewed.merge_base


def early_end(task: Task, found: list[Note], scope: str) -> str:
    """The status when Claude has nothing to do, or nothing. Without news, a pause is no matter."""
    if scope == UNCHANGED:
        return scope
    return bundle.PAUSED if ledger.is_paused(found, task.known.pause_after) and not task.plan.is_asked else ""
