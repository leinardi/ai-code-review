# reconcile

Looks at the check `ai-code-review (<branch>)` of one pull request again. GitHub ties a check to a
commit, so two pull requests with the same head and target share it, and it stays red. When one of
them is closed, retargeted or gets a new push, this runs for the other one:

- A round that an earlier run left unfinished is finished first.
- With a valid review of its own, the check is set from that, without calling Claude.
- Otherwise the App queues a new review, if whoever caused the event may start one. For a fork, or for
  anybody else, it asks for a `/review`.

Used by `review.yaml` when `approve` is on. It reads the settings itself, as
[publish](../publish/README.md) does, and does nothing when approvals are off by then. Its App token
is that of [gate](../gate/README.md).
