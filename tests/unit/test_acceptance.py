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
"""What the owner has accepted: the receipt, and what it does to the record of the rounds."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_recovery import BUG, CLEAN, CLOSED, CUT, LONG, META, NEWS, SMALL, WRONG, A, B, C, Runs, big, is_review

from fakes import APP, BASIS, OWNER, REPO, RULES
from reviewer import acceptance, bundle, checks, ledger, notes, publish, render, settings, start, summary, verdict
from reviewer.acceptance import Receipt
from reviewer.contract import Account, Answer
from reviewer.identity import Identity

SMELL = replace(BUG, title="Smell", severity="low")
# Claude wants a change, and has no finding for it.
BARE = Answer("I do not like it.", "request_changes", ())


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Runs:
    return Runs(monkeypatch, tmp_path)


def accept(runs: Runs, command: int = 900, reason: str = "It is meant so.") -> Receipt:
    """The receipt for all that is open now."""
    receipt = acceptance.of(command, OWNER, reason, runs.record)
    runs.github.write(runs.github.comments, acceptance.body(receipt, {}))
    return receipt


def receipts(runs: Runs) -> list[dict[str, Any]]:
    return [note for note in runs.github.comments if '"kind": "accepted"' in note["body"]]


def delete(runs: Runs, note: dict[str, Any]) -> None:
    runs.github.comments = [item for item in runs.github.comments if item is not note]


def recorded(runs: Runs) -> dict[str, Any]:
    """The record as it is written, without what the receipts say."""
    data = notes.reveal(runs.github.summary)
    assert data is not None
    return data


# The receipt itself.


def test_receipt_is_read_as_it_was_written(runs: Runs) -> None:
    runs.publish(Answer("Two.", "request_changes", (BUG, replace(SMELL, line=0))))
    receipt = accept(runs)
    [found] = acceptance.read(runs.notes)
    assert replace(found, url="") == receipt
    assert (found.command, found.by, found.round, found.reviewed.head, found.basis, found.asks) == (900, OWNER, 1, A, BASIS, True)
    assert [(item.id, item.title, item.problem) for item in found.items] == [("r1.1", "Bug", "It fails."), ("r1.2", "Smell", "It fails.")]
    [note] = receipts(runs)
    assert found.url == note["url"]


def test_text_of_a_receipt_does_nothing() -> None:
    title = "a](https://evil.test) | <!-- b --> @you `x|y`"
    item = acceptance.Item("r1.1", "a|b.py", 3, "high", "tests", title)
    known = Receipt(1, OWNER, "See @you, #1 and <!-- ai-code-review {} -->", 1, Identity(A, "main", C), "", True, (item,))
    body = acceptance.body(known, {"r1.1": "https://github.test/1"})
    visible = body.rpartition("<!-- ai-code-review")[0]
    assert "@you" not in visible
    assert "#1 " not in visible
    assert "<!--" not in visible
    assert "](https://evil" not in visible
    assert "`x|y`](https://github.test/1), `a|b.py:3`" in visible
    assert "- and the request for changes of round 1" in visible
    assert notes.reveal(body) is not None


def test_receipt_leaves_out_the_problems_before_it_does_not_fit() -> None:
    long = acceptance.Item("r1.1", "a.py", 3, "high", "tests", LONG, "é" * ledger.LONGEST_PART)
    known = Receipt(1, OWNER, "x", 1, Identity(A, "main", C), "", False, (long,) * 20)
    data = notes.reveal(acceptance.body(known, {}))
    assert data is not None
    assert [item["problem"] for item in data["items"]] == [""] * 20
    assert acceptance.body(replace(known, items=(long,) * 50), {}) == ""


@pytest.mark.parametrize("change", [{"items": None}, {"items": [{"id": 1}]}, {"round": "x"}, {"head": None}, {"by": ...}])
def test_receipt_that_cannot_be_read_is_none(runs: Runs, change: dict[str, Any]) -> None:
    runs.publish(WRONG)
    data = {"kind": notes.ACCEPTED, **acceptance.of(1, OWNER, "x", runs.record).as_dict(), **change}
    runs.github.write(runs.github.comments, notes.hide({name: value for name, value in data.items() if value is not ...}))
    assert acceptance.read(runs.notes) == ()
    assert runs.record.result == verdict.CHANGES


# The record and the result.


def test_accepted_finding_counts_no_more_and_the_record_does_not_say_so(runs: Runs) -> None:
    runs.publish(Answer("Two.", "request_changes", (BUG, SMELL)))
    accept(runs)
    assert (runs.record.open, runs.record.result) == ([], verdict.NITS)
    assert [entry.accepted for entry in runs.record.standing] == [receipts(runs)[0]["url"]] * 2
    runs.push(B)
    runs.publish(CLEAN, meta=NEWS)
    assert (runs.record.round, runs.record.open, runs.record.result) == (2, [], verdict.NITS)
    assert (runs.states[-1], runs.check) == ("APPROVED", checks.GREEN)
    # An older version of the action sees this.
    assert recorded(runs)["result"] == verdict.CHANGES
    assert all("accepted" not in entry and "status" not in entry for entry in recorded(runs)["entries"])


def test_new_finding_blocks_next_to_an_accepted_one(runs: Runs) -> None:
    runs.publish(WRONG)
    accept(runs)
    runs.push(B)
    runs.publish(Answer("New.", "request_changes", (replace(BUG, title="Other"),)), meta=NEWS)
    assert ([entry.id for entry in runs.record.open], runs.record.result, runs.check) == (["r2.1"], verdict.CHANGES, checks.RED)
    accept(runs, 901)
    assert (runs.record.open, runs.record.result) == ([], verdict.NITS)


@pytest.mark.parametrize("change", ["deleted", "edited"])
@pytest.mark.parametrize("is_later", [False, True])
def test_finding_without_its_receipt_is_open_again(runs: Runs, change: str, is_later: bool) -> None:
    runs.publish(WRONG)
    accept(runs)
    runs.push(B)
    runs.publish(CLEAN, meta=NEWS)
    if is_later:
        runs.push(C)
        runs.publish(CLEAN, meta=replace(META, since=B))
    assert runs.check == checks.GREEN
    [note] = receipts(runs)
    if change == "deleted":
        delete(runs, note)
    else:
        note["editor"] = runs.github.actor("writer", "User")
    runs.reconcile()
    assert ([entry.id for entry in runs.record.open], runs.record.result) == (["r1.1"], verdict.CHANGES)
    assert (runs.check, "APPROVED" in runs.states) == (checks.RED, False)
    assert start.plan(runs.github, REPO, APP, runs.request(0), BASIS).status == start.NOTHING_TO_DO


def test_accepted_finding_that_is_fixed_is_closed(runs: Runs) -> None:
    runs.publish(WRONG)
    accept(runs)
    runs.push(B)
    # This review knew it as open.
    runs.publish(CLOSED, meta=NEWS)
    delete(runs, receipts(runs)[0])
    assert ([entry.status for entry in runs.record.entries], runs.record.result) == (["fixed"], verdict.CLEAN)


def test_number_of_a_round_that_only_a_receipt_knows_does_not_come_back(runs: Runs) -> None:
    runs.protect(is_safe=False)
    apart = replace(SMELL, is_inline=False)
    runs.publish(Answer("One.", "approve", (apart,)))
    assert runs.github.reviews == []
    receipt = accept(runs)
    runs.delete_summary()
    assert ledger.last_round(runs.notes) == 1
    runs.publish(Answer("One.", "approve", (replace(apart, severity="high"),)))
    assert ([entry.id for entry in runs.record.open], runs.record.result) == (["r2.1"], verdict.CHANGES)
    # Not even with the same ID: another path or title is another finding.
    entry = replace(runs.record.entries[0], id="r1.1")
    assert receipt.covers(entry)
    assert not receipt.covers(replace(entry, title="Other"))
    assert not receipt.covers(replace(entry, path="b.py"))


# Claude's own request for changes.


def test_request_without_a_finding_is_accepted_for_its_round_only(runs: Runs) -> None:
    runs.publish(BARE)
    assert (runs.record.asks, runs.record.result) == (True, verdict.CHANGES)
    assert accept(runs).items == ()
    assert (runs.record.result, recorded(runs)["result"]) == (verdict.NITS, verdict.CHANGES)
    runs.push(B)
    runs.publish(BARE, meta=NEWS)
    assert (runs.record.result, runs.check) == (verdict.CHANGES, checks.RED)
    accept(runs, 901)
    assert runs.record.result == verdict.NITS


def test_overlapping_review_that_objects_to_something_else_blocks(runs: Runs) -> None:
    runs.publish(WRONG)
    accept(runs)
    # It has started before, so it knows the finding as open.
    still = replace(BARE, earlier=(Account("r1.1", "open", "Still there."),))
    runs.publish(still, command=runs.ask(50), meta=NEWS)
    assert (runs.record.open, runs.record.asks, runs.record.result, runs.check) == ([], True, verdict.CHANGES, checks.RED)


def test_request_that_a_finding_explains_does_not_outlive_it(runs: Runs) -> None:
    runs.publish(WRONG)
    runs.push(B)
    runs.publish(replace(BARE, earlier=(Account("r1.1", "open", "Still there."),)), meta=NEWS)
    assert (runs.record.asks, runs.record.result) == (False, verdict.CHANGES)
    accept(runs)
    assert runs.record.result == verdict.NITS


@pytest.mark.parametrize("is_same", [True, False])
def test_record_of_an_older_version_does_not_say_who_requested_the_changes(runs: Runs, is_same: bool) -> None:
    runs.publish(WRONG)
    accept(runs)
    note = next(note for note in runs.github.comments if '"kind": "ledger"' in note["body"])
    note["body"] = note["body"].replace('"asks": false, ', "")
    if not is_same:
        note["body"] = note["body"].replace('"round": 1', '"round": 2')
    assert "asks" not in recorded(runs)
    assert runs.record.result == (verdict.NITS if is_same else verdict.CHANGES)


# What cannot be accepted.


@pytest.mark.parametrize("why", ["pin", "settings", "cut", "blind"])
def test_nobody_accepts_what_no_finding_stands_for(runs: Runs, why: str) -> None:
    more: dict[str, Any] = {"pin": {"wrong_pins": ("a@b",)}, "settings": {"wrong_settings": ("x",)}}.get(why, {})
    many = Answer("Many.", "request_changes", tuple(replace(BUG, title=LONG, is_inline=False) for _ in range(50)))
    runs.publish({"cut": CUT, "blind": many}.get(why, WRONG), meta=replace(META, **more))
    assert runs.record.is_blind is (why == "blind")
    accept(runs)
    assert (runs.record.open, runs.record.result) == ([], verdict.CHANGES)


def test_record_without_room_keeps_an_accepted_blocker(runs: Runs) -> None:
    runs.publish(WRONG)
    accept(runs)
    runs.push(B)
    runs.publish(Answer("Many.", "approve", SMALL), meta=NEWS)
    assert (runs.record.is_short, runs.record.is_blind, [entry.id for entry in runs.record.standing]) == (True, False, ["r1.1"])
    assert runs.record.result == verdict.NITS
    delete(runs, receipts(runs)[0])
    assert runs.record.result == verdict.CHANGES


def test_run_that_ends_after_the_review_keeps_what_was_accepted(runs: Runs) -> None:
    runs.publish(WRONG)
    accept(runs)
    runs.push(B)
    runs.publish_until(is_review, CLEAN)
    assert (runs.record.is_pending, runs.record.result) == (True, verdict.NITS)
    runs.publish(None)
    assert (runs.record.is_pending, runs.record.result, runs.check) == (False, verdict.NITS, checks.GREEN)
    assert render.LOST not in runs.github.summary


def test_lost_answer_of_a_round_loses_no_accepted_blocker(runs: Runs) -> None:
    runs.publish(Answer("Many.", "request_changes", (BUG, *big("old"))))
    accept(runs)
    runs.push(B)
    # Both records do not fit together, so the new one is only announced.
    runs.publish_until(is_review, Answer("More.", "approve", tuple(replace(item, severity="low") for item in big("new"))))
    assert ledger.NEXT in recorded(runs)
    runs.publish(None)
    assert (runs.record.round, runs.record.is_short, runs.record.is_blind, runs.record.result) == (2, True, False, verdict.NITS)
    assert "APPROVED" in runs.states
    delete(runs, receipts(runs)[0])
    assert (runs.record.is_blind, runs.record.result) == (False, verdict.CHANGES)


def test_accepted_finding_gives_its_text_first(runs: Runs) -> None:
    runs.publish(Answer("Two.", "request_changes", (replace(BUG, is_inline=False), replace(SMELL, is_inline=False))))
    known = runs.record
    marked = replace(known, entries=(replace(known.entries[0], accepted="url"), known.entries[1]))
    views = list(summary._without_texts(marked, {}))
    assert [[bool(entry.body) for entry in view.entries] for view in views] == [[True, True], [False, True], [False, False]]


# What the summary shows.


def is_bound(runs: Runs) -> bool:
    return summary.digest(runs.notes) == acceptance.digest(runs.record)


def test_summary_stands_for_the_record_the_receipts_and_the_result(runs: Runs) -> None:
    runs.publish(Answer("Two.", "request_changes", (BUG, SMELL)))
    first = summary.digest(runs.notes)
    assert is_bound(runs)
    runs.publish(None, command=runs.ask(50), result="failure")
    assert is_bound(runs)
    assert summary.digest(runs.notes) != first
    accept(runs)
    assert not is_bound(runs)
    # The next run shows it.
    runs.reconcile()
    assert is_bound(runs)
    [note] = receipts(runs)
    note["body"] = note["body"].replace("meant so", "fine")
    assert not is_bound(runs)
    runs.reconcile()
    delete(runs, note)
    assert not is_bound(runs)
    runs.reconcile()
    assert is_bound(runs)


def test_summary_that_does_not_show_every_finding_stands_for_nothing(runs: Runs) -> None:
    long = replace(BUG, problem="é" * 900, impact="é" * 900, fix="é" * 900, is_inline=False)
    many = Answer("Many.", "request_changes", tuple(replace(long, title=f"Bug {number}") for number in range(15)))
    runs.publish(many)
    assert (len(runs.record.open), runs.record.is_short, runs.record.is_blind) == (15, False, False)
    assert summary.digest(runs.notes) == ""


def record_of(count: int, **changes: Any) -> ledger.Ledger:
    entry = ledger.Entry("r1.1", "a.py", 3, "high", "tests", "T", "It fails.", is_blocking=True)
    entries = tuple(replace(entry, id=f"r1.{number}") for number in range(1, count + 1))
    known = ledger.Ledger(1, Identity(A, "main", C), verdict.CHANGES, entries, report=ledger.Report(summary="Fine."))
    return replace(known, **changes)


def test_only_a_whole_view_shows_everything() -> None:
    links = {f"r1.{number}": "https://github.test/1" for number in range(1, 31)}
    whole, bare = record_of(30), record_of(1, entries=(record_of(1).entries[0].short(),))
    assert summary._is_everything(whole, links, None)
    assert summary._is_everything(whole, links, 30)
    assert not summary._is_everything(whole, links, 20)
    # The text is here, or in the conversation.
    assert summary._is_everything(record_of(1), {}, None)
    assert summary._is_everything(bare, links, None)
    assert not summary._is_everything(bare, {}, None)
    assert not summary._is_everything(record_of(1, report=ledger.Report()), links, None)
    for mark in ("is_short", "is_cut", "is_blind"):
        assert not summary._is_everything(record_of(1, **{mark: True}), links, None)


def test_heading_alone_stands_for_nothing() -> None:
    known = record_of(1)
    links = {"r1.1": "https://github.test/1"}
    small, large = (summary.page(known, links, ledger.Notice("Not reviewed", "x" * size)) for size in (10, 90_000))
    assert '"whole"' in small
    assert large.startswith("### ⚠️ Not reviewed\n\n<sub>")
    assert '"whole"' not in large


def test_texts_after_an_acceptance(runs: Runs) -> None:
    runs.publish(Answer("Two.", "request_changes", (BUG, SMELL)))
    accept(runs, reason="See @you <!-- x -->")
    [receipt] = receipts(runs)
    runs.push(B)
    runs.publish(CLEAN, meta=NEWS)
    body = runs.github.summary
    assert body.startswith("### ✅ Ready to merge, with accepted findings\n")
    assert f"> - [2 findings]({receipt['url']}), by `{OWNER}`: See" in body
    assert "@you" not in body
    assert "Prompt for AI agents" not in body
    assert "| Open |" not in body
    assert runs.github.reviews[-1]["body"].startswith(f"Approved. The owner has [accepted findings]({receipt['url']}). See the [summary](")
    assert "LGTM" not in runs.github.reviews[-1]["body"]
    assert runs.github.checks[-1]["output"]["title"] == checks.ACCEPTED
    # An approval that is given again says the same.
    runs.github.reviews[-1]["state"] = "DISMISSED"
    runs.push("d" * 40)
    runs.publish(None, meta=replace(NEWS, status=bundle.UNCHANGED, since=B))
    assert (runs.states[-1], runs.github.reviews[-1]["body"].startswith("Approved. The owner has")) == ("APPROVED", True)


@pytest.mark.parametrize("change", ["deleted", "edited"])
def test_summary_without_room_is_not_left_behind_either(runs: Runs, change: str) -> None:
    runs.publish(WRONG)
    accept(runs)
    runs.push(B)
    runs.publish(Answer("Many.", "approve", SMALL), meta=NEWS)
    assert runs.record.is_short
    assert summary.digest(runs.notes) == ""
    assert "with accepted findings" in runs.github.summary
    [note] = receipts(runs)
    if change == "deleted":
        delete(runs, note)
    else:
        note["editor"] = runs.github.actor("writer", "User")
    runs.reconcile()
    assert runs.github.summary.startswith("### 🔴 Changes needed\n")
    assert "| 🔴 | [Bug](" in runs.github.summary
    assert note["url"] not in runs.github.summary


def test_changed_receipt_leaves_a_notice_in_the_summary(runs: Runs) -> None:
    runs.publish(WRONG)
    accept(runs)
    runs.push(B)
    runs.publish(None, result="failure")
    before = notes.reveal(runs.github.summary)
    delete(runs, receipts(runs)[0])
    runs.reconcile()
    after = notes.reveal(runs.github.summary)
    assert before is not None
    assert after is not None
    assert after["notice"] == before["notice"]
    assert runs.github.summary.startswith("### ⚠️ Not reviewed: bbbbbbb\n\nThe review failed ([log](https://run.test)).")
    assert "🔴 Changes needed" in runs.github.summary
    # Back at the reviewed version, it goes as ever.
    runs.push(A)
    runs.publish(None)
    assert runs.github.summary.startswith("### 🔴 Changes needed\n")


def test_round_that_is_written_down_again_has_its_receipt(runs: Runs) -> None:
    runs.publish(WRONG)
    accept(runs)
    plan = start.Plan(start.RUN, "", runs.record.reviewed)
    runs.delete_summary()
    context = publish.Context(runs.github, REPO, APP, runs.request(0), RULES, settings.Reader(runs.github))
    publish.publish(context, publish.Job("success", plan, META, WRONG, "https://run.test"))
    assert runs.github.summary.startswith("### ✅ Ready to merge, with accepted findings\n")
    assert is_bound(runs)


def test_approval_says_what_is_still_open_or_not_reviewed(runs: Runs) -> None:
    runs.publish(WRONG)
    accept(runs)
    runs.push(B)
    runs.publish(Answer("One.", "approve", (SMELL,)), meta=replace(NEWS, unseen=("a.png: binary",)))
    text = runs.github.reviews[-1]["body"]
    assert text.startswith("Approved for what could be reviewed. The owner has [accepted findings](")
    assert "There are open remarks too. See the [summary](" in text


def test_text_of_an_accepted_request(runs: Runs) -> None:
    runs.publish(BARE)
    accept(runs)
    runs.reconcile()
    assert runs.github.summary.startswith("### ✅ Ready to merge, with an accepted request for changes\n")
    assert "> - [the request for changes of round 1](" in runs.github.summary
    runs.push(B)
    runs.publish(CLEAN, meta=NEWS)
    # Nothing accepted is left in it.
    assert runs.github.summary.startswith("### ✅ Ready to merge\n")
    assert runs.github.reviews[-1]["body"].startswith(render.LGTM)


def test_accepted_next_to_something_that_blocks(runs: Runs) -> None:
    runs.publish(WRONG)
    accept(runs)
    runs.push(B)
    runs.publish(Answer("New.", "request_changes", (replace(BUG, title="Other"),)), meta=NEWS)
    assert runs.github.summary.startswith("### 🔴 Changes needed\n")
    assert "> - [1 finding](" in runs.github.summary
