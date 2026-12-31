// tabs/ferry.js — DEBUG: "Is Ferry healthy, and what did it do?"
// v0.4 (spec 42-v04-spec.md, "Ferry"; Lupo L-07/L-08):
//   1. a BIG status light at the top (the shared ferryStatus() rule, the same one as the title-bar dot)
//      with one plain sentence; the numbers behind it sit in a twisty below.
//   2. the receipts: "curated request" is now "curated & sent"; every receipt kind, and the word
//      "receipts" itself, has a hover/tap definition (plus a glossary twisty).
//   3. the receipts strip is taller and chunkier (weights(), read at draw time).
//   4. "error: upstream 404; not a turn" is its own de-emphasised kind, "404 · not a turn", drawn in a
//      lane right under "curated & sent" and PAIRED with the curated & sent that follows it within
//      PAIR_S seconds. Only when the note says "not a turn"; every other error stays a red error. The
//      raw row is kept in the list (muted), with its raw note.
// Reads /api/v1/series, /api/v1/meta, /api/v1/witness and degrades field by field: missing is shown
// as missing, never as 0.
import { say, sayHTML, sayEl, curationSplitHTML, curationNo,
  esc, fmt, fmtK, fmtSigned, fmtDur, tUTC, shortModel, pick, arr, numHTML,
  TAG_OK, tagReq, FERRY_COLOR, ALARM_COLOR,
  createSVG, svgEl, scaleLinear, axisX, createTooltip, zoomPan, observeWidth,
  weights, ferryStatus,
} from "../common.js";

export const id = "ferry";
export const label = "Ferry";
export const group = "DEBUG";
export const question = "Is Ferry healthy, and what did it do?";
export const explain = "Ferry is the helper that makes room when {pos} mind gets full, and this is its receipt book, newest line on top.";

// A "not a turn" 404 pairs with the first curated & sent that follows it within this many seconds.
// STAMPED snapshots, not current numbers (the page counts live, both ways, in the glossary):
// 2026-11-28, 20 of 29 such 404s were followed by one within 2–43 s; 2026-11-29 (goldfish v0.4),
// 22 of 31, and 26 of 42 curated & sent had one before them. The next-nearest gap was 297 s both
// days, so 60 s sits in that empty stretch. The spec's "29/36, nearly every" does not hold: the page
// never says "nearly every", it prints both counts.
const PAIR_S = 60;
const NOT_A_TURN = /not a turn/i;

// Fixed lane order: [key, label, definition]. Anything else Ferry writes gets its own lane ("unknown: …").
// Definitions are in plain words (L-07: "is a curated request a .. bad thing?").
const KINDS = [
  ["curation", "curation",
    "Ferry made room: it moved the oldest part of {pos} context out to the archive (yeeted it) and left a one-line index of it in its place."],
  ["archive_write", "archive write",
    "The yeeted part was saved to disk, so it can be fetched back (yoinked) later."],
  ["request:injected", "curated & sent",
    "Ferry took the request Claude Code was about to send, swapped the old part for its curated version, and sent that to the model. This is Ferry doing its job: not an error, and not a request FOR a curation."],
  ["request:injected-nonmain", "injected · non-main call",
    "Ferry rewrote a request that its own stream column says was NOT {pos} main loop (a side call, or an agent's). It is not relief: {name} did not receive the curated version from it. (v0.5; Ferry's stream column, checked against the transcript.)"],
  ["error:not-a-turn", "404 · not a turn",
    "The model's server turned down a short follow-up request (1–2 new messages), most likely because it no longer held the earlier part. Claude Code then resends the full history, and that is the request Ferry curates and sends, usually seconds later. Expected, not a failure. (Measured 2026-11-28; the cause is an inference.)"],
  ["gate:held", "gate · held",
    "Ferry wanted to curate but a safety gate made it wait."],
  ["gate:locked_out", "gate · LOCKED OUT",
    "A safety lock switched curation off: Ferry passes requests through untouched until the lock clears."],
  ["gate:skipped", "gate · skipped",
    "Ferry looked and found nothing to rewrite (for example only 1–2 new messages)."],
  ["gate:cooldown", "gate · cooldown",
    "Ferry curated recently and is waiting out its minimum interval before it may curate again."],
  ["gate:other", "gate · other",
    "A gate row with a reason this page was not written for. The raw note is kept."],
  ["proxy_start", "proxy start",
    "Ferry started, and wrote down its settings (mode, trigger, target)."],
  ["restart", "restart",
    "Ferry was restarted."],
  ["error", "error",
    "Something went wrong between Ferry and the model's server (for example the connection was reset). The note says what. Red, because it is not part of the normal pattern."],
  ["fetch", "fetch",
    "{Name} fetched (yoinked) one archived piece back into {pos} context."],
  ["probe", "probe",
    "A health check of Ferry. Hidden by default."],
  ["alive", "alive",
    "Ferry's heartbeat: \"still running\". Hidden by default."],
];
const RECEIPTS_DEF = "One row per thing Ferry did, like a shop receipt: what, when, and the numbers. Newest on top.";
const UNKNOWN_DEF = "A kind of row this page was not written for. It gets its own lane, so nothing is hidden.";
const HIDDEN_BY_DEFAULT = new Set(["alive", "probe"]);
const ALARM_KINDS = new Set(["error", "gate:locked_out"]);
const SIDE_KINDS = new Set(["error:not-a-turn"]);   // de-emphasised, never red
// curated & sent is Ferry doing its job (L-07: "is a curated request a .. bad thing?"): drawn in the
// "ok" green, never in the pink/red family that reads as an alarm (v0.4 fix round, goldfish #9).
const SENT_COLOR = "var(--ok)";
const PAGE = 150;

