# publish

Posts the result of a review job as the App. It runs one at a time per pull request, so it can see
whether another run already posted this result and whether the pull request has moved on.

- A review goes on exactly the commit that was reviewed. If the head, the base branch or the merge
  base changed meanwhile, the result becomes a plain comment that names the reviewed commit.
- The text comes from Claude, so mentions, HTML and hidden data in it are made harmless first. Lines
  GitHub does not accept a comment on go to the summary.
- The findings of all rounds are kept in one comment. A record that somebody else edited is ignored.
- Older reviews are hidden as outdated, unless one still waits for a change it asked for.
- With `approve` on, the review approves or requests changes, if the rules of the target branch make
  that safe. The check on the commit is set last. An approval is withdrawn when the pull request
  changed meanwhile.
- A failed or timed-out review becomes a "Not reviewed" comment, and the run fails.
- After a cancellation nothing is posted, and a `/review` stays open for the next run.

The inputs and outputs are described in [action.yaml](action.yaml). Its App token asks for contents
read, issues write and pull-requests write, and with `approve` on for checks write.
