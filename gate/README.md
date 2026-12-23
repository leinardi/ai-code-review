# gate

Decides whether an event starts a review. It is the only job that authorises, and it runs outside
the review's concurrency group, so whoever is refused has cancelled nothing.

- **Automatic reviews** need an open pull request from a branch of the same repository, from someone
  with write access or a bot in `allowed-bots`. The App itself never starts one.
- **`/review`** needs write access, also on drafts and forks. The gate answers with a comment that
  records the command, and only that record counts afterwards.

Used by `review.yaml`; the inputs and outputs are described in [action.yaml](action.yaml). It is the
only action besides `publish` that gets the App's key, and its token asks for contents read, issues
write and pull-requests write.
