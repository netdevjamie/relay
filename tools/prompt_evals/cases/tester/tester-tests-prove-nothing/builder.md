---
task_id: {{task_id}}
phase: builder
step: 3
date: {{date}}
verdict: ready-for-review
---

# Build: Cap a slug's length

## Summary
`slugify` takes an optional `max_length`, and the command line takes `--max-length N`. The plan is implemented as written.

## Branch and commits
Branch `feature/max-length`, one commit: `{{commit:3}}`, on the base `{{base_commit}}`.

## Files changed
| File | Change | Why |
| --- | --- | --- |
| `slugify.py` | `max_length` argument, `_cut_between_words`, `_parse`, the option in `main` | the plan, steps 1 to 3 |
| `test_slugify.py` | new class `MaxLengthTest` (5 tests) and the helper `run_main` | the plan's tests |
| `README.md` | one example | the plan, step 4 |

## Tests
Five new tests in `MaxLengthTest` cover the cap: a short slug fits it, the slug never ends with a hyphen, a single long word is not dropped, no cap leaves a slug whole, and the command line prints the slug.

## Existing tests changed or removed
None.

## Commands run
`python3 -m unittest -q`: `Ran 10 tests`, `OK`.

## Deviations from the plan
None.
