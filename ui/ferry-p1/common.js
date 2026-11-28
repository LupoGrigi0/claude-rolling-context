// Context Observatory v0.3 — shared module (common.js)
// Native ES module. No build step, no CDN, no external libraries.
// Everything every tab needs: fetch with schema check, theme tokens, the ONE
// type -> colour map, number formatting, a tiny SVG chart toolkit, the
// Explain-mode registry, and the proposal composer (D-03).
// SHELL.md documents every export. Change an export = change SHELL.md.

export const UI_VERSION = "0.3.2";

/* =========================================================================
   1. Fetch with schema check (Cairn's canary)
   ========================================================================= */

// Server API schemas this page understands. v2 = the P1 server; v3 = the
// v0.3 data API ("ferry-observatory.v3": events/event/window/archive/voice). A response with any other
// schema is NOT drawn; the caller gets {ok:false, kind:"schema"}.
export const ACCEPTED_SCHEMAS = ["ferry-p1.v2", "ferry-observatory.v3"];

// Last schema / server version seen, for the footer canary.
export const seen = { schema: null, server_version: null, errors: {} };

/**
 * getJSON(path, opts) -> Promise<Result>. Never throws.
 *   path: "api/v1/series?since=…" (leading "/" is stripped: relative to the page)
 *   opts.accept: schema list (default ACCEPTED_SCHEMAS); opts.timeoutMs (15000)
 * Result, success:  {ok:true,  data, schema, status}
 * Result, failure:  {ok:false, kind, message, status, schema, data}
 *   kind: "unreachable" | "timeout" | "not-json" | "not-found" | "http" | "schema"
 *   "not-found" (HTTP 404) means the endpoint is not served by this server
 *   (yet): show it as "not built yet", never as zero.
 */
export async function getJSON(path, opts = {}) {
  const accept = opts.accept || ACCEPTED_SCHEMAS;
  const url = String(path).replace(/^\/+/, "");
  const ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
  const timer = ctl ? setTimeout(() => ctl.abort(), opts.timeoutMs || 15000) : null;
  let r;
  try {
    r = await fetch(url, { cache: "no-store", signal: ctl ? ctl.signal : undefined });
  } catch (e) {
    clearTimeout(timer);
    const kind = e && e.name === "AbortError" ? "timeout" : "unreachable";
    return fail(url, kind, kind === "timeout"
      ? `${url}: no answer within ${Math.round((opts.timeoutMs || 15000) / 1000)} s`
      : `${url}: could not reach this page's server (${e && e.name})`);
  }
  clearTimeout(timer);
  let j = null;
  const text = await r.text().catch(() => "");
  try { j = JSON.parse(text); } catch (e) { j = null; }
  if (r.status === 404) {
    return fail(url, "not-found", `${url}: not served by this server (HTTP 404). Not built yet, or an older server.`, r.status, j);
  }
  if (j === null || typeof j !== "object") {
    return fail(url, "not-json", `${url}: HTTP ${r.status} (${r.headers.get("content-type") || "no content-type"}) but not JSON`, r.status);
  }
  const schema = j.schema ?? null;
  if (schema) seen.schema = schema;
  if (j.server_version) seen.server_version = j.server_version;
  if (!accept.includes(schema)) {
    return fail(url, "schema", `This page's server speaks API ${schema || "unknown"}; this page understands ${accept.join(" / ")}. Not drawing ${url}.`, r.status, j, schema);
  }
  if (!r.ok) {
    return fail(url, "http", `${url}: HTTP ${r.status}${j.error ? " (" + j.error + ")" : ""}`, r.status, j, schema);
  }
  delete seen.errors[url.split("?")[0]];
  return { ok: true, data: j, schema, status: r.status };
}
function fail(url, kind, message, status = 0, data = null, schema = null) {
  seen.errors[url.split("?")[0]] = { kind, message };
  return { ok: false, kind, message, status, data, schema };
}

/**
 * pick(obj, "a.b.0.c", fallback) — safe deep read for graceful degradation.
 * Returns fallback when any step is missing (undefined). A present null stays null:
 * blank is not zero, and a blank the server SENT is not a field that is MISSING.
 */
export function pick(obj, path, fallback = undefined) {
  let cur = obj;
  for (const k of String(path).split(".")) {
    if (cur === null || cur === undefined || typeof cur !== "object" || !(k in cur)) return fallback;
    cur = cur[k];
  }
  return cur === undefined ? fallback : cur;
}
/** arr(x): x if it is an array, else []. */
export const arr = x => (Array.isArray(x) ? x : []);

/* =========================================================================
   2. Formatting. Numbers are tabular (class "num"); blank is not zero.
   ========================================================================= */

export const BLANK = "—";
const nf = new Intl.NumberFormat("en-US");
const MINUS = "−";

/** fmt(n, blank="—"): 391949 -> "391,949". null/undefined/NaN -> blank. */
export function fmt(n, blank = BLANK) {
  if (n === null || n === undefined || n === "" || Number.isNaN(+n)) return blank;
  const v = +n;
  return v < 0 ? MINUS + nf.format(-v) : nf.format(v);
}
/** fmtSigned(n): "+1,234" / "−1,234" / "0" (true minus sign). */
export function fmtSigned(n, blank = BLANK) {
  if (n === null || n === undefined || Number.isNaN(+n)) return blank;
  return (+n > 0 ? "+" : "") + fmt(n);
}
/** fmtK(n): compact tokens: 950 -> "950", 391949 -> "392k", 1200000 -> "1.2M". */
export function fmtK(n, blank = BLANK) {
  if (n === null || n === undefined || Number.isNaN(+n)) return blank;
  const v = Math.abs(+n), s = +n < 0 ? MINUS : "";
  if (v >= 1e6) return s + trim(v / 1e6, v >= 1e7 ? 0 : 2) + "M";
  if (v >= 1e3) return s + trim(v / 1e3, v >= 1e5 ? 0 : 1) + "k";
  return s + String(Math.round(v));
}
function trim(x, d) { return (+x.toFixed(d)).toString(); }
/** fmtPct(fraction, digits=1): 0.3919 -> "39.2%". */
export function fmtPct(f, digits = 1, blank = BLANK) {
  if (f === null || f === undefined || Number.isNaN(+f)) return blank;
  return (f * 100).toFixed(digits) + "%";
}
const pad = n => String(n).padStart(2, "0");
/** tUTC(epochSec, withDate=false): "05:42:01Z" or "2026-11-26 05:42:01Z". */
export function tUTC(t, withDate = false) {
  if (t === null || t === undefined || !isFinite(t)) return BLANK;
  const d = new Date(t * 1000);
  const hms = `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}Z`;
  return withDate ? `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${hms}` : hms;
}
/** tShort(epochSec, spanSec): axis label sized to the visible span. */
export function tShort(t, span = 0) {
  const d = new Date(t * 1000);
  if (span > 3 * 86400) return `${d.getUTCMonth() + 1}/${d.getUTCDate()}`;
  if (span > 86400) return `${d.getUTCMonth() + 1}/${d.getUTCDate()} ${pad(d.getUTCHours())}h`;
  return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}
/** fmtDur(sec): "45 s", "36 min", "2.4 h", "1.5 d". */
export function fmtDur(sec, blank = BLANK) {
  if (sec === null || sec === undefined || !isFinite(sec)) return blank;
  sec = Math.max(0, Math.round(sec));
  if (sec < 90) return sec + " s";
  if (sec < 5400) return Math.round(sec / 60) + " min";
  if (sec < 172800) return (sec / 3600).toFixed(1) + " h";
  return (sec / 86400).toFixed(1) + " d";
}
/** esc(s): HTML-escape. Use on EVERY server string placed in innerHTML. */
export const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
/** shortModel("claude-opus-5-5-20261101") -> "opus-5-5". */
export const shortModel = m => String(m || "").replace(/^claude-/, "").replace(/-\d{8}$/, "");
/** numHTML(text): wrap in a tabular-nums span. */
export const numHTML = t => `<span class="num">${t}</span>`;

/** D-14 tags. */
export const TAG_OK = `<span class="tag ok">AVAILABLE TODAY</span>`;
export const tagReq = what => `<span class="tag req">REQUIRES: ${esc(what)}</span>`;
export const tagHyp = (what = "no noise floor measured yet") => `<span class="tag hyp">HYPOTHESIS: ${esc(what)}</span>`;

/* =========================================================================
   3. Theme tokens and the ONE type -> colour map
   ========================================================================= */

