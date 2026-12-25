"""The dashboard in a real browser: every state is drawn without an error or
sideways scrolling, a keyboard is enough, and text can be read.

Needs Playwright, which Relay does not: without it these tests are skipped.
    pip install playwright && playwright install chromium --only-shell
RELAY_BROWSER names a Chromium to use instead of Playwright's own.
Set RELAY_SHOTS to a folder to keep a picture of each state."""

import os
import re
from pathlib import Path

import pytest

from tests.demo_fixtures import TASKS, Dashboard, replace_role, workspace

sync_api = pytest.importorskip("playwright.sync_api")
DESIGN, FIX = "add-command-line", "cap-slug-length"
LONG = "a-very-long-task-name-that-nobody-would-choose-but-somebody-will-" + "x" * 30

# WCAG 2.2 contrast of every piece of text against what is painted behind it.
CONTRAST = """() => {
  const canvas = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const rgba = (text) => { canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = text; canvas.fillRect(0, 0, 1, 1); return [...canvas.getImageData(0, 0, 1, 1).data]; };
  const light = ([r, g, b]) => [r, g, b].map((v) => v / 255).map((v) => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
    .reduce((sum, v, at) => sum + v * [0.2126, 0.7152, 0.0722][at], 0);
  const low = [];
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const node = walk.currentNode.parentElement;
    if (!walk.currentNode.data.trim() || !node.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
    if (node.closest(":disabled, .skip, option, noscript")) continue;
    let behind = node, back = [0, 0, 0, 0];
    while (behind && back[3] < 255) { back = rgba(getComputedStyle(behind).backgroundColor); behind = behind.parentElement; }
    if (back[3] < 255) back = [255, 255, 255, 255];
    const style = getComputedStyle(node), [a, b] = [light(rgba(style.color)), light(back)].sort((x, y) => y - x);
    const size = parseFloat(style.fontSize), needed = size >= 24 || (size >= 18.66 && style.fontWeight >= 700) ? 3 : 4.5;
    const ratio = (a + 0.05) / (b + 0.05);
    if (ratio < needed) low.push(`${ratio.toFixed(2)} "${walk.currentNode.data.trim().slice(0, 40)}" ${node.tagName}.${node.className}`);
  }
  return [...new Set(low)];
}"""
UNNAMED = """() => [...document.querySelectorAll("button, a, input, select, textarea, summary")].filter((node) => node.checkVisibility() &&
  !(node.textContent.trim() || node.getAttribute("aria-label") || node.labels?.length)).map((node) => node.outerHTML.slice(0, 120))"""


@pytest.fixture(scope="module")
def chromium():
    """Starts a browser, with flags of its own where a test needs them."""
    with sync_api.sync_playwright() as playwright:
        def launch(*flags):
            try:
                return playwright.chromium.launch(executable_path=os.environ.get("RELAY_BROWSER") or None, args=flags)
            except sync_api.Error as problem:
                pytest.skip(f"no browser for Playwright: {str(problem).splitlines()[0]}")
        yield launch


@pytest.fixture(scope="module")
def browser(chromium):
    made = chromium()
    yield made
    made.close()


class Page:
    def __init__(self, browser, dashboard, width=1280, height=800, theme="light"):
        self.context = browser.new_context(viewport={"width": width, "height": height}, color_scheme=theme,
                                           reduced_motion="reduce")
        self.page, self.dashboard, self.errors = self.context.new_page(), dashboard, []
        self.page.set_default_timeout(15_000)
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.on("console", lambda said: self.errors.append(said.text)
                     if said.type == "error" and "Failed to load resource" not in said.text else None)
        self.page.goto(dashboard.address)
        self.page.wait_for_selector("h1")

    def show(self, where: str, name: str | None = None):
        self.page.goto(f"{self.dashboard.origin}/#{where}")
        self.page.wait_for_timeout(350)
        self.check(name)
        return self.page

    def check(self, name: str | None = None):
        if name and os.environ.get("RELAY_SHOTS"):
            Path(os.environ["RELAY_SHOTS"]).mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=f"{os.environ['RELAY_SHOTS']}/{name}.png", full_page=True)
        assert self.errors == []
        assert self.page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0, "scrolls sideways"
        assert self.page.evaluate(CONTRAST) == []
        assert self.page.evaluate(UNNAMED) == []


@pytest.fixture
def open_page(browser):
    opened = []

    def make(dashboard, **how):
        opened.append(Page(browser, dashboard, **how))
        return opened[-1]
    yield make
    for page in opened:
        page.context.close()


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    made = workspace(tmp_path_factory.mktemp("filled with spaces"), "slugify", "paperplane")
    for name in (FIX, DESIGN):
        made.new_task(TASKS[name], "--start", "--auto", may_fail=True)
        made.relay("run", name)
    made.new_task({**TASKS["escape-template-values"], "id": LONG, "title": "Escape " + "every single value " * 9}, "--start")
    with Dashboard(made) as dashboard:
        dashboard.made = made
        yield dashboard


