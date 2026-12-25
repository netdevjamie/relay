"""The demo's projects, tasks and scripts. Data only.

Every name here is made up. PROJECTS are small real programs with real
tests. TASKS are what the demo asks for. SCRIPTS say what the stand-in role
commits and reports at each turn (demo_role.py). What Relay does about it is
not written here, because Relay decides that.
"""

SLUG = '''"""Turn a title into a URL slug: "Hello, World!" becomes "hello-world"."""

import re


def slugify(text):
    return "-".join(re.findall(r"[a-z0-9]+", text.lower()))
'''

SLUG_TESTS = '''import unittest

from slugify import slugify


class SlugifyTest(unittest.TestCase):
    def test_words_are_joined_by_hyphens(self):
        self.assertEqual(slugify("Hello, World!"), "hello-world")

    def test_punctuation_becomes_one_hyphen(self):
        self.assertEqual(slugify("rock -- & -- roll"), "rock-roll")


if __name__ == "__main__":
    unittest.main()
'''

# The defect: a missing `return` for the case with no cap breaks both old tests.
SLUG_CAPPED_WRONG = '''"""Turn a title into a URL slug: "Hello, World!" becomes "hello-world"."""

import re


def slugify(text, max_length=None):
    slug = "-".join(re.findall(r"[a-z0-9]+", text.lower()))
    if max_length is not None:
        return slug[:max_length].rstrip("-")
'''

SLUG_CAPPED = SLUG_CAPPED_WRONG + '''    return slug
'''

SLUG_CAPPED_TESTS = SLUG_TESTS.replace('''

if __name__''', '''
    def test_a_cap_never_leaves_a_hyphen_at_the_end(self):
        self.assertEqual(slugify("The Quick Brown Fox", max_length=10), "the-quick")


if __name__''')

LIMITS = '''"""How many sign-in attempts an address gets."""


class SignInLimit:
    def __init__(self, most=5):
        self.most = most
        self.failed = {}

    def allowed(self, address):
        return self.failed.get(address, 0) < self.most

    def record_failure(self, address):
        self.failed[address] = self.failed.get(address, 0) + 1
'''

LIMITS_TESTS = '''import unittest

from limits import SignInLimit


class SignInLimitTest(unittest.TestCase):
    def test_the_sixth_attempt_is_refused(self):
        limit = SignInLimit(most=5)
        for _ in range(5):
            self.assertTrue(limit.allowed("198.51.100.7"))
            limit.record_failure("198.51.100.7")
        self.assertFalse(limit.allowed("198.51.100.7"))


if __name__ == "__main__":
    unittest.main()
'''

LIMITS_RESET = LIMITS + '''
    def record_success(self, address):
        self.failed.pop(address, None)
'''

LIMITS_RESET_TESTS = LIMITS_TESTS.replace('''

if __name__''', '''
    def test_a_sign_in_that_works_starts_the_count_again(self):
        limit = SignInLimit(most=1)
        limit.record_failure("198.51.100.7")
        limit.record_success("198.51.100.7")
        self.assertTrue(limit.allowed("198.51.100.7"))


if __name__''')

HEALTH = '''"""The health check's answer."""


def health(database_ok):
    return {"status": "ok" if database_ok else "degraded"}
'''

HEALTH_TESTS = '''import unittest

from health import health


class HealthTest(unittest.TestCase):
    def test_a_lost_database_reads_as_degraded(self):
        self.assertEqual(health(False)["status"], "degraded")


if __name__ == "__main__":
    unittest.main()
'''

SEARCH = '''"""Find the notes that mention a word."""


def search(notes, word):
    return [title for title, text in notes.items() if word.lower() in text.lower()]
'''

SEARCH_TESTS = '''import unittest

from search import search


class SearchTest(unittest.TestCase):
    def test_case_does_not_matter(self):
        self.assertEqual(search({"Birds": "A heron at dawn"}, "HERON"), ["Birds"])


if __name__ == "__main__":
    unittest.main()
'''

RENDER = '''"""Fill a message template."""


def render(template, **values):
    for name, value in values.items():
        template = template.replace("{" + name + "}", str(value))
    return template
'''

RENDER_TESTS = '''import unittest

from render import render


class RenderTest(unittest.TestCase):
    def test_a_name_is_filled_in(self):
        self.assertEqual(render("Hello {name}", name="Ada"), "Hello Ada")


if __name__ == "__main__":
    unittest.main()
'''

