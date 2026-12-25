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
"""Writes a commit's files as inert data.

Claude Code loads skills, commands, agents and settings from folders it is given. The flags stop
that, and here nothing in the folder even has such a name: every file is a plain one, without an
execute bit, and whatever Claude Code could take for configuration gets a harmless name.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from reviewer.diff import Git

SUFFIX = ".inert"
# Compared without case. Everything Claude Code, or git, reads by name.
NAMES = frozenset(
    {
        ".agents",
        ".claude",
        ".claude-plugin",
        ".claude.json",
        ".git",
        ".gitattributes",
        ".gitconfig",
        ".gitignore",
        ".gitmodules",
        ".ignore",
        ".mcp.json",
        ".rgignore",
        ".ripgreprc",
        "agents.md",
        "claude.local.md",
        "claude.md",
    }
)
REGULAR = ("100644", "100755")
LARGEST_FILE = 1024 * 1024
LARGEST_TREE = 300 * 1024 * 1024
LONGEST_NAME = 240
BLOCK = 4096
LINK = "symbolic link"
SUBMODULE = "submodule"


@dataclass
class Staged:
    """What was written, and what was left out with the reason."""

    count: int = 0
    size: int = 0
    omitted: dict[str, str] = field(default_factory=dict)


def inert(path: str) -> str:
    """The name a repository path gets. Reversible, and two paths never get the same one."""
    parts = path.split("/")
    return "/".join(part + SUFFIX if part.lower() in NAMES or part.endswith(SUFFIX) else part for part in parts)


def original(path: str) -> str:
    """The repository path behind a staged name."""
    return "/".join(part.removesuffix(SUFFIX) for part in path.split("/"))


def _problem(mode: str, size: str, raw: bytes, staged: Staged) -> str | None:
    if mode not in REGULAR:
        return LINK if mode == "120000" else SUBMODULE
    if int(size) > LARGEST_FILE:
        return "too large"
    if staged.size + int(size) > LARGEST_TREE:
        return "the repository is too large"
    parts = raw.split(b"/")
    if any(part in (b"", b".", b"..") or len(part) > LONGEST_NAME for part in parts):
        return "unusual name"
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return "unusual name"
    return None


def stage(git: Git, commit: str, target: Path, *, seconds: float | None = None, space: int | None = None) -> Staged:
    """Writes every regular file of the commit under target.

    seconds is how long that may take, and space how many bytes of the disk it may use. Beyond one of
    them there is no half copy but an error.
    """
    end = None if seconds is None else time.monotonic() + seconds
    staged, used = Staged(), 0
    target.mkdir(parents=True)
    listing = git.run("ls-tree", "-r", "-z", "--long", commit).split(b"\0")
    with git.open("cat-file", "--batch", seconds=seconds) as reader:
        for entry in listing[:-1]:
            info, _, raw = entry.partition(b"\t")
            mode, _, oid, size = info.decode().split()
            if problem := _problem(mode, size, raw, staged):
                staged.omitted[raw.decode("utf-8", errors="replace")] = problem
                continue
            used += -(-int(size) // BLOCK) * BLOCK
            if space is not None and used > space:
                raise ValueError("no space is left for the files")
            if end is not None and time.monotonic() > end:
                raise TimeoutError("no time is left for the files")
            _write(target / inert(raw.decode("utf-8")), _blob(reader, oid))
            staged.count += 1
            staged.size += int(size)
    return staged


def _blob(reader: subprocess.Popen[bytes], oid: str) -> bytes:
    if reader.stdin is None or reader.stdout is None:
        raise ValueError("git was started without pipes")
    reader.stdin.write(f"{oid}\n".encode())
    reader.stdin.flush()
    header = reader.stdout.readline().split()
    content = reader.stdout.read(int(header[2])) if header else b""
    if not header or len(content) != int(header[2]):
        raise ValueError("git ended too early")
    reader.stdout.read(1)
    return content


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # "x": a path that exists already, as a file or a link, is an error and not followed.
    with path.open("xb") as file:
        file.write(content)
    path.chmod(0o644)
