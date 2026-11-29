// tabs/voice.js — "How is she sounding, and how am I?"
// A seismograph on the SAME event-sequence axis as Events (x = `i` from /api/v1/events).
//   ZARA lane on top, LUPO lane below (L-06: "a graph for you, graph for me").
//   Each lane is split by REGISTER and the registers are never pooled (D-06):
//     Zara: final text | narration      Lupo: terminal | web bridge
//   A few Tier A metrics (chosen with chips, at most 4) are thin lines; each metric has ONE scale shared
//   by every register, so a line's height can be compared lane to lane.
//   Points under 100 words (`valid: false`) are drawn HOLLOW and are never joined into a line.
//   Lines join only the valid points of one register, in order. No smoothing, no trend line, no
//   composite score (D-05): a handful of points of a hunting variable is not a trend.
//   Seams through every lane: Ferry curations (D-08), model changes (D-07), and drops not caused by
//   Ferry. Gaps over 10 min (the same GAP_SEAM_S as Events) are faint dotted lines: time passed there.
//   HYPOTHESIS: no noise floor measured yet (D-02, D-06), on the chart itself.
//   Other minds: opt-in, not enabled (D-01) — a labelled empty strip, never data.
// Hover: tooltip. Click/tap a point: the Events detail pattern under the chart (facts, size,
// content from /api/v1/event/<seq>, all Tier A metrics). Privacy (D-01): private events never have
// voice points; if one ever arrives, its content is not requested.
// v0.4 (spec 42 "Voice": no new metrics): every stroke and mark reads weights() at draw time (chunky by
// default; "normal" reproduces v0.3), touch is the shared zoomPan/gestures helper (pinch, two-finger pan,
// one-finger horizontal pan; vertical scrolls the page), secondary sections are twisties ("The counts",
// "How to read it", and the detail pane's metrics and content), names come from names() only (the group
// bars fit any name), and the breadcrumb hooks snapshot/restore/crumbLabel carry zoom, lines and the open point.
import {
  esc, fmt, fmtDur, tUTC, shortModel, tagHyp,
  typeInfo, FERRY_COLOR, PRIVATE_COLOR, NOT_FERRY_DROP_COLOR, NOT_FERRY_DROP_LABEL, GAP_SEAM_S, SERIES,
  svgEl, createSVG, scaleLinear, axisEvents, createTooltip, zoomPan, createLabelPlacer, chartHeight, observeWidth,
  swatchHTML, pick, arr, eventTipHTML, kvHTML, eventFactRows, eventSizeRows, loadContent, failureHTML,
  VOICE_METRICS, VOICE_REGISTERS, voiceValue,
  names, onNames, weights, WEIGHTS, textW, rememberTwisties,
} from "../common.js";

export const id = "voice";
export const label = "Voice";
export const group = "CHANGE";
export const question = "How is she sounding, and how am I?";
export const explain = "These lines follow how she writes and how you write, message by message, and nobody knows yet how much they wobble on their own.";

// Metric lines use the shared, validated SERIES palette (common.js): three slots, each with its own dash,
// so colour never carries identity alone. Three is the most the validator passes all-pairs.
const MAX_METRICS = SERIES.length;
const SLOTS = SERIES.map(s => s.color);
const DASH = SERIES.map(s => s.dash);
const DASH_CSS = SERIES.map(s => s.css);
const METRICS = VOICE_METRICS;
const METRIC_ORDER = Object.keys(METRICS);
const DEFAULT_METRICS = ["mattr", "mean_sentence_len", "hedge_density"];
// A line never joins two points across a seam (Ferry curation, model change, a drop) or across a pause
// longer than this: the far side may be a different state, and a line would claim continuity (D-07, D-08).
const LINE_BREAK_S = 3600;
// dashes are designed at the "normal" line token and stretched in proportion when chunkier
const WEIGHTS_NORMAL_LINE = WEIGHTS.normal.line;

// Lanes: group (speaker) → registers. Weight = relative height. Zara's is bigger (L-06: "your graph is
// more important"), and final text bigger than narration (narration is mostly too short to trust).
const LANES = [
// v0.4: ids are mind-* / human-* (names are config); `legacy` = the v0.3 server's key, read for one version.
  { reg: "mind-final",     legacy: "zara-final",     group: "mind",  name: "final text",  type: "mind-text-final",     w: 1.5 },
  { reg: "mind-narration", legacy: "zara-narration", group: "mind",  name: "narration",   type: "mind-text-narration", w: 1.0 },
  { reg: "human-terminal", legacy: "lupo-terminal",  group: "human", name: "terminal",    type: "human-terminal",      w: 1.0 },
  { reg: "human-web",      legacy: "lupo-web",       group: "human", name: "web bridge",  type: "human-web",           w: 1.0 },
];
const GROUP_LABEL = { get mind() { return names().mindLabel.toUpperCase(); }, get human() { return names().human.toUpperCase(); } };

// a rotated group-bar name must fit `avail` px: shrink to 8 px, then shorten ("GENEVIEVE-MO…"). Measured on
// the real <text> (getBBox, before the rotation), because bold tracked caps run far wider than an estimate.
function fitVertical(node, text, avail, px0) {
  const len = () => { try { return node.getBBox().width; } catch (e) { return textW(node.textContent, px) * 1.4; } };
  let px = px0;
  node.style.fontSize = px + "px";
  while (px > 8 && len() > avail) { px -= 0.5; node.style.fontSize = px + "px"; }
  let t = text;
  while (t.length > 1 && len() > avail) { t = t.slice(0, -2) + "…"; node.textContent = t; }
  return { text: t, px };
}
const num = v => (v === null || v === undefined || v === "" || !isFinite(+v) ? null : +v);
const mfmt = voiceValue;
const median = a => { if (!a.length) return null; const s = a.slice().sort((x, y) => x - y), h = s.length >> 1; return s.length % 2 ? s[h] : (s[h - 1] + s[h]) / 2; };

/* ------------------------------------------------------------------ data */

