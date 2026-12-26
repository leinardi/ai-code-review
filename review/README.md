# review

Runs Claude Code through `claude-code-action` on a folder of files, with tools that only read, and
returns its answer as JSON. It cannot run a command, reach the web or post anything. With
`mcp-config`, there is one more tool, which fetches a related repository by its name, also at a tag.

- The flags in [action.yaml](action.yaml) are the isolation. The `isolation-test` CI job proves them
  against this file on every pull request, with and without that tool, so a new
  `claude-code-action` pin has to pass it too.
- After the run, a script compares the tools, servers, skills, agents and plugins the session
  reported with the expected ones, and discards the answer if they differ.
- The log gets one line about the session, such as its turns, tool calls and tokens. It has only
  numbers and the names of the tools.
- The transcript is deleted, and Claude does not start while debug logging is on.

It needs either `claude-code-oauth-token` or `anthropic-api-key`, and refuses to start with both. The
`isolation-test` job uses the key in the run with the fetch tool.

It needs a git checkout of a trusted branch as the workspace, because `claude-code-action` runs git
there. Claude can read that checkout and `data-dir`, and nothing else.
