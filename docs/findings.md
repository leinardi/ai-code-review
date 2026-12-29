# Findings and severity

Every finding has a severity and a category. The severity decides whether something has to change
before the merge.

## Severity

|  | Severity | Meaning | Blocks |
| --- | --- | --- | --- |
| 🛑 🔴 | critical, high | a wrong result, a crash or a security problem that will happen in normal use | yes |
| 🟠 | medium | the same on plausible input, a broken promise to callers, or lost test coverage | yes, except in [code that was reviewed before](#code-that-was-reviewed-before) |
| 🟡 | low | a real but local weakness | no |
| ⚪ | nit | a detail that the author may ignore | no |

A review shows at most five nits, and says how many more there are. In later rounds, new low findings
and nits are only in the summary, so that they start no new conversations.

The category says what kind of problem it is: correctness, security, contract, regression, tests,
performance, maintainability or documentation. It does not change the result.

## What the result means

The summary begins with one of these:

| Result | Meaning | What to do |
| --- | --- | --- |
| ✅ Ready to merge | no open findings | merge when you are happy with it |
| ✅ Ready to merge, with remarks | there are open findings, but none that blocks | read them, and fix what you find worth it; you can merge as it is |
| 🔴 or 🟠 Changes needed | something has to change first; red when a critical or high finding is open | fix it and push, or [reply](#how-the-reviewer-works) when a finding is wrong |
| ✅ Ready to merge, with accepted findings, or with an accepted request for changes | the owner has [accepted](commands.md#accepting-findings) what was open | nothing |
| ✅ No findings in what could be reviewed | a changed file has [content that cannot be read here](reviews.md#what-was-checked) | look at that file yourself |

Remarks are low findings and nits, and medium ones in
[code that was reviewed before](#code-that-was-reviewed-before). With [approvals](recipes/approvals.md)
on, a result with remarks is approved and its check is green, like one without.

⚠️ stands for a version without a review of its own. The result of the last review, if there is one,
is below it:

| Notice | Meaning | What to do |
| --- | --- | --- |
| Not reviewed | the review failed, or the change is too large | the text below says which; see [When nothing happens](setup.md#when-nothing-happens) |
| Paused | the pull request had as many rounds as [`review.pause-after`](settings.md#skipping-and-pausing) allows | comment `/review` for one more |
| Nothing to review | every changed file is [left out](settings.md#files-that-are-not-reviewed) | nothing, or look at the files yourself |
| Outdated review | the pull request changed during the review; this is a comment of its own | wait for the next review; on a fork or a draft, comment `/review` |

## What blocks

A finding that blocks makes the result "Changes needed". By default that is only what the comment
says, and GitHub lets anybody merge. It holds back a merge only with [approvals](recipes/approvals.md)
on and the check required by the rules of the target branch.

Scripts work out the result, and the stricter side wins:

- Claude's own approval does not count while a finding that blocks is open, also one of an earlier
  round.
- When Claude asks for changes and no finding of medium or higher explains that, its request blocks.
- A [pinned action with the wrong commit](dependencies.md#pinned-actions) and a
  [mistake in the settings](settings.md#mistakes-in-the-settings) that the pull request brings block,
  whatever Claude says about them.

A review keeps at most 50 findings, and those that block come first. When there are even more that
block, the summary says so, and the result stays "Changes needed" until a full review has fewer.

### Code that was reviewed before

In a later round, a new finding can be about code that has not changed since the last one. Then only
critical and high block, and a medium one is a remark. Without this, a pull request could go on for
ever.

A medium one blocks as usual when old code can have a new problem: in Dependabot's updates, when an
action gets a new pin, and when the round looks at what the target branch has gained. The same goes
for a [full review](reviews.md#when-a-round-is-full-again).

## How the reviewer works

These are its instructions. They make findings more useful, but they are no guarantee: Claude can
miss a problem, or report one that is none.

**It looks beyond the diff.** It reads the callers, the definitions, the tests and the documentation
of what changed. It compares the new code with what the old one promised, such as its checks, its
cleanup and its treatment of errors, and the description of the pull request with what the code does.

**It needs a case that goes wrong.** A finding has to name an input, a state or an order of events
that leads to a wrong result. The reviewer tries to prove itself wrong first, and drops what it cannot
confirm.

**It reports a cause once.** Several places with the same mistake are one finding.

**It leaves things out on purpose:** what a formatter or linter reports, matters of taste, praise, and
weaknesses that were there before, unless the change makes them worse or newly reachable. No finding
at all is a good result for a good change.

What is right or wrong only in your repository, it learns from your [review rules](review-rules.md).
When a finding is wrong, reply to it, then comment [`/review`](commands.md) or push: a reply alone
starts nothing. The next round checks the reply against the code, and withdraws the finding if the
code supports it. Only replies of people with write access count.
