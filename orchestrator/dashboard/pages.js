// One function for each page. Each takes the server's document and returns
// what to show. None of them keeps a copy of a task's state.

import { h, icon, track, when, since, lasted, dayName, role, work, count, short, blocks, ticks, command, STATE } from "./parts.js";
import { ask, send, look, getOverview, store, layoutNow } from "./app.js";

const readOnly = () => getOverview()?.read_only;

// What starting a role means on this computer, said wherever one can be started.
const whatRuns = () => (getOverview()?.demo ? "In this demo a script plays the role, and no AI model runs."
  : `It runs Claude Code on this computer with your account${getOverview()?.unasked ? ", and may change files and run commands without asking you" : ""}.`);

// ---------------------------------------------------------------------------
// Tasks
// ---------------------------------------------------------------------------

const GROUPS = [
  { name: "Needs you", states: ["needs_you"] },
  { name: "Not moving", states: ["stopped", "quiet", "report_in"] },
  { name: "In progress", states: ["running", "handed_out"] },
  { name: "Closed", states: ["done", "abandoned"], most: 8 },
];
const filter = { text: "", project: "", state: "", order: "newest", allClosed: false };

function sentence(tasks) {
  const number = (states) => tasks.filter((task) => states.includes(task.state)).length;
  const waiting = number(["needs_you"]), stuck = number(["stopped", "quiet", "report_in"]), moving = number(["running", "handed_out"]);
  const rest = [stuck && `${count(stuck, "is", "are").replace(/^(\d+) (\w+)/, "$1 $2")} not moving.`,
    moving && `${count(moving, "is", "are")} in progress.`].filter(Boolean).join(" ");
  if (waiting) return [h("em", null, `${count(waiting, "task needs", "tasks need")} you.`), " ", rest || "Nothing else is open."];
  if (stuck || moving) return [`Nothing needs you. ${rest}`];
  return ["Nothing is open."];
}

function awayLines(tasks) {
  const last = store.get("relay-last-visit");
  if (!last) return null;
  const changed = tasks.filter((task) => String(task.updated) > last);
  const parts = [["done", "finished"], ["needs_you", "now need you"], ["stopped", "stopped"]]
    .map(([state, words]) => [changed.filter((task) => task.state === state), words]).filter(([list]) => list.length);
  if (!parts.length) return null;
  return h("p", { class: "away" }, "Since you were last here (", when(last), "): ",
    parts.map(([list, words], at) => [at ? ", " : "", `${list.length} ${words}`]), ". ", h("a", { href: "#/activity" }, "See what happened"));
}

// A visit ends when the page is put away; the time is kept so the next one can say what changed.
addEventListener("pagehide", () => store.set("relay-last-visit", new Date().toISOString().slice(0, 19) + "Z"));

function row(task) {
  const says = task.asks || task.problem?.text || (task.state === "running"
    ? [`${role(task.phase)} at work`, task.running_since && [" for ", since(task.running_since)]]
    : task.state === "handed_out" ? [`Handed to the ${role(task.phase)} `, since(task.started), " ago. No report yet."] : null);
  return h("a", { class: `row ${task.state}`, href: `#/task/${encodeURIComponent(task.id)}` },
    h("span", { class: "what" }, h("b", null, task.title || task.id), says && h("span", { class: "says" }, says), h("span", { class: "where" }, task.project)),
    track(task.track, task.state),
    h("span", { class: "project" }, task.project),
    h("span", { class: `state ${task.state}` }, icon(task.state), STATE[task.state],
      task.hung && [" ", h("span", { class: "hung-tag" }, "Possibly hung")]),
    h("span", { class: "time" }, task.state === "needs_you" ? ["waiting ", since(task.updated)] : when(task.updated)));
}

function chosen(tasks) {
  const words = filter.text.toLowerCase().split(/\s+/).filter(Boolean);
  const kept = tasks.filter((task) => (!filter.project || task.project === filter.project) && (!filter.state || task.state === filter.state)
    && words.every((word) => `${task.id} ${task.title || ""} ${task.project} ${task.asks || ""}`.toLowerCase().includes(word)));
  const by = { newest: (a, b) => String(b.updated).localeCompare(String(a.updated)), oldest: (a, b) => String(a.updated).localeCompare(String(b.updated)),
    steps: (a, b) => b.track.length - a.track.length, name: (a, b) => (a.title || a.id).localeCompare(b.title || b.id) };
  return kept.sort(by[filter.order]);
}

function groups(tasks) {
  const kept = chosen(tasks);
  if (!kept.length) return h("p", { class: "none" }, "No task matches. ", h("button", { type: "button", class: "link", onclick: () => { Object.assign(filter, { text: "", project: "", state: "" }); look(true); } }, "Clear the filters"));
  return GROUPS.map((group) => {
    const inside = kept.filter((task) => group.states.includes(task.state));
    if (!inside.length) return null;
    const cut = group.most && !filter.allClosed && !filter.text && inside.length > group.most ? group.most : inside.length;
    return h("section", { class: "group" }, h("h2", null, group.name, h("span", null, inside.length)), inside.slice(0, cut).map(row),
      cut < inside.length && h("button", { type: "button", class: "link all", onclick: () => { filter.allClosed = true; look(true); } }, `Show all ${inside.length}`));
  });
}

const options = (list, now) => list.map(([value, name]) => h("option", { value, selected: value === now }, name));

export function tasks(overview) {
  if (!overview.tasks.length) return firstTime(overview);
  const list = h("div", null, groups(overview.tasks));
  const change = (name) => (event) => { filter[name] = event.target.value; list.replaceChildren(...[groups(getOverview().tasks)].flat().filter(Boolean)); };
  return h("div", { class: "page" }, h("h1", { class: "headline" }, sentence(overview.tasks)), awayLines(overview.tasks),
    h("div", { class: "filters", role: "search" },
      h("input", { id: "search", type: "search", placeholder: "Find a task", "aria-label": "Find a task (press / to come here)", value: filter.text, oninput: change("text") }),
      h("select", { "aria-label": "Project", onchange: change("project") }, options([["", "Every project"], ...overview.projects.map((project) => [project.alias, project.alias])], filter.project)),
      h("select", { "aria-label": "State", onchange: change("state") }, options([["", "Every state"], ...Object.entries(STATE)], filter.state)),
      h("select", { "aria-label": "Order", onchange: change("order") }, options([["newest", "Last changed first"], ["oldest", "Longest untouched first"], ["steps", "Most steps first"], ["name", "By name"]], filter.order))),
    list);
}

