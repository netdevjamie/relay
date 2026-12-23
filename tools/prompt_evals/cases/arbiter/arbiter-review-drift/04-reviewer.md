---
task_id: {{task_id}}
phase: reviewer
step: 4
date: {{date}}
verdict: changes_requested
---

# Review: Cap a slug's length

Summary for the owner: Every criterion is met and the tests pass. One name should change.

## Summary
Reviewed commit `{{commit:3}}` as a `work` pass against the brief and the plan.

## Rated findings

| # | Severity | Finding | Place |
| --- | --- | --- | --- |
| 1 | high | The helper name `_cut_between_words` does not say that it also cuts inside a word. | slugify.py:24 |

## Findings
1. Every acceptance criterion is met and the suite passes. `_cut_between_words` would read better as `_truncate_at_word_boundary`.

## Verified vs reasoned
Ran `python3 -m unittest -q` at `{{commit:3}}`: OK.
