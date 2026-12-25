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
"""The settings file: what is in it, what is wrong in it, and that nothing wrong loosens anything."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import fields
from pathlib import Path
from typing import Any

import pytest

from fakes import FakeGitHub
from reviewer import cli, command, settings
from reviewer.github import GitHubError
from reviewer.related import Entry
from reviewer.settings import BLOCKED, DEFAULT_EXCLUDE, FILE, KEYS, OFF, ON, Scoped, Settings

ROOT = Path(__file__).resolve().parents[2]


def parse(data: Any) -> Settings:
    return settings.parse(json.dumps(data).encode())


def github(text: str) -> FakeGitHub:
    fake = FakeGitHub()
    fake.files[FILE] = text
    return fake


def test_whole_file() -> None:
    found = parse(
        {
            "approve": True,
            "allowed-bots": ["renovate[bot]"],
            "review": {"effort": "high", "max-changed-lines": 10, "timeout-minutes": 40, "pause-after": 3},
            "skip": {"labels": [" no-review"], "titles": ["WIP"]},
            "models": {"strong": "claude-opus-5-6", "weak": "haiku", "full": "weak", "incremental": "weak"},
            "exclude": ["a/**", {"path": "b/**", "approve": True}, "!**/*.snap"],
            "guidance": ["AGENTS.md", {"file": "UI.md", "paths": ["ui/**"]}],
            "instructions": [{"text": " Be kind.\n"}, {"text": "x", "paths": ["a", "b"]}],
            "related": [{"repo": "o/a", "why": "x"}],
            "allow-private-related": True,
        }
    )
    assert found == Settings(
        approve=ON,
        allowed_bots=("renovate[bot]",),
        effort="high",
        max_changed_lines=10,
        timeout_minutes=40,
        strong_model="claude-opus-5-6",
        weak_model="haiku",
        full_review="weak",
        incremental_review="weak",
        exclude=(*(pattern for pattern in DEFAULT_EXCLUDE if pattern != "**/*.snap"), "a/**", "b/**"),
        approvable=("b/**",),
        guidance=(Scoped("AGENTS.md"), Scoped("UI.md", ("ui/**",))),
        instructions=(Scoped("Be kind."), Scoped("x", ("a", "b"))),
        related=(Entry(("o/a",), "x"),),
        allow_private_related=True,
        skip_labels=("no-review",),
        skip_titles=("WIP",),
        pause_after=3,
    )
    assert Settings.read(json.loads(json.dumps(found.as_dict()))) == found


def test_no_file_and_an_empty_one_are_the_defaults() -> None:
    assert settings.fetch(FakeGitHub()) == settings.parse(b"null") == parse({}) == Settings()
    assert parse({"allowed-bots": [], "exclude": [], "guidance": []}) == Settings(allowed_bots=(), guidance=())


WRONG: dict[str, Any] = {
    "allowed-bots": ["*", "a,b", 1],
    "review": {"effort": "hgih", "max-changed-lines": 0, "timeout-minutes": 41, "pause-after": -1},
    "skip": {"labels": "x", "titles": ["", "a\nb", 1]},
    "models": {"strong": "opus --dangerously-skip-permissions", "weak": "-x", "full": "opus", "incremental": ""},
    "exclude": ["", "/etc", "a/../../b", "!**/*.py", "a\nb", 1, {"path": "a", "approve": "yes"}, {"approve": True}, {"path": "!**/*.lock"}],
    "guidance": "AGENTS.md",
    "instructions": [
        {"text": " "},
        "text",
        {"text": "a\0b"},
        {"text": "x", "paths": []},
        {"text": "x", "paths": ["a", "/b"]},
        {"text": "x" * 10_001},
    ],
    "related": [{"repo": "o/a"}, {"repo": "a/b", "why": "x\0"}],
    "allow-private-related": "true",
    "aprove": True,
}


def test_file_with_everything_wrong_is_the_defaults_without_approvals() -> None:
    found = parse({"approve": True, **WRONG})
    kept = {"allowed_bots", "exclude", "approve", "problems"}
    assert all(getattr(found, field.name) == field.default for field in fields(Settings) if field.name not in kept)
    # Of a list, each entry counts for itself.
    assert (found.approve, found.allowed_bots, found.exclude, found.approvable) == (BLOCKED, (), DEFAULT_EXCLUDE, ())
    assert len(found.problems) == settings.MOST_PROBLEMS + 1


@pytest.mark.parametrize("name", WRONG)
def test_any_mistake_blocks_approvals(name: str) -> None:
    found = parse({"approve": True, name: WRONG[name]})
    assert (found.approve, bool(found.problems)) == (BLOCKED, True)
    # Without a word about approvals, nobody can say whether they are on. A clear no is one.
    assert parse({name: WRONG[name]}).approve == BLOCKED
    assert parse({"approve": False, name: WRONG[name]}).approve == OFF


@pytest.mark.parametrize("value", ["true", "yes", "on", 1, None, [True], {}])
def test_only_true_is_a_yes(value: Any) -> None:
    found = parse({"approve": value})
    assert (found.approve, found.problems) == (BLOCKED, ("approve: it has to be true or false",))


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        (b"approve: true\n  x: [", "it is not one valid YAML document, or needs too much to read"),
        (b"[]", "it has no settings by name"),
        (b'{"approve": true, "approve": true}', "a key is there twice"),
        (b'{"review": {"effort": NaN}}', "NaN is no number"),
        (b" " * (settings.LARGEST + 1), "it is larger than 64 KB"),
    ],
)
def test_file_that_cannot_be_read(raw: bytes, why: str) -> None:
    assert settings.parse(raw) == Settings(approve=BLOCKED, problems=(f"the file cannot be read: {why}",))


def test_size_counts_as_json(yq: Path) -> None:
    raw = json.dumps({"instructions": [{"text": "é" * 6_000}] * 2}, ensure_ascii=False).encode()
    assert len(raw) < settings.LARGEST
    [problem] = settings.parse(raw).problems
    assert problem == "the file cannot be read: with its aliases resolved, it is larger than 64 KB"
    # What yq makes of it is not kept as a whole.
    yq.write_text("#!/bin/sh\nexec cat /dev/zero\n", encoding="utf-8")
    assert settings.parse(b"a").problems == (problem,)


def test_yq_that_fails_after_a_first_document(yq: Path) -> None:
    yq.write_text("#!/bin/sh\necho '{}'\nexit 1\n", encoding="utf-8")
    assert settings.parse(b"a").approve == BLOCKED


def test_yq_gets_no_token(yq: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GH_TOKEN", "secret-token")
    yq.write_text(f'#!/bin/sh\necho "$GH_TOKEN" > {tmp_path}/seen\necho "{{}}"\n', encoding="utf-8")
    assert settings.parse(b"a") == Settings()
    assert (tmp_path / "seen").read_text(encoding="utf-8") == "\n"


def test_file_that_github_does_not_give_is_no_missing_one() -> None:
    fake = github("{}")
    look = settings.Reader(fake)
    assert (look().approve, look.has_failed) == (OFF, False)
    fake.outage = 502
    found = look()
    assert (found.approve, found.is_fetched, look.has_failed) == (BLOCKED, False, True)
    fake.outage = 0
    # The run has to be repeated all the same.
    assert (look().approve, look.has_failed) == (OFF, True)


@pytest.mark.parametrize("answer", [[], {"type": "symlink"}, {"type": "file", "size": 10**6}, {"type": "file", "size": 1, "content": "x"}])
def test_something_else_than_a_file(monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    fake = FakeGitHub()
    monkeypatch.setattr(fake, "get", lambda path: answer)
    assert (settings.fetch(fake).approve, settings.fetch(fake).is_fetched) == (BLOCKED, True)


def test_basis_is_about_what_is_left_out() -> None:
    assert Settings().basis == Settings(approve=ON, effort="high", problems=("x",)).basis
    others = (Settings(exclude=DEFAULT_EXCLUDE[1:]), Settings(approvable=DEFAULT_EXCLUDE[:1]), Settings(generated=("a linguist-generated",)))
    assert len({Settings().basis, *(other.basis for other in others)}) == 1 + len(others)


ATTRIBUTES = "# linguist-generated\r\n*.txt text\r\n  api/** linguist-generated=true\r\napi/x -linguist-generated\r\n"


def test_generated_files_come_from_the_default_branch() -> None:
    fake = github('{"approve": true}')
    fake.files[settings.ATTRIBUTES] = ATTRIBUTES
    assert settings.fetch(fake) == Settings(approve=ON, generated=("api/** linguist-generated=true", "api/x -linguist-generated"))
    # An attribute can bring this one with it.
    fake.files[settings.ATTRIBUTES] = "[attr]made linguist-generated\na made\n"
    assert settings.fetch(fake).generated == ("[attr]made linguist-generated", "a made")


@pytest.mark.parametrize("text", ["#" * (settings.LARGEST + 1), f"{'x' * 63_000} linguist-generated"])
def test_attributes_that_cannot_be_used(text: str) -> None:
    fake = github('{"approve": true, "instructions": [{"text": "' + "x" * 2_000 + '"}]}')
    fake.files[settings.ATTRIBUTES] = text
    found = settings.fetch(fake)
    assert (found.approve, found.is_fetched, found.generated) == (BLOCKED, True, ())
    assert found.problems[0].startswith(".gitattributes: ")
    # Whoever wants no approvals gets no red check because of it.
    fake.files[FILE] = "{}"
    fake.files[settings.ATTRIBUTES] = "#" * (settings.LARGEST + 1)
    assert (settings.fetch(fake).approve, len(settings.fetch(fake).problems)) == (OFF, 1)


def test_attributes_that_github_does_not_give(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = github('{"approve": true}')
    get = fake.get

    def answer(path: str) -> Any:
        if path.endswith(settings.ATTRIBUTES):
            raise GitHubError(502, "x")
        return get(path)

    monkeypatch.setattr(fake, "get", answer)
    assert (settings.fetch(fake).approve, settings.fetch(fake).is_fetched) == (BLOCKED, False)


def test_same_pattern_twice() -> None:
    assert parse({"exclude": ["a", {"path": "a", "approve": True}]}).problems == ("exclude, entry 2: this pattern is there twice",)
    # One of the defaults can get its approval.
    assert parse({"exclude": [{"path": "**/*.lock", "approve": True}]}).approvable == ("**/*.lock",)


def test_step_passes_everything_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fake = github(json.dumps({"approve": True, "review": {"timeout-minutes": 5}}))
    monkeypatch.setattr(cli, "_api", lambda: fake)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    assert cli.main(["settings"]) == 0
    found = dict(line.split("=", 1) for line in (tmp_path / "output").read_text(encoding="utf-8").splitlines())
    assert (found["approve"], found["timeout-minutes"]) == ("on", "5")
    assert Settings.read(json.loads(found["settings"])) == Settings(approve=ON, timeout_minutes=5)
    fake.outage = 502
    assert cli.main(["settings"]) == 0
    assert "::warning file=.ai-code-review.yaml::the file cannot be fetched" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["gate", "start", "bundle", "publish", "reconcile"])
def test_job_without_settings_fails(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str) -> None:
    values = {"SETTINGS": "", "HAS_CHECKS": "true", "GITHUB_REPOSITORY": "o/r", "APP_SLUG": "app", "GH_TOKEN": "t", "PR": "7"}
    values["REQUEST"] = json.dumps({"trigger": "auto", "action": "opened", "pr": 7, "command": 0, "target": ""})
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    assert cli.main([name]) == 1
    assert "got no settings" in capsys.readouterr().out


def test_check_for_ci(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / "x.yaml"
    file.write_text('{"approve": true}', encoding="utf-8")
    assert cli.main(["check-settings", str(file)]) == 0
    file.write_text('{"aprove": true}', encoding="utf-8")
    assert cli.main(["check-settings", str(file)]) == 1
    assert f"::error file={file}::aprove: there is no such setting" in capsys.readouterr().out
    assert cli.main(["check-settings", str(tmp_path / "none")]) == 1


def test_check_with_another_yq_blames_no_file(yq: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / "x.yaml"
    file.write_text('{"approve": true}', encoding="utf-8")
    yq.write_text("#!/bin/sh\necho 'usage: yq [options] <jq filter>' >&2\nexit 1\n", encoding="utf-8")
    assert cli.main(["check-settings", str(file)]) == 1
    [line] = capsys.readouterr().out.splitlines()
    assert line.startswith("::error::Nothing was checked: this needs the yq of GitHub's runners")


def schema() -> dict[str, Any]:
    found: dict[str, Any] = json.loads((ROOT / "schema/settings.schema.json").read_text(encoding="utf-8"))
    return found


def resolved(item: dict[str, Any]) -> dict[str, Any]:
    name = item.get("$ref", "").rpartition("/")[2]
    return {**schema()["definitions"][name], **item} if name else item


def test_schema_says_the_same() -> None:
    top = schema()
    groups = {"": top, **{name: top["properties"][name] for name in KEYS if name}}
    known = {**Settings().as_dict(), "approve": False, "guidance": [item.content for item in Settings().guidance]}
    assert all(f"`{pattern}`" in top["properties"]["exclude"]["description"] for pattern in DEFAULT_EXCLUDE)
    for group, item in groups.items():
        assert item["additionalProperties"] is False
        names = set(item["properties"]) - (set(KEYS) if not group else set())
        assert names == set(KEYS[group])
        for name in names:
            field, read = KEYS[group][name]
            described = resolved(item["properties"][name])
            # Entries of exclude are added to the defaults, which its description has.
            assert described["default"] == ([] if name == "exclude" else known[field]), name
            assert "description" in described, name
            if "enum" in described:
                assert [read(value, print) for value in described["enum"]] == described["enum"]
            if "maximum" in described:
                assert [read(described[key], print) for key in ("minimum", "maximum")] == [described["minimum"], described["maximum"]]
                for value in (described["minimum"] - 1, described["maximum"] + 1):
                    with pytest.raises(settings.Wrong):
                        read(value, print)
    assert set(resolved({"$ref": "tier"})["enum"]) == set(command.TIERS)


def test_schema_has_the_same_forms() -> None:
    texts = ["opus", "opus[1m]", "a b", "-x", "a" * 100, "a" * 101, "renovate[bot]", "a.b", "a_b", "/a", "!a", "*", "", "x[bot]y"]
    forms = {settings.MODEL: schema()["definitions"]["model"]["pattern"], settings.BOT: schema()["properties"]["allowed-bots"]["items"]["pattern"]}
    for form, pattern in forms.items():
        assert [bool(form.fullmatch(text)) for text in texts] == [bool(re.search(pattern, text)) for text in texts]


@pytest.fixture
def real_yq(yq: Path) -> None:
    """The one on GitHub's runners. YQ names it on another machine."""
    others = [part for part in os.environ["PATH"].split(":") if part != str(yq.parent)]
    tool = os.environ.get("YQ") or shutil.which("yq", path=":".join(others))
    if not tool or "mikefarah" not in subprocess.run([tool, "--version"], capture_output=True, text=True, check=False).stdout:
        pytest.skip("the runners' yq is not here")
    yq.write_text(f'#!/bin/sh\nexec {tool} "$@"\n', encoding="utf-8")


@pytest.mark.usefixtures("real_yq")
def test_real_yaml() -> None:
    text = 'approve: true # yes\nexclude: &list\n  - "**/*.x"\nguidance: *list\n'
    assert settings.parse(text.encode()) == Settings(approve=ON, exclude=(*DEFAULT_EXCLUDE, "**/*.x"), guidance=(Scoped("**/*.x"),))
    assert settings.parse(b"") == settings.parse(b"# nothing\n") == Settings()
    for wrong in ("approve: yes", "exclude:\n  - **/a", "exclude:\n  - !**/a", "approve: true\napprove: true", "a: 1\n---\nb: 1", "- a"):
        assert settings.parse(wrong.encode()).approve == BLOCKED, wrong


@pytest.mark.usefixtures("real_yq")
def test_real_aliases_have_an_end() -> None:
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    lines += [f"a{number}: &a{number} [{', '.join([f'*a{number - 1}'] * 10)}]" for number in range(1, 9)]
    assert settings.parse("\n".join(lines).encode()).approve == BLOCKED


@pytest.mark.usefixtures("real_yq")
def test_example_has_the_defaults() -> None:
    assert settings.parse((ROOT / "examples/ai-code-review.yaml").read_bytes()) == Settings()