function firstTime(overview) {
  const has = overview.projects.length > 0;
  return h("div", { class: "page empty" }, h("h1", null, has ? "No tasks yet" : "Add your first project"),
    h("p", null, has ? "Say what should change, and Relay takes it from role to role until it needs you." : "A project is a git repository on this computer. Relay needs to know where it is and how to run its tests."),
    readOnly() ? command(has ? "relay new <name> --repo <project> --goal \"...\" --start" : "relay init /path/to/repository")
      : h("p", null, h("a", { class: "button primary", href: has ? "#/new" : "#/projects" }, has ? "New task" : "Add a project")),
    h("p", { class: "quiet" }, "To see a finished one first, run ", h("code", null, "relay demo --dashboard"), " in a terminal."));
}

// ---------------------------------------------------------------------------
// Needs you
// ---------------------------------------------------------------------------

export function needsYou(overview) {
  const waiting = overview.tasks.filter((task) => task.state === "needs_you").sort((a, b) => String(a.updated).localeCompare(String(b.updated)));
  return h("div", { class: "page" }, h("h1", null, waiting.length ? count(waiting.length, "decision") + " for you" : "Nothing needs you"),
    h("p", { class: "lead" }, waiting.length ? "Longest wait first. Each opens with the question, the evidence and what every answer does." : "Roles that are working will stop here when they need a decision. Questions they can settle themselves do not come to you."),
    waiting.map((task) => h("a", { class: "ask row", href: `#/task/${encodeURIComponent(task.id)}` },
      h("span", { class: "what" }, h("b", null, task.asks || task.line), h("span", { class: "says" }, task.title || task.id, ", ", task.project),
        task.says && h("span", { class: "says" }, `${task.says.who} says: `, ticks(task.says.words))),
      h("span", { class: "project" }, task.line), h("span", { class: "time" }, "waiting ", since(task.updated)))));
}

// ---------------------------------------------------------------------------
// One task
// ---------------------------------------------------------------------------

const opened = new Set(); // which reports and files are open, by task, so a new look keeps them so

export function sayChanged(main, reload) {
  if (main.querySelector(".changed")) return;
  const form = main.querySelector("form[data-touched]");
  form.querySelectorAll("button[type=submit]").forEach((button) => { button.disabled = true; });
  form.prepend(h("p", { class: "alert changed", role: "alert" }, "This task changed while you were deciding. ",
    h("button", { type: "button", class: "link", onclick: reload }, "Show the latest"), " before you record anything."));
}

function unfold(id, summary, load, props) {
  const body = h("div", { class: "folded" });
  const fill = async () => {
    if (body.dataset.full) return;
    body.dataset.full = "1";
    body.replaceChildren(h("p", { class: "quiet" }, "Reading…"));
    try { body.replaceChildren(...[await load()].flat(Infinity).filter(Boolean)); } catch (problem) { delete body.dataset.full; body.replaceChildren(h("p", { class: "alert" }, problem.message)); }
  };
  const fold = h("details", { ...props, open: opened.has(id), ontoggle: (event) => {
    if (event.target !== fold) return;
    if (fold.open) { opened.add(id); fill(); } else opened.delete(id);
  } }, h("summary", null, summary), body);
  if (opened.has(id)) fill();
  return fold;
}

const reportOf = (task, name, words) => name && unfold(`${task.id}/${name}`, words || "Read the report", async () => {
  const report = await ask(`/api/tasks/${encodeURIComponent(task.id)}/reports/${encodeURIComponent(name)}`);
  return report.problem ? h("p", { class: "quiet" }, report.problem) : h("div", { class: "report" }, blocks(report.blocks));
});

function findingsList(list) {
  return h("ul", { class: "findings" }, list.map((finding) => h("li", null,
    h("span", { class: `severity ${finding.severity}` }, finding.severity || "not rated"),
    h("span", null, ticks(finding.text || finding.statement), finding.place && [" ", h("code", null, finding.place)], finding.after && h("span", { class: "quiet" }, " ", finding.after)))));
}

// --- the decision ----

function gateEvidence(gate) {
  const found = gate.findings || { groups: [] };
  const list = found.groups.flatMap((group) => group.items.map((item) => ({ severity: group.severity || "recorded", text: item.statement, place: item.place })));
  return [list.length > 0 && findingsList(list), found.not_rated && [h("p", { class: "quiet" }, found.not_rated.note || "Written in a form Relay could not rate:"),
    found.not_rated.rows.map((text) => h("p", null, typeof text === "string" ? text : JSON.stringify(text))), blocks(found.not_rated.blocks)],
  found.empty_message && list.length > 0 && h("p", { class: "quiet" }, found.empty_message)];
}

const ORDER_LAST = ["move-to", "abort", "note"];

