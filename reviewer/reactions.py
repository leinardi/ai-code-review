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
"""The App's reaction on the pull request: eyes while it works, then the result.

Only decoration, so a call that fails is reported and changes nothing else.
"""

from __future__ import annotations

from reviewer.github import Api, GitHubError

WORKING = "eyes"
# Leaves an earlier result: this run has nothing to say about the newest code.
KEEP = "keep"
# Takes an earlier result away: the newest code has none.
NOTHING = ""


def _own(api: Api, pr: int, app: str) -> dict[str, int]:
    found = api.get(f"issues/{pr}/reactions?per_page=100")
    return {item["content"]: item["id"] for item in found if item["user"] and item["user"]["login"] == f"{app}[bot]"}


def start(api: Api, pr: int) -> None:
    try:
        api.post(f"issues/{pr}/reactions", {"content": WORKING})
    except GitHubError as error:
        print(f"::warning::No reaction: {error}")


def stop(api: Api, pr: int, app: str) -> None:
    """Takes the eyes away, and leaves a result. The log says what it did."""
    try:
        working = _own(api, pr, app).get(WORKING)
        if working is not None:
            api.delete(f"issues/{pr}/reactions/{working}")
        print("The App has no 👀 there." if working is None else "The App's 👀 is removed.")
    except GitHubError as error:
        print(f"::warning::The App's 👀 may still be there: {error}")


def finish(api: Api, pr: int, app: str, result: str, *, has_worked: bool = True) -> None:
    """Shows the result, or one of KEEP and NOTHING. Without has_worked, the eyes are those of another run."""
    try:
        own = _own(api, pr, app)
        if result == KEEP:
            old, result = [WORKING], NOTHING
        else:
            old = list(own)
        old = [name for name in old if has_worked or name != WORKING]
        for content in [name for name in old if name in own and name != result]:
            api.delete(f"issues/{pr}/reactions/{own[content]}")
        if result and result not in own:
            api.post(f"issues/{pr}/reactions", {"content": result})
    except GitHubError as error:
        print(f"::warning::No reaction: {error}")
