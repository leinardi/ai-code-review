# The benchmark

`bench.py` runs the reviewer on fixed cases on your own computer, scores what it finds, and keeps the
transcripts. Use it before a change of the prompt, the model or the `claude-code-action` pin, and to
see what the turns of a review are spent on. It uses the Claude plan you are logged in with, so it is
no part of `make test` or CI. It needs git, jq, npm and a login of Claude Code.

```bash
tests/bench/bench.py list                              # the cases
tests/bench/bench.py run follow-up --model sonnet      # one review
tests/bench/bench.py matrix --runs 3 --prefix before   # every case three times, four at once
tests/bench/bench.py matrix --runs 3 --prefix after --repo ../other-checkout
tests/bench/bench.py compare before after
tests/bench/bench.py report after                      # the table of a matrix again
tests/bench/bench.py analyze after                     # what the turns were spent on
tests/bench/bench.py score after                       # after a change of a truth file
```

- Without `--model` and `--effort`, a run takes what a repository without settings gets. Both can be
  repeated. `PREFIX/MODEL` selects the runs of one model: `compare all/opus all/sonnet`.
- `--repo` is the checkout whose prompt, scripts and flags are measured. The cases and the scoring are
  always those next to `bench.py`.
- A run that fails, or that reaches the usage limit, has no score. It is in the column "Done" and in
  the list below the table, and never counts as a bug that was missed. After the limit, no other run
  starts.

## Results

Everything is in `AI_REVIEW_BENCH_DIR`, by default `~/.local/share/ai-code-review-bench`, and nothing
is removed from there. Each run has a folder in `runs/` with `transcript.jsonl`, `prompt.md`,
`arguments.json`, `answer.json`, `summary.md` (what GitHub would show), `result.json`, `score.json`,
`meta.json` (versions, model, status) and `work/` (the data folder and the logs of the steps). While
Claude runs, it sees the path of `AI_REVIEW_BENCH_DIR`. Set it to a neutral name if "bench" in the path
could matter to you.

## What is the same as in a workflow, and what is not

The script is the runner of the review job. It runs the commands `settings`, `start`, `bundle`,
`check-session`, `check-answer` and `publish` of `run.py`, with the fake GitHub of the unit tests
behind HTTP and a local git repository. The arguments for Claude Code come from the script in
`review/action.yaml`, and its version is the one that the pinned `claude-code-action` installs. The
verdict, and which findings block, come from the record in the published summary. A review whose
session check fails does not count.

These things differ:

- `--setting-sources user` becomes `--setting-sources project,local`. On a runner, the user's
  configuration is empty, but here it is yours. A case has no file that Claude Code could take for
  configuration. The check of the session then proves that no plugin, skill or server was loaded.
- `DISABLE_GROWTHBOOK=1`. Claude Code keeps switches that Anthropic sets from outside in your
  configuration, and a new runner has none. With them, sessions here started with one more built-in
  agent, `web-fetch`, and failed the check.
- Claude Code starts as `claude -p`, and not through the Agent SDK as in `claude-code-action`.
- The default branch never moves, and there are no related repositories.

## Cases

Each folder in `cases/` is a small repository with one pull request: `base.txtar` is the target
branch, `change.txtar` the changed files in full, and `case.json` the text of the pull request, the
planted bugs and the right verdicts. `follow-up` is in its second round: `first.txtar` was the first
push, and `first.answer` is what the reviewer is made to say about it.

A bug has the `places` where a finding about it can be, and `words`: a finding has to have one word
of every group. `text` is part of a line in that place, so that `make test` fails when the lines
move. Nothing in the files or in the text of the pull request may hint at the bug, and it has to be
one that nobody can call a matter of taste.

## Scores

- **Bugs found**: the place (three lines more or less) and the words fit.
- **Unsure**: only one of the two fits. Read the finding and decide. If it means the bug, widen the
  truth and run `score`.
- **False blockers**: findings that ask for a change and fit no bug. On a clean case, each is a wrong
  one. On another, look first: it can be a real bug that nobody planted.
- **Extra**: other findings, for a person to judge.
- **Earlier right**: findings of the first round that got the right status.

A turn is one request to the model. Tokens in include those read from the cache. Eight cases and three
runs show a large difference and no small one: one bug more or less between two runs means nothing.
