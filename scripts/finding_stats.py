#!/usr/bin/env python3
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
"""Counts what became of the reviewer's findings, over the pull requests of one or more repositories.

    scripts/finding_stats.py --app APP_SLUG OWNER/REPO [OWNER/REPO ...]

It only reads, with the token of the GitHub CLI, and needs nothing in the repositories: each summary has the
record. "Fixed" says that the code has changed, not that the finding was right. The numbers are a lower bound: a
record that gets too large loses its closed findings, and a summary that somebody has deleted or edited is no record
any more. Nothing says so in either case. When a record had no room for others too, the pull request is in the list
below the table. A later full review takes it off that list, unless findings that block could have been lost: that
mark stays.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reviewer import ledger, notes
from reviewer.contract import FIXED, OPEN, WITHDRAWN
from reviewer.github import PAGE, Api, GitHub, GitHubError
from reviewer.ledger import Ledger

AT_ONCE = 8
ACCEPTED = "accepted"
STATUSES = (FIXED, OPEN, ACCEPTED, WITHDRAWN)


@dataclass
class Stats:
    """blocking is the part of found that asked for a change."""

    reviewed: int = 0
    rounds: int = 0
    found: Counter[str] = field(default_factory=Counter)
    blocking: Counter[str] = field(default_factory=Counter)
    look_at: list[str] = field(default_factory=list)

    def add(self, place: str, known: Ledger) -> None:
        self.reviewed += 1
        self.rounds += known.round
        if known.is_incomplete or known.is_blind:
            self.look_at.append(f"{place}: findings are or were missing in its record")
        for entry in known.entries:
            status = ACCEPTED if entry.accepted else entry.status
            self.found[status] += 1
            self.blocking[status] += entry.is_blocking
            if status in (ACCEPTED, WITHDRAWN):
                self.look_at.append(f"{place}: {status}, {entry.severity}: {entry.title}")

    def __add__(self, other: Stats) -> Stats:
        both = (self.found + other.found, self.blocking + other.blocking, self.look_at + other.look_at)
        return Stats(self.reviewed + other.reviewed, self.rounds + other.rounds, *both)


def count(api: Api, repo: str, app: str, limit: int) -> Stats:
    """The newest pull requests of a repository, at most limit."""
    numbers: list[int] = []
    while len(numbers) < limit:
        pulls = api.get(f"pulls?state=all&per_page={PAGE}&page={len(numbers) // PAGE + 1}")
        numbers += [pull["number"] for pull in pulls]
        if len(pulls) < PAGE:
            break
    numbers = numbers[:limit]
    stats = Stats()
    with ThreadPoolExecutor(AT_ONCE) as pool:
        for number, known in zip(numbers, pool.map(lambda pr: ledger.read(notes.load(api, repo, pr, app)), numbers), strict=True):
            if known:
                stats.add(f"{repo}#{number}", known)
    return stats


def report(found: Iterable[tuple[str, Stats]]) -> str:
    """One row per repository and one for all. In brackets are the findings that asked for a change."""
    rows = [(name, stats) for name, stats in found if stats.reviewed]
    total = sum((stats for _, stats in rows), Stats())
    lines = [["Repository", "Pull requests", "Rounds", *(status.capitalize() for status in STATUSES)], ["---"] * (3 + len(STATUSES))]
    for name, stats in [*rows, ("all", total)]:
        cells = [f"{stats.found[status]} ({stats.blocking[status]})" for status in STATUSES]
        lines.append([name, str(stats.reviewed), str(stats.rounds), *cells])
    table = [f"| {' | '.join(line)} |" for line in lines]
    return "\n".join([*table, *(["", *(f"- {item}" for item in total.look_at)] if total.look_at else [])])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Counts what became of the reviewer's findings.")
    parser.add_argument("repo", nargs="+", help="OWNER/REPO")
    parser.add_argument("--app", required=True, help="the name in the address of the GitHub App that reviews all of these repositories")
    parser.add_argument("--limit", type=int, default=PAGE, help=f"pull requests of each repository, newest first; default: {PAGE}")
    args = parser.parse_args(argv)
    token = subprocess.run(["gh", "auth", "token"], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()
    found, status = [], 0
    for repo in args.repo:
        try:
            stats = count(GitHub(token, repo), repo, args.app, args.limit)
        except GitHubError as error:
            print(f"{repo}: {error}", file=sys.stderr)
            status = 1
            continue
        if not stats.reviewed:
            print(f"{repo}: no pull request with a record of the App {args.app}", file=sys.stderr)
            status = 1
        found.append((repo, stats))
    print(report(found))
    return status


if __name__ == "__main__":
    sys.exit(main())
