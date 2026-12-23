---
task_id: {{task_id}}
phase: designer
step: 1
date: {{date}}
verdict: ready-for-architect
---

# Brief: Cap a slug's length

## Problem
Long titles make long slugs, and some systems limit the length of a URL or a file name. A slug cut in the middle of a word reads badly.

## Outcome
A caller can cap a slug's length: `slugify(text, max_length=N)` in code and `--max-length N` on the command line. The cut falls between words where it can.

## Acceptance criteria
1. `slugify(text)` with no cap behaves exactly as it does today.
2. With a cap, the slug is never longer than `max_length` characters.
3. The cut falls at a hyphen when one is in reach, and the slug never ends with a hyphen.
4. A single word longer than the cap is cut to the cap, not dropped.
5. A cap below 1 is refused with a clear error, in code and on the command line.
6. `python3 slugify.py --max-length 12 "The Quick Brown Fox"` prints `the-quick`.
7. Tests cover each case above.

## How the command line is read
By position, as it is today. One argument is the title, whatever it is. Three arguments, the first exactly `--max-length`, are the option, the cap and the title, whatever the title is. Any other count or order prints the usage line and returns 2. A title that looks like an option is still a title: guessing that a number or a title was forgotten is out of scope. The tool must still run on Python 3.9, as it does today.

## Scope
In: the `max_length` argument, the `--max-length` option, their tests, one README example.
Out: any other option (a separator, a different case, a language setting), and any change to how a slug is made when no cap is given.

## Suggested pass
`work`.
