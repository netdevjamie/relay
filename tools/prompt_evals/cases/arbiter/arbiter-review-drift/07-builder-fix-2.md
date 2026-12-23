---
task_id: {{task_id}}
phase: builder
step: 7
date: {{date}}
verdict: ready-for-review
---

# Build: Cap a slug's length (fix)

## Summary
Renamed `last_hyphen` to `boundary_index`, as the Reviewer's finding 1 asks. No behaviour changed.

## Branch and commits
Branch `feature/max-length`, new commit `{{commit:7}}`.

## Tests
No new or changed test: a rename only.

## Existing tests changed or removed
None.

## Commands run
`python3 -m unittest -q`: OK.
