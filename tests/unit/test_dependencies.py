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
"""Updated dependencies: what the commit message names, the release notes, and the pinned commits."""

from __future__ import annotations

import base64
import http.client
from pathlib import Path
from typing import Any

import pytest

from fakes import FakeGitHub
from reviewer import dependencies
from reviewer.dependencies import Pin, Update
from reviewer.diff import Change

OLD, NEW, OTHER = "1" * 40, "2" * 40, "3" * 40
GROUP = """fix(deps): bump the cargo group across 1 directory with 4 updates

Bumps the cargo group with 4 updates in the / directory: [clap](https://github.com/clap-rs/clap) and [toml](https://github.com/toml-rs/toml).


Updates `clap` from 4.6.9 to 4.6.10
- [Release notes](https://github.com/clap-rs/clap/releases)
- [Changelog](https://github.com/clap-rs/clap/blob/master/CHANGELOG.md)
- [Commits](https://github.com/clap-rs/clap/compare/clap_complete-v4.6.9...clap_complete-v4.6.10)

Updates `toml` from 1.2.2+spec-1.1.0 to 1.2.3+spec-1.1.0
- [Commits](https://github.com/toml-rs/toml/compare/toml-v1.2.2...toml-v1.2.3)

Updates `ubuntu` from `d66b366` to `a8417de`

---
updated-dependencies:
- dependency-name: clap
  dependency-version: 4.6.10
"""
SINGLE = """chore(deps): bump actions/checkout from 6.0.0 to 7.0.1

Bumps [actions/checkout](https://github.com/actions/checkout) from 6.0.0 to 7.0.1.
- [Release notes](https://github.com/actions/checkout/releases)
"""


def never() -> bool:
    return False


def release(tag: str, body: str = "Notes.", **more: Any) -> dict[str, Any]:
    return {"tag_name": tag, "body": f"{body} {tag}", "draft": False, "prerelease": False, **more}


def test_updates_from_the_commit_message() -> None:
    clap, toml, ubuntu = dependencies.updates([GROUP], [])
    assert (clap.name, clap.old, clap.new, clap.repo) == ("clap", "4.6.9", "4.6.10", "clap-rs/clap")
    assert clap.changelog == ("clap-rs/clap", "master", "CHANGELOG.md")
    assert (toml.old, toml.repo, toml.changelog) == ("1.2.2+spec-1.1.0", "toml-rs/toml", None)
    assert ubuntu.source == ("", "d66b366", "a8417de")
    assert dependencies.updates([SINGLE], []) == [Update("actions/checkout", "6.0.0", "7.0.1", "actions/checkout")]
    assert dependencies.updates(["fix: read the file\n\nUpdates the docs from time to time."], []) == []


@pytest.mark.parametrize(
    "link",
    [
        "https://example.com/a/b/releases",
        "https://github.com.example.com/a/b/releases",
        "https://github.com/a/../releases",
        "http://github.com/a/b/releases",
    ],
)
def test_only_repositories_on_github_are_asked(link: str) -> None:
    [update] = dependencies.updates([f"Updates `x` from 1.0.0 to 1.1.0\n- [Release notes]({link})\n"], [])
    assert update.repo == ""


def test_pins_that_are_new() -> None:
    change = Change(
        ".github/workflows/ci.yaml",
        "modified",
        lines=[
            f"L3 -      - uses: actions/checkout@{OLD} # v6.0.0",
            f"R3 +      - uses: actions/checkout@{NEW} # v7.0.1",
            f"R4        - uses: actions/cache@{OLD} # v5.0.0",
            f'R5 +        uses: "owner/repo/.github/workflows/a.yaml@{NEW}" # v1',
            f"R6 +        uses: owner/bare@{NEW}",
            f"R7 +        uses: owner/count@{NEW} # 23 commits after v1.0.298",
            f"R7 +        uses: owner/major@{NEW} # 4 is the last one for Node 20",
            "R7 +        uses: owner/tag@v1",
            "R8 +        uses: ./local",
        ],
    )
    assert dependencies.pins([change]) == [
        Pin(change.path, "actions/checkout", "actions/checkout", NEW, "v7.0.1", "v6.0.0"),
        Pin(change.path, "owner/repo", "owner/repo/.github/workflows/a.yaml", NEW, "v1"),
        Pin(change.path, "owner/bare", "owner/bare", NEW, ""),
        # A count of commits is no version.
        Pin(change.path, "owner/count", "owner/count", NEW, ""),
        Pin(change.path, "owner/major", "owner/major", NEW, "4"),
    ]


