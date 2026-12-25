// Browser checks for the v1 proof pass, driven over the Chrome DevTools Protocol. No screenshots are taken.
//   node [--experimental-websocket] tests/cdp_check.mjs <mode> <port> [args]
// Prints ONE JSON line on stdout (numbers, labels, class names; page text only for SYNTHETIC fixtures).
// Exit 0 = it ran (pass/fail is judged by the python test from the JSON); exit 3 + "COULD-NOT-RUN" on stderr
// when Chrome cannot be started. Headless Chrome profile lives in a temp dir and is removed on exit.
// Modes:
//   layout              every tab, phone 384x694 + desktop 1440x900: page scroll width, targets under 44 px, console errors
//   text                every tab (phone): the visible text of the tab panel + the top bar (SYNTHETIC fixtures only)
//   est                 Events tab (desktop): candles drawn as estimates vs events whose provenance is an estimate
//   kept                the Kept tab, phone + desktop: text, markup, quota geometry, layout, the composer (K rows)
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
} else if (mode === "kept") {
  // the Kept tab (rows K1..K6), phone and desktop: its text and markup (SYNTHETIC fixtures only), the quota
  // bar's geometry, the layout checks, and (desktop) the composer after one "Propose" click
  // ONE target for both views (re-emulated between them): a second target's first load had its stylesheets,
  // modules and fetches canceled (net::ERR_ABORTED) about 1 run in 3 under the full proof pass (load 20+ on 4 cores)
  let sid = null;
  for (const [vn, w, h, mob] of [["phone", 384, 694, true], ["desktop", 1440, 900, false]]) {
    if (!sid) sid = await page(w, h, mob);
    else {
      await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: mob ? 2 : 1, mobile: mob }, sid);
      await send("Emulation.setTouchEmulationEnabled", { enabled: mob, maxTouchPoints: mob ? 5 : 1 }, sid);
      await send("Page.navigate", { url: "about:blank" }, sid); await sleep(300);
    }
    // every request that failed at the network level, named (a diagnosis for a flaky load, not a check)
    const netFail = [];
    await send("Network.enable", {}, sid);
    handlers.length = 0;
    handlers.push(msg => { if (msg.sessionId === sid && msg.method === "Network.loadingFailed")
      netFail.push(`${msg.params.type || "?"} ${msg.params.errorText}${msg.params.canceled ? " (canceled)" : ""}`); });
    const t0 = Date.now();
    let retried = false;
    for (let attempt = 0; attempt < 3; attempt++) {
      if (attempt) { await send("Page.navigate", { url: "about:blank" }, sid); await sleep(2000 * attempt); }
      await open(sid, "kept");
      // the tab has drawn a state (not "Loading…"): at most 20 s more, on a busy machine
      let st = null;
      for (let t = 0; t < 20000 && !st; t += 250) {
        try { st = await ev(sid, `(${PANEL}.querySelector('[data-kept]') || {dataset: {}}).dataset.state || null`); } catch (e) {}
        if (!st) await sleep(250);
      }
      // a page whose own load failed (its modules or its API call canceled by the browser, net::ERR_ABORTED, seen
      // only on the SECOND view under the full proof pass at load 20+ on 4 cores; never a server error: its stderr
      // has no traceback) is loaded again, at most twice, and every retry is reported; the tab's behaviour is the check
      const loadFailed = !st || st === "failed" || (errors[sid] || []).some(e => /dynamically imported module|Failed to fetch/.test(e));
      if (!loadFailed || attempt === 2) break;
      retried = { attempt: attempt + 1, state: st, after_ms: Date.now() - t0, errors: (errors[sid] || []).slice(0, 4), net: netFail.slice(0, 6),
        doc: await ev(sid, `({ready: document.readyState, booted: !!window.__coBooted, text: (${PANEL}.innerText || '').slice(0, 160)})`).catch(e => String(e)) };
    }
    await sleep(300);
    const m = await ev(sid, `(() => { const P = ${PANEL}; const K = P.querySelector('[data-kept]');
      const q = P.querySelector('[data-quota]'); const pct = el => el ? parseFloat(el.style.width || el.style.left) : null;
      return { panel: P.innerText, html: P.innerHTML, state: K ? K.dataset.state : null,
        quota: q ? { pinned: q.dataset.pinned, priority: q.dataset.priority, target: q.dataset.target, max: q.dataset.max,
          pinnedPct: pct(q.querySelector('[data-q="pinned"]')), targetPct: pct(q.querySelector('[data-q-target]')),
          wall: !!q.querySelector('[data-wall]') } : null,
        totals: Object.fromEntries([...P.querySelectorAll('[data-total]')].map(e => [e.dataset.total, e.innerText])),
        removed: [...P.querySelectorAll('[data-removed]')].map(e => e.innerText),
        removedSection: (P.querySelector('details[data-twisty="removed"]') || {innerText: null}).innerText,
        goev: [...P.querySelectorAll('[data-goev]')].map(e => e.innerText),
        notFound: P.querySelectorAll('[data-notfound]').length }; })()`);
    m.waitMs = Date.now() - t0; m.retried = retried; m.netFail = netFail.slice(0, 10);
    Object.assign(m, await ev(sid, LAYOUT));
    if (!mob) {
      // one "Propose" click; up to three tries a second apart (a 15 s refresh that failed under load redraws the tab
      // as a failure and drops the rows; the tries are reported)
      m.compose = null; m.composeTries = 0;
      for (let k = 0; k < 3 && !(m.compose && m.compose.cmd); k++) {
        m.composeTries++;
        const clicked = await ev(sid, `(() => { const b = ${PANEL}.querySelector('[data-pick]:not([disabled])'); if (!b) return false; if (b.getAttribute('aria-pressed') !== 'true') b.click(); return true; })()`);
        await sleep(300);
        m.compose = clicked ? await ev(sid, `(() => { const P = ${PANEL}; return { cmd: (P.querySelector('[data-cmd]') || {}).textContent || null,
          msg: (P.querySelector('[data-msg]') || {}).value || null, html: P.innerHTML }; })()`) : null;
        if (!(m.compose && m.compose.cmd)) await sleep(1000);
      }
    }
    m.errors = (errors[sid] || []).slice();
    out.results[vn] = m;
  }
} else {
  console.error("unknown mode " + mode); process.exit(2);
}
console.log(JSON.stringify(out));
await finish(0);
