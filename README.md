# ai-code-review

A GitHub Action that reviews pull requests with Claude and posts its findings as inline comments.
Built on [`anthropics/claude-code-action`](https://github.com/anthropics/claude-code-action), and
paid for by a Claude subscription.

> [!NOTE]
> This is an early version. Every review covers the whole pull request, and the result is a comment:
> it says whether it would approve, but it never approves or blocks anything.

## What it does

- Reviews a pull request when it is opened, on every push, when it is marked ready and when its base
  branch changes. A draft is reviewed once, when it is opened.
- Posts one review with inline findings, each with a severity, and a small suggested change where one
  fits. It also shows a prompt with all findings, to hand to a coding agent.
- Reacts to the pull request: 👀 while it works, then 👍 (nothing found), 😕 (remarks only) or
  👎 (would request changes).
- Skips pull requests from forks, and from bots other than Dependabot, until somebody with write
  access asks for a review.

Comment `/review` to ask for one, also on a draft, a fork or code that was reviewed before:

```text
/review [full|incremental] [strong|weak] [low|medium|high]
```

`strong` and `weak` choose between the two models below, and the last word sets the effort.
`incremental` still reviews everything in this version. Only people with write access can use the
command.

## Setup

1. Register a GitHub App and install it on the repository: [GitHub App setup](docs/internal/github-app.md).
   Store its client ID in the variable `REVIEW_APP_CLIENT_ID` and its key in the secret
   `REVIEW_APP_PRIVATE_KEY`.
2. Run `claude setup-token` and store the token in the secret `CLAUDE_CODE_OAUTH_TOKEN`.
3. Copy [examples/ai-review.yaml](examples/ai-review.yaml) to `.github/workflows/` on the default
   branch, and put the commit of a release in place of `<commit>`.

### Inputs

All are optional, except `app-client-id`.

| Input | Default | Meaning |
| --- | --- | --- |
| `app-client-id` |  | the App's client ID |
| `allowed-bots` | `dependabot[bot]` | bots whose pull requests are reviewed, separated by commas; `""` for none |
| `model` | `opus` | the model of a normal review, and of `strong` |
| `late-model` | `sonnet` | the model of `weak` |
| `effort` | `medium` | `low`, `medium` or `high` |
| `exclude` | lock files, minified and vendored files | changed files that are not reviewed, one glob pattern per line; the review lists them |
| `max-changed-lines` | `4000` | a larger change gets a notice instead of a review; `/review` allows five times as much |
| `guidance-file` | `.agents/skills/adversarial-review/SKILL.md` | the repository's review rules, read from the default branch |
| `extra-prompt` |  | more instructions for the reviewer |
| `claude-timeout-minutes` | `20` | how long Claude may take, at most 40 |

## Security

What a pull request says is data for this action, never an instruction, and Claude gets no means to
act on it:

- Claude has three tools, which read, find and search files. It has no shell, no web access and
  nothing that writes.
- It sees the pull request as plain files. Nothing is checked out or run, and settings, skills and
  agents in it are not loaded.
- The job that runs Claude cannot post, and the jobs that post cannot reach the Claude token.
- An answer that contains one of the job's tokens, or anything that looks like a credential, is
  discarded.

A pull request can still try to talk Claude into a wrong review, so do not take "nothing found" as
proof. Anyone with write access to a repository can read its secrets; that is how GitHub works.

## More

- [How the jobs work together](docs/internal/wiring.md)
- [GitHub App setup](docs/internal/github-app.md)
- [Requirements and decisions](docs/internal/brainstorm.md)

## Development

```bash
make check               # every pre-commit hook on every file
make test                # the unit tests
make pre-commit-install  # installs the pre-commit and commit-msg hooks
```

See [AGENTS.md](AGENTS.md) for the layout and the rules a change follows, and
[CONTRIBUTING.md](CONTRIBUTING.md) for commits and releases.

## License

[MIT](LICENSE)
