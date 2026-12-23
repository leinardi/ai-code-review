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
import sys
from collections.abc import Callable
from pathlib import Path

from reviewer import gate, publish, session, start, threads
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


def _request() -> Request:
    return Request(**json.loads(os.environ["REQUEST"]))


def run_gate() -> int:
    settings = gate.Settings(os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], gate.bot_names(os.environ["ALLOWED_BOTS"]))
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    decision = gate.decide(_api(), settings, os.environ["GITHUB_EVENT_NAME"], event)
    print(f"{'Review' if decision.run else 'No review'}: {decision.reason}")
    request = {name: getattr(decision, name) for name in ("trigger", "action", "pr", "command", "target")}
    _output(run=decision.run, group=decision.group, fork=bool(decision.target), pr=decision.pr, request=request)
    return 0


def run_start() -> int:
    plan = start.plan(_api(), os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], _request())
    print(f"{plan.status}: {plan.reason}. {plan.identity or ''} Options: {plan.options}")
    _output(status=plan.status, plan=plan.as_dict())
    return 0


def run_check_session() -> int:
    messages = json.loads(Path(os.environ["EXECUTION_FILE"]).read_text(encoding="utf-8"))
    problems = session.problems(messages, os.environ["DATA_DIR"])
    for problem in problems:
        print(f"::error::Claude Code did not start as expected, so its result is discarded: {problem}")
    return 1 if problems else 0


def run_publish() -> int:
    stop = os.environ.get("STOP_AFTER_POST") == "true"
    context = publish.Context(_api(), os.environ["GITHUB_REPOSITORY"], os.environ["APP_SLUG"], _request(), stop)
    plan = Plan.read(json.loads(os.environ["PLAN"])) if os.environ["PLAN"] else None
    job = publish.Job(os.environ["REVIEW_RESULT"], plan, os.environ["REVIEW_TEXT"], os.environ["RUN_URL"])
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
