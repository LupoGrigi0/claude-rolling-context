// tabs/filters.js — "What does a doorbell cost {obj}?" (v0.7). Spec 91 §3 "Filters", §6.
// Data: /api/v1/filters (privacy applied by the SERVER: a sender who is not a fleet mind arrives as "a person",
// with fire times per day at most). Top to bottom: the state line · the headline (counts and medians in tokens,
// ESTIMATED from raw_chars, never a saving) · THE CHANNELS (the hero: the main chain's body size against one
// lane per minimal rule, in bins at least 44 px wide) · dropped at the door (the discard family: each ring is
// still answered by the whole mind) · rule cards · propose a filter (consent first) · what this can't show.
import { say, sayHTML, esc, fmt, arr, failureHTML, chartHeight, observeWidth, svgEl, ensureHatch, copyText, tagsNotOnHTML, tagsTooOldHTML,
} from "../common.js";
import * as P from "./pins-core.js";

export const id = "filters";
export const label = "Filters";
export const group = "CAPACITY";
export const question = "What does a doorbell cost {obj}?";
export const explain = "Some messages, like doorbells and 'all good here' checks, don't need all of {name}. A filter is a rule, set by a person and agreed by {name}, that either answers them from a small memory or drops old copies from history, so they stop filling {pos} window.";

const num = P.num;
const BIN_HOURS = [1, 2, 3, 4, 6, 8, 12, 24];

