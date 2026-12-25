// tabs/kept.js — "What is Ferry keeping for <name>?" (v0.6)
// What Ferry's TAGS are doing for this mind, as Ferry reports them (/api/v1/tags, which proxies Ferry's
// /tags/view, or falls back to the /health "tags" summary on an older Ferry):
//   alarms (a banner, only when there are any);
//   1. the quota: pinned and priority against their budgets AND against Ferry's target, on one scale, so a
//      pin set that fills the target (and so rebuilds the wall Ferry exists to keep down) is never silent;
//   2. pinned pages and 3. pages kept with priority, largest first, total on top (and checked against
//      Ferry's own quota number: a second witness);
//   4. what Ferry discarded by rule, one row per kind; 5. the named sets; 6. recent receipts (closed);
//   a composer that WRITES the ferry_tag.py command and a short message for the mind. It never runs it (D-03).
// Ferry never reads the transcript: a row's line comes from THIS server's join of Ferry's page key to the
// transcript, and its preview from /event's privacy-governed renderer. Private rows (Ferry's own private tag,
// or the mind's declared rules) are size only, everywhere, including the composed message.
import { say, sayHTML, esc, fmt, fmtK, fmtPct, fmtDur, tUTC, numHTML, pick, arr,
  copyText, createSelection, failureHTML, names,
} from "../common.js";

export const id = "kept";
export const label = "Kept";
export const group = "CAPACITY";
export const question = "What is Ferry keeping for {name}?";
export const explain = "A pin is a piece of {pos} conversation that Ferry promises to keep in {pos} window every time it tidies up, so the things that make {obj} who {sub} {is|are} never go on the shelf.";

const num = v => (v === null || v === undefined || v === "" || !isFinite(+v) ? null : +v);
const kTok = v => (num(v) === null ? "—" : "≈" + fmtK(v));
const ago = (t, now) => (num(t) === null ? "—" : `${fmtDur(Math.max(0, now - t))} ago`);
const when = t => (num(t) === null ? "—" : tUTC(t, true));
/** fullness of a part against its budget: the battery's three words and colours */
const level = (v, cap) => (num(v) === null || !num(cap) ? "unknown" : v >= cap ? "hot" : v >= 0.8 * cap ? "warm" : "calm");
const LEVEL_WORD = { calm: "room left", warm: "nearly full", hot: "full", unknown: "not known" };
const OFF_RE = /^(off|absent)$|^off:/;
const isOff = (state, enabled) => enabled === false || (typeof state === "string" && OFF_RE.test(state));
/** a name a shell argument can carry without quoting: the collaborator's declared name, or nothing */
const argName = s => String(s || "").toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);

function sumTokens(rows) {
  let tot = 0, unsized = 0;
  for (const r of rows) { if (num(r.est_tokens) === null) unsized++; else tot += +r.est_tokens; }
  return { tot, unsized };
}

