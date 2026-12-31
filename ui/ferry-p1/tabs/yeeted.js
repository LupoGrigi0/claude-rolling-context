// tabs/yeeted.js — "What did she forget?" (v0.4)
// What the window holds vs what Ferry's archive holds:
//   0. the headline as ONE graphic: a single bar split by type, the archive on the left and the window on
//      the right, mirrored around Ferry's cut (the by-type data, aggregated), labelled with the totals;
//   1. the MEMORY STRIP: the whole conversation since the compaction boundary as one horizontal bar,
//      oldest left, each piece as wide as the room it took, coloured by where it lives NOW (in her window /
//      yeeted to the archive / private, size only). Tap a stretch: its archive group and the exact fetch
//      pointer (or "Open on Events" for a window stretch). Pinch / two-finger drag / wheel zooms it.
//   2. by type: the butterfly (archive to the left, window to the right), under a twisty;
//   3. the archive, grouped, under a twisty (closed on a phone): Ferry's gist per line, "[private, N tokens]"
//      for D-01 lines, the EXACT ferry-fetch pointer per row (tap to copy), select -> Propose yoink.
// Data: /api/v1/archive (summary, entries, transcript split at the archive cut), /api/v1/events (order and
//       size of every event, for the strip), /api/v1/window (Now's sizes for the window side, headroom).
// Second witness: the archive summary's transcript totals and the event list are derived separately on the
// server; this tab recounts one from the other and prints whether they agree.
// Privacy (D-01): no transcript or archive content is fetched. Gists are Ferry's 80-char index lines and are
// shown only for non-private lines; private events are size only on the strip (no type, no time); the yoink
// message carries pointers and sizes only.
import { say, sayHTML, sayEl,
  esc, fmt, fmtK, fmtPct, fmtDur, tUTC, numHTML,
  typeInfo, FERRY_COLOR, PRIVATE_COLOR,
  svgEl, createSVG, scaleLinear, createTooltip, observeWidth, createLabelPlacer, zoomPan, textW,
  createSelection, swatchHTML, copyText, pick, arr, Explain, eventTipHTML, weights,
  composeArchiveYoink, NEVER_ACTS_HTML, failureHTML, privDefHTML, privCountHTML, curationSplitHTML,
} from "../common.js";

export const id = "yeeted";
export const label = "Yeeted";
export const group = "CAPACITY";
export const question = "What did {sub} forget?";
export const explain = "When {pos} mind gets full, Ferry moves the oldest part onto a shelf and leaves {obj} a one-line note for each piece, so {sub} can fetch any of it back.";

const PAGE = 60;
const GROUP_GAP_S = 3600;               // archive lines whose source times are an hour apart start a new group
const GROUP_MAX = 60;                   // and a group never holds more than this many lines
const GROUP_PAGE = 20;
const EV_FIELDS = "seq,ts,type,speaker,tokens,provenance,private,synthetic,ctx_before,ctx_after,reading,dur_s,gap_before_s,note";
// where a piece of the conversation lives NOW: the strip's three colours (the headline bar is by type)
const WHERE = {
  archive: { label: "Yeeted to the archive", tail: "{sub} {has|have} only Ferry's one-line note for it", color: FERRY_COLOR },
  window: { label: "In {pos} window", tail: "{sub} {has|have} it in full", color: "var(--window)" },
  private: { label: "Private", tail: "size only", color: PRIVATE_COLOR },
};

const num = v => (v === null || v === undefined || v === "" || !isFinite(+v) ? null : +v);
const failText = r => r.kind === "not-found" ? "not served by this server yet"
  : r.kind === "unreachable" ? "the server is unreachable" : r.kind === "timeout" ? "the server did not answer in time"
  : r.kind === "schema" ? `this page's server speaks ${esc(r.schema || "an unknown schema")}, this page expects ferry-observatory.v3`
  : `failed (${esc(r.kind)}${r.status ? " " + r.status : ""})`;
const dayLabel = t => { const d = new Date(t * 1000); return `${String(d.getUTCMonth() + 1).padStart(2, "0")}/${String(d.getUTCDate()).padStart(2, "0")}`; };
const dateShort = t => { const d = new Date(t * 1000); return `${d.getUTCDate()} ${"Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")[d.getUTCMonth()]}`; };
const whenShort = t => `${dateShort(t)} ${tUTC(t).slice(0, 5)}Z`;

/* ------------------------------------------------------------------ data */

/** The strip's data: every weighed, non-synthetic event in order, laid end to end by size.
 *  The window side takes Now's sizes (/window layers), the archive side the event sizes, so the strip's
 *  two colours add up to the archive summary's transcript split (checked: the second witness). */
function prepStrip(evRes, cut, wRes) {
  if (!evRes || !evRes.ok) return null;
  const d = evRes.data;
  const wl = new Map();
  if (wRes && wRes.ok) for (const l of arr(wRes.data.layers)) if (l.seq !== null && l.seq !== undefined) wl.set(l.seq, l);
  const all = arr(d.events).filter(e => !e.synthetic && num(e.tokens) !== null).sort((a, b) => a.i - b.i);
  const evs = [], days = [];
  const witness = { archive: { n: 0, tokens: 0 }, window: { n: 0, tokens: 0 } };
  let x = 0, lastDay = null, cutX = null;
  for (const e of all) {
    const side = cut !== null && e.seq !== null && e.seq !== undefined && e.seq <= cut ? "archive" : "window";
    const l = side === "window" ? wl.get(e.seq) : null;
    const tok = Math.max(0, l && num(l.tokens) !== null ? +l.tokens : +e.tokens);
    witness[side].n++; witness[side].tokens += tok;
    if (side === "window" && cutX === null) cutX = x;
    const ts = e.private ? null : num(e.ts);                  // private: no time (D-01)
    if (ts !== null) { const day = Math.floor(ts / 86400); if (day !== lastDay) { days.push({ x, t: ts }); lastDay = day; } }
    evs.push({ e, side, cls: e.private ? "private" : side, tok, x0: x, x1: x + tok, g: null, exact: false });
    x += tok;
  }
  if (cutX === null && witness.archive.n) cutX = x;           // everything is archived
  if (!witness.archive.n) cutX = null;                        // nothing is: no cut to draw
  return { evs, days, total: x, cutX, witness, source: pick(d, "source.state", null) };
}

// Whose Ferry's curations are is the server's to say (curation_counts, ownership): one count, the same on every tab.
const lastLanded = A => num(pick(A, "curation_counts.last_landed_t", null));
const ownerUnknown = A => pick(A, "ownership.state", null) === "could-not-tell";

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
    if (brk) { g = { key: "g:" + r.file + "#" + r.from, file: r.file, from: r.from, to: r.from, rows: [], t0: null, t1: null, tokens: 0, unsized: 0, priv: 0, roles: {}, seqLo: null }; groups.push(g); }
    g.to = r.from; g.rows.push(r);
    if (r.tokens === null) g.unsized++; else g.tokens += r.tokens;
    if (r.private) g.priv++; else if (r.role) g.roles[r.role] = (g.roles[r.role] || 0) + 1;
    if (r.ts !== null && r.ts !== undefined) { g.t0 = g.t0 === null ? r.ts : Math.min(g.t0, r.ts); g.t1 = g.t1 === null ? r.ts : Math.max(g.t1, r.ts); lastT = r.ts; }
    if (r.seq !== null) g.seqLo = g.seqLo === null ? r.seq : Math.min(g.seqLo, r.seq);
  }
  for (const x of groups) {
    const ptr = x.from === x.to ? `${x.file}#L${x.from}` : `${x.file}#L${x.from}-L${x.to}`;
    x.pointer = ptr; x.fetch = `${cmd} '${ptr}'`;
  }
  return groups;
}

