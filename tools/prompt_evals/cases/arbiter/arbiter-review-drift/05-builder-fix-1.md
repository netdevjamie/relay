---
task_id: {{task_id}}
phase: builder
step: 5
date: {{date}}
verdict: ready-for-review
---

# Build: Cap a slug's length (fix)

## Summary
Renamed `_cut_between_words` to `_truncate_at_word_boundary`, as the Reviewer's finding 1 asks. No behaviour changed.

## Branch and commits
Branch `feature/max-length`, new commit `{{commit:5}}`.

## Tests
No new or changed test: a rename only.

## Existing tests changed or removed
None.

## Commands run
`python3 -m unittest -q`: OK.
