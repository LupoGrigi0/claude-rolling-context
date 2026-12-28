// tabs/tide.js — "How has Ferry been doing?"  (v0.4)
// Context on the MAIN CHAIN only (the transcript's own main-loop usage, one reading per requestId:
// /api/v1/witness). Never Ferry's "interleaved" label: that was v0.2's headline bug.
// Draws: high water (trigger) and low water (target) as step lines from Ferry's proxy_start rows,
// each curation as an ebb (shaded wait band + the drop), undershoot below low water as regret,
// and one card per curation that says it in plain words ("Ferry curated at 05:05 · she felt it at 05:42,
// 36 min later"), with the measurements under a twisty.
// v0.4 (spec 42 "Tide"; Lupo L-07): a TIME ↔ SEQUENCE toggle. Sequence = the main-chain readings side by
// side, evenly spaced, no gaps; a seam marks where time was skipped. The two views share one domain
// mapping (time ↔ reading index), so toggling keeps the same readings in view.
// Chunky lines (weights(), read at draw time) and the shared touch helper (zoomPan → gestures()).
// Privacy (D-01): this tab reads numbers only (usage, timestamps, model). No content anywhere.
import { say, sayHTML, sayEl,
  esc, fmt, fmtK, fmtPct, fmtDur, fmtSigned, tUTC, tShort, shortModel, numHTML, tagReq, TAG_OK,
  FERRY_COLOR, ALARM_COLOR, NOT_FERRY_DROP_COLOR, svgEl, createSVG, scaleLinear, axisY, axisX, hLine,
  createTooltip, createLabelPlacer, zoomPan, chartHeight, observeWidth, pick, arr, weights, curationSplitHTML, curationNo,
} from "../common.js";

export const id = "tide";
export const label = "Tide";
export const group = "CAPACITY";
export const question = "How has Ferry been doing?";
export const explain = "It fills as the conversation goes on until it reaches the top line, and then Ferry clears the oldest part, the way sleep clears yesterday's details, so {sub} can keep going.";

const GAP_S = 30 * 60;           // no main-chain reading for this long: a gap (time view: dotted; sequence view: a seam)
const NOT_FERRY_DROP = 0.75;     // (older servers only) a fall to < 75% of the previous reading = a shrink
const CUR_BUTTONS = 3;            // range buttons for the last curations; the earlier ones are in one picker
const CUR_CARDS = 5;              // cards for the last curations; the rest under "Show all"
const MODE_KEY = "co-tide:xmode"; // per viewer: "time" | "seq"
const C = {                      // colours: shell tokens only
  line: "var(--ink)", high: "var(--trigger)", low: "var(--target)", win: "var(--window)",
  model: "var(--model)", regret: "var(--warn)", faint: "var(--faint)", muted: "var(--muted)",
};
const readMode = () => { try { return localStorage.getItem(MODE_KEY) === "seq" ? "seq" : "time"; } catch (e) { return "time"; } };
const saveMode = m => { try { localStorage.setItem(MODE_KEY, m); } catch (e) {} };

/* ------------------------------------------------------------------ data */

function prep(w, s, meta) {
  const models = arr(w.models);
  const pts = arr(w.points).map(p => ({ t: +p[0], c: p[1] === null ? null : +p[1], m: models[p[2]] ?? null, partial: !!p[3] }))
    .filter(p => isFinite(p.t)).sort((a, b) => a.t - b.t);
  const measured = pts.filter(p => p.c !== null);
  // this mind's OWN curations only (the server says whose each is): a helper's is no ebb on this tide. A planned one that
  // never took effect is listed apart: no ebb, no band, no card.
  const own = arr(w.curations_relief).slice().sort((a, b) => a.t - b.t);
  const curations = own.filter(c => c.status !== "never_landed"), never = own.filter(c => c.status === "never_landed");
  // D-07: a model change; with a jump next to it, the server's label ("tokenizer may count differently")
  const modelChanges = arr(w.model_changes).map(m => ({ ...m, label: m.label || null }));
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
  // a Ferry restart with the same set-points is not a new high/low water: merge it into the stretch before,
  // so the marks read as one line (and get their label) instead of several slivers
  sp = sp.filter((p, i) => !(i > 0 && p.mode === sp[i - 1].mode && p.trigger === sp[i - 1].trigger && p.target === sp[i - 1].target));
  const tEnd = pts.length ? pts[pts.length - 1].t : null;
  const segs = sp.map((p, i) => ({ ...p, t1: i + 1 < sp.length ? sp[i + 1].t : Infinity }));
  // Drops on the main chain that no curation explains. The SERVER classifies every shrink (classify_shrinks,
  // the one table /witness and /events share): "ferry" (drawn as the curation's ebb), "compaction",
  // "unexplained" or "unknown" (metrics.csv unread). Its label is printed as given; an unmatched drop is never called anyone's.
  // An older server has no list: then every such drop is unexplained (a shape, not a cause).
  const otherDrops = [];
  if (Array.isArray(w.shrinks)) {
    for (const sh of w.shrinks) if (sh.kind !== "ferry" && sh.kind !== "curation") otherDrops.push({ t: +sh.t, from: +sh.from, to: +sh.to, tPrev: +sh.t_prev, kind: sh.kind, label: sh.label || "unexplained drop" });
  } else {
    const reliefTs = curations.map(c => pick(c, "relief.t", null)).filter(x => x !== null);
    for (let i = 1; i < measured.length; i++) {
      const a = measured[i - 1], b = measured[i];
      if (a.m === b.m && b.c < NOT_FERRY_DROP * a.c && a.c - b.c > 20000 && !reliefTs.some(r => Math.abs(r - b.t) < 2)) {
        otherDrops.push({ t: b.t, from: a.c, to: b.c, tPrev: a.t, kind: "unexplained", label: "unexplained drop" });
      }
    }
  }
  // Time gaps between consecutive readings (the sequence view's seams; the time view's dotted stretches).
  const gaps = [];
  for (let j = 1; j < pts.length; j++) if (pts[j].t - pts[j - 1].t > GAP_S) gaps.push({ j, dur: pts[j].t - pts[j - 1].t });
  // Ferry's gate rows (skipped / held / locked_out): counted per curation wait. Prefix only, never the note.
  const gates = arr(s && s.events).filter(e => e.type === "gate").map(e => ({ t: +e.t, kind: String(e.note || "").split(":")[0].trim() || "gate" }));
  const win = num(pick(meta, "declared.window", null));
  return { pts, measured, curations, never, counts: w.curation_counts || null, modelChanges, segs, spSource, otherDrops, gaps, gates, window: win, tEnd,
           eraStart: num(w.ferry_era_start), generated: num(w.generated_at),
           blank: pts.length - measured.length, partial: pts.filter(p => p.partial).length,
           setAgree: pick(meta, "setpoints.agree", null), health: pick(meta, "setpoints.health", null),
           metricsState: pick(meta, "sources.metrics.state", null) ?? w.metrics_state ?? "ok" };
}
const num = v => (v === null || v === undefined || v === "" || !isFinite(+v) ? null : +v);
function bisect(pts, t) { let lo = 0, hi = pts.length; while (lo < hi) { const m = (lo + hi) >> 1; if (pts[m].t < t) lo = m + 1; else hi = m; } return lo; }
const reliefEnd = (c, d) => (c.relief ? c.relief.t : (d.generated ?? d.tEnd));

