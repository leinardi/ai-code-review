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

![The summary of a review, "Changes needed", with a table of two open findings](assets/summary-light.png#only-light)
![The summary of a review, "Changes needed", with a table of two open findings, dark style](assets/summary-dark.png#only-dark)

</div>

## Features

<div class="grid cards" markdown>

- :lucide-refresh-cw:{ .lg }

    **Works in rounds**

    The first review covers the whole pull request. Later ones check what became of each finding and
    look only at what is new.

    [How reviews work](reviews.md)

- :lucide-message-square-code:{ .lg }

    **Findings you can act on**

    Each one says what the problem is, why it matters and how to fix it, with a change to apply with
    one click where it fits.

    [Findings and severity](findings.md)

- :lucide-package-search:{ .lg }

    **Reads the release notes**

    For a dependency update, it looks for where the repository uses what changed, and compares pinned
    actions with their tags.

    [Dependency updates](dependencies.md)

- :lucide-shield-check:{ .lg }

    **Isolated from the pull request**

    Claude only reads files: no shell, no web access, nothing that writes. The job that runs it cannot
    post.

    [Security model](security.md)

- :lucide-library:{ .lg }

    **Knows your other repositories**

    Opt-in: a change can be checked against a shared library, in the version you pin or as it is in
    an open pull request there.

    [Related repositories](recipes/related-repositories.md)

- :lucide-git-merge:{ .lg }

    **Can hold back a merge**

    Opt-in: it can approve, request changes and report a check that your rules require, so that
    findings are dealt with before the merge.

    [Approvals](recipes/approvals.md)

</div>

By default, a review is a comment that approves and blocks nothing. Another opt-in part
[resolves the threads](recipes/resolve-threads.md) of findings that are fixed.

## See it on a pull request

- [Three rounds](reviews.md#an-example): two findings, changes requested, both fixed, approved.
- [An update of two GitHub Actions][actions]: pins compared with their tags, release notes read.

## Install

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

The workflow above is an excerpt: [the setup](setup.md) has the whole file, the GitHub App and the
token of your Claude subscription that it needs. An [API key](setup.md#an-api-key-in-place-of-a-plan)
works too, as best effort.

[actions]: https://github.com/leinardi/ai-code-review/pull/52
