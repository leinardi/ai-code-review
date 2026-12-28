# Settings

The settings are in one file, `.ai-code-review.yaml` in the root of the default branch. The file and
everything in it are optional. [The example file][example] shows all of it with the defaults. A file
that changes some of them looks like this:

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
| `approve` | `false` | approve or request changes, and report the check; see [Approvals](recipes/approvals.md) |
| `allowed-bots` | `dependabot[bot]` | bots whose pull requests are reviewed; `[]` for none |
| `review.effort` | `medium` | `low`, `medium` or `high` |
| `review.max-changed-lines` | `4000` | a larger change gets a notice instead of a review; `/review` allows five times as much, also one that the App queues itself, but that overrides no label and no pause; a line of more than 1,500 characters counts as one for every 100 |
| `review.timeout-minutes` | `20` | how long Claude may take, at most 40 |
| `review.pause-after` | `0` | after this many rounds a push gets a notice instead of a review, and each `/review` one more round; `0` is never |
| `models.strong` | `opus` | the model that `strong` stands for |
| `models.weak` | `sonnet` | the model that `weak` stands for |
| `models.full` | `strong` | which of the two reviews a whole pull request |
| `models.incremental` | `strong` | which of the two reviews what is new since the last round; `weak` uses less of the plan |
| `exclude` | [a list](#files-that-are-not-reviewed) | changed files that are not reviewed, as glob patterns; added to the defaults |
| `guidance` | `.agents/skills/adversarial-review/SKILL.md` | the files with the repository's [review rules](review-rules.md) |
| `instructions` | none | more instructions for the reviewer, each one as `text`; those that apply to a pull request can have 10,000 characters together, and the first ones win |
| `skip.labels`, `skip.titles` | none | no automatic review with one of these labels, or words in the title; see [below](#skipping-and-pausing) |
| `related` | none | the [related repositories](recipes/related-repositories.md) |
| `allow-private-related` | `false` | let the reviews of a public repository read private related ones |

A list replaces its default, except for `exclude`. Put a pattern that begins with an asterisk or an
exclamation mark in quotes, because YAML gives it another meaning. With the first line of the
[example file][example], an editor that knows JSON schemas completes and checks the file. Put the commit
that your workflow pins in place of `<commit>` there.

An entry of `guidance` or `instructions` with `paths` is only for pull requests that change a file
matching one of them, and that is not excluded.

## Entries with keys of their own

An entry of these lists can say more than one thing:

| List | Key | Default | Meaning |
| --- | --- | --- | --- |
| `exclude` | `path` | required | the file or pattern; an entry can also be just that text |
| `exclude` | `approve` | `false` | a pull request with nothing but such files needs [no review](#files-that-need-no-review) |
| `guidance` | `file` | required | the file with the rules; an entry can also be just that text |
| `guidance` | `paths` | every change | only for a change to files that match one of these patterns |
| `instructions` | `text` | required | the instruction |
| `instructions` | `paths` | every change | as for `guidance` |
| `related` | `repo` or `repos` | one is required | one repository, or several with the same reason |
| `related` | `why` | required | what is there, and when to look |
| `related` | `clone` | `eager` | `eager` or `on-demand`, see [the list](recipes/related-repositories.md#the-list) |

## Files that are not reviewed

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
is no approval.

### Files that need no review

For files that nobody has to look at, such as a design prototype, write the entry with `path` and
`approve: true`. A pull request in which every file matches such an entry is then approved without
Claude, under the same conditions as any other [approval](recipes/approvals.md). Claude still
reviews it, with these files, when

- a pinned action in them is wrong or cannot be compared with its version,
- approvals are on, and the target branch has changed since the last round,
- a finding is open, or it depends on a pull request that is not merged,
- somebody comments `/review`, or
- it changes the settings, or the settings have a mistake.

Such a review has the usual size limit. So a large pull request of this kind is best merged before the
target branch changes, or updated by a new pull request.

## Skipping and pausing

A pull request with a label from `skip.labels`, or a word from `skip.titles` in its title, gets no
automatic review. Upper and lower case are the same, and `WIP` matches "[wip] Add x", but not
"swipe". The review starts by itself when the label is removed or the title changed. For that,
the caller needs `unlabeled` and `edited` in its triggers, and `github.event.changes.title` in its
condition, as [the example workflow][workflow] has them. `/review` works in spite of a label, a title
and a pause.

With approvals on, the check of a skipped or paused commit is red, unless exactly this commit has a
finished review. Files that need no review are approved also during a pause.
Every round counts for the pause, also one after `/review` or without Claude.

## When a change to the settings counts

**The file of a pull request never counts for its own review.** Settings are read from the default
branch, and a change to them counts from the next run on:

- It starts nothing in open pull requests. An approval and a green check stay until the next run
  there. A pull request into the default branch has to be updated before the merge anyway, which
  starts one. One into another branch, such as a release branch, does not: comment `/review` there if
  the new settings matter.
- After a change to `exclude` or to the marks in `.gitattributes`, the next review of an open pull
  request is a full one, because something can count now that was left out before.

## Mistakes in the settings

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

## The workflow's input and secrets

The workflow itself has one input and four secrets. [The setup](setup.md) fills in the first three:

| Name | Kind | What it is |
| --- | --- | --- |
| `app-client-id` | input | the client ID of your GitHub App |
| `app-private-key` | secret | the App's private key |
| `claude-code-oauth-token` | secret | the token of `claude setup-token` |
| `anthropic-api-key` | optional secret | an [API key](setup.md#an-api-key-in-place-of-a-plan) in place of that token, as best effort |
| `related-token` | optional secret | a read-only token for [private related repositories](recipes/related-repositories.md#private-repositories) |

[example]: https://github.com/leinardi/ai-code-review/blob/main/examples/ai-code-review.yaml
[workflow]: https://github.com/leinardi/ai-code-review/blob/main/examples/ai-review.yaml
