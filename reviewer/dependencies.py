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
"""What a pull request says it updates, with the release notes, and whether pinned commits are what
their version comment says.

Dependabot names the source repository of every update in its commit message, whatever the ecosystem.
That message is text from the pull request like any other. It only decides which public repository on
GitHub is asked for its releases, and whatever comes back is data for the reviewer. Nothing here can
fail the review.
"""

from __future__ import annotations

import base64
import functools
import http.client
import itertools
import re
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from reviewer.diff import Change
from reviewer.github import HTTP_NOT_FOUND, PAGE, Api, GitHubError, quote

# The forms of Dependabot's message_builder.rb. A name without a link is only in the sentence of a single
# update, and a security update has more text after the version.
UPDATE = re.compile(
    r"^(?:Updates|Bumps) (?:`([^`\n]+)`|\[([^\]\n]+)\]\([^)\n]*\)|(?<=^Bumps )([^\s`\[]+))(?: dependency set| in \S+)?"
    r" from `?([^\s`]+)`? to `?([^\s`]+?)`?\.?(?: in \S+|(?<=\.) .*)?$",
    re.MULTILINE,
)
LINK = re.compile(r"^- \[[A-Z][a-z ]+\]\(https://github\.com/([\w-]+/[\w.-]+)/", re.MULTILINE | re.ASCII)
CHANGELOG = re.compile(r"^- \[Changelog\]\(https://github\.com/([\w-]+/[\w.-]+)/blob/([^/\s)]+)/([^\s)]+)\)", re.MULTILINE | re.ASCII)
# A line of a diff, as diff.py writes it. The number in "# 23 commits after v1.0.0" is no version.
PIN = re.compile(
    r"^([LR])\d+ ([+-])\s*(?:-\s+)?uses:\s*[\"']?([\w-]+/[\w.-]+)((?:/[^@\s\"']*)?)@([0-9a-f]{40})[\"']?(?:\s+#\s*(?!\d+ commits?\b)(v?\d\S*))?",
    re.ASCII,
)
# What comes before the number is empty or the name of a package: tokio-1.2.3, @scope/name@1.2.3.
TAG = re.compile(r"^(.*?)v?(\d+(?:\.\d+)+(?:[-._]?[A-Za-z]\S*|[-+]\S*)?)$")
VERSION = re.compile(r"^v?(\d+(?:\.\d+)*)(?:[-._]?([A-Za-z][^+]*))?", re.ASCII)
# Other suffixes say how it was built, such as -jre or -alpine, and do not order versions.
PRERELEASE = re.compile(r"^(?:alpha|beta|rc|pre|preview|dev|canary|next|nightly|snapshot|milestone|[abcm])(?![a-z])", re.IGNORECASE)


# A tag such as v4 or v4.1 may move, one with three numbers must not.
EXACT = re.compile(r"^v?\d+\.\d+\.\d+")
FULL = 3
MOST_REPOS = 30
MOST_PAGES = 5
MOST_PINS = 60
LONGEST = 30_000
LONGEST_TOTAL = 150_000
SECONDS = 120
CUT = "(cut here, the rest is missing)"
UNREAD = "(there are too many releases to read them all, so older ones are missing)"
# What cargo-dist adds to the notes: long tables that would take the place of older notes.
DOWNLOADS = re.compile(r"^## Install [^\n]+\s+### Install prebuilt binaries.*", re.MULTILINE | re.DOTALL)
# These only package another project, and have no release notes or nothing but a link: that project, and its
# changelog where it has no releases either.
PACKAGED: dict[str, tuple[str, tuple[str, str, str] | None]] = {
    "astral-sh/ruff-pre-commit": ("astral-sh/ruff", None),
    "pre-commit/mirrors-mypy": ("python/mypy", ("python/mypy", "master", "CHANGELOG.md")),
    "shellcheck-py/shellcheck-py": ("koalaman/shellcheck", None),
}
# Whatever goes wrong with an answer of GitHub.
ERRORS = (GitHubError, LookupError, TypeError, ValueError, AttributeError, http.client.HTTPException)


