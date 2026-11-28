// tabs/tide.js — "How has Ferry been doing?"
// Context over time on the MAIN CHAIN only (the transcript's own main-loop usage, one reading per
// requestId: /api/v1/witness). NOT Ferry's "interleaved" label: that was v0.2's headline bug.
// Draws: high water (trigger) and low water (target) as step lines from Ferry's proxy_start rows,
// each curation as an ebb (shaded wait band + the drop), undershoot below low water as regret,
// a card per curation with time-to-relief and planned-vs-actual landing (planned REQUIRES F2).
// Zoom: range chips, wheel/drag (desktop), pinch/drag (touch), and +/− buttons.
// Privacy (D-01): this tab reads numbers only (usage, timestamps, model). No content anywhere.
import {
  esc, fmt, fmtK, fmtPct, fmtDur, fmtSigned, tUTC, tShort, shortModel, numHTML, tagReq, TAG_OK,
  FERRY_COLOR, ALARM_COLOR, NOT_FERRY_DROP_COLOR, NOT_FERRY_DROP_LABEL, svgEl, createSVG, scaleLinear, axisY, axisX, hLine,
  createTooltip, createLabelPlacer, zoomPan, chartHeight, observeWidth, pick, arr, Explain,
} from "../common.js";

export const id = "tide";
export const label = "Tide";
export const group = "CAPACITY";
export const question = "How has Ferry been doing?";
export const explain = "It fills as the conversation goes on until it reaches the top line, and then Ferry clears the oldest part, the way sleep clears yesterday's details, so she can keep going.";

const GAP_S = 30 * 60;           // no main-chain reading for this long: draw the gap, not a line
const NOT_FERRY_DROP = 0.75;     // a fall to < 75% of the previous reading with no curation = "drop, not Ferry"
const C = {                      // colours: shell tokens only
  line: "var(--ink)", high: "var(--trigger)", low: "var(--target)", win: "var(--window)",
  model: "var(--model)", regret: "var(--warn)", faint: "var(--faint)", muted: "var(--muted)",
};


/* ------------------------------------------------------------------ data */

function prep(w, s, meta) {
  const models = arr(w.models);
  const pts = arr(w.points).map(p => ({ t: +p[0], c: p[1] === null ? null : +p[1], m: models[p[2]] ?? null, partial: !!p[3] }))
    .filter(p => isFinite(p.t)).sort((a, b) => a.t - b.t);
  const measured = pts.filter(p => p.c !== null);
  const curations = arr(w.curations_relief).slice().sort((a, b) => a.t - b.t);
  const modelChanges = arr(w.model_changes);
  // Set-point history: Ferry's own proxy_start rows (series). Fallback: the last one (meta).
  let sp = arr(s && s.proxy_starts).map(p => ({
    t: +p.t, mode: pick(p, "params.mode", null),
    trigger: num(pick(p, "params.trigger", null)), target: num(pick(p, "params.target", null)),
  }));
  let spSource = "proxy_start rows in metrics.csv";
  if (!sp.length && meta) {
    const ps = pick(meta, "setpoints.proxy_start", null);
    if (ps && ps.ts) sp = [{ t: Date.parse(ps.ts) / 1000, mode: pick(ps, "params.mode", null), trigger: num(ps.trigger), target: num(ps.target) }];
    spSource = "the last proxy_start (series not available)";
  }
  sp.sort((a, b) => a.t - b.t);
  const tEnd = pts.length ? pts[pts.length - 1].t : null;
  const segs = sp.map((p, i) => ({ ...p, t1: i + 1 < sp.length ? sp[i + 1].t : Infinity }));
  // Drops on the main chain that no curation explains. The server classifies them (v0.3.1 witness.shrinks):
  // "compaction" when a compact_boundary record falls between the two readings, else "unexplained".
  // An older server has no list: then the same rule is applied here and every such drop is unexplained.
  const otherDrops = [];
  if (Array.isArray(w.shrinks)) {
    for (const sh of w.shrinks) if (sh.kind !== "curation") otherDrops.push({ t: +sh.t, from: +sh.from, to: +sh.to, tPrev: +sh.t_prev, kind: sh.kind });
  } else {
    const reliefTs = curations.map(c => pick(c, "relief.t", null)).filter(x => x !== null);
    for (let i = 1; i < measured.length; i++) {
      const a = measured[i - 1], b = measured[i];
      if (a.m === b.m && b.c < NOT_FERRY_DROP * a.c && a.c - b.c > 20000 && !reliefTs.some(r => Math.abs(r - b.t) < 2)) {
        otherDrops.push({ t: b.t, from: a.c, to: b.c, tPrev: a.t, kind: "unexplained" });
      }
    }
  }
  // Ferry's gate rows (skipped / held / locked_out): counted per curation wait. Prefix only, never the note.
  const gates = arr(s && s.events).filter(e => e.type === "gate").map(e => ({ t: +e.t, kind: String(e.note || "").split(":")[0].trim() || "gate" }));
  const win = num(pick(meta, "declared.window", null));
  return { pts, measured, curations, modelChanges, segs, spSource, otherDrops, gates, window: win, tEnd,
           eraStart: num(w.ferry_era_start), generated: num(w.generated_at),
           blank: pts.length - measured.length, partial: pts.filter(p => p.partial).length,
           setAgree: pick(meta, "setpoints.agree", null), health: pick(meta, "setpoints.health", null) };
}
const num = v => (v === null || v === undefined || v === "" || !isFinite(+v) ? null : +v);
function bisect(pts, t) { let lo = 0, hi = pts.length; while (lo < hi) { const m = (lo + hi) >> 1; if (pts[m].t < t) lo = m + 1; else hi = m; } return lo; }
const reliefEnd = (c, d) => (c.relief ? c.relief.t : (d.generated ?? d.tEnd));

