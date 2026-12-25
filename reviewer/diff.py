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
import signal
import subprocess
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

HUNK = re.compile(rb"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$")
STATUS = {"A": "added", "C": "copied", "D": "deleted", "M": "modified", "R": "renamed", "T": "type changed"}
DIFF = ("diff", "--find-renames", "--no-ext-diff", "--no-textconv", "--no-color")
# Claude's Read tool cuts lines that are not much longer than this, so they are shown in pieces.
LONGEST_LINE = 1500
# A longer one counts towards the size of a change as if it were wrapped at this length.
USUAL_LINE = 100
# The modes of plain files, and not of links and submodules.
REGULAR = ("100644", "100755")
BINARY = "(binary)"
RIGHT = "RIGHT"
LEFT = "LEFT"


class Git:
    """Git on one bare repository. seconds is how long one command may take, and deadline, on the
    monotonic clock, when all of them have to be done.
    """

    def __init__(self, directory: Path, seconds: float | None = None, deadline: float | None = None) -> None:
        self._directory = directory
        self._seconds = seconds
        self._deadline = deadline
        self._base = ["git", "--git-dir", str(directory)]
        self._env = {
            "PATH": os.environ["PATH"],
            "HOME": str(directory),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }

    def run(self, *args: str, env: dict[str, str] | None = None, largest: int | None = None) -> bytes:
        """The output of one command. largest is the size in bytes that no file it writes can exceed."""
        limit = [] if largest is None else ["prlimit", f"--fsize={largest}", "--"]
        command = [*limit, *self._base, *args]
        # In a group of its own, so that a timeout also ends what git started, such as a download.
        with subprocess.Popen(command, env=self._env | (env or {}), stdout=subprocess.PIPE, start_new_session=True) as process:
            try:
                output, _ = process.communicate(timeout=self._left())
            except BaseException:
                os.killpg(process.pid, signal.SIGKILL)
                raise
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, command, output)
        return output

    def _left(self) -> float | None:
        limits = [] if self._seconds is None else [self._seconds]
        if self._deadline is not None:
            limits.append(max(0.0, self._deadline - time.monotonic()))
        return min(limits, default=None)

    @contextmanager
    def open(self, *args: str, seconds: float | None = None) -> Iterator[subprocess.Popen[bytes]]:
        """A command to talk to. After seconds it is ended, and its output with it."""
        process = subprocess.Popen([*self._base, *args], env=self._env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        timer = None if seconds is None else threading.Timer(max(0.0, seconds), process.kill)
        if timer:
            timer.start()
        try:
            with process:
                yield process
        finally:
            if timer:
                timer.cancel()

    def create(self) -> None:
        self.run("init", "--quiet", "--bare")

    def fetch(self, url: str, token: str, *commits: str, largest: int | None = None) -> None:
        """Fetches single commits. The token goes through the environment, never a command line.

        With largest, everything comes in one pack that is no larger than that. Git would unpack a small
        fetch into many files, whose sum has no limit.
        """
        header = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        auth = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {header}"}
        whole = [] if largest is None else ["-c", "fetch.unpackLimit=1"]
        # Maintenance would go on in the background and change the files under our hands.
        options = ("--quiet", "--depth=1", "--no-tags", "--no-recurse-submodules", "--no-auto-maintenance")
        self.run(*whole, "fetch", *options, url, *commits, env=auth, largest=largest)
        if largest is not None and not self.is_one_pack():
            raise ValueError("git did not keep what it fetched in one pack")

    def is_one_pack(self) -> bool:
        """Whether all objects are in a single pack."""
        objects = self._directory / "objects"
        return {item.name for item in objects.iterdir()} <= {"info", "pack"} and len(list(objects.glob("pack/*.pack"))) == 1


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


def blob(git: Git, tree: str, path: str) -> tuple[str, str]:
    """The mode and the ID of one file, or nothing twice."""
    found = _text(git.run("ls-tree", "-z", tree, "--", path)).partition("\t")[0]
    mode, _, name = found.split(" ") if found else ("", "", "")
    return mode, name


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


class Name(str):
    """The name of one file, next to patterns: no character in it has another meaning."""

    __slots__ = ()


def _included(excluded: Sequence[str], only: Sequence[str] = ()) -> list[str]:
    """The pathspec of everything, or of what only names, but the excluded patterns."""
    if not excluded and not only:
        return []
    left_out = [f":(top,exclude,{'literal' if isinstance(pattern, Name) else 'glob'}){pattern}" for pattern in excluded]
    return ["--", *([f":(top,glob){pattern}" for pattern in only] or ["."]), *left_out]


def files(git: Git, base: str, head: str, excluded: Sequence[str] = (), only: Sequence[str] = ()) -> list[Change]:
    """The changed files, without their lines. only has the patterns of those that are wanted, if not all."""
    fields = git.run(*DIFF, "--raw", "-z", base, head, *_included(excluded, only)).split(b"\0")
    found = []
    position = 0
    while position < len(fields) - 1:
        status = _text(fields[position].split(b" ")[-1])[:1]
        names = 2 if status in "RC" else 1
        paths = [_text(name) for name in fields[position + 1 : position + 1 + names]]
        found.append(Change(paths[-1], STATUS.get(status, status), paths[0] if names > 1 else ""))
        position += 1 + names
    return found


def size(git: Git, base: str, head: str, excluded: Sequence[str], only: Sequence[str] = ()) -> int:
    """Added plus removed lines. A binary file counts as none, and a very long line as several."""
    total = 0
    for line in git.run(*DIFF, "--numstat", base, head, *_included(excluded, only)).split(b"\n"):
        added, _, rest = line.partition(b"\t")
        removed = rest.partition(b"\t")[0]
        total += int(added) + int(removed) if added.isdigit() and removed.isdigit() else 0
    return total + _long_lines(git, base, head, excluded, only) if total else 0


def _long_lines(git: Git, base: str, head: str, excluded: Sequence[str], only: Sequence[str]) -> int:
    """What the very long lines of the difference count on top. Only one line at a time is in memory."""
    more = 0
    in_hunk = False
    with git.open(*DIFF, "--unified=0", base, head, *_included(excluded, only)) as process:
        for raw in process.stdout or ():
            if raw.startswith(b"diff --git "):
                in_hunk = False
            elif HUNK.match(raw.rstrip(b"\n")):
                in_hunk = True
            elif in_hunk and len(raw) > LONGEST_LINE and (length := len(_text(raw[1:]).rstrip("\r\n"))) > LONGEST_LINE:
                more += -(-length // USUAL_LINE) - 1
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, "git diff")
    return more


def read(git: Git, base: str, head: str, excluded: Sequence[str], only: Sequence[str] = ()) -> list[Change]:
    """The changed files with their lines, each with its number in the old or new file.

    Three lines of context, as on GitHub: a comment on any other line is refused there.
    """
    changes = files(git, base, head, excluded, only)
    patch = git.run(*DIFF, "--unified=3", base, head, *_included(excluded, only))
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


def read_some(git: Git, base: str, head: str, path: str, most: int, seconds: float) -> tuple[Change, int, bool]:  # noqa: PLR0913, PLR0917
    """One file of the difference, up to most bytes of patch: the file, how many there were, and whether
    that is all. Nothing beyond the limit is ever in memory.
    """
    change = Change(path, STATUS["M"])
    with git.open(*DIFF, "--unified=3", base, head, "--", f":(top,literal){path}", seconds=seconds) as process:
        raw = process.stdout.read(most + 1) if process.stdout else b""
        is_cut = len(raw) > most
        if is_cut:
            process.kill()
    is_whole = not is_cut and process.returncode == 0
    if not is_whole:
        # The last line can be half of one.
        raw = raw[:most].rpartition(b"\n")[0]
    for section in re.split(rb"^diff --git .*\n", raw, flags=re.MULTILINE)[1:]:
        _number(change, section)
    return change, len(raw), is_whole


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
                change.lines.append(BINARY)
            elif raw.startswith((b"old mode ", b"new mode ", b"new file mode 100755")):
                change.lines.append(f"({_text(raw)})")
            continue
        text = _text(raw[1:]).rstrip("\r")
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