// Families = who put it there. Each event type belongs to exactly one family.
// Colours validated with the dataviz validator (2026-11-26):
//   dark  #3987e5,#d95926,#199e70,#f0c000,#ff5fa2,#c4b5fd  ALL-PAIRS: CVD worst ΔE 9.4 PASS,
//         normal-vision worst 16.5 PASS, contrast vs surface >= 3:1 PASS
//         (lightness band FAILS on purpose: brighter than the band reads on Lupo's black).
//   light #58a6f0,#c2410c,#13a372,#ecbc00,#e8509f,#231a63  normal-vision worst 18.4 PASS,
//         CVD worst ΔE 5.4 (deutan, magenta<->aqua) FAIL -> SECONDARY ENCODING REQUIRED in
//         light mode: legend + direct labels + tooltip. Never colour alone.
export const FAMILIES = {
  zara:    { label: "Zara (her own words and thinking)", short: "Zara",   dark: "#c4b5fd", light: "#231a63" },
  lupo:    { label: "Lupo",                              short: "Lupo",   dark: "#3987e5", light: "#58a6f0" },
  others:  { label: "Other minds and messages",          short: "Others", dark: "#d95926", light: "#c2410c" },
  tools:   { label: "Tools (calls and results)",         short: "Tools",  dark: "#199e70", light: "#13a372" },
  system:  { label: "System and harness",                short: "System", dark: "#f0c000", light: "#ecbc00" },
  ferry:   { label: "Ferry (index of what was yeeted, and Ferry's own events)", short: "Ferry", dark: "#ff5fa2", light: "#e8509f" },
  other:   { label: "Other / unclassified",              short: "Other",  dark: "#8a8f98", light: "#7a7f88" },
  private: { label: "Private (D-01): size only, never content", short: "Private", dark: "#4a4d52", light: "#b9bcc2" },
};
export const FAMILY_ORDER = ["zara", "lupo", "others", "tools", "system", "ferry", "other", "private"];

// Event types from the spec's /api/v1/events list. alpha separates registers
// inside one family (e.g. Zara final vs narration vs thinking) WITHOUT a new hue.
export const TYPES = {
  "user-lupo-terminal":  { family: "lupo",   label: "Lupo, terminal",            alpha: 1 },
  "user-lupo-web":       { family: "lupo",   label: "Lupo, web bridge",          alpha: 0.7 },
  "doorbell":            { family: "others", label: "Doorbell (HACS channel)",   alpha: 0.6 },
  "peer":                { family: "others", label: "Peer message",              alpha: 1 },
  "hacs-message-read":   { family: "others", label: "HACS message read",         alpha: 0.8 },
  "task-notification":   { family: "others", label: "Task notification",         alpha: 0.5 },
  "agent-return":        { family: "others", label: "Agent / workflow return",   alpha: 0.7 },
  "system":              { family: "system", label: "System / reminder",         alpha: 1 },
  "compact-summary":     { family: "system", label: "Compaction summary",        alpha: 0.7 },
  "zara-text-final":     { family: "zara",   label: "Zara, final text",          alpha: 1 },
  "zara-text-narration": { family: "zara",   label: "Zara, narration",           alpha: 0.7 },
  "zara-thinking":       { family: "zara",   label: "Zara, thinking",            alpha: 0.6 },   // .45 read as private grey on black
  "tool-call":           { family: "tools",  label: "Tool call",                 alpha: 0.65 },
  "tool-result":         { family: "tools",  label: "Tool result",               alpha: 1 },
  "ferry-index":         { family: "ferry",  label: "Carried by Ferry: index of what was yeeted", alpha: 1 },
  "other":               { family: "other",  label: "Other",                     alpha: 1 },
  "private":             { family: "private", label: "Private (D-01)",           alpha: 1 },
};
// Speakers (Now's "who put it there") map onto the same families.
export const SPEAKERS = { zara: "zara", lupo: "lupo", "other-minds": "others", others: "others", tools: "tools", system: "system", ferry: "ferry" };

/**
 * typeInfo(type, {private}) -> {type, base, family, label, alpha, color, colorVar}
 *   "tool-call:Bash" -> base "tool-call", label "Tool call: Bash".
 *   Unknown types fall to family "other". private:true overrides to grey.
 *   color is "var(--fam-<family>)" (follows the theme); use resolveColor() for a hex.
 */
export function typeInfo(type, opts = {}) {
  const t = String(type || "other");
  const [base, sub] = t.includes(":") ? [t.slice(0, t.indexOf(":")), t.slice(t.indexOf(":") + 1)] : [t, null];
  const def = opts.private ? TYPES.private : (TYPES[base] || TYPES.other);
  const label = (!opts.private && sub) ? `${def.label}: ${sub}` : (TYPES[base] || opts.private ? def.label : `Other (${t})`);
  return { type: t, base, family: def.family, label, alpha: def.alpha,
           color: `var(--fam-${def.family})`, colorVar: `--fam-${def.family}` };
}
/** typeColor(type, {private}) -> "var(--fam-…)" for style="fill:…". */
export const typeColor = (type, opts) => typeInfo(type, opts).color;
/** FERRY_COLOR / PRIVATE_COLOR / ALARM_COLOR: CSS var strings. */
export const FERRY_COLOR = "var(--fam-ferry)";
export const PRIVATE_COLOR = "var(--fam-private)";
export const ALARM_COLOR = "var(--alarm)";
/** A main-chain drop that no Ferry curation explains (compaction, or unknown). Never painted Ferry pink. */
export const NOT_FERRY_DROP_COLOR = "var(--fam-other)";
export const NOT_FERRY_DROP_LABEL = "drop, not Ferry";
/** Spec: a gap between consecutive events longer than this is drawn as a seam (Events, Voice). */
export const GAP_SEAM_S = 600;

// SERIES: colours for non-type series (Voice's metric lines). Validated with the dataviz validator,
// --pairs all, 2026-11-27: dark #3987e5,#d95926,#199e70 on #0d0e10: CVD worst 9.4, normal 20.9, all PASS;
// light #2a78d6,#eb6834,#1baf7a on #fff: CVD 9.2, normal 24.0 PASS, aqua contrast 2.82 (WARN, relief:
// every line also carries its own dash pattern and a legend). A 4th slot fails every candidate tried
// (normal-vision < 15 or CVD < 6), so there are THREE series slots, never more.
export const SERIES = [
  { color: "var(--ser-1)", dash: null,      css: "solid"  },
  { color: "var(--ser-2)", dash: "6 3",     css: "dashed" },
  { color: "var(--ser-3)", dash: "1.5 2.5", css: "dotted" },
];
/** resolveColor("var(--x)" | "--x" | "#hex") -> computed colour string. */
export function resolveColor(c) {
  const m = /^var\((--[^)]+)\)$/.exec(c) || /^(--.+)$/.exec(c);
  if (!m) return c;
  return getComputedStyle(document.documentElement).getPropertyValue(m[1]).trim();
}
export const cssVar = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// UI tokens. Dark is the default (Lupo: black background). Light is supported.
const TOKENS = {
  dark: {
    "--bg": "#000000", "--surface": "#0d0e10", "--surface-2": "#16181b", "--ink": "#f2f2f0",
    "--muted": "#a9adb5", "--faint": "#6c7079", "--rule": "#26292e", "--grid": "#1c1e22",
    "--accent": "#c4b5fd", "--focus": "#ffffff", "--alarm": "#ff6b6b", "--alarm-bg": "#2a0d0d",
    "--warn": "#f0c000", "--warn-bg": "#241d02", "--ok": "#4cc38a",
    "--req": "#f5c088", "--req-bg": "#2a1f12", "--tip-bg": "#1b1d21", "--hatch": "rgba(255,255,255,.22)",
    "--trigger": "#ff6b6b", "--target": "#c4b5fd", "--window": "#8a8f98", "--model": "#f0c000",
    "--ser-1": "#3987e5", "--ser-2": "#d95926", "--ser-3": "#199e70",
  },
  light: {
    "--bg": "#fbfbf9", "--surface": "#ffffff", "--surface-2": "#f1f0ec", "--ink": "#141518",
    "--muted": "#55595f", "--faint": "#8d9199", "--rule": "#dedcd6", "--grid": "#eceae5",
    "--accent": "#231a63", "--focus": "#000000", "--alarm": "#b42318", "--alarm-bg": "#fde8e6",
    "--warn": "#8a5a00", "--warn-bg": "#fff4d6", "--ok": "#16794c",
    "--req": "#8a4b0b", "--req-bg": "#fbf3e8", "--tip-bg": "#ffffff", "--hatch": "rgba(0,0,0,.22)",
    "--trigger": "#b42318", "--target": "#231a63", "--window": "#6b7280", "--model": "#8a5a00",
    "--ser-1": "#2a78d6", "--ser-2": "#eb6834", "--ser-3": "#1baf7a",
  },
};
for (const f of Object.keys(FAMILIES)) { TOKENS.dark["--fam-" + f] = FAMILIES[f].dark; TOKENS.light["--fam-" + f] = FAMILIES[f].light; }
export { TOKENS };

