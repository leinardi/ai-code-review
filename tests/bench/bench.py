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
"""Runs the reviewer on fixed cases and measures it. See README.md.

It uses the Claude plan of whoever is logged in, so it is no part of make test or CI. Only run and
matrix start Claude: the other commands read what is there.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from statistics import mean
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests/unit"), str(HERE)]

import case as cases
import scoring
import server
from case import Case, Step
from fakes import APP, OWNER, REPO, FakeGitHub, pull
from reviewer import acceptance, ledger, notes, session, staging, trace
from reviewer.ledger import Ledger

PR = 7
OWNER_ID = 1
BRANCH = "main"
# Production says "user". On a runner there is nothing in that place, but here it is the developer's own
# configuration. With --restricted, Claude Code loads nothing from the two places that this one names.
SOURCES = ("--setting-sources", "user")
NO_SOURCES = ("--setting-sources", "project,local")
STEP = "Prepare the arguments"
PIN = re.compile(r"anthropics/claude-code-action@([0-9a-f]{40})")
INSTALLED = re.compile(r'claudeCodeVersion = "([0-9.]+)"')
ACTION = "https://raw.githubusercontent.com/anthropics/claude-code-action/{}/src/entrypoints/run.ts"
PACKAGE = "@anthropic-ai/claude-code"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# What Claude Code needs to start and to find its login. The rest of the environment is the developer's.
PASSED = ("HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "TMPDIR", "XDG_RUNTIME_DIR", "CLAUDE_CONFIG_DIR", "HTTPS_PROXY", "NO_PROXY")
# Anthropic can switch parts of Claude Code on and off from outside. Without that, two measurements have the
# same conditions. A new runner starts without these switches too.
FIXED = {"DISABLE_AUTOUPDATER": "1", "DISABLE_GROWTHBOOK": "1"}
DONE, FAILED, LIMIT, SKIPPED = "done", "failed", "usage limit", "not started"
WIDEST = 160


class Failed(Exception):
    """A run without a result. The text says why."""


class Limited(Failed):
    """The Claude plan has no usage left."""


def bench_dir() -> Path:
    return Path(os.environ.get("AI_REVIEW_BENCH_DIR") or Path.home() / ".local/share/ai-code-review-bench").expanduser().resolve()


def say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def save(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


# The steps of review.yaml


@dataclass(frozen=True)
class Runner:
    """Stands for the runner of the review job. repo is the checkout whose reviewer is measured."""

    repo: Path
    work: Path
    address: str
    token: str

    @property
    def workspace(self) -> Path:
        return self.work / "workspace"

    def step(self, name: str, temp: Path, **values: str) -> dict[str, str]:
        """Runs one command of run.py as a step does, and returns its outputs."""
        temp.mkdir(parents=True, exist_ok=True)
        output = temp / f"output-{name}"
        output.touch()
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.work),
            "RUNNER_TEMP": str(temp),
            "GITHUB_OUTPUT": str(output),
            "GITHUB_SERVER_URL": f"file://{self.work}/server",
            "GITHUB_API_URL": self.address,
            "GITHUB_REPOSITORY": REPO,
            "GITHUB_RUN_ATTEMPT": "1",
            "GH_TOKEN": self.token,
            "APP_SLUG": APP,
            "REQUEST": json.dumps({"trigger": "auto", "action": "synchronize", "pr": PR, "command": 0, "target": ""}),
            **values,
        }
        command = [sys.executable, "-I", "-B", str(self.repo / "run.py"), name]
        done = subprocess.run(command, cwd=self.workspace, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
        (temp / f"log-{name}").write_text(done.stdout, encoding="utf-8")
        if done.returncode:
            errors = [line.removeprefix("::error::") for line in done.stdout.splitlines() if line.startswith("::error::")]
            raise Failed(f"{name}: {' '.join(errors) or done.stdout.strip()[-1000:]}")
        return outputs(output.read_text(encoding="utf-8"))


def outputs(text: str) -> dict[str, str]:
    """The content of a GITHUB_OUTPUT file."""
    found = {}
    lines = iter(text.splitlines())
    for line in lines:
        name, mark, end = line.partition("<<")
        if mark and "=" not in name:
            value = []
            for part in lines:
                if part == end:
                    break
                value.append(part)
            found[name] = "\n".join(value)
        else:
            name, _, single = line.partition("=")
            found[name] = single
    return found


def script_of(action: str, step: str) -> tuple[set[str], str]:
    """The variables and the script of a step of an action.yaml, as this repository writes them."""
    [text] = re.findall(rf"^    - name: {re.escape(step)}\n(.*?)(?=^    (?:- |#)|\Z)", action, re.MULTILINE | re.DOTALL)
    before, script = text.split("      run: |\n")
    names = set(re.findall(r"^        ([A-Z_]+):", before, re.MULTILINE))
    return names, "".join(line[8:] or "\n" for line in script.splitlines(keepends=True))


def arguments(repo: Path, temp: Path, bundle: dict[str, str]) -> list[str]:
    """What review/action.yaml gives Claude Code, made by its own script, but for the setting sources."""
    action = (repo / "review/action.yaml").read_text(encoding="utf-8")
    names, script = script_of(action, STEP)
    [turns] = re.findall(r'^  max-turns:\n(?:    .*\n)*?    default: "(\d+)"', action, re.MULTILINE)
    values = {
        "SCHEMA": str(repo / "prompts/findings.schema.json"),
        "DATA_DIR": bundle["data-dir"],
        "MODEL": bundle["model"],
        "EFFORT": bundle["effort"],
        "MAX_TURNS": turns,
        "MCP_CONFIG": bundle["mcp-config"],
    }
    if names != set(values):
        raise Failed(f"the step {STEP} has other variables now: {', '.join(sorted(names))}")
    output = temp / "output-arguments"
    output.touch()
    env = {**values, "PATH": os.environ["PATH"], "GITHUB_OUTPUT": str(output)}
    done = subprocess.run(["bash", "-c", script], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
    if done.returncode:
        raise Failed(f"arguments: {done.stdout.strip()}")
    return without_user_settings(shlex.split(outputs(output.read_text(encoding="utf-8"))["arguments"]))


def without_user_settings(given: list[str]) -> list[str]:
    places = [index for index in range(len(given)) if tuple(given[index : index + 2]) == SOURCES]
    if len(places) != 1:
        raise Failed(f"review/action.yaml does not have {' '.join(SOURCES)} once")
    return [*given[: places[0]], *NO_SOURCES, *given[places[0] + 2 :]]


# Claude Code


def claude_version(repo: Path) -> str:
    """The version that the pinned claude-code-action installs."""
    [pin] = set(PIN.findall((repo / "review/action.yaml").read_text(encoding="utf-8")))
    known = bench_dir() / "claude" / f"{pin}.version"
    if not known.exists():
        with urllib.request.urlopen(ACTION.format(pin), timeout=30) as response:
            found = INSTALLED.findall(response.read().decode("utf-8"))
        if len(found) != 1:
            raise SystemExit("claude-code-action does not say which Claude Code it installs. Give --claude-version.")
        known.parent.mkdir(parents=True, exist_ok=True)
        known.write_text(found[0], encoding="utf-8")
    return known.read_text(encoding="utf-8").strip()


def claude_code(version: str) -> Path:
    """The program in this version, installed next to the results."""
    if not NAME.fullmatch(version):
        raise SystemExit(f"{version} is no version")
    folder = bench_dir() / "claude" / version
    program = folder / "node_modules/.bin/claude"
    if not program.exists():
        say(f"Installing Claude Code {version}")
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(["npm", "install", "--prefix", str(folder), "--no-audit", "--no-fund", "--silent", f"{PACKAGE}@{version}"], check=True)
    said = subprocess.run([str(program), "--version"], check=True, stdout=subprocess.PIPE, text=True).stdout
    if said.split()[:1] != [version]:
        raise SystemExit(f"{program} says it is {said.strip()}")
    return program


def ask(program: Path, given: list[str], prompt: str, workspace: Path, out: Path, seconds: float) -> list[dict[str, Any]]:  # noqa: PLR0913, PLR0917
    """One session. The transcript is in out, also when it fails, and its messages are returned."""
    command = [str(program), "-p", "--output-format", "stream-json", "--verbose", "--no-session-persistence", *given]
    env = {name: os.environ[name] for name in PASSED if name in os.environ} | FIXED
    with (
        (out / "transcript.jsonl").open("wb") as stdout,
        (out / "claude.log").open("wb") as stderr,
        subprocess.Popen(command, cwd=workspace, env=env, stdin=subprocess.PIPE, stdout=stdout, stderr=stderr, start_new_session=True) as process,
    ):
        try:
            process.communicate(prompt.encode(), timeout=seconds)
        except BaseException as error:
            os.killpg(process.pid, signal.SIGKILL)
            if isinstance(error, subprocess.TimeoutExpired):
                raise Failed(f"Claude did not finish in {seconds:.0f} seconds") from None
            raise
    messages = transcript(out)
    if session.limit_resets(messages) is not None:
        raise Limited("The Claude plan has no usage left")
    if process.returncode:
        end = next((str(message.get("result") or message.get("subtype")) for message in messages if message.get("type") == "result"), "")
        raise Failed(f"Claude Code ended with {process.returncode}: {end or (out / 'claude.log').read_text(encoding='utf-8')[-500:]}")
    return messages


def transcript(out: Path) -> list[dict[str, Any]]:
    """The messages of a run. A line that a killed session left half written is dropped."""
    path = out / "transcript.jsonl"
    found = []
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        try:
            found.append(json.loads(line))
        except ValueError:
            continue
    return found


# One run


@dataclass(frozen=True)
class Job:
    """model and effort are empty for those that production would take."""

    case: str
    prefix: str
    number: int
    repo: Path
    program: Path
    model: str = ""
    effort: str = ""

    @property
    def tag(self) -> str:
        return "-".join(part for part in (self.prefix, self.case, self.model, self.effort, str(self.number)) if part)

    @property
    def out(self) -> Path:
        return bench_dir() / "runs" / self.tag


def git(folder: Path, *args: str) -> str:
    who = {f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER") for key, value in (("NAME", "Sam"), ("EMAIL", "sam@example.com"))}
    env = {"PATH": os.environ["PATH"], "HOME": str(folder), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", **who}
    return subprocess.run(["git", *args], cwd=folder, env=env, check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def has_commit(source: str) -> bool:
    return not subprocess.run(["git", "cat-file", "-e", f"{source}^{{commit}}"], cwd=ROOT, stderr=subprocess.DEVNULL, check=False).returncode


def _take(folder: Path, source: str) -> None:
    """Makes the files of this commit of the bench's own repository the next version. Its history stays out."""
    if not has_commit(source):
        raise Failed(f"{ROOT} does not have the commit {source}. If it is a shallow clone, run git fetch --unshallow there.")
    git(folder, "fetch", "--quiet", "--no-tags", "--depth=1", str(ROOT), source)
    git(folder, "read-tree", "--reset", "-u", source)