PROJECTS = {
    "slugify": {"slugify.py": SLUG, "test_slugify.py": SLUG_TESTS},
    "harbor-api": {"limits.py": LIMITS, "test_limits.py": LIMITS_TESTS, "health.py": HEALTH,
                   "test_health.py": HEALTH_TESTS},
    "fieldnotes": {"search.py": SEARCH, "test_search.py": SEARCH_TESTS},
    "paperplane": {"render.py": RENDER, "test_render.py": RENDER_TESTS},
}


# ---------------------------------------------------------------------------
# The two tasks `relay demo` walks through
# ---------------------------------------------------------------------------

CAP_SLUGS = {
    "id": "cap-slug-length", "repo": "slugify", "size": "fix", "risky": "no",
    "goal": "Let a caller cap a slug's length: slugify(text, max_length=N).",
    "criteria": ["With no cap, slugs are exactly what they are today.",
                 "A capped slug is never longer than the cap and never ends with a hyphen."],
}

COMMAND_LINE = {
    "id": "add-command-line", "repo": "slugify", "size": "feature", "risky": "no",
    "goal": "Let people run slugify from a terminal.",
    "criteria": ["`python3 slugify.py \"Some Title\"` prints the slug."],
}

# ---------------------------------------------------------------------------
# The rest, which fill the demo dashboard
# ---------------------------------------------------------------------------

OTHER_TASKS = [
    {"id": "reset-sign-in-limit", "repo": "harbor-api", "size": "fix", "risky": "yes",
     "goal": "Start an address's count of failed sign-ins again once it signs in.",
     "criteria": ["A sign-in that works clears the count for that address.",
                  "Six failures in a row are still refused."]},
    {"id": "health-check-version", "repo": "harbor-api", "size": "fix", "risky": "no",
     "goal": "Say which version is running in the health check's answer.",
     "criteria": ["The answer holds a `version` field."]},
    {"id": "trim-sign-in-log", "repo": "harbor-api", "size": "fix", "risky": "no",
     "goal": "Stop writing full addresses to the sign-in log.",
     "criteria": ["Only the first two parts of an address are written."]},
    {"id": "ranked-search", "repo": "fieldnotes", "size": "project", "risky": "no",
     "goal": "Put the notes that mention a word most often first.",
     "criteria": ["Results are ordered by how often the word appears.",
                  "Ten thousand notes are searched in under a second."],
     "then": ["approve"]},
    {"id": "whole-word-search", "repo": "fieldnotes", "size": "fix", "risky": "no",
     "goal": "Match whole words only, so 'art' stops finding 'start'.",
     "criteria": ["Searching for 'art' does not return a note that only says 'start'."]},
    {"id": "keep-original-dates-when-importing-notes-from-an-older-notebook", "repo": "fieldnotes",
     "size": "fix", "risky": "no",
     "goal": "Keep each note's original date when it is imported, instead of today's.",
     "criteria": ["An imported note keeps the date it was written."]},
    {"id": "escape-template-values", "repo": "paperplane", "size": "fix", "risky": "no", "deploy": "yes",
     "goal": "Escape values that go into a message, so a name cannot add markup.",
     "criteria": ["A name holding `<b>` is shown as text."]},
    {"id": "plain-text-part", "repo": "paperplane", "size": "fix", "risky": "no", "live": True,
     "goal": "Send a plain text part with every message.",
     "criteria": ["Every message has a text part."]},
    {"id": "drop-inline-styles", "repo": "paperplane", "size": "feature", "risky": "no",
     "goal": "Move inline styles into one style block.",
     "criteria": ["No element carries a style attribute."], "then": ["abort"]},
]

ALL_TASKS = [CAP_SLUGS, COMMAND_LINE] + OTHER_TASKS


def _approved(title: str, summary: str) -> dict:
    return {"verdict": "approved", "title": title, "summary": summary}