/** Tie each archived event on the strip to an archive group. Exact when one of the group's lines was
 *  matched to this transcript record by tool id; otherwise the group whose matched records come just
 *  before it (archive order = transcript order), labelled as the nearest, never as a match. */
function linkGroups(strip, groups) {
  const exact = new Map();
  for (const g of groups) { g.ev = null; for (const r of g.rows) if (r.seq !== null && !exact.has(r.seq)) exact.set(r.seq, g); }
  const spans = groups.filter(g => g.seqLo !== null).sort((a, b) => a.seqLo - b.seqLo);
  for (const v of strip.evs) {
    v.g = null; v.exact = false;
    if (v.side !== "archive" || v.e.seq === null || v.e.seq === undefined || !spans.length) continue;
    const s = v.e.seq;
    if (exact.has(s)) { v.g = exact.get(s); v.exact = true; }
    else {
      let lo = 0, hi = spans.length - 1, k = 0;
      while (lo <= hi) { const m = (lo + hi) >> 1; if (spans[m].seqLo <= s) { k = m; lo = m + 1; } else hi = m - 1; }
      v.g = spans[k];
    }
    const r = v.g.ev || (v.g.ev = { x0: v.x0, x1: v.x1, n: 0, i0: v.e.i, i1: v.e.i });
    r.x0 = Math.min(r.x0, v.x0); r.x1 = Math.max(r.x1, v.x1); r.n++; r.i0 = Math.min(r.i0, v.e.i); r.i1 = Math.max(r.i1, v.e.i);
  }
  // runs: consecutive events of one colour (and, in the archive, one group)
  const runs = [];
  strip.evs.forEach((v, k) => {
    const key = v.cls + "|" + (v.side === "archive" && v.g ? v.g.key : "");
    const last = runs[runs.length - 1];
    if (last && last.key === key) { last.x1 = v.x1; last.k1 = k; last.tok += v.tok; }
    else runs.push({ key, cls: v.cls, side: v.side, g: v.g, x0: v.x0, x1: v.x1, k0: k, k1: k, tok: v.tok });
  });
  strip.runs = runs;
}

/** shown form of a fetch command: the directory folded to "…/" (Copy and the tooltip carry the exact, absolute command) */
const shownCmd = c => String(c || "").replace(/^\/\S*\/(bin\/ferry-fetch)/, "…/$1");
const ptrHTML = (fetch, title) => `<button type="button" class="yt-ptr" data-copy="${esc(fetch)}" title="${esc(title)}: ${esc(fetch)}"><code>${esc(shownCmd(fetch))}</code><span class="yt-cp">Copy</span></button>`;

/* ------------------------------------------------------------------ mount */

