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
"""The step that prepares a round, from the pull request to Claude's prompt, on real repositories."""

from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_git import Repo, numbered
from test_scope import PullRequest

from fakes import APP, REPO, FakeGitHub, pull
from reviewer import bundle, cli, ledger, locks, notes, prepare, related, settings, staging, verdict
from reviewer.command import Options
from reviewer.contract import Answer
from reviewer.identity import Identity
from reviewer.settings import DEFAULT_EXCLUDE, Scoped, Settings
from reviewer.start import RUN, Plan


def record(github: FakeGitHub, known: ledger.Ledger) -> None:
    github.write(github.comments, notes.hide(ledger.finished(known)))


# Small, and without review rules.
SETTINGS = Settings(max_changed_lines=10, exclude=("*.lock",), incremental_review="weak", guidance=())


class Round:
    """One run of the step. The repository is where the server would have it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
        (root / "owner").mkdir()
        self.change = PullRequest(root / "owner")
        self.github = FakeGitHub(pull(title="T", body="D"))
        self.root = root
        self.count = 0
        self.related: tuple[related.Entry, ...] = ()
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(cli, "_api", lambda: self.github)
        monkeypatch.chdir(root)

    def reviewed(self, *, checked: Identity | None, entries: tuple[ledger.Entry, ...] = (), basis: str = SETTINGS.basis) -> None:
        now = Identity(self.change.reviewed, "main", self.change.base)
        record(self.github, ledger.Ledger(1, now, verdict.CLEAN, entries, checked=checked, basis=basis))

    @property
    def first(self) -> Identity:
        return Identity(self.change.reviewed, "main", self.change.base)

    def run(self, base: str, *, approve: bool, command: int = 0, is_asked: bool | None = None, **more: Any) -> dict[str, Any]:
        self.count += 1
        temp = self.root / f"temp{self.count}"
        temp.mkdir()
        plan = Plan(
            RUN,
            "",
            Identity(self.change.repo.git("rev-parse", "HEAD"), "main", base),
            command,
            is_asked=bool(command) if is_asked is None else is_asked,
        )
        known = replace(SETTINGS, approve=settings.ON if approve else settings.OFF, related=self.related, **more)
        values = {
            "RUNNER_TEMP": str(temp),
            "GITHUB_OUTPUT": str(temp / "output"),
            "GITHUB_SERVER_URL": f"file://{self.root}",
            "GITHUB_REPOSITORY": REPO,
            "GH_TOKEN": "token",
            "APP_SLUG": APP,
            "PLAN": json.dumps(plan.as_dict()),
            "REQUEST": json.dumps({"trigger": "auto", "action": "synchronize", "pr": 7, "command": 0, "target": ""}),
            "SETTINGS": json.dumps(known.as_dict()),
            "RELATED_TOKEN": "",
        }
        for name, value in values.items():
            self.monkeypatch.setenv(name, value)
        assert cli.run_bundle() == 0
        text = (temp / "output").read_text(encoding="utf-8")
        meta = json.loads(next(line for line in text.splitlines() if line.startswith("meta=")).removeprefix("meta="))
        work = temp / "ai-code-review"
        state = work / "round.json"
        return {
            "meta": meta,
            "prompt": text,
            "since": (work / "data/since/001.txt").read_text(encoding="utf-8") if (work / "data/since").exists() else "",
            "diff": (work / "data/diff/001.txt").read_text(encoding="utf-8") if (work / "data/diff").exists() else "",
            "data": sorted(item.name for item in (work / "data").iterdir()) if (work / "data").exists() else [],
            "base": (work / "data/base/001.txt").read_text(encoding="utf-8") if (work / "data/base").exists() else "",
            "state": json.loads(state.read_text(encoding="utf-8")) if state.exists() else {},
        }


@pytest.fixture
def rounds(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Round:
    return Round(monkeypatch, tmp_path)


@pytest.mark.parametrize("approve", [True, False])
def test_first_round_is_full(rounds: Round, approve: bool) -> None:
    done = rounds.run(rounds.change.base, approve=approve)
    assert (done["meta"]["status"], done["meta"]["since"], done["meta"]["model"]) == (bundle.REVIEW, "", "opus")
    assert done["meta"]["is_complete"]
    assert done["data"] == ["diff", "files.txt", "head", "pull-request.json"]
    assert "Read all of them" in done["prompt"]


def test_what_nobody_can_read_is_listed(rounds: Round, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever Claude says about it."""
    monkeypatch.setattr(staging, "LARGEST_FILE", 1000)
    monkeypatch.setattr(locks, "LARGEST_FILE", 10)
    rounds.change.repo.commit(
        {"logo.PNG": b"\0a", "big.png": b"\0" * 1001, "a.zip": b"\0a", "large.txt": "x\n" * 600, "Cargo.lock": LOCK.format("2.0.0")}
    )
    rounds.change.repo.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},module")
    rounds.change.repo.git("commit", "--quiet", "--message=x")
    meta = rounds.run(rounds.change.base, approve=True, exclude=DEFAULT_EXCLUDE, max_changed_lines=1000)["meta"]
    assert meta["unseen"] == ["a.zip: binary", "big.png: binary", "module: submodule"]
    image = "logo.PNG: an image, looked at only when it matters"
    assert meta["partial"] == ["large.txt: only its changed lines, too large", image, "Cargo.lock: left out, it is too large"]