function prepVoice(d) {
  const pts = {};
  for (const L of LANES) {
    pts[L.reg] = arr(pick(d, "points." + L.reg, null) ?? pick(d, "points." + L.legacy, [])).filter(p => isFinite(+p.i)).map(p => ({ ...p, reg: L.reg, i: +p.i }))
      .sort((a, b) => a.i - b.i);
  }
  // one scale per metric, shared by every register: the range of the VALID points (invalid ones that fall
  // outside are drawn at the edge as off-scale marks, never stretch the scale)
  const dom = {};
  for (const m of METRIC_ORDER) {
    let lo = Infinity, hi = -Infinity, loA = Infinity, hiA = -Infinity;
    for (const L of LANES) for (const p of pts[L.reg]) {
      const v = num(p[m]); if (v === null) continue;
      loA = Math.min(loA, v); hiA = Math.max(hiA, v);
      if (p.valid) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    }
    if (!isFinite(lo)) { lo = loA; hi = hiA; }
    if (!isFinite(lo)) { dom[m] = null; continue; }
    const span = Math.max(hi - lo, Math.abs(hi) * 0.05, 1e-3), pad = span * 0.1;
    // never pad past what the metric can be: rates and densities are >= 0; MATTR and question share are <= 1
    const capHi = m === "mattr" || m === "question_rate" ? 1 : Infinity;
    dom[m] = [loA >= 0 ? Math.max(0, lo - pad) : lo - pad, Math.min(capHi, hi + pad)];
  }
  const all = LANES.flatMap(L => pts[L.reg]).sort((a, b) => a.i - b.i || a.reg.localeCompare(b.reg));
  // the event axis and its gaps come with /voice (v0.3.1), so the chart draws without /events
  const ax = d.axis || null;
  return {
    pts, dom, all, seams: arr(d.seams), counts: d.counts || {}, label: d.label, lexicon: d.lexicon,
    axis: ax && ax.n_events ? { i0: +ax.i0, i1: +ax.i1, n: +ax.n_events } : null,
    gaps: arr(ax && ax.gaps).map(g => ({ i: +g.i, s: +g.gap_s })),
    method: d.method, otherMinds: d.other_minds, source: d.source || {}, generated: num(d.generated_at),
  };
}
function prepEvents(d) {
  const evs = arr(d && d.events).filter(e => isFinite(+e.i)).sort((a, b) => a.i - b.i);
  const byI = new Map(evs.map(e => [+e.i, e]));
  const gaps = [];
  for (let k = 1; k < evs.length; k++) {
    const a = num(evs[k - 1].ts), b = num(evs[k].ts);
    const s = num(evs[k].gap_before_s) ?? (a !== null && b !== null ? b - a : null);
    if (s !== null && s > GAP_SEAM_S) gaps.push({ i: +evs[k].i, s });
  }
  return { evs, byI, gaps, n: evs.length, i0: evs.length ? +evs[0].i : 0, i1: evs.length ? +evs[evs.length - 1].i : 0,
           curations: arr(d && d.curations), boundary: d && d.boundary };
}

/* ------------------------------------------------------------------ mount */

