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
"""Prepares what Claude gets: a folder of data and a prompt.

The prompt holds only our own text and the default branch's guidance. Everything the pull request
says is in the folder.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from reviewer import diff, staging
from reviewer.contract import WITHDRAWN
from reviewer.diff import Change, Git
from reviewer.github import Api
from reviewer.identity import Identity
from reviewer.locks import Locked
from reviewer.settings import DEFAULT_GUIDANCE, LONGEST_INSTRUCTIONS, Scoped
from reviewer.staging import Staged

if TYPE_CHECKING:
    from reviewer.ledger import Ledger

REVIEW = "review"
TOO_LARGE = "too-large"
NOTHING = "nothing"
UNCHANGED = "unchanged"
# The settings want no review of these files, so there is a round without Claude.
EXEMPT = "exempt"
# It had as many rounds as the settings want without being asked.
PAUSED = "paused"
# A command lifts the size limit, but not without end.
COMMAND_FACTOR = 5
# A line of a diff, as diff.py writes it.
NUMBERED = re.compile(r"([RL]\d+) ([-+ ])(.*)", re.DOTALL)
# <!-- if NAME --> ... <!-- end NAME -->, each on a line of its own. Inside a list they are indented.
SECTION = re.compile(r"^ *<!-- if ([a-z]+) -->\n(.*?)^ *<!-- end \1 -->\n", re.MULTILINE | re.DOTALL)
FULL_PART = "full"
INCREMENTAL_PART = "incremental"
EARLIER_PART = "earlier"
ACCEPTED_PART = "accepted"
BASE_PART = "base"
DEPENDENCIES_PART = "dependencies"
RELATED_PART = "related"
FETCH_PART = "fetch"
DEPENDS_PART = "depends"
LOCKS_PART = "locks"
CHUNK = 40_000
# Claude's Read tool shows these.
IMAGES = (".gif", ".jpeg", ".jpg", ".png", ".webp")
# For all files with review rules together, in bytes. The whole prompt gets to claude-code-action in one
# environment variable, twice, once as JSON, and Linux allows 128 KiB for each.
LONGEST_GUIDANCE = 64_000
MOST_PROBLEMS = 5
LONGEST_NAME = 200
MOST_LISTED = 200
LISTS = ("excluded", "wrong_pins", "unknown_pins", "unmerged", "unused", "unread_rules", "problems", "wrong_settings", "unseen", "partial")


@dataclass(frozen=True)
class Meta:
    """What the published review says about its scope. since is the commit of the last round, if only
    what came after it was reviewed. is_complete is false when something is new that no round has
    listed or looked at, in the target branch or in excluded files. has_new_base is true when this
    round looks at what the target branch gained. wrong_pins are the actions whose commit is not the
    one of the version next to it, and unknown_pins those that could not be compared. unmerged are the pull requests
    elsewhere that this one depends on, and unused what its Depends-On lines name without effect.
    unread_rules are the files with review rules that Claude did not get, or not in full. problems is what
    is wrong in the settings this round had, and wrong_settings what would be wrong in them after the
    merge. basis stands for those that decide what is left out, see Settings. unseen are the changed files
    whose content nobody can read here, and partial what Claude did not get in full besides the change. rounds
    is how many there may be before a pause, if this is one. seconds and tokens are what Claude has used, 0 if
    nobody knows.
    """

    status: str
    size: int
    limit: int
    count: int = 0
    excluded: tuple[str, ...] = ()
    model: str = ""
    effort: str = ""
    since: str = ""
    is_complete: bool = True
    has_new_base: bool = False
    wrong_pins: tuple[str, ...] = ()
    unknown_pins: tuple[str, ...] = ()
    unmerged: tuple[str, ...] = ()
    unused: tuple[str, ...] = ()
    unread_rules: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()
    wrong_settings: tuple[str, ...] = ()
    unseen: tuple[str, ...] = ()
    partial: tuple[str, ...] = ()
    basis: str = ""
    rounds: int = 0
    seconds: int = 0
    tokens: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {**self.__dict__, **{name: list(getattr(self, name)[:MOST_LISTED]) for name in LISTS}}

    @property
    def is_exempt(self) -> bool:
        return self.status == EXEMPT

    @property
    def is_basis(self) -> bool:
        """Whether an approval can build on this round. With a mistake in the settings, something can be left
        out that they want reviewed.
        """
        return self.is_complete and not self.problems

    @classmethod
    def read(cls, data: dict[str, Any]) -> Meta:
        return cls(**{**data, **{name: tuple(data[name]) for name in LISTS}})


def measure(git: Git, reviewed: Identity, excluded: Sequence[str], limit: int, since: str = "") -> tuple[Meta, list[Change]]:
    """What is to review, and the lines of the whole change unless there is nothing or too much.

    With since, the tree of the last round's version, only the difference to it counts.
    """
    base, head = reviewed.merge_base, reviewed.head
    kept = {change.path for change in diff.files(git, since or base, head, excluded)}
    left_out = tuple(excluded_files(git, since or base, head, excluded))
    size = diff.size(git, since or base, head, excluded)
    status = NOTHING if not kept and not since else TOO_LARGE if size > limit else REVIEW
    changes = diff.read(git, base, head, excluded) if status == REVIEW else []
    return Meta(status, size, limit, len(kept), left_out), changes


def with_gaps(meta: Meta, changes: list[Change], staged: Staged, gaps: Sequence[str]) -> Meta:
    """Adds what of the change this review cannot see. gaps are those in lock files and release notes."""
    there = [change for change in changes if change.status != diff.STATUS["D"]]
    binary = {change.path for change in there if diff.BINARY in change.lines}
    images = {path for path in binary if PurePosixPath(path).suffix.lower() in IMAGES and path not in staged.omitted}
    unseen = dict.fromkeys(sorted(binary - images), "binary")
    # The changed lines of any other file are in the diff, however large it is.
    unseen |= {change.path: "submodule" for change in there if staged.omitted.get(change.path) == staging.SUBMODULE}
    left_out = {change.path: staged.omitted[change.path] for change in there if change.path in staged.omitted and change.path not in unseen}
    partial = [f"{path}: only its changed lines, {reason}" for path, reason in left_out.items() if reason != staging.LINK]
    partial += [f"{path}: an image, looked at only when it matters" for path in sorted(images)]
    return replace(meta, unseen=tuple(f"{path}: {reason}" for path, reason in unseen.items()), partial=(*partial, *gaps))


def excluded_files(git: Git, base: str, head: str, excluded: Sequence[str]) -> list[str]:
    kept = {change.path for change in diff.files(git, base, head, excluded)}
    return [change.path for change in diff.files(git, base, head) if change.path not in kept]


def write(data: Path, staged: Staged, changes: list[Change], meta: Meta, about: dict[str, Any]) -> None:
    """Fills the data folder, next to the staged files."""
    (data / "pull-request.json").write_text(json.dumps(about, indent=1, ensure_ascii=False), encoding="utf-8")
    count = _write_diff(data / "diff", changes)
    sections = {
        f"Changed files, shown in diff/001.txt to diff/{count:03}.txt": [change.title for change in changes],
        "Changed files left out of the diff by configuration": list(meta.excluded),
        "Not in head/": [f"{path}: {reason}" for path, reason in staged.omitted.items()],
    }
    lines = [line for title, items in sections.items() for line in (f"# {title}", *(_flat(items) or ["(none)"]), "")]
    (data / "files.txt").write_text("\n".join(lines), encoding="utf-8")


def write_earlier(data: Path, current: Ledger, replies: dict[str, list[dict[str, str]]], since: list[Change] | None) -> None:
    """Adds the findings of the earlier rounds, and what is new since the last one."""
    names = ("id", "severity", "category", "path", "line", "title")
    still_open = [
        {**{name: getattr(entry, name) for name in names}, "body": entry.text, "replies": replies.get(entry.id, [])} for entry in current.open
    ]
    withdrawn = [{"path": entry.path, "title": entry.title, "why": entry.note} for entry in current.entries if entry.status == WITHDRAWN]
    known = {"description": current.report.description, "open": still_open, "withdrawn": withdrawn}
    known |= {"accepted": accepted} if (accepted := _accepted(current)) else {}
    (data / "earlier.json").write_text(json.dumps(known, indent=1, ensure_ascii=False), encoding="utf-8")
    if since is not None:
        _write_diff(data / "since", since)


def _accepted(current: Ledger) -> list[dict[str, Any]]:
    """What stays as it is because the owner said so, with their reason. It is data, like the replies."""
    found = []
    names = ("severity", "category", "path", "line", "title")
    for receipt in current.acceptances:
        problems = {item.id: item.problem for item in receipt.items}
        for entry in current.standing:
            if entry.accepted == receipt.url:
                body = entry.text or problems.get(entry.id, "")
                found.append({**{name: getattr(entry, name) for name in names}, "body": body, "why": receipt.reason})
    return found


def write_base(data: Path, gained: list[Change]) -> None:
    """Adds what the target branch gained since the last round."""
    _write_diff(data / "base", gained)


def write_locks(data: Path, locked: Locked) -> None:
    """Adds what changes in lock files."""
    _write_diff(data / "locks", list(locked.files))
    lines = ["# Not shown in full", *(_flat(list(locked.problems)) or ["(none)"])]
    (data / "locks/files.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_diff(folder: Path, changes: list[Change]) -> int:
    # Claude's Read tool warns about an empty file, as if something were wrong.
    parts = _chunks(changes) if changes else ["(nothing)"]
    folder.mkdir()
    for number, part in enumerate(parts, 1):
        (folder / f"{number:03}.txt").write_text(part, encoding="utf-8")
    return len(parts)


def _flat(items: list[str]) -> list[str]:
    more = [f"... and {len(items) - MOST_LISTED} more"] if len(items) > MOST_LISTED else []
    return [item.replace("\n", " ") for item in items[:MOST_LISTED]] + more


def description(api: Api, pr: int) -> dict[str, Any]:
    """What the pull request says about itself."""
    pull = api.get(f"pulls/{pr}")
    commits = api.get(f"pulls/{pr}/commits?per_page=100")
    return {
        "title": pull["title"],
        "description": pull["body"] or "",
        "author": pull["user"]["login"],
        "author is a bot": pull["user"]["type"] == "Bot",
        "base branch": pull["base"]["ref"],
        "commit messages": [commit["commit"]["message"] for commit in commits],
    }


def _pieces(line: str) -> list[str]:
    """A line of a diff, in pieces when it is very long. Of an unchanged one, the start is enough."""
    match = NUMBERED.fullmatch(line)
    if match is None or len(match[3]) <= diff.LONGEST_LINE:
        return [line]
    where, sign, content = match.groups()
    parts = [content[start : start + diff.LONGEST_LINE] for start in range(0, len(content), diff.LONGEST_LINE)]
    if sign == " ":
        return [f"{where} {sign}{parts[0]} [unchanged, {len(content) - len(parts[0])} more characters]"]
    return [f"{where} ({number} of {len(parts)}) {sign}{part}" for number, part in enumerate(parts, 1)]


def _chunks(changes: list[Change]) -> list[str]:
    """The diff in files Claude can read in one go. A file that is cut repeats its title."""
    parts: list[str] = []
    current: list[str] = []
    length = 0
    for change in changes:
        title = f"=== {change.title}"
        for line in (title, *(piece for whole in change.lines for piece in _pieces(whole)), ""):
            if length + len(line) > CHUNK and length:
                parts.append("\n".join(current))
                current = [] if line == title else [f"{title}, continued"]
                length = 0
            current.append(line)
            length += len(line) + 1
    return [*parts, "\n".join(current)]


def guidance(workspace: Path, wanted: Sequence[Scoped]) -> tuple[str, tuple[str, ...]]:
    """The repository's own review rules, and which of its files are missing in them, with the reason.

    wanted has those that apply to this change. The most important one comes first: together they have one
    limit.
    """
    parts, problems = [], []
    found: dict[Path, Scoped] = {}
    left = LONGEST_GUIDANCE
    for item in wanted:
        name = item.content
        path = _own_path(workspace, name)
        if path is None:
            if PurePosixPath(name) != PurePosixPath(DEFAULT_GUIDANCE):
                problems.append(f"{name[:LONGEST_NAME]}: there is no such file on the default branch")
            continue
        # CLAUDE.md is often a link to AGENTS.md. Together they are for everything that one of them is for.
        first = found.get(path, item)
        paths = tuple(dict.fromkeys((*first.paths, *item.paths))) if first.paths and item.paths else ()
        found[path] = Scoped(first.content, paths)
    for path, item in found.items():
        name = item.content
        whole = path.read_text(encoding="utf-8", errors="replace").strip()
        size = len(whole.encode())
        kept = whole if size <= left else _whole_lines(whole.encode()[:left].decode(errors="ignore"))
        if kept != whole:
            what = f"only the first {len(kept.encode())} of {size} bytes are used" if kept else "left out"
            problems.append(f"{name[:LONGEST_NAME]}: {what}, because all review rules together are limited to {LONGEST_GUIDANCE}")
        if kept:
            only = f' for="{", ".join(item.paths)}"' if item.paths else ""
            parts.append(f'<rules file="{name}"{only}>\n{kept}\n</rules>')
        # Nothing after a cut, so that the order is what decides.
        left = left - size if kept == whole else 0
    more = [f"and {len(problems) - MOST_PROBLEMS} more"] if len(problems) > MOST_PROBLEMS else []
    return "\n\n".join(parts), (*problems[:MOST_PROBLEMS], *more)


def instructions(wanted: Sequence[Scoped]) -> tuple[str, tuple[str, ...]]:
    """The instructions of the settings that apply to this change, and what is wrong with them."""
    parts: list[str] = []
    left = LONGEST_INSTRUCTIONS
    for item in wanted:
        if len(item.content) > left:
            problem = (
                f"instructions: only the first {len(parts)} of {len(wanted)} are used, because together they are limited to {LONGEST_INSTRUCTIONS}"
            )
            return "\n\n".join(parts), (problem,)
        left -= len(item.content)
        only = f"Only for {', '.join(f'`{path}`' for path in item.paths)}:\n\n" if item.paths else ""
        parts.append(f"{only}{item.content}")
    return "\n\n".join(parts), ()


def _whole_lines(text: str) -> str:
    """Without the last line, which is cut, unless it is the only one."""
    return (text.rpartition("\n")[0] or text).rstrip()


def _own_path(workspace: Path, name: str) -> Path | None:
    root = workspace.resolve()
    try:
        path = (root / name).resolve()
        return path if name and path.is_relative_to(root) and path.is_file() else None
    except OSError:
        # A name that is too long, for example.
        return None


def prompt(template: str, data: Path, parts: set[str], rules: str, extra: str, *, related: str = "") -> str:  # noqa: PLR0913
    """The instructions for this round. parts names the optional sections of the template to keep."""
    chosen = SECTION.sub(lambda match: match[2] if match[1] in parts else "", template)
    sections = []
    if rules.strip():
        sections.append(f"## This repository's review rules\n\n{rules.strip()}")
    if extra.strip():
        sections.append(f"## More from the maintainers\n\n{extra.strip()}")
    texts = {"data": str(data), "rules": "\n\n".join(sections), "related": related}
    # In one go, so that nothing in a text is taken for a placeholder.
    whole = re.sub(r"\n{3,}", "\n\n", chosen)
    return re.sub(r"\{\{([a-z]+)\}\}", lambda match: texts[match[1]], whole).strip()