def test_long_line_is_shown_whole_and_counts_as_many(rounds: Round) -> None:
    rounds.change.repo.commit({"data.json": f"{'x' * 5000}END\n"})
    done = rounds.run(rounds.change.base, approve=True, max_changed_lines=100)
    assert "R1 (4 of 4) +" in done["diff"]
    assert "END" in done["diff"]
    small = rounds.run(rounds.change.base, approve=True, max_changed_lines=40)["meta"]
    assert (small["status"], small["size"] > 50) == (bundle.TOO_LARGE, True)


@pytest.mark.parametrize("approve", [True, False])
def test_later_round_shows_what_is_new(rounds: Round, approve: bool) -> None:
    rounds.reviewed(checked=rounds.first)
    rounds.change.repo.commit({"b.txt": "new\n"})
    done = rounds.run(rounds.change.base, approve=approve)
    assert (done["meta"]["since"], done["meta"]["model"], done["meta"]["size"]) == (rounds.change.reviewed, "sonnet", 1)
    assert (done["meta"]["is_complete"], done["state"]["is_all_new"]) == (True, False)
    assert "earlier.json" in done["data"]
    assert "since" in done["data"]
    assert "base" not in done["data"]


@pytest.mark.parametrize(
    ("full", "incremental", "tier", "expected"),
    [
        ("strong", "strong", None, ("opus", "opus")),
        ("strong", "weak", None, ("opus", "sonnet")),
        ("weak", "strong", None, ("sonnet", "opus")),
        # What a command says counts, whatever the inputs are.
        ("strong", "strong", "weak", ("sonnet", "sonnet")),
        ("weak", "weak", "strong", ("opus", "opus")),
    ],
)
def test_model_of_a_round(  # noqa: PLR0913, PLR0917
    rounds: Round, monkeypatch: pytest.MonkeyPatch, full: str, incremental: str, tier: str | None, expected: tuple[str, str]
) -> None:
    read = cli._plan
    monkeypatch.setattr(cli, "_plan", lambda: replace(read(), options=Options(tier=tier)))
    inputs: dict[str, Any] = {"full_review": full, "incremental_review": incremental}
    first = rounds.run(rounds.change.base, approve=False, **inputs)["meta"]
    rounds.reviewed(checked=rounds.first)
    rounds.change.repo.commit({"b.txt": "new\n"})
    later = rounds.run(rounds.change.base, approve=False, **inputs)["meta"]
    assert (first["since"], later["since"]) == ("", rounds.change.reviewed)
    assert (first["model"], later["model"]) == expected


def test_new_target_branch_is_looked_at_only_for_an_approval(rounds: Round) -> None:
    rounds.reviewed(checked=rounds.first)
    base = rounds.change.move_main({"helper.txt": "two\n"})
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    assert rounds.run(base, approve=False)["meta"]["status"] == bundle.UNCHANGED
    done = rounds.run(base, approve=True)
    assert (done["meta"]["status"], done["meta"]["since"]) == (bundle.REVIEW, rounds.change.reviewed)
    assert (done["meta"]["has_new_base"], done["meta"]["is_complete"], done["state"]["is_all_new"]) == (True, True, True)
    assert "helper.txt" in done["base"]
    assert "+two" in done["base"]
    assert "a.txt" not in done["base"]
    assert "Read `base/`" in done["prompt"].replace("base/` and", "base/`")


