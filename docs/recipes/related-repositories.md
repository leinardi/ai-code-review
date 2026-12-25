# Related repositories

With this recipe, the reviewer can read other repositories that a change depends on, such as a shared
library. It needs a repository where [the setup](../setup.md) already works.

## What it adds

| Where | What |
| --- | --- |
| The App's permissions | nothing |
| The workflow | nothing for public repositories, and one more secret for [private ones](#private-repositories) |

The risk is in the private ones: their code can show up in a review, and their token is in the job
that runs Claude, so it must not be able to do more than read.

## The list

When a change depends on code in another repository, list that repository in the
[settings](../../README.md#settings):

```yaml
related:
  - repo: leinardi/rust-common
    why: The crates this project builds on. Their public API is the shared contract.
  - repos: [leinardi/make-common, leinardi/gh-reusable-workflows]
    why: Makefile snippets and workflows, pinned by version. Look there when a call to one changes.
    clone: on-demand
```

- `repo` is one repository, `repos` a group with the same reason.
- `why` tells the reviewer what is there and when to look.
- `clone` is `eager` (the default: copied before every review) or `on-demand` (fetched only when the
  reviewer asks for it).

The reviewer gets files of the default branch, to read only. When a repository cannot be read, the
review goes on without it, and the log says so.

## Pinned versions

When the reviewed repository pins a version, the reviewer can fetch that one too, also of a repository
that was copied before. It works for tags:

| Pin | What is read |
| --- | --- |
| a hash with a version, such as `@<sha> # v1.2.3`, or a hash in a lock file next to a tag | the tag, but only if it is that commit |
| a tag, such as `@v1` | the tag as it is now |
| a range of versions, or a package from a registry | the tag of the version in the lock file |
| a hash without a version, a branch, or a range without a lock file | nothing |

What cannot be read is named in the review as not judged, and no other version is taken for it.

## Depending on an open pull request

A pull request that needs an unmerged one elsewhere says so in its description, on a line of its
own:

```text
Depends-On: rust-common#12
```

The reviewer then gets `rust-common` as it is in that pull request, and a list of the files it changes.
The review warns while the other one is not merged, but that alone does not change the result. Once
it is merged or closed, the default branch is used again.

The change is also checked against the version in use today. If that is a fixed one, such as
`v1.2.3` or a hash, and the change does not work with it, that is a finding: it stays broken until
this pull request moves the pin. A floating tag, such as `v1`, can get what is missing with the next
release, so then the review only warns.

- `owner/repo#12` and the address of the pull request work too, but GitHub then leaves a "mentioned"
  notice on the other pull request. The short form does not.
- It works for repositories in the list, and for the first five pull requests named. The review says
  so when a line has no effect.
- The line counts when a review starts. After adding it to an open pull request, comment `/review`.
- It is ignored on pull requests of bots.

## Private repositories

The workflow's own token sees only public ones, so private ones need another:

1. Create a [fine-grained token](https://github.com/settings/personal-access-tokens) for just those
   repositories, with **Contents: Read-only** and **Pull requests: Read-only**.
2. Store it as a secret. The command asks for the value:

   ```bash
   gh secret set REVIEW_RELATED_TOKEN --repo OWNER/REPO
   ```

3. Pass it on in the workflow, as one more line under `secrets:` of the `review` job:

   ```yaml
         related-token: ${{ secrets.REVIEW_RELATED_TOKEN }}
   ```

The reviews of a public repository leave private ones out, unless `allow-private-related` is `true`
in the settings. **Their code can then show up in a public review**: the reviewer is told not to
quote it, but a pull request can try to talk it into that.