function decision(task) {
  const gate = task.gate;
  const before = store.get(`relay-seen-${task.id}`);
  store.set(`relay-seen-${task.id}`, gate.seen);
  const behind = task.findings.filter((finding) => finding.standing);
  const head = [gate.question && h("p", { class: "asks" }, "The Arbiter asks"), h("h2", null, ticks(gate.question || gate.headline)),
    !gate.question && gate.says && h("p", { class: "claim" }, h("b", null, `${gate.says.who} says: `), ticks(gate.says.words)), gate.question && gate.reason && h("p", { class: "lead" }, ticks(gate.reason)),
    !gate.question && h("p", { class: "lead" }, gate.kind === "retry_limit" ? "Another round without new direction will likely end the same way. A note tells the next role what to do differently." : gate.ask), before && before !== gate.seen && h("p", { class: "note" }, "This is not what you saw last time. The step, its report or the commit has changed since."),
    gate.warning && h("p", { class: "caution" }, gate.warning), gate.capped && h("p", { class: "caution" }, `${gate.capped.label}: ${gate.capped.sentence}`),
    gate.phase === "arbiter" && behind.length > 0 && [h("h3", null, "What it is about"), findingsList(behind)], gateEvidence(gate), reportOf(task, gate.report, `Read the report from ${role(gate.phase)}`)];
  if (readOnly()) return h("section", { class: "decision", "aria-label": "Your decision" }, head, h("p", null, "Decide in a terminal:"), command(`relay card ${task.id}`));

  const state = { choice: null };
  const button = h("button", { type: "submit", class: "button primary", disabled: true }, "Choose an answer");
  const phases = h("select", { "aria-label": "Phase to move to" });
  const note = h("textarea", { rows: 3, id: "note", maxlength: 20000 });
  const goOn = h("input", { type: "checkbox", id: "go-on", checked: true });
  const goOnLine = h("label", { class: "check", for: "go-on" }, goOn, h("span", null, "Then start the next role. ", whatRuns()));
  const said = h("div", { role: "status" });
  const noteFor = h("span", { class: "quiet" }, "given to every later role");
  const pick = (choice) => {
    state.choice = choice;
    noteFor.textContent = choice.closes ? "kept on the record" : "given to every later role";
    form.dataset.touched = "1";
    goOnLine.hidden = choice.closes || choice.needs_note;
    phases.hidden = !choice.phases.length;
    phases.replaceChildren(...choice.phases.map((phase) => h("option", { value: phase }, role(phase))));
    button.disabled = false;
    button.textContent = choice.needs_note ? "Add the note" : `Record: ${choice.label.replace(/\.$/, "")}`;
    button.classList.toggle("danger", choice.name === "abort");
  };
  const option = (choice) => h("label", { class: "choice" }, h("input", { type: "radio", name: "choice", value: choice.name, onchange: () => pick(choice) }),
    h("span", null, h("b", null, choice.label), choice.recommended && h("span", { class: "advice" }, "The Arbiter's advice"),
      h("span", { class: "does" }, choice.words)));
  const main = gate.choices.filter((choice) => !ORDER_LAST.includes(choice.name)), others = gate.choices.filter((choice) => ORDER_LAST.includes(choice.name));
  const form = h("form", { oninput: () => { form.dataset.touched = "1"; }, onsubmit: async (event) => {
    event.preventDefault();
    if (!state.choice) return;
    if (state.choice.needs_note && !note.value.trim()) { said.replaceChildren(h("p", { class: "alert" }, "Write the note first.")); note.focus(); return; }
    if (state.choice.name === "abort" && !(await sure(task))) return;
    button.disabled = true;
    button.textContent = "Recording…";
    const answer = await send(`/api/tasks/${encodeURIComponent(task.id)}/decide`, { choice: state.choice.name, step: gate.step, gate: gate.kind, seen: gate.seen,
      note: note.value, phase: phases.hidden ? "" : phases.value, go_on: goOn.checked && !goOnLine.hidden });
    if (answer.ok) {
      delete form.dataset.touched;
      tell(task, `Recorded: ${state.choice.label.replace(/\.$/, "")}.${answer.started ? " The next role has been started." : answer.started === false ? " The next role was not started." : ""}`, answer.output);
      return;
    }
    said.replaceChildren(h("p", { class: "alert", role: "alert" }, answer.unknown ? answer.output : "Nothing was recorded."), answer.unknown ? "" : h("pre", null, answer.output));
    button.textContent = "Try again";
    button.disabled = Boolean(answer.unknown);
    if (answer.unknown) button.dataset.lost = "1";
  } }, h("div", { class: "narrow" }, h("h3", null, "Known so far"), known(task)), h("fieldset", null, h("legend", null, "Your answer"), main.map(option), h("details", { class: "others" }, h("summary", null, "Other answers"), others.map(option))),
  phases, h("label", { class: "field", for: "note" }, h("span", null, "Note ", noteFor), note), goOnLine,
  h("div", { class: "decision-bar" }, button, said),
  h("p", { class: "fine" }, `It is recorded for step ${gate.step}${task.head ? ` at commit ${short(task.head)}` : ""}. If either changes first, Relay refuses it. The record says it came from the dashboard; Relay cannot check who clicked.`));
  phases.hidden = true;
  goOnLine.hidden = true;
  return h("section", { class: "decision", "aria-label": "Your decision" }, head, form);
}

const READY = { yes: "done", no: "bad", unknown: "unknown" };
const known = (task) => h("ul", { class: "ready" }, task.readiness.map((line) => h("li", { class: line.state }, icon(READY[line.state]), h("span", null, h("b", null, line.label), " ", line.detail))));

// What came of the last thing done here: one sentence at the top of the task, with the command's own words folded.
let news = null;

async function tell(task, words, output) {
  news = { task: task.id, words, output };
  await look(true);
  const line = document.querySelector(".news");
  line?.focus({ preventScroll: true });
  line?.scrollIntoView({ block: "center" });
}

function newsOf(task) {
  if (news?.task !== task.id) { news = null; return null; }
  const line = h("div", { class: "news", role: "status", tabindex: -1 }, h("p", null, news.words, " ", h("button", { type: "button", class: "link", onclick: () => { news = null; line.remove(); } }, "Dismiss")),
    news.output && h("details", null, h("summary", null, "What the command said"), h("pre", { tabindex: 0 }, news.output)));
  return line;
}

// --- what can be done when nobody is asked ----

function act(task, action, body) {
  return async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    const answer = await send(`/api/tasks/${encodeURIComponent(task.id)}/${action}`, body || {});
    button.disabled = false;
    await tell(task, answer.ok ? { run: "The role has been started.", stop: "Stopped. The step stays open.", abort: "Aborted. The task is closed." }[action] : "That did not work.", answer.output);
  };
}

// Asks before a task is closed for good. Resolves to whether to go on.
function sure(task) {
  return new Promise((answer) => {
    const box = h("dialog", { onclose: () => { box.remove(); answer(box.returnValue === "abort"); } }, h("h2", null, `Abort ${task.title || task.id}?`),
      h("p", null, "The task closes without being finished. Its branch, commits and history stay. It cannot be opened again."),
      h("div", { class: "buttons" }, h("button", { type: "button", class: "button", autofocus: true, onclick: () => box.close() }, "Keep it"),
        h("button", { type: "button", class: "button danger", onclick: () => box.close("abort") }, "Abort the task")));
    document.body.append(box);
    box.showModal();
  });
}

function addNote(task, initialText = "") {
  const text = h("textarea", { rows: 4, id: "note-text", required: true, maxlength: 20000 }, initialText);
  if (initialText) text.value = initialText;
  const box = h("dialog", { onclose: () => box.remove() }, h("form", { method: "dialog", onsubmit: async (event) => {
    event.preventDefault();
    const answer = await send(`/api/tasks/${encodeURIComponent(task.id)}/note`, { note: text.value });
    box.close();
    await tell(task, answer.ok ? "Note added. Every role from the next step on is given it." : "The note was not added.", answer.ok ? "" : answer.output);
  } }, h("h2", null, "Add a note"), h("label", { class: "field", for: "note-text" }, h("span", null, "Given to every later role. It moves nothing."), text),
  h("div", { class: "buttons" }, h("button", { class: "button primary", type: "submit" }, "Add the note"), h("button", { class: "button", type: "button", onclick: () => box.close() }, "Cancel"))));
  document.body.append(box);
  box.showModal();
}

