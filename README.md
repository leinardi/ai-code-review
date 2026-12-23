# ai-code-review

A GitHub Action that reviews pull requests with Claude: a full first review, incremental follow-ups,
inline findings and approvals. Built on
[`anthropics/claude-code-action`](https://github.com/anthropics/claude-code-action).

> [!NOTE]
> This is still being designed: there is no action to use yet.

- [Requirements and decisions](docs/internal/brainstorm.md)
- [GitHub App setup](docs/internal/github-app.md)

## Development

```bash
make check               # every pre-commit hook on every file
make pre-commit-install  # installs the pre-commit and commit-msg hooks
```

See [AGENTS.md](AGENTS.md) for the layout and the rules a change follows, and
[CONTRIBUTING.md](CONTRIBUTING.md) for commits and releases.

## License

[MIT](LICENSE)
