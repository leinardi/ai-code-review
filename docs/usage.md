# Controlling usage

Reviews use up the limits of your Claude plan or, with an
[API key](setup.md#an-api-key-in-place-of-a-plan), cost money. This page shows what that depends on
and how to use less.

## What a review uses

The last line of the summary says how long Claude took and how many tokens the round used, in and
out together. Most of these are read from the cache, which costs much less than new ones.

With a Claude plan, a review uses up a part of the plan's limits. With an API key, you pay for its
tokens at [Anthropic's prices](https://claude.com/pricing).

These are reviews of this project, with the default model and effort:

| Changed lines | Claude's time | Tokens |
| --- | --- | --- |
| [9](https://github.com/leinardi/ai-code-review/pull/64) | 11 s | 69k |
| [4](https://github.com/leinardi/ai-code-review/pull/68) | 13 s | 85k |
| [31](https://github.com/leinardi/ai-code-review/pull/67) | 37 s | 437k |
| [263](https://github.com/leinardi/ai-code-review/pull/66) | 39 s | 197k |

The size of the change is not everything: what Claude has to look up around it counts too.

Each run also uses GitHub Actions minutes. They are free in public repositories; in private ones they
count towards [your GitHub plan](https://docs.github.com/en/billing/concepts/product-billing/github-actions).

| What | How to change it |
| --- | --- |
| the model | `models.full` and `models.incremental`: `strong` or `weak` |
| how much Claude thinks | `review.effort`: `low`, `medium` or `high` |
| the size of a change | `exclude` for files that nobody has to review; a change over `review.max-changed-lines` gets a notice instead of a review, until somebody comments `/review` |
| the number of rounds | `review.pause-after`, and `skip` for labels and titles |

The [settings](settings.md) have the details of each one. Long [review rules](review-rules.md) and
[related repositories](recipes/related-repositories.md) add to every review too.

Claude is not asked, and nothing is used, for

- a push that changes nothing in the pull request itself, such as a rebase, as long as approvals are
  off;
- a pull request with nothing but excluded files, unless a finding is still open or it is
  [an update by Dependabot](dependencies.md#lock-files); files with `approve: true` have
  [more exceptions](settings.md#files-that-need-no-review);
- one that is skipped, paused or too large;
- `/review accept`.

## Three starting points

These are suggestions, not measured profiles. Start with the defaults, look at the last line of some
summaries, and change one thing at a time.

**The defaults.** Every round uses the strong model, because a fix can break as much as the first
version:

```yaml
review:
  effort: medium
models:
  full: strong
  incremental: strong
```

**Less.** The weak model looks at what is new, and after five rounds a review has to be asked for:

```yaml
review:
  effort: low
  pause-after: 5
models:
  incremental: weak
```

With approvals on, the check of a paused commit is red until somebody comments `/review`, see
[Skipping and pausing](settings.md#skipping-and-pausing).

**More.** For a repository where a mistake is expensive:

```yaml
review:
  effort: high
```

## For one review

[`/review`](commands.md) takes the same choices for one round, whatever the settings say:

```text
/review incremental weak low
/review full strong high
```

To review only on request, set `skip.labels` and create the pull request with that label: `/review`
works in spite of it. The label comes too late when it is added after the first review has started.

## When the limit is reached

When the plan has no usage left, or the account of the API key no credit, the review fails. The summary
then says "Not reviewed" and links to the log. A failed review is never an approval. Comment
`/review` once there is usage again. [When nothing happens](setup.md#when-nothing-happens) has the
other causes.
