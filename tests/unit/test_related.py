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
"""Related repositories: the list, what a pull request depends on, the copies, and the fetch tool."""

from __future__ import annotations

import io
import json
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from test_git import Repo

from fakes import FakeGitHub
from reviewer import bundle, dependencies, fetcher, related, render, staging, verdict
from reviewer.bundle import Meta
from reviewer.contract import Answer, Checked
from reviewer.diff import Git
from reviewer.identity import Identity
from reviewer.related import Access, Budget, Entry, Source, Wanted

SERVER = "https://github.test"
EAGER = Entry(("o/eager",), "The parser.")
LISTED = [EAGER]


def github(**more: Any) -> FakeGitHub:
    fake = FakeGitHub()
    fake.others = {"/repos/o/eager": {"private": False}, **more}
    return fake


def pull(state: str = "open", *, merged: bool = False) -> dict[str, Any]:
    return {"state": state, "merged": merged, "head": {"sha": "a" * 40}}


def look_up(fake: FakeGitHub, listed: list[Entry], *wanted: tuple[str, int], may_private: bool = False) -> related.Found:
    return related.look_up([Access(fake, "token")], listed, Wanted(wanted), SERVER, may_private=may_private)


def test_entries() -> None:
    data = {
        "repositories": [
            {"repo": "o/a", "why": " The\n parser. "},
            {"repos": ["o/b", "o/.github"], "why": "x", "clone": "on-demand"},
        ]
    }
    assert related.entries(data) == [Entry(("o/a",), "The parser."), Entry(("o/b", "o/.github"), "x", is_eager=False)]


@pytest.mark.parametrize(
    "item",
    [
        "o/a",
        {"repo": "o/a"},
        {"repo": "o/a", "why": " "},
        {"repo": "o/a", "repos": ["o/b"], "why": "x"},
        {"why": "x"},
        {"repos": [], "why": "x"},
        {"repo": "o/..", "why": "x"},
        {"repo": "o/a/b", "why": "x"},
        {"repo": "o/a\n", "why": "x"},
        {"repo": "https://example.com/o/a", "why": "x"},
        {"repo": "--upload-pack=x/a b", "why": "x"},
        {"repo": 1, "why": "x"},
        {"repo": "o/a", "why": "x", "clone": "lazy"},
        {"repo": "o/a", "why": "x", "clones": "eager"},
    ],
)
def test_entry_that_makes_no_sense_is_left_out(item: Any) -> None:
    assert related.entries({"repositories": [item, {"repo": "o/good", "why": "x"}]}) == [Entry(("o/good",), "x")]


@pytest.mark.parametrize("data", [None, [], {}, {"repositories": None}, {"repositories": "o/a"}])
def test_list_without_repositories(data: Any) -> None:
    assert related.entries(data) == []


def test_list_has_an_end() -> None:
    many = [{"repo": f"o/r{number}", "why": "x"} for number in range(related.MOST + 5)]
    assert len(related.entries({"repositories": many})) == related.MOST


def test_list_is_read_with_yq(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    tool = tmp_path / "yq"
    # The runner's yq; another program of that name takes other arguments.
    tool.write_text('#!/bin/sh\n[ "$*" = "-o=json . -" ] && cat\n', encoding="utf-8")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    assert related.load('{"repositories": [{"repo": "o/a", "why": "x"}]}') == [Entry(("o/a",), "x")]
    assert related.load("no json") == []
    assert related.load(" \n") == []
    tool.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    assert related.load("repositories: []") == []
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert related.load("repositories: []") == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Depends-On: a#3", [("a", 3)]),
        ("Depends-On: o/a#3", [("o/a", 3)]),
        ("Depends-On: https://github.com/o/a/pull/3", [("o/a", 3)]),
        ("Depends-On: https://github.com/o/a/pull/3/files", [("o/a", 3)]),
        ("x\r\n- depends-on: `a#3`, o/b#4\r\nDEPENDS-ON: a#3", [("a", 3), ("o/b", 4)]),
        ("This depends-on: o/a#3", []),
        ("<!-- write\nDepends-On: o/a#3\n-->\nDepends-On: o/b#1", [("o/b", 1)]),
        ("<!-- never closed\nDepends-On: o/a#3", []),
        ("Drops `<!--` at the end.\nDepends-On: o/a#3", [("o/a", 3)]),
        ("```html\n<!--\n```\nDepends-On: o/a#3", [("o/a", 3)]),
    ],
)
def test_depends_on(text: str, expected: list[tuple[str, int]]) -> None:
    assert related.depends(text) == Wanted(tuple(expected))


