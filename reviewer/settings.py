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
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, fields, replace
from typing import Any

from reviewer import command, related
from reviewer.github import HTTP_NOT_FOUND, Api, GitHubError
from reviewer.related import Entry

FILE = ".ai-code-review.yaml"
# May the App approve? BLOCKED: it takes approvals back and gives none, because nobody can say for sure
# what the settings are.
ON, OFF, BLOCKED = "on", "off", "blocked"
# Of the file, and of the JSON made from it: aliases and escapes can make that much longer, and a
# variable of the runner cannot be of any size.
LARGEST = 64 * 1024
MOST_MINUTES = 40
MOST_LINES = 1_000_000
LONGEST_NAME = 200
LONGEST_KEY = 50
MOST_PROBLEMS = 10
# For yq, which also reads the file of a pull request.
SECONDS = 20
MEMORY = 2 * 1024 * 1024 * 1024
# Most repositories have no such file, so only another one is missed.
DEFAULT_GUIDANCE = ".agents/skills/adversarial-review/SKILL.md"
DEFAULT_EXCLUDE = (
    "**/*.lock",
    "**/*.min.css",
    "**/*.min.js",
    "**/*.snap",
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


class Wrong(ValueError):
    """A value that cannot be used. The text says what it has to be."""


@dataclass(frozen=True)
class Settings:
    """What counts for one run. approve is ON, OFF or BLOCKED. problems is what is wrong in the file.
    is_fetched is false when GitHub did not give the file, which says nothing about it.
    """

    approve: str = OFF
    allowed_bots: tuple[str, ...] = ("dependabot[bot]",)
    effort: str = "medium"
    max_changed_lines: int = 4000
    timeout_minutes: int = 20
    strong_model: str = "opus"
    weak_model: str = "sonnet"
    full_review: str = "strong"
    incremental_review: str = "strong"
    exclude: tuple[str, ...] = DEFAULT_EXCLUDE
    guidance: tuple[str, ...] = (DEFAULT_GUIDANCE,)
    instructions: tuple[str, ...] = ()
    related: tuple[Entry, ...] = ()
    allow_private_related: bool = False
    problems: tuple[str, ...] = ()
    is_fetched: bool = True

    @property
    def basis(self) -> str:
        """Stands for the settings that decide what a review leaves out. A review counts only under the same."""
        return hashlib.sha256(json.dumps(self.exclude).encode()).hexdigest()[:16]

    def as_dict(self) -> dict[str, Any]:
        lists = {field.name: list(value) for field in fields(self) if isinstance(value := getattr(self, field.name), tuple)}
        return {**self.__dict__, **lists, "related": [entry.as_dict() for entry in self.related]}

    @classmethod
    def read(cls, data: dict[str, Any]) -> Settings:
        lists = {name: tuple(value) for name, value in data.items() if isinstance(value, list)}
        return cls(**{**data, **lists, "related": tuple(related.entries(data["related"])[0])})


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
    """The settings on the default branch."""
    try:
        found = api.get(f"contents/{FILE}")
    except GitHubError as error:
        if error.status == HTTP_NOT_FOUND:
            return Settings()
        return Settings(approve=BLOCKED, problems=(f"the file cannot be fetched ({error})",), is_fetched=False)
    if not isinstance(found, dict) or found.get("type") != "file":
        return _unreadable("it is no regular file")
    if found["size"] > LARGEST:
        return _unreadable(_TOO_LARGE)
    try:
        return parse(base64.b64decode(found["content"]))
    except (binascii.Error, KeyError, TypeError):
        return _unreadable("GitHub gave no content for it")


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
    return found if len(json.dumps(found.as_dict())) <= LARGEST else _unreadable(f"with its aliases resolved, {_TOO_LARGE}")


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


def _number(most: int) -> Read:
    def read(value: Any, _: Report) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= most:
            raise Wrong(f"it has to be a whole number from 1 to {most}")
        return value

    return read


def _named(form: re.Pattern[str], what: str) -> Read:
    def read(value: Any, _: Report) -> str:
        if not isinstance(value, str) or not form.fullmatch(value):
            raise Wrong(f"it has to be {what}")
        return value

    return read


def _path(value: Any, _: Report) -> str:
    """A file or a pattern for files. Git ends with an error for one outside the repository."""
    is_usable = isinstance(value, str) and value.strip() == value != "" and value.isprintable() and len(value) <= LONGEST_NAME
    if not is_usable or value[0] in "/!" or ".." in value.split("/"):
        raise Wrong(f"it has to be a path from the root of the repository, in quotes and with up to {LONGEST_NAME} characters")
    return str(value)


def _instruction(value: Any, _: Report) -> str:
    if not isinstance(value, dict) or set(value) != {"text"} or not related.is_text(value["text"]):
        raise Wrong("it needs text without control characters, and nothing else")
    return value["text"].strip()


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
        "exclude": ("exclude", _list(_path)),
        "guidance": ("guidance", _list(_path)),
        "instructions": ("instructions", _list(_instruction)),
        "related": ("related", _related),
        "allow-private-related": ("allow_private_related", _flag),
    },
    "review": {
        "effort": ("effort", _choice(*command.EFFORTS)),
        "max-changed-lines": ("max_changed_lines", _number(MOST_LINES)),
        "timeout-minutes": ("timeout_minutes", _number(MOST_MINUTES)),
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
    return found


def _shown(name: str) -> str:
    return name[:LONGEST_KEY] if name.isprintable() else "a name that cannot be shown"
