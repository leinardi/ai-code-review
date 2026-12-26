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
"""The commands the actions run. Everything comes from environment variables, so no value taken from a
pull request is ever part of a command line.
"""

from __future__ import annotations

import functools
import json
import os
import re
import secrets
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from reviewer import (
    accept,
    approval,
    bundle,
    checks,
    contract,
    dependencies,
    diff,
    exclusions,
    fetcher,
    gate,
    identity,
    leaks,
    ledger,
    locks,
    notes,
    publish,
    reactions,
    related,
    rounds,
    session,
    settings,
    staging,
    start,
    threads,
    trace,
    verdict,
)
from reviewer.bundle import Meta
from reviewer.contract import Answer, InvalidAnswer
from reviewer.diff import Change, Git
from reviewer.github import Api, GitHub, GitHubError
from reviewer.identity import Identity
from reviewer.ledger import Ledger
from reviewer.locks import Locked
from reviewer.notes import Note
from reviewer.settings import Scoped, Settings
from reviewer.start import Plan, Request

FALLBACK_API = "https://api.github.com"
YAML = ("**/*.yml", "**/*.yaml")
# GitHub Apps had Iv1. and 16 more characters, and have Iv23li and 14 more now.
CLIENT_ID = re.compile(r"Iv[\w.]{18}", re.ASCII)
CLIENT_ID_LENGTH = 20
SETUP = "https://github.com/leinardi/ai-code-review/blob/main/docs/setup.md"
ROOT = Path(__file__).resolve().parent.parent


class NoSettings(Exception):
    """The job that reads the settings has passed on none."""


def _api() -> GitHub:
    return _api_with(os.environ["GH_TOKEN"])


def _api_with(token: str) -> GitHub:
    return GitHub(token, os.environ["GITHUB_REPOSITORY"], os.environ.get("GITHUB_API_URL", FALLBACK_API))


def _output(**values: object) -> None:
    """Sets step outputs. JSON has no raw line break, so one value cannot start another."""
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as file:
        for name, value in values.items():
            text = value if isinstance(value, str) else json.dumps(value)
            if "\n" in text or "\r" in text:
                raise ValueError(f"line break in output {name}")
            file.write(f"{name.replace('_', '-')}={text}\n")


def _long_output(name: str, text: str) -> None:
    """Sets a step output of several lines. Nothing in it can guess the line that ends it."""
    end = f"end-{secrets.token_hex(16)}"
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as file:
        file.write(f"{name}<<{end}\n{text}\n{end}\n")


def _optional(name: str) -> dict[str, Any] | None:
    """A JSON value from a job that may have ended before setting it."""
    text = os.environ.get(name)
    data: dict[str, Any] | None = json.loads(text) if text else None
    return data


def _settings() -> Settings:
    """The settings this job was given. Defaults in their place could be other ones. GitHub drops an output
    that contains a secret, for example.
    """
    text = os.environ["SETTINGS"]
    if not text:
        raise NoSettings("This job got no settings from the one that reads them.")
    return Settings.read(json.loads(text))


def _basis_of(known: Settings) -> str | None:
    """What a review has to have in common with the settings to count, or None when nothing is approved."""
    return known.basis if known.approve == settings.ON else None


def _has_checks() -> bool:
    return os.environ["HAS_CHECKS"] == "true"


def _request() -> Request:
    return Request(**json.loads(os.environ["REQUEST"]))


def run_settings() -> int:
    """Never fails: without settings, there is still something to take back."""
    found = settings.fetch(_api())
    for problem in found.problems:
        print(f"::warning file={settings.FILE}::{problem}")
    _output(settings=found.as_dict(), approve=found.approve, timeout_minutes=found.timeout_minutes)
    return 0


def run_check_settings(name: str) -> int:
    """For CI: a file with a mistake switches the approvals off once it is on the default branch."""
    try:
        has_yq = settings.from_yaml(b'{"a": 1}') == {"a": 1}
    except (OSError, ValueError):
        has_yq = False
    if not has_yq:
        print(
            "::error::Nothing was checked: this needs the yq of GitHub's runners, https://github.com/mikefarah/yq. Another program has the same name."
        )
        return 1
    try:
        problems = settings.parse(Path(name).read_bytes()).problems
    except OSError as error:
        problems = (type(error).__name__,)
    for problem in problems:
        print(f"::error file={name}::{problem}")
    print(f"{name}: {len(problems) or 'no'} problems")
    return 1 if problems else 0