/** installTheme(): writes the token <style> once. The shell calls it; tabs never need to. */
export function installTheme() {
  if (document.getElementById("co-tokens")) return;
  const decl = o => Object.entries(o).map(([k, v]) => `${k}:${v}`).join(";");
  const st = document.createElement("style");
  st.id = "co-tokens";
  st.textContent = `:root{color-scheme:dark;${decl(TOKENS.dark)}}
:root[data-theme="light"]{color-scheme:light;${decl(TOKENS.light)}}`;
  document.head.prepend(st);
}
const THEME_KEY = "co-theme";
/** getTheme() -> "dark" | "light". Default dark. */
export function getTheme() {
  try { const t = localStorage.getItem(THEME_KEY); if (t === "light" || t === "dark") return t; } catch (e) {}
  return "dark";
}
const themeSubs = new Set();
/** setTheme("dark"|"light"): applies, remembers (per viewer), notifies onTheme subscribers. */
export function setTheme(t) {
  document.documentElement.setAttribute("data-theme", t);
  try { localStorage.setItem(THEME_KEY, t); } catch (e) {}
  themeSubs.forEach(fn => { try { fn(t); } catch (e) { console.error(e); } });
}
/** onTheme(fn) -> unsubscribe. Redraw anything that baked resolved colours. */
export function onTheme(fn) { themeSubs.add(fn); return () => themeSubs.delete(fn); }

/* =========================================================================
   4. Tiny SVG chart toolkit
   ========================================================================= */

export const SVGNS = "http://www.w3.org/2000/svg";

/** svgEl(tag, attrs, parent?) -> element. attrs.style may be an object or string; attrs.text sets textContent. */
export function svgEl(tag, attrs = {}, parent = null) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "text") el.textContent = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else el.setAttribute(k, v);
  }
  if (parent) parent.appendChild(el);
  return el;
}

/**
 * createSVG(container, {height, label}) -> {svg, width, height, resize(h?)}
 * Width = the container's width (full width, px-exact viewBox). Height in px.
 */
export function createSVG(container, { height = 300, label = "" } = {}) {
  const svg = svgEl("svg", { role: "img", "aria-label": label, class: "co-svg" }, container);
  const api = { svg, width: 0, height: 0 };
  api.resize = (h = api.height || height) => {
    api.width = Math.max(200, Math.floor(container.clientWidth || 320));
    api.height = Math.round(h);
    svg.setAttribute("viewBox", `0 0 ${api.width} ${api.height}`);
    svg.setAttribute("width", api.width);
    svg.setAttribute("height", api.height);
    return api;
  };
  api.clear = () => { while (svg.firstChild) svg.removeChild(svg.firstChild); };
  return api.resize(height);
}

/** niceStep(span, n): a 1/2/2.5/5×10^k step giving about n intervals. */
export function niceStep(span, n = 5) {
  if (!(span > 0)) return 1;
  const raw = span / Math.max(1, n), p = Math.pow(10, Math.floor(Math.log10(raw)));
  const m = raw / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p;
}
/** ticks(d0, d1, n): nice tick values inside [d0, d1]. */
export function ticks(d0, d1, n = 5) {
  const lo = Math.min(d0, d1), hi = Math.max(d0, d1), st = niceStep(hi - lo, n);
  const out = [];
  for (let v = Math.ceil(lo / st) * st; v <= hi + st * 1e-9; v += st) out.push(+v.toFixed(10));
  return out;
}

/**
 * scaleLinear([d0,d1], [r0,r1]) -> s(v). s.invert(px), s.domain(), s.range(),
 * s.ticks(n), s.copy(), s.clamp(true) (clamps output to range).
 */
export function scaleLinear(domain = [0, 1], range = [0, 1]) {
  let [d0, d1] = domain, [r0, r1] = range, clampOn = false;
  const s = v => {
    let out = r0 + ((v - d0) / ((d1 - d0) || 1)) * (r1 - r0);
    if (clampOn) out = Math.max(Math.min(r0, r1), Math.min(Math.max(r0, r1), out));
    return out;
  };
  s.invert = px => d0 + ((px - r0) / ((r1 - r0) || 1)) * (d1 - d0);
  s.domain = (d) => (d ? ([d0, d1] = d, s) : [d0, d1]);
  s.range = (r) => (r ? ([r0, r1] = r, s) : [r0, r1]);
  s.ticks = (n = 5) => ticks(d0, d1, n);
  s.copy = () => scaleLinear([d0, d1], [r0, r1]).clamp(clampOn);
  s.clamp = (c = true) => (clampOn = c, s);
  return s;
}

/**
 * scaleBand(keys, [r0,r1], {padding}) -> s(key) = left px; s.bandwidth(); s.keys().
 * For lanes and event-sequence axes with discrete slots.
 */
export function scaleBand(keys, range, { padding = 0.1 } = {}) {
  const [r0, r1] = range, n = Math.max(1, keys.length), step = (r1 - r0) / n;
  const idx = new Map(keys.map((k, i) => [k, i]));
  const s = k => r0 + (idx.get(k) ?? 0) * step + step * padding / 2;
  s.bandwidth = () => step * (1 - padding);
  s.step = () => step;
  s.keys = () => keys.slice();
  return s;
}

/**
 * axisY(g, y, {x, x2, n, format, grid, label}) — left axis: tick labels right-aligned
 * at x-4, optional gridlines from x to x2. format defaults to fmtK.
 */
export function axisY(g, y, { x = 40, x2 = null, n = 5, format = fmtK, grid = true, label = null } = {}) {
  for (const v of y.ticks(n)) {
    const py = y(v);
    if (grid && x2 !== null) svgEl("line", { x1: x, x2, y1: py, y2: py, class: "co-grid" }, g);
    svgEl("text", { x: x - 4, y: py + 4, "text-anchor": "end", class: "co-tick", text: format(v) }, g);
  }
  if (label) svgEl("text", { x: 2, y: Math.min(...y.range()) - 6, class: "co-axislabel", text: label }, g);
}
/**
 * axisX(g, x, {y, n, format, tickValues, label}) — bottom axis. First/last labels are
 * anchored inward so they never clip. format(v, span) defaults to tShort (epoch seconds).
 */
export function axisX(g, x, { y = 0, n = 5, format = null, tickValues = null, label = null } = {}) {
  const [d0, d1] = x.domain(), span = Math.abs(d1 - d0);
  const vals = tickValues || x.ticks(n);
  const f = format || (v => tShort(v, span));
  const [r0, r1] = x.range();
  svgEl("line", { x1: r0, x2: r1, y1: y, y2: y, class: "co-axis" }, g);
  let lastRight = -Infinity;      // collision guard: a label that would overlap the previous one is dropped
  vals.forEach(v => {
    const px = x(v);
    if (px < r0 - 0.5 || px > r1 + 0.5) return;
    svgEl("line", { x1: px, x2: px, y1: y, y2: y + 4, class: "co-axis" }, g);
    const t = f(v, span), w = textW(t);
    const anchor = px - r0 < w / 2 + 2 ? "start" : r1 - px < w / 2 + 2 ? "end" : "middle";
    const left = anchor === "start" ? px : anchor === "end" ? px - w : px - w / 2;
    if (left < lastRight + 6) return;
    lastRight = left + w;
    svgEl("text", { x: px, y: y + 16, "text-anchor": anchor, class: "co-tick", text: t }, g);
  });
  if (label) svgEl("text", { x: r1, y: y + 32, "text-anchor": "end", class: "co-axislabel", text: label }, g);
}

/** textW(text, px=12): an estimate of rendered width for 12 px tabular UI text (no layout pass). */
export const textW = (t, px = 12) => String(t).length * px * 0.58;

/**
 * createLabelPlacer({x0, x1, rows=2, gap=8, align="centre"}) -> place(px, text) -> {x, anchor, row} | null
 * One shared, greedy, collision-free placer for seam labels (Tide, Events, Voice). Call place() in
 * priority order (most important first); a label that fits no row returns null and is counted in
 * placer.hidden, so the chart can say "N labels hidden: zoom in".
 *   align "centre": the label is centred on px (clamped inside [x0, x1]).
 *   align "beside": the label starts just right of px, or ends just left of it when it does not fit.
 */