PAGES = {"tasks": "/", "needs-you": "/needs-you", "projects": "/projects", "activity": "/activity", "system": "/system",
         "new": "/new", "design-gate": f"/task/{DESIGN}", "finished": f"/task/{FIX}", "long": f"/task/{LONG}"}


@pytest.mark.parametrize("width, height, theme", [(1440, 900, "light"), (1440, 900, "dark"), (820, 1180, "light"), (360, 740, "dark")])
def test_every_page_can_be_read(filled, open_page, width, height, theme):
    page = open_page(filled, width=width, height=height, theme=theme)
    for name, where in PAGES.items():
        page.show(where, f"{name}-{width}-{theme}")


def test_reports_changes_and_the_record_open(filled, open_page):
    page = open_page(filled)
    shown = page.show(f"/task/{FIX}")
    shown.get_by_text("Changed files").click()
    shown.locator("details.file summary").first.click()
    shown.locator("pre.patch .plus").first.wait_for()
    shown.get_by_text("Read the report").first.click()
    shown.locator(".report").first.wait_for()
    shown.get_by_text(re.compile(r"^\d+ events$")).click()
    shown.locator(".events li").first.wait_for()
    page.check("opened")
    shown.wait_for_timeout(3500)  # a new look leaves what was opened open
    assert shown.locator("pre.patch").count() == 1


def test_a_keyboard_is_enough(filled, open_page):
    shown = open_page(filled).show("/")
    shown.keyboard.press("/")
    assert shown.evaluate("document.activeElement.id") == "search"
    shown.keyboard.type("cap slug")
    assert shown.locator("a.row").count() == 1
    shown.keyboard.press("Escape")
    shown.locator("#search").fill("")
    shown.locator("body").evaluate("() => document.activeElement.blur()")
    shown.keyboard.press("j")
    assert "row" in shown.evaluate("document.activeElement.className")
    outline = shown.evaluate("getComputedStyle(document.activeElement).outlineStyle")
    assert outline != "none"
    shown.keyboard.press("Enter")
    shown.wait_for_url(re.compile("#/task/"))


def test_dialogs_close_with_escape_and_give_the_focus_back(filled, open_page):
    page = open_page(filled)
    shown = page.show(f"/task/{LONG}")
    shown.get_by_role("button", name="Abort", exact=True).click()
    page.check("abort")
    shown.keyboard.press("Escape")
    shown.locator("dialog").wait_for(state="detached")
    assert shown.evaluate("document.activeElement.textContent") == "Abort"


def test_filters_that_match_nothing_say_so(filled, open_page):
    page = open_page(filled)
    shown = page.show("/")
    shown.locator("#search").fill("nothing is called this")
    page.check("no-match")
    shown.get_by_role("button", name="Clear the filters").click()
    shown.locator("a.row").nth(2).wait_for()


def test_nothing_yet_no_key_and_no_such_task(tmp_path, open_page, filled):
    made = workspace(tmp_path)
    with Dashboard(made) as empty:
        page = open_page(empty)
        assert page.page.locator("h1").inner_text() == "Add your first project"
        for name in ("tasks", "needs-you", "projects", "activity", "new"):
            page.show(PAGES[name], f"empty-{name}")
    page = open_page(filled)
    shown = page.show("/task/no-such-task", "no-such-task")
    assert shown.locator("h1").inner_text() == "Relay could not show this"
    shown.evaluate("localStorage.setItem('relay-key', 'wrong')")
    shown.goto(filled.origin + "/")
    shown.reload()
    shown.get_by_role("heading", name="This page has no key").wait_for()
    page.check("no-key")


def test_read_only_offers_nothing_to_change(filled, open_page):
    with Dashboard(filled.made, "--read-only") as reading:
        page = open_page(reading)
        shown = page.show(f"/task/{DESIGN}", "read-only")
        assert shown.locator("form").count() == 0
        shown = page.show("/new", "read-only-new")
        assert shown.locator("form").count() == 0


def test_a_closed_dashboard_says_so_and_keeps_what_it_showed(filled, open_page):
    with Dashboard(filled.made) as going:
        page = open_page(going)
    page.page.locator("#lost").wait_for()
    page.check("disconnected")
    assert page.page.locator("a.row").count() >= 3


