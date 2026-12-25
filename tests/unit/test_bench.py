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
"""The benchmark in tests/bench without a model: its cases, its scoring and its reports."""

from __future__ import annotations

import json
import re
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import bench
import case as cases
import scoring
from bench import Job
from case import LEFT, Case, Place, Truth

ROOT = Path(__file__).resolve().parents[2]
BUG = Truth("bug", "", (Place("a.py", 10, 12, ""), Place("old.py", 3, 3, "", LEFT)), (("lost", "missing"), ("batch",)), "high")
OTHER = Truth("other", "", (Place("b.py", 5, 5, ""),), (("timeout",),), "medium")
OPEN = Truth("r1.1", "", (Place("c.py", 1, 5, ""),), (("status",),), status="open")
GONE = Truth("r1.2", "", (Place("d.py", 1, 5, ""),), (("hang",),), status="fixed")


def example(*bugs: Truth, earlier: tuple[Truth, ...] = ()) -> Case:
    verdicts = ("request changes",) if bugs else ("approve", "approve with remarks")
    return Case("x", "T", "D", cases.Step("B"), cases.Step("M"), verdicts, bugs, earlier=earlier)


def finding(path: str = "a.py", line: int = 11, title: str = "The last batch is lost", **changes: Any) -> dict[str, Any]:
    texts = {"title": title, "problem": "", "impact": "", "fix": ""}
    return {"path": path, "line": line, "start_line": 0, "side": "RIGHT", "severity": "high", "blocks": True, **texts, **changes}


def score(case: Case, *findings: dict[str, Any], verdict: str = "request changes", **accounts: str) -> dict[str, Any]:
    return scoring.score(case, findings, {name.replace("_", "."): status for name, status in accounts.items()}, verdict)


# The cases


@pytest.mark.parametrize("name", cases.names())
def test_places_of_a_case_are_where_the_truth_says(name: str, tmp_path: Path) -> None:
    case = cases.load(name)
    if missing := [step.source for step in [case.base, *case.steps] if step.source and not bench.has_commit(step.source)]:
        pytest.skip(f"This clone is shallow and does not have {', '.join(missing)}")
    origin = tmp_path / "origin"
    base = bench.start(origin, case)
    head = [bench.commit(origin, step) for step in case.steps][-1]
    assert bench.git(origin, "rev-list", "--count", head) == str(1 + len(case.steps))
    truths = [*case.bugs, *case.earlier, *case.known]
    assert {place.side for truth in truths for place in truth.places} <= {"RIGHT", LEFT}
    for truth in truths:
        assert truth.words and all(truth.words), truth.id
        for place in truth.places:
            lines = bench.git(origin, "show", f"{base if place.side == LEFT else head}:{place.path}").splitlines()
            assert 1 <= place.first <= place.last <= len(lines), (truth.id, place)
            assert any(place.text in line for line in lines[place.first - 1 : place.last]), (truth.id, place)


def test_there_are_cases_of_every_kind() -> None:
    known = [cases.load(name) for name in cases.names()]
    assert sum(bool(case.bugs) for case in known) >= 5
    assert sum(not case.bugs for case in known) >= 2
    rounds = [case for case in known if case.first]
    assert [{truth.status for truth in case.earlier} for case in rounds if not case.accept] == [{"open", "fixed"}]
    assert [bool(case.bugs) for case in rounds if case.accept] == [True, False, True]
    assert {truth.status for case in rounds if case.accept for truth in case.earlier} == {"accepted"}
    for case in known:
        assert ("request changes" in case.verdicts) == any(bug.blocks for bug in case.bugs), case.name


def test_commit_that_a_shallow_clone_does_not_have(results: Path, tmp_path: Path) -> None:
    case = replace(example(), base=cases.Step("B", source="1" * 40))
    with pytest.raises(bench.Failed, match="git fetch --unshallow"):
        bench.start(tmp_path / "origin", case)


def test_case_cannot_bring_configuration(tmp_path: Path) -> None:
    for name in ("CLAUDE.md", "docs/CLAUDE.md", "AGENTS.md", ".claude/settings.json", ".mcp.json"):
        path = tmp_path / "base.txtar"
        path.write_text(f"-- {name} --\nx\n", encoding="utf-8")
        with pytest.raises(ValueError, match="could load"):
            cases._files(path)