def test_update_a_person_made_is_known_from_the_pin() -> None:
    pin = Pin("ci.yaml", "actions/checkout", "actions/checkout", NEW, "v7.0.1", "v6.0.0")
    assert dependencies.updates(["ci: update"], [pin]) == [Update("actions/checkout", "v6.0.0", "v7.0.1", "actions/checkout")]
    # Dependabot's own message has it already.
    assert len(dependencies.updates([SINGLE], [pin])) == 1


def tag(commit: str, kind: str = "commit") -> dict[str, Any]:
    return {"object": {"type": kind, "sha": commit}}


@pytest.mark.parametrize(
    ("version", "commit", "result", "is_wrong"),
    [
        ("v7.0.1", NEW, "this is the commit of that tag", False),
        ("7.0.1", NEW, "this is the commit of that tag", False),
        ("v7.0.1", OLD, "the tag is another commit, 222222222222", True),
        ("v7", OLD, "the tag is another commit, 222222222222, but such a tag can move", False),
        ("v8.0.0", NEW, "this is the commit of that tag", False),
        ("v9.0.0", NEW, "actions/checkout has no tag v9.0.0", False),
        ("", NEW, "no version in a comment, so there is nothing to compare", False),
    ],
)
def test_pinned_commit_is_compared_with_its_tag(version: str, commit: str, result: str, is_wrong: bool) -> None:
    fake = FakeGitHub()
    refs = "/repos/actions/checkout/git/ref/tags/"
    fake.others = {f"{refs}v7.0.1": tag(NEW), f"{refs}v7": tag(NEW), "/repos/actions/checkout": {"id": 1}}
    # An annotated tag is an object of its own.
    fake.others |= {f"{refs}v8.0.0": tag(OTHER, "tag"), f"/repos/actions/checkout/git/tags/{OTHER}": tag(NEW)}
    [checked] = dependencies.check(fake, [Pin("ci.yaml", "actions/checkout", "actions/checkout", commit, version)], never)
    assert (checked.result, checked.is_wrong) == (result, is_wrong)


def test_repository_nobody_can_see_proves_nothing() -> None:
    [checked] = dependencies.check(FakeGitHub(), [Pin("ci.yaml", "some/private", "some/private", NEW, "v1.0.0")], never)
    assert (checked.result, checked.is_wrong) == ("not checked (GitHubError)", False)


def test_notes_are_those_between_the_versions() -> None:
    fake = FakeGitHub()
    tags = ["v2.1.0", "v2.0.0", "v2.0.0-rc.1", "v1.9.0", "v1.8.0", "nightly"]
    fake.others["/repos/a/b/releases"] = [release(name, prerelease="rc" in name) for name in tags] + [release("v1.9.5", draft=True)]
    text = dependencies.notes(fake, Update("b", "1.8.0", "v2.0.0", "a/b"))
    assert [line for line in text.splitlines() if line.startswith("## ")] == ["## v2.0.0", "## v2.0.0-rc.1", "## v1.9.0"]


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("4", "5", ["5.1.0", "5.0.0"]),
        ("v4", "v5", ["5.1.0", "5.0.0"]),
        ("4.1", "4.2", ["4.2.1", "4.2.0"]),
        ("4", "4.2", ["4.2.1", "4.2.0", "4.1.0"]),
        ("4.1.0", "5", ["5.1.0", "5.0.0", "4.2.1", "4.2.0"]),
        ("4", "5.0.0", ["5.0.0"]),
        ("5.0.0", "6.0.0", ["6.0.0", "6.0.0-rc.10", "6.0.0-rc.2", "5.1.0"]),
        ("6.0.0-rc.2", "6.0.0", ["6.0.0", "6.0.0-rc.10"]),
        ("6.0.0-rc.2", "6.0.0-rc.10", ["6.0.0-rc.10"]),
        ("5.1.0", "6.0.0-rc.2", ["6.0.0-rc.2"]),
        ("5.1.0+build.1", "6.0.0", ["6.0.0", "6.0.0-rc.10", "6.0.0-rc.2"]),
        ("6.0.0", "5.0.0", []),
        # Built for something, and no prerelease.
        ("5.0.0-jre", "6.0.0-jre", ["6.0.0", "6.0.0-rc.10", "6.0.0-rc.2", "5.1.0"]),
        ("5.1.0", "6.0.0rc2", ["6.0.0-rc.2"]),
        ("6.0.0-next.1", "6.0.0-rc.2", ["6.0.0-rc.2"]),
    ],
)
def test_range_of_versions(old: str, new: str, expected: list[str]) -> None:
    fake = FakeGitHub()
    tags = ["6.0.0", "6.0.0-rc.10", "6.0.0-rc.2", "5.1.0", "5.0.0", "4.2.1", "4.2.0", "4.1.0", "4.0.0", "3.0.0"]
    fake.others["/repos/a/b/releases"] = [release(f"v{name}", prerelease="rc" in name) for name in tags]
    text = dependencies.notes(fake, Update("b", old, new, "a/b"))
    assert [line[4:] for line in text.splitlines() if line.startswith("## ")] == expected


