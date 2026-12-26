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
"""When the App approves, and what its check on the commit says."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from fakes import APP, APP_ID, APPROVING, BASIS, FORK, OWNER, REPO, RULES, FakeGitHub, pull
from reviewer import approval, bundle, checks, gate, ledger, notes, publish, records, start, verdict
from reviewer.bundle import Meta
from reviewer.contract import Account, Answer, Finding
from reviewer.identity import Identity
from reviewer.settings import FILE, Reader, Settings
from reviewer.start import Plan, Request

A, B, C = "a" * 40, "b" * 40, "c" * 40
NAME = "ai-code-review (main)"
META = Meta(bundle.REVIEW, 10, 100, 2, (), "opus", "medium", basis=BASIS)
BUG = Finding("a.py", 3, 0, "RIGHT", "high", "correctness", "Title", "Problem", "Impact", "Fix", None, is_inline=True)
CLEAN = Answer("Fine.", "approve", ())
WRONG = Answer("One.", "request_changes", (BUG,))
DEPENDABOT = {"login": "dependabot[bot]", "type": "Bot"}
SETTINGS = gate.Settings(REPO, APP, gate.bot_names("dependabot[bot]"))


def rules(*, dismiss: bool = True, strict: bool = True, app: int | None = APP_ID, name: str = NAME) -> list[dict[str, Any]]:
    check = {"context": name, **({"integration_id": app} if app else {})}
    needed = {"strict_required_status_checks_policy": strict, "required_status_checks": [{"context": "ci"}, check]}
    return [
        {"type": "deletion"},
        {"type": "pull_request", "parameters": {"dismiss_stale_reviews_on_push": dismiss}},
        {"type": "required_status_checks", "parameters": needed},
    ]


def github(*pulls: dict[str, Any]) -> FakeGitHub:
    fake = FakeGitHub(*(pulls or (pull(),)))
    fake.files[FILE] = APPROVING
    fake.rules = {"main": rules(), "dev": rules(name="ai-code-review (dev)")}
    return fake


def context(fake: FakeGitHub, number: int = 7) -> publish.Context:
    return publish.Context(fake, REPO, APP, Request("auto", "synchronize", number, 0, ""), RULES, Reader(fake))


def begin(fake: FakeGitHub, number: int = 7) -> Plan:
    return start.plan(fake, REPO, APP, context(fake, number).request, BASIS)


def end(fake: FakeGitHub, plan: Plan, answer: Answer | None = CLEAN, meta: Meta = META, result: str = "success") -> None:
    publish.publish(context(fake), publish.Job(result, plan, meta, answer, "https://run.test"))


def review(fake: FakeGitHub, answer: Answer = CLEAN, meta: Meta = META) -> None:
    plan = begin(fake)
    assert plan.status == start.RUN
    end(fake, plan, answer, meta)


def check(fake: FakeGitHub, head: str = A, name: str = NAME) -> str:
    """The conclusion of the check, or that it has none yet, or nothing."""
    found = [run["conclusion"] or run["status"] for run in fake.checks if run["head_sha"] == head and run["name"] == name]
    return found[-1] if found else ""


def states(fake: FakeGitHub) -> list[str]:
    return [item["state"] for item in fake.reviews]


def event(fake: FakeGitHub, action: str, number: int = 7, **more: Any) -> int:
    return checks.after_event(fake, REPO, APP, {"action": action, "pull_request": fake.pulls[number], **more}, BASIS)


@pytest.mark.parametrize(
    ("answer", "state", "conclusion", "line"),
    [
        (CLEAN, "APPROVED", checks.GREEN, "LGTM ✅\n"),
        (replace(CLEAN, findings=(replace(BUG, severity="nit"),)), "APPROVED", checks.GREEN, "LGTM ✅ with remarks, see the [summary]("),
        (WRONG, "CHANGES_REQUESTED", checks.RED, "1 new finding, see also the [summary]("),
    ],
)
def test_verdict_is_formal(answer: Answer, state: str, conclusion: str, line: str) -> None:
    fake = github()
    review(fake, answer)
    assert states(fake) == [state]
    assert fake.reviews[0]["body"].startswith(line)
    assert check(fake) == conclusion
    assert "neither an approval" not in fake.summary


def test_approval_says_when_a_part_could_not_be_reviewed() -> None:
    fake = github()
    review(fake, meta=replace(META, unseen=("a.zip: binary",)))
    assert states(fake) == ["APPROVED"]
    assert fake.reviews[0]["body"].startswith("LGTM ✅ for what could be reviewed, see the [summary](")


@pytest.mark.parametrize(
    ("found", "reason"),
    [
        ([], "a push does not dismiss approvals; a branch need not be up to date"),
        (rules(dismiss=False), "a push does not dismiss approvals"),
        (rules(strict=False), "a branch need not be up to date"),
        (rules(app=None), "from this App is not required"),
        (rules(app=APP_ID + 1), "from this App is not required"),
        (rules(name="ai-code-review (dev)"), "from this App is not required"),
    ],
)
def test_no_approval_without_the_rules_that_make_it_safe(found: list[dict[str, Any]], reason: str) -> None:
    fake = github()
    fake.rules["main"] = found
    review(fake)
    assert states(fake) == []
    assert reason in fake.summary
    # The commit is reviewed all the same.
    assert check(fake) == checks.GREEN


@pytest.mark.parametrize(("item", "reason"), [(pull(user=DEPENDABOT), "of a bot"), (pull(repo=FORK), "from a fork")])
def test_bots_and_forks_get_a_request_for_changes_but_no_approval(item: dict[str, Any], reason: str) -> None:
    fake = github(item)
    end(fake, Plan(start.RUN, "", Identity(A, "main", "m" * 40)), WRONG)
    assert (states(fake), check(fake)) == (["CHANGES_REQUESTED"], checks.RED)
    assert "This is no" not in fake.summary
    # Fixed: the request is taken back, and nothing takes its place.
    fake.pulls[7]["head"]["sha"] = B
    fixed = replace(CLEAN, earlier=(Account("r1.1", "fixed", "Gone."),))
    end(fake, Plan(start.RUN, "", Identity(B, "main", "m" * 40)), fixed, replace(META, since=A))
    assert (states(fake), check(fake, B)) == (["DISMISSED"], checks.GREEN)
    assert f"This is no approval: a pull request {reason} is never approved." in fake.summary


def test_request_for_changes_needs_no_rules_but_the_setting() -> None:
    fake = github()
    fake.rules = {"main": []}
    review(fake, WRONG)
    assert states(fake) == ["CHANGES_REQUESTED"]
    off = github()
    publish.publish(replace(context(off), policy=Settings()), publish.Job("success", begin(off), META, WRONG, ""))
    assert states(off) == ["COMMENTED"]


def test_pull_request_of_the_app_itself_gets_a_comment() -> None:
    fake = github(pull(user={"login": f"{APP}[bot]", "type": "Bot"}))
    end(fake, Plan(start.RUN, "", Identity(A, "main", "m" * 40)), WRONG)
    assert (states(fake), check(fake)) == (["COMMENTED"], checks.RED)


def test_approval_replaced_by_a_request_says_so() -> None:
    fake = github()
    review(fake)
    fake.rules = {"main": []}
    publish.publish(
        replace(context(fake), request=Request("command", "", 7, 60, "")),
        publish.Job("success", Plan(start.RUN, "", Identity(A, "main", "m" * 40), 60), META, WRONG, ""),
    )
    assert states(fake) == ["DISMISSED", "CHANGES_REQUESTED"]
    assert fake.reviews[0]["reason"] == approval.REPLACED


def test_switched_off_there_is_neither_verdict_nor_check() -> None:
    fake = github()
    off = replace(context(fake), policy=Settings())
    publish.publish(off, publish.Job("success", begin(fake), META, CLEAN, ""))
    assert (states(fake), fake.checks) == ([], [])
    # Switched on later, the version that is reviewed already gets its approval without a new review.
    plan = begin(fake)
    assert plan.status == start.RUN
    end(fake, plan, None, Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A))
    assert states(fake) == ["APPROVED"]
    assert check(fake) == checks.GREEN


@pytest.mark.parametrize("why", ["failure", "too large", "nothing"])
def test_check_is_never_green_without_a_review(why: str) -> None:
    fake = github()
    if why == "failure":
        end(fake, begin(fake), None, result="failure")
    else:
        end(fake, begin(fake), None, Meta(bundle.TOO_LARGE if why == "too large" else bundle.NOTHING, 9000, 10))
    assert (fake.reviews, check(fake)) == ([], checks.RED)


def test_cancelled_run_changes_nothing() -> None:
    fake = github()
    end(fake, begin(fake), None, result="cancelled")
    assert fake.checks == []


@pytest.mark.parametrize("change", [pull(head=B), pull(base="dev")])
def test_approval_is_withdrawn_when_the_pull_request_changes_meanwhile(change: dict[str, Any]) -> None:
    fake = github()

    def move(path: str) -> None:
        if path.endswith("/reviews"):
            fake.pulls[7] = change

    fake.on_write = move
    review(fake)
    assert states(fake) == ["DISMISSED"]
    assert checks.GREEN not in [run["conclusion"] for run in fake.checks]


def test_approval_github_has_dismissed_itself_is_no_error() -> None:
    fake = github()

    def move(path: str) -> None:
        if path.endswith("/reviews"):
            fake.pulls[7] = pull(head=B)
            fake.reviews[0]["state"] = "DISMISSED"

    fake.on_write = move
    review(fake)
    assert states(fake) == ["DISMISSED"]


def test_change_while_the_check_turns_green_takes_it_back() -> None:
    fake = github()

    def move(path: str) -> None:
        if checks.GREEN in [run["conclusion"] for run in fake.checks]:
            fake.merge_bases[("main", A)] = "n" * 40

    fake.on_write = move
    review(fake)
    assert check(fake) == checks.PENDING


def test_check_turns_green_after_the_approval() -> None:
    fake = github()
    order: list[str] = []
    fake.on_write = lambda path: order.append(f"{path.split('/')[0]} {[*states(fake), check(fake)]}")
    review(fake)
    first = next(item for item in order if checks.GREEN in item)
    assert "APPROVED" in first


def test_check_is_never_red_on_the_way_to_green() -> None:
    fake = github()
    seen: list[str] = []
    fake.on_write = lambda path: seen.append(check(fake)) if path.startswith("check-runs") else None
    review(fake)
    assert seen == [checks.PENDING, checks.GREEN]


def test_nothing_is_being_published_after_an_approval_that_was_withdrawn() -> None:
    fake = github()

    def move(path: str) -> None:
        if path.endswith("/reviews"):
            fake.merge_bases[("main", A)] = "n" * 40

    fake.on_write = move
    review(fake)
    assert (states(fake), check(fake)) == (["DISMISSED"], checks.PENDING)
    assert fake.checks[0]["output"]["title"] == "Not reviewed yet"


def test_wrong_pin_blocks_whatever_claude_says() -> None:
    fake = github()
    late = replace(CLEAN, verdict="request_changes", findings=(replace(BUG, severity="medium", is_late=True),))
    for number, answer in enumerate((CLEAN, late)):
        head = str(number) * 40
        fake.pulls[7] = pull(head=head)
        review(fake, answer, replace(META, wrong_pins=("a/b@1 # v1.0.0 in ci.yaml: the tag is another commit, 2",)))
        assert fake.reviews[-1]["state"] == "CHANGES_REQUESTED"
        assert "a/b@1 # v1.0.0 in ci.yaml" in fake.summary
        assert check(fake, head) == checks.RED
    fake.pulls[7] = pull(head=C)
    review(fake)
    assert "Pinned to another commit" not in fake.summary


def test_pin_nobody_could_check_is_shown_but_does_not_block() -> None:
    fake = github()
    review(fake, CLEAN, replace(META, unknown_pins=("a/b@1 # v1.0.0 in ci.yaml: not checked",)))
    assert "a/b@1 # v1.0.0 in ci.yaml: not checked" in fake.summary
    assert states(fake) == ["APPROVED"]


def test_comment_ends_an_older_verdict() -> None:
    fake = github()
    review(fake, WRONG)
    fake.rules["main"] = []
    fake.pulls[7] = pull(head=B)
    review(fake, replace(CLEAN, earlier=(Account("r1.1", "fixed", "Gone."),)))
    assert states(fake) == ["DISMISSED"]


def test_retarget_takes_the_approval_away_and_the_way_back_returns_it() -> None:
    fake = github()
    review(fake)
    fake.pulls[7] = pull(base="dev")
    assert event(fake, "edited", changes={"base": {"ref": {"from": "main"}}}) == 0
    assert states(fake) == ["DISMISSED"]
    # The check of the other branch does not count here.
    assert check(fake, name="ai-code-review (dev)") == ""
    fake.pulls[7] = pull()
    event(fake, "edited", changes={"base": {"ref": {"from": "dev"}}})
    plan = begin(fake)
    assert plan.status == start.RUN
    end(fake, plan, None, Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A))
    assert states(fake) == ["DISMISSED", "APPROVED"]
    assert begin(fake).status == start.NOTHING_TO_DO


@pytest.mark.parametrize("way", ["retarget", "push"])
def test_way_back_to_reviewed_code_does_not_find_a_green_check(way: str) -> None:
    fake = github()
    review(fake)
    away = pull(base="dev") if way == "retarget" else pull(head=B)
    there: dict[str, Any] = {"changes": {"base": {"ref": {"from": "main"}}}} if way == "retarget" else {"before": A}
    back: dict[str, Any] = {"changes": {"base": {"ref": {"from": "dev"}}}} if way == "retarget" else {"before": B}
    action = "edited" if way == "retarget" else "synchronize"
    fake.pulls[7] = away
    event(fake, action, **there)
    review(fake, WRONG)
    fake.pulls[7] = pull()
    event(fake, action, **back)
    # The bug can be there too, and the new review has not looked yet.
    assert check(fake) == checks.PENDING
    assert begin(fake).status == start.RUN


def test_green_check_of_a_closed_pull_request_does_not_count_for_a_new_one() -> None:
    fake = github()
    review(fake)
    fake.pulls = {7: pull(state="closed"), 8: pull(8)}
    fake.comments, fake.reviews = [], []
    event(fake, "opened", 8)
    assert check(fake) == checks.PENDING


def test_reopened_pull_request_keeps_its_green_check() -> None:
    fake = github()
    review(fake)
    event(fake, "reopened")
    assert (states(fake), check(fake)) == (["APPROVED"], checks.GREEN)


def test_new_state_of_the_target_branch_ends_the_approval_and_needs_a_review() -> None:
    fake = github()
    review(fake)
    # "Update branch": GitHub keeps the approval when the diff is the same.
    fake.pulls[7] = pull(head=B)
    fake.merge_bases[("main", B)] = "n" * 40
    event(fake, "synchronize", before=A)
    assert states(fake) == ["DISMISSED"]
    assert check(fake, B) == ""
    assert begin(fake).status == start.RUN


def test_late_event_does_not_take_a_newer_approval_away() -> None:
    fake = github(pull(head=B))
    review(fake)
    checks.after_event(fake, REPO, APP, {"action": "synchronize", "pull_request": pull(head=A), "before": C}, BASIS)
    assert states(fake) == ["APPROVED"]


def test_amended_message_keeps_the_verdict_without_a_review() -> None:
    fake = github()
    review(fake)
    fake.pulls[7] = pull(head=B)
    event(fake, "synchronize", before=A)
    end(fake, begin(fake), None, Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A))
    assert states(fake) == ["DISMISSED", "APPROVED"]
    assert fake.reviews[1]["commit"] == B
    assert check(fake, B) == checks.GREEN
    assert begin(fake).status == start.NOTHING_TO_DO
    assert fake.reviews[-1]["body"].startswith("LGTM ✅ Nothing new since the last review.\n")
    assert [review["isMinimized"] for review in fake.reviews] == [True, False]


def test_amended_message_does_not_approve_what_has_open_findings() -> None:
    fake = github()
    review(fake, WRONG)
    fake.pulls[7] = pull(head=B)
    end(fake, begin(fake), None, Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A))
    assert states(fake) == ["CHANGES_REQUESTED"]
    assert check(fake, B) == checks.RED


def test_rebase_skipped_without_approvals_does_not_count_as_looked_at() -> None:
    fake = github()
    off = replace(context(fake), policy=Settings())
    publish.publish(off, publish.Job("success", begin(fake), META, CLEAN, ""))
    fake.pulls[7] = pull(head=B)
    fake.merge_bases[("main", B)] = "n" * 40
    plan = start.plan(fake, REPO, APP, off.request)
    publish.publish(off, publish.Job("success", plan, Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A), None, ""))
    assert start.plan(fake, REPO, APP, off.request).status == start.NOTHING_TO_DO
    current = ledger.read(notes.load(fake, REPO, 7, APP))
    assert current is not None
    assert current.checked == Identity(A, "main", "m" * 40)
    # With approvals switched on, it is no approved version.
    assert not checks.settle(fake, REPO, APP, 7, Reader(fake))
    assert not start.is_reviewed(notes.load(fake, REPO, 7, APP), current.reviewed, BASIS)
    # Nor after another round without approvals, which has not looked at the target branch either.
    fake.pulls[7] = pull(head=C)
    fake.merge_bases[("main", C)] = "n" * 40
    plan = start.plan(fake, REPO, APP, off.request)
    publish.publish(off, publish.Job("success", plan, replace(META, since=B, is_complete=False), CLEAN, ""))
    assert not checks.settle(fake, REPO, APP, 7, Reader(fake))


def test_result_of_newer_code_does_not_approve_an_older_version() -> None:
    fake = github()
    off = replace(context(fake), policy=Settings())

    def step(head: str, base: str, answer: Answer | None, meta: Meta) -> None:
        fake.pulls[7] = pull(head=head)
        fake.merge_bases[("main", head)] = base * 40
        publish.publish(off, publish.Job("success", start.plan(fake, REPO, APP, off.request), meta, answer, ""))

    step(A, "m", WRONG, META)
    step(B, "n", None, Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A))
    fixed = replace(CLEAN, earlier=(Account("r1.1", "fixed", "Gone."),))
    step(C, "n", fixed, replace(META, since=B, is_complete=False))
    # Approvals are switched on, and the branch goes back to the version with the bug.
    fake.pulls[7] = pull(head=A)
    assert not start.is_reviewed(notes.load(fake, REPO, 7, APP), Identity(A, "main", "m" * 40), BASIS)
    end(fake, begin(fake), None, Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A))
    assert "APPROVED" not in states(fake)
    assert check(fake) != checks.GREEN


def test_skipped_excluded_file_carries_no_approval() -> None:
    fake = github()
    off = replace(context(fake), policy=Settings())
    publish.publish(off, publish.Job("success", begin(fake), META, CLEAN, ""))
    fake.pulls[7] = pull(head=B)
    plan = start.plan(fake, REPO, APP, off.request)
    publish.publish(off, publish.Job("success", plan, Meta(bundle.UNCHANGED, 0, 0, basis=BASIS, since=A, is_complete=False), None, ""))
    current = ledger.read(notes.load(fake, REPO, 7, APP))
    assert current is not None
    assert current.checked is not None
    assert (current.reviewed.head, current.checked.head) == (B, A)
    assert not checks.settle(fake, REPO, APP, 7, Reader(fake))


def test_edited_approval_is_dismissed() -> None:
    fake = github()
    review(fake)
    fake.reviews[0]["editor"] = fake.actor("somebody", "User")
    assert [item.reviewed for item in approval.formal(fake, REPO, 7, APP)] == [None]
    event(fake, "reopened")
    assert states(fake) == ["DISMISSED"]


def test_ledger_of_an_older_release_carries_no_approval() -> None:
    fake = github()
    old = {"kind": notes.LEDGER, "round": 1, "result": verdict.CLEAN, "entries": [], **Identity(A, "main", "m" * 40).as_dict()}
    fake.write(fake.comments, notes.hide(old))
    assert not checks.settle(fake, REPO, APP, 7, Reader(fake))
    assert begin(fake).status == start.RUN
    assert start.plan(fake, REPO, APP, context(fake).request).status == start.NOTHING_TO_DO


def test_edited_ledger_or_a_person_s_review_carries_no_approval() -> None:
    fake = github()
    review(fake)
    fake.comments[0]["editor"] = fake.actor("somebody", "User")
    assert not checks.settle(fake, REPO, APP, 7, Reader(fake))
    fake.comments[0]["editor"] = None
    fake.reviews[0]["author"] = fake.actor(OWNER, "User")
    assert approval.formal(fake, REPO, 7, APP) == []
    assert not checks.settle(fake, REPO, APP, 7, Reader(fake))


def test_check_of_another_app_is_left_alone() -> None:
    fake = github()
    other = {"id": 500, "head_sha": A, "name": NAME, "conclusion": "success", "app": {"id": 1, "slug": "other"}}
    fake.checks.append(other)
    review(fake, WRONG)
    assert other["conclusion"] == "success"
    assert [run["conclusion"] for run in fake.checks if run["app"]["slug"] == APP] == [checks.RED]


def test_two_pull_requests_with_the_same_code_are_never_green() -> None:
    fake = github(pull(7), pull(8))
    review(fake)
    assert check(fake) == checks.RED
    assert "#7, #8" in fake.checks[0]["output"]["summary"]
    # Another target or another commit shares nothing.
    fake.pulls = {7: pull(7), 8: pull(8, base="dev"), 9: pull(9, head=B)}
    assert checks.sharing(fake, A, "main") == [7]


def test_second_pull_request_takes_the_green_check_away() -> None:
    fake = github()
    review(fake)
    assert check(fake) == checks.GREEN
    fake.pulls[8] = pull(8)
    assert event(fake, "opened", 8) == 0
    assert check(fake) == checks.RED


def test_second_pull_request_opened_while_the_check_turns_green() -> None:
    fake = github()

    def appear(path: str) -> None:
        if check(fake) == checks.GREEN:
            fake.pulls[8] = pull(8)

    fake.on_write = appear
    review(fake)
    assert check(fake) == checks.RED


@pytest.mark.parametrize("way", ["closed", "retargeted", "pushed"])
def test_the_pull_request_that_is_left_gets_its_check_back(way: str) -> None:
    fake = github()
    review(fake)
    fake.pulls[8] = pull(8)
    event(fake, "opened", 8)
    if way == "closed":
        fake.pulls[8] = pull(8, state="closed")
        left = event(fake, "closed", 8)
    elif way == "retargeted":
        fake.pulls[8] = pull(8, base="dev")
        left = event(fake, "edited", 8, changes={"base": {"ref": {"from": "main"}}})
    else:
        fake.pulls[8] = pull(8, head=B)
        left = event(fake, "synchronize", 8, before=A)
    assert left == 7
    publish.reconcile(context(fake, left), may_review=True)
    assert check(fake) == checks.GREEN
    # From its own verdict, so nothing is queued.
    assert len(fake.comments) == 1


def test_nobody_is_left_alone_when_two_others_remain_or_none() -> None:
    fake = github(pull(7), pull(8), pull(9))
    fake.pulls[9] = pull(9, state="closed")
    assert event(fake, "closed", 9) == 0
    fake.pulls[8] = pull(8, state="closed")
    assert event(fake, "closed", 8) == 7
    fake.pulls[7] = pull(7, state="closed")
    assert event(fake, "closed", 7) == 0
    assert event(fake, "edited", 7, changes={"title": {"from": "x"}}) == 0


def test_reconcile_queues_a_review_that_the_gate_accepts() -> None:
    fake = github()
    publish.reconcile(context(fake), may_review=True)
    assert check(fake) == checks.PENDING
    [asked] = fake.comments
    assert asked["body"].startswith("/review\n")

    def comment(login: str, kind: str, body: str) -> gate.Decision:
        what = {"id": 50, "body": body, "user": {"login": login, "type": kind}}
        return gate.decide(fake, SETTINGS, "issue_comment", {"action": "created", "comment": what, "issue": {"number": 7, "pull_request": {}}})

    assert not comment(f"{APP}[bot]", "Bot", "/review").run
    assert not comment("other[bot]", "Bot", asked["body"]).run
    assert not comment("reader", "User", asked["body"]).run
    decision = comment(f"{APP}[bot]", "Bot", asked["body"])
    assert (decision.run, decision.is_own, decision.command) == (True, True, 50)
    # Until it is done, nothing more is queued.
    publish.reconcile(context(fake), may_review=True)
    assert sum(item["body"].startswith("/review") for item in fake.comments) == 1
    assert len(records.pending(notes.load(fake, REPO, 7, APP))) == 1


@pytest.mark.parametrize(("item", "may_review"), [(pull(), False), (pull(repo=FORK), True)])
def test_reconcile_only_asks_when_it_must_not_start_a_review(item: dict[str, Any], may_review: bool) -> None:
    fake = github(item)
    publish.reconcile(context(fake), may_review=may_review)
    [note] = fake.comments
    assert not note["body"].startswith("/review")
    assert "Comment `/review`" in note["body"]


@pytest.mark.parametrize("item", [pull(draft=True), pull(state="closed")])
def test_reconcile_says_nothing_on_a_draft_or_a_closed_one(item: dict[str, Any]) -> None:
    fake = github(item)
    publish.reconcile(context(fake), may_review=True)
    assert fake.comments == []


def test_every_page_is_read() -> None:
    fake = github(*(pull(number, head=A if number == 150 else B) for number in range(1, 151)))
    assert checks.sharing(fake, A, "main") == [150]