export function mount(el, api) {
  el.classList.add("kp");
  el.innerHTML = `<div data-kept><div class="co-placeholder" style="min-height:120px">Loading what Ferry keeps…</div></div>`;
  const root = el.querySelector("[data-kept]");
  const sel = createSelection();
  const S = { r: null, evMap: null, evSig: null, now: Date.now() / 1000 };

  /* ---------------------------------------------------------------- states that draw no numbers */
  function offHTML(state, reason) {
    const kill = typeof state === "string" && state.startsWith("off:") && state !== "off:disabled";
    return `<div class="kp-calm" data-state-off>
      <p class="kp-calm-h">Tags are off for this mind.</p>
      ${kill ? `<p class="co-small co-muted">Ferry reports <code>${esc(state)}</code>${reason ? `: ${esc(reason)}` : ""}. Nothing is pinned, kept with priority or discarded by rule while it is off.</p>`
        : `<p class="co-small co-muted">Ferry pins nothing, keeps nothing with priority and discards nothing by rule. Tags are switched on by the mind, in ${sayHTML("{pos}")} own <code>~/preferences.json</code>: <code>"ferry": {"tags": {"enabled": true}}</code> (<code>ferry.tags.enabled</code>), and Ferry reads it when it restarts.</p>`}
    </div>`;
  }
  const couldNot = (why, extra = "") => `<div class="co-placeholder kp-cnl" style="min-height:120px" data-could-not-look>
      <b>Could not look.</b><span>${esc(why || "the reason was not given")}</span>
      <span class="co-small">Nothing is drawn rather than drawing a blank as zero.${extra}</span></div>`;

  /* ---------------------------------------------------------------- 1. the quota */
  function quotaHTML(q, rows) {
    const P = num(q.pinned_est), PB = num(q.pin_budget), R = num(q.priority_est), RB = num(q.priority_budget), T = num(q.target);
    const both = P === null && R === null ? null : (P || 0) + (R || 0);
    const max = Math.max(1, ...[P, PB, R, RB, T, both].filter(v => v !== null)) * 1.04;
    const pc = v => (100 * Math.max(0, v) / max).toFixed(3) + "%";
    const bar = (name, v, cap, capLabel, extra = "") => {
      const lv = level(v, cap);
      return `<div class="kp-qrow" data-q-row="${name}">
        <div class="kp-qlab"><span>${name === "pinned" ? "Pinned" : name === "priority" ? "Kept with priority" : "Kept in all"}</span>
          <b class="num">${kTok(v)}</b><span class="co-muted co-small">${cap === null ? "" : `of ${esc(capLabel)} <span class="num">${fmtK(cap)}</span> · ${LEVEL_WORD[lv]}`}</span></div>
        <div class="kp-qbar">${v === null ? `<span class="kp-qnone">not reported</span>`
          : `<i class="kp-q-${name}" data-q="${name}" style="width:${pc(v)};background:var(--batt-${lv})"></i>${extra}`}
          ${cap !== null && name !== "all" ? `<b class="kp-qcap" style="left:${pc(cap)}" title="${esc(capLabel)} ${fmt(cap)}"></b>` : ""}</div></div>`;
    };
    const lvAll = level(both, T);
    // the total row is stacked: the pinned part, then the priority part, against the target
    const stacked = both === null ? null
      : `<i class="kp-q-p" style="width:${pc(P || 0)};background:var(--batt-${lvAll})"></i><i class="kp-q-r" style="left:${pc(P || 0)};width:${pc(R || 0)};background:var(--batt-${lvAll})"></i>`;
    const allRow = `<div class="kp-qrow" data-q-row="all">
        <div class="kp-qlab"><span>Kept in all</span><b class="num">${kTok(both)}</b><span class="co-muted co-small">${T === null ? "Ferry's target not reported" : `against Ferry's target <span class="num">${fmtK(T)}</span> · ${fmtPct(both / T, 0)}`}</span></div>
        <div class="kp-qbar">${both === null ? `<span class="kp-qnone">not reported</span>` : stacked}</div></div>`;
    let note;
    if (both !== null && T !== null && both >= T) note = `<p class="kp-qwarn" data-wall>Pins and priority alone are ${numHTML(kTok(both))}, at or over Ferry's target of ${numHTML(fmtK(T))}: Ferry cannot bring ${sayHTML("{pos}")} window down to target without shelving them. This is the wall again, built from pins.</p>`;
    else if (both !== null && T !== null) note = `<p class="co-small co-muted">Ferry tidies down to ${numHTML(fmtK(T))}. Pins and priority take ${numHTML(kTok(both))} of it (${numHTML(fmtPct(both / T, 0))}), which leaves ${numHTML(kTok(T - both))} for everything else ${sayHTML("{sub} {is|are} doing")}.</p>`;
    else note = `<p class="co-small co-muted">Without ${T === null ? "Ferry's target" : "the pinned total"} the share of the target cannot be drawn.</p>`;
    const setBy = q.set_by ? `<span class="co-small co-muted">budgets set by: ${esc(q.set_by)}</span>` : `<span class="co-small co-muted">budgets: who set them is not reported</span>`;
    return `<section class="kp-quota" data-quota data-pinned="${P ?? ""}" data-priority="${R ?? ""}" data-target="${T ?? ""}" data-pin-budget="${PB ?? ""}" data-max="${max}">
      <div class="kp-qwrap">
        ${bar("pinned", P, PB, "pin budget")}
        ${bar("priority", R, RB, "priority budget")}
        ${allRow}
        ${T === null ? "" : `<b class="kp-qtarget" data-q-target style="left:${pc(T)}"><span>target ${esc(fmtK(T))}</span></b>`}
      </div>
      <div class="kp-qfoot">${setBy}${rows}</div>
      ${note}
    </section>`;
  }

  /* ---------------------------------------------------------------- 2./3. pinned and priority rows */
  function rowHTML(r, kind) {
    const k = kind + ":" + (r.key || r.ord);
    const on = sel.has(k);
    const tok = num(r.est_tokens);
    let body;
    if (r.private) body = `<div class="kp-text priv">[private, ${tok === null ? "size unknown" : fmt(Math.round(tok)) + " tokens"}]</div>`;
    else if (r.gist) body = `<div class="kp-text">${esc(r.gist)}</div>`;
    else if (r.preview) body = `<div class="kp-text"><span class="kp-from">from the transcript</span> ${esc(r.preview)}</div>`;
    else if (r.preview_state === "withheld") body = `<div class="kp-text co-muted">[withheld: the line names a private path]</div>`;
    else body = `<div class="kp-text co-muted">gists are private for this mind</div>`;
    let where;
    if (r.join_state === "joined" && r.seq !== null && r.seq !== undefined) {
      const i = S.evMap ? S.evMap.get(r.seq) : undefined;
      where = i !== undefined ? `<button type="button" class="kp-go" data-goev="${esc(i)}">Open line ${esc(r.seq)} on Events</button>`
        : `<span class="co-small co-muted num">line ${esc(r.seq)}</span>`;
    } else if (r.join_state === "not-found") where = `<span class="co-small co-muted" data-notfound>not found in this session's transcript (could not look)</span>`;
    else where = `<span class="co-small co-muted">line: could not look</span>`;
    const tags = r.private ? "" : arr(r.tags).filter(t => t !== "pinned" && t !== "priority").map(t => `<span class="kp-tag">${esc(t)}</span>`).join("");
    const reason = r.reason === "synopsis" ? "synopsis (auto-pinned)" : r.reason === "manual" ? "manual" : r.reason ? esc(r.reason) : "reason not given";
    const ptr = r.ptr ? `<button type="button" class="kp-ptr" data-copy="${esc("ferry-fetch '" + r.ptr + "'")}" title="archived: ${esc(r.ptr)}"><code>ferry-fetch '${esc(r.ptr)}'</code><span class="kp-cp">Copy</span></button>` : "";
    const act = kind === "pin" ? "unpin" : "pin";
    return `<div class="kp-row${on ? " on" : ""}${r.private ? " private" : ""}" data-row="${esc(k)}">
      <div class="kp-meta"><b class="num">${tok === null ? "size —" : "≈" + fmt(Math.round(tok)) + " tok"}</b>${r.private ? "" : ` · ${esc(r.role || "role —")}`} · ${reason} · <span class="num" title="${esc(when(r.pinned_at))}">${kind === "pin" ? "pinned" : "kept"} ${esc(ago(r.pinned_at, S.now))}</span>${num(r.ord) !== null ? ` · <span class="num">ord ${esc(r.ord)}</span>` : ""}</div>
      ${tags ? `<div class="kp-tags">${tags}</div>` : ""}
      ${body}
      <div class="co-row kp-acts">${where}${ptr}
        <button type="button" class="kp-pick" data-pick="${esc(k)}" aria-pressed="${on}"${num(r.ord) === null ? ` disabled title="Ferry gave no ord for this page: no command can name it"` : ""}>${on ? "Selected ✓" : "Propose " + act}</button></div>
    </div>`;
  }
  function listHTML(kind, rows, quotaV) {
    const sorted = rows.slice().sort((a, b) => (num(b.est_tokens) ?? -1) - (num(a.est_tokens) ?? -1));
    const { tot, unsized } = sumTokens(rows);
    const priv = rows.filter(r => r.private).length;
    const name = kind === "pin" ? "Pinned" : "Kept with priority";
    // second witness: the list's own sum against Ferry's quota number
    let wit = "";
    if (num(quotaV) !== null && rows.length) {
      const d = tot - quotaV;
      wit = Math.abs(d) < 1 && !unsized ? `<span class="co-small co-muted">agrees with Ferry's quota (${fmtK(quotaV)})</span>`
        : `<span class="co-small kp-warn">Ferry's quota says ${fmtK(quotaV)}: the rows add up to ${fmtK(tot)}${unsized ? `, ${fmt(unsized)} unsized` : ""}</span>`;
    }
    return `<section class="kp-sec" data-list="${kind}">
      <div class="kp-sechead"><h3>${name}</h3><span class="kp-total" data-total="${kind}"><b class="num">${rows.length ? "≈" + fmt(Math.round(tot)) : "0"}</b> tokens in ${numHTML(fmt(rows.length))} ${rows.length === 1 ? "page" : "pages"}${unsized ? ` (${fmt(unsized)} unsized)` : ""}${priv ? ` · ${numHTML(fmt(priv))} private` : ""}</span>${wit}</div>
      ${rows.length ? sorted.map(r => rowHTML(r, kind)).join("") : `<p class="co-small co-muted kp-empty">${kind === "pin" ? "Nothing is pinned." : "Nothing is kept with priority."}</p>`}
    </section>`;
  }

  /* ---------------------------------------------------------------- 4. removed, 5. sets, 6. receipts */
  function removedHTML(rows) {
    if (!rows.length) return `<p class="co-small co-muted">No kind of page has been discarded by a rule.</p>`;
    return rows.slice().sort((a, b) => (num(b.count) ?? 0) - (num(a.count) ?? 0)).map(x => `<div class="kp-rm" data-removed>
      <div><b>discarded: ${numHTML(fmt(x.count))}× ${esc(x.kind || "kind —")}</b>${x.why ? ` <span class="co-muted">— ${esc(x.why)}</span>` : ""}</div>
      <div class="co-small co-muted num">first seen ${esc(when(x.first_ts))} · last seen ${esc(when(x.last_ts))}</div>
      ${x.example_ptr ? `<button type="button" class="kp-ptr" data-copy="${esc("ferry-fetch '" + x.example_ptr + "'")}" title="one example"><code>ferry-fetch '${esc(x.example_ptr)}'</code><span class="kp-cp">Copy</span></button>` : `<span class="co-small co-muted">no example kept</span>`}
    </div>`).join("");
  }
  function setsHTML(rows) {
    if (!rows.length) return `<p class="co-small co-muted">No named sets.</p>`;
    return rows.map(s => {
      const a = num(s.in_window_est), b = num(s.archived_est), t = (a || 0) + (b || 0);
      const mi = s.mapped_in === true ? "mapped in" : s.mapped_in === false ? "not mapped in" : num(s.mapped_in) !== null ? `${fmt(s.mapped_in)} mapped in` : "mapped in: —";
      return `<div class="kp-set" data-set="${esc(s.name)}">
        <div class="kp-meta"><b>${esc(s.name || "—")}</b> · <span class="kp-tag kp-st-${esc(s.state || "x")}">${esc(s.state || "state —")}</span> · <span class="num">${fmt(s.members)} members</span> · ${esc(mi)}</div>
        <div class="kp-setbar">${t > 0 ? `<i style="width:${(100 * (a || 0) / t).toFixed(2)}%" class="kp-sw-in"></i><i style="width:${(100 * (b || 0) / t).toFixed(2)}%" class="kp-sw-ar"></i>` : ""}</div>
        <div class="co-small co-muted num">${kTok(a)} in the window · ${kTok(b)} archived · ka-thunk ${esc(when(s.last_ka_thunk))} · re-thunk ${esc(when(s.last_re_thunk))}</div>
      </div>`;
    }).join("");
  }
  function receiptsHTML(rows) {
    if (!rows.length) return `<p class="co-small co-muted">No receipts yet.</p>`;
    return `<div class="kp-rcpts">${rows.slice().sort((a, b) => (num(b.ts) ?? 0) - (num(a.ts) ?? 0)).slice(0, 50).map(x => `<div class="kp-rc">
      <span class="num">${esc(when(x.ts))}</span> · <b>${esc(x.op || "—")}</b> · ${esc(x.outcome || "—")}${x.reason ? ` · ${esc(x.reason)}` : ""}${num(x.est_tokens) !== null ? ` · <span class="num">${kTok(x.est_tokens)} tok</span>` : ""} · <span class="co-muted">${x.by ? "declared: " + esc(x.by) : "by: not declared"}</span></div>`).join("")}</div>`;
  }

  /* ---------------------------------------------------------------- the composer (never acts) */
  function commands(items) {
    const out = [];
    const who = names().humanNamed ? argName(names().human) : "";
    const prov = (who ? ` --proposed-by ${who}` : "") + " --via chat";
    for (const op of ["unpin", "pin"]) {
      const ords = items.filter(x => x.op === op && num(x.r.ord) !== null).map(x => +x.r.ord).sort((a, b) => a - b);
      // consecutive ords collapse to one range: --ord A-B
      for (let i = 0; i < ords.length;) {
        let j = i; while (j + 1 < ords.length && ords[j + 1] === ords[j] + 1) j++;
        out.push(`ferry_tag.py ${op} --ord ${ords[i]}${j > i ? "-" + ords[j] : ""}${prov}`);
        i = j + 1;
      }
    }
    return out;
  }
  function message(items, q) {
    const lines = [say("{h.Name} proposes a change to what Ferry keeps for you (from the Context Observatory's Kept tab):")];
    for (const x of items) {
      const r = x.r, tok = num(r.est_tokens);
      const size = tok === null ? "size unknown" : `≈${fmt(Math.round(tok))} tokens`;
      lines.push(r.private ? `- ${x.op} ord ${r.ord}: [private, ${size}]`
        : `- ${x.op} ord ${r.ord}: ${r.role || "role —"}, ${size}${r.seq !== null && r.seq !== undefined ? `, transcript line ${r.seq}` : ""}`);
    }
    const P = num(q.pinned_est), PB = num(q.pin_budget);
    if (P !== null) lines.push(`Pinned now: ≈${fmtK(P)}${PB !== null ? ` of a ${fmtK(PB)} pin budget` : ""}.`);
    lines.push("If you agree, run:");
    for (const c of commands(items)) lines.push("  " + c);
    lines.push("If you don't, say why. Nothing has been changed: this is a request, not an action.");
    return lines.join("\n");
  }
  function composerHTML(q) {
    const items = sel.items();
    if (!items.length) return `<p class="co-small co-muted">Pick “Propose unpin” on a pinned page, or “Propose pin” on one kept with priority. The page writes the command and a message for ${sayHTML("{obj}")}; it never runs anything.</p>`;
    const cmds = commands(items), msg = message(items, q);
    return `<div class="kp-compose">
      <p class="kp-clab">The command ${sayHTML("{sub} would run")}</p>
      <pre class="kp-cmd" data-cmd>${esc(cmds.join("\n"))}</pre>
      <p class="kp-clab">The message to send ${sayHTML("{obj}")}</p>
      <textarea readonly rows="${Math.min(14, msg.split("\n").length + 1)}" aria-label="Proposed message" data-msg>${esc(msg)}</textarea>
      <div class="co-row"><button type="button" data-copymsg>Copy the message</button><button type="button" data-copycmd>Copy the command</button><button type="button" data-clear>Clear</button><span class="co-small co-muted" data-cstatus></span></div>
      <p class="co-small co-muted">The page never acts: it writes the command and the message (D-03), a person sends it, and ${sayHTML("{sub} {decides|decide}")}. Provenance is declared, never verified: <code>--proposed-by</code> is what the message says, recorded as “declared:” in Ferry's receipt.</p>
    </div>`;
  }

  /* ---------------------------------------------------------------- render */
  function render() {
    const r = S.r;
    S.now = Date.now() / 1000;
    if (!r) return;
    if (!r.ok) { root.dataset.state = "failed"; root.innerHTML = `<div class="co-placeholder" style="min-height:120px">${failureHTML(r, "api/v1/tags")}</div>`; return; }
    const D = r.data;
    if (D.view === "could-not-look") { root.dataset.state = "could-not-look"; root.innerHTML = couldNot(D.reason); return; }
    if (D.view === "unavailable") { renderSummary(D); return; }
    const V = D.tags_view || {};
    if (isOff(V.state, V.enabled)) { root.dataset.state = "off"; root.innerHTML = offHTML(V.state, V.reason); return; }
    if (V.state === "unreadable") { root.dataset.state = "unreadable"; root.innerHTML = couldNot(`Ferry's tag store could not be read${V.reason ? ": " + V.reason : ""}.`); return; }
    if (V.state === "config-error") { root.dataset.state = "config-error"; root.innerHTML = couldNot(`Ferry's tags block in ${say("{pos}")} preferences.json is invalid${V.reason ? ": " + V.reason : ""}. Tags are off while it is.`); return; }
    root.dataset.state = "ok";
    const q = V.quota || {}, pins = arr(V.pins), prio = arr(V.priority);
    const alarms = arr(V.alarms);
    const banner = alarms.length ? `<div class="banner kp-alarm" role="alert" data-alarms>${alarms.map(a => `<div><b>${esc(a.name || "alarm")}</b>${num(a.since) !== null ? ` since ${esc(when(a.since))} (${esc(fmtDur(Math.max(0, S.now - a.since)))})` : ""}${a.detail ? `: ${esc(a.detail)}` : ""}</div>`).join("")}</div>` : "";
    const oo = num(V.other_owners), pc = num(V.private_count);
    const jn = D.join || {};
    const scope = `<p class="co-small co-muted kp-scope">${sayHTML("{Pos} main stream")}${oo ? `, and ${numHTML(fmt(oo))} other ${oo === 1 ? "stream" : "streams"}` : ""}. ${pc !== null ? `Ferry marks ${numHTML(fmt(pc))} ${pc === 1 ? "page" : "pages"} private (no gist anywhere). ` : ""}As of ${esc(when(V.generated_ts))}.${jn.state && jn.state !== "ok" ? ` Lines: could not look (${esc(jn.reason || "")}).` : jn.of ? ` ${numHTML(fmt(jn.matched))} of ${numHTML(fmt(jn.of))} pages found in this session's transcript.` : ""}</p>`;
    const removed = arr(V.removed), sets = arr(V.sets), rc = arr(V.receipts);
    const nRm = removed.reduce((s, x) => s + (num(x.count) || 0), 0);
    root.innerHTML = `${banner}
      ${quotaHTML(q, "")}
      ${scope}
      ${listHTML("pin", pins, num(q.pinned_est))}
      ${listHTML("priority", prio, num(q.priority_est))}
      <section class="kp-sec" data-composer-sec><div class="kp-sechead"><h3>Propose a change</h3></div><div data-composer>${composerHTML(q)}</div></section>
      <details class="co-twisty kp-tw" data-twisty="removed" open><summary>Removed by rule<span class="co-tw-aside">${numHTML(fmt(nRm))} discarded · ${numHTML(fmt(removed.length))} ${removed.length === 1 ? "kind" : "kinds"}</span></summary><div class="co-twisty-body">${removedHTML(removed)}</div></details>
      <details class="co-twisty kp-tw" data-twisty="sets" open><summary>Sets<span class="co-tw-aside">${numHTML(fmt(sets.length))}</span></summary><div class="co-twisty-body">${setsHTML(sets)}</div></details>
      <details class="co-twisty kp-tw" data-twisty="receipts"><summary>Recent receipts<span class="co-tw-aside">${numHTML(fmt(rc.length))}</span></summary><div class="co-twisty-body">${receiptsHTML(rc)}</div></details>`;
  }
  /** an older Ferry: the /health "tags" numbers and the reason line; never zeros for what it does not say */
  function renderSummary(D) {
    const h = D.health_tags || {};
    if (isOff(h.state, h.enabled)) { root.dataset.state = "off"; root.innerHTML = offHTML(h.state, null) + `<p class="co-small co-muted" data-reason>${esc(D.reason || "")}</p>`; return; }
    root.dataset.state = "unavailable";
    const kinds = Object.entries(h.kinds || {}).filter(([, n]) => num(n) !== null);
    root.innerHTML = `<p class="kp-reason" data-reason>${esc(D.reason || "")}. The numbers below are Ferry's <code>/health</code> summary; the pages themselves are not listed.</p>
      ${quotaHTML({ pinned_est: h.pinned_est, pin_budget: h.pin_budget, priority_est: h.priority_est, priority_budget: h.priority_budget, target: h.target, set_by: h.set_by }, "")}
      <dl class="co-kv kp-sum" data-summary>
        <dt>Pinned pages</dt><dd class="num">${num(h.pins) === null ? "—" : fmt(h.pins)}</dd>
        <dt>Private pages</dt><dd class="num">${num(h.private) === null ? "—" : fmt(h.private)}</dd>
        <dt>Named sets</dt><dd class="num">${num(h.sets) === null ? "—" : fmt(h.sets)}</dd>
        <dt>Discarded by rule</dt><dd>${kinds.length ? kinds.map(([k, n]) => `discarded: ${numHTML(fmt(n))}× ${esc(k)}`).join("<br>") : "—"}</dd>
        <dt>Tags state</dt><dd>${esc(h.state || "—")}${h.alarm ? ` · <span class="kp-warn">alarm: ${esc(h.alarm)}</span>` : ""}</dd>
      </dl>`;
  }

  function rowsByKey() {
    const V = S.r && S.r.ok ? S.r.data.tags_view || {} : {};
    const m = new Map();
    for (const r of arr(V.pins)) m.set("pin:" + (r.key || r.ord), { op: "unpin", r });
    for (const r of arr(V.priority)) m.set("priority:" + (r.key || r.ord), { op: "pin", r });
    return m;
  }
  root.addEventListener("click", async ev => {
    const b = ev.target.closest("button"); if (!b || !root.contains(b)) return;
    if (b.dataset.pick) {
      const it = rowsByKey().get(b.dataset.pick); if (!it) return;
      sel.toggle(b.dataset.pick, it); render();
    } else if (b.dataset.goev !== undefined) api.navigate("events", { i: b.dataset.goev });
    else if (b.dataset.copy) {
      const ok = await copyText(b.dataset.copy), cp = b.querySelector(".kp-cp");
      if (cp) { cp.textContent = ok ? "Copied" : "Copy failed"; setTimeout(() => { cp.textContent = "Copy"; }, 1600); }
    } else if (b.hasAttribute("data-copymsg") || b.hasAttribute("data-copycmd")) {
      const t = b.hasAttribute("data-copymsg") ? root.querySelector("[data-msg]").value : root.querySelector("[data-cmd]").textContent;
      const st = root.querySelector("[data-cstatus]");
      st.textContent = (await copyText(t)) ? "Copied." : "Copy failed: select the text and copy it by hand.";
    } else if (b.hasAttribute("data-clear")) { sel.clear(); render(); }
  });

  async function load() {
    const r = await api.get("api/v1/tags");
    S.r = r;
    // drop selections whose page is gone
    const keys = rowsByKey();
    sel.ids().forEach(k => { if (!keys.has(k)) sel.remove(k); });
    // line -> event number, for "Open on Events" (only when some row was joined to a line)
    const joined = r.ok && arr(pick(r.data, "tags_view.pins", [])).concat(arr(pick(r.data, "tags_view.priority", []))).some(x => x.seq !== null && x.seq !== undefined);
    if (joined) {
      const e = await api.get("api/v1/events?fields=seq");
      if (e.ok) {
        const sig = `${pick(e.data, "source.mtime", "")}|${pick(e.data, "source.bytes", "")}`;
        if (sig !== S.evSig || !S.evMap) { S.evMap = new Map(arr(e.data.events).filter(x => x.seq !== null && x.seq !== undefined).map(x => [x.seq, x.i])); S.evSig = sig; }
      } else S.evMap = null;
    }
    render();
  }
  load();
  const stopN = api.onNames ? api.onNames(render) : () => {};
  return {
    refresh: load,
    shown: render,
    unmount() { stopN(); },
    snapshot() { return { sel: sel.ids() }; },
    restore(s) { if (s && Array.isArray(s.sel)) { const m = rowsByKey(); s.sel.forEach(k => { const it = m.get(k); if (it && !sel.has(k)) sel.toggle(k, it); }); render(); } },
  };
}