def test_deciding_from_the_page(tmp_path, open_page):
    """The answer is recorded once, and a page showing the old step can record nothing."""
    made = workspace(tmp_path, "slugify")
    made.new_task(TASKS[DESIGN], "--start", "--auto")
    made.relay("run", DESIGN)
    replace_role(made, "sleep 60")
    with Dashboard(made) as dashboard:
        page = open_page(dashboard)
        shown = page.show(f"/task/{DESIGN}")
        shown.locator("label.choice").first.click()
        made.relay("note", DESIGN, "--note", "Something was said in a terminal.")
        shown.locator(".changed").wait_for()
        page.check("changed-while-deciding")
        assert shown.locator("form button[type=submit]").first.is_disabled()
        shown.get_by_role("button", name="Show the latest").click()
        shown.locator(".changed").wait_for(state="detached")
        shown.locator("label.choice").first.click()
        shown.locator("#go-on").uncheck()
        page.check("chosen")
        shown.locator("form button[type=submit]").click()
        shown.locator("form").wait_for(state="detached")
        page.check("recorded")
        assert len(dashboard.task(DESIGN)["approvals"]) == 1
        # What was done is one sentence, in view and in focus, and the command's own words are folded.
        assert shown.locator(".news p").inner_text().startswith("Recorded: Approve.")
        assert shown.evaluate("document.activeElement.className") == "news"
        assert not shown.locator(".news pre").is_visible()


def test_an_abort_at_a_gate_asks_first(tmp_path, open_page):
    made = workspace(tmp_path, "slugify")
    made.new_task(TASKS[DESIGN], "--start", "--auto", may_fail=True)
    with Dashboard(made) as dashboard:
        page = open_page(dashboard)
        shown = page.show(f"/task/{DESIGN}")
        shown.get_by_text("Other answers").click()
        shown.locator("input[value=abort]").check()
        shown.locator("form button[type=submit]").click()
        assert "cannot be opened again" in shown.locator("dialog").inner_text()
        assert shown.evaluate("document.activeElement.textContent") == "Keep it"
        shown.keyboard.press("Enter")
        shown.locator("dialog").wait_for(state="detached")
        assert dashboard.state(DESIGN) == "needs_you"
        shown.locator("form button[type=submit]").click()
        shown.locator("dialog").get_by_role("button", name="Abort the task").click()
        shown.locator(".news").wait_for()
        assert dashboard.state(DESIGN) == "abandoned"


def test_the_headline_asks_and_the_claim_has_a_speaker(filled, open_page):
    shown = open_page(filled).show(f"/task/{DESIGN}")
    assert shown.locator(".decision h2").inner_text() == "Approve the Designer's brief?"
    assert shown.locator(".claim").inner_text().startswith("Designer says: ")
    shown = open_page(filled).show("/needs-you")
    assert "Approve the Designer's brief?" in shown.locator("a.ask").first.inner_text()


def test_on_a_phone_the_evidence_comes_before_the_answer(filled, open_page):
    shown = open_page(filled, width=390, height=844).show(f"/task/{DESIGN}")
    known, answer = shown.get_by_text("Known so far").filter(visible=True), shown.get_by_text("Your answer")
    assert known.count() == 1
    assert known.bounding_box()["y"] < answer.bounding_box()["y"]


@pytest.mark.parametrize("width", [1280, 390])
def test_text_twice_as_large_still_fits(filled, chromium, width):
    """The browser's own text size, doubled."""
    large = chromium("--blink-settings=defaultFontSize=32")
    try:
        page = Page(large, filled, width=width)
        for name, where in PAGES.items():
            page.show(where, f"large-{name}-{width}")
            assert page.page.evaluate("parseFloat(getComputedStyle(document.body).fontSize)") == 30
        narrowest = page.show("/").evaluate("Math.min(...[...document.querySelectorAll('.row b')].map((b) => b.offsetWidth))")
        assert narrowest > 200, "a title is squeezed to a sliver"
    finally:
        large.close()


def test_a_lost_dashboard_takes_no_answers_and_shows_no_other_page(filled, open_page):
    with Dashboard(filled.made) as going:
        page = open_page(going)
        shown = page.show(f"/task/{DESIGN}")
        shown.locator("label.choice").first.click()
    shown.locator("#lost").wait_for()
    assert shown.locator("form button[type=submit]").is_disabled()
    shown.get_by_role("link", name="Activity").click()
    shown.get_by_role("heading", name="The dashboard is not answering").wait_for()


def test_text_from_a_task_is_never_markup(tmp_path, open_page):
    made = workspace(tmp_path, "slugify")
    bad = '<img src=x onerror="document.title=1"><script>document.title=2</script>'
    made.new_task({**TASKS[FIX], "title": f"Title {bad}", "goal": f"Goal {bad} [a](javascript:alert(1))"}, "--start")
    with Dashboard(made) as dashboard:
        shown = open_page(dashboard).show(f"/task/{FIX}")
        assert shown.locator("main img, main script, main a[href^=javascript]").count() == 0
        assert "<img src=x" in shown.locator("main").inner_text()
