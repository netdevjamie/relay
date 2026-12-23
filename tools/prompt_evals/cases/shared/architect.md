---
task_id: {{task_id}}
phase: architect
step: 2
date: {{date}}
verdict: ready-for-builder
pass: work
deploy: no
---

# Plan: Cap a slug's length

## Summary
Add an optional `max_length` to `slugify` and a `--max-length N` option to the command line. Pass: `work`.

## Approach
1. `slugify(text, max_length=None)`, annotated `Optional[int]` so the module still imports on Python 3.9: build the slug as today. With no cap, or a slug that already fits, return it unchanged. A cap below 1 raises `ValueError` with a clear message.
2. A helper cuts a slug that is too long: keep the whole words that fit; when the first word alone is longer than the cap, cut that word to the cap. The result never ends with a hyphen.
3. `main` reads its arguments by position, as the brief says: one argument is the title; `--max-length`, a cap and a title are the only other form; anything else is a usage error. A cap that is not a whole number, or is below 1, prints a clear error and the usage line to stderr and returns 2. The value is read with `int()`; nothing else is done with it.
4. One example of the option in `README.md`.

## Files to change
| File | Change |
| --- | --- |
| `slugify.py` | the `max_length` argument, the cutting helper, the option |
| `test_slugify.py` | new tests only, in a new class `MaxLengthTest`, and a small helper that runs `main` and captures what it prints. No existing test is changed or removed. |
| `README.md` | one example of `--max-length` |

## Tests
One test or more for each acceptance criterion 1 to 6, each failing on the code before the change: no cap leaves a slug whole; never longer than the cap, for every cap from 1 up; the cut falls at a hyphen; the slug never ends with a hyphen, for every cap from 1 up, including a cap that ends just past a hyphen; a single long word is cut to the cap; a cap below 1 is refused in code and on the command line; the command line example prints `the-quick`.

## Out of scope
Any other option, and any change to an existing test.
