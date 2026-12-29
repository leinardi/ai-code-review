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
"""The settings of a repository, from one file in the root of its default branch.

A mistake in the file never loosens anything: what is wrong is not used, and nothing is approved until
the file is repaired. The file of a pull request is only ever checked, never used.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields, replace
from typing import Any

from reviewer import command, related
from reviewer.github import HTTP_NOT_FOUND, Api, GitHubError
from reviewer.related import Entry
from reviewer.skipping import Skip

FILE = ".ai-code-review.yaml"
# Says which files are generated, in its own way. Only the one in the root counts.
ATTRIBUTES = ".gitattributes"
GENERATED = "linguist-generated"
FILES = (FILE, ATTRIBUTES)
# May the App approve? BLOCKED: it takes approvals back and gives none, because nobody can say for sure
# what the settings are.
ON, OFF, BLOCKED = "on", "off", "blocked"
# Of the file, and of the JSON made from it: aliases and escapes can make that much longer, and a
# variable of the runner cannot be of any size.
LARGEST = 64 * 1024
MOST_MINUTES = 40
MOST_LINES = 1_000_000
MOST_ROUNDS = 1000
LONGEST_NAME = 200
LONGEST_WORD = 100
LONGEST_KEY = 50
MOST_PROBLEMS = 10
# For all that apply to a pull request together, so a single one cannot be longer either.
LONGEST_INSTRUCTIONS = 10_000
# For yq, which also reads the file of a pull request.
SECONDS = 20
MEMORY = 2 * 1024 * 1024 * 1024
# Most repositories have no such file, so only another one is missed.
DEFAULT_GUIDANCE = ".agents/skills/adversarial-review/SKILL.md"
DEFAULT_EXCLUDE = (
    "**/*.generated.*",
    "**/*.lock",
    "**/*.map",
    "**/*.min.css",
    "**/*.min.js",
    "**/*.snap",
    "**/.terraform.lock.hcl",
    "**/__generated__/**",
    "**/dist/**",
    "**/go.sum",
    "**/npm-shrinkwrap.json",
    "**/package-lock.json",
    "**/pnpm-lock.yaml",
    "**/node_modules/**",
    "**/vendor/**",
)
# Both become arguments of a program. review/action.yaml takes no other characters in a model.
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")
BOT = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,98}(?:\[bot\])?", re.ASCII)


SCOPED = ("guidance", "instructions")


class Wrong(ValueError):
    """A value that cannot be used. The text says what it has to be."""


@dataclass(frozen=True)
class Scoped:
    """A file with review rules, or the text of an instruction. It is only for a change to files that match
    one of paths, and without any for every change.
    """

    content: str
    paths: tuple[str, ...] = ()

    @classmethod
    def read(cls, data: dict[str, Any]) -> Scoped:
        return cls(data["content"], tuple(data["paths"]))


@dataclass(frozen=True)
class Settings:
    """What counts for one run. approve is ON, OFF or BLOCKED. problems is what is wrong in the file.
    is_fetched is false when GitHub did not give the file, which says nothing about it.

    exclude has the patterns of the files that are not reviewed, and approvable those of them that need no
    review at all. generated has the lines of .gitattributes about generated files, which are left out too.
    """

    approve: str = OFF
    allowed_bots: tuple[str, ...] = ("dependabot[bot]", "herdquay-bot[bot]")
    effort: str = "medium"
    max_changed_lines: int = 4000
    timeout_minutes: int = 20
    strong_model: str = "opus"
    weak_model: str = "sonnet"
    full_review: str = "strong"
    incremental_review: str = "strong"
    exclude: tuple[str, ...] = DEFAULT_EXCLUDE
    approvable: tuple[str, ...] = ()
    generated: tuple[str, ...] = ()
    guidance: tuple[Scoped, ...] = (Scoped(DEFAULT_GUIDANCE),)
    instructions: tuple[Scoped, ...] = ()
    related: tuple[Entry, ...] = ()
    allow_private_related: bool = False
    skip_labels: tuple[str, ...] = ()
    skip_titles: tuple[str, ...] = ()
    pause_after: int = 0
    problems: tuple[str, ...] = ()
    is_fetched: bool = True

    @property
    def skip(self) -> Skip:
        return Skip(self.skip_labels, self.skip_titles)

    @property
    def basis(self) -> str:
        """Stands for the settings that decide what a review leaves out. A review counts only under the same."""
        return hashlib.sha256(json.dumps([self.exclude, self.approvable, self.generated]).encode()).hexdigest()[:16]

    def as_dict(self) -> dict[str, Any]:
        lists = {field.name: list(value) for field in fields(self) if isinstance(value := getattr(self, field.name), tuple)}
        scoped = {name: [asdict(item) for item in getattr(self, name)] for name in SCOPED}
        return {**self.__dict__, **lists, **scoped, "related": [entry.as_dict() for entry in self.related]}

    @classmethod
    def read(cls, data: dict[str, Any]) -> Settings:
        lists = {name: tuple(value) for name, value in data.items() if isinstance(value, list)}
        scoped = {name: tuple(Scoped.read(item) for item in data[name]) for name in SCOPED}
        return cls(**{**data, **lists, **scoped, "related": tuple(related.entries(data["related"])[0])})


class Reader:
    """Reads the settings as they are now. has_failed: at least once, GitHub did not give them."""

    def __init__(self, api: Api) -> None:
        self._api = api
        self.has_failed = False

    def __call__(self) -> Settings:
        found = fetch(self._api)
        self.has_failed |= not found.is_fetched
        return found


def fetch(api: Api) -> Settings:
    """The settings on the default branch, with what it says about generated files."""
    try:
        try:
            raw = _content(api, FILE)
            found = Settings() if raw is None else parse(raw)
        except Wrong as error:
            found = _unreadable(str(error))
        return _with_generated(found, api)
    except GitHubError as error:
        return Settings(approve=BLOCKED, problems=(f"the file cannot be fetched ({error})",), is_fetched=False)


def _content(api: Api, name: str) -> bytes | None:
    """A file of the default branch, or None if there is none."""
    try:
        found = api.get(f"contents/{name}")
    except GitHubError as error:
        if error.status == HTTP_NOT_FOUND:
            return None
        raise
    if not isinstance(found, dict) or found.get("type") != "file":
        raise Wrong("it is no regular file")
    if found["size"] > LARGEST:
        raise Wrong(_TOO_LARGE)
    try:
        return base64.b64decode(found["content"])
    except (binascii.Error, KeyError, TypeError):
        raise Wrong("GitHub gave no content for it") from None


def _with_generated(known: Settings, api: Api) -> Settings:
    try:
        found = replace(known, generated=generated_lines(_content(api, ATTRIBUTES) or b""))
        if _is_too_large(found):
            raise Wrong(f"with the settings, {_TOO_LARGE}")
    except Wrong as error:
        # Whether the App may approve is known, and what is generated is not.
        state = OFF if known.approve == OFF else BLOCKED
        return replace(known, approve=state, problems=(*known.problems, f"{ATTRIBUTES}: {error}"))
    return found


def _is_too_large(known: Settings) -> bool:
    return len(json.dumps(known.as_dict())) > LARGEST


def generated_lines(raw: bytes) -> tuple[str, ...]:
    """The lines of .gitattributes that decide which files are generated."""
    lines = [line.strip() for line in raw.removeprefix(codecs.BOM_UTF8).split(b"\n")]
    mark = GENERATED.encode()
    # Such an attribute can be set by another one, and then any line can be about it.
    is_any = any(line.startswith(b"[attr]") and mark in line for line in lines)
    try:
        return tuple(line.decode() for line in lines if line and (is_any or mark in line) and not line.startswith(b"#"))
    except UnicodeDecodeError:
        raise Wrong(f"a line about {GENERATED} is not UTF-8") from None


def are_too_large(file: bytes, attributes: bytes) -> bool:
    """Whether both of the FILES are fine, and too much together."""
    try:
        return _is_too_large(replace(parse(file), generated=generated_lines(attributes)))
    except Wrong:
        return False


def mistakes(name: str, raw: bytes) -> tuple[str, ...]:
    """What would be wrong with this version of one of the FILES on the default branch."""
    if name == FILE:
        return parse(raw).problems
    try:
        generated_lines(raw)
    except Wrong as error:
        return (f"{name}: {error}",)
    return ()


_TOO_LARGE = f"it is larger than {LARGEST // 1024} KB"
_NOT_YAML = "it is not one valid YAML document, or needs too much to read"


def _unreadable(why: str) -> Settings:
    return Settings(approve=BLOCKED, problems=(f"the file cannot be read: {why}",))


def parse(raw: bytes) -> Settings:
    """The settings in this file, with the default for everything that is wrong or missing."""
    if len(raw) > LARGEST:
        return _unreadable(_TOO_LARGE)
    try:
        data = from_yaml(raw)
    except ValueError as error:
        return _unreadable(str(error))
    if data is None:
        return Settings()
    if not isinstance(data, dict):
        return _unreadable("it has no settings by name")
    problems: list[str] = []
    values = _values(data, problems)
    wanted = values.pop("approve", None)
    # A clear no is one, whatever else is wrong.
    state = OFF if wanted is False or (wanted is None and not problems) else ON if wanted and not problems else BLOCKED
    more = [f"and {len(problems) - MOST_PROBLEMS} more"] if len(problems) > MOST_PROBLEMS else []
    found = replace(Settings(**values), approve=state, problems=(*problems[:MOST_PROBLEMS], *more))
    return _unreadable(f"with its aliases resolved, {_TOO_LARGE}") if _is_too_large(found) else found


def from_yaml(raw: bytes) -> Any:
    """YAML as Python has it from JSON. The text can come from a pull request, so yq gets no token, and
    little of everything else.
    """
    limits = ["prlimit", f"--as={MEMORY}", f"--cpu={SECONDS}", "--"]
    with tempfile.TemporaryFile() as file:
        file.write(raw)
        file.seek(0)
        # The runner's own yq: Python has nothing for YAML.
        command_line = [*limits, "yq", "-o=json", ".", "-"]
        env = {"PATH": os.environ["PATH"], "HOME": "/nonexistent"}
        with subprocess.Popen(command_line, stdin=file, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env) as process:
            assert process.stdout is not None
            timer = threading.Timer(SECONDS, process.kill)
            timer.start()
            try:
                # Indented, so it can be longer than what comes out of it.
                output = process.stdout.read(LARGEST * 8 + 1)
                if len(output) > LARGEST * 8:
                    raise ValueError(f"with its aliases resolved, {_TOO_LARGE}")
                # It prints what comes before a mistake, too.
                has_failed = process.wait() != 0
            finally:
                timer.cancel()
                process.kill()
    if has_failed:
        raise ValueError(_NOT_YAML)
    try:
        return json.loads(output, object_pairs_hook=_unique, parse_constant=_no_number)
    except Wrong:
        raise
    except (ValueError, RecursionError):
        raise ValueError(_NOT_YAML) from None


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) < len(pairs):
        raise Wrong("a key is there twice")
    return found


def _no_number(name: str) -> None:
    raise Wrong(f"{name} is no number")


# Reads one value. The function it gets is told what is wrong with single entries of a list, which are
# then left out.
Report = Callable[[str], None]
Read = Callable[[Any, Report], Any]


def _flag(value: Any, _: Report) -> bool:
    if not isinstance(value, bool):
        raise Wrong("it has to be true or false")
    return value


def _choice(*values: str) -> Read:
    def read(value: Any, _: Report) -> str:
        if value not in values:
            *others, last = values
            raise Wrong(f"it has to be {', '.join(others)} or {last}")
        return str(value)

    return read


def _number(most: int, least: int = 1) -> Read:
    def read(value: Any, _: Report) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or not least <= value <= most:
            raise Wrong(f"it has to be a whole number from {least} to {most}")
        return value

    return read


def _named(form: re.Pattern[str], what: str) -> Read:
    def read(value: Any, _: Report) -> str:
        if not isinstance(value, str) or not form.fullmatch(value):
            raise Wrong(f"it has to be {what}")
        return value

    return read


def _word(value: Any, _: Report) -> str:
    if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > LONGEST_WORD:
        raise Wrong(f"it has to be a text of up to {LONGEST_WORD} characters")
    return value.strip()


def _path(value: Any, _: Report) -> str:
    """A file or a pattern for files. Git ends with an error for one outside the repository."""
    is_usable = isinstance(value, str) and value.strip() == value != "" and value.isprintable() and len(value) <= LONGEST_NAME
    if not is_usable or value[0] in "/!" or ".." in value.split("/"):
        raise Wrong(f"it has to be a path from the root of the repository, in quotes and with up to {LONGEST_NAME} characters")
    return str(value)


def _paths(value: dict[str, Any], report: Report) -> tuple[str, ...]:
    """With a wrong one, nobody knows what the whole entry is for."""
    if "paths" not in value:
        return ()
    if not (given := _items(value["paths"])):
        raise Wrong("paths needs at least one")
    return tuple(_path(item, report) for item in given)


def _guidance(value: Any, report: Report) -> Scoped:
    if not isinstance(value, dict):
        return Scoped(_path(value, report))
    if not {"file"} <= set(value) <= {"file", "paths"}:
        raise Wrong("it needs file, and may have paths")
    return Scoped(_path(value["file"], report), _paths(value, report))


def _instruction(value: Any, report: Report) -> Scoped:
    if not isinstance(value, dict) or not {"text"} <= set(value) <= {"text", "paths"} or not related.is_text(value["text"]):
        raise Wrong("it needs text without control characters, and may have paths")
    if len(value["text"]) > LONGEST_INSTRUCTIONS:
        raise Wrong(f"its text is longer than {LONGEST_INSTRUCTIONS} characters")
    return Scoped(value["text"].strip(), _paths(value, report))


def _exclude(value: Any, report: Report) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The patterns, together with the defaults, and those of them that need no review."""
    given: dict[str, bool] = {}
    removed = set()
    for number, item in enumerate(_items(value), 1):
        try:
            if isinstance(item, str) and item.startswith("!"):
                if item[1:] not in DEFAULT_EXCLUDE:
                    raise Wrong("after the ! comes one of the defaults, exactly as it is there")
                removed.add(item[1:])
                continue
            if isinstance(item, dict) and not {"path"} <= set(item) <= {"path", "approve"}:
                raise Wrong("it needs path, and may have approve")
            path, is_approvable = (item["path"], _flag(item.get("approve", False), report)) if isinstance(item, dict) else (item, False)
            if _path(path, report) in given:
                raise Wrong("this pattern is there twice")
            given[path] = is_approvable
        except Wrong as error:
            report(f"entry {number}: {error}")
    kept = [pattern for pattern in DEFAULT_EXCLUDE if pattern not in removed and pattern not in given]
    return (*kept, *given), tuple(pattern for pattern, is_approvable in given.items() if is_approvable)


