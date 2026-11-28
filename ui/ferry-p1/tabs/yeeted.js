// tabs/yeeted.js — "What did she forget?"
// What the window holds vs what Ferry's archive holds:
//   1. by date range: two lanes on ONE time axis ("in the archive" over "in the window"), each a
//      stacked token histogram by family, with idle gaps collapsed into labelled seams;
//   2. by type: a butterfly (archive to the left, window to the right) with the share yeeted;
//   3. the archive line by line: Ferry's own index gist per line, "[private, N tokens]" for D-01
//      lines (no gist), the EXACT ferry-fetch pointer per row (tap to copy), and select -> Propose yoink.
// Data: /api/v1/archive (summary, entries, ranges, transcript split at the archive cut),
//       /api/v1/events (per-event ts/type/tokens for the time lanes), /api/v1/window (headroom).
// Second witness: the archive summary's transcript totals and the event list are derived
// separately on the server; this tab recomputes one from the other and prints whether they agree.
// Privacy (D-01): no transcript or archive content is fetched. Gists are Ferry's 80-char index
// lines and are shown only for non-private lines; the yoink message carries pointers and sizes only.
import {
  esc, fmt, fmtK, fmtPct, fmtDur, tUTC, numHTML,
  FAMILIES, FAMILY_ORDER, typeInfo, FERRY_COLOR, PRIVATE_COLOR,
  svgEl, createSVG, scaleLinear, axisY, ensureHatch, createTooltip, chartHeight, observeWidth,
  createSelection, swatchHTML, estimateSwatchHTML, copyText, pick, arr, Explain,
  composeArchiveYoink, NEVER_ACTS_HTML,
} from "../common.js";

export const id = "yeeted";
export const label = "Yeeted";
export const group = "CAPACITY";
export const question = "What did she forget?";
export const explain = "When her mind gets full, Ferry moves the oldest part onto a shelf and leaves her a one-line note for each piece, so she can fetch any of it back.";

const GAP_S = 6 * 3600;                 // nothing written for this long: collapse into a seam
const BIN_STEPS = [300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400];
const PAGE = 60;
const GROUP_GAP_S = 3600;               // archive lines whose source times are an hour apart start a new group
const GROUP_MAX = 60;                   // and a group never holds more than this many lines
const GROUP_PAGE = 20;
const LANES = [
  { key: "archive", label: "In the archive", color: FERRY_COLOR },
  { key: "window", label: "In the window", color: "var(--window)" },
];

const num = v => (v === null || v === undefined || v === "" || !isFinite(+v) ? null : +v);
const famOf = (e) => (e.private ? "private" : typeInfo(e.type).family);
const isEst = p => String(p || "").startsWith("estimate");
const failText = r => r.kind === "not-found" ? "not served by this server yet"
  : r.kind === "unreachable" ? "the server is unreachable" : r.kind === "timeout" ? "the server did not answer in time"
  : r.kind === "schema" ? `this page's server speaks ${esc(r.schema || "an unknown schema")}, this page expects ferry-observatory.v3`
  : `failed (${esc(r.kind)}${r.status ? " " + r.status : ""})`;
const dayLabel = t => { const d = new Date(t * 1000); return `${String(d.getUTCMonth() + 1).padStart(2, "0")}/${String(d.getUTCDate()).padStart(2, "0")}`; };
const hourLabel = t => { const d = new Date(t * 1000); return `${String(d.getUTCHours()).padStart(2, "0")}:00`; };
const dateShort = t => { const d = new Date(t * 1000); return `${d.getUTCDate()} ${"Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")[d.getUTCMonth()]}`; };

/* ------------------------------------------------------------------ data */

function prepEvents(evRes, cut, wRes) {
  if (!evRes || !evRes.ok) return null;
  const d = evRes.data;
  // the window side is drawn at the SAME sizes as Now (/window layers); the archive side at the event sizes
  const wl = new Map();
  if (wRes && wRes.ok) for (const l of arr(wRes.data.layers)) if (l.seq !== null && l.seq !== undefined) wl.set(l.seq, l);
  const all = arr(d.events).filter(e => !e.synthetic && num(e.tokens) !== null);
  const pts = [];
  const w = { archive: { n: 0, tokens: 0 }, window: { n: 0, tokens: 0 } }, noTime = { n: 0, tokens: 0 };
  for (const e of all) {
    const side = cut !== null && e.seq !== null && e.seq <= cut ? "archive" : "window";
    const l = side === "window" ? wl.get(e.seq) : null;
    const tok = l && num(l.tokens) !== null ? +l.tokens : +e.tokens, prov = l ? l.provenance : e.provenance;
    w[side].n++; w[side].tokens += tok;           // the second witness: recount the split from the event list
    if (!isFinite(+e.ts) || e.ts === null) { noTime.n++; noTime.tokens += tok; continue; }   // private: no time (D-01)
    pts.push({ t: +e.ts, tok, fam: famOf(e), est: isEst(prov), side });
  }
  return { pts, witness: w, noTime, boundary: pick(d, "boundary.seq", null), source: pick(d, "source.state", null),
           mtime: pick(d, "source.mtime", null), size: pick(d, "source.bytes", null) };
}

function curationTimes(A) {
  const out = [];
  for (const f of arr(A && A.files)) for (const b of arr(f.batches)) {
    const t = Date.parse(b.ts) / 1000;
    if (isFinite(t)) out.push({ t, file: f.name, first: b.first, last: b.last });
  }
  return out.sort((a, b) => a.t - b.t);
}

/** Merge API entries and Ferry's collapsed ranges into one ordered list of rows. */
function buildRows(A) {
  const rows = [];
  for (const e of arr(A.entries)) {
    rows.push({ key: e.pointer, kind: "line", file: e.file, from: e.line, to: e.line, role: e.role,
                gist: e.private ? null : e.gist, private: !!e.private, tokens: num(e.tokens_estimate),
                pointer: e.pointer, fetch: e.fetch, inArchive: e.in_archive !== false,
                seq: num(e.seq), ts: num(e.ts) });
  }
  for (const r of arr(A.ranges)) {
    rows.push({ key: r.pointer, kind: "range", file: r.file, from: r.from, to: r.to, n: r.n, role: null,
                gist: null, private: false, privateLines: num(r.private_lines), tokens: num(r.tokens_estimate),
                pointer: r.pointer, fetch: r.fetch, inArchive: true });
  }
  rows.sort((a, b) => (a.file < b.file ? -1 : a.file > b.file ? 1 : a.from - b.from));
  return rows;
}

