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
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from reviewer import bundle, contract, gate, leaks, publish, reactions, session, staging, start, threads
from reviewer.bundle import Meta
from reviewer.contract import Answer, InvalidAnswer
from reviewer.diff import Change, Git
from reviewer.github import GitHub, GitHubError
from reviewer.start import Plan, Request

FALLBACK_API = "https://api.github.com"


def _api() -> GitHub:
    return GitHub(os.environ["GH_TOKEN"], os.environ["GITHUB_REPOSITORY"], os.environ.get("GITHUB_API_URL", FALLBACK_API))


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


def _request() -> Request:
    return Request(**json.loads(os.environ["REQUEST"]))


def run_gate() -> int:
    settings = gate.Settings(os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], gate.bot_names(os.environ["ALLOWED_BOTS"]))
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    decision = gate.decide(_api(), settings, os.environ["GITHUB_EVENT_NAME"], event)
    print(f"{'Review' if decision.run else 'No review'}: {decision.reason}")
    if decision.run:
        reactions.start(_api(), decision.pr)
    request = {name: getattr(decision, name) for name in ("trigger", "action", "pr", "command", "target")}
    _output(run=decision.run, group=decision.group, fork=bool(decision.target), pr=decision.pr, request=request)
    return 0


def run_start() -> int:
    plan = start.plan(_api(), os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], _request())
    print(f"{plan.status}: {plan.reason}. {plan.identity or ''} Options: {plan.options}")
    _output(status=plan.status, plan=plan.as_dict())
    return 0


def _work() -> Path:
    """The review job's own folder, outside the workspace."""
    return Path(os.environ["RUNNER_TEMP"]) / "ai-code-review"


def _plan() -> Plan:
    return Plan.read(json.loads(os.environ["PLAN"]))


def _measured(git: Git, plan: Plan) -> tuple[Meta, list[Change]]:
    limit = int(os.environ["MAX_CHANGED_LINES"]) * (bundle.COMMAND_FACTOR if plan.command else 1)
    if plan.identity is None:
        raise ValueError("a review without an identity")
    return bundle.measure(git, plan.identity, bundle.patterns(os.environ["EXCLUDE"]), limit)


def run_bundle() -> int:
    plan, work = _plan(), _work()
    if plan.identity is None:
        raise ValueError("a review without an identity")
    work.mkdir(parents=True)
    git = Git(work / "objects.git")
    url = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}"
    git.fetch(url, os.environ["GH_TOKEN"], plan.identity.head, plan.identity.merge_base)
    meta, changes = _measured(git, plan)
    model = os.environ["LATE_MODEL"] if plan.options.tier == "weak" else os.environ["MODEL"]
    meta = replace(meta, model=model, effort=plan.options.effort or os.environ["EFFORT"])
    print(f"{meta.status}: {meta.count} files, {meta.size} changed lines, {len(meta.excluded)} files excluded")
    data = work / "data"
    if meta.status == bundle.REVIEW:
        data.mkdir()
        staged = staging.stage(git, plan.identity.head, data / "head")
        bundle.write(data, staged, changes, meta, bundle.description(_api(), _request().pr))
        template = (Path(__file__).resolve().parent.parent / "prompts/review-full.md").read_text(encoding="utf-8")
        rules = bundle.guidance(Path.cwd(), os.environ["GUIDANCE_FILE"])
        print(f"Review rules: {len(rules)} characters from {os.environ['GUIDANCE_FILE'] or 'no file'}")
        _long_output("prompt", bundle.prompt(template, data, rules, os.environ["EXTRA_PROMPT"]))
    _output(status=meta.status, meta=meta.as_dict(), model=meta.model, effort=meta.effort, data_dir=str(data))
    return 0


def run_check_answer() -> int:
    """The last step that knows the tokens: nothing leaves the job with one of them in it."""
    raw = Path(os.environ["ANSWER_FILE"]).read_text(encoding="utf-8")
    _, changes = _measured(Git(_work() / "objects.git"), _plan())
    try:
        answer = contract.parse(raw, changes)
    except InvalidAnswer as error:
        print(f"::error::Claude's answer cannot be used: {error}")
        return 1
    # As Claude wrote it, and as it is after sorting and cutting.
    found = [*leaks.texts(json.loads(raw)), *leaks.texts(answer.as_dict())]
    if leaks.has_token("\n".join(found), (os.environ["CLAUDE_TOKEN"], os.environ["GH_TOKEN"])):
        print("::error::Claude's answer contains one of the job's tokens, so it is discarded.")
        return 1
    if any(leaks.has_credential(text) for text in found):
        print("::error::Claude's answer contains what looks like a credential, so it is discarded.")
        return 1
    print(f"{len(answer.findings)} findings, {sum(finding.is_inline for finding in answer.findings)} on lines of the diff")
    _output(answer=answer.as_dict())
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
    problems = session.problems(messages, os.environ["DATA_DIR"])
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


def run_publish() -> int:
    stop = os.environ.get("STOP_AFTER_POST") == "true"
    context = publish.Context(_api(), os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], _request(), stop)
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
    if not is_done:
        print("::error::The review failed, see the review job.")
    return 0 if is_done else 1


def run_list_threads() -> int:
    _output(threads=threads.unresolved(_api(), os.environ["GITHUB_REPOSITORY"], _request().pr, os.environ["APP_SLUG"]))
    return 0


def run_resolve() -> int:
    wanted = json.loads(os.environ["THREADS"])
    done = threads.resolve(_api(), os.environ["GITHUB_REPOSITORY"], int(os.environ["PR"]), os.environ["APP_SLUG"], wanted)
    print(f"Resolved {len(done)} of {len(wanted)} threads.")
    return 0


COMMANDS: dict[str, Callable[[], int]] = {
    "gate": run_gate,
    "start": run_start,
    "bundle": run_bundle,
    "check-answer": run_check_answer,
    "explain-failure": run_explain_failure,
    "check-session": run_check_session,
    "publish": run_publish,
    "list-threads": run_list_threads,
    "resolve": run_resolve,
}


def main(args: list[str]) -> int:
    if len(args) != 1 or args[0] not in COMMANDS:
        print(f"usage: run.py {{{','.join(COMMANDS)}}}", file=sys.stderr)
        return 2
    try:
        return COMMANDS[args[0]]()
    except GitHubError as error:
        print(f"::error::{error}")
        return 1