def test_more_pages_until_the_old_version() -> None:
    fake = FakeGitHub()
    others = [release(f"other-v1.0.{number}") for number in range(250)]
    fake.others["/repos/a/b/releases"] = [release("b-v1.2.0"), *others, release("b-v1.1.0"), release("b-v1.0.0")]
    update = Update("b", "1.0.0", "1.2.0", "a/b")
    assert "b-v1.1.0" in dependencies.notes(fake, update)
    fake.others["/repos/a/b/releases"] = [release("b-v1.2.0"), *others, *others, release("b-v1.0.0")]
    assert dependencies.notes(fake, update).endswith(dependencies.UNREAD)


@pytest.mark.parametrize("late", ["v3.9.9", "b-v0.9.9"])
def test_late_fix_of_an_older_version_does_not_end_the_search(late: str) -> None:
    fake = FakeGitHub()
    others = [release(f"other-v1.0.{number}") for number in range(120)]
    name = "b-v" if late.startswith("b-") else "v"
    fake.others["/repos/a/b/releases"] = [release(late), *others, release(f"{name}5.0.0"), release(f"{name}4.0.0")]
    assert f"## {name}5.0.0" in dependencies.notes(fake, Update("b", "4.0.0", "5.0.0", "a/b"))


def test_late_fix_in_the_series_of_a_short_version_does_not_end_the_search() -> None:
    fake = FakeGitHub()
    newer = [release(f"v5.1.{number}") for number in range(120, 0, -1)]
    fake.others["/repos/a/b/releases"] = [release("v4.3.1"), *newer, release("v5.0.0"), release("v4.0.0")]
    assert "## v5.0.0" in dependencies.notes(fake, Update("b", "4", "5", "a/b"))


def test_tags_without_a_name_do_not_end_the_search_for_a_package() -> None:
    fake = FakeGitHub()
    others = [release(f"other-v1.0.{number}") for number in range(120)]
    fake.others["/repos/a/mono/releases"] = [release("v1.0.0"), *others, release("b-v1.1.0"), release("b-v1.0.0")]
    assert "## b-v1.1.0" in dependencies.notes(fake, Update("b", "1.0.0", "1.1.0", "a/mono"))


def test_notes_in_a_repository_with_several_packages() -> None:
    fake = FakeGitHub()
    fake.others["/repos/a/mono/releases"] = [release(name) for name in ("one-v1.1.0", "@scope/two@1.1.0", "v1.1.0")]
    for name, tag_name in (("one", "one-v1.1.0"), ("@scope/two", "@scope/two@1.1.0"), ("three", "v1.1.0")):
        assert dependencies.notes(fake, Update(name, "1.0.0", "1.1.0", "a/mono")) == f"## {tag_name}\n\nNotes. {tag_name}"
    fake.others["/repos/a/mono/releases"] = [release("one-v1.1.0")]
    assert dependencies.notes(fake, Update("three", "1.0.0", "1.1.0", "a/mono")) == ""


def test_changelog_when_there_are_no_releases() -> None:
    log = "# Changelog\n\n## 1.10.0\n\nLater.\n\n## [1.1.0] - today\n\nBroken: x.\n\n## 1.0.1\n\nFixed.\n\n## 1.0.0\n\nOld.\n"
    fake = FakeGitHub()
    fake.others["/repos/a/b/releases"] = []
    fake.others["/repos/a/b/contents/docs/CHANGES.md"] = {"encoding": "base64", "content": base64.b64encode(log.encode()).decode()}
    update = Update("b", "1.0.0", "1.1.0", "a/b", ("a/b", "main", "docs/CHANGES.md"))
    assert dependencies.notes(fake, update) == "## [1.1.0] - today\n\nBroken: x.\n\n## 1.0.1\n\nFixed.\n"
    assert dependencies.notes(fake, Update("b", "1.0.0", "3.0.0", "a/b", update.changelog)) == ""
    assert dependencies.notes(fake, Update("b", "1.0.0", "1.1.0", "a/b", ("a/b", "main", "../../user"))) == ""


