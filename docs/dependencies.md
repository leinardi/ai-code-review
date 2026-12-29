# Dependency updates

For a dependency update, the reviewer gets the release notes between the two versions. It looks for
where the repository uses what changed, and reports what breaks. A breaking change that the repository
does not use is no finding.

Dependabot's pull requests are reviewed by default. A bot that is not in `allowed-bots` in the
[settings](settings.md) has to be added there, or somebody comments [`/review`](commands.md). Whatever
the result, a pull request of a bot never gets an approval.

Updates by other bots, such as Renovate, or by people get release notes only for pinned actions,
unless their commit messages have the form of Dependabot's.

## Release notes

An update is recognised in two ways: by a commit message in the form that Dependabot writes, and by
a GitHub Action that is pinned to a commit with another version in its comment.

A script gets the notes before Claude starts, from the releases of the project on GitHub, or else from
the changelog that Dependabot links to. It reads those of at most 30 projects, up to 30,000 characters
for each and 150,000 together.

Not every project publishes notes in one of these places. When there are none, or not all of them, the
summary says so under "What was checked". That does not block the pull request, because many updates
would get stuck otherwise.

## Lock files

Lock files are [not reviewed](settings.md#files-that-are-not-reviewed) by themselves, but Claude can
look up in them which version a dependency really gets. When Dependabot updates a lock file alone,
the update is reviewed by its release notes. The same change by a person, or by a
bot with other commit messages, ends with "Nothing to review".

## Pinned actions

For each action that a pull request newly pins to a commit, a script asks GitHub which commit the
version in the comment is, as in `uses: owner/action@<commit> # v1.2.3`:

| What it finds | Result |
| --- | --- |
| the tag is that commit | fine |
| an exact version, such as `v1.2.3`, is another commit | **blocks**, and cannot be [accepted](commands.md#accepting-findings) |
| a short version, such as `v4`, is another commit | does not block by itself, because such a tag can move |
| there is no such tag, or GitHub does not answer | named under "What was checked" |
| there is no version in a comment, or only a count, as in `# 23 commits after v1.0.298` | nothing to compare |

It compares at most 60 versions in one review.

## Examples

- [Two GitHub Actions][actions]: the pins are compared with their tags, and the one change of
  behaviour is about an input that the repository does not use.
- [Four pre-commit hooks][hooks]: the summary names what it looked for in the notes, and which notes
  were incomplete.

[actions]: https://github.com/leinardi/ai-code-review/pull/52
[hooks]: https://github.com/leinardi/ai-code-review/pull/51