@pytest.mark.parametrize("line", ["#3", "a", "a#0", "a#3x", "https://example.com/o/a/pull/3", "o/a/b#3", "https://github.com/o/a/issues/3"])
def test_line_that_names_no_pull_request_is_said(line: str) -> None:
    wanted = related.depends(f"Depends-On: {line}")
    assert wanted == Wanted((), (line,))
    assert related.look_up([Access(github(), "token")], LISTED, wanted, SERVER, may_private=False).unused == (f"{line}: this names no pull request",)


def test_repositories_that_can_be_used() -> None:
    entries = [EAGER, Entry(("o/gone", "O/Eager"), "x")]
    [repo] = look_up(github(), entries).repos
    assert repo.source == Source("o/eager", f"{SERVER}/o/eager", "token")
    assert (repo.why, repo.is_eager, repo.is_private) == ("The parser.", True, False)


def test_second_token_is_only_for_what_the_first_cannot_read() -> None:
    first = github()
    second = github(**{"/repos/o/secret": {"private": True}})
    access = [Access(first, "first"), Access(second, "second")]
    entries = [EAGER, Entry(("o/secret",), "x")]
    found = related.look_up(access, entries, Wanted(), SERVER, may_private=True)
    assert [(repo.source.name, repo.source.token) for repo in found.repos] == [("o/eager", "first"), ("o/secret", "second")]


@pytest.mark.parametrize("answer", [{"private": True}, {}, {"private": None}])
def test_private_repository_is_left_out_of_a_public_review(capsys: pytest.CaptureFixture[str], answer: dict[str, Any]) -> None:
    fake = github(**{"/repos/o/secret": answer, "/repos/o/secret/pulls/1": pull(merged=True)})
    entries = [EAGER, Entry(("o/secret",), "x")]
    found = look_up(fake, entries, ("o/secret", 1))
    assert [repo.source.name for repo in found.repos] == ["o/eager"]
    assert found.unused == ("o/secret#1: its repository cannot be read here",)
    assert "secret" not in capsys.readouterr().out
    assert len(look_up(fake, entries, may_private=True).repos) == 2


@pytest.mark.parametrize("name", ["eager", "o/eager", "O/Eager"])
def test_open_pull_request_it_depends_on(name: str) -> None:
    files = [{"status": "modified", "filename": "src/a.py"}]
    fake = github(**{"/repos/o/eager/pulls/3": pull(), "/repos/o/eager/pulls/3/files": files})
    found = look_up(fake, [Entry(("o/eager",), "x", is_eager=False)], (name, 3))
    [repo] = found.repos
    assert (found.unmerged, found.unused) == ((f"{name}#3",), ())
    assert (repo.pull, repo.source.commit, repo.is_eager, repo.changes) == (3, "a" * 40, True, ("modified: src/a.py",))


@pytest.mark.parametrize(
    ("answer", "unused"),
    [
        (pull("closed", merged=True), ()),
        (pull("closed"), ("eager#3: it was closed without a merge, so the default branch is used",)),
        ({}, ("eager#3: it cannot be read, so the default branch is used",)),
    ],
)
def test_other_pull_requests_leave_the_default_branch(answer: dict[str, Any], unused: tuple[str, ...]) -> None:
    found = look_up(github(**{"/repos/o/eager/pulls/3": answer}), LISTED, ("eager", 3))
    [repo] = found.repos
    assert (repo.pull, repo.source.commit) == (0, "HEAD")
    assert (found.unmerged, found.unused) == ((), unused)


def test_only_listed_repositories_count() -> None:
    fake = github(**{"/repos/o/other/pulls/1": pull(), "/repos/p/eager": {"private": False}})
    found = look_up(fake, LISTED, ("o/other", 1), ("p/eager", 1))
    reason = "its repository is not in the list of related ones"
    assert (found.unmerged, found.unused) == ((), (f"o/other#1: {reason}", f"p/eager#1: {reason}"))
    [unused] = look_up(fake, [EAGER, Entry(("p/eager",), "x")], ("eager", 1)).unused
    assert "write it as owner/name" in unused