def _take_back(api: Api, repo: str, app: str, event: dict[str, Any], known: Settings) -> int:
    """What the event means for older results, whoever caused it. Returns the pull request whose check needs a
    new look, if any.
    """
    pull = event["pull_request"]
    if known.approve == settings.OFF:
        return 0
    unshared = checks.after_event(api, repo, app, event, known.basis) if _has_checks() else 0
    if known.approve == settings.BLOCKED and pull["state"] == "open":
        try:
            now = identity.of(api, api.get(f"pulls/{pull['number']}"))
        except identity.Gone as gone:
            print(f"Nothing is left to block. {gone}")
            return unshared
        if _has_checks():
            checks.block(api, app, (now.head, now.base), known)
        else:
            print("::warning::There is no token for checks, so a green one stays. Run this again if the App may set them.")
            approval.dismiss_outdated(api, repo, pull["number"], app, now)
    return unshared


def run_gate() -> int:
    known = _settings()
    who = gate.Settings(os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], gate.bot_names(",".join(known.allowed_bots)), known.skip)
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    api, name = _api(), os.environ["GITHUB_EVENT_NAME"]
    unshared = _take_back(api, who.repo, who.app, event, known) if name in gate.PULL_EVENTS else 0
    if not known.is_fetched:
        print(f"::error::GitHub did not give {settings.FILE}. Run this again.")
        return 1
    decision = gate.decide(api, who, name, event)
    print(f"{'Review' if decision.run else 'No review'}: {decision.reason}")
    if decision.run:
        reactions.start(api, decision.pr)
    elif name in gate.PULL_EVENTS and known.approve == settings.ON and not unshared:
        # No other job of this run would look at it.
        number = event["pull_request"]["number"]
        unshared = number if checks.unblock(api, who.repo, who.app, number, known.basis) else 0
    _output(run=decision.run, group=decision.group, fork=bool(decision.target), pr=decision.pr, request=decision.request)
    _output(accept=decision.accepting is not None)
    # claude-code-action has a check of its own, and the App may start only what it queued itself.
    _output(allowed_bots=",".join([*known.allowed_bots, *([who.app] if decision.is_own else [])]))
    _output(unshared=unshared or "", may_review=bool(unshared) and gate.may_start(api, who, event["sender"]))
    return 0


def run_start() -> int:
    known = _settings()
    plan = start.plan(_api(), os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], _request(), _basis_of(known), known.skip)
    print(f"{plan.status}: {plan.reason}. {plan.identity or ''} Options: {plan.options}")
    _output(status=plan.status, plan=plan.as_dict())
    return 0


def _work() -> Path:
    """The review job's own folder, outside the workspace."""
    return Path(os.environ["RUNNER_TEMP"]) / "ai-code-review"


def _plan() -> Plan:
    return Plan.read(json.loads(os.environ["PLAN"]))


@dataclass(frozen=True)
class Task:
    """What the review job works on, read from the environment once. server and repo are where the pull request
    is, and work is the job's own folder. access is what the related repositories can be read with, the job's own
    token first.
    """

    server: str
    repo: str
    work: Path
    known: Settings
    plan: Plan
    access: tuple[related.Access, ...]

    @property
    def api(self) -> Api:
        return self.access[0].api

    @property
    def token(self) -> str:
        return self.access[0].token

    @property
    def url(self) -> str:
        return f"{self.server}/{self.repo}"

    @property
    def data(self) -> Path:
        """What Claude can read."""
        return self.work / "data"

    @property
    def reviewed(self) -> Identity:
        return _identity(self.plan)

    @property
    def basis(self) -> str | None:
        """That of the settings, or None when nothing is approved."""
        return _basis_of(self.known)


def _task() -> Task:
    known, access = _settings(), [related.Access(_api(), os.environ["GH_TOKEN"])]
    if token := os.environ["RELATED_TOKEN"]:
        access.append(related.Access(_api_with(token), token))
    return Task(os.environ["GITHUB_SERVER_URL"], os.environ["GITHUB_REPOSITORY"], _work(), known, _plan(), tuple(access))


def _measured(task: Task, git: Git, since: str, excluded: Sequence[str]) -> tuple[Meta, list[Change]]:
    # On purpose for the App's own command too: it only asks again for a review that the pull request had, or
    # was to get. It overrides no label and no pause.
    limit = task.known.max_changed_lines * (bundle.COMMAND_FACTOR if task.plan.command else 1)
    return bundle.measure(git, task.reviewed, excluded, limit, since)


