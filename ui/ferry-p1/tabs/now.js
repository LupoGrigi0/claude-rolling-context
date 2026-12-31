// tabs/now.js — CAPACITY: "What's in her mind right now?"   (v0.4)
// The tall vessel: the current window as a vertical stack of layers, height ∝ tokens,
// coloured by type, newest on top. Bottom band = "carried by Ferry: the index of what
// was yeeted". Trigger / target / window / measured marks on the vessel's side.
// Reads ONLY /api/v1/window (layers, totals, by_type, by_speaker). Never content.
//
// v0.4 (spec 42 "Now"; Lupo L-07 desktop + L-08 phone):
// - the headline number shrinks; a BATTERY BAR under it is the headline graphic (same
//   batteryState() rule and colours as the title bar's baby battery);
// - zoom and "Newest ↑" anchor on the newest LAYER, never on the empty top of the window;
// - pinch = zoom, two-finger drag = pan, on the vessel (the shared gestures() helper);
//   ctrl+wheel (a trackpad pinch) zooms on desktop; a mouse drag pans;
// - "Who put it there" sits directly under the vessel, "What it's made of" below it
//   (collapsed on a phone), "Act on a selection" is a twisty (collapsed), so the vessel
//   takes the full width; a selection shows a chip under the vessel.
//
// Scale: tokens are bounded by the window, events are not. So the vessel's height in
// px is bounded at any zoom, and small events merge into RUNS whenever a layer would
// be thinner than MIN_PX. A run is drawn as horizontal segments (width ∝ tokens of
// each type inside it): vertical = how much, horizontal = what it is made of. Only the
// units in (and near) the scroll viewport are drawn, so 100x the events costs one
// O(n) grouping pass per zoom change and O(visible) drawing. A pinch frame regroups
// (O(n)) but never redraws the gauge.
import { say, sayHTML, sayEl,
  esc, fmt, fmtK, fmtPct, fmtDur, tUTC, pick, arr, tagHyp,
  FAMILIES, FAMILY_ORDER, SPEAKERS, typeInfo, FERRY_COLOR, PRIVATE_COLOR,
  svgEl, ensureHatch, ticks, createTooltip, createSelection, mountProposal,
  chartHeight, observeWidth, swatchHTML, estimateSwatchHTML, eventTipHTML, eventLabel, failureHTML,
  gestures, weights, batteryState,
} from "../common.js";

export const id = "now";
export const label = "Now";
export const group = "CAPACITY";
export const question = "What's in {pos} mind right now?";
export const explain = "Like you, a mind can only hold so much at once, and this is everything {sub} {is|are} holding right now, newest on top.";

const MIN_PX = 6;              // a layer thinner than this merges into a run
const GAUGE_MIN_PX = 1.5;
const ZOOMS = [1, 2, 4, 8, 16, 32, 64, 128, 256, 512];   // the − / + buttons step through these
const DEFAULT_ZOOM = 4;
const MAX_SVG_PX = 400000;
const NEWEST_PAD = 40;         // px of window shown above the newest layer when anchored on it
const PAD_TOP = 26, PAD_BOT = 6, GUT_L = 10, GUT_R = 46;
const FAM_IDX = Object.fromEntries(FAMILY_ORDER.map((f, i) => [f, i]));

// legend key: tool calls group by prefix; private hides its type.
const keyOf = l => l.private ? "private" : String(l.type || "other").startsWith("tool-call:") ? "tool-call:*" : String(l.type || "other");
const shortTool = n => String(n).replace(/^mcp__/, "").replace(/^[^_]+(?:-[^_]+)*__/, "");
function keyInfo(k) {
  if (k === "tool-call:*") return { ...typeInfo("tool-call"), label: "Tool call (any tool)" };
  if (k === "attach") return { ...typeInfo("system"), label: "Harness attachments (spread through, weighed, not listed)", alpha: 0.45 };
  if (k === "private") return typeInfo("private", { private: true });
  return typeInfo(k);
}
const SPK_LABEL = { attach: "Harness attachments (not listed)" };
const spkInfo = s => s === "attach" ? { label: SPK_LABEL.attach, color: "var(--fam-system)", alpha: 0.45 }
  : { label: (FAMILIES[s] || FAMILIES.other).label, color: `var(--fam-${FAMILIES[s] ? s : "other"})`, alpha: 1 };
const spkShort = s => s === "private" ? "Private: speaker withheld" : s === "attach" ? SPK_LABEL.attach
  : (FAMILIES[s] || FAMILIES.other).short + (s === "others" ? " (other minds, messages)" : "");
const fmtZ = z => (z < 9.95 ? (Math.round(z * 10) / 10).toFixed(1).replace(/\.0$/, "") : String(Math.round(z))) + "×";

