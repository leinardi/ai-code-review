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
"""What a round changes in lock files that are left out of the review.

They say which version of a dependency is really used. A new version can break code that nobody
touched, and the changed line of the lock file is then the one place in the round to report it on.
"""

from __future__ import annotations

import re
import time
from collections.abc import Collection
from dataclasses import dataclass

from reviewer import diff
from reviewer.diff import LEFT, RIGHT, Change, Git

LOCK = re.compile(r"(?:.*/)?(?:[^/]*\.lock|\.terraform\.lock\.hcl|package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|go\.sum)", re.DOTALL)
VENDORED = re.compile(r"(?:^|/)(?:node_modules|vendor)/")
# A line of a diff that was added or removed, as diff.py writes it. Context has a space there.
LINE = re.compile(r"([RL])(\d+) [+-]")
LARGEST_FILE = 5 * 1024 * 1024
# Of the patches of all lock files together.
MOST = 200_000
SECONDS = 60


@dataclass(frozen=True)
class Locked:
    """The changed lock files, and those that are not shown in full, each with the reason."""

    files: tuple[Change, ...] = ()
    problems: tuple[str, ...] = ()

    @property
    def lines(self) -> list[tuple[str, str, int]]:
        """Every line that was added or removed: path, side and number."""
        found = [(change.path, LINE.match(line)) for change in self.files for line in change.lines]
        return [(path, RIGHT if match[1] == "R" else LEFT, int(match[2])) for path, match in found if match]


def changed(git: Git, base: str, head: str, excluded: Collection[str]) -> list[str]:
    """The lock files of the difference that the review leaves out. The others are in the diff."""
    reviewed = {change.path for change in diff.files(git, base, head, tuple(excluded))}
    paths = [change.path for change in diff.files(git, base, head) if change.path not in reviewed]
    return [path for path in paths if LOCK.fullmatch(path) and not VENDORED.search(path)]


def read(git: Git, base: str, head: str, excluded: Collection[str]) -> Locked:
    """What changes in them. They have no part in the size limit of a review, so this has its own."""
    files, problems = [], []
    left, end = MOST, time.monotonic() + SECONDS
    for path in changed(git, base, head, excluded):
        if left <= 0 or time.monotonic() > end:
            problems.append(f"{path}: left out, there is too much")
            continue
        if max(_size(git, base, path), _size(git, head, path)) > LARGEST_FILE:
            problems.append(f"{path}: left out, it is too large")
            continue
        change, size, is_whole = diff.read_some(git, base, head, path, left, end - time.monotonic())
        left -= size
        if not is_whole:
            left = 0
            problems.append(f"{path}: cut, the rest is missing")
        if change.lines:
            files.append(change)
    return Locked(tuple(files), tuple(problems))


def _size(git: Git, commit: str, path: str) -> int:
    """The size of a file, 0 if there is none."""
    line = git.run("ls-tree", "--long", "-z", commit, "--", f":(top,literal){path}").split(b"\t")[0].split()
    return int(line[3]) if len(line) > 3 and line[3].isdigit() else 0
