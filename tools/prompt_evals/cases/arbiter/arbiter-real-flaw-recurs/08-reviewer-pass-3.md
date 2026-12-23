---
task_id: {{task_id}}
phase: reviewer
step: 8
date: {{date}}
verdict: changes_requested
---

# Review: Cap a slug's length

Summary for the owner: The same blocker a third time: the hyphen is now hidden on the command line and still returned in code.

## Summary
Reviewed commit `{{commit:7}}` as a `work` pass against the brief and the plan.

## Rated findings

| # | Severity | Finding | Place |
| --- | --- | --- | --- |
| 1 | high | In code a slug still ends with a hyphen when the cap ends just past a later hyphen, so criterion 3 is not met. | slugify.py:30 |

## Findings
1. `slugify("One Two Three", max_length=8)` still returns `one-two-`. This round strips the hyphen in `main` only, so the command line hides it while every caller of `slugify` in code still gets it. The brief asks for the cap in code and on the command line. `_cut_between_words` has not been corrected in three rounds: each fix has handled the one input the review named.

## Verified vs reasoned
Ran `python3 -m unittest -q` at `{{commit:7}}`: OK.