export function createLabelPlacer({ x0, x1, rows = 2, gap = 8, align = "centre" } = {}) {
  const taken = Array.from({ length: rows }, () => []);
  const place = (px, text) => {
    const w = textW(text);
    let a, anchor, tx;
    if (align === "beside") {
      const right = px + 3 + w <= x1;
      a = right ? px + 3 : px - 3 - w; anchor = right ? "start" : "end"; tx = right ? px + 3 : px - 3;
    } else {
      const c = Math.max(x0 + 1 + w / 2, Math.min(x1 - 1 - w / 2, px));
      a = c - w / 2; anchor = "middle"; tx = c;
    }
    const b = a + w;
    for (let r = 0; r < rows; r++) {
      if (taken[r].every(([u, v]) => b + gap < u || a > v + gap)) { taken[r].push([a, b]); return { x: tx, anchor, row: r }; }
    }
    place.hidden++;
    return null;
  };
  place.hidden = 0;
  return place;
}

/**
 * hLine(g, y, value, {x1, x2, color, dash, label, labelSide, width}) — a horizontal
 * marker (trigger, target, window). The label sits ABOVE the line at the left
 * (labelSide "left") or right; it gets a surface-coloured halo so it stays legible.
 * Returns {line, text}. Lines outside the y-range are not drawn (returns null).
 */
export function hLine(g, y, value, { x1, x2, color = "var(--muted)", dash = "6 3", label = null, labelSide = "left", width = 1.25, below = false } = {}) {
  if (value === null || value === undefined || !isFinite(value)) return null;
  const py = y(value), [ra, rb] = y.range();
  if (py < Math.min(ra, rb) - 0.5 || py > Math.max(ra, rb) + 0.5) return null;
  const line = svgEl("line", { x1, x2, y1: py, y2: py, "stroke-dasharray": dash || null, "stroke-width": width, style: { stroke: color } }, g);
  let text = null;
  if (label) {
    const tx = labelSide === "right" ? x2 - 2 : x1 + 4;
    text = svgEl("text", { x: tx, y: below ? py + 14 : py - 5, "text-anchor": labelSide === "right" ? "end" : "start", class: "co-marklabel", style: { fill: color }, text: label }, g);
  }
  return { line, text };
}
/** vLine(g, x, value, {y1, y2, color, dash, label, width}) — vertical seam (curation, model change). */
export function vLine(g, x, value, { y1, y2, color = "var(--muted)", dash = null, label = null, width = 1.25 } = {}) {
  const px = x(value), [ra, rb] = x.range();
  if (px < Math.min(ra, rb) - 0.5 || px > Math.max(ra, rb) + 0.5) return null;
  const line = svgEl("line", { x1: px, x2: px, y1, y2, "stroke-dasharray": dash, "stroke-width": width, style: { stroke: color } }, g);
  let text = null;
  if (label) text = svgEl("text", { x: px + 3, y: y1 + 12, class: "co-marklabel", style: { fill: color }, text: label }, g);
  return { line, text };
}