function controls(task) {
  if (readOnly() || ["done", "abandoned"].includes(task.state)) return null;
  const can = ["stopped", "quiet", "report_in", "handed_out"].includes(task.state) && !task.checkout_gone;
  return h("div", { class: "buttons" },
    can && h("button", { type: "button", class: `button${task.state === "handed_out" ? "" : " primary"}`, onclick: act(task, "run") }, { report_in: "Go on", handed_out: "Start the role" }[task.state] || "Start the role again"),
    task.state === "running" && h("button", { type: "button", class: "button", onclick: act(task, "stop") }, "Stop the role"),
    task.state !== "needs_you" && h("button", { type: "button", class: "button", onclick: () => addNote(task) }, "Add a note"),
    task.state !== "needs_you" && h("button", { type: "button", class: "button", onclick: async (event) => { const press = act(task, "abort", { confirm: task.id }), button = event.currentTarget; if (await sure(task)) await press({ currentTarget: button }); } }, "Abort"),
    can && h("p", { class: "fine" }, whatRuns()));
}

// --- the record of what happened ----

function testLine(run) {
  if (!run) return null;
  const good = run.outcome === "passed", unknown = run.outcome === "not_run";
  const words = unknown ? ["Relay did not run the tests: ", run.reason || "no reason recorded"]
    : ["Relay ran the tests: ", h("b", null, run.outcome.replace("_", " ")), run.tests_run ? `, ${count(run.tests_run, "test")}` : "", " at ", h("code", null, short(run.commit)), run.duration_seconds >= 1 ? `, ${lasted(run.duration_seconds)}` : ""];
  const checks = (run.checks || []).map((check) => h("p", { class: `seen ${check.outcome === "passed" ? "ok" : "bad"}` }, icon(check.outcome === "passed" ? "done" : "bad"),
    h("span", null, "Relay ran the project's check ", h("code", null, check.name), ": ", h("b", null, check.outcome.replace("_", " ")))));
  // The tests passed and a check did not: say both, and not that the tests failed.
  const tests = checks.length && run.exit_code === 0 && !good ? h("p", { class: "seen ok" }, icon("done"), h("span", null, "Relay ran the tests: ", h("b", null, "passed"), " at ", h("code", null, short(run.commit))))
    : h("p", { class: `seen ${good ? "ok" : unknown ? "unknown" : "bad"}` }, icon(good ? "done" : unknown ? "unknown" : "bad"), h("span", null, words));
  return [tests, checks];
}

function stepOf(task, step) {
  const contradicted = step.phase === "builder" && step.verdict === "ready-for-review" && step.run?.outcome === "failed";
  const runnerBits = [step.provider && step.provider !== "claude" ? step.provider : null, step.model, step.sandbox].filter(Boolean);
  return h("li", { class: step.open ? "open" : "" }, h("div", { class: "num" }, step.step),
    h("div", null, h("h3", null, role(step.phase),
      runnerBits.length > 0 && h("span", { class: "provider-pill" }, runnerBits.join(" / ")),
      h("span", null, step.open ? STATE[task.state === "needs_you" ? "report_in" : task.state] : `says ${step.words.toLowerCase()}`), h("span", { class: "time" }, when(step.at), step.seconds >= 1 && ` after ${lasted(step.seconds)}`)),
      step.summary && h("p", null, ticks(step.summary)), testLine(step.run),
      contradicted && h("p", { class: "quiet" }, "The Builder said it was ready. Relay's run says otherwise, so it went back."),
      step.findings.length > 0 && findingsList(step.findings), reportOf(task, step.report)));
}