def commit(folder: Path, step: Step) -> str:
    if step.source:
        _take(folder, step.source)
    if step.patch:
        git(folder, "apply", "--index", str(step.patch))
    for name, content in step.files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755 if content.startswith("#!") else 0o644)
    git(folder, "add", "--all")
    git(folder, "commit", "--quiet", "--message", step.message)
    return git(folder, "rev-parse", "HEAD")


def wanted_settings(raw: str, model: str, effort: str) -> str:
    """The settings of the step, with the model and the effort that were asked for."""
    known = json.loads(raw)
    known |= {"strong_model": model, "weak_model": model} if model else {}
    return json.dumps(known | ({"effort": effort} if effort else {}))


def start(origin: Path, case: Case) -> str:
    """The repository of a case with its target branch. The branch of the pull request is checked out."""
    origin.mkdir(parents=True)
    git(origin, "init", "--quiet", f"--initial-branch={BRANCH}")
    git(origin, "config", "uploadpack.allowAnySHA1InWant", "true")
    base = commit(origin, case.base)
    git(origin, "switch", "--quiet", "--create", "change")
    return base


def review(job: Job, case: Case, out: Path, work: Path) -> dict[str, Any]:
    """The review job and the publish job for each push. Only the last push is for Claude."""
    origin = work / "server" / REPO
    base = start(origin, case)
    git(work, "clone", "--quiet", "--depth=1", f"--branch={BRANCH}", f"file://{origin}", "workspace")
    # Claude can read this address.
    git(work / "workspace", "remote", "set-url", "origin", f"https://github.com/{REPO}")
    github = FakeGitHub(pull(PR, title=case.title, body=case.description))
    github.others[f"/repos/{REPO}"] = {"private": False, "owner": _owner()}
    github.messages = []
    with server.serve(github) as address:
        runner = Runner(job.repo, work, address, secrets.token_hex(20))
        for number, step in enumerate(case.steps, 1):
            head = commit(origin, step)
            github.messages.append(step.message)
            github.pulls[PR]["head"]["sha"] = head
            github.merge_bases[BRANCH, head] = base
            scripted = case.answer if number < len(case.steps) else None
            answer = _round(runner, job, work / f"temp{number}", out, scripted)
            if scripted and case.accept:
                _accept(runner, job, github, work / f"temp{number}b", case.accept)
    known = ledger.read(notes.load(github, REPO, PR, APP))
    if known is None:
        raise Failed("publish: the summary has no record")
    (out / "summary.md").write_text(github.summary.partition("<!-- ai-code-review")[0], encoding="utf-8")
    return result_of(answer, known)