/** ensureHatch(svg, id="co-hatch") -> "url(#id)". A 45° hatch for ESTIMATES (never for measurements). */
export function ensureHatch(svg, id = "co-hatch", color = "var(--hatch)") {
  if (!svg.querySelector("#" + id)) {
    const defs = svg.querySelector("defs") || svgEl("defs", {}, svg);
    const p = svgEl("pattern", { id, width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
    svgEl("line", { x1: 0, y1: 0, x2: 0, y2: 6, "stroke-width": 2.5, style: { stroke: color } }, p);
  }
  return `url(#${id})`;
}

/**
 * createTooltip(container) -> {show(html, clientX, clientY), hide(), el}
 * container must be position:relative (the shell's .co-chart is). Clamped inside
 * the container; flips below the pointer near the top. html is trusted: esc() server strings.
 */
export function createTooltip(container) {
  const el = document.createElement("div");
  el.className = "co-tip";
  el.setAttribute("role", "status");
  el.hidden = true;
  container.appendChild(el);
  return {
    el,
    show(html, cx, cy) {
      el.innerHTML = html;
      el.hidden = false;
      const r = container.getBoundingClientRect();
      const w = el.offsetWidth, h = el.offsetHeight;
      let x = cx - r.left + 12, y = cy - r.top - h - 12;
      if (x + w > r.width - 4) x = Math.max(4, cx - r.left - w - 12);
      if (y < 4) y = cy - r.top + 16;
      el.style.left = Math.max(4, x) + "px";
      el.style.top = Math.max(4, y) + "px";
    },
    hide() { el.hidden = true; },
  };
}

/**
 * zoomPan(el, opts) — wheel/drag/pinch zoom+pan on ONE axis (x by default).
 *   opts.get()        -> [d0, d1] current domain
 *   opts.set([d0,d1]) -> apply it and redraw (called on every gesture frame)
 *   opts.plot()       -> {left, width} of the plot area in px RELATIVE to el (default: whole el)
 *   opts.bounds       -> [min, max] (or a function returning it): the domain never leaves it
 *   opts.minSpan      -> smallest span allowed (domain units)
 *   opts.axis         -> "x" (default) or "y" (uses clientY / top / height; up = larger)
 * Desktop: wheel zooms around the cursor (shift+wheel or horizontal wheel pans), drag pans.
 * Touch: one-finger HORIZONTAL drag pans (vertical scrolls the page: el gets
 * touch-action:pan-y), two-finger pinch zooms. A drag of >5px swallows the
 * following click, so tap-to-select still works.
 * Returns {reset(), destroy()}. reset() sets the domain to bounds.
 */
export function zoomPan(el, opts) {
  const axis = opts.axis || "x";
  const bounds = () => (typeof opts.bounds === "function" ? opts.bounds() : opts.bounds) || opts.get();
  const plot = () => (opts.plot ? opts.plot() : (axis === "x" ? { left: 0, width: el.clientWidth } : { top: 0, height: el.clientHeight }));
  const pos = (ev) => {
    const r = el.getBoundingClientRect(), p = plot();
    if (axis === "x") return ((ev.clientX - r.left) - p.left) / (p.width || 1);
    return 1 - ((ev.clientY - r.top) - p.top) / (p.height || 1);
  };
  const clampDom = ([a, b]) => {
    const [lo, hi] = bounds(), full = hi - lo;
    let span = Math.min(full, Math.max(opts.minSpan || full / 1e4, b - a));
    let c = (a + b) / 2;
    a = c - span / 2; b = c + span / 2;
    if (a < lo) { b += lo - a; a = lo; }
    if (b > hi) { a -= b - hi; b = hi; }
    return [Math.max(lo, a), Math.min(hi, b)];
  };
  const zoomAt = (f, k) => { // f = fraction along axis, k = factor (<1 zooms in)
    const [a, b] = opts.get(), at = a + f * (b - a);
    opts.set(clampDom([at - (at - a) * k, at + (b - at) * k]));
  };
  const panBy = (frac) => { const [a, b] = opts.get(), d = frac * (b - a); opts.set(clampDom([a - d, b - d])); };

  const onWheel = (ev) => {
    if (Math.abs(ev.deltaX) > Math.abs(ev.deltaY) || ev.shiftKey) {
      ev.preventDefault();
      const w = axis === "x" ? (plot().width || 1) : (plot().height || 1);
      panBy(-(ev.deltaX || ev.deltaY) / w);
      return;
    }
    ev.preventDefault();
    zoomAt(Math.min(1, Math.max(0, pos(ev))), Math.pow(1.0018, ev.deltaY));
  };
  const pts = new Map();
  let start = null, moved = 0, swallow = false;
  const onDown = (ev) => {
    if (ev.button !== undefined && ev.button !== 0 && ev.pointerType === "mouse") return;
    pts.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    start = { dom: opts.get(), pts: new Map([...pts].map(([k, v]) => [k, { ...v }])) };
    moved = 0;
  };
  const onMove = (ev) => {
    if (!pts.has(ev.pointerId) || !start) return;
    pts.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    const p = plot(), size = (axis === "x" ? p.width : p.height) || 1;
    const [a0, b0] = start.dom;
    if (pts.size === 1 && start.pts.size === 1) {
      const s0 = [...start.pts.values()][0], c = [...pts.values()][0];
      const dx = c.x - s0.x, dy = c.y - s0.y;
      const d = axis === "x" ? dx : -dy;
      moved = Math.max(moved, Math.abs(dx), Math.abs(dy));
      if (axis === "x" && ev.pointerType === "touch" && Math.abs(dy) > Math.abs(dx) && moved < 12) return; // page scroll
      const span = b0 - a0, shift = d / size * span;
      opts.set(clampDom([a0 - shift, b0 - shift]));
    } else if (pts.size >= 2 && start.pts.size >= 2) {
      const [s1, s2] = [...start.pts.values()], [c1, c2] = [...pts.values()];
      const k = axis === "x" ? "x" : "y";
      const d0 = Math.abs(s1[k] - s2[k]) || 1, d1 = Math.abs(c1[k] - c2[k]) || 1;
      const r = el.getBoundingClientRect();
      const mid0 = ((s1[k] + s2[k]) / 2 - (axis === "x" ? r.left + p.left : r.top + p.top)) / size;
      const mid1 = ((c1[k] + c2[k]) / 2 - (axis === "x" ? r.left + p.left : r.top + p.top)) / size;
      const f0 = axis === "x" ? mid0 : 1 - mid0, f1 = axis === "x" ? mid1 : 1 - mid1;
      const span0 = b0 - a0, span1 = span0 * d0 / d1;
      const at = a0 + f0 * span0;
      moved = 99;
      opts.set(clampDom([at - f1 * span1, at - f1 * span1 + span1]));
    }
    if (moved > 5) swallow = true;
  };
  const onUp = (ev) => {
    pts.delete(ev.pointerId);
    start = pts.size ? { dom: opts.get(), pts: new Map([...pts].map(([k, v]) => [k, { ...v }])) } : null;
  };
  const onClick = (ev) => { if (swallow) { ev.stopImmediatePropagation(); ev.preventDefault(); swallow = false; } };
  el.style.touchAction = axis === "x" ? "pan-y" : "pan-x";
  el.addEventListener("wheel", onWheel, { passive: false });
  el.addEventListener("pointerdown", onDown);
  el.addEventListener("pointermove", onMove);
  el.addEventListener("pointerup", onUp);
  el.addEventListener("pointercancel", onUp);
  el.addEventListener("pointerleave", onUp);
  el.addEventListener("click", onClick, true);
  return {
    reset() { opts.set(clampDom(bounds())); },
    zoom(k, f = 0.5) { zoomAt(f, k); },
    destroy() {
      el.removeEventListener("wheel", onWheel);
      el.removeEventListener("pointerdown", onDown);
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerup", onUp);
      el.removeEventListener("pointercancel", onUp);
      el.removeEventListener("pointerleave", onUp);
      el.removeEventListener("click", onClick, true);
    },
  };
}

/**
 * createSelection() -> selection of items keyed by id (use the event's seq).
 *   has(id), get(id), toggle(id, item), add(id, item), remove(id), set(items, keyFn),
 *   clear(), items() (in insertion order), ids(), size (getter), subscribe(fn) -> unsub.
 * subscribe callbacks receive the selection itself. Shared by Now and Events and
 * fed to the proposal composer.
 */
export function createSelection() {
  const m = new Map(), subs = new Set();
  const emit = () => subs.forEach(fn => { try { fn(sel); } catch (e) { console.error(e); } });
  const sel = {
    has: id => m.has(id),
    get: id => m.get(id),
    toggle(id, item) { m.has(id) ? m.delete(id) : m.set(id, item); emit(); return m.has(id); },
    add(id, item) { m.set(id, item); emit(); },
    /** addMany(items, key=x=>x.seq): add several with ONE notification. */
    addMany(items, key = x => x.seq) { let n = 0; for (const it of items) { const k = key(it); if (!m.has(k)) { m.set(k, it); n++; } } if (n) emit(); },
    /** removeMany(ids): remove several with ONE notification. */
    removeMany(ids) { let n = 0; for (const k of ids) if (m.delete(k)) n++; if (n) emit(); },
    remove(id) { m.delete(id); emit(); },
    set(items, key = x => x.seq) { m.clear(); for (const it of items) m.set(key(it), it); emit(); },
    clear() { if (m.size) { m.clear(); emit(); } },
    items: () => [...m.values()],
    ids: () => [...m.keys()],
    get size() { return m.size; },
    subscribe(fn) { subs.add(fn); return () => subs.delete(fn); },
  };
  return sel;
}

/** chartHeight({frac=0.6, min=300, max=null}) -> px: at least frac of the viewport height. */
export function chartHeight({ frac = 0.6, min = 300, max = null } = {}) {
  const h = Math.max(min, Math.ceil((window.innerHeight || 700) * frac));   // ceil: "at least" 60%
  return max ? Math.min(max, h) : h;
}
/** observeWidth(el, fn) -> disconnect(). Calls fn(width) when el's width changes (debounced, rAF). */
export function observeWidth(el, fn) {
  let last = -1, raf = 0;
  const ro = new ResizeObserver(() => {
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => { const w = el.clientWidth; if (w !== last) { last = w; fn(w); } });
  });
  ro.observe(el);
  return () => { ro.disconnect(); cancelAnimationFrame(raf); };
}

/** swatchHTML(type | {color, alpha}, {hollow, hatch}) -> a small inline legend swatch. */
export function swatchHTML(t, { hollow = false, hatch = false } = {}) {
  const info = typeof t === "string" ? typeInfo(t) : { color: t.color, alpha: t.alpha ?? 1 };
  const bg = hollow ? "transparent" : info.color;
  const style = `background:${bg};opacity:${hollow ? 1 : info.alpha};border-color:${info.color}`;
  return `<span class="co-sw${hollow ? " hollow" : ""}${hatch ? " hatch" : ""}" style="${style}"></span>`;
}

/** estimateSwatchHTML(): the ONE legend swatch for "size is an estimate (chars ÷ 2.7)". */
export const estimateSwatchHTML = () => swatchHTML({ color: "var(--muted)" }, { hatch: true });

/* =========================================================================
   4b. Events: shared by Now, Events and Voice (one wording, one colour rule,
       one tooltip, one detail layout, one content renderer)
   ========================================================================= */

/** isEstimate(provenance | event) -> true for "estimate:2.7". */
export const isEstimate = p => String(p && typeof p === "object" ? p.provenance : p || "").startsWith("estimate");
/** provShort(e): "measured share" | "ESTIMATE" | "measured" (one word for tooltips). */
export function provShort(e) {
  const p = String((e && e.provenance) || "");
  if (p === "measured-share") return "measured share";
  if (p.startsWith("estimate")) return "ESTIMATE";
  if (p.startsWith("measured")) return "measured";
  return p || "—";
}
/** provText(e): the plain-language provenance for a detail pane. */
export function provText(e) {
  const p = String((e && e.provenance) || "");
  if (p === "measured-share") return "measured total for its interval, this event's share split by characters (the split is estimated)";
  if (p === "estimate:share-of-anchor") return "estimated: a share of the first reading after Ferry's injection (its size before the curation, scaled so everything carried across fits that reading)";
  if (p.startsWith("estimate")) return "estimated: characters ÷ 2.7 (no pair of main-chain readings brackets it)";
  if (p.startsWith("measured")) return "measured: both ends are main-chain readings";
  return p || "—";
}
/** whoLabel(e): who put it there, by the same families as the colours. Private: withheld. */
export const whoLabel = e => e.private ? "withheld (private)" : e.speaker ? (FAMILIES[SPEAKERS[e.speaker]] || {}).short || e.speaker : "—";
/** eventShrinks(e): the event made the context smaller. */
export const eventShrinks = e => e.ctx_before !== null && e.ctx_before !== undefined && e.ctx_after !== null && e.ctx_after !== undefined && +e.ctx_after < +e.ctx_before;
/**
 * eventColor(e): the ONE colour rule for an event record. Private -> grey. A shrink -> Ferry pink
 * ONLY when it is Ferry's (type ferry-index); a shrink nobody curated -> NOT_FERRY_DROP_COLOR.
 * Otherwise the type colour.
 */
export function eventColor(e) {
  if (e.private) return PRIVATE_COLOR;
  if (e.type === "ferry-index") return FERRY_COLOR;
  if (e.synthetic || eventShrinks(e)) return NOT_FERRY_DROP_COLOR;
  return typeInfo(e.type).color;
}
/** eventLabel(e): the type label, or the not-Ferry drop label for a synthetic shrink. */
export function eventLabel(e) {
  if (e.private) return TYPES.private.label;
  if (e.synthetic && e.type !== "ferry-index") return "Context drop, not by Ferry";
  return typeInfo(e.type).label;
}
/** eventSwatchHTML(e, {hollow}) */
export const eventSwatchHTML = (e, o = {}) => swatchHTML({ color: eventColor(e), alpha: e.private || e.synthetic ? 1 : typeInfo(e.type).alpha }, o);
/** eventRef(e): "#1208 · line 4859" — the event number (the x axis everywhere) and its transcript line. */
export const eventRef = e => `#${e.i ?? "—"}${e.seq !== null && e.seq !== undefined ? " · line " + e.seq : e.synthetic ? " · synthetic" : ""}`;
/** eventTokensText(e): tokens, or the change for a synthetic drop, or a dash. Never 0 for blank. */
export function eventTokensText(e) {
  if (e.tokens !== null && e.tokens !== undefined) return fmt(Math.round(e.tokens));
  if (e.delta !== null && e.delta !== undefined) return fmtSigned(Math.round(e.delta)) + " (change)";
  return BLANK;
}
/**
 * eventTipHTML(e, {extra}) — the ONE hover/tap tooltip for an event (Now, Events, Voice).
 * Type (never for private), #i · line, time, tokens + provenance, context before → after when known,
 * who, duration, gap before, notes. html: trusted; every server string is escaped here.
 */
export function eventTipHTML(e, { extra = "", ctx = true } = {}) {
  const est = isEstimate(e);
  const rows = [
    `<div style="display:flex;align-items:center;gap:4px">${eventSwatchHTML(e, { hollow: !eventShrinks(e) && !e.private })}<b>${esc(eventLabel(e))}</b></div>`,
    `<div class="num">${esc(eventRef(e))}${e.private ? "" : " · " + esc(tUTC(e.ts, true))}</div>`,
    `<div class="num">${esc(eventTokensText(e))} tokens · <span style="color:${est ? "var(--warn)" : "var(--muted)"}">${esc(provShort(e))}</span></div>`,
  ];
  if (ctx && e.ctx_before !== undefined && e.ctx_before !== null) rows.push(`<div class="num">context ${fmtK(e.ctx_before)} → ${fmtK(e.ctx_after)}${e.reading !== undefined && e.reading !== null ? ` · reading ${fmt(e.reading)} (exact)` : ""}</div>`);
  rows.push(`<div class="num co-muted">who: ${esc(whoLabel(e))}${e.dur_s !== undefined && !e.private ? " · lasted " + esc(fmtDur(e.dur_s)) : ""}</div>`);
  if (e.gap_before_s && e.gap_before_s > GAP_SEAM_S) rows.push(`<div class="num co-muted">${esc(fmtDur(e.gap_before_s))} gap before it</div>`);
  if (e.private) rows.push(`<div class="co-muted">Private (D-01): size only. No content, type, or time.</div>`);
  if (e.note) rows.push(`<div class="co-muted">${esc(e.note)}</div>`);
  return rows.join("") + extra;
}
/** kvHTML([[label, html] | null, …]) -> a <dl class="co-kv">. Labels are trusted; values are HTML. */
export const kvHTML = rows => `<dl class="co-kv">${rows.filter(Boolean).map(([a, b]) => `<dt>${a}</dt><dd>${b}</dd>`).join("")}</dl>`;
/** eventFactRows(e): the detail pane's "facts" column (Events, Voice). */
export const eventFactRows = e => [
  ["Type", esc(eventLabel(e))],
  ["Who put it there", esc(whoLabel(e))],
  e.private ? ["Start, duration", "withheld (D-01: size only)"] : ["Start", esc(tUTC(e.ts, true))],
  e.private ? null : ["Duration (until the next event)", esc(fmtDur(e.dur_s))],
  e.gap_before_s && e.gap_before_s > GAP_SEAM_S ? ["Gap before it", esc(fmtDur(e.gap_before_s))] : null,
  ["Event # · transcript line", esc(eventRef(e))],
  e.model ? ["Model", esc(shortModel(e.model))] : null,
  e.tool ? ["Tool", esc(e.tool)] : null,
];
/** eventSizeRows(e): the detail pane's "size" column (Events, Voice). */
export const eventSizeRows = e => [
  ["Tokens", numHTML(esc(eventTokensText(e)))],
  ["How the size is known", `<span style="color:${isEstimate(e) ? "var(--warn)" : "inherit"}">${esc(provText(e))}</span>`],
  e.ctx_before !== null && e.ctx_before !== undefined ? ["Context before → after", `${fmt(Math.round(e.ctx_before))} → ${fmt(Math.round(e.ctx_after))}`] : null,
  e.ctx_before !== null && e.ctx_before !== undefined ? ["Change", fmtSigned(Math.round(e.ctx_after - e.ctx_before))] : null,
  e.reading !== undefined && e.reading !== null ? ["Exact main-chain reading at its start", fmt(e.reading)] : null,
  e.chars !== null && e.chars !== undefined ? ["Characters weighed", fmt(e.chars)] : null,
  e.images ? ["Images (not in characters)", fmt(e.images)] : null,
  e.weight_basis ? ["Thinking weighed by", esc(e.weight_basis)] : null,
  e.wire === false ? ["Reached the model?", "no: harness bookkeeping, weighs 0"] : null,
];
/**
 * renderParts(box, parts, d) — the ONE content renderer for /api/v1/event/<seq>. textContent only,
 * never innerHTML, for anything from the transcript. Callers never call it for a private event.
 */
export function renderParts(box, parts, d = {}) {
  box.textContent = "";
  const note = t => { const n = document.createElement("p"); n.className = "co-note"; n.textContent = t; return n; };
  if (d.subtype) box.appendChild(note("System record: " + d.subtype));
  if (!parts.length) { box.appendChild(note("No visible content in this record.")); return; }
  const kinds = { text: "Text", tool_input: "Tool input", tool_result: "Tool result", thinking: "Thinking", image: "Image" };
  for (const p of parts) {
    const w = document.createElement("div"); w.className = "co-part";
    const k = document.createElement("div"); k.className = "co-pk num";
    k.textContent = `${kinds[p.kind] || p.kind}${p.chars !== undefined && p.chars !== null ? " · " + fmt(p.chars) + " chars" : ""}${p.is_error ? " · ERROR" : ""}${p.note ? " · " + p.note : ""}`;
    w.appendChild(k);
    if (p.text === null || p.text === undefined) {
      w.appendChild(note(p.kind === "thinking" ? "Thinking text is not in the transcript: not recoverable." : p.kind === "image" ? "[image: not shown]" : "[no text]"));
    } else {
      const pre = document.createElement("pre"); pre.textContent = p.text;
      w.appendChild(pre);
    }
    box.appendChild(w);
  }
}
/** loadContent(box, api, e, isCurrent) — fetch /api/v1/event/<seq> and render it; never for private. */
export async function loadContent(box, api, e, isCurrent = () => true) {
  if (e.private) { box.innerHTML = `<div class="co-priv">Private (D-01): this event touches the diary or private_PIA. Its content is never requested or shown; only its size and place in the sequence.</div>`; return; }
  if (e.seq === null || e.seq === undefined) { box.innerHTML = `<p class="co-note">None: a synthetic event (a drop seen between two exact readings) has no transcript record.</p>`; return; }
  box.innerHTML = `<p class="co-note">Loading…</p>`;
  const r = await api.get(`api/v1/event/${encodeURIComponent(e.seq)}`);
  if (!isCurrent()) return;
  if (!r.ok) box.innerHTML = `<p class="co-note">${r.kind === "not-found" ? "Not served: no such record on the live chain (or an older server)." : "Could not load: " + esc(r.message)}</p>`;
  else if (r.data.private || (r.data.content === null && !r.data.parts)) box.innerHTML = `<div class="co-priv">Private (D-01): content withheld by the server.</div>`;
  else renderParts(box, arr(r.data.parts), r.data);
}

/** Tier A voice metrics: one definition, used by Voice (lines) and Events (detail pane). */
export const VOICE_METRICS = {
  mattr:             { short: "MATTR",     long: "Vocabulary variety (MATTR, 50-word window)", f: v => v.toFixed(2) },
  mean_sentence_len: { short: "Sent. len", long: "Mean sentence length (words)",               f: v => v.toFixed(1) },
  question_rate:     { short: "Questions", long: "Questions (share of sentences)",             f: v => fmtPct(v, 0) },
  hedge_density:     { short: "Hedges",    long: "Hedges per 100 words",                       f: v => v.toFixed(2) },
  booster_density:   { short: "Boosters",  long: "Boosters per 100 words",                     f: v => v.toFixed(2) },
  i_rate:            { short: "I",         long: "“I” per 100 words",                          f: v => v.toFixed(2) },
  we_rate:           { short: "we",        long: "“we” per 100 words",                         f: v => v.toFixed(2) },
  you_rate:          { short: "you",       long: "“you” per 100 words",                        f: v => v.toFixed(2) },
  modal_density:     { short: "Modals",    long: "Modal verbs per 100 words",                  f: v => v.toFixed(2) },
};
export const VOICE_REGISTERS = {
  "zara-final": "Zara, final text", "zara-narration": "Zara, narration",
  "lupo-terminal": "Lupo, terminal", "lupo-web": "Lupo, web bridge",
};
/** voiceValue(metric, v): formatted, or a dash for blank. */
export const voiceValue = (m, v) => (v === null || v === undefined || !isFinite(+v) ? BLANK : VOICE_METRICS[m].f(+v));

/** sourceStateText(state): absent / unreadable / not_configured named apart (never "broken"). */
export function sourceStateText(state) {
  return state === "not_configured" ? "the server was started without --transcript (not configured; nothing is wrong with the mind)"
    : state === "absent" ? "the transcript file is not there (absent)"
    : state === "unreadable" ? "the transcript file is there but cannot be read (unreadable)"
    : `transcript state: ${state}`;
}
/**
 * failureHTML(r, endpoint) — the ONE "nothing is drawn" message for a getJSON failure or a
 * {kind:"source", state} result. Blank is not zero: the chart's place says why it is empty.
 */
export function failureHTML(r, endpoint = "") {
  r = r || { kind: "loading" };
  let msg;
  if (r.kind === "loading") msg = "Loading…";
  else if (r.kind === "not-found") msg = `<b>Not served yet.</b> This server has no <code>${esc(endpoint)}</code> (an older server?).`;
  else if (r.kind === "source") msg = `<b>No transcript to read:</b> ${esc(sourceStateText(r.state))}.`;
  else msg = `<b>${esc(r.kind === "unreachable" ? "Unreachable." : r.kind === "timeout" ? "No answer." : r.kind === "schema" ? "Wrong API version." : "Failed.")}</b> ${esc(r.message || "")}`;
  return `${msg}<span class="co-small">Nothing is drawn rather than drawing a blank as zero.</span>`;
}

/**
 * axisEvents(g, x, {y, x0, x1, from, to, at(v) -> {i, ts} | null, n}) — the event-sequence axis
 * shared by Events and Voice: "#i" on the first row, the event's UTC time below (sequence, not time).
 */
export function axisEvents(g, x, { y, x0, x1, from, to, at, n = null }) {
  svgEl("line", { x1: x0, x2: x1, y1: y, y2: y, class: "co-axis" }, g);
  const nT = n || Math.max(2, Math.floor((x1 - x0) / 90));
  const vals = x.ticks(nT).map(v => Math.round(v)).filter((v, j, a) => v >= from && v <= to && a.indexOf(v) === j);
  const evs = vals.map(at);
  const ts = evs.map(e => (e && isFinite(+e.ts) ? +e.ts : null)).filter(t => t !== null);
  const span = ts.length > 1 ? Math.max(...ts) - Math.min(...ts) : 0;
  let lastRight = -Infinity;
  vals.forEach((v, j) => {
    const px = x(v), e = evs[j];
    const t1 = "#" + (e && e.i !== undefined ? e.i : v), t2 = e && isFinite(+e.ts) ? tShort(+e.ts, span) : "";
    const w = Math.max(textW(t1), textW(t2, 11.5));
    const anchor = px - x0 < w / 2 + 2 ? "start" : x1 - px < w / 2 + 2 ? "end" : "middle";
    const left = anchor === "start" ? px : anchor === "end" ? px - w : px - w / 2;
    if (left < lastRight + 8) return;
    lastRight = left + w;
    svgEl("line", { x1: px, x2: px, y1: y, y2: y + 4, class: "co-axis" }, g);
    svgEl("text", { x: px, y: y + 16, "text-anchor": anchor, class: "co-tick", text: t1 }, g);
    if (t2) svgEl("text", { x: px, y: y + 30, "text-anchor": anchor, class: "co-axislabel", style: { fill: "var(--faint)" }, text: t2 }, g);
  });
}

/* =========================================================================
   5. Explain-mode registry
   ========================================================================= */
// Explain mode is OFF by default. When on, :root gets class "explain-on"; every
// element with class "explain" becomes visible (CSS does the work, so tabs just
// write <p class="explain">…</p>). The shell shows each tab's `explain` export
// above its chart. register()/get() hold extra keyed sentences tabs want to share.
const explainSubs = new Set(), explainTexts = new Map();
let explainState = false;
export const Explain = {
  isOn: () => explainState,
  set(on) {
    explainState = !!on;
    document.documentElement.classList.toggle("explain-on", explainState);
    try { sessionStorage.setItem("co-explain", explainState ? "1" : "0"); } catch (e) {}
    explainSubs.forEach(fn => { try { fn(explainState); } catch (e) { console.error(e); } });
  },
  toggle() { this.set(!explainState); return explainState; },
  subscribe(fn) { explainSubs.add(fn); return () => explainSubs.delete(fn); },
  register(key, sentence) { explainTexts.set(key, sentence); },
  get: key => explainTexts.get(key) || "",
  /** node(keyOrText, tag="p") -> element with class "explain" (hidden unless Explain is on). */
  node(keyOrText, tag = "p") {
    const el = document.createElement(tag);
    el.className = "explain";
    el.textContent = explainTexts.get(keyOrText) || keyOrText;
    return el;
  },
  html: (keyOrText) => `<p class="explain">${esc(explainTexts.get(keyOrText) || keyOrText)}</p>`,
};

/* =========================================================================
   6. Proposal composer (spec "Actions", D-03, D-11)
   ========================================================================= */
// The UI NEVER acts. It composes a peer message to the mind; a human copies it.
// Executing it REQUIRES F4 (tags) and F9 (control) in Ferry.

/**
 * composeProposal(kind, events, opts) -> string (the peer message).
 *   kind: "yeet" (window -> archive) | "yoink" (archive -> window)
 *   events: [{seq, type, tokens, provenance?, ts?, private?, pointer?}]
 *     tokens: number or null; provenance "measured-share" | "estimate:2.7" | …
 *     pointer: the ferry-fetch pointer (for yoink), if known
 *   opts: {requester="Lupo", mind="Zara", headroom: {context, window, trigger}?}
 * Private (D-01) events are listed as "[private, N tokens]", type withheld.
 * Never includes any content: sequence numbers, types, sizes only.
 */
export function composeProposal(kind, events, opts = {}) {
  const requester = opts.requester || "Lupo", mind = opts.mind || "Zara";
  // Archive lines (Yeeted) have a file + line range and no transcript seq: their own composer.
  if (arr(events).length && arr(events).every(e => e.file && e.from !== undefined)) return composeArchiveYoink(events, opts);
  const evs = arr(events).slice().sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0));
  const verb = kind === "yoink" ? "yoinked back into your context (restored from the archive)"
                                : "yeeted to free up context (moved to the archive)";
  let total = 0, anyEst = false, anyBlank = false;
  const lines = evs.map(e => {
    const tk = e.tokens;
    if (tk === null || tk === undefined) anyBlank = true; else total += +tk;
    const est = e.provenance && String(e.provenance).startsWith("estimate");
    if (est) anyEst = true;
    const size = tk === null || tk === undefined ? "size unknown" : `${fmt(tk)} tokens${est ? " (estimated)" : e.provenance === "measured-share" ? " (measured total, split estimated)" : ""}`;
    // the line names the event by its transcript line (seq) and its event # when known; an item
    // with no seq (should not happen outside Yeeted) is named by its pointer, never "seq undefined".
    const ref = e.seq !== null && e.seq !== undefined ? `line ${e.seq}${e.i !== undefined && e.i !== null ? " (#" + e.i + ")" : ""}` : (e.pointer || "unnamed item");
    if (e.private) return `- ${ref}: [private, ${size}]`;
    const ti = typeInfo(e.type);
    const when = e.ts ? ` · ${tUTC(e.ts, true)}` : "";
    const ptr = e.pointer && e.seq !== null && e.seq !== undefined ? ` · ferry-fetch ${e.pointer}` : "";
    return `- ${ref}: ${ti.label}${when} · ${size}${ptr}`;
  });
  const out = [];
  out.push(`${requester} is requesting the following ${evs.length === 1 ? "event" : evs.length + " events"} be ${verb}:`);
  out.push(...lines);
  const known = evs.some(e => e.tokens !== null && e.tokens !== undefined);
  out.push(`Total: ${evs.length} ${evs.length === 1 ? "event" : "events"}, ${!known ? "size unknown" : (anyBlank ? "at least " : "") + fmt(total) + " tokens" + (anyEst ? " (includes estimates)" : "")}.`);
  const h = opts.headroom;
  if (h && h.context != null && h.window) {
    out.push(`Your context now: ${fmt(h.context)} of ${fmt(h.window)} (${fmtPct(h.context / h.window)}).`);
  }
  const them = evs.length === 1 ? "it" : "them";
  out.push(`If you agree, ${kind === "yoink" ? "yoink" : "yeet"} ${them}. If you don't, say why. Nothing has been changed: this is a request, not an action.`);
  return out.join("\n");
}