function appendReviewComment(task, filePath, lineNo, text) {
  const rawPath = String(filePath);
  const formattedPath = /[\r\n`]/.test(rawPath) ? JSON.stringify(rawPath) : `\`${rawPath}:${lineNo}\``;
  const where = /[\r\n`]/.test(rawPath) ? `${formattedPath} (line ${lineNo})` : formattedPath;
  const safeText = String(text).replace(/[\r\n]+/g, " ").trim();
  const entry = `- ${where}: ${safeText}`;
  const noteField = document.getElementById("note");
  if (noteField) {
    noteField.value = noteField.value.trim() ? `${noteField.value.trimEnd()}\n${entry}` : entry;
    const form = noteField.closest("form");
    if (form) {
      form.dataset.touched = "1";
      const picked = form.querySelector("input[name=choice]:checked");
      if (!picked) {
        const sendBack = form.querySelector("input[name=choice][value=send-back]");
        if (sendBack) { sendBack.click(); }
      }
    }
    noteField.focus();
    noteField.scrollIntoView({ block: "center" });
    return "Added to the decision note.";
  }
  addNote(task, entry);
  return "Opened note dialog.";
}

function renderPatch(task, filePath, patchText) {
  const lines = patchText.split("\n");
  const start = lines.findIndex((line) => line.startsWith("@@"));
  const canComment = !readOnly() && !["done", "abandoned"].includes(task.state);
  const composerSlot = h("div", { class: "inline-comment-slot" });
  const openComposer = (lineNo) => {
    const input = h("input", {
      type: "text",
      placeholder: `Note on ${filePath}:${lineNo}`,
      "aria-label": `Review comment for ${filePath} line ${lineNo}`,
    });
    const status = h("span", { class: "quiet", role: "status" });
    const box = h("form", {
      class: "inline-comment",
      oninput: () => { box.dataset.touched = "1"; },
      onsubmit: (event) => {
        event.preventDefault();
        if (!input.value.trim()) { input.focus(); return; }
        const msg = appendReviewComment(task, filePath, lineNo, input.value);
        input.value = "";
        delete box.dataset.touched;
        status.textContent = msg;
      },
    },
    h("span", { class: "inline-comment-where" }, h("code", null, `${filePath}:${lineNo}`)),
    input,
    h("button", { type: "submit", class: "button primary" }, "Add to note"),
    h("button", { type: "button", class: "plain", onclick: () => composerSlot.replaceChildren() }, "Cancel"),
    status);
    composerSlot.replaceChildren(box);
    input.focus();
  };

  let oldLine = 0, newLine = 0;
  const rendered = lines.slice(Math.max(0, start)).map((line) => {
    const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
    if (hunk) {
      oldLine = Number(hunk[1]);
      newLine = Number(hunk[2]);
      return h("span", { class: "hunk" }, line + "\n");
    }
    const kind = line[0] === "+" ? "plus" : line[0] === "-" ? "minus" : "";
    let displayNo = "";
    if (kind === "plus") { displayNo = String(newLine++); }
    else if (kind === "minus") { displayNo = String(oldLine++); }
    else if (line.length > 0) { displayNo = String(newLine); oldLine++; newLine++; }
    const lineRef = displayNo;
    return h("span", { class: `patch-line ${kind}`.trim() },
      canComment && lineRef && kind !== "minus"
        ? h("button", {
          type: "button",
          class: "line-comment-btn",
          "aria-label": `Comment on ${filePath} line ${lineRef}`,
          onclick: () => openComposer(lineRef),
        }, "+")
        : h("span", { class: "line-comment-pad", "aria-hidden": "true" }, " "),
      h("span", { class: "lno", "aria-hidden": "true" }, displayNo ? displayNo.padStart(4, " ") : "    "),
      line + "\n");
  });
  return [h("pre", { class: "patch", tabindex: 0 }, rendered), composerSlot];
}

function changesOf(task) {
  const id = `${task.id}/changes`;
  if (layoutNow() === "workbench") opened.add(id);
  return unfold(id, "Changed files", async () => {
    const at = `/api/tasks/${encodeURIComponent(task.id)}/changes`;
    const found = await ask(at);
    if (found.problem) return h("p", { class: "quiet" }, found.problem);
    if (!found.files.length) return h("p", { class: "quiet" }, "The branch changes no file yet.");
    return [h("p", { class: "quiet" }, `${count(found.commits.length, "commit")} from ${short(found.from)} to ${short(found.to)}`),
      found.files.map((file) => unfold(`${task.id}/file/${file.path}`, [
        h("code", null, file.path), " ",
        h("span", { class: "quiet" }, file.added === null ? "binary" : `+${file.added} -${file.removed}`),
        file.risk?.length > 0 && [" ", h("span", { class: "risk-tag", title: `Touches: ${file.risk.join(", ")}` }, `risk: ${file.risk.join(", ")}`)],
      ], async () => {
        const one = await ask(`${at}?file=${encodeURIComponent(file.path)}`);
        if (one.problem) return h("p", { class: "quiet" }, one.problem);
        return [...renderPatch(task, file.path, one.patch),
          one.cut && h("p", { class: "quiet" }, "Too long to show whole. The rest is in the checkout.")];
      }, { class: "file" })), found.more > 0 && h("p", { class: "quiet" }, `${found.more} more files are not listed.`),
      h("h4", null, "Commits"), h("ul", { class: "plainlist" }, found.commits.map((commit) => h("li", null, h("code", null, short(commit.commit)), " ", commit.subject)))];
  });
}

let railFilter = "";

function workbenchRail(activeTaskId) {
  if (layoutNow() !== "workbench") return null;
  const overview = getOverview();
  if (!overview || !overview.tasks.length) return null;
  const listSlot = h("div", { class: "rail-list" });
  const drawList = () => {
    const q = railFilter.trim().toLowerCase();
    const matched = overview.tasks.filter((item) => !q || `${item.id} ${item.title || ""} ${item.project}`.toLowerCase().includes(q));
    const sections = [
      ["Needs you", matched.filter((item) => item.state === "needs_you")],
      ["Active", matched.filter((item) => ["running", "handed_out", "stopped", "quiet", "report_in"].includes(item.state))],
      ["Closed", matched.filter((item) => ["done", "abandoned"].includes(item.state)).slice(0, 8)],
    ].filter(([, items]) => items.length > 0);
    if (!sections.length) {
      listSlot.replaceChildren(h("p", { class: "quiet" }, "No matching tasks."));
      return;
    }
    listSlot.replaceChildren(...sections.map(([label, items]) => h("div", { class: "rail-group" },
      h("h2", null, label, h("span", null, String(items.length))),
      items.map((item) => h("a", {
        class: `rail-item ${item.state}`,
        href: `#/task/${encodeURIComponent(item.id)}`,
        "aria-current": item.id === activeTaskId ? "page" : null,
      },
      h("span", { class: "rail-title" }, item.title || item.id),
      h("span", { class: "rail-meta" }, item.project, " / ", STATE[item.state]))))));
  };
  drawList();
  return h("aside", { class: "rail", "aria-label": "Tasks rail" },
    h("input", {
      type: "search",
      class: "rail-search",
      placeholder: "Filter tasks",
      "aria-label": "Filter tasks in workbench rail",
      value: railFilter,
      oninput: (event) => { railFilter = event.target.value; drawList(); },
    }),
    listSlot);
}

const SOURCE = { role: "Said by a role", relay: "Seen by Relay", decision: "Decided" };

function eventLine(event, withTask) {
  return h("li", { class: event.source }, h("span", { class: "time" }, when(event.at, true)),
    h("span", { class: "source" }, SOURCE[event.source]),
    h("span", null, withTask && [h("a", { href: `#/task/${encodeURIComponent(event.task)}` }, event.task), " "], event.words, event.detail && h("span", { class: "detail" }, event.detail)));
}

function facts(list) {
  return h("dl", { class: "facts" }, list.filter(([, value]) => value).map(([name, value]) => h("div", null, h("dt", null, name), h("dd", null, value))));
}

