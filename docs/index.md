---
title: Home
template: home.html
hide: [navigation, toc]
home:
  text: Code review that keeps track
  tagline: A GitHub Action that reviews pull requests with Claude and follows up on every finding.
  logo: assets/icon.svg
  actions:
    - { text: Get started, link: setup/, primary: true }
    - { text: See a real review, link: https://github.com/leinardi/ai-code-review/pull/36#issuecomment-8063376535 }
    - { text: GitHub, link: https://github.com/leinardi/ai-code-review }
---

<div class="rdt-showcase" markdown>

![The summary of a review, "Changes needed", with a table of two open
findings](assets/summary-light.png){ .only-light }
![The summary of a review, "Changes needed", with a table of two open
findings, dark style](assets/summary-dark.png){ .only-dark }

</div>

## Findings you can act on right away

Each one says what is wrong, why it matters and how to fix it. For a small fix, you apply the change
with one click.

![An inline finding, "The last chunk is always dropped", with its problem, its
effect and a suggested change](assets/finding-light.png){ .only-light width="576" }
![An inline finding, "The last chunk is always dropped", with its problem, its
effect and a suggested change, dark style](assets/finding-dark.png){ .only-dark width="576" }

## It checks that the fix is really a fix

You push, and it tells you what became of each finding. One real pull request, with
[approvals](recipes/approvals.md) switched on:

1. **The first review** finds two problems in the whole change. Changes requested.
2. **The author pushes a fix.** Both findings are checked against the new code and marked as fixed.
   Approved.
3. **Another change arrives.** The old approval is taken back and the new code is reviewed. Approved
   again.

[See the whole conversation](https://github.com/leinardi/ai-code-review/pull/36)

## Claude reads your code and can change nothing

- **It runs in your own GitHub Actions.** There is no server of ours in between.
- **Your code goes only to Anthropic,** under your own plan or key.
- **Claude can read and search files.** It has no shell, no web access and nothing that writes.
- **The job that runs Claude cannot post,** and the jobs that post never see your Claude token.

[See the security model](security.md)

## Runs on the Claude plan you already have

There is no extra subscription. Each summary tells you how long Claude took and how many tokens it
used, and you can [set how much a review may use](usage.md). An
[API key](setup.md#an-api-key-in-place-of-a-plan) works too, as best effort.

<div class="rdt-install" markdown>

```yaml
jobs:
  review:
    permissions:
      contents: read
      pull-requests: read
    uses: leinardi/ai-code-review/.github/workflows/review.yaml@<commit>
    with:
      app-client-id: ${{ vars.REVIEW_APP_CLIENT_ID }}
    secrets:
      app-private-key: ${{ secrets.REVIEW_APP_PRIVATE_KEY }}
      claude-code-oauth-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

</div>

[The setup](setup.md) has the whole workflow and walks you through the GitHub App of your own that it
needs.

## Switch on more when you need it

A review starts as a comment that blocks nothing. It can do more:

<div class="grid cards" markdown>

- :lucide-package-search:{ .lg }

    **Reads the release notes**

    For a dependency update, it looks for where your repository uses what changed. This one is
    always on.

    [Dependency updates](dependencies.md)

- :lucide-git-merge:{ .lg }

    **Can hold back a merge**

    Let it approve, request changes and report a check that your rules require.

    [Approvals](recipes/approvals.md)

- :lucide-library:{ .lg }

    **Knows your other repositories**

    Check a change against a shared library, in the version you pin or in an open pull request there.

    [Related repositories](recipes/related-repositories.md)

</div>
