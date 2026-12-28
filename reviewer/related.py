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
"""Copies of other repositories the reviewed one works with, and the pull requests it waits for.

The list comes from the default branch. A pull request can only name pull requests of repositories in
that list. Nothing here can fail the review: whatever cannot be read is left out, and said.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
import urllib.parse
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, TypeGuard

from reviewer import staging
from reviewer.diff import Git
from reviewer.github import Api, GitHubError

NAME = re.compile(r"[\w-]+/(?!\.{1,2}$)[\w.-]+", re.ASCII)
DEPENDS = re.compile(r"^[ \t]*(?:[-*][ \t]+)?Depends-On:(.*)$", re.IGNORECASE | re.MULTILINE)
# repo#6, owner/repo#6, or the address of the pull request.
PULL = re.compile(r"(?<![\w./-])(?:https://github\.com/([\w-]+/[\w.-]+)/pull/|((?:[\w-]+/)?[\w.-]+)#)([1-9]\d{0,9})\b", re.ASCII)
# Code is kept: a comment in it is none.
COMMENT = re.compile(r"(```.*?```|(`+)[^\n]*?\2)|<!--.*?(?:-->|\Z)", re.DOTALL)
# A tag, which can come from the pull request. It is only ever used as refs/tags/<version>.
VERSION = re.compile(r"(?!.*\.\.)[A-Za-z0-9@][\w.+/@-]{0,99}", re.ASCII)
COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# A tag that moves on with each release: v1, v1.2 or name-v1. What comes before the number has no
# number of its own, so that v1.2.3-4 and 2024-12-01 are none.
FLOATING = re.compile(r"(?:(?!v?\d)(?:(?![-_/@]v?\d).)+[-_/@])?v?\d{1,3}(?:\.\d{1,3})?|latest|stable|nightly", re.ASCII | re.IGNORECASE)
KEYS = {"repo", "repos", "why", "clone"}
EAGER, ON_DEMAND = "eager", "on-demand"
MOST = 50
MOST_WANTED = 5
# Of the files a pull request changes. GitHub gives this many at once.
MOST_FILES = 100
LONGEST_LINE = 100
LONGEST_WHY = 1000
# For one git command, for all copies that are made before Claude starts, and for all that it asks for.
SECONDS = 60
SECONDS_ALL = 180
# For all copies that Claude asks for, with what git needs to make the next one.
SPACE = 1024 * 1024 * 1024
MOST_VERSIONS = 10
FOLDER = "related"
# What a copy that fails can raise: git, the disk, and an answer of git that makes no sense.
ERRORS = (OSError, subprocess.SubprocessError, ValueError)


@dataclass(frozen=True)
class Entry:
    """One entry of the list: a repository, or a group with the same reason."""

    repos: tuple[str, ...]
    why: str
    is_eager: bool = True

    def as_dict(self) -> dict[str, Any]:
        """As it is written in the settings."""
        return {"repos": list(self.repos), "why": self.why, "clone": EAGER if self.is_eager else ON_DEMAND}


@dataclass(frozen=True)
class Access:
    """A token, and the API as it sees it."""

    api: Api
    token: str


class OtherCommit(ValueError):
    """The tag is another commit than the expected one."""

    def __init__(self, commit: str) -> None:
        super().__init__(f"it is commit {commit}")
        self.commit = commit


@dataclass(frozen=True)
class Source:
    """Where a copy comes from. commit is HEAD for the default branch, and does not count with a version,
    which is a tag.
    """

    name: str
    url: str
    token: str
    commit: str = "HEAD"
    version: str = ""

    @property
    def ref(self) -> str:
        """What git fetches. With the full name of a tag, it can be neither a commit nor a branch."""
        return f"refs/tags/{self.version}" if self.version else self.commit

    @property
    def folder(self) -> str:
        """Where the copy is in the data folder, under a name no tool takes for configuration."""
        return f"{FOLDER}/{staging.inert(self.name)}{self._suffix}"

    @property
    def omitted(self) -> str:
        """The file that lists what the copy does not have. No account on GitHub has an underscore."""
        return f"{FOLDER}/_omitted/{self.name.replace('/', '--')}{self._suffix}.txt"

    @property
    def _suffix(self) -> str:
        """No repository on GitHub has an @ in its name, so this one is of a version."""
        return f"@{urllib.parse.quote(self.version, safe='@+')}" if self.version else ""


@dataclass(frozen=True)
class Copy:
    """A copy that was made. commit is empty when it was there before. size is what it needs on the disk."""

    place: Path
    commit: str = ""
    size: int = 0


@dataclass
class Budget:
    """What the copies that Claude asks for may still cost. ends is on the clock of the system, because
    another process sets it.
    """

    seconds: float = SECONDS_ALL
    ends: float = math.inf
    space: int = SPACE
    versions: int = MOST_VERSIONS

    @classmethod
    def of_review(cls, minutes: float) -> Budget:
        """For a review that starts now: a quarter of its time at most, and nothing in its last quarter."""
        seconds = minutes * 60
        return cls(min(SECONDS_ALL, seconds / 4), time.time() + seconds * 3 / 4)

    @property
    def left(self) -> float:
        return min(self.seconds, self.ends - time.time())


@dataclass(frozen=True)
class Repo:
    """A related repository that can be read. pull is the unmerged pull request the copy has, if any, and
    missing are others that this change also depends on, but that it does not have. changes are the
    files that pull changes.
    """

    source: Source
    why: str
    is_eager: bool
    is_private: bool
    pull: int = 0
    missing: tuple[int, ...] = ()
    changes: tuple[str, ...] = ()

    @property
    def listing(self) -> str:
        """The file with the changes, next to the copies."""
        return f"{FOLDER}/_pulls/{self.source.name.replace('/', '--')}.txt"


@dataclass(frozen=True)
class Found:
    """What this run can use. unmerged are the open pull requests the change depends on, and unused what
    it names besides, each with the reason why it has no effect.
    """

    repos: tuple[Repo, ...] = ()
    unmerged: tuple[str, ...] = ()
    unused: tuple[str, ...] = ()


def _warn(text: str) -> None:
    print(f"::warning::Related repositories: {text}")


def entries(items: list[Any]) -> tuple[list[Entry], list[str]]:
    """The entries of the list in the settings, and what is wrong with those that are left out."""
    found: list[Entry] = []
    problems: list[str] = []
    left = MOST
    for number, item in enumerate(items, 1):
        try:
            entry = _entry(item)
        except ValueError as error:
            problems.append(f"entry {number}: {error}")
            continue
        if len(entry.repos) > left:
            problems.append(f"entry {number} and those after it: more than {MOST} repositories")
            break
        left -= len(entry.repos)
        found.append(entry)
    return found, problems


def is_text(value: Any) -> TypeGuard[str]:
    """Whether this can be a part of the prompt. That passes through a variable, which cannot hold every
    character.
    """
    if not isinstance(value, str) or not value.strip():
        return False
    return not any(unicodedata.category(character) in ("Cc", "Cs") and character not in "\n\t" for character in value)


def _entry(item: Any) -> Entry:
    if not isinstance(item, dict) or set(item) - KEYS or ("repo" in item) == ("repos" in item):
        raise ValueError("it needs repo or repos, and why, and may have clone")
    repos = [item["repo"]] if "repo" in item else item["repos"]
    if not isinstance(repos, list) or not repos or not all(isinstance(repo, str) and NAME.fullmatch(repo) for repo in repos):
        raise ValueError("a repository is written as owner/name")
    why = item.get("why")
    if not is_text(why):
        raise ValueError("it does not say why, as text without control characters")
    clone = item.get("clone", EAGER)
    if clone not in (EAGER, ON_DEMAND):
        raise ValueError(f"clone is {EAGER} or {ON_DEMAND}")
    return Entry(tuple(repos), " ".join(why.split())[:LONGEST_WHY], clone == EAGER)


@dataclass(frozen=True)
class Wanted:
    """What the "Depends-On:" lines name: pull requests, and lines that name none."""

    pulls: tuple[tuple[str, int], ...] = ()
    others: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.pulls or self.others)


def depends(description: str) -> Wanted:
    pulls: dict[tuple[str, int], None] = {}
    others: list[str] = []
    for line in DEPENDS.findall(COMMENT.sub(lambda match: match[1] or "", description)):
        named = [(match[1] or match[2], int(match[3])) for match in PULL.finditer(line)]
        pulls |= dict.fromkeys(named)
        if not named:
            others.append(line.strip()[:LONGEST_LINE])
    return Wanted(tuple(pulls), tuple(others[:MOST_WANTED]))


def look_up(access: list[Access], listed: list[Entry], wanted: Wanted, server: str, *, may_private: bool) -> Found:
    """Asks GitHub about every repository in the list, and about the pull requests that are named.

    may_private: private repositories can be used. Without it, one is left out and only its number in
    the list is logged.
    """
    known: dict[str, Repo | None] = {}
    for number, entry in enumerate(listed, 1):
        for name in entry.repos:
            if name.lower() not in known:
                known[name.lower()] = _usable(_repo(access, name, entry, server), number, may_private=may_private)
    apis = {item.token: item.api for item in access}
    unmerged: list[str] = []
    unused = [f"{line or '(empty)'}: this names no pull request" for line in wanted.others]
    for name, number in wanted.pulls[:MOST_WANTED]:
        try:
            key = _key(name, list(known))
            repo = known[key]
            if repo is None:
                raise ValueError("its repository cannot be read here")
            if number in (repo.pull, *repo.missing):
                # The same one, written in another way.
                continue
            known[key] = _with_pull(apis[repo.source.token], repo, number)
        except ValueError as error:
            unused.append(f"{name}#{number}: {error}")
            continue
        if known[key] is not repo:
            unmerged.append(f"{name}#{number}")
    if len(wanted.pulls) > MOST_WANTED:
        unused.append(f"{len(wanted.pulls) - MOST_WANTED} more: only the first {MOST_WANTED} are used")
    return Found(tuple(repo for repo in known.values() if repo), tuple(unmerged), tuple(unused))


def _key(name: str, known: list[str]) -> str:
    """The repository in the list that a name with or without its owner means."""
    found = [key for key in known if name.lower() in (key, key.split("/")[1])]
    if not found:
        raise ValueError("its repository is not in the list of related ones")
    if len(found) > 1:
        raise ValueError("several related repositories have this name, so write it as owner/name")
    return found[0]


def _repo(access: list[Access], name: str, entry: Entry, server: str) -> Repo | None:
    """The repository with the first token that can read it."""
    for item in access:
        try:
            # Whatever does not say that it is public counts as private.
            is_private = item.api.get(f"/repos/{name}").get("private") is not False
        except (GitHubError, AttributeError, ValueError):
            continue
        return Repo(Source(name, f"{server}/{name}", item.token), entry.why, entry.is_eager, is_private)
    return None


def _usable(repo: Repo | None, number: int, *, may_private: bool) -> Repo | None:
    if repo is None:
        _warn(f"one of entry {number} cannot be read")
    elif repo.is_private and not may_private:
        _warn(f"one of entry {number} is private and this repository is not, so it is left out")
        return None
    return repo


def _with_pull(api: Api, repo: Repo, number: int) -> Repo:
    """The repository at the head of this pull request while it is open. A merged one changes nothing."""
    where = f"/repos/{repo.source.name}/pulls/{number}"
    try:
        pull = api.get(where)
        commit, is_open, is_merged = str(pull["head"]["sha"]), pull["state"] == "open", bool(pull["merged"])
        files = api.get(f"{where}/files?per_page={MOST_FILES}&page=1") if is_open else []
        changes = [f"{item['status']}: {item['filename']}".replace("\n", " ") for item in files]
    except (GitHubError, LookupError, TypeError, ValueError):
        raise ValueError("it cannot be read, so the default branch is used") from None
    if not is_open:
        if not is_merged:
            raise ValueError("it was closed without a merge, so the default branch is used")
        return repo
    if len(changes) == MOST_FILES:
        changes.append("(there can be more)")
    missing = (*repo.missing, repo.pull) if repo.pull else ()
    source = replace(repo.source, commit=commit)
    return replace(repo, source=source, is_eager=True, pull=number, missing=missing, changes=tuple(changes))


def is_floating(version: str) -> bool:
    """Whether a tag usually moves on with new releases. dependencies.EXACT has the same idea."""
    return FLOATING.fullmatch(version) is not None


def copy(source: Source, work: Path, data: Path, *, expected: str = "", seconds: float = SECONDS_ALL, space: int | None = None) -> Copy:  # noqa: PLR0913
    """Writes the files into the data folder, as inert as those of the pull request. Once.

    expected is the commit it has to be, if there is one. seconds and space are what it may cost, git's
    own files included. It leaves nothing behind but the complete copy.
    """
    target = data / source.folder
    if target.exists():
        return Copy(target)
    deadline = time.monotonic() + seconds
    work.mkdir(parents=True, exist_ok=True)
    place = Path(tempfile.mkdtemp(dir=work))
    try:
        git = Git(place / "objects.git", seconds=SECONDS, deadline=deadline)
        git.create()
        # A pack has two index files, and each of the three can be this large.
        git.fetch(source.url, source.token, source.ref, largest=None if space is None else space // 4)
        commit = git.run("rev-parse", "--verify", "FETCH_HEAD^{commit}").decode().strip()
        if expected and commit != expected:
            raise OtherCommit(commit)
        left = None if space is None else space - _size(place)
        staged = staging.stage(git, commit, place / "files", seconds=deadline - time.monotonic(), space=left)
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_omitted(data / source.omitted, staged)
        # Only a complete copy gets there.
        (place / "files").rename(target)
    finally:
        shutil.rmtree(place, ignore_errors=True)
    return Copy(target, commit, _size(target))


def _write_omitted(path: Path, staged: staging.Staged) -> None:
    if not staged.omitted:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{name}: {reason}".replace("\n", " ") for name, reason in staged.omitted.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _size(folder: Path) -> int:
    """What a folder needs on the disk. The size of a file counts too: ZFS, for example, gives a new one its
    blocks only some seconds later.
    """
    found = [path.lstat() for path in folder.rglob("*")]
    return sum(max(item.st_blocks * 512, -(-item.st_size // staging.BLOCK) * staging.BLOCK) for item in found)


def about_omitted(source: Source, data: Path) -> str:
    """Says where the files are listed that a copy does not have, if there are any."""
    return f" Some of its files are not in the copy, see `{source.omitted}`." if (data / source.omitted).exists() else ""


def copy_all(repos: tuple[Repo, ...], work: Path, data: Path) -> dict[str, str]:
    """Makes the eager copies. Returns what became of each repository, by its name."""
    end = time.monotonic() + SECONDS_ALL
    states = {}
    for repo in repos:
        name = repo.source.name
        _write_changes(repo, data)
        # What there is no time for now can still be fetched when it is needed.
        if not repo.is_eager or time.monotonic() > end:
            states[name] = ON_DEMAND
            continue
        try:
            copy(repo.source, work, data, seconds=end - time.monotonic())
            states[name] = EAGER
        except ERRORS as error:
            _warn(f"a copy failed ({type(error).__name__})")
            # It may work later, and one of its versions may work anyway.
            states[name] = ON_DEMAND
    return states


def _write_changes(repo: Repo, data: Path) -> None:
    """Lists the files its pull request changes, also when the copy itself comes later."""
    if not repo.changes:
        return
    path = data / repo.listing
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(repo.changes) + "\n", encoding="utf-8")
    except OSError as error:
        _warn(f"a list of changes failed ({type(error).__name__})")


def text(found: Found, states: dict[str, str], tool: str, data: Path, *, is_public: bool) -> str:
    """The list for the prompt. All of it is from the default branch, but for the numbers."""
    lines = []
    for repo in found.repos:
        what = "" if repo.pull else "the default branch is "
        is_there = states[repo.source.name] == EAGER
        where = what + (f"in `{repo.source.folder}/`" if is_there else f"not there yet, `{tool}` gets it")
        pull = f" With its pull request #{repo.pull}, which is not merged and which this change depends on." if repo.pull else ""
        if pull and (data / repo.listing).exists():
            pull += f" `{repo.listing}` lists the files it changes."
        if pull and repo.missing:
            pull += f" It also depends on {', '.join(f'#{number}' for number in repo.missing)} there, which the copy may not have."
        pull += about_omitted(repo.source, data)
        private = " It is private and your answer is public: never quote or describe its code." if repo.is_private and is_public else ""
        lines.append(f"- `{repo.source.name}`, {where}. {repo.why}{pull}{private}")
    return "\n".join(lines)


def save(path: Path, sources: list[Source], work: Path, data: Path, budget: Budget) -> None:
    """What the fetch tool may get. It has a token, so only this user can read it."""
    path.touch(mode=0o600)
    state = {"work": str(work), "data": str(data), "sources": [asdict(source) for source in sources], "budget": asdict(budget)}
    path.write_text(json.dumps(state), encoding="utf-8")


def saved(path: Path) -> tuple[list[Source], Path, Path, Budget]:
    state = json.loads(path.read_text(encoding="utf-8"))
    return [Source(**item) for item in state["sources"]], Path(state["work"]), Path(state["data"]), Budget(**state["budget"])