def _measured_now(task: Task, git: Git, since: str, excluded: Sequence[str], current: Ledger | None) -> tuple[Meta, list[Change]]:
    """Like _measured. But when the whole pull request has nothing to review, a later round has nothing either:
    Claude would get an empty diff, and approve files that nobody has looked at. Only an open finding still
    needs its answer.
    """
    reviewed, is_open = task.reviewed, current is not None and bool(current.open)
    is_empty = not is_open and not diff.files(git, reviewed.merge_base, reviewed.head, excluded)
    return _measured(task, git, "" if is_empty else since, excluded)


def _identity(plan: Plan) -> Identity:
    if plan.identity is None:
        raise ValueError("a review without an identity")
    return plan.identity


def _news(git: Git, plan: Plan, since: str, excluded: Sequence[str]) -> list[Change] | None:
    """What changed after the last round, or None in a full review."""
    return diff.read(git, since, _identity(plan).head, excluded) if since else None


@dataclass(frozen=True)
class Scope:
    """What this run compares. last is the tree of the last version, or None when there is none to compare
    with, and gained what the target branch got since then, if that has to be looked at.

    excluded is left out of the pull request, and usual is what the settings leave out. They differ when
    nothing but files that need no review has changed, and it needs one all the same.
    """

    last: str | None
    has_news: bool
    gained: tuple[str, str] | None
    excluded: tuple[str, ...]
    usual: tuple[str, ...]

    @property
    def is_unusual(self) -> bool:
        return self.excluded != self.usual


def _compared(task: Task, git: Git, before: Identity | None, last: str | None, *, is_update: bool) -> Scope:
    """is_update: a bot updates dependencies. Its lock files count under any name."""
    known, reviewed = task.known, task.reviewed
    whole = (reviewed.merge_base, reviewed.head)
    marks = exclusions.Marks(task.work / "attributes.git", known.generated)
    gained = (before.merge_base, reviewed.merge_base) if last and before else None
    others = [(last, reviewed.head), gained] if last and gained else []
    usual = exclusions.of(git, whole, known.exclude, marks, others)
    for pattern in known.exclude:
        if pattern not in usual:
            print(f"::warning::The pattern {pattern} of exclude is also a folder here, so it does not count. A folder needs /** at its end.")
    excluded = () if exclusions.are_all_approvable(git, whole, known.approvable) else usual
    nothing = Scope(None, False, None, excluded, usual)
    if last is None or before is None or gained is None:
        return nothing
    is_new = bool(diff.files(git, last, reviewed.head))
    is_moved = gained[0] != gained[1]
    if (is_new or is_moved or task.plan.command) and exclusions.is_back(git, (before.merge_base, before.head), whole, excluded, known.exclude, marks):
        # Nobody has looked at that. What the target branch gained is still worth a look.
        last = None
    if task.basis is None:
        has_news = last is None or bool(diff.files(git, last, reviewed.head, () if is_update else excluded))
        # Another version in a lock file can break code that nobody touched.
        has_news = has_news or bool(last and locks.changed(git, last, reviewed.head, excluded))
        return replace(nothing, last=last, has_news=has_news)
    # An approval counts only for a look at the new state of the target branch too: that can break the
    # change. And it is given again only when nothing at all is new, not even an excluded file.
    if is_moved and diff.size(git, *gained, usual) > known.max_changed_lines:
        return nothing
    return replace(nothing, last=last, has_news=is_new, gained=gained if is_moved else None)


def _is_exempt(task: Task, git: Git, current: Ledger | None, unmerged: Sequence[str]) -> bool:
    """Whether this change needs no review: the settings want none of these files, and nothing else speaks
    for one.
    """
    known, reviewed = task.known, task.reviewed
    whole = (reviewed.merge_base, reviewed.head)
    if task.plan.is_asked or known.problems or unmerged or not exclusions.are_all_approvable(git, whole, known.approvable):
        return False
    if current and (current.open or current.is_incomplete or current.is_blind or current.result == verdict.CHANGES):
        return False
    # What the target branch gained can break the change. Without approvals, that is never looked at.
    checked = current.checked if current and task.basis else None
    if checked and checked.merge_base != reviewed.merge_base:
        return False
    if _changes_settings(git, reviewed):
        return False
    # Pins are in workflows and actions. Everything else in these files can be of any size.
    if diff.size(git, *whole, (), YAML) > known.max_changed_lines:
        return False
    return dependencies.are_sound(task.api, diff.read(git, *whole, (), YAML))


