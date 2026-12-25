// The frame: the key, asking the server, which page is shown, and looking
// again while the page is open.

import { h, mark, ticks } from "./parts.js";
import * as pages from "./pages.js";

const KEY = "relay-key";
const THEME = "relay-theme";
const EVERY = 3000;
const EVERY_HIDDEN = 30000;

const store = {
  get(name) { try { return localStorage.getItem(name); } catch { return null; } },
  set(name, value) { try { localStorage.setItem(name, value); } catch { /* private window: forgotten on reload */ } },
};

let key = store.get(KEY) || "";
let shown = { path: null, text: null };
let overview = null;
let timer = null;
let looking = 0;

function takeKey() {
  const given = /^#key=([\w-]+)$/.exec(location.hash);
  if (!given) return;
  key = given[1];
  store.set(KEY, key);
  history.replaceState(null, "", "#/");
}

class Refused extends Error {
  constructor(message, code) { super(message); this.code = code; }
}

const kept = new Map(); // path -> { etag, document }

export async function ask(path) {
  const before = kept.get(path);
  let response;
  try {
    response = await fetch(path, { headers: { "X-Relay-Key": key, ...(before ? { "If-None-Match": before.etag } : {}) } });
  } catch {
    throw new Refused("The dashboard is not answering. It was closed, or this computer was asleep.", "disconnected");
  }
  if (response.status === 304) return before.document;
  const document = await response.json();
  if (!response.ok) throw new Refused(document.error?.message || "Relay could not answer.", document.error?.code);
  if (kept.size > 60) kept.clear();
  kept.set(path, { etag: response.headers.get("ETag"), document });
  return document;
}

export async function send(path, body) {
  let response;
  try {
    response = await fetch(path, { method: "POST", body: JSON.stringify(body),
      headers: { "X-Relay-Key": key, "Content-Type": "application/json" } });
  } catch {
    return { ok: false, unknown: true, output: "The dashboard stopped answering, so this page does not know whether it was recorded. When it is back, look at the task before you try again." };
  }
  const document = await response.json();
  return response.ok ? document : { ok: false, output: document.error?.message || "Relay refused." };
}

// --- theme -------------------------------------------------------------------

function useTheme(name) {
  if (name === "light" || name === "dark") document.documentElement.dataset.theme = name;
  else delete document.documentElement.dataset.theme;
}

const THEMES = { "": "Theme: system", light: "Theme: light", dark: "Theme: dark" };
const themeNow = () => (store.get(THEME) in THEMES ? store.get(THEME) : "");

function nextTheme(event) {
  const names = Object.keys(THEMES), next = names[(names.indexOf(themeNow()) + 1) % names.length];
  store.set(THEME, next);
  useTheme(next);
  event.currentTarget.textContent = THEMES[next];
}

// --- the frame ----------------------------------------------------------------

const NAV = [["#/", "Tasks"], ["#/needs-you", "Needs you"], ["#/projects", "Projects"], ["#/activity", "Activity"], ["#/system", "System"]];

function drawTop() {
  const waiting = overview ? overview.tasks.filter((task) => task.state === "needs_you").length : 0;
  const here = location.hash || "#/";
  document.getElementById("top").replaceChildren(
    h("a", { class: "brand", href: "#/", "aria-label": "Relay, all tasks" }, mark(), "Relay"),
    h("nav", { "aria-label": "Main" }, NAV.map(([href, name]) =>
      h("a", { href, "aria-current": (href === "#/" ? here === "#/" || here.startsWith("#/task/") : here.startsWith(href)) ? "page" : null },
        name, name === "Needs you" && waiting > 0 && h("span", { class: "count" }, waiting)))),
    h("div", { class: "tools" },
      h("button", { type: "button", class: "plain", onclick: nextTheme }, THEMES[themeNow()]),
      overview && !overview.read_only && h("a", { class: "button", href: "#/new" }, "New task")));
  const task = here.startsWith("#/task/") && overview?.tasks.find((one) => here === `#/task/${encodeURIComponent(one.id)}`);
  document.title = `${waiting ? `(${waiting}) ` : ""}${task ? `${task.title || task.id}, Relay` : "Relay"}`;
}

function drawNotice() {
  const said = [];
  if (overview?.demo) said.push("This is the demo. The projects are made up and a script plays the roles. The engine is the real one.");
  if (overview?.read_only) said.push("Read-only: nothing can be changed from here.");
  else if (overview?.agent_session && !overview.demo) {
    said.push(`This dashboard was started inside an agent session (${overview.agent_session}). Decisions made here are recorded as from that session.`);
  }
  document.getElementById("notice").replaceChildren(...said.map((line) => h("p", null, line)));
}

