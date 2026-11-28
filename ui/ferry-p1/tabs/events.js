// tabs/events.js — "What happened, one thing at a time?"
// Lupo's candle chart (L-04, L-06). The x-axis is EVENT SEQUENCE (`i` from /api/v1/events), not time.
// Each candle: bottom = context before the event, top = context after it.
//   hollow  = the event grew the context (outline in its type colour; hatched + dashed if estimated)
//   filled  = the context shrank (Ferry's colour; a shrink Ferry did not cause is filled in "other" grey
//             and says so: the data has one, and pretending it was Ferry would be a lie)
//   wick    = the max main-chain reading during the event, when one exceeds the candle (rare: readings
//             land at event starts, so most events have none)
//   tick    = an EXACT main-chain reading at the event's start (solid: a measurement)
//   doji    = a zero-token event (a flat dash)
// Gaps of more than 10 minutes between consecutive events become a dashed seam labelled with the gap.
// Model changes are seams too (D-07). Zoom x (wheel / pinch / buttons / range chips), pan x (drag),
// zoom y (wheel or drag on the y axis, or the y buttons; "Fit" and "0–window" reset it).
// Hover: tooltip. Click: a detail pane UNDER the chart (pushes the page down). Shift/Ctrl/Cmd-click or
// "Select" mode: multi-select, feeding the shared proposal composer (Propose yeet / yoink; D-03).
// Privacy (D-01): private events are size-only everywhere. Their content is never requested.
import {
  esc, fmt, fmtK, fmtPct, fmtDur, fmtSigned, tUTC, shortModel, tagReq, tagHyp,
  FAMILIES, FAMILY_ORDER, typeInfo, FERRY_COLOR, PRIVATE_COLOR, NOT_FERRY_DROP_COLOR, NOT_FERRY_DROP_LABEL, GAP_SEAM_S,
  svgEl, createSVG, scaleLinear, axisY, axisEvents, hLine, ensureHatch, createTooltip, zoomPan, createLabelPlacer,
  createSelection, mountProposal, chartHeight, observeWidth, swatchHTML, estimateSwatchHTML, pick, arr,
  isEstimate, eventShrinks, eventColor, eventLabel, eventSwatchHTML, eventTipHTML, kvHTML, eventFactRows, eventSizeRows,
  loadContent, failureHTML, VOICE_METRICS, VOICE_REGISTERS, voiceValue,
} from "../common.js";

export const id = "events";
export const label = "Events";
export const group = "CAPACITY";
export const question = "What happened, one thing at a time?";
export const explain = "Each box is one thing that happened, in order, and its height is how much it added to what she holds, or, filled in, how much Ferry cleared.";

const OVERVIEW_PX = 4;          // below this many px per event, draw per-pixel-column ranges, not candles
const M = { l: 52, r: 10, t: 22, b: 46 };   // plot margins (px)

const num = v => (v === null || v === undefined || v === "" || !isFinite(+v) ? null : +v);
const isEst = isEstimate;
const lo = e => Math.min(e.ctx_before, e.ctx_after);
const hi = e => Math.max(e.ctx_before, e.ctx_after);
const shrinks = eventShrinks;
// legend family of an event: a drop nobody curated is "other", whatever its record says
const famOf = e => (e.synthetic && e.type !== "ferry-index") ? "other" : typeInfo(e.type, { private: e.private }).family;

/* ------------------------------------------------------------------ data */

function prep(d, win) {
  const evs = arr(d.events).filter(e => isFinite(+e.i) && e.ctx_before !== null && e.ctx_after !== null)
    .map(e => ({ ...e, ctx_before: +e.ctx_before, ctx_after: +e.ctx_after }))
    .sort((a, b) => a.i - b.i);
  // The axis is the position in this array; `i` is shown, and they coincide when `i` is contiguous.
  const pos = new Map(evs.map((e, k) => [e.i, k]));
  // gaps: the server's gap_before_s (v0.3.1); recomputed from ts only for an older server
  const gaps = [];
  for (let k = 1; k < evs.length; k++) {
    const a = num(evs[k - 1].ts), b = num(evs[k].ts);
    const s = num(evs[k].gap_before_s) ?? (a !== null && b !== null ? b - a : null);
    if (s !== null && s > GAP_SEAM_S) gaps.push({ k, s, from: a, to: b });
  }
  const curByCycle = new Map(arr(d.curations).map(c => [c.cycle, c]));
  const modelSeams = arr(d.model_changes).map(mc => {
    const k = evs.findIndex(e => e.seq !== null && e.seq !== undefined && e.seq >= mc.seq);
    return k > 0 ? { k, ...mc } : null;
  }).filter(Boolean);
  // Wick: the max main-chain reading during the event, when it exceeds the candle.
  for (const e of evs) {
    let w = num(e.reading);
    if (e.synthetic && e.cycle !== null && curByCycle.has(e.cycle)) {
      const pk = num(pick(curByCycle.get(e.cycle), "peak_while_waiting.ctx", null));
      if (pk !== null) w = Math.max(w ?? -Infinity, pk);
    }
    e._wick = w !== null && w > hi(e) + 0.5 ? w : null;
  }
  const maxCtx = evs.reduce((m, e) => Math.max(m, hi(e), e._wick || 0), 0);
  return {
    evs, pos, gaps, modelSeams, curByCycle, maxCtx, win,
    boundary: d.boundary || null, latest: d.latest_reading || null, counts: d.counts || {},
    source: d.source || {}, curations: arr(d.curations), generated: num(d.generated_at),
  };
}

