// tabs/events.js — "What happened, one thing at a time?"
// Lupo's candle chart (L-04, L-06). The x-axis is EVENT SEQUENCE (`i` from /api/v1/events), not time.
// Each candle: bottom = context before the event, top = context after it.
//   light   = the event grew the context (thick outline in its type colour, a light tint of it inside;
//             hatched + dashed if estimated). v0.4: was hollow; L-07 "human eyes like the info bigger".
//   solid   = the context shrank (Ferry's colour; a shrink no curation explains is filled in "other" grey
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
//
// v0.4 (spec 42 "Events"): ONE width rule for every mark that stands for an event (candles, Ferry and drop
// bars, overview shrink bars, wicks, the selection ring), read from the chunky tokens at draw time, so a zoom
// widens all of them together. Gap seams are a band in the gutter between two candles, so they scale too.
// Opens on the last 30 events (desktop) / last 12 (phone). A selection chip says what is selected and why.
import { say, sayHTML, sayEl,
  esc, fmt, fmtK, fmtPct, fmtDur, fmtSigned, tUTC, shortModel, tagReq, tagHyp,
  FAMILIES, FAMILY_ORDER, typeInfo, FERRY_COLOR, PRIVATE_COLOR, NOT_FERRY_DROP_COLOR, NOT_FERRY_DROP_LABEL, GAP_SEAM_S,
  svgEl, createSVG, scaleLinear, axisY, axisEvents, hLine, ensureHatch, createTooltip, zoomPan, createLabelPlacer,
  createSelection, mountProposal, chartHeight, observeWidth, swatchHTML, estimateSwatchHTML, pick, arr,
  isEstimate, eventShrinks, eventColor, eventLabel, eventSwatchHTML, eventTipHTML, kvHTML, eventFactRows, eventSizeRows,
  loadContent, failureHTML, VOICE_METRICS, VOICE_REGISTERS, voiceValue,
  names, weights, privDefHTML, privCountHTML, curationSplitHTML, curationNo,
} from "../common.js";

export const id = "events";
export const label = "Events";
export const group = "CAPACITY";
export const question = "What happened, one thing at a time?";
export const explain = "Each box is one thing that happened, in order, and its height is how much it added to what {sub} {holds|hold}, or, solid, how much Ferry cleared.";

// Below this many px per event, draw per-pixel-column ranges, not candles. It follows the line weight: candle
// mode starts where a candle can be candleMin wide with a 1-px gap, so the width never jumps at the switch.
const overviewPx = () => Math.max(4, weights().candleMin + 1);
// THE width rule (v0.4 fix for L-07 "zoom widens every event EXCEPT FERRY"): every event mark, whatever its
// kind, is barW(step) wide. 72% of the slot, never under candleMin while the slot allows, capped so a deep
// zoom still reads as candles. Overview shrink bars use barW(overviewPx()) = candleMin: continuous at the switch.
function barW(step) {
  const w = weights();
  // fix round (goldfish #4): chunky fills 84% of the slot (normal keeps v0.3's 72%): less black between candles
  return Math.min(Math.max(40, w.candleMin * 8), Math.max(step * (w.name === "chunky" ? 0.84 : 0.72), Math.min(w.candleMin, step - 1)));
}
const defaultN = pw => (pw < 600 ? 12 : 30);   // L-07/L-08: "start at last 12 or 30 events"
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
    curationCounts: d.curation_counts || null,
    metricsState: d.metrics_state ?? "ok",   // O9: an older server has no field; then curations were read
  };
}

