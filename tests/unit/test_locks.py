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
"""What the reviewer gets of lock files."""

from __future__ import annotations

import os
import tracemalloc
from pathlib import Path

import pytest
from test_git import Repo, numbered

from reviewer import bundle, diff, locks
from reviewer.diff import Git

EXCLUDED = ["**/*.lock", "**/go.sum", "**/vendor/**", "**/package-lock.json"]


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    made = Repo(tmp_path / "origin")
    made.commit({"a.py": "1\n", "Cargo.lock": numbered(20)})
    return made


def git(repo: Repo) -> Git:
    return Git(repo.root / ".git")


def test_only_lock_files_that_the_review_leaves_out(repo: Repo) -> None:
    names = ["Cargo.lock", "sub/uv.lock", "sub/package-lock.json", "vendor/x/go.sum", "go.sum", "a.py", "x.min.js", "odd\nname.lock"]
    repo.commit(dict.fromkeys(names, "new\n"))
    found = locks.changed(git(repo), "HEAD~", "HEAD", EXCLUDED)
    assert sorted(found) == ["Cargo.lock", "go.sum", "odd\nname.lock", "sub/package-lock.json", "sub/uv.lock"]
    # What is reviewed is in the diff already.
    assert locks.changed(git(repo), "HEAD~", "HEAD", []) == []


def test_only_changed_lines_count(repo: Repo) -> None:
    repo.commit({"Cargo.lock": numbered(20).replace("line 10\n", "ten\n")})
    locked = locks.read(git(repo), "HEAD~", "HEAD", EXCLUDED)
    assert locked.problems == ()
    [change] = locked.files
    assert [line.partition(" ")[0] for line in change.lines] == ["@@", "R7", "R8", "R9", "L10", "R10", "R11", "R12", "R13"]
    assert locked.lines == [("Cargo.lock", "LEFT", 10), ("Cargo.lock", "RIGHT", 10)]


def test_new_and_deleted_files(repo: Repo) -> None:
    repo.git("rm", "--quiet", "Cargo.lock")
    repo.commit({"uv.lock": "x\n"})
    assert ("uv.lock", "RIGHT", 1) in locks.read(git(repo), "HEAD~", "HEAD", EXCLUDED).lines
    assert ("Cargo.lock", "LEFT", 1) in locks.read(git(repo), "HEAD~", "HEAD", EXCLUDED).lines


def test_patch_has_a_limit_for_all_files(repo: Repo, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(locks, "MOST", 1000)
    repo.commit({"Cargo.lock": numbered(4000), "uv.lock": "x\n"})
    locked = locks.read(git(repo), "HEAD~", "HEAD", EXCLUDED)
    assert locked.problems == ("Cargo.lock: cut, the rest is missing", "uv.lock: left out, there is too much")
    assert 0 < len(locked.lines) < 1000
    bundle.write_locks(tmp_path, locked)
    assert "uv.lock: left out" in (tmp_path / "locks/files.txt").read_text(encoding="utf-8")


def test_huge_line_is_never_in_memory(repo: Repo) -> None:
    repo.commit({"Cargo.lock": "x" * (locks.LARGEST_FILE - 10)})
    tracemalloc.start()
    locked = locks.read(git(repo), "HEAD~", "HEAD", EXCLUDED)
    _, most = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert locked.problems == ("Cargo.lock: cut, the rest is missing",)
    assert all(side == "LEFT" for _, side, _ in locked.lines)
    assert most < locks.LARGEST_FILE


def test_very_large_file_is_left_out(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(locks, "LARGEST_FILE", 100)
    repo.commit({"Cargo.lock": numbered(100)})
    # Also when only the old version is that large.
    for base, head in (("HEAD~", "HEAD"), ("HEAD", "HEAD~")):
        assert locks.read(git(repo), base, head, EXCLUDED) == locks.Locked((), ("Cargo.lock: left out, it is too large",))


def test_time_has_a_limit(repo: Repo, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo.commit({"Cargo.lock": "x\n"})
    monkeypatch.setattr(locks, "SECONDS", -1)
    assert locks.read(git(repo), "HEAD~", "HEAD", EXCLUDED).problems == ("Cargo.lock: left out, there is too much",)
    # The real git can be done before it is ended. This one never is.
    slow = tmp_path / "bin/git"
    slow.parent.mkdir()
    slow.write_text("#!/bin/sh\nexec sleep 10\n", encoding="utf-8")
    slow.chmod(0o755)
    monkeypatch.setenv("PATH", f"{slow.parent}:{os.environ['PATH']}")
    _, _, is_whole = diff.read_some(git(repo), "HEAD~", "HEAD", "Cargo.lock", 1000, 0)
    assert not is_whole