SCRIPTS = {
    "cap-slug-length": {
        "builder": [
            {"verdict": "ready-for-review", "title": "Cap a slug's length",
             "summary": "The cap works and all tests pass.",
             "files": {"slugify.py": SLUG_CAPPED_WRONG, "test_slugify.py": SLUG_CAPPED_TESTS},
             "commit": "Let a caller cap a slug's length",
             "body": "## Tests\nAll tests pass.\n\n(They do not. The demo plants this claim so you can "
                     "see Relay check it.)"},
            {"verdict": "ready-for-review", "title": "Cap a slug's length, second round",
             "summary": "With no cap, slugify returned nothing. It returns the slug again.",
             "files": {"slugify.py": SLUG_CAPPED}, "commit": "Return the slug when no cap is given"}],
        "reviewer": [_approved("Cap a slug's length",
                               "The change does what the brief asks, and the tests cover each criterion.")],
    },
    "add-command-line": {
        "designer": [
            {"verdict": "ready-for-builder", "title": "Run slugify from a terminal",
             "summary": "Add a small command line that prints the slug. No new files.",
             "body": "## Should this exist?\nYes. Today a person has to open Python to make one slug.\n\n"
                     "## In scope\n- One title in, one slug out.\n- A usage line when no title is given.\n\n"
                     "## Out of scope\n- Reading titles from a file.\n\n"
                     "## Open question\nShould several titles be allowed at once? This brief says no."}],
    },
    "reset-sign-in-limit": {
        "builder": [
            {"verdict": "ready-for-review", "title": "Start the count again after a sign-in",
             "summary": "A sign-in that works now clears the count for its address.",
             "files": {"limits.py": LIMITS_RESET, "test_limits.py": LIMITS_RESET_TESTS},
             "commit": "Clear failed attempts after a successful sign-in"}],
        "reviewer": [_approved("Start the count again after a sign-in",
                               "Small and correct. The new test fails without the change.")],
        "tester": [{"verdict": "pass", "title": "Start the count again after a sign-in",
                    "summary": "Both criteria hold, and 200 mixed attempts behaved as expected."}],
        "security": [
            {"verdict": "findings", "title": "Start the count again after a sign-in",
             "summary": "Someone with one valid account can keep guessing at others from the same address.",
             "findings": [("medium", "Signing in to your own account clears the count, so guesses at other "
                                     "accounts from that address are never limited.", "limits.py:18")]}],
        "arbiter": [
            {"verdict": "escalate", "title": "Is one count per address enough?",
             "summary": "The finding is real, and fixing it changes what the brief asked for. That is your call.",
             "frontmatter": 'reason: "Closing this hole means counting per account as well, which the brief '
                            'did not ask for."\n'
                            'question: "Count failed sign-ins per account as well as per address?"\n'
                            'choices:\n'
                            '  - says: "Yes. Send it back to count per account too."\n    does: send-back\n'
                            '  - says: "No. Accept one count per address for now."\n    does: move-to done\n'
                            'recommended: 1'}],
    },
    "health-check-version": {
        "builder": [
            {"verdict": "ready-for-review", "title": "Say which version is running",
             "summary": "The health check's answer now holds the version.",
             "files": {"health.py": HEALTH.replace('"degraded"}', '"degraded", "version": "2.4.1"}'),
                       "test_health.py": HEALTH_TESTS.replace("\n\nif __name__", '''
    def test_the_version_is_given(self):
        self.assertIn("version", health(True))


if __name__''')}, "commit": "Add the version to the health check"}],
        "reviewer": [
            {"verdict": "changes_requested", "title": "Say which version is running",
             "summary": "The version is typed into the code, so the next release will report the wrong one.",
             "findings": [("high", "The version is a fixed string. After the next release the health check "
                                   "will name the wrong version.", "health.py:5")]},
            _approved("Say which version is running", "The version now comes from one place. Nothing left to fix.")],
    },
    "trim-sign-in-log": {
        "builder": [{"verdict": "ready-for-review", "title": "Shorten logged addresses", "summary": "",
                     "no_report": True}],
    },
    "ranked-search": {
        "designer": [
            {"verdict": "ready-for-architect", "title": "Best matches first",
             "summary": "Order results by how often the word appears, and keep search fast.",
             "body": "## Outcome\nThe note you want is in the first three results."}],
        "architect": [
            {"verdict": "ready-for-builder", "title": "Best matches first",
             "summary": "Count matches while searching and sort once. No index yet: it is not needed at this size.",
             "frontmatter": "deploy: no",
             "body": "## Plan\n1. Count each note's matches in `search.py`.\n2. Sort by count, then by title.\n"
                     "3. Time ten thousand notes in a test.\n\n## Not doing\nA saved index. It would have to be "
                     "kept in step with every edit, and ten thousand notes take 40 ms without one."}],
    },
    "whole-word-search": {
        "builder": [
            {"verdict": "ready-for-review", "title": "Match whole words",
             "summary": "Search now matches whole words.",
             "files": {"search.py": SEARCH.replace("word.lower() in text.lower()", "word in text.split()")},
             "commit": "Match whole words"},
            {"verdict": "ready-for-review", "title": "Match whole words, another try",
             "summary": "Tried again with a different split.",
             "files": {"search.py": SEARCH.replace("word.lower() in text.lower()", "word in text.lower().split()")},
             "commit": "Split the text in lower case"},
            {"verdict": "ready-for-review", "title": "Match whole words, a third try",
             "summary": "Compared the title as well.",
             "files": {"search.py": SEARCH.replace("word.lower() in text.lower()",
                                                   "word in (title + text).lower().split()")},
             "commit": "Look in the title too"},
            {"verdict": "ready-for-review", "title": "Match whole words, a fourth try",
             "summary": "Compared exact text.",
             "files": {"search.py": SEARCH.replace("word.lower() in text.lower()", "word == text")},
             "commit": "Compare exact text"}],
    },
    "keep-original-dates-when-importing-notes-from-an-older-notebook": {
        "builder": [
            {"verdict": "ready-for-review", "title": "Keep a note's original date",
             "summary": "Imported notes keep the date they were written.",
             "files": {"importer.py": '"""Import a note, keeping the date it was written."""\n\n\n'
                                      'def import_note(note, today):\n    return {**note, "date": note.get("date") or today}\n',
                       "test_importer.py": "import unittest\n\nfrom importer import import_note\n\n\n"
                                           "class ImportTest(unittest.TestCase):\n"
                                           "    def test_the_original_date_is_kept(self):\n"
                                           "        note = import_note({\"date\": \"2019-03-02\"}, today=\"2026-01-01\")\n"
                                           "        self.assertEqual(note[\"date\"], \"2019-03-02\")\n\n\n"
                                           "if __name__ == \"__main__\":\n    unittest.main()\n"},
             "commit": "Keep the original date of an imported note"}],
        "reviewer": [_approved("Keep a note's original date", "Correct, and covered by a test that failed before.")],
    },
    "escape-template-values": {
        "builder": [
            {"verdict": "ready-for-review", "title": "Escape template values",
             "summary": "Values are escaped before they go into a message.",
             "files": {"render.py": RENDER.replace('"""Fill a message template."""',
                                                   '"""Fill a message template."""\n\nimport html')
                       .replace("str(value)", "html.escape(str(value))"),
                       "test_render.py": RENDER_TESTS.replace("\n\nif __name__", '''
    def test_markup_in_a_name_is_shown_as_text(self):
        self.assertEqual(render("{name}", name="<b>"), "&lt;b&gt;")


if __name__''')}, "commit": "Escape values before filling a template"}],
        "reviewer": [_approved("Escape template values", "Every value goes through one escape. No way around it found.")],
        "ops": [
            {"verdict": "deploy-ready", "title": "Escape template values",
             "summary": "Safe to deploy. The rollback is the previous release and loses no data.",
             "body": "## Deploy\n```\nexample-host deploy --app paperplane\n```\n\n## Smoke test\n"
                     "Send yourself a message with `<b>` in the name.\n\n## Rollback\n"
                     "```\nexample-host rollback --app paperplane\n```"}],
    },
    "plain-text-part": {
        "builder": [{"verdict": "ready-for-review", "title": "Send a plain text part",
                     "summary": "Every message now has a text part.", "seconds": 900,
                     "files": {"text_part.py": '"""The plain text part."""\n'}, "commit": "Add a plain text part"}],
    },
    "drop-inline-styles": {
        "designer": [
            {"verdict": "recommend-no-build", "title": "Move inline styles into one block",
             "summary": "Do not build this. Many mail apps drop style blocks, so messages would lose their styling."}],
    },
}

# Second rounds that need a first round's file to build on.
SCRIPTS["health-check-version"]["builder"].append(
    {"verdict": "ready-for-review", "title": "Say which version is running, second round",
     "summary": "The version is read from one place.",
     "files": {"version.py": 'VERSION = "2.4.1"\n',
               "health.py": HEALTH.replace('"degraded"}', '"degraded", "version": VERSION}')
               .replace('answer."""', 'answer."""\n\nfrom version import VERSION')},
     "commit": "Read the version from one place"})