def test_same_pull_request_written_in_two_ways_is_one() -> None:
    fake = github(**{"/repos/o/eager/pulls/3": pull(), "/repos/o/eager/pulls/3/files": []})
    found = look_up(fake, LISTED, ("eager", 3), ("o/eager", 3))
    [repo] = found.repos
    assert (repo.missing, found.unmerged, found.unused) == ((), ("eager#3",), ())


def test_only_the_first_pull_requests_are_used() -> None:
    numbers = range(1, related.MOST_WANTED + 2)
    fake = github(**{f"/repos/o/eager/pulls/{number}": pull("closed", merged=True) for number in numbers})
    assert look_up(fake, LISTED, *(("eager", number) for number in numbers)).unused == (f"1 more: only the first {related.MOST_WANTED} are used",)


@pytest.fixture
def origin(tmp_path: Path) -> Source:
    repo = Repo(tmp_path / "origin")
    repo.commit({"shared.txt": "one\n", "CLAUDE.md": "x\n", ".claude/skills/x/SKILL.md": "x\n"})
    return Source("o/.claude", f"file://{tmp_path / 'origin'}", "SECRET")


def test_copy_is_inert_and_made_once(origin: Source, tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    done = related.copy(origin, tmp_path / "work", data)
    place = done.place
    assert place == data / "related/o/.claude.inert"
    assert (len(done.commit), done.size > 0) == (40, True)
    names = sorted(str(path.relative_to(place)) for path in place.rglob("*") if path.is_file())
    assert names == [".claude.inert/skills/x/SKILL.md", "CLAUDE.md.inert", "shared.txt"]
    # Git's objects are gone again.
    assert list((tmp_path / "work").iterdir()) == []
    assert related.copy(origin, tmp_path / "work", data) == related.Copy(place)


def test_what_cannot_be_copied_is_said(origin: Source, tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    gone = Source("o/gone", f"file://{tmp_path}/gone", "SECRET")
    repos = (
        related.Repo(origin, "Good.", is_eager=True, is_private=True, pull=3),
        related.Repo(gone, "Gone.", is_eager=True, is_private=False),
        related.Repo(Source("o/later", "x", "SECRET"), "Later.", is_eager=False, is_private=False),
    )
    states = related.copy_all(repos, tmp_path / "work", data)
    assert not (data / "related/o/gone").exists()
    good, bad, later = related.text(related.Found(repos), states, "tool", data, is_public=True).split("\n")
    assert good.startswith("- `o/.claude`, in `related/o/.claude.inert/`. Good. With its pull request #3")
    assert "never quote" in good
    # It is worth another try, and so are its versions.
    assert bad == "- `o/gone`, the default branch is not there yet, `tool` gets it. Gone."
    assert later == "- `o/later`, the default branch is not there yet, `tool` gets it. Later."
    assert "never quote" not in related.text(related.Found(repos), states, "tool", data, is_public=False)


def test_copy_has_a_time_limit(origin: Source, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(related, "SECONDS", 0)
    with pytest.raises(subprocess.TimeoutExpired):
        related.copy(origin, tmp_path / "work", tmp_path)
    monkeypatch.setattr(related, "SECONDS_ALL", -1)
    repo = related.Repo(origin, "x", is_eager=True, is_private=False, pull=3, changes=("added: a.py",))
    states = related.copy_all((repo,), tmp_path / "work", tmp_path)
    assert states == {origin.name: related.ON_DEMAND}
    # What the prompt names is there, also without the copy.
    assert (tmp_path / repo.listing).read_text(encoding="utf-8") == "added: a.py\n"
    assert f"`{repo.listing}` lists the files" in related.text(related.Found((repo,)), states, "tool", tmp_path, is_public=True)


def ask(server: fetcher.Server, name: Any, **more: Any) -> tuple[bool, str]:
    params = {"name": "fetch", "arguments": {"name": name, **more}}
    answer = server.answer({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})
    assert answer is not None
    return answer["result"]["isError"], answer["result"]["content"][0]["text"]


def test_fetch_tool(origin: Source, tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    state = tmp_path / "state.json"
    gone = Source("o/gone", f"file://{tmp_path}/gone", "SECRET")
    related.save(state, [origin, gone], tmp_path / "work", data, Budget())
    assert state.stat().st_mode & 0o777 == 0o600
    server = fetcher.Server(*related.saved(state))
    names: list[Any] = ["o/other", origin.url, "../x", None, ["o/.claude"], {}]
    assert all(ask(server, name)[0] for name in names)
    assert list(data.iterdir()) == []
    assert ask(server, origin.name) == (False, f"Its files are in `{data}/related/o/.claude.inert`.")
    assert ask(server, origin.name)[0] is False
    is_error, text = ask(server, "o/gone")
    assert is_error
    assert "SECRET" not in text


@pytest.fixture
def tagged(tmp_path: Path) -> tuple[Source, dict[str, str]]:
    """A repository with versions, and the commit of each of its refs. Any commit can be fetched, as from
    GitHub.
    """
    repo = Repo(tmp_path / "origin")
    commits = {}
    for version in ("v1.0.0", "v1.1.0", "pkg/v2.0.0"):
        commits[version] = repo.commit({"shared.txt": f"{version}\n"})
        repo.git("tag", *(["-a", "-m", "x"] if version == "v1.1.0" else []), version)
    repo.git("tag", "v1", "v1.0.0")
    repo.git("branch", "side")
    commits["loose"] = repo.commit({"shared.txt": "from a fork\n"})
    repo.git("update-ref", "refs/pull/1/head", "HEAD")
    commits["HEAD"] = repo.commit({"shared.txt": "newest\n"})
    repo.git("config", "uploadpack.allowAnySHA1InWant", "true")
    return Source("o/a", f"file://{tmp_path / 'origin'}", "SECRET"), commits


def server_of(source: Source, root: Path, budget: Budget | None = None) -> fetcher.Server:
    (root / "data").mkdir(exist_ok=True)
    return fetcher.Server([source], root / "work", root / "data", budget)


def shared(root: Path, folder: str) -> str:
    return (root / "data/related" / folder / "shared.txt").read_text(encoding="utf-8")


def test_versions_are_not_mixed_up(tagged: tuple[Source, dict[str, str]], tmp_path: Path) -> None:
    source, commits = tagged
    server = server_of(source, tmp_path)
    assert ask(server, "o/a")[0] is False
    for version in ("v1.0.0", "v1.1.0", "pkg/v2.0.0"):
        is_error, said = ask(server, "o/a", version=version, commit=commits[version])
        assert not is_error
        folder = f"a@{version.replace('/', '%2F')}"
        assert f"`o/a` at the tag `{version}`, commit {commits[version]}, the commit that is pinned. The version is fixed." in said
        assert f"/related/o/{folder}`" in said
        assert shared(tmp_path, f"o/{folder}") == f"{version}\n"
    assert shared(tmp_path, "o/a") == "newest\n"
    assert list((tmp_path / "work").iterdir()) == []


@pytest.mark.parametrize(
    "version",
    [
        *("", "side", "refs/heads/side", "heads/side", "refs/pull/1/head", "HEAD", "v1.0.0:refs/heads/x", "+v1.0.0", "v*", "../v1.0.0"),
        *("a..b", "-v1", "v1 v2", "v9.9.9", "v1.0.0\n", "x" * 101, 1, ["v1.0.0"], {}, "loose", "loose short"),
    ],
)
def test_only_a_tag_can_be_fetched(tagged: tuple[Source, dict[str, str]], tmp_path: Path, version: Any) -> None:
    source, commits = tagged
    if version in ("loose", "loose short"):
        # Git itself gets this commit from there, as it gets a fork's from GitHub.
        related.copy(Source("o/direct", source.url, "x", commits["loose"]), tmp_path / "direct", tmp_path / "direct")
        version = commits["loose"][: 40 if version == "loose" else 12]
    is_error, said = ask(server_of(source, tmp_path), "o/a", version=version)
    assert is_error
    assert "No other copy stands for it" in said
    assert "SECRET" not in said
    assert list((tmp_path / "data").iterdir()) == []


@pytest.mark.parametrize("version", ["a" + "/" * 99, "a" * 100, "a/" * 50, "a/b" * 33])
def test_long_version_does_not_end_the_tool(tagged: tuple[Source, dict[str, str]], tmp_path: Path, version: str) -> None:
    server = server_of(tagged[0], tmp_path)
    assert related.VERSION.fullmatch(version)
    assert ask(server, "o/a", version=version)[0]
    assert ask(server, "o/a", version="v1.0.0")[0] is False


def test_folder_of_a_version_is_never_too_long(tmp_path: Path) -> None:
    """An older Python raises an error where a newer one says that there is no such file."""
    server = server_of(Source("o/a", "x", "SECRET"), tmp_path)
    assert ask(server, "o/a", version="a" + "/" * 99) == (True, f"This version is too long. {fetcher.WITHOUT}")


def test_tag_that_moved_is_not_the_pinned_version(tagged: tuple[Source, dict[str, str]], tmp_path: Path) -> None:
    source, commits = tagged
    server = server_of(source, tmp_path)
    # With the pinned hash first, there is no copy.
    is_error, said = ask(server, "o/a", version="v1", commit=commits["v1.1.0"])
    assert is_error
    assert f"`v1` is commit {commits['v1.0.0']} now, and not {commits['v1.1.0']}" in said
    assert list((tmp_path / "data").iterdir()) == []
    # Without one there is, and it still is no answer to the hash.
    is_error, said = ask(server, "o/a", version="v1")
    assert not is_error
    assert "not compared with a pinned commit. The version is floating." in said
    is_error, said = ask(server, "o/a", version="v1", commit=commits["v1.1.0"])
    assert is_error
    assert "is not what this repository uses" in said
    assert ask(server, "o/a", version="v1", commit=commits["v1.0.0"])[0] is False
    assert ask(server, "o/a", version="v1.1.0", commit=commits["v1.1.0"])[0] is False


@pytest.mark.parametrize("commit", ["", "abc", "V" * 40, 1, "A" * 40])
def test_hash_that_is_none_is_refused(tagged: tuple[Source, dict[str, str]], tmp_path: Path, commit: Any) -> None:
    server = server_of(tagged[0], tmp_path)
    assert ask(server, "o/a", version="v1.0.0", commit=commit)[0]
    assert ask(server, "o/a", commit=tagged[1]["loose"])[0]
    assert list((tmp_path / "data").iterdir()) == []


@pytest.mark.parametrize(
    ("version", "expected"),
    [(name, True) for name in ("v1", "1", "v1.2", "name-v1", "@scope/pkg@1", "pkg/v2", "py3-tools-v1", "latest", "Stable", "nightly")]
    + [(name, False) for name in ("v1.2.3", "1.2.3", "name-1.2.3", "v1.2.3-4", "v1-rc1", "2024-12-01", "2024.12", "20241201", "release", "v1.2.x")],
)
def test_floating_tags(version: str, expected: bool) -> None:
    assert related.VERSION.fullmatch(version)
    assert related.is_floating(version) == expected
    assert not (expected and dependencies.EXACT.match(version))


def test_budget_of_a_review() -> None:
    assert Budget.of_review(20).seconds == related.SECONDS_ALL
    short = Budget.of_review(4)
    assert (short.seconds, round(short.ends - time.time())) == (60, 180)
    assert Budget(seconds=100, ends=time.time() + 5).left <= 5


@pytest.mark.parametrize("budget", [Budget(seconds=0), Budget(ends=0), Budget(space=0), Budget(versions=0)])
def test_nothing_is_fetched_without_a_budget(tagged: tuple[Source, dict[str, str]], tmp_path: Path, budget: Budget) -> None:
    is_error, said = ask(server_of(tagged[0], tmp_path, budget), "o/a", version="v1.0.0")
    assert is_error
    assert "Nothing more can be fetched" in said


def test_eager_copy_needs_no_budget(tagged: tuple[Source, dict[str, str]], tmp_path: Path) -> None:
    server = server_of(tagged[0], tmp_path, Budget(seconds=0))
    related.copy(tagged[0], tmp_path / "work", tmp_path / "data")
    assert ask(server, "o/a")[0] is False


def test_failures_count_and_leave_nothing(tagged: tuple[Source, dict[str, str]], tmp_path: Path) -> None:
    budget = Budget(versions=2)
    server = server_of(tagged[0], tmp_path, budget)
    assert ask(server, "o/a", version="v8.0.0")[0]
    assert ask(server, "o/a", version="v1.0.0")[0] is False
    assert (budget.versions, budget.seconds < related.SECONDS_ALL, budget.space < related.SPACE) == (0, True, True)
    # What is there already is still given.
    assert ask(server, "o/a", version="v1.0.0")[0] is False
    assert "Nothing more" in ask(server, "o/a", version="v1.1.0")[1]
    assert list((tmp_path / "work").iterdir()) == []


def test_space_is_for_everything_together(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "origin")
    for number in range(1, 4):
        # Random, so that git cannot make it smaller.
        text = "".join(f"{time.perf_counter_ns() * 7919 % 10**9:09}" for _ in range(20_000))
        repo.commit({"big.txt": text})
        repo.git("tag", f"v{number}.0.0")
    source = Source("o/a", f"file://{tmp_path / 'origin'}", "x")
    budget = Budget(space=700_000)
    server = server_of(source, tmp_path, budget)
    assert ask(server, "o/a", version="v1.0.0")[0] is False
    # The first copy stays, so the next one does not fit next to it with the objects of git.
    assert budget.space < 700_000 - 180_000
    outcomes = [ask(server, "o/a", version=f"v{number}.0.0")[0] for number in (2, 3)]
    assert True in outcomes
    kept = sum(path.lstat().st_blocks * 512 for path in (tmp_path / "data").rglob("*"))
    assert kept <= 700_000
    assert list((tmp_path / "work").iterdir()) == []


def test_pack_has_a_limit(tagged: tuple[Source, dict[str, str]], tmp_path: Path) -> None:
    git = Git(tmp_path / "small.git")
    git.create()
    with pytest.raises(subprocess.CalledProcessError):
        git.fetch(tagged[0].url, "x", "refs/tags/v1.0.0", largest=20)


def test_small_fetch_is_one_pack(tagged: tuple[Source, dict[str, str]], tmp_path: Path) -> None:
    loose, packed = Git(tmp_path / "loose.git"), Git(tmp_path / "packed.git")
    for git, largest in ((loose, None), (packed, 1_000_000)):
        git.create()
        git.fetch(tagged[0].url, "x", "refs/tags/v1.0.0", largest=largest)
    assert (loose.is_one_pack(), packed.is_one_pack()) == (False, True)


def test_loose_objects_make_the_attempt_fail(tagged: tuple[Source, dict[str, str]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(Git, "is_one_pack", lambda _: False)
    assert ask(server_of(tagged[0], tmp_path), "o/a", version="v1.0.0")[0]
    assert list((tmp_path / "data").iterdir()) == list((tmp_path / "work").iterdir()) == []


def test_git_that_stalls_is_ended(tagged: tuple[Source, dict[str, str]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    opened = Git.open

    @contextmanager
    def stall(git: Git, *_: str, seconds: float | None = None) -> Iterator[subprocess.Popen[bytes]]:
        # It takes everything and never answers.
        monkeypatch.setattr(git, "_base", ["sh", "-c", "exec sleep 60"])
        with opened(git, seconds=seconds) as process:
            yield process

    monkeypatch.setattr(Git, "open", stall)
    start = time.monotonic()
    assert ask(server_of(tagged[0], tmp_path, Budget(seconds=1.5)), "o/a", version="v1.0.0")[0]
    assert time.monotonic() - start < 10
    assert list((tmp_path / "data").iterdir()) == list((tmp_path / "work").iterdir()) == []


def test_staging_keeps_to_its_time_and_space(tagged: tuple[Source, dict[str, str]], tmp_path: Path) -> None:
    git = Git(tmp_path / "origin/.git")
    with pytest.raises(ValueError, match="space"):
        staging.stage(git, "HEAD", tmp_path / "one", space=100)
    with pytest.raises((OSError, ValueError)):
        staging.stage(git, "HEAD", tmp_path / "two", seconds=0)
    assert staging.stage(git, "HEAD", tmp_path / "three", seconds=30, space=staging.BLOCK).count == 1


def test_what_needs_a_release_is_a_warning() -> None:
    answer = Answer("Fine.", "approve", (), (), Checked(needs_release=("`v1` has no input `x` yet @you",)))
    meta = Meta(bundle.REVIEW, 1, 100, 1, unmerged=("a#3",))
    body = render.body(answer, meta, Identity("a" * 40, "main", "m" * 40), inline=True, remark="")
    assert f"**Result: {verdict.CLEAN}.**" in body
    assert (
        "> [!WARNING]\n> This works only once the change it depends on is released:\n>\n> - `v1` has no input `x` yet @\N{ZERO WIDTH SPACE}you"
        in body
    )
    # Nothing here depends on another pull request, so it means nothing.
    assert "released" not in render.body(answer, Meta(bundle.REVIEW, 1, 100, 1), Identity("a" * 40, "main", "m" * 40), inline=True)


def test_fetch_tool_speaks_the_protocol(tmp_path: Path) -> None:
    server = fetcher.Server([Source("o/b", "x", "SECRET"), Source("o/a", "x", "SECRET")], tmp_path, tmp_path)
    messages: list[dict[str, Any]] = [
        {"id": 0, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"method": "notifications/initialized"},
        {"id": 1, "method": "tools/list"},
        {"id": "x", "method": "resources/list"},
        {"id": 2, "method": "ping"},
    ]
    out = io.StringIO()
    server.serve([json.dumps({"jsonrpc": "2.0", **message}) for message in messages], out)
    first, tools, unknown, ping = (json.loads(line) for line in out.getvalue().splitlines())
    assert first["result"]["protocolVersion"] == "2024-11-05"
    schema = tools["result"]["tools"][0]["inputSchema"]
    assert (set(schema["properties"]), schema["required"]) == ({"name", "version", "commit"}, ["name"])
    assert schema["properties"]["name"]["enum"] == ["o/a", "o/b"]
    assert (unknown["id"], unknown["error"]["code"], ping["result"]) == ("x", -32601, {})
    assert "SECRET" not in out.getvalue()


def test_dependency_is_a_warning_and_no_block() -> None:
    answer = Answer("Fine.", "approve", (), ())
    meta = Meta(bundle.REVIEW, 1, 100, 1, unmerged=("a#3",), unused=("o/b#1: why",))
    assert Meta.read(meta.as_dict()) == meta
    body = render.body(answer, meta, Identity("a" * 40, "main", "m" * 40), inline=True, remark="")
    assert f"**Result: {verdict.CLEAN}.**" in body
    # As code, GitHub tells nobody at the other pull request.
    assert "> [!WARNING]\n> Not merged yet, and this pull request depends on it: `a#3`" in body
    assert "- `o/b#1: why`" in body


def test_two_open_pull_requests_of_one_repository(tmp_path: Path) -> None:
    """Only one of them can be copied, and the reviewer has to know."""
    fake = github(**{f"/repos/o/eager/pulls/{number}": pull() for number in (3, 4, 5)})
    fake.others |= {f"/repos/o/eager/pulls/{number}/files": [] for number in (3, 4, 5)}
    [repo] = look_up(fake, LISTED, ("o/eager", 3), ("o/eager", 4), ("o/eager", 5)).repos
    assert (repo.pull, repo.missing) == (5, (3, 4))
    listed = related.text(related.Found((repo,)), {"o/eager": related.EAGER}, "tool", tmp_path, is_public=True)
    assert "With its pull request #5" in listed
    assert "It also depends on #3, #4 there, which the copy may not have." in listed


def test_files_that_are_not_in_a_copy_are_listed(tmp_path: Path) -> None:
    repo = Repo(tmp_path / "origin")
    (tmp_path / "origin/link").symlink_to("a.txt")
    repo.commit({"a.txt": "one\n"})
    source = Source("o/a", f"file://{tmp_path / 'origin'}", "SECRET")
    data = tmp_path / "data"
    data.mkdir()
    is_error, said = ask(fetcher.Server([source], tmp_path / "work", data), "o/a")
    assert not is_error
    assert said.endswith("Some of its files are not in the copy, see `related/_omitted/o--a.txt`.")
    assert (data / "related/_omitted/o--a.txt").read_text(encoding="utf-8") == "link: symbolic link\n"
    found = related.Found((related.Repo(source, "x", is_eager=True, is_private=False),))
    assert "see `related/_omitted/o--a.txt`" in related.text(found, {"o/a": related.EAGER}, "tool", data, is_public=True)