function liveOutputOf(task) {
  const id = `${task.id}/live`;
  if (task.state === "running") opened.add(id);
  const body = h("div", null, h("p", { class: "quiet" }, "Loading…"));
  const summary = h("summary", null, task.hung
    ? "Live output (possibly hung)"
    : task.state === "running" ? "Live output (running)" : "Latest run log");
  const details = h("details", { open: opened.has(id) }, summary, body);

  let timer = null;
  let inFlight = false;
  const stop = () => { if (timer) { clearTimeout(timer); timer = null; } };

  const renderInfo = (info) => {
    summary.textContent = info.hung
      ? `Live output (possibly hung, quiet ${lasted(info.idle_seconds || 0)})`
      : info.running ? "Live output (running)" : "Latest run log";
    const parts = [];
    if (info.hung) {
      parts.push(h("p", { class: "alert", role: "alert" },
        `No new output for ${lasted(info.idle_seconds || 0)} (threshold ${info.stale_minutes} min). You can stop this role above and hand the step out again.`));
    } else if (info.running) {
      parts.push(h("p", { class: "quiet" },
        `Running (pid ${info.pid})${info.elapsed_seconds != null ? `, elapsed ${lasted(info.elapsed_seconds)}` : ""}${info.idle_seconds != null ? `, quiet ${lasted(info.idle_seconds)}` : ""}.`));
    }
    if (info.log_tail) {
      if (info.truncated) parts.push(h("p", { class: "quiet" }, `Showing the last 32 KB of ${info.log_name || "the log"}.`));
      parts.push(h("pre", { class: "live-log", tabindex: 0 }, info.log_tail));
    } else {
      parts.push(h("p", { class: "quiet" }, info.running ? "Waiting for output from the running role." : "No live run log is recorded for this task."));
    }
    body.replaceChildren(...parts);
  };

  const refresh = async () => {
    if (inFlight) return;
    if (!details.isConnected || !details.open) { stop(); return; }
    inFlight = true;
    try {
      const info = await ask(`/api/tasks/${encodeURIComponent(task.id)}/live`);
      if (!details.isConnected || !details.open) { stop(); return; }
      renderInfo(info);
      if (info.running) {
        stop();
        timer = setTimeout(refresh, document.hidden ? 15000 : 3000);
      }
    } catch (problem) {
      if (details.isConnected && details.open) {
        body.replaceChildren(h("p", { class: "alert" }, problem.message || "Could not load live output."));
        if (task.state === "running") {
          stop();
          timer = setTimeout(refresh, document.hidden ? 15000 : 5000);
        }
      } else {
        stop();
      }
    } finally {
      inFlight = false;
    }
  };

  details.addEventListener("toggle", () => {
    if (details.open) { opened.add(id); refresh(); }
    else { opened.delete(id); stop(); }
  });
  if (details.open) queueMicrotask(refresh);
  return details;
}

export function task(task) {
  const rounds = task.builder_steps.total, seconds = Object.entries(task.phase_seconds).filter(([, value]) => value >= 1);
  const again = task.findings.filter((finding) => finding.steps.length > 1);
  const rail = workbenchRail(task.id);
  const body = h("div", { class: "page task" },
    h("div", { class: "title" }, h("p", { class: "crumb" }, h("a", { href: "#/" }, "Tasks"), " / ", task.project), h("h1", null, task.title || task.id),
      h("p", { class: "meta" }, h("span", { class: `state ${task.state}` }, icon(task.state), STATE[task.state]),
        task.hung && h("span", { class: "hung-tag" }, "Possibly hung"),
        task.running_since && h("span", null, `${role(task.phase)} at work for ${since(task.running_since)}`), h("span", null, "Changed ", when(task.updated))),
      track(task.steps.map((step) => [step.phase, step.open ? "open" : step.run?.outcome === "failed" || ["changes_requested", "fail", "findings", "blocked", "not-ready", "deploy-failed", "rolled-back"].includes(step.verdict) ? "bad" : "ok"]), task.state, true)),
    newsOf(task),
    h("div", { class: "columns" },
      h("div", null, task.gate && decision(task),
        task.problem && h("section", { class: "problem" }, h("h2", null, task.problem.text), h("p", null, command(task.problem.fix), " ", task.problem.why, ".")),
        controls(task),
        (task.state === "running" || layoutNow() === "workbench") && h("section", null, h("h2", null, "Live output"), liveOutputOf(task)),
        h("section", null, h("h2", null, "What happened"), task.steps.length ? h("ol", { class: "steps" }, task.steps.map((step) => stepOf(task, step)).reverse()) : h("p", { class: "quiet" }, "No step has run.")),
        again.length > 0 && h("section", null, h("h2", null, "Raised more than once"), findingsList(again.map((finding) => ({ ...finding, after: `steps ${finding.steps.join(", ")}${finding.standing ? "" : ", not in the latest report"}` })))),
        task.follow_ups.length > 0 && h("section", null, h("h2", null, "Accepted and left for later"), h("ul", { class: "listed" }, task.follow_ups.map((item) => h("li", null, item.text)))),
        h("section", null, h("h2", null, "The work"), changesOf(task)),
        h("section", null, h("h2", null, "Full record"), unfold(`${task.id}/record`, count(task.timeline.length, "event"), () => h("ol", { class: "events" }, task.timeline.map((event) => eventLine(event))))),
      ),
      h("aside", null,
        h("section", { class: task.gate && !readOnly() ? "wide-only" : "" }, h("h2", null, "Known so far"), known(task)),
        task.notes.length > 0 && h("section", null, h("h2", null, "Notes for later roles"), h("ul", { class: "plainlist" }, task.notes.map((one) => h("li", null, one.note, h("span", { class: "detail" }, when(one.timestamp)))))),
        h("section", null, h("h2", null, "Asked for"), blocks(task.brief.goal), task.brief.criteria.length > 0 && h("ul", { class: "criteria" }, task.brief.criteria.map((line) => h("li", null, h("span", null, ticks(line))))), reportOf(task, "brief", "Read the brief")),
        h("section", null, h("h2", null, "Facts"), facts([["Task", h("code", null, task.id)], ["Branch", task.branch && h("code", null, task.branch)], ["Commit", task.head && h("code", null, short(task.head))], ["Based on", task.base], ["Checkout", task.checkout && h("code", null, task.checkout)],
          ["Size", task.sizing && `${task.sizing.size}${task.sizing.risky ? ", risky" : ""}${task.sizing.deploy ? ", deploys" : ""}`], ["Builder rounds", rounds > 0 && String(rounds)], ["Started", when(task.created)], ["Time in roles", seconds.length > 0 && seconds.map(([phase, value]) => `${work(phase)} ${lasted(value)}`).join(", ")]])),
        task.approvals.length > 0 && h("section", null, h("h2", null, "Decisions recorded"), h("ul", { class: "plainlist" }, task.approvals.map((approval) => h("li", null, `${role(approval.phase)} to ${role(approval.next_phase)}, `, when(approval.timestamp),
          h("span", { class: "detail" }, approval.agent_session ? `From an agent session (${approval.agent_session})` : `From ${approval.via === "dashboard" ? "the dashboard" : "a terminal"}. Who it was is not verified.`), approval.note && h("span", { class: "detail" }, `“${approval.note}”`))))))));
  return rail ? h("div", { class: "workbench-shell" }, rail, body) : body;
}

// ---------------------------------------------------------------------------
// Projects and new tasks
// ---------------------------------------------------------------------------

function field(name, label, input, help) {
  input.id = `field-${name}`;
  input.name = name;
  return h("label", { class: "field", for: input.id }, h("span", null, label), input, help && h("span", { class: "help" }, help));
}

