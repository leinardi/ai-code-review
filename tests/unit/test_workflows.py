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
"""Which job of review.yaml can hold which secret, read from the file."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from bench import script_of

ROOT = Path(__file__).resolve().parents[2]


def jobs(name: str) -> dict[str, str]:
    text = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8").split("\njobs:\n")[1]
    parts = re.split(r"^  ([a-z-]+):$", text, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def test_no_job_holds_both_secrets() -> None:
    found = {name: set(re.findall(r"secrets\.([a-z-]+)", text)) for name, text in jobs("review.yaml").items()}
    assert found == {
        "gate": {"app-private-key"},
        "review": {"claude-code-oauth-token", "anthropic-api-key", "related-token"},
        "publish": {"app-private-key"},
        "cancelled": {"app-private-key"},
        "reconcile": {"app-private-key"},
    }


@pytest.mark.parametrize(("has_token", "has_key", "status"), [("true", "false", 0), ("false", "true", 0), ("true", "true", 1), ("false", "false", 1)])
def test_claude_starts_with_exactly_one_credential(has_token: str, has_key: str, status: int) -> None:
    action = (ROOT / "review/action.yaml").read_text(encoding="utf-8")
    names, script = script_of(action, "Check that there is one credential for Claude")
    assert names == {"HAS_TOKEN", "HAS_KEY"}
    env = {"PATH": os.environ["PATH"], "HAS_TOKEN": has_token, "HAS_KEY": has_key}
    assert subprocess.run(["bash", "-c", script], env=env, stdout=subprocess.DEVNULL, check=False).returncode == status


def test_claude_gets_the_credential_that_the_answer_is_checked_for() -> None:
    review = jobs("review.yaml")["review"]
    for name in ("claude-code-oauth-token", "anthropic-api-key"):
        assert f"          {name}: ${{{{ secrets.{name} }}}}\n" in review
    assert "CLAUDE_TOKEN: ${{ secrets.anthropic-api-key || secrets.claude-code-oauth-token }}" in review


def test_settings_come_from_the_file_alone() -> None:
    """An input would be a second place for them, and only the gate's version may reach a review."""
    text = (ROOT / ".github/workflows/review.yaml").read_text(encoding="utf-8")
    assert set(re.findall(r"inputs\.([a-z-]+)", text)) == {"app-client-id", "sandbox-faults"}
    assert re.findall(r"SETTINGS: (.*)", text) == ["${{ needs.gate.outputs.settings }}"]
    for name in ("gate", "publish", "reconcile"):
        action = (ROOT / name / "action.yaml").read_text(encoding="utf-8")
        assert re.findall(r"run: (.*)", action)[0] == 'python3 -I "${RUN}" settings', name
        assert "SETTINGS: ${{ steps.settings.outputs.settings }}" in action, name


def test_the_whole_secrets_context_is_never_used() -> None:
    for path in (ROOT / ".github/workflows").glob("re*.yaml"):
        assert not re.search(r"secrets\s*\)|secrets\s*\[|secrets:\s*inherit", path.read_text(encoding="utf-8"))


def test_an_acceptance_is_published_without_a_review() -> None:
    found = {name: re.findall(r"^    if: (.*)$", text, flags=re.MULTILINE) for name, text in jobs("review.yaml").items()}
    assert found["review"] == ["needs.gate.outputs.run == 'true'"]
    assert found["publish"] == ["always() && (needs.gate.outputs.run == 'true' || needs.gate.outputs.accept == 'true')"]
    assert "accept: ${{ steps.gate.outputs.accept }}" in jobs("review.yaml")["gate"]
    assert "value: ${{ steps.gate.outputs.accept }}" in (ROOT / "gate/action.yaml").read_text(encoding="utf-8")


def test_usage_gets_from_the_transcript_to_the_summary() -> None:
    """A link that is missing fails nothing: the summary just has no numbers."""
    found = jobs("review.yaml")
    assert "      usage: ${{ steps.review.outputs.usage }}\n" in found["review"]
    assert "          usage: ${{ needs.review.outputs.usage }}\n" in found["publish"]
    assert "    value: ${{ steps.session.outputs.usage }}\n" in (ROOT / "review/action.yaml").read_text(encoding="utf-8")
    assert "        USAGE: ${{ inputs.usage }}\n" in (ROOT / "publish/action.yaml").read_text(encoding="utf-8")


def test_eyes_go_only_when_somebody_cancels_the_run() -> None:
    """A newer review cancels the review job alone. After publish, so that nothing is left to come."""
    found = jobs("review.yaml")["cancelled"]
    assert "    if: cancelled() && needs.gate.outputs.run == 'true'\n" in found
    assert "    needs: [gate, review, publish]\n" in found
    assert "concurrency" not in found


def test_review_can_write_nothing() -> None:
    assert ": write" not in jobs("review.yaml")["review"]
    assert "secrets." not in jobs("resolve.yaml")["resolve"]


def test_app_tokens_cannot_write_code() -> None:
    """The App may have contents: write, so that GitHub counts its approvals. No job uses it."""
    holders = [path for path in ROOT.glob("*/action.yaml") if "create-github-app-token" in path.read_text(encoding="utf-8")]
    assert {path.parent.name for path in holders} == {"gate", "publish", "reconcile", "cancelled"}
    for path in holders:
        if path.parent.name == "cancelled":
            assert re.findall(r"permission-(.*)", path.read_text(encoding="utf-8")) == ["pull-requests: write"]
            continue
        # Without any permission, a token gets everything the App has.
        assert re.findall(r"permission-contents: (.*)", path.read_text(encoding="utf-8")) == ["read", "read"], path


def test_every_action_gets_updates() -> None:
    text = (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
    listed = re.findall(r'^      - "/([a-z]+)"$', text, flags=re.MULTILINE)
    assert listed == sorted(path.parent.name for path in ROOT.glob("*/action.yaml"))


def test_the_unchecked_answer_is_never_a_variable() -> None:
    """The log shows a step's variables and inputs, before the check for secrets could stop them."""
    root = Path(__file__).resolve().parents[2]
    files = [*(root / ".github/workflows").glob("*.yaml"), *root.glob("*/action.yaml")]
    assert len(files) > 5
    for path in files:
        assert "structured_output" not in path.read_text(encoding="utf-8"), path
