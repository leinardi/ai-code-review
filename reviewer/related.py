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
import re
import subprocess
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from reviewer import staging
from reviewer.diff import Git
from reviewer.github import Api, GitHubError

NAME = re.compile(r"[\w-]+/(?!\.{1,2}$)[\w.-]+", re.ASCII)
DEPENDS = re.compile(r"^[ \t]*(?:[-*][ \t]+)?Depends-on:(.*)$", re.IGNORECASE | re.MULTILINE)
PULL = re.compile(r"(?<![\w./-])(?:https://github\.com/)?([\w-]+/[\w.-]+)(?:#|/pull/)([1-9]\d{0,9})\b", re.ASCII)
# Code is kept: a comment in it is none.
COMMENT = re.compile(r"(```.*?```|(`+)[^\n]*?\2)|<!--.*?(?:-->|\Z)", re.DOTALL)
KEYS = {"repo", "repos", "why", "clone"}
EAGER, ON_DEMAND = "eager", "on-demand"
MERGED = "merged"
MOST = 50
MOST_WANTED = 10
LONGEST_WHY = 1000
# For one copy, and for all that are made before Claude starts.
SECONDS = 60
SECONDS_ALL = 180
FOLDER = "related"
# What a copy that fails can raise: git, the disk, and an answer of git that makes no sense.
ERRORS = (OSError, subprocess.SubprocessError, ValueError)


@dataclass(frozen=True)
class Entry:
    """One entry of the list: a repository, or a group with the same reason."""

    repos: tuple[str, ...]
    why: str
    is_eager: bool = True


@dataclass(frozen=True)
class Listed:
    """The list. is_complete is false when some of it could not be used."""

    entries: tuple[Entry, ...] = ()
    is_complete: bool = True


@dataclass(frozen=True)
class Access:
    """A token, and the API as it sees it."""

    api: Api
    token: str


@dataclass(frozen=True)
class Source:
    """Where a copy comes from. commit is HEAD for the default branch."""

    name: str
    url: str
    token: str
    commit: str = "HEAD"

    @property
    def folder(self) -> str:
        """Where the copy is in the data folder, under a name no tool takes for configuration."""
        return f"{FOLDER}/{staging.inert(self.name)}"

    @property
    def omitted(self) -> str:
        """The file that lists what the copy does not have. No account on GitHub has an underscore."""
        return f"{FOLDER}/_omitted/{self.name.replace('/', '--')}.txt"


@dataclass(frozen=True)
class Repo:
    """A related repository that can be read. pull is the unmerged pull request the copy has, if any, and
    missing are others that this change also depends on, but that it does not have.
    """

    source: Source
    why: str
    is_eager: bool
    is_private: bool
    pull: int = 0
    missing: tuple[int, ...] = ()


@dataclass(frozen=True)
class Found:
    """What this run can use. waiting are the pull requests that have to be merged first, each with its
    state, and unlisted those of repositories that are not in the list.
    """

    repos: tuple[Repo, ...] = ()
    waiting: tuple[str, ...] = ()
    unlisted: tuple[str, ...] = ()


def _warn(text: str) -> None:
    print(f"::warning::Related repositories: {text}")


def load(text: str) -> Listed:
    """The list, which is YAML. Entries that make no sense are left out."""
    if not text.strip():
        return Listed()
    try:
        # The runner's own yq: Python has nothing for YAML.
        done = subprocess.run(["yq", "-o=json", ".", "-"], input=text.encode(), check=True, capture_output=True, timeout=SECONDS)
        data = json.loads(done.stdout)
    except ERRORS as error:
        _warn(f"the list cannot be read ({type(error).__name__})")
        return Listed(is_complete=False)
    return entries(data)


def entries(data: Any) -> Listed:
    items = data.get("repositories") if isinstance(data, dict) else None
    if not isinstance(items, list):
        _warn("the list has no repositories")
        return Listed(is_complete=False)
    found: list[Entry] = []
    left = MOST
    for number, item in enumerate(items, 1):
        try:
            entry = _entry(item)
        except ValueError as error:
            _warn(f"entry {number} is left out: {error}")
            continue
        if len(entry.repos) > left:
            _warn(f"entry {number} and those after it are left out: more than {MOST} repositories")
            break
        left -= len(entry.repos)
        found.append(entry)
    return Listed(tuple(found), len(found) == len(items))


def _entry(item: Any) -> Entry:
    if not isinstance(item, dict) or set(item) - KEYS or ("repo" in item) == ("repos" in item):
        raise ValueError("it needs repo or repos, and why, and may have clone")
    repos = [item["repo"]] if "repo" in item else item["repos"]
    if not isinstance(repos, list) or not repos or not all(isinstance(repo, str) and NAME.fullmatch(repo) for repo in repos):
        raise ValueError("a repository is written as owner/name")
    why = item.get("why")
    if not isinstance(why, str) or not why.strip():
        raise ValueError("it does not say why")
    clone = item.get("clone", EAGER)
    if clone not in (EAGER, ON_DEMAND):
        raise ValueError(f"clone is {EAGER} or {ON_DEMAND}")
    return Entry(tuple(repos), " ".join(why.split())[:LONGEST_WHY], clone == EAGER)


def depends(description: str) -> list[tuple[str, int]]:
    """The pull requests that "Depends-on:" lines name, each once."""
    lines = DEPENDS.findall(COMMENT.sub(lambda match: match[1] or "", description))
    found = dict.fromkeys((match[1], int(match[2])) for line in lines for match in PULL.finditer(line))
    return list(found)


