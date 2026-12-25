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
"""Compares a review with what the case says is wrong."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from case import Case, Truth

# A finding can be a few lines off and still mean the same.
WINDOW = 3
# A finding of the first round that a second one must not report again.
STANDING = ("open", "accepted")
TEXTS = ("title", "problem", "impact", "fix")


def score(case: Case, findings: Sequence[dict[str, Any]], accounts: dict[str, str], verdict: str) -> dict[str, Any]:
    """findings are those of the checked answer, each with "blocks". accounts has the status that every
    finding of the first round got.

    A finding counts for a bug when its place and its words fit. When only one of the two does, it is
    unsure: a person has to look, and until then it counts neither as found nor as a false alarm.
    """
    found: dict[str, bool] = {}
    result: dict[str, Any] = {name: [] for name in ("repeated", "known", "false_blockers", "extra", "unsure")}
    for finding in findings:
        fits = [truth for truth in case.bugs if _is_near(finding, truth) and _has_words(finding, truth)]
        # One finding can describe two bugs in the same line.
        for truth in fits:
            found[truth.id] = found.get(truth.id, False) or finding["blocks"]
        if fits:
            continue
        shown = _shown(finding)
        if not_planted := [truth.id for truth in case.known if _is_near(finding, truth) and _has_words(finding, truth)]:
            result["known"].append({**shown, "of": not_planted})
            continue
        half = [truth.id for truth in case.bugs if _is_near(finding, truth) or _has_words(finding, truth)]
        again = [truth.id for truth in case.earlier if truth.status in STANDING and _is_near(finding, truth) and _has_words(finding, truth)]
        if again:
            result["repeated"].append({**shown, "of": again})
        elif half:
            result["unsure"].append({**shown, "maybe": half})
        else:
            result["false_blockers" if finding["blocks"] else "extra"].append(shown)
    maybe = {name for item in result["unsure"] for name in item["maybe"]}
    reported = {name for item in result["repeated"] for name in item["of"]}
    earlier = {truth.id: {"expected": truth.status, "got": accounts.get(truth.id, _default(truth, reported))} for truth in case.earlier}
    return {
        "bugs": len(case.bugs),
        "found": sorted(found),
        "missed": [truth.id for truth in case.bugs if truth.id not in found and truth.id not in maybe],
        "undecided": [truth.id for truth in case.bugs if truth.id not in found and truth.id in maybe],
        "wrong_weight": [truth.id for truth in case.bugs if truth.id in found and truth.blocks not in (None, found[truth.id])],
        **result,
        "earlier": earlier,
        "wrong_status": sorted(name for name, item in earlier.items() if item["expected"] != item["got"]),
        "verdict": verdict,
        "is_verdict_right": verdict in case.verdicts,
    }


def _default(truth: Truth, reported: set[str]) -> str:
    """Without an account, a finding is as it was. Nobody asks for one of an accepted finding: it stays so,
    unless it was reported again."""
    return "accepted" if truth.status == "accepted" and truth.id not in reported else "open"


def _is_near(finding: dict[str, Any], truth: Truth) -> bool:
    last = finding["line"]
    first = finding["start_line"] or last
    return any(
        finding["path"] == place.path and finding["side"] == place.side and first <= place.last + WINDOW and last >= place.first - WINDOW
        for place in truth.places
    )


def _has_words(finding: dict[str, Any], truth: Truth) -> bool:
    text = " ".join(str(finding[name]) for name in TEXTS).casefold()
    return all(any(word.casefold() in text for word in group) for group in truth.words)


def _shown(finding: dict[str, Any]) -> dict[str, Any]:
    return {"place": f"{finding['path']}:{finding['line']}", "severity": finding["severity"], "title": finding["title"]}