def test_target_branch_that_gained_a_lot_means_a_full_review(rounds: Round) -> None:
    rounds.reviewed(checked=rounds.first)
    base = rounds.change.move_main({"helper.txt": numbered(30)})
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    done = rounds.run(base, approve=True)
    assert (done["meta"]["since"], done["meta"]["model"], done["state"]["is_all_new"]) == ("", "opus", False)


@pytest.mark.parametrize("approve", [True, False])
def test_amended_message_needs_no_review(rounds: Round, approve: bool) -> None:
    rounds.reviewed(checked=rounds.first)
    rounds.change.repo.git("commit", "--quiet", "--amend", "--message=other")
    done = rounds.run(rounds.change.base, approve=approve)
    assert (done["meta"]["status"], done["meta"]["since"]) == (bundle.UNCHANGED, rounds.change.reviewed)
    assert done["meta"]["is_complete"]


def test_new_excluded_file_is_not_nothing_new_for_an_approval(rounds: Round) -> None:
    rounds.reviewed(checked=rounds.first, basis=Settings(exclude=("*.min.js",)).basis)
    rounds.change.repo.commit({"x.min.js": "new\n"})
    skipped = rounds.run(rounds.change.base, approve=False, exclude=("*.min.js",))["meta"]
    assert (skipped["status"], skipped["is_complete"]) == (bundle.UNCHANGED, False)
    done = rounds.run(rounds.change.base, approve=True, exclude=("*.min.js",))
    assert (done["meta"]["status"], done["meta"]["excluded"]) == (bundle.REVIEW, ["x.min.js"])
    assert "locks" not in done["data"]


def test_round_after_a_skipped_rebase_knows_that_something_is_missing(rounds: Round) -> None:
    base = rounds.change.move_main({"helper.txt": "two\n"})
    old = rounds.first
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    moved = Identity(rounds.change.repo.git("rev-parse", "HEAD"), "main", base)
    record(rounds.github, ledger.Ledger(1, moved, verdict.CLEAN, checked=old, basis=SETTINGS.basis))
    rounds.change.repo.commit({"b.txt": "new\n"})
    assert not rounds.run(base, approve=False)["meta"]["is_complete"]
    done = rounds.run(base, approve=True)
    assert (done["meta"]["is_complete"], done["meta"]["has_new_base"], done["meta"]["since"]) == (True, True, old.head)


def test_ledger_without_what_was_looked_at_means_a_full_review(rounds: Round) -> None:
    rounds.reviewed(checked=None)
    done = rounds.run(rounds.change.base, approve=True)
    assert (done["meta"]["status"], done["meta"]["since"]) == (bundle.REVIEW, "")


BUMP = "Updates `serde` from 1.0.0 to 1.1.0\n- [Release notes](https://github.com/serde-rs/serde/releases)\n"
BOT = {"login": "dependabot[bot]", "type": "Bot"}


def update(rounds: Round, author: dict[str, str]) -> None:
    rounds.github.pulls[7] = pull(title="T", body="D", user=author)
    rounds.github.messages = [BUMP]
    notes = {"tag_name": "v1.1.0", "body": "Breaking: x is gone.", "draft": False, "prerelease": False}
    rounds.github.others["/repos/serde-rs/serde/releases"] = [notes]


@pytest.mark.parametrize(("author", "status"), [(BOT, bundle.REVIEW), ({"login": "owner", "type": "User"}, bundle.NOTHING)])
def test_update_in_a_lock_file_alone_is_reviewed_for_a_bot(rounds: Round, author: dict[str, str], status: str) -> None:
    update(rounds, author)
    rounds.change.repo.git("reset", "--quiet", "--hard", "main-line")
    rounds.change.repo.commit({"x.lock": "new\n"})
    done = rounds.run(rounds.change.base, approve=False)
    assert (done["meta"]["status"], done["meta"]["excluded"]) == (status, ["x.lock"])
    if status == bundle.REVIEW:
        assert "dependencies" in done["data"]
        assert "Start with `dependencies/updates.txt`" in done["prompt"]
        text = (rounds.root / "temp1/ai-code-review/data/dependencies/001.txt").read_text(encoding="utf-8")
        assert "Breaking: x is gone." in text


def test_new_version_in_a_lock_file_is_a_new_round_for_a_bot(rounds: Round) -> None:
    rounds.reviewed(checked=rounds.first, basis=Settings(exclude=("*.pins",)).basis)
    # A lock file under a name that only the bot's update tells.
    rounds.change.repo.commit({"x.pins": "new\n"})
    update(rounds, {"login": "owner", "type": "User"})
    assert rounds.run(rounds.change.base, approve=False, exclude=("*.pins",))["meta"]["status"] == bundle.UNCHANGED
    update(rounds, BOT)
    done = rounds.run(rounds.change.base, approve=False, exclude=("*.pins",))
    # What breaks is in old code, and is no late finding.
    assert (done["meta"]["status"], done["state"]["is_all_new"]) == (bundle.REVIEW, True)