def look_up(access: list[Access], listed: Listed, wanted: list[tuple[str, int]], server: str, *, may_private: bool) -> Found:
    """Asks GitHub about every repository in the list, and about the pull requests that are named.

    may_private: private repositories can be used. Without it, one is left out and only its number in
    the list is logged. Whatever nobody can say to be merged is waited for.
    """
    known: dict[str, Repo | None] = {}
    for number, entry in enumerate(listed.entries, 1):
        for name in entry.repos:
            if name.lower() not in known:
                known[name.lower()] = _usable(_repo(access, name, entry, server), number, may_private=may_private)
    waiting, unlisted = [], []
    apis = {item.token: item.api for item in access}
    if len(wanted) > MOST_WANTED:
        waiting.append(f"{len(wanted) - MOST_WANTED} more: only the first {MOST_WANTED} are looked at")
    for name, number in wanted[:MOST_WANTED]:
        label = f"{name}#{number}"
        if name.lower() not in known and listed.is_complete:
            unlisted.append(label)
            continue
        if name.lower() not in known:
            waiting.append(f"{label}: the list of related repositories cannot be read completely")
            continue
        repo = known[name.lower()]
        state, commit = _pull(apis[repo.source.token], repo.source.name, number) if repo else ("its repository cannot be used here", "")
        if state != MERGED:
            waiting.append(f"{label}: {state}")
        if repo and commit:
            missing = (*repo.missing, repo.pull) if repo.pull else ()
            known[name.lower()] = replace(repo, source=replace(repo.source, commit=commit), is_eager=True, pull=number, missing=missing)
    return Found(tuple(repo for repo in known.values() if repo), tuple(waiting), tuple(unlisted))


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


def _pull(api: Api, name: str, number: int) -> tuple[str, str]:
    """The state of a pull request, and its commit while it is open."""
    try:
        pull = api.get(f"/repos/{name}/pulls/{number}")
        if pull["merged"]:
            return MERGED, ""
        return ("open", str(pull["head"]["sha"])) if pull["state"] == "open" else ("closed without a merge", "")
    except (GitHubError, LookupError, TypeError, ValueError):
        return "it cannot be read", ""


def copy(source: Source, work: Path, data: Path) -> Path:
    """Writes the files into the data folder, as inert as those of the pull request. Once."""
    target = data / source.folder
    if target.exists():
        return target
    work.mkdir(parents=True, exist_ok=True)
    place = work / f"{len(list(work.iterdir())):03}"
    git = Git(place / "objects.git", seconds=SECONDS)
    place.mkdir()
    git.create()
    git.fetch(source.url, source.token, source.commit)
    staged = staging.stage(git, "FETCH_HEAD", place / "files")
    if staged.omitted:
        path = data / source.omitted
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"{name}: {reason}".replace("\n", " ") for name, reason in staged.omitted.items()]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Only a complete copy gets there.
    (place / "files").rename(target)
    return target


def about_omitted(source: Source, data: Path) -> str:
    """Says where the files are listed that a copy does not have, if there are any."""
    return f" Some of its files are not in the copy, see `{source.omitted}`." if (data / source.omitted).exists() else ""


def copy_all(repos: tuple[Repo, ...], work: Path, data: Path) -> dict[str, str]:
    """Makes the eager copies. Returns what became of each repository, by its name."""
    end = time.monotonic() + SECONDS_ALL
    states = {}
    for repo in repos:
        name = repo.source.name
        # What there is no time for now can still be fetched when it is needed.
        if not repo.is_eager or time.monotonic() > end:
            states[name] = ON_DEMAND
            continue
        try:
            copy(repo.source, work, data)
            states[name] = EAGER
        except ERRORS as error:
            _warn(f"a copy failed ({type(error).__name__})")
    return states


def text(found: Found, states: dict[str, str], tool: str, data: Path, *, is_public: bool) -> str:
    """The list for the prompt. All of it is from the default branch, but for the numbers."""
    lines = []
    for repo in found.repos:
        state = states.get(repo.source.name)
        where = {EAGER: f"in `{repo.source.folder}/`", ON_DEMAND: f"not there yet, `{tool}` gets it"}.get(state or "", "could not be fetched")
        pull = f" With its pull request #{repo.pull}, which is not merged and which this change depends on." if repo.pull and state else ""
        if pull and repo.missing:
            pull += f" It also depends on {', '.join(f'#{number}' for number in repo.missing)} there, which the copy may not have."
        pull += about_omitted(repo.source, data)
        private = " It is private and your answer is public: never quote or describe its code." if repo.is_private and is_public else ""
        lines.append(f"- `{repo.source.name}`, {where}. {repo.why}{pull}{private}")
    return "\n".join(lines)


def save(path: Path, sources: list[Source], work: Path, data: Path) -> None:
    """What the fetch tool may get. It has a token, so only this user can read it."""
    path.touch(mode=0o600)
    path.write_text(json.dumps({"work": str(work), "data": str(data), "sources": [asdict(source) for source in sources]}), encoding="utf-8")


def saved(path: Path) -> tuple[list[Source], Path, Path]:
    state = json.loads(path.read_text(encoding="utf-8"))
    return [Source(**item) for item in state["sources"]], Path(state["work"]), Path(state["data"])