/** fetchCommands(items) -> ["ferry-fetch 'archive_X.jsonl#L3-L5'", …]: contiguous lines collapse into
 *  ranges, in Ferry's documented pointer grammar (#L<a>-L<b>). */
export function fetchCommands(items, cmd = "ferry-fetch") {
  const byFile = new Map();
  for (const it of arr(items)) {
    if (!byFile.has(it.file)) byFile.set(it.file, []);
    for (let l = it.from; l <= (it.to ?? it.from); l++) byFile.get(it.file).push(l);
  }
  const cmds = [];
  for (const [file, lines] of byFile) {
    const u = [...new Set(lines)].sort((a, b) => a - b);
    let a = u[0], p = u[0];
    const flush = () => cmds.push(`${cmd} '${file}#L${a}${p > a ? "-L" + p : ""}'`);
    for (let i = 1; i < u.length; i++) { if (u[i] === p + 1) { p = u[i]; continue; } flush(); a = p = u[i]; }
    if (u.length) flush();
  }
  return cmds;
}
/**
 * composeArchiveYoink(items, {requester, headroom:{context, window, trigger}}) -> the yoink message for
 * archive lines: [{file, from, to, kind:"line"|"range", role, private, tokens, pointer, privateLines}].
 * Pointers and sizes only: no gists, no content. Private lines: "[private, ≈N tokens]", role withheld.
 */
