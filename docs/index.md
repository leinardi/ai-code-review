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
    - { text: GitHub, link: https://github.com/leinardi/ai-code-review }
---

<div class="rdt-showcase" markdown>

![The summary of a review, "Changes needed", with a table of two open findings](assets/summary-light.png#only-light)
![The summary of a review, "Changes needed", with a table of two open findings, dark style](assets/summary-dark.png#only-dark)

</div>

<div class="rdt-install" markdown>

<!-- Content tabs indent their fenced blocks, which markdownlint reads as indented code. -->
<!-- markdownlint-disable MD046 -->

=== "Workflow"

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

=== "On a pull request"

    ```text
    /review
    /review full strong high
    ```

<!-- markdownlint-enable MD046 -->

</div>

The workflow above is an excerpt: [the setup](setup.md) has the whole file, the GitHub App and the
token of your Claude subscription that it needs. An [API key](setup.md#an-api-key-in-place-of-a-plan)
works too, as best effort.

## Features

<div class="grid cards" markdown>

- :lucide-refresh-cw:{ .lg }

    **Works in rounds**

    The first review covers the whole pull request. Later ones check what became of each finding and
    look only at what is new.

- :lucide-message-square-code:{ .lg }

    **Findings you can act on**

    Each one says what the problem is, why it matters and how to fix it, with a change to apply with
    one click where it fits.

- :lucide-package-search:{ .lg }

    **Reads the release notes**

    For a dependency update, it looks for where the repository uses what changed, and compares pinned
    actions with their tags.

- :lucide-shield-check:{ .lg }

    **Isolated from the pull request**

    Claude only reads files: no shell, no web access, nothing that writes. The job that runs it cannot
    post.

</div>

By default, a review is a comment that approves and blocks nothing. The rest is opt-in:
[approvals](recipes/approvals.md), [resolving threads](recipes/resolve-threads.md) and
[related repositories](recipes/related-repositories.md).
