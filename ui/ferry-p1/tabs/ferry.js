// tabs/ferry.js — DEBUG: "Is Ferry healthy, and what did it do?"
// The ledger: every Ferry event row as a receipt, newest first, filterable,
// with a zoomable receipts timeline above it; health, mode, set-points, the
// data-format canary and unknown columns; the transcript witness, condensed.
// Reads /api/v1/series, /api/v1/meta, /api/v1/witness (v0.2 endpoints) and
// degrades field by field: a missing field is shown as missing, never as 0.
import {
  esc, fmt, fmtK, fmtSigned, fmtDur, tUTC, shortModel, pick, arr, numHTML,
  TAG_OK, tagReq, FERRY_COLOR, ALARM_COLOR, Explain,
  createSVG, svgEl, scaleLinear, axisX, createTooltip, zoomPan, chartHeight, observeWidth,
} from "../common.js";

export const id = "ferry";
export const label = "Ferry";
export const group = "DEBUG";
export const question = "Is Ferry healthy, and what did it do?";
export const explain = "Ferry is the helper that makes room when her mind gets full, and this is its receipt book, newest line on top.";

// Fixed lane order. Anything else Ferry writes gets its own lane ("unknown: …").
const KINDS = [
  ["curation",        "curation",           "Curation: Ferry yeeted old context"],
  ["archive_write",   "archive write",      "Archive write: the yeeted part was saved"],
  ["request:injected","curated request",    "A request Ferry rewrote with the curated prefix (note: injected)"],
  ["gate:held",       "gate · held",        "Gate held: curation waited"],
  ["gate:locked_out", "gate · LOCKED OUT",  "Gate locked out: Ferry is passing requests through untouched"],
  ["gate:skipped",    "gate · skipped",     "Gate skipped (e.g. only 1–2 new messages: nothing to rewrite)"],
  ["gate:cooldown",   "gate · cooldown",    "Gate cooldown"],
  ["gate:other",      "gate · other",       "Gate, another reason"],
  ["proxy_start",     "proxy start",        "Proxy start (carries the set-points)"],
  ["restart",         "restart",            "Restart"],
  ["error",           "error",              "Error"],
  ["fetch",           "fetch",              "Fetch: the mind yoinked one pointer back"],
  ["probe",           "probe",              "Probe"],
  ["alive",           "alive",              "Alive pulse"],
];
const HIDDEN_BY_DEFAULT = new Set(["alive", "probe"]);
const ALARM_KINDS = new Set(["error", "gate:locked_out"]);
const PAGE = 150;

const kindOf = e => e.type === "gate" ? "gate:" + (["held", "locked_out", "skipped", "cooldown"].includes(e.kind) ? e.kind : "other")
  : (e.known === false ? "unknown:" + e.type : e.type);
const kindLabel = k => (KINDS.find(x => x[0] === k) || [k, k.replace(/^unknown:/, "unknown: ")])[1];
// Lane labels for narrow screens: short enough to never truncate.
const SHORT = { "curation": "curation", "archive_write": "archive", "request:injected": "injected", "gate:held": "held",
  "gate:locked_out": "LOCKED", "gate:skipped": "skipped", "gate:cooldown": "cooldown", "gate:other": "gate ?",
  "proxy_start": "start", "restart": "restart", "error": "error", "fetch": "fetch", "probe": "probe", "alive": "alive" };
const laneLabel = (k, narrow) => narrow ? (SHORT[k] || "?" + k.replace(/^unknown:/, "").slice(0, 7)) : kindLabel(k);

