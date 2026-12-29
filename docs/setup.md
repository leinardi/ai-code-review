# Setup

This guide takes a repository from nothing to a first review that only comments: it says whether it
would approve, but it approves and blocks nothing.

You need

- admin access to a repository that can use GitHub's own runners, called `OWNER/REPO` below: the jobs
  run on `ubuntu-latest`,
- a Claude subscription, and [Claude Code](https://code.claude.com/docs/en/setup) on your computer,
  or an [API key](#an-api-key-in-place-of-a-plan),
- the [GitHub CLI](https://cli.github.com/), signed in.

## 1. Register a GitHub App

The App is the identity that posts the reviews. It is your own, and nobody else gets its key.

Open <https://github.com/settings/apps/new>. For a repository of an organization, register the App
there instead: in the organization's settings, under **Developer settings**, **GitHub Apps**, **New
GitHub App**. Fill in:

| Field | Value |
| --- | --- |
| GitHub App name | a name of your choice, at most 34 characters and not taken on GitHub; it is shown on the reviews |
| Homepage URL | any address, such as that of your repository |
| Callback URL, Setup URL | empty |
| Request user authorization (OAuth) during installation | off |
| Enable Device Flow | off |
| Webhook: Active | **off** |

Under **Repository permissions**, set these and leave everything else at "No access":

| Permission | Access | What it is for |
| --- | --- | --- |
| Contents | Read-only | the settings file, and comparing the commits of a pull request |
| Issues | Read and write | the reaction on the pull request, and comments |
| Pull requests | Read and write | reviews, inline comments and the summary |
| Metadata | Read-only | who has write access; GitHub selects it by itself |

All of them are needed: with one missing, GitHub gives the workflow no token. Set no organization or
account permissions. Under **Where can this GitHub App be installed?** choose **Only on this account**,
then click **Create GitHub App**.

These permissions are enough for reviews that comment. If the App should also approve,
[Approvals](recipes/approvals.md#what-it-adds) needs more: **Checks: Read and write**, and **Contents:
Read and write** where a ruleset asks for approvals. You can add them later.

If you want a picture next to the reviews, upload one under **Display information** on the App's page,
such as [this project's icon](https://github.com/leinardi/ai-code-review/blob/main/assets/icon.png).

## 2. Create its key

1. On the App's page, copy the **Client ID**. It is not the App ID.
2. Generate a private key. Depending on which settings page GitHub shows, this is either **Private
   keys**, **Generate a private key**, or **Credentials**, **Key pairs**, **New key**.
3. A `.pem` file is downloaded. GitHub does not keep a copy. Never commit it or paste it into a chat.

## 3. Install it

1. On the App's page, click **Install App**, then **Install** next to your account.
2. Choose **Only select repositories** and select your repository. The App belongs only on repositories
   that use this action.
3. Click **Install**.

## 4. Store the credentials

Run these in your own terminal, with the real client ID and path:

```bash
gh variable set REVIEW_APP_CLIENT_ID --repo OWNER/REPO --body "<client id>"
gh secret set REVIEW_APP_PRIVATE_KEY --repo OWNER/REPO < /path/to/key.pem
```

Then move the `.pem` file to your password manager and delete the download.

The token for Claude comes from Claude Code. It lasts one year, and the reviews use up the limits of
your plan. The second command asks for it:

```bash
claude setup-token
gh secret set CLAUDE_CODE_OAUTH_TOKEN --repo OWNER/REPO
```

When the token has expired, reviews fail and the summary says "Not reviewed". Run both commands
again: the new token replaces the old one.

These are Actions secrets, and they are enough for Dependabot's pull requests too. Anyone with write
access to the repository can get at its secrets, and the App's key works on every repository where the
App is installed. So do not share one App between repositories that different people can write to.

### An API key in place of a plan

An API key of the [Claude Console](https://platform.claude.com/) works in place of the token. Each
review is then billed by its tokens, so set a spend limit there. Store the key:

```bash
gh secret set ANTHROPIC_API_KEY --repo OWNER/REPO
```

In the workflow of step 6, replace the line `claude-code-oauth-token: …` with this one. With both, or
with none, the review fails:

```yaml
anthropic-api-key: ${{ secrets.ANTHROPIC_API_KEY }}
```

This is **best effort**: the tests use a made-up key and a fake API, and nobody has tried it with a
real one yet. If you do, please
[say how it went](https://github.com/leinardi/ai-code-review/issues/54).

## 5. Allow the trigger in a public repository

Skip this step for a private repository. In public ones, GitHub
[blocks](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target)
the event `pull_request_target` by default. The workflow needs it because it runs the version of the
default branch, never that of the pull request, and it runs no code of the pull request. This allows
the event for the one file:

```bash
gh api --method POST repos/OWNER/REPO/actions/policies --input - <<'JSON'
{
  "name": "Allow pull_request_target for the reviewer",
  "enforcement": "active",
  "conditions": {
    "workflow_path": { "include": [".github/workflows/ai-review.yaml"], "exclude": [] }
  },
  "rules": [
    {
      "type": "restrict_action_events",
      "parameters": { "allowed_events": ["pull_request_target", "issue_comment"] }
    }
  ]
}
JSON
```

It has to list both events, because any other one is then blocked for that file. The policies of a
repository are in its **Settings**, under **Actions**, **Policies**.

## 6. Add the workflow

1. Copy [examples/ai-review.yaml][workflow] to `.github/workflows/ai-review.yaml`.
2. Put the commit of the [latest release](https://github.com/leinardi/ai-code-review/releases/latest)
   in place of `<commit>`. This prints it:

   ```bash
   tag="$(gh release view --repo leinardi/ai-code-review --json tagName --jq .tagName)"
   gh api "repos/leinardi/ai-code-review/commits/${tag}" --jq .sha
   ```

3. Bring the file to the default branch. Nothing is reviewed before that, not even the pull request
   that adds it.

The job gives the workflow `contents: read` and `pull-requests: read`. Both are needed, and nothing
more: what is posted is posted by the App.

## 7. Try it

Open a small pull request from a branch of the same repository, with a change to a source file, not
only to a lock file. A pull request that is already open works too: comment `/review` on it, and
nothing else in that comment.

This is what you should see, in this order:

1. The workflow **AI review** starts, in the **Actions** tab.
2. After `/review`, the App answers with a comment, "Review queued: default options."
3. The App adds the reaction 👀 to the pull request itself, not to your comment.
4. When Claude is done, usually after some minutes, the App posts its summary as a comment. If there
   are findings on the diff, a review with inline comments comes with it.
5. The reaction changes to 👍 (nothing found), 😕 (nothing that blocks) or 👎 (changes needed).

From now on, every push that brings something new gets another round, and the summary is updated.

## When nothing happens

Look at the run in the **Actions** tab first. The log of its `gate` job has a line that begins with
"Review:" or "No review:" and gives the reason.

| What you see | Usual cause |
| --- | --- |
| No run at all | The workflow file is not on the default branch yet, or Actions are switched off for the repository |
| A run that fails before any job starts, and names the event | A public repository without the [policy](#5-allow-the-trigger-in-a-public-repository), or one with another file name in it |
| A run that fails before any job starts, for another reason | The `review` job does not grant both permissions, `<commit>` was not replaced, or the repository's Actions permissions do not allow `leinardi/ai-code-review` and the actions it uses |
| A skipped run | The comment does not begin with `/review`, or only the description was edited |
| `gate` fails at "Create the App token" | The next step names the likely cause. The variable or the secret is missing or wrong, the App is not installed on this repository, or it lacks a permission. One that was added later has to be accepted on the installation, under <https://github.com/settings/installations> for a personal account |
| "No review: … an account without write access" | Only people with write access start a review, with a pull request, a push or `/review` |
| "No review: … a pull request from a fork needs /review" | Somebody with write access has to comment `/review`, for each new commit |
| "No review: … a bot that is not in allowed-bots" | Only Dependabot is allowed by default, see `allowed-bots` in the [settings](settings.md). `/review` works too |
| "No review: … a draft is reviewed when it is opened, …" | Mark it ready, or comment `/review` |
| "`/review` was not understood" | The comment has more than the command in it, or an unknown option |
| "`/review` was not understood: accept needs a reason" | `/review accept` takes a reason of at most 300 characters, on the same line |
| "Nothing was accepted: only the owner …", or "… not available in a repository of an organization" | Findings can be accepted only by the owner of a repository of a personal account |
| "Nothing was accepted. The summary has changed since you could read it, …" | Look at the summary again and repeat the command. The first acceptance on a pull request that a version before v1.3.0 has reviewed always ends like this |
| "Nothing was accepted. This run was started again, …" | A command counts only once. Comment again |
| "Nothing was accepted. …" with another reason | The review is not finished, not about the newest commit or the settings of now, or it does not show everything. See [accepting findings](recipes/approvals.md#accepting-findings) |
| "Not reviewed" in the summary, and the `review` job failed | `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` is missing, wrong or expired, the workflow passes on both, the plan has no usage left, the account of the API key has no credit left or has reached its spend limit, the run was started with debug logging, which is refused, Claude took longer than `review.timeout-minutes`, or its answer had something in it that looks like a password or key, and was thrown away. The summary links to the log. When none of these fits, comment `/review` to try again |
| "Not reviewed" with a number of lines | The change is over the size limit. `/review` allows five times as much |
| "Nothing to review" | Every changed file is [left out](settings.md#files-that-are-not-reviewed), such as a lock file |

## What next

- See [how reviews work](reviews.md), and what [`/review`](commands.md) can do.
- Change the defaults, or give the reviewer rules of your own: [Settings](settings.md) and
  [Review rules](review-rules.md).
- [Let the App approve](recipes/approvals.md) or request changes.
- [Resolve the threads](recipes/resolve-threads.md) of findings that were fixed.
- [Let the reviewer read other repositories](recipes/related-repositories.md), public or private.

## Updating

The commit in the workflow fixes the version of the reviewer until you change it. The
[releases](https://github.com/leinardi/ai-code-review/releases) say what is new.

To follow new releases, let [Dependabot](https://docs.github.com/en/code-security/dependabot/working-with-dependabot/keeping-your-actions-up-to-date-with-dependabot)
update the commit in the workflow.

## Removing it

To switch it off for a while, disable the workflow, and enable it again later:

```bash
gh workflow disable ai-review.yaml --repo OWNER/REPO
gh workflow enable ai-review.yaml --repo OWNER/REPO
```

To remove it for good:

1. **If you use [approvals](recipes/approvals.md), start with the ruleset.** Take the check
   `ai-code-review (<branch>)` out of the required ones. Without the reviewer nobody reports it, and
   every merge would wait for it. If the ruleset also requires approvals that only the App gave, set
   their number to 0 and switch off the approval of the most recent push: you cannot approve your own
   pull requests. Do all this before you disable the workflow, too.
2. Delete `.github/workflows/ai-review.yaml` and, if you have it, `.ai-code-review.yaml` on the default
   branch.
3. Delete the credentials. Leave out the lines for what you never stored:

   ```bash
   gh secret delete REVIEW_APP_PRIVATE_KEY --repo OWNER/REPO
   gh secret delete CLAUDE_CODE_OAUTH_TOKEN --repo OWNER/REPO
   gh secret delete ANTHROPIC_API_KEY --repo OWNER/REPO
   gh secret delete REVIEW_RELATED_TOKEN --repo OWNER/REPO
   gh variable delete REVIEW_APP_CLIENT_ID --repo OWNER/REPO
   ```

4. In a public repository, delete the policy "Allow pull_request_target for the reviewer" in
   **Settings**, under **Actions**, **Policies**.
5. Uninstall the App under <https://github.com/settings/installations>, or in the settings of your
   organization. If no other repository uses it, delete the App too.
6. Delete an API key in the Claude Console, and a token for related repositories in your GitHub
   settings.

If the App still requests changes on an open pull request, dismiss that review there.

[workflow]: https://github.com/leinardi/ai-code-review/blob/main/examples/ai-review.yaml
