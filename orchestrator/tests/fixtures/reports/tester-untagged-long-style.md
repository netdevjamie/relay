---
task_id: t
phase: tester
step: 5
date: 2026-11-21
verdict: fail
commit: 0456def
---

# Test: bound the import endpoint

Summary for the owner: Four findings, all already on main; deploying this branch would not make anything worse.

## Verified (ran it, saw the result)
### Suite
Commit 0456def. `make test` twice: 318 passed both times. Matches Relay's recorded run.

## Rated findings

| # | Severity | Finding | Place |
| --- | --- | --- | --- |
| 1 | high | A request with a NUL byte in the name gets a 500 instead of a 400. | api/import.py:41 |
| 2 | high | A number over 32 bits in the count gets a 500. | api/import.py:58 |
| 3 | high | Infinity in the weight field gets a 500. | api/import.py:63 |
| 4 | medium | The error body names the database driver. | api/errors.py:12 |

## Findings
1. Pre-existing on `origin/main` (clone check): the same 500 on a clone at the base.
2. Pre-existing on `origin/main` (clone check).
3. Pre-existing on `origin/main` (clone check).
4. Pre-existing on `origin/main` (clone check).

## Verdict rationale
The standing rule is to fix found bugs in the round, so this fails.