/** Group contiguous archive lines: same file, consecutive line numbers, source times within an hour,
 *  at most GROUP_MAX lines. One row per group (one range pointer), expandable to its lines. */
function buildGroups(rows, cmd) {
  const groups = [];
  let g = null, lastT = null;
  for (const r of rows) {
    if (r.kind !== "line") continue;
    const brk = !g || r.file !== g.file || r.from !== g.to + 1 || g.rows.length >= GROUP_MAX
      || (r.ts !== null && r.ts !== undefined && lastT !== null && r.ts - lastT > GROUP_GAP_S);
    if (brk) { g = { key: "g:" + r.file + "#" + r.from, file: r.file, from: r.from, to: r.from, rows: [], t0: null, t1: null, tokens: 0, unsized: 0, priv: 0, roles: {} }; groups.push(g); }
    g.to = r.from; g.rows.push(r);
    if (r.tokens === null) g.unsized++; else g.tokens += r.tokens;
    if (r.private) g.priv++; else if (r.role) g.roles[r.role] = (g.roles[r.role] || 0) + 1;
    if (r.ts !== null && r.ts !== undefined) { g.t0 = g.t0 === null ? r.ts : Math.min(g.t0, r.ts); g.t1 = g.t1 === null ? r.ts : Math.max(g.t1, r.ts); lastT = r.ts; }
  }
  for (const x of groups) {
    const ptr = x.from === x.to ? `${x.file}#L${x.from}` : `${x.file}#L${x.from}-L${x.to}`;
    x.pointer = ptr; x.fetch = `${cmd} '${ptr}'`;
  }
  return groups;
}

/** shown form of a fetch command: the directory folded to "…/" (Copy and the tooltip carry the exact, absolute command) */
const shownCmd = c => String(c || "").replace(/^\/\S*\/(bin\/ferry-fetch)/, "…/$1");

/* ------------------------------------------------------------------ the yoink message */
// common.js composeArchiveYoink(): pointers and sizes only (no gists), private lines as "[private, N tokens]",
// contiguous lines collapsed into Ferry's range grammar. One composer for every tab.

/* ------------------------------------------------------------------ mount */

