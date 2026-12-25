# Approvals

By default the App only comments. With this recipe it approves a pull request or requests changes, and
reports a check named after the target branch, such as `ai-code-review (main)`. It needs a repository
where [the setup](../setup.md) already works.

## What it adds

| Where | What |
| --- | --- |
| The App's permissions | **Checks: Read and write**, and **Contents: Read and write** if a ruleset asks for approvals |
| The workflow | nothing |
| The target branch | three rules, and without them the App approves nothing |

**The price is what the App's key can do.** GitHub counts an approval towards a ruleset only from an
account that can write to the repository. Every token this action asks for stays at `contents: read`.
But whoever gets hold of the key can ask for more: push to unprotected branches, or approve and merge
somebody else's pull request. That holds for every repository the App is installed on.

To avoid that, leave the App at **Contents: Read-only**, set the number of required approvals to 0 and
switch off the approval of the most recent push. The required check then decides.

## The rules of the target branch

An approval alone would be unsafe: GitHub can keep it when the target branch changes under the pull
request. So the App approves only while the active rules of the target branch

- dismiss approvals when new commits are pushed,
- require branches to be up to date before merging, and
- require the check `ai-code-review (<branch>)` **from this App**, not from any source.

When one is missing, there is no approval, and the summary names it.

## Steps

1. On the App's page, give it the permissions of the table above, and accept them on the installation,
   under <https://github.com/settings/installations> for a personal account. Without the one for
   checks, every run with `approve` fails. Without the one for contents, the App's approval does not
   count towards the approvals a ruleset requires.
2. Set `approve: true` in `.ai-code-review.yaml` on the default branch, and keep `closed` in the
   triggers of the workflow, as [the example][workflow] has it.
3. Comment `/review` on a pull request, so that the App reports its check once. GitHub offers the App
   as the source of the check only after that.
4. Add the three rules to the ruleset of the target branch. A tool that writes rulesets through the
   API names the App by its **App ID**, a number on the App's page. It is not the client ID.
5. Comment `/review` again. The App now approves or requests changes, and the check gets its result.

A pull request can then be merged without a bypass once the App has approved it and its checks are
green, also with a rule that asks for one approval, for the approval of the most recent push, or for
the review of code owners when its author is the only one.

Keep the review from code owners switched on, with a `CODEOWNERS` file that covers the code. Then a
person still has to approve everybody else's pull requests, bots included. Without it, the App's
approval, or with a read-only App its check alone, is enough to merge them too.

## Accepting findings

Sometimes a finding is right, and you want to merge all the same. Instead of a bypass, comment on
the pull request:

```text
/review accept The cache is small, and this tool runs for a few seconds.
```

Everything that is open in the last review is accepted then, its request for changes included. The
App writes a receipt with the reason and the findings, takes its request for changes back, turns
the check green and approves. On a pull request of a bot or from a fork it does not approve. It
never says "LGTM": the summary, the approval and the check say that findings were accepted, and the
receipt lists them.

- **Who:** only the owner of a repository of a personal account. The owner controls the rulesets
  there anyway, so the command gives no new power. In an organization, a ruleset can bind its
  admins too, and this would be a way around it. Everybody else with write access gets a reply
  that says so.
- **What:** the review that the summary showed when you wrote the command. If something is
  different by then, such as a new commit, another finding or a deleted receipt, nothing is
  accepted, and the App asks you to look again. The same goes for a summary that has no room for
  every open finding.
- **How long:** for this pull request. A new push gets its review as usual, and what is accepted
  stays accepted. Claude reports the problem again only when later code makes it worse or a
  different one, and that is a new finding.
- **What stays blocked:** a wrong pin of an action, a mistake in the settings, and a record in
  which findings are missing. All conditions of an approval stay as they are.
- **Taking it back:** delete the receipt and comment `/review`. The findings are open again with
  that run, and until then the approval and the green check stay. Conversations that were resolved
  stay so. Editing the receipt has the same effect. Your own comment no longer matters once there
  is a receipt. Starting its run again never accepts anything: comment again.
- **A review that is running** goes on. Its new findings block, and need an acceptance of their
  own.

**An agent that comments with your login cannot be told apart from you.** If agents work in the
repository, add a line to its `AGENTS.md`:

```markdown
- Never comment `/review accept`. Propose it with the reason, and leave it to the owner.
```

## What to expect

- The check is green only after a finished review without blocking findings, and after the approval
  where one is given. A failed review or a change over the size limit leaves it red until a
  `/review` succeeds. With nothing but excluded files there is nothing to review, so it stays red, and
  only a person who may bypass the rules can merge, unless
  [the settings](../settings.md#files-that-need-no-review) want no review of them. A bot's update
  in a lock file alone is reviewed by its release notes, so it does not end like that.
- It is yellow while there is no result: during the last steps of a review, and when an earlier result
  does not count any more. That blocks a merge like red does. If no review is running, comment
  `/review`.
- It can be green without an approval, when the App may not give one. It then still says that the
  commit was reviewed, but without the up-to-date rule that commit may lack the newest code of the
  target branch. Never require the check without that rule.
- Pull requests of bots and from forks get the check and, for blocking findings, a request for changes,
  but never an approval. The next review without such findings takes the request back.
- GitHub ties a check to a commit. While two open pull requests have the same head and target, it is
  red for both. When one of them is closed or changes, the other one gets its check back, or a new
  review. If the settings [skip or pause](../settings.md#skipping-and-pausing) it, the check stays
  red and says so.

[workflow]: https://github.com/leinardi/ai-code-review/blob/main/examples/ai-review.yaml