def _items(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise Wrong("it has to be a list")
    return value


def _list(read_one: Read) -> Read:
    def read(value: Any, report: Report) -> tuple[Any, ...]:
        found = []
        for number, item in enumerate(_items(value), 1):
            try:
                found.append(read_one(item, report))
            except Wrong as error:
                report(f"entry {number}: {error}")
        return tuple(found)

    return read


def _related(value: Any, report: Report) -> tuple[Entry, ...]:
    found, problems = related.entries(_items(value))
    for problem in problems:
        report(problem)
    return tuple(found)


_MODEL = _named(MODEL, "the name of a model")
_TIER = _choice(*command.TIERS)
# What can be in the file: the names, the field of Settings each one sets, and how it is read. The group
# without a name is the file itself. schema/settings.schema.json says the same for editors.
KEYS: dict[str, dict[str, tuple[str, Read]]] = {
    "": {
        "approve": ("approve", _flag),
        "allowed-bots": ("allowed_bots", _list(_named(BOT, "the login of a bot"))),
        "exclude": ("exclude", _exclude),
        "guidance": ("guidance", _list(_guidance)),
        "instructions": ("instructions", _list(_instruction)),
        "related": ("related", _related),
        "allow-private-related": ("allow_private_related", _flag),
    },
    "review": {
        "effort": ("effort", _choice(*command.EFFORTS)),
        "max-changed-lines": ("max_changed_lines", _number(MOST_LINES)),
        "timeout-minutes": ("timeout_minutes", _number(MOST_MINUTES)),
        "pause-after": ("pause_after", _number(MOST_ROUNDS, 0)),
    },
    "skip": {
        "labels": ("skip_labels", _list(_word)),
        "titles": ("skip_titles", _list(_word)),
    },
    "models": {
        "strong": ("strong_model", _MODEL),
        "weak": ("weak_model", _MODEL),
        "full": ("full_review", _TIER),
        "incremental": ("incremental_review", _TIER),
    },
}


def _values(data: dict[str, Any], problems: list[str]) -> dict[str, Any]:
    """The fields the file sets. What cannot be used goes into problems instead."""
    found: dict[str, Any] = {}
    groups = {name: data[name] for name in KEYS if name and name in data}
    for group, content in {"": {name: value for name, value in data.items() if name not in groups}, **groups}.items():
        if not isinstance(content, dict):
            problems.append(f"{group}: it has to have settings by name")
            continue
        for name, value in content.items():
            where = _shown(f"{group}.{name}" if group else name)
            if name not in KEYS[group]:
                problems.append(f"{where}: there is no such setting")
                continue
            field, read = KEYS[group][name]
            entries: list[str] = []
            try:
                found[field] = read(value, entries.append)
            except Wrong as error:
                problems.append(f"{where}: {error}")
            problems += [f"{where}, {text}" for text in entries]
    if "exclude" in found:
        found["exclude"], found["approvable"] = found["exclude"]
    return found


def _shown(name: str) -> str:
    return name[:LONGEST_KEY] if name.isprintable() else "a name that cannot be shown"
