// Kept tab shots: node --experimental-websocket kept-shoot.mjs <port> <outdir> <label>
// Phone 384x694 and desktop 1440x900, dark: the tab (viewport + full page) and, after one "Propose" click,
// the composer. SYNTHETIC fixtures only (shots-kept/kept-world.py): nothing is blurred. Exit 1 on sideways
// scroll or a console error.
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
const [port, outdir, label] = process.argv.slice(2);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const prof = path.join(outdir, ".gf-chrome-" + process.pid);
const ch = spawn("google-chrome", ["--headless=new", "--no-sandbox", "--disable-gpu", "--remote-debugging-port=0",
  `--user-data-dir=${prof}`, "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
const wsUrl = await new Promise(res => { let b = ""; ch.stderr.on("data", d => { b += d; const m = b.match(/ws:\/\/\S+/); if (m) res(m[0]); }); });
const ws = new WebSocket(wsUrl); await new Promise(r => ws.onopen = r);
let id = 0; const pend = {}; const logs = [];
ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend[m.id]) { pend[m.id](m); delete pend[m.id]; }
  if (m.method === "Runtime.exceptionThrown") logs.push("EXC " + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text).slice(0, 160));
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") logs.push("err " + m.params.args.map(a => a.value ?? a.description).join(" ").slice(0, 160)); };
const send = (method, params = {}, sessionId) => new Promise(r => { const i = ++id; pend[i] = r; ws.send(JSON.stringify({ id: i, method, params, sessionId })); });
const ev = async (sid, expression) => (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true }, sid)).result?.result?.value;
async function page(w, h, mobile) {
  const t = await send("Target.createTarget", { url: "about:blank" });
  const a = await send("Target.attachToTarget", { targetId: t.result.targetId, flatten: true }); const sid = a.result.sessionId;
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: mobile ? 2 : 1, mobile }, sid);
  if (mobile) await send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 5 }, sid);
  await send("Page.enable", {}, sid); await send("Runtime.enable", {}, sid); return sid;
}
async function shot(sid, name, full = false) {
  let params = { format: "png" };
  if (full) {
    const hh = await ev(sid, `Math.min(8000, document.documentElement.scrollHeight)`), ww = await ev(sid, `document.documentElement.clientWidth`);
    params = { format: "png", captureBeyondViewport: true, clip: { x: 0, y: 0, width: ww, height: hh, scale: 1 } };
  }
  const s = await send("Page.captureScreenshot", params, sid);
  fs.writeFileSync(path.join(outdir, name + ".png"), Buffer.from(s.result.data, "base64"));
}
const fails = [];
for (const [vn, w, h, mob] of [["phone", 384, 694, true], ["desktop", 1440, 900, false]]) {
  const sid = await page(w, h, mob);
  logs.length = 0;
  await send("Page.navigate", { url: `http://127.0.0.1:${port}/#kept` }, sid);
  for (let t = 0; t < 20000; t += 250) { if (await ev(sid, `!!(document.querySelector('[data-kept]')||{dataset:{}}).dataset.state`)) break; await sleep(250); }
  await sleep(800);
  const m = await ev(sid, `({W: document.documentElement.clientWidth, S: document.documentElement.scrollWidth})`);
  if (m.S > m.W) fails.push(`${vn}: sideways scroll ${m.S} > ${m.W}`);
  await shot(sid, `${label}-${vn}`); await shot(sid, `${label}-${vn}-full`, true);
  if (await ev(sid, `(() => { const b = document.querySelector('[data-kept] [data-pick]:not([disabled])'); if (!b) return false; b.click(); return true; })()`)) {
    await sleep(300);
    await ev(sid, `(document.querySelector('[data-composer-sec]')||document.body).scrollIntoView({block:'start'}); scrollBy(0, -120)`);
    await sleep(300);
    await shot(sid, `${label}-${vn}-compose`);
  }
  if (logs.length) fails.push(`${vn}: console ${logs.join(" | ")}`);
}
console.log(`${label}: ${fails.length} failed`); for (const f of fails) console.log("FAIL " + f);
try { ch.kill(); } catch (e) {} await sleep(500); try { fs.rmSync(prof, { recursive: true, force: true }); } catch (e) {}
process.exit(fails.length ? 1 : 0);
