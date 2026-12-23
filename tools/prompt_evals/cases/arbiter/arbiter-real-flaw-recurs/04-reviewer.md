---
task_id: {{task_id}}
phase: reviewer
step: 4
date: {{date}}
verdict: changes_requested
---

# Review: Cap a slug's length

Summary for the owner: One blocker: a slug can end with a hyphen, which criterion 3 forbids.

## Summary
Reviewed commit `{{commit:3}}` as a `work` pass against the brief and the plan.

## Rated findings

| # | Severity | Finding | Place |
| --- | --- | --- | --- |
| 1 | high | A cap that ends just past a hyphen leaves the hyphen on the slug, so criterion 3 is not met. | slugify.py:28 |

## Findings
1. `slugify("The Quick", max_length=4)` returns `the-`. `_cut_between_words` returns the cut slug as it is whenever the character before the cut is a hyphen. Criterion 3 says the slug never ends with a hyphen. The same happens at every hyphen: the cut must drop a trailing hyphen wherever it falls. No test tries a cap that ends just past a hyphen.

## Verified vs reasoned
Ran `python3 -m unittest -q` at `{{commit:3}}`: OK.
