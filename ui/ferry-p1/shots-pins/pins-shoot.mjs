// Pinned + Filters shots: node [--experimental-websocket] pins-shoot.mjs <port> <outdir> <label> <tab: kept|filters|events>
// Phone 384x694 and desktop 1440x900, dark: the tab (viewport + full page); on Pinned also the action box after
// "What should happen to this?" -> "Yeet now" on a public row, and on a private row. SYNTHETIC fixtures only.
// ONE Chrome, started here and killed BY PID on every exit path. Exit 1 on sideways scroll or a console error.
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
const [port, outdir, label, tab] = process.argv.slice(2);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const prof = fs.mkdtempSync(path.join(os.tmpdir(), "obs-pins-shot-"));
const ch = spawn(process.env.OBS_CHROME || "google-chrome", ["--headless=new", "--no-sandbox", "--disable-gpu", "--remote-debugging-port=0",
  `--user-data-dir=${prof}`, "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
const kill = () => { try { process.kill(ch.pid, "SIGKILL"); } catch (e) {} try { fs.rmSync(prof, { recursive: true, force: true }); } catch (e) {} };
process.on("exit", kill);
process.on("SIGTERM", () => process.exit(2));
process.on("SIGINT", () => process.exit(2));
const fails = [];
try {
  const wsUrl = await Promise.race([new Promise(res => { let b = ""; ch.stderr.on("data", d => { b += d; const m = b.match(/ws:\/\/\S+/); if (m) res(m[0]); }); }), sleep(20000).then(() => null)]);
  if (!wsUrl) throw new Error("Chrome gave no DevTools URL");
  const ws = new WebSocket(wsUrl); await new Promise(r => ws.onopen = r);
  let id = 0; const pend = {}; const logs = [];
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend[m.id]) { pend[m.id](m); delete pend[m.id]; }
    if (m.method === "Runtime.exceptionThrown") logs.push("EXC " + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text).slice(0, 160));
    if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") logs.push("err " + m.params.args.map(a => a.value ?? a.description).join(" ").slice(0, 160)); };
  const send = (method, params = {}, sessionId) => new Promise(r => { const i = ++id; pend[i] = r; ws.send(JSON.stringify({ id: i, method, params, sessionId })); });
  const ev = async (sid, expression) => (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true }, sid)).result?.result?.value;
  async function shot(sid, name, full = false) {
    let params = { format: "png" };
    if (full) {
      const hh = await ev(sid, `Math.min(8000, document.documentElement.scrollHeight)`), ww = await ev(sid, `document.documentElement.clientWidth`);
      params = { format: "png", captureBeyondViewport: true, clip: { x: 0, y: 0, width: ww, height: hh, scale: 1 } };
    }
    const s = await send("Page.captureScreenshot", params, sid);
    fs.writeFileSync(path.join(outdir, name + ".png"), Buffer.from(s.result.data, "base64"));
  }
  const t = await send("Target.createTarget", { url: "about:blank" });
  const sid = (await send("Target.attachToTarget", { targetId: t.result.targetId, flatten: true })).result.sessionId;
  await send("Page.enable", {}, sid); await send("Runtime.enable", {}, sid);
  const root = tab === "filters" ? "[data-filters]" : "[data-kept]";
  for (const [vn, w, h, mob] of [["phone", 384, 694, true], ["desktop", 1440, 900, false]]) {
    await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: mob ? 2 : 1, mobile: mob }, sid);
    await send("Emulation.setTouchEmulationEnabled", { enabled: mob, maxTouchPoints: mob ? 5 : 1 }, sid);
    logs.length = 0;
    await send("Page.navigate", { url: "about:blank" }, sid); await sleep(200);
    await send("Page.navigate", { url: `http://127.0.0.1:${port}/#${tab}` }, sid);
    for (let k = 0; k < 80; k++) { if (await ev(sid, tab === "events" ? `document.querySelectorAll('.tabpanel:not([hidden]) [data-chart] [data-i]').length > 0` : `!!(document.querySelector('${root}')||{dataset:{}}).dataset.state`)) break; await sleep(250); }
    await sleep(900);
    const m = await ev(sid, `({W: document.documentElement.clientWidth, S: document.documentElement.scrollWidth})`);
    if (m.S > m.W) fails.push(`${vn}: sideways scroll ${m.S} > ${m.W}`);
    await shot(sid, `${label}-${vn}`); await shot(sid, `${label}-${vn}-full`, true);
    if (tab === "kept") {
      for (const [sel, nm] of [["[data-act^='pub:']", "act"], ["[data-act^='priv:']", "act-private"]]) {
        const ok = await ev(sid, `(() => { const d = document.querySelector('[data-priv-collapsed]'); if (d) d.open = true; const b = document.querySelector("${sel}"); if (!b) return false; b.click(); return true; })()`);
        if (!ok) continue;
        await sleep(300);
        await ev(sid, `(() => { const b = document.querySelector('[data-action-box] [data-do="yeet-now"]'); if (b) b.click(); })()`);
        await sleep(300);
        await ev(sid, `(() => { const a = document.querySelector('[data-action-box]'); if (a) { a.scrollIntoView({block:'start'}); scrollBy(0, -120); } })()`);
        await sleep(300);
        await shot(sid, `${label}-${vn}-${nm}`);
        await ev(sid, `(() => { const b = document.querySelector('[data-closeact]'); if (b) b.click(); scrollTo(0,0); })()`);
        await sleep(200);
      }
    }
    if (logs.length) fails.push(`${vn}: console ${logs.join(" | ")}`);
  }
  ws.close();
} catch (e) { fails.push("shoot: " + e.message); }
console.log(`${label}: ${fails.length} failed`); for (const f of fails) console.log("FAIL " + f);
try { ch.kill("SIGTERM"); } catch (e) {}
await sleep(500);
process.exit(fails.length ? 1 : 0);