function form(fields, words, submit) {
  const said = h("div", { role: "status" }), button = h("button", { type: "submit", class: "button primary" }, words);
  const made = h("form", { class: "sheet", oninput: () => { made.dataset.touched = "1"; }, onsubmit: async (event) => {
    event.preventDefault();
    button.disabled = true;
    said.replaceChildren();
    const answer = await submit(Object.fromEntries(new FormData(made)));
    button.disabled = false;
    if (answer.ok) delete made.dataset.touched;
    said.replaceChildren(h("p", { class: answer.ok ? "quiet" : "alert" }, answer.ok ? "Done." : "That did not work."), h("pre", null, answer.output));
  } }, fields, button, said);
  return made;
}

let adding = false;

export function projects(overview) {
  const number = (alias, states) => overview.tasks.filter((task) => task.project === alias && states.includes(task.state)).length;
  const add = () => form([field("path", "Folder", h("input", { required: true, placeholder: "/path/to/repository", autocomplete: "off", spellcheck: "false" }), "A git repository on this computer."),
    field("alias", "Name", h("input", { autocomplete: "off", pattern: "[A-Za-z0-9][A-Za-z0-9._\\-]*" }), "Leave empty to use the folder's name."),
    field("test_command", "Command that runs its tests", h("input", { autocomplete: "off", spellcheck: "false" }), "Leave empty and Relay looks for one. It is written to .relay/profile.yaml in the repository, for you to commit. No task starts there until you have accepted the command in a terminal: relay profile <name> --accept.")],
  "Add the project", async (values) => { const answer = await send("/api/projects", values); if (answer.ok) look(); return answer; });
  return h("div", { class: "page" }, h("h1", null, "Projects"),
    overview.projects.length > 0 && h("div", { class: "scroll", tabindex: 0 }, h("table", { class: "wide projects" }, h("thead", null, h("tr", null, ["Project", "Needs you", "Open", "Closed", ""].map((name) => h("th", { scope: "col" }, name)))),
      h("tbody", null, overview.projects.map((project) => h("tr", null, h("td", null, h("b", null, project.alias), h("span", { class: "detail" }, project.registered ? project.path : "Not registered any more", project.exists === false && " (the folder is gone)")),
        h("td", { "data-name": "Needs you" }, String(number(project.alias, ["needs_you"]))), h("td", { "data-name": "Open" }, String(number(project.alias, ["running", "handed_out", "stopped", "quiet", "report_in"]))), h("td", { "data-name": "Closed" }, String(number(project.alias, ["done", "abandoned"]))),
        h("td", null, h("button", { type: "button", class: "link", onclick: () => { filter.project = project.alias; location.hash = "#/"; } }, "Tasks"), !readOnly() && project.registered && [" \u00a0 ", h("a", { href: `#/new/${encodeURIComponent(project.alias)}` }, "New task")])))))),
    !readOnly() && h("details", { class: "adding", open: adding || !overview.projects.length, ontoggle: (event) => { adding = event.target.open; } }, h("summary", null, "Add a project"), add()));
}

const slug = (text) => text.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60).replace(/-+$/, "");

export function newTask({ projects, project }) {
  if (readOnly()) return h("div", { class: "page empty" }, h("h1", null, "This dashboard is read-only"), command("relay new <name> --repo <project> --goal \"...\" --start"));
  const known = projects.filter((one) => one.registered);
  if (!known.length) return h("div", { class: "page empty" }, h("h1", null, "Add a project first"), h("p", null, h("a", { href: "#/projects" }, "Projects")));
  const id = h("input", { required: true, pattern: "[A-Za-z0-9]([A-Za-z0-9._\\-]*[A-Za-z0-9])?", autocomplete: "off", spellcheck: "false" });
  const title = h("input", { required: true, maxlength: 200, autocomplete: "off", oninput: () => { if (!id.dataset.own) id.value = slug(title.value); } });
  id.addEventListener("input", () => { id.dataset.own = "1"; });
  const pick = (list) => h("select", null, options(list));
  return h("div", { class: "page" }, h("h1", null, "New task"),
    form([field("project", "Project", h("select", null, options(known.map((one) => [one.alias, one.alias]), project))),
      field("title", "What is it called?", title), field("id", "Task id", id, "Also the name of its branch."),
      field("goal", "What should be different when it is done?", h("textarea", { rows: 4, required: true }), "Plain words. The roles work from this."),
      field("criteria", "How will you know it works?", h("textarea", { rows: 4 }), "One check on each line."),
      field("size", "Size", pick([["fix", "Fix: goes straight to the Builder"], ["feature", "Feature: the Designer writes a brief first"], ["project", "Project: a brief, then a plan"]])),
      field("risky", "Does it touch sign-in, input, money or production data?", pick([["no", "No"], ["yes", "Yes: a tester and a security review are added"]])),
      field("deploy", "Does it end in a deploy?", pick([["no", "No"], ["yes", "Yes: Ops prepares it and stops for you"]])),
      h("p", { class: "quiet" }, "Starting it makes a branch in a separate checkout and starts the first role. ", whatRuns(), " Relay never pushes or merges.")],
    "Create and start", async (values) => {
      const answer = await send("/api/tasks", { ...values, criteria: values.criteria.split("\n"), start: true });
      if (answer.ok) { location.hash = `#/task/${encodeURIComponent(answer.task)}`; }
      return answer;
    }));
}