def _fetched(task: Task) -> Git:
    task.work.mkdir(parents=True)
    git = Git(task.work / "objects.git")
    git.create()
    git.fetch(task.url, task.token, task.reviewed.head, task.reviewed.merge_base)
    return git


def _write_earlier(task: Task, current: Ledger, found: list[threads.Thread], news: list[Change] | None) -> None:
    wanted = {entry.id for entry in current.open}
    answers = threads.replies(task.api, found, wanted) if wanted else {}
    bundle.write_earlier(task.data, current, answers, news)


def _has_new_pin(git: Git, plan: Plan, since: str, excluded: Sequence[str]) -> bool:
    """Whether this round itself brings another version of an action, whoever it comes from."""
    return bool(dependencies.pins(_news(git, plan, since, excluded) or []))


def _is_private(task: Task) -> bool:
    """Whether the reviewed repository is private. One that nobody can say it of counts as public."""
    try:
        return bool(task.api.get(f"/repos/{task.repo}")["private"])
    except GitHubError:
        return False


def _related(task: Task, about: dict[str, Any]) -> tuple[related.Found, bool]:
    """The related repositories this run can use, and whether the reviewed one is private."""
    listed = list(task.known.related)
    # A bot's description has the release notes of others in it.
    wanted = related.Wanted() if about["author is a bot"] else related.depends(about["description"])
    if not listed and not wanted:
        return related.Found(), False
    is_private = _is_private(task)
    may_private = is_private or task.known.allow_private_related
    return related.look_up(list(task.access), listed, wanted, task.server, may_private=may_private), is_private


def _copy_related(task: Task, found: related.Found, *, is_public: bool) -> tuple[str, str]:
    """Gets the related repositories. Returns the text for the prompt, and the configuration of the
    tool that fetches any of them, also at a tag. Both are empty when there are none.
    """
    if not found.repos:
        return "", ""
    states = related.copy_all(found.repos, task.work / related.FOLDER, task.data)
    print(f"Related repositories: {list(states.values()).count(related.EAGER)} copied, {len(found.repos)} in all")
    listed = related.text(found, states, fetcher.TOOL, task.data, is_public=is_public)
    # Also those that are there already: the version that is used can be another one.
    sources = [repo.source for repo in found.repos]
    # Both are outside the data folder, so Claude cannot read them.
    state, config = task.work / "related.json", task.work / "mcp.json"
    budget = related.Budget.of_review(task.known.timeout_minutes)
    related.save(state, sources, task.work / related.FOLDER, task.data, budget)
    config.write_text(json.dumps(fetcher.config(ROOT / "run.py", state)), encoding="utf-8")
    return listed, str(config)


def _stage(  # noqa: PLR0913, PLR0917
    git: Git, reviewed: Identity, data: Path, changes: list[Change], about: dict[str, Any], meta: Meta, excluded: Sequence[str]
) -> staging.Staged:
    data.mkdir()
    staged = staging.stage(git, reviewed.head, data / "head")
    # The list goes with the whole diff, also when the review is only about what is new.
    left_out = bundle.excluded_files(git, reviewed.merge_base, reviewed.head, excluded)
    bundle.write(data, staged, changes, replace(meta, excluded=tuple(left_out)), about)
    return staged


def _wrong_settings(git: Git, reviewed: Identity, last: str | None) -> tuple[tuple[str, ...], bool]:
    """What would be wrong in the settings after the merge, if this pull request changes them, and whether
    they are new since the last version. No exclusion and no limit applies here.
    """
    is_new = last is not None and any(diff.blob(git, last, name) != diff.blob(git, reviewed.head, name) for name in settings.FILES)
    wrong = tuple(problem for name in settings.FILES for problem in _mistakes(git, reviewed, name))
    if not wrong and _changes_settings(git, reviewed):
        file, attributes = (_plain_file(git, reviewed.head, name) for name in settings.FILES)
        wrong = (f"{' and '.join(settings.FILES)} are too large together",) if settings.are_too_large(file or b"{}", attributes) else ()
    return wrong, is_new


def _changes_settings(git: Git, reviewed: Identity) -> bool:
    return any(diff.blob(git, reviewed.merge_base, name) != diff.blob(git, reviewed.head, name) for name in settings.FILES)


