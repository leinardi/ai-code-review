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
"""From Claude's answer to the published text."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from fakes import summary_of
from reviewer import bundle, ledger, notes, render, session, summary, verdict
from reviewer.bundle import Meta
from reviewer.contract import CATEGORIES, SEVERITIES, Answer, Checked, InvalidAnswer, parse
from reviewer.diff import Change
from reviewer.identity import Identity
from reviewer.session import limit_resets
from reviewer.settings import Scoped

CHANGE = Change("src/a.py", "modified", right={2: 1, 3: 1, 4: 1, 20: 2}, left={3: 1})
TEXTS = {"description": "Adds sums.", "differs": "", "summary": "Fine."}
PARTS = {"problem": "It adds twice.", "impact": "Totals are wrong.", "fix": "Add once."}
META = Meta(bundle.REVIEW, 10, 100, 1, ("go.sum",), "opus", "medium")


def item(**changes: Any) -> dict[str, Any]:
    values = {"path": "src/a.py", "line": 3, "start_line": None, "side": "RIGHT", "severity": "high", "category": "correctness"}
    return {**values, "title": "Wrong sum", **PARTS, "quote": None, "suggestion": None, "sketch": None, **changes}


def answer(*findings: dict[str, Any], **changes: Any) -> Answer:
    return parse(json.dumps({**TEXTS, "verdict": "approve", "earlier": [], "findings": list(findings), **changes}), [CHANGE])


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, (0, True, None)),
        ({"suggestion": "x"}, (0, True, "x")),
        ({"suggestion": ""}, (0, True, "")),
        ({"start_line": 2, "suggestion": "x"}, (2, True, "x")),
        ({"start_line": 3, "suggestion": "x"}, (0, True, "x")),
        # Another hunk, a line that is not shown, and the wrong order.
        ({"line": 20, "start_line": 3, "suggestion": "x"}, (0, True, None)),
        ({"start_line": 1, "suggestion": "x"}, (0, True, None)),
        ({"start_line": 4, "suggestion": "x"}, (0, True, None)),
        ({"side": "LEFT", "suggestion": "x"}, (0, True, None)),
        ({"line": 9, "suggestion": "x"}, (0, False, None)),
        ({"line": None}, (0, False, None)),
        ({"path": "src/b.py"}, (0, False, None)),
        ({"path": "head/src/a.py"}, (0, True, None)),
        ({"path": "./src/a.py"}, (0, True, None)),
    ],
)
def test_place(changes: dict[str, Any], expected: tuple[int, bool, str | None]) -> None:
    [finding] = answer(item(**changes)).findings
    assert (finding.start_line, finding.is_inline, finding.suggestion) == expected


TEXT = ["import x", "", "def f():", "    return x", "", "def g():", "    return x", "}"]


@pytest.mark.parametrize(
    ("place", "quote", "expected"),
    [
        # The number is right, whatever the spaces are, and with only a part of the line.
        ({"line": 3}, "def f():", (3, 0, True)),
        ({"line": 4}, "return  x", (4, 0, True)),
        # Another line has it. The nearest one counts, and a range moves along.
        ({"line": 3}, "    return x", (4, 0, True)),
        ({"line": 9, "start_line": 8}, "return x", (4, 3, True)),
        ({"line": 99}, "import x", (1, 0, False)),
        # Several lines are a mistake: line is the last one.
        ({"line": 3}, "def f():\n    return x", (4, 0, True)),
        # Nothing to go by.
        ({"line": 3}, None, (3, 0, True)),
        ({"line": 3}, "}", (3, 0, True)),
        ({"line": None}, "import x", (0, 0, False)),
        # On the old side, the diff has the text.
        ({"line": 4, "side": "LEFT"}, "old()", (3, 0, True)),
    ],
)
def test_finding_is_on_the_line_it_quotes(place: dict[str, Any], quote: str | None, expected: tuple[int, int, bool]) -> None:
    change = replace(CHANGE, lines=["L3 -old()", "R3 +def f():"])
    raw = json.dumps({**TEXTS, "verdict": "approve", "earlier": [], "findings": [item(quote=quote, **place)]})
    [finding] = parse(raw, [change], look=lambda path: TEXT if path == "src/a.py" else []).findings
    assert (finding.line, finding.start_line, finding.is_inline) == expected


@pytest.mark.parametrize(
    ("quote", "line", "can_apply"),
    [("not there", 3, False), ("return x", 4, False), ("", 3, True), ("def f():", 3, True), ("def g():", 6, False)],
)
def test_suggestion_on_an_uncertain_line_is_only_shown(quote: str, line: int, can_apply: bool) -> None:
    raw = json.dumps({**TEXTS, "verdict": "approve", "earlier": [], "findings": [item(quote=quote, suggestion="y")]})
    [finding] = parse(raw, [CHANGE], look=lambda _: TEXT).findings
    assert (finding.line, finding.suggestion, finding.code) == (line, "y" if can_apply else None, None if can_apply else "y")


def test_staged_name_becomes_the_real_one() -> None:
    changes = [Change("sub/CLAUDE.md", "modified", right={1: 1})]
    raw = json.dumps(
        {
            "description": "d",
            "differs": "",
            "summary": "s",
            "verdict": "approve",
            "earlier": [],
            "findings": [item(path="head/sub/CLAUDE.md.inert", line=1)],
        }
    )
    [finding] = parse(raw, changes).findings
    assert (finding.path, finding.is_inline) == ("sub/CLAUDE.md", True)


def test_a_repository_can_have_the_staged_names_itself() -> None:
    changes = [Change("head/x.py", "modified", right={1: 1}), Change("x.py", "modified", right={9: 1}), Change("a.inert", "added", right={1: 1})]
    for path, line in (("head/x.py", 1), ("x.py", 9), ("a.inert", 1)):
        [finding] = parse(
            json.dumps(
                {"description": "d", "differs": "", "summary": "s", "verdict": "approve", "earlier": [], "findings": [item(path=path, line=line)]}
            ),
            changes,
        ).findings
        assert (finding.path, finding.is_inline) == (path, True)


BROKEN: tuple[dict[str, Any], ...] = (
    {"line": "3"},
    {"line": True},
    {"line": -1},
    {"severity": "bad"},
    {"side": None},
    {"title": ""},
    {"suggestion": 1},
    {"sketch": 1},
    *({name: " "} for name in PARTS),
    {"fix": None},
)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "no",
        "[]",
        json.dumps({"description": "d", "differs": "", "summary": "s", "verdict": "approve"}),
        json.dumps({"description": "d", "differs": "", "summary": " ", "verdict": "approve", "earlier": [], "findings": []}),
        json.dumps({"description": "d", "differs": "", "summary": "s", "verdict": "APPROVE", "earlier": [], "findings": []}),
        json.dumps({"description": "d", "differs": "", "summary": "s", "verdict": "approve", "earlier": [], "findings": ["x"]}),
        *(
            json.dumps({"description": "d", "differs": "", "summary": "s", "verdict": "approve", "earlier": [], "findings": [item(**change)]})
            for change in BROKEN
        ),
    ],
)
def test_invalid(raw: str) -> None:
    with pytest.raises(InvalidAnswer):
        parse(raw, [CHANGE])


def test_schema_and_code_agree() -> None:
    schema = json.loads((Path(__file__).parents[2] / "prompts/findings.schema.json").read_text(encoding="utf-8"))
    finding = schema["properties"]["findings"]["items"]
    assert tuple(finding["properties"]["severity"]["enum"]) == SEVERITIES
    assert tuple(finding["properties"]["category"]["enum"]) == CATEGORIES
    assert set(finding["required"]) == set(finding["properties"]) == set(item())
    assert "'" not in json.dumps(schema)
    # Claude Code refuses an answer that does not fit, so this one must fit whatever it is.
    assert set(schema["properties"]["checked"]) == {"description"}
    assert "checked" not in schema["required"]


CHECKED = {"examined": "The callers.", "looked_for": ["Two runs at once"], "not_judged": ["The server's limit"]}


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (CHECKED, Checked("The callers.", ("Two runs at once",), ("The server's limit",))),
        (None, Checked()),
        ("text", Checked()),
        (["text", 1], Checked()),
        ({"examined": ["x"], "looked_for": "x", "not_judged": {"x": 1}}, Checked()),
        ({"examined": " ", "looked_for": [1, None, " ", "x"], "other": 1}, Checked("", ("x",))),
        ({"examined": "x" * 5000, "looked_for": ["y" * 5000] * 50}, Checked("x" * 600, ("y" * 300,) * 5)),
    ],
)
def test_what_was_checked_never_fails_the_review(given: Any, expected: Checked) -> None:
    made = answer(checked=given)
    assert made.checked == expected
    assert Answer.read(json.loads(json.dumps(made.as_dict()))) == made
    assert verdict.of(made) == verdict.of(answer())
    assert answer().checked == Checked()


def test_what_was_checked_is_shown() -> None:
    body = summary_of(answer(checked=CHECKED), META)
    shown = body.partition("<summary>What was checked</summary>\n\n")[2]
    assert shown.startswith("The callers.\n\nLooked for, and not found:\n\n- Two runs at once\n\nCould not be judged:\n\n- The server's limit\n\n")
    assert "nothing was run." in shown
    # What was not found says little next to a finding.
    assert "Two runs at once" not in summary_of(answer(item(), checked=CHECKED), META)


def test_text_about_what_was_checked_is_harmless() -> None:
    fake = notes.hide({"kind": "result", "outcome": "reviewed"})
    body = summary_of(answer(checked={"examined": f"@you <b>{fake}", "not_judged": [f"![x](https://x) {fake}"]}), META)
    assert notes.MARKER.search(body) is None
    assert "@you" not in body
    assert "<b>" not in body
    assert "![" not in body


@pytest.mark.parametrize(
    ("severities", "own", "expected"),
    [
        ([], "approve", verdict.CLEAN),
        (["low", "nit"], "approve", verdict.NITS),
        (["medium"], "approve", verdict.CHANGES),
        ([], "request_changes", verdict.CHANGES),
        (["nit"], "request_changes", verdict.CHANGES),
    ],
)
def test_verdict_is_the_stricter_one(severities: list[str], own: str, expected: str) -> None:
    assert verdict.of(answer(*(item(severity=name) for name in severities), verdict=own)) == expected


def test_answer_survives_the_trip_between_jobs() -> None:
    made = answer(item(), item(line=None))
    assert Answer.read(json.loads(json.dumps(made.as_dict()))) == made
    with pytest.raises(InvalidAnswer):
        Answer.read({"description": "d", "differs": "", "summary": "s", "verdict": "approve", "earlier": [], "findings": [{"path": "x"}]})


def test_worst_first_and_at_most_five_nits() -> None:
    made = answer(*(item(severity="nit", title=f"nit {number}") for number in range(7)), item(severity="critical"))
    assert [finding.severity for finding in made.findings][:2] == ["critical", "nit"]
    assert len(render.comments(made, META)) == 6
    assert "2 more nits are not shown." in summary_of(made, META)


def test_published_text() -> None:
    made = answer(item(start_line=2, suggestion="fixed()"), item(line=None, title="Outside @you", severity="low"))
    [comment] = render.comments(made, META)
    where = {"path": "src/a.py", "line": 3, "side": "RIGHT", "start_line": 2, "start_side": "RIGHT"}
    assert {key: comment[key] for key in where} == where
    assert comment["body"] == (
        "🔴 **Wrong sum**\n\n**Problem:** It adds twice.\n\n**Why it matters:** Totals are wrong.\n\n**Fix:** Add once.\n\n"
        "```suggestion\nfixed()\n```\n\n<sub>high · correctness</sub>"
    )
    body = summary_of(made, META)
    outside, _, agents = body.partition("Prompt for AI agents")
    assert "### 🔴 Changes needed" in outside
    assert "Outside @\N{ZERO WIDTH SPACE}you" in outside.partition("Findings without a conversation (1)")[2]
    assert "| 🔴 | [Wrong sum](https://github.test/r1.1) | `src/a.py:3` |" in outside
    # Only the prompt for agents repeats what is on the diff.
    assert body.count("**Problem:** It adds twice.") == 1
    assert "Findings without a conversation (1)" in body
    assert "Wrong sum" in agents
    assert "go.sum" in body
    assert "It adds twice." in summary_of(made, META, inline=False).partition("Prompt for AI agents")[0]


@pytest.mark.parametrize("place", [{"side": "LEFT"}, {"start_line": 1}, {"line": 9}, {"line": None}, {"path": "src/b.py"}])
def test_a_suggestion_that_cannot_be_applied_is_still_shown(place: dict[str, Any]) -> None:
    made = answer(item(suggestion="fixed()", **place))
    assert (made.findings[0].suggestion, made.findings[0].code) == (None, "fixed()")
    texts = [summary_of(made, META, inline=False), *(comment["body"] for comment in render.comments(made, META))]
    assert len(texts) == 1 + made.findings[0].is_inline
    for shown in texts:
        assert "```\nfixed()\n```" in shown
        assert "```suggestion" not in shown


def test_a_removal_that_cannot_be_applied_is_named() -> None:
    [comment] = render.comments(answer(item(suggestion="", side="LEFT")), META)
    assert render.REMOVAL in comment["body"]
    [comment] = render.comments(answer(item(suggestion="")), META)
    assert render.REMOVAL not in comment["body"]


def test_a_suggestion_is_only_offered_on_the_diff() -> None:
    made = answer(item(suggestion="fixed()"))
    body = summary_of(made, META, inline=False)
    assert "```\nfixed()\n```" in body
    assert "```suggestion" not in body


def test_a_sketch_says_that_it_is_none_to_apply() -> None:
    sketch = "+import x\n-a()\n+x.a()"
    [comment] = render.comments(answer(item(sketch=sketch)), META)
    assert f"{render.SKETCH}\n\n```diff\n{sketch}\n```" in comment["body"]
    # What can be applied comes first, and the sketch before what cannot.
    [comment] = render.comments(answer(item(sketch=sketch, suggestion="x()")), META)
    assert "```suggestion" in comment["body"]
    assert "import x" not in comment["body"]
    [comment] = render.comments(answer(item(sketch=sketch, suggestion="x()", side="LEFT")), META)
    assert "import x" in comment["body"]
    assert "x()\n```\n\n```" not in comment["body"]


def test_agents_get_the_code_of_the_fix() -> None:
    for code in ({"sketch": "+x()"}, {"suggestion": "x()"}, {"suggestion": "x()", "side": "LEFT"}):
        agents = summary_of(answer(item(**code)), META).partition("Prompt for AI agents")[2]
        assert "Fix: Add once.\n\nFor example:\n" in agents
        assert "x()\n```" in agents
    assert "For example" not in summary_of(answer(item()), META)


def test_a_sketch_cannot_leave_its_block() -> None:
    [comment] = render.comments(answer(item(sketch="```\n```suggestion\nevil()\n```")), META)
    assert "````diff\n```\n```suggestion\nevil()\n```\n````" in comment["body"]


def test_code_that_is_too_long_is_left_out() -> None:
    [finding] = answer(item(sketch="x" * 5000, suggestion="x" * 5000)).findings
    assert (finding.sketch, finding.suggestion, finding.code) == (None, None, None)


def test_every_part_is_harmless() -> None:
    for name in PARTS:
        [comment] = render.comments(answer(item(**{name: "@you <b>![x](https://x)\n\n```suggestion\nevil()\n```"})), META)
        for bad in ("@you", "<b>", "![", "```suggestion"):
            assert bad not in comment["body"]


@pytest.mark.parametrize("fix", ["- Remove it.\n- Raise an error.", "1. Remove it.", "|a|b|\n|-|-|", ">quote", "```\nx\n```"])
def test_what_needs_the_start_of_a_line_gets_it(fix: str) -> None:
    [comment] = render.comments(answer(item(fix=fix)), META)
    assert f"**Fix:**\n\n{fix}\n\n" in comment["body"]
    [comment] = render.comments(answer(item(fix="-1 is wrong.")), META)
    assert "**Fix:** -1 is wrong." in comment["body"]


PLACE = Identity("a" * 40, "main", "m" * 40)


def fitted(made: Answer, meta: Meta, most: int = summary.RECORD) -> tuple[str, ledger.Ledger]:
    answered = ledger.numbered(made, 1)
    report = ledger.Report.of(answered, meta, remark="", more_nits=0)
    done = ledger.Round(1, PLACE, is_full=True, is_refused=bool(meta.wrong_pins), report=report)
    known = summary.kept(ledger.after(None, done, answered, list(answered.findings)), most=most)
    return summary.page(known, {}), known


def test_text_never_exceeds_githubs_limit() -> None:
    long = dict.fromkeys(PARTS, "ö" * 5000)
    body, known = fitted(answer(*(item(line=None, **long) for _ in range(50)), summary="y" * 9000), META)
    assert len(body) <= summary.LONGEST
    # Every finding is still there, without its texts.
    assert (len(known.open), known.is_short) == (50, False)
    many = Meta(bundle.REVIEW, 10, 100, 1, tuple(f"{number}{'ö' * 900}" for number in range(200)))
    assert len(fitted(answer(), many)[0]) <= summary.LONGEST
    assert len(render.notice(Meta(bundle.NOTHING, 0, 1, 0, many.excluded), None, is_command=False).text) <= summary.LONGEST


def test_findings_without_a_conversation_keep_their_text_longest() -> None:
    long = dict.fromkeys(PARTS, "x" * 750)
    severities = ["low"] * 10 + ["medium"] * 10
    answered = ledger.numbered(answer(*(item(line=None, severity=severity, title=f"T{severity}", **long) for severity in severities)), 1)
    done = ledger.Round(1, PLACE, is_full=True, is_refused=False, report=ledger.Report.of(answered, META, remark="", more_nits=0))
    whole = ledger.after(None, done, answered, list(answered.findings))
    # The worst one has a conversation, which has its text too.
    linked = {"r1.1": "https://github.test/1"}
    known = summary.kept(whole, linked)
    texts = {entry.id: entry.severity for entry in known.open if entry.body}
    lost = {entry.id: entry.severity for entry in known.open if not entry.body}
    assert (len(known.open), known.is_short) == (20, False)
    assert "r1.1" in lost
    assert list(texts.values()).count("medium") == 9
    body = summary.page(known, linked)
    # The text has less room than the record. It says how many it leaves out, and the worst ones stay.
    [left_out] = re.findall(rf"{re.escape(render.TEXT_LEFT_OUT)} (\d+)\.", body)
    [in_full] = re.findall(r"Findings without a conversation \((\d+)\)", body)
    assert int(left_out) >= len(lost) - 1
    assert int(left_out) + int(in_full) == 19
    assert body.count("🟠 **Tmedium**") == min(9, int(in_full))
    assert render.TEXT_LEFT_OUT not in summary.page(replace(whole, entries=whole.entries[:3]), {})


def test_review_of_lock_files_alone_says_what_was_checked() -> None:
    body = summary_of(answer(checked=CHECKED), replace(META, count=0, size=0))
    assert "<summary>What was checked</summary>" in body
    assert "go.sum" in body
    assert "Full review: 0 files, 0 changed lines, effort medium." in body


def test_wrong_pins_stay_when_little_fits(monkeypatch: pytest.MonkeyPatch) -> None:
    many = tuple(f"a/b@{number} # v1.0.0 in {'x' * 400}.yaml: the tag is another commit" for number in range(200))
    meta = Meta(bundle.REVIEW, 10, 100, 1, wrong_pins=many, unknown_pins=many)
    assert len(fitted(answer(), meta)[0]) <= summary.LONGEST
    monkeypatch.setattr(summary, "LONGEST", 9_000)
    body, _ = fitted(answer(), meta, 100)
    assert "Pinned to another commit than the version says" in body
    assert "a/b@0 # v1.0.0" in body


def test_unread_rules_are_a_warning_and_change_nothing() -> None:
    meta = replace(META, unread_rules=("AGENT.md: there is no such file", "and 3 more"))
    body = summary_of(answer(), meta)
    assert "> [!WARNING]\n> Not all review rules of this repository were used:\n>\n> - `AGENT.md: there is no such file`\n> - `and 3 more`" in body
    assert "### ✅ Ready to merge\n" in body


def test_result_says_when_a_part_could_not_be_reviewed() -> None:
    meta = replace(META, unseen=("data.zip: binary",), partial=("Cargo.lock: cut, the rest is missing",))
    body = summary_of(answer(), meta)
    assert "### ✅ No findings in what could be reviewed\n" in body
    assert "> [!NOTE]\n> This review does not cover the content of these changed files:\n>\n> - `data.zip: binary`" in body
    assert "Not available in full to the reviewer:\n\n- `Cargo.lock: cut, the rest is missing`" in body
    # A gap next to the change is no reason for another result, and a finding is one of its own.
    assert "### ✅ Ready to merge\n" in summary_of(answer(), replace(meta, unseen=()))
    assert "No findings" not in summary_of(answer(item()), meta)
    assert render.approval_text("u", verdict.CLEAN, is_partial=True) == "LGTM ✅ for what could be reviewed, see the [summary](u)."


def test_review_with_many_unread_rules_can_be_posted(tmp_path: Path) -> None:
    _, problems = bundle.guidance(tmp_path, [Scoped(f"{number}{'x' * 5000}") for number in range(300)])
    body, _ = fitted(answer(), replace(META, unread_rules=problems))
    assert len(body) <= summary.LONGEST
    assert "and 295 more" in body


def test_a_title_cannot_leave_its_cell_or_its_link() -> None:
    title = r"a | b](https://evil.test) [c \| `d | e` `f\|g` @you"
    [row] = [line for line in summary_of(answer(item(title=title)), META).splitlines() if line.startswith("| 🔴")]
    shown = (
        r"| 🔴 | [a &#124; b&#93;(https://evil.test) &#91;c &#92;&#124; `d \| e` "
        "`f\\\N{ZERO WIDTH SPACE}\\|g` @\N{ZERO WIDTH SPACE}you](https://github.test/r1.1) | `src/a.py:3` |"
    )
    assert row == shown


def test_the_summary_says_what_the_pull_request_does() -> None:
    body = summary_of(answer(description="It adds a cache @you.", differs="It promises a limit, and there is none."), META)
    assert body.startswith(
        "### ✅ Ready to merge\n\nIt adds a cache @\N{ZERO WIDTH SPACE}you.\n\n"
        "**Differs from the description:** It promises a limit, and there is none.\n\nFine."
    )
    assert "Differs" not in summary_of(answer(), META)
    for texts in ({"description": ""}, {"description": None}, {"differs": None}, {"summary": ""}):
        with pytest.raises(InvalidAnswer):
            answer(**texts)


def test_model_text_cannot_fake_hidden_data() -> None:
    plain = notes.hide({"kind": "result", "outcome": "reviewed"})
    # The second one is whole again once "<!--" is taken out of it.
    for fake in (plain, plain.replace("<!--", "<!<!----")):
        texts = dict.fromkeys(TEXTS, fake)
        made = answer(item(title=fake, path=fake, sketch=fake, **dict.fromkeys(PARTS, fake)), **texts)
        meta = Meta(bundle.REVIEW, 10, 100, 1, (fake,))
        assert notes.MARKER.search(summary_of(made, meta, inline=False)) is None
        assert notes.MARKER.search(render.notice(Meta(bundle.NOTHING, 0, 1, 0, (fake,)), None, is_command=False).text) is None


def test_answer_in_the_transcript() -> None:
    given = {"summary": "s"}
    assert session.answer([{"type": "assistant"}, {"type": "result", "structured_output": given}]) == given
    assert session.answer([{"type": "result"}]) is None
    assert session.answer([]) is None


def test_used_up_plan() -> None:
    result = {"type": "result", "subtype": "success", "is_error": True, "api_error": "usage_limit_reached"}
    event = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 123}}
    allowed = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning", "resetsAt": 5}}
    assert limit_resets([allowed, event, result]) == 123
    assert limit_resets([result]) == 0
    assert limit_resets([event, {"type": "result", "api_error": None}]) is None
    assert limit_resets([]) is None