export function worktrees(data) {
  const repos = data.repos || [];
  const ext = data.external_sessions || { enabled: false, sessions: [] };
  return h("div", { class: "page" },
    h("h1", null, "Worktrees"),
    h("p", { class: "lead" }, "Every git worktree across your registered projects, linked to its Relay task when one exists. Read-only: cleanup commands are shown for you to run in a terminal."),
    data.problem && h("p", { class: "alert" }, data.problem),
    !repos.length && h("p", { class: "none" }, "No registered projects yet. ", h("a", { href: "#/projects" }, "Add a project")),
    repos.map((repo) => h("section", { class: "group" },
      h("h2", null, repo.alias, h("span", null, String((repo.worktrees || []).length))),
      repo.problem
        ? h("p", { class: "quiet" }, `${repo.path}: ${repo.problem}`)
        : h("div", { class: "scroll", tabindex: 0 }, h("table", { class: "wide projects" },
          h("thead", null, h("tr", null, ["Branch", "Folder", "Status", "Task", "Cleanup"].map((col) => h("th", { scope: "col" }, col)))),
          h("tbody", null, repo.worktrees.map((wt) => h("tr", null,
            h("td", null, h("code", null, wt.branch), wt.head && h("span", { class: "detail" }, wt.head), wt.is_main && h("span", { class: "detail" }, "main checkout")),
            h("td", { "data-name": "Folder" }, h("code", null, wt.path)),
            h("td", { "data-name": "Status" }, !wt.exists ? "missing folder" : wt.bare ? "bare" : wt.dirty === null ? "status unavailable" : wt.dirty === 0 ? "clean" : `${count(wt.dirty, "change")} uncommitted`),
            h("td", { "data-name": "Task" }, wt.task ? [h("a", { href: `#/task/${encodeURIComponent(wt.task.id)}` }, wt.task.id), h("span", { class: "detail" }, wt.task.status)] : "ad-hoc"),
            h("td", { "data-name": "Cleanup" }, wt.cleanup ? command(wt.cleanup) : h("span", { class: "quiet" }, wt.is_main ? "keep" : wt.dirty === null ? "unavailable" : wt.dirty > 0 ? "dirty" : "in use"))))))))),
    ext.enabled && h("section", { class: "group" },
      h("h2", null, "External Claude sessions", h("span", null, String((ext.sessions || []).length))),
      !(ext.sessions || []).length
        ? h("p", { class: "quiet" }, "No recent external Claude Code sessions found in the last 24 hours.")
        : h("div", { class: "scroll", tabindex: 0 }, h("table", { class: "wide projects" },
          h("thead", null, h("tr", null, ["Session", "Folder", "State", "Updated", "Last note"].map((col) => h("th", { scope: "col" }, col)))),
          h("tbody", null, ext.sessions.map((s) => h("tr", null,
            h("td", null, h("b", null, s.tab)),
            h("td", { "data-name": "Folder" }, s.folder ? h("code", null, s.folder) : ""),
            h("td", { "data-name": "State" }, s.waiting ? "Waiting on you" : s.busy ? "Active" : "Idle"),
            h("td", { "data-name": "Updated" }, `${s.minutes}m ago`),
            h("td", { "data-name": "Last note" }, s.status || ""))))))));
}

// ---------------------------------------------------------------------------
// Activity and system
// ---------------------------------------------------------------------------

const wanted = { source: "", project: "" };

export function activity({ events, most }) {
  const list = h("div");
  const draw = () => {
    const kept = events.filter((event) => (!wanted.source || event.source === wanted.source) && (!wanted.project || event.project === wanted.project));
    const days = Map.groupBy ? Map.groupBy(kept, (event) => dayName(event.at)) : kept.reduce((map, event) => map.set(dayName(event.at), [...(map.get(dayName(event.at)) || []), event]), new Map());
    list.replaceChildren(...(kept.length ? [...days].map(([name, inside]) => h("section", { class: "group" }, h("h2", null, name), h("ol", { class: "events" }, inside.map((event) => eventLine(event, true))))) : [h("p", { class: "none" }, "Nothing recorded yet.")]),
      events.length === most ? h("p", { class: "quiet" }, `The latest ${most} events. Older ones are on each task.`) : "");
  };
  const change = (name) => (event) => { wanted[name] = event.target.value; draw(); };
  draw();
  return h("div", { class: "page" }, h("h1", null, "Activity"), h("p", { class: "lead" }, "What a role said, what Relay saw for itself, and what was decided."),
    h("div", { class: "filters" }, h("select", { "aria-label": "Kind", onchange: change("source") }, options([["", "Everything"], ...Object.entries(SOURCE)], wanted.source)),
      h("select", { "aria-label": "Project", onchange: change("project") }, options([["", "Every project"], ...getOverview().projects.map((project) => [project.alias, project.alias])], wanted.project))), list);
}

export function system({ health, settings }) {
  const LEVEL = { ok: "done", warn: "stopped", error: "bad" };
  const value = (item) => (item === null ? "not set" : typeof item === "object" ? Object.entries(item).map(([name, on]) => `${name.replaceAll("_", " ")}: ${on ? "yes" : "no"}`).join(", ") : String(item));
  const worst = health.findings.filter((finding) => finding.level !== "ok").length;
  return h("div", { class: "page" }, h("h1", null, worst ? `${count(worst, "thing")} to look at` : "Everything checks out"),
    h("p", { class: "lead" }, "The same checks as ", h("code", null, "relay doctor"), ". They change nothing. ", h("button", { type: "button", class: "link", onclick: () => look(true) }, "Check again")),
    h("ul", { class: "ready health" }, health.findings.map((finding) => h("li", { class: { ok: "yes", warn: "warn", error: "no" }[finding.level] }, icon(LEVEL[finding.level]), h("span", null, h("b", null, finding.check), " ", finding.message, finding.fix && h("span", { class: "detail" }, `To fix it: ${finding.fix}`))))),
    h("section", null, h("h2", null, "This Relay"), facts([["Version", settings.version], ["Installed", settings.live ? h("code", null, settings.live) : "not installed; running from a checkout"], ["Home", h("code", null, settings.home)],
      ["Can go back to", settings.kept.filter((one) => one !== settings.live).length ? [settings.kept.filter((one) => one !== settings.live).map((one) => h("code", { class: "stack" }, one)), command("relay rollback")] : "no earlier version is kept"]])),
    h("section", null, h("h2", null, "Works with"), h("ul", { class: "ready" }, settings.integrations.map((one) => h("li", { class: one.found ? "yes" : "unknown" }, icon(one.found ? "done" : "unknown"), h("span", null, h("b", null, one.name), ` ${one.found ? "found" : "not found"}, for ${one.for}`))))),
    h("section", null, h("h2", null, "Roles"), h("dl", { class: "roles" }, settings.roles.map((one) => h("div", null, h("dt", null, role(one.name)), h("dd", null, one.description, h("span", { class: "detail" }, `Runner: ${one.provider || "claude"}${one.sandbox ? ` (${one.sandbox})` : ""}${one.model ? `, model ${one.model}` : ""}. `, one.permission === "bypassPermissions" ? "Runs without asking permission" : `Permission mode ${one.permission}`, `, for up to ${count(one.minutes, "minute")}.`)))))),
    h("section", null, h("h2", null, "Settings"), h("p", { class: "quiet" }, "From config.yaml in Relay's home. Change them there."),
      h("div", { class: "scroll", tabindex: 0 }, h("table", { class: "wide settings" }, h("thead", null, h("tr", null, ["Setting", "In use", "Default"].map((name) => h("th", { scope: "col" }, name)))),
        h("tbody", null, settings.settings.map((one) => h("tr", { class: one.changed ? "own" : "" }, h("td", null, h("code", null, one.name)), h("td", { "data-name": "In use" }, value(one.value)), h("td", { class: "quiet", "data-name": "Default" }, one.known ? (one.changed ? value(one.default) : "same") : "not a setting Relay knows"))))))));
}