export function mount(el, api) {
  el.classList.add("fl");
  el.innerHTML = `<div data-filters><div class="co-placeholder" style="min-height:120px">Loading Ferry's filters…</div></div>`;
  const root = el.querySelector("[data-filters]");
  const S = { r: null, bin: null, propose: { kind: null, policy: null } };
  let stopW = null;

  function binsFor(width) {
    // the narrowest bin that is still >= 44 px wide at this width, over the 24 h window
    for (const h of BIN_HOURS) if ((width / (24 / h)) >= 44) return h;
    return 24;
  }
  function drawChannels(box) {
    const L = S.r.data.lanes || {};
    const W = Math.max(260, box.clientWidth || 320);
    const H = chartHeight({ frac: 0.6, min: 320 });
    box.innerHTML = "";
    const svg = svgEl("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "co-svg fl-svg", role: "img", "data-channels": "",
      "aria-label": "The main chain's body size and each minimal lane's answers, in time bins" }, box);
    const hatch = ensureHatch(svg);
    if (!L.window) {
      svgEl("text", { x: 10, y: 30, class: "fl-lab", text: L.state === "ok" ? "No request rows in metrics.csv yet." : `metrics.csv: ${L.state || "could not look"} — nothing is drawn.` }, svg);
      return;
    }
    const [t0, t1] = L.window;
    const bh = binsFor(W - 16), nb = Math.round(24 / bh), bw = (W - 16) / nb;
    svg.setAttribute("data-bin-hours", String(bh)); svg.setAttribute("data-bin-px", bw.toFixed(1));
    const bin = t => Math.min(nb - 1, Math.max(0, Math.floor((t - t0) / (t1 - t0 || 1) * nb)));
    const lanes = Object.entries(L.minimal || {});
    const laneH = Math.max(48, Math.min(90, (H * 0.38) / Math.max(1, lanes.length)));
    const mainTop = 22, mainH = H - 40 - lanes.length * (laneH + 8) - 22;
    // MAIN: per bin, the median body (tokens, est.) as the band's thickness, hatched
    const mb = Array.from({ length: nb }, () => []);
    for (const [t, e] of arr(L.main && L.main.points)) mb[bin(t)].push(e);
    const med = mb.map(xs => { const v = xs.filter(x => x !== null).sort((a, b) => a - b); return v.length ? v[Math.floor(v.length / 2)] : null; });
    const sized = med.filter(x => x !== null);
    const mx = Math.max(1, ...sized);
    if (sized.length) svg.setAttribute("data-peak", String(mx));      // no raw_chars: no sizes, so no peak to name
    svgEl("text", { x: 8, y: 14, class: "fl-lab", text: `MAIN · median body per ${bh} h bin (est.)` }, svg);
    med.forEach((v, i) => {
      const x = 8 + i * bw;
      const g = svgEl("g", { "data-bin": `main:${i}`, "data-basis": "est", class: "kp-est fl-bin" }, svg);
      svgEl("rect", { x: x + 1, y: mainTop, width: bw - 2, height: mainH, class: "fl-binbg" }, g);
      if (v === null) return;
      const h = Math.max(2, (v / mx) * mainH);
      svgEl("rect", { x: x + 2, y: mainTop + (mainH - h) / 2, width: bw - 4, height: h, class: "fl-main" }, g);
      svgEl("rect", { x: x + 2, y: mainTop + (mainH - h) / 2, width: bw - 4, height: h, fill: hatch }, g);
    });
    // one lane per minimal rule: fires per bin (a count, measured: solid)
    lanes.forEach(([rule, v], li) => {
      const y0 = mainTop + mainH + 18 + li * (laneH + 8);
      const cnt = Array(nb).fill(0);
      for (const [t] of arr(v.points)) cnt[bin(t)]++;
      const cm = Math.max(1, ...cnt);
      svgEl("text", { x: 8, y: y0 - 4, class: "fl-lab", text: `${rule}: answered on small context` }, svg);
      cnt.forEach((c, i) => {
        const x = 8 + i * bw;
        const g = svgEl("g", { "data-bin": `${rule}:${i}`, class: "fl-bin" }, svg);
        svgEl("rect", { x: x + 1, y: y0, width: bw - 2, height: laneH, class: "fl-binbg" }, g);
        if (c) {
          const h = Math.max(3, (c / cm) * (laneH - 14));
          svgEl("rect", { x: x + 3, y: y0 + laneH - h, width: bw - 6, height: h, class: "fl-lane" }, g);
          if (bw >= 26) svgEl("text", { x: x + bw / 2, y: y0 + laneH - h - 3, "text-anchor": "middle", class: "fl-cnt", text: String(c) }, g);
        }
      });
    });
    const ax = H - 6;
    svgEl("text", { x: 8, y: ax, class: "fl-lab", text: new Date(t0 * 1000).toISOString().slice(5, 16).replace("T", " ") + "Z" }, svg);
    svgEl("text", { x: W - 8, y: ax, "text-anchor": "end", class: "fl-lab", text: new Date(t1 * 1000).toISOString().slice(5, 16).replace("T", " ") + "Z" }, svg);
  }

  function binListHTML() {
    if (!S.bin) return "";
    const L = S.r.data.lanes || {};
    const [lane, idx] = S.bin.split(/:(?=\d+$)/);
    const [t0, t1] = L.window;
    const bh = +root.querySelector("[data-channels]")?.getAttribute("data-bin-hours") || 3;
    const nb = Math.round(24 / bh), a = t0 + (t1 - t0) * (+idx) / nb, b = t0 + (t1 - t0) * (+idx + 1) / nb;
    const pts = arr(lane === "main" ? L.main && L.main.points : (L.minimal || {})[lane] && L.minimal[lane].points).filter(([t]) => t >= a && t < b + 1e-6);
    return `<div class="fl-binlist" data-binlist><b>${esc(lane === "main" ? "MAIN" : "minimal: " + lane)}</b>, ${esc(new Date(a * 1000).toISOString().slice(11, 16))}–${esc(new Date(b * 1000).toISOString().slice(11, 16))}Z: ${fmt(pts.length)} ${pts.length === 1 ? "request" : "requests"}${pts.length ? `, bodies ${pts.slice(0, 12).map(([, e]) => esc(e === null ? "size not recorded" : P.kTokEst(e))).join(", ")}${pts.length > 12 ? ", …" : ""}` : ""}.</div>`;
  }

  function ruleCardHTML(r, kinds, L) {
    const k = kinds.find(x => x.kind === r.name);
    const badge = r.policy === "minimal" ? `<span class="fl-badge" data-policy="minimal"><svg width="16" height="16" aria-hidden="true"><circle cx="8" cy="8" r="6.5" class="fl-b-o"/><path d="M8 1.5 A6.5 6.5 0 0 1 8 14.5 Z" class="fl-b-f"/></svg>MINIMAL</span>`
      : r.policy === "discard" ? `<span class="fl-badge" data-policy="discard"><svg width="16" height="16" aria-hidden="true"><rect x="2" y="2" width="12" height="12" class="fl-b-o"/><line x1="2" y1="14" x2="14" y2="2" class="fl-b-s"/></svg>DISCARD</span>`
      : `<span class="fl-badge">policy not reported</span>`;
    const match = r.source_prefix ? `the whole message is a ring from <code>${esc(r.source_prefix)}</code>…, nothing else in it` : "a custom whole-message pattern (Ferry doesn't report its shape yet)";
    const lane = (L.minimal || {})[r.name];
    const mainMed = L.main ? L.main.median_est : null;
    let fam = "";
    if (r.policy === "minimal") {
      const m = r.minimal || {};
      fam = `<p>Answers with system + tools + ${m.context ? `set <code>${esc(m.context)}</code>` : "a working set Ferry did not name"} + the event. <a href="#kept" class="fl-link">The Sets twisty on Pinned</a> (a working set is not counted against the pin budget). Loop tools: ${num(m.loop_tools) === null ? "not reported" : fmt(m.loop_tools)}${m.inert ? " · inert (not answering)" : ""}.</p>
        <p class="num">Answers (24 h): ${lane ? fmt(lane.n) : "0 recorded"} · median body <span class="kp-est-t" data-basis="est">${esc(P.kTokEst(lane && lane.median_est))}</span> against the main chain's <span class="kp-est-t" data-basis="est">${esc(P.kTokEst(mainMed))}</span> · break-outs: Ferry doesn't report these yet</p>`;
    } else if (r.policy === "discard") {
      fam = `<p class="fl-whole" data-whole-mind>Each ring is still answered by the whole mind; only older copies are dropped from history.</p>
        <p class="co-small">${k ? `${k.why ? "why: " + esc(k.why) + " · " : ""}copies ${k.copies === null ? "—" : fmt(k.copies)} · ${k.bytes_discarded === null ? "bytes dropped: —" : fmt(k.bytes_discarded) + " bytes dropped"}${k.keep_last !== null ? " · keeps the last " + fmt(k.keep_last) : ""}` : "no kind recorded under this name yet"}${r.tail_version ? " · tail " + esc(r.tail_version) : ""}</p>`;
    }
    return `<div class="fl-card" data-rule="${esc(r.name)}">
      <div class="fl-cardh"><b>${esc(r.name)}</b>${badge}${r.name === "keepalive-check" ? `<span class="co-small co-muted">this mind's rule</span>` : ""}</div>
      <p class="co-small">${match}</p>${fam}</div>`;
  }

  function doorHTML(rules, kinds) {
    const disc = rules.filter(r => r.policy === "discard");
    if (!disc.length) return `<p class="co-small co-muted">No discard rule is set.</p>`;
    return disc.map(r => {
      const k = kinds.find(x => x.kind === r.name) || {};
      const ticks = k.fires_by_day ? Object.entries(k.fires_by_day).map(([d, n]) => `${esc(d)}: ${fmt(n)}`).join(" · ") : arr(k.fires).length ? `${fmt(arr(k.fires).length)} fire times recorded` : "";
      return `<div class="fl-door" data-door="${esc(r.name)}">
        <b>${esc(r.name)}: ${num(k.count) === null ? "rings: Ferry did not say" : fmt(k.count) + " rings (all Ferry has recorded)"}</b>
        <div class="fl-whole" data-whole-mind>each ring still answered by the whole mind; only old copies dropped</div>
        <div class="co-small co-muted">${num(k.bytes_discarded) === null ? "bytes dropped from history: not reported" : fmt(k.bytes_discarded) + " bytes dropped from history"}${k.last_day ? " · last " + esc(k.last_day) : ""}${k.human_sender ? " · rung by a person (times per day only)" : arr(k.senders).length ? " · from " + arr(k.senders).map(esc).join(", ") : ""}${num(k.found) ? ` · kept: ${esc(r.name)} found something ×${fmt(k.found)}` : ""}</div>
        ${ticks ? `<div class="co-small co-muted">${ticks}</div>` : ""}
        ${k.example_ptr ? `<button type="button" class="kp-ptr" data-copy="${esc("ferry-fetch '" + k.example_ptr + "'")}"><code>ferry-fetch '${esc(k.example_ptr)}'</code><span class="kp-cp">Copy</span></button>` : ""}
      </div>`;
    }).join("") + `<p class="co-small co-muted">Counts may be off after a /compact: Ferry only partly tracks them across one.</p>`;
  }

  function proposeHTML(kinds) {
    const sel = S.propose;
    const kindBtns = kinds.map(k => `<button type="button" data-pkind="${esc(k.kind)}" aria-pressed="${sel.kind === k.kind}">${esc(k.kind)}</button>`).join("") || `<span class="co-small co-muted">No kind seen yet.</span>`;
    let out = "";
    if (sel.kind && sel.policy) {
      const k = kinds.find(x => x.kind === sel.kind) || {};
      const p = P.proposeFilter({ kind: sel.kind, policy: sel.policy, set: null, humanSender: !!k.human_sender }, { hName: say("{h.Name}"), now: Date.now() / 1000 });
      out = p.refused ? `<p class="kp-warn" data-refused>${esc(p.refused)}</p>`
        : `<p class="kp-clab">1. To ${sayHTML("{name}")} first</p><textarea readonly rows="5" data-consent-msg>${esc(p.message)}</textarea>
           <p class="kp-clab">2. The steward block</p><div class="fl-steward" data-steward aria-disabled="true">waiting for ${sayHTML("{pos}")} yes (<code>consent ${esc(p.id)}</code>) · no Copy yet: Ferry can't yet check a rule before it runs. Filters live in the <code>ferry.tags.rules</code> array of ${sayHTML("{pos}")} own <code>~/preferences.json</code>, are validated by <code>ferry_config.py</code>, and take effect at a proxy restart.</div>`;
    }
    return `<p class="co-small co-muted">Consent first: the page writes a message to ${sayHTML("{name}")}; the steward's step stays greyed until ${sayHTML("{sub} {says|say}")} yes.</p>
      <div class="co-row fl-pk">${kindBtns}</div>
      <div class="co-row fl-pk"><button type="button" data-ppol="minimal" aria-pressed="${sel.policy === "minimal"}">minimal</button><button type="button" data-ppol="discard" aria-pressed="${sel.policy === "discard"}">discard</button></div>
      <p class="co-small co-muted">minimal = answer a ring from a small declared context; discard = the ring is still answered by the whole mind, only older copies are dropped from history.</p>
      ${out}`;
  }

  function render() {
    const r = S.r;
    if (!r) return;
    if (stopW) { stopW(); stopW = null; }
    if (!r.ok) { root.dataset.state = "failed"; root.innerHTML = `<div class="co-placeholder" style="min-height:120px">${failureHTML(r, "api/v1/filters")}</div>`; return; }
    const D = r.data;
    if (D.view === "no-tags-feature") { root.dataset.state = "no-tags-feature"; root.innerHTML = tagsTooOldHTML("filters"); return; }
    const banner = D.privacy_mode_source === "fail-closed" ? `<div class="banner kp-privbanner" data-failclosed>${sayHTML("{Pos}")} privacy setting couldn't be read, so everything on this tab is shown as private.</div>`
      : D.privacy_mode_source === "undeclared" && D.state !== "absent" ? `<div class="banner kp-privbanner" data-undeclared>${sayHTML("{Name}")} has no privacy setting, so this tab withholds what could be private.</div>` : "";
    if (D.view === "could-not-look") { root.dataset.state = "could-not-look"; root.innerHTML = `${banner}<div class="co-placeholder" style="min-height:120px" data-could-not-look><b>Could not look.</b><span>${esc(D.reason || "")}</span><span class="co-small">Nothing is drawn rather than drawing a blank as zero.</span></div>`; return; }
    if (D.state === "absent") { root.dataset.state = "absent"; root.innerHTML = banner + tagsNotOnHTML("filters"); return; }
    if (D.state === "off" || D.state === "off:kill-switch") {
      root.dataset.state = "off";
      root.innerHTML = `${banner}<div class="kp-calm" data-state-off><p class="kp-calm-h">${D.state === "off" ? "Tags are off for this mind." : "Kill switch present for this mind."}</p><p class="co-small co-muted">${D.state === "off" ? `No filter runs: every message gets ${sayHTML("{pos}")} whole mind. <code>ferry.tags.enabled</code> is false.` : "The spool is not read and no rule runs while it is present."}</p></div>`;
      return;
    }
    if (typeof D.state === "string" && D.state.startsWith("config-error")) { root.dataset.state = "config-error"; root.innerHTML = `${banner}<div class="co-placeholder" data-could-not-look><b>Ferry's tags configuration has an error</b><span>${esc(D.state.slice(13) || "field not named")}</span></div>`; return; }
    root.dataset.state = "ok";
    const rules = arr(D.rules), kinds = arr(D.kinds), c = D.counts || {}, L = D.lanes || {};
    const state = `<p class="co-small co-muted fl-state" data-state-line>Filters: ${fmt(c.rules)} ${c.rules === 1 ? "rule" : "rules"} loaded · small-context: ${fmt(c.minimal)} · drop-old-copies: ${fmt(c.discard)} · neither: ${fmt(c.neither)} ${c.neither === 1 ? "kind" : "kinds"} seen · rules read at Ferry start</p>`;
    const nMin = Object.values(L.minimal || {}).reduce((s, v) => s + v.n, 0);
    const medMin = (() => { const xs = Object.values(L.minimal || {}).flatMap(v => arr(v.points).map(p => p[1])).filter(x => x !== null).sort((a, b) => a - b); return xs.length ? xs[Math.floor(xs.length / 2)] : null; })();
    const about = v => `<span class="kp-est-t" data-basis="est">about ${esc(P.kTok(v))} (est.)</span>`;
    const mainMed = L.main ? L.main.median_est : null;
    // ONE plain sentence that answers "what does a doorbell cost?", then ONE quiet caveat line
    const head = !rules.length ? `<p class="fl-head" data-headline>No filters are set for ${sayHTML("{name}")}, so every doorbell gets ${sayHTML("{pos}")} whole mind.</p>`
      : nMin === 0 ? `<p class="fl-head" data-headline>Last 24 h: no doorbells answered on small context${num(mainMed) !== null ? `; every request used the full window of ${about(mainMed)}` : ""}.</p>`
      : `<p class="fl-head" data-headline>Last 24 h: ${fmt(nMin)} ${nMin === 1 ? "doorbell" : "doorbells"} answered on small context, ${about(medMin)}${nMin === 1 ? "" : " each"}${num(mainMed) !== null ? `, instead of the full window of ${about(mainMed)}` : ""}.</p>`;
    const unproven = D.t23b_open ? `<span data-unproven>Small-context answers are built but not yet proven against the real model${rules.length && nMin === 0 ? ", so a quiet strip may mean not sampled yet" : ""}. </span>` : "";
    const basis = `<p class="co-small co-muted" data-basis-line>Sizes are estimates from message length${L.raw_chars ? "" : " (this metrics.csv has no raw_chars column, so no size is drawn)"}. ${unproven}Whether a small answer paid off isn't measured yet, and Ferry doesn't report break-outs yet.</p>`;
    root.innerHTML = `${banner}${head}${basis}
      <div class="co-chart fl-chan" data-chan-wrap></div><p class="co-small co-muted" data-binsize></p>
      <div data-binlist-wrap>${binListHTML()}</div>${state}
      <section class="kp-sec"><div class="kp-sechead"><h3>Dropped at the door</h3></div>${doorHTML(rules, kinds)}</section>
      <details class="co-twisty kp-tw" data-twisty="rules" open data-open-phone="false"><summary>Rule cards<span class="co-tw-aside">${fmt(rules.length)}</span></summary><div class="co-twisty-body">${rules.map(x => ruleCardHTML(x, kinds, L)).join("") || `<p class="co-small co-muted">No rules.</p>`}</div></details>
      <details class="co-twisty kp-tw" data-twisty="propose"><summary>Propose a filter</summary><div class="co-twisty-body" data-propose>${proposeHTML(kinds)}</div></details>
      <section class="kp-sec"><h3 class="kp-canth">What this can't show</h3><ul class="co-small co-muted kp-cant">
        <li>ring and heartbeat content</li><li>break-outs: Ferry doesn't report these yet</li>
        <li>whether a small answer paid off against the 1 h cache (not measured yet)</li><li>what the mind would have done with full context</li>
        <li>live-reload state</li><li>counts across a /compact (only partly tracked)</li></ul></section>`;
    const cb = root.querySelector("[data-chan-wrap]");
    const draw = () => { drawChannels(cb); const s = cb.querySelector("[data-channels]"); const bh = s && s.getAttribute("data-bin-hours"); const pk = s && s.getAttribute("data-peak"); root.querySelector("[data-binsize]").textContent = bh ? `Bars are ${bh} h bins; tap one to list it. ${pk ? `MAIN's thickness is its median body against its own peak (${P.kTokEst(+pk)}).` : "MAIN's thickness is not drawn: this metrics.csv carries no body sizes (no raw_chars column)."}` : ""; };
    draw();
    stopW = observeWidth(cb, draw);
  }

  root.addEventListener("click", async ev => {
    const g = ev.target.closest && ev.target.closest("[data-bin]");
    if (g && root.contains(g)) { S.bin = g.getAttribute("data-bin"); root.querySelector("[data-binlist-wrap]").innerHTML = binListHTML(); return; }
    const b = ev.target.closest("button"); if (!b || !root.contains(b)) return;
    if (b.dataset.pkind) { S.propose.kind = b.dataset.pkind; root.querySelector("[data-propose]").innerHTML = proposeHTML(arr(S.r.data.kinds)); }
    else if (b.dataset.ppol) { S.propose.policy = b.dataset.ppol; root.querySelector("[data-propose]").innerHTML = proposeHTML(arr(S.r.data.kinds)); }
    else if (b.dataset.copy) {
      const ok = await copyText(b.dataset.copy), cp = b.querySelector(".kp-cp");
      if (cp) { cp.textContent = ok ? "Copied" : "Copy failed"; setTimeout(() => { cp.textContent = "Copy"; }, 1600); }
    }
  });

  async function load() { S.r = await api.get("api/v1/filters"); render(); }
  load();
  const stopN = api.onNames ? api.onNames(render) : () => {};
  return {
    refresh: load, shown: render,
    resize() { const cb = root.querySelector("[data-chan-wrap]"); if (cb && S.r && S.r.ok && S.r.data.view === "ok") drawChannels(cb); },
    unmount() { stopN(); if (stopW) stopW(); },
  };
}
