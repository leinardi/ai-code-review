# gate

Reads the [settings](../docs/settings.md) and decides whether an event starts a review. It is the
only job that authorises, and it runs outside the review's concurrency group, so whoever is refused
has cancelled nothing.

- **Automatic reviews** need an open pull request from a branch of the same repository, from someone
  with write access or a bot in `allowed-bots`. The App itself never starts one.
- **`/review`** needs write access, also on drafts and forks. The gate answers with a comment that
  records the command, and only that record counts afterwards.
- **`/review accept <reason>`** starts no review. It is for the owner of a repository of a
  personal account, and everybody else with write access gets a reply. The gate passes it on to
  `publish`, with the digest of the summary that the owner could read.

The settings come first, because the App token depends on them. The review job gets them from here,
so that a review does not change its rules halfway. When GitHub does not give the file, the job starts
no review and fails.

With `approve` on it also looks at what the event means for the check and for the App's approvals: it
dismisses an approval that was for other code, and marks a commit that two open pull requests share.
That happens for every event, whoever caused it, because it only takes something away. It also happens
while the settings cannot be used, and the check is red then. It also names
the pull request that no longer shares its commit, for `reconcile`.

A `/review` from the App itself counts only when `reconcile` queued it.

Used by `review.yaml`; the inputs and outputs are described in [action.yaml](action.yaml). Only
`gate`, `publish`, `reconcile` and `cancelled` get the App's key. The token of the first three asks
for contents read, issues write and pull-requests write, and with `approve` on for checks write.
While the settings cannot be used, an App without that permission gets a token without it.
