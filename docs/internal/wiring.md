# How the jobs work together

The reusable workflow `review.yaml` has five jobs, and `resolve.yaml` is an optional extra. No job
holds both secrets.

| Job | Holds | Does |
| --- | --- | --- |
| `gate` | the App's key | reads the settings, authorises, and records a `/review` command; passes a `/review accept` on to `publish` |
| `review` | the Claude token, a read-only `GITHUB_TOKEN` and, if set, the read-only `related-token` | runs Claude on inert files |
| `publish` | the App's key | posts the result, once, on the commit that was reviewed; accepts findings, see [Acceptances](#acceptances) |
| `cancelled` | the App's key | takes 👀 away when somebody cancels the run |
| `reconcile` | the App's key | looks at the check of a pull request again, see [Approvals](#approvals) |
| `resolve` | a `GITHUB_TOKEN` with `contents: write` | resolves the App's own review threads |

## From the pull request to a review

All of this is in `reviewer/`, and no step trusts what the one before it read from the pull request.

1. **Decide** (`start.py`): the identity, and the options of the newest open command.
2. **Fetch** (`diff.py`): the head commit and the merge base, into a bare repository outside the
   workspace. Git runs without any configuration. If the pull request changes the settings file, its
   version is checked here, before anything can end the run. See [Settings](#settings).
3. **Choose the scope** (`rounds.py`): see [Rounds](#rounds). An automatic run ends here when nothing
   is new.
4. **Measure** (`bundle.py`, `exclusions.py`): excluded files are left out, see
   [Exclusions](#exclusions), and a change that is still too large, or
   has nothing left to review, ends here with a notice. An automatic run posts that notice once, and
   a command always gets one.
5. **Look up dependencies** (`dependencies.py`): see [Dependency updates](#dependency-updates).
6. **Stage** (`staging.py`): every regular file of the head commit, as a plain file under `head/`.
   Links, submodules and very large files are left out and listed. A name that Claude Code or git
   could take for configuration gets the suffix `.inert`.
7. **Prompt** (`bundle.py`, `prompts/review.md`): only our own text and the default branch's
   review rules, from one or more files with one limit for all. What is missing or cut is a warning
   in the log and in the summary. The title, the description, the commit messages and the diff are
   files in the data folder.
8. **Run Claude** (`review/`), and compare the session with the expected one (`session.py`).
9. **Check the answer** (`contract.py`, `leaks.py`): until here it is only a file, because the log
   shows every variable of a step. It must match the schema, and it is discarded
   when it contains a token or a credential. A finding whose lines the diff does not show goes to
   the summary. What Claude says it checked is information only: the schema accepts anything there,
   and whatever has the wrong form is dropped, so it cannot fail a review.
10. **Publish** (`publish.py`, `render.py`, `text.py`): the result is the stricter one of Claude's own
   verdict and the one computed from the severities. Mentions, HTML and hidden data in Claude's text
   are made harmless. When GitHub refuses the inline comments, everything goes into the summary. See
   [The summary](#the-summary).

Claude Code repeats a request that was refused for a short rate limit by itself. When the plan has no
usage left, the summary says so, with the time it is back.

## Settings

`.ai-code-review.yaml` (`settings.py`) is read from the default branch through the API, and never
from the pull request. A caller has no other place for a setting, so nothing has to be merged.

- **The gate reads it before it makes the App token,** because the token's permissions depend on it.
  The review job gets this version as JSON. The file and that JSON are limited to 64 KB each: aliases
  and escapes can make the second one much longer, and a variable of the runner cannot be of any size.
  A job that gets nothing fails, because defaults in its place could be other settings.
- **YAML** is read with the runner's `yq`, since Python has nothing for it. The version of a pull
  request is untrusted, so `yq` has limits on time, memory and output, and no token.
- **`approve` has three states.** `on` and `off` are clear. With a mistake anywhere in the file, or
  without the file from GitHub, it is `blocked`, unless the file clearly says `false`: outdated
  approvals are dismissed and the check goes red, but nothing is approved. So the right to take
  something back does not depend on a file that can be read. An App without the permission for checks
  gets a token without it then, and sets none.
- **The newest state decides.** A review can take long, and the file can change meanwhile. So `publish`
  and `reconcile` read it themselves, before and after each approval and each green check, and
  compare it with what the review had. `checks._turn_green()` is the only place that sets a green
  check.
- **The basis of a round** is a hash of the settings that decide what is left out. A round counts for
  an approval, or as the version to compare with, only while that is the same. Under other settings
  something can have been left out that would never show up as new. A round with a mistake in its
  settings never counts for an approval.
- **A failed read is no decision.** It turns an existing check red, but makes no new one, because a
  repository without approvals wants none. The next read that works clears it, also in an older run.
  When that is a gate that starts no review, it has `reconcile` do so, or sets the check to "Not
  reviewed yet" when the last review does not count. A broken file is broken for everybody.
- **Changed settings start nothing.** A result from before stays until the next run of its pull
  request. To take it back, every push to the default branch would need a job with the App's key, and
  every open pull request a new review.
- **A pull request that breaks the file** is refused like a wrong pin, whatever Claude says.
  `check-settings` does the same in CI, which also covers the pull request that adds the file.

## States of a round

Three decisions follow each other, and each one can end the run:

1. **`gate`** looks at what the event means for older results, see [below](#events), and starts a
   review or none.
2. **`start.plan()`** gives the plan its status: `run`, `skip` (nothing to do), `skipped` (the
   settings want no review, or the App has asked for one of a draft) or `moved` (a fork's commit is
   not the newest one).
3. **`run_bundle`** gives its own: `review`, `exempt`, `unchanged`, `paused`, `too-large` or
   `nothing`. The first two are rounds.

`publish` finishes what an earlier run has left, and then asks first whether this run is late. In
the table, version A had a round and the run is about version B. `tests/unit/test_states.py` plays
each row, with approvals on and off. The check and the verdicts are there only with approvals on.
Then approvals that are not for the version of now are dismissed in every row, unless the pull
request is closed.

| State | Comes from | Summary | Verdict | Check | Reaction | Ledger |
| --- | --- | --- | --- | --- | --- | --- |
| **clean** | `review` without findings | ready to merge | approval | green | 👍 | a new round |
| **remarks** | `review` with findings that do not block | ready to merge, with remarks | approval | green | 😕 | a new round |
| **changes** | `review` with findings that block, or a refusal | changes needed | request for changes | red | 👎 | a new round |
| **exempt** | `exempt`: nothing but files that need no review | ready to merge | approval | green | 👍 | a new round |
| **outdated** | a `review` of B, and the pull request has C by now | as it was; the review is a comment of its own | none | yellow, if C had none | as it was | as it was |
| **unchanged** | `unchanged` | the result of A | the approval again | that of A's result | that of A's result | B is the reviewed version |
| **paused** | `paused` | "Paused" above the result of A | none | red, "Paused" | none | as it was |
| **too large** | `too-large` | "Not reviewed" above the result of A | none | red | none | as it was |
| **nothing to review** | `nothing` | "Nothing to review" above the result of A | none | red | none | as it was |
| **failed** | the review job failed | "Not reviewed" and B above the result of A | none | red | none | as it was |
| **failed before its plan** | the same, and nobody knows the version | "Not reviewed" above the result of A; nothing after an automatic run when the version of now is reviewed | none | red, or that of the last result | none, or that of the last result | as it was |
| **skipped** | `skipped` | as it was | none | red with the reason, or yellow when it is gone | none | as it was |
| **already reviewed** | `skip`, back at A | the result of A, without a notice about another version | the one of A stays | that of A's result | that of A's result | as it was |
| **draft again** | `skip` | as it was | none | not touched | as it was | as it was |
| **closed** | `skip` | as it was | as it was | not touched | as it was | as it was |
| **fork without a command** | `skip` | as it was | none | not touched | as it was | as it was |
| **served command** | `skip`, at A | as it was | the one of A stays | that of A's result | that of A's result | as it was |
| **fork moved on** | `moved` | "Not reviewed", unless it says something about the newer commit | none | yellow, if the newer commit had none | as it was | as it was |
| **cancelled** | the review job was cancelled | as it was | none | not touched | as it was; 👀 goes when it was the whole run | as it was |
| **interrupted** | the run ended after posting, and the next one finishes the round | the result | the one that is posted | that of the result | that of the result | a new round |
| **accepted** | `/review accept` at A | ready to merge, with accepted findings | approval | green | 😕 | as it was; the receipt says it |
| **settings blocked** | a `review`, while the settings cannot be used | the result, with the reason | none | red | that of the result | a new round, which no approval builds on |
| **late, after the newer run** | a failed run of B, after the one of C | that of C | that of C | that of C | that of C | that of C |
| **late, before the newer run** | the same, the other way round | that of C | that of C | that of C | that of C | that of C |

Yellow is `in_progress`. "Not touched" means that the run makes no check for B, and leaves one with
a result as it is. But a check that is green, or says "Publishing the review" or "The settings
cannot be used", does not outlive a run that finds no valid review: it turns yellow
(`checks._take_back()`). Closed pull requests are the exception, and so is a cancelled run, which
looks at the check only when it has finished a round or the last result is "changes needed".

The last two rows stand for every late run that has no review to publish, and for one that is
outdated or was moved on. `tests/unit/test_late.py` plays each kind against a newer run that is
reviewed, paused, skipped or failed, and against none, in both orders.

Some things are marks and not states, because they go with any result: `short`, `cut` and `blind` in
the ledger say that findings are missing (see [When it does not fit](#when-it-does-not-fit)), and a
round is `pending` until the summary is finished (see [Interrupted rounds](#interrupted-rounds)).

### Events

What happens to a state without a review of its own. The reasons are in [Approvals](#approvals) and
[Settings](#settings).

| Event | Verdict and check | What comes next |
| --- | --- | --- |
| opened, reopened, a push or another target branch | the gate dismisses an approval that is not for the version of now, and a green check without a valid review turns yellow | a review, unless the gate refuses it: a fork, a bot that is not allowed, or a draft after it was opened |
| marked ready, or a reason to skip it is gone | as they were | a review, unless the gate refuses it |
| closed, or a push or another target branch, while a second pull request has the same code | the check of the one that is left is still red | `reconcile` for that one: it finishes a round that was interrupted, sets the check from the last one, or queues a `/review` |
| any event of a pull request, with settings that cannot be used | an outdated approval is dismissed, and the check is red | whatever the event starts, without an approval |
| any event of a pull request that starts no review, when the settings can be used again | the check about them turns yellow, or `reconcile` sets it when the last review counts | nothing |
| `/review` | as they were | a review, also of a draft, a fork, a skipped or a paused version |
| `/review accept` | those of the row "accepted", or as they were with a reply | nothing |
| the settings are changed | as they were | nothing until the next event |

## Skipping and pausing

- **A person's `/review` comes first,** whichever event started the job: an automatic run may just have
  cancelled the one of that command. Then a version that is reviewed needs nothing. Only then a label
  or a title skips it (`start.plan()`, status `skipped`).
- **A draft** gets no automatic review after the one when it is opened, and none on the App's own
  `/review`. Only a person can ask for one.
- **`publish` looks at the pull request again** before it sets the check of a skipped version.
  Another review can have finished while it waited, and that result counts, or the reason can be
  gone. See [States of a round](#states-of-a-round).
- **The pause** (`review.pause-after`) is decided in `run_bundle`, after "unchanged", so a rebase
  without news still gets its approval back. Without the summary, it still counts the rounds that
  have a posted review or a receipt (`ledger.is_paused()`).
- **A `/review` that the App has queued itself** is no wish of a person and overrides none of these.
  Its record says `own`. It is closed with the reason then, and `reconcile` does not queue one at
  all. It does have the fivefold size limit of a command, on purpose: it asks again for a review
  that the pull request already had or was to get.

## Exclusions

- **Patterns** of the settings are pathspecs of git, as they are. That is why `!` takes away a whole
  default and nothing narrower: git has no order in which a later pattern wins.
- **Generated files:** the settings step reads `.gitattributes` of the default branch, under the same
  rules as the settings, and passes on the lines about `linguist-generated`. The review job writes them
  to a repository of their own and asks `git check-attr`. The names it finds go to git as literal
  pathspecs, in order and at most 1,000, because a command line has a limit.
- **A pathspec is a folder too.** Git leaves out everything below a path that is equal to it. A pull
  request could turn an excluded file into a folder, or name a folder exactly like a pattern. So a
  pattern or name with a changed path below it does not count in that run.
- **What comes back needs a full review.** `since/` shows only what has changed after the last round.
  A file that was left out then and is not now would never show up. The same settings can lead to
  that: with more than 1,000 generated files, a new one pushes another one out. So `run_bundle` works
  out what the last round has left out, from that round's own merge base and head. This is decided
  before "unchanged" is.
- **No review needed** (`approve: true` on an entry): when every file matches, under its old name too,
  and nothing speaks for a review (`_is_exempt()`), the status is `exempt`. `publish` makes a normal
  round of it, with an answer from `render.py`, so everything that protects an approval applies.
- **When something does speak for one,** these files are not left out this time. Otherwise the pull
  request would end at "Nothing to review", and even `/review` could not help it. The next round takes
  for granted that they were left out, and is a full one if it has to show them.

## Rounds

- **The ledger** (`ledger.py`) is hidden data in the summary, with the findings of all rounds: `r2.1`
  is the first new one of round 2. It also has the last reviewed identity and the last result. New
  findings and results come only from a review of the current code. A skipped version moves the
  reviewed identity on, and a notice adds the command it has served.
- **What is new** (`diff.replay`): the last reviewed version is moved to today's merge base with `git
  merge-tree`, and the new head is compared with that tree. So code that only came in with a rebase
  or an "Update branch" is not in the difference. If the two are equal, or differ
  only in excluded files that are no lock files, an automatic run stops and the ledger moves on to
  the new commit. For lock files see [Dependency updates](#dependency-updates).
- **Nothing is cut out of a diff.** Claude's Read tool cuts long lines, so `bundle._pieces()`
  splits those of more than 1,500 characters, and each piece says which one it is. For the size limit
  such a line counts as if it were wrapped at 100 characters (`diff.size()`). Without that, code far
  to the right would be approved unseen. Only an unchanged line is shortened, and says so.
- **What could not be seen** is found by scripts (`bundle.with_gaps()`), not left to Claude. A
  changed file that Claude cannot read, a binary or a submodule, changes the headline of a clean
  result. Gaps next to the change, in lock files or release notes, are only listed. Neither blocks:
  many updates of dependencies would get stuck.
- **Full again:** another base branch, a rebase over changes in the same place, a commit GitHub no
  longer has, or a ledger that is missing or was edited.
- **Every open finding is accounted for** as fixed, withdrawn or open. One the answer leaves out stays
  open, and so does one with two different answers. Open findings count for the result.
- **A new finding in code the last round has seen** counts for the result only when it is critical or
  high.
- **An answer has at most 50 findings.** `contract.parse()` keeps those that block before all
  others, so that no number of remarks pushes one out. When there are more than 50 that block, the
  record gets the mark `cut`, see [When it does not fit](#when-it-does-not-fit).
- **Threads:** each inline comment carries its finding's ID in hidden data. That is how replies are
  found, and which threads `resolve.yaml` gets. In later rounds, low findings and nits are only in
  the summary.
- **Older reviews** are hidden as outdated after a round or a repeated approval, so that the newest
  one stands out. An older one stays while one of its threads is not resolved, because GitHub folds
  the threads away with their review. The thread of a finding that is closed or accepted does not
  count, since `resolve.yaml` resolves it only afterwards. If hiding fails, there is only a warning
  in the log.

A push with an identical diff can still break the pull request, because something it uses changed.
Skipping therefore says "no new review", never "approved". The ledger has both: `reviewed` is the
newest version that needs no other review, and `checked` the one the result is about, looked at
together with the state of the target branch. Only `checked` carries an approval. A round that builds
on a skipped version leaves it empty, so the first review after approvals are switched on is full.

## The summary

One comment (`summary.py`, `render.py`), drawn from the ledger alone. So a skipped version, a notice
or a run that repairs an older one can draw it again without Claude's answer.

- **A review** is posted for new findings on the diff, for an approval, for a request for changes when
  none is in force, and for a round that overflows or loses blockers. Otherwise only the summary
  changes. Its text is one line, such as "LGTM ✅" or "2 new findings" with a link to the summary:
  without one, GitHub shows an empty row to whoever is signed in.
- **Old verdicts** do not wait for a review: when a round can give no approval, the App's older
  verdicts are dismissed before the summary is written. A request for changes stays when this round
  asks for changes too, or has lost blockers.
- **Which comment it is:** the App's own one that nobody edited. Otherwise the ID in the newest
  trusted review, if that comment is still there and is the App's; its content is not trusted.
  Otherwise a new one. A marker in an edited comment counts for nothing: a person could copy it into
  the record of a `/review`. When somebody edits a summary that no review names, a second one
  appears.
- **A notice**, such as "Not reviewed", gets the headline, and what the last review said follows
  under it. The next review removes it, and so does an automatic run that finds the pull request
  back at the version that was reviewed last, unless the notice is about that one. A run that fails
  before its plan cannot know which commit it was about, so its notice names none and always goes
  with such a run. An automatic one writes no notice at all when the current version has a valid
  review.
- **The reaction** follows the last round. A run without a result of its own, such as a failed
  `/review` on a reviewed version, shows it again (`publish._last_result()`).

### Interrupted rounds

A run that finds a posted review of the same version does not review it again. So the findings have
to be stored before, and the last finished round must not get lost until then:

1. The summary is written, and the new round is **pending**. The record has both rounds: all findings
   with their text, and the number, versions and result of the old one (`before`). If that does not
   fit, it keeps the old record as it is, with a short note about the new round (`next`).
2. The review is posted. It names the round and the summary's ID.
3. The summary is written with the links to the new conversations, and no longer pending.

A round without a review does only the last step. If a run ends in between, `ledger.read()` looks for
the review of the pending round:

| The review | `before` | `next` |
| --- | --- | --- |
| is there | the round counts | it counts, but its findings are not known: the next review is full, and if it asked for changes, blockers are lost |
| is not there | the round never happened, and what it closed is open again | the old record counts |

Every publish and reconcile job finishes such a round first (`publish._recovered()`), also after a
cancelled review. A posted review does not prove that its approval still holds, so with `approve` on
the job always starts by dismissing the approvals that are not for the pull request as it is now.

### When it does not fit

A comment can have 65,536 characters. The record of a new round gets 40,000 of them and the text what
is left, so a link more never costs a finding. The text leaves out the prompt for agents first, then
the texts of closed and of open findings. The record drops the texts of closed findings, then
those of findings with a conversation, and then the others one by one, the worst at the end. The
summary says how many have only their title. What was checked and the closed findings follow. Only
after that it loses open ones:

- **Short:** every finding that blocks is still there, with its title and place, and the others are
  gone. The next review is full and has to account for each of them, so a clean answer alone clears
  nothing. An automatic run on the same version starts no review, because it would only end like that
  again.
- **Cut** (`is_cut`): Claude had more findings that block than an answer may have. The result is
  "Changes needed", and the next review is full. Only a full review that was published ends this
  mark and the one before. An incremental round, which can have started before the mark was there,
  carries them on.
- **Blockers lost** (`is_blind`): not even those fit, or they went with an interrupted round. From
  then on the result is always "Changes needed": the App never approves this pull request again, takes
  its approvals back and leaves the check red. A person has to decide, or open a new pull request.

Anyone with write access can edit or delete the summary. A review can be edited but not deleted,
so the reviews have the marks for short and for lost blockers in their hidden data as well. A
review of a round that is only announced in the summary (`next`) has one more, `provisional`,
until the findings are written down. Blockers also count as lost in two more cases, and otherwise
an edited or deleted summary only leads to a full review:

- A review that is short or provisional asked for changes, and no trusted record is as new.
- There is no trusted summary, and somebody has edited a review of the App.

## Approvals

All of this is only there with `approve` on. While it is `blocked`, only what takes something back is
left, see [Settings](#settings).

- **When** (`approval.py`): the rules of the target branch are read each time. Without the three
  that [the recipe](../recipes/approvals.md) names, there is no approval, and the summary says which
  one is missing. The App's older approvals are dismissed then. The same goes for bots and forks.
- **Requests for changes** need no rules, because they can only stop a merge. The next round without
  blocking findings approves or, where it may not, dismisses the request. There is none while the
  settings are unusable or have changed since the review started: then only the check blocks.
- **The check** (`checks.py`) is `ai-code-review (<branch>)` on the head commit. It says that this
  commit, merged into this branch, was reviewed without blocking findings. A new commit starts
  without it, and with the up-to-date rule the reviewed commit contains the target branch's newest
  code. The App finds its own number, which the rules use, in its own check run: a private App cannot
  be looked up by name. So the check has to exist before the approval, and says "Publishing the
  review" until the result is posted.
- **Red is for a result,** such as blocking findings, a failed review, settings that cannot be
  used, or a pull request that is skipped. What only lacks a review is `in_progress`: GitHub shows
  it in yellow, and it does not satisfy a required check either. A run that crashes there leaves it
  yellow until the next one. A finished check run keeps its conclusion when its status is set back,
  so `checks.report()` makes a new one then, and GitHub counts only the newest.
- **Order:** the summary, the review with its verdict, a second look at the identity and the
  settings, the summary with its links, and then the check. After it turned green, the duplicates, the
  identity and the settings are looked at once more.
- **A new state of the target branch** needs a look, even when the pull request's own diff is the
  same. The round is incremental, and `base/` has what the target branch gained. If that is more than
  `max-changed-lines`, the review is full. A finding in old code is not late in such a round.
- **The approval is given again without Claude** only for the same base branch, the same merge base
  and an identical diff, excluded files included: an amended message, or a retarget and back.
- **Outdated approvals:** GitHub keeps one after a retarget, and when the diff stays the same. The gate
  dismisses it on the event, if it is not for the pull request as it is now. It also takes back a
  green check that a commit or target still has from before, unless the last review was about it.
- **Two pull requests with the same head and target** share the check, which is then red. When one is
  closed, retargeted or pushed to, the gate names the one that is left, and `reconcile` settles it in
  that one's publish group: from its own ledger and approval, or with a new review. For that the App
  comments `/review`, but only when the person behind the event may start a review. Otherwise, and on
  a fork, it asks for one.

## Acceptances

`/review accept <reason>` closes what the last review has found without Claude. The gate
authorises it and sets the output `accept`, while `run` stays false. So the review job is skipped,
and `publish.accept()` does the rest, one at a time with every other publish job of the pull
request.

- **The receipt** (`acceptance.py`) is a comment of the App with the reason, who, the round and
  each finding. It is the only source, and nothing copies it: the ledger keeps the findings as
  open and the result as it was. `ledger.read()` puts the trusted receipts over the record and
  computes the effective result, which everything else uses. Without the receipt, or with one that
  somebody has edited, the findings are open again, and the next run turns the check red and
  dismisses the approval. An older version of the action also finds them open.
- **It matches only what it was written for:** the ID, the path and the title of a finding. The
  rounds of receipts count for the number of the next round, so no ID comes back when a summary is
  deleted.
- **Who** is checked twice. The gate compares the account ID of the commenter with the owner in
  the event. Right before the receipt is written, publish asks GitHub again, because an event can
  wait, or be sent again, while the repository goes to somebody else. Without an answer, nothing
  is accepted.
- **What the owner has read:** the summary's hidden data has `view`, a digest of the state it
  shows: the record, the receipts, the open findings and the result. The flag `whole` is next to
  it, and only when Claude's text and every open finding are visible. The gate passes the digest
  on, from the summary as it is, but not without `whole`, and not when the summary was updated in
  the same second as the comment or later. Publish compares it with the state of now. When they
  differ, or when the last round is not about the pull request and settings as they are, nothing
  is accepted. The summary is written anew where it is behind, and the owner repeats the command.
- **Claude's own request for changes** can come without a finding that explains it. The record
  then has the mark `asks`. A receipt covers the request of its own round only, so that in a later
  round it blocks again. Its only reason is Claude's text, so the summary keeps all of it, and
  cannot be accepted where that has no room. When two reviews of the same code overlap and one is
  accepted, the other becomes a round of its own.
- **Not for the owner to accept** are wrong pins and mistakes in the settings: the findings are
  accepted, and the result stays "Changes needed". While findings are missing in the record
  (short, cut or lost), nothing is accepted at all.
- **Order:** the App's 🚀 on the command, the receipt, the summary, the approval or the end of the
  request for changes, the check, the reaction. A run that somebody starts again
  (`GITHUB_RUN_ATTEMPT`) finds the receipt and only does what comes after it. Without a receipt it
  accepts nothing, and the reply asks for a new comment: everybody with write access can start a
  run again, and the digest cannot tell that the owner has changed their mind. The 🚀 says the
  same about a command that had a receipt, and nobody but the App can take its reaction away.
- **Claude** gets the accepted findings with their reasons as data, under `accepted` in
  `earlier.json`, and the prompt has a section about them. Both are there only when something is
  accepted. A full review has no `since/`, so there Claude has to compare the finding with the
  code to see whether it became worse.
- **Their conversations** are in the `resolve-threads` output, like those of fixed findings.

## Dependency updates

- **What is updated** comes from the commit messages: Dependabot names each dependency, both versions
  and its repository there, in the same form for every ecosystem. An action that a person updates is
  known from its pin in the diff.
- **Release notes** are the GitHub releases after the old version, up to the new one. In a repository
  with several packages, the tags have to name this one. Without any, the changelog that Dependabot
  links to is cut to the same range. Only GitHub's API is asked, with the job's read-only token, which
  sees public repositories and this one. Some repositories only package another project, such as
  `shellcheck-py`. Those in `PACKAGED` (`dependencies.py`) get the notes of that project.
- **Pinned actions:** the commit is compared with the tag in the comment. A tag with three numbers
  that is another commit is shown above the findings and requests changes, whatever Claude says. A
  shorter tag can move, so that is only told to Claude. What could not be compared is listed in the
  summary.
- **Lock files** are left out of reviews, but a bot's pull request that updates dependencies is
  reviewed even if nothing else changes, and a new version in one is a new round.
- **What changes in a lock file** (`locks.py`) is in `locks/`, to look up versions. The files are known
  by name, and up to 200,000 bytes of their patches are read, as a stream. A push that changes
  nothing else is a new round too, whoever it comes from.
- **A new version can break code that nobody touched.** Such a finding belongs on the line that brings
  the version, which is new in this round, so it is not late. In a lock file that is exactly a line
  that was added or removed. Everything else in old code is late as before.
- Nothing here can fail a review: what cannot be read is listed as such, and the time, the number of
  repositories and the length of the notes are limited.

## Related repositories

- **The list** is `related` in the [settings](#settings). An entry that makes no sense is left out,
  and the problem gives its number and not its name.
- **Access:** the job's own token first, which sees public repositories. For the rest there is the
  optional secret `related-token`, a fine-grained token that can only read. It is not the App's key:
  that would be in the same job as the Claude token, and the public App would have to be installed on
  private repositories, where its key could write.
- **Private or not** is asked on every run. Unless the reviewed repository is private too, or
  `allow-private-related` is on, a private one is left out.
- **A copy** is fetched from git without history and staged like the pull request: plain files under
  harmless names. Each has a time limit, and all eager ones together have another. What is left then
  can still be fetched on demand.
- **The fetch tool** is a small MCP server (`reviewer/fetcher.py`) that Claude Code starts. It takes
  one of the names that were fixed before, and writes a copy into the data folder. It exists whenever
  a related repository can be read, because an eager copy is not the version in use either. Its token
  is in a file Claude cannot read, and `isolation-test` runs a second time with it.
- **A version** is a tag, fetched as `refs/tags/<version>` and nothing else. So a hash, a branch, a
  pull request or a refspec is refused, and with them every commit of a fork. It has a folder of its
  own, `related/<owner>/<name>@<tag>`, and the answer names its commit. When the caller gives the hash
  that is pinned, the tool compares it on every request, also with a copy it made before, and returns
  no mismatched one. The reviewer finds the pins itself, because each ecosystem writes them in
  another way.
- **What floats** is decided by the script, because it affects the result: a tag with one or two
  numbers of up to three digits at its end (`v1`, `name-v1.2`), `latest`, `stable` and `nightly`. Every
  other tag is fixed, and so is one that was compared with a hash.
- **What the tool may cost** (`related.Budget`): ten versions, failures included; 180 seconds, but at
  most a quarter of the review's time and nothing in its last quarter; 1 GiB on the disk at the peak,
  with the copies that stay, git's objects and the files being written. Git can only be limited per
  file, so a fetch has to stay in one pack: with its two index files, it can use three quarters of
  what is left. Git's objects are deleted after each copy, and a failed attempt leaves nothing.
- **`Depends-On`** is read when the review starts. It is context and no gate: the copy is made at the
  head of the open pull request instead of the default branch, with a list of the files that it
  changes. The version in use is checked as well: what is missing in a fixed one is a finding on the
  pin, and what is missing in a floating one is a warning (`needs_release`). The summary also shows
  a warning while the other pull request is not merged, which changes neither the result nor the
  check. The name is looked up in the list only, so a pull request cannot make the job read another
  repository. The warning is written as code, so that GitHub links nothing.

## Order and cancellation

GitHub can deliver events late, and a newer run in a concurrency group cancels the older one. These
rules keep the result right anyway:

- **The gate is in no shared group.** Whoever is refused has cancelled nothing. Runs for the same
  `/review` comment wait for each other, so a re-run finds the first one's record.
- **An automatic review ignores the commit in its event.** It takes the pull request as it is when
  the review job starts. A late run for an old push may cancel the review of a newer one, and then
  reviews the newest commit itself.
- **A review has an identity:** head commit, base branch and merge base. Publish compares it with
  the pull request right before posting. Code that was already reviewed under the same identity is
  skipped, but only by automatic runs.
- **A late run does not speak for a newer version** (`publish._is_late()`). Without a review to
  publish, it leaves the summary and the ledger alone, and closes its command with the reason. A
  person's answer stays unfolded when neither the summary nor a waiting `/review` speaks for the
  newer version, because a push to a draft or a fork starts no review. A review becomes a comment of
  its own. Of the newer version it only starts the check, as "Not reviewed yet", when there is none.
  A plan without an identity is never late: such a run can still have a notice to remove. Only a
  command for an older commit of a fork is answered in the summary, when that says nothing about the
  newer one yet.
- **A closed pull request without its target branch** has nothing left to compare: deleting the
  branch closes it. `identity.of()` raises `Gone` for that and for nothing else, and the jobs end
  quietly. Only `claude-code-action` still fails when the branch goes in the seconds before Claude
  starts, because it fetches it. One that is closed while its review runs, and still has the branch,
  gets that review as usual, and its approval.
- **Publishing is one at a time per pull request**, with `queue: max` so that no waiting job is
  dropped. An acceptance waits there too. It cancels no running review, whose new findings then
  block.
- **A cancellation by hand** is one of the whole run, and starts the job `cancelled` when `publish`
  has ended. A newer review cancels only the job `review`, through its concurrency group, and 👀 is
  then that one's. The order of the gates would not tell whose it is. `publish` has `always()`, so a
  review that was finished before the cancellation, or an acceptance, is still published. That way
  it always gets to the look after a check turned green. A cancelled `/review` stays open, and the
  next run serves it.
- **A fork's `/review` is bound to the commit the gate saw**, and has a concurrency group of its
  own.

## What is stored on the pull request

There is no other storage. The App ends its comments and reviews with one HTML comment that holds
JSON (`reviewer/notes.py`). It counts only when the App wrote the text **and** nobody else edited it
last.

- **A command's record** is the App's answer to `/review`: the comment's ID, the options, the commit
  for a fork, and whether it is still open. The `/review` comment itself is never read again. The
  newest open record decides the options of the next review, whichever event starts it. The record
  is closed after the result is posted, or with the reason when there will be none.
- **A result** holds its identity, the command it answers and the outcome: `reviewed`, `reused` (the
  approval given again) or `outdated` (posted as a comment because the pull request had moved on). It
  is on a review or on such a comment. A review also names the summary, and one that is `reviewed` its
  round and result.
- **The ledger** is in the summary. It names the command its round or notice has served. Next to it
  are `view` and `whole`, which an acceptance needs.
- **A receipt** has what the owner accepted, see [Acceptances](#acceptances). The App's 🚀 on the
  comment with the command says that its receipt was about to be written.

A command that has a result, in either of them, is done, even when the run ended before closing its
record: the next run closes it.

## Sandbox tests

`review.yaml` has an input, `sandbox-faults`, that slows a job down or makes it fail. In
[ai-code-review-sandbox](https://github.com/leinardi/ai-code-review-sandbox) the caller takes it from
the repository variable `REVIEW_FAULTS`. Values can be combined, and real repositories leave the
input out. A test with other settings needs a commit to the sandbox's default branch.

| Value | Effect |
| --- | --- |
| `gate-delay` | the gate waits 100 seconds after authorising |
| `review-delay` | the review waits 120 seconds before Claude |
| `review-fail` | the review job fails |
| `publish-delay` | publish waits 60 seconds inside its group |
| `publish-stop` | publish ends after posting, before it closes the record |

### Review results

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

### Summary results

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

### Prompt comparison

Run on 2026-12-24 with Sonnet, on the same code with the instructions of v0.5.0 and with the ones that
came after it. One run each, two for the mirror, so this only shows that nothing got worse.

| Case | v0.5.0 | New instructions |
| --- | --- | --- |
| Eight planted bugs: a race, a marker that stays after an error, no time limit, a write that is no longer atomic, a check that got lost, a test that mocks what it tests, two wrong results | all found, 41 seconds | all found, 44 seconds |
| A mirror with four subtle bugs, in a repository that sets a time limit for every connection elsewhere | all found twice, no false one about the limit, 33 and 35 seconds | the same, 41 and 40 seconds |
| A clean change | no findings, 23 seconds | no findings, and four problems named that it looked for, 30 seconds |
| A pull request into a branch that differs from the default branch in the same file | no findings | no invented regression; one low finding, which is right |
| That one, after a rebase over a change of the target branch that breaks it | found | found |

### Round results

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

### Approval results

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

### Dependency results

Run on 2026-12-23 with Sonnet.

| Case | Result |
| --- | --- |
| `actions/checkout` 6.0.0 to 7.0.1, in a workflow that checks out forks on `pull_request_target` | one high finding: 7.0.0 refuses that; would request changes |
| The same update from Dependabot, in a workflow that does not | the breaking change is named, with the reason why it does not matter there; would approve |
| An action pinned to the commit of 6.0.0, with `v7.0.1` in the comment | shown by the script and found by Claude; would request changes |
| A Dependabot update in `Cargo.lock` alone | reviewed by its release notes; would approve |

The release notes were also collected for nine real pull requests of Dependabot in other repositories,
with GitHub Actions, pre-commit hooks, Cargo, npm, uv and Docker.

### Related repository results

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

### Wiring results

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
| The same head, retargeted to another branch | reviewed again |
| A draft: opened, pushed to, marked ready | reviewed, skipped, reviewed |
| A Dependabot pull request | reviewed, also by `claude-code-action`'s own access check |
| A pull request from a fork | skipped; reviewed after `/review` from someone with write access |
| Two `/review` commands for two commits of a fork, the first one's gate slow | the second review is not cancelled; the first command is answered with "Not reviewed", without asking for another |
| A push to the fork during its review | a comment that names the reviewed commit and asks for a new `/review` |
| `resolve.yaml`, with the App at `contents: read` | resolves a thread the App started |
| A caller without the `resolve` job, granting read access only | starts and reviews |

### Settings results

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

### Acceptance results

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