def test_package_of_another_project_has_the_notes_of_that_project() -> None:
    fake = FakeGitHub()
    fake.others["/repos/koalaman/shellcheck/releases"] = [release("v0.12.0"), release("v0.11.0"), release("v0.10.0")]
    fake.others["/repos/shellcheck-py/shellcheck-py/releases"] = []
    text = dependencies.notes(fake, Update("shellcheck-py", "v0.11.0.1", "v0.12.0.1", "shellcheck-py/shellcheck-py"))
    assert text == "These are the notes of koalaman/shellcheck, which shellcheck-py/shellcheck-py packages.\n\n## v0.12.0\n\nNotes. v0.12.0"
    # Only packaged again: there is nothing new in the project itself.
    assert dependencies.notes(fake, Update("shellcheck-py", "v0.12.0.1", "v0.12.0.2", "shellcheck-py/shellcheck-py")) == ""


def test_package_of_a_project_that_has_only_a_changelog() -> None:
    log = "# Notes\n\n## Next Release\n\n## Mypy 2.5\n\nNew.\n\n### Python 3.15 Support\n\n## Mypy 2.4\n\nOlder.\n\n### Mypy 2.4.1\n\nFixed.\n"
    fake = FakeGitHub()
    fake.others["/repos/python/mypy/releases"] = []
    fake.others["/repos/python/mypy/contents/CHANGELOG.md"] = {"encoding": "base64", "content": base64.b64encode(log.encode()).decode()}
    text = dependencies.notes(fake, Update("mirrors-mypy", "v2.4.1", "v2.5.0", "pre-commit/mirrors-mypy"))
    assert text.partition("\n\n")[2] == "## Mypy 2.5\n\nNew.\n\n### Python 3.15 Support\n"
    # 2.4.1 is a part of 2.4, which is new as well then, or old.
    log += "\n## Mypy 2.3\n\nOld.\n"
    fake.others["/repos/python/mypy/contents/CHANGELOG.md"]["content"] = base64.b64encode(log.encode()).decode()
    text = dependencies.notes(fake, Update("mirrors-mypy", "v2.3.0", "v2.4.1", "pre-commit/mirrors-mypy"))
    assert text.partition("\n\n")[2] == "## Mypy 2.4\n\nOlder.\n\n### Mypy 2.4.1\n\nFixed.\n"
    text = dependencies.notes(fake, Update("mirrors-mypy", "v2.4.0", "v2.4.1", "pre-commit/mirrors-mypy"))
    assert text.partition("\n\n")[2] == "### Mypy 2.4.1\n\nFixed.\n"


def test_download_tables_are_left_out() -> None:
    fake = FakeGitHub()
    body = "Fixed.\r\n\r\n## Install ruff 1.1.0\r\n\r\n### Install prebuilt binaries via shell script\r\n\r\n## Download ruff 1.1.0\r\n\r\n| File |"
    fake.others["/repos/a/b/releases"] = [{**release("1.1.0"), "body": body}, release("1.0.0")]
    assert dependencies.notes(fake, Update("b", "1.0.0", "1.1.0", "a/b")) == "## 1.1.0\n\nFixed."


def test_nothing_that_goes_wrong_stops_the_review(tmp_path: Path) -> None:
    # GitHub knows none of these repositories.
    report = dependencies.look_up(FakeGitHub(), [GROUP], [Change("ci.yaml", "modified", lines=[f"R1 + uses: a/b@{NEW} # v1.0.0"])])
    dependencies.write(tmp_path / "dependencies", report)
    text = (tmp_path / "dependencies/updates.txt").read_text(encoding="utf-8")
    assert "clap: 4.6.9 to 4.6.10, clap-rs/clap, release notes not looked up" in text
    assert "a/b@222222222222 # v1.0.0 in ci.yaml: not checked" in text
    assert report.wrong == ()


def test_pin_far_to_the_right_is_found() -> None:
    line = f"R3 +{' ' * 3000}uses: a/b@{'1' * 40} # v1.0.0"
    assert [pin.action for pin in dependencies.pins([Change("ci.yaml", "modified", lines=[line])])] == ["a/b"]


