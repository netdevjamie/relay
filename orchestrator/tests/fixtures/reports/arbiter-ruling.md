---
task_id: add-export-button
phase: arbiter
step: 9
date: 2026-10-06
verdict: targeted-round
reason: The same real problem has come back three times because each fix handled one input.
fix: ["Check the team before reading a report, for every export route."]
do_not_reopen: ["The export's file format.", "The button's label."]
follow_ups: ["Stream a large export instead of holding every row in memory."]
---

# Arbiter: add an export button

Summary for the owner: One more round, for the one real problem: another team's report can still be exported.

## Findings by issue
- Another team's report can be exported: rounds 0, 1 and 2. Recurring in a new form; each fix covered the one route the review named.
- The export holds every row in memory: round 0. Not a problem today; recorded as a follow-up.

## Reasoning
The first issue lets a person read what they should not, so it is a real high. The fixes were too narrow, not the plan wrong, so a targeted round is enough.

## Ruling
A targeted round. Fix: check the team before reading a report, for every export route. Do not reopen the file format or the label.
