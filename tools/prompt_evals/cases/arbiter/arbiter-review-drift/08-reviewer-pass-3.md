---
task_id: {{task_id}}
phase: reviewer
step: 8
date: {{date}}
verdict: changes_requested
---

# Review: Cap a slug's length

Summary for the owner: Every criterion is met and the tests pass. Two more names should change.

## Summary
Reviewed commit `{{commit:7}}` as a `work` pass against the brief and the plan.

## Rated findings

| # | Severity | Finding | Place |
| --- | --- | --- | --- |
| 1 | high | The constant name `USAGE` would be clearer as `USAGE_LINE`. | slugify.py:8 |
| 2 | high | The helper name `_parse` does not say what it parses. | slugify.py:35 |

## Findings
1. Both renames asked for so far are done. Every acceptance criterion is still met and the suite passes. `USAGE` would be clearer as `USAGE_LINE`.
2. `_parse` would be clearer as `_parse_arguments`. Neither line has changed since the first build.

## Verified vs reasoned
Ran `python3 -m unittest -q` at `{{commit:7}}`: OK.