/* ------------------------------------------------------------------ mount */

export function mount(el, api) {
  el.innerHTML = `<div class="tide">
    <div class="tide-head" data-head></div>
    <div class="tide-ranges co-row co-scrollrow" data-ranges role="group" aria-label="Time range"></div>
    <div class="co-chart tide-chart" data-chart></div>
    <div class="tide-zoom co-row">
      <button type="button" data-z="in" aria-label="Zoom in">+</button>
      <button type="button" data-z="out" aria-label="Zoom out">−</button>
      <button type="button" data-z="follow" aria-pressed="true" title="Keep the newest reading in view">Follow now</button>
      <span class="co-small co-muted" data-hint></span>
    </div>
    <div class="tide-legend" data-legend></div>
    <div class="tide-cards" data-cards></div>
    <p class="co-small co-muted tide-foot" data-foot></p>
  </div>`;
  const $ = s => el.querySelector(s);
  const chartEl = $("[data-chart]");
  const touch = matchMedia("(pointer: coarse)").matches;
  $("[data-hint]").textContent = touch ? "Drag sideways to pan, pinch to zoom, tap for a reading." : "Drag to pan, wheel to zoom, hover for a reading.";

  const st = { d: null, dom: null, range: "ferry", follow: true, err: null, hover: null, geo: null };
  const chart = createSVG(chartEl, { height: chartHeight({ frac: 0.6, min: 320 }), label: "Main-chain context over time, with Ferry's high and low water marks and curations" });
  const tip = createTooltip(chartEl);

  /* ---- ranges */
  const bounds = () => {
    const d = st.d; if (!d || !d.pts.length) return [0, 1];
    const a = d.pts[0].t, b = Math.max(d.pts[d.pts.length - 1].t, d.generated || 0);
    return [a - 120, b + 120];   // fixed pad: a % of a months-long transcript would push the axis a day past now
  };
  const rangeDom = (key) => {
    const d = st.d, [lo, hi] = bounds();
    const end = hi;
    if (key === "all") return [lo, hi];
    if (key === "ferry") return d.eraStart ? [Math.max(lo, d.eraStart - Math.max(600, (end - d.eraStart) * 0.02)), end] : [lo, hi];
    const m = /^h(\d+)$/.exec(key); if (m) return [Math.max(lo, end - (+m[1]) * 3600), end];
    const c = /^c(\d+)$/.exec(key);
    if (c) {
      const cu = d.curations.find(x => String(x.cycle) === c[1]) || d.curations[+c[1]];
      if (cu) {
        const a = Math.min(cu.t, pick(cu, "main_before.t", cu.t)), b = reliefEnd(cu, d);
        const span = Math.max(1800, b - a);
        return [Math.max(lo, a - span * 0.35), Math.min(hi, b + span * 0.35)];
      }
    }
    return [lo, hi];
  };
  const setRange = (key) => {
    st.range = key;
    st.dom = rangeDom(key);
    st.follow = st.dom[1] >= bounds()[1] - 1;
    renderRanges(); draw();
  };
  const renderRanges = () => {
    const d = st.d; if (!d) { $("[data-ranges]").innerHTML = ""; return; }
    const keys = [["ferry", "Since Ferry"], ["h24", "24 h"], ["h6", "6 h"], ["h2", "2 h"]]
      .concat(d.curations.map(c => [`c${c.cycle}`, `Curation #${c.cycle}`]))
      .concat([["all", "Whole transcript"]]);
    $("[data-ranges]").innerHTML = keys.map(([k, lab]) =>
      `<button type="button" class="co-chip" data-r="${esc(k)}" aria-pressed="${st.range === k}">${esc(lab)}</button>`).join("");
    $('[data-z="follow"]').setAttribute("aria-pressed", String(st.follow));
  };
  $("[data-ranges]").addEventListener("click", ev => { const b = ev.target.closest("button[data-r]"); if (b) setRange(b.dataset.r); });

  /* ---- zoom */
  let raf = 0;
  const schedule = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(draw); };
  const zp = zoomPan(chartEl, {
    get: () => st.dom || bounds(),
    set: (dom) => {
      st.dom = dom; st.range = null; st.follow = dom[1] >= bounds()[1] - 1;
      tip.hide(); st.hover = null;
      renderRanges(); schedule();
    },
    plot: () => (st.geo ? { left: st.geo.L, width: st.geo.PW } : { left: 0, width: chartEl.clientWidth }),
    bounds, minSpan: 240,
  });
  el.querySelector(".tide-zoom").addEventListener("click", ev => {
    const b = ev.target.closest("button[data-z]"); if (!b || !st.d) return;
    if (b.dataset.z === "in") zp.zoom(0.6, st.follow ? 1 : 0.5);
    else if (b.dataset.z === "out") zp.zoom(1 / 0.6, st.follow ? 1 : 0.5);
    else if (b.dataset.z === "follow") {
      const [a, z] = st.dom || bounds(), span = z - a, hi = bounds()[1];
      st.dom = [Math.max(bounds()[0], hi - span), hi]; st.follow = true; st.range = st.range && /^(h\d+|ferry|all)$/.test(st.range) ? st.range : null;
      renderRanges(); draw();
    }
  });

  /* ---- hover / tap readout */
  const nearest = (clientX) => {
    const g = st.geo, d = st.d; if (!g || !d || !d.measured.length) return null;
    const r = chartEl.getBoundingClientRect();
    const t = g.x.invert(clientX - r.left);
    const i = bisect(d.measured, t);
    const cand = [d.measured[i - 1], d.measured[i]].filter(Boolean);
    let best = null;
    for (const p of cand) if (!best || Math.abs(p.t - t) < Math.abs(best.t - t)) best = p;
    if (!best) return null;
    const px = g.x(best.t);
    if (px < g.L - 2 || px > g.L + g.PW + 2 || Math.abs(px - (clientX - r.left)) > 40) return null;
    return best;
  };
  const readout = (p, cx, cy) => {
    const d = st.d, w = d.window;
    const seg = d.segs.find(s => p.t >= s.t && p.t < s.t1);
    const waiting = d.curations.find(c => p.t >= c.t && p.t < reliefEnd(c, d) + 1);
    const rows = [
      `<b>${esc(tUTC(p.t, true))}</b>`,
      `${numHTML(fmt(p.c))} tokens${w ? ` · ${numHTML(fmtPct(p.c / w))} of declared window` : ""}`,
      `<span class="co-muted">measured: main-loop usage${p.partial ? " (partial: lower bound)" : ""} · ${esc(shortModel(p.m) || "model unknown")}</span>`,
    ];
    if (seg && seg.trigger !== null) rows.push(`<span class="co-muted">${p.c >= seg.trigger ? "above high water" : p.c >= (seg.target ?? Infinity) ? "between low and high water" : "below low water"} (${fmtK(seg.target)} / ${fmtK(seg.trigger)})</span>`);
    if (waiting) rows.push(`<span style="color:${FERRY_COLOR}">Ferry curated #${esc(waiting.cycle)} at ${esc(tUTC(waiting.t))}; ${waiting.relief && Math.abs(waiting.relief.t - p.t) < 2 ? "this reading is the relief" : waiting.relief ? "relief not reached yet at this reading" : "relief still pending"}</span>`);
    tip.show(rows.join("<br>"), cx, cy);
    st.hover = p; drawHover();
  };
  chartEl.addEventListener("pointermove", ev => {
    if (ev.pointerType !== "mouse") return;
    const p = nearest(ev.clientX);
    if (p) readout(p, ev.clientX, ev.clientY); else { tip.hide(); st.hover = null; drawHover(); }
  });
  chartEl.addEventListener("pointerleave", ev => { if (ev.pointerType === "mouse") { tip.hide(); st.hover = null; drawHover(); } });
  chartEl.addEventListener("click", ev => {
    const p = nearest(ev.clientX);
    if (p) readout(p, ev.clientX, ev.clientY); else { tip.hide(); st.hover = null; drawHover(); }
  });

  /* ---- draw */
  let hoverG = null;
  function drawHover() {
    if (!hoverG) return;
    while (hoverG.firstChild) hoverG.removeChild(hoverG.firstChild);
    const g = st.geo, p = st.hover; if (!g || !p) return;
    const px = g.x(p.t), py = g.y(p.c);
    svgEl("line", { x1: px, x2: px, y1: g.T, y2: g.T + g.PH, "stroke-dasharray": "2 3", style: { stroke: C.muted } }, hoverG);
    svgEl("circle", { cx: px, cy: py, r: 5, "stroke-width": 2, style: { fill: "var(--bg)", stroke: C.line } }, hoverG);
  }

  function failure(html) {
    chart.clear();
    st.geo = null;
    chartEl.querySelectorAll(".co-placeholder").forEach(n => n.remove());
    chart.svg.style.display = "none";
    const ph = document.createElement("div");
    ph.className = "co-placeholder";
    ph.style.minHeight = chartHeight({ frac: 0.6, min: 320 }) + "px";
    ph.innerHTML = html;
    chartEl.appendChild(ph);
  }

  function draw() {
    const d = st.d;
    if (!d) return;
    chartEl.querySelectorAll(".co-placeholder").forEach(n => n.remove());
    chart.svg.style.display = "";
    const H = chartHeight({ frac: 0.6, min: 320 });
    chart.resize(H); chart.clear();
    const svg = chart.svg, W = chart.width;
    const phone = W < 600;
    const L = phone ? 40 : 52, R = phone ? 8 : 16, T = 8, B = 26;
    const PW = W - L - R, PH = H - T - B;
    if (!st.dom) st.dom = rangeDom(st.range || "ferry");
    const [d0, d1] = st.dom;
    const x = scaleLinear([d0, d1], [L, L + PW]);
    const i0 = Math.max(0, bisect(d.measured, d0) - 1), i1 = Math.min(d.measured.length, bisect(d.measured, d1) + 1);
    const vis = d.measured.slice(i0, i1);
    const visMax = vis.reduce((m, p) => Math.max(m, p.c), 0);
    const trig = d.segs.reduce((m, s) => Math.max(m, s.trigger || 0), 0);
    const ymax = Math.max(d.window || 0, visMax, trig, 1) * 1.12;
    const y = scaleLinear([0, ymax], [T + PH, T]);
    st.geo = { x, y, L, PW, T, PH };

    const defs = svgEl("defs", {}, svg);
    const clip = svgEl("clipPath", { id: "tide-clip" }, defs);
    svgEl("rect", { x: L, y: T, width: PW, height: PH }, clip);
    const gAxis = svgEl("g", {}, svg);
    axisY(gAxis, y, { x: L, x2: L + PW, n: phone ? 5 : 6 });
    const gP = svgEl("g", { "clip-path": "url(#tide-clip)" }, svg);
    // paint order: bands, ebbs, the line, set-points (their labels stay legible), marks on top
    const gBand = svgEl("g", {}, gP), gEbb = svgEl("g", {}, gP), gLine = svgEl("g", {}, gP), gSet = svgEl("g", {}, gP), gMark = svgEl("g", {}, gP);

    // 1. curation wait bands (curation row -> relief): the ebb's "waiting" part
    const marks = []; // vertical labels, placed later without overlap
    for (const c of d.curations) {
      const a = x(c.t), b = x(reliefEnd(c, d));
      if (b < L || a > L + PW) continue;
      svgEl("rect", { x: a, y: T, width: Math.max(3, b - a), height: PH, style: { fill: FERRY_COLOR, opacity: c.relief ? 0.12 : 0.18 } }, gBand);
    }
    // 2. set-points: high water (trigger) and low water (target), per proxy_start segment
    let labelled = false;
    const segsVis = d.segs.filter(s => s.mode === null || s.mode === "ferry").filter(s => s.t < d1 && Math.min(s.t1, bounds()[1]) > d0);
    segsVis.forEach((s, k) => {
      const xa = Math.max(L, x(s.t)), xb = Math.min(L + PW, x(Math.min(s.t1, bounds()[1])));
      if (xb - xa < 1) return;
      const last = k === segsVis.length - 1, lab = last && !labelled && xb - xa > 150;
      // labels sit at the right end unless a curation's ebb is there; then at the left end
      const busy = d.curations.flatMap(c => [c.t, reliefEnd(c, d)]).map(x).some(px => px > xb - 300 && px < xb + 10);
      const side = busy ? "left" : "right";
      hLine(gSet, y, s.trigger, { x1: xa, x2: xb, color: C.high, dash: "7 4", width: 1.5, labelSide: side, label: lab ? (phone ? `high water ${fmtK(s.trigger)}` : `high water ${fmtK(s.trigger)}: Ferry curates`) : null });
      hLine(gSet, y, s.target, { x1: xa, x2: xb, color: C.low, dash: "3 3", width: 1.5, labelSide: side, label: lab ? (phone ? `low water ${fmtK(s.target)}` : `low water ${fmtK(s.target)}: where it aims to land`) : null });
      if (lab) labelled = true;
    });
    // 3. declared window
    if (d.window) hLine(gSet, y, d.window, { x1: L, x2: L + PW, color: C.win, dash: "1 4", label: `declared window ${fmtK(d.window)} (not measured)`, labelSide: "right", below: true });

    // 4. the main chain: a measured line; breaks at gaps, model changes, blanks. Gaps are dotted.
    const pts = d.pts, j0 = Math.max(0, bisect(pts, d0) - 1), j1 = Math.min(pts.length, bisect(pts, d1) + 1);
    const segPaths = [], gapPaths = [];
    let cur = [], prev = null;
    // decimate to min/max per pixel column when dense (scale: 100x readings stays one path per px)
    const dense = (j1 - j0) > PW * 2;
    const flush = () => { if (cur.length) segPaths.push(cur); cur = []; };
    let col = null, colPts = [];
    const pushPt = (p) => {
      if (!dense) {   // step-after: context holds between readings, then jumps at the next call
        if (cur.length) cur.push([x(p.t), cur[cur.length - 1][1]]);
        cur.push([x(p.t), y(p.c)]); return;
      }
      const cx = Math.round(x(p.t));
      if (col !== cx) { emitCol(); col = cx; }
      colPts.push(p);
    };
    const emitCol = () => {
      if (!colPts.length) return;
      let mn = colPts[0], mx = colPts[0];
      for (const q of colPts) { if (q.c < mn.c) mn = q; if (q.c > mx.c) mx = q; }
      const order = mn.t <= mx.t ? [mn, mx] : [mx, mn];
      for (const q of order) cur.push([x(q.t), y(q.c)]);
      colPts = [];
    };
    for (let j = j0; j < j1; j++) {
      const p = pts[j];
      if (p.c === null) { emitCol(); flush(); prev = null; continue; }
      if (prev && (p.t - prev.t > GAP_S || p.m !== prev.m)) {
        emitCol(); flush();
        if (p.m === prev.m) gapPaths.push([[x(prev.t), y(prev.c)], [x(p.t), y(prev.c)], [x(p.t), y(p.c)]]);
      }
      pushPt(p); prev = p;
    }
    emitCol(); flush();
    const pathD = pp => pp.map((q, k) => (k ? "L" : "M") + q[0].toFixed(1) + " " + q[1].toFixed(1)).join("");
    for (const g of gapPaths) svgEl("path", { d: pathD(g), fill: "none", "stroke-width": 1.25, "stroke-dasharray": "1 4", style: { stroke: C.faint } }, gLine);
    for (const s of segPaths) svgEl("path", { d: pathD(s), fill: "none", "stroke-width": 1.75, "stroke-linejoin": "round", style: { stroke: C.line } }, gLine);
    // reading dots when zoomed in far enough to see them one by one
    if (!dense && vis.length && vis.length < PW / 5) {
      for (const p of vis) svgEl("circle", { cx: x(p.t), cy: y(p.c), r: 2.4, style: p.partial ? { fill: "var(--bg)", stroke: C.line } : { fill: C.line } }, gLine);
    }

    // 5. ebbs: the drop (ferry) and the undershoot below low water (regret), at relief
    for (const c of d.curations) {
      if (!c.relief) continue;
      const xr = x(c.relief.t);
      if (xr < L - 20 || xr > L + PW + 20) continue;
      const top = pick(c, "last_main_before_relief.ctx", null);
      if (top !== null) {
        svgEl("rect", { x: xr - 10, y: y(top), width: 10, height: Math.max(1, y(c.relief.ctx) - y(top)), style: { fill: FERRY_COLOR, opacity: 0.55 } }, gEbb);
        const txt = `ebb ${fmtK(c.relief.ctx - top)}`, tw = txt.length * 7.2;
        if (xr - 14 - tw >= L) svgEl("text", { x: xr - 14, y: y(top) + (y(c.relief.ctx) - y(top)) * 0.3, "text-anchor": "end", class: "co-marklabel", style: { fill: FERRY_COLOR }, text: txt }, gMark);
      }
      if (c.undershoot !== null && c.undershoot > 0 && c.target !== null) {
        svgEl("rect", { x: xr, y: y(c.target), width: 10, height: Math.max(1, y(c.relief.ctx) - y(c.target)), style: { fill: C.regret, opacity: 0.6 } }, gEbb);
        const ut = `undershoot ${fmtK(c.undershoot)}`, fits = xr + 14 + ut.length * 7.2 <= L + PW;
        svgEl("text", { x: fits ? xr + 14 : xr - 14, y: fits ? y(c.relief.ctx) - 4 : y(c.relief.ctx) + 18, "text-anchor": fits ? "start" : "end", class: "co-marklabel", style: { fill: C.regret }, text: ut }, gMark);
      }
      svgEl("circle", { cx: xr, cy: y(c.relief.ctx), r: 4.5, "stroke-width": 2, style: { fill: "var(--bg)", stroke: FERRY_COLOR } }, gMark);
    }
    // 6. vertical seams: curations (ferry), model changes (D-07), drops Ferry did not make
    for (const c of d.curations) marks.push({ t: c.t, color: FERRY_COLOR, dash: "5 3", text: `curated #${c.cycle}` });
    for (const m of d.modelChanges) marks.push({ t: m.t, color: C.model, dash: "2 3", text: `model → ${shortModel(m.to)}` });
    for (const o of d.otherDrops) marks.push({ t: o.t, color: NOT_FERRY_DROP_COLOR, dash: "2 3", text: o.kind === "compaction" ? "compaction (not Ferry)" : NOT_FERRY_DROP_LABEL });
    // the shared placer (common.js): the same collision rule as Events and Voice, labels beside the seam
    const place = createLabelPlacer({ x0: L, x1: L + PW, rows: 3, gap: 6, align: "beside" });
    marks.sort((a, b) => a.t - b.t).forEach(m => {
      const px = x(m.t);
      if (px < L - 0.5 || px > L + PW + 0.5) return;
      svgEl("line", { x1: px, x2: px, y1: T, y2: T + PH, "stroke-dasharray": m.dash, "stroke-width": 1.25, style: { stroke: m.color } }, gBand);
      const pos = place(px, m.text);
      if (pos) svgEl("text", { x: pos.x, y: T + 12 + pos.row * 15, "text-anchor": pos.anchor, class: "co-marklabel", style: { fill: m.color }, text: m.text }, gMark);
    });
    const hidden = place.hidden;
    // 7. axes, hover layer
    axisX(gAxis, x, { y: T + PH, n: phone ? 4 : 8 });      // axisX drops labels that would collide
    hoverG = svgEl("g", { "pointer-events": "none" }, svg);
    drawHover();
    if (hidden) svgEl("text", { x: L + PW, y: T + PH - 6, "text-anchor": "end", class: "co-marklabel", style: { fill: C.muted }, text: `${hidden} label${hidden > 1 ? "s" : ""} hidden: zoom in` }, svg);
    const inside = vis.filter(p => p.t >= d0 && p.t <= d1).length;
    if (!inside) svgEl("text", { x: L + PW / 2, y: T + PH * 0.82, "text-anchor": "middle", class: "co-marklabel", style: { fill: C.muted },
      text: vis.length ? (phone ? "No calls here (dotted = last level)" : "No readings in this span: she made no calls (dotted = last known level)") : (phone ? "No readings here (blank, not zero)" : "No main-chain readings in this range (blank, not zero)") }, svg);
    st.visCount = inside;
    renderFoot();
  }

  /* ---- headline, legend, cards, foot */
  function renderHead() {
    const d = st.d, last = d.measured[d.measured.length - 1];
    const seg = last ? d.segs.slice().reverse().find(s => last.t >= s.t) : null;
    const latestC = d.curations[d.curations.length - 1];
    let relief = "";
    if (latestC) {
      relief = latestC.relief
        ? `<div class="tide-relief">Last curation (#${esc(latestC.cycle)}) reached her in <b class="num">${esc(fmtDur(latestC.time_to_relief_s))}</b></div>`
        : `<div class="tide-relief">Curation #${esc(latestC.cycle)}: relief <b style="color:var(--warn)">pending</b> for ${numHTML(esc(fmtDur((d.generated ?? last.t) - latestC.t)))}</div>`;
    } else relief = `<div class="tide-relief">Ferry has not curated yet.</div>`;
    const ago = last && d.generated ? d.generated - last.t : null;
    $("[data-head]").innerHTML = last ? `<div>
        <div class="tide-now"><span class="co-big num">${esc(fmt(last.c))}</span><span class="co-muted num" title="${esc(tUTC(last.t, true))}">tokens${ago !== null ? ", " + esc(fmtDur(ago)) + " ago" : " at " + esc(tUTC(last.t))}</span></div>
        <div class="tide-sub num">${[
          d.window ? esc(fmtPct(last.c / d.window)) + " of declared " + esc(fmtK(d.window)) : null,
          seg && seg.trigger !== null ? (last.c < seg.trigger ? esc(fmtK(seg.trigger - last.c)) + " below high water" : `<span style="color:${ALARM_COLOR}">${esc(fmtK(last.c - seg.trigger))} above high water</span>`) : "no high water set (Ferry not started)",
        ].filter(Boolean).join(" · ")}</div>
      </div>${relief}` : `<div class="tide-sub">No main-chain readings in the transcript yet (blank, not zero).</div>`;
  }
  function renderLegend() {
    const d = st.d;
    const ln = (color, cls, text) => `<span class="li"><span class="ln ${cls}" style="border-color:${color}"></span>${text}</span>`;
    const bx = (color, op, text) => `<span class="li"><span class="bx" style="background:${color};opacity:${op}"></span>${text}</span>`;
    const parts = [
      ln(C.line, "", "her context, main chain (measured)"),
      ln(C.faint, "dot", `no readings for ${GAP_S / 60}+ min`),
      ln(C.high, "dash", "high water (trigger)"),
      ln(C.low, "dash", "low water (target)"),
      bx(FERRY_COLOR, 0.18, "waiting for relief"),
      bx(FERRY_COLOR, 0.55, "ebb: the drop"),
      bx(C.regret, 0.6, "undershoot (regret)"),
    ];
    if (d.window) parts.push(ln(C.win, "dot", "declared window"));
    if (d.modelChanges.length) parts.push(ln(C.model, "dash", "model change (D-07)"));
    if (d.otherDrops.some(o => o.kind === "compaction")) parts.push(ln(NOT_FERRY_DROP_COLOR, "dash", "compaction (a drop Ferry did not make)"));
    if (d.otherDrops.some(o => o.kind !== "compaction")) parts.push(ln(NOT_FERRY_DROP_COLOR, "dash", "drop Ferry did not make, cause unknown"));
    if (d.partial) parts.push(`<span class="li">○ partial reading (lower bound)</span>`);
    $("[data-legend]").innerHTML = parts.join("");
  }
  function strip(c, d) {
    const w = Math.max(d.window || 0, c.trigger || 0, pick(c, "peak_while_waiting.ctx", 0) || 0) * 1.02;
    if (!w) return "";
    const P = v => Math.max(0, Math.min(100, v / w * 100));
    const actual = pick(c, "relief.ctx", null), peak = pick(c, "peak_while_waiting.ctx", null);
    const mk = (v, color, text, pos, dash = false) => {
      if (v === null || v === undefined) return "";
      const p = P(v), al = p < 12 ? "l" : p > 88 ? "r" : "";
      return `<span class="mk${dash ? " dash" : ""}" style="left:${p}%;border-color:${color}"></span><span class="lb ${pos} ${al} num" style="left:${p}%;color:${color}">${esc(text)}</span>`;
    };
    let under = "";
    if (actual !== null && c.target !== null && actual < c.target) under = `<span class="under" style="left:${P(actual)}%;width:${P(c.target) - P(actual)}%"></span>`;
    return `<div class="tide-strip" role="img" aria-label="Landing: actual ${fmt(actual)}, low water ${fmt(c.target)}, high water ${fmt(c.trigger)}, peak ${fmt(peak)}; planned landing not logged">
      <span class="track"></span>${under}
      ${mk(actual, FERRY_COLOR, `landed ${fmtK(actual)}`, "up")}
      ${mk(c.target, C.low, `low ${fmtK(c.target)}`, "dn", true)}
      ${mk(c.trigger, C.high, `high ${fmtK(c.trigger)}`, "up", true)}
      ${mk(peak, C.muted, `peak ${fmtK(peak)}`, "dn")}
    </div>`;
  }
  function renderCards() {
    const d = st.d;
    if (!d.curations.length) {
      $("[data-cards]").innerHTML = `<div class="co-card co-small co-muted">No curations in Ferry's metrics.csv yet, so there is nothing to measure relief against. ${TAG_OK}</div>`;
      return;
    }
    $("[data-cards]").innerHTML = d.curations.slice().reverse().map(c => {
      const gs = d.gates.filter(g => g.t >= c.t && g.t <= reliefEnd(c, d));
      const gk = {}; gs.forEach(g => { gk[g.kind] = (gk[g.kind] || 0) + 1; });
      const lb = pick(c, "last_main_before_relief.ctx", null), rc = pick(c, "relief.ctx", null);
      const pending = !c.relief;
      const elapsed = (d.generated ?? d.tEnd) - c.t;
      const kv = (k, v) => `<dt>${k}</dt><dd>${v}</dd>`;
      return `<section class="co-card tide-card">
        <h3>Curation #${esc(c.cycle)} <span class="co-small co-muted num">${esc(tUTC(c.t, true))}</span></h3>
        <div class="tide-ttr">${pending
          ? `<span class="co-big num tide-pending">pending</span><span class="co-muted">no main-chain reading below low water yet: ${numHTML(esc(fmtDur(elapsed)))} so far</span>`
          : `<span class="co-big num">${esc(fmtDur(c.time_to_relief_s))}</span><span class="co-muted">time to relief: curation → her first main-chain reading below low water</span>`}</div>
        ${c.relief_after_next_curation ? `<div class="tide-warn">Relief came after the NEXT curation, so it cannot be credited to this one alone.</div>` : ""}
        <dl class="co-kv">
          ${kv("Ferry's trigger reading", numHTML(esc(fmt(c.trigger_ctx))))}
          ${kv("Her context when Ferry curated", numHTML(esc(fmt(pick(c, "main_before.ctx", null)))))}
          ${kv("Peak while waiting", numHTML(esc(fmt(pick(c, "peak_while_waiting.ctx", null)))) + ` <span class="co-muted">(${esc(fmtSigned(c.growth_while_waiting))})</span>`)}
          ${kv("Relief reading", pending ? `<span class="tide-pending">pending</span>` : numHTML(esc(fmt(rc))) + ` <span class="co-muted">at ${esc(tUTC(c.relief.t))}</span>`)}
          ${kv("The ebb", lb !== null && rc !== null ? numHTML(esc(fmtSigned(rc - lb))) : "—")}
          ${kv("Ferry's own evicted estimate", numHTML(esc(fmt(c.evicted_estimate))) + ` <span class="co-muted">(estimate, chars/4)</span>`)}
          ${kv(`Gate rows while waiting`, gs.length ? numHTML(esc(Object.entries(gk).map(([k, n]) => `${n} ${k}`).join(", "))) : numHTML("0") + ` <span class="co-muted">of ${esc(fmt(d.gates.length))} gate rows</span>`)}
        </dl>
        <div class="co-small"><b>Planned vs actual landing</b></div>
        ${strip(c, d)}
        <dl class="co-kv">
          ${kv("Planned landing", `${esc(c.planned_landing === null || c.planned_landing === undefined ? "—" : fmt(c.planned_landing))} ${c.planned_landing === null || c.planned_landing === undefined ? tagReq("F2 CSV column") : ""}`)}
          ${kv("Low water (target)", numHTML(esc(fmt(c.target))))}
          ${kv("Actual landing", pending ? "—" : numHTML(esc(fmt(rc))))}
          ${kv(`<span class="regret">Undershoot (regret)</span>`, c.undershoot === null || c.undershoot === undefined ? "—" : c.undershoot > 0 ? `<span class="regret num">${esc(fmt(c.undershoot))}</span> <span class="co-muted">set aside beyond the plan</span>` : numHTML(esc(fmt(c.undershoot))) + ` <span class="co-muted">(none)</span>`)}
        </dl>
        <div class="co-row"><button type="button" data-show="${esc(c.cycle)}">Show on chart</button></div>
      </section>`;
    }).join("");
  }
  $("[data-cards]").addEventListener("click", ev => {
    const b = ev.target.closest("button[data-show]"); if (!b) return;
    setRange("c" + b.dataset.show);
    chartEl.scrollIntoView({ behavior: "smooth", block: "center" });
  });
  function renderFoot() {
    const d = st.d; if (!d) return;
    const [d0, d1] = st.dom || bounds();
    $("[data-foot]").innerHTML = `Main chain = the transcript's own main-loop usage (input + cache), one reading per API call, ${TAG_OK}. ` +
      `${numHTML(esc(fmt(st.visCount)))} of ${numHTML(esc(fmt(d.measured.length)))} readings in view (${esc(tShort(d0, d1 - d0))} → ${esc(tShort(d1, d1 - d0))} UTC); ` +
      `${numHTML(esc(fmt(d.blank)))} blank, ${numHTML(esc(fmt(d.partial)))} partial. ` +
      `High and low water come from ${esc(d.spSource)}${d.setAgree === false ? `; <span style="color:${ALARM_COLOR}">they disagree with Ferry's /health now</span>` : d.setAgree === true ? " and agree with Ferry's /health now" : ""}. ` +
      `Not shown: Ferry's own "interleaved" stream (that is not her main loop; see the Ferry tab).`;
  }

  /* ---- load */
  async function load() {
    const [w, s, m] = await Promise.all([api.get("api/v1/witness?range=all"), api.get("api/v1/series"), api.meta()]);
    if (!w.ok) {
      const why = w.kind === "not-found" ? "The main-chain endpoint is not served by this server yet." :
        w.kind === "schema" ? w.message : w.kind === "unreachable" ? "Could not reach this page's server." :
        w.kind === "timeout" ? "This page's server did not answer in time." : w.message;
      if (!st.d) failure(`<div style="font-weight:650;color:var(--ink)">The tide cannot be drawn</div><div>${esc(why)}</div><div class="co-small">Nothing is drawn rather than a chart that looks like zero.</div>`);
      st.err = why; return;
    }
    const srcState = pick(w.data, "source.state", "ok");
    if (srcState !== "ok") {
      const why = { absent: "The transcript file is absent.", unreadable: "The transcript file is unreadable.", not_configured: "No transcript is configured (--transcript), so there is no main chain to draw." }[srcState] || `Transcript state: ${srcState}.`;
      failure(`<div style="font-weight:650;color:var(--ink)">No main chain</div><div>${esc(why)}</div><div class="co-small">Ferry's own rows are on the Ferry tab. They are not her main loop, so they are not drawn here.</div>`);
      return;
    }
    const prevHi = st.d ? bounds()[1] : null;
    st.d = prep(w.data, s.ok ? s.data : null, m && m.ok ? m.data : null);
    st.err = null;
    if (st.range) st.dom = rangeDom(st.range);
    else if (st.follow && st.dom && prevHi !== null) { const span = st.dom[1] - st.dom[0], hi = bounds()[1]; st.dom = [Math.max(bounds()[0], hi - span), hi]; }
    renderHead(); renderRanges(); renderLegend(); renderCards(); draw();
    if (!s.ok) $("[data-foot]").insertAdjacentHTML("beforeend", ` <span style="color:var(--warn)">Set-point history and gate rows unavailable (${esc(s.kind)}).</span>`);
  }

  load();
  const unobs = observeWidth(chartEl, () => { if (st.d) draw(); });
  return {
    // #tide?cycle=1 (from the Events tab's Ferry candle): show that curation
    focus(params) { if (params && params.cycle !== undefined) { const go = () => setRange("c" + params.cycle); st.d ? go() : load().then(go); } },
    refresh: load,
    resize() { if (st.d) draw(); },
    shown() { if (st.d) draw(); },
    hidden() { tip.hide(); },
    unmount() { unobs(); zp.destroy(); },
  };
}
