// tabs/kept.js — the Pinned tab: "What is Ferry holding in {pos} window on purpose, and how firmly?" (v0.7)
// The id stays "kept" so old #kept links still work. Spec: design/context-tools/91-SPEC-pins-and-filters.md §3.
// Data: /api/v1/tags (ferry-tags-view/1, privacy applied by the SERVER: a private row arrives as its size,
// its state, where it is sent and the mind's own label, nothing else). Top to bottom:
//   alarm band (Ferry's own words, only when there are any) · headline sentence · THE HOLD (the hero: one
//   column of pins and priority, levels only, estimates hatched; budget, target and trigger as lines or as
//   target and trigger said in one quiet line under it) · what it's made of · the ledger (Always / Longer) · the action box (proposals only) ·
//   Documents · Read this together · Sets · Recent receipts · what this can't show.
// The page never acts (D-03): every action box writes a message with a one-line command in it, and a person
// sends it. The composer is tabs/pins-core.js, shared with the tests.
import { say, sayHTML, esc, fmt, numHTML, pick, arr, copyText, failureHTML, names, chartHeight, observeWidth,
  svgEl, ensureHatch, Explain, NEVER_ACTS_HTML, isPhone, tagsNotOnHTML, tagsTooOldHTML,
} from "../common.js";
import * as P from "./pins-core.js";

export const id = "kept";
export const label = "Pinned";
export const group = "CAPACITY";
export const question = "What is Ferry holding in {pos} window on purpose, and how firmly?";
export const explain = "A pin asks Ferry never to curate this away. An unpin, the kill switch, or a budget, config or model change can still end one. Nothing curated away is lost: it is archived and can be brought back. Pins share a budget because each one rides along on every request.";

const num = P.num;
const OFF_RE = /^(off|absent)$|^off:/;
const isOff = (state, enabled) => enabled === false || (typeof state === "string" && OFF_RE.test(state));
/** a name a shell argument can carry without quoting: the collaborator's declared name, or nothing */
const argName = s => String(s || "").toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);
const tokN = v => (num(v) === null ? "size unknown" : `≈${fmt(Math.round(v))} tokens (est.)`);
const BAND = { pin: "Always (until unpinned)", priority: "Longer (can still leave)" };
const ACT_WORD = { "keep-always": "Keep always", "keep-longer": "Keep longer", "yeet-now": "Yeet now", "let-go": "Let it go", "mark-private": "Mark private" };