/* ------------------------------------------------------------------ mount */

export function mount(el, api) {
  el.innerHTML = `
    <div class="ev-head" data-head><span class="co-muted co-small">Loading events…</span></div>
    <div class="co-row ev-ctl co-scrollrow" data-ranges role="group" aria-label="Range"></div>
    <div class="ev-wrap" data-wrap>
      <div class="co-chart ev-chart" data-chart tabindex="0" aria-label="Event candles. Arrow keys move between events, Enter opens, Space selects."></div>
      <div class="ev-ygutter" data-ygutter title="Wheel or drag here to zoom the y axis"></div>
    </div>
    <div class="ev-status num" data-status></div>
    <div class="co-row ev-ctl" data-zoom>
      <span class="ev-grp"><span>x</span>
        <button type="button" class="ev-btn" data-zx="out" aria-label="Zoom out (fewer px per event)">−</button>
        <button type="button" class="ev-btn" data-zx="in" aria-label="Zoom in (more px per event)">+</button></span>
      <span class="ev-grp"><span>y</span>
        <button type="button" class="co-chip" data-ym="fit" aria-pressed="true" title="Fit the y axis to the visible candles">Fit</button>
        <button type="button" class="co-chip" data-ym="window" aria-pressed="false" title="0 to the declared window">0–window</button>
        <button type="button" class="ev-btn" data-zy="out" aria-label="Zoom y out">−</button>
        <button type="button" class="ev-btn" data-zy="in" aria-label="Zoom y in">+</button></span>
      <button type="button" class="co-chip" data-selmode aria-pressed="false" title="When on, a tap selects a candle instead of opening it">Select mode</button>
    </div>
    <div data-detail></div>
    <div class="ev-legend" data-legend></div>
    <div data-proposal></div>`;
  const $ = s => el.querySelector(s);
  const head = $("[data-head]"), ranges = $("[data-ranges]"), chartEl = $("[data-chart]"), gutter = $("[data-ygutter]");
  const statusEl = $("[data-status]"), detailEl = $("[data-detail]"), legendEl = $("[data-legend]");

  const S = {
    D: null, err: null, xDom: null, yMode: "fit", yDom: null, hlFam: null, focusK: null,
    selMode: false, range: null, voice: null, voiceErr: null, win: 1000000, setpoints: {}, pendingFocus: null,
  };
  const selection = createSelection();
  let chart = null, tip = null, xz = null, yz = null, geo = null, detailToken = 0;

  /* ---------- proposal ---------- */
  mountProposal($("[data-proposal]"), {
    selection, emptyText: "Select candles first (Shift-click, or turn on Select mode)",
    headroom: () => ({ context: num(pick(S.D, "latest.ctx", null)), window: S.win }),
  });
  selection.subscribe(() => { draw(); paintDetailSel(); });

  /* ---------- load ---------- */
  async function loadMeta() {
    const m = await api.meta();
    if (m && m.ok) {
      S.win = num(pick(m.data, "declared.window", null)) || S.win;
      S.setpoints = { trigger: num(pick(m.data, "setpoints.proxy_start.trigger", null)), target: num(pick(m.data, "setpoints.proxy_start.target", null)) };
    }
  }
  async function load(incremental = false) {
    let path = "api/v1/events", keepUpTo = null;
    if (incremental && S.D && S.D.evs.length) {
      // Events before the latest exact reading are settled; re-read from there (the tail is re-weighed).
      let k = S.D.evs.length - 1;
      while (k > 0 && S.D.evs[k].reading === undefined) k--;
      keepUpTo = S.D.evs[k].i;
      path += `?after_i=${keepUpTo - 1}`;
    }
    const r = await api.get(path);
    if (!r.ok) {
      if (!incremental || !S.D) { S.err = r; S.D = null; paint(); }
      return;
    }
    const d = r.data;
    if (d.source && d.source.state && d.source.state !== "ok") { S.err = { kind: "source", source: d.source }; S.D = null; paint(); return; }
    if (incremental && S.D) {
      const sameBoundary = pick(d, "boundary.seq", null) === pick(S.D, "boundary.seq", null);
      const first = arr(d.events)[0];
      if (!sameBoundary || !first || first.i !== keepUpTo) return load(false);   // something moved: full reload
      const wasAtEnd = S.xDom && S.xDom[1] >= S.D.evs.length - 1.5;
      const kept = S.D.evs.filter(e => e.i < keepUpTo);
      const merged = { ...d, events: kept.concat(arr(d.events)) };
      const oldN = S.D.evs.length;
      S.D = prep(merged, S.win);
      if (wasAtEnd && S.D.evs.length > oldN) { const add = S.D.evs.length - oldN; S.xDom = clampX([S.xDom[0] + add, S.xDom[1] + add]); }
    } else {
      S.D = prep(d, S.win);
      if (!S.xDom) applyRange(S.range || defaultRange(), false);
    }
    S.err = null;
    paint();
    if (S.pendingFocus !== null) { const i = S.pendingFocus; S.pendingFocus = null; focusI(i); }
  }
  // focus(i): open the event with that `i` (from another tab: #events?i=443)
  function focusI(i) {
    if (!S.D) { S.pendingFocus = i; return; }
    const k = S.D.pos.get(+i);
    if (k === undefined) { statusEl.textContent = `Event #${i} is not on the live chain since the last compaction.`; return; }
    const span = Math.min(120, S.D.evs.length);
    S.xDom = clampX([k - span / 2, k + span / 2]); S.range = null; paintRangesPressed();
    openDetail(k, true);
  }

  /* ---------- x domain ---------- */
  const xBounds = () => [-0.5, Math.max(0.5, (S.D ? S.D.evs.length : 1) - 0.5)];
  function clampX([a, b]) {
    const [l0, l1] = xBounds(), full = l1 - l0;
    let span = Math.min(full, Math.max(6, b - a));
    let c = (a + b) / 2; a = c - span / 2; b = c + span / 2;
    if (a < l0) { b += l0 - a; a = l0; }
    if (b > l1) { a -= b - l1; b = l1; }
    return [Math.max(l0, a), Math.min(l1, b)];
  }
  // open on candles, not a line: the largest "last N" that still gives each event >= 6 px at this width
  function defaultRange() {
    const n = S.D ? S.D.evs.length : 0, pw = Math.max(200, (chartEl.clientWidth || el.clientWidth || Math.min(1400, window.innerWidth - 32)) - M.l - M.r);
    const fit = [400, 120, 40].find(m => n > m * 1.5 && pw / m >= 6);
    return fit ? "last" + fit : "all";
  }
  function applyRange(key, redraw = true) {
    S.range = key;
    const n = S.D ? S.D.evs.length : 0;
    if (key === "all") S.xDom = xBounds();
    else if (key.startsWith("last")) { const m = +key.slice(4); S.xDom = clampX([n - 0.5 - m, n - 0.5]); }
    else if (key.startsWith("cur")) {
      const cyc = +key.slice(3), k = S.D.evs.findIndex(e => e.type === "ferry-index" && e.cycle === cyc);
      if (k >= 0) S.xDom = clampX([k - 40, k + 20]);
    }
    if (redraw) { paintRanges(); draw(); }
  }

  /* ---------- paint (everything but the chart) ---------- */
  function paint() {
    paintHead(); paintRanges(); paintLegend();
    if (!S.D) { renderError(); return; }
    draw();
  }
  function renderError() {
    if (chart) { chart.svg.remove(); chart = null; }
    const e = S.err || { kind: "loading" };
    chartEl.innerHTML = `<div class="co-err" style="min-height:${chartHeight()}px">${failureHTML(e.kind === "source" ? { kind: "source", state: e.source.state } : e, "/api/v1/events")}</div>`;
    gutter.style.display = "none";
    statusEl.textContent = "";
  }
  function paintHead() {
    const D = S.D;
    if (!D) { head.innerHTML = ""; return; }
    const lr = D.latest, n = D.evs.length;
    const est = D.evs.filter(isEst).length, priv = D.evs.filter(e => e.private).length;
    const fer = D.evs.filter(e => e.type === "ferry-index").length;
    const oth = D.evs.filter(e => shrinks(e) && e.type !== "ferry-index").length;
    head.innerHTML = `
      <div class="ev-now"><span class="co-big num">${fmt(n)}</span><span>events${lr ? ` · now <b class="num">${fmt(lr.ctx)}</b> <span class="num">(${fmtPct(lr.ctx / S.win)} of ${fmtK(S.win)})</span>` : " · no main-chain reading yet"}</span></div>
      <div class="ev-sub num">since the last compaction${D.boundary && D.boundary.ts ? ` (${esc(tUTC(D.boundary.ts, true))})` : ""}${lr ? ` · now = exact reading at ${esc(tUTC(lr.t))}` : ""}
        · ${fmt(fer)} Ferry ${fer === 1 ? "curation" : "curations"}${oth ? ` · ${fmt(oth)} ${oth === 1 ? "drop" : "drops"} not by Ferry (grey)` : ""}
        · ${fmt(D.gaps.length)} ${D.gaps.length === 1 ? "gap" : "gaps"} over 10 min · ${fmt(est)} of ${fmt(n)} sized by estimate · ${fmt(priv)} private</div>`;
  }
  function paintRanges() {
    if (!S.D) { ranges.innerHTML = ""; return; }
    const n = S.D.evs.length;
    const opts = [["all", `All ${fmt(n)}`]];
    for (const m of [400, 120, 40]) if (n > m * 1.5) opts.push(["last" + m, `Last ${m}`]);
    for (const e of S.D.evs) if (e.type === "ferry-index" && e.cycle !== null) opts.push(["cur" + e.cycle, `Ferry curation ${e.cycle}`]);
    ranges.innerHTML = opts.map(([k, t]) => `<button type="button" class="co-chip" data-range="${esc(k)}" aria-pressed="${S.range === k}">${esc(t)}</button>`).join("");
  }
  function paintLegend() {
    if (!S.D) { legendEl.innerHTML = ""; return; }
    const present = new Set(S.D.evs.map(famOf));
    const chips = FAMILY_ORDER.filter(f => present.has(f)).map(f => {
      const c = `var(--fam-${f})`;
      return `<button type="button" class="co-chip" data-fam="${f}" aria-pressed="${S.hlFam === null || S.hlFam === f}" title="Highlight ${esc(FAMILIES[f].label)}">${swatchHTML({ color: c, alpha: 1 }, { hollow: f !== "ferry" && f !== "other" })}${esc(FAMILIES[f].short)}</button>`;
    }).join("");
    const anyOther = S.D.evs.some(e => shrinks(e) && e.type !== "ferry-index");
    legendEl.innerHTML = `${chips}
      <div class="ev-enc">
        <span>${swatchHTML({ color: "var(--muted)" }, { hollow: true })}open box = grew the context</span>
        <span>${swatchHTML({ color: FERRY_COLOR })}filled pink = Ferry cleared room</span>
        ${anyOther ? `<span>${swatchHTML({ color: NOT_FERRY_DROP_COLOR })}filled grey = ${esc(NOT_FERRY_DROP_LABEL)}</span>` : ""}
        <span>${estimateSwatchHTML()}hatched, dashed = size is an estimate</span>
        <span><svg class="ev-mk" viewBox="0 0 12 12" aria-hidden="true"><line x1="0" x2="12" y1="6" y2="6" style="stroke:var(--ink);stroke-width:2"/></svg>tick = exact main-chain reading</span>
        <span><svg class="ev-mk" viewBox="0 0 12 12" aria-hidden="true"><line x1="6" x2="6" y1="0" y2="12" stroke-dasharray="3 2" style="stroke:var(--faint);stroke-width:1.5"/></svg>dashed seam = more than 10 min passed</span>
        <span>${swatchHTML({ color: PRIVATE_COLOR }, { hollow: true })}grey = private (D-01): size only</span>
      </div>`;
  }

  /* ---------- the chart ---------- */
  function ensureChart() {
    if (chart) return;
    chartEl.innerHTML = "";
    chart = createSVG(chartEl, { height: chartHeight(), label: "Candle chart of context per event" });
    tip = createTooltip(chartEl);
    gutter.style.display = "";
    xz = zoomPan(chartEl, {
      get: () => S.xDom, set: d => { S.xDom = d; S.range = null; paintRangesPressed(); draw(); },
      plot: () => ({ left: M.l, width: chart.width - M.l - M.r }), bounds: xBounds, minSpan: 6,
    });
    yz = zoomPan(gutter, {
      axis: "y", get: () => S.yDom || [0, S.win],
      set: d => { S.yDom = d; S.yMode = "manual"; paintYPressed(); draw(); },
      plot: () => ({ top: 0, height: gutter.clientHeight }),
      bounds: () => [0, Math.max(S.win, S.D ? S.D.maxCtx : 0) * 1.05], minSpan: 200,
    });
    chartEl.addEventListener("pointermove", onHover);
    chartEl.addEventListener("pointerleave", () => tip && tip.hide());
    chartEl.addEventListener("click", onClick);
    chartEl.addEventListener("keydown", onKey);
  }
  function paintRangesPressed() { ranges.querySelectorAll("[data-range]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.range === S.range))); }
  function paintYPressed() { el.querySelectorAll("[data-ym]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.ym === S.yMode))); }

  function yDomain(vis) {
    if (S.yMode === "window") return [0, Math.max(S.win, S.D.maxCtx) * 1.02];
    if (S.yMode === "manual" && S.yDom) return S.yDom;
    let a = Infinity, b = -Infinity;
    for (const e of vis) { a = Math.min(a, lo(e)); b = Math.max(b, hi(e), e._wick || -Infinity); }
    if (!isFinite(a)) return [0, S.win];
    const span = Math.max(b - a, 1500), pad = span * 0.08;
    return [Math.max(0, a - pad), b + pad];
  }

  function draw() {
    if (!S.D || !S.D.evs.length) { if (S.D) { renderEmpty(); } return; }
    ensureChart();
    const D = S.D, evs = D.evs;
    if (!S.xDom) S.xDom = xBounds();
    chart.resize(chartHeight());
    chart.clear();
    const W = chart.width, H = chart.height, pw = W - M.l - M.r, ph = H - M.t - M.b;
    gutter.style.width = M.l + "px"; gutter.style.top = M.t + "px"; gutter.style.height = ph + "px";
    const [d0, d1] = S.xDom;
    const x = scaleLinear([d0, d1], [M.l, M.l + pw]);
    const k0 = Math.max(0, Math.ceil(d0 - 0.5)), k1 = Math.min(evs.length - 1, Math.floor(d1 + 0.5));
    const vis = evs.slice(k0, k1 + 1);
    const yd = yDomain(vis);
    if (S.yMode !== "manual") S.yDom = yd;
    const y = scaleLinear(yd, [M.t + ph, M.t]);
    const step = pw / (d1 - d0);
    geo = { x, y, step, k0, k1, pw, ph, W, H };
    const svg = chart.svg;
    const hatch = ensureHatch(svg);
    const clipId = "ev-clip";
    const defs = svg.querySelector("defs") || svgEl("defs", {}, svg);
    const cp = svgEl("clipPath", { id: clipId }, defs);
    svgEl("rect", { x: M.l, y: M.t - 1, width: pw, height: ph + 2 }, cp);

    const gAxis = svgEl("g", {}, svg);
    axisY(gAxis, y, { x: M.l, x2: M.l + pw, n: Math.max(3, Math.round(ph / 70)), format: fmtK, label: "context (tokens)" });
    const gMarks = svgEl("g", { "clip-path": `url(#${clipId})` }, svg);
    const gSeams = svgEl("g", {}, svg);
    const gC = svgEl("g", { "clip-path": `url(#${clipId})` }, svg);

    // set-points and the declared window (labels on the right, so they do not hit the y labels)
    const trig = S.setpoints.trigger ?? num(pick(D.curations, "0.trigger", null));
    const targ = S.setpoints.target ?? num(pick(D.curations, "0.target", null));
    hLine(gMarks, y, trig, { x1: M.l, x2: M.l + pw, color: "var(--trigger)", label: `high water ${fmtK(trig)}`, labelSide: "right" });
    hLine(gMarks, y, targ, { x1: M.l, x2: M.l + pw, color: "var(--target)", label: `low water ${fmtK(targ)}`, labelSide: "right", below: true });
    hLine(gMarks, y, S.win, { x1: M.l, x2: M.l + pw, color: "var(--window)", dash: "2 3", label: `window ${fmtK(S.win)} (declared)`, labelSide: "right" });

    // seams: time gaps (> 10 min) and model changes, labelled greedily by size so labels never collide
    const seamY1 = M.t, seamY2 = M.t + ph;
    const visGaps = D.gaps.filter(g => g.k - 0.5 >= d0 && g.k - 0.5 <= d1);
    const place = createLabelPlacer({ x0: M.l, x1: M.l + pw, rows: 2, gap: W < 600 ? 14 : 8 });   // shared with Tide and Voice
    const seamText = (pos, t, color) => pos && svgEl("text", { x: pos.x, y: seamY1 + 12 + pos.row * 15, "text-anchor": pos.anchor, class: "co-marklabel", style: { fill: color }, text: t }, gSeams);
    for (const ms of D.modelSeams) {
      const px = x(ms.k - 0.5); if (px < M.l || px > M.l + pw) continue;
      svgEl("line", { x1: px, x2: px, y1: seamY1, y2: seamY2, "stroke-width": 1.5, style: { stroke: "var(--model)" } }, gSeams);
      const t = W < 600 ? `→ ${shortModel(ms.to)}` : `model → ${shortModel(ms.to)}`;
      seamText(place(px, t), t, "var(--model)");
    }
    for (const g of visGaps) svgEl("line", { x1: x(g.k - 0.5), x2: x(g.k - 0.5), y1: seamY1, y2: seamY2, "stroke-dasharray": "3 3", "stroke-width": 1, style: { stroke: "var(--faint)" } }, gSeams);
    for (const g of visGaps.slice().sort((a, b) => b.s - a.s)) {      // biggest gap labelled first
      const t = fmtDur(g.s);
      seamText(place(x(g.k - 0.5), t), t, "var(--muted)");
    }

    // candles, or per-column ranges when there is less than OVERVIEW_PX per event
    const dim = e => S.hlFam !== null && famOf(e) !== S.hlFam;
    if (step < OVERVIEW_PX) drawOverview(gC, vis, k0, x, y, step);
    else {
      const bw = Math.max(1.5, Math.min(step * 0.72, 40));
      for (let k = k0; k <= k1; k++) drawCandle(gC, evs[k], k, x(k), bw, y, hatch, dim(evs[k]), step);
    }
    // shrinks are always drawn as candles (they are the story), even in overview
    if (step < OVERVIEW_PX) {
      const bw = Math.max(3, Math.min(step * 0.72, 40));
      for (let k = k0; k <= k1; k++) if (shrinks(evs[k])) drawCandle(gC, evs[k], k, x(k), bw, y, hatch, dim(evs[k]), step);
    }
    // focus band + selection markers (under the axis)
    if (S.focusK !== null && S.focusK >= k0 && S.focusK <= k1) {
      const px = x(S.focusK), w = Math.max(step, 6);
      svgEl("rect", { x: px - w / 2 - 1, y: M.t, width: w + 2, height: ph, style: { fill: "var(--accent)", opacity: 0.12 }, "pointer-events": "none" }, gMarks);
    }
    for (const s of selection.items()) {
      const k = D.pos.get(s.i); if (k === undefined || k < k0 || k > k1) continue;
      const px = x(k);
      svgEl("path", { d: `M${px - 5},${M.t + ph + 9} L${px + 5},${M.t + ph + 9} L${px},${M.t + ph + 2} Z`, style: { fill: "var(--accent)" } }, svg);
    }

    // x axis: event number on top row, the event's UTC time below (sequence, not time); shared with Voice
    axisEvents(svgEl("g", {}, svg), x, { y: M.t + ph, x0: M.l, x1: M.l + pw, from: k0, to: k1, at: k => evs[k] || null });

    // status line
    const nVis = k1 - k0 + 1;
    let st = `x = event #, in order (not time). Showing #${evs[k0].i}–#${evs[k1].i}: ${fmt(nVis)} of ${fmt(evs.length)}`;
    if (step < OVERVIEW_PX) st += ` · ${(1 / step).toFixed(1)} events per pixel, drawn as ranges: ${matchMedia("(pointer:coarse)").matches ? "pinch or tap" : "scroll or click"} to zoom in to candles`;
    if (S.hlFam) {
      const hv = vis.filter(e => famOf(e) === S.hlFam), tok = hv.reduce((s, e) => s + (e.tokens || 0), 0);
      st += ` · highlighted ${FAMILIES[S.hlFam].short}: ${fmt(hv.length)} events, ${fmt(Math.round(tok))} tokens in view`;
    }
    if (S.yMode === "manual") st += " · y zoomed (tap Fit to reset)";
    statusEl.textContent = st;
  }

  function drawCandle(g, e, k, px, bw, y, hatch, dimmed, step) {
    const info = typeInfo(e.type, { private: e.private });
    const shrink = shrinks(e), est = isEst(e);
    const yTop = y(hi(e)), yBot = y(lo(e)), h = yBot - yTop;
    const color = shrink ? eventColor(e) : (e.private ? PRIVATE_COLOR : info.color);
    const op = dimmed ? 0.14 : shrink ? 0.9 : Math.max(0.55, info.alpha);
    const sel = e.seq !== null && e.seq !== undefined && selection.has(e.seq);
    if (e._wick !== null) {
      svgEl("line", { x1: px, x2: px, y1: y(e._wick), y2: yTop, "stroke-width": 1.25, style: { stroke: color, opacity: op } }, g);
    }
    if (h < 1.2) {
      // doji: a zero (or sub-pixel) change
      svgEl("line", { x1: px - bw / 2, x2: px + bw / 2, y1: yTop, y2: yTop, "stroke-width": e.tokens === 0 ? 1 : 1.5,
        "stroke-dasharray": est ? "2 1.5" : null, style: { stroke: color, opacity: e.wire === false ? op * 0.5 : op } }, g);
    } else {
      const fill = shrink ? color : est ? hatch : "none";
      svgEl("rect", { x: px - bw / 2, y: yTop, width: bw, height: h, "stroke-width": bw < 3 ? 1 : 1.4,
        "stroke-dasharray": est && !shrink && bw >= 3 ? "3 2" : null,
        style: { stroke: color, fill, opacity: op, fillOpacity: shrink ? 0.85 : 1 } }, g);
    }
    if (e.reading !== undefined && e.reading !== null && step >= 8) {
      const ry = y(+e.reading);
      svgEl("line", { x1: px - bw / 2 - 3, x2: px + bw / 2 + 3, y1: ry, y2: ry, "stroke-width": 2, style: { stroke: "var(--ink)", opacity: dimmed ? 0.2 : 0.85 } }, g);
    }
    if (sel) svgEl("rect", { x: px - bw / 2 - 3, y: yTop - 3, width: bw + 6, height: Math.max(h, 1) + 6, rx: 2, "stroke-width": 2, style: { stroke: "var(--accent)", fill: "none" } }, g);
  }

  function drawOverview(g, vis, k0, x, y, step) {
    // one vertical range per 2-px column: min to max context of its events, coloured by the family
    // with the most tokens in the column. Shrinks are drawn on top as candles.
    const colPx = 2, perCol = Math.max(1, Math.round(colPx / step));
    for (let s = 0; s < vis.length; s += perCol) {
      const chunk = vis.slice(s, s + perCol).filter(e => !shrinks(e));
      if (!chunk.length) continue;
      let a = Infinity, b = -Infinity; const tok = {};
      let estAll = true;
      for (const e of chunk) {
        a = Math.min(a, lo(e)); b = Math.max(b, hi(e));
        const f = famOf(e); tok[f] = (tok[f] || 0) + (e.tokens || 0);
        if (!isEst(e)) estAll = false;
      }
      const fam = Object.entries(tok).sort((p, q) => q[1] - p[1])[0][0];
      const dimmed = S.hlFam !== null && !chunk.some(e => famOf(e) === S.hlFam);
      const kMid = k0 + s + (chunk.length - 1) / 2;
      const px = x(kMid), y0 = y(b), y1 = y(a);
      svgEl("rect", { x: px - colPx / 2, y: y0, width: colPx, height: Math.max(1, y1 - y0),
        style: { fill: estAll ? "var(--muted)" : `var(--fam-${fam})`, opacity: dimmed ? 0.12 : estAll ? 0.45 : 0.85 } }, g);
      if (estAll && !dimmed) svgEl("rect", { x: px - colPx / 2, y: y0, width: colPx, height: Math.max(1, y1 - y0), fill: ensureHatch(g.ownerSVGElement) }, g);
    }
  }

  function renderEmpty() {
    if (chart) { chart.svg.remove(); chart = null; }
    chartEl.innerHTML = `<div class="co-err" style="min-height:${chartHeight()}px">No events on the live chain since the last compaction yet. (Zero events, not a failure.)</div>`;
  }

  /* ---------- interaction ---------- */
  function kAt(clientX) {
    if (!geo) return null;
    const r = chartEl.getBoundingClientRect();
    const k = Math.round(geo.x.invert(clientX - r.left));
    return k >= geo.k0 && k <= geo.k1 ? k : null;
  }
  function onHover(ev) {
    if (!S.D || !geo || ev.pointerType === "touch") return;
    const r = chartEl.getBoundingClientRect(), py = ev.clientY - r.top;
    if (py < M.t || py > M.t + geo.ph) { tip.hide(); return; }
    const k = kAt(ev.clientX);
    if (k === null) { tip.hide(); return; }
    const e = S.D.evs[k];
    const more = geo.step < OVERVIEW_PX ? `<div class="co-small co-muted">${(1 / geo.step).toFixed(1)} events per pixel: click to zoom in</div>`
      : `<div class="co-small co-muted">Click for details${e.seq !== null && e.seq !== undefined ? " · Shift-click to select" : ""}</div>`;
    tip.show(eventTipHTML(e, { extra: more }), ev.clientX, ev.clientY);
  }
  function onClick(ev) {
    if (!S.D || !geo) return;
    const r = chartEl.getBoundingClientRect(), py = ev.clientY - r.top;
    if (py < M.t - 4 || py > M.t + geo.ph + 12) return;
    const k = kAt(ev.clientX);
    if (k === null) return;
    if (geo.step < OVERVIEW_PX) {     // too dense to pick one: zoom in around it
      const span = Math.min(120, Math.max(30, Math.round(geo.pw / 10)));
      S.xDom = clampX([k - span / 2, k + span / 2]); S.range = null; paintRangesPressed(); draw();
      return;
    }
    if (S.selMode || ev.shiftKey || ev.metaKey || ev.ctrlKey) toggleSel(S.D.evs[k]);
    else openDetail(k);
  }
  function selItem(e) { return { seq: e.seq, i: e.i, type: e.type, tokens: e.tokens, provenance: e.provenance, ts: e.ts, private: !!e.private }; }
  function toggleSel(e) {
    if (e.seq === null || e.seq === undefined) { statusEl.textContent = "A synthetic event (a drop seen between two readings) is not a transcript record: it cannot be yeeted or yoinked."; return; }
    selection.toggle(e.seq, selItem(e));
  }
  function onKey(ev) {
    if (!S.D || !geo) return;
    const n = S.D.evs.length;
    if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") {
      ev.preventDefault();
      const k = Math.max(0, Math.min(n - 1, (S.focusK ?? (ev.key === "ArrowRight" ? geo.k0 - 1 : geo.k1 + 1)) + (ev.key === "ArrowRight" ? 1 : -1)));
      openDetail(k, false);
    } else if (ev.key === "Enter" && S.focusK !== null) { ev.preventDefault(); openDetail(S.focusK, true); }
    else if (ev.key === " " && S.focusK !== null) { ev.preventDefault(); toggleSel(S.D.evs[S.focusK]); }
    else if (ev.key === "Escape") closeDetail();
  }
  function ensureVisible(k) {
    const [a, b] = S.xDom;
    if (k - 0.5 < a || k + 0.5 > b) { const span = b - a; S.xDom = clampX([k - span / 2, k + span / 2]); S.range = null; paintRangesPressed(); }
  }

  /* ---------- the detail pane (under the chart; pushes the page down) ---------- */
  function closeDetail() { S.focusK = null; detailEl.innerHTML = ""; detailToken++; draw(); }
  function paintDetailSel() {
    const b = detailEl.querySelector("[data-dsel]"); if (!b || S.focusK === null || !S.D) return;
    const e = S.D.evs[S.focusK]; if (!e) return;
    const on = e.seq !== null && e.seq !== undefined && selection.has(e.seq);
    b.textContent = on ? "Selected ✓" : "Select"; b.setAttribute("aria-pressed", String(on));
  }
  async function openDetail(k, scroll = true) {
    const e = S.D.evs[k]; if (!e) return;
    S.focusK = k; ensureVisible(k); draw();
    const tok = ++detailToken;
    const cur = e.type === "ferry-index" && e.cycle !== null ? S.D.curByCycle.get(e.cycle) : null;
    const synthetic = e.seq === null || e.seq === undefined;
    const facts = kvHTML(eventFactRows(e));
    const size = kvHTML([...eventSizeRows(e), e._wick !== null ? ["Max reading during it (wick)", fmt(e._wick)] : null]);
    let curHTML = "";
    if (cur) {
      curHTML = `<h4>Ferry curation ${esc(cur.cycle)}</h4>` + kvHTML([
        ["Curated at", esc(tUTC(cur.t, true))],
        ["Context at the trigger", fmt(cur.trigger_ctx)],
        ["High / low water", `${fmt(cur.trigger)} / ${fmt(cur.target)}`],
        ["Evicted (Ferry's estimate)", fmt(cur.evicted_estimate)],
        ["Time to relief (main chain)", cur.time_to_relief_s !== null && cur.time_to_relief_s !== undefined ? esc(fmtDur(cur.time_to_relief_s)) : esc(cur.relief_state || "pending")],
        ["Growth while waiting", fmtSigned(cur.growth_while_waiting)],
        ["Landed at", fmt(pick(cur, "relief.ctx", null))],
        ["Undershoot below low water", `<span class="co-warntext">${fmt(cur.undershoot)}</span>`],
        ["Planned landing", cur.planned_landing !== null && cur.planned_landing !== undefined ? fmt(cur.planned_landing) : tagReq("F2 CSV column")],
      ]) + `<p class="co-note">The index Ferry injected is not shown here: it carries one-line notes for private lines too. The Yeeted tab shows the notes, with private ones withheld.</p>`;
    } else if (synthetic && e.note) {
      curHTML = `<p class="co-note">${esc(e.note)}. Seen between two exact main-chain readings; there is no transcript record to open.</p>`;
    }
    const links = [
      cur ? `<button type="button" data-go="yeeted">What was yeeted →</button>` : "",
      cur ? `<button type="button" data-go="tide" data-gc="${esc(cur.cycle)}">Time to relief on Tide →</button>` : "",
      !e.private && !synthetic ? `<button type="button" data-go="voice" data-gi="${esc(e.i)}" hidden>This message on Voice →</button>` : "",
    ].join("");
    detailEl.innerHTML = `<section class="co-card co-detail" style="border-left-color:${eventColor(e)}" aria-live="polite">
      <div class="co-dh">
        <h3>${eventSwatchHTML(e, { hollow: !shrinks(e) && !e.private })}${esc(eventLabel(e))} <span class="co-muted num" style="font-weight:400">#${esc(e.i)}</span></h3>
        <button type="button" data-dprev aria-label="Previous event">‹</button>
        <button type="button" data-dnext aria-label="Next event">›</button>
        ${synthetic ? "" : `<button type="button" data-dsel aria-pressed="false">Select</button>`}
        <button type="button" data-dclose aria-label="Close details">✕</button>
      </div>
      <div class="co-cols"><div>${facts}</div><div>${size}</div></div>
      ${curHTML}
      <h4>Content</h4><div data-content></div>
      <h4>Voice metrics (Tier A)</h4><div data-voice>${e.private ? `<p class="co-note">Never computed for private events (D-01).</p>` : `<p class="co-note">Loading…</p>`}</div>
      ${links ? `<div class="co-row co-links">${links}</div>` : ""}
    </section>`;
    paintDetailSel();
    detailEl.querySelector("[data-dclose]").onclick = closeDetail;
    detailEl.querySelector("[data-dprev]").onclick = () => k > 0 && openDetail(k - 1, false);
    detailEl.querySelector("[data-dnext]").onclick = () => k < S.D.evs.length - 1 && openDetail(k + 1, false);
    const sb = detailEl.querySelector("[data-dsel]"); if (sb) sb.onclick = () => toggleSel(e);
    detailEl.querySelectorAll("[data-go]").forEach(b => { b.onclick = () => api.navigate(b.dataset.go, b.dataset.gi !== undefined ? { i: b.dataset.gi } : b.dataset.gc !== undefined ? { cycle: b.dataset.gc } : null); });
    if (scroll) requestAnimationFrame(() => detailEl.firstElementChild && detailEl.firstElementChild.scrollIntoView({ block: "nearest", behavior: "smooth" }));
    // content: the shared loader never requests a private event's content
    loadContent(detailEl.querySelector("[data-content]"), api, e, () => tok === detailToken);
    if (e.private) return;
    await renderVoice(e, tok);
  }
  async function renderVoice(e, tok) {
    const box = () => detailEl.querySelector("[data-voice]");
    if (!S.voice && !S.voiceErr) {
      const r = await api.get("api/v1/voice");
      if (r.ok) {
        S.voice = new Map();
        for (const [reg, pts] of Object.entries(r.data.points || {})) for (const p of arr(pts)) S.voice.set(p.i, { reg, ...p });
      } else S.voiceErr = r;
    }
    if (tok !== detailToken || !box()) return;
    if (S.voiceErr) { box().innerHTML = `<p class="co-note">${S.voiceErr.kind === "not-found" ? "Not served yet (/api/v1/voice)." : "Could not load: " + esc(S.voiceErr.message)}</p>`; return; }
    const p = S.voice.get(e.i);
    if (!p) { box().innerHTML = `<p class="co-note">None for this event: only Zara's text (final and narration, kept apart) and Lupo's messages are measured.</p>`; return; }
    const vb = detailEl.querySelector('[data-go="voice"]'); if (vb) vb.hidden = false;
    box().innerHTML = `<p class="co-note">${tagHyp()} Register: <b>${esc(VOICE_REGISTERS[p.reg] || p.reg)}</b> · ${fmt(p.n_words)} words${p.valid ? "" : ` · <span class="co-warntext">under 100 words: too short to trust</span>`}</p>
      ${kvHTML(Object.keys(VOICE_METRICS).map(m => [esc(VOICE_METRICS[m].long), esc(voiceValue(m, p[m]))])).replace('<dl class="co-kv">', `<dl class="co-kv" style="${p.valid ? "" : "opacity:.6"}">`)}`;
  }

  /* ---------- controls ---------- */
  el.addEventListener("click", (ev) => {
    const b = ev.target.closest("button"); if (!b || !el.contains(b)) return;
    if (b.dataset.range) { applyRange(b.dataset.range); }
    else if (b.dataset.zx && S.xDom) {
      const k = b.dataset.zx === "in" ? 0.5 : 2, [a, c] = S.xDom, f = S.focusK !== null ? Math.min(1, Math.max(0, (S.focusK - a) / (c - a))) : 1;
      xz && xz.zoom(k, f);
    } else if (b.dataset.zy && S.D) {
      const [a, c] = S.yDom || [0, S.win], mid = (a + c) / 2, half = (c - a) / 2 * (b.dataset.zy === "in" ? 0.5 : 2);
      const top = Math.max(S.win, S.D.maxCtx) * 1.05;
      let lo0 = Math.max(0, mid - half), hi0 = Math.min(top, mid + half);
      if (hi0 - lo0 < 200) hi0 = lo0 + 200;
      S.yDom = [lo0, hi0]; S.yMode = "manual"; paintYPressed(); draw();
    } else if (b.dataset.ym) { S.yMode = b.dataset.ym; S.yDom = null; paintYPressed(); draw(); }
    else if (b.hasAttribute("data-selmode")) { S.selMode = !S.selMode; b.setAttribute("aria-pressed", String(S.selMode)); b.textContent = S.selMode ? "Select mode: on" : "Select mode"; }
    else if (b.dataset.fam) { S.hlFam = S.hlFam === b.dataset.fam ? null : b.dataset.fam; paintLegend(); draw(); }
  });

  const stopW = observeWidth(el, () => { if (S.D && api.isActive()) draw(); });
  loadMeta().then(() => load(false));

  return {
    focus(params) { if (params && params.i !== undefined) focusI(+params.i); },
    refresh() { load(true); },
    resize() { if (S.D) draw(); },
    shown() { if (S.D) draw(); },
    hidden() { tip && tip.hide(); },
    unmount() { stopW(); xz && xz.destroy(); yz && yz.destroy(); },
  };
}