// a legend swatch for a growth candle: thick outline, light tint (local: swatchHTML has only hollow/solid)
// the tint inside a growth candle: "a visible fill" (spec 42), still well below a shrink's solid 0.85.
// Fix round (goldfish #4): 0.26 was "barely visible" on black; chunky is 0.55, normal keeps 0.26.
const growFill = () => (weights().name === "chunky" ? 0.55 : 0.26);
const growSw = c => `<span class="co-sw ev-sw-grow" style="border-color:${c};background:color-mix(in srgb, ${c} ${Math.round(growFill() * 100)}%, transparent)"></span>`;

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
    <div class="ev-sel" data-selchip hidden aria-live="polite"></div>
    <div class="co-row ev-ctl" data-zoom>
      <span class="ev-grp"><span>x</span>
        <button type="button" class="ev-btn" data-zx="out" aria-label="Zoom out (fewer px per event)">−</button>
        <button type="button" class="ev-btn" data-zx="in" aria-label="Zoom in (more px per event)">+</button></span>
      <span class="ev-grp"><span>y</span>
        <button type="button" class="co-chip" data-ym="fit" aria-pressed="true" title="Fit the y axis to the visible candles">Fit</button>
        <button type="button" class="co-chip" data-ym="window" aria-pressed="false" title="0 to the declared window">0–window</button>
        <button type="button" class="ev-btn" data-zy="out" aria-label="Zoom y out">−</button>
        <button type="button" class="ev-btn" data-zy="in" aria-label="Zoom y in">+</button></span>
      <button type="button" class="co-chip" data-selmode aria-pressed="false" title="When on, a tap adds a candle to a yeet/yoink proposal instead of opening it">Select mode</button>
    </div>
    <div data-detail></div>
    <div data-sections></div>`;
  const $ = s => el.querySelector(s);
  // v0.4 integration: the secondary sections are twisties, as on Now (SHELL §9.4): the legend (closed on a
  // phone at first) and "Act on a selection" (closed; the selection chip's "Propose" opens it).
  const legTw = api.twisty({ id: "legend", title: "How to read the candles", open: true, openPhone: false, cls: "ev-sec" });
  const actTw = api.twisty({ id: "act", title: "Act on a selection", open: false, openPhone: false, cls: "ev-sec" });
  legTw.body.classList.add("ev-legend"); legTw.body.dataset.legend = "";
  actTw.body.dataset.proposal = "";
  $("[data-sections]").append(legTw.el, actTw.el);
  const head = $("[data-head]"), ranges = $("[data-ranges]"), chartEl = $("[data-chart]"), gutter = $("[data-ygutter]");
  const statusEl = $("[data-status]"), detailEl = $("[data-detail]"), legendEl = legTw.body, selChip = $("[data-selchip]");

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
  selection.subscribe(() => { draw(); paintDetailSel(); paintSelChip(); });

  /* ---------- the selection chip (L-08: "I hit select… not sure what I selected? Or what that lets me do?") ---------- */
  function paintSelChip() {
    const n = selection.size;
    if (!n && !S.selMode) { selChip.hidden = true; selChip.innerHTML = ""; return; }
    selChip.hidden = false;
    if (!n) {
      selChip.innerHTML = `<span class="ev-sel-what">Select mode is on: tap candles to add them to a proposal.</span>`;
      return;
    }
    const items = selection.items(), tok = items.reduce((t, e) => t + (+e.tokens || 0), 0);
    const nums = items.map(e => "#" + e.i).slice(0, 4).join(" ") + (n > 4 ? " …" : "");
    selChip.innerHTML = `<span class="ev-sel-chip"><b class="num">${fmt(n)}</b> ${n === 1 ? "event" : "events"} selected <span class="num co-muted">· ${esc(nums)} · ${fmtK(tok)} tokens</span></span>
      <button type="button" class="co-chip" data-selgo>Propose yeet / yoink ↓</button>
      <button type="button" class="co-chip" data-selclear>Clear</button>
      <span class="ev-sel-what">${sayHTML("Selecting gathers events into a message you can copy to {obj}, asking {obj} to let them go")} (yeet) or bring them back (yoink). The page never acts on its own.</span>`;
  }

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
    const span = Math.min(defaultN(plotW()), S.D.evs.length);   // open the event as chunky candles, not a line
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
  // v0.4: open on chunky candles: the last 30 events on a desktop, the last 12 on a phone (L-07, L-08)
  const plotW = () => Math.max(200, (chartEl.clientWidth || el.clientWidth || Math.min(1400, window.innerWidth - 32)) - M.l - M.r);
  function defaultRange() {
    const n = S.D ? S.D.evs.length : 0, m = defaultN(plotW());
    return n > m ? "last" + m : "all";
  }
  function applyRange(key, redraw = true) {
    S.range = key;
    const n = S.D ? S.D.evs.length : 0;
    if (key === "all") S.xDom = xBounds();
    else if (key.startsWith("last")) { const m = +key.slice(4); S.xDom = clampX([n - 0.5 - m, n - 0.5]); }
    else if (key.startsWith("cur")) {
      const cyc = +key.slice(3), k = S.D.evs.findIndex(e => e.type === "ferry-index" && e.cycle === cyc);
      const m = 2 * defaultN(plotW());          // 24 on a phone, 60 on a desktop: candles, never a line
      if (k >= 0) S.xDom = clampX([k - m * 2 / 3, k + m / 3]);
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
        · ${D.metricsState === "ok"
          ? `${fmt(fer)} Ferry ${fer === 1 ? "curation" : "curations"} here${D.curationCounts && (D.curationCounts.helpers || D.curationCounts.unclear || D.curationCounts.never_landed) ? ` <span data-cursplit>(in all: ${curationSplitHTML(D.curationCounts)})</span>` : ""}${oth ? ` · ${fmt(oth)} unexplained ${oth === 1 ? "drop" : "drops"} (grey)` : ""}`
          : `Ferry curations: could not look (metrics.csv ${esc(D.metricsState)})${oth ? ` · ${fmt(oth)} ${oth === 1 ? "drop" : "drops"}, cause unknown (grey)` : ""}`}
        · ${fmt(D.gaps.length)} ${D.gaps.length === 1 ? "gap" : "gaps"} over 10 min · ${fmt(est)} of ${fmt(n)} sized by estimate · ${privCountHTML(fmt(priv))}</div>`;
  }
  function paintRanges() {
    if (!S.D) { ranges.innerHTML = ""; return; }
    const n = S.D.evs.length;
    const opts = [["all", `All ${fmt(n)}`]];
    for (const m of [400, 120, 30, 12]) if (n > m * 1.5) opts.push(["last" + m, `Last ${m}`]);
    // as on Tide: buttons for the last three curations, one picker for the earlier ones
    const curs = S.D.evs.filter(e => e.type === "ferry-index" && e.cycle !== null), early = curs.slice(0, -3).reverse();
    for (const e of curs.slice(-3)) opts.push(["cur" + e.cycle, `Ferry curation ${curationNo(e.curation_n)}`]);
    ranges.innerHTML = opts.map(([k, t]) => `<button type="button" class="co-chip" data-range="${esc(k)}" aria-pressed="${S.range === k}">${esc(t)}</button>`).join("")
      + (early.length ? `<select class="co-chip ev-earlier" data-earlier aria-label="Earlier curations"><option value="">Earlier curations (${fmt(early.length)})</option>${early.map(e => `<option value="cur${esc(e.cycle)}"${S.range === "cur" + e.cycle ? " selected" : ""}>${esc(curationNo(e.curation_n))}</option>`).join("")}</select>` : "");
  }
  function paintLegend() {
    if (!S.D) { legendEl.innerHTML = ""; return; }
    const present = new Set(S.D.evs.map(famOf));
    const chips = FAMILY_ORDER.filter(f => present.has(f)).map(f => {
      const c = `var(--fam-${f})`;
      return `<button type="button" class="co-chip" data-fam="${f}" aria-pressed="${S.hlFam === null || S.hlFam === f}" title="Highlight ${esc(FAMILIES[f].label)}">${f !== "ferry" && f !== "other" ? growSw(c) : swatchHTML({ color: c, alpha: 1 })}${esc(FAMILIES[f].short)}</button>`;
    }).join("");
    const anyOther = S.D.evs.some(e => shrinks(e) && e.type !== "ferry-index");
    legendEl.innerHTML = `${chips}
      <div class="ev-enc">
        <span>${growSw("var(--muted)")}light box = grew the context</span>
        <span>${swatchHTML({ color: FERRY_COLOR })}solid pink = Ferry cleared room</span>
        ${anyOther ? `<span>${swatchHTML({ color: NOT_FERRY_DROP_COLOR })}solid grey = ${esc(NOT_FERRY_DROP_LABEL)}</span>` : ""}
        <span>${estimateSwatchHTML()}hatched, dashed = size is an estimate</span>
        <span><svg class="ev-mk" viewBox="0 0 12 12" aria-hidden="true"><line x1="0" x2="12" y1="6" y2="6" style="stroke:var(--ink);stroke-width:2"/></svg>tick = exact main-chain reading</span>
        <span><svg class="ev-mk" viewBox="0 0 12 12" aria-hidden="true"><rect x="3" y="0" width="6" height="12" style="fill:var(--faint);opacity:.3"/><line x1="6" x2="6" y1="0" y2="12" stroke-dasharray="3 2" style="stroke:var(--faint);stroke-width:1.5"/></svg>dashed seam = more than 10 min passed</span>
        <span>${growSw(PRIVATE_COLOR)}grey = ${privDefHTML()} (D-01): size only</span>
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
      // fix round (goldfish #7, L-08 "2 finger up down"): a two-finger VERTICAL drag on the chart pans the
      // context axis (as dragging the y gutter does); a pinch or a sideways drag stays on x, so the y axis
      // keeps fitting the candles unless the reader moved it on purpose. A mouse drag stays x-only.
      y: {
        get: () => S.yDom || [0, S.win], set: d => { S.yDom = d; S.yMode = "manual"; paintYPressed(); draw(); },
        plot: () => ({ top: M.t, height: chart.height - M.t - M.b }),
        bounds: () => [0, Math.max(S.win, S.D ? S.D.maxCtx : 0) * 1.05], minSpan: 200, zoom: false, mouse: false,
      },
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
    const w = weights(), ovPx = overviewPx(), overview = step < ovPx;
    const bw = overview ? barW(ovPx) : barW(step);       // ONE width for every event mark in this frame
    geo = { x, y, step, k0, k1, pw, ph, W, H, bw, ovPx };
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
    // the gutter between two candles: a gap seam fills it, so it widens with the candles (v0.4)
    const gutterW = overview ? w.seam : Math.max(w.seam, step - bw - 2);
    for (const ms of D.modelSeams) {
      const px = x(ms.k - 0.5); if (px < M.l || px > M.l + pw) continue;
      svgEl("line", { x1: px, x2: px, y1: seamY1, y2: seamY2, "stroke-width": Math.max(w.seam, Math.min(gutterW, w.seam * 2)), style: { stroke: "var(--model)" } }, gSeams);
      const t = W < 600 ? `→ ${shortModel(ms.to)}` : `model → ${shortModel(ms.to)}`;
      seamText(place(px, t), t, "var(--model)");
    }
    for (const g of visGaps) {
      const gx = x(g.k - 0.5);
      if (gutterW > w.seam) svgEl("rect", { x: gx - gutterW / 2, y: seamY1, width: gutterW, height: seamY2 - seamY1, "pointer-events": "none", style: { fill: "var(--faint)", opacity: 0.16 } }, gMarks);
      svgEl("line", { x1: gx, x2: gx, y1: seamY1, y2: seamY2, "stroke-dasharray": "4 3", "stroke-width": w.thin, style: { stroke: "var(--faint)" } }, gSeams);
    }
    for (const g of visGaps.slice().sort((a, b) => b.s - a.s)) {      // biggest gap labelled first
      const t = fmtDur(g.s);
      seamText(place(x(g.k - 0.5), t), t, "var(--muted)");
    }

    // candles, or per-column ranges when there is less than overviewPx() per event
    const dim = e => S.hlFam !== null && famOf(e) !== S.hlFam;
    if (overview) drawOverview(gC, vis, k0, x, y, step);
    else for (let k = k0; k <= k1; k++) drawCandle(gC, evs[k], k, x(k), bw, y, hatch, dim(evs[k]), step);
    // shrinks are always drawn as candles (they are the story), even in overview, at the same width rule
    if (overview) for (let k = k0; k <= k1; k++) if (shrinks(evs[k])) drawCandle(gC, evs[k], k, x(k), bw, y, hatch, dim(evs[k]), step);
    // focus band + selection markers (under the axis)
    if (S.focusK !== null && S.focusK >= k0 && S.focusK <= k1) {
      const px = x(S.focusK), fw = Math.max(step, bw + 6);
      svgEl("rect", { x: px - fw / 2, y: M.t, width: fw, height: ph, style: { fill: "var(--accent)", opacity: 0.14 }, "pointer-events": "none" }, gMarks);
    }
    const tri = Math.max(6, Math.min(bw / 2 + 2, 12));
    for (const s of selection.items()) {
      const k = D.pos.get(s.i); if (k === undefined || k < k0 || k > k1) continue;
      const px = x(k);
      svgEl("path", { d: `M${px - tri},${M.t + ph + 4 + tri} L${px + tri},${M.t + ph + 4 + tri} L${px},${M.t + ph + 2} Z`, style: { fill: "var(--accent)" } }, svg);
    }

    // x axis: event number on top row, the event's UTC time below (sequence, not time); shared with Voice
    axisEvents(svgEl("g", {}, svg), x, { y: M.t + ph, x0: M.l, x1: M.l + pw, from: k0, to: k1, at: k => evs[k] || null });

    // status line
    // count the events whose CENTRE is in view (k0..k1 also draws the half-slot neighbours the clip cuts off)
    const c0 = Math.max(0, Math.ceil(d0)), c1 = Math.min(evs.length - 1, Math.floor(d1)), nVis = Math.max(0, c1 - c0 + 1);
    let st = `x = event #, in order (not time). Showing #${evs[c0].i}–#${evs[c1].i}: ${fmt(nVis)} of ${fmt(evs.length)}`;
    if (overview) st += ` · too dense for candles (${step < 1 ? (1 / step).toFixed(1) + " events per pixel" : step.toFixed(1) + " px per event"}), drawn as ranges: ${matchMedia("(pointer:coarse)").matches ? "pinch or tap" : "scroll or click"} to zoom in to candles`;
    if (S.hlFam) {
      const hv = vis.filter(e => famOf(e) === S.hlFam), tok = hv.reduce((s, e) => s + (e.tokens || 0), 0);
      st += ` · highlighted ${FAMILIES[S.hlFam].short}: ${fmt(hv.length)} events, ${fmt(Math.round(tok))} tokens in view`;
    }
    if (S.yMode === "manual") st += " · y zoomed (tap Fit to reset)";
    statusEl.textContent = st;
  }

  // Every size here comes from bw (barW) and the weight tokens: nothing in a candle is a literal pixel width,
  // so a Ferry bar, a drop bar, a growth candle, its wick and its selection ring all widen together.
  function drawCandle(g, e, k, px, bw, y, hatch, dimmed, step) {
    const w = weights();
    const info = typeInfo(e.type, { private: e.private });
    const shrink = shrinks(e), est = isEst(e);
    const yTop = y(hi(e)), yBot = y(lo(e)), h = yBot - yTop;
    const color = shrink ? eventColor(e) : (e.private ? PRIVATE_COLOR : info.color);
    const op = dimmed ? 0.14 : shrink ? 0.9 : Math.max(0.6, info.alpha);
    const sel = e.seq !== null && e.seq !== undefined && selection.has(e.seq);
    const ow = Math.min(w.outline, bw / 3);              // outline: chunky, but never eats a narrow candle
    if (e._wick !== null) {
      svgEl("line", { x1: px, x2: px, y1: y(e._wick), y2: yTop, "stroke-width": Math.max(w.wick, bw * 0.18), style: { stroke: color, opacity: op } }, g);
    }
    if (h < Math.max(1.2, ow)) {
      // doji: a zero (or sub-pixel) change: a flat dash as wide as a candle
      // fix round: chunky doji are a 5 px bar (were 3 px, "hairline" on a phone); a zero-token event stays thin
      svgEl("line", { "data-i": e.i, x1: px - bw / 2, x2: px + bw / 2, y1: yTop, y2: yTop, "stroke-width": e.tokens === 0 ? w.thin : w.outline * (w.name === "chunky" ? 2 : 1) + 0.5,
        "stroke-dasharray": est ? "3 2" : null, style: { stroke: color, opacity: e.wire === false ? op * 0.5 : op } }, g);
    } else {
      // inset by half the outline so the drawn box is exactly bw wide and spans exactly before..after
      const fill = shrink ? color : est ? hatch : color;
      // data-i: which event this candle body is (the proof pass maps every drawn candle back to its event)
      svgEl("rect", { "data-i": e.i, x: px - bw / 2 + ow / 2, y: yTop + ow / 2, width: Math.max(0.5, bw - ow), height: Math.max(0.5, h - ow), "stroke-width": ow,
        "stroke-dasharray": est && !shrink && bw >= 6 ? "4 2" : null,
        style: { stroke: color, fill, opacity: op, fillOpacity: shrink ? 0.85 : est ? 1 : growFill() } }, g);
    }
    if (e.reading !== undefined && e.reading !== null && step >= 8) {
      const ry = y(+e.reading);
      svgEl("line", { x1: px - bw / 2 - 3, x2: px + bw / 2 + 3, y1: ry, y2: ry, "stroke-width": Math.max(2, w.outline), style: { stroke: "var(--ink)", opacity: dimmed ? 0.2 : 0.85 } }, g);
    }
    if (sel) svgEl("rect", { x: px - bw / 2 - 2 - ow, y: yTop - 2 - ow, width: bw + 4 + 2 * ow, height: Math.max(h, 1) + 4 + 2 * ow, rx: 2, "stroke-width": Math.max(2, ow), style: { stroke: "var(--accent)", fill: "none" } }, g);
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
    const more = geo.step < geo.ovPx ? `<div class="co-small co-muted">${(1 / geo.step).toFixed(1)} events per pixel: click to zoom in</div>`
      : `<div class="co-small co-muted">Click for details${e.seq !== null && e.seq !== undefined ? " · Shift-click to select" : ""}</div>`;
    tip.show(eventTipHTML(e, { extra: more }), ev.clientX, ev.clientY);
  }
  function onClick(ev) {
    if (!S.D || !geo) return;
    const r = chartEl.getBoundingClientRect(), py = ev.clientY - r.top;
    if (py < M.t - 4 || py > M.t + geo.ph + 12) return;
    const k = kAt(ev.clientX);
    if (k === null) return;
    if (geo.step < geo.ovPx) {     // too dense to pick one: zoom in around it, to the opening density
      const span = defaultN(geo.pw);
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
      curHTML = `<h4>Ferry curation ${esc(curationNo(cur.n))}</h4>` + kvHTML([
        ["Curated at", esc(tUTC(cur.t, true))],
        ["Context at the trigger", fmt(cur.trigger_ctx)],
        ["High / low water", `${fmt(cur.trigger)} / ${fmt(cur.target)}`],
        ["Evicted (Ferry's estimate)", fmt(cur.evicted_estimate)],
        ["Time to relief (main chain)", cur.time_to_relief_s !== null && cur.time_to_relief_s !== undefined ? esc(fmtDur(cur.time_to_relief_s)) : esc(cur.relief_state || "pending")],
        ["Growth while waiting", fmtSigned(cur.growth_while_waiting)],
        ["Landed at", fmt(pick(cur, "relief.ctx", null))],
        ["Undershoot below low water", `<span class="co-warntext">${fmt(cur.undershoot)}</span>`],
        ["Ferry's cycle", `${esc(cur.cycle)} <span class="co-muted">(the number in its logs)</span>`],
        ["Planned landing", cur.planned_landing !== null && cur.planned_landing !== undefined ? fmt(cur.planned_landing) : tagReq("F2 CSV column")],
      ]) + `<p class="co-note">The index Ferry injected is not shown here: it carries one-line notes for private lines too. The Yeeted tab shows the notes, with private-by-name ones withheld.</p>`;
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
        ${synthetic ? "" : `<button type="button" data-dsel aria-pressed="false" title="Add this event to a yeet/yoink proposal (the chip under the chart counts them)">Select</button>`}
        <button type="button" data-dclose aria-label="Close details">✕</button>
      </div>
      <div class="co-cols"><div>${facts}</div><div>${size}</div></div>
      ${curHTML}
      <h4>Content</h4><div data-content></div>
      <h4>Voice metrics (Tier A)</h4><div data-voice>${e.private ? `<p class="co-note">Never computed for private-by-name events (D-01).</p>` : `<p class="co-note">Loading…</p>`}</div>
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
    if (!p) { box().innerHTML = `<p class="co-note">None for this event: ${sayHTML("only {Name}'s text (final and narration, kept apart) and {h.Name}'s messages are measured.")}</p>`; return; }
    const vb = detailEl.querySelector('[data-go="voice"]'); if (vb) vb.hidden = false;
    box().innerHTML = `<p class="co-note">${tagHyp()} Register: <b>${esc(VOICE_REGISTERS[p.reg] || p.reg)}</b> · ${fmt(p.n_words)} words${p.valid ? "" : ` · <span class="co-warntext">under 100 words: too short to trust</span>`}</p>
      ${kvHTML(Object.keys(VOICE_METRICS).map(m => [esc(VOICE_METRICS[m].long), esc(voiceValue(m, p[m]))])).replace('<dl class="co-kv">', `<dl class="co-kv" style="${p.valid ? "" : "opacity:.6"}">`)}`;
  }

  /* ---------- controls ---------- */
  ranges.addEventListener("change", ev => { const s = ev.target.closest("[data-earlier]"); if (s && s.value) applyRange(s.value); });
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
    else if (b.hasAttribute("data-selmode")) { S.selMode = !S.selMode; b.setAttribute("aria-pressed", String(S.selMode)); b.textContent = S.selMode ? "Select mode: on ✓" : "Select mode"; paintSelChip(); }
    else if (b.hasAttribute("data-selclear")) { selection.clear(); }
    else if (b.hasAttribute("data-selgo")) {
      const p = $("[data-proposal]");
      actTw.setOpen(true);
      requestAnimationFrame(() => actTw.el.scrollIntoView({ block: "start", behavior: "smooth" }));
      const first = p.querySelector("button"); if (first) setTimeout(() => first.focus({ preventScroll: true }), 350);
    }
    else if (b.dataset.fam) { S.hlFam = S.hlFam === b.dataset.fam ? null : b.dataset.fam; paintLegend(); draw(); }
  });

  const stopW = observeWidth(el, () => { if (S.D && api.isActive()) draw(); });
  loadMeta().then(() => load(false));

  return {
    focus(params) { if (params && params.i !== undefined) focusI(+params.i); },
    // v0.4 breadcrumbs: coming back here restores the zoom, the y mode and the open event (selection persists)
    snapshot() {
      return { xDom: S.xDom ? S.xDom.slice() : null, range: S.range, yMode: S.yMode, yDom: S.yMode === "manual" && S.yDom ? S.yDom.slice() : null,
        focusI: S.focusK !== null && S.D && S.D.evs[S.focusK] ? S.D.evs[S.focusK].i : null };
    },
    restore(snap) {
      if (!snap || !S.D) return;
      if (snap.range && snap.range !== "manual") applyRange(snap.range, false); else if (snap.xDom) S.xDom = clampX(snap.xDom);
      S.range = snap.range ?? null;
      S.yMode = snap.yMode || "fit"; S.yDom = snap.yDom || null; paintYPressed(); paintRanges();
      const k = snap.focusI !== null && snap.focusI !== undefined ? S.D.pos.get(snap.focusI) : undefined;
      if (k !== undefined) { const keep = S.xDom.slice(); openDetail(k, false); S.xDom = keep; draw(); } else draw();
    },
    crumbLabel() { return S.focusK !== null && S.D && S.D.evs[S.focusK] ? "#" + S.D.evs[S.focusK].i : (selection.size ? `${selection.size} selected` : null); },
    refresh() { load(true); },
    resize() { if (S.D) draw(); },
    shown() { if (S.D) draw(); },
    hidden() { tip && tip.hide(); },
    unmount() { stopW(); xz && xz.destroy(); yz && yz.destroy(); },
  };
}
