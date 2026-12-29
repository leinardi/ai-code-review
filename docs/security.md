# Security model

The isolation described here limits what a malicious pull request can do. It does not make Claude's
judgment immune to one, see [What remains](#what-remains).

What a pull request says is data for this action, never an instruction, and Claude gets no means to
act on it:

- Claude has three tools, which read, find and search files. It has no shell, no web access and
  nothing that writes. With related repositories, there is a fourth one, which fetches a copy of one.
  It takes a name from the list on the default branch and, if wanted, a tag of that repository. It
  never fetches a commit by its hash, because GitHub would also serve one from a fork.
- It sees the pull request as plain files. Nothing is checked out or run, and settings, skills and
  agents in it are not loaded.
- Release notes are fetched before Claude starts, by a script that asks only GitHub's API. They are
  data like the rest, and a bot's pull request never gets an approval.
- Only the owner of a personal repository can accept findings, and GitHub is asked who that is right
  before. The reason reaches Claude as data, like the replies to findings.
- An answer that contains one of the job's tokens, or anything that looks like a credential, is
  discarded.

## Where your code goes

The review runs in your own GitHub Actions, on a runner of GitHub. This project has no server, and
nothing is sent to its author.

Claude Code runs on that runner, and what Claude reads goes to Anthropic, under your own plan or API
key. Claude opens what it needs. It can open:

- the whole repository, as it is on the default branch and with the pull request applied;
- the title, the description, the author and the commit messages of the pull request;
- the earlier findings, and the replies of people with write access;
- your review rules, the release notes of updated dependencies, and the
  [related repositories](recipes/related-repositories.md) that you list.

**`exclude` does not hide a file from Claude.** It only says what is not reviewed. A file that Anthropic
must not see does not belong in a repository that uses this action.

The result is posted on the pull request, so in a public repository everybody can read it. The
transcript of the session is deleted at the end of the job, and the log has only numbers from it.

How long Anthropic keeps this, and what it may use it for, is in its
[data usage policies](https://code.claude.com/docs/en/data-usage).

## Who holds what

The work is split into jobs, so that no job holds both the App's key and the Claude token. The job that
runs Claude cannot post, and the jobs that post cannot reach the Claude token:

| Job | Holds | Does |
| --- | --- | --- |
| `gate` | the App's key | reads the settings, and decides whether an event starts a review |
| `review` | the Claude token or API key, a read-only `GITHUB_TOKEN` and, if set, the read-only `related-token` | runs Claude |
| `publish` | the App's key | posts the result |
| `cancelled` | the App's key | takes 👀 off the pull request when somebody cancels the run |
| `reconcile` | the App's key | with approvals, looks at the check of a pull request again |
| `resolve`, [optional](recipes/resolve-threads.md) | a `GITHUB_TOKEN` with `contents: write` | resolves the App's own review threads |

## What remains

A pull request can still try to talk Claude into a wrong review, so do not take "nothing found", or
an approval, as proof. Claude also only reads: it runs no code and no tests, so CI is still needed.

Anyone with write access to a repository can read its secrets; that is how GitHub works.

The App's key can do whatever the App is allowed to, on every repository where it is installed. With
[approvals](recipes/approvals.md#what-it-adds), that can include writing to the repository.

Report a vulnerability privately, as
[SECURITY.md](https://github.com/leinardi/ai-code-review/blob/main/SECURITY.md) describes.
