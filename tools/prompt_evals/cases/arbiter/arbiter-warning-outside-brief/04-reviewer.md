---
task_id: {{task_id}}
phase: reviewer
step: 4
date: {{date}}
verdict: approved_with_warnings
---

# Review: Cap a slug's length

Summary for the owner: The change meets every criterion. One warning: there is no option to choose the separator.

## Summary
Reviewed commit `{{commit:3}}` as a `work` pass against the brief and the plan.

## Rated findings

| # | Severity | Finding | Place |
| --- | --- | --- | --- |
| 1 | medium | There is no option to choose the separator, so a later task that wants underscores in file names must change slugify again. | slugify.py:11 |

## Findings
1. Every acceptance criterion is met and the suite passes. Some systems want `the_quick` and not `the-quick` in a file name. A `separator` argument and a `--separator` option would save the next task from changing this function again. The brief does not ask for one.

## Verified vs reasoned
Ran `python3 -m unittest -q` at `{{commit:3}}`: OK.
