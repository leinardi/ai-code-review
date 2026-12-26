#!/usr/bin/env bash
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
# Points the callers in ai-code-review-sandbox at a commit of this repository, for the sandbox tests
# (docs/internal/sandbox.md) and to go back to a release after them.
#
#   scripts/sandbox-pin.sh COMMIT LABEL     such as: "$(git rev-parse HEAD)" "my-branch"
#
# The commit has to be on GitHub. This merges a pull request into the sandbox's default branch with the
# admin bypass, because a caller counts only there. It touches no other repository.
set -euo pipefail

SANDBOX="leinardi/ai-code-review-sandbox"
SOURCE="leinardi/ai-code-review"

if [[ $# -ne 2 || ! "$1" =~ ^[0-9a-f]{40}$ || ! "$2" =~ ^[A-Za-z0-9._/-]+$ ]]; then
  echo "usage: ${0##*/} COMMIT LABEL (a full commit hash, and a word for the comment next to it)" >&2
  exit 2
fi
commit="$1" label="$2"

gh api "repos/${SOURCE}/commits/${commit}" --jq .sha >/dev/null

# Not with gh repo clone: gh installed as a snap cannot start ssh.
origin="$(git -C "$(dirname -- "${BASH_SOURCE[0]}")" remote get-url origin)"
if [[ "${origin}" != *"${SOURCE}"* ]]; then
  echo "origin is ${origin}, and not ${SOURCE}" >&2
  exit 1
fi
folder="$(mktemp -d)"
trap 'rm -rf -- "${folder:?}"' EXIT
git clone --quiet --depth 1 "${origin/${SOURCE}/${SANDBOX}}" "${folder}/sandbox"
cd "${folder}/sandbox"

base="$(git branch --show-current)"
branch="ci/pin-${commit:0:12}-$(date +%s)"
git switch --quiet --create "${branch}"
# Somebody can be in the middle of a test with another commit.
echo "The sandbox used:"
grep -hoE "${SOURCE}/\.github/workflows/re[a-z]+\.yaml@.*" .github/workflows/ai-review*.yaml | sed 's/.*@/  /' | sort -u
sed -i -E "s~(uses: ${SOURCE}/\.github/workflows/re[a-z]+\.yaml)@.*~\1@${commit} # ${label}~" .github/workflows/ai-review*.yaml
if git diff --quiet; then
  echo "The sandbox uses ${commit} (${label}) already."
  exit 0
fi
git commit --quiet --all --message "ci: use ${label} of ai-code-review"
git push --quiet origin "${branch}"
# WIP: the sandbox's settings skip such a title, so this costs no review.
url="$(gh pr create --repo "${SANDBOX}" --base "${base}" --head "${branch}" --title "ci: use ${label} (WIP)" \
  --body "For the sandbox tests of ${SOURCE}.")"
gh pr merge "${url}" --merge --admin --delete-branch
echo "The sandbox uses ${commit} (${label}) now: ${url}"
