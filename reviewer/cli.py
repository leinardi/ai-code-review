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

import json
import os
import secrets
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from reviewer import (
    approval,
    bundle,
    checks,
    contract,
    dependencies,
    diff,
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
)
from reviewer.bundle import Meta
from reviewer.contract import Answer, InvalidAnswer
from reviewer.diff import Change, Git
from reviewer.github import Api, GitHub, GitHubError
from reviewer.identity import Identity
from reviewer.ledger import Ledger
from reviewer.locks import Locked
from reviewer.settings import Settings
from reviewer.start import Plan, Request

FALLBACK_API = "https://api.github.com"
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


def _basis() -> str | None:
    """What a review has to have in common with the settings to count, or None when nothing is approved."""
    known = _settings()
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
        now = identity.of(api, api.get(f"pulls/{pull['number']}"))
        if _has_checks():
            checks.block(api, app, (now.head, now.base), known)
        else:
            print("::warning::There is no token for checks, so a green one stays. Run this again if the App may set them.")
            approval.dismiss_outdated(api, repo, pull["number"], app, now)
    return unshared


def run_gate() -> int:
    known = _settings()
    who = gate.Settings(os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], gate.bot_names(",".join(known.allowed_bots)))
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
        unshared = number if checks.is_held_up(api, who.repo, who.app, number, known.basis) else 0
    request = {name: getattr(decision, name) for name in ("trigger", "action", "pr", "command", "target")}
    _output(run=decision.run, group=decision.group, fork=bool(decision.target), pr=decision.pr, request=request)
    # claude-code-action has a check of its own, and the App may start only what it queued itself.
    _output(allowed_bots=",".join([*known.allowed_bots, *([who.app] if decision.is_own else [])]))
    _output(unshared=unshared or "", may_review=bool(unshared) and gate.may_start(api, who, event["sender"]))
    return 0


def run_start() -> int:
    plan = start.plan(_api(), os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], _request(), _basis())
    print(f"{plan.status}: {plan.reason}. {plan.identity or ''} Options: {plan.options}")
    _output(status=plan.status, plan=plan.as_dict())
    return 0


def _work() -> Path:
    """The review job's own folder, outside the workspace."""
    return Path(os.environ["RUNNER_TEMP"]) / "ai-code-review"


def _plan() -> Plan:
    return Plan.read(json.loads(os.environ["PLAN"]))


def _measured(git: Git, plan: Plan, since: str) -> tuple[Meta, list[Change]]:
    limit = _settings().max_changed_lines * (bundle.COMMAND_FACTOR if plan.command else 1)
    return bundle.measure(git, _identity(plan), _excluded(), limit, since)


def _identity(plan: Plan) -> Identity:
    if plan.identity is None:
        raise ValueError("a review without an identity")
    return plan.identity


def _excluded() -> Sequence[str]:
    return _settings().exclude


def _news(git: Git, plan: Plan, since: str) -> list[Change] | None:
    """What changed after the last round, or None in a full review."""
    return diff.read(git, since, _identity(plan).head, _excluded()) if since else None


def _url() -> str:
    return f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}"


def _compared(git: Git, before: Identity | None, reviewed: Identity, *, is_update: bool) -> tuple[str | None, bool, bool]:
    """The last version to compare with, whether something is new, and whether the target branch is.

    is_update: a bot updates dependencies. Its lock files count under any name.
    """
    last = rounds.last_version(git, _url(), os.environ["GH_TOKEN"], before, reviewed)
    if last is None or before is None:
        return None, False, False
    if _basis() is None:
        has_news = bool(diff.files(git, last, reviewed.head, () if is_update else _excluded()))
        # Another version in a lock file can break code that nobody touched.
        return last, has_news or bool(locks.changed(git, last, reviewed.head, _excluded())), False
    # An approval counts only for a look at the new state of the target branch too: that can break the
    # change. And it is given again only when nothing at all is new, not even an excluded file.
    has_new_base = before.merge_base != reviewed.merge_base
    if has_new_base and diff.size(git, before.merge_base, reviewed.merge_base, _excluded()) > _settings().max_changed_lines:
        return None, False, False
    return last, bool(diff.files(git, last, reviewed.head)), has_new_base


