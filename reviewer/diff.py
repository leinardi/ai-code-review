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
"""What a pull request changes, read from git objects.

Nothing is checked out. The objects go into a bare repository outside the workspace, and git runs
without any configuration, so no attribute, hook or filter of the pull request can take effect.
"""

from __future__ import annotations

import base64
import os
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

HUNK = re.compile(rb"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$")
STATUS = {"A": "added", "C": "copied", "D": "deleted", "M": "modified", "R": "renamed", "T": "type changed"}
DIFF = ("diff", "--find-renames", "--no-ext-diff", "--no-textconv", "--no-color")
# Claude's Read tool cuts longer lines anyway.
LONGEST_LINE = 1500
RIGHT = "RIGHT"
LEFT = "LEFT"


class Git:
    """Git on one bare repository. seconds is how long one command may take."""

    def __init__(self, directory: Path, seconds: float | None = None) -> None:
        self._seconds = seconds
        self._base = ["git", "--git-dir", str(directory)]
        self._env = {
            "PATH": os.environ["PATH"],
            "HOME": str(directory),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }

    def run(self, *args: str, env: dict[str, str] | None = None) -> bytes:
        return subprocess.run([*self._base, *args], env=self._env | (env or {}), check=True, stdout=subprocess.PIPE, timeout=self._seconds).stdout

    def open(self, *args: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen([*self._base, *args], env=self._env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def create(self) -> None:
        self.run("init", "--quiet", "--bare")

    def fetch(self, url: str, token: str, *commits: str) -> None:
        """Fetches single commits. The token goes through the environment, never a command line."""
        header = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        auth = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {header}"}
        self.run("fetch", "--quiet", "--depth=1", "--no-tags", "--no-recurse-submodules", url, *commits, env=auth)


def replay(git: Git, change: tuple[str, str], base: str) -> str | None:
    """The tree of an earlier version of the pull request, had it started at another base.

    change is its merge base and its head. Compared with this tree, a new head shows only what its
    author changed, not what came in with a rebase. None when the two do not fit together.
    """
    start, head = change
    try:
        return _text(git.run("merge-tree", "--write-tree", f"--merge-base={start}", base, head)).split("\n")[0]
    except subprocess.CalledProcessError:
        return None


@dataclass
class Change:
    """One changed file. right and left map a line that can hold a comment to its hunk."""

    path: str
    status: str
    old_path: str = ""
    lines: list[str] = field(default_factory=list)
    right: dict[int, int] = field(default_factory=dict)
    left: dict[int, int] = field(default_factory=dict)

    def hunk(self, side: str, line: int) -> int | None:
        return (self.left if side == LEFT else self.right).get(line)

    @property
    def title(self) -> str:
        renamed = f" from {self.old_path}" if self.old_path else ""
        return f"{self.path} ({self.status}{renamed})"


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


def _included(excluded: Sequence[str]) -> list[str]:
    """The pathspec of everything but the excluded patterns."""
    return ["--", ".", *(f":(top,exclude,glob){pattern}" for pattern in excluded)] if excluded else []


def files(git: Git, base: str, head: str, excluded: Sequence[str] = ()) -> list[Change]:
    """The changed files, without their lines."""
    fields = git.run(*DIFF, "--raw", "-z", base, head, *_included(excluded)).split(b"\0")
    found = []
    position = 0
    while position < len(fields) - 1:
        status = _text(fields[position].split(b" ")[-1])[:1]
        names = 2 if status in "RC" else 1
        paths = [_text(name) for name in fields[position + 1 : position + 1 + names]]
        found.append(Change(paths[-1], STATUS.get(status, status), paths[0] if names > 1 else ""))
        position += 1 + names
    return found


def size(git: Git, base: str, head: str, excluded: Sequence[str]) -> int:
    """Added plus removed lines. A binary file counts as none."""
    total = 0
    for line in git.run(*DIFF, "--numstat", base, head, *_included(excluded)).split(b"\n"):
        added, _, rest = line.partition(b"\t")
        removed = rest.partition(b"\t")[0]
        total += int(added) + int(removed) if added.isdigit() and removed.isdigit() else 0
    return total


def read(git: Git, base: str, head: str, excluded: Sequence[str]) -> list[Change]:
    """The changed files with their lines, each with its number in the old or new file.

    Three lines of context, as on GitHub: a comment on any other line is refused there.
    """
    changes = files(git, base, head, excluded)
    patch = git.run(*DIFF, "--unified=3", base, head, *_included(excluded))
    # Git writes the patch in the order of the raw list. A line of a file always has a prefix, so
    # only a real header starts with "diff --git". A changed type is a removal and an addition.
    sections = re.split(rb"^diff --git .*\n", patch, flags=re.MULTILINE)[1:]
    position = 0
    for change in changes:
        count = 2 if change.status == STATUS["T"] else 1
        for section in sections[position : position + count]:
            _number(change, section)
        position += count
    if position != len(sections):
        raise ValueError("the patch and the list of changed files do not match")
    return changes


def _number(change: Change, section: bytes) -> None:
    old = new = 0
    hunk = len(change.right) + len(change.left)
    in_hunk = False
    for raw in section.split(b"\n"):
        if match := HUNK.match(raw):
            old, new, hunk, in_hunk = int(match[1]), int(match[2]), hunk + 1, True
            change.lines.append(f"@@ {_text(match[3]).strip()}".rstrip())
            continue
        if not in_hunk:
            if raw.startswith(b"Binary files"):
                change.lines.append("(binary)")
            continue
        text = _text(raw[1:]).rstrip("\r")[:LONGEST_LINE]
        if raw.startswith(b"+"):
            change.right[new] = hunk
            change.lines.append(f"R{new} +{text}")
            new += 1
        elif raw.startswith(b"-"):
            change.left[old] = hunk
            change.lines.append(f"L{old} -{text}")
            old += 1
        elif raw.startswith(b" "):
            change.right[new] = hunk
            change.lines.append(f"R{new}  {text}")
            old, new = old + 1, new + 1