const kindOf = e => e.type === "gate" ? "gate:" + (["held", "locked_out", "skipped", "cooldown"].includes(e.kind) ? e.kind : "other")
  : e.type === "error" && NOT_A_TURN.test(String(e.note || "")) ? "error:not-a-turn"
  : (e.known === false ? "unknown:" + e.type : e.type);
const kindLabel = k => (KINDS.find(x => x[0] === k) || [k, k.replace(/^unknown:/, "unknown: ")])[1];
const kindDef = k => say(k === "receipts" ? RECEIPTS_DEF : (KINDS.find(x => x[0] === k) || [0, 0, UNKNOWN_DEF])[2]);
// Lane labels for narrow screens: at most two short lines, never truncated.
const SHORT = { "curation": "curation", "archive_write": "archive", "request:injected": "curated &\nsent",
  "request:injected-nonmain": "injected\nnon-main",
  "error:not-a-turn": "404 ·\nnot a turn", "gate:held": "held", "gate:locked_out": "LOCKED", "gate:skipped": "skipped",
  "gate:cooldown": "cooldown", "gate:other": "gate ?", "proxy_start": "start", "restart": "restart", "error": "error",
  "fetch": "fetch", "probe": "probe", "alive": "alive" };
const laneLabel = (k, narrow) => narrow ? (SHORT[k] || "?" + k.replace(/^unknown:/, "").slice(0, 8)) : kindLabel(k);
const term = (k, text = kindLabel(k), cls = "") =>
  `<span class="fy-term${cls ? " " + cls : ""}" data-def="${esc(k)}" role="button" tabindex="0" title="${esc(kindDef(k))}">${esc(text)}</span>`;