export function mount(el, api) {
  el.classList.add("kp");
  el.innerHTML = `<div data-kept><div class="co-placeholder" style="min-height:120px">Loading what Ferry holds…</div></div>`;
  const root = el.querySelector("[data-kept]");
  const S = { r: null, meta: null, evMap: null, evSig: null, now: Date.now() / 1000, target: null, sel: new Set(),
              selectMode: false, action: null, strength: null, fullScale: false, open: {}, copied: {}, undo: null, rt: false };
  let stopW = null;

  const present = () => Explain.isOn();        // presentation mode: aggregates only, no private counts or sizes
  const ctxBase = () => {
    const n = names(), D = S.r && S.r.ok ? S.r.data : {};
    const ctx = pick(S.meta, "context", null), win = pick(S.meta, "declared.window", null);
    return { clone: D.clone || null, hArg: n.humanNamed ? argName(n.human) : "", hName: say("{h.Name}"), mName: say("{Name}"),
             now: S.now, quota: pick(D, "tags_view.quota", {}) || {},
             headroom: ctx && ctx.state === "ok" && num(win) ? { context: ctx.ctx, window: win } : null };
  };

  /* ---------------------------------------------------------------- states that draw no numbers */
  /** tags off, refused or under the kill switch: a warning, in red, with the time Ferry last saw it so */
  function privacyOffHTML() {
    const D = S.r.data, al = arr(D.ferry_alarms).find(a => ["tags-config", "tags-module", "tags-kill-switch"].includes(a.kind));
    const t = P.toEpoch(D.state_ts || (al && al.since) || null);
    return `<div class="banner kp-alarm" role="alert" data-privacy-off><b>${esc(P.privacyOffLine(t, t === null ? null : Math.max(0, S.now - t)))}</b></div>`;
  }
  /** Ferry's own alarms about tags, the worst first: a page the mind wanted private and that is NOT stands above all */
  function ferryAlarmsHTML(D) {
    const un = arr(D.ferry_alarms).filter(a => a.kind === "tags-private-undone"), rest = arr(D.ferry_alarms).filter(a => a.kind !== "tags-private-undone");
    const det = a => (a.ops || a.step) ? `<details class="kp-more"><summary>what Ferry says</summary><p class="co-small">${esc([a.ops, a.step].filter(Boolean).join(" · "))}</p></details>` : "";
    return un.map(a => `<div class="banner kp-alarm" role="alert" data-undone><b>${sayHTML("{Name}")} asked for a page to be private, and it is NOT private.</b>${a.since ? ` Since ${esc(a.since.replace("T", " ").slice(0, 16))}Z.` : ""} Its words can still show here and in what Ferry writes, until the mark is made again or taken back.${det(a)}</div>`).join("")
      + (rest.length ? `<div class="banner kp-alarm" role="alert" data-ferry-alarms>${rest.map(a => `<div>${esc(a.text || a.kind)}${a.since ? ` (since ${esc(a.since.replace("T", " ").slice(0, 16))}Z)` : ""}${det(a)}</div>`).join("")}</div>` : "");
  }
  function offHTML(state, reason) {
    const kill = state === "off:kill-switch";
    if (state === "absent") return tagsNotOnHTML("pins", { had: rowsAll().filter(r => r.kind === "pin").length });
    return `${privacyOffHTML()}<div class="kp-calm" data-state-off>
      <p class="kp-calm-h">${kill ? "The kill switch is on for this mind." : "Tags are off for this mind."}</p>
      ${kill ? `<p class="co-small co-muted">Somebody switched Ferry's tags off${reason ? `: ${esc(reason)}` : ""}. Nothing is pinned, hidden or made private while it is on; what is asked for waits in the queue.</p>`
        : `<p class="co-small co-muted">A tag tells Ferry how to treat a piece of ${sayHTML("{pos}")} conversation when it curates: pinned (kept always), priority (kept longer), private (size only, everywhere Ferry writes). <code>ferry.tags.enabled</code> is false for ${sayHTML("{name}")}.</p>
           <p class="co-small co-muted">For the steward: set <code>"ferry": {"tags": {"enabled": true}}</code> in ${sayHTML("{pos}")} own <code>~/preferences.json</code> by hand, then restart ${sayHTML("{pos}")} Ferry as the user that owns it. Restart after a curation, not mid-conversation, and don't combine it with a model switch. Nothing is drawn: blank is not zero.</p>`}
    </div>`;
  }
  const couldNot = (why, extra = "") => `<div class="co-placeholder kp-cnl" style="min-height:120px" data-could-not-look>
      <b>Could not look.</b><span>${esc(why || "the reason was not given")}</span>
      <span class="co-small">Nothing is drawn rather than drawing a blank as zero.${extra}</span></div>`;

  /* ---------------------------------------------------------------- rows */
  function rowsAll() {
    const V = S.r && S.r.ok ? S.r.data.tags_view || {} : {};
    const out = [];
    for (const kind of ["pin", "priority"]) {
      let pi = 0;
      for (const r of arr(kind === "pin" ? V.pins : V.priority)) {
        const rid = r.private ? `priv:${kind}:${pi++}` : `pub:${kind}:${r.key || r.ord}`;
        out.push(Object.assign({}, r, { kind, rid }));
      }
    }
    return out;
  }
  const byRid = () => new Map(rowsAll().map(r => [r.rid, r]));

  /* Real-data check, 2026-12-26 ("as a person would read it"): a card leads with the mind's own name for the pin, its size as a share
     of the mind's room, "kept since", and one plain line on whether it is in view now. Keys, ords, roles and pointers
     are folded away under "details". */
  const BIDI = /[\u202a-\u202e\u2066-\u2069\u200e\u200f\u061c]/g;     // the server strips them too
  const ferryUp = () => pick(S.r, "data.ferry.answering", true) !== false;
  // when Ferry saw the request every state describes; "now" is never earlier than the server's clock says it is
  const stateCtx = own => ({ at: own || pick(S.r, "data.tags_view.state_ts", null), pos: say("{pos}"), name: say("{Name}"), ferryUp: ferryUp(),
    now: Math.max(S.now, num(pick(S.r, "data.generated_at", null)) || 0) });
  function roomShare(t) {
    const W = num(pick(S.meta, "declared.window", null));
    if (num(t) === null || !W) return "";
    const f = t / W;
    return `, ${f < 0.001 ? "under 0.1%" : (100 * f).toFixed(f < 0.1 ? 1 : 0) + "%"} of ${say("{pos}")} room`;
  }
  function titleHTML(r) {
    const nm = typeof r.name === "string" ? r.name.replace(BIDI, "") : "";
    if (nm) return `<b class="kp-title" data-name>${esc(nm)}</b><span class="co-small co-muted"> · ${sayHTML("{Pos}")} name for it</span>`;
    return `<b class="kp-title kp-untitled">${r.private ? "a private page" : "unnamed"}</b><span class="co-small co-muted"> · ${sayHTML("{Name}")} gave it no name</span>`;
  }
  function sinceHTML(r) {
    if (r.private) return r.pinned_day ? `<span class="kp-since" data-since>${r.kind === "pin" ? "kept since" : "added"} ${esc(r.pinned_day)}</span>` : `<span class="kp-since co-muted" data-since>since: Ferry did not say</span>`;
    const t = P.toEpoch(r.pinned_ts);
    return t === null ? `<span class="kp-since co-muted" data-since>since: Ferry did not say</span>`
      : `<span class="kp-since num" data-since title="${esc(r.pinned_ts)}">${r.kind === "pin" ? "kept since" : "added"} ${esc(String(r.pinned_ts).slice(0, 10))} (${esc(P.ageText(S.now - t))} ago)</span>`;
  }
  const ptrBtn = r => `<button type="button" class="kp-ptr" data-copy="${esc("ferry-fetch '" + r.pointer + "'")}" title="archived: ${esc(r.pointer)}"><code>ferry-fetch '${esc(r.pointer)}'</code><span class="kp-cp">Copy</span></button>`;
  function stateHTML(r) {
    const s = P.stateLine(r, stateCtx(r.private ? null : r.state_ts));
    return `<div class="kp-state ${s.off ? "off" : s.now ? "riding" : "not"}"${s.off ? ' role="alert"' : ""} data-pin-state="${esc(s.state || "none")}">${esc(s.line)}</div>${s.gone && r.pointer ? `<div class="co-row kp-acts" data-gone-fetch>${ptrBtn(r)}</div>` : ""}`;
  }
  function actBtn(r) {
    if (S.selectMode) {
      const on = S.sel.has(r.rid);
      return `<button type="button" class="kp-pick" data-pick="${esc(r.rid)}" aria-pressed="${on}">${on ? "Selected ✓" : "Select"}</button>`;
    }
    const why = P.noCommandReason(r);
    if (why) return `<button type="button" class="kp-what" disabled data-no-command>What should happen to this?</button><span class="co-small co-muted kp-nocmd">${esc(why)}.</span>`;
    return `<button type="button" class="kp-what" data-act="${esc(r.rid)}">What should happen to this?</button>`;
  }
  function moreHTML(r) {
    if (r.private) {
      return `<details class="kp-more"><summary>details</summary><p class="co-small co-muted">${num(r.pages) !== null ? `${fmt(r.pages)} ${r.pages === 1 ? "page" : "pages"} · ` : ""}private: Ferry writes only its size in its logs and lists, and this page says no more of where it is. ${sayHTML("{Name}")} can list it with <code>ferry_tag.py ls</code>.</p></details>`;
    }
    const g = P.groupRange(r);
    const basis = r.join === "legacy" || r.join === "v2" ? "an older page key" : r.join === "current" ? "the current page key" : r.join === "pre-versioned" ? "the page key" : "no page-key match";
    let where;
    if (r.join_state === "joined" && num(r.seq) !== null) where = `transcript line ${esc(r.seq)} (by ${basis})`;
    else if (r.join_state === "not-found") where = `<span data-notfound>not found in this session's transcript (no page-key match)</span>`;
    else where = "transcript line: could not look";
    const ptr = r.pointer && r.state !== "not-in-this-history" ? ptrBtn(r) : "";      // that state shows it above
    return `<details class="kp-more"><summary>details</summary><div class="kp-meta co-small">${g ? `ord ${g[0]}${g[1] > g[0] ? "–" + g[1] : ""}` : "Ferry gives no ord"} · ${esc(r.role || "role not given")} · ${where}${r.reason === "synopsis" ? " · synopsis pin" : ""}${r.state_ts ? ` · state as of ${esc(r.state_ts)}` : ""}</div>${ptr ? `<div class="co-row kp-acts">${ptr}</div>` : ""}</details>`;
  }
  function rowHTML(r) {
    let body = "";
    if (!r.private) {
      if (r.gist) body = `<div class="kp-text">${esc(r.gist)}</div>`;
      else if (r.preview) body = `<div class="kp-text"><span class="kp-from">from the transcript</span> ${esc(r.preview)}</div>`;
      else if (r.preview_state === "withheld") body = `<div class="kp-text co-muted">[withheld: the line names a private path]</div>`;
      else if (r.preview_state === "private") body = `<div class="kp-text co-muted">[private: size only]</div>`;
    }
    let go = "";
    if (!r.private && r.join_state === "joined" && num(r.seq) !== null) {
      const i = S.evMap ? S.evMap.get(r.seq) : undefined;
      if (i !== undefined) go = `<button type="button" class="kp-go" data-goev="${esc(i)}">Open line ${esc(r.seq)} on Events</button>`;
    }
    return `<div class="kp-row${r.private ? " private" : ""}${S.sel.has(r.rid) ? " on" : ""}" data-row="${esc(r.rid)}"${r.private ? " data-private-row" : ""}>
      <div class="kp-lead">${titleHTML(r)}</div>
      <div class="kp-meta"><span class="num kp-est-t" data-basis="est">${r.private ? `[private, ${num(r.tokens_est) === null ? "size unknown" : fmt(Math.round(r.tokens_est)) + " tokens"}]` : esc(tokN(r.tokens_est))}</span>${esc(roomShare(r.tokens_est))} · ${sinceHTML(r)}</div>
      ${stateHTML(r)}
      ${r.sent_to_changed ? `<div class="kp-sentchg" data-sent-changed role="alert">${esc(P.sentChangedLine(r.sent_to))}</div>` : ""}
      ${body}
      <div class="co-row kp-acts">${go}${actBtn(r)}</div>
      ${moreHTML(r)}
    </div>`;
  }
  /** said once, above the private cards */
  function privHeadHTML(priv) {
    const hosts = [...new Set(priv.map(r => r.sent_to || "—"))];
    return `<div class="kp-privhead" data-priv-head><h4>Private</h4>
      <div class="kp-sent" data-sent-to>${esc(P.sentToLine(hosts.join(", ")))}</div>
      <p class="co-small co-muted" data-quoted>If someone quotes a private page later, that is a new turn, and it is shown.</p></div>`;
  }
  function bandHTML(kind, rows, quotaV) {
    const pub = rows.filter(r => !r.private).sort((a, b) => (num(b.tokens_est) ?? -1) - (num(a.tokens_est) ?? -1));
    const priv = rows.filter(r => r.private);
    const sum = rows.reduce((s, r) => s + (num(r.tokens_est) || 0), 0);
    const unsized = rows.filter(r => num(r.tokens_est) === null).length;
    let wit = "";
    if (num(quotaV) !== null && rows.length && !present()) {
      wit = Math.abs(sum - quotaV) < 1 && !unsized ? `<span class="co-small co-muted" data-witness="agree">Ferry counts the same (${esc(P.kTok(quotaV))})</span>`
        : `<span class="co-small kp-warn" data-witness="differ">these add up to ${esc(P.kTok(sum))}${unsized ? ` (${fmt(unsized)} without a size)` : ""}, but Ferry counts ${esc(P.kTok(quotaV))}</span>`;
    }
    const privBlock = !priv.length || present() ? "" : privHeadHTML(priv) + priv.map(rowHTML).join("");
    const carried = pick(S.r, "data.tags_view.carried", null);
    const reported = kind === "pin" || !carried || carried.priority !== false;
    if (!reported) return "";                       // this Ferry lists pins only: nothing true can be said of the rest here
    return `<section class="kp-sec" data-band="${kind}">
      <div class="kp-sechead"><h3>${BAND[kind]}</h3><span class="kp-total" data-total="${kind}"><b class="num kp-est-t" data-basis="est">${rows.length ? esc(P.kTokEst(present() ? (num(quotaV) ?? sum) : sum)) : "nothing"}</b>${present() ? "" : ` in ${numHTML(fmt(rows.length))} ${rows.length === 1 ? "turn" : "turns"}`}</span>${wit}</div>
      ${present() ? `<p class="co-small co-muted">Presentation mode: totals only.</p>`
        : rows.length ? pub.map(rowHTML).join("") + privBlock
        : `<p class="co-small co-muted kp-empty" data-empty="${kind}">${kind === "pin" ? "Nothing is pinned." : "Nothing is kept longer."}</p>`}
    </section>`;
  }

  /* ---------------------------------------------------------------- the hold (hero) */
  function drawHold(box) {
    const D = S.r.data, V = D.tags_view || {}, q = V.quota || {};
    const rows = rowsAll();
    const PE = num(q.pinned_est), PB = num(q.pin_budget), RE = num(q.priority_est), RB = num(q.priority_budget);
    const T = num(q.target), TR = num(q.trigger);
    const sumK = k => rows.filter(r => r.kind === k).reduce((s, r) => s + (num(r.tokens_est) || 0), 0);
    const Pv = PE ?? sumK("pin"), Rv = RE ?? sumK("priority");
    const W = Math.max(220, box.clientWidth || 300);
    const H = chartHeight({ frac: 0.62, min: 320 });
    box.innerHTML = "";
    const svg = svgEl("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "co-svg kp-holdsvg", role: "img",
      "aria-label": "Ferry's pins and priority as one column, measured from the bottom", "data-hold": "" }, box);
    const hatch = ensureHatch(svg);
    // pins scale: the column IS the larger of the pin budget and what is held, so the pins fill a readable share
    // and the budget line sits at (or under) the top. Target and trigger are far above it: they are said in one
    // quiet line of text under the chart ([data-curates]), never drawn as off-scale arrows.
    const max = S.fullScale ? Math.max(1, TR || 0, T || 0, PB || 0, Pv + Rv) * 1.05 : Math.max(1, PB || 0, Pv + Rv);
    const top = 26, bot = 26, plotH = H - top - bot;
    svg.setAttribute("data-scale-max", String(max));
    const y = v => top + plotH - (v / max) * plotH;
    const colX = 8, colW = Math.min(150, Math.round(W * 0.36)), lx = colX + colW + 10;
    svgEl("rect", { x: colX, y: top, width: colW, height: plotH, rx: 6, class: "kp-holdbg" }, svg);
    svgEl("line", { x1: colX - 4, x2: colX + colW + 4, y1: y(0), y2: y(0), class: "kp-keel" }, svg);
    // blocks, keel up: pinned (public, largest first) · private pinned (one merged block) · priority · private priority
    const blocks = [];
    if (present()) {
      blocks.push({ kind: "pin", tokens: Pv, label: `pinned ≈${P.kTok(Pv)}`, rid: null });
      blocks.push({ kind: "priority", tokens: Rv, label: `longer ≈${P.kTok(Rv)}`, rid: null });
    } else {
      for (const k of ["pin", "priority"]) {
        const pub = rows.filter(r => r.kind === k && !r.private).sort((a, b) => (num(b.tokens_est) ?? 0) - (num(a.tokens_est) ?? 0));
        const small = [];
        for (const r of pub) {
          const t = num(r.tokens_est) || 0;
          if (!S.open["small-" + k] && t / max * plotH < 44) { small.push(r); continue; }
          const nm = typeof r.name === "string" && r.name ? r.name.replace(BIDI, "") : "";
          blocks.push({ kind: k, tokens: t, rid: r.rid, syn: r.reason === "synopsis", label: `${nm ? (nm.length > 22 ? nm.slice(0, 21) + "…" : nm) : "a pin"} · ≈${P.kTok(t)}` });
        }
        if (small.length) {
          const t = small.reduce((s, r) => s + (num(r.tokens_est) || 0), 0);
          blocks.push({ kind: k, tokens: t, rid: null, small: k, label: `+${small.length} small ${k === "pin" ? "pins" : "longer"} (≈${P.kTok(t)})` });
        }
        const priv = rows.filter(r => r.kind === k && r.private);
        if (priv.length) blocks.push({ kind: k, priv: true, tokens: priv.reduce((s, r) => s + (num(r.tokens_est) || 0), 0), rid: null, label: "" });
      }
    }
    let acc = 0;
    for (const b of blocks) {
      if (!(b.tokens > 0)) continue;
      const y1 = y(acc + b.tokens), y0 = y(acc);
      const g = svgEl("g", { "data-block": b.priv ? "private" : b.kind, "data-tokens": b.tokens, "data-basis": "est",
        class: `kp-est kp-blk kp-blk-${b.priv ? "priv" : b.kind}${b.syn ? " syn" : ""}`, "data-goto": b.rid || (b.small ? "small:" + b.small : null) }, svg);
      svgEl("rect", { x: colX + 3, y: y1 + 1, width: colW - 6, height: Math.max(1, y0 - y1 - 2), rx: 4, class: "kp-blk-fill" }, g);
      svgEl("rect", { x: colX + 3, y: y1 + 1, width: colW - 6, height: Math.max(1, y0 - y1 - 2), rx: 4, fill: hatch, class: "kp-blk-hatch" }, g);
      if (b.label && y0 - y1 >= 16) svgEl("text", { x: lx, y: (y0 + y1) / 2 + 4, class: "kp-blklab", text: b.label }, g);
      acc += b.tokens;
    }
    // budget lines that fall inside the scale; anything above it is left to the line under the chart
    const marks = [["pin budget", PB, "kp-mk-budget"], ["pin + priority budgets", PB !== null && RB !== null ? PB + RB : null, "kp-mk-budget2"],
      ["target", T, "kp-mk-target"], ["trigger", TR, "kp-mk-trigger"]];
    for (const [nm, v, cls] of marks) {
      if (v === null || v > max) continue;
      svgEl("line", { x1: colX - 4, x2: W - 4, y1: y(v), y2: y(v), class: "kp-mk " + cls, "data-mark": nm }, svg);
      svgEl("text", { x: W - 6, y: y(v) - 5, "text-anchor": "end", class: "kp-mklab", text: `${nm} ${P.kTok(v)}` }, svg);
    }
    svgEl("text", { x: colX, y: H - 6, class: "kp-scalelab", text: `scale ${P.kTok(max)}${S.fullScale ? " (full window)" : ""} · all sizes est., hatched` }, svg);
    const cur = box.parentNode && box.parentNode.querySelector("[data-curates]");
    if (cur) cur.textContent = TR !== null && T !== null ? `Ferry curates at ${P.kTok(TR)}, down to ${P.kTok(T)}.`
      : TR !== null ? `Ferry curates at ${P.kTok(TR)}; its target was not reported.` : "Ferry did not report when it curates.";
  }

  /* ---------------------------------------------------------------- the action box (proposals only) */
  function targetRows() {
    const m = byRid();
    const ids = S.target === "sel" ? [...S.sel] : S.target ? [S.target] : [];
    return ids.map(i => m.get(i)).filter(Boolean);
  }
  function joinLine(rows) {
    if (rows.length === 1) {
      const r = rows[0];
      if (r.private) return "this is private: the page doesn't point at it. The message asks " + say("{name}") + " to find it.";
      const g = P.groupRange(r);
      if (!g) return P.noCommandReason(r) || "can't name this for Ferry: Ferry gave no ord for it";
      return r.join === "legacy" ? say("The request names this turn; {name} checks it first.") : "The request names this turn exactly.";
    }
    const ok = rows.filter(r => !r.private && P.groupRange(r)).length;
    const left = rows.filter(r => !r.private && !P.groupRange(r));
    return `the request names ${ok} of these ${rows.length}${left.length ? `; ${left.length} can't be named yet` : ""}${rows.some(r => r.private) ? "; for the private ones it asks to look, and says no place" : ""}`;
  }
  function actionHTML() {
    const rows = targetRows();
    if (!rows.length) return "";
    const D = S.r.data, F = D.ferry || {};
    const lastAge = num(F.last_main_ts) === null ? null : S.now - F.last_main_ts;
    const sub = P.yeetSubtitle({ pos: say("{pos}"), lastMainAge: lastAge, minimalRules: F.minimal_rules, killSwitch: F.kill_switch || D.tags_view?.state === "off:kill-switch" });
    const many = rows.length > 1;
    const allTagged = rows.every(r => r.kind === "pin" || r.kind === "priority");
    const a = S.action === "keep" ? (S.strength ? "keep-" + S.strength : null) : S.action;
    let comp = "";
    if (S.action === "keep" && !S.strength) comp = `<p class="co-small kp-warn" data-pick-strength>Pick always or longer. Neither is chosen for ${sayHTML("{obj}")}.</p>`;
    if (a) {
      const c = P.composeAction(a, rows, ctxBase());
      const copied = S.copied[c.id];
      comp = `<div class="kp-preview" data-preview>${c.preview.map(t => `<p>${esc(t)}</p>`).join("") || `<p class="co-muted">No cost to preview for this action.</p>`}</div>
        <p class="kp-clab">The request (it already holds the command)</p>
        <textarea readonly rows="${Math.min(16, c.message.split("\n").length + 1)}" aria-label="The request" data-msg>${esc(c.message)}</textarea>
        <details class="kp-formind"><summary>for the mind: the command alone</summary>
          ${c.check ? `<p class="co-small">First, on its own line (a look, not part of the chain):</p><pre class="kp-cmd" data-check>${esc(c.check)}</pre>` : ""}
          <pre class="kp-cmd" data-cmd>${esc(c.command || "No command: nothing here can be named by ord.")}</pre>
          ${c.command ? `<button type="button" class="kp-small" data-copycmd>Copy the command</button>` : ""}
          <p class="co-small co-muted" data-exit>${esc(c.exit)}</p></details>
        ${NEVER_ACTS_HTML}
        <div class="co-row"><button type="button" class="kp-primary" data-copymsg="${esc(c.id)}">Copy request</button><span class="co-small co-muted" data-cstatus>${copied ? esc(say("Sent? Waiting for {name} to run it — no receipt yet.")) : ""}</span></div>`;
    }
    const pressed = v => (S.action === v ? "true" : "false");
    // no button promises a command the page can't compose: with nothing nameable (no ord, not private), every action
    // is disabled and the reason is said once
    const nameable = rows.some(r => !P.noCommandReason(r));
    const dis = nameable ? "" : ` disabled title="${esc(P.noCommandReason(rows[0]) || "")}"`;
    const noCmd = nameable ? "" : `<p class="co-small kp-warn" data-no-command>${esc(P.noCommandReason(rows[0]) || "")}. Nothing here can be written as a command.</p>`;
    return `<section class="kp-action" data-action-box>
      <div class="kp-sechead"><h3>What should happen to ${many ? "these" : "this"}?</h3><button type="button" class="kp-small" data-closeact>Close</button></div>
      <p class="kp-join" data-join>${esc(joinLine(rows))}</p>
      <div class="kp-acts-grid">
        <div><button type="button" data-do="keep" aria-pressed="${pressed("keep")}"${dis}>Keep</button>
          ${S.action === "keep" ? `<span class="kp-strength" role="group" aria-label="How firmly"><button type="button" data-strength="always" aria-pressed="${S.strength === "always"}">Always</button><button type="button" data-strength="longer" aria-pressed="${S.strength === "longer"}">Longer</button></span>` : ""}</div>
        <div><button type="button" data-do="yeet-now" aria-pressed="${pressed("yeet-now")}"${dis}>Yeet now</button><p class="co-small co-muted" data-yeet-sub>${esc(sub)}</p></div>
        <div><button type="button" data-do="let-go" aria-pressed="${pressed("let-go")}"${allTagged && nameable ? "" : " disabled"}>Let it go</button><p class="co-small co-muted">${allTagged ? "back to ordinary curation: it leaves in age order" : "Already ordinary: Ferry curates this oldest-first."}</p>
          <button type="button" disabled class="kp-grey" title="Ferry can't do this yet">go before older things: Ferry can't do this yet</button></div>
        <div><button type="button" class="kp-link" data-do="mark-private" aria-pressed="${pressed("mark-private")}"${dis}>Mark private</button></div>
      </div>
      ${noCmd}${nameable ? comp : ""}
    </section>`;
  }

  /* ---------------------------------------------------------------- twisties */
  function receiptsHTML(V, F) {
    const rc = arr(V.receipts), pr = arr(V.private_receipts);
    const queued = rc.filter(x => /^(queued|pending)/.test(x.outcome || "")).length + pr.filter(x => /^(queued|pending)/.test(x.outcome || "")).reduce((s, x) => s + x.n, 0);
    const spool = num(F.spool_lines);
    const aside = `${fmt(queued)} queued that Ferry has seen · spool: ${spool === null ? "not visible" : fmt(spool) + (spool === 1 ? " line" : " lines") + " waiting"}`;
    const ks = F.kill_switch ? `<p class="co-small kp-warn">The spool is not read while the kill switch is present; queued ops are not visible to Ferry.</p>` : "";
    const ctx = ctxBase();
    const rows = rc.slice().sort((a, b) => String(b.ts || "").localeCompare(String(a.ts || ""))).slice(0, 50).map(x => {
      const pending = /^(queued|pending)/.test(x.outcome || "");
      const u = x.set && x.op === "yeet" && x.outcome === "applied" ? P.undoYeet(x.set, ctx) : null;
      return `<div class="kp-rc" data-receipt="${esc(x.id || "")}"><span class="num">${esc(x.ts || "—")}</span> · <b>${esc(x.op)}</b> · ${pending ? `<span class="kp-chip" data-pending>queued · waits for a full request</span>` : esc(x.outcome)}${x.reason ? ` · ${esc(x.reason)}` : ""}${num(x.tokens_est) !== null ? ` · <span class="num">${esc(P.kTokEst(x.tokens_est))}</span>` : ""} · <span class="co-muted">${x.by ? "declared: " + esc(x.by) : "by: not declared"}</span>
        ${u ? `<div class="co-row"><button type="button" data-undo="${esc(x.set)}">Bring back (re-thunk ${esc(x.set)})</button></div>${S.undo === x.set ? `<textarea readonly rows="7" data-undo-msg>${esc(u.message)}</textarea><button type="button" data-copyundo="${esc(x.set)}">Copy request</button>` : ""}`
          : x.op === "yeet" && pending ? `<div class="co-small co-muted">pending: waiting for a full-history request. Undo, once applied: the receipt will name the yeet set to re-thunk.</div>` : ""}</div>`;
    }).join("");
    const priv = present() || !pr.length ? "" : `<p class="co-small co-muted" data-private-receipts>On private things: ${pr.map(x => `${fmt(x.n)} ${esc(x.op)} ${esc(x.outcome)}`).join(", ")} (sizes only, no times, no order).</p>`;
    const none = `<p class="co-small co-muted">No receipts on public things.</p>`;
    return { aside, html: `${ks}${rows || none}${priv}` };
  }
  function setsHTML(V) {
    const sets = arr(V.sets);
    if (!sets.length) return `<p class="co-small co-muted">No named sets.</p>`;
    return sets.map(s => {
      const t = (num(s.in_window_est) || 0) + (num(s.archived_est) || 0);
      if (s.private || !s.name) return `<div class="kp-set" data-set-private><div class="kp-meta">a set, ${fmt(s.members)} members, some private · <span class="num">${esc(P.kTokEst(t))}</span></div></div>`;
      const mi = s.mapped_in === true ? "mapped in" : s.mapped_in === false ? "not mapped in" : num(s.mapped_in) !== null ? `${fmt(s.mapped_in)} of ${fmt(s.members)} mapped in` : "mapped in: —";
      return `<div class="kp-set" data-set="${esc(s.name)}"><div class="kp-meta"><b>${esc(s.name)}</b>${s.anon ? " (yeet)" : ""} · ${esc(s.state || "state —")} · <span class="num">${fmt(s.members)} members</span> · ${esc(mi)} · <span class="num">${esc(P.kTokEst(t))}</span></div></div>`;
    }).join("");
  }

  /* ---------------------------------------------------------------- render */
  function render() {
    const r = S.r;
    S.now = Date.now() / 1000;
    if (!r) return;
    if (stopW) { stopW(); stopW = null; }
    if (!r.ok) { root.dataset.state = "failed"; root.innerHTML = `<div class="co-placeholder" style="min-height:120px">${failureHTML(r, "api/v1/tags")}</div>`; return; }
    const D = r.data;
    if (D.view === "no-tags-feature") { root.dataset.state = "no-tags-feature"; root.innerHTML = ferryAlarmsHTML(D) + tagsTooOldHTML("pins"); return; }
    // nothing is listed while pins were never switched on: the line about "every pin by its size only" would only confuse
    const none = pick(D, "tags_view.state", null) === "absent" || pick(D, "health_tags.state", null) === "absent";
    const banner = ferryAlarmsHTML(D) + (D.privacy_mode_source === "fail-closed" ? `<div class="banner kp-privbanner" data-failclosed>${sayHTML("{Pos}")} privacy setting couldn't be read, so everything on this tab is shown as private.</div>`
      : D.privacy_mode_source === "undeclared" && !none ? `<div class="banner kp-privbanner" data-undeclared>${sayHTML("{Name}")} has no privacy setting, so this tab shows every pin by its size only.</div>` : "");
    if (D.view === "could-not-look") {
      if (pick(D, "tags_view.state") === "unreadable") { root.dataset.state = "unreadable"; root.innerHTML = banner + couldNot("Ferry's tag store is unreadable.", " Every size is unknown; no rows are shown."); return; }
      root.dataset.state = "could-not-look"; root.innerHTML = banner + couldNot(D.reason); return;
    }
    if (D.view === "unavailable") { renderSummary(D, banner); return; }
    const V = D.tags_view || {};
    if (isOff(V.state, V.enabled)) { root.dataset.state = "off"; root.innerHTML = banner + offHTML(V.state, V.reason); return; }
    if (V.state === "unreadable") { root.dataset.state = "unreadable"; root.innerHTML = banner + couldNot("Ferry's tag store is unreadable.", " Every size is unknown; no rows are shown."); return; }
    if (typeof V.state === "string" && V.state.startsWith("config-error")) { root.dataset.state = "config-error"; root.innerHTML = banner + privacyOffHTML() + couldNot(`Ferry's tags configuration has an error: ${V.state.slice("config-error".length).replace(/^:/, "") || "field not named"}.`); return; }
    root.dataset.state = "ok";
    const q = V.quota || {}, rows = rowsAll(), F = D.ferry || {};
    const PE = num(q.pinned_est), PB = num(q.pin_budget), RE = num(q.priority_est), RB = num(q.priority_budget), T = num(q.target), TR = num(q.trigger);
    const nPins = rows.filter(x => x.kind === "pin").length;
    const nPriv = rows.filter(x => x.private).length;
    const alarms = arr(V.alarms);
    const changedN = rows.filter(x => x.sent_to_changed).length;
    const chg = changedN && !present() ? `<div class="banner kp-alarm" role="alert" data-provider-changed>The provider changed for ${fmt(changedN)} ${changedN === 1 ? "pin" : "pins"}: ${changedN === 1 ? "it now goes" : "they now go"} to ${esc([...new Set(rows.filter(x => x.sent_to_changed).map(x => x.sent_to || "—"))].join(", "))} word for word. Private covers what Ferry writes, not what the provider sees.</div>` : "";
    const band = alarms.length ? `<div class="banner kp-alarm" role="alert" data-alarms>${alarms.map(a => `<div><b>${esc(a.name || "alarm")}</b>${a.since ? ` since ${esc(a.since)}` : ""}${a.detail ? `: ${esc(a.detail)}` : ""}</div>`).join("")}</div>` : "";
    const wallCan = PB !== null && RB !== null && T !== null && PB + RB >= T;
    const wall = wallCan && (PE || 0) + (RE || 0) >= T ? `<p class="kp-qwarn" data-wall>Pins and priority alone are ${esc(P.kTokEst((PE || 0) + (RE || 0)))}, at or over Ferry's target of ${esc(P.kTok(T))}: the wall again, built from pins.</p>` : "";
    const head = `<p class="kp-head" data-headline>${sayHTML("{Name}")} keeps <b class="kp-est-t" data-basis="est">${esc(P.kTokEst(PE))}</b> always${PB === null ? "" : `, of a ${esc(P.kTok(PB).replace(" tokens", "-token"))} pin budget`}${RE === null ? "" : ` · <b class="kp-est-t" data-basis="est">${esc(P.kTokEst(RE))}</b> longer${RB === null ? "" : `, of ${esc(P.kTok(RB))}`}`}${T === null ? "" : ` · Ferry curates down to ${esc(P.kTok(T))}${TR !== null ? `, and starts at ${esc(P.kTok(TR))}` : ""}`}.</p>
      <p class="co-small co-muted" data-shared-budget>One budget: every pin, public or private, counts against the same pin budget, because each one rides along on every request${present() ? "" : nPriv ? ` (${fmt(nPriv)} of them private, counted by size)` : ""}. </p>
      ${nPins ? `<p class="kp-riding${ferryUp() ? "" : " kp-warn"}" data-riding>${esc(P.ridingSummary(rows, stateCtx(null)))}</p>` : ""}`;
    const lists = k => (V.carried || {})[k] !== false;      // does this Ferry list it at all? If not, it is left out
    const synN = rows.filter(x => !x.private && x.reason === "synopsis");
    const conv = rows.filter(x => !x.private && x.reason !== "synopsis");
    const privRows = rows.filter(x => x.private);
    const sumT = rs => rs.reduce((s, x) => s + (num(x.tokens_est) || 0), 0);
    const share = rs => (PE ? ` · ${Math.round(100 * sumT(rs.filter(x => x.kind === "pin")) / PE)}% of pinned` : "");
    const madeOf = `<div class="kp-made" data-made-of>
      <div class="kp-chipbox"><b>Documents</b><span>— not measured yet</span></div>
      ${lists("reasons") ? `<div class="kp-chipbox"><b>Synopses</b><span>${present() ? "—" : `${fmt(synN.length)} · ${esc(P.kTokEst(sumT(synN)))}${share(synN)}`}</span></div>` : ""}
      <div class="kp-chipbox"><b>Conversation</b><span>${present() ? "—" : `${fmt(conv.length)} · ${esc(P.kTokEst(sumT(conv)))}${share(conv)}`}</span></div>
      <div class="kp-chipbox"><b>Private</b><span>${present() ? "hidden (presentation mode)" : `${fmt(privRows.length)} ${privRows.length === 1 ? "thing" : "things"}: Ferry writes only ${privRows.length === 1 ? "its" : "their"} size (the model provider still reads ${privRows.length === 1 ? "it" : "them"})`}</span></div></div>`;
    const sel = S.selectMode ? `<div class="kp-selchip" data-selchip><button type="button" data-actsel${S.sel.size ? "" : " disabled"}>${fmt(S.sel.size)} selected · What should happen to these?</button></div>` : "";
    const rcp = receiptsHTML(V, F);
    const ctx = ctxBase();
    const rt = P.readTogether(ctx);
    const can = `<ul class="co-small co-muted kp-cant">
        <li>the words of a private page</li>
        <li>whether a pin is still worth its room</li>${lists("priority") ? "" : `<li>what is kept longer without being pinned, named sets, and what was asked before: ${sayHTML("{name}")} can tell you</li>`}<li>requests still waiting for an answer</li>
        <li>how long the whole conversation is on ${sayHTML("{pos}")} own machine</li>
        ${present() ? `<li>Presentation mode: the private count is hidden.</li>` : ""}</ul>`;
    const offNow = rows.some(x => P.OFF_STATES.has(x.state)) ? privacyOffHTML() : "";
    root.innerHTML = `${banner}${offNow}${chg}${band}${head}${wall}
      <div class="kp-grid">
        <div class="kp-holdcol"><div class="co-chart kp-hold" data-hold-wrap></div>
          <p class="co-small co-muted kp-curates" data-curates></p>
          <div class="co-row"><button type="button" data-fullscale aria-pressed="${S.fullScale}">${S.fullScale ? "Show pins scale" : "Show full window scale"}</button></div></div>
        <div class="kp-main">
          ${madeOf}
          <div class="co-row kp-selrow"><button type="button" data-selectmode aria-pressed="${S.selectMode}">${S.selectMode ? "Done selecting" : "Select"}</button><span class="co-small co-muted">${pick(D, "join.of") ? `${fmt(pick(D, "join.matched"))} of the ${fmt(pick(D, "join.of"))} pins that are not private ${pick(D, "join.of") === 1 ? "was" : "were"} found in this conversation` : ""}</span></div>
          ${sel}
          ${bandHTML("pin", rows.filter(x => x.kind === "pin"), PE)}
          ${bandHTML("priority", rows.filter(x => x.kind === "priority"), RE)}
          <div data-action>${actionHTML()}</div>
          <details class="co-twisty kp-tw" data-twisty="documents" open><summary>Documents<span class="co-tw-aside">not measured</span></summary><div class="co-twisty-body"><p class="co-small co-muted">Ferry doesn't measure document reads yet, and the page does not guess at them itself.</p></div></details>
          <details class="co-twisty kp-tw" data-twisty="read-together"><summary>Read this together</summary><div class="co-twisty-body">
            <p class="co-small co-muted">${sayHTML("A message for {name}: {sub} {reads|read} first, alone if {sub} {likes|like}, and {shares|share} what {sub} {chooses|choose}. Until then this page shows totals only.")}</p>
            <textarea readonly rows="7" data-together>${esc(rt.message)}</textarea><div class="co-row"><button type="button" data-copytogether>Copy request</button><span class="co-small co-muted" data-tstatus></span></div></div></details>
          ${lists("sets") ? `<details class="co-twisty kp-tw" data-twisty="sets"><summary>Sets<span class="co-tw-aside">${numHTML(fmt(arr(V.sets).length))}</span></summary><div class="co-twisty-body">${setsHTML(V)}</div></details>` : ""}
          ${lists("receipts") ? `<details class="co-twisty kp-tw" data-twisty="receipts"${S.open.receipts ? " open" : ""}><summary>Recent receipts<span class="co-tw-aside" data-queued>${esc(rcp.aside)}</span></summary><div class="co-twisty-body">${rcp.html}</div></details>` : ""}
          <section class="kp-sec"><h3 class="kp-canth">What this can't show</h3>${can}</section>
        </div>
      </div>`;
    const hb = root.querySelector("[data-hold-wrap]");
    drawHold(hb);
    stopW = observeWidth(hb, () => drawHold(hb));
  }
  /** no ferry-tags-view/1 anywhere: the /health numbers and the reason; never zeros for what it does not say */
  function renderSummary(D, banner) {
    const h = D.health_tags || {};
    if (isOff(h.state, h.enabled)) { root.dataset.state = "off"; root.innerHTML = banner + offHTML(h.state, null) + (D.reason ? `<p class="co-small co-muted" data-reason>${esc(D.reason)}${h.state === "absent" ? "." : ""}</p>` : ""); return; }
    root.dataset.state = "unavailable";
    const v = x => (num(x) === null ? "—" : fmt(x));
    root.innerHTML = `${banner}<p class="kp-reason" data-reason>${esc(D.reason || "")}. Needs a newer Ferry for the pins themselves; the numbers below are Ferry's <code>/health</code> summary, detail unavailable.</p>
      <dl class="co-kv kp-sum" data-summary>
        <dt>Pinned (est.)</dt><dd class="num">${num(h.pinned_est) === null ? "—" : esc(P.kTokEst(h.pinned_est))} of ${num(h.pin_budget) === null ? "— (Ferry did not say)" : esc(P.kTok(h.pin_budget))}</dd>
        <dt>Longer (est.)</dt><dd class="num">${num(h.priority_est) === null ? "—" : esc(P.kTokEst(h.priority_est))} of ${num(h.priority_budget) === null ? "— (Ferry did not say)" : esc(P.kTok(h.priority_budget))}</dd>
        <dt>Pinned groups</dt><dd class="num">${v(h.pins)}</dd>
        <dt>Private pages</dt><dd class="num">${present() ? "hidden" : v(h.private)}</dd>
        <dt>Named sets</dt><dd class="num">${v(h.sets)}</dd>
        <dt>Tags state</dt><dd>${esc(h.state || "—")}${h.alarm ? ` · <span class="kp-warn">alarm: ${esc(h.alarm)}</span>` : ""}</dd>
      </dl>`;
  }

  root.addEventListener("toggle", ev => {
    const d = ev.target;
    if (d.matches && d.matches("[data-priv-collapsed]")) S.open["priv-" + d.dataset.privCollapsed] = d.open;
    if (d.matches && d.matches('[data-twisty="receipts"]')) S.open.receipts = d.open;
  }, true);
  root.addEventListener("click", async ev => {
    const svgHit = ev.target.closest && ev.target.closest("[data-goto]");
    if (svgHit && root.contains(svgHit)) {
      const g = svgHit.getAttribute("data-goto");
      if (g.startsWith("small:")) { S.open["small-" + g.slice(6)] = true; render(); return; }
      const row = root.querySelector(`[data-row="${CSS.escape(g)}"]`);
      if (row) row.scrollIntoView({ block: "center", behavior: "smooth" });
      return;
    }
    const b = ev.target.closest("button"); if (!b || !root.contains(b)) return;
    const reAct = () => { render(); const a = root.querySelector("[data-action-box]"); if (a && !b.closest("[data-action-box]")) a.scrollIntoView({ block: "start", behavior: "smooth" }); };
    if (b.dataset.act) { S.target = b.dataset.act; S.action = null; S.strength = null; reAct(); }
    else if (b.hasAttribute("data-actsel")) { if (S.sel.size) { S.target = "sel"; S.action = null; S.strength = null; reAct(); } }
    else if (b.dataset.pick) { S.sel.has(b.dataset.pick) ? S.sel.delete(b.dataset.pick) : S.sel.add(b.dataset.pick); render(); }
    else if (b.hasAttribute("data-selectmode")) { S.selectMode = !S.selectMode; if (!S.selectMode) S.sel.clear(); render(); }
    else if (b.hasAttribute("data-closeact")) { S.target = null; S.action = null; S.strength = null; render(); }
    else if (b.dataset.do) { S.action = b.dataset.do; if (S.action !== "keep") S.strength = null; render(); }
    else if (b.dataset.strength) { S.strength = b.dataset.strength; render(); }
    else if (b.hasAttribute("data-fullscale")) { S.fullScale = !S.fullScale; render(); }
    else if (b.dataset.goev !== undefined) api.navigate("events", { i: b.dataset.goev });
    else if (b.dataset.undo) { S.undo = S.undo === b.dataset.undo ? null : b.dataset.undo; S.open.receipts = true; render(); }
    else if (b.dataset.copy) {
      const ok = await copyText(b.dataset.copy), cp = b.querySelector(".kp-cp");
      if (cp) { cp.textContent = ok ? "Copied" : "Copy failed"; setTimeout(() => { cp.textContent = "Copy"; }, 1600); }
    } else if (b.dataset.copymsg) {
      const t = root.querySelector("[data-msg]").value;
      const ok = await copyText(t);
      if (ok) S.copied[b.dataset.copymsg] = true;          // local, never persisted: no receipt is implied
      const st = root.querySelector("[data-cstatus]");
      st.textContent = ok ? say("Sent? Waiting for {name} to run it — no receipt yet.") : "Copy failed: select the text and copy it by hand.";
    } else if (b.hasAttribute("data-copycmd")) {
      await copyText(root.querySelector("[data-cmd]").textContent);
    } else if (b.hasAttribute("data-copytogether")) {
      const ok = await copyText(root.querySelector("[data-together]").value);
      root.querySelector("[data-tstatus]").textContent = ok ? "Copied." : "Copy failed: select the text and copy it by hand.";
    } else if (b.dataset.copyundo) {
      await copyText(root.querySelector("[data-undo-msg]").value);
    }
  });

  async function load() {
    const [r, m] = await Promise.all([api.get("api/v1/tags"), api.meta ? api.meta() : Promise.resolve(null)]);
    S.r = r;
    S.meta = m && m.ok ? m.data : null;
    const keys = byRid();
    [...S.sel].forEach(k => { if (!keys.has(k)) S.sel.delete(k); });
    if (S.target && S.target !== "sel" && !keys.has(S.target)) { S.target = null; S.action = null; }
    const joined = rowsAll().some(x => num(x.seq) !== null);
    if (joined) {
      const e = await api.get("api/v1/events?fields=seq");
      if (e.ok) {
        const sig = `${pick(e.data, "source.mtime", "")}|${pick(e.data, "source.bytes", "")}`;
        if (sig !== S.evSig || !S.evMap) { S.evMap = new Map(arr(e.data.events).filter(x => num(x.seq) !== null).map(x => [x.seq, x.i])); S.evSig = sig; }
      } else S.evMap = null;
    }
    render();
  }
  load();
  const stopN = api.onNames ? api.onNames(render) : () => {};
  const stopE = Explain.subscribe ? Explain.subscribe(() => render()) : () => {};
  return {
    refresh: load,
    shown: render,
    resize() { const hb = root.querySelector("[data-hold-wrap]"); if (hb && S.r && S.r.ok && S.r.data.view === "ok") drawHold(hb); },
    unmount() { stopN(); if (typeof stopE === "function") stopE(); if (stopW) stopW(); },
    snapshot() { return { sel: [...S.sel], target: S.target }; },
    restore(s) { if (s && Array.isArray(s.sel)) { S.sel = new Set(s.sel); S.target = s.target || null; render(); } },
  };
}