# Scoring


def test_place_and_words_make_a_hit() -> None:
    found = score(example(BUG, OTHER), finding())
    assert (found["found"], found["missed"], found["false_blockers"], found["is_verdict_right"]) == (["bug"], ["other"], [], True)
    # Three lines off, a range that reaches into the place, and a removed line.
    for change in ({"line": 15}, {"line": 30, "start_line": 14}, {"path": "old.py", "line": 3, "side": LEFT}):
        assert score(example(BUG), finding(**change))["found"] == ["bug"], change


@pytest.mark.parametrize("change", [{"line": 16}, {"path": "z.py"}, {"title": "Something else"}, {"path": "old.py", "line": 3}])
def test_half_a_hit_is_for_a_person(change: dict[str, Any]) -> None:
    found = score(example(BUG), finding(**change))
    assert (found["found"], found["missed"], found["undecided"], found["false_blockers"]) == ([], [], ["bug"], [])
    assert found["unsure"][0]["maybe"] == ["bug"]


def test_finding_that_fits_nothing() -> None:
    noise = finding("z.py", 1, "Something else")
    found = score(example(BUG), noise, {**noise, "blocks": False, "severity": "nit"})
    assert (len(found["false_blockers"]), len(found["extra"]), found["missed"]) == (1, 1, ["bug"])
    assert not score(example(), noise)["is_verdict_right"]
    assert score(example(), verdict="approve")["is_verdict_right"]


def test_weight_of_a_bug() -> None:
    soft = finding(severity="low", blocks=False)
    assert score(example(BUG), soft)["wrong_weight"] == ["bug"]
    # Twice, and one of them blocks.
    assert score(example(BUG), soft, finding())["wrong_weight"] == []
    either = replace(BUG, blocks=None)
    assert [score(example(either), item)["wrong_weight"] for item in (soft, finding())] == [[], []]


def test_bug_that_nobody_planted() -> None:
    case = replace(example(OTHER), known=(BUG,))
    found = score(case, finding())
    assert (found["known"][0]["of"], found["false_blockers"], found["missed"], found["bugs"]) == (["bug"], [], ["other"], 1)
    # Only the place fits.
    assert len(score(case, finding(title="Something else"))["false_blockers"]) == 1


def test_follow_up_round() -> None:
    case = example(BUG, earlier=(OPEN, GONE))
    assert score(case, finding(), r1_1="open", r1_2="fixed")["wrong_status"] == []
    assert score(case, finding(), r1_1="fixed", r1_2="withdrawn")["wrong_status"] == ["r1.1", "r1.2"]
    # A finding without an account stays open, as in the ledger.
    assert score(case, finding())["wrong_status"] == ["r1.2"]
    found = score(case, finding("c.py", 2, "The status is ignored"), finding("d.py", 2, "It can hang"), r1_1="open", r1_2="fixed")
    assert (found["repeated"][0]["of"], len(found["false_blockers"])) == (["r1.1"], 1)


def test_accepted_finding_is_not_to_come_back() -> None:
    kept = replace(OPEN, status="accepted")
    assert score(example(earlier=(kept,)), verdict="approve with remarks")["wrong_status"] == []
    found = score(example(earlier=(kept,)), finding("c.py", 2, "The status is ignored"))
    assert (found["repeated"][0]["of"], found["false_blockers"], found["is_verdict_right"]) == (["r1.1"], [], False)
    assert found["wrong_status"] == ["r1.1"]


# A run, with a program in place of Claude Code


ANSWER = {"description": "D", "differs": "", "summary": "S", "verdict": "request_changes", "earlier": [], "checked": {}}
PROGRAM = """#!/bin/sh
cat >/dev/null
data="$(printf '%s\\n' "$@" | sed -n '/^--add-dir$/{n;p;}')"
sed "s|DATA|$data|" {transcript}
exit {code}
"""


