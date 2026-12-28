// Browser checks for the v1 proof pass, driven over the Chrome DevTools Protocol. No screenshots are taken.
//   node [--experimental-websocket] tests/cdp_check.mjs <mode> <port> [args]
// Prints ONE JSON line on stdout (numbers, labels, class names; page text only for SYNTHETIC fixtures).
// Exit 0 = it ran (pass/fail is judged by the python test from the JSON); exit 3 + "COULD-NOT-RUN" on stderr
// when Chrome cannot be started. Headless Chrome profile lives in a temp dir and is removed on exit.
// Modes:
//   layout              every tab, phone 384x694 + desktop 1440x900: page scroll width, targets under 44 px, console errors
//   text                every tab (phone): the visible text of the tab panel + the top bar (SYNTHETIC fixtures only)
//   est                 Events tab (desktop): candles drawn as estimates vs events whose provenance is an estimate
//   kept [explain]      the Pinned tab (#kept), phone + desktop: text, markup, the hold, layout, nav, the action box
//   filters             the Filters tab, phone + desktop: text, markup, the channels' bins, layout, nav
//   curations           Tide (range buttons, picker, cards, waiting bands, page height), then Yeeted, Events and Ferry: the count
//                       each prints, phone and desktop (SYNTHETIC fixtures, row OC3)
//   leak <canaries> <is> every tab + the Events detail of each i (desktop): which canaries the document holds (PF9)
//   touch               phone: two-finger pinch inside each chart (chart changes, page zoom/scroll does not);
//                       one-finger drag outside charts (the page scrolls)
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const [mode, port, ...rest] = process.argv.slice(2);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const TABS = ["now", "tide", "events", "yeeted", "voice", "ferry"];
const BASE = `http://127.0.0.1:${port}/`;

const prof = fs.mkdtempSync(path.join(os.tmpdir(), "obs-cdp-"));
const chromeBin = process.env.OBS_CHROME || "google-chrome";
let ch;
try {
  ch = spawn(chromeBin, ["--headless=new", "--no-sandbox", "--disable-gpu", "--remote-debugging-port=0",
    `--user-data-dir=${prof}`, "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
} catch (e) { console.error("COULD-NOT-RUN: cannot start Chrome: " + e.message); process.exit(3); }
const rmProf = () => { try { fs.rmSync(prof, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }); } catch (e) {} };
const cleanup = () => { try { ch.kill("SIGKILL"); } catch (e) {} rmProf(); };
process.on("exit", cleanup);
// at the end: stop Chrome, wait for it to exit (its children write to the profile until then), remove the profile
async function finish(code) {
  const gone = new Promise(r => { if (ch.exitCode !== null) r(); else ch.once("exit", r); });
  try { ch.kill("SIGTERM"); } catch (e) {}
  await Promise.race([gone, sleep(5000)]);
  try { ch.kill("SIGKILL"); } catch (e) {}
  await sleep(500);
  rmProf();
  process.exit(code);
}
ch.on("error", e => { console.error("COULD-NOT-RUN: cannot start Chrome: " + e.message); process.exit(3); });
const wsUrl = await Promise.race([
  new Promise(res => { let b = ""; ch.stderr.on("data", d => { b += d; const m = b.match(/ws:\/\/\S+/); if (m) res(m[0]); }); }),
  sleep(20000).then(() => null)]);
if (!wsUrl) { console.error("COULD-NOT-RUN: Chrome gave no DevTools URL in 20 s"); process.exit(3); }
const ws = new WebSocket(wsUrl); await new Promise(r => ws.onopen = r);
let id = 0; const pend = {}; const errors = {}; const handlers = []; const targetOf = {};
ws.onmessage = e => {
  const m = JSON.parse(e.data);
  if (m.id && pend[m.id]) { pend[m.id](m); delete pend[m.id]; }
  const sid = m.sessionId;
  if (m.method === "Runtime.exceptionThrown") (errors[sid] ||= []).push("exception: " + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text || "").split("\n")[0].slice(0, 160));
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") (errors[sid] ||= []).push("console.error: " + m.params.args.map(a => a.value ?? a.description).join(" ").slice(0, 160));
  for (const h of handlers) h(m);
  if (m.method === "Log.entryAdded" && m.params.entry.level === "error") (errors[sid] ||= []).push("log: " + (m.params.entry.text || "").slice(0, 160));
};
const send = (method, params = {}, sessionId) => new Promise(r => { const i = ++id; pend[i] = r; ws.send(JSON.stringify({ id: i, method, params, sessionId })); });
const ev = async (sid, expression) => {
  const r = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true }, sid);
  if (r.result?.exceptionDetails) throw new Error("evaluate: " + (r.result.exceptionDetails.exception?.description || "").slice(0, 300));
  return r.result?.result?.value;
};
async function page(w, h, mobile) {
  const t = await send("Target.createTarget", { url: "about:blank" });
  const a = await send("Target.attachToTarget", { targetId: t.result.targetId, flatten: true });
  const sid = a.result.sessionId;
  targetOf[sid] = t.result.targetId;
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: mobile ? 2 : 1, mobile }, sid);
  if (mobile) await send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 5 }, sid);
  await send("Page.enable", {}, sid); await send("Runtime.enable", {}, sid); await send("Log.enable", {}, sid);
  return sid;
}
const PANEL = `(document.querySelector('.tabpanel:not([hidden])') || document.body)`;
async function open(sid, tab) {
  errors[sid] = [];
  await send("Page.navigate", { url: BASE + "#" + tab }, sid);
  // settled: the panel's text length unchanged for 1.2 s, after at least 1.5 s; at most 15 s
  let last = -1, stable = 0;
  for (let t = 0; t < 15000; t += 300) {
    await sleep(300);
    let n = -1;
    try { n = await ev(sid, `${PANEL}.innerText.length + ':' + document.querySelectorAll('svg *').length`); } catch (e) {}
    stable = (n === last) ? stable + 300 : 0; last = n;
    if (t >= 1500 && stable >= 1200) break;
  }
}
const out = { mode, results: {} };

