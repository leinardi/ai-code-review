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
from pathlib import Path
from typing import Any

import pytest
from test_git import Repo

from fakes import FakeGitHub
from reviewer import bundle, fetcher, related, render, verdict
from reviewer.bundle import Meta
from reviewer.contract import Answer
from reviewer.identity import Identity
from reviewer.related import Access, Entry, Source, Wanted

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
    place = related.copy(origin, tmp_path / "work", data)
    assert place == data / "related/o/.claude.inert"
    names = sorted(str(path.relative_to(place)) for path in place.rglob("*") if path.is_file())
    assert names == [".claude.inert/skills/x/SKILL.md", "CLAUDE.md.inert", "shared.txt"]
    before = len(list((tmp_path / "work").iterdir()))
    assert related.copy(origin, tmp_path / "work", data) == place
    assert len(list((tmp_path / "work").iterdir())) == before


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
    assert bad == "- `o/gone`, could not be fetched. Gone."
    assert later == "- `o/later`, not there yet, `tool` gets it. Later."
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


def ask(server: fetcher.Server, name: Any) -> tuple[bool, str]:
    params = {"name": "fetch", "arguments": {"name": name}}
    answer = server.answer({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})
    assert answer is not None
    return answer["result"]["isError"], answer["result"]["content"][0]["text"]


def test_fetch_tool(origin: Source, tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    state = tmp_path / "state.json"
    gone = Source("o/gone", f"file://{tmp_path}/gone", "SECRET")
    related.save(state, [origin, gone], tmp_path / "work", data)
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
    assert tools["result"]["tools"][0]["inputSchema"]["properties"]["name"]["enum"] == ["o/a", "o/b"]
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