LOCK = '[[package]]\nname = "parser"\nversion = "{}"\n\n[[package]]\nname = "other"\nversion = "1.0.0"\n'


def result(rounds: Round, *findings: tuple[str, int | None]) -> str:
    """The result of an answer with a medium finding on each of these lines."""
    common = {"start_line": None, "side": "RIGHT", "severity": "medium", "category": "correctness", "title": "T"}
    common |= {"problem": "P", "impact": "I", "fix": "F", "sketch": None}
    items = [{**common, "path": path, "line": line, "suggestion": None} for path, line in findings]
    temp = rounds.root / f"temp{rounds.count}"
    (temp / "answer.json").write_text(
        json.dumps({"description": "D", "differs": "", "summary": "S", "verdict": "approve", "earlier": [], "findings": items}), encoding="utf-8"
    )
    for name, value in {"ANSWER_FILE": str(temp / "answer.json"), "CLAUDE_TOKEN": "c" * 40, "GITHUB_OUTPUT": str(temp / "checked")}.items():
        rounds.monkeypatch.setenv(name, value)
    (temp / "checked").unlink(missing_ok=True)
    assert cli.run_check_answer() == 0
    text = (temp / "checked").read_text(encoding="utf-8")
    answer = Answer.read(json.loads(text.removeprefix("answer=")))
    return verdict.of(answer)


def test_quoted_line_is_looked_up_in_the_file(rounds: Round) -> None:
    rounds.change.repo.commit({"a.py": "one = 1\ntwo = 2\nthree = 3\n"})
    plan = Plan(RUN, "", Identity(rounds.change.repo.git("rev-parse", "HEAD"), "main", rounds.change.base))
    git = rounds.change.repo.bare
    assert prepare._lines(git, plan, "a.py") == ["one = 1", "two = 2", "three = 3", ""]
    # Claude can name anything.
    assert [prepare._lines(git, plan, path) for path in ("none.py", "a\0b", "../a.py", "")] == [[], [], [], []]


def test_lock_file_alone_is_a_new_round(rounds: Round) -> None:
    """By a person, with nothing else in the push and without approvals."""
    rounds.change.repo.commit({"Cargo.lock": LOCK.format("1.0.0"), "old.py": "parser.read()\n"})
    rounds.change.reviewed = rounds.change.repo.git("rev-parse", "HEAD")
    rounds.reviewed(checked=rounds.first, basis=Settings().basis)
    rounds.change.repo.commit({"Cargo.lock": LOCK.format("2.0.0")})
    done = rounds.run(rounds.change.base, approve=False, exclude=DEFAULT_EXCLUDE)
    assert (done["meta"]["status"], done["meta"]["excluded"], done["state"]["is_all_new"]) == (bundle.REVIEW, ["Cargo.lock"], False)
    assert "locks" in done["data"]
    assert "lists those that are cut or left out" in done["prompt"]
    text = (rounds.root / "temp1/ai-code-review/data/locks/001.txt").read_text(encoding="utf-8")
    assert 'R3 +version = "2.0.0"' in text
    # Each one alone, because a result that blocks already says nothing about the others.
    assert result(rounds, ("Cargo.lock", 3)) == verdict.CHANGES
    for finding in (("Cargo.lock", 2), ("Cargo.lock", None), ("Cargo.lock", 7), ("old.py", 1), ("old.py", None), ("yarn.lock", 3)):
        assert result(rounds, finding) == verdict.NITS, finding


def test_new_version_in_a_manifest_can_break_old_code(rounds: Round) -> None:
    rounds.change.repo.commit({"Cargo.toml": 'parser = "1"\n', "old.py": "parser.read()\n"})
    rounds.change.reviewed = rounds.change.repo.git("rev-parse", "HEAD")
    rounds.reviewed(checked=rounds.first)
    rounds.change.repo.commit({"Cargo.toml": 'parser = "2"\n'})
    done = rounds.run(rounds.change.base, approve=False)
    assert "put the finding on the line that\nbrings the version" in done["prompt"]
    assert result(rounds, ("Cargo.toml", 1)) == verdict.CHANGES
    assert result(rounds, ("old.py", 1)) == verdict.NITS