def _owner() -> dict[str, Any]:
    return {"login": OWNER, "id": OWNER_ID, "type": "User"}


def _accept(runner: Runner, job: Job, github: FakeGitHub, temp: Path, reason: str) -> None:
    """The gate and the publish job for the owner's comment. An older reviewer does not know this command."""
    settings = wanted_settings(runner.step("settings", temp)["settings"], job.model, job.effort)
    known = {"SETTINGS": settings, "HAS_CHECKS": "true"}
    note = github.write(github.comments, f"/review accept {reason}", author=github.actor(OWNER, "User"))
    comment = {"id": note["databaseId"], "body": note["body"], "user": _owner(), "created_at": note["updatedAt"]}
    issue = {"number": PR, "pull_request": {}}
    save(temp / "event.json", {"action": "created", "comment": comment, "issue": issue, "repository": {"owner": _owner()}})
    gate = runner.step("gate", temp, **known, GITHUB_EVENT_NAME="issue_comment", GITHUB_EVENT_PATH=str(temp / "event.json"))
    if gate.get("accept") != "true":
        raise Failed("gate: this reviewer cannot accept findings")
    known |= {"REQUEST": gate["request"], "REVIEW_RESULT": "skipped", "PLAN": "", "META": "", "ANSWER": "", "LIMIT_RESETS": ""}
    runner.step("publish", temp, **known, STOP_AFTER_POST="false", RUN_URL="https://github.test/run")
    if not acceptance.read(notes.load(github, REPO, PR, APP)):
        raise Failed("publish: nothing was accepted")