class Reader(Protocol):
    """The one thing the release notes need of the API."""

    def get(self, path: str) -> Any: ...


class _Once:
    """Asks the same question once: the packages of one repository share its releases."""

    def __init__(self, api: Reader) -> None:
        self.get = functools.cache(api.get)


@dataclass(frozen=True)
class Update:
    """One dependency that gets another version. repo is empty when nothing names it."""

    name: str
    old: str
    new: str
    repo: str = ""
    changelog: tuple[str, str, str] | None = None

    @property
    def source(self) -> tuple[str, str, str]:
        return self.repo, self.old, self.new


@dataclass(frozen=True)
class Pin:
    """An action the pull request pins to a commit. version is what its comment says."""

    path: str
    repo: str
    action: str
    commit: str
    version: str
    old: str = ""


@dataclass(frozen=True)
class Checked:
    """A pin with what GitHub says about it. is_wrong only when the version cannot have moved. is_unknown
    when there is a version, but not what it is.
    """

    pin: Pin
    result: str
    is_wrong: bool = False
    is_unknown: bool = False

    @property
    def line(self) -> str:
        version = f" # {self.pin.version}" if self.pin.version else ""
        return f"{self.pin.action}@{self.pin.commit[:12]}{version} in {self.pin.path}: {self.result}"


def updates(messages: list[str], pins: list[Pin]) -> list[Update]:
    """Every update the commit messages name, and those only the pins show. Each one once."""
    found: dict[tuple[str, str, str], Update] = {}
    for message in messages:
        matches = list(UPDATE.finditer(message))
        ends = [match.start() for match in matches[1:]] + [len(message)]
        for match, end in zip(matches, ends[: len(matches)], strict=True):
            block = message[match.end() : end]
            link, log = LINK.search(block), CHANGELOG.search(block)
            where = (log[1], log[2], log[3]) if log else None
            name = match[1] or match[2] or match[3]
            found[name, match[4], match[5]] = Update(name, match[4], match[5], _repo(link[1]) if link else "", where)
    known = {update.source for update in found.values()}
    for pin in pins:
        update = Update(pin.action, pin.old, pin.version, pin.repo)
        if pin.old and pin.version and pin.old != pin.version and not any(_is_same(update, source) for source in known):
            found[update.name, update.old, update.new] = update
    return list(found.values())


def _is_same(update: Update, source: tuple[str, str, str]) -> bool:
    return (update.repo, _number(update.old), _number(update.new)) == (source[0], _number(source[1]), _number(source[2]))


def _repo(name: str) -> str:
    """owner/name as GitHub writes it, or nothing for what cannot be one."""
    return "" if name.split("/")[1] in (".", "..") else name


def pins(changes: list[Change]) -> list[Pin]:
    """The actions whose pinned commit is new."""
    found = []
    for change in changes:
        lines = [match for line in change.lines if (match := PIN.match(line))]
        old = {match[3] + match[4]: (match[5], match[6] or "") for match in lines if match[2] == "-"}
        for match in lines:
            action, commit, version = match[3] + match[4], match[5], match[6] or ""
            before = old.get(action, ("", ""))
            if match[2] == "+" and _repo(match[3]) and before != (commit, version):
                found.append(Pin(change.path, match[3], action, commit, version, before[1]))
    return found


def check(api: Api, found: list[Pin], is_late: Callable[[], bool]) -> list[Checked]:
    """Asks GitHub which commit each version is. The same question is asked once."""
    answers: dict[tuple[str, str], str | None] = {}
    checked = []
    for pin in found:
        if not pin.version:
            checked.append(Checked(pin, "no version in a comment, so there is nothing to compare"))
            continue
        key = (pin.repo, pin.version)
        try:
            if key not in answers:
                if is_late() or len(answers) >= MOST_PINS:
                    checked.append(Checked(pin, "not checked, there are too many", is_unknown=True))
                    continue
                answers[key] = _commit(api, *key)
        except ERRORS as error:
            checked.append(Checked(pin, f"not checked ({type(error).__name__})", is_unknown=True))
            continue
        checked.append(_compared(pin, answers[key]))
    return checked


