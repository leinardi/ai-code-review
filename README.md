<h1 align="center">
  <img alt="ai-code-review logo" src="assets/icon.svg" width="96">
  <br>ai-code-review
</h1>

<p align="center">
  <strong>A GitHub Action that reviews pull requests with Claude and follows up on every finding.</strong>
</p>

<p align="center">
  <a href="https://github.com/leinardi/ai-code-review/actions/workflows/ci.yaml"><img alt="CI"
    src="https://img.shields.io/github/actions/workflow/status/leinardi/ai-code-review/ci.yaml?branch=main&style=flat-square"></a>
  <a href="https://github.com/leinardi/ai-code-review/releases/latest"><img alt="Release"
    src="https://img.shields.io/github/v/release/leinardi/ai-code-review?style=flat-square"></a>
  <a href="LICENSE"><img alt="License"
    src="https://img.shields.io/github/license/leinardi/ai-code-review?style=flat-square"></a>
</p>

<p align="center">
  <a href="https://leinardi.github.io/ai-code-review/">Documentation</a> ·
  <a href="#-installation">Install</a> ·
  <a href="CONTRIBUTING.md">Contributing</a>
</p>

ai-code-review reviews pull requests with Claude, in public and private repositories. It is built on
[`anthropics/claude-code-action`](https://github.com/anthropics/claude-code-action) and paid for by
a Claude subscription or, as best effort, by an API key.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/summary-dark.png">
    <img alt="The summary of a review, with a table of two open findings"
      src="docs/assets/summary-light.png" width="600">
  </picture>
</p>

> [!NOTE]
> By default the result is a comment: it says whether it would approve, but it approves and blocks
> nothing. [Approvals][approvals] are opt-in.

## ✨ Features

- **Works in rounds:** later reviews check what became of each finding and [look only at what is
  new][reviews].
- **Findings you can act on:** each one says what is wrong, why it matters and how to fix it, with a
  change to apply with one click where a small one fits. Its [severity][findings]
  says how much it matters.
- **Reads the release notes:** for a [dependency update][dependencies], it looks for where the
  repository uses what changed, and compares pinned actions with their tags.
- **Isolated from the pull request:** Claude only reads files, and the job that runs it cannot post.
  The [security model][security] has the details and the limits.
- **Knows your other repositories:** a change can be checked against a [shared library][related], in
  the version you pin or as it is in an open pull request there. Opt-in.
- **Can hold back a merge:** it can [approve, request changes][approvals] and report a check that your
  rules require. Opt-in.

See [a pull request that took three rounds][example].

## 📦 Installation

You need a GitHub App of your own, the token of `claude setup-token` (or an [API key][api-key]), and
a workflow with this job:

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

This is an excerpt. The [setup guide][setup] goes from nothing to a first review, with the whole
workflow, which is also in [examples/ai-review.yaml](examples/ai-review.yaml).

## 🚀 Usage

Pull requests are reviewed when they are opened and on every push, except drafts after the first time,
forks and most bots. To ask for a review of any of them, somebody with write access comments:

```text
/review [full|incremental] [strong|weak] [low|medium|high]
```

The defaults work without a settings file. To change them, add `.ai-code-review.yaml` to the default
branch:

```yaml
review:
  effort: high
guidance:
  - AGENTS.md
```

The [documentation][docs] also covers the [commands][commands], every [setting][settings], the
[review rules][rules], [controlling usage][usage] and, as an opt-in, [resolving threads][threads].

## 🤝 Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md) first.

## 🔒 Security

Report a vulnerability privately, as [SECURITY.md](SECURITY.md) describes.

## 📝 License

Licensed under the [MIT License](LICENSE).

[docs]: https://leinardi.github.io/ai-code-review/
[setup]: docs/setup.md
[api-key]: docs/setup.md#an-api-key-in-place-of-a-plan
[reviews]: docs/reviews.md
[example]: https://github.com/leinardi/ai-code-review/pull/36#issuecomment-8063376535
[findings]: docs/findings.md
[dependencies]: docs/dependencies.md
[usage]: docs/usage.md
[commands]: docs/commands.md
[settings]: docs/settings.md
[rules]: docs/review-rules.md
[security]: docs/security.md
[approvals]: docs/recipes/approvals.md
[threads]: docs/recipes/resolve-threads.md
[related]: docs/recipes/related-repositories.md