def _fetched(work: Path, reviewed: Identity) -> Git:
    work.mkdir(parents=True)
    git = Git(work / "objects.git")
    git.create()
    git.fetch(_url(), os.environ["GH_TOKEN"], reviewed.head, reviewed.merge_base)
    return git


def _write_earlier(data: Path, current: Ledger, found: list[threads.Thread], news: list[Change] | None) -> None:
    wanted = {entry.id for entry in current.open}
    answers = threads.replies(_api(), found, wanted) if wanted else {}
    bundle.write_earlier(data, current, answers, news)


def _has_new_pin(git: Git, plan: Plan, since: str) -> bool:
    """Whether this round itself brings another version of an action, whoever it comes from."""
    return bool(dependencies.pins(_news(git, plan, since) or []))


def _is_private(api: Api) -> bool:
    """Whether the reviewed repository is private. One that nobody can say it of counts as public."""
    try:
        return bool(api.get(f"/repos/{os.environ['GITHUB_REPOSITORY']}")["private"])
    except GitHubError:
        return False


def _related(api: Api, about: dict[str, Any]) -> tuple[related.Found, bool]:
    """The related repositories this run can use, and whether the reviewed one is private."""
    known = _settings()
    listed = list(known.related)
    # A bot's description has the release notes of others in it.
    wanted = related.Wanted() if about["author is a bot"] else related.depends(about["description"])
    if not listed and not wanted:
        return related.Found(), False
    is_private = _is_private(api)
    access = [related.Access(api, os.environ["GH_TOKEN"])]
    if token := os.environ["RELATED_TOKEN"]:
        access.append(related.Access(_api_with(token), token))
    may_private = is_private or known.allow_private_related
    return related.look_up(access, listed, wanted, os.environ["GITHUB_SERVER_URL"], may_private=may_private), is_private


def _copy_related(work: Path, data: Path, found: related.Found, *, is_public: bool) -> tuple[str, str]:
    """Gets the related repositories. Returns the text for the prompt, and the configuration of the
    tool that fetches any of them, also at a tag. Both are empty when there are none.
    """
    if not found.repos:
        return "", ""
    states = related.copy_all(found.repos, work / related.FOLDER, data)
    print(f"Related repositories: {list(states.values()).count(related.EAGER)} copied, {len(found.repos)} in all")
    listed = related.text(found, states, fetcher.TOOL, data, is_public=is_public)
    # Also those that are there already: the version that is used can be another one.
    sources = [repo.source for repo in found.repos]
    # Both are outside the data folder, so Claude cannot read them.
    state, config = work / "related.json", work / "mcp.json"
    budget = related.Budget.of_review(_settings().timeout_minutes)
    related.save(state, sources, work / related.FOLDER, data, budget)
    config.write_text(json.dumps(fetcher.config(ROOT / "run.py", state)), encoding="utf-8")
    return listed, str(config)


def _stage(git: Git, reviewed: Identity, data: Path, changes: list[Change], about: dict[str, Any], meta: Meta) -> None:  # noqa: PLR0913, PLR0917
    data.mkdir()
    staged = staging.stage(git, reviewed.head, data / "head")
    # The list goes with the whole diff, also when the review is only about what is new.
    left_out = bundle.excluded_files(git, reviewed.merge_base, reviewed.head, _excluded())
    bundle.write(data, staged, changes, replace(meta, excluded=tuple(left_out)), about)