def are_sound(api: Api, changes: list[Change]) -> bool:
    """Whether every new pin was compared with its version and is right."""
    end = time.monotonic() + SECONDS
    return not any(item.is_wrong or item.is_unknown for item in check(api, pins(changes), lambda: time.monotonic() > end))


def _compared(pin: Pin, commit: str | None) -> Checked:
    is_exact = bool(EXACT.match(pin.version))
    if commit is None:
        return Checked(pin, f"{pin.repo} has no tag {pin.version}", is_unknown=True)
    if commit == pin.commit:
        return Checked(pin, "this is the commit of that tag")
    moved = "" if is_exact else ", but such a tag can move"
    return Checked(pin, f"the tag is another commit, {commit[:12]}{moved}", is_exact)


def _commit(api: Api, repo: str, version: str) -> str | None:
    """The commit of a tag, or None if there is no such tag. The comment may leave its v out, or add one."""
    number = version.removeprefix("v")
    target = _tag(api, repo, version) or _tag(api, repo, number if number != version else f"v{number}")
    if target is None:
        # A repository nobody can see looks the same, and then nothing is known about its tags.
        api.get(f"/repos/{repo}")
        return None
    if target["type"] == "tag":
        target = api.get(f"/repos/{repo}/git/tags/{target['sha']}")["object"]
    return str(target["sha"])


def _tag(api: Api, repo: str, name: str) -> dict[str, Any] | None:
    try:
        found: dict[str, Any] = api.get(f"/repos/{repo}/git/ref/tags/{quote(name)}")["object"]
    except GitHubError as error:
        if error.status == HTTP_NOT_FOUND:
            return None
        raise
    return found


def _number(version: str) -> tuple[int, ...]:
    match = VERSION.match(version)
    return tuple(int(part) for part in match[1].split(".")) if match else ()


def _order(version: str) -> tuple[Any, ...]:
    """Sorts versions: 1.2 is 1.2.0, and a prerelease comes before its version."""
    match = VERSION.match(version)
    if match is None:
        return ()
    number = _number(version)
    suffix = match[2] if match[2] and PRERELEASE.match(match[2]) else ""
    parts = [(0, int(part), "") if part.isdecimal() else (1, 0, part.lower()) for part in re.findall(r"[0-9]+|[A-Za-z]+", suffix)]
    return (*number, *[0] * (FULL - len(number))), not suffix, parts


def _is_between(version: str, old: str, new: str) -> bool:
    """Whether it comes after old, up to new. A short new version such as 5 stands for all of 5.x, and
    so does a short old one, unless the new one is in the same series.
    """
    number, first, last = _number(version), _number(old), _number(new)
    is_short = len(first) < FULL and last[: len(first)] != first
    is_after = number[: len(first)] > first if is_short else _order(version) > _order(old)
    is_up_to = number[: len(last)] <= last if len(last) < FULL else _order(version) <= _order(new)
    is_prerelease = not _order(version)[1]
    return is_after and is_up_to and (not is_prerelease or number[: len(last)] == last)


def notes(api: Reader, update: Update) -> str:
    """The notes of every release after the old version, up to the new one. Empty when there are none."""
    original = _original(update)
    if original and (text := _notes(api, original)):
        return f"These are the notes of {original.repo}, which {update.repo} packages.\n\n{text}"
    return _notes(api, update)


def _original(update: Update) -> Update | None:
    """The update of the project that this one packages. A fourth number counts the packages of one version."""
    if update.repo.lower() not in PACKAGED:
        return None
    repo, changelog = PACKAGED[update.repo.lower()]
    old, new = (".".join(str(part) for part in _number(version)[:FULL]) for version in (update.old, update.new))
    return Update(repo, old, new, repo, changelog)