def _plain_file(git: Git, commit: str, name: str, largest: int = settings.LARGEST) -> bytes:
    """Its content, or nothing if it is none that counts."""
    mode, blob = diff.blob(git, commit, name)
    is_usable = mode in diff.REGULAR and int(git.run("cat-file", "-s", blob)) <= largest
    return git.run("cat-file", "blob", blob) if is_usable else b""


def _mistakes(git: Git, reviewed: Identity, name: str) -> tuple[str, ...]:
    old, new = (diff.blob(git, tree, name) for tree in (reviewed.merge_base, reviewed.head))
    mode, blob = new
    if new == old or not blob:
        return ()
    if mode not in diff.REGULAR:
        # Git itself does not follow such a link either, and GitHub may.
        return (f"{name}: it is no regular file",)
    if int(git.run("cat-file", "-s", blob)) > settings.LARGEST:
        return (f"{name}: it is too large",)
    return settings.mistakes(name, git.run("cat-file", "blob", blob))


def _model(task: Task, *, is_full: bool) -> str:
    """The model for this round. What a command asked for comes first."""
    known = task.known
    chosen = task.plan.options.tier or (known.full_review if is_full else known.incremental_review)
    return known.weak_model if chosen == "weak" else known.strong_model


def _rules(task: Task, git: Git, excluded: Sequence[str]) -> tuple[str, str, tuple[str, ...]]:
    """The review rules and the instructions for the files this pull request changes, and what is missing."""

    known, reviewed = task.known, task.reviewed

    def applying(items: Sequence[Scoped]) -> list[Scoped]:
        return [item for item in items if not item.paths or diff.files(git, reviewed.merge_base, reviewed.head, excluded, item.paths)]

    rules, problems = bundle.guidance(Path.cwd(), applying(known.guidance))
    extra, more = bundle.instructions(applying(known.instructions))
    print(f"Review rules: {len(rules)} characters, instructions: {len(extra)}")
    for problem in (*problems, *more):
        print(f"::warning::Review rules: {problem}")
    return rules, extra, (*problems, *more)


def _write_updates(data: Path, report: dependencies.Report, locked: Locked) -> set[str]:
    """What is known about new versions. Returns the sections of the prompt about it."""
    parts = set()
    if report:
        dependencies.write(data / "dependencies", report)
        parts.add(bundle.DEPENDENCIES_PART)
    if locked.files or locked.problems:
        bundle.write_locks(data, locked)
        parts.add(bundle.LOCKS_PART)
    return parts


def _write_prompt(data: Path, parts: set[str], rules: tuple[str, str], listed: str, *, may_fetch: bool) -> None:
    parts |= {name for name, is_wanted in ((bundle.RELATED_PART, listed), (bundle.FETCH_PART, may_fetch)) if is_wanted}
    template = (ROOT / "prompts/review.md").read_text(encoding="utf-8")
    _long_output("prompt", bundle.prompt(template, data, parts, *rules, related=listed))


def _is_gapless(task: Task, current: Ledger | None) -> bool:
    """Without approvals, a round only follows the last one, which may have skipped something."""
    if task.basis is not None:
        return True
    seen_all = current.checked if current and current.checked == current.reviewed else None
    return seen_all is not None and seen_all.merge_base == task.reviewed.merge_base


def _before(task: Task, current: Ledger | None) -> Identity | None:
    """The version to compare with. One that was reviewed under other settings is none: what they left out
    would not show up as new.
    """
    return current.last(task.reviewed, task.basis) if current and current.basis == task.known.basis else None


def _write_state(work: Path, since: str, current: Ledger | None, locked: Locked, excluded: Sequence[str], *, is_all_new: bool) -> None:  # noqa: PLR0913
    """For check-answer. Outside the data folder, so Claude cannot read it."""
    known = [entry.id for entry in current.open] if current else []
    state = {"since": since, "known": known, "is_all_new": is_all_new, "locked": locked.lines}
    state["excluded"] = [[isinstance(name, diff.Name), name] for name in excluded]
    (work / "round.json").write_text(json.dumps(state), encoding="utf-8")


def _early_end(task: Task, found: list[Note], scope: str) -> str:
    """The status when Claude has nothing to do, or nothing. Without news, a pause is no matter."""
    if scope == rounds.UNCHANGED:
        return scope
    return bundle.PAUSED if ledger.is_paused(found, task.known.pause_after) and not task.plan.is_asked else ""


