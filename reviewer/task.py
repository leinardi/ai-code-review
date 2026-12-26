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
"""What the review job works on, and the tokens it reads repositories with."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from reviewer import related, settings
from reviewer.github import Api
from reviewer.identity import Identity
from reviewer.settings import Settings
from reviewer.start import Plan


def identity_of(plan: Plan) -> Identity:
    if plan.identity is None:
        raise ValueError("a review without an identity")
    return plan.identity


def basis_of(known: Settings) -> str | None:
    """What a review has to have in common with the settings to count, or None when nothing is approved."""
    return known.basis if known.approve == settings.ON else None


@dataclass(frozen=True)
class Task:
    """What the review job works on, read from the environment once. server and repo are where the pull request
    is, and work is the job's own folder. access is what the related repositories can be read with, the job's own
    token first.
    """

    server: str
    repo: str
    work: Path
    known: Settings
    plan: Plan
    access: tuple[related.Access, ...]

    @property
    def api(self) -> Api:
        return self.access[0].api

    @property
    def token(self) -> str:
        return self.access[0].token

    @property
    def url(self) -> str:
        return f"{self.server}/{self.repo}"

    @property
    def data(self) -> Path:
        """What Claude can read."""
        return self.work / "data"

    @property
    def reviewed(self) -> Identity:
        return identity_of(self.plan)

    @property
    def basis(self) -> str | None:
        """That of the settings, or None when nothing is approved."""
        return basis_of(self.known)