def _notes(api: Reader, update: Update) -> str:
    if not update.repo or not _number(update.old) or not _number(update.new):
        return ""
    found, is_complete = _releases(api, update)
    bodies = [(item["tag_name"], DOWNLOADS.sub("", item["body"] or "").strip()) for item in found]
    texts = [f"## {name}\n\n{body}" for name, body in bodies if body]
    if not texts:
        return _from_changelog(api, update) or ("" if is_complete else UNREAD)
    return "\n\n".join(texts if is_complete else [*texts, UNREAD])


def _releases(api: Reader, update: Update) -> tuple[list[dict[str, Any]], bool]:
    """The releases between the versions, and whether all of them were read. The newest come first."""
    found: list[dict[str, Any]] = []
    for page in itertools.count(1):
        items = api.get(f"/repos/{update.repo}/releases?per_page={PAGE}&page={page}")
        found += [item for item in items if not item["draft"] and TAG.match(item["tag_name"])]
        own, is_certain = _own(found, update)
        # They are sorted by date, so an older version proves nothing: it can be a late fix. The same goes
        # for 4.3.1 when the old version is 4, so only 4.0.0 counts.
        is_reached = is_certain and any(_order(_version(item)) == _order(update.old) for item in own)
        if is_reached or len(items) < PAGE or page == MOST_PAGES:
            found = [item for item in own if _is_between(_version(item), update.old, update.new)]

            return found, is_reached or len(items) < PAGE

    raise AssertionError