export function mount(el, api) {
  el.classList.add("yt");
  el.innerHTML = `
    <div class="yt-head" data-head><div class="co-placeholder" style="min-height:80px">Loading the archive…</div></div>
    <section class="yt-sec">
      <div class="yt-sechead"><h3>By date range</h3><span class="co-small co-muted" data-timenote></span></div>
      <div class="co-chart yt-time" data-time></div>
      <div class="yt-legend" data-legend></div>
      <div data-witness class="yt-witness"></div>
    </section>
    <section class="yt-sec">
      <div class="yt-sechead"><h3>By type</h3><span class="co-small co-muted">tokens, same scale both sides</span></div>
      <div data-types></div>
    </section>
    <section class="yt-sec" data-listsec>
      <div class="yt-sechead"><h3>The archive</h3><span class="co-small co-muted" data-listnote></span></div>
      <div class="co-row yt-controls" data-controls>
        <span class="co-row yt-seg" role="group" aria-label="Order">
          <button type="button" class="co-chip" data-order="line" aria-pressed="true">In order</button>
          <button type="button" class="co-chip" data-order="size" aria-pressed="false">Largest first</button>
        </span>
        <span class="co-row yt-seg" role="group" aria-label="Role" data-roles></span>
        <input type="search" class="yt-search" placeholder="Find in gists" aria-label="Find in Ferry's gists" data-q>
      </div>
      <div data-list class="yt-list"></div>
      <div data-more></div>
      <div class="yt-propose" data-propose hidden>
        <div class="co-row">
          <button type="button" data-yoink>Propose yoink</button>
          <button type="button" data-clear>Clear</button>
          <span class="co-small yt-pcount" data-pcount></span>
        </div>
      </div>
    </section>`;
  const $ = s => el.querySelector(s);
  const timeBox = $("[data-time]");
  const tip = createTooltip(timeBox);
  const chart = createSVG(timeBox, { height: chartHeight(), label: "Tokens in the archive and in the window over time" });
  const sel = createSelection();
  const S = { A: null, E: null, W: null, rows: [], groups: [], open: new Set(), gShown: GROUP_PAGE, order: "line", role: "all", q: "", shown: PAGE, sig: null, evSig: null,
              aRes: null, eRes: null, wRes: null, bins: [], seams: [], kindOpen: null };

  /* ---------------------------------------------------------------- headline */
  function renderHead() {
    const head = $("[data-head]");
    const r = S.aRes;
    if (!r || !r.ok) {
      head.innerHTML = `<div class="co-placeholder" style="min-height:${chartHeight()}px"><b>The archive summary is ${r ? failText(r) : "not loaded"}.</b><span>Nothing is drawn rather than drawing an empty archive.</span></div>`;
      return;
    }
    const A = r.data, T = A.transcript || {};
    const ar = T.archived || null, iw = T.in_window || null;
    const st = A.state;
    const cur = curationTimes(A);
    const idx = A.index || {};
    const kpi = (lane, x, extra) => `<div class="yt-kpi ${lane.key}">
        <div class="yt-kpil"><span class="yt-lane-dot" style="background:${lane.color}"></span>${esc(lane.label)}</div>
        <div class="co-big num">${x ? fmtK(x.tokens) : "—"}<span class="yt-unit"> tokens</span></div>
        <div class="co-small co-muted">${x ? `${numHTML(fmt(x.n))} events · ${x.first_ts ? esc(dateShort(x.first_ts)) + " " + esc(tUTC(x.first_ts).slice(0, 5)) + "Z" : "—"} → ${extra || (x.last_ts ? esc(dateShort(x.last_ts)) + " " + esc(tUTC(x.last_ts).slice(0, 5)) + "Z" : "—")}` : "not available"}</div>
      </div>`;
    let sub = "";
    if (st === "not-yet-created") sub = `<b>Ferry has not yeeted anything yet.</b> Nothing is in the archive; everything below is still in her window.`;
    else if (st === "unreadable") sub = `<span class="yt-warn">Ferry's archive directory exists but could not be read.</span>`;
    else {
      const n = cur.length;
      sub = `Ferry has yeeted ${n === 1 ? "once" : numHTML(fmt(n)) + " times"}${n ? ` (last ${esc(tUTC(cur[n - 1].t, true))})` : ""}. `;
      if (idx.state === "ok") sub += `What she keeps in its place: an index of ${numHTML(fmt(idx.original_hashes))} one-line notes, ≈${numHTML(fmtK(idx.prefix_tokens_estimate))} tokens, carried in her window by Ferry.`;
      else sub += `Ferry's index is ${esc(idx.state || "unknown")}: the notes she keeps cannot be read here.`;
    }
    // Second witness: the event list + /window (counted here) vs the archive summary (counted by the server).
    let wit = "";
    const Wc = T.window || null;
    if (S.E && ar && iw) {
      const a = S.E.witness.archive, w = S.E.witness.window;
      const dA = Math.abs(a.tokens - ar.tokens), dW = Math.abs(w.tokens - iw.tokens);
      const agree = a.n === ar.n && w.n === iw.n && dA < 1 && dW < 1;
      wit = agree
        ? `<div class="co-small co-muted">Checked: the event list and the archive summary agree: ${numHTML(fmt(ar.n))} archived and ${numHTML(fmt(iw.n))} window events, token totals within 1 (the archive side counted twice, separately; the window side takes Now's sizes both times, so only its count is a check).</div>`
        : `<div class="co-small yt-warn">Two counts disagree: event list says ${fmt(a.n)} archived / ${fmt(w.n)} in window (${fmt(Math.round(a.tokens))} / ${fmt(Math.round(w.tokens))} tokens); the archive summary says ${fmt(ar.n)} / ${fmt(iw.n)} (${fmt(Math.round(ar.tokens))} / ${fmt(Math.round(iw.tokens))}). One of them is fresher, or one is wrong.</div>`;
      if (S.E.noTime.n) wit += `<div class="co-small co-muted">${numHTML(fmt(S.E.noTime.n))} private events (≈${numHTML(fmtK(S.E.noTime.tokens))}) carry no time (D-01, size only), so the lanes leave them out; the totals above include them.</div>`;
    }
    // the window KPI is the measured reading (the same number as Now and Tide), split the way Now splits it
    const winKpi = Wc && Wc.latest_reading !== null && Wc.latest_reading !== undefined ? `<div class="yt-kpi window">
        <div class="yt-kpil"><span class="yt-lane-dot" style="background:${LANES[1].color}"></span>${esc(LANES[1].label)}</div>
        <div class="co-big num">${fmt(Wc.latest_reading)}<span class="yt-unit"> tokens, measured</span></div>
        <div class="co-small co-muted num">${numHTML(fmt(iw.n))} events ${numHTML(fmtK(Wc.events_tokens))} + frame ${numHTML(fmtK(Wc.frame_tokens_estimate))} + Ferry's index ${numHTML(fmtK(Wc.ferry_index_tokens_estimate))} + attachments ${numHTML(fmtK(Wc.harness_attachments_tokens))}, as on Now</div>
      </div>` : kpi(LANES[1], iw, "now");
    head.innerHTML = `<div class="yt-kpis">${kpi(LANES[0], ar)}${winKpi}</div>
      <p class="yt-sub">${sub}</p>`;
    $("[data-witness]").innerHTML = wit;
  }

  /* ---------------------------------------------------------------- time lanes */
  function renderTime() {
    chart.resize(chartHeight());
    chart.clear(); tip.hide();
    const note = $("[data-timenote]");
    const { svg, width: Wd, height: H } = chart;
    const er = S.eRes;
    if (!er || !er.ok || !S.E) {
      svgEl("text", { x: Wd / 2, y: H / 2, "text-anchor": "middle", class: "co-axislabel", text: er ? `Event list ${er.kind === "not-found" ? "not served yet" : er.kind}: no lanes drawn` : "Loading…" }, svg);
      note.textContent = ""; S.bins = []; return;
    }
    const pts = S.E.pts.filter(p => p.tok > 0).sort((a, b) => a.t - b.t);
    if (!pts.length) {
      svgEl("text", { x: Wd / 2, y: H / 2, "text-anchor": "middle", class: "co-axislabel", text: "No weighed events since the compaction boundary" }, svg);
      S.bins = []; return;
    }
    const cur = S.A ? curationTimes(S.A) : [];
    // 1. segments of activity (gaps > GAP_S collapse to seams)
    const ts = pts.map(p => p.t).concat(cur.map(c => c.t)).sort((a, b) => a - b);
    const segs = [];
    let s0 = ts[0], prev = ts[0];
    for (const t of ts) { if (t - prev > GAP_S) { segs.push([s0, prev]); s0 = t; } prev = t; }
    segs.push([s0, prev]);
    const L = 44, R = 8, TOP = 30, AX = 40, LGAP = 30;
    const SEAM = Wd < 600 ? 12 : 18, MINW = Wd < 600 ? 20 : 28;
    const plotW = Wd - L - R, avail = Math.max(40, plotW - SEAM * (segs.length - 1));
    const alloc = durs => {
      let fixed = new Set(), w = [];
      for (let k = 0; k < 4; k++) {
        const freeD = durs.reduce((s, d, i) => s + (fixed.has(i) ? 0 : d), 0), freeW = avail - fixed.size * MINW;
        w = durs.map((d, i) => (fixed.has(i) ? MINW : (freeD > 0 ? freeW * d / freeD : freeW / durs.length)));
        let changed = false;
        w.forEach((x, i) => { if (!fixed.has(i) && x < MINW) { fixed.add(i); changed = true; } });
        if (!changed) break;
      }
      return w;
    };
    let w0 = alloc(segs.map(([a, b]) => Math.max(60, b - a)));
    let rate = Math.max(...segs.map(([a, b], i) => w0[i] / Math.max(60, b - a)));
    const want = Wd < 600 ? 5 : 7;
    const binS = BIN_STEPS.find(b => b * rate >= want) || BIN_STEPS[BIN_STEPS.length - 1];
    const doms = segs.map(([a, b]) => [Math.floor(a / binS) * binS, Math.floor(b / binS) * binS + binS]);
    const widths = alloc(doms.map(([a, b]) => b - a));
    let xa = L;
    const S2 = doms.map((d, i) => { const s = { d, x0: xa, x1: xa + widths[i], sc: scaleLinear(d, [xa, xa + widths[i]]) }; xa += widths[i] + SEAM; return s; });
    const segOf = t => S2.find(s => t >= s.d[0] && t <= s.d[1]) || null;
    const X = t => { const s = segOf(t); return s ? s.sc(t) : null; };
    note.textContent = `UTC · one bar per ${fmtDur(binS)} · gaps over ${fmtDur(GAP_S)} with nothing written are folded`;

    // 2. bins per lane
    const bins = { archive: new Map(), window: new Map() };
    for (const p of pts) {
      const k = Math.floor(p.t / binS) * binS, m = bins[p.side];
      if (!m.has(k)) m.set(k, { t: k, side: p.side, total: 0, est: 0, n: 0, fam: {} });
      const b = m.get(k); b.total += p.tok; b.n++;
      if (p.est) b.est += p.tok; else b.fam[p.fam] = (b.fam[p.fam] || 0) + p.tok;
    }
    const maxB = Math.max(1, ...[...bins.archive.values(), ...bins.window.values()].map(b => b.total));
    const laneH = (H - TOP - AX - LGAP) / 2;
    const lanes = LANES.map((ln, i) => {
      const y0 = TOP + i * (laneH + LGAP), y1 = y0 + laneH;
      return { ...ln, y0, y1, y: scaleLinear([0, maxB], [y1 - 6, y0 + 16]) };
    });
    const hatch = ensureHatch(svg);
    const g = svgEl("g", {}, svg);
    S.bins = []; S.seams = [];
    for (const ln of lanes) {
      const ga = svgEl("g", {}, g);
      axisY(ga, ln.y, { x: L, x2: Wd - R, n: laneH > 160 ? 4 : 2, format: fmtK });
      // the lane's horizontal bar: its first..last time, drawn as a strip under the lane
      const sidePts = pts.filter(p => p.side === ln.key);
      const lt = S.A && pick(S.A, `transcript.${ln.key === "archive" ? "archived" : "in_window"}`, null);
      svgEl("text", { x: L + 4, y: ln.y0 + 10, class: "co-marklabel yt-lanelabel", style: { fill: ln.color }, text: `${ln.label.toUpperCase()}  ${lt ? fmtK(lt.tokens) + (ln.key === "window" ? " in events" : " tokens") : ""}` }, g);
      if (sidePts.length) {
        const a = sidePts[0].t, b = sidePts[sidePts.length - 1].t;
        for (const s of S2) {
          const lo = Math.max(a, s.d[0]), hi = Math.min(b, s.d[1]);
          if (hi < lo) continue;
          svgEl("rect", { x: s.sc(lo), y: ln.y1 - 4, width: Math.max(2, s.sc(hi) - s.sc(lo)), height: 4, rx: 1, style: { fill: ln.color } }, g);
        }
      } else {
        svgEl("text", { x: L + plotW / 2, y: (ln.y0 + ln.y1) / 2, "text-anchor": "middle", class: "co-axislabel", text: ln.key === "archive" ? "nothing archived" : "nothing in the window" }, g);
      }
      for (const b of bins[ln.key].values()) {
        const s = segOf(b.t); if (!s) continue;
        const x0 = s.sc(b.t), x1 = Math.min(s.x1, s.sc(b.t + binS));
        const bw = Math.max(1, x1 - x0 - (x1 - x0 > 4 ? 1 : 0));
        let yb = ln.y(0);
        for (const f of FAMILY_ORDER) {
          const v = b.fam[f]; if (!v) continue;
          const h = ln.y(0) - ln.y(v);
          svgEl("rect", { x: x0, y: yb - h, width: bw, height: Math.max(0.5, h), style: { fill: `var(--fam-${f})` } }, g);
          yb -= h;
        }
        if (b.est) {
          const h = ln.y(0) - ln.y(b.est);
          svgEl("rect", { x: x0, y: yb - h, width: bw, height: Math.max(0.5, h), style: { fill: "var(--surface-2)" } }, g);
          svgEl("rect", { x: x0, y: yb - h, width: bw, height: Math.max(0.5, h), fill: hatch }, g);
        }
        S.bins.push({ ...b, x0, x1: x0 + bw, lane: ln, binS });
      }
    }
    // 3. seams (folded gaps) and the date axis
    const ax = svgEl("g", {}, svg), yAx = H - AX + 4;
    svgEl("line", { x1: L, x2: Wd - R, y1: yAx, y2: yAx, class: "co-axis" }, ax);
    let lastTop = -1e9;
    for (let i = 0; i < S2.length - 1; i++) {
      const xm = S2[i].x1 + SEAM / 2, gap = segs[i + 1][0] - segs[i][1];
      for (const dx of [-2, 2]) svgEl("line", { x1: xm + dx, x2: xm + dx, y1: TOP - 4, y2: yAx, "stroke-dasharray": "2 3", class: "co-grid yt-seam" }, ax);
      const lbl = fmtDur(gap).replace(" ", "");
      if (xm - lastTop > 34) { svgEl("text", { x: xm, y: TOP - 10, "text-anchor": "middle", class: "co-tick yt-seamlabel", text: lbl }, ax); lastTop = xm; }
      S.seams.push({ x0: S2[i].x1, x1: S2[i + 1].x0, gap, from: segs[i][1], to: segs[i + 1][0] });
    }
    // ticks: date at each segment start (row 2), hours inside wide segments (row 1)
    let lastD = -1e9, lastH = -1e9;   // lastD: right edge of the last date label (row 2)
    const tw = str => str.length * 7.4;
    for (const s of S2) {
      const px = s.x0;
      if (px > lastD + 8) {
        svgEl("line", { x1: px, x2: px, y1: yAx, y2: yAx + 4, class: "co-axis" }, ax);
        const roomy = s.x1 - s.x0 > 110 && s.d[0] % 86400 !== 0;
        const txt = dayLabel(s.d[0]) + (roomy ? " " + tUTC(s.d[0]).slice(0, 5) : "");
        svgEl("text", { x: px, y: yAx + 30, "text-anchor": "start", class: "co-tick yt-daytick", text: txt }, ax);
        lastD = px + tw(txt);
      }
      const span = s.d[1] - s.d[0], pxs = (s.x1 - s.x0) / span;
      const step = [3600, 7200, 10800, 21600, 43200, 86400].find(st => st * pxs >= 46);
      if (!step) continue;
      for (let t = Math.ceil(s.d[0] / step) * step; t <= s.d[1]; t += step) {
        const x = s.sc(t);
        if (x - s.x0 < 14 || s.x1 - x < 14 || x - lastH < 40 || (t % 86400 === 0 && x - tw("00/00") / 2 < lastD + 8)) continue;
        svgEl("line", { x1: x, x2: x, y1: yAx, y2: yAx + 4, class: "co-axis" }, ax);
        const midnight = t % 86400 === 0;
        svgEl("text", { x, y: midnight ? yAx + 30 : yAx + 15, "text-anchor": "middle", class: "co-tick" + (midnight ? " yt-daytick" : ""), text: midnight ? dayLabel(t) : hourLabel(t) }, ax);
        if (midnight) lastD = x + tw("00/00") / 2;
        lastH = x;
      }
    }
    // 4. Ferry's yeets through both lanes
    for (const c of cur) {
      const x = X(c.t); if (x === null) continue;
      svgEl("line", { x1: x, x2: x, y1: TOP - 2, y2: yAx, "stroke-dasharray": "5 3", "stroke-width": 1.5, style: { stroke: FERRY_COLOR } }, svg);
      // phone: no clean spot for a direct label (seam labels above, bins on both sides); the legend carries it
      if (Wd < 600) continue;
      const right = x > Wd - 110;
      svgEl("text", { x: right ? x - 4 : x + 4, y: lanes[0].y1 - 12, "text-anchor": right ? "end" : "start", class: "co-marklabel", style: { fill: FERRY_COLOR }, text: "Ferry yeeted" }, svg);
    }
    renderLegend();
  }

  function renderLegend() {
    const fams = new Set(), anyEst = S.E && S.E.pts.some(p => p.est);
    if (S.E) S.E.pts.forEach(p => { if (!p.est) fams.add(p.fam); });
    const items = FAMILY_ORDER.filter(f => fams.has(f)).map(f =>
      `<span class="li">${swatchHTML({ color: `var(--fam-${f})` })}${esc(FAMILIES[f].short)}</span>`);
    items.push(`<span class="li co-muted">solid = measured total, split by characters</span>`);
    if (anyEst) items.push(`<span class="li">${estimateSwatchHTML()}estimate (a share, or chars ÷ 2.7)</span>`);
    items.push(`<span class="li"><span class="yt-ln" style="border-color:${FERRY_COLOR}"></span>Ferry yeeted</span>`);
    items.push(`<span class="li"><span class="yt-ln dot"></span>folded gap (its length on top)</span>`);
    $("[data-legend]").innerHTML = items.join("");
  }

  function hitTime(ev) {
    const r = chart.svg.getBoundingClientRect();
    const x = (ev.clientX - r.left) * (chart.width / r.width), y = (ev.clientY - r.top) * (chart.height / r.height);
    const seam = S.seams.find(s => x >= s.x0 && x <= s.x1);
    if (seam) return { seam };
    const b = S.bins.find(b => x >= b.x0 - 1.5 && x <= b.x1 + 1.5 && y >= b.lane.y0 && y <= b.lane.y1);
    return b ? { b } : null;
  }
  function tipFor(h) {
    if (h.seam) return `<b>Folded gap: ${esc(fmtDur(h.seam.gap))}</b><br><span class="co-muted">Nothing was written between ${esc(tUTC(h.seam.from, true))} and ${esc(tUTC(h.seam.to, true))}.</span>`;
    const b = h.b, fams = Object.entries(b.fam).sort((a, c) => c[1] - a[1]);
    const rows = fams.slice(0, 5).map(([f, v]) => `<div>${swatchHTML({ color: `var(--fam-${f})` })}${esc(FAMILIES[f].short)} <span class="num">${fmt(Math.round(v))}</span></div>`).join("");
    return `<b>${esc(b.lane.label)}</b><br><span class="co-muted">${esc(tUTC(b.t, true))} – ${esc(tUTC(b.t + b.binS).slice(0, 5))}Z</span><br>
      <span class="num"><b>${fmt(Math.round(b.total))}</b></span> tokens · ${fmt(b.n)} events${rows}${b.est ? `<div>${swatchHTML({ color: "var(--faint)" }, { hatch: true })}estimate <span class="num">${fmt(Math.round(b.est))}</span></div>` : ""}`;
  }
  const onMove = ev => { const h = hitTime(ev); if (h) tip.show(tipFor(h), ev.clientX, ev.clientY); else tip.hide(); };
  chart.svg.addEventListener("pointermove", onMove);
  chart.svg.addEventListener("pointerdown", onMove);
  chart.svg.addEventListener("pointerleave", () => tip.hide());

  /* ---------------------------------------------------------------- by type */
  function typeNote(T) {
    const cut = T.archive_cut_seq;
    if (cut === null || cut === undefined) return "Measured totals, split by characters, from her transcript. There is no archive cut yet: Ferry has archived nothing.";
    const files = arr(S.A && S.A.files);
    let t = `Measured totals, split by characters, from her transcript, split at the archive cut (line ${esc(String(cut))}). The window side uses Now's sizes: events kept across the curation count as shares of the first reading after it.`;
    if (files.length) t += ` Ferry's archive file weighs the same span differently: ${files.map(f => `${esc(f.name)} ${numHTML(fmt(f.lines))} lines, ≈${numHTML(fmtK(f.tokens_estimate))} (characters ÷ 2.7)`).join("; ")}.`;
    if (T.check_tool_events_before_cut !== undefined) t += ` Tool events before the cut missing from Ferry's archive: ${numHTML(fmt(T.check_tool_events_before_cut_missing_from_archive))} of ${numHTML(fmt(T.check_tool_events_before_cut))}.`;
    return t;
  }
  function renderTypes() {
    const box = $("[data-types]");
    const r = S.aRes;
    const T = r && r.ok ? r.data.transcript : null;
    if (!T || !T.archived || !T.in_window) {
      box.innerHTML = `<div class="co-placeholder" style="min-height:120px">By-type split ${r && !r.ok ? failText(r) : "not available (no transcript side in the archive summary)"}.</div>`;
      return;
    }
    const a = T.archived.by_type || {}, w = T.in_window.by_type || {};
    const keys = [...new Set([...Object.keys(a), ...Object.keys(w)])];
    const rows = keys.map(k => ({ k, a: num(pick(a, k + ".tokens", 0)), w: num(pick(w, k + ".tokens", 0)),
                                  na: pick(a, k + ".n", 0), nw: pick(w, k + ".n", 0) }))
      .sort((x, y) => ((y.a || 0) + (y.w || 0)) - ((x.a || 0) + (x.w || 0)));
    const max = Math.max(1, ...rows.map(r => Math.max(r.a || 0, r.w || 0)));
    const lim = S.kindOpen ? rows.length : Math.min(rows.length, 10);
    const bar = (v, info, side) => v === null ? `<div class="yt-half ${side}"><span class="yt-v co-muted">—</span></div>`
      : v === 0 ? `<div class="yt-half ${side}"><span class="yt-v co-muted num">0</span></div>`
      : `<div class="yt-half ${side}"><i style="width:${(100 * v / max).toFixed(2)}%;background:${info.color};opacity:${info.alpha}"></i><span class="yt-v num">${fmtK(v)}</span></div>`;
    box.innerHTML = `<div class="yt-bfly">
      <div class="yt-bhead"><span>← in the archive <b class="num">${fmtK(T.archived.tokens)}</b></span><span>in the window, events <b class="num">${fmtK(T.in_window.tokens)}</b> →</span></div>
      ${rows.slice(0, lim).map(r => {
        const priv = r.k === "private";
        const info = priv ? { color: PRIVATE_COLOR, alpha: 1, label: "Private (D-01): size only" } : typeInfo(r.k);
        const share = (r.a || 0) + (r.w || 0) > 0 ? (r.a || 0) / ((r.a || 0) + (r.w || 0)) : null;
        return `<div class="yt-brow" title="${esc(info.label)}: ${fmt(r.na)} archived events, ${fmt(r.nw)} in the window">
          <div class="yt-blabel">${swatchHTML({ color: info.color, alpha: info.alpha })}<span class="yt-bname">${esc(info.label)}</span><span class="co-muted co-small num">${share === null ? "" : fmtPct(share, 0) + " yeeted"}</span></div>
          <div class="yt-bars">${bar(r.a, info, "l")}${bar(r.w, info, "r")}</div></div>`;
      }).join("")}
      ${rows.length > 10 ? `<button type="button" class="yt-more" data-kinds>${S.kindOpen ? "Show the top 10 only" : `Show all ${rows.length} types`}</button>` : ""}
      <p class="co-small co-muted">${typeNote(T)}</p>
    </div>`;
    const kb = box.querySelector("[data-kinds]");
    if (kb) kb.onclick = () => { S.kindOpen = !S.kindOpen; renderTypes(); };
  }

  /* ---------------------------------------------------------------- the list */
  function filtered() {
    let rows = S.rows;
    if (S.role !== "all") rows = rows.filter(r => r.kind === "range" || (!r.private && r.role === S.role));
    if (S.q) { const q = S.q.toLowerCase(); rows = rows.filter(r => r.gist && r.gist.toLowerCase().includes(q)); }
    if (S.order === "size") rows = rows.slice().sort((a, b) => (b.tokens ?? -1) - (a.tokens ?? -1));
    return rows;
  }
  function rowHTML(r) {
    const on = sel.has(r.key);
    const size = r.tokens === null ? "size —" : `≈${fmt(Math.round(r.tokens))} tok`;
    const where = r.kind === "range" ? `L${r.from}–L${r.to}` : `L${r.from}`;
    const body = r.private ? `<div class="yt-gist priv">[private, ${r.tokens === null ? "size unknown" : "≈" + fmt(Math.round(r.tokens)) + " tokens"}]</div>`
      : r.kind === "range" ? `<div class="yt-gist co-muted">[archived] ${fmt(r.n)} turn(s), collapsed by Ferry: no gist per line${r.privateLines ? `; ${fmt(r.privateLines)} private` : ""}</div>`
      : r.gist ? `<div class="yt-gist">${esc(r.gist)}</div>` : `<div class="yt-gist co-muted">no gist in Ferry's index</div>`;
    return `<div class="yt-row${on ? " on" : ""}${r.private ? " private" : ""}" data-key="${esc(r.key)}">
      <button type="button" class="yt-pick" aria-pressed="${on}" aria-label="Select ${esc(where)}" data-pick>${on ? "✓" : ""}</button>
      <div class="yt-main">
        <div class="yt-meta"><span class="num">${esc(where)}</span>${r.role && !r.private ? ` · ${esc(r.role)}` : ""} · <span class="num">${size}</span>${r.ts !== null && r.ts !== undefined ? ` · <span class="num" title="the transcript record this line came from (line ${esc(r.seq)})">${esc(tUTC(r.ts, true))}</span>` : ""}${r.inArchive ? "" : ` · <span class="yt-warn">not found in the archive file</span>`}</div>
        ${body}
        <button type="button" class="yt-ptr" data-copy="${esc(r.fetch)}" title="Copy: ${esc(r.fetch)}"><code>${esc(shownCmd(r.fetch))}</code><span class="yt-cp">Copy</span></button>
      </div></div>`;
  }
  function renderList(resetPage = false) {
    const list = $("[data-list]"), more = $("[data-more]"), lnote = $("[data-listnote]");
    const r = S.aRes;
    if (!r || !r.ok) { list.innerHTML = `<div class="co-placeholder" style="min-height:120px">Archive lines: ${r ? failText(r) : "loading"}.</div>`; more.innerHTML = ""; return; }
    if (r.data.state === "not-yet-created") { list.innerHTML = `<div class="co-placeholder" style="min-height:120px">Ferry has not yeeted anything yet: there is nothing to fetch back.</div>`; more.innerHTML = ""; lnote.textContent = ""; return; }
    if (resetPage) { S.shown = PAGE; S.gShown = GROUP_PAGE; }
    if (S.order === "line" && !S.q && S.role === "all" && S.groups.length) { renderGroups(list, more, lnote); return; }
    const rows = filtered();
    const priv = S.rows.filter(x => x.private).length, tot = S.rows.reduce((s, x) => s + (x.tokens || 0), 0);
    lnote.innerHTML = `${numHTML(fmt(S.rows.length))} rows · ≈${numHTML(fmtK(tot))} tokens (estimates) · ${numHTML(fmt(priv))} private`;
    list.innerHTML = rows.length ? rows.slice(0, S.shown).map(rowHTML).join("")
      : `<div class="co-placeholder" style="min-height:90px">No archived line matches${S.q ? ` “${esc(S.q)}”` : ""}${S.role !== "all" ? ` with role ${esc(S.role)}` : ""}.</div>`;
    const left = rows.length - S.shown;
    const matched = S.rows.filter(x => x.ts !== null && x.ts !== undefined).length;
    more.innerHTML = (left > 0 ? `<button type="button" class="yt-more" data-showmore>Show ${Math.min(PAGE, left)} more (${fmt(left)} left)</button>` : (rows.length ? `<p class="co-small co-muted">All ${fmt(rows.length)} shown.</p>` : ""))
      + `<p class="co-small co-muted">Archive lines carry no time of their own. ${numHTML(fmt(matched))} of ${numHTML(fmt(S.rows.length))} were matched to the transcript record they came from by tool id, and show its time; plain-text lines have no tool id, so they cannot be matched. The lanes above weigh the transcript side.</p>`;
  }
  function groupHTML(g) {
    const keys = g.rows.map(r => r.key), nOn = keys.filter(k => sel.has(k)).length;
    const open = S.open.has(g.key);
    const when = g.t0 === null ? "time unknown" : `${esc(dateShort(g.t0))} ${esc(tUTC(g.t0).slice(0, 5))}–${esc(tUTC(g.t1).slice(0, 5))}Z`;
    const roles = Object.entries(g.roles).sort((a, b) => b[1] - a[1]).map(([r, n]) => `${esc(r)} ${fmt(n)}`).join(" · ");
    return `<div class="yt-row yt-grp${nOn ? " on" : ""}" data-g="${esc(g.key)}">
      <button type="button" class="yt-pick" aria-pressed="${nOn === keys.length ? "true" : nOn ? "mixed" : "false"}" aria-label="Select lines ${esc(g.from)} to ${esc(g.to)}" data-gpick>${nOn === keys.length ? "✓" : nOn ? "–" : ""}</button>
      <div class="yt-main">
        <div class="yt-meta"><span class="num">L${esc(g.from)}${g.to !== g.from ? "–L" + esc(g.to) : ""}</span> · <span class="num">${fmt(g.rows.length)} ${g.rows.length === 1 ? "line" : "lines"} · ≈${fmtK(g.tokens)} tok${g.unsized ? `, ${fmt(g.unsized)} unsized` : ""}</span> · <span class="num">${when}</span></div>
        <div class="yt-gist co-muted">${roles || "no roles"}${g.priv ? ` · <span class="priv">${fmt(g.priv)} private</span>` : ""}</div>
        <button type="button" class="yt-ptr" data-copy="${esc(g.fetch)}" title="Copy (the whole range): ${esc(g.fetch)}"><code>${esc(shownCmd(g.fetch))}</code><span class="yt-cp">Copy</span></button>
        <button type="button" class="yt-more yt-gopen" data-gopen aria-expanded="${open}">${open ? "Hide the lines" : `Show the ${fmt(g.rows.length)} lines`}</button>
        ${open ? `<div class="yt-glines">${g.rows.map(rowHTML).join("")}</div>` : ""}
      </div></div>`;
  }
  function renderGroups(list, more, lnote) {
    const priv = S.rows.filter(x => x.private).length, tot = S.rows.reduce((s, x) => s + (x.tokens || 0), 0);
    lnote.innerHTML = `${numHTML(fmt(S.rows.length))} lines in ${numHTML(fmt(S.groups.length))} groups · ≈${numHTML(fmtK(tot))} tokens (estimates) · ${numHTML(fmt(priv))} private`;
    list.innerHTML = S.groups.slice(0, S.gShown).map(groupHTML).join("");
    const left = S.groups.length - S.gShown;
    const matched = S.rows.filter(x => x.ts !== null && x.ts !== undefined).length;
    more.innerHTML = (left > 0 ? `<button type="button" class="yt-more" data-gmore>Show ${fmt(Math.min(GROUP_PAGE, left))} more groups (${fmt(left)} left)</button>` : "")
      + `<p class="co-small co-muted">A group is a run of consecutive lines whose source times are within ${fmtDur(GROUP_GAP_S)} (at most ${fmt(GROUP_MAX)} lines); its command fetches the whole run; Copy gives the exact command with Ferry's absolute path, folded here to "…/". ${numHTML(fmt(matched))} of ${numHTML(fmt(S.rows.length))} lines were matched to the transcript record they came from, by tool id; the rest carry no time. "Largest first" or a search lists single lines.</p>`;
  }
  function renderRoles() {
    const roles = [...new Set(S.rows.filter(r => r.role).map(r => r.role))].sort();
    $("[data-roles]").innerHTML = ["all", ...roles].map(r => `<button type="button" class="co-chip" data-role="${esc(r)}" aria-pressed="${S.role === r}">${r === "all" ? "All roles" : esc(r)}</button>`).join("");
  }
  el.addEventListener("click", async ev => {
    const b = ev.target.closest("button"); if (!b || !el.contains(b)) return;
    if (b.dataset.order) { S.order = b.dataset.order; el.querySelectorAll("[data-order]").forEach(x => x.setAttribute("aria-pressed", x === b)); renderList(true); }
    else if (b.dataset.role !== undefined && b.hasAttribute("data-role")) { S.role = b.dataset.role; renderRoles(); renderList(true); }
    else if (b.hasAttribute("data-showmore")) { S.shown += PAGE; renderList(); }
    else if (b.hasAttribute("data-gmore")) { S.gShown += GROUP_PAGE; renderList(); }
    else if (b.hasAttribute("data-gopen")) { const k = b.closest(".yt-grp").dataset.g; if (S.open.has(k)) S.open.delete(k); else S.open.add(k); renderList(); }
    else if (b.hasAttribute("data-gpick")) {
      const g = S.groups.find(x => x.key === b.closest(".yt-grp").dataset.g); if (!g) return;
      const all = g.rows.every(r => sel.has(r.key));
      for (const r of g.rows) { if (all) sel.remove(r.key); else if (!sel.has(r.key)) sel.toggle(r.key, r); }
      renderList();
    }
    else if (b.hasAttribute("data-pick")) {
      const row = b.closest(".yt-row"), key = row.dataset.key, item = S.rows.find(r => r.key === key);
      if (!item) return;
      const on = sel.toggle(key, item);
      row.classList.toggle("on", on); b.setAttribute("aria-pressed", on); b.textContent = on ? "✓" : "";
    }
    else if (b.dataset.copy !== undefined && b.hasAttribute("data-copy")) {
      const ok = await copyText(b.dataset.copy), cp = b.querySelector(".yt-cp");
      if (cp) { cp.textContent = ok ? "Copied" : "Copy failed"; setTimeout(() => { cp.textContent = "Copy"; }, 1600); }
    }
    else if (b.hasAttribute("data-yoink")) openProposal();
    else if (b.hasAttribute("data-clear")) { sel.clear(); renderList(); }
  });
  let qT = 0;
  $("[data-q]").addEventListener("input", ev => { clearTimeout(qT); qT = setTimeout(() => { S.q = ev.target.value.trim(); renderList(true); }, 150); });

  /* ---------------------------------------------------------------- propose */
  const headroom = () => {
    const W = S.wRes && S.wRes.ok ? S.wRes.data : null;
    return W ? { context: num(pick(W, "latest_reading.ctx", null)), window: num(W.declared_window), trigger: num(pick(W, "setpoints.trigger", null)) } : null;
  };
  const NEVER = `<p class="co-small co-muted">She fetches with <code>ferry-fetch</code> today, at the path Ferry's own framing gives her.</p>${NEVER_ACTS_HTML}`;
  function openProposal() {
    if (!sel.size) return;
    const text = composeArchiveYoink(sel.items(), { headroom: headroom(), cmd: (S.A && pick(S.A, "fetch_cmd.cmd", null)) || "ferry-fetch" });
    const d = api.openSheet({ title: `Propose yoink (${sel.size})`, html: `<div class="yt-sheet">
        <textarea readonly rows="12" aria-label="Proposed message to the mind">${esc(text)}</textarea>
        <div class="co-row"><button type="button" data-ycopy>Copy</button><span class="co-small co-muted" data-ystatus></span></div>${NEVER}</div>` });
    const cb = d && d.querySelector("[data-ycopy]");
    if (cb) cb.onclick = async () => { d.querySelector("[data-ystatus]").textContent = (await copyText(text)) ? "Copied." : "Copy failed: select the text and copy it by hand."; };
  }
  function renderPropose() {
    const box = $("[data-propose]"), n = sel.size;
    box.hidden = n === 0;
    if (!n) return;
    const items = sel.items(), tot = items.reduce((s, x) => s + (x.tokens || 0), 0);
    const h = headroom();
    let hl = "";
    if (h && h.context !== null && h.window) {
      const after = h.context + tot, over = h.trigger && after >= h.trigger;
      hl = ` → she'd be at ≈${fmtK(after)} (${fmtPct(after / h.window, 0)})${over ? ` <span class="yt-warn">over Ferry's trigger (${fmtK(h.trigger)})</span>` : ""}`;
    }
    $("[data-pcount]").innerHTML = `${numHTML(fmt(n))} selected · ≈${numHTML(fmtK(tot))} tokens${hl}`;
    $("[data-yoink]").textContent = `Propose yoink (${n})`;
  }
  sel.subscribe(renderPropose);

  /* ---------------------------------------------------------------- load */
  async function load() {
    const [aRes, eRes, wRes] = await Promise.all([api.get("api/v1/archive"), api.get("api/v1/events"), api.get("api/v1/window")]);
    S.aRes = aRes; S.eRes = eRes; S.wRes = wRes;
    S.A = aRes.ok ? aRes.data : null;
    const cut = S.A ? num(pick(S.A, "transcript.archive_cut_seq", null)) : null;
    const evSig = eRes.ok ? `${pick(eRes.data, "source.mtime", "")}|${pick(eRes.data, "source.bytes", "")}|${cut}|${wRes.ok ? pick(wRes.data, "latest_reading.seq", "") : "x"}` : "x" + eRes.kind;
    const changedE = evSig !== S.evSig;
    if (changedE) { S.E = prepEvents(eRes, cut, wRes); S.evSig = evSig; }
    const sig = S.A ? JSON.stringify(arr(S.A.files).map(f => [f.name, f.mtime, f.lines])) + "|" + pick(S.A, "index.mtime", "") : "x" + aRes.kind;
    const changedA = sig !== S.sig;
    if (changedA) {
      S.sig = sig;
      S.rows = S.A ? buildRows(S.A) : [];
      S.groups = buildGroups(S.rows, (S.A && pick(S.A, "fetch_cmd.cmd", null)) || "ferry-fetch");
      // drop selections whose pointer no longer exists
      const keys = new Set(S.rows.map(r => r.key));
      sel.ids().forEach(k => { if (!keys.has(k)) sel.remove(k); });
      renderRoles(); renderList(); renderTypes();
    }
    renderHead();
    if (changedA || changedE) renderTime();
    renderPropose();
  }
  load();
  const stopW = observeWidth(timeBox, () => { if (api.isActive()) renderTime(); });
  return {
    refresh: load,
    resize: renderTime,
    shown: renderTime,
    unmount() { stopW(); },
  };
}