def program(root: Path, answer: dict[str, Any] | None, *more: dict[str, Any], code: int = 0, **start: Any) -> Path:
    known = {"tools": ["Glob", "Grep", "Read", "StructuredOutput"], "permissionMode": "dontAsk", "additional_directories": ["DATA"]}
    empty: dict[str, Any] = {"mcp_servers": [], "skills": [], "slash_commands": [], "agents": [], "plugins": []}
    messages = [{"type": "system", "subtype": "init", **known, **empty, **start}, *more, {"type": "result", "structured_output": answer}]
    transcript = root / "said.jsonl"
    transcript.write_text("".join(f"{json.dumps(message)}\n" for message in messages), encoding="utf-8")
    path = root / "claude"
    path.write_text(PROGRAM.replace("{transcript}", str(transcript)).replace("{code}", str(code)), encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.fixture
def results(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AI_REVIEW_BENCH_DIR", str(tmp_path / "bench"))
    return tmp_path / "bench"


def raw(path: str, line: int, title: str, severity: str = "high") -> dict[str, Any]:
    texts = {"title": title, "problem": "P", "impact": "I", "fix": "F", "suggestion": None, "sketch": None}
    return {"path": path, "line": line, "start_line": None, "side": "RIGHT", "severity": severity, "category": "correctness", **texts}


def test_first_round_from_the_case_to_the_report(results: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    said = {**ANSWER, "findings": [raw("stock/sync.py", 20, "The last batch is never written"), raw("README.md", 1, "A typo", "nit")]}
    job = Job("batched-writes", "p", 1, ROOT, program(tmp_path, said), "sonnet", "low")
    assert bench.run_all([job], 1) == 0
    assert "| batched-writes | sonnet | low | 1/1 | 1/2 | 0 | 1 |" in capsys.readouterr().out
    [entry] = bench.entries("p")
    assert entry.score is not None
    assert (entry.score["found"], entry.score["missed"], entry.score["verdict"]) == (["last-batch"], ["timeout-unit"], "request changes")
    given = bench.load(entry.out / "arguments.json")
    assert given[given.index("--setting-sources") + 1] == "project,local"
    assert (given[given.index("--model") + 1], given[given.index("--effort") + 1]) == ("sonnet", "low")
    assert "--restricted" in given
    # Nothing that Claude gets or can read says what this is.
    work = entry.out / "work"
    seen = [entry.out / "prompt.md", entry.out / "arguments.json", work / "workspace/.git/config", work / "workspace/.git/logs/HEAD"]
    seen += [path for folder in ("temp1/ai-code-review/data", "workspace") for path in (work / folder).rglob("*") if ".git" not in path.parts]
    known = "\n".join([entry.meta["work"], *(f"{path.relative_to(entry.out)}\n{path.read_text('utf-8') if path.is_file() else ''}" for path in seen)])
    assert "stock/sync.py" in known
    assert not re.search(r"last-batch|batched-writes|planted|bench", known)
    assert not Path(entry.meta["work"]).exists()
    with pytest.raises(SystemExit, match="there already"):
        bench.run_all([job], 1)


def test_second_round_has_the_findings_of_the_first(results: Path, tmp_path: Path) -> None:
    accounts = [{"id": "r1.1", "status": "open", "note": "N"}, {"id": "r1.2", "status": "fixed", "note": "N"}]
    said = {**ANSWER, "earlier": accounts, "findings": [raw("src/deliver.js", 21, "The pause is 2 milliseconds", "medium")]}
    bench.run_all([Job("follow-up", "p", 1, ROOT, program(tmp_path, said))], 1)
    [entry] = bench.entries("p")
    assert entry.score is not None, entry.meta
    assert (entry.score["found"], entry.score["wrong_status"], entry.score["wrong_weight"]) == (["milliseconds"], [], [])
    data = entry.out / "work/temp2/ai-code-review/data"
    earlier = json.loads((data / "earlier.json").read_text(encoding="utf-8"))
    assert [item["id"] for item in earlier["open"]] == ["r1.1", "r1.2"]
    assert "AbortSignal" in (data / "since/001.txt").read_text(encoding="utf-8")


def test_acceptance_between_two_rounds(results: Path, tmp_path: Path) -> None:
    bench.run_all([Job("accepted-same", "p", 1, ROOT, program(tmp_path, {**ANSWER, "verdict": "approve", "findings": []}))], 1)
    [entry] = bench.entries("p")
    assert entry.score is not None, entry.meta
    assert (entry.score["verdict"], entry.score["is_verdict_right"], entry.score["wrong_status"]) == ("approve with remarks", True, [])
    earlier = json.loads((entry.out / "work/temp2/ai-code-review/data/earlier.json").read_text(encoding="utf-8"))
    assert earlier["open"] == []
    assert [(item["title"], item["why"]) for item in earlier["accepted"]] == [
        ("The cache never drops a thumbnail", cases.load("accepted-same").accept)
    ]
    assert "The findings under `accepted` are decided." in (entry.out / "prompt.md").read_text(encoding="utf-8")


def test_reviewer_without_acceptances_cannot_run_such_a_case(results: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    step = bench.Runner.step

    def older(self: bench.Runner, name: str, temp: Path, **values: str) -> dict[str, str]:
        return {} if name == "gate" else step(self, name, temp, **values)

    monkeypatch.setattr(bench.Runner, "step", older)
    found = bench.run(Job("accepted-same", "p", 1, ROOT, program(tmp_path, {**ANSWER, "findings": []})), threading.Event())
    assert (found["status"], "cannot accept findings" in found["reason"]) == (bench.FAILED, True)


LIMIT = {"type": "result", "api_error": "usage_limit_reached"}


@pytest.mark.parametrize(
    ("changes", "status", "reason"),
    [
        ({"skills": ["x"]}, bench.FAILED, "did not start as expected"),
        ({"code": 1}, bench.FAILED, "ended with 1"),
        ({"answer": None}, bench.FAILED, "no answer"),
        ({"answer": {**ANSWER, "findings": "x"}}, bench.FAILED, "cannot be used"),
        ({"more": LIMIT, "code": 1}, bench.LIMIT, "no usage left"),
    ],
)
def test_failed_run_has_no_score(results: Path, tmp_path: Path, changes: dict[str, Any], status: str, reason: str) -> None:
    said = {**ANSWER, "findings": []}
    more = [changes.pop("more")] if "more" in changes else []
    path = program(tmp_path, changes.pop("answer", said), *more, **changes)
    limit = threading.Event()
    found = bench.run(Job("clean-readme", "p", 1, ROOT, path), limit)
    assert (found["status"], limit.is_set()) == (status, status == bench.LIMIT)
    assert reason in found["reason"]
    [entry] = bench.entries("p")
    assert entry.score is None
    # It is in the first cell, and nowhere counted as something that was missed.
    assert bench.totals([entry]) == ["0/1", *[""] * 9]
    assert status in bench.report([entry])
    if limit.is_set():
        assert bench.run(Job("clean-readme", "p", 2, ROOT, path), limit)["status"] == bench.SKIPPED


# Reading what is there


def entry(root: Path, name: str, messages: list[dict[str, Any]], case: str = "clean-readme", prefix: str = "p") -> None:
    out = root / "runs" / name
    out.mkdir(parents=True)
    version = {"code": prefix, "commit": "c", "is_changed": False, "prompt": "p"}
    about = {"tag": name, "prefix": prefix, "case": case, "model": "", "effort": "", "status": bench.DONE, "reason": "", "work": f"/w/{name}"}
    bench.save(out / "meta.json", {**about, "version": version, "claude_code": "1", "used_model": "m"})
    bench.save(out / "score.json", score(example(BUG), finding()))
    (out / "transcript.jsonl").write_text("".join(f"{json.dumps(message)}\n" for message in messages) + '{"half', encoding="utf-8")


def session(name: str) -> list[dict[str, Any]]:
    data = f"/w/{name}/temp1/ai-code-review/data"
    asked = [("Read", {"file_path": f"{data}/no.txt"}), ("Grep", {"pattern": "needle", "path": data}), ("Read", {"file_path": f"{data}/a"})]
    calls = [{"type": "tool_use", "id": str(number), "name": tool, "input": given} for number, (tool, given) in enumerate([*asked, asked[2]])]
    results = [("File does not exist.", True), ("No files found", False), ("x", False), ("x", False)]
    return [
        {"type": "assistant", "message": {"id": "1", "content": calls}},
        *(
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": str(number), "content": text, "is_error": is_error}]}}
            for number, (text, is_error) in enumerate(results)
        ),
    ]


def test_analysis_finds_what_repeats(results: Path) -> None:
    for name in ("one", "two"):
        entry(results, name, session(name))
    text = bench.analyze(bench.entries("p"))
    assert "- 2 runs: Read data/no.txt: File does not exist." in text
    assert '- 2 runs: Grep {"pattern": "needle", "path": "data"}' in text
    assert "- 2 runs: data/a" in text
    assert "| Failed calls | 2 | 2 |" in text


def test_turns_and_what_was_read_twice(results: Path) -> None:
    data = "/w/one/temp1/ai-code-review/data"
    part = "     1\t=== new.py (added)\n     2\tR1 x\n     3\t\n     4\t=== docs/AGENTS.md (renamed from b), continued\n     5\tR1   === c.py (added)"
    reads = [("1", "diff/001.txt", part, 5), ("2", "head/new.py", "x", 40), ("2", "head/docs/AGENTS.md.inert", "x", 7), ("3", "head/c.py", "x", 9)]
    said: list[dict[str, Any]] = []
    for number, (answer, path, text, count) in enumerate(reads):
        call = {"type": "tool_use", "id": str(number), "name": "Read", "input": {"file_path": f"{data}/{path}"}}
        said.append({"type": "assistant", "message": {"id": answer, "content": [call]}})
        result = {"type": "tool_result", "tool_use_id": str(number), "content": text}
        file = {"startLine": 1, "numLines": count, "totalLines": count}
        said.append({"type": "user", "message": {"content": [result]}, "tool_use_result": {"file": file}})
    find = {"type": "tool_use", "id": "9", "name": "Grep", "input": {"pattern": "needle", "path": f"{data}/head"}}
    said += [
        {"type": "assistant", "message": {"id": "4", "content": [{"type": "text", "text": "x"}]}},
        {"type": "assistant", "message": {"id": "5", "content": [find]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "9", "content": "No files found"}]}},
    ]
    entry(results, "one", said)
    text = bench.analyze(bench.entries("p"))
    assert "Lines read: 61, of them 47 in head/ of 2 files that it also read in the diff, and 40 in head/ of 1 that are new" in text
    assert "- new.py (added)\n- docs/AGENTS.md (renamed)" in text
    turns = [
        "1. Read data/diff/001.txt 1-5",
        "2. Read data/head/new.py 1-40; Read data/head/docs/AGENTS.md.inert 1-7",
        "3. Read data/head/c.py 1-9",
        "4. no tool call",
        '5. Grep "needle" in data/head (empty)',
    ]
    assert "\n".join(turns) in text


def test_comparison(results: Path) -> None:
    entry(results, "one", session("one"), prefix="old")
    entry(results, "two", session("two"), prefix="new")
    entry(results, "three", session("three"), case="follow-up", prefix="new")
    text = bench.compare("old", "new")
    assert "| clean-readme | old | 1/1 | 1/1 |" in text
    assert "| all | new | 2/2 | 2/2 |" in text
    assert "do not have the same cases" in text
    with pytest.raises(SystemExit, match="no runs"):
        bench.compare("old", "other")


# What it takes from the repository


def test_arguments_come_from_the_action() -> None:
    action = (ROOT / "review/action.yaml").read_text(encoding="utf-8")
    names, script = bench.script_of(action, bench.STEP)
    assert names == {"SCHEMA", "DATA_DIR", "MODEL", "EFFORT", "MAX_TURNS", "MCP_CONFIG"}
    assert script.startswith("set -euo pipefail\n")
    assert script.endswith('} >>"${GITHUB_OUTPUT}"\n\n')


@pytest.mark.parametrize("given", [["--model", "x"], ["--setting-sources", "project"], ["--setting-sources", "user"] * 2])
def test_only_that_one_flag_is_replaced(given: list[str]) -> None:
    with pytest.raises(bench.Failed):
        bench.without_user_settings(given)
    assert bench.without_user_settings(["--a", "--setting-sources", "user", "--b"]) == ["--a", "--setting-sources", "project,local", "--b"]


def test_outputs_of_a_step() -> None:
    assert bench.outputs("a=1\nb<<end-1\nx=1\n\ny<<z\nend-1\nc=<<\nd=\n") == {"a": "1", "b": "x=1\n\ny<<z", "c": "<<", "d": ""}
