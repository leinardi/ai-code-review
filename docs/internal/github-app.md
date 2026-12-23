# GitHub App setup

The App is the identity that posts reviews. Create it once; it is then installed on each repository
that uses the action. It starts on `ai-code-review-sandbox` only.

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
| Contents | Read and write | Read code. Write is only for resolving review threads, see below |
| Issues | Read and write | The reaction on the pull request |
| Pull requests | Read and write | Reviews, inline comments, the findings record |
| Metadata | Read-only | Mandatory, GitHub selects it |

Set no organization or account permissions. Under **Where can this GitHub App be installed?** choose
**Only on this account**, then click **Create GitHub App**.

### Contents: write

Several projects report that GitHub refuses to resolve a review thread without it; GitHub's
documentation does not say so. The sandbox tests check it. If it is not needed, the permission goes
back to read-only. If it is, only the step that resolves threads gets a token with it.

## 2. Create the private key

1. On the App's page, copy the **Client ID** (not the App ID).
2. Generate a private key. Depending on which settings page GitHub shows, this is either **Private
   keys**, **Generate a private key**, or **Credentials**, **Key pairs**, **New key**.
3. A `.pem` file is downloaded. GitHub does not keep a copy. Never commit it or paste it into a
   chat.

## 3. Install it

Needs `ai-code-review-sandbox` to exist.

1. On the App's page, click **Install App**, then **Install** next to your account.
2. Choose **Only select repositories** and select `ai-code-review-sandbox` only.
3. Click **Install**.

## 4. Store the credentials

Run these in your own terminal, with the real Client ID and path:

```bash
gh variable set REVIEW_APP_CLIENT_ID --repo leinardi/ai-code-review-sandbox --body "<client id>"
gh secret set REVIEW_APP_PRIVATE_KEY --repo leinardi/ai-code-review-sandbox < /path/to/key.pem
```

The key goes in the Actions secrets only for now. Whether Dependabot runs need their own copy is one
of the things to test. The Claude token is not needed for these tests.

Then move the `.pem` file to your password manager and delete the download.

## Before real use

A private key belongs to the App, not to a repository: whoever holds it can act on every repository
the App is installed on. A leak from one repository exposes them all, and a new key does not change
that. The sandbox therefore must not share an App with real repositories:

1. Register a second App for the sandbox, such as `leinardi-ai-code-review-test`, with the same
   settings, and install it on `ai-code-review-sandbox` only.
2. Replace the sandbox's `REVIEW_APP_CLIENT_ID` and `REVIEW_APP_PRIVATE_KEY` with the second App's.
3. Uninstall `leinardi-ai-code-review` from the sandbox, generate a new key for it and delete the
   old one.
4. Install it only on the repositories that use the action and the private related repositories it
   must read, never on all of them.
