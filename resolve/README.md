# resolve

Resolves review threads that the App started. GitHub wants `contents: write` for this, so it is a
separate and optional workflow, `resolve.yaml`, that uses the repository's own short-lived token. It
runs no model and gets neither the App's key nor the Claude token.

Threads somebody else started are left alone, also when their ID is passed in.
