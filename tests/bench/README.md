# The benchmark

`bench.py` runs the reviewer on fixed cases on your own computer, scores what it finds, and keeps
the transcripts. Use it before a change of the prompt, the model or the `claude-code-action` pin,
and to see what the turns of a review are spent on. It uses the Claude plan you are logged in with,
so it is no part of `make test` or CI. It needs git, jq, npm and a login of Claude Code.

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

`make bench-quick` reviews five small cases once, for a look before a release. It shows that reviews
still work, and nothing finer: one run of each case cannot tell a small difference from chance. Compare
two versions with `matrix` and `compare`. `BENCH_ARGS="--prefix NAME"` names the runs.

- Without `--model` and `--effort`, a run takes what a repository without settings gets. Both can be
  repeated. `PREFIX/MODEL` selects the runs of one model: `compare all/opus all/sonnet`.
- `--repo` is the checkout whose prompt, scripts and flags are measured. The cases and the scoring
  are always those next to `bench.py`.
- A run that fails, or that reaches the usage limit, has no score. It is in the column "Done" and in
  the list below the table, and never counts as a bug that was missed. After the limit, no other run
  starts.

## Results

Everything is in `AI_REVIEW_BENCH_DIR`, by default `~/.local/share/ai-code-review-bench`, and
nothing is removed from there. Each run has a folder in `runs/` with `transcript.jsonl`,
`prompt.md`, `arguments.json`, `answer.json`, `summary.md` (what GitHub would show), `result.json`,
`score.json`, `meta.json` (versions, model, status) and `work/` (the data folder and the logs of the
steps). While Claude runs, `work/` is a folder such as `/tmp/runner-x3k9d2ab`, because Claude sees
its path. Neither the paths nor the prompt name the benchmark or the case.

## What is the same as in a workflow, and what is not

The script is the runner of the review job. It runs the commands `settings`, `start`, `bundle`,
`check-session`, `check-answer` and `publish` of `run.py`, and `gate` for an acceptance, with the
fake GitHub of the unit tests behind HTTP and a local git repository. The arguments for Claude
Code come from the script in `review/action.yaml`, and its version is the one that the pinned
`claude-code-action` installs. The verdict, and which findings block, come from the record in the
published summary. A review whose session check fails does not count.

These things differ:

- `--setting-sources user` becomes `--setting-sources project,local`. On a runner, the user's
  configuration is empty, but here it is yours. The `history-` cases have files that
  Claude Code knows, such as `AGENTS.md`. With `--restricted` it loads none of them, as on a runner,
  and the check of the session proves that no plugin, skill or server was loaded.
- `DISABLE_GROWTHBOOK=1`. Anthropic can switch parts of Claude Code on and off from outside, and
  Claude Code keeps these switches in your configuration. Without them, two measurements have the
  same conditions, also when a switch changes in between. A new runner starts without them too.
- Claude Code starts as `claude -p`, and not through the Agent SDK as in `claude-code-action`.
- The default branch never moves, and there are no related repositories. Claude Code tells the model
  the last commits of the workspace. Here that is one, "Initial version".

## Cases

Each folder in `cases/` is a small repository with one pull request: `base.txtar` is the target
branch, `change.txtar` the changed files in full, and `case.json` the text of the pull request, the
planted bugs and the right verdicts. `follow-up` is in its second round: `first.txtar` was the first
push, and `first.answer` is what the reviewer is made to say about it.

The three `accepted-` cases are in their second round too. With `first.accept`, the owner accepts what
the first round has found, by a comment `/review accept` with this reason, before the second push. The
finding then has the status `accepted` under `earlier`, and must not come back. A reviewer from before
v1.3.0 does not know the command, so these runs fail with `--repo` of such a checkout.

The two `history-` cases are large pull requests of this repository, with several planted bugs each.
`history` in `case.json` names the commits that are the target branch and the pull request, and
`bugs.patch` is applied on top. The files come from the clone that `bench.py` is in, so it cannot be
a shallow one. In such a clone, `make test` skips the check of their places. These cases take
several times as long as the others and use as much more of the plan: leave them out with `--case`.

A bug has the `places` where a finding about it can be, and `words`: a finding has to have one word
of every group. `text` is part of a line in that place, so that `make test` fails when the lines
move. Nothing in the files or in the text of the pull request may hint at the bug, and it has to be
one that nobody can call a matter of taste. `blocks` is `null` when it is right to ask for a change
and right not to. `known` has the bugs of a pull request that nobody planted, and that were found
later.

## Scores

- **Bugs found**: the place (three lines more or less) and the words fit.
- **Unsure**: only one of the two fits. Read the finding and decide. If it means the bug, widen the
  truth and run `score`.
- **False blockers**: findings that ask for a change and fit no bug. On a clean case, each is a
  wrong one. On another, look first: it can be a real bug that nobody planted.
- **Known**: a real bug that nobody planted. It is in the list below the table, and counts for
  nothing.
- **Extra**: other findings, for a person to judge.
- **Earlier right**: findings of the first round that got the right status. An accepted one has it
  unless it was reported again.

A turn is one request to the model. Tokens in include those read from the cache. Thirteen cases
and three runs show a large difference and no small one: one bug more or less between two runs
means nothing.

## Detours

`analyze` lists the turns of each run in order, with the tool and what it was for, so that a person
can see where Claude went the long way. Below are the calls that failed, were refused, found nothing
or gave less than was asked for, what was read more than once, and at the end what several runs have
in common. A file in `head/` that the run has also read in the diff counts there. That can be right
for a changed file, of which the diff has only parts. An added one is whole in the diff, so nothing
new is in `head/`.
