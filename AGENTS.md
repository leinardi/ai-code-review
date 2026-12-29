# AGENTS.md

## What this is

A GitHub Action that reviews pull requests with Claude, built on
[`anthropics/claude-code-action`](https://github.com/anthropics/claude-code-action), for public and
private repositories. It reviews in rounds. The result is a comment, or an approval where a caller
opts in. [docs/internal/](docs/internal/) holds the requirements and decisions
([brainstorm.md](docs/internal/brainstorm.md)), how the jobs work together
([wiring.md](docs/internal/wiring.md)), the sandbox tests with their results
([sandbox.md](docs/internal/sandbox.md)) and the owner's GitHub Apps
([github-app.md](docs/internal/github-app.md)). Experiments run in
[ai-code-review-sandbox](https://github.com/leinardi/ai-code-review-sandbox), never here.

## Common commands

```bash
make check               # pre-commit on all files: the local gate, as CI's pre-commit-all
make check-stage         # pre-commit on the staged files only
make test                # the unit tests, in parallel: no network, no token (PYTEST_ARGS="<file> -x" for some)
make bench-quick         # five small benchmark cases, once each (uses your Claude plan)
make docs-build          # the documentation site, strict (needs uv)
make docs-serve          # the site with live reload
make pre-commit-install  # installs the pre-commit and commit-msg hooks
make mk-common-update    # refresh the shared .mk snippets from leinardi/make-common@v1
make help                # lists every target
```

Before calling a change done, run `make check` (checkmake, mypy, ruff, actionlint, markdownlint,
shellcheck, prettier, the license headers and yamllint) and `make test`. In CI, `ci-result` is the
one required check: it needs `pre-commit-all`, `conventional-commits`, `unit-tests`,
`docs-build` and `isolation-test` (`ci.yaml`); the reviewdog jobs only annotate pull requests.

The Makefile pulls shared snippets from `leinardi/make-common@v1` into `.mk/` on first run. Project
targets live in the local `.mk/*.mk` files listed in `MK_LOCAL_FILES`, never as recipes in the
Makefile.

## Layout

| Path | What lives there |
| --- | --- |
| `Makefile`, `.mk/`, `scripts/bootstrap-mk-common.sh` | make-common: shared snippets in `MK_COMMON_FILES`, local ones in `MK_LOCAL_FILES` |
| `.github/workflows/review.yaml`, `resolve.yaml` | the reusable workflows callers use; `examples/` has the caller and the settings file |
| `gate/`, `review/`, `publish/`, `cancelled/`, `reconcile/`, `resolve/` | thin composite actions, one per job, each with a README |
| `run.py`, `reviewer/` | the scripts behind them: standard library only, Python 3.12 or later, run with `python3 -I` |
| `prompts/` | the reviewer's instructions and the schema of its answer |
| `schema/settings.schema.json` | the settings file for editors; a test compares it with `reviewer/settings.py` |
| `tests/unit/` | pytest, with a fake GitHub in `fakes.py` |
| `tests/isolation/` | the fake Claude API and the check behind `isolation-test` |
| `scripts/finding_stats.py`, `scripts/sandbox-pin.sh` | for maintainers: what became of the findings in some repositories, and the version the sandbox uses |
| `tests/bench/` | the benchmark: `bench.py` reviews the pull requests in `cases/` on your own computer; it uses your Claude plan and is no part of `make test` or CI |
| `.github/workflows/ci.yaml` | `pre-commit-all`, `conventional-commits`, `unit-tests`, `docs-build`, `isolation-test` and the `ci-result` aggregator; the reviewdog jobs on pull requests |
| `.github/workflows/ai-review.yaml` | reviews this repository's own pull requests with the released version it pins; the settings are in `.ai-code-review.yaml` |
| `.github/workflows/docs.yaml` | deploys the documentation site to GitHub Pages from `main` |
| `.github/workflows/release.yaml` | the **Release** workflow, on gh-reusable-workflows' `simple-tag-and-release` |
| `.github/workflows/pre-commit-warmup.yaml` | refreshes the pre-commit cache on `main` (hook config change, weekly) and prunes the older entries; the only writer of that cache ([GitHub conventions](#github-conventions)) |
| `.license-headers.conf` | which files carry the MIT header ([License headers](#license-headers)) |
| `assets/` | the GitHub App's icon: `icon.svg` is the source, `icon.png` the upload; `docs/assets/icon.svg` links to it for the site |
| `docs/` | the documentation site: `index.md` is the homepage, `setup.md` the way to a first review, `commands.md` and `settings.md` the reference, `recipes/` the opt-in parts |
| `docs/internal/` | requirements, decisions and maintainer guides; never published, and no published page links to it |
| `zensical.toml`, `overrides/`, `tools/docs/` | the site's configuration, its homepage template and the pinned Zensical |
| `.agents/skills/` | project skills; `.claude/skills` is a symlink to it |

### Generated or vendored: never hand-edit

- `.mk/help.mk`, `.mk/pre-commit.mk`, `.mk/password.mk`, `.mk/zensical.mk` and
  `.mk/.mk-common-version`: fetched from `leinardi/make-common`, refreshed with `make mk-common-update`.
- `scripts/bootstrap-mk-common.sh`: also from make-common; a change is ported upstream.
- `overrides/home.html` and `docs/stylesheets/home.css`: the homepage template, as shipped by
  repo-docs-toolkit's zensical-site skill. Only `docs/stylesheets/brand.css` is this project's.
- `tools/docs/uv.lock`: written by `make docs-deps-lock`.

## Conventions

- Pin every action and reusable workflow by full commit SHA, with the version in a trailing comment
  (`@<sha> # vX.Y.Z`).
- Give every workflow a top-level `permissions: contents: read`, and widen it only on the job that
  needs more.
- No job holds both the App's key and the Claude token, and the job that runs Claude can write
  nothing (`tests/unit/test_workflows.py`). Whatever a pull request says reaches a script through the
  API or the event file, never through a command line.
- A pin of `claude-code-action` also fixes the Claude Code version. The flags in
  `review/action.yaml` are the isolation: a change to either needs `isolation-test` to pass.
- Pass `${{ }}` expressions into `run:` scripts through `env:`, never inline them in the script.
- Name workflow files `.yaml`, except a file whose name a trusted publisher (PyPI, npm) is bound to.
- A new gating CI job is added to `ci-result`'s `needs`. A hook that needs a system tool gets that
  tool installed in `pre-commit-all`; a hook that a dedicated job runs instead is listed in
  `pre-commit-all`'s `SKIP`, with the job named in a comment.
- `README.md` and the published pages of `docs/` are the user-facing contract: keep them in step
  with what the repository does. The README stays short and links to the pages. Its tagline and
  first code block are those of `docs/index.md`, and so are the titles of features that have a card
  there.
- `docs/setup.md` and its heading "When nothing happens", and `docs/recipes/approvals.md`, keep their
  names: released versions and the callers' files link to them. A published page links to a file
  outside `docs/` by its GitHub address.

## GitHub conventions

Shared by every `leinardi/*` repository.

- **Jobs:** every job sets `timeout-minutes` (a composite action cannot time out its own steps).
  Every checkout that pushes nothing sets `persist-credentials: false`.
- **Concurrency:** CI groups a pull request's runs by `${{ github.workflow }} @ <head label>` and
  cancels the older one; every other run (a push to the default branch, a dispatch) gets its own
  group, `${{ github.run_id }}`, because GitHub keeps one pending run per group and a release gate
  needs CI on the exact commit (see `ci.yaml`). A warm-up uses `<name>-${{ github.ref }}`, never a
  static group.
- **Caches:** the default branch is the only writer, because every pull request can restore its
  caches and the default branch cannot restore a pull request's. The pre-commit cache is saved
  only by `pre-commit-warmup.yaml`; CI restores it with `actions/cache/restore` under the same key,
  `pre-commit|<OS>|<resolved Python version>|<hash of .pre-commit-config.yaml>`, so CI sets up the
  warm-up's exact `python_version` and installs its pre-commit version. A language cache (Rust, Go,
  Node, buildx) saves on the default branch only; a release writes under its own prefix or scope.
- **pre-commit** has to be the same version in CI, the warm-up and the
  `gha-pre-commit-reviewdog-actions` jobs. Only `pre-commit-all` in `ci.yaml` names it; the other
  two take the default of the release they pin.
- **Release:** `release.yaml` is a `workflow_dispatch` with an optional `version` and a `dry_run`,
  and stays a thin caller of a gh-reusable-workflows workflow. svu derives the version from the
  commits only when none is given, and is installed only then, so a version entered by hand
  releases even when GitHub's release downloads fail.
- **Dependabot:** monthly, `cooldown: default-days: 7`, labels `dependencies` and `ci`, one group
  per ecosystem. An ecosystem that ships uses `fix(deps)` with `prefix-development: chore(deps)`
  and separate production and development groups; the others use `chore(deps)`. GitHub Actions
  pins ship only where callers run them (an `action.yaml`, a reusable workflow): those directories
  get their own `fix(deps)` entry, and the repository's own workflows stay `chore(deps)`.
- **Issue and pull request templates:** keep the Step 1/2/3 structure. The pull request checklist
  always keeps the Conventional Commits and validation-matrix items.

## License headers

The repository is MIT-licensed (`LICENSE`). The `check-license-headers` pre-commit hook, from
`leinardi/make-common` and configured in `.license-headers.conf`, fails on any tracked shell or
Python script, the Makefile or a repo-local `.mk` fragment whose first lines lack the MIT notice
with Roberto Leinardi's copyright. Never YAML, JSON or Markdown. The make-common files are exempt:
they carry make-common's own header. A new file takes the year it was first committed.

## Markdown

Prose wraps at 100 columns (markdownlint `line-length`, `.editorconfig`); tables, code blocks and
headings may run longer. Never wrap inside a table, a code block or a link target.

## Commit messages

All commits MUST be Conventional Commits 1.0.0 **with a scope**:
`<type>(<scope>)[!]: <description>`, optional blank-line body and footers. Enforced by the
`conventional-pre-commit` `commit-msg` hook (`--force-scope`, installed by
`make pre-commit-install`) and by the `conventional-commits` CI job. Types: `feat`, `fix`, `docs`,
`test`, `refactor`, `perf`, `build`, `ci`, `chore`, `style`, `revert`. Breaking changes use `!`
before `:` or a `BREAKING CHANGE:` footer. Release notes are not built from these messages:
`gh release create --generate-notes` lists the merged pull requests by title. Examples:
`fix(ci): pin actionlint by SHA`, `feat(release): attach the build to the release`.

A release with no explicit version is derived by `svu` from the commits since the last `vX.Y.Z` tag,
so a wrong type ships a wrong version:

| Release | Commit | Example |
| --- | --- | --- |
| major | any type with `!` before the colon, or a `BREAKING CHANGE:` footer | `feat(api)!: drop the v1 endpoints` |
| minor | `feat` | `feat(release): attach the build to the release` |
| patch | `fix` | `fix(ci): pin actionlint by SHA` |
| none | everything else: `perf`, `refactor`, `build`, `ci`, `chore`, `docs`, `style`, `test`, `revert` | `docs(readme): fix a link` |

The highest bump among the commits wins; with only "none" commits since the last tag, a release
with no version fails with "nothing to bump".

**Pick the type by whether the change should ship, not by what kind of change it is.** Anything
that changes what the project ships and that users should receive is `fix` (or `feat`), even when
it is a performance improvement, a refactor or a revert. Use `perf`, `refactor`, `style` and
`revert` only when the commit is deliberately not meant to trigger a release on its own. A `revert`
of a shipped `feat` or `fix` is itself a `fix`. `svu` matches `feat`/`fix` anywhere in the subject
(e.g. `prefix:` counts as `fix:`), so avoid a word ending in `feat` or `fix` directly before a colon
in other subjects. PRs land as merge commits, so every commit counts, not just the PR title. See
[`CONTRIBUTING.md`](CONTRIBUTING.md#releasing).

## Validation matrix

Run before considering an edit done. `make check` applies to every row.

| You edited | Run |
| --- | --- |
| `.github/workflows/**`, `.github/dependabot.yml` | `pre-commit run actionlint --all-files`; reason through each trigger the workflow has (pull request, push, dispatch, schedule) |
| `reviewer/**`, `run.py`, `tests/unit/**` | `make test`; a security rule gets a test that fails without it |
| `review/action.yaml`, `tests/isolation/**` | the `isolation-test` CI job; it needs a pull request or a dispatch |
| `prompts/**`, the model, the pin of `claude-code-action` | `tests/bench/bench.py matrix` with the old and the new version, then `compare` ([README](tests/bench/README.md)); it uses your Claude plan |
| `scripts/finding_stats.py` | `make test`, and one run on a repository |
| `tests/bench/**` | `make test`; for a new case also one `bench.py run` |
| `review.yaml`, `resolve.yaml`, the actions | the sandbox cases in [sandbox.md](docs/internal/sandbox.md) that the change can affect |
| `requirements-dev.txt` | `make test`; the mypy hook in `.pre-commit-config.yaml` repeats the pytest version |
| `.pre-commit-config.yaml` | `make check`; a hook that needs a system tool also gets it in `ci.yaml`'s `pre-commit-all` |
| `Makefile`, the `.mk/*.mk` files in `MK_LOCAL_FILES` | `make check` (checkmake), `make help` |
| `scripts/bootstrap-mk-common.sh`, the make-common `.mk` files | never by hand: port the change to make-common, then `make mk-common-update` and `make help` |
| `.license-headers.conf` | `pre-commit run check-license-headers --all-files`, and see a file without the header fail it |
| `docs/**`, `zensical.toml`, `overrides/**`, `tools/docs/**` | `make docs-build`; for the look, `make docs-serve` in both colour schemes |
| `**/*.md`, `.agents/skills/**` | `make check` (markdownlint); prose wrapped at 100 columns |

## Project skills

Skills live in `.agents/skills/` (symlinked as `.claude/skills`). Load `adversarial-review` for any
review request ("review my diff", "is this ready to merge").