def _without_claude(task: Task, git: Git, meta: Meta, before: Identity | None, last: str | None) -> int:
    """A round for a change that needs no review, unless exactly this one had its round."""
    reviewed = task.reviewed
    is_same = last is not None and not task.plan.command and not diff.files(git, last, reviewed.head)
    if before and is_same and (before.merge_base == reviewed.merge_base or task.basis is None):
        meta = replace(meta, status=bundle.UNCHANGED, since=before.head)
    else:
        meta = replace(meta, excluded=tuple(item.path for item in diff.files(git, reviewed.merge_base, reviewed.head)))
    print(f"{meta.status}: nothing but files that need no review")
    _output(status=meta.status, meta=meta.as_dict())
    return 0


def run_bundle() -> int:
    task, app, pr = _task(), os.environ["APP_SLUG"], _request().pr
    known, plan, reviewed, api, repo = task.known, task.plan, task.reviewed, task.api, task.repo
    git = _fetched(task)

    found = notes.load(api, repo, pr, app)
    current, about = ledger.read(found), bundle.description(api, pr)
    before = _before(task, current)
    is_update = about["author is a bot"] and bool(dependencies.updates(about["commit messages"], []))
    last = rounds.last_version(git, task.url, task.token, before, reviewed)
    wrong, has_new_settings = _wrong_settings(git, reviewed, last)
    about_settings: dict[str, Any] = {"problems": known.problems, "wrong_settings": wrong, "basis": known.basis}

    repos, is_private = _related(task, about)
    if _is_exempt(task, git, current, repos.unmerged):
        return _without_claude(task, git, Meta(bundle.EXEMPT, 0, 0, **about_settings), before, last)
    compared = _compared(task, git, before, last, is_update=is_update)
    last, excluded = compared.last, compared.excluded
    scope = rounds.scope(plan, current, is_comparable=last is not None, has_news=compared.has_news or bool(compared.gained) or has_new_settings)
    print(f"Scope: {scope}{', with a new state of the target branch' if compared.gained else ''}, after round {ledger.last_round(found)}")
    seen = before.head if before else ""
    if status := _early_end(task, found, scope):
        is_identical = last is not None and not diff.files(git, last, reviewed.head)
        meta = Meta(status, 0, 0, rounds=known.pause_after, since=seen, is_complete=is_identical, **about_settings)
        _output(status=status, meta=meta.as_dict())
        return 0
    since = last if last and scope == rounds.INCREMENTAL else ""
    # A full review sees all of it anyway. These files are the exception, because they come without one.
    gained = compared.gained if since or compared.is_unusual else None
    locked = locks.read(git, since or reviewed.merge_base, reviewed.head, excluded)
    is_all_new = bool(gained) or is_update or _has_new_pin(git, plan, since, excluded)
    _write_state(task.work, since, current, locked, excluded, is_all_new=is_all_new)
    meta, changes = _measured_now(task, git, since, excluded, current)
    if meta.status == bundle.NOTHING and is_update:
        # The release notes are worth a look, also when only lock files change.
        meta = replace(meta, status=bundle.REVIEW)
    meta = replace(
        meta,
        model=_model(task, is_full=not since),
        effort=plan.options.effort or known.effort,
        since=seen if since else "",
        is_complete=not since or _is_gapless(task, current),
        has_new_base=bool(gained),
        **about_settings,
    )
    print(f"{meta.status}: {meta.count} files, {meta.size} changed lines, {len(meta.excluded)} files excluded")
    data, mcp_config = task.data, ""
    if meta.status == bundle.REVIEW:
        report = dependencies.look_up(api, about["commit messages"], changes)
        print(f"Dependencies: {len(report.updates)} updates, {len(report.pins)} new pins, {len(report.wrong)} of them wrong")
        *rules, unread = _rules(task, git, excluded)
        meta = replace(meta, wrong_pins=report.wrong, unknown_pins=report.unknown, unmerged=repos.unmerged, unused=repos.unused, unread_rules=unread)
        meta = bundle.with_gaps(meta, changes, _stage(git, reviewed, data, changes, about, meta, excluded), (*locked.problems, *report.gaps))
        parts = {bundle.INCREMENTAL_PART if since else bundle.FULL_PART, *_write_updates(data, report, locked)}
        parts |= {bundle.DEPENDS_PART} if repos.unmerged else set()
        if current:
            _write_earlier(task, current, threads.of(api, repo, pr, app), _news(git, plan, since, excluded))
            parts |= {bundle.EARLIER_PART, *([bundle.ACCEPTED_PART] if any(entry.accepted for entry in current.standing) else [])}
        if gained:
            bundle.write_base(data, diff.read(git, *gained, compared.usual))
            parts.add(bundle.BASE_PART)
        listed, mcp_config = _copy_related(task, repos, is_public=not is_private)
        _write_prompt(data, parts, (rules[0], rules[1]), listed, may_fetch=bool(mcp_config))
    _output(status=meta.status, meta=meta.as_dict(), model=meta.model, effort=meta.effort, data_dir=str(data), mcp_config=mcp_config)
    return 0


