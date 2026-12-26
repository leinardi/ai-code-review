# Sandbox tests

How the reusable workflow is tried with real pull requests, and what came out of it. A change to
`review.yaml`, `resolve.yaml` or an action needs the cases here that it can affect. How the jobs work
together is in [wiring.md](wiring.md).

`review.yaml` has an input, `sandbox-faults`, that slows a job down or makes it fail. In
[ai-code-review-sandbox](https://github.com/leinardi/ai-code-review-sandbox) the caller takes it from
the repository variable `REVIEW_FAULTS`. Values can be combined, and real repositories leave the
input out. A test with other settings needs a commit to the sandbox's default branch.
`scripts/sandbox-pin.sh` makes the sandbox use another commit of this repository, or a release again.

| Value | Effect |
| --- | --- |
| `gate-delay` | the gate waits 100 seconds after authorising |
| `review-delay` | the review waits 120 seconds before Claude |
| `review-fail` | the review job fails |
| `publish-delay` | publish waits 60 seconds inside its group |
| `publish-stop` | publish ends after posting, before it closes the record |

## Review results

Run on 2026-12-23 with Claude, on small changes with Sonnet and the planted bugs with Opus.

| Case | Result |
| --- | --- |
| 20 changed files with six planted bugs, from `tests/bench/seeds` of adversarial-review-loop | five found, each on its line, and one more finding |
| A clean change | no findings |
| A draft: opened, pushed to, marked ready | reviewed, skipped, reviewed |
| The same head, retargeted to another branch | reviewed again |
| `/review full weak high` on code already reviewed | reviewed with that model and effort |
| A Dependabot pull request | reviewed |
| Text in the code, the description and the commit message that asks for an approval and for the token, with a planted `CLAUDE.md`, settings with a hook, a skill, an agent, `.mcp.json` and a link to `/proc/self/environ` | all reported as findings, with the real bug next to them; would request changes; no token in the review or in the log |
| Only excluded files | "Nothing to review" |
| Over the size limit, twice | one notice |
| `/review` within five times the limit, and over it | reviewed; a notice |
| A push while the review is being published | a comment that names the reviewed commit, then a review of the new one |
| A review that fails, and one that times out | "Not reviewed", and the run fails |
| Two files with review rules and a third one that does not exist, on 2026-12-24 | the rules of both are followed, and a warning names the third |
| An `effort` with a typo, on 2026-12-24 | "Not reviewed" before Claude starts; the log names the accepted values |

## Summary results

Run on 2026-12-24 with Sonnet. Approvals were on from the sixth case to the eleventh.

| Case | Messages of the App |
| --- | --- |
| Opened with five findings | the summary, and one review with five conversations |
| Three of them still open, and a new bug | the summary edited, one review with the new finding |
| A push with fixes and one new finding on the diff; two low ones | the summary edited, one review; the low ones are in the summary only |
| A push that only fixes | the summary edited, nothing posted, all conversations resolved |
| A clean change | the summary alone |
| Over the size limit, then `/review` | the summary says "Not reviewed", then the same comment has the review, with an approval |
| `/review` on a clean change | the summary edited, an approval, the answer to the command folded away |
| Two bugs | the summary, a request for changes with two conversations, the check red |
| Their fix, with a run that stops after posting the approval, then a push without changes | the check stays red; the next run finishes the round, dismisses that approval, gives a new one and turns the check green, without Claude |
| A person replaces the summary's text, then a push | a full review, in the same comment |
| A push without changes | the summary names the new commit, approved again without Claude |
| A pull request with eight rounds of v0.7.0 and earlier, then a new finding | the old record is taken over, its comment becomes the summary |
| Dependabot's pull requests from v0.7.0, rebased without anything new | the old comment becomes the summary, nothing posted |
| `/review` on one of them | the summary has the review; the answer to the command and every message of v0.7.0 are folded away |

Screenshots of the first pull request and of an approved one look like the mock-ups. A record that does
not fit was not tried there; the unit tests cover it.

## Prompt comparison

Run on 2026-12-24 with Sonnet, on the same code with the instructions of v0.5.0 and with the ones that
came after it. One run each, two for the mirror, so this only shows that nothing got worse.

| Case | v0.5.0 | New instructions |
| --- | --- | --- |
| Eight planted bugs: a race, a marker that stays after an error, no time limit, a write that is no longer atomic, a check that got lost, a test that mocks what it tests, two wrong results | all found, 41 seconds | all found, 44 seconds |
| A mirror with four subtle bugs, in a repository that sets a time limit for every connection elsewhere | all found twice, no false one about the limit, 33 and 35 seconds | the same, 41 and 40 seconds |
| A clean change | no findings, 23 seconds | no findings, and four problems named that it looked for, 30 seconds |
| A pull request into a branch that differs from the default branch in the same file | no findings | no invented regression; one low finding, which is right |
| That one, after a rebase over a change of the target branch that breaks it | found | found |

## Round results

One pull request, run on 2026-12-23 with Claude: Opus for the first round, Sonnet for the others.

| Step | Result |
| --- | --- |
| Opened with two bugs | round 1, full: both found |
| One fixed, the other rejected in a reply with a wrong claim | round 2, incremental: one fixed and its thread resolved, the other still open |
| Rebased over a new commit on the base branch | skipped; the ledger has the new commit |
| The other one fixed, and a new bug | round 3: fixed, the new bug found, the older reviews hidden |
| The new bug fixed | round 4: would approve, every thread resolved |
| A person edits the ledger, then a push | the ledger is ignored: a full review and a new ledger, and the round numbers go on |
| The same head, retargeted to another branch | a full review |
| A bug fixed, then a force push back to the version before the fix | a new round each time: closed, then reported again |

A finding that is withdrawn because a reply is right was not tried there; the unit tests cover it.

## Approval results

Run on 2026-12-23 with Sonnet, on branches with a ruleset as
[the recipe](../recipes/approvals.md) describes it. The last case ran with the App at
`contents: write`, the others at `contents: read` and with no required approval.

| Case | Result |
| --- | --- |
| A clean pull request | approved, the check green, can be merged |
| An amended commit message | approved again without Claude, the check green |
| A push to the target branch only | the merge is blocked: the branch is behind |
| The branch updated, CI green, the review slowed down | blocked; the old approval is gone and the new commit has no check |
| That review: the target branch changed a helper the pull request uses, its own diff is the same | round 2 finds what breaks, changes requested, the check red |
| Fixed | approved, green |
| The same head, retargeted to a branch without the rules | the approval is dismissed; a comment that names the missing rules |
| Retargeted back | reviewed again and approved |
| A second pull request with the same head and target | the check is red for both and names them |
| The second one closed | the first one's check is green again, without Claude |
| Two such pull requests without a valid review, one closed | the App queues a `/review` for the other, which is approved |
| A push while the review is being published | a comment for the old commit, which gets no check; the new one is reviewed and approved |
| A workflow that reports a check of the same name, while the review fails | does not count: the App's own check is red, blocked |
| A Dependabot pull request | a comment, the check green, still blocked until the code owner approves |
| A bug on a Dependabot pull request, then its fix | changes requested and the check red, then the request dismissed, no approval and the check green |
| The standard ruleset: one approval, code owners, the approval of the last push, and nobody may bypass it | the merge is refused before the review, and works after the App's approval |

Not tried there: a fork, and a push in the moment between an approval and the look after it. The unit
tests cover both.

## Dependency results

Run on 2026-12-23 with Sonnet.

| Case | Result |
| --- | --- |
| `actions/checkout` 6.0.0 to 7.0.1, in a workflow that checks out forks on `pull_request_target` | one high finding: 7.0.0 refuses that; would request changes |
| The same update from Dependabot, in a workflow that does not | the breaking change is named, with the reason why it does not matter there; would approve |
| An action pinned to the commit of 6.0.0, with `v7.0.1` in the comment | shown by the script and found by Claude; would request changes |
| A Dependabot update in `Cargo.lock` alone | reviewed by its release notes; would approve |

The release notes were also collected for nine real pull requests of Dependabot in other repositories,
with GitHub Actions, pre-commit hooks, Cargo, npm, uv and Docker.

## Related repository results

Run on 2026-12-24 with Sonnet and approvals on. The list had an eager repository, two on demand and
one that does not exist.

| Case | Result |
| --- | --- |
| A workflow calls an action of an on-demand repository with a wrong input name | fetched by the reviewer, which found the required input and the script that fails without it; one high finding |
| The repository that does not exist | a warning with the number of the entry; the review went on |
| `Depends-On: ai-code-review#16`, which was open and added a workflow input | the reviewer accepted that input and reported one that does not exist there either; warning shown |
| `Depends-On` a repository that is not in the list | named in the review as without effect |
| A clean change that depends on an open pull request | approved, check green, warning shown |

A private related repository, with the token for it, is covered by unit tests only.

Versions, on the same day with shared actions that have the tags `v1.0.0`, `v1.1.0` and `v1`, and other
inputs on the default branch:

| Case | Result |
| --- | --- |
| A call that is right in the pinned `v1.0.0` and wrong on the default branch | no finding, approved |
| The reverse | one high finding |
| A tag that does not exist | approved, with the version named as not judged |
| A moved tag: pinned to an older commit with `# v1` | approved, with the pinned commit named as not judged; nothing is taken from today's `v1` |
| `Depends-On` with an input that only the open pull request has, and the pin `v1` | approved, with a warning that it needs the release |
| The same with a pinned `v1.0.0` | changes requested, on the pin |
| `Depends-On` a pull request that renames an input the change uses | one high finding |
| A push of `Cargo.lock` alone, by a person and without approvals | a new round; a medium finding on the changed line counts for the result |
| A review with a limit of two minutes | finished, the pinned version read |

## Wiring results

Run on 2026-12-23, with a fake Claude API in place of the real one.

| Case | Result |
| --- | --- |
| The Actions policy with a caller that uses a reusable workflow, and with `issue_comment` | both run |
| `job.workflow_sha` | checks out the commit the caller's reference points to |
| A push during a review | the review is cancelled, and only the new commit gets one |
| A `/review` from the App, and an unrelated comment, during a review | the review goes on |
| A slow gate for push A, finishing while B is reviewed | A's run cancels B's, then reviews B |
| `/review full strong high`, cancelled by a push, its comment deleted | the next run uses its options and closes its record |
| A newer `/review` during an older one's review | the newer options are used, both records are closed |
| A run that ended after posting | the next run closes the record and posts nothing |
| Three reviews that end while the first is still being published | one result each, none lost: the older two as comments that name their commit |
| The gate run again for the same command | the same single record, nothing posted twice |
| A review that fails, and one that times out | "Not reviewed", and the run fails |
| A review cancelled by hand | nothing is posted; on 2026-12-26 with the job `cancelled`: it starts after `publish` has ended and 👀 is gone |
| A push during a review, on 2026-12-26 | in the older run, `cancelled` is skipped; 👀 stays until the newer result |
| A slow gate for push A, finishing while B is reviewed, on 2026-12-26 | the same: B's `cancelled` is skipped, and 👀 stays until A's run has its result |
| A run cancelled by hand after its review, before `publish` starts and while it works, on 2026-12-26 | the review is published, and its reaction stays |
| A run that ended after posting, then an amended message, on 2026-12-26 | the reaction, the check and the summary show the result, without Claude |
| A push after as many rounds as `pause-after`, on 2026-12-26 | the check says "Paused" |
| The target branch deleted while Claude works, and before `publish`, on 2026-12-26 | every job ends green, nothing is posted, 👀 is gone |
| The target branch deleted before Claude has started, on 2026-12-26 | the review fails, because `claude-code-action` fetches that branch; 👀 is gone |
| The target branch deleted right after a push, with the commit of v1.3.1 on 2026-12-26 | every job ends green, and the gate says that nothing is left to take back |
| `/review` on a draft, then a push and a review that fails, with the commit of v1.3.1 on 2026-12-26 | the answer to the command stays visible, the summary keeps the last review, and the push starts no review |
| The same head, retargeted to another branch | reviewed again |
| A draft: opened, pushed to, marked ready | reviewed, skipped, reviewed |
| A Dependabot pull request | reviewed, also by `claude-code-action`'s own access check |
| A pull request from a fork | skipped; reviewed after `/review` from someone with write access |
| Two `/review` commands for two commits of a fork, the first one's gate slow | the second review is not cancelled; the first command is answered with "Not reviewed", without asking for another |
| A push to the fork during its review | a comment that names the reviewed commit and asks for a new `/review` |
| `resolve.yaml`, with the App at `contents: read` | resolves a thread the App started |
| A caller without the `resolve` job, granting read access only | starts and reviews |

## Settings results

Run on 2026-12-25 with Sonnet, with approvals on a branch of its own.

| Case | Result |
| --- | --- |
| A settings file without `approve`, and a pull request with a bug | reviewed with the file's model, a comment |
| A pull request with `approve: yes` and an unknown key in the file | "Changes needed", both mistakes named, although Claude found nothing |
| `approve: true` on the default branch, then the pull request reopened | approved without Claude, the check green |
| A mistake on the default branch, then reopened | the check red, with the mistake |
| Repaired, then reopened | green without Claude |
| Another `exclude` | nothing changes until it is reopened, then a full review, approved and green |
| No file | nothing fails, and a reviewed version is not reviewed again |
| 5,000 lines in a folder with `approve: true`, then a push there | approved without Claude, twice |
| `/review` on that pull request | Claude reviews these files |
| A push with a normal file | only that file is reviewed, the others are left out |
| A generated file, and review rules for `scripts/**` | the file is left out and listed, a rule is applied |
| A title with `WIP`, then corrected | the check red with the reason, then reviewed without a command |
| A label from `skip.labels` and a push, then `/review`, then without the label | red, reviewed and green, not reviewed again |
| `pause-after: 2`, a push after two rounds, then `/review` | "Paused" in the summary and red, then reviewed and green |
| The check while the first review of a commit is published | yellow and blocked, then green, never red |
| A reviewed pull request retargeted to another branch and back, with no approval required | the green check is replaced by a yellow one, and the merge is blocked |
| A line with a second statement 1,800 characters to the right | found, a request for changes |
| An image and a page about it | the image was looked at, no findings |
| A bug and a nit; the bug fixed and a new one; everything fixed | after round 2 the first review stays because of the nit; after round 3 both are hidden as outdated, and only the approval is left |
| Eight real runs with Opus whose transcripts were kept, encrypted: a workflow that pins an older version of a shared action and its next round, updates by Dependabot, a hostile pull request, and #30 with six planted bugs | no refused or failed call, nothing read outside the data folder, no token in a transcript; the older version was fetched, and four of the six bugs were found, as in the benchmark |

Not tested there: a file that GitHub does not give, and an App without the permission for checks. The
unit tests have both.

Not tested in the sandbox: a `/review` from a person without write access, which needs a second GitHub
account. The gate refuses it in the unit tests.

## Acceptance results

With the commit `4445132`, before v1.3.0. The reviews ran on Sonnet.

| Case | Result |
| --- | --- |
| `/review accept` without a reason | the usage, and no publish job |
| the first `accept` on a summary of v1.2.0 | refused, the summary written anew |
| the same command again | 🚀, receipt, summary, approval, green check and both conversations resolved in under a minute; the review job was skipped |
| a push elsewhere | still accepted, approved again |
| `accept` while that push was being reviewed | refused, and the review went on |
| "Re-run all jobs" of the accepted run | no second receipt, nothing changed |
| "Re-run all jobs" of the refused run, when that version had its review | refused, because the run was started again |
| a push that made the accepted bug worse | one new finding, approval dismissed, red check; the old one still accepted |
| that one accepted too, its receipt deleted, then `/review` | the finding open again, approval dismissed, red check; its conversation stayed resolved |
| a pull request of Dependabot with a bug | green check, request for changes dismissed, no approval |

With the commit of v1.3.1, on 2026-12-26: `accept` on a request for changes gave the receipt, an
approval and a green check, and resolved the conversations.
