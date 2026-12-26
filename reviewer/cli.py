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
import re
import secrets
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from reviewer import (
    accept,
    approval,
    checks,
    fetcher,
    gate,
    identity,
    prepare,
    publish,
    reactions,
    related,
    session,
    settings,
    start,
    threads,
    trace,
)
from reviewer.bundle import Meta
from reviewer.contract import Answer
from reviewer.github import Api, GitHub, GitHubError
from reviewer.settings import Settings
from reviewer.start import Plan, Request
from reviewer.task import Task, basis_of

FALLBACK_API = "https://api.github.com"
# GitHub Apps had Iv1. and 16 more characters, and have Iv23li and 14 more now.
CLIENT_ID = re.compile(r"Iv[\w.]{18}", re.ASCII)
CLIENT_ID_LENGTH = 20
SETUP = "https://github.com/leinardi/ai-code-review/blob/main/docs/setup.md"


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
    plan = start.plan(_api(), os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], _request(), basis_of(known), known.skip)
    print(f"{plan.status}: {plan.reason}. {plan.identity or ''} Options: {plan.options}")
    _output(status=plan.status, plan=plan.as_dict())
    return 0


def _work() -> Path:
    """The review job's own folder, outside the workspace."""
    return Path(os.environ["RUNNER_TEMP"]) / "ai-code-review"


def _plan() -> Plan:
    return Plan.read(json.loads(os.environ["PLAN"]))


def _task() -> Task:
    known, access = _settings(), [related.Access(_api(), os.environ["GH_TOKEN"])]
    if token := os.environ["RELATED_TOKEN"]:
        access.append(related.Access(_api_with(token), token))
    return Task(os.environ["GITHUB_SERVER_URL"], os.environ["GITHUB_REPOSITORY"], _work(), known, _plan(), tuple(access))


def run_bundle() -> int:
    prepared = prepare.review(_task(), os.environ["APP_SLUG"], _request().pr)
    if prepared.prompt:
        _long_output("prompt", prepared.prompt)
    _output(**prepared.outputs)
    return 0


def run_check_answer() -> int:
    """The last step that knows the tokens."""
    raw = Path(os.environ["ANSWER_FILE"]).read_text(encoding="utf-8")
    answer = prepare.checked(_task(), raw, os.environ["CLAUDE_TOKEN"])
    if answer is None:
        return 1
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
    _output(answer_file=str(path), usage=trace.usage(messages))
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
        Meta.read(meta | (_optional("USAGE") or {})) if meta else None,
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
