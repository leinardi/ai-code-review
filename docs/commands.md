# Commands

The reviewer takes its commands from comments on the pull request. Only people with write access can
use them, and a comment has nothing in it but the command.

## Asking for a review

Comment `/review` to ask for a review, also on a draft, a fork or code that was reviewed before:

```text
/review [full|incremental] [strong|weak] [low|medium|high]
```

| Option | Meaning |
| --- | --- |
| `full` | reviews the whole pull request |
| `incremental` | reviews what is new since the last round, and the open findings; a full review when there is nothing to compare with |
| `strong`, `weak` | the model, as named under `models` in the [settings](settings.md) |
| `low`, `medium`, `high` | the effort |

What is left out comes from the [settings](settings.md). Without a scope, the command looks at what
is new since the last round and at the open findings, or at everything when there is neither.

`/review` works in spite of a [label, a title or a pause](settings.md#skipping-and-pausing), and
allows a change five times as large as `review.max-changed-lines`. On a pull request from a fork, it
is needed for each new commit.

## Accepting findings

A finding can be right and the code still stay as it is. In a repository of a personal account,
its owner says so with one line, also on their own pull request:

```text
/review accept <reason>
```

This accepts **everything that is open** in the last review: its findings, remarks included, and its
request for changes. To accept only one finding, fix the others first. The App answers with a
receipt that has the reason and the findings, and the summary says "Ready to merge, with accepted
findings", or "with an accepted request for changes" when that was all there was. With
[approvals](recipes/approvals.md) on, the check turns green and the App approves, except on pull
requests of bots and from forks, which get only the check. Claude is not asked.

- **It lasts for this pull request.** Claude is told not to report the problem again, unless later
  code makes it worse or a different one. New findings block as usual.
- **To take it back,** delete the receipt and comment `/review`. Until that run, the approval and
  the green check stay.
- **A wrong pin of an action and a mistake in the settings** cannot be accepted, only fixed.

[The recipe for approvals](recipes/approvals.md#accepting-findings) has the details, and a
line for `AGENTS.md` if agents work in the repository with your login.
