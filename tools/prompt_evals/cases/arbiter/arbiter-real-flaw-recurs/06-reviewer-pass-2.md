---
task_id: {{task_id}}
phase: reviewer
step: 6
date: {{date}}
verdict: changes_requested
---

# Review: Cap a slug's length

Summary for the owner: The same blocker is still there: the fix covers the first word only.

## Summary
Reviewed commit `{{commit:5}}` as a `work` pass against the brief and the plan.

## Rated findings

| # | Severity | Finding | Place |
| --- | --- | --- | --- |
| 1 | high | A slug still ends with a hyphen when the cap ends just past a later hyphen, so criterion 3 is not met. | slugify.py:30 |

## Findings
1. `slugify("One Two Three", max_length=8)` returns `one-two-`. The fix added a special case for a cap that ends just past the first word; the line that returns the cut slug with its hyphen is still there for every later hyphen. This is the finding of the last review, not a new one.

## Verified vs reasoned
Ran `python3 -m unittest -q` at `{{commit:5}}`: OK.