def test_action_a_person_updates_in_a_later_round_can_break_old_code(rounds: Round) -> None:
    rounds.change.repo.commit({"ci.yaml": f"uses: a/b@{'1' * 40} # v1.0.0\n"})
    rounds.change.reviewed = rounds.change.repo.git("rev-parse", "HEAD")
    rounds.reviewed(checked=rounds.first)
    rounds.change.repo.commit({"b.txt": "new\n"})
    # The pin is an old one in this round.
    assert not rounds.run(rounds.change.base, approve=True)["state"]["is_all_new"]
    rounds.change.repo.commit({"ci.yaml": f"uses: a/b@{'2' * 40} # v2.0.0\n"})
    done = rounds.run(rounds.change.base, approve=True)
    assert done["state"]["is_all_new"]
    assert "not checked" in done["meta"]["unknown_pins"][0]


def test_wrong_pin_is_in_the_result(rounds: Round) -> None:
    rounds.change.repo.commit({"ci.yaml": f"uses: a/b@{'1' * 40} # v1.0.0\n"})
    rounds.github.others["/repos/a/b/git/ref/tags/v1.0.0"] = {"object": {"type": "commit", "sha": "2" * 40}}
    done = rounds.run(rounds.change.base, approve=False)
    assert done["meta"]["wrong_pins"] == ["a/b@111111111111 # v1.0.0 in ci.yaml: the tag is another commit, 222222222222"]
    assert "dependencies" in done["data"]


def relate(rounds: Round, *, is_eager: bool, **changes: Any) -> None:
    """A related repository, which the pull request needs a change of."""
    if not (rounds.root / "o").exists():
        (rounds.root / "o").mkdir()
        head = Repo(rounds.root / "o/shared").commit({"shared.txt": "one\n"})
        rounds.github.others["/repos/o/shared"] = {"private": False}
        rounds.github.others["/repos/o/shared/pulls/3"] = {"state": "open", "merged": False, "head": {"sha": head}}
        rounds.github.others["/repos/o/shared/pulls/3/files"] = [{"status": "added", "filename": "shared.txt"}]
    rounds.github.pulls[7] = pull(**{"title": "T", "body": "Depends-On: shared#3", **changes})
    rounds.related = (related.Entry(("o/shared",), "The parser.", is_eager),)


def test_pull_request_it_depends_on_is_copied(rounds: Round) -> None:
    relate(rounds, is_eager=False)
    done = rounds.run(rounds.change.base, approve=True)
    assert done["meta"]["unmerged"] == ["shared#3"]
    assert "- `o/shared`, in `related/o/shared/`. The parser. With its pull request #3" in done["prompt"]
    # The version in use can be fetched next to it.
    assert "mcp.json\n" in done["prompt"]
    assert "Check it twice" in done["prompt"]
    # Inside checked, next to its other parts.
    assert "are none.\n  - `needs_release`: what works only" in done["prompt"]
    assert "<!--" not in done["prompt"]
    folder = rounds.root / "temp1/ai-code-review/data/related"
    assert (folder / "o/shared/shared.txt").exists()
    assert "`related/_pulls/o--shared.txt` lists the files it changes." in done["prompt"]
    assert (folder / "_pulls/o--shared.txt").read_text(encoding="utf-8") == "added: shared.txt\n"


def test_related_repository_on_demand(rounds: Round) -> None:
    relate(rounds, is_eager=False, body="")
    done = rounds.run(rounds.change.base, approve=True)
    work = rounds.root / "temp1/ai-code-review"
    assert f"mcp-config={work}/mcp.json\n" in done["prompt"]
    assert "`mcp__related__fetch` gets it" in done["prompt"]
    assert "worth fetching" in done["prompt"]
    assert "needs_release" not in done["prompt"]
    budget = json.loads((work / "related.json").read_text(encoding="utf-8"))["budget"]
    assert (budget["seconds"], 800 < budget["ends"] - time.time() <= 900) == (180, True)
    assert "related" not in done["data"]
    # The token is in neither the configuration nor the data.
    assert "token" not in (work / "mcp.json").read_text(encoding="utf-8")


def test_release_notes_of_a_bot_are_no_dependency(rounds: Round) -> None:
    relate(rounds, is_eager=True, user=BOT)
    assert rounds.run(rounds.change.base, approve=True)["meta"]["unmerged"] == []


