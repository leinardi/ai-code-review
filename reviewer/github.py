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
"""A small GitHub API client: REST and GraphQL, standard library only."""

from __future__ import annotations

import http.client
import itertools
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Protocol

TIMEOUT = 30
ATTEMPTS = 3
PAUSE = 2.0
PAGE = 100
HTTP_NOT_FOUND = 404
HTTP_UNPROCESSABLE = 422
HTTP_RATE_LIMITED = 429
HTTP_SERVER_ERROR = 500


class GitHubError(Exception):
    """A call GitHub refused or did not answer. status is 0 when there was no answer."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"GitHub API: {status or 'no answer'}: {message}")
        self.status = status

    @property
    def is_temporary(self) -> bool:
        return self.status in (0, HTTP_RATE_LIMITED) or self.status >= HTTP_SERVER_ERROR


class Api(Protocol):
    """What the rest of the package needs, so the tests can put a fake in its place."""

    def get(self, path: str) -> Any: ...
    def post(self, path: str, body: dict[str, Any]) -> Any: ...
    def patch(self, path: str, body: dict[str, Any]) -> Any: ...
    def put(self, path: str, body: dict[str, Any]) -> Any: ...
    def delete(self, path: str) -> Any: ...
    def graphql(self, query: str, variables: dict[str, Any]) -> Any: ...


class GitHub:
    """Calls the API with one token. Paths are relative to the repository, or start with a slash."""

    def __init__(self, token: str, repo: str, api_url: str = "https://api.github.com") -> None:
        self._token = token
        self._repo = repo
        self._api = api_url.rstrip("/")

    def get(self, path: str) -> Any:
        return self._call("GET", self._url(path), None, attempts=ATTEMPTS)

    def post(self, path: str, body: dict[str, Any]) -> Any:
        # Never repeated: a call that failed without an answer may still have posted something.
        return self._call("POST", self._url(path), body, attempts=1)

    def patch(self, path: str, body: dict[str, Any]) -> Any:
        return self._call("PATCH", self._url(path), body, attempts=ATTEMPTS)

    def put(self, path: str, body: dict[str, Any]) -> Any:
        return self._call("PUT", self._url(path), body, attempts=ATTEMPTS)

    def delete(self, path: str) -> Any:
        return self._call("DELETE", self._url(path), None, attempts=ATTEMPTS)

    def graphql(self, query: str, variables: dict[str, Any]) -> Any:
        attempts = 1 if query.lstrip().startswith("mutation") else ATTEMPTS
        answer = self._call("POST", f"{self._api}/graphql", {"query": query, "variables": variables}, attempts=attempts)
        if answer.get("errors"):
            raise GitHubError(200, "; ".join(str(error.get("message")) for error in answer["errors"]))
        return answer["data"]

    def _url(self, path: str) -> str:
        return f"{self._api}{path}" if path.startswith("/") else f"{self._api}/repos/{self._repo}/{path}"

    def _call(self, method: str, url: str, body: dict[str, Any] | None, *, attempts: int) -> Any:
        for attempt in range(1, attempts):
            try:
                return self._once(method, url, body)
            except GitHubError as error:
                if not error.is_temporary:
                    raise
                time.sleep(PAUSE * attempt)
        return self._once(method, url, body)

    def _once(self, method: str, url: str, body: dict[str, Any] | None) -> Any:
        request = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode())
        request.add_header("Authorization", f"Bearer {self._token}")
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("X-GitHub-Api-Version", "2022-11-28")
        request.add_header("User-Agent", "ai-code-review")
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raise GitHubError(error.code, _message(error.read())) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as error:
            raise GitHubError(0, type(error).__name__) from None
        return json.loads(raw) if raw else None


def get_all(api: Api, path: str) -> list[Any]:
    """Every item of a list that GitHub gives in pages."""
    found: list[Any] = []
    join = "&" if "?" in path else "?"
    for page in itertools.count(1):
        items = api.get(f"{path}{join}per_page={PAGE}&page={page}")
        found += items
        if len(items) < PAGE:
            break
    return found


def _message(raw: bytes) -> str:
    try:
        return str(json.loads(raw).get("message", ""))[:300]
    except (ValueError, AttributeError):
        return ""


def quote(value: str) -> str:
    """One path segment."""
    return urllib.parse.quote(value, safe="")
