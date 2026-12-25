# Resolving threads

By default, the conversations about findings that are fixed, withdrawn or
[accepted](approvals.md#accepting-findings) stay open until somebody resolves them. With this recipe,
a second job does that after each review and acceptance. It needs a repository where
[the setup](../setup.md) already works.

## What it adds

| Where | What |
| --- | --- |
| The App's permissions | nothing |
| The workflow | a job with `contents: write` and `pull-requests: write` |

GitHub wants `contents: write` to resolve a thread. The job uses the repository's own short-lived
`GITHUB_TOKEN` for that and not the App. It runs no model, gets no secret, and leaves alone every
thread that the App did not start.

The risk is what that token could do: it can write to the repository while the job runs. And if a rule
requires all conversations to be resolved before a merge, nobody has to look at these ones any more.

## Steps

Add this job under `jobs:` in the workflow, next to `review`, with the same commit in place of
`<commit>`:

```yaml
  # Resolves the threads whose finding was fixed, withdrawn or accepted. Holds no secret and runs no model.
  resolve:
    needs: review
    if: needs.review.outputs.resolve-threads != '[]' && needs.review.outputs.resolve-threads != ''
    permissions:
      contents: write
      pull-requests: write
    uses: leinardi/ai-code-review/.github/workflows/resolve.yaml@<commit>
    with:
      pr: ${{ needs.review.outputs.pr }}
      app-slug: ${{ needs.review.outputs.app-slug }}
      threads: ${{ needs.review.outputs.resolve-threads }}
```

Keep the two permissions as they are: a reusable workflow that asks for more than its caller grants
does not start at all.

The job is skipped after a review that has nothing to resolve. To stop using it, remove it from the
workflow.