const VIS = `const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden' && e.offsetParent !== null; };`;
const LAYOUT = `(() => { const P = ${PANEL}; ${VIS}
  const tg = [...document.querySelectorAll('.topbar a,.topbar button')].concat([...P.querySelectorAll('button,a[href],summary,select,input:not([type=hidden]),[role=button]')]).filter(vis);
  const small = tg.filter(b => { const r = b.getBoundingClientRect(); return r.height < 44 || r.width < 44; })
    .map(b => (b.tagName + '.' + (typeof b.className === 'string' ? b.className : '')).slice(0, 40) + ' ' + Math.round(b.getBoundingClientRect().width) + 'x' + Math.round(b.getBoundingClientRect().height));
  const W = document.documentElement.clientWidth;
  const wide = [...document.querySelectorAll('body *')].filter(e => e.getBoundingClientRect().right > W + 1 && vis(e)).slice(0, 5)
    .map(e => (e.tagName + '.' + (typeof e.className === 'string' ? e.className : '') + '#' + e.id).slice(0, 40));
  return { W, scrollW: document.documentElement.scrollWidth, targets: tg.length, nSmall: small.length, small: small.slice(0, 8), wide }; })()`;

if (mode === "layout") {
  for (const [vn, w, h, mob] of [["phone", 384, 694, true], ["desktop", 1440, 900, false]]) {
    const sid = await page(w, h, mob);
    for (const tab of TABS) {
      await open(sid, tab);
      const m = await ev(sid, LAYOUT);
      m.errors = (errors[sid] || []).slice();
      out.results[`${vn} ${tab}`] = m;
    }
  }
} else if (mode === "text") {
  const sid = await page(384, 694, true);
  for (const tab of TABS) {
    await open(sid, tab);
    out.results[tab] = await ev(sid, `(() => ({ panel: ${PANEL}.innerText, panelAll: ${PANEL}.textContent,
      top: (document.querySelector('.topbar')||{innerText:''}).innerText, title: document.title,
      batt: document.getElementById('battPct')?.textContent ?? null }))()`);
    out.results[tab].errors = (errors[sid] || []).slice();
  }
  // the mind's colour (spec 43 B): what the page derived from the profile, and what the CSS actually resolves
  out.colour = await ev(sid, `(async () => { const C = await import('/common.js'); const r = document.documentElement;
    const css = () => getComputedStyle(r).getPropertyValue('--fam-mind').trim();
    const prev = r.getAttribute('data-theme');
    r.setAttribute('data-theme', 'dark'); const dark = css();
    r.setAttribute('data-theme', 'light'); const light = css();
    if (prev === null) r.removeAttribute('data-theme'); else r.setAttribute('data-theme', prev);
    return { state: C.identityColors(), cssDark: dark, cssLight: light }; })()`);
} else if (mode === "est") {
  const sid = await page(1440, 900, false);
  await open(sid, "events");
  out.results = await ev(sid, `(async () => {
    const C = await import('/common.js');
    const evs = (await (await fetch('/api/v1/events')).json()).events;
    const P = ${PANEL};
    const svg = P.querySelector('[data-chart] svg') || P.querySelector('svg');
    const all = svg ? [...svg.querySelectorAll('rect, line')] : [];
    const hatched = all.filter(n => (n.getAttribute('fill') || '').includes('co-hatch') || (n.style.fill || '').includes('co-hatch'));
    const dashedDoji = all.filter(n => n.tagName === 'line' && n.getAttribute('stroke-dasharray') === '3 2');
    const estEvents = evs.filter(e => C.isEstimate(e));
    // the shared copy helpers every tab uses for sizes: an estimate must SAY so, a measurement must not
    const tipBad = [];
    // estimate style = the warn colour on "how the size is known" (detail pane) and on the provenance (tooltip)
    for (const e of evs) {
      const rows = C.eventSizeRows(e).filter(Boolean).map(r => r.join(' ')).join(' | ');
      const tip = C.eventTipHTML(e);
      const est = C.isEstimate(e);
      if (est !== /var\\(--warn\\)/.test(rows)) tipBad.push((est ? 'estimate without' : 'measurement with') + ' estimate style (detail): i=' + e.i);
      if (est !== /var\\(--warn\\)/.test(tip)) tipBad.push((est ? 'estimate without' : 'measurement with') + ' estimate style (tooltip): i=' + e.i);
    }
    // per candle (verifier defect 5): every drawn candle body maps back to its event by data-i, and for a
    // non-shrink event "drawn as an estimate" (hatched fill / dashed doji) holds exactly when it IS one
    const byI = new Map(evs.map(e => [String(e.i), e]));
    const bodies = svg ? [...svg.querySelectorAll('[data-i]')] : [];
    const perBad = []; let perChecked = 0, perEst = 0, perShrinkSkipped = 0, unmapped = 0;
    for (const n of bodies) {
      const e = byI.get(n.getAttribute('data-i'));
      if (!e) { unmapped++; continue; }
      if (C.eventShrinks && C.eventShrinks(e)) { perShrinkSkipped++; continue; }
      const drawnEst = n.tagName === 'rect'
        ? ((n.getAttribute('fill') || '') + (n.style.fill || '')).includes('co-hatch')
        : n.getAttribute('stroke-dasharray') === '3 2';
      const est = C.isEstimate(e);
      perChecked++; if (est) perEst++;
      if (drawnEst !== est) perBad.push((est ? 'estimate drawn measured' : 'measurement drawn as estimate') + ': i=' + e.i);
    }
    return { events: evs.length, estEvents: estEvents.length,
      perChecked, perEst, perShrinkSkipped, unmapped, perBad: perBad.slice(0, 10), nPerBad: perBad.length,
      estNonShrink: estEvents.filter(e => !(C.eventShrinks && C.eventShrinks(e))).length,
      hatchedCandles: hatched.length, dashedDoji: dashedDoji.length, haveHatchPattern: !!(svg && svg.querySelector('pattern#co-hatch')),
      helper: !!C.eventSizeRows, tipBad: tipBad.slice(0, 10), nTipBad: tipBad.length };
  })()`);
  out.results.errors = (errors[sid] || []).slice();
} else if (mode === "touch") {
  const sid = await page(384, 694, true);
  const touch = (type, pts) => send("Input.dispatchTouchEvent", { type, touchPoints: pts.map((p, i) => ({ x: p[0], y: p[1], id: i + 1, radiusX: 4, radiusY: 4, force: 1 })) }, sid);
  async function gesture(a, b, n = 12) {
    await touch("touchStart", a); await sleep(30);
    for (let k = 1; k <= n; k++) { await touch("touchMove", a.map((p, j) => [p[0] + (b[j][0] - p[0]) * k / n, p[1] + (b[j][1] - p[1]) * k / n])); await sleep(25); }
    await touch("touchEnd", []); await sleep(500);
  }
  const CH = { tide: "[data-chart]", events: "[data-chart]", yeeted: "[data-strip]", voice: "[data-chart]", ferry: "[data-strip]" };
  const FP = sel => `(() => { const el=${PANEL}.querySelector('${sel}'); if (!el) return null; let s=''; el.querySelectorAll('text').forEach(t=>s+=t.textContent+'|'); el.querySelectorAll('rect,line,path,circle').forEach(n=>s+=(n.getAttribute('x')||n.getAttribute('x1')||n.getAttribute('cx')||n.getAttribute('d')||'')+(n.getAttribute('width')||'')+','); let h=5381; for (let i=0;i<s.length;i++) h=((h*33)^s.charCodeAt(i))>>>0; return h.toString(36); })()`;
  const RECT = sel => `(() => { const el=${PANEL}.querySelector('${sel}'); if (!el) return null; const r=el.getBoundingClientRect(); return {x:r.x,y:r.y,w:r.width,h:r.height}; })()`;
  for (const [tab, sel] of Object.entries(CH)) {
    await open(sid, tab);
    let c = await ev(sid, RECT(sel));
    if (!c) { out.results[tab] = { chart: false }; continue; }
    await ev(sid, `scrollBy(0, ${Math.round(c.y - 150)})`); await sleep(400);
    c = await ev(sid, RECT(sel));
    const cx = c.x + c.w / 2, cy = c.y + Math.min(c.h / 2, 60);
    const f0 = await ev(sid, FP(sel)), y0 = await ev(sid, "scrollY"), x0 = await ev(sid, "scrollX");
    await gesture([[cx - 25, cy], [cx + 25, cy]], [[cx - 120, cy], [cx + 120, cy]]);
    const f1 = await ev(sid, FP(sel));
    out.results[tab] = { chart: true, chartChanged: f1 !== f0, pageDy: (await ev(sid, "scrollY")) - y0,
      pageDx: (await ev(sid, "scrollX")) - x0, vvScale: await ev(sid, "visualViewport.scale"), errors: (errors[sid] || []).slice() };
  }
  // outside charts: a one-finger upward drag on the page's own text scrolls the page
  await open(sid, "now");
  await ev(sid, "scrollTo(0, 0)"); await sleep(300);
  const pt = await ev(sid, `(() => { const P=${PANEL}; const els=[...P.querySelectorAll('p,h1,h2,.co-small')].filter(e=>!e.closest('svg,[data-chart],[data-strip],button,a,summary')); for (const e of els) { const r=e.getBoundingClientRect(); if (r.top > 120 && r.bottom < innerHeight - 60 && r.width > 100) return {x: r.x + 20, y: r.y + r.height/2}; } return {x: 30, y: innerHeight/2}; })()`);
  const y0 = await ev(sid, "scrollY");
  await gesture([[pt.x, pt.y + 150 > 650 ? 600 : pt.y + 150]], [[pt.x, 120]]);
  out.results.outside = { pageDy: (await ev(sid, "scrollY")) - y0, docH: await ev(sid, "document.documentElement.scrollHeight"),
    vvScale: await ev(sid, "visualViewport.scale") };
} else if (mode === "kept" || mode === "filters") {
  // the Pinned tab (#kept, rows K1..K6, PF2, PF7) or the Filters tab (#filters, K4, PF5), phone and desktop:
  // text and markup (SYNTHETIC fixtures only), the hero's geometry, the layout checks, the nav; on desktop
  // (Pinned) the action box after "What should happen to this?" -> each action, on a public and a private row.
  // rest[0] === "explain": also read the page with Explain on (presentation mode).
  // ONE target for both views (re-emulated between them): a second target's first load had its stylesheets,
  // modules and fetches canceled (net::ERR_ABORTED) about 1 run in 3 under the full proof pass (load 20+ on 4 cores)
  const ROOT = mode === "kept" ? "[data-kept]" : "[data-filters]";
  let sid = null;
  for (const [vn, w, h, mob] of [["phone", 384, 694, true], ["desktop", 1440, 900, false]]) {
    if (!sid) sid = await page(w, h, mob);
    else {
      await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: mob ? 2 : 1, mobile: mob }, sid);
      await send("Emulation.setTouchEmulationEnabled", { enabled: mob, maxTouchPoints: mob ? 5 : 1 }, sid);
      await send("Page.navigate", { url: "about:blank" }, sid); await sleep(300);
    }
    const netFail = [];
    await send("Network.enable", {}, sid);
    handlers.length = 0;
    handlers.push(msg => { if (msg.sessionId === sid && msg.method === "Network.loadingFailed")
      netFail.push(`${msg.params.type || "?"} ${msg.params.errorText}${msg.params.canceled ? " (canceled)" : ""}`); });
    const t0 = Date.now();
    let retried = false;
    for (let attempt = 0; attempt < 3; attempt++) {
      if (attempt) { await send("Page.navigate", { url: "about:blank" }, sid); await sleep(2000 * attempt); }
      await open(sid, mode === "kept" ? "kept" : "filters");
      let st = null;
      for (let t = 0; t < 20000 && !st; t += 250) {
        try { st = await ev(sid, `(${PANEL}.querySelector('${ROOT}') || {dataset: {}}).dataset.state || null`); } catch (e) {}
        if (!st) await sleep(250);
      }
      const loadFailed = !st || st === "failed" || (errors[sid] || []).some(e => /dynamically imported module|Failed to fetch/.test(e));
      if (!loadFailed || attempt === 2) break;
      retried = { attempt: attempt + 1, state: st, after_ms: Date.now() - t0, errors: (errors[sid] || []).slice(0, 4), net: netFail.slice(0, 6) };
    }
    await sleep(400);
    const READ = `(() => { const P = ${PANEL}; const K = P.querySelector('${ROOT}');
      const hold = P.querySelector('[data-hold]'), ch = P.querySelector('[data-channels]'), hero = hold || ch;
      const hr = hero ? hero.getBoundingClientRect() : null;
      const seg = document.getElementById('seg'); const segR = seg ? seg.getBoundingClientRect() : null;
      const segItems = seg ? [...seg.querySelectorAll('a,button')].map(e => { const r = e.getBoundingClientRect(); return { t: e.textContent.trim(), w: Math.round(r.width), h: Math.round(r.height), clip: e.scrollWidth > e.clientWidth + 1 }; }) : [];
      const est = [...P.querySelectorAll('[data-basis="est"]')];
      return { panel: P.innerText, html: P.innerHTML, state: K ? K.dataset.state : null,
        hold: hold ? { scaleMax: +hold.getAttribute('data-scale-max'), blocks: [...hold.querySelectorAll('[data-block]')].map(g => ({ kind: g.getAttribute('data-block'), tokens: +g.getAttribute('data-tokens'), h: g.getBoundingClientRect().height })),
          plotH: null, offscale: [...hold.querySelectorAll('[data-offscale]')].map(e => e.textContent), marks: [...hold.querySelectorAll('[data-mark]')].map(e => e.getAttribute('data-mark')) } : null,
        heroH: hr ? Math.round(hr.height) : 0, vh: innerHeight,
        binPx: ch ? +ch.getAttribute('data-bin-px') : null, binHours: ch ? +ch.getAttribute('data-bin-hours') : null,
        seg: segR && segR.width ? { W: Math.round(segR.width), scrollW: seg.scrollWidth, clientW: seg.clientWidth, items: segItems } : null,
        estN: est.length, estBare: est.filter(e => !(e.classList.contains('kp-est') || e.classList.contains('kp-est-t'))).length,
        headline: (P.querySelector('[data-headline]') || {}).innerText || null, curates: (P.querySelector('[data-curates]') || {}).innerText || null,
        caveat: (P.querySelector('[data-basis-line]') || {}).innerText || null,
        totals: Object.fromEntries([...P.querySelectorAll('[data-total]')].map(e => [e.dataset.total, e.innerText])),
        witness: [...P.querySelectorAll('[data-witness]')].map(e => e.dataset.witness + ': ' + e.innerText),
        states: [...P.querySelectorAll('[data-row]')].map(r => ({ rid: r.dataset.row, priv: r.hasAttribute('data-private-row'), state: (r.querySelector('[data-pin-state]') || {}).textContent || null,
          name: (r.querySelector('[data-name]') || {}).textContent || null, nameHTML: (r.querySelector('[data-name]') || {}).innerHTML || null,
          sent: (r.querySelector('[data-sent-to]') || {}).textContent || null, text: r.textContent })),
        sentHead: [...P.querySelectorAll('[data-sent-to]')].map(e => e.innerText).filter(Boolean),
        privCollapsed: [...P.querySelectorAll('[data-priv-collapsed] > summary')].map(e => e.innerText),
        door: [...P.querySelectorAll('[data-door]')].map(e => e.innerText), wholeMind: P.querySelectorAll('[data-door] [data-whole-mind]').length,
        goev: [...P.querySelectorAll('[data-goev]')].map(e => e.innerText), notFound: P.querySelectorAll('[data-notfound]').length }; })()`;
    const m = await ev(sid, READ);
    m.waitMs = Date.now() - t0; m.retried = retried; m.netFail = netFail.slice(0, 10);
    Object.assign(m, await ev(sid, LAYOUT));
    if (!mob && mode === "kept") {
      // the action box, every action, on the first public row and on the first private row; the strength rule
      m.actions = {};
      for (const [which, selr] of [["public", "[data-act^='pub:pin']"], ["private", "[data-act^='priv:']"]]) {
        const has = await ev(sid, `(() => { const d = ${PANEL}.querySelector('[data-priv-collapsed]'); if (d) d.open = true; return !!${PANEL}.querySelector("${selr}"); })()`);
        if (!has) continue;
        await ev(sid, `${PANEL}.querySelector("${selr}").click()`); await sleep(250);
        const box = { join: await ev(sid, `(${PANEL}.querySelector('[data-join]') || {}).innerText || null`),
          yeetSub: await ev(sid, `(${PANEL}.querySelector('[data-yeet-sub]') || {}).innerText || null`) };
        for (const act of ["keep", "yeet-now", "let-go", "mark-private"]) {
          await ev(sid, `(() => { const b = ${PANEL}.querySelector('[data-action-box] [data-do="${act}"]'); if (b && !b.disabled) b.click(); })()`); await sleep(200);
          const r = await ev(sid, `(() => { const P = ${PANEL}; return { cmd: (P.querySelector('[data-cmd]') || {}).textContent || null, check: (P.querySelector('[data-check]') || {}).textContent || null,
            msg: (P.querySelector('[data-msg]') || {}).value || null, exit: (P.querySelector('[data-exit]') || {}).textContent || null,
            copy: !!P.querySelector('[data-copymsg]'), pickStrength: !!P.querySelector('[data-pick-strength]'), preview: (P.querySelector('[data-preview]') || {}).innerText || null,
            box: (P.querySelector('[data-action-box]') || {}).innerText || null }; })()`);
          box[act] = r;
          if (act === "keep") for (const sv of ["always", "longer"]) {
            await ev(sid, `(() => { const b = ${PANEL}.querySelector('[data-strength="${sv}"]'); if (b) b.click(); })()`); await sleep(200);
            box["keep-" + sv] = await ev(sid, `(() => { const P = ${PANEL}; return { cmd: (P.querySelector('[data-cmd]') || {}).textContent || null, msg: (P.querySelector('[data-msg]') || {}).value || null, copy: !!P.querySelector('[data-copymsg]'), preview: (P.querySelector('[data-preview]') || {}).innerText || null }; })()`);
          }
        }
        m.actions[which] = box;
        await ev(sid, `(() => { const b = ${PANEL}.querySelector('[data-closeact]'); if (b) b.click(); })()`); await sleep(200);
      }
      // undo from the receipt, and Read this together
      await ev(sid, `(() => { const b = ${PANEL}.querySelector('[data-undo]'); if (b) b.click(); })()`); await sleep(250);
      m.undo = await ev(sid, `(${PANEL}.querySelector('[data-undo-msg]') || {}).value || null`);
      m.together = await ev(sid, `(${PANEL}.querySelector('[data-together]') || {}).value || null`);
      m.receipts = await ev(sid, `(${PANEL}.querySelector('[data-twisty="receipts"]') || {}).innerText || null`);
      m.html2 = await ev(sid, `${PANEL}.innerHTML`);
    }
    if (rest[0] === "explain" && !mob) {
      await ev(sid, `import('/common.js').then(C => C.Explain.set(true))`); await sleep(700);
      m.present = await ev(sid, `({ panel: ${PANEL}.innerText, html: ${PANEL}.innerHTML })`);
      await ev(sid, `import('/common.js').then(C => C.Explain.set(false))`); await sleep(300);
    }
    m.errors = (errors[sid] || []).slice();
    out.results[vn] = m;
  }
} else if (mode === "shot") {
  // a look at actual size, for a person (never by the proof pass): rest[0] the tab, rest[1] the directory for the PNGs
  for (const [vn, w, h, mob] of [["phone", 384, 694, true], ["desktop", 1440, 900, false]]) {
    const sid = await page(w, h, mob);
    await open(sid, rest[0]);
    await sleep(800);
    const full = await ev(sid, "document.documentElement.scrollHeight");
    const r = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true,
      clip: { x: 0, y: 0, width: w, height: Math.min(full, 6000), scale: 1 } }, sid);
    const f = path.join(rest[1], `${rest[0].replace(/[^a-z0-9]+/gi, "-")}-${vn}.png`);
    fs.writeFileSync(f, Buffer.from(r.result.data, "base64"));
    out.results[vn] = { file: f, height: full, errors: (errors[sid] || []).slice() };
  }
} else if (mode === "curations") {
  const TIDE = `(() => { const P = ${PANEL}; const c = P.querySelector('[data-chart]'); const r = c ? c.getBoundingClientRect() : null;
    const W = c ? c.clientWidth : 1;
    return { text: P.innerText, titles: [...P.querySelectorAll('.tide-card h3')].map(e => e.innerText), options: [...(P.querySelector('[data-earlier]') || { options: [] }).options].map(o => o.text),
      details: (P.querySelector('.tide-card details') || { textContent: '' }).textContent, buttons: P.querySelectorAll('[data-ranges] button').length, curButtons: [...P.querySelectorAll('[data-ranges] button[data-r^="c"]')].map(b => b.innerText),
      earlier: (P.querySelector('[data-earlier]') || { options: [] }).options.length, cards: P.querySelectorAll('.tide-card').length, all: (P.querySelector('[data-allcards]') || {}).innerText || null,
      never: (P.querySelector('[data-never]') || {}).innerText || null, split: (P.querySelector('[data-cursplit]') || {}).innerText || null, relief: (P.querySelector('.tide-relief') || {}).innerText || null,
      open: P.querySelectorAll('[data-wait="open"]').length, bandShare: [...P.querySelectorAll('[data-wait]')].reduce((s, e) => s + Math.max(0, Math.min(W, e.getBBox().x + e.getBBox().width) - Math.max(0, e.getBBox().x)), 0) / W,
      chartTop: r ? Math.round(r.top + scrollY) : null, pageH: document.documentElement.scrollHeight, vh: innerHeight }; })()`;
  for (const [vn, w, h, mob] of [["phone", 384, 694, true], ["desktop", 1440, 900, false]]) {
    const sid = await page(w, h, mob);
    const m = {};
    await open(sid, "tide");
    m.tide = await ev(sid, TIDE);
    Object.assign(m.tide, await ev(sid, LAYOUT));
    await ev(sid, `(() => { const b = [...${PANEL}.querySelectorAll('[data-ranges] button[data-r^="c"]')].pop(); if (b) b.click(); })()`); await sleep(400);
    m.marks = await ev(sid, `[...${PANEL}.querySelectorAll('[data-chart] text')].map(e => e.textContent).join(' | ')`);
    await ev(sid, `(() => { const s = ${PANEL}.querySelector('[data-earlier]'); if (s) { s.value = s.options[s.options.length - 1].value; s.dispatchEvent(new Event('change', { bubbles: true })); } })()`); await sleep(400);
    m.picked = await ev(sid, `(() => { const s = ${PANEL}.querySelector('[data-earlier]'); return { value: s ? s.value : null, pressed: [...${PANEL}.querySelectorAll('[data-ranges] button[aria-pressed="true"]')].length, foot: ${PANEL}.querySelector('[data-foot]').innerText }; })()`);
    await ev(sid, `(() => { const b = ${PANEL}.querySelector('[data-allcards]'); if (b) b.click(); })()`); await sleep(400);
    m.tideAll = await ev(sid, TIDE);
    for (const tab of ["yeeted", "events", "voice", "ferry"]) {
      await open(sid, tab);
      m[tab] = await ev(sid, `(() => { const P = ${PANEL}; return { text: P.textContent, split: (P.querySelector('[data-cursplit]') || {}).innerText || null, times: (P.querySelector('[data-yeeted-n]') || { dataset: {} }).dataset.yeetedN ?? null, notes: (P.querySelector('[data-notes-n]') || { dataset: {} }).dataset.notesN ?? null,
        apart: [...P.querySelectorAll('[data-apart-row]')].map(e => e.dataset.apartRow + ': ' + e.textContent.trim()), unknown: (P.querySelector('[data-owner-unknown]') || {}).innerText || null,
        ranges: P.querySelectorAll('[data-range^="cur"]').length, owners: [...P.querySelectorAll('[data-owner]')].map(e => e.dataset.owner) }; })()`);
      Object.assign(m[tab], await ev(sid, LAYOUT));
    }
    await open(sid, "now");
    m.now = await ev(sid, `({ text: ${PANEL}.innerText, unknown: (${PANEL}.querySelector('[data-owner-unknown]') || {}).innerText || null })`);
    m.errors = (errors[sid] || []).slice();
    out.results[vn] = m;
  }
} else if (mode === "leak") {
  // row PF9: every tab's whole document (markup and text, banners included), then the Events detail of each
  // event i given, desktop 1440x900. rest[0]: canaries, comma-separated; rest[1]: event i's, comma-separated.
  // Returns, per view, the canaries found (never the page text itself), and the banners' text.
  const can = String(rest[0] || "").split(",").filter(Boolean);
  const is = String(rest[1] || "").split(",").filter(Boolean);
  const sid = await page(1440, 900, false);
  const views = ["now", "tide", "events", "yeeted", "kept", "filters", "voice", "ferry"].concat(is.map(i => `events?i=${i}`));
  for (const v of views) {
    await open(sid, v);
    if (v.startsWith("events?i=")) await sleep(1200);           // the detail pane fetches /api/v1/event/<seq>
    const m = await ev(sid, `(() => { const html = document.documentElement.outerHTML, text = document.body.innerText;
      const P = ${PANEL};
      return { found: ${JSON.stringify(can)}.filter(c => html.includes(c) || text.includes(c)), len: html.length,
        banners: (document.getElementById('banners') || {innerText: ''}).innerText,
        detail: !!P.querySelector('[data-dprev]'),
        panelHead: P.innerText.slice(0, 400) }; })()`);
    m.errors = (errors[sid] || []).slice();
    out.results[v] = m;
  }
} else {
  console.error("unknown mode " + mode); process.exit(2);
}
console.log(JSON.stringify(out));
await finish(0);