def _lines(git: Git, plan: Plan, path: str) -> list[str]:
    """The lines of a file that Claude names, with the change applied."""
    try:
        content = _plain_file(git, _identity(plan).head, path, staging.LARGEST_FILE)
    except (ValueError, subprocess.CalledProcessError):
        # Such as ../a or a name with a null byte. It is only text from an answer.
        return []
    return content.decode("utf-8", errors="replace").split("\n") if content else []


def run_check_answer() -> int:
    """The last step that knows the tokens: nothing leaves the job with one of them in it."""
    raw = Path(os.environ["ANSWER_FILE"]).read_text(encoding="utf-8")
    task = _task()
    git, plan = Git(task.work / "objects.git"), task.plan
    state = json.loads((task.work / "round.json").read_text(encoding="utf-8"))
    excluded = [diff.Name(name) if is_name else name for is_name, name in state["excluded"]]
    _, changes = _measured(task, git, state["since"], excluded)
    try:
        # With a new state of the target branch or a new dependency, a problem in old code can be new.
        news = None if state["is_all_new"] else _news(git, plan, state["since"], excluded)
        locked = {(path, side, line) for path, side, line in state["locked"]}
        answer = contract.parse(raw, changes, news, state["known"], locked, functools.partial(_lines, git, plan))
    except InvalidAnswer as error:
        print(f"::error::Claude's answer cannot be used: {error}")
        return 1
    # As Claude wrote it, and as it is after sorting and cutting.
    found = [*leaks.texts(json.loads(raw)), *leaks.texts(answer.as_dict())]
    if leaks.has_token("\n".join(found), (os.environ["CLAUDE_TOKEN"], *(access.token for access in task.access))):
        print("::error::Claude's answer contains one of the job's tokens, so it is discarded.")
        return 1
    # A finding about a key in the change can quote its line. The quote is not published, and goes no further.
    if any(leaks.has_credential(text) for text in (*leaks.texts(contract.without_quotes(raw)), *leaks.texts(answer.as_dict()))):
        print("::error::Claude's answer contains what looks like a credential, so it is discarded.")
        return 1
    print(f"{len(answer.findings)} findings, {sum(finding.is_inline for finding in answer.findings)} on lines of the diff")
    _output(answer=answer.as_dict())
    return 0


def run_serve_related() -> int:
    """Not a step: Claude Code starts it, for the one tool that fetches."""
    fetcher.Server(*related.saved(Path(os.environ["RELATED_STATE"]))).serve(sys.stdin, sys.stdout)
    return 0


