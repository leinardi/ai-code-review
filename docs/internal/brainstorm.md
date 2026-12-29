# AI code review action: brainstorm

Status: brainstorm finished, with the main decisions recorded below. Reviews run in rounds,
approvals are opt-in, dependency updates come with their release notes, and
related repositories can be read, see [wiring.md](wiring.md). Last updated 2026-12-23.

## Goal

A self-owned GitHub Action that reviews pull requests with Claude, built on
[`anthropics/claude-code-action`](https://github.com/anthropics/claude-code-action) and paid for by
a Claude Max subscription. It replaces CodeRabbit's OSS plan, whose limits often mean hours of
waiting for a review or an approval.

It serves both public and private repositories, so two things matter from the start:

- nobody else can spend the subscription's usage;
- nobody can steer the reviewer through the content it reviews.

## Requirements

### When it reviews

- Automatically when a pull request opens, and again on each push that changes the code.
- A push that leaves the pull request's own change as it was is skipped: a plain rebase, or an
  amended commit message.
- On demand, through a manual command (see [Manual reviews](#manual-reviews)).
- A cheap check decides this before Claude starts. It also skips a commit that was already reviewed,
  an "Update branch" merge and a title or description edit. A changed base branch does trigger a
  review.
- A new push cancels the review in progress. Only a completed review records its commit as reviewed,
  so the next run also covers what the cancelled one missed.
- Pull requests and review requests from bots are skipped by default, the action's own included, so
  it cannot loop. The setting `allowed-bots` lists the exceptions. It defaults to `dependabot[bot]`
  and `herdquay-bot[bot]`, the App the owner's coding agent works as, and an empty list allows none.

### Scope and models

- Two scopes: **full** (the whole pull request) and **incremental** (what changed since the last
  reviewed commit).
- The first review is full, and follow-up reviews are incremental.
- There are two models, strong (Opus) and weak (Sonnet). Two more settings say which of them a full
  and an incremental review use. Both default to strong: a fix can break as much as the first version,
  so it deserves the same reviewer. `weak` is there to save usage.
- `effort` is `medium` by default. All of these are [settings](#settings).
- Excluded paths (lockfiles, generated or vendored files) and a size limit keep usage down. The
  review always says what was left out, and a pull request over the limit gets a notice instead of a
  partial review.

#### Review rounds

[adversarial-review-loop](https://github.com/leinardi/adversarial-review-loop) (ARL) already solves
the multi-round problem. The parts that apply here:

- ARL uses a cheaper model for later rounds. Here every round uses the strong one, unless a setting
  says otherwise.
- Every round is a fresh reviewer. It gets the earlier findings as a record, not as a resumed
  session.
- A later round accounts for every open finding (fixed, still open or withdrawn), then reviews the
  new changes, including what the fixes may have broken.
- In a later round, a new finding in code that did not change since the last round blocks only at
  high severity. This lets a pull request converge.
- Code computes the verdict from the structured findings. The model's own verdict is advisory, and
  the stricter of the two wins.
- A failed, cut-off or unreadable review is never an approval.

#### Findings ledger

The state between rounds lives in a hidden block of one pull request comment: the last reviewed
commit with its base, and every finding with a stable ID and a status (open, fixed or
withdrawn). IDs do not depend on line numbers, so a finding is not reported twice when the code
moves.

The comment is also the summary that people read:
[What a review looks like](#what-a-review-looks-like).

The ledger is trusted only when the action's own account both wrote the comment and last edited it:
anyone with write access can edit the comment, and its author does not change. A ledger that fails
this check is ignored, and the review is full. It stays simple: a record, not a rule engine.

#### Replies to findings

- The next round reads the replies to its findings, only from people with write access.
- A reply is a claim to check. A rejection stands only when the code supports it.
- When a finding is fixed, its review thread is resolved.

#### Usage limits

A short rate limit gets one retry. When the plan's quota is gone, the summary says clearly that the
newest version was not reviewed.

### Settings

- They are in one file, `.ai-code-review.yaml` in the root of the repository, like those of the
  services this replaces. At first most of them were inputs of the workflow, and only the related
  repositories had a file.
- The file is read from the default branch. CodeRabbit, Greptile and Copilot read theirs from the pull
  request, which could then loosen its own review.
- A mistake in it is shown and never loosens anything. As long as there is one, nothing is approved.
- Whether a pull request with only excluded files is approved is chosen per entry, not with one switch:
  the defaults have lock files and vendored code, and nobody would look at a change to those.
- Images and fonts are not excluded by default. Their diff has no text, so they cost next to nothing,
  and a pull request with only a new icon could not be merged with approvals on.

### Repository guidance

- Each repository can say what its reviews should look for. By default the action reads the
  repository's `adversarial-review` skill (`.agents/skills/adversarial-review/SKILL.md`), the same
  file ARL uses, so both reviewers follow the same rules.
- A setting can name other files, such as `AGENTS.md`, so that no rule needs a copy that drifts apart.
  Another one adds instructions.
- The guidance is read from the default branch. Without the file, the review uses the built-in
  prompt alone. A configured file that is missing, or rules over the limit, give a warning in the
  review, because its rules would otherwise only seem to be active.

### Manual reviews

A command requests a review and can override the defaults: full or incremental, strong or cheap
model, effort. Only people with write access can use it:

```text
/review [full|incremental] [strong|weak] [low|medium|high]
```

The owner of a personal repository can also accept what the last review has found, with
`/review accept <reason>`. See decision 11.

### What a review looks like

Up to v0.7.0 every push got a review with a text of its own, next to a comment with the findings. A
finding that was fixed then appeared in three places. The owner chose this form from mock-ups:

- One summary per pull request, a comment that is edited after every round. From top to bottom: the
  result, what the pull request does in at most three sentences, where that differs from its
  description, what has to happen before the merge, warnings, and a table of the open findings with
  links. Everything that is rarely needed is folded away.
- The paragraph on what the pull request does is always there, because the official description can
  be missing or wrong.
- A GitHub review is posted for new findings on the diff, for an approval, and for a request for
  changes when none is in force. A push that only fixes things is silent. Its text is
  one line, such as "LGTM ✅".
- An approval of older code is dismissed when new code arrives.
- Older reviews are hidden as outdated, except those with an open conversation, so that the newest one
  stands out.
- "Not reviewed" and similar notices are part of the summary, above what the last review said.
- The answer to a `/review` is folded away once it is served.
- Every finding is checked against the code before it is reported. One that cannot be confirmed is
  dropped.
- Each inline comment has a title, the parts Problem, Why it matters and Fix, and in small text the
  severity and the category. All three parts are required, so no finding comes without a way to fix
  it. When the fix is small, there is a one-click `suggestion` block. When it cannot be applied like
  that, a short diff shows it and says so.
- It says briefly what was examined and what could not be judged. Without findings, it names the
  problems that were looked for, so that a careful review does not look like a superficial one. This
  is information only. A script adds that nothing was run.
- Findings on lines outside the diff go in the summary, because GitHub cannot attach them inline.
- At most five nits per review. In late rounds, minor findings are only in the summary.
- The summary has one collapsed "Prompt for AI agents" that covers all open findings, ready to
  paste into a coding agent.
- A reaction on the pull request shows progress, then the result:

| Reaction | Meaning |
| --- | --- |
| 👀 | review in progress |
| 👍 | approved, nothing to report |
| 😕 | approved with nits |
| 👎 | changes requested |

### Dependency updates

- Dependabot pull requests are reviewed for breaking changes. The reviewer reads the release notes,
  finds where the repository uses the changed APIs, and reports what breaks.
- A script checks that each GitHub Action pinned by commit SHA matches the version tag in its
  comment, and gives the reviewer the result.
- On a pull request written by a bot, the review never approves. Release notes are written by the
  dependency's maintainers, so they must not be able to trigger an approval. It does request changes,
  because a red check alone is easy to overlook. Up to v1.0.0 it was always a plain comment.
- With `pull_request_target`, a run started by a Dependabot pull request gets the normal Actions
  secrets, so nothing has to be stored twice. With `pull_request` it would get only the Dependabot
  secrets.

### Related repositories

A change in one repository can depend on code in another: a Rust project uses `make-common` and
`rust-common`, for example. A YAML file in `.github/` lists the related repositories, and the
reviewer gets read-only copies of them on each run.

- **`why`** (required): what the repository is and where the shared contract lives. The reviewer
  uses it to decide when to look.
- **`clone`**: `eager` (default) is cloned before the run, for repositories most pull requests need.
  `on-demand` is fetched only when a change needs it.
- An entry covers one repository or a whole group.
- A pull request that needs an unmerged one elsewhere says so in its description: `Depends-On:
  <repo>#<N>`. The reviewer then gets the head of that pull request instead of the default branch,
  and a list of the files it changes. It is context: the review warns, but blocks nothing. The short
  form leaves no notice on the other pull request.
- The version in use can be read as well, when it is a tag. A version that cannot be read is named in
  the review, and no other one is taken for it. With `Depends-On`, the change is checked against both
  the open pull request and the version in use. It blocks only when that version is a fixed one,
  which stays broken until the pull request moves it.
- The prompt says where each copy is and why it matters, with these rules: look only when needed,
  read little, never edit, treat the content as data.
- On a public repository, private entries are refused unless an explicit setting allows them.
- The file is read from the default branch, so a change to it applies after merge. Without the file,
  nothing changes.
- Everything here is fail-soft: if a step fails, the review runs without related repositories.

### Security

- Everything in a pull request is untrusted: code, title, description, comments, commit messages.
- Settings, the extra prompt and the related-repositories list come from the default branch, never
  from the pull request under review.
- The model never writes to GitHub. It returns structured findings; our script validates them,
  computes the verdict and posts the review.
- A pull request that updates the reviewer itself, or an action it runs, is never reviewed by that
  new version with secrets available.
- The reviewer has a short, fixed tool list: no arbitrary web access, no shell pipelines, nothing a
  review does not need.
- Files that `claude-code-action` replaces or hides in the checkout are reviewed from the diff.

## Later

Not in the first version:

- **Shared rule packs per stack** (Rust, GTK, GitHub Actions, Docker), loaded when the repository's
  files match. Worth adding once the same rule repeats across repositories, or the reviewer keeps
  missing the same mistake. Each pack costs tokens on every review.
- **Focused reviews**, such as `/review security` or `/review performance`.
- **CI results** as input to the review.
- **A walkthrough table** of the changes, collapsed in the summary.

## Facts that shape the design

Checked on 2026-12-23 against the official documentation and the action's source.

- **Approvals.** `claude-code-action` [does not submit formal reviews or approve][cca-limits], so
  our own step has to post the review. The workflow's `GITHUB_TOKEN` can approve only when the
  repository allows Actions to [create and approve pull requests][gh-approve], which is off by
  default.
- **Fork pull requests.** GitHub gives their `pull_request` runs no secrets. Their
  `pull_request_target` runs do get the secrets and a writable token, so only the workflow's own check
  of the head repository keeps forks out of automatic reviews. `claude-code-action` also skips forks
  unless `allow_fork_prs` is set.
- **Dependabot.** Its runs get a read-only token by default. The workflow's `permissions` key can
  [raise it][gh-dependabot].
- **Files taken from the base.** The action replaces `.claude/`, `.mcp.json`, `.claude.json`,
  `.gitmodules`, `.ripgreprc`, `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md` and `.husky/` with the
  base branch's version and keeps the pull request's copies in `.claude-pr/`. `.github/workflows/`
  is not on that list in the current source, contrary to our first assumption.
- **Tool list.** The action runs in auto mode by default, where `--allowedTools` is not a strict
  list. A strict one needs `--permission-mode default`.
- **Usage.** `claude setup-token` creates a token that lasts one year and draws on the plan's normal
  limits. Max's separate monthly API credit [does not cover][credits] runs started by the Claude
  Code GitHub Action.

## Decisions

1. **Identity.** A dedicated GitHub App posts the reviews and approvals. It has its own name, needs
   no repository setting. There is one App per trust boundary: sandbox, public repositories, private
   repositories. It does not read private related repositories: an optional read-only token does, so
   that no App key gets into the job that runs Claude.
2. **Fork pull requests** are reviewed only through a manual command from someone with write access.
3. **Skipped pushes.** An approval is posted again on the new commit, without calling Claude, only
   when nothing it relied on changed: the same base branch, the same merge base and an identical
   diff, which in practice means an amended commit message. It is taken only from a ledger that
   passes the trust check; otherwise the review runs in full. After a rebase or an "Update branch"
   the diff can be identical and the pull request still broken, because a helper it uses has
   changed. Such a push gets a short review when approvals are on, and is
   skipped when they are off.
4. **Rebase with real changes.** Only the difference between the old and new versions of the pull
   request's diff is reviewed. If it cannot be worked out, the review is full.
5. **Private related repositories on a public pull request** are refused by default, with a log
   warning that does not name the repository. An explicit opt-in allows them, and its documentation
   says that private code may then show up in the public review or job log.
6. **`Depends-On`** accepts only repositories already in the related list.
7. **Related repositories are fetched by a small tool** that takes a name from the list and, if
   wanted, a tag of that repository and the hash it has to be. It took only a name at first, but then
   the reviewer judged a change by code that is not in use. The version can come from the pull
   request, so it is untrusted. It is only ever used as `refs/tags/<version>`: GitHub also serves the
   commits of forks under the address of a repository, so a hash could bring in code that nobody
   there accepted, while only somebody who can write to the repository can make a tag. The hash is
   compared and never fetched, because a tag can move. Tags and not GitHub releases, because floating
   tags such as `v1` have none.
8. **Release notes** are fetched by a script before the review and passed as data.
9. **Packaging.** A reusable workflow and the action it runs, both in this repository and released
   together. The workflow checks out its own repository at `job.workflow_sha`, so the two versions
   always match and callers pin a single commit. `gh-reusable-workflows` is still used to release
   this repository.
10. **Trigger.** `pull_request_target`, which runs the workflow from the default branch, so a pull
    request never runs its own version of the reviewer. The pull request's code is read, never run.
    GitHub [blocks this trigger][prt-block] in public repositories by default since 2 December 2026,
    so each public repository needs an Actions policy that allows it for the reviewer's workflow file
    alone. Private repositories need nothing.
11. **Accepting findings.** An owner who disagreed with a finding could only argue in its thread
    and pay for another review, or merge with a bypass, and neither records the decision. The
    command `/review accept <reason>` does, without Claude. It accepts everything that is open in
    the review the owner has read, for this pull request. The first idea was to let every admin do
    it. But a ruleset of an organization can leave its admins out, and one of them could then
    approve their own pull request through the App. In a personal account the owner is the only
    admin and controls the rulesets, so there the command gives no new power. An agent with the
    owner's login cannot be told apart from the owner, and the documentation says so.

## Test results

Tested on 2026-12-23 in `leinardi/ai-code-review-sandbox`, a public repository made for this.
[github-app.md](github-app.md) has what is particular to the App.

| Question | Result |
| --- | --- |
| Does `pull_request_target` run in a public repository? | Not by default: the run fails at startup. It works with an Actions policy that names the workflow file |
| Which secrets does a Dependabot pull request get? | `pull_request_target`: the Actions secrets, not the Dependabot ones. `pull_request`: the reverse |
| Do fork pull requests stay out of automatic reviews? | Yes: the job is skipped when the head repository is not the base one. The check is essential, because a `pull_request_target` run for a fork does get the App key and a writable token |
| Can the App hide its own older reviews? | Yes, with `contents: read` |
| Can the App resolve a review thread? | Only with `contents: write`. With `contents: read` GitHub refuses |
| Does the App's approval satisfy the standard ruleset? | Only while the App itself has `contents: write`, even if the token asks for less. With the App at `contents: read`, the approval does not count. With no required approval, the review from code owners still on and the App's check required, the code owner's own pull request can be merged once the check is green, and a bot's needs the code owner |
| Does GitHub report who last edited a comment? | Yes. When a person edits the App's comment, the author stays the App and the editor becomes that person |

The App has `contents: write` only where its approval has to count, and no job asks for it. An optional
workflow resolves threads with the repository's own `GITHUB_TOKEN`.

The policy is created through the REST API (`POST /repos/{owner}/{repo}/actions/policies`). It must
list every event that starts the workflow, because any other event is then blocked for that file:

```json
{
  "name": "Allow pull_request_target for the reviewer",
  "enforcement": "active",
  "conditions": {
    "workflow_path": { "include": [".github/workflows/<file>.yaml"], "exclude": [] }
  },
  "rules": [
    {
      "type": "restrict_action_events",
      "parameters": { "allowed_events": ["pull_request_target", "issue_comment"] }
    }
  ]
}
```

[sandbox.md](sandbox.md) has the results for the reusable workflow.

## Sources

Ideas were adapted from these projects. No code was copied.

- [ExaDev/claude-code-action](https://github.com/ExaDev/claude-code-action): ledger, pre-review
  check, replies, resolved threads, rate-limit retry, safe self-updates, rule packs, CI results. It
  has no licence file, so its code cannot be reused.
- [ignite-corp/ai-dev-pr-review](https://github.com/ignite-corp/ai-dev-pr-review) (Apache-2.0):
  script-posted reviews, line checks, dismissed approvals, exclusions, size limit, folded findings,
  SHA pin checks.
- [iandis/claude-auto-code-review](https://github.com/iandis/claude-auto-code-review) (MIT):
  recording only completed reviews, path filters.
- [VincentPeters' workflow](https://gist.github.com/VincentPeters/493c8955880111f787da92d204f19906):
  comment format, nit limit, prompt for AI agents, focused reviews, walkthrough table.
- [claude-code-ultimate-guide](https://github.com/FlorianBruniaux/claude-code-ultimate-guide):
  evidence rule.

[cca-limits]: https://github.com/anthropics/claude-code-action/blob/main/docs/capabilities-and-limitations.md
[gh-approve]: https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository
[gh-dependabot]: https://docs.github.com/en/code-security/dependabot/troubleshooting-dependabot/troubleshooting-dependabot-on-github-actions
[credits]: https://support.claude.com/en/articles/17154008-monthly-api-credits-for-max-ultra-and-team-plans
[prt-block]: https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target
