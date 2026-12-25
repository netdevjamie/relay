// The pieces every page is made of. Text from tasks, reports and repositories
// is untrusted: it reaches the page through textContent only, never as markup.

export function h(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name === "class") node.className = value;
    else if (["value", "checked", "disabled", "open"].includes(name)) node[name] = value;
    else node.setAttribute(name, value === true ? "" : value);
  }
  add(node, children);
  return node;
}

function add(node, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false || child === "") continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

const SVG = "http://www.w3.org/2000/svg";

// Each state has a shape of its own, so none is told by colour alone.
const SHAPES = {
  needs_you: [["rect", { x: 2, y: 5, width: 12, height: 6, fill: "currentColor" }]],
  running: [["circle", { cx: 8, cy: 8, r: 5.2, fill: "none", stroke: "currentColor", "stroke-width": 1.8, "stroke-dasharray": "22 11" }]],
  handed_out: [["circle", { cx: 8, cy: 8, r: 5.2, fill: "none", stroke: "currentColor", "stroke-width": 1.6 }]],
  report_in: [["path", { d: "M4 2.5h5l3 3v8H4zM6 8h4M6 10.5h4", fill: "none", stroke: "currentColor", "stroke-width": 1.4 }]],
  stopped: [["path", { d: "M8 2.6 14 13H2zM8 6.6v3.2M8 11.2v.6", fill: "none", stroke: "currentColor", "stroke-width": 1.5, "stroke-linejoin": "round" }]],
  quiet: [["path", { d: "M8 2.6 14 13H2zM8 6.6v3.2M8 11.2v.6", fill: "none", stroke: "currentColor", "stroke-width": 1.5, "stroke-linejoin": "round" }]],
  done: [["path", { d: "m3 8.4 3.3 3.3L13 5", fill: "none", stroke: "currentColor", "stroke-width": 1.9 }]],
  abandoned: [["path", { d: "M3.5 8h9", fill: "none", stroke: "currentColor", "stroke-width": 1.9 }]],
  bad: [["path", { d: "m4 4 8 8M12 4l-8 8", fill: "none", stroke: "currentColor", "stroke-width": 1.9 }]],
  unknown: [["path", { d: "M5.6 6.2a2.4 2.4 0 1 1 3.3 2.2c-.6.3-.9.7-.9 1.4M8 11.8v.7", fill: "none", stroke: "currentColor", "stroke-width": 1.5 }]],
};

export function icon(name) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("class", `icon ${name}`);
  svg.setAttribute("aria-hidden", "true");
  for (const [tag, attributes] of SHAPES[name] || SHAPES.unknown) {
    const shape = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attributes)) shape.setAttribute(key, value);
    svg.append(shape);
  }
  return svg;
}

export function mark() {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 64 64");
  svg.setAttribute("class", "mark");
  svg.setAttribute("aria-hidden", "true");
  const group = document.createElementNS(SVG, "g");
  group.setAttribute("transform", "rotate(-8 32 32)");
  const parts = [
    ["rect", { x: 8.5, y: 8.5, width: 47, height: 47, rx: 10, stroke: "currentColor", "stroke-width": 5, fill: "none" }],
    ["path", { d: "M23.5 45.5V31.5A11 11 0 0 1 34.5 20.5H39.5", stroke: "currentColor", "stroke-width": 7, fill: "none" }],
    ["rect", { x: 34, y: 40, width: 12, height: 5.5, fill: "#ff5a1f" }]];
  for (const [tag, attributes] of parts) {
    const shape = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attributes)) shape.setAttribute(key, value);
    group.append(shape);
  }
  svg.append(group);
  return svg;
}

// --- words -----------------------------------------------------------------

export const STATE = {
  needs_you: "Needs you", running: "Working", handed_out: "Handed out", report_in: "Report in",
  stopped: "Stopped", quiet: "No sign of life", done: "Done", abandoned: "Abandoned",
};
const ROLE = { designer: "Designer", architect: "Architect", builder: "Builder", reviewer: "Reviewer", tester: "Tester",
  security: "Security", ops: "Ops", arbiter: "Arbiter", pentest: "Pentest", done: "Done" };
const WORK = { designer: "Brief", architect: "Plan", builder: "Build", reviewer: "Review", tester: "Test",
  security: "Security", ops: "Ops", arbiter: "Ruling", pentest: "Pentest" };

export const role = (phase) => ROLE[phase] || String(phase || "Unknown role");
export const work = (phase) => WORK[phase] || String(phase || "Step");
export const count = (number, one, many) => `${number} ${number === 1 ? one : many || one + "s"}`;
export const short = (commit) => String(commit || "").slice(0, 7);