def run_explain_failure() -> int:
    path = Path(os.environ["EXECUTION_FILE"])
    resets = session.limit_resets(json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else None
    if resets is not None:
        print("::error::The Claude plan has no usage left.")
        _output(limit_resets=resets)
    return 0


def run_explain_token() -> int:
    """After GitHub gave no token for the App. Its own message does not say which value is wrong."""
    client_id = os.environ["CLIENT_ID"]
    if CLIENT_ID.fullmatch(client_id):
        why = "Is it installed on this repository, does it have all the permissions, and is the private key complete and its own?"
    else:
        found = f"has {len(client_id)} characters" if client_id else "is empty"
        why = f"Its client ID {found}, but should have {CLIENT_ID_LENGTH} and begin with Iv. The workflow passes it as app-client-id, from the variable REVIEW_APP_CLIENT_ID in the example."
    print(f"::error::GitHub gave no token for the App. {why} See {SETUP}#when-nothing-happens")
    return 0


def run_check_session() -> int:
    messages = json.loads(Path(os.environ["EXECUTION_FILE"]).read_text(encoding="utf-8"))
    print(trace.line(messages))
    problems = session.problems(messages, os.environ["DATA_DIR"], may_fetch=bool(os.environ["MCP_CONFIG"]))
    for problem in problems:
        print(f"::error::Claude Code did not start as expected, so its result is discarded: {problem}")
    if problems:
        return 1
    answer = session.answer(messages)
    if answer is None:
        print("::error::Claude returned no answer.")
        return 1
    # A file, because the log shows every variable of a step, and nobody has checked this text yet.
    path = Path(os.environ["RUNNER_TEMP"]) / "claude-answer.json"
    path.write_text(json.dumps(answer), encoding="utf-8")
    _output(answer_file=str(path))
    return 0


def _context(request: Request, look: settings.Reader) -> publish.Context:
    stop = os.environ.get("STOP_AFTER_POST") == "true"
    repo, app = os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"]
    return publish.Context(_api(), repo, app, request, _settings(), look, stop, _has_checks())


def _is_read(context: publish.Context, look: settings.Reader) -> bool:
    """Whether GitHub gave the settings each time. If not, the job fails, so that somebody repeats it."""
    if context.policy.is_fetched and not look.has_failed:
        return True
    print(f"::error::GitHub did not give {settings.FILE}, so nothing is approved. Run this again.")
    return False


def run_publish() -> int:
    look = settings.Reader(_api())
    context = _context(_request(), look)
    if context.request.trigger == gate.ACCEPT:
        accept.accept(context, is_repeated=os.environ["GITHUB_RUN_ATTEMPT"] != "1")
        _output(threads=publish.finished_threads(context))
        return 0 if _is_read(context, look) else 1
    plan, meta, answer = _optional("PLAN"), _optional("META"), _optional("ANSWER")
    resets = os.environ["LIMIT_RESETS"]
    job = publish.Job(
        os.environ["REVIEW_RESULT"],
        Plan.read(plan) if plan else None,
        Meta.read(meta) if meta else None,
        Answer.read(answer) if answer else None,
        os.environ["RUN_URL"],
        int(resets) if resets else None,
    )
    try:
        is_done = publish.publish(context, job)
    except publish.Stopped:
        print("::error::Stopped after posting, before the record was closed (sandbox test).")
        return 1
    _output(threads=publish.finished_threads(context))
    if not is_done:
        print("::error::The review failed, see the review job.")
    return 0 if _is_read(context, look) and is_done else 1


def run_cancelled() -> int:
    """After somebody has cancelled the run. Whatever publish still had to say is there by now."""
    reactions.stop(_api(), int(os.environ["PR"]), os.environ["APP_SLUG"])
    return 0


def run_reconcile() -> int:
    """For a pull request that shared its check with another one, which is gone."""
    request = Request(gate.AUTO, "", int(os.environ["PR"]), 0, "")
    look = settings.Reader(_api())
    context = _context(request, look)
    if context.is_guarding:
        publish.reconcile(context, may_review=os.environ["MAY_REVIEW"] == "true")
    return 0 if _is_read(context, look) else 1


def run_resolve() -> int:
    wanted = json.loads(os.environ["THREADS"])
    done = threads.resolve(_api(), os.environ["GITHUB_REPOSITORY"], int(os.environ["PR"]), os.environ["APP_SLUG"], wanted)
    print(f"Resolved {len(done)} of {len(wanted)} threads.")
    return 0


COMMANDS: dict[str, Callable[[], int]] = {
    "settings": run_settings,
    "gate": run_gate,
    "start": run_start,
    "bundle": run_bundle,
    "check-answer": run_check_answer,
    "explain-failure": run_explain_failure,
    "explain-token": run_explain_token,
    "check-session": run_check_session,
    "serve-related": run_serve_related,
    "publish": run_publish,
    "cancelled": run_cancelled,
    "reconcile": run_reconcile,
    "resolve": run_resolve,
}


def main(args: list[str]) -> int:
    if args[:1] == ["check-settings"] and len(args) == 2:
        return run_check_settings(args[1])
    if len(args) != 1 or args[0] not in COMMANDS:
        print(f"usage: run.py {{{','.join(COMMANDS)}}} or run.py check-settings FILE", file=sys.stderr)
        return 2
    try:
        return COMMANDS[args[0]]()
    except (GitHubError, NoSettings) as error:
        print(f"::error::{error}")
        return 1