def test_private_related_repository_needs_a_private_one_or_an_opt_in(rounds: Round) -> None:
    relate(rounds, is_eager=True, body="")
    rounds.github.others["/repos/o/shared"] = {"private": True}
    assert "related" not in rounds.run(rounds.change.base, approve=True)["data"]
    done = rounds.run(rounds.change.base, approve=True, allow_private_related=True)
    assert "related" in done["data"]
    assert "never quote or describe its code" in done["prompt"]
    rounds.github.others[f"/repos/{REPO}"] = {"private": True}
    done = rounds.run(rounds.change.base, approve=True)
    assert "related" in done["data"]
    assert "never quote or describe its code" not in done["prompt"]


def test_review_rules(rounds: Round) -> None:
    (rounds.root / "AGENTS.md").write_text("Be careful.\n", encoding="utf-8")
    done = rounds.run(rounds.change.base, approve=False, guidance=(Scoped("AGENTS.md"), Scoped("AGENT.md")))
    assert '<rules file="AGENTS.md">\nBe careful.\n</rules>' in done["prompt"]
    assert done["meta"]["unread_rules"] == ["AGENT.md: there is no such file on the default branch"]


GOOD, BAD = '{"approve": true}', '{"aprove": true}'


@pytest.mark.parametrize("how", ["plain", "excluded", "too large", "nothing else"])
@pytest.mark.parametrize("approve", [True, False])
def test_settings_that_a_pull_request_breaks(rounds: Round, how: str, approve: bool) -> None:
    changes: dict[str, Any] = {}
    if how in ("excluded", "nothing else"):
        changes = {"exclude": ("*.yaml",)}
    basis = Settings(exclude=("*.yaml",)).basis
    if how == "nothing else":
        rounds.reviewed(checked=rounds.first, basis=basis)
    rounds.change.repo.commit({settings.FILE: BAD, **({"big.txt": numbered(30)} if how == "too large" else {})})
    done = rounds.run(rounds.change.base, approve=approve, **changes)
    assert done["meta"]["wrong_settings"] == ["aprove: there is no such setting"]
    assert done["meta"]["status"] == (bundle.TOO_LARGE if how == "too large" else bundle.REVIEW)
    # It is checked and not used.
    assert (done["meta"]["problems"], done["meta"]["basis"]) == ([], basis if changes else SETTINGS.basis)


def test_settings_that_a_pull_request_only_changes(rounds: Round) -> None:
    rounds.change.repo.commit({settings.FILE: GOOD})
    assert rounds.run(rounds.change.base, approve=True)["meta"]["wrong_settings"] == []
    rounds.change.repo.git("rm", "--quiet", settings.FILE)
    rounds.change.repo.commit({"b.txt": "x\n"})
    assert rounds.run(rounds.change.base, approve=True)["meta"]["wrong_settings"] == []


def test_old_mistake_is_not_the_pull_requests(rounds: Round) -> None:
    base = rounds.change.move_main({settings.FILE: BAD})
    rounds.change.repo.git("rebase", "--quiet", "main-line")
    assert rounds.run(base, approve=False)["meta"]["wrong_settings"] == []


def test_settings_as_a_link(rounds: Round) -> None:
    (rounds.change.repo.root / settings.FILE).symlink_to("a.txt")
    rounds.change.repo.commit({"b.txt": "x\n"})
    assert rounds.run(rounds.change.base, approve=True)["meta"]["wrong_settings"] == [".ai-code-review.yaml: it is no regular file"]


@pytest.mark.parametrize("approve", [True, False])
def test_other_settings_than_in_the_last_round_mean_a_full_review(rounds: Round, approve: bool) -> None:
    rounds.reviewed(checked=rounds.first)
    rounds.change.repo.commit({"b.txt": "new\n"})
    done = rounds.run(rounds.change.base, approve=approve, exclude=())
    assert (done["meta"]["status"], done["meta"]["since"]) == (bundle.REVIEW, "")
    # A version nobody has touched since is no exception.
    rounds.change.repo.git("reset", "--quiet", "--hard", rounds.change.reviewed)
    assert rounds.run(rounds.change.base, approve=approve, exclude=())["meta"]["status"] == bundle.REVIEW


def test_mistakes_reach_the_result(rounds: Round) -> None:
    done = rounds.run(rounds.change.base, approve=False, problems=("x: y",), instructions=(Scoped("Be kind."), Scoped("Be brief.")))
    assert done["meta"]["problems"] == ["x: y"]
    assert "Be kind.\n\nBe brief." in done["prompt"]