const moment = (text) => {
  const date = new Date(/^\d{4}-\d\d-\d\d$/.test(text) ? `${text}T00:00` : text);
  return text && !Number.isNaN(date.getTime()) ? date : null;
};
const clock = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });
const day = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const dayYear = new Intl.DateTimeFormat(undefined, { year: "numeric", month: "short", day: "numeric" });
const full = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium" });

export function dayName(text) {
  const date = moment(text);
  if (!date) return "Undated";
  const today = new Date();
  if (date.toDateString() === today.toDateString()) return "Today";
  today.setDate(today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return "Yesterday";
  return (date.getFullYear() === new Date().getFullYear() ? day : dayYear).format(date);
}

export function when(text, onlyClock) {
  const date = moment(text);
  if (!date) return h("span", { class: "quiet" }, "time not recorded");
  const named = dayName(text);
  const words = onlyClock || named === "Today" ? clock.format(date) : `${named}, ${clock.format(date)}`;
  return h("time", { datetime: text, title: full.format(date) }, words);
}

export function lasted(seconds) {
  if (seconds === null || seconds === undefined) return null;
  if (seconds < 1) return "under 1 s";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return hours < 48 ? `${hours} h ${minutes % 60} min` : `${Math.floor(hours / 24)} days`;
}

export function since(text) {
  const date = moment(text);
  return date ? lasted(Math.max(1, (Date.now() - date.getTime()) / 1000)) : null;
}

// --- the track: what ran, in the order it ran --------------------------------

const MOST_CELLS = 5;
const WENT = { ok: "", bad: ": sent back", open: ": not finished" };

export function track(steps, state, all) {
  const shown = all ? steps : steps.slice(-MOST_CELLS);
  const hidden = steps.length - shown.length;
  const label = steps.map(([phase, went]) => work(phase) + WENT[went]).join(", ");
  const cells = shown.map(([phase, went], at) => {
    const last = at === shown.length - 1;
    const here = last && state === "needs_you" ? "you" : went === "open" ? state : went;
    return h("span", { class: `cell ${here}${went === "bad" ? " bad" : ""}` }, work(phase), went === "bad" && icon("bad"));
  });
  return h("div", { class: "track", role: "img", "aria-label": label ? `Steps: ${label}` : "No steps yet" },
    hidden > 0 && h("span", { class: "more" }, `${hidden} before`), cells);
}

// --- reports: blocks the server has already taken apart ------------------------

const spans = (list) => (list || []).map((span) =>
  span.kind === "code" ? h("code", null, span.text) : span.kind === "strong" ? h("strong", null, span.text) : span.text);

// Plain text in which only `code` is marked.
export const ticks = (text) => String(text).split(/`([^`]+)`/).map((part, at) => (at % 2 ? h("code", null, part) : part));

export function blocks(list) {
  return (list || []).map((block) => {
    if (block.kind === "heading") return h(`h${Math.min(6, block.level + 2)}`, null, spans(block.spans));
    if (block.kind === "code" && block.header) return h("details", null, h("summary", null, "Report header"), h("pre", { tabindex: 0 }, h("code", null, block.text)));
    if (block.kind === "code") return h("pre", { tabindex: 0 }, h("code", null, block.text));
    if (block.kind === "quote") return h("blockquote", null, spans(block.spans));
    if (block.kind === "rule") return h("hr");
    if (block.kind === "table") {
      return h("div", { class: "scroll", tabindex: 0 }, h("table", null,
        h("thead", null, h("tr", null, block.header.map((cell) => h("th", { scope: "col" }, spans(cell))))),
        h("tbody", null, block.rows.map((row) => h("tr", null, row.map((cell) => h("td", null, spans(cell))))))));
    }
    if (block.kind === "list") {
      return h("ul", { class: "listed" }, block.items.map((item) =>
        h("li", { class: `depth${Math.min(3, item.depth)}` }, item.marker && h("span", { class: "marker" }, item.marker), h("span", null, spans(item.spans)))));
    }
    return h("p", null, spans(block.spans));
  });
}

export function command(text) {
  const said = h("span", { class: "copied", role: "status" });
  return h("span", { class: "command" }, h("code", null, text),
    h("button", { type: "button", class: "plain", onclick: async () => {
      try { await navigator.clipboard.writeText(text); said.textContent = "Copied"; } catch { said.textContent = "Select it to copy"; }
      setTimeout(() => { said.textContent = ""; }, 1600);
    } }, "Copy"), said);
}