// time ↔ sequence position. A reading's position is its index j; a moment between readings j-1 and j sits
// at j - 0.5 (on the seam between them), so a curation made during a pause is drawn IN the pause.
function tToI(pts, t) {
  if (!pts.length) return 0;
  if (t === Infinity) return pts.length - 0.5;
  const j = bisect(pts, t);
  if (j < pts.length && Math.abs(pts[j].t - t) < 1e-3) return j;
  if (j > 0 && Math.abs(pts[j - 1].t - t) < 1e-3) return j - 1;
  return j - 0.5;
}
function iToT(pts, i) {
  const n = pts.length; if (!n) return 0;
  if (i <= 0) return pts[0].t + i * 240;               // outside the readings: the time view's fixed pad
  if (i >= n - 1) return pts[n - 1].t + (i - (n - 1)) * 240;
  const a = Math.floor(i), f = i - a;
  return pts[a].t + f * (pts[a + 1].t - pts[a].t);
}

// "05:05" (same UTC day as ref) or "11/27 05:42"; every time on the page is UTC.
const ymd = t => new Date(t * 1000).toISOString().slice(0, 10);
const hm = (t, ref = null) => {
  const iso = new Date(t * 1000).toISOString();
  return (ref !== null && ymd(ref) !== ymd(t) ? iso.slice(5, 7) + "/" + iso.slice(8, 10) + " " : "") + iso.slice(11, 16);
};

/* ------------------------------------------------------------------ mount */