def _round(runner: Runner, job: Job, temp: Path, out: Path, scripted: dict[str, Any] | None) -> dict[str, Any]:
    """One round, with the answer that is given or else Claude's. Returns the checked answer."""
    settings = runner.step("settings", temp)
    known = {"SETTINGS": wanted_settings(settings["settings"], job.model, job.effort)}
    known["PLAN"] = runner.step("start", temp, **known)["plan"]
    bundle = runner.step("bundle", temp, **known, RELATED_TOKEN="")
    if bundle["status"] != "review":
        raise Failed(f"bundle: {bundle['status']}")
    raw = temp / "claude-answer.json"
    if scripted is None:
        (out / "prompt.md").write_text(bundle["prompt"], encoding="utf-8")
        given = arguments(runner.repo, temp, bundle)
        save(out / "arguments.json", given)
        messages = ask(job.program, given, bundle["prompt"], runner.workspace, out, 60 * int(settings["timeout-minutes"]))
        save(temp / "execution.json", messages)
        checked = {"EXECUTION_FILE": str(temp / "execution.json"), "DATA_DIR": bundle["data-dir"], "MCP_CONFIG": bundle["mcp-config"]}
        raw = Path(runner.step("check-session", temp, **checked)["answer-file"])
        shutil.copy(raw, out / "answer.json")
    else:
        save(raw, scripted)
    tokens = {"CLAUDE_TOKEN": secrets.token_hex(20), "RELATED_TOKEN": ""}
    answer = runner.step("check-answer", temp, **known, **tokens, ANSWER_FILE=str(raw))["answer"]
    posted = {"REVIEW_RESULT": "success", "META": bundle["meta"], "ANSWER": answer, "LIMIT_RESETS": "", "HAS_CHECKS": "true"}
    runner.step("publish", temp, **known, **posted, STOP_AFTER_POST="false", RUN_URL="https://github.test/run")
    found: dict[str, Any] = json.loads(answer)
    return found


def result_of(answer: dict[str, Any], known: Ledger) -> dict[str, Any]:
    """What scoring needs, from the checked answer and the record in the summary. The record has the
    verdict, with what was accepted, and says which findings block.
    """
    blocking = {entry.id for entry in known.entries if entry.is_blocking}
    findings = [{**finding, "blocks": f"r{known.round}.{index}" in blocking} for index, finding in enumerate(answer["findings"], 1)]
    return {"verdict": known.result, "findings": findings, "accounts": {item["id"]: item["status"] for item in answer["earlier"]}}


def scored(case: Case, result: dict[str, Any]) -> dict[str, Any]:
    return scoring.score(case, result["findings"], result["accounts"], result["verdict"])


