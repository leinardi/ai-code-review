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
"""What a review leaves out, when that needs no review at all, and when it has to be looked at after all."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_git import numbered
from test_recovery import Runs
from test_run_bundle import SETTINGS, Round, record, relate

from fakes import FORK
from reviewer import bundle, checks, diff, exclusions, ledger, publish, render, settings, verdict
from reviewer.bundle import Meta
from reviewer.contract import OPEN
from reviewer.ledger import Entry
from reviewer.settings import Scoped

ART = ("art/**",)
FREE: dict[str, Any] = {"exclude": ("*.lock", *ART), "approvable": ART}
MADE: dict[str, Any] = {"generated": ("gen/** linguist-generated",)}


@pytest.fixture
def rounds(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Round:
    return Round(monkeypatch, tmp_path)


def basis(changes: dict[str, Any]) -> str:
    return replace(SETTINGS, **changes).basis


def start_with(rounds: Round, files: dict[str, str | bytes | None]) -> None:
    """A pull request with only these files."""
    rounds.change.repo.git("reset", "--quiet", "--hard", "main-line")
    rounds.change.reviewed = rounds.change.repo.commit(files)


def seen(rounds: Round, changes: dict[str, Any], *, entries: tuple[Entry, ...] = ()) -> None:
    rounds.reviewed(checked=rounds.first, basis=basis(changes), entries=entries)


def test_generated_files_by_git_itself(tmp_path: Path) -> None:
    lines = ("gen/** linguist-generated", "gen/hand.py -linguist-generated", "*.pb.go linguist-generated=true", "x linguist-generated=false")
    marks = exclusions.Marks(tmp_path / "a.git", [*lines, '"with space" linguist-generated', "[attr]made linguist-generated", "m made"])
    names = {"gen/a", "gen/hand.py", "a/b.pb.go", "x", "with space", "m", "other", "new\nline", "é"}
    assert marks.among(names) == ["a/b.pb.go", "gen/a", "m", "with space"]
    assert exclusions.Marks(tmp_path / "b.git", ()).among(names) == []


def test_generated_name_is_no_pattern(rounds: Round) -> None:
    repo = rounds.change.repo
    base = repo.commit({"a": "x\n"})
    head = repo.commit({"[ab].ts": "x\n", "a.ts": "x\n"})
    assert [item.path for item in diff.files(repo.bare, base, head, [diff.Name("[ab].ts")])] == ["a.ts"]


def test_generated_file_is_left_out_and_listed(rounds: Round) -> None:
    rounds.change.repo.commit({"gen/api.ts": "x\n"})
    done = rounds.run(rounds.change.base, approve=True, **MADE)
    assert (done["meta"]["excluded"], "gen/api.ts" in done["diff"]) == (["gen/api.ts"], False)
    # What the pull request says about its own files changes nothing.
    rounds.change.repo.commit({".gitattributes": "a.txt linguist-generated\n"})
    done = rounds.run(rounds.change.base, approve=True, **MADE)
    assert "=== a.txt" in done["diff"]


def test_file_moved_out_of_an_excluded_folder_is_shown_in_full(rounds: Round) -> None:
    rounds.change.repo.git("switch", "--quiet", "main-line")
    base = rounds.change.repo.commit({"gen/api.ts": numbered(8)})
    rounds.change.repo.git("switch", "--quiet", "change")
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    rounds.change.repo.commit({"gen/api.ts": None, "src/api.ts": numbered(8)})
    done = rounds.run(base, approve=True, **MADE)
    assert "=== src/api.ts (added)" in done["diff"]
    assert done["diff"].count("+line") == 8


@pytest.mark.parametrize("name", ["gen.ts", "**/*.lock", "\\gen.ts", "made"])
def test_folder_with_the_name_of_something_excluded(rounds: Round, name: str, capsys: pytest.CaptureFixture[str]) -> None:
    """Git would take the name for the folder, and leave out all of it."""
    known: dict[str, Any] = {"exclude": ("**/*.lock", "gen.ts", "\\gen.ts"), "generated": ("made linguist-generated",)}
    known["approvable"] = known["exclude"]
    start_with(rounds, {name: "x\n"})
    # It was a file, and that was fine.
    rounds.reviewed(checked=rounds.first, basis=basis(known))
    rounds.change.repo.commit({name: None})
    rounds.change.repo.commit({f"{name}/evil.py": "x\n"})
    done = rounds.run(rounds.change.base, approve=True, **known)
    assert (done["meta"]["status"], f"=== {name}/evil.py" in done["diff"] + done["since"]) == (bundle.REVIEW, True)
    start_with(rounds, {f"{name}/evil.py": "x\n"})
    done = rounds.run(rounds.change.base, approve=True, **known)
    assert (done["meta"]["status"], f"=== {name}/evil.py" in done["diff"]) == (bundle.REVIEW, True)
    assert (f"The pattern {name} of exclude is also a folder" in capsys.readouterr().out) == (name != "made")


def test_pull_request_that_breaks_the_attributes(rounds: Round) -> None:
    rounds.change.repo.commit({".gitattributes": b"# \xe9\n*.a text\n"})
    assert rounds.run(rounds.change.base, approve=True)["meta"]["wrong_settings"] == []
    rounds.change.repo.commit({".gitattributes": b"\xe9 linguist-generated\n"})
    done = rounds.run(rounds.change.base, approve=True)
    assert done["meta"]["wrong_settings"] == [".gitattributes: a line about linguist-generated is not UTF-8"]


def test_pull_request_that_makes_both_too_large_together(rounds: Round) -> None:
    text = json.dumps({"instructions": [{"text": "x" * 9_000}] * 4})
    base = rounds.change.move_main({settings.FILE: text})
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    rounds.change.repo.commit({".gitattributes": "gen/x linguist-generated\n" * 500})
    assert rounds.run(base, approve=True)["meta"]["wrong_settings"] == []
    rounds.change.repo.commit({".gitattributes": "gen/x linguist-generated\n" * 1_300})
    done = rounds.run(base, approve=True)
    assert done["meta"]["wrong_settings"] == [".ai-code-review.yaml and .gitattributes are too large together"]


@pytest.mark.parametrize("approve", [True, False])
def test_displaced_file_is_reviewed(rounds: Round, monkeypatch: pytest.MonkeyPatch, approve: bool) -> None:
    """Only so many names fit on a command line."""
    monkeypatch.setattr(exclusions, "MOST", 1)
    rounds.change.reviewed = rounds.change.repo.commit({"gen/b": "b\n"})
    seen(rounds, MADE)
    # Its place goes to another one, which is itself left out, so nothing else is new.
    rounds.change.repo.commit({"gen/a": "a\n"})
    done = rounds.run(rounds.change.base, approve=approve, **MADE)
    assert (done["meta"]["status"], done["meta"]["since"], done["meta"]["excluded"]) == (bundle.REVIEW, "", ["gen/a"])
    assert "=== gen/b" in done["diff"]


def test_file_that_is_reviewed_again_after_a_removal(rounds: Round, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(exclusions, "MOST", 1)
    # gen/a is gone for now, so gen/b was left out.
    rounds.change.reviewed = rounds.change.repo.commit({"gen/b": "b\n"})
    seen(rounds, MADE)
    rounds.change.repo.commit({"gen/a": "a\n", "b.txt": "new\n"})
    done = rounds.run(rounds.change.base, approve=True, **MADE)
    assert (done["meta"]["since"], "=== gen/b" in done["diff"]) == ("", True)


@pytest.mark.parametrize("approve", [True, False])
def test_push_that_adds_only_what_is_left_out(rounds: Round, approve: bool) -> None:
    seen(rounds, MADE)
    rounds.change.repo.commit({"gen/a": "a\n"})
    done = rounds.run(rounds.change.base, approve=approve, **MADE)
    assert done["meta"]["status"] == (bundle.REVIEW if approve else bundle.UNCHANGED)
    assert done["meta"]["since"] == rounds.change.reviewed


def test_generated_file_that_is_as_before_again(rounds: Round) -> None:
    """It is in what is new, and not in the whole change any more."""
    base = rounds.change.move_main({"gen/a": "a\n"})
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    rounds.change.base = base
    rounds.change.reviewed = rounds.change.repo.commit({"gen/a": "other\n"})
    seen(rounds, MADE)
    rounds.change.repo.commit({"gen/a": "a\n"})
    assert rounds.run(base, approve=False, **MADE)["meta"]["status"] == bundle.UNCHANGED


@pytest.mark.parametrize("approve", [True, False])
def test_change_that_needs_no_review(rounds: Round, approve: bool) -> None:
    start_with(rounds, {"art/a.html": numbered(50), "art/b.html": "x\n"})
    done = rounds.run(rounds.change.base, approve=approve, **FREE)
    assert (done["meta"]["status"], done["meta"]["excluded"]) == (bundle.EXEMPT, ["art/a.html", "art/b.html"])
    assert (done["meta"]["is_complete"], done["meta"]["basis"], done["data"]) == (True, basis(FREE), [])
    seen(rounds, FREE)
    assert rounds.run(rounds.change.base, approve=approve, **FREE)["meta"]["status"] == bundle.UNCHANGED
    rounds.change.repo.commit({"art/c.html": "x\n"})
    assert rounds.run(rounds.change.base, approve=approve, **FREE)["meta"]["status"] == bundle.EXEMPT


def test_excluded_files_need_the_word_for_it(rounds: Round) -> None:
    start_with(rounds, {"art/a.html": "x\n"})
    assert rounds.run(rounds.change.base, approve=True, exclude=ART)["meta"]["status"] == bundle.NOTHING


def test_one_other_file_is_enough_for_a_review(rounds: Round) -> None:
    start_with(rounds, {"art/a.html": "x\n", "b.txt": "x\n"})
    done = rounds.run(rounds.change.base, approve=True, **FREE)
    # The others are left out like every excluded file.
    assert (done["meta"]["status"], done["meta"]["excluded"], "art/a.html" in done["diff"]) == (bundle.REVIEW, ["art/a.html"], False)


def test_file_moved_there_is_another_one(rounds: Round) -> None:
    start_with(rounds, {"a.txt": None, "art/a.txt": numbered(40)})
    done = rounds.run(rounds.change.base, approve=True, **FREE)
    assert (done["meta"]["status"], "=== a.txt (deleted)" in done["diff"]) == (bundle.TOO_LARGE, False)
    assert done["meta"]["size"] == 40


USES = "      - uses: actions/checkout@{} # v1.0.0\n"


def reference(rounds: Round, commit: str) -> None:
    rounds.github.others["/repos/actions/checkout/git/ref/tags/v1.0.0"] = {"object": {"type": "commit", "sha": commit}}


@pytest.mark.parametrize(("tag", "status"), [("c" * 40, bundle.EXEMPT), ("d" * 40, bundle.REVIEW), ("", bundle.REVIEW)])
def test_pins_are_compared_all_the_same(rounds: Round, tag: str, status: str) -> None:
    start_with(rounds, {"art/flow.yml": USES.format("c" * 40)})
    if tag:
        reference(rounds, tag)
    done = rounds.run(rounds.change.base, approve=True, **FREE)
    assert done["meta"]["status"] == status
    # Claude gets the files then, and the result has what is wrong.
    assert ("=== art/flow.yml" in done["diff"]) == (status == bundle.REVIEW)
    assert (len(done["meta"]["wrong_pins"]), len(done["meta"]["unknown_pins"])) == {"c": (0, 0), "d": (1, 0), "": (0, 1)}[tag[:1]]


@pytest.mark.parametrize("why", ["finding", "short", "cut", "blind", "changes", "mistake", "command", "settings", "attributes", "depends", "yaml"])
def test_something_that_speaks_for_a_review(rounds: Round, why: str) -> None:
    free = dict(FREE)
    more: dict[str, str | bytes | None] = {}
    if why == "settings":
        free["approvable"] = free["exclude"] = (*ART, settings.FILE)
        more = {settings.FILE: '{"approve": false}'}
    if why == "attributes":
        free["approvable"] = free["exclude"] = (*ART, settings.ATTRIBUTES)
        more = {settings.ATTRIBUTES: "a.txt linguist-generated\n"}
    if why == "yaml":
        more = {"art/x.yaml": numbered(11)}
    start_with(rounds, {"art/a.html": "x\n", **more})
    if why in ("finding", "short", "cut", "blind", "changes"):
        entries = (Entry("r1.1", "a", 1, "nit", "tests", "T", "B", False, OPEN),) if why == "finding" else ()
        result = verdict.CHANGES if why == "changes" else verdict.CLEAN
        now = ledger.Ledger(1, rounds.first, result, entries, checked=rounds.first, basis=basis(free))
        record(rounds.github, replace(now, is_short=why == "short", is_cut=why == "cut", is_blind=why == "blind"))
        rounds.change.repo.commit({"art/b.html": "x\n"})
    if why == "mistake":
        free["problems"] = ("x",)
    if why == "depends":
        relate(rounds, is_eager=False)
    done = rounds.run(rounds.change.base, approve=True, command=5 if why == "command" else 0, **free)
    assert done["meta"]["status"] in (bundle.REVIEW, bundle.TOO_LARGE)
    assert done["meta"]["status"] == (bundle.TOO_LARGE if why == "yaml" else bundle.REVIEW)
    if why != "yaml":
        assert "=== art/a.html" in done["diff"]
        assert done["meta"]["excluded"] == []


@pytest.mark.parametrize(("gained", "has_base"), [("two\n", True), (numbered(30), False)])
def test_target_branch_that_gained_something(rounds: Round, gained: str, has_base: bool) -> None:
    """After a round without Claude, with something the target branch has since then: small, and too much."""
    start_with(rounds, {"art/a.html": "x\n"})
    seen(rounds, FREE)
    base = rounds.change.move_main({"helper.txt": gained})
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    done = rounds.run(base, approve=True, **FREE)
    assert (done["meta"]["status"], done["meta"]["since"], "=== art/a.html" in done["diff"]) == (bundle.REVIEW, "", True)
    assert (done["meta"]["has_new_base"], "helper.txt" in done["base"]) == (has_base, has_base)


def test_rebase_without_approvals_needs_no_review(rounds: Round) -> None:
    start_with(rounds, {"art/a.html": numbered(50)})
    seen(rounds, FREE)
    base = rounds.change.move_main({"helper.txt": "two\n"})
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    assert rounds.run(base, approve=False, **FREE)["meta"]["status"] == bundle.UNCHANGED
    rounds.change.repo.commit({"art/b.html": "x\n"})
    assert rounds.run(base, approve=False, **FREE)["meta"]["status"] == bundle.EXEMPT


def test_other_settings_hide_no_new_state_of_the_target_branch(rounds: Round) -> None:
    start_with(rounds, {"art/a.html": "x\n"})
    rounds.reviewed(checked=rounds.first, basis="other")
    base = rounds.change.move_main({"helper.txt": "two\n"})
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    assert rounds.run(base, approve=True, **FREE)["meta"]["status"] == bundle.REVIEW


def test_target_branch_that_cannot_be_compared(rounds: Round, monkeypatch: pytest.MonkeyPatch) -> None:
    start_with(rounds, {"art/a.html": "x\n"})
    seen(rounds, FREE)
    base = rounds.change.move_main({"helper.txt": "two\n"})
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    monkeypatch.setattr("reviewer.rounds.last_version", lambda *_: None)
    done = rounds.run(base, approve=True, **FREE)
    assert (done["meta"]["status"], done["meta"]["since"]) == (bundle.REVIEW, "")


def test_later_normal_file_leaves_the_others_out(rounds: Round) -> None:
    start_with(rounds, {"art/a.html": "x\n"})
    seen(rounds, FREE)
    rounds.change.repo.commit({"b.txt": "x\n"})
    done = rounds.run(rounds.change.base, approve=True, **FREE)
    assert (done["meta"]["since"], done["meta"]["excluded"]) == (rounds.change.reviewed, [])
    assert ("=== b.txt" in done["since"], "art/" in done["diff"]) == (True, False)


def test_command_after_a_round_without_claude_shows_everything(rounds: Round) -> None:
    start_with(rounds, {"art/a.html": "x\n"})
    seen(rounds, FREE)
    done = rounds.run(rounds.change.base, approve=True, command=5, **FREE)
    assert (done["meta"]["status"], done["meta"]["since"], "=== art/a.html" in done["diff"]) == (bundle.REVIEW, "", True)


def test_paths_are_about_what_is_reviewed(rounds: Round) -> None:
    (rounds.root / "UI.md").write_text("Rules.\n", encoding="utf-8")
    known: dict[str, Any] = {
        "guidance": (Scoped("UI.md", ("ui/**", "*.lock")),),
        "instructions": (Scoped("Look twice.", ("ui/**",)), Scoped("Always.")),
    }
    rounds.change.repo.commit({"x.lock": "x\n"})
    done = rounds.run(rounds.change.base, approve=True, **known)
    assert ("<rules" in done["prompt"], "Look twice." in done["prompt"], "Always." in done["prompt"]) == (False, False, True)
    assert done["meta"]["unread_rules"] == []
    rounds.change.repo.commit({"ui/a.py": "x\n"})
    seen(rounds, {})
    prompt = rounds.run(rounds.change.base, approve=True, **known)["prompt"]
    assert '<rules file="UI.md" for="ui/**, *.lock">\nRules.\n</rules>' in prompt
    assert "Only for `ui/**`:\n\nLook twice.\n\nAlways." in prompt


def test_instructions_have_their_own_limit() -> None:
    long = Scoped("x" * 6_000)
    text, [problem] = bundle.instructions([long, long])
    assert (len(text), problem) == (6_000, "instructions: only the first 1 of 2 are used, because together they are limited to 10000")


def test_later_round_with_only_excluded_files_is_none(rounds: Round) -> None:
    """After a round without Claude, for example. Claude would get an empty diff, and find nothing in it."""
    rounds.change.repo.git("rm", "-r", "--quiet", ".")
    rounds.change.repo.commit({"art/a.html": "x\n"})
    rounds.change.reviewed = rounds.change.repo.git("rev-parse", "HEAD")
    base = rounds.change.repo.git("commit-tree", "HEAD^{tree}", "-m", "x")
    rounds.change.repo.commit({"art/a.html": "y\n"})
    rounds.change.base, rounds.change.reviewed = base, rounds.change.repo.git("rev-parse", "HEAD")
    basis = replace(SETTINGS, exclude=ART).basis
    rounds.reviewed(checked=rounds.first, basis=basis)
    rounds.change.repo.commit({"art/b.html": "z\n"})
    meta = rounds.run(base, approve=True, exclude=ART)["meta"]
    assert (meta["status"], meta["excluded"]) == (bundle.NOTHING, ["art/a.html", "art/b.html"])
    rounds.change.repo.commit({"a.py": "z\n"})
    assert rounds.run(base, approve=True, exclude=ART)["meta"]["status"] == bundle.REVIEW


NONE = Meta(bundle.EXEMPT, 0, 0, excluded=("art/a.html",))


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Runs:
    return Runs(monkeypatch, tmp_path)


def finish(runs: Runs) -> None:
    look = settings.Reader(runs.github)
    known = look()
    context = publish.Context(runs.github, "owner/repo", "reviewer-app", runs.request(0), known, look)
    publish.publish(context, publish.Job("success", runs.plan(), replace(NONE, basis=known.basis), None, ""))


def test_round_without_claude_is_approved(runs: Runs) -> None:
    finish(runs)
    assert (runs.states, runs.check) == (["APPROVED"], checks.GREEN)
    assert runs.github.reviews[0]["body"].startswith("Approved without a review")
    text = runs.github.summary
    assert "### ✅ Ready to merge\n" in text
    assert ("Nobody has looked at these files." in text, "- `art/a.html`" in text, "<sub>Not reviewed: " in text) == (True, True, True)
    assert "By reading the code" not in text
    assert (runs.record.round, runs.record.checked) == (1, runs.record.reviewed)
    # Also in a record that has to be short.
    assert runs.record.report.bare().is_exempt


def test_repeated_approval_does_not_claim_a_review(runs: Runs) -> None:
    finish(runs)
    runs.push("b" * 40)
    basis = settings.fetch(runs.github).basis
    runs.publish(None, meta=Meta(bundle.UNCHANGED, 0, 0, basis=basis, since="a" * 40))
    assert runs.states[-1] == "APPROVED"
    assert runs.github.reviews[-1]["body"].startswith("Approved without a review. Nothing new since the last round.")


@pytest.mark.parametrize("why", ["bot", "fork", "rule"])
def test_it_is_approved_only_where_a_review_is(runs: Runs, why: str) -> None:
    runs.protect(is_safe=why != "rule")
    changes: dict[str, Any] = {"bot": {"user": {"login": "x[bot]", "type": "Bot"}}, "fork": {}, "rule": {}}[why]
    plan = runs.plan()
    runs.push("a" * 40, **changes, **({"repo": FORK} if why == "fork" else {}))
    look = settings.Reader(runs.github)
    known = look()
    context = publish.Context(runs.github, "owner/repo", "reviewer-app", runs.request(0), known, look)
    publish.publish(context, publish.Job("success", plan, replace(NONE, basis=known.basis), None, ""))
    assert ("APPROVED" in runs.states, "### ✅ Ready to merge" in runs.github.summary) == (False, True)


def test_push_during_a_run_without_claude(runs: Runs) -> None:
    plan = runs.plan()
    runs.push("b" * 40)
    look = settings.Reader(runs.github)
    known = look()
    context = publish.Context(runs.github, "owner/repo", "reviewer-app", runs.request(0), known, look)
    publish.publish(context, publish.Job("success", plan, replace(NONE, basis=known.basis), None, ""))
    assert ("APPROVED" in runs.states, runs.check == checks.GREEN) == (False, False)


def test_answer_in_place_of_claudes_has_no_findings() -> None:
    assert verdict.of(render.EXEMPT) == verdict.CLEAN