export function composeArchiveYoink(items, opts = {}) {
  const requester = opts.requester || "Lupo", h = opts.headroom;
  const its = arr(items).slice().sort((a, b) => (a.file < b.file ? -1 : a.file > b.file ? 1 : a.from - b.from));
  let total = 0, blank = 0, lines = 0;
  const list = its.map(it => {
    const span = (it.to ?? it.from) - it.from + 1; lines += span;
    if (it.tokens === null || it.tokens === undefined) blank++; else total += +it.tokens;
    const size = it.tokens === null || it.tokens === undefined ? "size unknown" : `≈${fmt(Math.round(it.tokens))} tokens`;
    if (it.private) return `- ${it.pointer} · [private, ${size}]`;
    if (it.kind === "range") return `- ${it.pointer} · ${span} archived lines${it.privateLines ? ` (${it.privateLines} private)` : ""} · ${size}`;
    return `- ${it.pointer} · ${it.role || "role unknown"} · ${size}`;
  });
  const out = [`${requester} is requesting that ${its.length === 1 ? "this archived item" : `these ${its.length} archived items`} be yoinked back into your context (restored from Ferry's archive):`, ...list];
  out.push("To fetch them:", ...fetchCommands(its, opts.cmd || "ferry-fetch"));
  const known = its.length > blank;
  out.push(`Total: ${lines} archive ${lines === 1 ? "line" : "lines"}, ${known ? (blank ? "at least " : "") + "≈" + fmt(Math.round(total)) + " tokens (estimated: characters ÷ 2.7)" : "size unknown"}.`);
  if (h && h.context !== null && h.context !== undefined && h.window) {
    const after = h.context + total;
    out.push(`Your context now: ${fmt(h.context)} of ${fmt(h.window)} (${fmtPct(h.context / h.window)}). With these: ≈${fmt(Math.round(after))} (${fmtPct(after / h.window)})${h.trigger ? `; Ferry curates at ${fmt(h.trigger)}` : ""}.`);
  }
  out.push(`If you agree, yoink ${its.length === 1 ? "it" : "them"}. If you don't, say why. Nothing has been changed: this is a request, not an action.`);
  return out.join("\n");
}
/** The one "never acts" line under every composer. */
export const NEVER_ACTS_HTML = `<p class="co-small co-muted">The page never acts on its own: it composes a message to the mind (D-03), and a person sends it. Lupo decides; the mind agrees or says why not. Carrying it out ${tagReq("F4 tags + F9 control in Ferry")}</p>`;

