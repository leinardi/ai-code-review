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
"""Which changed files a review leaves out, besides those the patterns of the settings name.

The default branch says which files are generated, never the pull request. What was left out once and is
not any more was never looked at, so it needs a full review.
"""

from __future__ import annotations

import subprocess
from collections.abc import Collection, Iterable, Sequence
from pathlib import Path

from reviewer import bundle, diff, settings
from reviewer.diff import Git, Name

# They go to git as arguments, which have a limit too. What is beyond is reviewed.
MOST = 1000
LONGEST = 200_000
# A commit or tree and another one.
Range = tuple[str, str]


class Marks:
    """Knows which files the lines of .gitattributes call generated."""

    def __init__(self, folder: Path, lines: Sequence[str]) -> None:
        self._git: Git | None = None
        if lines:
            # In a repository of its own. In the one with the objects, they would change what git shows.
            self._git = Git(folder)
            self._git.create()
            (folder / "info").mkdir(exist_ok=True)
            (folder / "info/attributes").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def among(self, names: Iterable[str]) -> list[str]:
        """The generated ones, in order."""
        asked = sorted(names)
        if self._git is None or not asked:
            return []
        command = ("check-attr", "--stdin", "-z", settings.GENERATED)
        with self._git.open(*command) as process:
            output, _ = process.communicate("\0".join([*asked, ""]).encode())
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, command)
        # Each answer is the name, the attribute and its value.
        values = output.decode().split("\0")[2::3]
        return [name for name, value in zip(asked, values, strict=True) if value in ("set", "true")]


def _names(git: Git, change: Range) -> set[str]:
    """Of a renamed file both."""
    return {name for item in diff.files(git, *change) for name in (item.path, item.old_path) if name}


def _safe(patterns: Sequence[str], names: Collection[str]) -> list[str]:
    """Those that match no more than they say. Git takes each one for a folder too, and leaves out whatever is
    in it. A pull request can turn a file into such a folder, or give one the very name of a pattern.
    """
    return [pattern for pattern in patterns if not any(name.startswith(f"{pattern}/") for name in names)]


def _fitting(names: list[str]) -> list[str]:
    length = 0
    for number, name in enumerate(names):
        length += len(name.encode())
        if number == MOST or length > LONGEST:
            return names[:number]
    return names


def of(git: Git, whole: Range, patterns: Sequence[str], marks: Marks, others: Sequence[Range] = ()) -> tuple[str, ...]:
    """What to leave out of this change. others are the parts of it that are looked at too: a file can be in
    one of them and not in the whole, when it is as before again.
    """
    names = _names(git, whole)
    more = set().union(*(_names(git, part) for part in others)) - names
    found = marks.among(names)
    kept = _fitting(found)
    if len(kept) == len(found):
        # Only in the room that is left, so that the whole change alone decides what of it is left out.
        kept = _fitting([*found, *marks.among(more)])
    return tuple(_safe([*patterns, *map(Name, kept)], names | more))


def is_back(git: Git, before: Range, whole: Range, excluded: Sequence[str], patterns: Sequence[str], marks: Marks) -> bool:  # noqa: PLR0913, PLR0917
    """Whether something is reviewed now that the last round has left out. A part of the change that is only
    about what is new would not show it.
    """
    left_out = set(bundle.excluded_files(git, *before, of(git, before, patterns, marks)))
    return bool(left_out) and any(item.path in left_out for item in diff.files(git, *whole, excluded))


def are_all_approvable(git: Git, whole: Range, patterns: Sequence[str]) -> bool:
    """Whether every changed file, under its old name too, is one that needs no review."""
    names = _names(git, whole)
    kept = _safe(patterns, names)
    return bool(kept and names) and not diff.files(git, *whole, kept)
