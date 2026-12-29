# How reviews work

By default, the result of a review is a comment: it says whether it would approve, but it approves and
blocks nothing. [Approvals](recipes/approvals.md) are opt-in.

## When a review starts

- A pull request is reviewed when it is opened or reopened, on every push, when it is marked ready and
  when it gets another target branch. A draft is reviewed once, when it is opened. Code that has its
  review already gets no second automatic one.
- Pull requests from forks, and pull requests and pushes from bots that are not in
  [`allowed-bots`](settings.md#approvals-and-bots), are skipped until somebody with write access asks
  for a review with [`/review`](commands.md). Dependabot is in that list by default.
- A [label, a word in the title or a pause](settings.md#skipping-and-pausing) can hold the automatic
  reviews back.

## Rounds

The first review covers the whole pull request. Later ones check what became of each open finding and
look only at what is new. A push that changes nothing in the pull request itself, such as a rebase or
an amended commit message, is skipped. With approvals, a rebase gets a short review of what the target
branch gained.

The reviewer reads the replies to its findings, from people with write access. A reply is checked
against the code, so a finding is withdrawn only when it was wrong. One that is right, and that you
want to merge all the same, can be [accepted](commands.md#accepting-findings).

### An example

[This pull request][example] took three rounds, with [approvals](recipes/approvals.md) on:

| Round | What was reviewed | Result |
| --- | --- | --- |
| 1 | the whole pull request, on `/review`, because it was over the size limit | two medium findings, on [a quoted key](https://github.com/leinardi/ai-code-review/pull/36#discussion_r5054466660) and [an uncertain suggestion](https://github.com/leinardi/ai-code-review/pull/36#discussion_r5054466667): changes requested |
| 2 | a fix for both | both fixed, nothing new: approved |
| 3 | another change | the old approval is dismissed, the new code reviewed: approved again |

Its [summary][example-summary] shows the end of it: what was fixed, in which commit, and what in the
code shows that.

### When a round is full again

A later round looks at the whole pull request again when it cannot build on the last one, or when
somebody asks for it:

- the pull request has another target branch than in the last round;
- the settings about excluded files have changed, or a file that was left out is not any more;
- a rebase went over changes in the same place, or GitHub no longer has the old commit;
- [the reviewer's record](#the-reviewers-record) is missing or was edited, or not every finding of the
  last round fitted into it;
- somebody comments `/review full`, or `/review` when nothing is new and no finding is open.

New commits on the same target branch are normally no reason. With approvals, the next round looks at
what they change, or at everything when they are more than `review.max-changed-lines`. Without
approvals, they are not looked at.

### A push during a review

The running review is cancelled, and the new version is reviewed instead. When the push starts no
review, such as one to a draft, the old one can still finish. Its result is then a comment of its own:
it does not count as a round, and it approves nothing.

## Findings

New findings are inline comments on the diff. Each one says what the problem is, why it matters and
how to fix it, with a change to apply with one click where a small one fits, or a sketch of the fix.

![An inline finding, "The last chunk is always dropped", with its problem, its effect and a suggested change](assets/finding-light.png#only-light)
![An inline finding, "The last chunk is always dropped", with its problem, its effect and a suggested change, dark style](assets/finding-dark.png#only-dark)

[Findings and severity](findings.md) explains the severities, what blocks, and how the reviewer
decides what is worth a finding.

## Reactions

The App reacts to the pull request itself:

| Reaction | Meaning |
| --- | --- |
| 👀 | it is at work |
| 👍 | nothing found |
| 😕 | remarks only |
| 👎 | changes needed |

When a run ends without a review of the newest version, because that is skipped or too large, for
example, or the review failed, a reaction to an older one goes. After a push that starts no run,
such as one to a draft or from a fork, it stays until the next review. When somebody cancels the
run, only 👀 goes. When a repeated review fails, the last result of the same version stays.

## The summary

The App writes one comment and edits it after every round. It says whether anything has to change,
what the pull request does, and how that differs from its description, and has a table of the open
findings with links to their conversations. The rest is folded away: findings without a
conversation (not on the diff, or minor ones of a later round), what was fixed or withdrawn, a
prompt with all open findings for a coding agent, and what was checked. When findings are
accepted, a note above the table says so and links the receipt, which lists them.

The last line names the reviewed commit, the round and the model, and what the round has used: the
time Claude took and its tokens, in and out together. Most of these are read from the cache, which
costs much less than new ones.

A push that only fixes things changes the summary and posts nothing. A new review appears only for
new findings on the diff, for an approval, and for a request for changes when none is in force. When
a version was not reviewed, because the change is too large, for example, the summary says so.

After each round, older reviews are hidden as outdated, so that the newest one stands out. An older
one stays visible while it has an unresolved conversation about a finding that is still open.

### What was checked

The summary says briefly what the review examined, what it looked for without finding it, and what it
could not judge, so that "no findings" says more. This does not change the result.

Nothing of the change is left out silently. A very long line is reviewed in pieces. When a changed file
has content that cannot be read here, such as an archive, the summary names it, and a result without
findings says that it is only about the rest. What else was not there in full, such as a large lock
file or the release notes of a dependency, is listed under what was checked. None of this changes the
result.

### The reviewer's record

The summary is also the reviewer's record, so do not edit it: an edited one is ignored, the next
review is full, and it writes a new text. A record has limited room. If blocking findings no longer
fit into it, the App says so and never approves that pull request again, because one of them could
still be open.

## Dependency updates

The reviewer reads the release notes between the two versions and looks for where the repository uses
what changed. A script compares newly pinned GitHub Actions with their tags. See
[Dependency updates](dependencies.md).

## Related repositories

When a change depends on code in another repository, such as a shared library, the reviewer can read
that one too, also in the version that is pinned, or as it is in an open pull request there. See
[Related repositories](recipes/related-repositories.md).

[example]: https://github.com/leinardi/ai-code-review/pull/36
[example-summary]: https://github.com/leinardi/ai-code-review/pull/36#issuecomment-8063376535
