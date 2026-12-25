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
"""Pull requests that the settings want no automatic review of, by a label or a word in the title."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from reviewer import text


def _has_word(title: str, word: str) -> bool:
    """WIP is in "[wip] x", and not in "swipe". A sign such as [WIP] or WIP: ends itself."""
    before, after = r"(?<!\w)" if re.match(r"\w", word) else "", r"(?!\w)" if re.search(r"\w$", word) else ""
    return re.search(f"{before}{re.escape(word)}{after}", title, re.IGNORECASE) is not None


@dataclass(frozen=True)
class Skip:
    """The labels and the words. Upper and lower case are the same."""

    labels: tuple[str, ...] = ()
    titles: tuple[str, ...] = ()

    def reason(self, pull: dict[str, Any]) -> str:
        """Why this pull request is skipped as it is now, or nothing."""
        names = [label["name"] for label in pull.get("labels", [])]
        return self._label(names) or self._title(pull.get("title") or "")

    def is_lifted(self, event: dict[str, Any]) -> bool:
        """Whether this event has taken a reason away. Another one can be left."""
        if event["action"] == "unlabeled":
            # Without its name, it can have been one of them. Whether another one is left is looked at later.
            label = event.get("label") or {}
            return bool(self._label([label["name"]])) if "name" in label else bool(self.labels)
        before = event.get("changes", {}).get("title", {}).get("from")
        return event["action"] == "edited" and before is not None and bool(self._title(before)) and not self._title(event["pull_request"]["title"])

    def _label(self, names: Iterable[str]) -> str:
        known = {name.casefold() for name in names}
        return next((f"it has the label {text.code(label)}" for label in self.labels if label.casefold() in known), "")

    def _title(self, title: str) -> str:
        return next((f"its title has {text.code(word)} in it" for word in self.titles if _has_word(title, word)), "")


NEVER = Skip()