export function mount(el, api) {
  el.innerHTML = `
    <div class="vo-head" data-head><span class="co-muted co-small">Loading voice…</span></div>
    <details class="co-twisty vo-tw" data-twisty="counts" data-open-phone="false" hidden>
      <summary>The counts <span class="co-tw-aside num" data-counts-aside></span></summary>
      <div class="co-twisty-body vo-sub num" data-counts></div>
    </details>
    <div class="co-row vo-ctl co-scrollrow" data-metrics role="group" aria-label="Metrics shown (at most ${MAX_METRICS})"></div>
    <div class="co-row vo-ctl co-scrollrow" data-ranges role="group" aria-label="Range"></div>
    <div class="co-chart vo-chart" data-chart tabindex="0" aria-label="Voice seismograph. Arrow keys move between points, Enter opens one."></div>
    <div class="vo-status num" data-status></div>
    <div class="co-row vo-ctl" data-zoom>
      <span class="vo-lbl">zoom</span>
      <button type="button" class="vo-btn" data-zx="out" aria-label="Zoom out">−</button>
      <button type="button" class="vo-btn" data-zx="in" aria-label="Zoom in">+</button>
      <button type="button" class="co-chip" data-short aria-pressed="true" title="Show or hide the hollow points (under 100 words)">Short ones (hollow)</button>
    </div>
    <div data-detail></div>
    <details class="co-twisty vo-tw" data-twisty="how-to-read" data-open-phone="false" open hidden>
      <summary>How to read it <span class="co-tw-aside" data-read-aside></span></summary>
      <div class="co-twisty-body">
        <div class="vo-legend" data-legend></div>
        <div class="vo-scales num" data-scales></div>
      </div>
    </details>`;
  const $ = s => el.querySelector(s);
  const head = $("[data-head]"), metricsEl = $("[data-metrics]"), ranges = $("[data-ranges]"), chartEl = $("[data-chart]");
  const statusEl = $("[data-status]"), detailEl = $("[data-detail]"), legendEl = $("[data-legend]"), scalesEl = $("[data-scales]");
  const countsTw = $('[data-twisty="counts"]'), countsEl = $("[data-counts]"), countsAside = $("[data-counts-aside]");
  const readTw = $('[data-twisty="how-to-read"]'), readAside = $("[data-read-aside]");

  const S = { V: null, E: null, err: null, evErr: null, slots: DEFAULT_METRICS.slice(0, MAX_METRICS), xDom: null, range: "all",
              showShort: true, focus: null, mtime: null, pendingFocus: null };
  while (S.slots.length < MAX_METRICS) S.slots.push(null);
  let chart = null, tip = null, xz = null, geo = null, detailToken = 0, hypEl = null;
  // metric -> colour slot is stable while a metric stays on (removing one never recolours the others)
  const active = () => S.slots.map((m, k) => ({ m, k })).filter(a => a.m);

  /* ---------- load ---------- */
  async function load(force = false) {
    const r = await api.get("api/v1/voice");
    if (!r.ok) { if (!S.V || force) { S.err = r; S.V = null; paint(); } return; }
    const d = r.data;
    if (d.source && d.source.state && d.source.state !== "ok") { S.err = { kind: "source", source: d.source }; S.V = null; paint(); return; }
    const mt = pick(d, "source.mtime", null);
    const changed = !S.V || force || mt !== S.mtime;
    S.V = prepVoice(d); S.err = null; S.mtime = mt;
    // a named range follows new events (e.g. "All" keeps the newest in view); a hand zoom stays put
    const place = () => { if (!S.xDom || S.range) applyRange(S.range || "all", false); else S.xDom = clampX(S.xDom); };
    place(); paint();                       // draw from /voice alone; /events only adds records (tooltips, details)
    if (changed || !S.E) {
      const re = await api.get("api/v1/events");
      if (re.ok && !(re.data.source && re.data.source.state !== "ok")) { S.E = prepEvents(re.data); S.evErr = null; }
      else { S.evErr = re.ok ? { kind: "source", message: pick(re.data, "source.state", "") } : re; }
      place(); paint();
    }
    if (S.pendingFocus !== null) { const i = S.pendingFocus; S.pendingFocus = null; focusI(i); }
  }
  // focus(i): open the point at event #i (from another tab: #voice?i=553)
  function focusI(i) {
    if (!S.V) { S.pendingFocus = i; return; }
    const p = S.V.all.find(q => q.i === +i);
    if (!p) { statusEl.textContent = `Event #${i} has no voice reading (only ${esc(names().mindLabel)}'s text and ${esc(names().human)}'s messages are measured).`; return; }
    if (!p.valid && !S.showShort) { S.showShort = true; const b = el.querySelector("[data-short]"); if (b) b.setAttribute("aria-pressed", "true"); }
    S.xDom = clampX([p.i - 90, p.i + 90]); S.range = null; paintRangesPressed();
    openDetail(p, true);
  }

  /* ---------- x domain (event #) ---------- */
  function xBounds() {
    let a = 0, b = 1;
    if (S.V && S.V.axis) { a = S.V.axis.i0; b = S.V.axis.i1; }
    else if (S.E && S.E.n) { a = S.E.i0; b = S.E.i1; }
    else if (S.V && S.V.all.length) { a = 0; b = S.V.all[S.V.all.length - 1].i; }
    return [a - 0.5, Math.max(a + 0.5, b + 0.5)];
  }
  function clampX([a, b]) {
    const [l0, l1] = xBounds(), full = l1 - l0;
    let span = Math.min(full, Math.max(10, b - a));
    const c = (a + b) / 2; a = c - span / 2; b = c + span / 2;
    if (a < l0) { b += l0 - a; a = l0; }
    if (b > l1) { a -= b - l1; b = l1; }
    return [Math.max(l0, a), Math.min(l1, b)];
  }
  function applyRange(key, redraw = true) {
    S.range = key;
    const [l0, l1] = xBounds();
    if (key === "all") S.xDom = [l0, l1];
    else if (key.startsWith("last")) { const m = +key.slice(4); S.xDom = clampX([l1 - m, l1]); }
    else if (key.startsWith("seam")) {
      const s = S.V && S.V.seams[+key.slice(4)];
      if (s) S.xDom = clampX([s.i - 90, s.i + 90]);
    }
    if (redraw) { paintRanges(); draw(); }
  }

  /* ---------- paint ---------- */
  function paint() {
    paintHead(); paintMetrics(); paintRanges(); paintLegend();
    if (!S.V) { renderError(); return; }
    draw();
  }
  function renderError() {
    if (chart) { chart.svg.remove(); chart = null; }
    const e = S.err || { kind: "loading" };
    chartEl.innerHTML = `<div class="co-err" style="min-height:${chartHeight()}px">${failureHTML(e.kind === "source" ? { kind: "source", state: e.source.state } : e, "/api/v1/voice")}</div>`;
    statusEl.textContent = "";
  }
  function paintHead() {
    const V = S.V;
    if (!V) { head.innerHTML = ""; countsTw.hidden = true; return; }
    const c = reg => {
      const n = V.pts[reg].length, v = V.pts[reg].filter(p => p.valid).length;
      return `<b class="num">${fmt(n - v)} of ${fmt(n)}</b>`;
    };
    const total = V.all.length, nValid = V.all.filter(p => p.valid).length;
    const nCur = V.seams.filter(s => s.kind === "curation").length, nMod = V.seams.filter(s => s.kind === "model-change").length;
    head.innerHTML = `
      <div class="vo-now"><span class="co-big num">${fmt(total)}</span><span>messages measured · ${fmt(nValid)} long enough to read (100+ words)</span></div>${S.evErr ? `
      <div class="vo-warn co-warntext">Event details unavailable (${esc(S.evErr.kind)}): the points are drawn, their tooltips and sizes are not.</div>` : ""}`;
    // a failure is never hidden behind a closed twisty: the warning above sits outside it.
    // the per-register counts: a twisty, closed at first (its aside carries the total), so the chart and its
    // axis fit a 900 px desktop and a phone can still reach the counts (v0.3 hid them on a phone)
    countsTw.hidden = false;
    countsAside.textContent = `${fmt(total - nValid)} of ${fmt(total)} too short`;
    countsEl.innerHTML = `<div>too short to trust (hollow): ${esc(names().mindLabel)} final ${c("mind-final")} · narration ${c("mind-narration")} · ${esc(names().human)} terminal ${c("human-terminal")} · web ${c("human-web")}</div>
      <div>${fmt(nCur)} Ferry ${nCur === 1 ? "curation" : "curations"} · ${fmt(nMod)} model ${nMod === 1 ? "change" : "changes"}
        · lexicon <code>${esc(V.lexicon || "—")}</code></div>`;
  }
  function paintMetrics() {
    if (!S.V) { metricsEl.innerHTML = ""; return; }
    metricsEl.innerHTML = `<span class="vo-lbl">lines</span>` + METRIC_ORDER.map(m => {
      const slot = S.slots.indexOf(m), on = slot >= 0;
      const sw = on ? `<span class="vo-ln" style="border-top-color:${SLOTS[slot]};border-top-style:${DASH_CSS[slot]}"></span>` : "";
      return `<button type="button" class="co-chip" data-metric="${m}" aria-pressed="${on}" title="${esc(METRICS[m].long)}">${sw}${esc(METRICS[m].short)}</button>`;
    }).join("");
  }
  function paintRanges() {
    if (!S.V) { ranges.innerHTML = ""; return; }
    const [l0, l1] = xBounds(), n = l1 - l0;
    const opts = [["all", `All ${fmt(Math.round(n))} events`]];
    for (const m of [400, 120]) if (n > m * 1.5) opts.push(["last" + m, `Last ${m}`]);
    S.V.seams.forEach((s, k) => {
      if (s.kind === "curation") opts.push(["seam" + k, `Ferry curation${s.cycle !== null && s.cycle !== undefined ? " " + s.cycle : ""}`]);
      else if (s.kind === "model-change") opts.push(["seam" + k, `Model → ${shortModel(s.to)}`]);
    });
    ranges.innerHTML = `<span class="vo-lbl">range</span>` + opts.map(([k, t]) => `<button type="button" class="co-chip" data-range="${esc(k)}" aria-pressed="${S.range === k}">${esc(t)}</button>`).join("");
  }
  function paintRangesPressed() { ranges.querySelectorAll("[data-range]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.range === S.range))); }
  function paintLegend() {
    if (!S.V) { legendEl.innerHTML = ""; scalesEl.innerHTML = ""; readTw.hidden = true; return; }
    readTw.hidden = false;
    readAside.textContent = active().length ? `${active().length} ${active().length === 1 ? "line" : "lines"}, ${active().length === 1 ? "its" : "each its"} own scale` : "no line chosen";
    // the swatches follow the line weight through the shell's --w-* properties (no redraw needed)
    const w = weights(), mr = Math.min(5.5, w.mark * 0.62);
    legendEl.innerHTML = `
      <span><svg class="vo-mk" viewBox="0 0 16 14" aria-hidden="true"><circle cx="8" cy="7" r="${mr}" style="fill:var(--muted)"/></svg>solid point = 100+ words</span>
      <span><svg class="vo-mk" viewBox="0 0 16 14" aria-hidden="true"><circle cx="8" cy="7" r="${mr * 0.82}" style="fill:none;stroke:var(--muted);stroke-width:var(--w-thin)"/></svg>hollow = under 100 words: too short to trust, never joined</span>
      <span><svg class="vo-mk" viewBox="0 0 16 14" aria-hidden="true"><path d="M3,12 L8,3 L13,12 Z" style="fill:none;stroke:var(--muted);stroke-width:var(--w-thin)"/></svg>off the scale (a short one)</span>
      <span><svg class="vo-mk" viewBox="0 0 16 14" aria-hidden="true"><line x1="8" x2="8" y1="0" y2="14" style="stroke:${FERRY_COLOR};stroke-width:calc(var(--w-seam) * 1.6)"/></svg>Ferry curation reached her</span>
      <span><svg class="vo-mk" viewBox="0 0 16 14" aria-hidden="true"><line x1="8" x2="8" y1="0" y2="14" style="stroke:var(--model);stroke-width:calc(var(--w-seam) * 1.4)"/></svg>model changed</span>
      <span><svg class="vo-mk" viewBox="0 0 16 14" aria-hidden="true"><line x1="8" x2="8" y1="0" y2="14" stroke-dasharray="3 2" style="stroke:${NOT_FERRY_DROP_COLOR};stroke-width:var(--w-seam)"/></svg>${esc(NOT_FERRY_DROP_LABEL)}</span>
      <span><svg class="vo-mk" viewBox="0 0 16 14" aria-hidden="true"><line x1="8" x2="8" y1="0" y2="14" stroke-dasharray="1 2.5" style="stroke:var(--faint);stroke-width:1.2"/></svg>more than ${esc(fmtDur(GAP_SEAM_S))} passed</span>`;
    const sc = active().map(({ m, k }) => {
      const d = S.V.dom[m];
      return `<span class="vo-sc"><span class="vo-ln" style="border-top-color:${SLOTS[k]};border-top-style:${DASH_CSS[k]}"></span>${esc(METRICS[m].long)}: ${d ? `${esc(mfmt(m, d[0]))} (lane bottom) to ${esc(mfmt(m, d[1]))} (top)` : "no data"}</span>`;
    }).join(" · ");
    scalesEl.innerHTML = active().length
      ? `Each line has its own scale, the same in every lane, printed in the line's colour at each lane's top and bottom right: ${sc}. Lines break at every seam and at pauses over ${fmtDur(LINE_BREAK_S)}. x = event # (in order, not time), the same axis as Events. Registers are never pooled (D-06); there is no trend line and no combined score (D-05).`
      : "";
  }

  /* ---------- the chart ---------- */
  function ensureChart() {
    if (chart) return;
    chartEl.innerHTML = "";
    hypEl = document.createElement("div");
    hypEl.className = "vo-hyp";
    chartEl.appendChild(hypEl);
    chart = createSVG(chartEl, { height: chartHeight(), label: `Voice seismograph: ${names().mindLabel}'s registers on top, ${names().human}'s below, metrics per event` });
    tip = createTooltip(chartEl);
    xz = zoomPan(chartEl, {
      get: () => S.xDom, set: d => { S.xDom = d; S.range = null; paintRangesPressed(); draw(); },
      plot: () => geo ? { left: geo.M.l, width: geo.pw } : { left: 0, width: chartEl.clientWidth }, bounds: xBounds, minSpan: 10,
    });
    chartEl.addEventListener("pointermove", onHover);
    chartEl.addEventListener("pointerleave", () => tip && tip.hide());
    chartEl.addEventListener("click", onClick);
    chartEl.addEventListener("keydown", onKey);
  }

  function layout(W, H) {
    const single = active().length === 1;
    const narrow = W < 600;
    const g = weights().gapScale;           // chunky: less empty space between lanes
    const bar = weights().name === "chunky" ? 16 : 14;   // the MIND / HUMAN group bar
    const M = { l: bar + 6 + (single ? 36 : 4), r: 8, t: 34, b: 40 };
    const other = 22, groupGap = Math.round(14 * g), subGap = Math.max(3, Math.round(6 * g));
    const avail = H - M.t - M.b - other - groupGap - subGap * 2 - 6;
    const wsum = LANES.reduce((s, L) => s + L.w, 0);
    let y = M.t;
    const lanes = LANES.map((L, k) => {
      if (k > 0) y += LANES[k - 1].group !== L.group ? groupGap : subGap;
      const h = Math.max(36, avail * L.w / wsum);
      const r = { ...L, y0: y, y1: y + h, h };
      y += h;
      return r;
    });
    const otherY = y + 6;
    return { M, lanes, otherY, other, single, narrow, bar, plotBottom: otherY + other };
  }

  function draw() {
    if (!S.V) return;
    ensureChart();
    hypEl.innerHTML = `${tagHyp()}<span class="vo-hyp-long">Each reading is a state at one moment, not who she is. With no noise floor, no change here is yet known to be real.</span>`;
    chart.resize(Math.max(300, chartHeight({ frac: 0.62 })));     // the plot itself is >= 60% of the viewport
    chart.clear();
    chart.svg.setAttribute("aria-label", `Voice seismograph: ${names().mindLabel}'s registers on top, ${names().human}'s below, metrics per event`);
    const w = weights();          // read at DRAW time: a weight change + resize() redraws with the new tokens
    const W = chart.width, H = chart.height;
    const Lo = layout(W, H), M = Lo.M, pw = W - M.l - M.r;
    if (!S.xDom) S.xDom = xBounds();
    const [d0, d1] = S.xDom;
    const x = scaleLinear([d0, d1], [M.l, M.l + pw]);
    geo = { x, M, pw, W, H, Lo, ys: {} };
    const svg = chart.svg;
    const defs = svgEl("defs", {}, svg);
    const cp = svgEl("clipPath", { id: "vo-clip" }, defs);
    svgEl("rect", { x: M.l, y: 0, width: pw, height: H }, cp);
    const gBg = svgEl("g", {}, svg), gSeam = svgEl("g", {}, svg);
    const gData = svgEl("g", { "clip-path": "url(#vo-clip)" }, svg), gLab = svgEl("g", {}, svg);
    const yTop = M.t, yBot = Lo.plotBottom;

    // lane frames + group bars (MIND / HUMAN names) in the left gutter
    for (const L of Lo.lanes) {
      svgEl("rect", { x: M.l, y: L.y0, width: pw, height: L.h, style: { fill: "var(--surface)", stroke: "var(--rule)" }, "stroke-width": 1 }, gBg);
      svgEl("line", { x1: M.l, x2: M.l + pw, y1: (L.y0 + L.y1) / 2, y2: (L.y0 + L.y1) / 2, class: "co-grid" }, gBg);
    }
    for (const g of ["mind", "human"]) {
      const ls = Lo.lanes.filter(L => L.group === g), a = ls[0].y0, b = ls[ls.length - 1].y1;
      svgEl("rect", { x: 2, y: a, width: Lo.bar, height: b - a, rx: 3, style: { fill: `var(--fam-${g})` } }, gBg);
      const cy = (a + b) / 2, cx = 2 + Lo.bar / 2;
      // names are config: any name must fit the bar's height (shrink to 8 px, then shorten with an ellipsis)
      const t = svgEl("text", { x: cx, y: cy, transform: `rotate(-90 ${cx} ${cy})`, "text-anchor": "middle", "dominant-baseline": "central",
        style: { fill: "var(--bg)", fontWeight: 700, letterSpacing: ".08em" }, text: GROUP_LABEL[g] }, gBg);
      const fit = fitVertical(t, GROUP_LABEL[g], b - a - 8, Lo.bar >= 16 ? 11.5 : 10.5);
      if (fit.text !== GROUP_LABEL[g]) svgEl("title", { text: GROUP_LABEL[g] }, t);
    }
    // other minds: opt-in, not enabled (D-01)
    svgEl("rect", { x: M.l, y: Lo.otherY, width: pw, height: Lo.other, rx: 3, "stroke-dasharray": "3 3", style: { fill: "none", stroke: "var(--rule)" } }, gBg);
    svgEl("text", { x: M.l + 8, y: Lo.otherY + Lo.other / 2 + 4, class: "co-axislabel", style: { fill: "var(--faint)" },
      text: Lo.narrow ? "Other minds: opt-in, not enabled (D-01)" : "Other minds: opt-in, not enabled (D-01). Nothing about them is measured or drawn." }, gBg);

    // single-metric mode: a real y axis per lane
    const ys = {};
    for (const L of Lo.lanes) {
      ys[L.reg] = {};
      for (const { m } of active()) {
        const d = S.V.dom[m]; if (!d) continue;
        ys[L.reg][m] = scaleLinear(d, [L.y1 - 4, L.y0 + 4]);
      }
    }
    geo.ys = ys;
    if (Lo.single) {
      const m = active()[0].m;
      for (const L of Lo.lanes) {
        const y = ys[L.reg][m]; if (!y) continue;
        const tv = y.ticks(L.h > 70 ? 3 : 2).filter(v => y(v) >= L.y0 + 6 && y(v) <= L.y1 - 4);
        for (const v of tv) {
          svgEl("line", { x1: M.l, x2: M.l + pw, y1: y(v), y2: y(v), class: "co-grid" }, gBg);
          svgEl("text", { x: M.l - 4, y: y(v) + 4, "text-anchor": "end", class: "co-tick", text: mfmt(m, v) }, gBg);
        }
      }
    }

    // seams: curations, model changes, drops not by Ferry — through every lane. Gaps > 10 min: faint dotted.
    const placeLabel = createLabelPlacer({ x0: M.l, x1: M.l + pw, rows: 2 });   // shared with Tide and Events
    for (const g of (S.V.gaps.length || !S.E ? S.V.gaps : S.E.gaps)) {
      const px = x(g.i - 0.5); if (px < M.l || px > M.l + pw) continue;
      // background "time passed here" marks stay hairlines in both weights: there are dozens, and they are not data
      svgEl("line", { x1: px, x2: px, y1: yTop, y2: yBot, "stroke-dasharray": "1 3", "stroke-width": 1, style: { stroke: "var(--faint)" } }, gSeam);
    }
    // seams follow the seam token (normal 1.25 → v0.3's 2 / 1.75 / 1.25; chunky 2.25 → 3.6 / 3.15 / 2.25)
    const sw = w.seam;
    const seamStyle = s => s.kind === "curation" ? { c: FERRY_COLOR, w: sw * 1.6, dash: null, t: `Ferry curation${s.cycle !== null && s.cycle !== undefined ? " " + s.cycle : ""}` }
      : s.kind === "model-change" ? { c: "var(--model)", w: sw * 1.4, dash: null, t: `model → ${shortModel(s.to)}` }
      : { c: NOT_FERRY_DROP_COLOR, w: sw, dash: "4 3", t: NOT_FERRY_DROP_LABEL };
    const order = { curation: 0, "model-change": 1 };
    for (const s of S.V.seams.slice().sort((a, b) => (order[a.kind] ?? 2) - (order[b.kind] ?? 2))) {
      const px = x(s.i - 0.5); if (px < M.l - 0.5 || px > M.l + pw + 0.5) continue;
      const st = seamStyle(s);
      svgEl("line", { x1: px, x2: px, y1: yTop - 4, y2: yBot, "stroke-width": st.w, "stroke-dasharray": st.dash, style: { stroke: st.c } }, gSeam);
      const p = placeLabel(px, st.t);
      if (p) svgEl("text", { x: p.x, y: yTop - 8 - p.row * 13, "text-anchor": p.anchor, class: "co-marklabel", style: { fill: st.c }, text: st.t }, gLab);
    }

    // where lines must break: every seam, and every pause over LINE_BREAK_S
    const breaks = S.V.seams.map(s => s.i).concat((S.V.gaps.length || !S.E ? S.V.gaps : S.E.gaps).filter(g => g.s > LINE_BREAK_S).map(g => g.i)).sort((a, b) => a - b);
    const brokenBetween = (a, b) => { let lo = 0, hi = breaks.length; while (lo < hi) { const m = (lo + hi) >> 1; if (breaks[m] <= a) lo = m + 1; else hi = m; } return lo < breaks.length && breaks[lo] <= b; };
    // data: per lane, per metric: a thin line through VALID points only; points solid / hollow
    const short = S.showShort;
    const lineW = w.line, dashK = w.line / WEIGHTS_NORMAL_LINE;
    const dashFor = k => DASH[k] ? DASH[k].split(/\s+/).map(v => +(+v * dashK).toFixed(2)).join(" ") : null;
    let nVis = 0, nVisValid = 0;
    for (const L of Lo.lanes) {
      const pts = S.V.pts[L.reg].filter(p => p.i >= d0 - 1 && p.i <= d1 + 1);
      nVis += pts.length; nVisValid += pts.filter(p => p.valid).length;
      // dense: too many points per px for full-size marks (normal: v0.3's pw/3; chunky marks need more room)
      const dense = pts.length > pw / (w.mark * 2 / 3);
      active().forEach(({ m, k }) => {
        const y = ys[L.reg][m]; if (!y) return;
        const col = SLOTS[k];
        const valid = pts.filter(p => p.valid && num(p[m]) !== null);
        if (valid.length > 1) {
          const dpath = valid.map((p, j) => `${j && !brokenBetween(valid[j - 1].i, p.i) ? "L" : "M"}${x(p.i).toFixed(1)},${y(+p[m]).toFixed(1)}`).join("");
          // the line token, with its dash stretched to match (a 3.5 px dotted line needs longer gaps to stay dotted)
          svgEl("path", { d: dpath, "stroke-width": lineW, "stroke-dasharray": dashFor(k), "stroke-linejoin": "round", style: { fill: "none", stroke: col, opacity: 0.9 } }, gData);
        }
        // mark radius: 0.62 × the mark token (normal 2.8 = v0.3; chunky 4.3); dense views 0.4 × (1.8 / 2.8)
        const r = w.mark * (dense ? 0.4 : 0.62), rh = w.mark * (dense ? 0.36 : 0.51), tr = w.mark / 4.5;
        for (const p of pts) {
          const v = num(p[m]); if (v === null) continue;
          if (!p.valid && !short) continue;
          const px = x(p.i), [ylo, yhi] = [L.y1 - 4, L.y0 + 4];
          let py = y(v), off = 0;
          if (py > ylo) { py = ylo; off = -1; } else if (py < yhi) { py = yhi; off = 1; }
          if (off) {   // off the shared scale: a hollow triangle at the edge, pointing the way it went
            const a = 3.2 * tr, b = 3 * tr, c = 2.5 * tr;
            const t = off > 0 ? `M${px - a},${py + b} L${px},${py - c} L${px + a},${py + b} Z` : `M${px - a},${py - b} L${px},${py + c} L${px + a},${py - b} Z`;
            svgEl("path", { d: t, "stroke-width": w.thin, style: { fill: "none", stroke: col, opacity: 0.45 } }, gData);
          } else if (p.valid) {
            svgEl("circle", { cx: px, cy: py, r, style: { fill: col } }, gData);
          } else {
            svgEl("circle", { cx: px, cy: py, r: rh, "stroke-width": w.thin, style: { fill: "none", stroke: col, opacity: 0.5 } }, gData);
          }
        }
      });
      // focus band: at least as wide as a point, so it reads on top of chunky marks
      if (S.focus && S.focus.reg === L.reg && S.focus.i >= d0 && S.focus.i <= d1) {
        const px = x(S.focus.i), fw = Math.max(10, w.mark * 2 + 4);
        svgEl("rect", { x: px - fw / 2, y: L.y0 + 1, width: fw, height: L.h - 2, rx: 2, style: { fill: "var(--accent)", opacity: 0.18 }, "pointer-events": "none" }, gData);
      }
      // lane label (inside, top-left, with halo) + numerator over denominator
      const all = S.V.pts[L.reg], nv = all.filter(p => p.valid).length;
      svgEl("text", { x: M.l + 6, y: L.y0 + 13, class: "co-marklabel", style: { fill: "var(--ink)", fontWeight: 600 },
        text: `${L.name}` + (Lo.narrow ? ` · ${all.length - nv}/${all.length} short` : ` · ${fmt(all.length)} messages, ${fmt(all.length - nv)} of ${fmt(all.length)} too short`) }, gLab);
      if (all.length && !pts.length) svgEl("text", { x: M.l + pw / 2, y: (L.y0 + L.y1) / 2 + 4, "text-anchor": "middle", class: "co-axislabel", style: { fill: "var(--faint)" }, text: "none in this range" }, gLab);
      if (!all.length) svgEl("text", { x: M.l + pw / 2, y: (L.y0 + L.y1) / 2 + 4, "text-anchor": "middle", class: "co-axislabel", style: { fill: "var(--faint)" }, text: "no messages in this register yet (none measured, not zero)" }, gLab);
    }

    // y values: each line has its own scale, so every lane says where each scale starts and ends, in the
    // line's colour (top-right = the lane's top, bottom-right = its bottom). Single metric: a real axis instead.
    if (!Lo.single && active().length) {
      for (const L of Lo.lanes) {
        if (L.h < 34) continue;
        for (const [yy, idx] of [[L.y0 + 13, 1], [L.y1 - 5, 0]]) {
          let xr = M.l + pw - 4;
          for (const { m, k } of active().slice().reverse()) {
            const d = S.V.dom[m]; if (!d) continue;
            const t = mfmt(m, d[idx]);
            svgEl("text", { x: xr, y: yy, "text-anchor": "end", class: "co-marklabel", style: { fill: SLOTS[k], fontSize: "11px" }, text: t }, gLab);
            xr -= t.length * 6.4 + 9;
          }
        }
      }
    }

    // x axis: event #, and its time below (sequence, not time) — the same axis as Events (shared helper)
    axisEvents(svgEl("g", {}, svg), x, { y: Lo.plotBottom + 4, x0: M.l, x1: M.l + pw, from: Math.ceil(d0), to: Math.floor(d1),
      at: v => (S.E && S.E.byI.get(v)) || { i: v } });

    let st = `x = event #, in order (not time). Showing #${Math.max(0, Math.ceil(d0))}–#${Math.floor(d1)} · ${fmt(nVis)} messages in view, ${fmt(nVis - nVisValid)} of ${fmt(nVis)} too short`;
    if (!active().length) st += " · no metric chosen: pick one above";
    statusEl.textContent = st;
  }

  /* ---------- interaction ---------- */
  function laneAt(py) { return geo ? geo.Lo.lanes.find(L => py >= L.y0 && py <= L.y1) || null : null; }
  function nearest(L, px, maxPx = 14) {
    let best = null, bd = Infinity;
    for (const p of S.V.pts[L.reg]) {
      if (!p.valid && !S.showShort) continue;
      const d = Math.abs(geo.x(p.i) - px);
      if (d < bd) { bd = d; best = p; }
    }
    return bd <= maxPx ? best : null;
  }
  function svgPt(ev) {
    const r = chart.svg.getBoundingClientRect();
    return { px: ev.clientX - r.left, py: ev.clientY - r.top };
  }
  function onHover(ev) {
    if (!S.V || !geo || !chart || ev.pointerType === "touch") return;
    const { px, py } = svgPt(ev);
    const L = laneAt(py);
    if (!L) {
      if (py >= geo.Lo.otherY && py <= geo.Lo.otherY + geo.Lo.other) { tip.show(`<b>Other minds</b><div class="co-muted">${esc(S.V.otherMinds || "not shown (D-01: opt-in)")}</div>`, ev.clientX, ev.clientY); return; }
      tip.hide(); return;
    }
    const p = nearest(L, px);
    if (!p) { tip.hide(); return; }
    tip.show(tipHTML(p, L), ev.clientX, ev.clientY);
  }
  function tipHTML(p, L) {
    const rows = active().map(({ m, k }) => `<div class="num"><span class="vo-ln" style="border-top-color:${SLOTS[k]};border-top-style:${DASH_CSS[k]}"></span>${esc(METRICS[m].short)}: <b>${esc(mfmt(m, p[m]))}</b></div>`).join("");
    const voice = `<div class="num">${fmt(p.n_words)} words${p.valid ? "" : ` · <span class="co-warntext">under 100: too short to trust</span>`}</div>${rows}
      <div class="co-small co-muted">Click for the message and every metric</div>`;
    const e = S.E && S.E.byI.get(p.i);
    // the same event tooltip as Now and Events, with this tab's metric rows added
    if (e) return eventTipHTML(e, { ctx: false, extra: voice });
    return `<div style="display:flex;align-items:center;gap:4px">${swatchHTML(L.type, { hollow: !p.valid })}<b>${esc(VOICE_REGISTERS[L.reg])}</b></div>
      <div class="num">#${esc(p.i)} · ${esc(tUTC(p.ts, true))}</div>${voice}`;
  }
  function onClick(ev) {
    if (!S.V || !geo) return;
    const { px, py } = svgPt(ev);
    const L = laneAt(py); if (!L) return;
    const p = nearest(L, px, ev.pointerType === "touch" ? 22 : 14);
    if (p) openDetail(p);
  }
  function visibleOrder() { return S.V.all.filter(p => p.valid || S.showShort); }
  function onKey(ev) {
    if (!S.V || !geo) return;
    const list = visibleOrder(); if (!list.length) return;
    if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") {
      ev.preventDefault();
      let k = S.focus ? list.findIndex(p => p.i === S.focus.i && p.reg === S.focus.reg) : -1;
      if (k < 0) k = ev.key === "ArrowRight" ? list.findIndex(p => p.i >= S.xDom[0]) - 1 : list.length;
      k = Math.max(0, Math.min(list.length - 1, k + (ev.key === "ArrowRight" ? 1 : -1)));
      openDetail(list[k], false);
    } else if (ev.key === "Escape") closeDetail();
  }
  function ensureVisible(i) {
    const [a, b] = S.xDom;
    if (i < a || i > b) { const span = b - a; S.xDom = clampX([i - span / 2, i + span / 2]); S.range = null; paintRangesPressed(); }
  }

  /* ---------- the detail pane (the Events pattern: under the chart, pushes the page down) ---------- */
  function closeDetail() { S.focus = null; detailEl.innerHTML = ""; detailToken++; draw(); }
  async function openDetail(p, scroll = true) {
    S.focus = { i: p.i, reg: p.reg }; ensureVisible(p.i); draw();
    const tok = ++detailToken;
    const L = LANES.find(l => l.reg === p.reg);
    const e = S.E ? S.E.byI.get(p.i) : null;
    const priv = !!(e && e.private);
    const info = typeInfo(e ? e.type : L.type, { private: priv });
    // facts and size: the same rows as the Events pane (common.js), plus this tab's register and word counts
    const facts = e ? kvHTML([...eventFactRows(e), ["Register (never pooled)", esc(VOICE_REGISTERS[p.reg] || p.reg)]])
      : kvHTML([["Type", esc(info.label)], ["Register (never pooled)", esc(VOICE_REGISTERS[p.reg] || p.reg)], ["Start", esc(tUTC(p.ts, true))],
                ["Event # · transcript line", `#${esc(p.i)} · ${p.seq !== null && p.seq !== undefined ? "line " + esc(p.seq) : "—"}`]]);
    const size = e ? kvHTML([...eventSizeRows(e), ["Words counted (after dropping code, URLs, tags)", fmt(p.n_words)], ["Sentences", fmt(p.n_sentences)]])
      : `<p class="co-note">Event record not loaded${S.evErr ? " (" + esc(S.evErr.kind) + ")" : ""}: size unknown, not zero.</p>`;
    // all Tier A metrics, beside the median of this register's VALID points (a reference, not a noise floor)
    const valid = S.V.pts[p.reg].filter(q => q.valid);
    const rows = METRIC_ORDER.map(m => {
      const med = median(valid.map(q => num(q[m])).filter(v => v !== null));
      return `<tr><td>${esc(METRICS[m].long)}</td><td>${esc(mfmt(m, p[m]))}</td><td class="co-muted">${esc(mfmt(m, med))}</td></tr>`;
    }).join("");
    detailEl.innerHTML = `<section class="co-card co-detail" style="border-left-color:var(--fam-${L.group})" aria-live="polite">
      <div class="co-dh">
        <h3>${swatchHTML(priv ? { color: PRIVATE_COLOR } : L.type, { hollow: !p.valid })}${esc(info.label)} <span class="co-muted num" style="font-weight:400">#${esc(p.i)}</span></h3>
        <button type="button" data-dprev aria-label="Previous message in this register">‹</button>
        <button type="button" data-dnext aria-label="Next message in this register">›</button>
        <button type="button" data-dclose aria-label="Close details">✕</button>
      </div>
      <div class="co-cols"><div>${facts}</div><div>${size}</div></div>
      ${p.valid ? "" : `<p class="co-note co-warntext">${fmt(p.n_words)} words: under 100, too short to trust. Shown for completeness; it is never joined into a line.</p>`}
      <details class="co-twisty vo-tw" data-twisty="detail-metrics" open>
        <summary>Voice metrics (Tier A) <span class="co-tw-aside num">${fmt(METRIC_ORDER.length)} metrics</span></summary>
        <div class="co-twisty-body">
          <div class="vo-dhyp">${tagHyp()}</div>
          <div class="vo-tablewrap"><table style="${p.valid ? "" : "opacity:.7"}"><thead><tr><th>metric</th><th>this message</th><th title="median over this register's messages of 100+ words">median of ${fmt(valid.length)} long (of ${fmt(S.V.pts[p.reg].length)})</th></tr></thead><tbody>${rows}</tbody></table></div>
          <p class="co-note">The median is a reference, not a noise floor: nobody has measured how much these move on their own yet.</p>
        </div>
      </details>
      <details class="co-twisty vo-tw" data-twisty="detail-content" open>
        <summary>Content <span class="co-tw-aside num">${fmt(p.n_words)} words</span></summary>
        <div class="co-twisty-body" data-content></div>
      </details>
      <div class="co-row co-links"><button type="button" data-go="events">This event on Events →</button></div>
    </section>`;
    rememberTwisties(detailEl, id);      // apply the viewer's open/closed choice now, not one frame later
    const sib = S.V.pts[p.reg].filter(q => q.valid || S.showShort), k = sib.findIndex(q => q.i === p.i);
    detailEl.querySelector("[data-dclose]").onclick = closeDetail;
    detailEl.querySelector("[data-dprev]").onclick = () => k > 0 && openDetail(sib[k - 1], false);
    detailEl.querySelector("[data-dnext]").onclick = () => k >= 0 && k < sib.length - 1 && openDetail(sib[k + 1], false);
    detailEl.querySelector("[data-go]").onclick = () => api.navigate("events", { i: p.i });
    if (scroll) requestAnimationFrame(() => detailEl.firstElementChild && detailEl.firstElementChild.scrollIntoView({ block: "nearest", behavior: "smooth" }));
    // content: the shared loader (never for a private event)
    loadContent(detailEl.querySelector("[data-content]"), api, e || { seq: p.seq, private: priv }, () => tok === detailToken);
  }

  /* ---------- controls ---------- */
  el.addEventListener("click", (ev) => {
    const b = ev.target.closest("button"); if (!b || !el.contains(b)) return;
    tip && tip.hide();
    if (b.dataset.range) applyRange(b.dataset.range);
    else if (b.dataset.metric) {
      const m = b.dataset.metric, k = S.slots.indexOf(m);
      if (k >= 0) S.slots[k] = null;
      else {
        let free = S.slots.indexOf(null);
        if (free < 0) { statusEl.textContent = `At most ${MAX_METRICS} lines at once: turn one off first.`; return; }
        S.slots[free] = m;
      }
      paintMetrics(); paintLegend(); draw();
    } else if (b.dataset.zx && S.xDom && xz) {
      const [a, c] = S.xDom, f = S.focus ? Math.min(1, Math.max(0, (S.focus.i - a) / (c - a))) : 1;
      xz.zoom(b.dataset.zx === "in" ? 0.5 : 2, f);
    } else if (b.hasAttribute("data-short")) {
      S.showShort = !S.showShort; b.setAttribute("aria-pressed", String(S.showShort)); draw();
    }
  });

  const stopW = observeWidth(el, () => { if (S.V && api.isActive()) draw(); });
  // names are config: relabel the lanes, the head and the open detail's labels when they change
  // (setIdentity fires on every /meta read, so act only when a name really changed)
  const nkey = n => `${n.mindLabel}\u0000${n.human}`;
  let namesKey = nkey(names());
  const stopN = onNames(n => {
    const k = nkey(n); if (k === namesKey) return; namesKey = k;
    if (S.V) { paint(); if (S.focus && api.isActive()) reopenFocus(); }
  });
  load(true);

  function reopenFocus() {
    const p = S.V && S.focus && S.V.pts[S.focus.reg] && S.V.pts[S.focus.reg].find(q => q.i === S.focus.i);
    if (p) openDetail(p, false);
  }

  return {
    focus(params) { if (params && params.i !== undefined) focusI(+params.i); },
    refresh() { load(false); },
    // resize also follows a line-weight change (the shell calls it): paint() redraws the legend swatches too
    resize() { if (S.V) paint(); },
    shown() { if (S.V) paint(); },
    hidden() { tip && tip.hide(); },
    unmount() { stopW(); stopN(); xz && xz.destroy(); },
    // v0.4 breadcrumbs: "This event on Events →" and back returns to the same zoom, lines and open point
    snapshot() { return { xDom: S.xDom, range: S.range, slots: S.slots.slice(), showShort: S.showShort, focus: S.focus }; },
    restore(snap) {
      if (!snap) return;
      if (Array.isArray(snap.slots) && snap.slots.length === MAX_METRICS) S.slots = snap.slots.map(m => (m && METRICS[m] ? m : null));
      S.showShort = snap.showShort !== false;
      const sb = el.querySelector("[data-short]"); if (sb) sb.setAttribute("aria-pressed", String(S.showShort));
      S.range = snap.range || null;
      S.xDom = snap.xDom && !S.range ? clampX(snap.xDom) : null;
      if (S.range) applyRange(S.range, false);
      S.focus = snap.focus || null;
      if (!S.V) return;
      paint();
      if (S.focus) reopenFocus(); else { detailEl.innerHTML = ""; detailToken++; }
    },
    crumbLabel() { return S.focus ? `#${S.focus.i}` : null; },
  };
}