export function mount(el, api) {
  const S = {
    series: null, meta: null, witness: null,
    seriesErr: null, metaErr: null, witnessErr: null,
    hidden: new Set(HIDDEN_BY_DEFAULT), shown: PAGE,
    dom: null, zoomed: false, flash: null, rows: [],
    badSince: null,          // {level, t}: when THIS page first saw a non-ok light (session-local)
    openedAt: Date.now() / 1000,
  };
  el.innerHTML = `
    <div class="fy-root">
      <section class="fy-light" data-light aria-live="polite"></section>
      <div data-banners></div>
      <details class="co-twisty fy-numbers" data-twisty="numbers" data-open-phone="false" open>
        <summary>The numbers behind it <span class="co-tw-aside num" data-numbers-aside></span></summary>
        <div class="co-twisty-body"><div class="fy-tiles" data-tiles></div></div>
      </details>
      <section class="fy-ledger" data-ledger-wrap>
        <div class="co-row fy-head"><h2>${term("receipts", "Receipts", "fy-term-h")}</h2><span class="co-muted co-small num" data-range></span>
          <span style="flex:1"></span><button type="button" data-reset hidden>Show all time</button></div>
        <p class="fy-lede co-small co-muted">${esc(RECEIPTS_DEF.split(":")[0])}. Tap or hover any kind to see what it means.</p>
        <div class="co-chart fy-strip" data-strip></div>
        <div class="co-row fy-chips" data-chips role="group" aria-label="Filter receipts by kind"></div>
        <details class="co-twisty" data-twisty="glossary">
          <summary>What each kind of receipt means <span class="co-tw-aside num" data-gloss-aside></span></summary>
          <div class="co-twisty-body"><dl class="fy-gloss" data-gloss></dl></div>
        </details>
        <ol class="fy-list" data-list aria-live="polite"></ol>
        <div class="co-row" style="justify-content:center"><button type="button" data-more hidden>Show more</button></div>
      </section>
      <details class="co-details" data-d="setpoints"><summary>Set-points and window</summary><div data-setpoints></div></details>
      <details class="co-details" data-d="canary"><summary>Data-format canary and unknown columns</summary><div data-canary></div></details>
      <details class="co-details" data-d="witness"><summary>Second witness: the transcript</summary><div data-witness></div></details>
    </div>
  `;
  const root = el.querySelector(".fy-root");
  const $ = s => el.querySelector(s);
  const strip = $("[data-strip]");
  const tip = createTooltip(strip);
  const defTip = createTooltip(root);
  defTip.el.classList.add("fy-deftip");
  let chart = null, geo = null;

  /* ---------------- data ---------------- */
  async function load(withWitness) {
    const [m, s] = await Promise.all([api.meta(true), api.get("api/v1/series")]);
    if (m.ok) { S.meta = m.data; S.metaErr = null; } else { S.meta = null; S.metaErr = m.message; }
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

  // One receipt per Ferry event row, plus curated & sent (injected) requests; then pair the 404s.
  function buildRows() {
    const s = S.series; const rows = [];
    if (s) {
      for (const e of arr(s.events)) rows.push({ ...e, k: kindOf(e) });
      const models = arr(s.models);
      // v0.5 (spec 43 C): Ferry's stream column decides when the row carries one (p[6]). An injection into a
      // call it labels NOT main is its own kind, never "curated & sent" and never relief.
      const addReq = (p, stream) => {
        if (!Array.isArray(p) || !(p[4] & 2)) return;
        const lab = p[6] ?? null, nonMain = lab !== null && lab !== "main";
        rows.push({ t: p[0], ctx: p[1], model: models[p[2]], seq: p[3], estimate: !!(p[4] & 1),
                    stream: lab === "main" ? "main (Ferry's stream column)" : nonMain ? `stream ${lab}` : stream,
                    k: nonMain ? "request:injected-nonmain" : "request:injected", type: "request", extra: p[5] || null });
      };
      arr(s.main).forEach(p => addReq(p, "chain"));
      arr(s.other_streams).forEach(p => addReq(p, "interleaved"));
      arr(s.side_calls).forEach(p => addReq(p, "side call"));
    }
    rows.sort((a, b) => (b.t - a.t) || ((b.seq ?? 0) - (a.seq ?? 0)));
    pair(rows);
    if (S.flash) S.flash = rows.find(r => r.k === S.flash.k && r.t === S.flash.t && r.seq === S.flash.seq) || null;
    S.rows = rows;
    const b = bounds();
    if (!S.zoomed || !S.dom) S.dom = b;
  }
  // Each "not a turn" 404 -> the FIRST curated & sent at or after it, within PAIR_S. Read-only labels:
  // r.pair (on the 404) and r.pre (on the request: the latest 404 paired to it).
  function pair(rows) {
    const asc = rows.slice().reverse();
    const reqs = asc.filter(r => r.k === "request:injected");
    let j = 0;
    for (const r of asc) {
      if (r.k !== "error:not-a-turn") continue;
      while (j < reqs.length && (reqs[j].t < r.t || (reqs[j].t === r.t && (reqs[j].seq ?? 0) < (r.seq ?? 0)))) j++;
      const q = reqs[j];
      if (q && q.t - r.t <= PAIR_S) { r.pair = q; q.pre = r; }
    }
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
    renderLight(); renderBanners(); renderTiles(); renderChips(); renderGlossary(); drawStrip(); renderList();
    if ($("[data-d=setpoints]").open) renderSetpoints();
    if ($("[data-d=canary]").open) renderCanary();
    if ($("[data-d=witness]").open) renderWitness();
  }

  /* ---- 1. the big light: ONE rule (ferryStatus), the same as the title-bar dot ---- */
  const WORD = { ok: "Healthy", held: "Held", down: "Down", unknown: "Could not look" };
  function renderLight() {
    const now = Date.now() / 1000;
    const st = ferryStatus(S.meta, now);
    if (st.level === "ok") S.badSince = null;
    else if (!S.badSince || S.badSince.level !== st.level) S.badSince = { level: st.level, t: now };
    const word = st.word === "stale" ? "Stale" : st.word === "locked out" ? "Locked out" : WORD[st.level];
    const h = pick(S.meta, "sources.health.data") || {};
    const lr = pick(S.series, "last_row");
    const sub = [];
    if (S.badSince) sub.push(S.badSince.t - S.openedAt < 30
      ? `${st.level === "unknown" ? "like this" : esc(st.word)} since this page opened (${tUTC(S.openedAt)}); it may have started earlier`
      : `first seen ${st.level === "unknown" ? "like this" : esc(st.word)} by this page at ${tUTC(S.badSince.t)}, ${fmtDur(now - S.badSince.t)} ago; it may have started earlier`);
    if (lr && lr.t) sub.push(`last Ferry row ${fmtDur(Math.max(0, now - lr.t))} ago`);
    else sub.push(`last Ferry row: ${S.seriesErr ? "could not read" : "none"}`);
    if (h.curation_mode !== undefined && h.curation_mode !== null) sub.push(`mode ${esc(h.curation_mode)}`);
    const sp = pick(S.meta, "setpoints.proxy_start");
    if (sp) sub.push(`trigger ${fmtK(sp.trigger)} → target ${fmtK(sp.target)}`);
    // Real errors over the last 24 h, numerator over the measured denominator; the 404 pattern is counted apart.
    if (S.rows.length) {
      const day = S.rows.filter(r => r.t >= now - 86400);
      const errs = day.filter(r => ALARM_KINDS.has(r.k)).length, nat = day.filter(r => r.k === "error:not-a-turn").length;
      sub.push(`last 24 h: <b>${fmt(errs)}</b> error${errs === 1 ? "" : "s"} of ${fmt(day.length)} receipts${nat ? ` · ${fmt(nat)} × ${term("error:not-a-turn")} (expected)` : ""}`);
    }
    const lit = { down: 0, held: 1, ok: 2 }[st.level];
    const lamps = ["down", "held", "ok"].map((lv, i) => `<span class="fy-lamp${i === lit ? " on" : ""}" style="--lc:var(--st-${lv})"></span>`).join("");
    const box = $("[data-light]");
    box.className = `fy-light lv-${st.level}`;
    box.style.setProperty("--st", st.color);
    box.innerHTML = `
      <div class="fy-signal" role="img" aria-label="Ferry status: ${esc(word)}">${lamps}${st.level === "unknown" ? `<span class="fy-q">?</span>` : ""}</div>
      <div class="fy-ltext">
        <div class="fy-word">${esc(word)}</div>
        <p class="fy-sentence">${esc(st.sentence)}</p>
        ${st.word === "locked out" ? `<p class="fy-sentence co-small">It clears when context falls below the target or rises past the re-arm level.</p>` : ""}
        <p class="fy-sub co-small co-muted num">${sub.join(" · ")}</p>
      </div>`;
  }

  function renderBanners() {
    const b = [];
    for (const e of [S.metaErr, S.seriesErr]) if (e) b.push(e);
    const ff = pick(S.series, "ferry_format");
    if (ff && ff.matches === false) {
      b.push(`Ferry's data format differs from what this page was written for: ${arr(ff.unknown_columns).length ? "unknown columns " + arr(ff.unknown_columns).join(", ") : ""}${arr(ff.unknown_columns).length && arr(ff.missing_columns).length ? " · " : ""}${arr(ff.missing_columns).length ? "missing " + arr(ff.missing_columns).join(", ") : ""}. A renamed column may be misread; see the canary below.`);
    }
    // v0.5 (spec 43 C): where Ferry's own main-chain label and the transcript disagree, say so here
    const curs = arr(pick(S.series, "curations", []));
    const dis = curs.filter(c => c.owner !== "helper" && arr(c.witness_disagreements).length);
    if (dis.length) b.push(`Ferry and the transcript disagree about the main chain for ${dis.length} of ${curs.length} curation${curs.length === 1 ? "" : "s"} (${dis.map(c => (c.n ? curationNo(c.n) : `at ${tUTC(c.t, true)}`)).join(", ")}). Open a curation receipt to see which row. Relief on this page comes from the transcript alone.`);
    $("[data-banners]").innerHTML = b.map(x => `<p class="banner">${esc(x)}</p>`).join("");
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
      t.push(tile("Last Ferry row", `${fmtDur(Math.max(0, age))} ago`, `${tUTC(lr.t, true)} · ${esc(lr.event)} · by this page's clock${age > 600 ? "<br><b>A duration, not a diagnosis:</b> no traffic, a stopped proxy and a stopped writer all look like this." : ""}`, age > 600 ? "warn" : ""));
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
    // one count, the server's (the same on Tide, Yeeted and Events); the receipts below list every row, whoever's it is
    const cc = pick(s, "curation_counts", null);
    t.push(cc && cc.state === "ok" ? tile("Curations", fmt(cc.landed), cs.length ? `${curationSplitHTML(cc)}${cc.last_landed_t ? `<br>last ${tUTC(cc.last_landed_t, true)}` : ""}` : "none in this file")
      : tile("Curations", "—", "whose they are could not be read"));
    $("[data-tiles]").innerHTML = t.join("");
    const flagged = t.filter(x => /fy-tile (warn|alarm)/.test(x)).length;
    $("[data-numbers-aside]").textContent = `${fmt(flagged)} of ${fmt(t.length)} to look at`;
  }

  function renderChips() {
    const counts = {};
    for (const r of S.rows) counts[r.k] = (counts[r.k] || 0) + 1;
    const ks = kindsPresent();
    const zero = KINDS.map(k => k[0]).filter(k => !counts[k] && k !== "request:injected" && k !== "request:injected-nonmain" && k !== "error:not-a-turn");
    $("[data-chips]").innerHTML = ks.map(k =>
      `<button type="button" class="co-chip${SIDE_KINDS.has(k) ? " fy-chip-side" : ""}" data-k="${esc(k)}" aria-pressed="${!S.hidden.has(k)}" title="${esc(kindDef(k))}"${ALARM_KINDS.has(k) ? ` style="border-color:${ALARM_COLOR}"` : ""}>${esc(kindLabel(k))} <span class="num co-muted">${fmt(counts[k])}</span></button>`
    ).join("") + (zero.length ? `<span class="co-small co-muted">no rows in file: ${zero.map(kindLabel).map(esc).join(", ")}</span>` : "");
  }
  $("[data-chips]").addEventListener("click", ev => {
    const b = ev.target.closest("button[data-k]"); if (!b) return;
    const k = b.dataset.k;
    S.hidden.has(k) ? S.hidden.delete(k) : S.hidden.add(k);
    S.shown = PAGE;
    renderChips(); drawStrip(); renderList();
  });

  function renderGlossary() {
    const counts = {};
    for (const r of S.rows) counts[r.k] = (counts[r.k] || 0) + 1;
    const keys = KINDS.map(k => k[0]).concat(kindsPresent().filter(k => !KINDS.some(x => x[0] === k)));
    const nat = S.rows.filter(r => r.k === "error:not-a-turn"), paired = nat.filter(r => r.pair).length;
    const sent = S.rows.filter(r => r.k === "request:injected"), preceded = sent.filter(r => r.pre).length;
    $("[data-gloss]").innerHTML = `<dt><b>receipts</b></dt><dd>${esc(RECEIPTS_DEF)}</dd>` + keys.map(k =>
      `<dt><b>${esc(kindLabel(k))}</b> <span class="co-muted num">${counts[k] ? fmt(counts[k]) + " in file" : "none in file"}</span></dt><dd>${esc(kindDef(k))}${k === "error:not-a-turn" && nat.length
        ? ` <span class="co-muted">In this file: ${fmt(paired)} of ${fmt(nat.length)} were followed by a curated &amp; sent within ${PAIR_S} s, and ${fmt(preceded)} of ${fmt(sent.length)} curated &amp; sent had one before them. The paired ones are drawn joined. A common pattern, not a rule.</span>` : ""}</dd>`).join("");
    $("[data-gloss-aside]").textContent = `${fmt(keys.length)} kinds`;
  }

  /* ---------------- receipts timeline (taller and chunkier: v0.4) ---------------- */
  function drawStrip() {
    const w = weights();
    const ks = kindsPresent().filter(k => !S.hidden.has(k));
    const narrow = strip.clientWidth < 560;
    const LH = Math.max(narrow ? 34 : 28, Math.round(w.strip + (narrow ? 12 : 16)));   // chunky: 40 phone / 44 desktop (v0.3: 26 / 30); two-line labels need 34
    const PT = 6, PB = 26;
    const PL = narrow ? 80 : 150, PR = 10;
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
    const lane = new Map(ks.map((k, i) => [k, PT + i * LH + LH / 2]));
    ks.forEach((k, i) => {
      const y = PT + i * LH + LH / 2;
      if (i % 2 === 0) svgEl("rect", { x: PL, y: PT + i * LH, width: W - PR - PL, height: LH, class: "fy-band" }, g);
      svgEl("line", { x1: PL, x2: W - PR, y1: y, y2: y, class: "co-grid" }, g);
      const lines = laneLabel(k, narrow).split("\n");
      const t = svgEl("text", { x: PL - 8, y: y + 4 - (lines.length - 1) * 7, "text-anchor": "end",
        class: "co-tick fy-lane" + (SIDE_KINDS.has(k) ? " fy-lane-side" : ALARM_KINDS.has(k) ? " fy-lane-alarm" : "") }, g);
      lines.forEach((ln, j) => svgEl("tspan", { x: PL - 8, dy: j ? 14 : 0, text: ln }, t));
    });
    const m = LH * 0.32;   // mark half-size
    // pairing connectors first, under the marks: 404 (side lane) -> its curated & sent
    const yN = lane.get("error:not-a-turn"), yQ = lane.get("request:injected");
    if (yN !== undefined && yQ !== undefined) {
      for (const r of S.rows) {
        if (r.k !== "error:not-a-turn" || !r.pair || r.pair.t < d0 || r.t > d1) continue;
        svgEl("line", { x1: x(r.t), y1: yN, x2: x(r.pair.t), y2: yQ, class: "fy-pairline", style: { strokeWidth: w.thin } }, g);
      }
    }
    for (const r of S.rows) {
      const y = lane.get(r.k); if (y === undefined || r.t < d0 || r.t > d1) continue;
      const px = x(r.t), col = ALARM_KINDS.has(r.k) ? ALARM_COLOR : FERRY_COLOR;
      if (r.k === "curation") svgEl("path", { d: `M${px - m * 1.25} ${y - m * 1.1}h${m * 2.5}l${-m * 1.25} ${m * 2.2}z`, style: { fill: col } }, g);
      else if (r.k === "request:injected") svgEl("path", { d: `M${px} ${y - m}l${m} ${m}l${-m} ${m}l${-m} ${-m}z`, class: "fy-sent", style: { stroke: SENT_COLOR, strokeWidth: w.outline } }, g);
      else if (r.k === "request:injected-nonmain") svgEl("path", { d: `M${px} ${y - m * 0.8}l${m * 0.8} ${m * 0.8}l${-m * 0.8} ${m * 0.8}l${-m * 0.8} ${-m * 0.8}z`, style: { fill: "none", stroke: "var(--muted)", strokeWidth: w.thin, strokeDasharray: "3 2" } }, g);
      else if (r.k === "error:not-a-turn") svgEl("circle", { cx: px, cy: y, r: Math.max(3, m * 0.5), class: "fy-side" }, g);
      else if (r.k === "error") {   // a cross: red AND a different shape, so it never relies on colour alone
        const c = m * 0.85;
        svgEl("path", { d: `M${px - c} ${y - c}L${px + c} ${y + c}M${px + c} ${y - c}L${px - c} ${y + c}`, style: { stroke: col, strokeWidth: w.outline * 1.3, strokeLinecap: "round" } }, g);
      }
      else if (r.k === "alive" || r.k === "probe") svgEl("line", { x1: px, x2: px, y1: y - m * 0.7, y2: y + m * 0.7, style: { stroke: col, strokeWidth: w.thin, opacity: 0.55 } }, g);
      else svgEl("rect", { x: px - w.candleMin / 2, y: y - m * 1.1, width: w.candleMin, height: m * 2.2, rx: 1.5, style: { fill: col } }, g);
      if (S.flash === r) svgEl("circle", { cx: px, cy: y, r: m + 6, style: { fill: "none", stroke: "var(--ink)", strokeWidth: w.thin } }, g);
    }
    // model changes on the chain (D-07): seams through every lane
    for (const mc of arr(pick(S.series, "model_changes", []))) {
      if (mc.t < d0 || mc.t > d1) continue;
      svgEl("line", { x1: x(mc.t), x2: x(mc.t), y1: PT, y2: H - PB, "stroke-dasharray": "3 4", style: { stroke: "var(--model)", strokeWidth: w.seam } }, g);
    }
    axisX(g, x, { y: H - PB + 2, n: narrow ? 3 : 7 });
    const span = d1 - d0;
    // the label names the first and last RECEIPT in view, not the padded chart domain (which runs past now)
    const inView = S.rows.filter(r => !S.hidden.has(r.k) && r.t >= d0 && r.t <= d1);
    const r0 = inView.length ? inView[inView.length - 1].t : null, r1 = inView.length ? inView[0].t : null;
    $("[data-range]").textContent = r0 === null ? "no receipts in view" : `${fmt(inView.length)} in view · ${tUTC(r0, span > 86400)} → ${tUTC(r1, span > 86400)}`;
    $("[data-reset]").hidden = !S.zoomed;
  }
  // The shared touch helper (common.js zoomPan on gestures): pinch zooms, two-finger drag pans,
  // one-finger horizontal drag pans, one-finger vertical drag scrolls the page.
  const zp = zoomPan(strip, {
    get: () => S.dom,
    set: d => { S.dom = d; const b = bounds(); S.zoomed = (d[1] - d[0]) < (b[1] - b[0]) * 0.999; S.shown = PAGE; drawStrip(); renderList(); },
    plot: () => geo ? { left: geo.PL, width: geo.W - geo.PL - geo.PR } : { left: 0, width: strip.clientWidth },
    bounds: () => bounds(),
    minSpan: 60,
  });
  $("[data-reset]").onclick = () => { S.zoomed = false; S.dom = bounds(); S.shown = PAGE; drawStrip(); renderList(); };

  // -> {row} for a mark, {lane: k} for a lane label, or null
  function hit(ev) {
    if (!geo) return null;
    const r = strip.getBoundingClientRect();
    const px = (ev.clientX - r.left) * (geo.W / r.width), py = (ev.clientY - r.top) * (geo.H / r.height);
    const li = Math.floor((py - geo.PT) / geo.LH);
    const k = geo.ks[li]; if (!k) return null;
    if (px < geo.PL - 2) return { lane: k };
    let best = null, bd = Math.max(14, geo.LH * 0.45);
    for (const row of S.rows) {
      if (row.k !== k) continue;
      const d = Math.abs(geo.x(row.t) - px);
      if (d < bd) { bd = d; best = row; }
    }
    return best ? { row: best } : null;
  }
  const laneTip = k => `<b>${esc(kindLabel(k))}</b><br>${esc(kindDef(k))}`;
  strip.addEventListener("pointermove", ev => {
    if (ev.pointerType !== "mouse") return;
    const h = hit(ev);
    if (h && h.row) tip.show(tipHTML(h.row), ev.clientX, ev.clientY);
    else if (h && h.lane) tip.show(laneTip(h.lane), ev.clientX, ev.clientY);
    else tip.hide();
  });
  strip.addEventListener("pointerleave", () => tip.hide());
  strip.addEventListener("click", ev => {
    const h = hit(ev);
    if (!h) { tip.hide(); return; }
    if (h.lane) { tip.show(laneTip(h.lane), ev.clientX, ev.clientY); return; }
    const r = h.row;
    tip.show(tipHTML(r), ev.clientX, ev.clientY);
    S.flash = r; drawStrip();
    const idx = visibleRows().indexOf(r);
    if (idx >= S.shown) { S.shown = idx + 1; }
    renderList();
    const li = el.querySelector(`[data-row="${S.rows.indexOf(r)}"]`);
    if (li) { li.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
  });
  function tipHTML(r) {
    return `<b>${esc(kindLabel(r.k))}</b><br><span class="num">${tUTC(r.t, true)}${r.seq != null ? " · seq " + fmt(r.seq) : ""}</span>${summary(r) ? "<br>" + summary(r) : ""}${pairLine(r) ? "<br>" + pairLine(r, false) : ""}<br><span class="co-muted">${esc(kindDef(r.k))}</span>`;
  }

  /* ---------------- definitions: hover (mouse) and tap, on every .fy-term ---------------- */
  // A tap pins the definition (a second tap on the same term, or a tap anywhere else, closes it);
  // a mouse hover shows it until the pointer leaves, unless a click pinned it.
  let defOn = null, pinned = false, pinY = 0;
  const showDef = (t, cx, cy) => {
    const k = t.dataset.def;
    defTip.show(`<b>${esc(k === "receipts" ? "receipts" : kindLabel(k))}</b><br>${esc(kindDef(k))}`, cx, cy);
    defOn = t; pinY = scrollY;
  };
  const hideDef = () => { defTip.hide(); defOn = null; pinned = false; };
  // a pinned definition goes away once its term has scrolled well out of reach
  const onScroll = () => { if (defOn && Math.abs(scrollY - pinY) > 160) hideDef(); };
  window.addEventListener("scroll", onScroll, { passive: true });
  root.addEventListener("click", ev => {
    const t = ev.target.closest(".fy-term");
    if (!t) { if (defOn) hideDef(); return; }
    ev.preventDefault(); ev.stopPropagation();          // inside a <summary>: do not toggle the row
    if (defOn === t && pinned) { hideDef(); return; }
    const b = t.getBoundingClientRect();
    showDef(t, b.left + Math.min(b.width / 2, 40), b.top - 2);   // above the term (createTooltip flips below near the top)
    pinned = true;
  });
  root.addEventListener("keydown", ev => {
    const t = ev.target.closest && ev.target.closest(".fy-term");
    if (!t || (ev.key !== "Enter" && ev.key !== " ")) { if (ev.key === "Escape") hideDef(); return; }
    ev.preventDefault(); ev.stopPropagation();
    const b = t.getBoundingClientRect(); showDef(t, b.left, b.top - 2);
  });
  root.addEventListener("pointerover", ev => {
    if (ev.pointerType !== "mouse" || pinned) return;
    const t = ev.target.closest(".fy-term"); if (!t) return;
    t.removeAttribute("title");                        // ours replaces the native one once seen
    showDef(t, ev.clientX, ev.clientY);
  });
  root.addEventListener("pointerout", ev => {
    if (ev.pointerType !== "mouse" || pinned) return;
    const t = ev.target.closest(".fy-term");
    if (t && !t.contains(ev.relatedTarget)) hideDef();
  });

  /* ---------------- ledger ---------------- */
  const visibleRows = () => S.rows.filter(r => !S.hidden.has(r.k) && r.t >= S.dom[0] && r.t <= S.dom[1]);

  function summary(r) {
    const n = v => numHTML(fmt(v));
    switch (r.k) {
      case "curation": return `${calledIt(curationOf(r))} · at ${n(r.context_tokens)} · evicted ~${n(r.tokens_evicted)} <span class="co-muted">(ESTIMATE chars/4)</span>`;
      case "archive_write": return `${n(r.archive_lines)} lines · ${n(r.archive_bytes)} B`;
      case "request:injected-nonmain": return `${n(r.ctx)} tokens · ${esc(shortModel(r.model))} · ${esc(r.stream)} · <b>injected into a non-main call</b>, not relief`;
      case "request:injected": return `${n(r.ctx)} tokens · ${esc(shortModel(r.model))} · ${esc(r.stream)}${r.estimate ? " · ESTIMATE" : ""}`;
      case "error:not-a-turn": return r.pair ? `then curated &amp; sent seq ${n(r.pair.seq)}, ${numHTML(fmtDur(Math.max(0, r.pair.t - r.t)))} later` : (Date.now() / 1000 - r.t < PAIR_S ? `no curated &amp; sent yet (${PAIR_S} s not over)` : `no curated &amp; sent within ${PAIR_S} s after it`);
      case "proxy_start": { const p = params(r.note); return `mode ${esc(p.mode ?? "—")} · trigger ${n(p.trigger)} · target ${n(p.target)}`; }
      default: return r.context_tokens != null ? `context ${n(r.context_tokens)}` : "";
    }
  }
  // the paired side event, on the curated & sent it led to
  function pairLine(r, withTerm = true) {
    if (r.k !== "request:injected" || !r.pre) return "";
    const p = r.pre;
    return `<span class="fy-pair">↳ ${numHTML(fmtDur(Math.max(0, r.t - p.t)))} after a ${withTerm ? term("error:not-a-turn") : "404 · not a turn"}${p.seq != null ? ` <span class="num">(seq ${fmt(p.seq)})</span>` : ""}</span>`;
  }
  function params(note) {
    const o = {};
    for (const part of String(note || "").split(",")) { const i = part.indexOf("="); if (i > 0) o[part.slice(0, i).trim()] = part.slice(i + 1).trim(); }
    return o;
  }
  // Did the curation reach the mind's MAIN LOOP? Answered from the transcript witness
  // (main-loop calls), never from Ferry's own stream labels (v0.2's headline bug).
  function relief(c) {
    const w = S.witness; if (!w || !arr(w.points).length) return null;
    const ps = pick(S.series, "proxy_starts", []);
    let target = null;
    for (const p of arr(ps)) if (p.t <= c.t) target = +pick(p, "params.target", NaN) || null;
    if (target == null) target = pick(S.meta, "setpoints.proxy_start.target", null);
    let prev = null, before = null, first = null;
    for (const p of w.points) {
      if (p[1] == null) continue;
      if (p[0] > c.t && target != null && p[1] < target) { first = p; before = prev; break; }
      prev = p;
    }
    return { target, before, first };
  }
  // the transcript's verdict on one Ferry row (server: witness_verdict)
  function witnessWord(v) {
    const k = v && v.verdict;
    return k === "witnessed" ? `the transcript's main loop agrees (${fmt(pick(v, "witness.ctx", null))} at ${tUTC(pick(v, "witness.t", null))})`
      : k === "not_witnessed" ? `<b style="color:${ALARM_COLOR}">the transcript's main loop has no matching call</b>`
      : k === "outside_witness_span" ? "outside the transcript's span: no second witness"
      : k === "no_witness" ? "no transcript configured: no second witness" : "second witness: not checked by this server";
  }
  const curationOf = r => arr(pick(S.series, "curations", [])).find(x => x.cycle === r.cycle && x.t === r.t) || {};
  // what a curation row is called: the mind's own landed ones by number; the rest by what they are
  const calledIt = c => (c.n ? `curation ${esc(curationNo(c.n))}` : c.owner === "helper" ? "a helper's" : c.status === "never_landed" ? "never took effect" : c.status === "waiting" ? "not felt yet" : "unclear whose");
  function detail(r) {
    const n = v => numHTML(fmt(v));
    let h = "";
    if (r.k === "curation") {
      const c = curationOf(r);
      const halo = r.evicted_halo || c.evicted_halo;
      const whose = c.owner === "helper" ? "A helper's curation: it took nothing from {pos} window." : c.owner === "unclear" ? "Nobody can say whose curation this is: {pos} own, or a helper's."
        : c.status === "never_landed" ? "Planned, and never took effect: something else came first. It took nothing from {pos} window." : null;
      if (whose) h += `<p class="co-small" data-owner="${esc(c.owner)}"><b>${sayHTML(whose)}</b></p>`;
      h += `<dl class="co-kv">
        <dt>Ferry's cycle <span class="co-muted">(the number in its logs)</span></dt><dd>${n(r.cycle)}</dd>
        <dt>context at trigger <span class="co-muted">(measured)</span></dt><dd>${n(r.context_tokens)}</dd>
        <dt>evicted — ESTIMATE chars/4</dt><dd>${n(r.tokens_evicted)}${halo ? `<br><span class="co-muted">likely ${fmt(halo[0])}–${fmt(halo[1])} (tool results here ran 2.6–2.8 chars/token)</span>` : ""}</dd>
        <dt>turns archived</dt><dd>${n(c.turns)}</dd>
        <dt>carry</dt><dd>${r.carry_chars != null ? fmt(r.carry_chars) + " chars" : "—"}</dd>
        <dt>archive</dt><dd>${c.archive ? `${esc(c.archive.pointer || "")} · ${fmt(c.archive.bytes)} B` : "no archive_write row for this cycle"}</dd>
        <dt>first curated &amp; sent on the main chain</dt><dd>${c.curated_request ? `${fmt(c.curated_request.ctx)} at ${tUTC(c.curated_request.t)}${c.curated_request_basis ? `<br><span class="co-muted">${esc(c.curated_request_basis)} · ${witnessWord(pick(c, "witness.curated_request", null))}</span>` : ""}` : "none seen yet"}</dd>
        ${c.injected_non_main ? `<dt>injected into a non-main call</dt><dd>${n(c.injected_non_main)} <span class="co-muted">(first: ${esc(pick(c, "first_injected_non_main.stream", "?"))}, ${fmt(pick(c, "first_injected_non_main.ctx", null))} at ${tUTC(pick(c, "first_injected_non_main.t", null))}). Not relief.</span></dd>` : ""}
        ${c.next_main ? `<dt>next main-chain row (Ferry)</dt><dd>${fmt(c.next_main.ctx)} at ${tUTC(c.next_main.t)}<br><span class="co-muted">${witnessWord(pick(c, "witness.next_main", null))}</span></dd>` : ""}
      </dl>`;
      const dis = c.owner === "helper" ? [] : arr(c.witness_disagreements);
      if (dis.length) h += `<div class="fy-disagree" role="note"><b>Ferry and the transcript disagree</b> ${dis.map(d => `<div>${esc(d.ferry)}; the transcript: ${esc(d.transcript)}.</div>`).join("")}<div class="co-muted co-small">The page does not pick a winner. Relief and "reached the main loop" below come from the transcript alone.</div></div>`;
      const rl = whose ? undefined : relief(r);
      if (rl === undefined) { /* not this mind's, or it never landed: no relief to look for */ }
      else if (rl === null) h += `<p class="co-small co-muted">${sayHTML("Did it reach {pos} main loop?")} Needs the transcript witness: ${esc(S.witnessErr || "loading")}.</p>`;
      else if (rl.target == null) h += `<p class="co-small co-muted">${sayHTML("Did it reach {pos} main loop?")} No target set-point read, so "relief" is undefined here.</p>`;
      else if (rl.first) h += `<p class="co-small"><b>${sayHTML("Reached {pos} main loop")}: YES</b> · first main-loop reading below target ${fmt(rl.target)}: ${numHTML(fmt(rl.first[1]))} at ${tUTC(rl.first[0])}, <b>${fmtDur(rl.first[0] - r.t)}</b> after the curation${rl.before ? ` (the reading just before: ${fmt(rl.before[1])} at ${tUTC(rl.before[0])}; ${fmtSigned(rl.first[1] - rl.before[1])})` : ""}. <span class="co-muted">Source: the transcript's own usage numbers.</span></p>`;
      else h += `<p class="co-small"><b>${sayHTML("Reached {pos} main loop")}: NOT YET</b> · no main-loop reading below target ${fmt(rl.target)} since ${tUTC(r.t)}. <span class="co-muted">That is a duration, not a fault: Ferry can only rewrite a full-history request.</span></p>`;
    }
    // The raw note: always for the 404 side events (the raw row is kept); otherwise when the summary did not show it.
    if (r.note && r.k !== "proxy_start" && (SIDE_KINDS.has(r.k) || summary(r) || String(r.note).length > 90))
      h += `<div class="fy-note"><span class="co-muted">raw note:</span> ${esc(r.note)}</div>`;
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
        const i = S.rows.indexOf(r), alarm = ALARM_KINDS.has(r.k), side = SIDE_KINDS.has(r.k);
        const day = tUTC(r.t, true).slice(0, 10);
        const sep = day !== lastDay ? `<li class="fy-day num">${day}</li>` : "";
        lastDay = day;
        const col = alarm ? ALARM_COLOR : side ? "var(--rule)" : r.k === "request:injected" ? SENT_COLOR : FERRY_COLOR;
        const det = detail(r);
        const open = r.k === "curation" || alarm;
        const head = `
            <span class="fy-when num">${tUTC(r.t)}</span>
            <span class="fy-what"><b class="fy-kind"${alarm ? ` style="color:${ALARM_COLOR}"` : ""}>${alarm ? "⚠ " : ""}${term(r.k)}</b>${r.seq != null ? ` <span class="co-muted num">seq ${fmt(r.seq)}</span>` : ""}<br><span class="co-small">${summary(r) || (r.note ? `<span class="co-muted">${esc(String(r.note).slice(0, 90))}${String(r.note).length > 90 ? "…" : ""}</span>` : "")}</span>${pairLine(r) ? `<br><span class="co-small">${pairLine(r)}</span>` : ""}</span>`;
        const cls = `fy-row${side ? " fy-row-side" : ""}${S.flash === r ? " flash" : ""}`;
        if (!det) return sep + `<li class="${cls}" data-row="${i}" style="--rc:${col}"><div class="fy-sum">${head}</div></li>`;
        return sep + `<li class="${cls}" data-row="${i}" style="--rc:${col}">
          <details${open ? " open" : ""}><summary class="fy-sum">${head}
          </summary><div class="fy-detail">${det}</div></details></li>`;
      }).join("");
    }
    const more = $("[data-more]");
    more.hidden = rows.length <= S.shown;
    more.textContent = `Show ${fmt(Math.min(PAGE, rows.length - S.shown))} more (${fmt(rows.length - S.shown)} not shown)`;
    const hiddenKinds = [...S.hidden].filter(k => S.rows.some(r => r.k === k));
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
    <p class="co-small co-muted">${c.main_by_stream_column !== undefined ? `Main chain, by Ferry's stream column: ${fmt(c.main_by_stream_column)} rows; by the older note rule (rows with no stream label): ${fmt(c.main_by_note_rule)}. Not main by the stream column: ${esc(Object.entries(c.non_main_by_stream_column || {}).map(([k, v]) => `${k} ${fmt(v)}`).join(", ") || "none")}. ` : ""}${sayHTML("Ferry's \"interleaved\" label is not the main loop: it marked both a side call and {pos} own main-loop request that way on 2026-11-26. Context views use the transcript's main loop instead.")}</p>`;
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
    hidden() { hideDef(); tip.hide(); },
    unmount() { stopObs(); zp.destroy(); window.removeEventListener("scroll", onScroll); },
  };
}
