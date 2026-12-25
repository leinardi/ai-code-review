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

### The summary

The App writes one comment and edits it after every round. It says whether anything has to change,
what the pull request does, and how that differs from its description, and has a table of the open
findings with links to their conversations. The rest is folded away: findings without a conversation
(not on the diff, or minor ones of a later round), what was fixed or withdrawn, a prompt with all open
findings for a coding agent, and what was checked.

A push that only fixes things changes the summary and posts nothing. A new review appears only for
new findings on the diff, for an approval, and for a request for changes when none is in force. When
a version was not reviewed, because the change is too large, for example, the summary says so.

Nothing of the change is left out silently. A very long line is reviewed in pieces. When a changed file
has content that cannot be read here, such as an archive, the summary names it, and a result without
findings says that it is only about the rest. What else was not there in full, such as a large lock
file or the release notes of a dependency, is listed under what was checked. None of this changes the
result.

The summary is also the reviewer's record, so do not edit it: an edited one is ignored, the next
review is full, and it writes a new text. A record has limited room. If blocking findings no longer
fit into it, the App says so and never approves that pull request again, because one of them could
still be open.

## Setup

1. Register a GitHub App and install it on the repository: [GitHub App setup](docs/internal/github-app.md).
   Store its client ID in the variable `REVIEW_APP_CLIENT_ID` and its key in the secret
   `REVIEW_APP_PRIVATE_KEY`.
2. Run `claude setup-token` and store the token in the secret `CLAUDE_CODE_OAUTH_TOKEN`.
3. Copy [examples/ai-review.yaml](examples/ai-review.yaml) to `.github/workflows/` on the default
   branch, and put the commit of a release in place of `<commit>`.
