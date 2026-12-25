# Review rules

A guidance file tells the reviewer what it cannot work out from the change itself. By default that is
`.agents/skills/adversarial-review/SKILL.md`, read from the default branch, and nothing happens when
it is missing. Worth writing down:

- conventions and design decisions that new code has to follow;
- guarantees that the framework or shared code already gives, so that nobody reports them as missing;
- mistakes that were made here before;
- what looks wrong but is intentional, each with the reason.

```markdown
- Every handler runs inside `with_transaction`, which rolls back on an error. A handler without a
  rollback of its own is correct.
- Times are stored in UTC and converted only in `views/`. Local time anywhere else is a bug.
- Look for new settings that are missing in `config.example.toml`. That has happened three times.
- `legacy_id` is compared as text on purpose: old clients send leading zeros.
```

Leave out what a formatter or linter reports, advice that fits any project, and requests for another
form of report or for commands to run, which the reviewer ignores. Such lines only use up the limit.

Rules that already live elsewhere need no copy. `guidance` in the [settings](settings.md) takes several
files:

```yaml
guidance:
  - .agents/skills/adversarial-review/SKILL.md
  - AGENTS.md
```

Together they can have 64,000 bytes, and the first ones go first. When a file is cut, left out
or does not exist, the review goes on and shows a warning. Only the default path may be missing
without one.

Short instructions need no file: put them under `instructions` in the [settings](settings.md). Both
can be limited to a change of certain files, with `paths`.