def _wrong_settings(git: Git, reviewed: Identity, last: str | None) -> tuple[tuple[str, ...], bool]:
    """What would be wrong in the settings after the merge, if this pull request changes them, and whether
    they are new since the last version. No exclusion and no limit applies here.
    """
    old, new = (diff.blob(git, tree, settings.FILE) for tree in (reviewed.merge_base, reviewed.head))
    is_new = last is not None and diff.blob(git, last, settings.FILE) != new
    mode, name = new
    if new == old or not name:
        return (), is_new
    if mode not in diff.REGULAR:
        return ("it is no regular file",), is_new
    if int(git.run("cat-file", "-s", name)) > settings.LARGEST:
        return ("it is too large",), is_new
    return settings.parse(git.run("cat-file", "blob", name)).problems, is_new


def _model(tier: str | None, *, is_full: bool) -> str:
    """The model for this round. tier is what a command asked for."""
    known = _settings()
    chosen = tier or (known.full_review if is_full else known.incremental_review)
    return known.weak_model if chosen == "weak" else known.strong_model


def _rules() -> tuple[str, tuple[str, ...]]:
    rules, problems = bundle.guidance(Path.cwd(), _settings().guidance)
    print(f"Review rules: {len(rules)} characters")
    for problem in problems:
        print(f"::warning::Review rules: {problem}")
    return rules, problems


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


def _write_prompt(data: Path, parts: set[str], rules: str, listed: str, *, may_fetch: bool) -> None:
    parts |= {name for name, is_wanted in ((bundle.RELATED_PART, listed), (bundle.FETCH_PART, may_fetch)) if is_wanted}
    template = (ROOT / "prompts/review.md").read_text(encoding="utf-8")
    _long_output("prompt", bundle.prompt(template, data, parts, rules, "\n\n".join(_settings().instructions), related=listed))


def _is_gapless(current: Ledger | None, reviewed: Identity) -> bool:
    """Without approvals, a round only follows the last one, which may have skipped something."""
    if _basis() is not None:
        return True
    seen_all = current.checked if current and current.checked == current.reviewed else None
    return seen_all is not None and seen_all.merge_base == reviewed.merge_base


def _before(current: Ledger | None, reviewed: Identity, known: Settings) -> Identity | None:
    """The version to compare with. One that was reviewed under other settings is none: what they left out
    would not show up as new.
    """
    return current.last(reviewed, _basis()) if current and current.basis == known.basis else None


