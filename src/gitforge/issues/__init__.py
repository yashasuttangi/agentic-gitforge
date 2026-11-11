"""Issues -> acceptance criteria (human-approved) -> tasks -> agents -> evidence -> PR
(DEVELOPMENT.md §8, phase 7).

Each issue lives in ``<repo>/.gitforge/issues/<id>/``:

    issue.md         the issue: YAML front matter (id, title, source, number, url) + body
    plan.yaml        acceptance criteria and tasks, drafted by the planner, approved by a human
    evidence.md      what the run did and how each criterion was verified (also .json)
    pr.md            the pull request title and body

Issue ids are ``gh-<number>`` for GitHub issues and ``local-<n>`` for local ones.
"""
