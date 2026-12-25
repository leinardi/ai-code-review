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
"""What a pull request changes and how it is staged, on real git repositories."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from reviewer import bundle, diff, staging
from reviewer.bundle import Meta
from reviewer.diff import LEFT, RIGHT, Change, Git
from reviewer.identity import Identity
from reviewer.settings import DEFAULT_GUIDANCE, Scoped


class Repo:
    """A repository to commit to, and the bare view of it that the reviewer uses."""

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir()
        self.git("init", "--quiet")
        self.bare = Git(root / ".git")

    def git(self, *args: str, stdin: bytes = b"") -> str:
        who = {f"GIT_{role}_{key}": "t@example.com" for role in ("AUTHOR", "COMMITTER") for key in ("NAME", "EMAIL")}
        env = {"PATH": os.environ["PATH"], "HOME": str(self.root), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", **who}
        done = subprocess.run(["git", *args], cwd=self.root, env=env, check=True, input=stdin, stdout=subprocess.PIPE)
        return done.stdout.decode().strip()

    def commit(self, files: dict[str, str | bytes | None]) -> str:
        for name, content in files.items():
            path = self.root / name
            if content is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return self.save()

    def save(self) -> str:
        self.git("add", "--all", "--force")
        self.git("commit", "--quiet", "--allow-empty", "--message=x")
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path / "repo")


def numbered(count: int, **changes: str) -> str:
    return "".join(changes.get(f"l{number}", f"line {number}") + "\n" for number in range(1, count + 1))


def test_line_numbers(repo: Repo) -> None:
    base = repo.commit({"a.txt": numbered(40)})
    head = repo.commit({"a.txt": numbered(40, l5="new 5\nnew 5b", l30="new 30")})
    [change] = diff.read(repo.bare, base, head, [])
    assert "L5 -line 5" in change.lines
    assert "R5 +new 5" in change.lines
    assert "R6 +new 5b" in change.lines
    assert "R7  line 6" in change.lines
    assert "R31 +new 30" in change.lines
    # Three lines of context, and two hunks.
    assert sorted(change.right) == [*range(2, 10), *range(28, 35)]
    assert sorted(change.left) == [5, 30]
    assert change.hunk(RIGHT, 5) == change.hunk(LEFT, 5) != change.hunk(RIGHT, 31)
    assert change.hunk(RIGHT, 20) is None


def test_very_long_lines(repo: Repo) -> None:
    long = "a" * 1500
    base = repo.commit({"a.txt": f"{long}old\n{'c' * 1600}\n"})
    head = repo.commit({"a.txt": f"{long}new\n{'c' * 1600}\n{'b' * 1500}\r\n"})
    [change] = diff.read(repo.bare, base, head, [])
    # Whatever compares lines, such as the check of pinned actions, gets them whole.
    assert f"R1 +{long}new" in change.lines
    pieces = [piece for line in change.lines for piece in bundle._pieces(line)]
    assert [piece for piece in pieces if piece.endswith(("old", "new"))] == ["L1 (2 of 2) -old", "R1 (2 of 2) +new"]
    assert f"R2  {'c' * 1500} [unchanged, 100 more characters]" in pieces
    assert f"R3 +{'b' * 1500}" in pieces
    # One line of 1,503 characters counts as 16, both on the old and on the new side.
    assert diff.size(repo.bare, base, head, []) == 16 + 16 + 1
    assert diff.size(repo.bare, base, head, ["a.txt"]) == 0


def test_execute_bit_is_shown(repo: Repo) -> None:
    base = repo.commit({"run.sh": "a\n"})
    (repo.root / "run.sh").chmod(0o755)
    (repo.root / "new.sh").write_text("b\n", encoding="utf-8")
    (repo.root / "new.sh").chmod(0o755)
    changes = {change.path: change.lines for change in diff.read(repo.bare, base, repo.save(), [])}
    assert changes["run.sh"] == ["(old mode 100644)", "(new mode 100755)"]
    assert changes["new.sh"][0] == "(new file mode 100755)"


def test_every_kind_of_change(repo: Repo) -> None:
    base = repo.commit({"gone.txt": "gone\n", "old name.txt": numbered(20), "kind": "text\n", "binary": b"\0a", "z.txt": "a"})
    repo.commit({"gone.txt": None, "old name.txt": None, 'new "name".txt': numbered(20, l3="x"), "added.txt": "a\n"})
    (repo.root / "kind").unlink()
    (repo.root / "kind").symlink_to("z.txt")
    head = repo.commit({"binary": b"\0b", "z.txt": "b\n--- a/fake\n+++ b/fake\n@@ -1 +1 @@\ndiff --git a/q b/q\n"})
    changes = {change.path: change for change in diff.read(repo.bare, base, head, [])}
    assert {path: change.status for path, change in changes.items()} == {
        "gone.txt": "deleted",
        'new "name".txt': "renamed",
        "kind": "type changed",
        "binary": "modified",
        "added.txt": "added",
        "z.txt": "modified",
    }
    assert changes['new "name".txt'].title == 'new "name".txt (renamed from old name.txt)'
    assert changes["binary"].lines == ["(binary)"]
    assert (changes["gone.txt"].left, changes["gone.txt"].right) == ({1: 1}, {})
    assert "R1 +z.txt" in changes["kind"].lines
    # Content that looks like a patch is still content.
    assert sorted(changes["z.txt"].right) == [1, 2, 3, 4, 5]
    assert "R5 +diff --git a/q b/q" in changes["z.txt"].lines


def test_excluded_files(repo: Repo) -> None:
    base = repo.commit({"a.py": "1\n"})
    head = repo.commit({"a.py": "2\n", "go.sum": "x\n", "deep/go.sum": "x\n", "vendor/b/c.go": "x\n", "src/vendor/d.go": "x\n"})
    reviewed = Identity(head, "main", base)
    meta, changes = bundle.measure(repo.bare, reviewed, ["**/go.sum", "**/vendor/**"], 2)
    assert (meta.status, meta.size, [change.path for change in changes]) == (bundle.REVIEW, 2, ["a.py"])
    assert sorted(meta.excluded) == ["deep/go.sum", "go.sum", "src/vendor/d.go", "vendor/b/c.go"]
    assert bundle.measure(repo.bare, reviewed, [], 2)[0].status == bundle.TOO_LARGE
    assert bundle.measure(repo.bare, reviewed, ["**"], 2)[0].status == bundle.NOTHING


def test_the_pull_request_cannot_configure_git(repo: Repo) -> None:
    base = repo.commit({"a.txt": "1\n"})
    attributes = "* -diff filter=evil diff=evil\n"
    head = repo.commit({"a.txt": "2\n", ".gitattributes": attributes, ".gitconfig": "[diff]\n external = false\n"})
    changes = {change.path: change for change in diff.read(repo.bare, base, head, [])}
    assert "R1 +2" in changes["a.txt"].lines
    assert diff.size(repo.bare, base, head, ["**/.git*"]) == 2


def test_staged_files_are_inert(repo: Repo, tmp_path: Path) -> None:
    repo.commit(
        {
            "src/run.sh": "#!/bin/sh\n",
            "CLAUDE.md": "a",
            "sub/Agents.MD": "b",
            ".claude/skills/x/SKILL.md": "c",
            ".mcp.json": "{}",
            "sub/CLAUDE.md.inert": "d",
            "big": b"x" * (staging.LARGEST_FILE + 1),
        }
    )
    (repo.root / "src/run.sh").chmod(0o755)
    (repo.root / "environ").symlink_to("/proc/self/environ")
    (repo.root / "folder").symlink_to("/etc")
    head = repo.save()
    repo.git("update-index", "--add", "--cacheinfo", f"160000,{head},module")
    repo.git("commit", "--quiet", "--message=x")
    target = tmp_path / "head"
    staged = staging.stage(repo.bare, repo.git("rev-parse", "HEAD"), target)
    written = {str(path.relative_to(target)) for path in target.rglob("*") if not path.is_dir()}
    assert written == {
        "src/run.sh",
        "CLAUDE.md.inert",
        "sub/Agents.MD.inert",
        ".claude.inert/skills/x/SKILL.md",
        ".mcp.json.inert",
        "sub/CLAUDE.md.inert.inert",
    }
    assert staged.omitted == {"big": "too large", "environ": "symbolic link", "folder": "symbolic link", "module": "submodule"}
    assert staged.count == len(written)
    assert not any(path.is_symlink() for path in target.rglob("*"))
    assert (target / "src/run.sh").stat().st_mode & 0o777 == 0o644


@pytest.mark.parametrize("path", ["a/b.py", "CLAUDE.md", "x/.claude/a", "a.inert", "CLAUDE.md.inert", ".git/config"])
def test_staged_name_leads_back(path: str) -> None:
    assert staging.original(staging.inert(path)) == path


def test_no_file_is_written_outside(repo: Repo, tmp_path: Path) -> None:
    blob = repo.git("hash-object", "-w", "--stdin", stdin=b"bad")
    # Git itself refuses to write such a tree, so it is made by hand.
    raw = b"100644 ../escape\0" + bytes.fromhex(blob)
    tree = repo.git("hash-object", "-t", "tree", "-w", "--stdin", "--literally", stdin=raw)
    staged = staging.stage(repo.bare, tree, tmp_path / "deep/head")
    assert staged.omitted == {"../escape": "unusual name"}
    assert not (tmp_path / "deep/escape").exists()


def test_fetches_single_commits(repo: Repo, tmp_path: Path) -> None:
    first = repo.commit({"a.txt": "1\n"})
    second = repo.commit({"a.txt": "2\n"})
    third = repo.commit({"a.txt": "3\n"})
    repo.git("config", "uploadpack.allowAnySHA1InWant", "true")
    bare = Git(tmp_path / "objects.git")
    bare.create()
    bare.fetch(f"file://{repo.root}", "token", third, first)
    [change] = diff.read(bare, first, third, [])
    assert change.lines[1:] == ["L1 -1", "R1 +3"]
    with pytest.raises(subprocess.CalledProcessError):
        bare.run("cat-file", "-e", second)
    assert "token" not in (tmp_path / "objects.git/config").read_text(encoding="utf-8")


def test_data_folder(tmp_path: Path) -> None:
    changes = [Change("a.py", "modified", lines=["x" * 999] * 100), Change("b.py", "added", lines=["R1 +b"])]
    staged = staging.Staged(1, 1, {"link": "symbolic link"})
    bundle.write(tmp_path, staged, changes, Meta(bundle.REVIEW, 1, 1, 2, ("go.sum",)), {"title": "T"})
    parts = [path.read_text(encoding="utf-8") for path in sorted((tmp_path / "diff").iterdir())]
    assert len(parts) == 3
    assert all(len(part) <= bundle.CHUNK + 100 for part in parts)
    assert parts[1].startswith("=== a.py (modified), continued\n")
    assert "=== b.py (added)\nR1 +b" in parts[2]
    listed = (tmp_path / "files.txt").read_text(encoding="utf-8")
    assert "a.py (modified)" in listed
    assert "go.sum" in listed
    assert "link: symbolic link" in listed


def test_guidance_stays_in_the_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (tmp_path / "secret").write_text("secret", encoding="utf-8")
    (workspace / "rules.md").write_text("rules", encoding="utf-8")
    (workspace / "link.md").symlink_to(tmp_path / "secret")
    (workspace / "folder").mkdir()
    assert bundle.guidance(workspace, [Scoped("rules.md")]) == ('<rules file="rules.md">\nrules\n</rules>', ())
    assert bundle.guidance(workspace, []) == ("", ())
    for name in ("missing.md", "../secret", "link.md", str(tmp_path / "secret"), "folder", "x" * 5000):
        text, [problem] = bundle.guidance(workspace, [Scoped(name)])
        assert not text
        assert problem.endswith(": there is no such file on the default branch")


def test_several_guidance_files(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("first\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("second\n", encoding="utf-8")
    (tmp_path / "CLAUDE.md").symlink_to("AGENTS.md")
    text, problems = bundle.guidance(tmp_path, [Scoped("AGENTS.md"), Scoped("CLAUDE.md"), Scoped("a.md"), Scoped("./a.md")])
    assert text == '<rules file="AGENTS.md">\nsecond\n</rules>\n\n<rules file="a.md">\nfirst\n</rules>'
    assert problems == ()


def test_same_guidance_file_for_several_paths(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("x", encoding="utf-8")
    (tmp_path / "CLAUDE.md").symlink_to("AGENTS.md")
    twice = [Scoped("AGENTS.md", ("ui/**", "a")), Scoped("CLAUDE.md", ("server/**", "a"))]
    assert bundle.guidance(tmp_path, twice)[0] == '<rules file="AGENTS.md" for="ui/**, a, server/**">\nx\n</rules>'
    # Once without paths, it is for everything.
    for items in ([*twice, Scoped("AGENTS.md")], [Scoped("AGENTS.md"), *twice]):
        assert bundle.guidance(tmp_path, items)[0] == '<rules file="AGENTS.md">\nx\n</rules>'


def test_missing_guidance_is_fine_only_at_the_default_path(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("rules", encoding="utf-8")
    assert bundle.guidance(tmp_path, [Scoped(DEFAULT_GUIDANCE)]) == ("", ())
    text, problems = bundle.guidance(tmp_path, [Scoped(f"./{DEFAULT_GUIDANCE}"), Scoped("a.md"), Scoped("AGENT.md")])
    assert "rules" in text
    assert problems == ("AGENT.md: there is no such file on the default branch",)


def test_long_guidance_is_cut_and_said(tmp_path: Path) -> None:
    line = "x" * 99
    (tmp_path / "a.md").write_text(f"{line}\n" * 400, encoding="utf-8")
    (tmp_path / "b.md").write_text(f"{line}\n" * 400, encoding="utf-8")
    (tmp_path / "c.md").write_text("y" * 5000, encoding="utf-8")
    text, (cut, left_out) = bundle.guidance(tmp_path, [Scoped("a.md"), Scoped("b.md"), Scoped("c.md")])
    # Only whole lines, and nothing of a file after a cut.
    assert text.count(line) == 640
    assert set(text.splitlines()) == {line, '<rules file="a.md">', '<rules file="b.md">', "</rules>", ""}
    assert cut.startswith("b.md: only the first 23999 of 39999 bytes are used")
    assert left_out.startswith("c.md: left out, because")
    (tmp_path / "a.md").write_text("z" * (bundle.LONGEST_GUIDANCE + 1), encoding="utf-8")
    text, (cut, left_out) = bundle.guidance(tmp_path, [Scoped("a.md"), Scoped("c.md")])
    assert text.count("z") == bundle.LONGEST_GUIDANCE
    assert cut.startswith("a.md: only the first 64000 of 64001")
    assert left_out.startswith("c.md: left out")


def test_guidance_is_measured_in_bytes(tmp_path: Path) -> None:
    # As many characters as are allowed bytes would not fit into a variable of the runner.
    (tmp_path / "a.md").write_text("x" + "ж" * bundle.LONGEST_GUIDANCE, encoding="utf-8")
    text, (cut,) = bundle.guidance(tmp_path, [Scoped("a.md")])
    # Not half a character at the end.
    assert text.count("ж") == bundle.LONGEST_GUIDANCE // 2 - 1
    assert "\N{REPLACEMENT CHARACTER}" not in text
    assert cut.startswith("a.md: only the first 63999 of 128001 bytes are used")


def test_problems_with_guidance_are_bounded(tmp_path: Path) -> None:
    _, problems = bundle.guidance(tmp_path, [Scoped(f"{number}{'x' * 5000}") for number in range(300)])
    assert len(problems) == bundle.MOST_PROBLEMS + 1
    assert problems[-1] == "and 295 more"
    assert all(len(problem) < 300 for problem in problems)


def test_prompt(tmp_path: Path) -> None:
    template = "Data in {{data}}.\n\n{{rules}}\n"
    assert bundle.prompt(template, tmp_path, set(), "", " ") == f"Data in {tmp_path}."
    made = bundle.prompt(template, tmp_path, set(), "Use {{data}}.", "Be kind.")
    assert "Use {{data}}." in made
    assert made.index("Use") < made.index("Be kind.")
