# GitHub App setup

The App is the identity that posts reviews. There is one App per trust boundary: the sandbox, public
repositories and private repositories. Whoever holds an App's key can use every permission of that App
on every repository it is installed on, so a key that leaks in one group cannot reach the others. A
new key for the same App would not help with that.

The steps below register the sandbox's App. For another group, repeat them with another name and
that group's repositories.

## 1. Register the App

Open <https://github.com/settings/apps/new> and fill in:

| Field | Value |
| --- | --- |
| GitHub App name | `leinardi-ai-code-review` (this is the name shown on reviews) |
| Homepage URL | `https://github.com/leinardi/ai-code-review` |
| Callback URL, Setup URL | empty |
| Request user authorization (OAuth) during installation | off |
| Enable Device Flow | off |
| Webhook: Active | **off** |

Under **Repository permissions**, set these and leave everything else at "No access":

| Permission | Access | Why |
| --- | --- | --- |
| Contents | Read-only, or Read and write for approvals | Read code; see below |
| Issues | Read and write | The reaction on the pull request |
| Pull requests | Read and write | Reviews, inline comments, the summary |
| Checks | Read and write | The check `ai-code-review (<branch>)`, with `approve` on |
| Metadata | Read-only | Mandatory, GitHub selects it |

Set no organization or account permissions. Under **Where can this GitHub App be installed?** choose
**Only on this account**, then click **Create GitHub App**.

A permission added later has to be accepted on each installation, under
<https://github.com/settings/installations>, before a token can ask for it.

A ruleset names the App by its **App ID**, a number on the App's page. It is not the client ID.

For the App's picture, upload [assets/icon.png](../../assets/icon.png) under **Display
information** on the App's page. It is made from `assets/icon.svg`; after a change there, make it
again with `rsvg-convert -w 512 -h 512 assets/icon.svg -o assets/icon.png`.

### Contents: write only for approvals

GitHub counts an approval towards a ruleset only from an account that can write to the repository, as
the [sandbox tests](brainstorm.md#test-results) showed. So where approvals are switched on and the
ruleset requires one, the App needs **Contents: Read and write**. Everywhere else it stays read-only.

The key can then push code, and approve and merge a stranger's pull request. That risk is accepted
for repositories with approvals. It is kept small in two ways: every token the jobs ask for stays at
`contents: read`, so a job that goes wrong cannot use the permission, and there is one App per trust
boundary. If a key may have leaked, delete it on the App's page first.

GitHub also wants write access to resolve a review thread. The optional `resolve.yaml` workflow uses
the repository's own short-lived `GITHUB_TOKEN` for that, not the App.

## 2. Create the private key

1. On the App's page, copy the **Client ID** (not the App ID).
2. Generate a private key. Depending on which settings page GitHub shows, this is either **Private
   keys**, **Generate a private key**, or **Credentials**, **Key pairs**, **New key**.
3. A `.pem` file is downloaded. GitHub does not keep a copy. Never commit it or paste it into a
   chat.

## 3. Install it

Needs `ai-code-review-sandbox` to exist.

1. On the App's page, click **Install App**, then **Install** next to your account.
2. Choose **Only select repositories** and select `ai-code-review-sandbox` only. Never choose all
   repositories: an App belongs only on those that use the action. Private related repositories are
   read with [a token of their own](../../README.md#related-repositories).
3. Click **Install**.

## 4. Store the credentials

Run these in your own terminal, with the real Client ID and path:

```bash
gh variable set REVIEW_APP_CLIENT_ID --repo leinardi/ai-code-review-sandbox --body "<client id>"
gh secret set REVIEW_APP_PRIVATE_KEY --repo leinardi/ai-code-review-sandbox < /path/to/key.pem
```

The Actions secrets are enough, also for Dependabot pull requests. The Claude token, from
`claude setup-token`, goes into the secret `CLAUDE_CODE_OAUTH_TOKEN` in the same way.

Then move the `.pem` file to your password manager and delete the download.
