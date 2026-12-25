# The maintainer's own GitHub Apps

[The setup guide](../setup.md) has the steps to register, install and connect an App. This page has
only what is particular to the Apps of this project's owner.

## One App per trust boundary

There is one App for the sandbox, one for public repositories and one for private repositories.
Whoever holds an App's key can use every permission of that App on every repository it is installed
on, so a key that leaks in one group cannot reach the others. A new key for the same App would not
help with that.

An App is installed on selected repositories, never on all of them: it belongs only on those that use
the action. Private related repositories are read with
[a token of their own](../recipes/related-repositories.md#private-repositories).

## The sandbox's App

It follows the setup guide, with these values:

| Field | Value |
| --- | --- |
| GitHub App name | `leinardi-ai-code-review` |
| Homepage URL | `https://github.com/leinardi/ai-code-review` |
| Installed on | `ai-code-review-sandbox` only, which has to exist first |

For the approval cases it also needs **Checks: Read and write**, and **Contents: Read and write** where
the approval has to count, see [Approvals](../recipes/approvals.md). For another group, repeat the
steps with another name and that group's repositories.

## The icon

For the App's picture, upload [assets/icon.png](../../assets/icon.png) under **Display
information** on the App's page. It is made from `assets/icon.svg`; after a change there, make it
again with `rsvg-convert -w 512 -h 512 assets/icon.svg -o assets/icon.png`.

## Contents: write only for approvals

GitHub counts an approval towards a ruleset only from an account that can write to the repository, as
the [sandbox tests](brainstorm.md#test-results) showed. So where approvals are switched on and the
ruleset requires one, the App has **Contents: Read and write**. Everywhere else it stays read-only.

The key can then push code, and approve and merge a stranger's pull request. That risk is accepted
for repositories with approvals. It is kept small in two ways: every token the jobs ask for stays at
`contents: read`, so a job that goes wrong cannot use the permission, and there is one App per trust
boundary.

## The keys

The `.pem` file goes to the password manager, and the download is deleted. It is never committed or
pasted into a chat. If a key may have leaked, delete it on the App's page first.