def version_of(repo: Path) -> dict[str, Any]:
    """Which reviewer this is. The hashes tell two versions apart that are not committed."""
    files = [
        repo / "prompts/review.md",
        repo / "prompts/findings.schema.json",
        repo / "review/action.yaml",
        *sorted((repo / "reviewer").glob("*.py")),
    ]
    whole = hashlib.sha256(b"".join(path.read_bytes() for path in files)).hexdigest()[:12]
    prompt = hashlib.sha256(files[0].read_bytes()).hexdigest()[:12]
    return {"commit": git(repo, "rev-parse", "HEAD"), "is_changed": bool(git(repo, "status", "--porcelain")), "code": whole, "prompt": prompt}


def run(job: Job, limit: threading.Event) -> dict[str, Any]:
    """One review, from the case to its score. A run that fails keeps what there is, and has no score."""
    case, out = cases.load(job.case), job.out
    about: dict[str, Any] = {name: getattr(job, name) for name in ("tag", "prefix", "case", "number", "model", "effort")}
    if limit.is_set():
        return about | {"status": SKIPPED, "reason": "another run has reached the usage limit"}
    out.mkdir(parents=True)
    # Claude sees this path, so it says nothing about a benchmark or the case. It is moved to the results at
    # the end.
    work = Path(tempfile.mkdtemp(prefix="runner-")).resolve()
    about |= {"started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "work": str(work), "repo": str(job.repo), "version": version_of(job.repo)}
    say(f"{job.tag}: started")
    try:
        result = review(job, case, out, work)
        save(out / "result.json", result)
        about |= {"status": DONE, "reason": ""}
    except Limited as error:
        limit.set()
        about |= {"status": LIMIT, "reason": str(error)}
    except (Failed, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        about |= {"status": FAILED, "reason": str(error) if isinstance(error, Failed) else repr(error)}
    finally:
        shutil.move(work, out / "work")
    messages = transcript(out)
    start = next((message for message in messages if message.get("subtype") == "init"), {})
    about |= {"claude_code": start.get("claude_code_version"), "used_model": start.get("model")}
    save(out / "meta.json", about)
    if about["status"] == DONE:
        save(out / "score.json", scored(case, result))
    say(f"{job.tag}: {about['status']}{f' ({about["reason"]})' if about['reason'] else ''}. {trace.line(messages)}")
    return about


def run_all(jobs: Sequence[Job], at_once: int) -> int:
    for job in jobs:
        if not NAME.fullmatch(job.tag):
            raise SystemExit(f"{job.tag} is no name for a folder")
        cases.load(job.case)
        if job.out.exists():
            raise SystemExit(f"{job.out} is there already. Take another --prefix.")
    say(f"{len(jobs)} runs, {at_once} at once. Each uses the Claude plan. Results: {bench_dir() / 'runs'}")
    limit = threading.Event()
    with ThreadPoolExecutor(at_once) as pool:
        found = list(pool.map(lambda job: run(job, limit), jobs))
    skipped = [item["tag"] for item in found if item["status"] == SKIPPED]
    print(report([_entry(job.out) for job in jobs if job.out.exists()]))
    if skipped:
        print(f"\nNot started, because the plan has no usage left: {', '.join(skipped)}")
    return 0 if all(item["status"] == DONE for item in found) else 1


# Reading the results


@dataclass(frozen=True)
class Entry:
    """A run on disk."""

    out: Path
    meta: dict[str, Any]
    score: dict[str, Any] | None
    messages: list[dict[str, Any]]

    @property
    def numbers(self) -> trace.Numbers:
        return trace.numbers(self.messages)


def _entry(out: Path) -> Entry:
    path = out / "score.json"
    return Entry(out, load(out / "meta.json"), load(path) if path.exists() else None, transcript(out))


def entries(selected: str) -> list[Entry]:
    """The runs of a prefix, or with PREFIX/MODEL only those with that --model."""
    prefix, _, model = selected.partition("/")
    paths = sorted((bench_dir() / "runs").glob("*/meta.json"))
    found = [_entry(path.parent) for path in paths if load(path)["prefix"] == prefix]
    found = [entry for entry in found if not model or entry.meta["model"] == model]
    if not found:
        raise SystemExit(f"There are no runs of {selected}")
    return found


def table(head: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    lines = [head, ["---"] * len(head), *rows]
    return "\n".join(f"| {' | '.join(str(cell) for cell in row)} |" for row in lines)


def totals(found: Sequence[Entry]) -> list[object]:
    """The cells of one row. Only finished runs count, and the first cell says how many there are."""
    done = [(entry.score, entry.numbers) for entry in found if entry.score is not None]
    if not done:
        return [f"0/{len(found)}", *[""] * 9]
    scores, counts = [score for score, _ in done], [numbers for _, numbers in done]

    def total(name: str) -> int:
        return sum(len(score[name]) for score in scores)

    bugs = sum(score["bugs"] for score in scores)
    undecided = total("undecided")
    recall = f"{total('found')}/{bugs}{f' ({undecided} unsure)' if undecided else ''}" if bugs else "-"
    known = sum(len(score["earlier"]) for score in scores)
    return [
        f"{len(done)}/{len(found)}",
        recall,
        total("false_blockers"),
        total("extra") + total("repeated"),
        f"{known - total('wrong_status')}/{known}" if known else "-",
        f"{sum(score['is_verdict_right'] for score in scores)}/{len(done)}",
        round(mean(numbers.seconds for numbers in counts)),
        f"{mean(numbers.turns for numbers in counts):.1f}",
        f"{mean(numbers.tokens_in for numbers in counts) / 1000:.0f}k",
        f"{mean(numbers.output for numbers in counts) / 1000:.1f}k",
    ]


COLUMNS = ("Done", "Bugs found", "False blockers", "Extra", "Earlier right", "Verdict right", "Seconds", "Turns", "Tokens in", "Out")


def report(found: Sequence[Entry]) -> str:
    groups: dict[tuple[str, str, str], list[Entry]] = {}
    for entry in found:
        groups.setdefault((entry.meta["case"], entry.meta["model"] or "default", entry.meta["effort"] or "default"), []).append(entry)
    rows = [[*key, *totals(group)] for key, group in groups.items()]
    text = table(("Case", "Model", "Effort", *COLUMNS), [*rows, ["all", "", "", *totals(found)]])
    return "\n".join([text, "", *_details(found)]).rstrip()


def _details(found: Sequence[Entry]) -> list[str]:
    """What a person should look at."""
    lines = []
    for entry in found:
        if entry.score is None:
            lines.append(f"- {entry.meta['tag']}: {entry.meta['status']}: {short(entry.meta['reason'])}")
            continue
        for name in ("missed", "wrong_weight", "wrong_status"):
            lines += [f"- {entry.meta['tag']}: {name.replace('_', ' ')}: {item}" for item in entry.score[name]]
        for name in ("false_blockers", "unsure", "repeated", "known", "extra"):
            for item in entry.score.get(name, []):
                about = f" [{', '.join(item.get('maybe', item.get('of', [])))}]" if name in ("unsure", "repeated", "known") else ""
                lines.append(f"- {entry.meta['tag']}: {name.replace('_', ' ')}{about}: {item['severity']}, {item['place']}: {item['title']}")
    return lines


def compare(old: str, new: str) -> str:
    before, after = entries(old), entries(new)
    names = sorted({entry.meta["case"] for entry in [*before, *after]})
    rows: list[list[object]] = []
    for name in [*names, "all"]:
        for label, group in ((old, before), (new, after)):
            rows.append([name, label, *totals([entry for entry in group if name in (entry.meta["case"], "all")])])
    text = [table(("Case", "Runs", *COLUMNS), rows)]
    for label, group in ((old, before), (new, after)):
        versions = {
            (entry.meta["version"]["code"], entry.meta["claude_code"], entry.meta["used_model"], entry.meta["effort"] or "default") for entry in group
        }
        if len(versions) > 1:
            text.append(
                f"{label} mixes several versions, models or efforts: {'; '.join(' '.join(map(str, item)) for item in sorted(versions, key=str))}"
            )
    if {entry.meta["case"] for entry in before} != {entry.meta["case"] for entry in after}:
        text.append("The two do not have the same cases, so the last two rows cannot be compared.")
    return "\n\n".join(text)


def short(text: str) -> str:
    whole = " ".join(text.split())
    return whole if len(whole) <= WIDEST else f"{whole[:WIDEST]}..."


# The title of a file in a part of the diff, as the Read tool shows it.
TITLE = re.compile(r"^\s*\d+\t=== (.+) \((added|deleted|modified|renamed)\b.*\)(?:, continued)?$", re.MULTILINE)


def clean(entry: Entry, text: str) -> str:
    """Without the folder of this run."""
    work = entry.meta["work"]
    for path, name in ((f"{work}/workspace", "workspace"), (f"{work}/", ""), (work, "")):
        text = text.replace(path, name)
    return re.sub(r"temp\d/ai-code-review/data", "data", text)


def is_read(call: trace.Call) -> bool:
    return call.name == trace.READ and not call.is_failed and not call.is_refused


def count_lines(call: trace.Call) -> int:
    return len(call.result.splitlines()) if call.last == trace.END else call.last - call.first + 1


def read_twice(entry: Entry) -> list[tuple[trace.Call, str, str]]:
    """The reads in head/ of files that the run has also read in diff/ or since/, with the name of the file and
    what the diff says became of it. An added one is whole in the diff. Of the others it has only parts.
    """
    done = [(call, clean(entry, call.path)) for call in trace.calls(entry.messages) if is_read(call)]
    shown = {name: status for call, path in done if path.startswith(("data/diff/", "data/since/")) for name, status in TITLE.findall(call.result)}
    head = [(call, staging.original(path.removeprefix("data/head/"))) for call, path in done if path.startswith("data/head/")]
    return [(call, name, shown[name]) for call, name in head if name in shown]


def reading(entry: Entry) -> str:
    """How much was read, and how much of it twice."""
    twice = read_twice(entry)
    added = [item for item in twice if item[2] == "added"]

    def about(items: list[tuple[trace.Call, str, str]]) -> str:
        return f"{sum(count_lines(call) for call, _, _ in items)} in head/ of {len({name for _, name, _ in items})}"

    whole = sum(count_lines(call) for call in trace.calls(entry.messages) if is_read(call))
    return f"Lines read: {whole}, of them {about(twice)} files that it also read in the diff, and {about(added)} that are new and so whole there"


def turns(entry: Entry) -> list[str]:
    """What each request to the model led to, one line each."""
    calls: dict[int, list[str]] = {}
    for call in trace.calls(entry.messages):
        calls.setdefault(call.turn, []).append(_target(entry, call))
    return [f"{number}. {'; '.join(calls.get(number, ['no tool call']))}" for number in range(1, entry.numbers.turns + 1)]


def _target(entry: Entry, call: trace.Call) -> str:
    """The tool and what it was for, in a few words."""
    marks = [name for name in ("refused", "failed", "empty", "cut") if getattr(call, f"is_{name}")]
    if call.name == trace.READ:
        limit = f" {call.first}-{'' if call.last == trace.END else call.last}" if call.first else ""
        about = f"{clean(entry, call.path)}{limit}"
    elif call.name in (trace.GREP, trace.GLOB):
        places = [str(call.input[name]) for name in ("path", "glob", "type") if name in call.input]
        about = " ".join([json.dumps(call.input.get("pattern"), ensure_ascii=False), *(["in", clean(entry, " ".join(places))] if places else [])])
    else:
        about = "" if call.name == trace.ANSWER else clean(entry, json.dumps(call.input, ensure_ascii=False))
    return " ".join([call.name, *([short(about)] if about else []), *([f"({', '.join(marks)})"] if marks else [])])


@dataclass(frozen=True)
class Waste:
    """What did not help a run, as short texts that are the same in every run of the case."""

    failed: list[str]
    refused: list[str]
    read_again: list[str]
    in_parts: list[str]
    empty: list[str]
    cut: list[str]
    twice: list[str]

    @classmethod
    def of(cls, entry: Entry) -> Waste:
        done = trace.calls(entry.messages)

        def said(text: str) -> str:
            return short(clean(entry, text))

        def asked(call: trace.Call) -> str:
            rest = {name: value for name, value in call.input.items() if name != "file_path"}
            return said(f"{call.name} {call.path or ''}{json.dumps(rest, ensure_ascii=False) if rest else ''}")

        def chosen(test: Callable[[trace.Call], bool]) -> list[trace.Call]:
            return [call for call in done if test(call)]

        again = trace.repeated(done)
        reads = Counter(call.path for call in done if is_read(call))
        overlapping = {call.path for call in again}
        return cls(
            failed=[f"{asked(call)}: {said(call.result)}" for call in chosen(lambda call: call.is_failed)],
            refused=[f"{asked(call)}: {said(call.result)}" for call in chosen(lambda call: call.is_refused)],
            read_again=[said(call.path) for call in again],
            in_parts=[f"{said(path)}: {count} parts" for path, count in reads.items() if count > 1 and path not in overlapping],
            empty=[asked(call) for call in chosen(lambda call: call.is_empty)],
            cut=[asked(call) for call in chosen(lambda call: call.is_cut)],
            twice=[f"{name} ({status})" for _, name, status in read_twice(entry)],
        )


KINDS = {
    "failed": "Failed calls",
    "refused": "Refused calls",
    "read_again": "Lines read again",
    "in_parts": "Files read in parts",
    "empty": "Searches without a result",
    "cut": "Results that were cut",
    "twice": "Files read in the diff and in head/",
}


def analyze(found: Sequence[Entry]) -> str:
    """What the turns of each run were spent on, and what several runs have in common."""
    text, repeats = [], {name: Counter[str]() for name in KINDS}
    for entry in found:
        numbers, waste = entry.numbers, Waste.of(entry)
        text += [f"## {entry.meta['tag']} ({entry.meta['status']})", "", trace.line(entry.messages)]
        text.append(f"Tokens: {numbers.fresh} input, {numbers.cache_read} cache read, {numbers.cache_write} cache write, {numbers.output} output")
        text += [reading(entry), "", *turns(entry), ""]
        for name, title in KINDS.items():
            items = Counter(getattr(waste, name))
            repeats[name].update(items.keys())
            if items:
                text += [f"{title}: {items.total()}", *(f"- {f'{count} times: ' if count > 1 else ''}{item}" for item, count in items.items())]
        text.append("")
    text += [f"## All {len(found)} runs", ""]
    rows = [
        [title, sum(bool(getattr(Waste.of(entry), name)) for entry in found), sum(len(getattr(Waste.of(entry), name)) for entry in found)]
        for name, title in KINDS.items()
    ]
    text += [table(("What", "Runs with it", "In all"), rows), ""]
    for name, title in KINDS.items():
        if common := [(item, count) for item, count in repeats[name].most_common(10) if count > 1]:
            text += [f"{title}, in more than one run:", *(f"- {count} runs: {item}" for item, count in common), ""]
    return "\n".join(text).rstrip()


# The command line


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Runs the reviewer on fixed cases and measures it. See README.md next to this file.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="the cases")
    one = commands.add_parser("run", help="review one case (uses the Claude plan)")
    one.add_argument("case")
    many = commands.add_parser("matrix", help="review several cases (uses the Claude plan)")
    many.add_argument("--case", action="append", help="can be repeated; default: all")
    for command, runs, jobs in ((one, 1, 1), (many, 3, 4)):
        command.add_argument("--model", action="append", help="can be repeated; default: the one of the settings")
        command.add_argument("--effort", action="append", help="can be repeated; default: the one of the settings")
        command.add_argument("--runs", type=int, default=runs, help=f"of each case; default: {runs}")
        command.add_argument("--jobs", type=int, default=jobs, help=f"at once; default: {jobs}")
        command.add_argument("--prefix", default=time.strftime("%Y%m%d-%H%M%S"), help="the name of these runs; default: the time")
        command.add_argument("--repo", type=Path, default=ROOT, help="the checkout whose reviewer runs; default: this one")
        command.add_argument("--claude-version", help="default: the one that the pinned claude-code-action installs")
    for name, text in (
        ("report", "the results of earlier runs"),
        ("analyze", "what the turns were spent on"),
        ("score", "score earlier runs again, after a change of a case"),
    ):
        commands.add_parser(name, help=text).add_argument("prefix", nargs="+", help="PREFIX or PREFIX/MODEL")
    both = commands.add_parser("compare", help="two sets of runs next to each other")
    both.add_argument("old", help="PREFIX or PREFIX/MODEL")
    both.add_argument("new", help="PREFIX or PREFIX/MODEL")
    return parser


def _jobs(args: argparse.Namespace) -> list[Job]:
    repo = args.repo.resolve()
    if args.runs < 1 or args.jobs < 1:
        raise SystemExit("--runs and --jobs are at least 1")
    wanted = [args.case] if args.command == "run" else args.case or cases.names()
    program = claude_code(args.claude_version or claude_version(repo))
    # Round after round, so that a limit in the middle does not leave out whole cases.
    return [
        Job(name, args.prefix, number, repo, program, model, effort)
        for number in range(1, args.runs + 1)
        for name in wanted
        for model in args.model or [""]
        for effort in args.effort or [""]
    ]


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command in ("run", "matrix"):
        return run_all(_jobs(args), args.jobs)
    if args.command == "list":
        for name in cases.names():
            case = cases.load(name)
            print(f"{name}: {', '.join(truth.id for truth in case.bugs) or 'nothing to find'}")
        return 0
    if args.command == "compare":
        print(compare(args.old, args.new))
        return 0
    found = [entry for prefix in args.prefix for entry in entries(prefix)]
    if args.command == "score":
        for entry in found:
            if entry.score is not None:
                save(entry.out / "score.json", scored(cases.load(entry.meta["case"]), load(entry.out / "result.json")))
        found = [_entry(entry.out) for entry in found]
    print(analyze(found) if args.command == "analyze" else report(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