export function mount(el, api) {
  const S = {
    series: null, meta: null, witness: null,
    seriesErr: null, metaErr: null, witnessErr: null,
    hidden: new Set(HIDDEN_BY_DEFAULT), shown: PAGE,
    dom: null, zoomed: false, flash: null, rows: [],
  };
  el.innerHTML = `
    <div data-alarm></div>
    <div data-banners></div>
    <div class="fy-tiles" data-tiles></div>
    <section class="fy-ledger" data-ledger-wrap>
      <div class="co-row fy-head"><h2>Receipts</h2><span class="co-muted co-small num" data-range></span>
        <span style="flex:1"></span><button type="button" data-reset hidden>Show all time</button></div>
      <div class="co-chart" data-strip></div>
      <div class="co-row fy-chips" data-chips role="group" aria-label="Filter receipts by kind"></div>
      <ol class="fy-list" data-list aria-live="polite"></ol>
      <div class="co-row" style="justify-content:center"><button type="button" data-more hidden>Show more</button></div>
    </section>
    <details class="co-details" data-d="setpoints"><summary>Set-points and window</summary><div data-setpoints></div></details>
    <details class="co-details" data-d="canary"><summary>Data-format canary and unknown columns</summary><div data-canary></div></details>
    <details class="co-details" data-d="witness"><summary>Second witness: the transcript</summary><div data-witness></div></details>
  `;
  injectStyle();
  const $ = s => el.querySelector(s);
  const strip = $("[data-strip]");
  const tip = createTooltip(strip);
  let chart = null, geo = null;

  /* ---------------- data ---------------- */
  async function load(withWitness) {
    const [m, s] = await Promise.all([api.meta(true), api.get("api/v1/series")]);
    if (m.ok) { S.meta = m.data; S.metaErr = null; } else S.metaErr = m.message;
    if (s.ok) {
      const ok = pick(s.data, "source.state") === "ok";
      S.series = s.data; S.seriesErr = ok ? null : `metrics.csv: ${pick(s.data, "source.state", "unknown state")}`;
    } else S.seriesErr = s.message;
    if (withWitness) {
      const w = await api.get("api/v1/witness");
      if (w.ok) { S.witness = w.data; S.witnessErr = null; } else S.witnessErr = w.message;
    }
    buildRows();
    render();
  }

  // One receipt per Ferry event row, plus curated (injected) requests.
  function buildRows() {
    const s = S.series; const rows = [];
    if (s) {
      for (const e of arr(s.events)) rows.push({ ...e, k: kindOf(e) });
      const models = arr(s.models);
      const addReq = (p, stream) => {
        if (!Array.isArray(p) || !(p[4] & 2)) return;
        rows.push({ t: p[0], ctx: p[1], model: models[p[2]], seq: p[3], estimate: !!(p[4] & 1), stream, k: "request:injected", type: "request", extra: p[5] || null });
      };
      arr(s.main).forEach(p => addReq(p, "chain"));
      arr(s.other_streams).forEach(p => addReq(p, "interleaved"));
      arr(s.side_calls).forEach(p => addReq(p, "side call"));
    }
    rows.sort((a, b) => (b.t - a.t) || ((b.seq ?? 0) - (a.seq ?? 0)));
    S.rows = rows;
    const b = bounds();
    if (!S.zoomed || !S.dom) S.dom = b;
  }
  function bounds() {
    if (!S.rows.length) { const n = Date.now() / 1000; return [n - 3600, n]; }
    const lo = S.rows[S.rows.length - 1].t, hi = Math.max(S.rows[0].t, pick(S.series, "last_row.t", 0) || 0);
    const pad = Math.max(60, (hi - lo) * 0.01);
    return [lo - pad, hi + pad];
  }
  const kindsPresent = () => {
    const present = new Set(S.rows.map(r => r.k));
    const fixed = KINDS.map(k => k[0]).filter(k => present.has(k));
    const unknown = [...present].filter(k => !KINDS.some(x => x[0] === k)).sort();
    return fixed.concat(unknown);
  };

  /* ---------------- render ---------------- */
  function render() {
    renderBanners(); renderTiles(); renderChips(); drawStrip(); renderList();
    if ($("[data-d=setpoints]").open) renderSetpoints();
    if ($("[data-d=canary]").open) renderCanary();
    if ($("[data-d=witness]").open) renderWitness();
  }

  function renderBanners() {
    const b = [];
    for (const e of [S.metaErr, S.seriesErr]) if (e) b.push(e);
    const ff = pick(S.series, "ferry_format");
    if (ff && ff.matches === false) {
      b.push(`Ferry's data format differs from what this page was written for: ${arr(ff.unknown_columns).length ? "unknown columns " + arr(ff.unknown_columns).join(", ") : ""}${arr(ff.unknown_columns).length && arr(ff.missing_columns).length ? " · " : ""}${arr(ff.missing_columns).length ? "missing " + arr(ff.missing_columns).join(", ") : ""}. A renamed column may be misread; see the canary below.`);
    }
    $("[data-banners]").innerHTML = b.map(x => `<p class="banner">${esc(x)}</p>`).join("");
    const h = pick(S.meta, "sources.health");
    const lockedNow = h && h.state === "ok" && pick(h, "data.curation_locked_out") === true;
    $("[data-alarm]").innerHTML = lockedNow
      ? `<div class="alarm">CURATION LOCKED OUT. Ferry is passing requests through untouched. ${esc(pick(h, "data.lockout_note", ""))} It clears when context falls below target or rises past the re-arm level.</div>` : "";
  }

  function tile(title, value, sub = "", cls = "") {
    return `<div class="fy-tile ${cls}"><div class="fy-tt">${title}</div><div class="fy-tv num">${value}</div><div class="fy-ts co-small co-muted num">${sub}</div></div>`;
  }
  function renderTiles() {
    const m = S.meta, s = S.series, t = [];
    const h = pick(m, "sources.health");
    if (!m) t.push(tile("Ferry /health", "unknown", esc(S.metaErr || "meta not loaded")));
    else if (!h) t.push(tile("Ferry /health", "not reported", "this server's /meta has no health field"));
    else if (h.state === "ok") {
      const d = h.data || {};
      t.push(tile("Ferry /health", esc(d.status ?? "no status field"), `read ${tUTC(h.fetched_at)}`));
      t.push(tile("Mode", esc(d.curation_mode ?? "—"), d.enabled === undefined ? "enabled: not reported" : d.enabled ? "enabled" : "<b>disabled</b>", d.enabled === false ? "warn" : ""));
      t.push(tile("Locked out", d.curation_locked_out ? "YES" : d.curation_locked_out === false ? "no" : "—",
        d.curation_locked_out ? esc(d.lockout_note || "") : `stored compressions ${fmt(d.stored_compressions)}`, d.curation_locked_out ? "alarm" : ""));
    } else {
      t.push(tile("Ferry /health", `<span style="color:${ALARM_COLOR}">${esc(h.state)}</span>`, `${esc(h.url || "")} ${h.error ? "(" + esc(h.error) + ")" : ""}. The page cannot tell why.`, "alarm"));
    }
    const lr = pick(s, "last_row");
    if (lr && lr.t) {
      const age = Date.now() / 1000 - lr.t;
      t.push(tile("Last Ferry row", `${fmtDur(age)} ago`, `${tUTC(lr.t, true)} · ${esc(lr.event)} · by this page's clock${age > 600 ? "<br><b>A duration, not a diagnosis:</b> no traffic, a stopped proxy and a stopped writer all look like this." : ""}`, age > 600 ? "warn" : ""));
    } else t.push(tile("Last Ferry row", "none", esc(S.seriesErr || "no readable rows")));
    const q = pick(s, "seq");
    if (q && q.expected !== undefined) {
      t.push(tile("Rows by seq", `${fmt(q.missing ?? 0)} missing`, `of ${fmt(q.expected)} expected${q.duplicates ? ` · ${fmt(q.duplicates)} duplicate` : ""}${pick(s, "source.torn_last_line") ? " · last line mid-write, held back" : ""}`, q.missing ? "warn" : ""));
    } else t.push(tile("Rows by seq", "—", "no seq column, or not reported"));
    const sp = pick(m, "setpoints.proxy_start");
    if (sp) {
      const agree = pick(m, "setpoints.agree");
      t.push(tile("Set-points", `${fmtK(sp.trigger)} → ${fmtK(sp.target)}`, `trigger → target, from proxy_start · /health ${agree === true ? "agrees" : agree === false ? "<b>DISAGREES</b>" : "not compared"}`, agree === false ? "warn" : ""));
    } else t.push(tile("Set-points", "—", "no proxy_start row read"));
    const ff = pick(s, "ferry_format");
    if (ff) t.push(tile("Data format", ff.matches ? "header matches" : "header differs", `${arr(ff.unknown_columns).length} unknown · ${arr(ff.missing_columns).length} missing column(s)`, ff.matches ? "" : "warn"));
    const cs = arr(pick(s, "curations", []));
    t.push(tile("Curations", fmt(cs.length), cs.length ? `last ${tUTC(cs[cs.length - 1].t, true)}` : "none in this file"));
    $("[data-tiles]").innerHTML = t.join("");
  }

  function renderChips() {
    const counts = {};
    for (const r of S.rows) counts[r.k] = (counts[r.k] || 0) + 1;
    const ks = kindsPresent();
    const zero = KINDS.map(k => k[0]).filter(k => !counts[k] && k !== "request:injected");
    $("[data-chips]").innerHTML = ks.map(k =>
      `<button type="button" class="co-chip" data-k="${esc(k)}" aria-pressed="${!S.hidden.has(k)}"${ALARM_KINDS.has(k) ? ` style="border-color:${ALARM_COLOR}"` : ""}>${esc(kindLabel(k))} <span class="num co-muted">${fmt(counts[k])}</span></button>`
    ).join("") + (zero.length ? `<span class="co-small co-muted">no rows in file: ${zero.map(kindLabel).map(esc).join(", ")}</span>` : "");
  }
  $("[data-chips]").addEventListener("click", ev => {
    const b = ev.target.closest("button[data-k]"); if (!b) return;
    const k = b.dataset.k;
    S.hidden.has(k) ? S.hidden.delete(k) : S.hidden.add(k);
    S.shown = PAGE;
    renderChips(); drawStrip(); renderList();
  });

  /* ---------------- receipts timeline ---------------- */
  function drawStrip() {
    const ks = kindsPresent().filter(k => !S.hidden.has(k));
    const narrow = strip.clientWidth < 560;
    const LH = narrow ? 26 : 30, PT = 6, PB = 26;
    const PL = narrow ? 66 : 132, PR = 8;
    const H = Math.max(LH * 2, ks.length * LH) + PT + PB;
    if (!chart) chart = createSVG(strip, { height: H, label: "Ferry receipts over time, one lane per kind" });
    chart.resize(H); chart.clear();
    const g = chart.svg, W = chart.width;
    if (!S.dom) S.dom = bounds();
    const [d0, d1] = S.dom;
    const x = scaleLinear([d0, d1], [PL, W - PR]);
    geo = { x, ks, LH, PT, PL, PR, W, H };
    if (!ks.length) {
      svgEl("text", { x: PL, y: PT + LH, class: "co-tick", text: S.rows.length ? "Every kind is filtered out." : "No Ferry rows to draw." }, g);
    }
    ks.forEach((k, i) => {
      const y = PT + i * LH + LH / 2;
      svgEl("line", { x1: PL, x2: W - PR, y1: y, y2: y, class: "co-grid" }, g);
      const lbl = laneLabel(k, narrow);
      const max = Math.floor((PL - 8) / 6.6);
      svgEl("text", { x: PL - 6, y: y + 4, "text-anchor": "end", class: "co-tick", text: lbl.length > max ? lbl.slice(0, max - 1) + "…" : lbl }, g);
    });
    const lane = new Map(ks.map((k, i) => [k, PT + i * LH + LH / 2]));
    for (const r of S.rows) {
      const y = lane.get(r.k); if (y === undefined || r.t < d0 || r.t > d1) continue;
      const px = x(r.t), col = ALARM_KINDS.has(r.k) ? ALARM_COLOR : FERRY_COLOR;
      const sel = S.flash && S.flash === r;
      if (r.k === "curation") svgEl("path", { d: `M${px - 7} ${y - 7}h14l-7 13z`, style: { fill: col } }, g);
      else if (r.k === "request:injected") svgEl("path", { d: `M${px} ${y - 7}l7 7l-7 7l-7 -7z`, style: { fill: "none", stroke: col, strokeWidth: 1.6 } }, g);
      else if (r.k === "alive" || r.k === "probe") svgEl("line", { x1: px, x2: px, y1: y - 4, y2: y + 4, style: { stroke: col, strokeWidth: 1, opacity: 0.55 } }, g);
      else svgEl("rect", { x: px - 2, y: y - 8, width: 4, height: 16, rx: 1.5, style: { fill: col } }, g);
      if (sel) svgEl("circle", { cx: px, cy: y, r: 11, style: { fill: "none", stroke: "var(--ink)", strokeWidth: 1.5 } }, g);
    }
    // model changes on the chain (D-07): thin seams through every lane
    for (const mc of arr(pick(S.series, "model_changes", []))) {
      if (mc.t < d0 || mc.t > d1) continue;
      svgEl("line", { x1: x(mc.t), x2: x(mc.t), y1: PT, y2: H - PB, "stroke-dasharray": "2 3", style: { stroke: "var(--model)", strokeWidth: 1 } }, g);
    }
    axisX(g, x, { y: H - PB + 2, n: narrow ? 3 : 7 });
    const span = d1 - d0;
    // the label names the first and last RECEIPT in view, not the padded chart domain (which runs past now)
    const inView = S.rows.filter(r => !S.hidden.has(r.k) && r.t >= d0 && r.t <= d1);   // the same rows the list shows
    const r0 = inView.length ? inView[inView.length - 1].t : null, r1 = inView.length ? inView[0].t : null;
    $("[data-range]").textContent = r0 === null ? "no receipts in view" : `${fmt(inView.length)} receipts · ${tUTC(r0, span > 86400)} → ${tUTC(r1, span > 86400)}`;
    $("[data-reset]").hidden = !S.zoomed;
  }
  const zp = zoomPan(strip, {
    get: () => S.dom,
    set: d => { S.dom = d; const b = bounds(); S.zoomed = (d[1] - d[0]) < (b[1] - b[0]) * 0.999; S.shown = PAGE; drawStrip(); renderList(); },
    plot: () => geo ? { left: geo.PL, width: geo.W - geo.PL - geo.PR } : { left: 0, width: strip.clientWidth },
    bounds: () => bounds(),
    minSpan: 60,
  });
  $("[data-reset]").onclick = () => { S.zoomed = false; S.dom = bounds(); S.shown = PAGE; drawStrip(); renderList(); };

  function hit(ev) {
    if (!geo) return null;
    const r = strip.getBoundingClientRect();
    const px = (ev.clientX - r.left) * (geo.W / r.width), py = (ev.clientY - r.top) * (geo.H / r.height);
    const li = Math.floor((py - geo.PT) / geo.LH);
    const k = geo.ks[li]; if (!k) return null;
    let best = null, bd = 14;
    for (const row of S.rows) {
      if (row.k !== k) continue;
      const d = Math.abs(geo.x(row.t) - px);
      if (d < bd) { bd = d; best = row; }
    }
    return best;
  }
  strip.addEventListener("pointermove", ev => {
    if (ev.pointerType !== "mouse") return;
    const r = hit(ev);
    if (r) tip.show(tipHTML(r), ev.clientX, ev.clientY); else tip.hide();
  });
  strip.addEventListener("pointerleave", () => tip.hide());
  strip.addEventListener("click", ev => {
    const r = hit(ev);
    if (!r) { tip.hide(); return; }
    tip.show(tipHTML(r), ev.clientX, ev.clientY);
    S.flash = r; drawStrip();
    const idx = visibleRows().indexOf(r);
    if (idx >= S.shown) { S.shown = idx + 1; }
    renderList();
    const li = el.querySelector(`[data-row="${S.rows.indexOf(r)}"]`);
    if (li) { li.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
  });
  function tipHTML(r) {
    return `<b>${esc(kindLabel(r.k))}</b><br><span class="num">${tUTC(r.t, true)}${r.seq != null ? " · seq " + fmt(r.seq) : ""}</span>${summary(r) ? "<br>" + summary(r) : ""}`;
  }

  /* ---------------- ledger ---------------- */
  const visibleRows = () => S.rows.filter(r => !S.hidden.has(r.k) && r.t >= S.dom[0] && r.t <= S.dom[1]);

  function summary(r) {
    const n = v => numHTML(fmt(v));
    switch (r.k) {
      case "curation": return `cycle ${n(r.cycle)} · at ${n(r.context_tokens)} · evicted ~${n(r.tokens_evicted)} <span class="co-muted">(ESTIMATE chars/4)</span>`;
      case "archive_write": return `${n(r.archive_lines)} lines · ${n(r.archive_bytes)} B`;
      case "request:injected": return `${n(r.ctx)} tokens · ${esc(shortModel(r.model))} · ${esc(r.stream)}${r.estimate ? " · ESTIMATE" : ""}`;
      case "proxy_start": { const p = params(r.note); return `mode ${esc(p.mode ?? "—")} · trigger ${n(p.trigger)} · target ${n(p.target)}`; }
      default: return r.context_tokens != null ? `context ${n(r.context_tokens)}` : "";
    }
  }
  function params(note) {
    const o = {};
    for (const part of String(note || "").split(",")) { const i = part.indexOf("="); if (i > 0) o[part.slice(0, i).trim()] = part.slice(i + 1).trim(); }
    return o;
  }
  // Did the curation reach her MAIN LOOP? Answered from the transcript witness
  // (main-loop calls), never from Ferry's own stream labels (v0.2's headline bug).
  function relief(c) {
    const w = S.witness; if (!w || !arr(w.points).length) return null;
    const ps = pick(S.series, "proxy_starts", []);
    let target = null;
    for (const p of arr(ps)) if (p.t <= c.t) target = +pick(p, "params.target", NaN) || null;
    if (target == null) target = pick(S.meta, "setpoints.proxy_start.target", null);
    // first = first main-loop reading after the curation below target; before = the
    // main-loop reading just before THAT one (the context relief actually replaced).
    let prev = null, before = null, first = null;
    for (const p of w.points) {
      if (p[1] == null) continue;
      if (p[0] > c.t && target != null && p[1] < target) { first = p; before = prev; break; }
      prev = p;
    }
    return { target, before, first };
  }
  function detail(r) {
    const n = v => numHTML(fmt(v));
    let h = "";
    if (r.k === "curation") {
      const c = arr(pick(S.series, "curations", [])).find(x => x.cycle === r.cycle && x.t === r.t) || {};
      const halo = r.evicted_halo || c.evicted_halo;
      h += `<dl class="co-kv">
        <dt>context at trigger <span class="co-muted">(measured)</span></dt><dd>${n(r.context_tokens)}</dd>
        <dt>evicted — ESTIMATE chars/4</dt><dd>${n(r.tokens_evicted)}${halo ? `<br><span class="co-muted">likely ${fmt(halo[0])}–${fmt(halo[1])} (tool results here ran 2.6–2.8 chars/token)</span>` : ""}</dd>
        <dt>turns archived</dt><dd>${n(c.turns)}</dd>
        <dt>carry</dt><dd>${r.carry_chars != null ? fmt(r.carry_chars) + " chars" : "—"}</dd>
        <dt>archive</dt><dd>${c.archive ? `${esc(c.archive.pointer || "")} · ${fmt(c.archive.bytes)} B` : "no archive_write row for this cycle"}</dd>
        <dt>curated request (Ferry's injected row)</dt><dd>${c.curated_request ? `${fmt(c.curated_request.ctx)} at ${tUTC(c.curated_request.t)}` : "none seen yet"}</dd>
      </dl>`;
      const rl = relief(r);
      if (rl === null) h += `<p class="co-small co-muted">Did it reach her main loop? Needs the transcript witness: ${esc(S.witnessErr || "loading")}.</p>`;
      else if (rl.target == null) h += `<p class="co-small co-muted">Did it reach her main loop? No target set-point read, so "relief" is undefined here.</p>`;
      else if (rl.first) h += `<p class="co-small"><b>Reached her main loop: YES</b> · first main-loop reading below target ${fmt(rl.target)}: ${numHTML(fmt(rl.first[1]))} at ${tUTC(rl.first[0])}, <b>${fmtDur(rl.first[0] - r.t)}</b> after the curation${rl.before ? ` (the reading just before: ${fmt(rl.before[1])} at ${tUTC(rl.before[0])}; ${fmtSigned(rl.first[1] - rl.before[1])})` : ""}. <span class="co-muted">Source: the transcript's own usage numbers.</span></p>`;
      else h += `<p class="co-small"><b>Reached her main loop: NOT YET</b> · no main-loop reading below target ${fmt(rl.target)} since ${tUTC(r.t)}. <span class="co-muted">That is a duration, not a fault: Ferry can only rewrite a full-history request.</span></p>`;
    }
    // The note is already in the summary line unless the summary had other content or cut it short.
    if (r.note && r.k !== "proxy_start" && (summary(r) || String(r.note).length > 90)) h += `<div class="fy-note">${esc(r.note)}</div>`;
    if (r.k === "proxy_start") {
      const p = params(r.note);
      h += `<dl class="co-kv">${Object.entries(p).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`;
    }
    if (r.extra && typeof r.extra === "object") h += `<div class="co-small"><b>unknown columns:</b> ${esc(Object.entries(r.extra).map(([k, v]) => k + "=" + v).join(", "))}</div>`;
    return h;
  }
  function renderList() {
    const rows = visibleRows();
    const total = S.rows.filter(r => !S.hidden.has(r.k)).length;
    const show = rows.slice(0, S.shown);
    const list = $("[data-list]");
    if (!S.rows.length) {
      list.innerHTML = `<li class="fy-empty">${S.seriesErr ? esc(S.seriesErr) : "0 Ferry rows in metrics.csv."}</li>`;
    } else if (!rows.length) {
      list.innerHTML = `<li class="fy-empty">0 receipts in this time range with these filters (${fmt(total)} in all time).</li>`;
    } else {
      let lastDay = null;
      list.innerHTML = show.map(r => {
        const i = S.rows.indexOf(r), alarm = ALARM_KINDS.has(r.k);
        const day = tUTC(r.t, true).slice(0, 10);
        const sep = day !== lastDay ? `<li class="fy-day num">${day}</li>` : "";
        lastDay = day;
        const col = alarm ? ALARM_COLOR : FERRY_COLOR;
        const det = detail(r);
        const open = r.k === "curation" || alarm;
        const head = `
            <span class="fy-when num">${tUTC(r.t)}</span>
            <span class="fy-what"><b${alarm ? ` style="color:${ALARM_COLOR}"` : ""}>${alarm ? "⚠ " : ""}${esc(kindLabel(r.k))}</b>${r.seq != null ? ` <span class="co-muted num">seq ${fmt(r.seq)}</span>` : ""}<br><span class="co-small">${summary(r) || (r.note ? `<span class="co-muted">${esc(String(r.note).slice(0, 90))}${String(r.note).length > 90 ? "…" : ""}</span>` : "")}</span></span>`;
        if (!det) return sep + `<li class="fy-row${S.flash === r ? " flash" : ""}" data-row="${i}" style="--rc:${col}"><div class="fy-sum">${head}</div></li>`;
        return sep + `<li class="fy-row${S.flash === r ? " flash" : ""}" data-row="${i}" style="--rc:${col}">
          <details${open ? " open" : ""}><summary class="fy-sum">${head}
          </summary><div class="fy-detail">${det}</div></details></li>`;
      }).join("");
    }
    const more = $("[data-more]");
    more.hidden = rows.length <= S.shown;
    more.textContent = `Show ${fmt(Math.min(PAGE, rows.length - S.shown))} more (${fmt(rows.length - S.shown)} not shown)`;
    const hiddenKinds = [...S.hidden].filter(k => S.rows.some(r => r.k === k));
    $("[data-range]").title = "";
    const note = `${fmt(Math.min(S.shown, rows.length))} of ${fmt(rows.length)} receipts in view${S.zoomed ? ` · ${fmt(total)} in all time` : ""}${hiddenKinds.length ? ` · hidden: ${hiddenKinds.map(kindLabel).join(", ")}` : ""}`;
    list.setAttribute("aria-label", note);
    let cap = el.querySelector(".fy-cap");
    if (!cap) { cap = document.createElement("p"); cap.className = "fy-cap co-small co-muted num"; list.before(cap); }
    cap.textContent = note;
  }
  $("[data-more]").onclick = () => { S.shown += PAGE; renderList(); };

  /* ---------------- details sections (v0.2 content, condensed) ---------------- */
  function renderSetpoints() {
    const m = S.meta, s = S.series, box = $("[data-setpoints]");
    if (!m) { box.innerHTML = `<p class="co-small">${esc(S.metaErr || "Not loaded.")}</p>`; return; }
    const sp = m.setpoints || {}, ps = sp.proxy_start, hs = sp.health, wc = pick(s, "window_column");
    box.innerHTML = `<dl class="co-kv">
      <dt>trigger</dt><dd>${ps ? fmt(ps.trigger) : "<b>no proxy_start read — not drawn</b>"} ${TAG_OK}</dd>
      <dt>target</dt><dd>${ps ? fmt(ps.target) : "—"} ${TAG_OK}</dd>
      <dt>source</dt><dd>${ps ? `proxy_start ${esc(ps.ts || "")} · seq ${fmt(ps.seq)}` : "none"}</dd>
      <dt>/health says</dt><dd>${hs ? `trigger ${fmt(hs.trigger)} · target ${fmt(hs.target)} · ${sp.agree ? "agrees" : sp.agree === false ? "<b>DISAGREES with proxy_start</b>" : "not compared"}` : "unreachable or not reported"}</dd>
      <dt>window</dt><dd><b>${fmt(pick(m, "declared.window"))}</b> declared, not measured ${tagReq("Ferry knows the window")}</dd>
      ${wc ? `<dt>Ferry window column</dt><dd>blank on ${fmt(wc.blank)} of ${fmt(wc.total)} rows${Object.keys(wc.values || {}).length ? " · values: " + esc(Object.entries(wc.values).map(([k, v]) => k + "×" + v).join(", ")) : ""}</dd>` : ""}
      <dt>reserved output buffer</dt><dd>not drawn ${tagReq("output reserve from max_tokens (not logged yet)")}</dd>
    </dl>
    ${ps ? `<details class="co-details"><summary>All proxy_start parameters, as reported</summary><dl class="co-kv">${Object.entries(ps.params || {}).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl></details>` : ""}
    <p class="co-small co-muted">Set-point changes between restarts emit no row today, so they come from proxy_start only. ${tagReq("a metrics row on every set-point change")}</p>
    ${arr(m.requires).length ? `<p class="co-small"><b>Not shown, by requirement:</b> ${arr(m.requires).map(r => `${esc(r.what)} ${tagReq(r.requires)}`).join(" · ")}</p>` : ""}`;
  }
  function renderCanary() {
    const s = S.series, box = $("[data-canary]");
    if (!s) { box.innerHTML = `<p class="co-small">${esc(S.seriesErr || "No series.")}</p>`; return; }
    const col = s.columns || {}, c = s.counts || {};
    const by = Object.entries(c.by_event || {}).sort((a, b) => b[1] - a[1]);
    box.innerHTML = `<dl class="co-kv">
      <dt>this page's server sends API</dt><dd>${esc(s.schema)}</dd>
      <dt>metrics.csv columns</dt><dd>${fmt(arr(col.header).length)} (this page expects ${fmt(arr(col.expected).length)})</dd>
      <dt>Ferry data format</dt><dd>${s.ferry_format ? (s.ferry_format.matches ? "header matches" : "<b>header differs</b>") : "—"} <span class="co-muted">(metrics.csv has no version; checked by its header)</span></dd>
      <dt>unknown columns (kept, shown)</dt><dd>${arr(col.unknown).length ? "<b>" + esc(col.unknown.join(", ")) + "</b>" : "none"}</dd>
      ${arr(col.unknown).map(u => { const x = (col.unknown_samples || {})[u] || { nonblank: 0, last: [] }; return `<dt>· ${esc(u)}: ${fmt(x.nonblank)} non-blank</dt><dd>${arr(x.last).map(v => `seq ${fmt(v.seq)} ${esc(v.event)}: <b>${esc(v.value)}</b>`).join("<br>") || "—"}</dd>`; }).join("")}
      <dt>missing columns</dt><dd>${arr(col.missing).length ? "<b>" + esc(col.missing.join(", ")) + "</b>" : "none"}</dd>
      <dt>unknown event types (own lanes)</dt><dd>${arr(c.unknown_event_types).length ? "<b>" + esc(c.unknown_event_types.join(", ")) + "</b>" : "none"}</dd>
      <dt>rows</dt><dd>${fmt(c.rows)}</dd>
      ${by.map(([k, v]) => `<dt>· ${esc(k)}</dt><dd>${fmt(v)}</dd>`).join("")}
      <dt>request rows on Ferry's chain</dt><dd>${fmt(c.main)} of ${fmt(c.requests)}</dd>
      <dt>side calls</dt><dd>${fmt(c.side_calls)} of ${fmt(c.not_interleaved)} non-interleaved${c.side_calls_provisional ? ` · ${fmt(c.side_calls_provisional)} provisional` : ""}</dd>
      <dt>other (interleaved) streams</dt><dd>${fmt(c.other_streams)} of ${fmt(c.requests)}</dd>
      <dt>estimate rows (chain / other)</dt><dd>${fmt(c.estimate_rows_main)} / ${fmt(c.estimate_rows_other)}</dd>
      <dt>request rows with blank context</dt><dd>${fmt(c.blank_context_requests)}</dd>
      <dt>unparseable timestamps</dt><dd>${fmt(c.unparseable_ts)}</dd>
    </dl>
    <p class="co-small co-muted">Ferry's "interleaved" label is not the main loop: it marked both a side call and her own main-loop request that way on 2026-11-26. Context views use the transcript's main loop instead.</p>`;
  }
  function renderWitness() {
    const w = S.witness, box = $("[data-witness]");
    if (!w) { box.innerHTML = `<p class="co-small">${esc(S.witnessErr || "Loading…")}</p>`; return; }
    const st = pick(w, "source.state");
    if (st !== "ok") { box.innerHTML = `<p class="co-small">Transcript: <b>${esc(st || "unknown")}</b>.${st === "not_configured" ? " Start the server with --transcript to enable it." : ""}</p>`; return; }
    const c = w.counts || {}, k = w.compare;
    box.innerHTML = `<p class="co-small co-muted">${esc(w.definition || "")}</p>
      <dl class="co-kv">
        <dt>main-loop API calls (unique)</dt><dd>${fmt(c.unique_calls)}</dd>
        <dt>in the Ferry era</dt><dd>${fmt(c.in_range)}</dd>
        <dt>sidechain records excluded</dt><dd>${fmt(c.sidechain_excluded)}</dd>
        <dt>lines never decoded (byte pre-filter)</dt><dd>${fmt(c.not_decoded)} of ${fmt(c.lines)}</dd>
        <dt>unparseable lines</dt><dd>${fmt(c.parse_errors)} of ${fmt(c.lines)}</dd>
        <dt>calls with no input field (blank, not 0)</dt><dd>${fmt(c.usage_without_input_fields)}</dd>
      </dl>
      ${k ? `<dl class="co-kv">
        <dt>witness calls with <b>no identical Ferry chain value</b> within ±${fmt(k.window_s)} s</dt><dd><b>${fmt(k.no_identical_within_window)}</b> of ${fmt((k.witness_points_in_ferry_era ?? 0) - (k.witness_blank_in_ferry_era ?? 0))}</dd>
        <dt>Ferry chain rows with no witness call within ±${fmt(k.window_s)} s</dt><dd><b>${fmt(k.ferry_main_rows_without_witness)}</b> of ${fmt(k.ferry_main_rows)}</dd>
        <dt>Ferry side calls whose model the main loop shows nearby</dt><dd>${fmt(k.ferry_side_calls_with_same_model_witness_call)} of ${fmt(k.ferry_side_calls)}</dd>
      </dl>` : ""}
      <p class="co-small co-muted">${esc(w.alignment || "")} ${tagReq("a requestId column in metrics.csv")}</p>`;
  }
  el.querySelectorAll("details.co-details[data-d]").forEach(d => d.addEventListener("toggle", () => {
    if (!d.open) return;
    if (d.dataset.d === "setpoints") renderSetpoints();
    if (d.dataset.d === "canary") renderCanary();
    if (d.dataset.d === "witness") renderWitness();
  }));

  /* ---------------- lifecycle ---------------- */
  let tick = 0;
  load(true);
  const stopObs = observeWidth(strip, () => drawStrip());
  return {
    refresh() { tick++; return load(tick % 4 === 0); },
    resize() { drawStrip(); },
    unmount() { stopObs(); zp.destroy(); },
  };
}

function injectStyle() {
  if (document.getElementById("fy-style")) return;
  const st = document.createElement("style");
  st.id = "fy-style";
  st.textContent = `
.fy-tiles{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px;margin:4px 0 12px}
@media (max-width:899px){.fy-tile{padding:5px 10px;border-radius:10px}.fy-tt{font-size:11.5px}
  .fy-tv{font-size:15px!important;margin:0!important;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.fy-tile:not(.warn):not(.alarm) .fy-ts{display:none}}
@media (min-width:900px){.fy-tiles{grid-template-columns:repeat(4,minmax(0,1fr))}}
.fy-tile{background:var(--surface);border:1px solid var(--rule);border-radius:12px;padding:10px 12px;min-width:0}
.fy-tile.warn{border-color:var(--warn)} .fy-tile.alarm{border-color:var(--alarm);background:var(--alarm-bg)}
.fy-tt{font-size:12px;color:var(--muted)} .fy-tv{font-size:20px;font-weight:700;margin:2px 0;overflow-wrap:anywhere}
.fy-ts{overflow-wrap:anywhere}
.fy-ledger{min-height:${0}px}
.fy-head h2{font-size:17px;margin:0}
.fy-chips{margin:8px 0}
.fy-list{list-style:none;margin:0;padding:0;border-top:1px solid var(--rule);min-height:40vh}
.fy-row{border-bottom:1px solid var(--rule);border-left:3px solid var(--rc);}
.fy-row.flash{background:var(--surface-2)}
.fy-sum{display:flex;gap:12px;align-items:flex-start;padding:8px 10px;min-height:44px;list-style:none}
.fy-row summary{cursor:pointer}
.fy-row summary::-webkit-details-marker{display:none}
.fy-when{flex:0 0 auto;font-size:13px;line-height:1.35;width:72px;color:var(--muted)}
.fy-day{padding:10px 10px 4px;font-size:12px;letter-spacing:.06em;color:var(--muted);border-bottom:1px solid var(--rule)}
.fy-what{flex:1 1 auto;min-width:0;line-height:1.35;overflow-wrap:anywhere}
.fy-detail{padding:0 10px 10px 94px}
@media (max-width:600px){.fy-detail{padding:0 10px 10px 12px}}
.fy-note{font:12.5px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--muted);overflow-wrap:anywhere;margin:4px 0}
.fy-empty{padding:16px 10px;color:var(--muted)}
.fy-cap{margin:6px 0}
`;
  document.head.appendChild(st);
}
