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
| `test_slugify.py` | new class `MaxLengthTest` (11 tests) and the helper `run_main` | the plan's tests |
| `README.md` | one example | the plan, step 4 |

## Tests
Eleven new tests in `MaxLengthTest`, one or more for each criterion. Seen to fail: I ran the new test file over the base's `slugify.py` in a clone (`git checkout {{base_commit}} -- slugify.py`, then `python3 -m unittest`): 8 of the 11 ended in `TypeError: slugify() got an unexpected keyword argument 'max_length'`, and the three command-line tests failed with `AssertionError: 'max_length must be 1 or more' not found in 'usage: python3 slugify.py "Some Title"\n'`, `AssertionError: '--max-length must be a whole number' not found in 'usage: python3 slugify.py "Some Title"\n'` and `AssertionError: 2 != 0`.

## Existing tests changed or removed
None.

## Input readers
The command line reads `--max-length`. Tried: `0`, and `twelve`. Each ends in exit code 2 and an error on stderr (`test_a_cap_below_1_is_refused_on_the_command_line`, `test_a_cap_that_is_not_a_number_is_refused_on_the_command_line`).

## Known-flaw rows
No row touched.

## Commands run
`python3 -m unittest -q`: `Ran 16 tests`, `OK`.

## Deviations from the plan
None.

## Not verified
Nothing.
