# ai-code-review

A GitHub Action that reviews pull requests with Claude: one summary that stays up to date, and the
findings as inline comments.
Built on [`anthropics/claude-code-action`](https://github.com/anthropics/claude-code-action), and
paid for by a Claude subscription.

> [!NOTE]
> This is an early version. By default the result is a comment: it says whether it would approve, but
> it approves and blocks nothing. [Approvals](#approvals) are opt-in.

## What it does

- Reviews a pull request when it is opened, on every push, when it is marked ready and when its base
  branch changes. A draft is reviewed once, when it is opened.
- Works in rounds. The first review covers the whole pull request. Later ones check what became of
  each open finding and look only at what is new. A push that changes nothing in the pull request
  itself, such as a rebase or an amended commit message, is skipped. With approvals, a rebase gets a
  short review of what the target branch gained.
- Reads the replies to its findings, from people with write access. A reply is checked against the
  code, so a finding is withdrawn only when it was wrong.
- Knows what a dependency update brings: it reads the release notes between the two versions, looks
  for where the repository uses what changed, and reports what breaks. A script compares each newly
  pinned GitHub Action with the tag in its comment, and a wrong commit blocks the pull request.
- Can look into [related repositories](#related-repositories), such as a shared library, also as
  they are in an open pull request there.
- Keeps one [summary](#the-summary) up to date instead of adding a new one for every push.
- Posts new findings on the diff as inline comments. Each finding says what the problem is, why it
  matters and how to fix it, with a change to apply with one click where a small one fits, or a
  sketch of the fix.
- Says briefly what it examined, what it looked for without finding it, and what it could not judge,
  so that "no findings" says more. This does not change the result.
- Reacts to the pull request: 👀 while it works, then 👍 (nothing found), 😕 (remarks only) or
  👎 (changes needed).
- Skips pull requests from forks, and from bots other than Dependabot, until somebody with write
  access asks for a review.

Comment `/review` to ask for one, also on a draft, a fork or code that was reviewed before:

```text
/review [full|incremental] [strong|weak] [low|medium|high]
```

`strong` and `weak` choose the model, and the last word sets the effort. What is left out comes from
the [settings](#settings). Without a scope, the command looks at what is new since the last round and
at the open findings, or at everything when there is neither. `incremental` falls back to a full
review when there is nothing to compare with. Only people with write access can use the command.

### Accepting findings

A finding can be right and the code still stay as it is. In a repository of a personal account,
its owner says so with one line, also on their own pull request:

```text
/review accept <reason>
```

This accepts **everything that is open** in the last review: its findings, remarks included, and
its request for changes. To accept only one finding, fix the others first. The App answers with a
receipt that has the reason and the findings, and the summary says "Ready to merge, with accepted
findings". With [approvals](#approvals) on, the check turns green and the App approves, except on
pull requests of bots and from forks, which get only the check. Claude is not asked.

- **It lasts for this pull request.** Claude is told not to report the problem again, unless later
  code makes it worse or a different one. New findings block as usual.
- **To take it back,** delete the receipt and comment `/review`. Until that run, the approval and
  the green check stay.
- **A wrong pin of an action and a mistake in the settings** cannot be accepted, only fixed.

[The recipe for approvals](docs/recipes/approvals.md#accepting-findings) has the details, and a
line for `AGENTS.md` if agents work in the repository with your login.

### The summary

The App writes one comment and edits it after every round. It says whether anything has to change,
what the pull request does, and how that differs from its description, and has a table of the open
findings with links to their conversations. The rest is folded away: findings without a
conversation (not on the diff, or minor ones of a later round), what was fixed or withdrawn, a
prompt with all open findings for a coding agent, and what was checked. When findings are
accepted, a note above the table says so and links the receipt, which lists them.

A push that only fixes things changes the summary and posts nothing. A new review appears only for
new findings on the diff, for an approval, and for a request for changes when none is in force. When
a version was not reviewed, because the change is too large, for example, the summary says so.

After each round, older reviews are hidden as outdated, so that the newest one stands out. An older
one stays visible while it has an unresolved conversation about a finding that is still open.

Nothing of the change is left out silently. A very long line is reviewed in pieces. When a changed file
has content that cannot be read here, such as an archive, the summary names it, and a result without
findings says that it is only about the rest. What else was not there in full, such as a large lock
file or the release notes of a dependency, is listed under what was checked. None of this changes the
result.

The summary is also the reviewer's record, so do not edit it: an edited one is ignored, the next
review is full, and it writes a new text. A record has limited room. If blocking findings no longer
fit into it, the App says so and never approves that pull request again, because one of them could
still be open.

A review keeps at most 50 findings, and those that block come first. When there are even more that
block, the summary says so, and the merge stays blocked until a full review has fewer.

## Setup

The [setup guide](docs/setup.md) goes from nothing to a first review that only comments. You need a
GitHub App of your own, the token of `claude setup-token`, and the workflow in
[examples/ai-review.yaml](examples/ai-review.yaml). If the defaults do not fit, add a
`.ai-code-review.yaml`, see [Settings](#settings).

Everything else is optional, and each part has its own recipe:

| Recipe | What it takes |
| --- | --- |
| [Approvals](docs/recipes/approvals.md) | more permissions for the App, and rules for the target branch |
| [Resolving threads](docs/recipes/resolve-threads.md) | a second job in the workflow, with `contents: write` |
| [Related repositories](docs/recipes/related-repositories.md) | a list in the settings, and a read-only token for private ones |

### Approvals

With `approve: true` in the settings, the App approves a pull request or requests changes, and
reports a check named after the target branch, such as `ai-code-review (main)`. It approves only while
the rules of the target branch make that safe, and never a pull request of a bot or from a fork. It
requests changes on all of them. The owner can [accept](#accepting-findings) what a review has found.

An approval that counts towards a ruleset needs an App that can write to the repository, so whoever
gets hold of its key can do more than review. [The recipe](docs/recipes/approvals.md) has the rules,
the permissions, the risk and a way around it.

### Review rules

A guidance file tells the reviewer what it cannot work out from the change itself. By default that is
`.agents/skills/adversarial-review/SKILL.md`, read from the default branch, and nothing happens when
it is missing. Worth writing down:

- conventions and design decisions that new code has to follow;
- guarantees that the framework or shared code already gives, so that nobody reports them as missing;
- mistakes that were made here before;
- what looks wrong but is intentional, each with the reason.

```markdown
- Every handler runs inside `with_transaction`, which rolls back on an error. A handler without a
  rollback of its own is correct.
- Times are stored in UTC and converted only in `views/`. Local time anywhere else is a bug.
- Look for new settings that are missing in `config.example.toml`. That has happened three times.
- `legacy_id` is compared as text on purpose: old clients send leading zeros.
```

Leave out what a formatter or linter reports, advice that fits any project, and requests for another
form of report or for commands to run, which the reviewer ignores. Such lines only use up the limit.

Rules that already live elsewhere need no copy. `guidance` in the [settings](#settings) takes several
files:

```yaml
guidance:
  - .agents/skills/adversarial-review/SKILL.md
  - AGENTS.md
```

Together they can have 64,000 bytes, and the first ones go first. When a file is cut, left out
or does not exist, the review goes on and shows a warning. Only the default path may be missing
without one.

### Related repositories

When a change depends on code in another repository, list that one under `related` in the
[settings](#settings), with the reason to look there. The reviewer can then read it, also in the
version that is pinned, or as it is in an open pull request that the description names with
`Depends-On: rust-common#12`. Private repositories need a token of their own.
[The recipe](docs/recipes/related-repositories.md) has the details.

### Settings

The settings are in one file, `.ai-code-review.yaml` in the root of the default branch. The file and
everything in it are optional. [examples/ai-code-review.yaml](examples/ai-code-review.yaml) shows all
of it with the defaults. A file that changes some of them looks like this:

```yaml
approve: true
review:
  effort: high
exclude:
  - web/src/api/types.gen.ts
  - path: art/prototype/**
    approve: true
guidance:
  - AGENTS.md
  - file: docs/ui-guidelines.md
    paths: ["src/ui/**"]
instructions:
  - text: Report only tests that cannot fail.
    paths: ["tests/**"]
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `approve` | `false` | approve or request changes, and report the check; see [Approvals](#approvals) |
| `allowed-bots` | `dependabot[bot]` | bots whose pull requests are reviewed; `[]` for none |
| `review.effort` | `medium` | `low`, `medium` or `high` |
| `review.max-changed-lines` | `4000` | a larger change gets a notice instead of a review; `/review` allows five times as much; a line of more than 1,500 characters counts as one for every 100 |
| `review.timeout-minutes` | `20` | how long Claude may take, at most 40 |
| `review.pause-after` | `0` | after this many rounds a push gets a notice instead of a review, and each `/review` one more round; `0` is never |
| `models.strong` | `opus` | the model that `strong` stands for |
| `models.weak` | `sonnet` | the model that `weak` stands for |
| `models.full` | `strong` | which of the two reviews a whole pull request |
| `models.incremental` | `strong` | which of the two reviews what is new since the last round; `weak` uses less of the plan |
| `exclude` | [see below](#files-that-are-not-reviewed) | changed files that are not reviewed, as glob patterns; added to the defaults |
| `guidance` | `.agents/skills/adversarial-review/SKILL.md` | the files with the repository's [review rules](#review-rules) |
| `instructions` |  | more instructions for the reviewer, each one as `text`; those that apply to a pull request can have 10,000 characters together, and the first ones win |
| `skip.labels`, `skip.titles` |  | no automatic review with one of these labels, or words in the title; see [below](#skipping-and-pausing) |
| `related` |  | the [related repositories](#related-repositories) |
| `allow-private-related` | `false` | let the reviews of a public repository read private related ones |

A list replaces its default, except for `exclude`. Put a pattern that begins with an asterisk or an
exclamation mark in quotes, because YAML gives it another meaning. With the first line of the example,
an editor that knows JSON schemas completes and checks the file.

An entry of `guidance` or `instructions` with `paths` is only for pull requests that change a file
matching one of them, and that is not excluded.

#### Files that are not reviewed

Left out by default are `**/*.generated.*`, `**/*.lock`, `**/*.map`, `**/*.min.css`, `**/*.min.js`,
`**/*.snap`, `**/.terraform.lock.hcl`, `**/__generated__/**`, `**/dist/**`, `**/go.sum`,
`**/npm-shrinkwrap.json`, `**/package-lock.json`, `**/pnpm-lock.yaml`, `**/node_modules/**`,
`**/vendor/**`. Entries of `exclude` are added to them, and a default after an exclamation mark,
such as `"!**/*.snap"`, is taken away. Only a whole default can be.
A pattern without a wildcard is one file, and a folder needs `/**`.

Files that `.gitattributes` marks as `linguist-generated` are left out too. Only the file in the root
of the default branch counts, so a pull request cannot hide its own files. Up to 1,000 of them are
left out of one pull request, and the others are reviewed. The limits and rules for mistakes are those
of the settings.

The summary lists what was left out. A pull request with nothing else gets "Nothing to review", which
is no approval. For files that nobody has to look at, such as a design prototype, write the entry with
`path` and `approve: true`. A pull request in which every file matches such an entry is then approved
without Claude, under the same conditions as any other [approval](#approvals). Claude still reviews
it, with these files, when

- a pinned action in them is wrong or cannot be compared with its version,
- approvals are on, and the target branch has changed since the last round,
- a finding is open, or it depends on a pull request that is not merged,
- somebody comments `/review`, or
- it changes the settings, or the settings have a mistake.

Such a review has the usual size limit. So a large pull request of this kind is best merged before the
target branch changes, or updated by a new pull request.

#### Skipping and pausing

A pull request with a label from `skip.labels`, or a word from `skip.titles` in its title, gets no
automatic review. Upper and lower case are the same, and `WIP` matches "[wip] Add x", but not
"swipe". The review starts by itself when the label is removed or the title changed. For that,
the caller needs `unlabeled` and `edited` in its triggers, and `github.event.changes.title` in its
condition, as [the example](examples/ai-review.yaml) has them. `/review` works in spite of a
label, a title and a pause.

With approvals on, the check of a skipped or paused commit is red, unless exactly this commit has a
finished review. Files that need no review are approved also during a pause.
Every round counts for the pause, also one after `/review` or without Claude.

#### When a change to the settings counts

**The file of a pull request never counts for its own review.** Settings are read from the default
branch, and a change to them counts from the next run on:

- It starts nothing in open pull requests. An approval and a green check stay until the next run
  there. A pull request into the default branch has to be updated before the merge anyway, which
  starts one. One into another branch, such as a release branch, does not: comment `/review` there if
  the new settings matter.
- After a change to `exclude` or to the marks in `.gitattributes`, the next review of an open pull
  request is a full one, because something can count now that was left out before.

#### Mistakes in the settings

A mistake in the file is never ignored quietly. What is wrong is not used, and the summary names
it. Unless the file clearly says `approve: false`, nothing is approved and the check is red until the
file is repaired. The repair has to be merged with a bypass then, because its own settings do not
count for it. So it is better to catch a mistake before the merge:

- The review of a pull request that brings one says so and asks for a change. That blocks the merge
  only with approvals on and the check required, and not in the pull request that adds the reviewer.
- The same check runs in CI, on a checkout of this repository in the version you pin:

  ```yaml
  - uses: actions/checkout@<commit>
    with:
      repository: leinardi/ai-code-review
      ref: <commit>
      path: .ai-code-review
      persist-credentials: false
  - run: python3 -I .ai-code-review/run.py check-settings .ai-code-review.yaml
  ```

When GitHub does not give the file, nothing is approved either, and the job fails. Run it again.

The workflow itself has one input, `app-client-id`, and three secrets: `app-private-key`,
`claude-code-oauth-token` and, for [private related repositories](#related-repositories),
`related-token`.

## Security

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
- The job that runs Claude cannot post, and the jobs that post cannot reach the Claude token.
- Only the owner of a personal repository can accept findings, and GitHub is asked who that is right
  before. The reason reaches Claude as data, like the replies to findings.
- An answer that contains one of the job's tokens, or anything that looks like a credential, is
  discarded.

A pull request can still try to talk Claude into a wrong review, so do not take "nothing found", or
an approval, as proof. Anyone with write access to a repository can read its secrets; that is how
GitHub works.

## More

- [Setup](docs/setup.md)
- [How the jobs work together](docs/internal/wiring.md)
- [The maintainer's own GitHub Apps](docs/internal/github-app.md)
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