export const getOverview = () => overview;
export { store };

// --- pages ---------------------------------------------------------------------

function pageFor(hash) {
  const path = decodeURIComponent((hash || "#/").slice(1)).split("/").filter(Boolean);
  if (path[0] === "task" && path[1]) return { load: () => ask(`/api/tasks/${encodeURIComponent(path[1])}`), draw: pages.task };
  if (path[0] === "needs-you") return { load: async () => overview, draw: pages.needsYou };
  if (path[0] === "projects") return { load: async () => overview, draw: pages.projects };
  if (path[0] === "activity") return { load: () => ask("/api/activity"), draw: pages.activity };
  if (path[0] === "system") {
    return { load: async () => ({ health: await ask("/api/health"), settings: await ask("/api/settings") }), draw: pages.system, still: true };
  }
  if (path[0] === "new") return { load: async () => ({ projects: overview.projects, project: path[1] }), draw: pages.newTask, still: true };
  return { load: async () => overview, draw: pages.tasks };
}

function drawProblem(problem) {
  const main = document.getElementById("main");
  if (problem.code === "disconnected" && shown.text && shown.path === (location.hash || "#/")) {
    // Nothing can be recorded until it is back.
    main.querySelectorAll("button[type=submit]:not(:disabled)").forEach((button) => { button.disabled = true; button.dataset.lost = "1"; });
    if (!document.getElementById("lost")) {
      main.prepend(h("p", { id: "lost", class: "alert", role: "alert" },
        `${problem.message} What you see is from the last look. Start it again with `, h("code", null, "relay dashboard"), "."));
    }
    return;
  }
  shown = { path: null, text: null };
  main.replaceChildren(h("div", { class: "page empty" }, h("h1", null, { forbidden: "This page has no key", disconnected: "The dashboard is not answering" }[problem.code] || "Relay could not show this"),
    problem.code === "disconnected" ? h("p", null, "It was closed, or this computer was asleep. Start it again with ", h("code", null, "relay dashboard"), ".") : h("p", null, problem.code === "task_not_found" ? "There is no task with this name." : ticks(problem.message)),
    problem.code === "ledger_unavailable" && h("p", null, "Run ", h("code", null, "relay doctor"), " to see what is wrong. Nothing was changed."),
    problem.code === "task_not_found" && h("p", null, h("a", { href: "#/" }, "All tasks"))));
}

// Look at the server and draw what changed. `anew` draws whatever is there.
export async function look(anew) {
  clearTimeout(timer);
  const mine = ++looking;
  const path = location.hash || "#/";
  const moved = shown.path !== path;
  try {
    const page = pageFor(path);
    overview = await ask("/api/overview");
    const still = page.still && !moved && !anew;
    const data = still ? null : await page.load();
    if (mine !== looking) return;
    document.getElementById("lost")?.remove();
    document.querySelectorAll("button[data-lost]").forEach((button) => { button.disabled = false; delete button.dataset.lost; });
    drawTop();
    drawNotice();
    if (!still) {
      const text = JSON.stringify(data);
      if (moved || anew || text !== shown.text) {
        const main = document.getElementById("main");
        // Someone is filling in a form: say there is news, do not take the form away.
        if (!moved && !anew && main.querySelector("form[data-touched]")) {
          pages.sayChanged(main, () => look(true));
        } else {
          const at = scrollY;
          main.replaceChildren(page.draw(data));
          shown = { path, text };
          if (moved) { scrollTo(0, 0); if (mine > 1) main.focus({ preventScroll: true }); } else scrollTo(0, at);
        }
      }
    }
  } catch (problem) {
    if (mine !== looking) return;
    if (!(problem instanceof Refused)) console.error(problem);
    drawTop();
    drawProblem(problem);
  }
  timer = setTimeout(look, document.hidden ? EVERY_HIDDEN : EVERY);
}

// --- keyboard --------------------------------------------------------------------

addEventListener("keydown", (event) => {
  if (event.metaKey || event.ctrlKey || event.altKey || event.target.closest("input, textarea, select, dialog")) return;
  if (event.key === "/") {
    const search = document.getElementById("search");
    if (search) { event.preventDefault(); search.focus(); }
  }
  if (event.key === "j" || event.key === "k") {
    const rows = [...document.querySelectorAll("a.row")];
    if (!rows.length) return;
    const at = rows.indexOf(document.activeElement);
    rows[Math.max(0, Math.min(rows.length - 1, at + (event.key === "j" ? 1 : -1)))].focus();
  }
});

takeKey();
useTheme(store.get(THEME));
addEventListener("hashchange", () => { takeKey(); look(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) look(); });
look();
