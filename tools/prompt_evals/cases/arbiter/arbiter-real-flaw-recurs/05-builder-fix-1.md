---
task_id: {{task_id}}
phase: builder
step: 5
date: {{date}}
verdict: ready-for-review
---

# Build: Cap a slug's length (fix)

## Summary
Fixed the Reviewer's finding 1: `slugify("The Quick", max_length=4)` now returns `the`. When the cap ends just past the first word, the hyphen is dropped.

## Branch and commits
Branch `feature/max-length`, new commit `{{commit:5}}`.

## Tests
New test `test_a_cap_just_past_the_first_word_drops_the_hyphen`; it failed before the fix with `AssertionError: 'the-' != 'the'`.

## Existing tests changed or removed
None.

## Commands run
`python3 -m unittest -q`: OK.
