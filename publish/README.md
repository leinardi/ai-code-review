# publish

Posts the result of a review job as the App. It runs one at a time per pull request, so it can see
whether another run already posted this result and whether the pull request has moved on.

- A review goes on exactly the commit that was reviewed. If the head, the base branch or the merge
  base changed meanwhile, the result becomes a comment of its own that names the reviewed commit.
- The text comes from Claude, so mentions, HTML and hidden data in it are made harmless first. Lines
  GitHub does not accept a comment on go to the summary.
- The summary is one comment, edited after every round, with the findings of all rounds. One that
  somebody else edited is ignored and written again.
- A review is posted only when there is something to tell: new findings on the diff, an approval, or
  a request for changes when none is in force.
- What a run left unfinished is finished first, also when this run has nothing to post.
- With `approve` on, the review requests changes for blocking findings. Otherwise it approves, if the
  rules of the target branch make that safe, and never a pull request of a bot or from a fork. The
  check on the commit is set last. An approval is withdrawn when the pull request or the settings
  changed meanwhile.
- It reads the settings itself, before it starts and around everything it approves. Those of the review
  can be older.
- For a `/review accept` it writes the receipt of what the owner accepts, or says why nothing is
  accepted. Summary, approval, check and threads follow from the receipt. See
  [Acceptances](../docs/internal/wiring.md#acceptances).
- After a failed or timed-out review the summary says "Not reviewed", and the run fails.
- After a cancelled review nothing new is posted, and a `/review` stays open for the next run. The
  job [cancelled](../cancelled/README.md) takes 👀 away when it was the whole run.

The inputs and outputs are described in [action.yaml](action.yaml). Its App token is that of
[gate](../gate/README.md).