export function mount(el, api) {
  el.classList.add("yt");
  el.innerHTML = `
    <div class="yt-head" data-head><div class="co-placeholder" style="min-height:80px">Loading the archive…</div></div>
    <div data-witwarn></div>
    <section class="yt-sec yt-stripsec" data-stripsec>
      <div class="yt-sechead"><h3>The memory strip</h3><span class="co-small co-muted">everything since the compaction boundary, oldest left · each piece as wide as the room it took</span></div>
      <div data-sexplain></div>
      <div class="co-chart yt-strip" data-strip></div>
      <div class="yt-zoomrow"><span class="co-small co-muted" data-zoomtxt></span><button type="button" data-fit>Fit all</button></div>
      <div class="yt-legend" data-slegend></div>
      <div class="yt-card" data-card aria-live="polite"></div>
    </section>
    <div data-tw="types"></div>
    <div data-tw="list"></div>
    <div data-tw="check"></div>
    <div class="yt-propose" data-propose hidden>
      <div class="co-row">
        <button type="button" data-yoink>Propose yoink</button>
        <button type="button" data-clear>Clear</button>
        <span class="co-small yt-pcount" data-pcount></span>
      </div>
    </div>`;
  const $ = s => el.querySelector(s);
  $("[data-sexplain]").appendChild(Explain.node("Read it left to right like the story of your time together. Grey is what {sub} still {holds|hold} in full. Pink is what Ferry put on the shelf: for those pieces {sub} {keeps|keep} only a one-line note, and has to fetch the rest back. Tap any piece to see where it lives."));

  // twisties (v0.4 §9.4): secondary sections, remembered per tab; the archive list is closed on a phone
  const tw = {
    types: api.twisty({ id: "by-type", title: "By type", open: true, openPhone: true }),   // L-07: the Tufte-worthy one; open on phone too (fix round)
    list: api.twisty({ id: "archive-list", title: "The archive, line by line", open: true, openPhone: false }),
    check: api.twisty({ id: "checked", title: "How these numbers were checked", open: false, openPhone: false }),
  };
  for (const [k, t] of Object.entries(tw)) { const slot = el.querySelector(`[data-tw="${k}"]`); slot.replaceWith(t.el); t.el.classList.add("yt-tw"); }
  for (const t of Object.values(tw)) t.summary.insertAdjacentHTML("beforeend", `<span class="co-tw-aside"></span>`);
  const aside = (k, html) => { tw[k].summary.querySelector(".co-tw-aside").innerHTML = html; };
  tw.types.body.innerHTML = `<div data-types></div>`;
  tw.list.body.innerHTML = `
      <p class="co-small co-muted yt-listnote" data-listnote></p>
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
      <div data-apart></div>`;
  tw.check.body.innerHTML = `<div data-witness class="yt-witness"></div>`;

  const stripBox = $("[data-strip]");
  const tip = createTooltip(stripBox);
  const chart = createSVG(stripBox, { height: 130, label: "The memory strip: the whole conversation since the boundary, coloured by where each piece lives now" });
  // Picking is geometric (hitStrip, from the pointer's x), so the handlers sit on the strip's box, not on
  // the SVG nodes that are rebuilt on every gesture frame. v0.4 integration: the stale-finger bug this tab
  // first worked around with a never-redrawn overlay is fixed in common.gestures() for every chart.
  const hitEl = stripBox;
  const headTip = { t: null };
  const sel = createSelection();
  const S = { A: null, strip: null, rows: [], groups: [], open: new Set(), gShown: GROUP_PAGE, order: "line", role: "all", q: "", shown: PAGE, sig: null, evSig: null,
              aRes: null, eRes: null, wRes: null, kindOpen: null, dom: null, pickI: null, geo: null, focusI: null };

  /* ---------------------------------------------------------------- headline: one bar */
  function typeRows(T) {
    const a = (T.archived && T.archived.by_type) || {}, w = (T.in_window && T.in_window.by_type) || {};
    const keys = [...new Set([...Object.keys(a), ...Object.keys(w)])];
    return keys.map(k => ({ k, a: num(pick(a, k + ".tokens", 0)), w: num(pick(w, k + ".tokens", 0)),
                            na: pick(a, k + ".n", 0), nw: pick(w, k + ".n", 0) }))
      .sort((x, y) => ((y.a || 0) + (y.w || 0)) - ((x.a || 0) + (x.w || 0)));
  }
  const infoOf = k => k === "private" ? { color: PRIVATE_COLOR, alpha: 1, label: "Private: size only" } : typeInfo(k);

  function renderHead() {
    const head = $("[data-head]");
    const r = S.aRes;
    if (!r || !r.ok) {
      head.innerHTML = `<div class="co-placeholder" style="min-height:120px"><b>The archive summary is ${r ? failText(r) : "not loaded"}.</b><span>Nothing is drawn rather than drawing an empty archive.</span></div>`;
      return;
    }
    const A = r.data, T = A.transcript || {};
    const ar = T.archived || null, iw = T.in_window || null, Wc = T.window || null;
    const cc = A.curation_counts || null, idx = A.index || {}, own = A.ownership || {};
    let sub = "";
    if (A.state === "not-yet-created") sub = `<b>Ferry has not yeeted anything yet.</b> Nothing is in the archive; ${sayHTML("everything is still in {pos} window.")}`;
    else if (A.state === "unreadable") sub = `<span class="yt-warn">Ferry's archive directory exists but could not be read.</span>`;
    else {
      const n = cc && cc.state === "ok" ? cc.landed : null, t = lastLanded(A);
      sub = n === null ? "How often Ferry has yeeted could not be counted (metrics.csv could not be read). "
        : `Ferry has yeeted ${sayHTML("from {pos} window")} <span data-yeeted-n="${esc(n)}">${n === 1 ? "once" : numHTML(fmt(n)) + " times"}</span>${t !== null ? ` (last ${esc(tUTC(t, true))})` : ""}. `;
      if (cc && (cc.helpers || cc.unclear || cc.never_landed)) sub += `<span class="co-muted" data-cursplit>Ferry's curations: ${curationSplitHTML(cc)}.</span> `;
      if (ownerUnknown(A)) sub += `<b class="yt-warn" data-owner-unknown>${sayHTML("Could not tell which of Ferry's curations is {pos} own")}, so no notes are shown.</b> <span class="co-muted">${esc(own.why || "")}</span>`;
      else if (idx.state === "ok" && own.notes_in_window === false) sub += own.notes_of === null || own.notes_of === undefined ? "" : cc && cc.waiting
        ? sayHTML("Ferry has just prepared the notes below; they reach {pos} window with the next request, and until then it holds the pages themselves.")
        : sayHTML("The notes below are not in {pos} window now (a compaction, or a curation that never took effect); what they point to is still in the archive.");
      else if (idx.state === "ok") sub += `${sayHTML("In its place {sub} {keeps|keep}")} <span data-notes-n="${esc(S.rows.length)}">${numHTML(fmt(S.rows.length))}</span> one-line notes, ≈${numHTML(fmtK(idx.prefix_tokens_estimate))} tokens, ${sayHTML("carried in {pos} window by Ferry.")}`;
      else sub += `Ferry's index is ${esc(idx.state || "unknown")}: ${sayHTML("the notes {sub} {keeps|keep} cannot be read here.")}`;
    }
    const measured = Wc && Wc.latest_reading !== null && Wc.latest_reading !== undefined
      ? `<p class="co-small co-muted yt-measured">${sayHTML("{Pos} window measures")} ${numHTML(fmt(Wc.latest_reading))} tokens now (measured): these events ${numHTML(fmtK(Wc.events_tokens))} + the frame ≈${numHTML(fmtK(Wc.frame_tokens_estimate))} + Ferry's notes ≈${numHTML(fmtK(Wc.ferry_index_tokens_estimate))} + attachments ${numHTML(fmtK(Wc.harness_attachments_tokens))}, as on Now.${ar && ar.n ? ` The archive side: ${numHTML(fmt(ar.n))} events, ${ar.first_ts ? esc(whenShort(ar.first_ts)) : "—"} → ${ar.last_ts ? esc(whenShort(ar.last_ts)) : "—"}.` : ""}</p>` : "";
    if (!ar || !iw) {
      head.innerHTML = `<div class="co-placeholder" style="min-height:90px"><b>The by-type split is not available</b><span>(no transcript side in the archive summary: is the server reading ${sayHTML("{pos} transcript")}?)</span></div><p class="yt-sub">${sub}</p>`;
      return;
    }
    // v0.4 fix round (goldfish #2): ONE window number. The right side is her MEASURED window, the same
    // reading as the title bar, Now and Events: the events in it by type, plus the rest of the window
    // (the frame, Ferry's notes, attachments) as one hatched piece. Without a reading it falls back to
    // the events alone and says so.
    const rdg = Wc && Wc.latest_reading !== null && Wc.latest_reading !== undefined ? +Wc.latest_reading : null;
    const evIn = iw.tokens || 0, rest = rdg !== null ? Math.max(0, rdg - evIn) : 0;
    const winTot = rdg !== null ? Math.max(rdg, evIn) : evIn;
    const rows = typeRows(T), tot = (ar.tokens || 0) + winTot;
    if (!(tot > 0)) { head.innerHTML = `<div class="co-placeholder" style="min-height:90px">No weighed events since the compaction boundary.</div><p class="yt-sub">${sub}</p>`; return; }
    const share = (ar.tokens || 0) / tot;
    const restSeg = rest > 0 ? `<i class="yt-split-rest" data-rest style="flex-basis:${(100 * rest / tot).toFixed(3)}%" title="${esc(`${say("the rest of {pos} window")}: the frame, Ferry's notes and attachments, ${fmt(Math.round(rest))} tokens`)}"></i>` : "";
    const seg = (r, side) => {
      const v = side === "a" ? r.a : r.w; if (!(v > 0)) return "";
      const info = infoOf(r.k);
      return `<i data-k="${esc(r.k)}" data-s="${side}" style="flex-basis:${(100 * v / tot).toFixed(3)}%;background:${info.color};opacity:${info.alpha}"></i>`;
    };
    // mirrored around the cut: the biggest types sit next to it on both sides, so one type reads as one pair
    const left = rows.slice().reverse().map(r => seg(r, "a")).join(""), right = rows.map(r => seg(r, "w")).join("");
    const top = rows.slice(0, 5);
    const since = S.strip && S.strip.days.length ? dayLabel(S.strip.days[0].t) : null;
    head.innerHTML = `
      <div class="yt-split">
        <div class="yt-split-top">
          <span><span class="yt-dot" style="background:${WHERE.archive.color}"></span>← yeeted to the archive <b class="num">${fmtK(ar.tokens)}</b></span>
          <span>${esc(say(rdg !== null ? "in {pos} window now" : "in {pos} window, events"))} <b class="num">${fmtK(winTot)}</b> →<span class="yt-dot r" style="background:${WHERE.window.color}"></span></span>
        </div>
        <div class="yt-split-bar" data-split role="img" aria-label="${esc(`${fmtK(ar.tokens)} tokens yeeted to the archive, ${fmtK(winTot)} ${say("in {pos} window")}${rdg !== null ? " (measured)" : " (events only)"}, split by type`)}">${left}${right}${restSeg}<b class="yt-split-cut" style="left:${(100 * share).toFixed(3)}%"></b></div>
        <div class="yt-split-under"><span style="flex-basis:${(100 * share).toFixed(3)}%;background:${WHERE.archive.color}"></span><span style="flex-basis:${(100 * (1 - share)).toFixed(3)}%;background:${WHERE.window.color}"></span></div>
        <p class="yt-headline"><b class="num">${fmtPct(share, 0)}</b> by size: ${numHTML(fmtK(ar.tokens))} yeeted to Ferry's shelf, against ${rdg !== null ? `the ${numHTML(fmt(rdg))} tokens ${sayHTML("in {pos} window")} now (the same reading as Now)` : `${numHTML(fmtK(evIn))} of events ${sayHTML("in {pos} window")} (no window reading, so the frame, notes and attachments are left out)`}.${rest > 0 ? ` <span class="co-muted">The hatched end is the rest of the window: the frame, Ferry's notes and attachments, ${numHTML(fmtK(rest))}.</span>` : ""}</p>
        <div class="yt-legend yt-hlegend" data-hlegend>${top.map(r => { const i = infoOf(r.k); return `<span class="li yt-hli" data-hk="${esc(r.k)}">${swatchHTML({ color: i.color, alpha: i.alpha })}${esc(i.label)}</span>`; }).join("")}${rows.length > top.length ? `<span class="li co-muted">+ ${fmt(rows.length - top.length)} more types under “By type”</span>` : ""}</div>
      </div>
      <p class="yt-sub">${sub}</p>`;
    S.measuredHTML = measured;
    const bar = head.querySelector("[data-split]");
    headTip.t = createTooltip(head.querySelector(".yt-split"));
    headTip.rows = rows;
    bar.addEventListener("pointerleave", ev => { if (ev.pointerType === "mouse") { headTip.on = false; hlType(null); headTip.t.hide(); } });
  }
  // headline hover / tap: one type lit on both sides, its numbers in the shared tooltip
  function hlType(k) {
    const bar = $("[data-split]"); if (!bar) return;
    bar.classList.toggle("hl", !!k);
    bar.querySelectorAll("i[data-k]").forEach(s => s.classList.toggle("hl", s.dataset.k === k));
    el.querySelectorAll("[data-hk]").forEach(b => b.classList.toggle("on", b.dataset.hk === k));
  }
  function headTipHTML(k) {
    const r = (headTip.rows || []).find(x => x.k === k); if (!r) return "";
    const i = infoOf(k), t = (r.a || 0) + (r.w || 0);
    return `<div style="display:flex;align-items:center;gap:4px">${swatchHTML({ color: i.color, alpha: i.alpha })}<b>${esc(i.label)}</b></div>
      <div class="num">yeeted ${fmt(Math.round(r.a || 0))} tokens · ${fmt(r.na)} events</div>
      <div class="num">${esc(say("in {pos} window"))} ${fmt(Math.round(r.w || 0))} tokens · ${fmt(r.nw)} events</div>
      <div class="num co-muted">${t > 0 ? fmtPct((r.a || 0) / t, 0) + " of this type was yeeted" : ""}</div>`;
  }
  el.addEventListener("pointermove", ev => {
    const s = ev.target.closest && ev.target.closest("[data-split] i[data-k]");
    if (!s || !headTip.t) { if (headTip.on) { headTip.on = false; hlType(null); headTip.t && headTip.t.hide(); } return; }
    headTip.on = true; hlType(s.dataset.k); headTip.t.show(headTipHTML(s.dataset.k), ev.clientX, ev.clientY);
  });
  el.addEventListener("pointerdown", ev => {   // a tap on the bar (touch) shows the same
    const s = ev.target.closest && ev.target.closest("[data-split] i[data-k]");
    if (s && headTip.t) { headTip.on = true; hlType(s.dataset.k); headTip.t.show(headTipHTML(s.dataset.k), ev.clientX, ev.clientY); }
    else if (headTip.on && !(ev.target.closest && ev.target.closest("[data-hk]"))) { headTip.on = false; hlType(null); headTip.t && headTip.t.hide(); }
  });

  /* ---------------------------------------------------------------- the memory strip */
  const PL = 2, PR = 2;
  function geometry() {
    const w = weights();
    const BAR = Math.round(w.strip * 2), TOP = 26, AXH = 42;
    return { BAR, TOP, AXH, H: TOP + BAR + AXH, y0: TOP, y1: TOP + BAR, w };
  }
  function dom() { const t = S.strip ? S.strip.total : 1; return S.dom || [0, Math.max(1, t)]; }
  function renderStrip() {
    const G = geometry();
    chart.resize(G.H); chart.clear(); tip.hide();
    const { svg, width: Wd } = chart;
    const zt = $("[data-zoomtxt]"), fit = $("[data-fit]");
    const say = (t) => { svgEl("text", { x: Wd / 2, y: G.H / 2, "text-anchor": "middle", class: "co-axislabel", text: t }, svg); zt.textContent = ""; fit.hidden = true; S.geo = null; };
    const er = S.eRes;
    if (!er) { say("Loading…"); return; }
    if (!er.ok) { stripBox.dataset.fail = "1"; say(`Event list: ${er.kind === "not-found" ? "not served by this server" : er.kind}. Nothing is drawn.`); return; }
    if (S.cutUnknown) { say("Where each piece lives is unknown: the archive cut could not be read. Nothing is drawn."); return; }
    if (!S.strip || !(S.strip.total > 0)) { say("No weighed events since the compaction boundary."); return; }
    delete stripBox.dataset.fail;
    const st = S.strip, [d0, d1] = dom();
    const sx = scaleLinear([d0, d1], [PL, Wd - PR]);
    S.geo = { sx, G, Wd };
    const { y0, y1, BAR, w } = G;
    // the whole strip's extent, so a zoomed view still shows where "empty" is not data
    svgEl("rect", { x: PL, y: y0, width: Wd - PL - PR, height: BAR, style: { fill: "var(--surface-2)" } }, svg);
    const g = svgEl("g", {}, svg);
    const rect = (p0, p1, cls) => {
      const inset = cls === "private" ? BAR * 0.22 : 0;           // private: a shorter bar (shape, not only colour)
      svgEl("rect", { x: p0, y: y0 + inset, width: Math.max(1, p1 - p0), height: BAR - 2 * inset, class: "yt-s-" + cls, style: { fill: WHERE[cls].color } }, g);
    };
    // runs narrower than a pixel and a half are pooled; a pool takes the colour that holds most of its tokens
    let pool = null;
    const flush = () => { if (!pool) return; const cls = Object.entries(pool.tok).sort((a, b) => b[1] - a[1])[0][0]; rect(pool.p0, pool.p1, cls); pool = null; };
    const visible = [];
    for (const r of st.runs) {
      if (r.x1 <= d0 || r.x0 >= d1) continue;
      const p0 = Math.max(PL, sx(r.x0)), p1 = Math.min(Wd - PR, sx(r.x1));
      visible.push({ r, p0, p1 });
      if (p1 - p0 >= 1.5) { flush(); rect(p0, p1, r.cls); continue; }
      if (!pool) pool = { p0, p1, tok: {} };
      pool.p1 = p1; pool.tok[r.cls] = (pool.tok[r.cls] || 0) + Math.min(r.x1, d1) - Math.max(r.x0, d0);
      if (pool.p1 - pool.p0 >= 1.5) flush();
    }
    flush();
    // archive groups: a hairline of background between two groups, where there is room to see it
    let lastSep = -1e9;
    for (let k = 1; k < visible.length; k++) {
      const a = visible[k - 1].r, b = visible[k].r;
      if (a.side === "archive" && b.side === "archive" && a.g && b.g && a.g !== b.g) {
        const px = visible[k].p0;
        if (px - lastSep >= 6) { svgEl("line", { x1: px, x2: px, y1: y0, y2: y1, "stroke-width": 1.5, style: { stroke: "var(--bg)" } }, g); lastSep = px; }
      }
    }
    // Ferry's cut, and the top row's words
    const place = createLabelPlacer({ x0: PL, x1: Wd - PR, rows: 1, gap: 10 });
    const curT = lastLanded(S.A);
    if (st.cutX !== null && st.cutX >= d0 && st.cutX <= d1) {
      const cx = sx(st.cutX);
      svgEl("line", { x1: cx, x2: cx, y1: y0 - 8, y2: y1 + 6, "stroke-width": w.seam, style: { stroke: "var(--ink)" } }, svg);
      const txt = `Ferry's cut${curT !== null ? " · " + dayLabel(curT) + " " + tUTC(curT).slice(0, 5) + "Z" : ""}`;
      const p = place(cx, txt);
      if (p) svgEl("text", { x: p.x, y: y0 - 11, "text-anchor": p.anchor, class: "co-marklabel yt-cutlabel", text: txt }, svg);
    }
    if (d0 <= 0) { const p = place(PL + textW("← oldest") / 2, "← oldest"); if (p) svgEl("text", { x: PL, y: y0 - 11, class: "co-tick", text: "← oldest" }, svg); }
    if (d1 >= st.total) { const p = place(Wd - PR - textW("now →") / 2, "now →"); if (p) svgEl("text", { x: Wd - PR, y: y0 - 11, "text-anchor": "end", class: "co-tick", text: "now →" }, svg); }
    // the date row: the first event of each UTC day (private events carry no time, so none sits under them)
    const ax = svgEl("g", {}, svg);
    svgEl("line", { x1: PL, x2: Wd - PR, y1: y1 + 0.5, y2: y1 + 0.5, class: "co-axis" }, ax);
    const dp = createLabelPlacer({ x0: PL, x1: Wd - PR, rows: 2, gap: 8 });
    let shown = 0;
    for (const dmk of st.days) {
      if (dmk.x < d0 || dmk.x > d1) continue;
      const px = sx(dmk.x), txt = dayLabel(dmk.t);
      const p = dp(px, txt); if (!p) continue;
      svgEl("line", { x1: px, x2: px, y1: y1, y2: y1 + 5 + p.row * 14, class: "co-axis" }, ax);
      svgEl("text", { x: p.x, y: y1 + 17 + p.row * 14, "text-anchor": p.anchor, class: "co-tick yt-daytick", text: txt }, ax);
      shown++;
    }
    // what is picked: an outline round the piece (an archive group, or the one event in the window)
    const pk = pickedEv();
    if (pk) {
      const span = pk.v.side === "archive" && pk.v.g && pk.v.g.ev ? pk.v.g.ev : pk.v;
      let a = sx(Math.max(d0, span.x0)), b = sx(Math.min(d1, span.x1));
      if (span.x1 > d0 && span.x0 < d1) {
        if (b - a < 6) { const c = (a + b) / 2; a = c - 3; b = c + 3; }
        svgEl("rect", { x: a, y: y0 - 3, width: b - a, height: BAR + 6, rx: 3, class: "yt-pickbox", "stroke-width": w.outline, style: { fill: "none", stroke: "var(--ink)" } }, svg);
      }
    }
    // the readout under the chart: how much of the conversation is in view
    const at = x => { const k = evAt(x); return k === null ? null : st.evs[k].e.i; };
    const full = d0 <= 0 && d1 >= st.total;
    const nEv = st.evs.length;
    zt.innerHTML = full
      ? `All of it: ${numHTML(fmt(nEv))} events, ≈${numHTML(fmtK(st.total))} tokens laid end to end. Pinch, two-finger drag${matchMedia("(pointer:fine)").matches ? ", wheel or drag" : ""} to zoom.`
      : `Showing ${numHTML(fmtPct((d1 - d0) / st.total, (d1 - d0) / st.total < 0.1 ? 1 : 0))} of it: #${numHTML(fmt(at(d0)))} → #${numHTML(fmt(at(Math.max(d0, d1 - 1e-6))))}.`;
    fit.hidden = full;
    S.dateLabels = shown;
  }
  /** index into strip.evs of the event at token offset x (events tile the strip end to end) */
  function evAt(x) {
    const ev = S.strip ? S.strip.evs : [];
    if (!ev.length) return null;
    let lo = 0, hi = ev.length - 1;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (ev[m].x0 <= x) lo = m; else hi = m - 1; }
    while (lo < ev.length - 1 && ev[lo].tok === 0) lo++;
    return lo;
  }
  function pickedEv() {
    if (S.pickI === null || !S.strip) return null;
    const k = S.strip.evs.findIndex(v => v.e.i === S.pickI);
    return k < 0 ? null : { k, v: S.strip.evs[k] };
  }
  function hitStrip(ev) {
    if (!S.geo) return null;
    const r = chart.svg.getBoundingClientRect();
    const x = (ev.clientX - r.left) * (chart.width / r.width), y = (ev.clientY - r.top) * (chart.height / r.height);
    const { sx, G } = S.geo;
    if (x < PL || x > chart.width - PR || y < G.y0 - 12 || y > G.y1 + 8) return null;
    const k = evAt(sx.invert(x));
    return k === null ? null : S.strip.evs[k];
  }
  const whereLine = v => {
    const w = WHERE[v.side];
    let s = `<div class="yt-tipwhere"><span class="yt-dot" style="background:${w.color}"></span><b>${esc(say(w.label))}</b>: ${esc(say(w.tail))}</div>`;
    if (v.side === "archive" && v.g) s += `<div class="num co-muted">archive group L${esc(v.g.from)}${v.g.to !== v.g.from ? "–L" + esc(v.g.to) : ""} (${v.exact ? "matched by tool id" : "nearest, by position"})</div>`;
    s += `<div class="co-muted">${matchMedia("(pointer:fine)").matches ? "Click" : "Tap"} for the details.</div>`;
    return s;
  };
  hitEl.addEventListener("pointermove", ev => {
    if (ev.pointerType !== "mouse") return;                          // touch: a tap opens the card instead
    const v = hitStrip(ev);
    if (v) tip.show(eventTipHTML(v.e, { extra: whereLine(v), ctx: false }), ev.clientX, ev.clientY); else tip.hide();
  });
  hitEl.addEventListener("pointerleave", () => tip.hide());
  hitEl.addEventListener("click", ev => {
    const v = hitStrip(ev); tip.hide();
    if (!v) return;
    S.pickI = v.e.i; renderStrip(); renderCard();
  });
  const zp = zoomPan(stripBox, {
    get: () => dom(),
    set: d => { const t = S.strip ? S.strip.total : 1; S.dom = d[0] <= 0 && d[1] >= t ? null : d; renderStrip(); },
    plot: () => ({ left: PL, width: chart.width - PL - PR }),
    bounds: () => [0, Math.max(1, S.strip ? S.strip.total : 1)],
  });

  function renderStripLegend() {
    const items = ["window", "archive", "private"].map(k => {
      const w = WHERE[k];
      return `<span class="li"><span class="yt-sw yt-sw-${k}" style="background:${w.color}"></span>${esc(say(w.label))}${k === "private" ? " · size only, drawn shorter · " + privDefHTML("what counts?") : ""}</span>`;
    });
    items.push(`<span class="li"><span class="yt-ln solid"></span>Ferry's cut: everything left of it was yeeted</span>`);
    items.push(`<span class="li co-muted">width = size in tokens (the window side at Now's sizes)</span>`);
    $("[data-slegend]").innerHTML = items.join("");
  }

  /* ---------------------------------------------------------------- the picked piece */
  function evLine(v) {
    const e = v.e;
    if (e.private) return `<span class="num">#${esc(e.i)}</span> · <i>[private, ≈${fmt(Math.round(v.tok))} tokens]</i> <span class="co-muted">(D-01: size only; no type, no time)</span>`;
    const i = typeInfo(e.type);
    return `<span class="num">#${esc(e.i)}${e.seq !== null && e.seq !== undefined ? " · line " + esc(e.seq) : ""}</span> · ${swatchHTML({ color: i.color, alpha: i.alpha })}${esc(i.label)} · <span class="num">≈${fmt(Math.round(v.tok))} tokens</span>${e.ts !== null && e.ts !== undefined ? ` · <span class="num">${esc(tUTC(e.ts, true))}</span>` : ""}`;
  }
  function renderCard() {
    const box = $("[data-card]");
    const pk = pickedEv();
    if (!pk) { box.className = "yt-card empty"; box.innerHTML = `<p class="co-small co-muted">Tap a piece of the strip to see where it lives now, and how ${sayHTML("{sub} would get it back.")}</p>`; return; }
    const v = pk.v, w = WHERE[v.side], st = S.strip;
    box.className = "yt-card " + v.side;
    let html = `<div class="yt-cardh"><span class="yt-dot" style="background:${w.color}"></span><b>${esc(say(w.label))}</b><span class="co-muted">${esc(say(w.tail))}</span><button type="button" class="yt-x" data-unpick aria-label="Close">×</button></div>
      <div class="yt-cardev">${evLine(v)}</div>`;
    if (v.side === "archive") {
      const g = v.g;
      if (g) {
        const when = g.t0 === null ? "time unknown" : `${esc(dateShort(g.t0))} ${esc(tUTC(g.t0).slice(0, 5))}–${esc(tUTC(g.t1).slice(0, 5))}Z`;
        const sel1 = g.rows.every(r => sel.has(r.key));
        html += `<div class="yt-cardg">In Ferry's archive: group <b class="num">L${esc(g.from)}${g.to !== g.from ? "–L" + esc(g.to) : ""}</b> · <span class="num">${fmt(g.rows.length)} ${g.rows.length === 1 ? "line" : "lines"} · ≈${fmtK(g.tokens)} tok · ${when}</span>${g.priv ? ` · <i>${fmt(g.priv)} private</i>` : ""}
            <div class="co-small co-muted">${v.exact ? "Matched: one of the group's lines carries this record's tool id." : "The nearest group by position: this record carries no tool id to match (plain text and thinking don't), so it is placed after the last matched line before it."}</div></div>
          ${ptrHTML(g.fetch, "Copy (the whole group)")}
          <div class="co-row yt-cardacts">
            <button type="button" data-showgroup="${esc(g.key)}">Show in the archive list</button>
            <button type="button" data-selgroup="${esc(g.key)}" aria-pressed="${sel1}">${sel1 ? "Selected ✓" : "Select for yoink"}</button>
            <button type="button" data-goev="${esc(v.e.i)}">Open #${esc(v.e.i)} on Events</button>
          </div>`;
      } else {
        html += `<div class="yt-cardg co-muted">No archive line could be tied to this record${S.groups.length ? "" : " (the archive index is not available)"}. It is before Ferry's cut, so it is no longer ${sayHTML("in {pos} window")}.</div>
          <div class="co-row yt-cardacts"><button type="button" data-goev="${esc(v.e.i)}">Open #${esc(v.e.i)} on Events</button></div>`;
      }
    } else {
      const run = st.runs.find(r => pk.k >= r.k0 && pk.k <= r.k1);
      if (run && run.k1 > run.k0) html += `<div class="co-small co-muted">This stretch: <span class="num">#${esc(st.evs[run.k0].e.i)} → #${esc(st.evs[run.k1].e.i)} · ${fmt(run.k1 - run.k0 + 1)} events · ≈${fmtK(run.tok)} tokens</span>${v.side === "window" ? `, all still ${sayHTML("in {pos} window")}` : ""}. Zoom in to pick a smaller piece.</div>`;
      html += `<div class="co-row yt-cardacts"><button type="button" class="yt-primary" data-goev="${esc(v.e.i)}">Open #${esc(v.e.i)} on Events →</button></div>`;
    }
    box.innerHTML = html;
  }
  function showOnStrip(g) {
    if (!g || !g.ev || !S.strip) return;
    const span = g.ev.x1 - g.ev.x0, pad = Math.max(span * 0.6, S.strip.total * 0.01);
    S.dom = [Math.max(0, g.ev.x0 - pad), Math.min(S.strip.total, g.ev.x1 + pad)];
    if (S.dom[0] <= 0 && S.dom[1] >= S.strip.total) S.dom = null;
    S.pickI = g.ev.i0;
    renderStrip(); renderCard();
    $("[data-stripsec]").scrollIntoView({ block: "start" });
    window.scrollBy(0, -130);
  }
  function showGroupInList(g) {
    if (!g) return;
    tw.list.setOpen(true);
    if (S.order !== "line" || S.role !== "all" || S.q) {
      S.order = "line"; S.role = "all"; S.q = ""; $("[data-q]").value = "";
      el.querySelectorAll("[data-order]").forEach(x => x.setAttribute("aria-pressed", x.dataset.order === "line")); renderRoles();
    }
    const k = S.groups.indexOf(g);
    if (k >= S.gShown) S.gShown = Math.ceil((k + 1) / GROUP_PAGE) * GROUP_PAGE;
    S.open.add(g.key);
    renderList();
    const row = el.querySelector(`.yt-grp[data-g="${CSS.escape(g.key)}"]`);
    if (row) { row.scrollIntoView({ block: "start" }); window.scrollBy(0, -130); row.classList.add("flash"); setTimeout(() => row.classList.remove("flash"), 1600); }
  }

  /* ---------------------------------------------------------------- by type */
  function typeNote(T) {
    const cut = T.archive_cut_seq;
    if (cut === null || cut === undefined) return say("Measured totals, split by characters, from {pos} transcript.") + " There is no archive cut yet: Ferry has archived nothing.";
    const files = arr(S.A && S.A.files);
    let t = `${say("Measured totals, split by characters, from {pos} transcript")}, split at the archive cut (line ${esc(String(cut))}). The window side uses Now's sizes: events kept across the curation count as shares of the first reading after it.`;
    if (T.cut_from === "tool-ids") t += ` ${say("No own curation could be told, so the cut is the newest of {pos} calls found in the archive: plain text after it may be yeeted too.")}`;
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
      aside("types", ""); return;
    }
    const rows = typeRows(T);
    const max = Math.max(1, ...rows.map(r => Math.max(r.a || 0, r.w || 0)));
    const lim = S.kindOpen ? rows.length : Math.min(rows.length, 10);
    const tot = (T.archived.tokens || 0) + (T.in_window.tokens || 0);
    aside("types", `${numHTML(fmt(rows.length))} types${tot > 0 ? ` · ${numHTML(fmtPct(T.archived.tokens / tot, 0))} of the events yeeted` : ""}`);   // events only: the headline's share is against the whole window
    const bar = (v, info, side) => v === null ? `<div class="yt-half ${side}"><span class="yt-v co-muted">—</span></div>`
      : v === 0 ? `<div class="yt-half ${side}"><span class="yt-v co-muted num">0</span></div>`
      : `<div class="yt-half ${side}"><i style="width:${(100 * v / max).toFixed(2)}%;background:${info.color};opacity:${info.alpha}"></i><span class="yt-v num">${fmtK(v)}</span></div>`;
    box.innerHTML = `<div class="yt-bfly">
      <div class="yt-bhead"><span>← in the archive <b class="num">${fmtK(T.archived.tokens)}</b></span><span>in the window, events <b class="num">${fmtK(T.in_window.tokens)}</b> →</span></div>
      ${rows.slice(0, lim).map(r => {
        const info = infoOf(r.k);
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

  /* ---------------------------------------------------------------- the second witness */
  function renderWitness() {
    const box = $("[data-witness]"), warn = $("[data-witwarn]");
    const T = S.aRes && S.aRes.ok ? S.aRes.data.transcript || {} : {};
    const ar = T.archived, iw = T.in_window;
    if (!S.strip || !ar || !iw) {
      box.innerHTML = (S.measuredHTML || "") + `<p class="co-small co-muted">Not checked: ${!S.strip ? "the event list is not loaded" : "the archive summary has no transcript side"}. Nothing here means the numbers agree.</p>`;
      aside("check", "not checked"); warn.innerHTML = ""; return;
    }
    const a = S.strip.witness.archive, w = S.strip.witness.window;
    const dA = Math.abs(a.tokens - ar.tokens), dW = Math.abs(w.tokens - iw.tokens);
    const agree = a.n === ar.n && w.n === iw.n && dA < 1 && dW < 1;
    const stripA = S.strip.cutX === null ? 0 : S.strip.cutX;
    box.innerHTML = (S.measuredHTML || "") + (agree
      ? `<p class="co-small co-muted">The event list (counted here, the same list the strip is drawn from) and the archive summary (counted by the server) agree: ${numHTML(fmt(ar.n))} archived and ${numHTML(fmt(iw.n))} window events, token totals within 1. The archive side is counted twice, separately; the window side takes Now's sizes both times, so only its count is a check.</p>
         <p class="co-small co-muted">On the strip, Ferry's cut sits at ${numHTML(fmt(Math.round(stripA)))} of ${numHTML(fmt(Math.round(S.strip.total)))} tokens (${numHTML(fmtPct(stripA / (S.strip.total || 1), 1))}); the headline bar's split is ${numHTML(fmtPct(ar.tokens / ((ar.tokens + iw.tokens) || 1), 1))}.</p>`
      : `<p class="co-small yt-warn">Two counts disagree: the event list says ${fmt(a.n)} archived / ${fmt(w.n)} in the window (${fmt(Math.round(a.tokens))} / ${fmt(Math.round(w.tokens))} tokens); the archive summary says ${fmt(ar.n)} / ${fmt(iw.n)} (${fmt(Math.round(ar.tokens))} / ${fmt(Math.round(iw.tokens))}). One of them is fresher, or one is wrong.</p>`);
    aside("check", agree ? `agree: ${numHTML(fmt(ar.n + iw.n))} of ${numHTML(fmt(a.n + w.n))} events` : `<span class="yt-warn">disagree</span>`);
    // a disagreement is never hidden behind a closed twisty
    warn.innerHTML = agree ? "" : `<p class="co-small yt-warn yt-witwarn">The strip and the headline disagree on what was yeeted: details under “How these numbers were checked”.</p>`;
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
        <div class="yt-meta"><span class="num">${esc(where)}</span>${r.role && !r.private ? ` · ${esc(r.role)}` : ""} · <span class="num">${size}</span>${r.ts !== null && r.ts !== undefined && !r.private ? ` · <span class="num" title="the transcript record this line came from (line ${esc(r.seq)})">${esc(tUTC(r.ts, true))}</span>` : ""}${r.inArchive ? "" : ` · <span class="yt-warn">not found in the archive file</span>`}</div>
        ${body}
        ${ptrHTML(r.fetch, "Copy")}
      </div></div>`;
  }
  /** Lines that are not this mind's, or that nobody can place: one row each, how many and how much. No words, no pointer. */
  function renderApart() {
    const h = pick(S.A, "helpers", null) || {}, u = pick(S.A, "undecided", null) || {}, x = pick(S.A, "elsewhere", null) || {};
    const row = (k, n, tok, text) => (n ? `<div class="yt-row yt-apart" data-apart-row="${k}"><div class="yt-main"><div class="yt-gist co-muted"><b class="num">${fmt(n)}</b> ${text}, ≈${numHTML(fmtK(tok))} tokens</div></div></div>` : "");
    $("[data-apart]").innerHTML = row("helpers", h.lines, h.tokens_estimate, `${h.lines === 1 ? "line" : "lines"} from helpers`)
      + row("elsewhere", x.lines, x.tokens_estimate, `${x.lines === 1 ? "line" : "lines"} from another conversation of ${sayHTML("{pos} own")}, not in this transcript`)
      + row("undecided", u.lines, u.tokens_estimate, `${u.lines === 1 ? "line" : "lines"} nobody can place: a helper's or ${sayHTML("{pos} own")}`);
  }
  function renderList(resetPage = false) {
    renderApart();
    const list = $("[data-list]"), more = $("[data-more]"), lnote = $("[data-listnote]");
    const r = S.aRes;
    if (!r || !r.ok) { list.innerHTML = `<div class="co-placeholder" style="min-height:120px">Archive lines: ${r ? failText(r) : "loading"}.</div>`; more.innerHTML = ""; aside("list", ""); return; }
    if (r.data.state === "not-yet-created") { list.innerHTML = `<div class="co-placeholder" style="min-height:120px">Ferry has not yeeted anything yet: there is nothing to fetch back.</div>`; more.innerHTML = ""; lnote.textContent = ""; aside("list", "empty"); return; }
    if (resetPage) { S.shown = PAGE; S.gShown = GROUP_PAGE; }
    const priv = S.rows.filter(x => x.private).length, tot = S.rows.reduce((s, x) => s + (x.tokens || 0), 0);
    if (!S.rows.length) {
      list.innerHTML = `<div class="co-placeholder" style="min-height:90px">${ownerUnknown(S.A) ? sayHTML("Could not tell which of Ferry's curations is {pos} own: no notes are shown.") : sayHTML("Ferry holds no notes of {pos} own.")}</div>`;
      more.innerHTML = ""; lnote.textContent = ""; aside("list", ownerUnknown(S.A) ? "not told" : "empty"); return;
    }
    aside("list", `${numHTML(fmt(S.rows.length))} lines${S.groups.length ? ` · ${numHTML(fmt(S.groups.length))} groups` : ""}`);
    if (S.order === "line" && !S.q && S.role === "all" && S.groups.length) { renderGroups(list, more, lnote, priv, tot); return; }
    const rows = filtered();
    lnote.innerHTML = `${numHTML(fmt(S.rows.length))} rows · ≈${numHTML(fmtK(tot))} tokens (estimates) · ${privCountHTML(numHTML(fmt(priv)))}`;
    list.innerHTML = rows.length ? rows.slice(0, S.shown).map(rowHTML).join("")
      : `<div class="co-placeholder" style="min-height:90px">No archived line matches${S.q ? ` “${esc(S.q)}”` : ""}${S.role !== "all" ? ` with role ${esc(S.role)}` : ""}.</div>`;
    const left = rows.length - S.shown;
    const matched = S.rows.filter(x => x.ts !== null && x.ts !== undefined).length;
    more.innerHTML = (left > 0 ? `<button type="button" class="yt-more" data-showmore>Show ${Math.min(PAGE, left)} more (${fmt(left)} left)</button>` : (rows.length ? `<p class="co-small co-muted">All ${fmt(rows.length)} shown.</p>` : ""))
      + `<p class="co-small co-muted">Archive lines carry no time of their own. ${numHTML(fmt(matched))} of ${numHTML(fmt(S.rows.length))} were matched to the transcript record they came from by tool id, and show its time; plain-text lines have no tool id, so they cannot be matched.</p>`;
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
        ${ptrHTML(g.fetch, "Copy (the whole range)")}
        <div class="co-row yt-gacts">
          <button type="button" class="yt-gopen" data-gopen aria-expanded="${open}">${open ? "Hide the lines" : `Show the ${fmt(g.rows.length)} lines`}</button>
          ${g.ev ? `<button type="button" class="yt-gstrip" data-gstrip>Show on the strip</button>` : ""}
        </div>
        ${open ? `<div class="yt-glines">${g.rows.map(rowHTML).join("")}</div>` : ""}
      </div></div>`;
  }
  function renderGroups(list, more, lnote, priv, tot) {
    lnote.innerHTML = `${numHTML(fmt(S.rows.length))} lines in ${numHTML(fmt(S.groups.length))} groups · ≈${numHTML(fmtK(tot))} tokens (estimates) · ${privCountHTML(numHTML(fmt(priv)))}`;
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
  const groupBy = k => S.groups.find(x => x.key === k);
  function toggleGroup(g) {
    const all = g.rows.every(r => sel.has(r.key));
    if (all) sel.removeMany(g.rows.map(r => r.key)); else sel.addMany(g.rows, r => r.key);
  }
  el.addEventListener("click", async ev => {
    const b = ev.target.closest("button"); if (!b || !el.contains(b)) return;
    if (b.dataset.order) { S.order = b.dataset.order; el.querySelectorAll("[data-order]").forEach(x => x.setAttribute("aria-pressed", x === b)); renderList(true); }
    else if (b.hasAttribute("data-role")) { S.role = b.dataset.role; renderRoles(); renderList(true); }
    else if (b.hasAttribute("data-showmore")) { S.shown += PAGE; renderList(); }
    else if (b.hasAttribute("data-gmore")) { S.gShown += GROUP_PAGE; renderList(); }
    else if (b.hasAttribute("data-gopen")) { const k = b.closest(".yt-grp").dataset.g; if (S.open.has(k)) S.open.delete(k); else S.open.add(k); renderList(); }
    else if (b.hasAttribute("data-gstrip")) showOnStrip(groupBy(b.closest(".yt-grp").dataset.g));
    else if (b.hasAttribute("data-gpick")) { const g = groupBy(b.closest(".yt-grp").dataset.g); if (g) { toggleGroup(g); renderList(); renderCard(); } }
    else if (b.hasAttribute("data-pick")) {
      const row = b.closest(".yt-row"), key = row.dataset.key, item = S.rows.find(r => r.key === key);
      if (!item) return;
      const on = sel.toggle(key, item);
      row.classList.toggle("on", on); b.setAttribute("aria-pressed", on); b.textContent = on ? "✓" : "";
    }
    else if (b.hasAttribute("data-copy")) {
      const ok = await copyText(b.dataset.copy), cp = b.querySelector(".yt-cp");
      if (cp) { cp.textContent = ok ? "Copied" : "Copy failed"; setTimeout(() => { cp.textContent = "Copy"; }, 1600); }
    }
    else if (b.hasAttribute("data-fit")) { S.dom = null; renderStrip(); }
    else if (b.hasAttribute("data-unpick")) { S.pickI = null; renderStrip(); renderCard(); }
    else if (b.hasAttribute("data-goev")) api.navigate("events", { i: b.dataset.goev });
    else if (b.hasAttribute("data-showgroup")) showGroupInList(groupBy(b.dataset.showgroup));
    else if (b.hasAttribute("data-selgroup")) { const g = groupBy(b.dataset.selgroup); if (g) { toggleGroup(g); renderList(); renderCard(); } }
    else if (b.hasAttribute("data-yoink")) openProposal();
    else if (b.hasAttribute("data-clear")) { sel.clear(); renderList(); renderCard(); }
  });
  el.addEventListener("pointerover", ev => { const b = ev.target.closest && ev.target.closest("[data-hk]"); if (b && ev.pointerType === "mouse") hlType(b.dataset.hk); });
  el.addEventListener("pointerout", ev => { const b = ev.target.closest && ev.target.closest("[data-hk]"); if (b && ev.pointerType === "mouse") hlType(null); });
  let qT = 0;
  $("[data-q]").addEventListener("input", ev => { clearTimeout(qT); qT = setTimeout(() => { S.q = ev.target.value.trim(); renderList(true); }, 150); });

  /* ---------------------------------------------------------------- propose */
  const headroom = () => {
    const W = S.wRes && S.wRes.ok ? S.wRes.data : null;
    return W ? { context: num(pick(W, "latest_reading.ctx", null)), window: num(W.declared_window), trigger: num(pick(W, "setpoints.trigger", null)) } : null;
  };
  const NEVER = `<p class="co-small co-muted">${sayHTML("{Sub} {fetches|fetch} with")} <code>ferry-fetch</code> today, ${sayHTML("at the path Ferry's own framing gives {obj}.")}</p>${NEVER_ACTS_HTML}`;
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
      hl = ` → ${esc(say("{sub} would be at"))} ≈${fmtK(after)} (${fmtPct(after / h.window, 0)})${over ? ` <span class="yt-warn">over Ferry's trigger (${fmtK(h.trigger)})</span>` : ""}`;
    }
    $("[data-pcount]").innerHTML = `${numHTML(fmt(n))} archive lines selected · ≈${numHTML(fmtK(tot))} tokens${hl}`;
    $("[data-yoink]").textContent = `Propose yoink (${n})`;
  }
  sel.subscribe(renderPropose);

  /* ---------------------------------------------------------------- load */
  async function load() {
    const [aRes, eRes, wRes] = await Promise.all([api.get("api/v1/archive"), api.get(`api/v1/events?fields=${EV_FIELDS}`), api.get("api/v1/window")]);
    S.aRes = aRes; S.eRes = eRes; S.wRes = wRes;
    S.A = aRes.ok ? aRes.data : null;
    // the cut: from the archive summary; else /window's (the same rule on the server); unknown -> draw nothing
    let cut = S.A ? num(pick(S.A, "transcript.archive_cut_seq", null)) : null;
    if (cut === null && wRes.ok) cut = num(wRes.data.archive_cut_seq);
    const nothingYet = S.A && S.A.state === "not-yet-created";
    // no cut and no /window to say "nothing archived yet": where each piece lives is unknown, not "all window"
    S.cutUnknown = cut === null && !nothingYet && !wRes.ok;
    const evSig = eRes.ok ? `${pick(eRes.data, "source.mtime", "")}|${pick(eRes.data, "source.bytes", "")}|${cut}|${wRes.ok ? pick(wRes.data, "latest_reading.seq", "") : "x"}` : "x" + eRes.kind;
    const changedE = evSig !== S.evSig;
    if (changedE) { S.strip = prepStrip(eRes, cut, wRes); S.evSig = evSig; }
    const sig = S.A ? JSON.stringify(arr(S.A.files).map(f => [f.name, f.mtime, f.lines])) + "|" + pick(S.A, "index.mtime", "") + JSON.stringify([S.A.ownership, S.A.helpers, S.A.undecided, S.A.elsewhere]) : "x" + aRes.kind;
    const changedA = sig !== S.sig;
    if (changedA) {
      S.sig = sig;
      S.rows = S.A ? buildRows(S.A) : [];
      S.groups = buildGroups(S.rows, (S.A && pick(S.A, "fetch_cmd.cmd", null)) || "ferry-fetch");
      const keys = new Set(S.rows.map(r => r.key));
      sel.ids().forEach(k => { if (!keys.has(k)) sel.remove(k); });   // drop selections whose pointer is gone
    }
    if ((changedA || changedE) && S.strip) linkGroups(S.strip, S.groups);
    if (changedA || changedE) { renderRoles(); renderList(); renderTypes(); }
    renderHead();
    renderWitness();
    if (S.focusI !== null && S.strip) { S.pickI = S.focusI; S.focusI = null; }
    if (changedA || changedE) { renderStrip(); renderCard(); }
    renderPropose();
  }
  renderStripLegend(); renderCard();
  load();
  const stopW = observeWidth(stripBox, () => { if (api.isActive()) renderStrip(); });
  const stopN = api.onNames ? api.onNames(() => { renderHead(); renderTypes(); renderCard(); }) : () => {};
  return {
    refresh: load,
    resize: () => { renderStrip(); },
    shown: () => { renderStrip(); },
    unmount() { stopW(); stopN(); zp.destroy(); },
    focus(p) { if (p && p.i !== undefined && p.i !== null && isFinite(+p.i)) { if (S.strip) { S.pickI = +p.i; renderStrip(); renderCard(); } else S.focusI = +p.i; } },
    // breadcrumbs (§9.5): coming back from Events restores the zoom, the picked piece and the open groups
    snapshot() { return { dom: S.dom, pick: S.pickI, open: [...S.open], gShown: S.gShown }; },
    crumbLabel() { return S.pickI !== null && S.pickI !== undefined ? "#" + S.pickI : null; },
    restore(s) {
      if (!s) return;
      S.dom = Array.isArray(s.dom) ? s.dom : null; S.pickI = s.pick ?? null;
      if (Array.isArray(s.open)) S.open = new Set(s.open);
      if (s.gShown) S.gShown = s.gShown;
      renderStrip(); renderCard(); renderList();
    },
  };
}