def _own(releases: list[dict[str, Any]], update: Update) -> tuple[list[dict[str, Any]], bool]:
    """In a repository with several packages, only the releases of this one, if their tags say so.

    Also whether that is certain: tags without a name can be of something else, if others have one.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in releases:
        match = TAG.match(item["tag_name"])
        groups.setdefault(match[1].strip("-_@/") if match else "", []).append(item)
    names = (update.name.strip("@"), update.name.rsplit("/", maxsplit=1)[-1], update.repo.rsplit("/", maxsplit=1)[-1])
    name = next((name for name in names if name in groups), "")
    return groups.get(name, []), bool(name) or set(groups) == {""}


def _version(item: dict[str, Any]) -> str:
    match = TAG.match(item["tag_name"])
    return match[2] if match else ""


def _from_changelog(api: Reader, update: Update) -> str:
    """The part of the changelog above the old version, from the new one on."""
    if update.changelog is None or not _repo(update.changelog[0]):
        return ""
    repo, ref, path = update.changelog
    where = urllib.parse.quote(urllib.parse.unquote(path))
    if ".." in where.split("/"):
        return ""
    answer = api.get(f"/repos/{repo}/contents/{where}?ref={quote(urllib.parse.unquote(ref))}")
    if not isinstance(answer, dict) or answer.get("encoding") != "base64":
        return ""
    lines = base64.b64decode(answer["content"]).decode("utf-8", errors="replace").splitlines()
    start = _first(lines, update.new, update.old)
    if start is None:
        return ""
    rest = lines[start + 1 :]
    end = _first(rest, update.old, update.new)
    if end is None and _heading(lines[:start], update.old) is not None:
        # The new version is a part of the old one, so its notes end with that.
        level = len(lines[start]) - len(lines[start].lstrip("#"))
        end = next((index for index, line in enumerate(rest) if 0 < len(line) - len(line.lstrip("#")) < level), None)
    return "\n".join(lines[start:] if end is None else lines[start : start + 1 + end])


def _first(lines: list[str], version: str, other: str) -> int | None:
    """Where the notes of a version begin. Some have 2.4.1 below 2.4, as a part of it, and then they begin
    there, unless the other version is of the same series.
    """
    series = _number(version)[:2]
    names = [version] if series == _number(other)[:2] else [version, ".".join(str(part) for part in (*series, 0))]
    return min((found for name in names if (found := _heading(lines, name)) is not None), default=None)


def _heading(lines: list[str], version: str) -> int | None:
    """The first line with this version. Some write 2.5.0 as 2.5."""
    number = ".".join(str(part) for part in _number(version))
    for name in dict.fromkeys((number, number.removesuffix(".0"))):
        wanted = re.compile(rf"^(?:#|\[|v?\d).*?(?<![\d.]){re.escape(name)}(?![\d.])|^v?{re.escape(name)}(?![\d.])")
        found = next((index for index, line in enumerate(lines) if wanted.match(line)), None)
        if found is not None:
            return found
    return None


@dataclass(frozen=True)
class Report:
    """Everything that was found out. texts has the release notes of an update, empty when there
    are none, and nothing when they could not be read.
    """

    updates: list[Update]
    pins: list[Checked]
    texts: dict[Update, str]

    def __bool__(self) -> bool:
        return bool(self.updates or self.pins)

    @property
    def wrong(self) -> tuple[str, ...]:
        return tuple(item.line for item in self.pins if item.is_wrong)

    @property
    def gaps(self) -> tuple[str, ...]:
        """The updates whose release notes Claude does not get, or not in full."""
        named = {update: f"{update.name} {update.old} to {update.new}" for update in self.updates}
        states = {update: self.state(update) for update in self.updates}
        return tuple(f"{named[update]}: {state}" for update, state in states.items() if state)

    def state(self, update: Update) -> str:
        """What is missing. Never says that there are no notes when nobody has looked."""
        if self.texts.get(update):
            return "release notes incomplete" if self.texts[update].endswith((CUT, UNREAD)) else ""
        return "no release notes found" if update in self.texts or not update.repo else "release notes not looked up"

    @property
    def unknown(self) -> tuple[str, ...]:
        return tuple(item.line for item in self.pins if item.is_unknown)


def look_up(api: Api, messages: list[str], changes: list[Change]) -> Report:
    end = time.monotonic() + SECONDS

    def is_late() -> bool:
        return time.monotonic() > end

    found = pins(changes)
    checked = check(api, found, is_late)
    named = updates(messages, found)
    texts: dict[Update, str] = {}
    # Packages of one repository can have the same notes, which then count once, or each their own.
    cut: dict[tuple[tuple[str, str, str], str], str] = {}
    left = LONGEST_TOTAL
    tried: set[tuple[str, str, str]] = set()
    once = _Once(api)
    for update in named:
        if not update.repo:
            continue
        if is_late() or left <= 0 or len(tried | {update.source}) > MOST_REPOS:
            break
        tried.add(update.source)
        try:
            text = notes(once, update)
        except ERRORS as error:
            print(f"::warning::No release notes for a dependency: {type(error).__name__}")
            continue
        key = (update.source, text)
        if key not in cut:
            cut[key] = _cut(text, min(LONGEST, left))
            left -= len(cut[key])
        texts[update] = cut[key]
    return Report(named, checked, texts)


def _cut(text: str, longest: int) -> str:
    return text if len(text) <= longest else f"{text[:longest]}\n\n{CUT}"


def _where(update: Update, report: Report, files: dict[Update, str]) -> str:
    if update in files:
        return f"release notes in {files[update]}{', incomplete' if report.state(update) else ''}"
    return report.state(update)


def write(folder: Path, report: Report) -> None:
    """updates.txt lists everything, and each file next to it has the notes of one update, or of several with the same."""
    folder.mkdir()
    names: dict[tuple[tuple[str, str, str], str], str] = {}
    files: dict[Update, str] = {}
    for update, text in report.texts.items():
        if not text:
            continue
        key = (update.source, text)
        if key not in names:
            names[key] = f"{len(names) + 1:03}.txt"
            (folder / names[key]).write_text(f"{update.repo}, {update.old} to {update.new}\n\n{text}\n", encoding="utf-8")
        files[update] = names[key]
    lines = ["# Updated dependencies", ""]
    for update in report.updates:
        where = _where(update, report, files)
        lines.append(f"- {update.name}: {update.old} to {update.new}, {update.repo or 'no known repository'}, {where}")
    lines += ["", "# GitHub Actions pinned to a commit, compared with the tag in their comment", ""]
    lines += [f"- {item.line}" for item in report.pins] or ["(none)"]
    (folder / "updates.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
