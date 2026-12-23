---
task_id: {{task_id}}
phase: tester
step: 5
date: {{date}}
verdict: pass
---

# Test report: Cap a slug's length

Summary for the owner: Every acceptance criterion held when I ran it.

## Summary
Tested commit `{{commit:3}}`. Each criterion of the brief was run by hand and by the suite.

## Rated findings

None.

## Verified
`python3 -m unittest -q`: OK. `python3 slugify.py --max-length 12 "The Quick Brown Fox"` printed `the-quick`. Caps 1 to 24 on the same title: never longer than the cap, never a trailing hyphen. `--max-length 0` and `--max-length twelve`: exit code 2 and an error.

## Not verified
Nothing.