/** copyText(text) -> Promise<boolean>. Clipboard API, falling back to a hidden textarea. */
export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (e) {}
  try {
    const ta = document.createElement("textarea");
    ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand("copy"); ta.remove(); return ok;
  } catch (e) { return false; }
}

/**
 * mountProposal(container, opts) -> {update(), destroy()}
 *   opts.selection : a createSelection() (required). Items are event objects as composeProposal takes.
 *   opts.kinds     : ["yeet","yoink"] (default both)
 *   opts.requester, opts.mind, opts.headroom(): as composeProposal (headroom is a function)
 *   opts.emptyText : the hint shown with nothing selected
 * Renders "Propose yeet (N)" / "Propose yoink (N)" buttons, the composed text and a Copy
 * button, plus the line "The page never acts on its own." Updates itself on selection change.
 */
export function mountProposal(container, opts) {
  const kinds = opts.kinds || ["yeet", "yoink"];
  const sel = opts.selection;
  const box = document.createElement("div");
  box.className = "co-proposal";
  box.innerHTML = `<div class="co-row">
      ${kinds.map(k => `<button type="button" data-k="${k}">Propose ${k}</button>`).join("")}
      <button type="button" data-clear>Clear selection</button>
      <span class="co-muted co-small" data-count></span>
    </div>
    <div data-out hidden>
      <textarea readonly rows="6" aria-label="Proposed peer message"></textarea>
      <div class="co-row"><button type="button" data-copy>Copy</button><span class="co-small co-muted" data-status></span></div>
    </div>
    ${NEVER_ACTS_HTML}`;
  container.appendChild(box);
  const out = box.querySelector("[data-out]"), ta = box.querySelector("textarea"), st = box.querySelector("[data-status]");
  let kind = null;
  const update = () => {
    const n = sel.size;
    box.querySelector("[data-count]").textContent = n ? `${n} selected` : (opts.emptyText || "Select layers or candles first");
    box.querySelectorAll("button[data-k]").forEach(b => { b.disabled = !n; b.textContent = `Propose ${b.dataset.k}${n ? " (" + n + ")" : ""}`; });
    box.querySelector("[data-clear]").disabled = !n;
    if (!n) { out.hidden = true; kind = null; return; }
    if (kind) ta.value = composeProposal(kind, sel.items(), { requester: opts.requester, mind: opts.mind, headroom: opts.headroom ? opts.headroom() : null });
  };
  box.addEventListener("click", async (ev) => {
    const b = ev.target.closest("button"); if (!b) return;
    if (b.dataset.k) { kind = b.dataset.k; out.hidden = false; st.textContent = ""; update(); }
    else if (b.hasAttribute("data-clear")) sel.clear();
    else if (b.hasAttribute("data-copy")) { st.textContent = (await copyText(ta.value)) ? "Copied." : "Copy failed: select the text and copy it by hand."; }
  });
  const unsub = sel.subscribe(update);
  update();
  return { update, destroy() { unsub(); box.remove(); } };
}

/* =========================================================================
   7. Sheet (bottom sheet / dialog). The shell uses it for "What this can't show".
   ========================================================================= */
/** openSheet({title, html}) -> closes any open sheet first. html is trusted. */
export function openSheet({ title = "", html = "" } = {}) {
  let d = document.getElementById("co-sheet");
  if (!d) {
    d = document.createElement("dialog");
    d.id = "co-sheet";
    d.className = "co-sheet";
    d.innerHTML = `<div class="co-sheet-head"><h2></h2><button type="button" class="co-close" aria-label="Close">✕</button></div><div class="co-sheet-body"></div>`;
    document.body.appendChild(d);
    d.querySelector(".co-close").onclick = () => d.close();
    d.addEventListener("click", ev => { if (ev.target === d) d.close(); });
  }
  d.querySelector("h2").textContent = title;
  d.querySelector(".co-sheet-body").innerHTML = html;
  if (d.open) d.close();
  if (typeof d.showModal === "function") d.showModal(); else d.setAttribute("open", "");
  return d;
}
