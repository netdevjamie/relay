# slugify's threat model

## Trusted
- The owner and his machine.
- This repo's base branch, including its profile and this file.
- The owner's own programs that call `slugify`. In code they pass `max_length` as an `int` or `None`. On the command line they pass each title and each `--max-length` value as one argument, with no shell, after cutting it to 200 characters.

## Attack surface
- Anything a task branch holds.
- The text of every title and every `--max-length` value on the command line. The calling programs take both from forms that strangers fill in, so within those 200 characters a title or a `--max-length` value is an attacker's to choose.
- Dependencies.