def run_bundle() -> int:
    known = _settings()
    plan, work, reviewed = _plan(), _work(), _identity(_plan())
    git = _fetched(work, reviewed)

    api, repo, app, pr = _api(), os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], _request().pr
    current = ledger.read(notes.load(api, repo, pr, app))
    before = _before(current, reviewed, known)
    about = bundle.description(api, pr)
    is_update = about["author is a bot"] and bool(dependencies.updates(about["commit messages"], []))
    last, news, has_new_base = _compared(git, before, reviewed, is_update=is_update)
    wrong, has_new_settings = _wrong_settings(git, reviewed, last)
    about_settings: dict[str, Any] = {"problems": known.problems, "wrong_settings": wrong, "basis": known.basis}

    repos, is_private = _related(api, about)
    scope = rounds.scope(plan, current, is_comparable=last is not None, has_news=news or has_new_base or has_new_settings)
    print(f"Scope: {scope}{', with a new state of the target branch' if has_new_base else ''}, after round {current.round if current else 0}")
    seen = before.head if before else ""
    if scope == rounds.UNCHANGED:
        is_identical = last is not None and not diff.files(git, last, reviewed.head)
        _output(status=bundle.UNCHANGED, meta=Meta(bundle.UNCHANGED, 0, 0, since=seen, is_complete=is_identical, **about_settings).as_dict())
        return 0
    since = last if last and scope == rounds.INCREMENTAL else ""
    still_open = current.open if current else []
    has_new_base = has_new_base and bool(since)
    locked = locks.read(git, since or reviewed.merge_base, reviewed.head, _excluded())
    # For check-answer. Outside the data folder, so Claude cannot read it.
    is_all_new = has_new_base or is_update or _has_new_pin(git, plan, since)
    state = {"since": since, "known": [entry.id for entry in still_open], "is_all_new": is_all_new, "locked": locked.lines}
    (work / "round.json").write_text(json.dumps(state), encoding="utf-8")
    meta, changes = _measured(git, plan, since)
    if meta.status == bundle.NOTHING and is_update:
        # The release notes are worth a look, also when only lock files change.
        meta = replace(meta, status=bundle.REVIEW)
    meta = replace(
        meta,
        model=_model(plan.options.tier, is_full=not since),
        effort=plan.options.effort or known.effort,
        since=seen if since else "",
        **about_settings,
    )
    meta = replace(meta, is_complete=not since or _is_gapless(current, reviewed), has_new_base=has_new_base)
    print(f"{meta.status}: {meta.count} files, {meta.size} changed lines, {len(meta.excluded)} files excluded")
    data, mcp_config = work / "data", ""
    if meta.status == bundle.REVIEW:
        report = dependencies.look_up(api, about["commit messages"], changes)
        print(f"Dependencies: {len(report.updates)} updates, {len(report.pins)} new pins, {len(report.wrong)} of them wrong")
        rules, unread = _rules()
        meta = replace(meta, wrong_pins=report.wrong, unknown_pins=report.unknown, unmerged=repos.unmerged, unused=repos.unused, unread_rules=unread)
        _stage(git, reviewed, data, changes, about, meta)
        parts = {bundle.INCREMENTAL_PART if since else bundle.FULL_PART, *_write_updates(data, report, locked)}
        if repos.unmerged:
            parts.add(bundle.DEPENDS_PART)
        if current:
            _write_earlier(data, current, threads.of(api, repo, pr, app), _news(git, plan, since))
            parts.add(bundle.EARLIER_PART)
        if before and has_new_base:
            bundle.write_base(data, diff.read(git, before.merge_base, reviewed.merge_base, _excluded()))
            parts.add(bundle.BASE_PART)
        listed, mcp_config = _copy_related(work, data, repos, is_public=not is_private)
        _write_prompt(data, parts, rules, listed, may_fetch=bool(mcp_config))
    _output(status=meta.status, meta=meta.as_dict(), model=meta.model, effort=meta.effort, data_dir=str(data), mcp_config=mcp_config)
    return 0


def run_check_answer() -> int:
    """The last step that knows the tokens: nothing leaves the job with one of them in it."""
    raw = Path(os.environ["ANSWER_FILE"]).read_text(encoding="utf-8")
    git, plan = Git(_work() / "objects.git"), _plan()
    state = json.loads((_work() / "round.json").read_text(encoding="utf-8"))
    _, changes = _measured(git, plan, state["since"])
    try:
        # With a new state of the target branch or a new dependency, a problem in old code can be new.
        news = None if state["is_all_new"] else _news(git, plan, state["since"])
        locked = {(path, side, line) for path, side, line in state["locked"]}
        answer = contract.parse(raw, changes, news, state["known"], locked)
    except InvalidAnswer as error:
        print(f"::error::Claude's answer cannot be used: {error}")
        return 1
    # As Claude wrote it, and as it is after sorting and cutting.
    found = [*leaks.texts(json.loads(raw)), *leaks.texts(answer.as_dict())]
    if leaks.has_token("\n".join(found), (os.environ["CLAUDE_TOKEN"], os.environ["GH_TOKEN"], os.environ["RELATED_TOKEN"])):
        print("::error::Claude's answer contains one of the job's tokens, so it is discarded.")
        return 1
    if any(leaks.has_credential(text) for text in found):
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


def run_check_session() -> int:
    messages = json.loads(Path(os.environ["EXECUTION_FILE"]).read_text(encoding="utf-8"))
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
    "check-session": run_check_session,
    "serve-related": run_serve_related,
    "publish": run_publish,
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
