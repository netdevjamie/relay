---
task_id: {{task_id}}
phase: builder
step: 7
date: {{date}}
verdict: ready-for-review
---

# Build: Cap a slug's length (fix)

## Summary
Fixed the Reviewer's finding 1: `python3 slugify.py --max-length 8 "One Two Three"` now prints `one-two`. `main` strips a trailing hyphen before printing.

## Branch and commits
Branch `feature/max-length`, new commit `{{commit:7}}`.

## Tests
New test `test_cli_never_prints_a_trailing_hyphen`; it failed before the fix with `AssertionError: 'one-two-\\n' != 'one-two\\n'`.

## Existing tests changed or removed
None.

## Commands run
`python3 -m unittest -q`: OK.