export function mount(el, api) {
  el.innerHTML = `<div class="tide">
    <div class="tide-head" data-head></div>
    <div class="tide-mode co-row" data-modebar>
      <span class="tide-seg" role="group" aria-label="Horizontal axis">
        <button type="button" data-mode="time" aria-pressed="true">Time</button>
        <button type="button" data-mode="seq" aria-pressed="false">Sequence</button>
      </span>
      <span class="co-small co-muted tide-modecap" data-modecap></span>
    </div>
    <div class="tide-ranges co-row co-scrollrow" data-ranges role="group" aria-label="Range"></div>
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
  $("[data-hint]").textContent = touch
    ? "Drag sideways or with two fingers to pan, pinch to zoom, tap for a reading."
    : "Drag to pan, wheel to zoom, hover for a reading.";

  const st = { d: null, dom: null, range: "ferry", follow: true, err: null, hover: null, geo: null, mode: readMode(), cardsHTML: "", allCards: false };
  const chart = createSVG(chartEl, { height: chartHeight({ frac: 0.6, min: 320 }), label: "Main-chain context, with Ferry's high and low water marks and curations" });
  const tip = createTooltip(chartEl);
  const seq = () => st.mode === "seq";

  /* ---- the x domain: epoch seconds (time) or reading index (sequence) */
  const pos = t => (seq() ? tToI(st.d.pts, t) : t);               // a moment → the current x domain
  const timeBounds = () => {
    const d = st.d; if (!d || !d.pts.length) return [0, 1];
    const a = d.pts[0].t, b = Math.max(d.pts[d.pts.length - 1].t, d.generated || 0);
    return [a - 120, b + 120];   // fixed pad: a % of a months-long transcript would push the axis a day past now
  };
  const bounds = () => {
    if (!seq()) return timeBounds();
    const n = st.d ? st.d.pts.length : 1;
    return [-1, Math.max(1, n)];
  };
  const minSpan = () => (seq() ? 6 : 240);
  const endEps = () => (seq() ? 0.05 : 1);
  const toSeqDom = ([a, b]) => clampDom([tToI(st.d.pts, a), tToI(st.d.pts, b)]);
  const toTimeDom = ([a, b]) => { const [lo, hi] = timeBounds(); return [Math.max(lo, iToT(st.d.pts, a)), Math.min(hi, iToT(st.d.pts, b))]; };
  function clampDom([a, b]) {
    const [lo, hi] = bounds(), full = hi - lo;
    let span = Math.min(full, Math.max(minSpan(), b - a));
    const c = (a + b) / 2; a = c - span / 2; b = c + span / 2;
    if (a < lo) { b += lo - a; a = lo; }
    if (b > hi) { a -= b - hi; b = hi; }
    return [Math.max(lo, a), Math.min(hi, b)];
  }

  /* ---- ranges (always computed in time, then mapped) */
  const rangeTime = (key) => {
    const d = st.d, [lo, hi] = timeBounds();
    const end = hi;
    if (key === "all") return [lo, hi];
    if (key === "ferry") return d.eraStart ? [Math.max(lo, d.eraStart - Math.max(600, (end - d.eraStart) * 0.02)), end] : [lo, hi];
    const m = /^h(\d+)$/.exec(key); if (m) return [Math.max(lo, end - (+m[1]) * 3600), end];
    const c = /^c(\d+)$/.exec(key);
    if (c) {
      const cu = d.curations.find(x => String(x.cycle) === c[1]);
      if (cu) {
        const a = Math.min(cu.t, pick(cu, "main_before.t", cu.t)), b = reliefEnd(cu, d);
        if (seq()) {   // in sequence, frame by readings: the wait plus a margin of readings either side
          const ia = tToI(d.pts, a), ib = tToI(d.pts, b), k = Math.max(4, (ib - ia) * 0.35);
          return { seqDom: [ia - k, ib + k] };
        }
        const span = Math.max(1800, b - a);
        return [Math.max(lo, a - span * 0.35), Math.min(hi, b + span * 0.35)];
      }
    }
    return [lo, hi];
  };
  const rangeDom = (key) => {
    const r = rangeTime(key);
    if (!seq()) return r;
    if (r.seqDom) return clampDom(r.seqDom);
    return key === "all" ? bounds() : toSeqDom(r);
  };
  const setRange = (key) => {
    st.range = key;
    st.dom = rangeDom(key);
    st.follow = st.dom[1] >= bounds()[1] - endEps();
    renderRanges(); draw();
  };
  // the curations before the last three: one picker, however many there are
  const earlierHTML = d => {
    const e = d.curations.slice(0, -CUR_BUTTONS).reverse();
    if (!e.length) return "";
    const on = e.some(c => st.range === `c${c.cycle}`);
    return `<select class="co-chip tide-earlier${on ? " on" : ""}" data-earlier aria-label="Earlier curations"><option value="">Earlier curations (${esc(fmt(e.length))})</option>${
      e.map(c => `<option value="c${esc(c.cycle)}"${st.range === `c${c.cycle}` ? " selected" : ""}>${esc(curationNo(c.n))} · ${esc(tUTC(c.t, true).slice(0, 16))}</option>`).join("")}</select>`;
  };
  const renderRanges = () => {
    const d = st.d; if (!d) { $("[data-ranges]").innerHTML = ""; return; }
    const keys = [["ferry", "Since Ferry"], ["h24", "24 h"], ["h6", "6 h"], ["h2", "2 h"]]
      .concat(d.curations.slice(-CUR_BUTTONS).map(c => [`c${c.cycle}`, `Curation ${curationNo(c.n)}`]))
      .concat([["all", "Whole transcript"]]);
    const html = keys.map(([k, lab]) =>
      `<button type="button" class="co-chip" data-r="${esc(k)}" aria-pressed="${st.range === k}">${esc(lab)}</button>`).join("") + earlierHTML(d);
    if ($("[data-ranges]").innerHTML !== html) $("[data-ranges]").innerHTML = html;
    $('[data-z="follow"]').setAttribute("aria-pressed", String(st.follow));
  };
  $("[data-ranges]").addEventListener("click", ev => { const b = ev.target.closest("button[data-r]"); if (b) setRange(b.dataset.r); });
  $("[data-ranges]").addEventListener("change", ev => { const s = ev.target.closest("[data-earlier]"); if (s && s.value) setRange(s.value); });

  /* ---- time ↔ sequence */
  const renderMode = () => {
    el.querySelectorAll("button[data-mode]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.mode === st.mode)));
    const d = st.d, g = d ? d.gaps.length : null;
    $("[data-modecap]").textContent = seq()
      ? `One slot per reading, no gaps.${g !== null ? ` ┆ marks where time was skipped (${g} pause${g === 1 ? "" : "s"} over ${GAP_S / 60} min).` : ""}`
      : say("Real time: the flat dotted stretches are pauses, when {sub} made no calls.");
  };
  const setMode = (m) => {
    if (m === st.mode) return;
    // keep the same readings in view: carry the current view across as TIME, then map it into the new axis
    const timeDom = st.d && st.dom ? (seq() ? toTimeDom(st.dom) : st.dom) : null;
    st.mode = m; saveMode(m);
    if (timeDom) {
      st.dom = st.range ? rangeDom(st.range) : (seq() ? toSeqDom(timeDom) : clampDom(timeDom));
      if (st.follow) st.dom = followEnd(st.dom);
      st.follow = st.dom[1] >= bounds()[1] - endEps();
    }
    tip.hide(); st.hover = null;
    renderMode(); renderRanges(); renderLegend(); draw();
  };
  const followEnd = ([a, b]) => { const span = b - a, [lo, hi] = bounds(); return [Math.max(lo, hi - span), hi]; };
  $("[data-modebar]").addEventListener("click", ev => { const b = ev.target.closest("button[data-mode]"); if (b) setMode(b.dataset.mode); });

  /* ---- zoom: the shared helper (wheel/drag, pinch + two-finger pan, one finger along the axis) */
  let raf = 0;
  const schedule = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(draw); };
  const zp = zoomPan(chartEl, {
    get: () => st.dom || bounds(),
    set: (dom) => {
      st.dom = dom; st.range = null; st.follow = dom[1] >= bounds()[1] - endEps();
      tip.hide(); st.hover = null;
      renderRanges(); schedule();
    },
    plot: () => (st.geo ? { left: st.geo.L, width: st.geo.PW } : { left: 0, width: chartEl.clientWidth }),
    bounds,
    get minSpan() { return minSpan(); },   // read on every gesture: 240 s in time, 6 readings in sequence
  });
  el.querySelector(".tide-zoom").addEventListener("click", ev => {
    const b = ev.target.closest("button[data-z]"); if (!b || !st.d) return;
    if (b.dataset.z === "in") zp.zoom(0.6, st.follow ? 1 : 0.5);
    else if (b.dataset.z === "out") zp.zoom(1 / 0.6, st.follow ? 1 : 0.5);
    else if (b.dataset.z === "follow") {
      st.dom = followEnd(st.dom || bounds()); st.follow = true;
      st.range = st.range && /^(h\d+|ferry|all)$/.test(st.range) ? st.range : null;
      renderRanges(); draw();
    }
  });

  /* ---- hover / tap readout */
  const nearest = (clientX) => {
    const g = st.geo, d = st.d; if (!g || !d || !d.measured.length) return null;
    const r = chartEl.getBoundingClientRect();
    const v = g.x.invert(clientX - r.left);
    let best = null;
    if (seq()) {
      const j = Math.round(v);
      for (const k of [j, j - 1, j + 1]) { const p = d.pts[k]; if (p && p.c !== null && (!best || Math.abs(k - v) < Math.abs(best.j - v))) best = { ...p, j: k }; }
    } else {
      const i = bisect(d.measured, v);
      for (const p of [d.measured[i - 1], d.measured[i]].filter(Boolean)) if (!best || Math.abs(p.t - v) < Math.abs(best.t - v)) best = { ...p, j: bisect(d.pts, p.t) };
    }
    if (!best) return null;
    const px = g.x(seq() ? best.j : best.t);
    if (px < g.L - 2 || px > g.L + g.PW + 2 || Math.abs(px - (clientX - r.left)) > 40) return null;
    return best;
  };
  const readout = (p, cx, cy) => {
    const d = st.d, w = d.window;
    const seg = d.segs.find(s => p.t >= s.t && p.t < s.t1);
    const waiting = d.curations.find(c => p.t >= c.t && p.t < reliefEnd(c, d) + 1);
    const gapBefore = p.j > 0 ? p.t - d.pts[p.j - 1].t : null;
    const rows = [
      `<b>${esc(tUTC(p.t, true))}</b>`,
      `${numHTML(fmt(p.c))} tokens${w ? ` · ${numHTML(fmtPct(p.c / w))} of declared window` : ""}`,
      `<span class="co-muted">reading ${numHTML(fmt(p.j + 1))} of ${numHTML(fmt(d.pts.length))}${gapBefore !== null && gapBefore > GAP_S ? ` · after a pause of ${esc(fmtDur(gapBefore))}` : ""}</span>`,
      `<span class="co-muted">measured: main-loop usage${p.partial ? " (partial: lower bound)" : ""} · ${esc(shortModel(p.m) || "model unknown")}</span>`,
    ];
    if (seg && seg.trigger !== null) rows.push(`<span class="co-muted">${p.c >= seg.trigger ? "above high water" : p.c >= (seg.target ?? Infinity) ? "between low and high water" : "below low water"} (${fmtK(seg.target)} / ${fmtK(seg.trigger)})</span>`);
    if (waiting) rows.push(`<span style="color:${FERRY_COLOR}">Ferry curated ${waiting.n ? esc(curationNo(waiting.n)) + " " : ""}at ${esc(hm(waiting.t))}; ${waiting.relief && Math.abs(waiting.relief.t - p.t) < 2 ? sayHTML("this is where {sub} felt it") : waiting.relief ? sayHTML("{sub} {has|have} not felt it yet at this reading") : sayHTML("{sub} {has|have} not felt it yet")}</span>`);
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
    const wt = weights();
    const px = g.x(seq() ? p.j : p.t), py = g.y(p.c);
    svgEl("line", { x1: px, x2: px, y1: g.T, y2: g.T + g.PH, "stroke-dasharray": "2 3", "stroke-width": wt.thin, style: { stroke: C.muted } }, hoverG);
    svgEl("circle", { cx: px, cy: py, r: wt.mark, "stroke-width": wt.thin + 0.5, style: { fill: "var(--bg)", stroke: C.line } }, hoverG);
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
    const wt = weights();
    const H = chartHeight({ frac: 0.6, min: 320 });
    chart.resize(H); chart.clear();
    const svg = chart.svg, W = chart.width;
    const phone = W < 600;
    const L = phone ? 40 : 52, R = phone ? 8 : 16, T = 8, B = 26;
    const PW = W - L - R, PH = H - T - B;
    if (!st.dom) st.dom = rangeDom(st.range || "ferry");
    if (st.dom[1] - st.dom[0] < minSpan()) st.dom = clampDom(st.dom);
    const [d0, d1] = st.dom;
    const x = scaleLinear([d0, d1], [L, L + PW]);
    const pts = d.pts, S = seq();
    const at = j => (S ? j : pts[j].t);               // a reading's x-domain position
    const j0 = S ? Math.max(0, Math.floor(d0) - 1) : Math.max(0, bisect(pts, d0) - 1);
    const j1 = S ? Math.min(pts.length, Math.ceil(d1) + 2) : Math.min(pts.length, bisect(pts, d1) + 1);
    const vis = []; for (let j = j0; j < j1; j++) if (pts[j].c !== null) vis.push({ p: pts[j], j });
    const visMax = vis.reduce((m, v) => Math.max(m, v.p.c), 0);
    const trig = d.segs.reduce((m, s) => Math.max(m, s.trigger || 0), 0);
    // headroom: the seam labels take three rows at the top; keep the top line (usually the declared window,
    // whose label sits just under it) below them, so "she felt #1" never lands on "declared window"
    const top = Math.max(d.window || 0, visMax, trig, 1), band = 12 + 2 * 15 + 8;
    const ymax = Math.max(top * (1 + 0.12 * Math.max(0.75, wt.gapScale)), top / Math.max(0.5, 1 - band / PH));
    const y = scaleLinear([0, ymax], [T + PH, T]);
    st.geo = { x, y, L, PW, T, PH };
    const tHi = timeBounds()[1];

    const defs = svgEl("defs", {}, svg);
    const clip = svgEl("clipPath", { id: "tide-clip" }, defs);
    svgEl("rect", { x: L, y: T, width: PW, height: PH }, clip);
    const gAxis = svgEl("g", {}, svg);
    axisY(gAxis, y, { x: L, x2: L + PW, n: phone ? 5 : 6 });
    const gP = svgEl("g", { "clip-path": "url(#tide-clip)" }, svg);
    // paint order: bands, ebbs, the line, set-points (their labels stay legible), marks on top
    const gBand = svgEl("g", {}, gP), gEbb = svgEl("g", {}, gP), gLine = svgEl("g", {}, gP), gSet = svgEl("g", {}, gP), gMark = svgEl("g", {}, gP);

    // 1. curation wait bands (curation row -> relief): the ebb's "waiting" part
    for (const c of d.curations) {
      const a = x(pos(c.t)), b = x(pos(reliefEnd(c, d)));
      if (b < L || a > L + PW) continue;
      svgEl("rect", { x: a, y: T, width: Math.max(3, b - a), height: PH, "data-wait": c.relief ? "felt" : "open", style: { fill: FERRY_COLOR, opacity: c.relief ? 0.12 : 0.18 } }, gBand);
    }
    // 1b. sequence view: seams where time was skipped (a reading index j-0.5 sits on the pause)
    const gapPlace = createLabelPlacer({ x0: L, x1: L + PW, rows: 1, gap: 4, align: "centre" });
    if (S) {
      for (const g of d.gaps) {
        const px = x(g.j - 0.5);
        if (px < L - 0.5 || px > L + PW + 0.5) continue;
        svgEl("line", { x1: px, x2: px, y1: T, y2: T + PH, "stroke-dasharray": "3 4", "stroke-width": wt.thin, style: { stroke: C.faint } }, gBand);
        const txt = fmtDur(g.dur), p = gapPlace(px, txt);
        if (p) svgEl("text", { x: p.x, y: T + PH - 6, "text-anchor": p.anchor, class: "co-marklabel tide-gaplabel", style: { fill: C.muted }, text: txt }, gMark);
      }
    }
    // 2. set-points: high water (trigger) and low water (target), per proxy_start segment
    const segsVis = d.segs.filter(s => s.mode === null || s.mode === "ferry").filter(s => pos(s.t) < d1 && pos(Math.min(s.t1, tHi)) > d0);
    const busyPx = d.curations.flatMap(c => [c.t, reliefEnd(c, d)]).map(t => x(pos(t)));
    // label the WIDEST visible segment (zoomed in, the last one may be a sliver and the lines would go unnamed)
    const segW = s => Math.min(L + PW, x(pos(Math.min(s.t1, tHi)))) - Math.max(L, x(pos(s.t)));
    const widest = segsVis.reduce((m, s) => (!m || segW(s) > segW(m) ? s : m), null);
    segsVis.forEach((s) => {
      const xa = Math.max(L, x(pos(s.t))), xb = Math.min(L + PW, x(pos(Math.min(s.t1, tHi))));
      if (xb - xa < 1) return;
      const lab = s === widest && xb - xa > 150;
      // labels sit at the right end unless a curation's ebb is there; then at the left end
      const busy = busyPx.some(px => px > xb - Math.min(300, PW * 0.45) && px < xb + 10);   // 300 px is most of a phone chart
      const side = busy ? "left" : "right";
      hLine(gSet, y, s.trigger, { x1: xa, x2: xb, color: C.high, dash: "8 5", labelSide: side, label: lab ? (phone ? `high water ${fmtK(s.trigger)}` : `high water ${fmtK(s.trigger)}: Ferry curates`) : null });
      hLine(gSet, y, s.target, { x1: xa, x2: xb, color: C.low, dash: "4 4", labelSide: side, label: lab ? (phone ? `low water ${fmtK(s.target)}` : `low water ${fmtK(s.target)}: where it aims to land`) : null });
    });
    // 3. declared window
    if (d.window) hLine(gSet, y, d.window, { x1: L, x2: L + PW, color: C.win, dash: "1 5", width: wt.thin, label: `declared window ${fmtK(d.window)} (not measured)`, labelSide: "right", below: true });

    // 4. the main chain: a measured line (step-after: context holds between readings, then jumps).
    //    It breaks at blanks and model changes. Time view: a pause over GAP_S is dotted, not a line.
    //    Sequence view: pauses take no room, so the line continues and 1b's seam marks the pause.
    const segPaths = [], gapPaths = [];
    let cur = [], prev = null, prevJ = -1;
    // decimate to min/max per pixel column when dense (scale: 100x readings stays one path per px)
    const dense = (j1 - j0) > PW * 2;
    const flush = () => { if (cur.length) segPaths.push(cur); cur = []; };
    let col = null, colPts = [];
    const pushPt = (p, j) => {
      if (!dense) {
        if (cur.length) cur.push([x(at(j)), cur[cur.length - 1][1]]);
        cur.push([x(at(j)), y(p.c)]); return;
      }
      const cx = Math.round(x(at(j)));
      if (col !== cx) { emitCol(); col = cx; }
      colPts.push([p, j]);
    };
    const emitCol = () => {
      if (!colPts.length) return;
      let mn = colPts[0], mx = colPts[0];
      for (const q of colPts) { if (q[0].c < mn[0].c) mn = q; if (q[0].c > mx[0].c) mx = q; }
      const order = mn[1] <= mx[1] ? [mn, mx] : [mx, mn];
      for (const q of order) cur.push([x(at(q[1])), y(q[0].c)]);
      colPts = [];
    };
    for (let j = j0; j < j1; j++) {
      const p = pts[j];
      if (p.c === null) { emitCol(); flush(); prev = null; continue; }
      if (prev && (p.m !== prev.m || (!S && p.t - prev.t > GAP_S))) {
        emitCol(); flush();
        if (!S && p.m === prev.m) gapPaths.push([[x(at(prevJ)), y(prev.c)], [x(at(j)), y(prev.c)], [x(at(j)), y(p.c)]]);
      }
      pushPt(p, j); prev = p; prevJ = j;
    }
    emitCol(); flush();
    const pathD = pp => pp.map((q, k) => (k ? "L" : "M") + q[0].toFixed(1) + " " + q[1].toFixed(1)).join("");
    for (const g of gapPaths) svgEl("path", { d: pathD(g), fill: "none", "stroke-width": wt.thin, "stroke-dasharray": "1 5", "stroke-linecap": "round", style: { stroke: C.faint } }, gLine);
    // fix round (goldfish #4, "less empty space"): chunky fills the water under each MEASURED stretch,
    // down to 0 tokens, so the tide reads as a body, not a hairline on black. Only under solid
    // stretches: a blank or a dotted pause is never filled (blank is not zero).
    // A pause (time view, dotted) holds the last level: it gets a much fainter fill, so the water stays one
    // body but an unmeasured stretch never looks measured.
    if (wt.name === "chunky") {
      const y0 = y(0).toFixed(1);
      const water = (pp, op) => { if (pp.length < 2) return; svgEl("path", { d: pathD(pp) + `L${pp[pp.length - 1][0].toFixed(1)} ${y0}L${pp[0][0].toFixed(1)} ${y0}Z`, "pointer-events": "none", style: { fill: C.line, opacity: op } }, gBand); };
      for (const g of gapPaths) water(g.slice(0, 2), 0.05);
      for (const s of segPaths) water(s, 0.14);
    }
    for (const s of segPaths) svgEl("path", { d: pathD(s), fill: "none", "stroke-width": wt.line, "stroke-linejoin": "round", "stroke-linecap": "round", style: { stroke: C.line } }, gLine);
    // reading dots when zoomed in far enough to see them one by one
    const dotR = Math.max(2.4, wt.mark * 0.5);
    if (!dense && vis.length && vis.length < PW / (dotR * 4)) {
      for (const { p, j } of vis) svgEl("circle", { cx: x(at(j)), cy: y(p.c), r: dotR, "stroke-width": wt.thin, style: p.partial ? { fill: "var(--bg)", stroke: C.line } : { fill: C.line } }, gLine);
    }

    // 5. ebbs: the drop (ferry) and the undershoot below low water (regret), at relief
    const bw = Math.max(10, wt.candleMin * 2);
    const uPlace = createLabelPlacer({ x0: L, x1: L + PW, rows: 1, gap: 8, align: "beside" });     // the newest first; one that would overlap is left out
    for (const c of d.curations.slice().reverse()) {
      if (!c.relief) continue;
      const xr = x(pos(c.relief.t));
      if (xr < L - 20 || xr > L + PW + 20) continue;
      const top = pick(c, "last_main_before_relief.ctx", null);
      if (top !== null) {
        svgEl("rect", { x: xr - bw, y: y(top), width: bw, height: Math.max(1, y(c.relief.ctx) - y(top)), style: { fill: FERRY_COLOR, opacity: 0.6 } }, gEbb);
        const txt = `ebb ${fmtK(c.relief.ctx - top)}`, tw = txt.length * 7.2;
        if (xr - bw - 4 - tw >= L) svgEl("text", { x: xr - bw - 4, y: y(top) + (y(c.relief.ctx) - y(top)) * 0.3, "text-anchor": "end", class: "co-marklabel", style: { fill: FERRY_COLOR }, text: txt }, gMark);
      }
      if (c.undershoot !== null && c.undershoot > 0 && c.target !== null) {
        svgEl("rect", { x: xr, y: y(c.target), width: bw, height: Math.max(1, y(c.relief.ctx) - y(c.target)), style: { fill: C.regret, opacity: 0.65 } }, gEbb);
        const ut = `undershoot ${fmtK(c.undershoot)}`, fits = xr + bw + 4 + ut.length * 7.2 <= L + PW;
        if (uPlace(xr, ut)) svgEl("text", { x: fits ? xr + bw + 4 : xr - bw - 4, y: fits ? y(c.relief.ctx) - 4 : y(c.relief.ctx) + 18, "text-anchor": fits ? "start" : "end", class: "co-marklabel", style: { fill: C.regret }, text: ut }, gMark);
      }
      svgEl("circle", { cx: xr, cy: y(c.relief.ctx), r: wt.mark * 0.8, "stroke-width": wt.thin + 0.5, style: { fill: "var(--bg)", stroke: FERRY_COLOR } }, gMark);
    }
    // 6. vertical seams: curations (ferry), model changes (D-07), drops no curation explains
    const marks = [];
    for (const c of d.curations) {
      marks.push({ t: c.t, color: FERRY_COLOR, dash: "6 4", text: `curated ${curationNo(c.n)}` });
      if (c.relief) marks.push({ t: c.relief.t, color: FERRY_COLOR, dash: null, text: `Ferry ${curationNo(c.n)}: ${say("{sub} felt it")}`, thin: true });
    }
    for (const m of d.modelChanges) marks.push({ t: m.t, color: C.model, dash: "2 4", text: m.label ? `model → ${shortModel(m.to)}: tokenizer may count differently` : `model → ${shortModel(m.to)}` });
    for (const o of d.otherDrops) marks.push({ t: o.t, color: NOT_FERRY_DROP_COLOR, dash: "2 4", text: o.label });
    // the shared placer (common.js): the same collision rule as Events and Voice, labels beside the seam
    const place = createLabelPlacer({ x0: L, x1: L + PW, rows: 3, gap: 6, align: "beside" });
    marks.sort((a, b) => a.t - b.t).forEach(m => {
      const px = x(pos(m.t));
      if (px < L - 0.5 || px > L + PW + 0.5) return;
      if (!m.thin) svgEl("line", { x1: px, x2: px, y1: T, y2: T + PH, "stroke-dasharray": m.dash, "stroke-width": wt.seam, style: { stroke: m.color } }, gBand);
      const p = place(px, m.text);
      if (p) svgEl("text", { x: p.x, y: T + 12 + p.row * 15, "text-anchor": p.anchor, class: "co-marklabel", style: { fill: m.color }, text: m.text }, gMark);
    });
    const hidden = place.hidden;
    // 7. axes, hover layer
    if (S) {
      // the axis counts readings, but a person anchors on time: each tick is labelled with ITS reading's time
      const a = Math.max(0, Math.ceil(d0)), b = Math.min(pts.length - 1, Math.floor(d1));
      // ticks are uneven in time, so over a day they carry the hour too ("11/26 05h"), never a bare repeated date
      const tspan = b > a ? pts[b].t - pts[a].t : 3600;
      const tv = x.ticks(phone ? 4 : 8).map(Math.round).filter((v, k, A) => v >= a && v <= b && A.indexOf(v) === k);
      axisX(gAxis, x, { y: T + PH, tickValues: tv, format: v => (pts[v] ? tShort(pts[v].t, tspan > 86400 ? 2 * 86400 : tspan) : "") });
    } else {
      // tShort drops the hour past 3 days; with sub-day ticks that repeats a date ("11/27 11/27"): keep the hour
      const tk = x.ticks(phone ? 4 : 8), step = tk.length > 1 ? tk[1] - tk[0] : d1 - d0;
      axisX(gAxis, x, { y: T + PH, tickValues: tk, format: v => tShort(v, d1 - d0 > 3 * 86400 && step < 86400 ? 2 * 86400 : d1 - d0) });   // axisX drops labels that would collide
    }
    hoverG = svgEl("g", { "pointer-events": "none" }, svg);
    drawHover();
    if (hidden) svgEl("text", { x: L + PW, y: T + PH - (S ? 22 : 6), "text-anchor": "end", class: "co-marklabel", style: { fill: C.muted }, text: `${hidden} label${hidden > 1 ? "s" : ""} hidden: zoom in` }, svg);
    const inside = vis.filter(v => at(v.j) >= d0 && at(v.j) <= d1);
    if (!inside.length) svgEl("text", { x: L + PW / 2, y: T + PH * 0.82, "text-anchor": "middle", class: "co-marklabel", style: { fill: C.muted },
      text: vis.length ? (phone ? "No calls here (dotted = last level)" : say("No readings in this span: {sub} made no calls (dotted = last known level)")) : (phone ? "No readings here (blank, not zero)" : "No main-chain readings in this range (blank, not zero)") }, svg);
    st.visCount = inside.length;
    st.visIdx = inside.length ? [inside[0].j, inside[inside.length - 1].j] : null;
    st.gapsInView = S ? d.gaps.filter(g => g.j - 0.5 >= d0 && g.j - 0.5 <= d1).length : null;
    st.gapLabelsHidden = gapPlace.hidden;
    renderFoot();
  }

  /* ---- plain words: one curation, said the way Lupo asked for it (L-07: "is that 36 min the delay…?") */
  const callsWaiting = (c, d) => {
    const a = c.t, b = c.relief ? c.relief.t : Infinity;
    return d.measured.filter(p => p.t > a && p.t < b).length;   // the mind's main-chain calls after Ferry curated, before she felt it
  };
  // where a felt curation landed against low water: its own number, never a condition of "felt"
  function landingText(c) {
    const v = c.landed_vs_target, at = pick(c, "relief.ctx", null);
    if (at === null) return "";
    if (v === null || v === undefined) return `landed ${fmtK(at)}`;
    return `landed ${fmtK(at)}, ${v === 0 ? "at target" : v > 0 ? `${fmtK(v)} above target` : `${fmtK(-v)} under target`}`;
  }
  function plainLine(c, d) {
    const waited = c.relief ? c.relief.t - c.t : null;
    if (c.relief) {
      return `Ferry curated at <b class="num" title="${esc(tUTC(c.t, true))}">${esc(hm(c.t))}</b> · ${sayHTML("{sub} felt it at")} <b class="num" title="${esc(tUTC(c.relief.t, true))}">${esc(hm(c.relief.t, c.t))}</b> <span class="tide-later num">(${esc(fmtDur(waited))} later)</span> <span class="tide-landing num">${esc(landingText(c))}</span>`;
    }
    const so = (d.generated ?? d.tEnd) - c.t;
    return `Ferry curated at <b class="num" title="${esc(tUTC(c.t, true))}">${esc(hm(c.t))}</b> · ${sayHTML("{sub} {has|have}")} <b class="tide-pending">not felt it yet</b> <span class="tide-later num">(${esc(fmtDur(so))} so far)</span>`;
  }
  function whyLine(c, d) {
    const onTrig = c.trigger_ctx !== null && c.trigger_ctx !== undefined && c.trigger !== null && c.trigger !== undefined && +c.trigger_ctx >= +c.trigger;
    const a = onTrig ? `Ferry curated at its trigger (its reading ${esc(fmtK(c.trigger_ctx))} was past high water, ${esc(fmtK(c.trigger))}). ` : "";
    const n = callsWaiting(c, d);
    const calls = `${fmt(n)} call${n === 1 ? "" : "s"}`;
    return c.relief
      ? `${a}${sayHTML("The wait is how {pos} session works: it takes the curated version only when a turn starts by sending {pos} full history")}, and the first such turn came ${esc(fmtDur(c.relief.t - c.t))} later (${sayHTML("{sub} made")} ${esc(calls)} in between).`
      : `${a}${sayHTML("{Pos} session takes the curated version only when a turn starts by sending {pos} full history")}; none has come yet (${esc(calls)} so far).`;
  }

  /* ---- headline, legend, cards, foot */
  function renderHead() {
    const d = st.d, last = d.measured[d.measured.length - 1];
    const seg = last ? d.segs.slice().reverse().find(s => last.t >= s.t) : null;
    const latestC = d.curations[d.curations.length - 1];
    const relief = latestC
      ? `<div class="tide-relief">Last curation${latestC.n ? ` (${esc(curationNo(latestC.n))})` : ""}: ${plainLine(latestC, d)}</div>`
      : d.metricsState !== "ok"
        ? `<div class="tide-relief">Could not look at Ferry's curations: metrics.csv is ${esc(d.metricsState)}.</div>`
        : `<div class="tide-relief">${sayHTML(d.counts && d.counts.rows ? "None of Ferry's curations is known to have reached {pos} window." : "Ferry has not curated yet.")}</div>`;
    const c = d.counts, apart = c && (c.helpers || c.unclear || c.never_landed);
    const split = apart ? `<div class="tide-split co-small" data-cursplit>Ferry's curations: ${curationSplitHTML(c)}. ${sayHTML("Only {pos} own are drawn.")}</div>` : "";
    const ago = last && d.generated ? d.generated - last.t : null;
    $("[data-head]").innerHTML = last ? `<div>
        <div class="tide-now"><span class="co-big num">${esc(fmt(last.c))}</span><span class="co-muted num" title="${esc(tUTC(last.t, true))}">tokens${ago !== null ? ", " + esc(fmtDur(ago)) + " ago" : " at " + esc(tUTC(last.t))}</span></div>
        <div class="tide-sub num">${[
          d.window ? esc(fmtPct(last.c / d.window)) + " of declared " + esc(fmtK(d.window)) : null,
          seg && seg.trigger !== null ? (last.c < seg.trigger ? esc(fmtK(seg.trigger - last.c)) + " below high water" : `<span style="color:${ALARM_COLOR}">${esc(fmtK(last.c - seg.trigger))} above high water</span>`) : d.metricsState !== "ok" ? `high water unknown (metrics.csv ${esc(d.metricsState)})` : "no high water set (Ferry not started)",
        ].filter(Boolean).join(" · ")}</div>
      </div>${relief}${split}` : `<div class="tide-sub">No main-chain readings in the transcript yet (blank, not zero).</div>`;
  }
  function renderLegend() {
    const d = st.d; if (!d) return;
    const ln = (color, cls, text) => `<span class="li"><span class="ln ${cls}" style="border-color:${color}"></span>${text}</span>`;
    const bx = (color, op, text) => `<span class="li"><span class="bx" style="background:${color};opacity:${op}"></span>${text}</span>`;
    const parts = [ln(C.line, "", sayHTML("{pos} context, main chain (measured)"))];
    if (weights().name === "chunky") parts.push(bx(C.line, 0.14, sayHTML(seq() ? "shaded: what {sub} held" : "shaded: what {sub} held (faint = a pause)")));
    if (seq()) parts.push(`<span class="li"><span class="ln seam" style="border-color:${C.faint}"></span>time skipped: a pause over ${GAP_S / 60} min</span>`);
    else parts.push(ln(C.faint, "dot", `no readings for ${GAP_S / 60}+ min`));
    parts.push(
      ln(C.high, "dash", "high water (trigger)"),
      ln(C.low, "dash", "low water (target)"),
      bx(FERRY_COLOR, 0.18, "waiting: curated, not felt yet"),
      bx(FERRY_COLOR, 0.6, sayHTML("ebb: the drop {sub} felt")),
      bx(C.regret, 0.65, "undershoot (regret)"),
    );
    if (d.window) parts.push(ln(C.win, "dot", "declared window"));
    if (d.modelChanges.length) parts.push(ln(C.model, "dash", "model change (D-07)"));
    const jl = d.modelChanges.find(m => m.label);
    if (jl) parts.push(ln(C.model, "dash", esc(jl.label) + " (a jump next to a model change)"));
    const dk = new Map();
    for (const o of d.otherDrops) if (!dk.has(o.kind)) dk.set(o.kind, o.label);
    for (const [k, l] of dk) parts.push(ln(NOT_FERRY_DROP_COLOR, "dash", esc(l) + (k === "unexplained" ? " (no curation row or compaction explains it)" : "")));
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
    let html;
    if (!d.curations.length) {
      html = `<div class="co-card co-small co-muted">${d.counts && d.counts.rows ? sayHTML("None of the curations in Ferry's metrics.csv is known to be {pos} own") : "No curations in Ferry's metrics.csv yet"}, so there is nothing to measure relief against. ${TAG_OK}</div>`;
    } else html = d.curations.slice().reverse().slice(0, st.allCards ? Infinity : CUR_CARDS).map(c => {
      const gs = d.gates.filter(g => g.t >= c.t && g.t <= reliefEnd(c, d));
      const gk = {}; gs.forEach(g => { gk[g.kind] = (gk[g.kind] || 0) + 1; });
      const lb = pick(c, "last_main_before_relief.ctx", null), rc = pick(c, "relief.ctx", null);
      const pending = !c.relief;
      const elapsed = (d.generated ?? d.tEnd) - c.t;
      const kv = (k, v) => `<dt>${k}</dt><dd>${v}</dd>`;
      const aside = pending ? "pending" : landingText(c);
      return `<section class="co-card tide-card">
        <h3>Curation ${esc(curationNo(c.n))} <span class="co-small co-muted num">${esc(tUTC(c.t, true))}</span></h3>
        <p class="tide-plain">${plainLine(c, d)}</p>
        <p class="tide-why co-small co-muted">${whyLine(c, d)}</p>
        ${c.relief_after_next_curation ? `<div class="tide-warn">${sayHTML("{Sub} felt it")} only after the NEXT curation, so the drop cannot be credited to this one alone.</div>` : ""}
        <div class="co-row"><button type="button" data-show="${esc(c.cycle)}" data-no="${esc(curationNo(c.n))}">Show on chart</button></div>
        <details class="co-twisty tide-more" data-twisty="cur-${esc(c.cycle)}" data-open-phone="false">
          <summary>The details<span class="co-tw-aside num">${esc(aside)}</span></summary>
          <div class="co-twisty-body">
            <p class="co-small co-muted tide-def">${sayHTML("“{Sub} felt it” = the first main-chain shrink")} attributed to this curation; where it landed against low water is its own number. ${pending
              ? `None yet: ${numHTML(esc(fmtDur(elapsed)))} so far.`
              : `Time to relief: ${numHTML(esc(fmtDur(c.time_to_relief_s)))}.`}</p>
            <dl class="co-kv">
              ${kv("Ferry's trigger reading", numHTML(esc(fmt(c.trigger_ctx))))}
              ${kv(sayHTML("{Pos} context when Ferry curated"), numHTML(esc(fmt(pick(c, "main_before.ctx", null)))))}
              ${kv(sayHTML("{Pos} calls while waiting"), numHTML(esc(fmt(callsWaiting(c, d)))))}
              ${kv("Peak while waiting", numHTML(esc(fmt(pick(c, "peak_while_waiting.ctx", null)))) + ` <span class="co-muted">(${esc(fmtSigned(c.growth_while_waiting))})</span>`)}
              ${kv("Relief reading", pending ? `<span class="tide-pending">pending</span>` : numHTML(esc(fmt(rc))) + ` <span class="co-muted">at ${esc(tUTC(c.relief.t))}</span>`)}
              ${kv("The ebb", lb !== null && rc !== null ? numHTML(esc(fmtSigned(rc - lb))) : "—")}
              ${kv("Ferry's cycle", numHTML(esc(c.cycle)) + ` <span class="co-muted">(its own count, helpers' too: the number in its logs)</span>`)}
              ${kv("Ferry's own evicted estimate", numHTML(esc(fmt(c.evicted_estimate))) + ` <span class="co-muted">(estimate, chars/4)</span>`)}
              ${kv(`Gate rows while waiting`, gs.length ? numHTML(esc(Object.entries(gk).map(([k, n]) => `${n} ${k}`).join(", "))) : numHTML("0") + ` <span class="co-muted">of ${esc(fmt(d.gates.length))} gate rows</span>`)}
            </dl>
            <div class="co-small"><b>Planned vs actual landing</b></div>
            ${strip(c, d)}
            <dl class="co-kv">
              ${kv("Planned landing", `${esc(c.planned_landing === null || c.planned_landing === undefined ? "—" : fmt(c.planned_landing))} ${c.planned_landing === null || c.planned_landing === undefined ? tagReq("F2 CSV column") : ""}`)}
              ${kv("Low water (target)", numHTML(esc(fmt(c.target))))}
              ${kv("Actual landing", pending ? "—" : numHTML(esc(fmt(rc))) + ` <span class="co-muted">(${esc(landingText(c))})</span>`)}
              ${kv(`<span class="regret">Undershoot (regret)</span>`, c.undershoot === null || c.undershoot === undefined ? "—" : c.undershoot > 0 ? `<span class="regret num">${esc(fmt(c.undershoot))}</span> <span class="co-muted">set aside beyond the plan</span>` : numHTML(esc(fmt(c.undershoot))) + ` <span class="co-muted">(none)</span>`)}
            </dl>
          </div>
        </details>
      </section>`;
    }).join("");
    if (d.curations.length > CUR_CARDS) html += `<div class="tide-all"><button type="button" data-allcards aria-expanded="${st.allCards}">${st.allCards ? `Show the last ${CUR_CARDS} only` : `Show all ${esc(fmt(d.curations.length))}`}</button></div>`;
    if (d.never.length) {
      const a = d.never[0].t, b = d.never[d.never.length - 1].t, n = d.never.length;
      html += `<p class="tide-never co-small co-muted" data-never>${esc(fmt(n))} attempt${n === 1 ? "" : "s"} that never took effect (${esc(tUTC(a, true))}${b > a ? ` → ${esc(tUTC(b, true))}` : ""}): Ferry planned ${n === 1 ? "it" : "them"}, and something else came first. ${sayHTML("Nothing left {pos} window by")} ${n === 1 ? "it" : "them"}.</p>`;
    }
    // re-render only on change: a 15 s refresh must not reset an open twisty or the reader's place
    if (html !== st.cardsHTML) { $("[data-cards]").innerHTML = html; st.cardsHTML = html; }
  }
  $("[data-cards]").addEventListener("click", ev => {
    if (ev.target.closest("button[data-allcards]")) {
      st.allCards = !st.allCards; renderCards();
      return;
    }
    const b = ev.target.closest("button[data-show]"); if (!b) return;
    // fix round (goldfish #8): "Show on chart" is a jump like "Open on Events": it pushes a crumb
    // ("← back to Tide · curation #1 card") and the phone's back button returns to the card's scroll.
    st.crumbHint = `curation ${b.dataset.no} card`;
    api.navigate("tide", { cycle: b.dataset.show, show: 1 });
    st.crumbHint = null;
  });
  function renderFoot() {
    const d = st.d; if (!d) return;
    const [d0, d1] = st.dom || bounds();
    const [t0, t1] = seq() ? (st.visIdx ? [d.pts[st.visIdx[0]].t, d.pts[st.visIdx[1]].t] : [d0, d0]) : [d0, d1];
    const span = Math.max(60, t1 - t0);
    const view = seq()
      ? `${numHTML(esc(fmt(st.visCount)))} of ${numHTML(esc(fmt(d.measured.length)))} readings in view${st.visIdx ? `, side by side (${esc(tShort(t0, span))} → ${esc(tShort(t1, span))} UTC)` : ""}; ` +
        `${numHTML(esc(fmt(st.gapsInView)))} pause${st.gapsInView === 1 ? "" : "s"} over ${GAP_S / 60} min folded to a seam${st.gapLabelsHidden ? ` (${numHTML(esc(fmt(st.gapLabelsHidden)))} of their labels hidden: zoom in)` : ""}; `
      : `${numHTML(esc(fmt(st.visCount)))} of ${numHTML(esc(fmt(d.measured.length)))} readings in view (${esc(tShort(d0, d1 - d0))} → ${esc(tShort(d1, d1 - d0))} UTC); `;
    $("[data-foot]").innerHTML = `Main chain = the transcript's own main-loop usage (input + cache), one reading per API call, ${TAG_OK}. ` +
      view + `${numHTML(esc(fmt(d.blank)))} blank, ${numHTML(esc(fmt(d.partial)))} partial. ` +
      `High and low water come from ${esc(d.spSource)}${d.setAgree === false ? `; <span style="color:${ALARM_COLOR}">they disagree with Ferry's /health now</span>` : d.setAgree === true ? " and agree with Ferry's /health now" : ""}. ` +
      `Not shown: Ferry's own "interleaved" stream (${sayHTML("that is not {pos} main loop")}; see the Ferry tab).` +
      (st.sErr ? ` <span style="color:var(--warn)">Set-point history and gate rows unavailable (${esc(st.sErr)}).</span>` : "");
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
      failure(`<div style="font-weight:650;color:var(--ink)">No main chain</div><div>${esc(why)}</div><div class="co-small">Ferry's own rows are on the Ferry tab. ${sayHTML("They are not {pos} main loop")}, so they are not drawn here.</div>`);
      return;
    }
    const prevHi = st.d ? bounds()[1] : null;
    st.d = prep(w.data, s.ok ? s.data : null, m && m.ok ? m.data : null);
    st.err = null; st.sErr = s.ok ? null : s.kind;
    if (st.range) st.dom = rangeDom(st.range);
    else if (st.follow && st.dom && prevHi !== null) st.dom = followEnd(st.dom);
    renderHead(); renderMode(); renderRanges(); renderLegend(); renderCards(); draw();
  }

  renderMode();
  load();
  const unobs = observeWidth(chartEl, () => { if (st.d) draw(); });
  return {
    // #tide?cycle=1 (from the Events tab's Ferry candle): show that curation
    focus(params) {
      if (!params || params.cycle === undefined) return;
      const go = () => { setRange("c" + params.cycle); if (params.show) chartEl.scrollIntoView({ behavior: "smooth", block: "center" }); };
      st.d ? go() : load().then(go);
    },
    // breadcrumbs (§9.5): coming back restores the axis, the view and Follow
    snapshot() { return { mode: st.mode, dom: st.dom, range: st.range, follow: st.follow, allCards: st.allCards }; },
    restore(snap) {
      if (!snap) return;
      if (snap.mode && snap.mode !== st.mode) { st.mode = snap.mode; saveMode(st.mode); renderMode(); renderLegend(); }
      st.range = snap.range ?? null; st.follow = !!snap.follow; st.allCards = !!snap.allCards;
      if (Array.isArray(snap.dom)) st.dom = snap.dom;
      if (st.d) { renderRanges(); renderCards(); draw(); }
    },
    crumbLabel() { return st.crumbHint || (st.mode === "seq" ? "sequence" : "time"); },
    refresh: load,
    resize() { if (st.d) { renderLegend(); draw(); } },
    shown() { if (st.d) draw(); },
    hidden() { tip.hide(); },
    unmount() { unobs(); zp.destroy(); },
  };
}