4. If the defaults do not fit, add a `.ai-code-review.yaml`, see [Settings](#settings).

The example has an optional second job, which marks the conversations about fixed findings as
resolved. GitHub wants `contents: write` for that, so it uses the repository's own token, runs no
model and gets no secret. Leave it out to resolve them by hand.

### Approvals

With `approve: true` in the settings, the App approves a pull request or requests changes, and
reports a check named after the target branch, such as `ai-code-review (main)`. An approval alone
would be unsafe: GitHub can keep it when the target branch changes under the pull request. So the App
approves only while the active rules of the target branch

- dismiss approvals when new commits are pushed,
- require branches to be up to date before merging, and
- require the check `ai-code-review (<branch>)` **from this App**, not from any source.

When one is missing, there is no approval, and the summary names it. To set approvals up:

1. Give the App the permissions **Checks: Read and write** and **Contents: Read and write**, and
   accept them on the installation. Without the first, every run with `approve` fails. Without the
   second, GitHub does not count the App's approval towards the approvals a ruleset requires.
2. Set `approve: true` in the [settings](#settings), and keep `closed` in the caller's triggers.
3. Add the rules above to the ruleset. GitHub offers the App as the source of the check once it has
   reported there.

A pull request can then be merged without a bypass once the App has approved it and its checks are
green, also with a rule that asks for one approval, for the approval of the most recent push, or for
the review of code owners when its author is the only one.

Keep the review from code owners switched on, with a `CODEOWNERS` file that covers the code. Then a
person still has to approve everybody else's pull requests, bots included. Without it, the App's
approval, or in the setup below its check alone, is enough to merge them too.

**The price is what the App's key can do.** Every token this action asks for stays at `contents:
read`. But whoever gets hold of the key can ask for more: push to unprotected branches, or approve
and merge somebody else's pull request. To avoid that, leave the App at `contents: read`, set the
number of required approvals to 0 and switch off the approval of the most recent push. The required
check then decides.

What to expect:

- The check is green only after a finished review without blocking findings, and after the approval
  where one is given. A failed review or a change over the size limit leaves it red until a
  `/review` succeeds. With nothing but excluded files there is nothing to review, so it stays red, and
  only a person who may bypass the rules can merge, unless [the settings](#files-that-are-not-reviewed)
  want no review of them. A bot's update in a lock file alone is reviewed
  by its release notes, so it does not end like that.
- It is yellow while there is no result: during the last steps of a review, and when an earlier result
  does not count any more. That blocks a merge like red does. If no review is running, comment
  `/review`.
- It can be green without an approval, when the App may not give one. It then still says that the
  commit was reviewed, but without the up-to-date rule that commit may lack the newest code of the
  target branch. Never require the check without that rule.

- Pull requests of bots and from forks get the check, but never an approval or a formal request for
  changes.
- GitHub ties a check to a commit. While two open pull requests have the same head and target, it is
  red for both. When one of them is closed or changes, the other one gets its check back, or a new
  review. If the settings [skip or pause](#skipping-and-pausing) it, the check stays red and says so.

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

Together they can have 40,000 characters, and the first ones go first. When a file is cut, left out
or does not exist, the review goes on and shows a warning. Only the default path may be missing
without one.

### Related repositories

When a change depends on code in another repository, list that repository in the
[settings](#settings):

```yaml
related:
  - repo: leinardi/rust-common
    why: The crates this project builds on. Their public API is the shared contract.
  - repos: [leinardi/make-common, leinardi/gh-reusable-workflows]
    why: Makefile snippets and workflows, pinned by version. Look there when a call to one changes.
    clone: on-demand
```

- `repo` is one repository, `repos` a group with the same reason.
- `why` tells the reviewer what is there and when to look.
- `clone` is `eager` (the default: copied before every review) or `on-demand` (fetched only when the
  reviewer asks for it).

The reviewer gets files of the default branch, to read only. When a repository cannot be read, the
review goes on without it, and the log says so.

**When this repository pins a version**, the reviewer can fetch that one too, also of a repository
that was copied before. It works for tags:

| Pin | What is read |
| --- | --- |
| a hash with a version, such as `@<sha> # v1.2.3`, or a hash in a lock file next to a tag | the tag, but only if it is that commit |
| a tag, such as `@v1` | the tag as it is now |
| a range of versions, or a package from a registry | the tag of the version in the lock file |
| a hash without a version, a branch, or a range without a lock file | nothing |

What cannot be read is named in the review as not judged, and no other version is taken for it.

**A pull request that needs an unmerged one elsewhere** says so in its description, on a line of its
own:

```text
Depends-On: rust-common#12
```

The reviewer then gets `rust-common` as it is in that pull request, and a list of the files it changes.
The review warns while the other one is not merged, but that alone does not change the result. Once
it is merged or closed, the default branch is used again.

The change is also checked against the version in use today. If that is a fixed one, such as
`v1.2.3` or a hash, and the change does not work with it, that is a finding: it stays broken until
this pull request moves the pin. A floating tag, such as `v1`, can get what is missing with the next
release, so then the review only warns.

- `owner/repo#12` and the address of the pull request work too, but GitHub then leaves a "mentioned"
  notice on the other pull request. The short form does not.
- It works for repositories in the list, and for the first five pull requests named. The review says
  so when a line has no effect.
- The line counts when a review starts. After adding it to an open pull request, comment `/review`.
- It is ignored on pull requests of bots.

**Private repositories** need a token, because the workflow's own token sees only public ones. Create
a [fine-grained token](https://github.com/settings/personal-access-tokens) for just those
repositories with **Contents: Read-only** and **Pull requests: Read-only**, and pass it as the secret
`related-token`. The reviews of a public repository leave private ones out, unless
`allow-private-related` is `true`. **Their code can then show up in a public review**: the reviewer
is told not to quote it, but a pull request can try to talk it into that.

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
- An answer that contains one of the job's tokens, or anything that looks like a credential, is
  discarded.

A pull request can still try to talk Claude into a wrong review, so do not take "nothing found", or
an approval, as proof. Anyone with write access to a repository can read its secrets; that is how
GitHub works.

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
