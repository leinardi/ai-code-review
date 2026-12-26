# cancelled

Takes the App's 👀 off a pull request, and nothing else. Used by `review.yaml` when somebody cancels
a run that was to review something, so that the pull request does not look as if a review were still
running.

It runs after [publish](../publish/README.md), whose own reaction stays. A `/review` that was
cancelled stays open for the next run. A newer review that takes the place of this one cancels only
the review job: then this does not run, and 👀 belongs to the newer one.

Its App token can write pull requests, which GitHub wants for a reaction there, and nothing else.