export function mount(el, api) {
  const S = {
    data: null, err: null, sig: null,
    items: [], stackTop: 0, T: 1,
    zoom: DEFAULT_ZOOM, units: [], gUnits: [],
    H: 0, Hc: 0, W: 0, k: 1,
    drawn: [0, 0], focus: null, hl: null, pin: null,
    firstScroll: true, picked: null,
  };
  const sel = createSelection();

  el.innerHTML = `
    <div data-head></div>
    <div class="nw-ctl" data-ctl>
      <button type="button" data-z="-1" aria-label="Zoom out">−</button>
      <span class="nw-zl num" data-zl aria-live="polite"></span>
      <button type="button" data-z="1" aria-label="Zoom in">+</button>
      <button type="button" data-fit>Fit</button>
      <button type="button" data-top>Newest ↑</button>
      <span class="nw-hint co-small co-muted" data-hint></span>
    </div>
    <div class="nw-grid" data-grid>
      <div class="nw-gauge" data-gauge aria-label="The whole window, with the part shown on the right boxed. Drag to move." role="img"></div>
      <div class="nw-chart co-chart" data-chart>
        <div class="nw-scroll" data-scroll tabindex="0" aria-label="The vessel: newest layer on top. Scroll down for older layers; pinch to zoom."></div>
        <p class="nw-cap num" data-cap></p>
        <p class="nw-ghostkey co-small" data-ghostkey hidden></p>
        <div class="nw-picked co-row" data-picked hidden></div>
      </div>
    </div>
    <div class="nw-selbar" data-selbar hidden></div>
    <div class="nw-hl" data-hlbox hidden></div>
    <div class="nw-sections" data-sections></div>`;
  const $ = s => el.querySelector(s);
  const headEl = $("[data-head]"), capEl = $("[data-cap]"), zlEl = $("[data-zl]");
  const gaugeEl = $("[data-gauge]"), chartEl = $("[data-chart]"), scrollEl = $("[data-scroll]");
  const selbarEl = $("[data-selbar]"), hlEl = $("[data-hlbox]"), pickedEl = $("[data-picked]");
  // fix round (goldfish #6): on a touch screen one finger scrolls the PAGE, also over the vessel (spec:
  // "one-finger vertical drag on the page still scrolls the page"); the vessel is not natively scrollable
  // there (now.css, pointer:coarse). Two fingers move and zoom it; the gauge and Newest ↑ jump it.
  $("[data-hint]").textContent = matchMedia("(pointer: coarse)").matches ? "two fingers: pinch to zoom, drag to move the stack" : "ctrl + wheel or pinch to zoom · drag to pan";
  if (matchMedia("(pointer: coarse)").matches) scrollEl.setAttribute("aria-label", "The vessel: newest layer on top. Two fingers move and zoom it; one finger scrolls the page.");

  // the three sections under the vessel: twisties, remembered per tab (SHELL §9.4)
  const tw = (o) => (api.twisty ? api.twisty(o) : null);
  const who = tw({ id: "who", title: "Who put it there", open: true, openPhone: true, cls: "nw-sec" });
  const act = tw({ id: "act", title: "Act on a selection", open: false, openPhone: false, cls: "nw-sec" });
  const made = tw({ id: "made-of", title: "What it's made of", open: true, openPhone: false, cls: "nw-sec" });
  const secEl = $("[data-sections]");
  for (const t of [who, act, made]) { t.summary.insertAdjacentHTML("beforeend", `<span class="co-tw-aside num" data-aside></span>`); secEl.appendChild(t.el); }
  const spkEl = who.body, legendEl = made.body;
  act.body.innerHTML = `<p class="nw-note nw-purpose">Selecting is how you point at layers: the page drafts a message asking ${sayHTML("{obj}")} to <b>yeet</b> them
    (move them out to the archive, freeing room) or <b>yoink</b> (bring archived ones back; see Yeeted). Nothing changes until a person sends it.</p>
    <p class="nw-note">Click layers (on a phone: tap once to read, tap again to pick), or highlight a type or a speaker and press "Select these".</p>`;
  const aside = t => t.summary.querySelector("[data-aside]");

  const tip = createTooltip(chartEl);
  const prop = mountProposal(act.body, {
    selection: sel, kinds: ["yeet", "yoink"], requester: null, mind: null, emptyText: "Nothing selected yet",
    headroom: () => ({ context: pick(S.data, "latest_reading.ctx", null), window: pick(S.data, "declared_window", null) }),
  });

  /* ---------------- data ---------------- */
  async function load() {
    const r = await api.get("api/v1/window");
    if (!r.ok) { S.err = r; S.data = null; S.sig = null; renderAll(); return; }
    const d = r.data, st = pick(d, "source.state", "ok");
    if (st !== "ok") { S.err = { kind: "source", state: st, message: pick(d, "source.error", "") }; S.data = d; S.sig = null; renderAll(); return; }
    const sig = [pick(d, "source.mtime"), pick(d, "source.bytes"), arr(d.layers).length, pick(d, "latest_reading.seq")].join("|");
    if (sig === S.sig && !S.err) return;      // nothing changed: keep zoom, scroll, highlight
    S.err = null; S.data = d; S.sig = sig;
    build(d);
    renderAll();
  }

  function build(d) {
    const L = arr(d.layers), tot = d.totals || {};
    const items = [];
    // the frame (system prompt + tools): the server's estimate (v0.3.2); an older server: the residual
    const frame = tot.frame_tokens_estimate != null ? tot.frame_tokens_estimate : (tot.residual != null && tot.residual > 0 ? tot.residual : null);
    if (frame != null && frame > 0) items.push({ kind: "frame", key: "frame", tokens: frame, fam: "other", sfam: "frame", est: true, fromServer: tot.frame_tokens_estimate != null });
    for (const l of L.filter(l => l.type === "ferry-index"))
      items.push(mk(l, "index"));
    // attachments: one band each side of the anchor, so everything below the anchor mark is what that reading weighed
    const att = tot.harness_attachments_tokens, attA = tot.harness_attachments_before_anchor_tokens, anchorSeq = pick(d, "curation_rewrite.anchor_seq", null);
    const attItem = (t, est) => ({ kind: "attach", key: "attach", fam: "system", sfam: "attach", tokens: t, est, ghost: false });
    if (attA != null && anchorSeq != null) {
      if (attA > 0) items.push(attItem(attA, true));
      let placed = false;
      for (const l of L) {
        if (l.type === "ferry-index") continue;
        if (!placed && l.seq != null && l.seq >= anchorSeq) { placed = true; if (att - attA > 0) items.push(attItem(att - attA, false)); }
        items.push(mk(l, "event"));
      }
      if (!placed && att - attA > 0) items.push(attItem(att - attA, false));
    } else {
      if (att != null && att > 0) items.push(attItem(att, false));
      for (const l of L) if (l.type !== "ferry-index") items.push(mk(l, "event"));
    }
    let y = 0;
    for (const it of items) { it.y0 = y; y += Math.max(0, it.tokens || 0); it.y1 = y; }
    S.items = items;
    S.stackTop = y;          // the top of the NEWEST layer: what zoom and "Newest ↑" anchor on
    S.T = Math.max(pick(d, "declared_window", 0) || 0, y, pick(d, "latest_reading.ctx", 0) || 0, pick(d, "setpoints.trigger", 0) || 0, 1);
  }
  function mk(l, kind) {
    const priv = !!l.private;
    return {
      kind, key: keyOf(l), fam: typeInfo(l.type, { private: priv }).family,
      sfam: priv ? "private" : (SPEAKERS[l.speaker] || "other"),
      tokens: l.tokens == null ? 0 : +l.tokens, tokensNull: l.tokens == null,
      est: String(l.provenance || "").startsWith("estimate"), ghost: !!l.before_injection,
      priv, seq: l.seq ?? null, i: l.i ?? null, ts: l.ts ?? null, type: priv ? "private" : l.type,
      speaker: l.speaker, provenance: l.provenance, note: l.note, chars: l.chars ?? null, dur_s: l.dur_s,
    };
  }

  // Group items into draw units at px-per-token k. Non-event items always stand alone.
  function group(k, minPx) {
    const minTok = minPx / k, units = [];
    let run = null;
    const flush = () => { if (run) { units.push(finish(run)); run = null; } };
    for (const it of S.items) {
      if (it.kind !== "event" || it.tokens >= minTok) { flush(); units.push(finish({ items: [it] })); continue; }
      if (run && (run.ghost !== it.ghost || run.est !== it.est)) flush();
      if (!run) run = { items: [], ghost: it.ghost, est: it.est, sum: 0 };
      run.items.push(it); run.sum += it.tokens;
      if (run.sum >= minTok) flush();
    }
    flush();
    return units;
  }
  function finish(u) {
    const its = u.items;
    u.y0 = its[0].y0; u.y1 = its[its.length - 1].y1; u.tokens = u.y1 - u.y0;
    u.run = its.length > 1;
    u.ghost = its.every(x => x.ghost); u.est = its.some(x => x.est);
    const m = new Map();
    for (const it of its) {
      const sk = it.key + "|" + it.sfam;
      const s = m.get(sk) || { key: it.key, sfam: it.sfam, fam: it.fam, tokens: 0, n: 0, est: false, priv: it.priv };
      s.tokens += it.tokens; s.n++; s.est = s.est || it.est; m.set(sk, s);
    }
    u.segs = [...m.values()].sort((a, b) => (FAM_IDX[a.fam] - FAM_IDX[b.fam]) || (b.tokens - a.tokens));
    return u;
  }

  /* ---------------- render ---------------- */
  function showParts(on) {
    for (const q of ["[data-ctl]", "[data-gauge]", "[data-sections]"]) el.querySelector(q).hidden = !on;
    chartEl.style.gridColumn = on ? "" : "1 / -1";
  }
  function renderAll() {
    if (S.err || !S.data) { showParts(false); renderError(); return; }
    showParts(true);
    renderHead();
    renderLegend();
    renderSpeakers();
    layout();
    paintSelBar();
  }

  function renderError() {
    const e = S.err || { kind: "unknown", message: "" };
    const msg = failureHTML(e, "/api/v1/window") + `<span class="co-small">This is not an empty mind.</span>`;
    headEl.innerHTML = "";
    capEl.textContent = "";
    gaugeEl.innerHTML = "";
    scrollEl.style.height = ""; V = null;
    scrollEl.innerHTML = `<div class="co-err nw-err" style="min-height:${chartHeight({ frac: 0.62 })}px">${msg}</div>`;
    pickedEl.hidden = true; selbarEl.hidden = true; hlEl.hidden = true;
    legendEl.innerHTML = ""; spkEl.innerHTML = "";
  }

  // the headline: a smaller number, and the battery bar as the graphic (Lupo, L-08)
  function batteryHTML(d) {
    const lr = d.latest_reading || null, sp = d.setpoints || {}, win = d.declared_window;
    const ctx = lr ? lr.ctx : null;
    const b = batteryState({ ctx, window: win, target: sp.target, trigger: sp.trigger });
    const pos = v => (100 * Math.max(0, Math.min(1, v / win))).toFixed(2) + "%";
    const nowEst = pick(d, "totals.now_estimate", null);
    let inner = "";
    if (b.frac !== null) {
      inner += `<span class="nw-bf" style="width:${pos(ctx)};background:${b.color}"></span>`;
      // written since the reading: an estimate, so it is striped, never solid
      if (nowEst != null && nowEst > ctx && win) inner += `<span class="nw-bf-est" style="left:${pos(ctx)};width:${(100 * (Math.min(nowEst, win) - ctx) / win).toFixed(2)}%;color:${b.color}"></span>`;
    } else inner += `<span class="nw-bf-unknown"></span>`;
    const tick = (v, c, cls) => v && win ? `<i class="nw-bt ${cls}" style="left:${pos(v)};background:${c}"></i>` : "";
    inner += tick(sp.target, "var(--target)", "tg") + tick(sp.trigger, "var(--trigger)", "tr");
    const lab = (v, c, t, side) => v && win ? `<span class="nw-bl ${side}" data-side="${side}" style="left:${pos(v)};color:${c}">${t}</span>` : "";
    const aria = b.frac === null ? "Context: not known (no exact reading). Blank is not zero."
      : `Context ${b.pct} of the declared window, ${b.label}. Target ${fmtK(sp.target)}, trigger ${fmtK(sp.trigger)}.`;
    return `<div class="nw-batt nw-${b.level}" role="img" aria-label="${esc(aria)}">
        <div class="nw-bshell">${inner}</div><span class="nw-bnub"></span></div>
      <div class="nw-bscale" data-bscale>${lab(sp.target, "var(--target)", `target ${fmtK(sp.target)}`, "l")}${lab(sp.trigger, "var(--trigger)", `trigger ${fmtK(sp.trigger)}`, "r")}</div>`;
  }
  // a tick label never leaves the bar: one that would overflow is pinned to the edge
  function fitScale() {
    const box = headEl.querySelector("[data-bscale]"); if (!box) return;
    const br = box.getBoundingClientRect();
    if (!br.width) return;
    for (const s of box.querySelectorAll(".nw-bl")) {
      s.classList.remove("pin-r", "pin-l");
      const r = s.getBoundingClientRect();
      if (r.right > br.right + 0.5) s.classList.add("pin-r"); else if (r.left < br.left - 0.5) s.classList.add("pin-l");
    }
  }

  function renderHead() {
    const d = S.data, lr = d.latest_reading || null, tot = d.totals || {};
    const win = d.declared_window, sp = d.setpoints || {};
    const ctx = lr ? lr.ctx : null;
    const age = lr && lr.t ? (d.generated_at || Date.now() / 1000) - lr.t : null;
    const toTrig = ctx != null && sp.trigger ? sp.trigger - ctx : null;
    const wide = window.innerWidth >= 900;
    const b = batteryState({ ctx, window: win, target: sp.target, trigger: sp.trigger });
    let h = `<div class="nw-head">
        <span class="nw-num num">${fmt(ctx)}</span><span class="co-muted">tokens ·</span>
        <span class="nw-pct num" style="color:${b.color}">${ctx != null && win ? fmtPct(ctx / win) : "—"}</span>
        <span class="co-muted">of a ${wide ? fmt(win) : fmtK(win)} window (declared)</span></div>
      ${batteryHTML(d)}
      <p class="nw-sub">${sayHTML("Measured on {pos} main chain at")} <b class="num">${tUTC(lr && lr.t, wide)}</b>${age != null ? ` <span class="num">(${fmtDur(age)} ago)</span>` : ""}${tot.now_estimate != null ? ` · now ≈ <b class="num">${fmt(Math.round(tot.now_estimate))}</b>${wide ? " (reading + chars ÷ 2.7 since: the bar's striped end)" : " (striped)"}` : ""}${toTrig != null ? ` · <span class="num" style="color:var(--trigger)">${toTrig >= 0 ? fmtK(toTrig) + " to Ferry's trigger" : fmtK(-toTrig) + " past Ferry's trigger"}</span>` : ""}.
        ${d.ferry_injection_reached_main_chain === false ? (d.metrics_state && d.metrics_state !== "ok"
          ? `<br>Could not look at Ferry's curations (metrics.csv ${esc(d.metrics_state)}), so there is no index band: the vessel starts at the last compaction.`
          : `<br>Ferry has not curated into this window yet, so there is no index band: the vessel starts at the last compaction.`) : ""}${pick(d, "ownership.state", null) === "could-not-tell"
          ? `<br><span class="co-warntext" data-owner-unknown>${sayHTML("Could not tell which of Ferry's curations is {pos} own")}: Ferry's notes are not shown${d.cut_from === "tool-ids" ? `, and the cut is an older rule's guess` : ""}.</span>` : ""}</p>`;
    const res = tot.residual, cr = d.curation_rewrite;
    if (cr && cr.removed_beyond_archive != null && Math.abs(cr.removed_beyond_archive) >= 1000) {
      const rm = cr.removed_beyond_archive;
      h += `<details class="nw-warn"${S.warnOpen ? " open" : ""}><summary>${tagHyp("unplaced")} <span>Ferry's rewrite ${rm > 0 ? "dropped" : "added"} <b class="num">≈${fmtK(Math.abs(rm))}</b> (${fmtPct(Math.abs(cr.removed_share_of_latest_reading || 0), 0)}) that no layer can be pinned to.</span></summary>
        <p>Below the dotted ▼ line in the vessel, everything was weighed once, by the reading of <b class="num">${fmt(cr.anchor_reading)}</b> at ${esc(tUTC(cr.anchor_t, true))} (the first after Ferry's injection).
        The layers kept across the curation measured <b class="num">${fmt(Math.round(cr.carried_tokens_before_curation))}</b> before it; after the frame and the index estimates, that reading leaves
        <b class="num">${fmt(Math.round(cr.carried_tokens_in_window))}</b> for them, so each is drawn at <span class="num">${fmtPct(cr.factor, 0)}</span> of its old size, striped (a share, not a measurement; the even split is a guess).
        The likeliest thing dropped is thinking written before the injection (<span class="num">${fmtK(cr.thinking_carried_before_curation)}</span>, ghosted): a rewritten request may not carry old thinking. Not measured: Ferry's captured request could settle it.</p></details>`;
    }
    if (res != null && Math.abs(res) > Math.max(1000, 0.005 * (ctx || 0))) {
      h += `<p class="nw-sub co-warntext">The layers and the reading differ by <span class="num">${fmtK(Math.abs(res))}</span> (${res > 0 ? "unplaced" : "over-counted"}): some interval since the anchor is not pinned by two readings.</p>`;
    }
    headEl.innerHTML = h;
    const dt = headEl.querySelector("details"); if (dt) dt.addEventListener("toggle", () => { S.warnOpen = dt.open; });
    fitScale();
  }

  // ---- the gauge (whole window) and the vessel (zoomed, scrollable) ----
  const zMax = () => Math.max(1, MAX_SVG_PX / (S.Hc || 1));
  const clampZ = z => Math.max(1, Math.min(zMax(), z));
  const pxOf = tok => S.H - PAD_BOT - tok * S.k;
  const tokAt = px => (S.H - PAD_BOT - px) / S.k;
  // THE anchor rule (spec 42, "Fix"). If the newest layer's top is in view, or the view is above it (the
  // empty part of the window), zoom keeps the newest layer at the top of the view (≤ NEWEST_PAD px down).
  // If the reader is down among older layers, zoom keeps the middle of the view, and never opens up more
  // than NEWEST_PAD px of empty window above the newest layer.
  function newestAnchor() {
    if (!S.H) return null;
    const yNew = pxOf(S.stackTop) - scrollEl.scrollTop;
    if (yNew >= 0) return { tok: S.stackTop, y: Math.min(yNew, NEWEST_PAD), why: "newest" };
    return { tok: tokAt(scrollEl.scrollTop + S.Hc / 2), y: S.Hc / 2, clamp: true, why: "centre" };
  }
  function clampNewest() {
    const lim = pxOf(S.stackTop) - NEWEST_PAD;
    if (scrollEl.scrollTop < lim) scrollEl.scrollTop = Math.max(0, lim);
  }
  function scrollToNewest() { scrollEl.scrollTop = Math.max(0, pxOf(S.stackTop) - NEWEST_PAD); }

  // opt.anchor: {tok, y, clamp}: the token to keep at y px from the top of the view (default: newestAnchor())
  // opt.zoomOnly: a pinch frame: the gauge does not change (its scale depends on Hc only)
  function layout(opt = {}) {
    if (!S.data || S.err) return;
    const Hc = chartHeight({ frac: window.innerWidth >= 900 ? 0.7 : 0.62, min: 320 });
    const hcChanged = Hc !== S.Hc;
    const anchor = opt.anchor || newestAnchor();      // computed with the OLD scale
    S.Hc = Hc;
    scrollEl.style.height = Hc + "px";
    const W = Math.max(200, scrollEl.clientWidth || chartEl.clientWidth || 300);
    const wChanged = W !== S.W;
    S.W = W;
    S.zoom = clampZ(S.zoom);
    S.H = Math.round(Hc * S.zoom);
    S.k = (S.H - PAD_TOP - PAD_BOT) / S.T;
    S.units = group(S.k, MIN_PX);          // O(n); cheap enough to redo on every layout
    zlEl.textContent = fmtZ(S.zoom);
    el.querySelector('[data-z="-1"]').disabled = S.zoom <= 1.001;
    el.querySelector('[data-z="1"]').disabled = S.zoom >= zMax() - 0.001;
    const nEv = S.items.filter(x => x.kind === "event").length;
    const nRuns = S.units.filter(u => u.run).length;
    capEl.textContent = `1 px ≈ ${fmt(Math.round(1 / S.k))} tokens · ${fmt(nEv)} events drawn as ${fmt(S.units.length)} bands (${fmt(nRuns)} merged runs of small events)`;
    drawVessel();
    if (!opt.zoomOnly || hcChanged || wChanged || !S.gp) { S.gUnits = group((Hc - PAD_TOP - PAD_BOT) / S.T, GAUGE_MIN_PX); drawGauge(); }
    if (S.firstScroll) { S.firstScroll = false; scrollToNewest(); }
    else if (anchor) { scrollEl.scrollTop = Math.max(0, pxOf(anchor.tok) - anchor.y); if (anchor.clamp) clampNewest(); }
    drawLayers(true);
    stickLabels();
    paintBrush();
  }

  let V = null; // vessel svg parts
  function drawVessel() {
    scrollEl.innerHTML = "";
    const w8 = weights();
    const W = S.W, H = S.H, x0 = GUT_L, x1 = W - GUT_R;
    const svg = svgEl("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "co-svg", role: "img",
      "aria-label": `The vessel: ${fmt(S.items.length)} layers, newest on top` }, scrollEl);
    const hatch = ensureHatch(svg);
    const d = S.data, sp = d.setpoints || {}, win = d.declared_window, ctx = pick(d, "latest_reading.ctx", null);
    const gAxis = svgEl("g", {}, svg);
    // right-gutter ticks
    const span = (S.Hc - PAD_TOP) / S.k;           // tokens per screen
    const step = ticks(0, span, 4);
    const st = step.length > 1 ? step[1] - step[0] : S.T / 4;
    for (let v = 0; v <= S.T + 1e-6; v += st) {
      const py = pxOf(v);
      svgEl("line", { x1: x1, x2: x1 + 5, y1: py, y2: py, class: "co-axis", "stroke-width": w8.thin }, gAxis);
      svgEl("text", { x: W - 2, y: py + 4, "text-anchor": "end", class: "co-tick", text: fmtK(v) }, gAxis);
    }
    // vessel walls up to the brim (declared window)
    const brim = win ? pxOf(win) : PAD_TOP;
    svgEl("path", { d: `M${x0 - 0.5} ${brim}V${pxOf(0) + 0.5}H${x1 + 0.5}V${brim}`, style: { fill: "none", stroke: "var(--window)", strokeWidth: w8.seam } }, gAxis);
    const gLayers = svgEl("g", {}, svg);
    const gSel = svgEl("g", { "pointer-events": "none" }, svg);
    const gMarks = svgEl("g", { "pointer-events": "none" }, svg);
    // ghost bracket (before_injection: HYPOTHESIS)
    const gh = S.items.filter(x => x.ghost);
    // v0.5 (spec 43 B): one plain legend line for the ghosted layers, right under the vessel
    const gk = el.querySelector("[data-ghostkey]");
    if (gk) {
      gk.hidden = !gh.length;
      if (gh.length) gk.innerHTML = `<span class="nw-ghostsw" aria-hidden="true"></span><b>Faded, with a dashed yellow bracket:</b> thinking from before Ferry's last rewrite. It may be gone. <span class="co-muted">(HYPOTHESIS)</span>`;
    }
    if (gh.length) {
      const a = pxOf(gh[gh.length - 1].y1), b = pxOf(gh[0].y0);
      svgEl("line", { x1: x1 + 3, x2: x1 + 3, y1: a, y2: b, "stroke-dasharray": "4 3", "stroke-width": Math.max(3, w8.seam + 1), style: { stroke: "var(--warn)" } }, gMarks);
    }
    // marks: lines across the vessel, labels de-collided
    const marks = [];
    const line = (v, color, dash, label, w = w8.seam) => {
      if (v == null || !isFinite(v)) return;
      const py = pxOf(v);
      svgEl("line", { x1: x0, x2: x1, y1: py, y2: py, "stroke-dasharray": dash, "stroke-width": w, style: { stroke: color } }, gMarks);
      marks.push({ y: py - 5, text: label, color });
    };
    line(win, "var(--window)", null, `window ${fmt(win)} (declared)`, w8.seam + 0.5);
    line(sp.trigger, "var(--trigger)", "6 3", `trigger ${fmtK(sp.trigger)}: Ferry curates here`);
    line(sp.target, "var(--target)", "6 3", `target ${fmtK(sp.target)}: where Ferry aims to land`);
    line(ctx, "var(--ink)", null, `measured ${fmt(ctx)}`, w8.seam + 0.5);
    const cr = d.curation_rewrite;
    if (cr && cr.anchor_reading != null) line(cr.anchor_reading, "var(--muted)", "1 3", `▼ striped: shares of ${fmtK(cr.anchor_reading)} (${tUTC(cr.anchor_t).slice(0, 5)}Z)`, w8.thin);
    const nowEst = pick(d, "totals.now_estimate", ctx);
    if (ctx != null && S.stackTop > (nowEst ?? ctx) + Math.max(1000, 0.005 * ctx)) line(S.stackTop, "var(--warn)", "2 3", `layers add up to ${fmtK(S.stackTop)}`);
    // newest marker: joins the same de-collided column (on a phone, labels on both sides would overlap)
    const top = S.items.filter(x => x.kind === "event").pop();
    if (top) marks.push({ y: pxOf(S.stackTop) - 5, text: `▲ newest${top.i != null ? " #" + top.i : ""}${top.ts ? " · " + tUTC(top.ts) : ""}`, color: "var(--muted)" });
    // resolve upward from the bottom so the lowest label stays on its line
    marks.sort((a, b) => b.y - a.y);
    for (let i = 1; i < marks.length; i++) if (marks[i].y > marks[i - 1].y - 15) marks[i].y = marks[i - 1].y - 15;
    for (const m of marks) svgEl("text", { x: x1 - 4, y: Math.max(12, m.y), "text-anchor": "end", class: "co-marklabel", style: { fill: m.color }, text: fitText(m.text, x1 - x0 - 8) }, gMarks);
    V = { svg, gLayers, gSel, hatch, x0, x1, rects: [] };
  }

  // draw only the units within [scrollTop - Hc, scrollTop + 2Hc]
  function drawLayers(force) {
    if (!V) return;
    const a = scrollEl.scrollTop - S.Hc, b = scrollEl.scrollTop + 2 * S.Hc;
    if (!force && a >= S.drawn[0] - 1 && b <= S.drawn[1] + 1) return;
    S.drawn = [a - S.Hc, b + S.Hc];
    const [da, db] = S.drawn;
    const g = V.gLayers;
    while (g.firstChild) g.removeChild(g.firstChild);
    V.rects = []; V.labels = [];
    const { x0, x1, hatch } = V, w = x1 - x0;
    for (let ui = 0; ui < S.units.length; ui++) {
      const u = S.units[ui];
      const yt = pxOf(u.y1), yb = pxOf(u.y0);
      if (yb < da || yt > db) continue;
      const hgt = yb - yt;
      if (u.items[0].kind === "frame") {
        svgEl("rect", { x: x0 + 1, y: yt, width: w - 2, height: Math.max(0, hgt), "stroke-dasharray": "4 3", class: "nw-seg", "data-u": ui, "data-k": "frame", "data-s": "frame",
          style: { fill: "none", stroke: "var(--faint)", strokeWidth: weights().thin } }, g);
        if (hgt >= 16) svgEl("text", { x: x0 + 8, y: yt + hgt / 2 + 4, class: "nw-lbl m", text: fitText(`frame: system prompt + tools · ${fmtK(u.tokens)} (estimate)`, w - 16) }, g);
        continue;
      }
      const gap = hgt >= 4 ? 1 : 0;
      let sx = x0;
      const tot = u.tokens || 1;
      u.segs.forEach((s, si) => {
        const sw = si === u.segs.length - 1 ? x1 - sx : (u.tokens > 0 ? w * s.tokens / tot : w / u.segs.length);
        const info = keyInfo(s.key);
        const color = s.priv ? PRIVATE_COLOR : s.key === "ferry-index" ? FERRY_COLOR : info.color;
        const op = s.priv ? 1 : (info.alpha ?? 1) * (u.ghost ? 0.45 : 1);
        const r = svgEl("rect", { x: sx, y: yt, width: Math.max(0, sw - (u.segs.length > 1 && si < u.segs.length - 1 ? 1 : 0)), height: Math.max(0.6, hgt - gap),
          class: "nw-seg", "data-u": ui, "data-k": s.key, "data-s": s.sfam, style: { fill: color, opacity: op } }, g);
        V.rects.push(r);
        if (s.est) { const hr = svgEl("rect", { x: sx, y: yt, width: Math.max(0, sw), height: Math.max(0.6, hgt - gap), fill: hatch, class: "nw-seg", "data-u": ui, "data-k": s.key, "data-s": s.sfam, "pointer-events": "none" }, g); V.rects.push(hr); }
        sx += sw;
      });
      if (hgt >= 17) {
        const it = u.items[0];
        let t;
        const narrow = w < 420;
        if (it.kind === "index") t = narrow ? `Ferry index of yeeted · ${fmtK(u.tokens)}` : `Carried by Ferry: the index of what was yeeted · ${fmtK(u.tokens)} (estimate)`;
        else if (it.kind === "attach") t = narrow || w < 700 ? `Attachments · ${fmtK(u.tokens)}` : `Harness attachments (spread through, not listed) · ${fmtK(u.tokens)}`;
        else if (u.run) t = `${fmt(u.items.length)} small events · ${fmtK(u.tokens)}`;
        else t = `${it.priv ? "Private" : keyInfo(it.type).label} · ${fmtK(u.tokens)}${it.i != null ? " · #" + it.i : ""}`;
        const te = svgEl("text", { x: x0 + 8, y: yt + Math.min(hgt / 2 + 4, 16), class: "nw-lbl", text: fitText(t, w - 16) }, g);
        if (hgt > 40) V.labels.push({ el: te, yt, yb });   // tall band: its label follows the scroll
      }
    }
    applyHighlight();
    paintSelection();
    stickLabels();
  }
  function stickLabels() {
    if (!V || !V.labels) return;
    const top = scrollEl.scrollTop + 18;
    for (const l of V.labels) l.el.setAttribute("y", Math.max(l.yt + 16, Math.min(l.yb - 8, top)));
  }
  const fitText = (t, px) => { const n = Math.floor(px / 6.6); return t.length > n ? t.slice(0, Math.max(1, n - 1)) + "…" : t; };

  function drawGauge() {
    gaugeEl.innerHTML = "";
    const w8 = weights();
    const Hc = S.Hc, Wg = gaugeEl.clientWidth || 58, k = (Hc - PAD_TOP - PAD_BOT) / S.T;
    const gp = tok => Hc - PAD_BOT - tok * k;
    const svg = svgEl("svg", { width: Wg, height: Hc, viewBox: `0 0 ${Wg} ${Hc}`, class: "co-svg" }, gaugeEl);
    const bx = 2, bw = 18;
    const d = S.data, sp = d.setpoints || {}, win = d.declared_window, ctx = pick(d, "latest_reading.ctx", null);
    svgEl("rect", { x: bx - 0.5, y: win ? gp(win) : PAD_TOP, width: bw + 1, height: (win ? gp(0) - gp(win) : 0) + 0.5, style: { fill: "var(--surface)", stroke: "var(--window)", strokeWidth: w8.thin } }, svg);
    const g = svgEl("g", {}, svg);
    for (const u of S.gUnits) {
      const yt = gp(u.y1), h = gp(u.y0) - yt;
      if (u.items[0].kind === "frame") { svgEl("rect", { x: bx, y: yt, width: bw, height: h, style: { fill: "none", stroke: "var(--faint)" }, "stroke-dasharray": "2 2" }, g); continue; }
      const dom = u.segs.reduce((a, b) => (b.tokens > a.tokens ? b : a), u.segs[0]);
      const info = keyInfo(dom.key);
      svgEl("rect", { x: bx, y: yt, width: bw, height: Math.max(0.5, h), class: "nw-seg", "data-k": dom.key, "data-s": dom.sfam,
        style: { fill: dom.priv ? PRIVATE_COLOR : dom.key === "ferry-index" ? FERRY_COLOR : info.color, opacity: (dom.priv ? 1 : info.alpha ?? 1) * (u.ghost ? 0.45 : 1) } }, g);
    }
    const marks = [];
    const mk = (v, color, dash) => {
      if (v == null || !isFinite(v)) return;
      svgEl("line", { x1: 0, x2: bw + 6, y1: gp(v), y2: gp(v), "stroke-dasharray": dash, "stroke-width": w8.seam, style: { stroke: color } }, svg);
      marks.push({ y: gp(v) + 4, text: fmtK(v), color });
    };
    mk(win, "var(--window)", null); mk(sp.trigger, "var(--trigger)", "4 2"); mk(sp.target, "var(--target)", "4 2"); mk(ctx, "var(--ink)", null);
    marks.sort((a, b) => a.y - b.y);
    for (let i = 1; i < marks.length; i++) if (marks[i].y < marks[i - 1].y + 13) marks[i].y = marks[i - 1].y + 13;
    for (const m of marks) svgEl("text", { x: bw + 8, y: m.y, class: "co-marklabel", style: { fill: m.color, fontSize: "11px" }, text: m.text }, svg);
    S.brush = svgEl("rect", { x: 0.5, width: bw + 3, rx: 2, style: { fill: "var(--ink)", fillOpacity: 0.1, stroke: "var(--ink)", strokeWidth: w8.seam } }, svg);
    S.gp = gp; S.gk = k;
  }
  function paintBrush() {
    if (!S.brush || !S.gp) return;
    const a = tokAt(scrollEl.scrollTop), b = tokAt(scrollEl.scrollTop + S.Hc);
    const y0 = S.gp(Math.min(S.T, a)), y1 = S.gp(Math.max(0, b));
    S.brush.setAttribute("y", y0);
    S.brush.setAttribute("height", Math.max(3, y1 - y0));
  }

  /* ---------------- "What it's made of" + "Who put it there" ---------------- */
  function renderLegend() {
    const d = S.data, ctx = pick(d, "latest_reading.ctx", null);
    const rows = new Map();
    for (const it of S.items) {
      if (it.kind === "frame") continue;
      const r = rows.get(it.key) || { key: it.key, fam: it.fam, n: 0, tokens: 0, est: 0, sub: new Map() };
      r.n++; r.tokens += it.tokens; if (it.est) r.est++;
      if (it.key === "tool-call:*") { const nm = shortTool(it.type.slice(10)); r.sub.set(nm, (r.sub.get(nm) || 0) + it.tokens); }
      rows.set(it.key, r);
    }
    const list = [...rows.values()].sort((a, b) => (FAM_IDX[a.fam] - FAM_IDX[b.fam]) || (b.tokens - a.tokens));
    // second witness: the server's by_type summary vs our own sum of the layers
    const srv = new Map();
    for (const [t, v] of Object.entries(d.by_type || {})) {
      const k = t === "private" ? "private" : t.startsWith("tool-call:") ? "tool-call:*" : t;
      srv.set(k, (srv.get(k) || 0) + (+v.tokens || 0));
    }
    let differ = 0, compared = 0, worst = 0;
    for (const r of list) {
      if (r.key === "attach") continue;
      compared++;
      const s = srv.get(r.key);
      const diff = s == null ? r.tokens : Math.abs(s - r.tokens);
      if (diff > 1) { differ++; worst = Math.max(worst, diff); }
    }
    for (const k of srv.keys()) if (!rows.has(k)) { differ++; compared++; }
    let html = `<p class="nw-note">Share of the measured ${fmtK(ctx)}; the layers add up to it. Solid = measured total, split by characters. ${estimateSwatchHTML()}striped = estimate (a share of the reading after Ferry's injection, or chars ÷ 2.7). Ghosted = thinking from before the injection: may be gone (HYPOTHESIS). Tap a row to highlight it in the vessel.</p><div class="nw-rows nw-cols">`;
    let lastFam = null;
    for (const r of list) {
      const info = keyInfo(r.key);
      if (r.fam !== lastFam) { html += `<div class="nw-fam">${esc((FAMILIES[r.fam] || FAMILIES.other).short)}</div>`; lastFam = r.fam; }
      const sw = r.key === "private" ? swatchHTML({ color: PRIVATE_COLOR }) : r.key === "ferry-index" ? swatchHTML({ color: FERRY_COLOR }, { hatch: r.est > 0 }) : swatchHTML({ color: info.color, alpha: info.alpha }, { hatch: r.est === r.n && r.n > 0 });
      let sub = "";
      if (r.sub.size) {
        const top = [...r.sub.entries()].sort((a, b) => b[1] - a[1]);
        sub = top.slice(0, 3).map(([n, t]) => `${esc(n)} ${fmtK(t)}`).join(" · ") + (top.length > 3 ? ` · +${top.length - 3} more` : "");
      }
      html += `<button type="button" class="nw-row" data-hk="${esc(r.key)}" aria-pressed="false">${sw}
        <span class="nm">${esc(info.label)}${sub ? `<small>${sub}</small>` : `<small class="num">${fmt(r.n)} ${r.n === 1 ? "layer" : "layers"}</small>`}</span>
        <span class="tk num">${fmtK(r.tokens)}</span><span class="sh num">${ctx ? fmtPct(r.tokens / ctx) : "—"}</span></button>`;
    }
    html += `</div>
      <p class="nw-check${differ ? " bad" : ""} num">${differ
        ? `Check failed: ${differ} of ${compared} types differ between the server's summary and the layers (worst ${fmt(Math.round(worst))} tokens). Trust neither until this is explained.`
        : `Checked: ${differ} of ${compared} types differ between the server's summary and the sum of the layers.`}${rows.has("attach") ? " (Harness attachments are not in that summary, so they are not compared.)" : ""}</p>`;
    legendEl.innerHTML = html;
    aside(made).textContent = `${fmt(list.length)} types${differ ? " · check failed" : ""}`;
    aside(made).classList.toggle("bad", !!differ);
    S.legendRows = list;
  }

  function renderSpeakers() {
    const d = S.data, ctx = pick(d, "latest_reading.ctx", null);
    const m = new Map();
    for (const it of S.items) {
      if (it.kind === "frame") continue;
      const r = m.get(it.sfam) || { s: it.sfam, n: 0, tokens: 0 };
      r.n++; r.tokens += it.tokens; m.set(it.sfam, r);
    }
    const order = [...FAMILY_ORDER, "attach"];
    const list = [...m.values()].sort((a, b) => order.indexOf(a.s) - order.indexOf(b.s));
    const sum = list.reduce((a, b) => a + b.tokens, 0) || 1;
    let html = `<div class="nw-bar" role="img" aria-label="Shares by who put it there">${list.map(r => { const i = spkInfo(r.s);
      return `<span data-hs="${esc(r.s)}" title="${esc(spkShort(r.s))} ${ctx ? fmtPct(r.tokens / ctx) : ""}" style="width:${(100 * r.tokens / sum).toFixed(2)}%;background:${i.color};opacity:${i.alpha}"></span>`; }).join("")}</div><div class="nw-rows nw-cols">`;
    for (const r of list) {
      const i = spkInfo(r.s);
      html += `<button type="button" class="nw-row" data-hs="${esc(r.s)}" aria-pressed="false">${swatchHTML({ color: i.color, alpha: i.alpha })}
        <span class="nm">${esc(spkShort(r.s))}<small class="num">${fmt(r.n)} ${r.n === 1 ? "layer" : "layers"}</small></span>
        <span class="tk num">${fmtK(r.tokens)}</span><span class="sh num">${ctx ? fmtPct(r.tokens / ctx) : "—"}</span></button>`;
    }
    html += `</div><p class="nw-note">Shares are of the measured reading. The frame (${fmtK(pick(d, "totals.frame_tokens_estimate", null))}, an estimate) is nobody's and is not listed. Tap a row to highlight it in the vessel.</p>`;
    spkEl.innerHTML = html;
    const big = list.filter(r => r.s !== "attach").sort((a, b) => b.tokens - a.tokens)[0];
    aside(who).textContent = big && ctx ? `${(FAMILIES[big.s] || FAMILIES.other).short} ${fmtPct(big.tokens / ctx, 0)}` : "";
  }

  /* ---------------- highlight ---------------- */
  function setHL(h) { S.hl = h; applyHighlight(); }
  function applyHighlight() {
    const h = S.hl || S.pin;
    el.querySelectorAll(".nw-gauge .nw-seg, .nw-scroll .nw-seg").forEach(r => {
      const on = !h || (h.kind === "k" ? r.dataset.k === h.v : r.dataset.s === h.v);
      r.classList.toggle("dim", !on);
    });
    el.querySelectorAll(".nw-row").forEach(b => {
      const k = b.dataset.hk ?? null, s = b.dataset.hs ?? null;
      b.setAttribute("aria-pressed", String(!!S.pin && ((S.pin.kind === "k" && k === S.pin.v) || (S.pin.kind === "s" && s === S.pin.v))));
    });
    // the highlight box sits under the vessel, so it is visible whichever section the row was in
    if (!S.pin) { hlEl.hidden = true; hlEl.innerHTML = ""; return; }
    const its = S.items.filter(x => x.kind === "event" && (S.pin.kind === "k" ? x.key === S.pin.v : x.sfam === S.pin.v));
    const t = its.reduce((a, b) => a + b.tokens, 0), ctx = pick(S.data, "latest_reading.ctx", null);
    const name = S.pin.kind === "k" ? keyInfo(S.pin.v).label : spkShort(S.pin.v);
    hlEl.hidden = false;
    hlEl.innerHTML = `<span>Highlighting <b>${esc(name)}</b>: <span class="num">${fmt(its.length)} layers, ${fmtK(t)}${ctx ? " (" + fmtPct(t / ctx) + ")" : ""}</span>.</span>
      ${its.some(x => x.seq != null) ? `<button type="button" data-selall>Select these ${fmt(its.filter(x => x.seq != null).length)}</button>` : ""}<button type="button" data-unpin>Clear highlight</button>`;
  }
  function onRowEnter(ev) { const b = ev.target.closest(".nw-row"); if (!b || ev.pointerType === "touch") return; setHL(b.dataset.hk != null ? { kind: "k", v: b.dataset.hk } : { kind: "s", v: b.dataset.hs }); }
  function onRowLeave(ev) { if (ev.pointerType === "touch") return; setHL(null); }
  secEl.addEventListener("pointerover", onRowEnter);
  secEl.addEventListener("pointerout", ev => { if (ev.target.closest(".nw-row") && !ev.relatedTarget?.closest?.(".nw-row")) onRowLeave(ev); });
  secEl.addEventListener("click", ev => {
    const b = ev.target.closest(".nw-row"); if (!b) return;
    const h = b.dataset.hk != null ? { kind: "k", v: b.dataset.hk } : { kind: "s", v: b.dataset.hs };
    S.pin = S.pin && S.pin.kind === h.kind && S.pin.v === h.v ? null : h;
    S.hl = null; applyHighlight();
  });
  hlEl.addEventListener("click", ev => {
    const b = ev.target.closest("button"); if (!b) return;
    if (b.hasAttribute("data-unpin")) { S.pin = null; S.hl = null; applyHighlight(); }
    else if (b.hasAttribute("data-selall") && S.pin) {
      const its = S.items.filter(x => x.kind === "event" && x.seq != null && (S.pin.kind === "k" ? x.key === S.pin.v : x.sfam === S.pin.v));
      sel.addMany(its.map(selItem));
    }
  });

  /* ---------------- selection ---------------- */
  const selItem = it => ({ seq: it.seq, i: it.i, type: it.type, tokens: it.tokensNull ? null : it.tokens, provenance: it.provenance, ts: it.ts, private: it.priv });
  // an item as an event record, for the shared tooltip (common.js eventTipHTML: the same as Events and Voice)
  const asEvent = it => ({ i: it.i, seq: it.seq, ts: it.ts, type: it.type, speaker: it.speaker, private: it.priv,
                           tokens: it.tokensNull ? null : it.tokens, provenance: it.provenance, chars: it.chars, dur_s: it.dur_s });
  let selRaf = 0;
  sel.subscribe(() => { cancelAnimationFrame(selRaf); selRaf = requestAnimationFrame(() => { paintSelection(); paintSelBar(); }); });
  // the chip under the vessel: what is selected, what it is for, and the two ways on
  function paintSelBar() {
    const n = sel.size;
    aside(act).textContent = n ? `${fmt(n)} selected` : "nothing selected";
    aside(act).classList.toggle("on", !!n);
    if (!n || !S.data || S.err) { selbarEl.hidden = true; selbarEl.innerHTML = ""; return; }
    let tok = 0, blank = 0, est = false;
    for (const it of sel.items()) { if (it.tokens == null) blank++; else tok += +it.tokens; if (String(it.provenance || "").startsWith("estimate")) est = true; }
    selbarEl.hidden = false;
    selbarEl.innerHTML = `<div class="nw-chip" role="status"><span class="nw-chipn num">${fmt(n)} ${n === 1 ? "layer" : "layers"} selected</span>
        <span class="co-muted num">${blank === n ? "size unknown" : (blank ? "≥ " : "") + fmtK(tok) + (est ? " (some estimated)" : "")}</span>
        <button type="button" data-propose>Propose yeet / yoink</button><button type="button" data-clearsel>Clear</button></div>
      <p class="nw-note">Selecting points at layers so the page can draft a request to ${sayHTML("{obj}")} (yeet = move to the archive). Nothing changes until a person sends it.</p>`;
  }
  selbarEl.addEventListener("click", ev => {
    const b = ev.target.closest("button"); if (!b) return;
    if (b.hasAttribute("data-clearsel")) sel.clear();
    else if (b.hasAttribute("data-propose")) { act.setOpen(true); requestAnimationFrame(() => act.el.scrollIntoView({ block: "start", behavior: "smooth" })); }
  });
  function paintSelection() {
    if (!V) return;
    const g = V.gSel, w8 = weights();
    while (g.firstChild) g.removeChild(g.firstChild);
    if (!sel.size) return;
    const [da, db] = S.drawn;
    for (const u of S.units) {
      const yt = pxOf(u.y1), yb = pxOf(u.y0);
      if (yb < da || yt > db) continue;
      const ev = u.items.filter(x => x.kind === "event" && x.seq != null);
      if (!ev.length) continue;
      const n = ev.filter(x => sel.has(x.seq)).length;
      if (!n) continue;
      const full = n === ev.length;
      const o = w8.outline;
      if (full && yb - yt >= 5) svgEl("rect", { x: V.x0 + o / 2, y: yt + o / 2, width: V.x1 - V.x0 - o, height: yb - yt - o, style: { fill: "none", stroke: "var(--ink)", strokeWidth: o } }, g);
      // gutter mark: solid = all of this band selected, hollow = some of it
      svgEl("rect", { x: 1.5, y: yt + 0.5, width: GUT_L - 4, height: Math.max(2, yb - yt - 1), rx: 1.5,
        style: full ? { fill: "var(--ink)" } : { fill: "none", stroke: "var(--ink)", strokeWidth: w8.thin } }, g);
    }
  }
  function unitAt(clientY) {
    const r = V.svg.getBoundingClientRect(), tok = tokAt(clientY - r.top);
    let lo = 0, hi = S.units.length - 1;
    while (lo <= hi) { const m = (lo + hi) >> 1, u = S.units[m]; if (tok < u.y0) hi = m - 1; else if (tok >= u.y1) lo = m + 1; else return u; }
    return null;
  }
  function tipHTML(u, touch) {
    const it = u.items[0];
    if (it.kind === "frame") return `<b>Frame: system prompt + tool definitions</b><br><span class="num">${fmt(Math.round(u.tokens))}</span> tokens, estimated: the first reading after the compaction minus everything written before it. Not selectable.`;
    if (it.kind === "index") return `<b>Carried by Ferry: the index of what was yeeted</b><br><span class="num">${fmt(Math.round(u.tokens))}</span> tokens, estimated (chars ÷ 2.7). One short line per yeeted turn; the yeeted content itself is in the archive. Not selectable.`;
    if (it.kind === "attach") return `<b>Harness attachments</b><br><span class="num">${fmt(Math.round(u.tokens))}</span> tokens, weighed by the same measured share but not listed as events. They are spread through the window; drawn here as one band. Not selectable.`;
    const ghost = u.ghost ? `<br><span style="color:var(--warn)">Written before Ferry's injection: may no longer be in the window (HYPOTHESIS).</span>` : "";
    const how = touch ? "Tap again to select or unselect." : "Click to select or unselect.";
    if (!u.run) return eventTipHTML(asEvent(it), { ctx: false, extra: `${ghost}<div class="co-small co-muted">${how}</div>` });
    const ev = u.items, first = ev[0], last = ev[ev.length - 1];
    const segs = u.segs.slice(0, 5).map(s => `${s.priv ? "Private" : esc(keyInfo(s.key).label)} <span class="num">×${s.n} · ${fmtK(s.tokens)}</span>`).join("<br>");
    return `<b>${fmt(ev.length)} small events, merged</b> (each thinner than ${MIN_PX} px here; zoom in to separate them)<br>
      <span class="num">#${first.i ?? "—"}–#${last.i ?? "—"} · ${tUTC(first.ts)}–${tUTC(last.ts)} · ${fmt(Math.round(u.tokens))} tokens</span><br>${segs}${u.segs.length > 5 ? `<br>+${u.segs.length - 5} more types` : ""}${ghost}<br><span class="co-muted">${touch ? "Tap again to select or unselect all of them." : "Click to select or unselect all of them."}</span>`;
  }
  function toggleUnit(u) {
    const ev = u.items.filter(x => x.kind === "event" && x.seq != null);
    if (!ev.length) return;
    const all = ev.every(x => sel.has(x.seq));
    if (all) sel.removeMany(ev.map(x => x.seq));
    else sel.addMany(ev.filter(x => !sel.has(x.seq)).map(selItem));
  }
  let lastPT = "mouse";
  scrollEl.addEventListener("pointerdown", ev => { lastPT = ev.pointerType; });
  scrollEl.addEventListener("pointermove", ev => {
    if (ev.pointerType === "touch" || !V || drag) return;
    const u = unitAt(ev.clientY);
    if (u) tip.show(tipHTML(u, false), ev.clientX, ev.clientY); else tip.hide();
  });
  scrollEl.addEventListener("pointerleave", () => { if (lastPT !== "touch") tip.hide(); });
  // the last band picked: a link to the same event on the Events tab (the details live there)
  function showPicked(u) {
    const evs = u.items.filter(x => x.kind === "event" && x.i != null);
    if (!evs.length) { pickedEl.hidden = true; S.picked = null; return; }
    const a = evs[0], b = evs[evs.length - 1];
    S.picked = { i: a.i, j: b.i, n: evs.length };
    pickedEl.hidden = false;
    pickedEl.innerHTML = `<span class="co-small co-muted">Picked: <span class="num">#${esc(a.i)}${b !== a ? "–#" + esc(b.i) : ""}</span> ${b === a ? esc(eventLabel(asEvent(a))) : fmt(evs.length) + " events"}</span>
      <button type="button" data-goev="${esc(a.i)}">${b === a ? "Open on Events →" : "First of them on Events →"}</button>`;
  }
  pickedEl.addEventListener("click", ev => { const b = ev.target.closest("[data-goev]"); if (b) api.navigate("events", { i: b.dataset.goev }); });
  scrollEl.addEventListener("click", ev => {
    if (!V) return;
    const u = unitAt(ev.clientY);
    if (!u) { tip.hide(); S.focus = null; return; }
    showPicked(u);
    if (lastPT === "touch") {
      if (S.focus === u) toggleUnit(u);
      S.focus = u;
      tip.show(tipHTML(u, true), ev.clientX, ev.clientY);
    } else toggleUnit(u);
  });
  let sRaf = 0;
  scrollEl.addEventListener("scroll", () => {
    cancelAnimationFrame(sRaf);
    sRaf = requestAnimationFrame(() => { drawLayers(false); stickLabels(); paintBrush(); });
    if (!drag) { tip.hide(); S.focus = null; }
  }, { passive: true });

  /* ---------------- touch + mouse: the shared helper (SHELL §9.6) ---------------- */
  // One finger: left to the browser (oneFinger "none"): the vessel's own scroll with a mouse/trackpad, the
  // PAGE's scroll on a touch screen (the vessel is overflow-y:hidden there, so it cannot trap the thumb).
  // Two fingers: pinch = zoom, drag = pan, both at once, around the fingers. A mouse drag pans.
  // The anchor: the token under the fingers stays under the fingers, EXCEPT when the fingers are on
  // the empty part of the window above the newest layer: then the newest layer is the anchor.
  let drag = null, zRaf = 0, zPend = null;
  function queueZoom(z, anchor) {
    zPend = { z, anchor };
    if (zRaf) return;
    zRaf = requestAnimationFrame(() => {
      zRaf = 0; const p = zPend; zPend = null; if (!p || !S.data || S.err) return;
      const nz = clampZ(p.z);
      if (Math.abs(nz - S.zoom) < 1e-3) { scrollEl.scrollTop = Math.max(0, pxOf(p.anchor.tok) - p.anchor.y); return; }   // pure pan
      S.zoom = nz;
      layout({ anchor: p.anchor, zoomOnly: true });
    });
  }
  function anchorAt(y) {              // y: px from the top of the scroll viewport
    const tok = tokAt(scrollEl.scrollTop + y);
    if (tok > S.stackTop) return { tok: S.stackTop, y: pxOf(S.stackTop) - scrollEl.scrollTop };
    return { tok, y };
  }
  gestures(scrollEl, {
    oneFinger: "none",
    start(g) {
      if (!S.data || S.err || !V) { drag = null; return; }
      drag = { n: g.n, zoom: S.zoom, top: scrollEl.scrollTop, a: anchorAt(g.y0), pt: g.pointerType };
      if (g.n >= 2) tip.hide();
    },
    move(m) {
      if (!drag) return;
      if (m.n >= 2) queueZoom(drag.zoom * m.scale, { tok: drag.a.tok, y: drag.a.y + (m.y - m.y0) });
      else if (m.pointerType === "mouse") { tip.hide(); scrollEl.scrollTop = drag.top - m.dy; }
    },
    end() { drag = null; },
  });
  // desktop: ctrl + wheel is how a trackpad pinch arrives; a plain wheel scrolls the vessel as usual
  scrollEl.addEventListener("wheel", ev => {
    if (!ev.ctrlKey || !S.data || S.err) return;
    ev.preventDefault();
    const r = scrollEl.getBoundingClientRect();
    const base = zPend ? zPend.z : S.zoom;
    // a mouse notch (deltaY ≈ 100) ≈ ×1.35; a trackpad pinch sends many small deltas
    queueZoom(base * Math.pow(1.003, -ev.deltaY), zPend ? zPend.anchor : anchorAt(ev.clientY - r.top));
  }, { passive: false });

  // gauge: press / drag to move the vessel's view
  let gDrag = false;
  const gaugeTo = ev => {
    if (!S.gp) return;
    const r = gaugeEl.getBoundingClientRect();
    const tok = (S.Hc - PAD_BOT - (ev.clientY - r.top)) / S.gk;
    scrollEl.scrollTop = Math.max(0, pxOf(Math.max(0, Math.min(S.T, tok))) - S.Hc / 2);
  };
  gaugeEl.addEventListener("pointerdown", ev => { gDrag = true; gaugeEl.setPointerCapture(ev.pointerId); gaugeTo(ev); });
  gaugeEl.addEventListener("pointermove", ev => { if (gDrag) gaugeTo(ev); });
  const gEnd = () => { gDrag = false; };
  gaugeEl.addEventListener("pointerup", gEnd); gaugeEl.addEventListener("pointercancel", gEnd);

  // zoom controls: − / + step through the powers of two, anchored by newestAnchor()
  $("[data-ctl]").addEventListener("click", ev => {
    const b = ev.target.closest("button"); if (!b || !S.data || S.err) return;
    if (b.dataset.z) {
      const z = S.zoom, up = +b.dataset.z > 0;
      const nz = up ? (ZOOMS.find(v => v > z * 1.01) ?? zMax()) : ([...ZOOMS].reverse().find(v => v < z / 1.01) ?? 1);
      if (Math.abs(clampZ(nz) - z) < 1e-3) return;
      S.zoom = clampZ(nz); layout();
    } else if (b.hasAttribute("data-fit")) { S.zoom = 1; layout({ anchor: { tok: S.T, y: 0 } }); scrollEl.scrollTop = 0; }
    else if (b.hasAttribute("data-top")) scrollToNewest();
  });

  const disconnect = observeWidth(chartEl, () => { if (S.data && !S.err && api.isActive()) { layout(); fitScale(); } });
  // names are config: relabel without waiting for new data (the shell's refresh() would see no change)
  const unNames = api.onNames ? api.onNames(() => { if (S.data && !S.err) { renderLegend(); renderSpeakers(); applyHighlight(); drawLayers(true); } }) : () => {};
  load();
  return {
    refresh() {
      // a refresh that adds layers keeps what the reader is looking at: the stack is
      // bottom-anchored, so the same scrollTop offset from the BOTTOM shows the same tokens.
      const fromBottom = S.H ? S.H - scrollEl.scrollTop : null, wasTop = S.H && scrollEl.scrollTop <= pxOf(S.stackTop);
      const before = S.sig;
      return load().then(() => {
        if (S.sig !== before && fromBottom != null && !S.err) {
          if (wasTop) scrollToNewest(); else scrollEl.scrollTop = Math.max(0, S.H - fromBottom);
          drawLayers(true); paintBrush();
        }
      });
    },
    resize() { if (S.data && !S.err) { renderHead(); layout(); } },
    shown() { if (S.data && !S.err) { layout(); fitScale(); } },
    hidden() { tip.hide(); },
    unmount() { disconnect(); prop.destroy(); unNames(); },
    // breadcrumbs (SHELL §9.5): come back to the same zoom, the same layers in view, the same highlight
    // v0.4 integration: the picked band and the selection ride along too, so a view the shell re-creates
    // comes back whole (while the tab stays mounted they are simply still there).
    snapshot() { return S.H ? { zoom: S.zoom, tok: tokAt(scrollEl.scrollTop), pin: S.pin, picked: S.picked, sel: sel.ids() } : null; },
    restore(snap) {
      if (!snap || !S.data || S.err) return;
      S.zoom = clampZ(+snap.zoom || DEFAULT_ZOOM); S.pin = snap.pin || null; S.firstScroll = false;
      layout({ anchor: { tok: +snap.tok, y: 0 } });
      if (snap.picked && !S.picked) {
        const items = S.items.filter(x => x.kind === "event" && x.i != null && x.i >= snap.picked.i && x.i <= snap.picked.j);
        if (items.length) showPicked({ items });
      }
      if (Array.isArray(snap.sel) && snap.sel.length && !sel.size) {
        const want = new Set(snap.sel);
        sel.addMany(S.items.filter(x => x.kind === "event" && x.seq != null && want.has(x.seq)).map(selItem));
      }
    },
    crumbLabel() { return S.picked ? `#${S.picked.i}${S.picked.n > 1 ? "–#" + S.picked.j : ""}` : (sel.size ? `${sel.size} selected` : null); },
  };
}