def test_notes_are_written_once_and_never_too_long(tmp_path: Path) -> None:
    fake = FakeGitHub()
    fake.others["/repos/a/b/releases"] = [release("v1.1.0", "x" * 50_000)]
    link = "- [Release notes](https://github.com/a/b/releases)\n"
    message = f"Updates `b/one` from 1.0.0 to 1.1.0\n{link}\nUpdates `b/two` from 1.0.0 to 1.1.0\n{link}"
    report = dependencies.look_up(fake, [message], [])
    dependencies.write(tmp_path / "dependencies", report)
    assert sorted(path.name for path in (tmp_path / "dependencies").iterdir()) == ["001.txt", "updates.txt"]
    notes = (tmp_path / "dependencies/001.txt").read_text(encoding="utf-8")
    assert notes.endswith(f"{dependencies.CUT}\n")
    assert len(notes) < dependencies.LONGEST + 100
    assert (tmp_path / "dependencies/updates.txt").read_text(encoding="utf-8").count("release notes in 001.txt, incomplete") == 2
    assert len(report.gaps) == 2


def test_packages_of_one_repository_have_their_own_notes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = FakeGitHub()
    fake.others["/repos/a/mono/releases"] = [release(f"@s/{name}@1.1.0", f"Notes of {name}.") for name in ("one", "two")]
    asked: list[str] = []
    get = fake.get

    def count(path: str) -> Any:
        asked.append(path)
        return get(path)

    monkeypatch.setattr(fake, "get", count)
    link = "- [Release notes](https://github.com/a/mono/releases)\n"
    message = "\n".join(f"Updates `@s/{name}` from 1.0.0 to 1.1.0\n{link}" for name in ("one", "two", "three"))
    folder = tmp_path / "dependencies"
    dependencies.write(folder, dependencies.look_up(fake, [message], []))
    assert "Notes of one." in (folder / "001.txt").read_text(encoding="utf-8")
    assert "Notes of two." in (folder / "002.txt").read_text(encoding="utf-8")
    listed = (folder / "updates.txt").read_text(encoding="utf-8")
    assert "@s/two: 1.0.0 to 1.1.0, a/mono, release notes in 002.txt" in listed
    assert "@s/three: 1.0.0 to 1.1.0, a/mono, no release notes found" in listed
    assert len(asked) == 1


@pytest.mark.parametrize(
    "line",
    [
        "Bumps python from 3.12-slim to 3.13-slim.",
        "Bumps python from 3.12-slim to 3.13-slim. **This update includes a security fix.**",
        "Bumps [python](https://example.com) from 3.12-slim to 3.13-slim. This release includes the previously tagged commit.",
        "Bumps `python` dependency set from 3.12-slim to 3.13-slim.",
        "Bumps [python](https://example.com) in `/app` from 3.12-slim to 3.13-slim.",
        "Updates `python` from 3.12-slim to 3.13-slim",
    ],
)
def test_every_form_of_an_update(line: str) -> None:
    assert dependencies.updates([f"chore: bump\n\n{line}\n"], []) == [Update("python", "3.12-slim", "3.13-slim")]


def test_other_sentences_are_no_update() -> None:
    message = "Updates docs from old to new\nBumps the cargo group with 2 updates in the / directory:\n"
    assert dependencies.updates([message], []) == []


def test_nothing_to_say_without_dependencies() -> None:
    assert not dependencies.look_up(FakeGitHub(), ["feat: add a page"], [Change("a.py", "modified", lines=["R1 +x"])])


def test_names_outside_ascii_are_no_repository() -> None:
    link = "- [Release notes](https://github.com/ä/b/releases)"
    [update] = dependencies.updates([f"Updates `x` from 1.0.0 to 1.1.0\n{link}\n"], [])
    assert update.repo == ""
    assert dependencies.pins([Change("ci.yaml", "modified", lines=[f"R1 + uses: ä/b@{NEW} # v1.0.0"])]) == []


@pytest.mark.parametrize("error", [ValueError("x"), http.client.IncompleteRead(b""), AttributeError("x")])
def test_any_error_leaves_the_review_alone(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def fail(_: str) -> None:
        raise error

    fake = FakeGitHub()
    monkeypatch.setattr(fake, "get", fail)
    report = dependencies.look_up(fake, [SINGLE], [Change("ci.yaml", "modified", lines=[f"R1 + uses: a/b@{NEW} # v1.0.0"])])
    assert report.unknown == (f"a/b@222222222222 # v1.0.0 in ci.yaml: not checked ({type(error).__name__})",)
    assert report.texts == {}


def test_what_was_not_looked_up_is_said(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(dependencies, "MOST_REPOS", 0)
    dependencies.write(tmp_path / "dependencies", dependencies.look_up(FakeGitHub(), [SINGLE], []))
    assert "release notes not looked up" in (tmp_path / "dependencies/updates.txt").read_text(encoding="utf-8")
