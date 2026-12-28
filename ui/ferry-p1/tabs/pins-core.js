// tabs/pins-core.js — the pure half of the Pinned and Filters tabs (no DOM, no fetch): state words, the
// one composer (every command and every message), proposal ids. Imported by tabs/kept.js and
// tabs/filters.js in the browser, and by the tests under node, so the page and the proof see ONE composer.
// Nothing here runs anything: it writes text for a person to send (D-03).
//
// ctx, given by the tab (names are already filled in from config; this file never holds a name):
//   clone      the mind's Ferry clone, absolute path (null: not found -> no command is composed)
//   hArg       the collaborator's name as a shell argument ("" -> no --proposed-by)
//   hName      the collaborator's display name     mName   the mind's display name
//   now        epoch seconds
//   quota      {pinned_est, pin_budget, priority_est, priority_budget}
//   headroom   {context, window} or null

export const ACTIONS = ["keep-always", "keep-longer", "yeet-now", "let-go", "mark-private", "re-thunk", "yoink-then-keep"];

/* ------------------------------------------------------------------ small formats (no common.js here) */
const nf = new Intl.NumberFormat("en-US");
export const num = v => (v === null || v === undefined || v === "" || typeof v === "boolean" || !isFinite(+v) ? null : +v);
export const tok = v => (num(v) === null ? "size unknown" : `≈${nf.format(Math.round(+v))} tokens`);
/** the ONE token wording: "≈148k tokens (est.)", never a bare k */
export const kTokEst = v => {
  if (num(v) === null) return "—";
  const n = +v;
  const s = n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 0 : 1).replace(/\.0$/, "") + "M" : n >= 1000 ? Math.round(n / 1000) + "k" : String(Math.round(n));
  return `≈${s} tokens (est.)`;
};
export const kTok = v => {
  if (num(v) === null) return "—";
  const n = +v;
  const s = n >= 1e6 ? (n / 1e6).toFixed(1).replace(/\.0$/, "") + "M" : n >= 1000 ? Math.round(n / 1000) + "k" : String(Math.round(n));
  return `${s} tokens`;
};
/** an ISO "...Z" string or epoch seconds -> epoch seconds, else null */
export function toEpoch(v) {
  if (num(v) !== null) return +v;
  if (typeof v !== "string" || !v) return null;
  const t = Date.parse(v);
  return isFinite(t) ? t / 1000 : null;
}
export function ageText(sec) {
  if (num(sec) === null) return "—";
  const s = Math.max(0, +sec);
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  if (s < 172800) return `${(s / 3600).toFixed(s < 36000 ? 1 : 0)} h`;
  return `${Math.round(s / 86400)} days`;
}
const isoDay = t => new Date(t * 1000).toISOString().slice(0, 10);
const isoMin = t => new Date(t * 1000).toISOString().slice(0, 16).replace("T", " ") + "Z";

/* ------------------------------------------------------------------ a pin's state, honestly */
// ferry-tags-view/1 `state`, in plain words. Every state, "kill-switch" and "tags-off" too, describes the LAST
// request Ferry saw (`state_ts`), not this moment: each line says when that was and how long ago, and "in her view
// now" is said only while that is fresh (real-data check, 2026-12-27). When requests stop reaching Ferry, state_ts stands still.
export const PIN_STATES = {
  "riding": "seen on that request",
  "cut-inside-group": "a curation cut inside its group",
  "waiting-for-place": "waiting for a place (a run of tool calls is open)",
  "reworded": "some of its pages were reworded, or are gone",
  "retry-without-pins": "the provider refused the request and it was sent again without pins",
  "overlay-refused": "Ferry could not put it back this time",
  "not-in-this-history": "its turn is no longer part of this conversation's history",      // the whole sentence: stateLine
  "kill-switch": "the kill switch was on, so Ferry put nothing back",
  "tags-off": "tags were off, so Ferry put nothing back",
};
/** the two states that are a WARNING, not a label: while they last, a page the mind marks private is not protected */
export const OFF_STATES = new Set(["kill-switch", "tags-off"]);
/** t: epoch seconds of the last request Ferry saw in that state (state_ts), or null */
export const privacyOffLine = (t, age = null) => `Ferry's privacy is off${t === null || t === undefined ? "" : ` since ${isoMin(t)}${age === null ? "" : ` (${ageText(age)} ago)`}`}; new private marks don't work.`;
/** a "riding" older than this is history, not "now" */
export const FRESH_S = 600;
/** -> {riding, now, state, line}. riding: Ferry saw it on the last request. now: that request is fresh.
 *  o.at: when Ferry saw that request (ISO; the view's state_ts), else the row's own; a private row without `at` has
 *  a day only. o.now: epoch seconds. o.pos: the mind's possessive. o.ferryUp: false when Ferry is not answering. */
export function stateLine(rec, { at = null, now = null, pos = "the mind's", name = "the mind", ferryUp = true } = {}) {
  const st = typeof rec.state === "string" ? rec.state : null;
  if (st === null) return { riding: false, now: false, state: null, line: "state: Ferry did not say" };
  const t = toEpoch(at ?? rec.state_ts ?? rec.state_since);
  const age = t === null || num(now) === null ? null : Math.max(0, now - t);
  const asof = t !== null ? `as of ${isoMin(t)}${age === null ? "" : `, ${ageText(age)} ago`}` : rec.state_day ? `as of ${rec.state_day}` : "time not given";
  if (st === "riding") {
    if (ferryUp && age !== null && age <= FRESH_S) return { riding: true, now: true, state: st, line: `in ${pos} view now (${asof})` };
    return { riding: true, now: false, state: st, line: `was in ${pos} view at the last request Ferry saw (${asof}); not known since` };
  }
  if (OFF_STATES.has(st)) return { riding: false, now: false, off: true, state: st, line: privacyOffLine(t, age) };
  // what it means, not why: Ferry does not say why (a /compact, a rewind, another session). Only a compaction that the transcript
  // shows after the pin was made is named (rec.compacted_day, the server's)
  if (st === "not-in-this-history") return { riding: false, now: false, gone: true, state: st,
    line: `Not in ${name}'s window: its turn is no longer part of this conversation's history.${rec.compacted_day ? ` A compaction on ${rec.compacted_day} removed it.` : ""} The text is safe in the archive. To have it back: fetch it, then pin the turn that shows it (${asof}).` };
  if (PIN_STATES[st]) return { riding: false, now: false, state: st, line: `not in ${pos} view, or not whole, at the last request Ferry saw: ${PIN_STATES[st]} (${asof})` };
  if (!ferryUp) return { riding: false, now: false, state: "unknown", line: `not known: Ferry is not running (${asof}). The pin is still held.` };
  return { riding: false, now: false, state: "unknown", line: `not known yet (${asof}): Ferry knows again at its next request` };
}
/** M2: the pins' states counted honestly. unknown (and any word Ferry adds later) is counted apart, never as "not riding". */
export function ridingSummary(rows, { at = null, now = null, pos = "the mind's", ferryUp = true } = {}) {
  const pins = rows.filter(r => r.kind === "pin");
  const n = pins.length;
  if (!n) return "";
  const riding = pins.filter(r => r.state === "riding").length;
  const unknown = pins.filter(r => !(typeof r.state === "string" && PIN_STATES[r.state])).length;
  const known = n - unknown;
  const t = toEpoch(at), age = t === null || num(now) === null ? null : Math.max(0, now - t);
  const when = t === null ? "time not given" : `as of ${isoMin(t)}${age === null ? "" : `, ${ageText(age)} ago`}`;
  if (!ferryUp) return `Ferry is not running: whether ${n === 1 ? "this pin is" : `these ${n} pins are`} in ${pos} view is not known (last state ${when}). They are still held.`;
  if (!known) return `Not known yet for ${n === 1 ? "the one pin" : `any of the ${n} pins`} (${when}): Ferry has recorded no state for them since it started.`;
  const fresh = age !== null && age <= FRESH_S;
  return `${fresh ? `In ${pos} view now` : `In ${pos} view at the last request Ferry saw`}: ${riding} of the ${known} ${known === 1 ? "pin" : "pins"} whose state is known${unknown ? ` · ${unknown} not known` : ""} (${when}).`
    + (fresh ? "" : " Nothing newer has reached Ferry, so now is not known.");
}
/** the provider line on every private pin (docs/PRIVATE-PINS.md §5, in the page's words) */
export const sentToLine = host => `goes to ${host || "—"} word for word on every full request — private covers what Ferry writes, not what the provider sees`;

/** Ferry's sent_to_changed (true for about one turn; the receipt keeps it) */
export const sentChangedLine = host => `The provider changed: this pin now goes to ${host || "—"} word for word. Ferry's receipt for it keeps the change.`;

/* ------------------------------------------------------------------ selectors */
/** can the page write a command for this row? A public row needs Ferry's ord (real `ls --json` records carry none);
 *  a private row is never named (it gets a request to look). -> null, or the reason no command can be written. */
export function noCommandReason(r) {
  if (r.private) return null;
  if (groupRange(r)) return null;
  return "This page can't ask for this one yet. Ask in your own words";
}
/** a row's group as an ord range: [ord, ord + pages - 1] (whole groups), or null when Ferry gave no ord */
export function groupRange(r) {
  const o = num(r.ord);
  if (o === null || o < 1) return null;
  const p = num(r.pages);
  return [o, o + Math.max(1, p === null ? 1 : Math.round(p)) - 1];
}
/** overlapping or adjacent ranges merge: [[3,4],[5,5],[9,9]] -> [[3,5],[9,9]] */
export function collapse(ranges) {
  const s = ranges.filter(Boolean).map(r => [r[0], r[1]]).sort((a, b) => a[0] - b[0]);
  const out = [];
  for (const r of s) {
    const last = out[out.length - 1];
    if (last && r[0] <= last[1] + 1) last[1] = Math.max(last[1], r[1]);
    else out.push(r);
  }
  return out;
}
export const ordArg = r => `--ord ${r[0]}${r[1] > r[0] ? "-" + r[1] : ""}`;

/* ------------------------------------------------------------------ ids */
function fnv(s) {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
  return h.toString(16).padStart(8, "0");
}
/** p-<yyyymmdd>-<h8>: a hash over (action, sorted keys). It names no content and no position. */
export function proposalId(action, keys, now, prefix = "p") {
  const d = new Date((num(now) ?? Date.now() / 1000) * 1000).toISOString().slice(0, 10).replace(/-/g, "");
  return `${prefix}-${d}-${fnv(action + "|" + keys.slice().sort().join(","))}`;
}

/* ------------------------------------------------------------------ commands */
const tagPy = clone => `python3 ${clone}/proxy/ferry_tag.py`;
const prov = ctx => (ctx.hArg ? ` --proposed-by ${ctx.hArg}` : "") + " --via chat";
export const exitText = clone => `Exit 0 = queued, not done. 2 = the selector was malformed. 4 = the spool couldn't be written. 5 = tags are off: this one is queued, but nothing is protected, pinned or hidden yet. 6 = no Ferry could be asked whether tags are on. Then \`${tagPy(clone)} status <op_id>\`: 0 applied, 1 still queued, 2 failed, 3 refused, 4 store unreadable, 5 and 6 as above.`;
/** several commands on ONE line: every one runs, and each says its own exit code. Never &&: a marking command that exits
 *  5 or 6 HAS queued its op, and && would drop the rest without a word. */
export const joinCommands = cs => (cs.length < 2 ? cs.join("") : cs.map((c, i) => `${c}; echo "${i + 1} of ${cs.length}: exit $?"`).join("; "));
export const closing = (id, hasCommand = true) => `${hasCommand ? "If you agree, run the command." : "If you agree, do it in your own words with ferry_tag.py: the page wrote no command for this."} If not, reply \`declined ${id}\` and, if you like, why. Not now is also an answer. Nothing has been changed: this is a request, not an action.`;

/** the verbs one action needs on one row kind ("pin" | "priority" | "other"); [] = nothing to do */
export function verbsFor(action, kind) {
  switch (action) {
    case "keep-always": return kind === "pin" ? [] : ["pin"];         // pinned beats priority: no rm needed
    case "keep-longer": return kind === "priority" ? [] : kind === "pin" ? ["unpin", "add priority"] : ["add priority"];
    case "yeet-now": return kind === "pin" ? ["unpin", "yeet"] : kind === "priority" ? ["rm priority", "yeet"] : ["yeet"];
    case "let-go": return kind === "pin" ? ["unpin"] : kind === "priority" ? ["rm priority"] : [];
    case "mark-private": return ["add private"];
    default: return [];
  }
}
const ASK = {
  "keep-always": "asks you to keep these always (pinned, against your one pin budget):",
  "keep-longer": "asks you to keep these longer (they leave last; the oldest can still go if the priority budget fills):",
  "yeet-now": "asks you to yeet these now (archived; off the wire at your next full request, which may be a while if you are quiet; re-thunk brings them back):",
  "let-go": "asks you to let these go back to ordinary curation (they will leave in age order):",
  "mark-private": "asks you to make these private. It acts at once, at your next message (add `--later` to wait for the next curation). A mark on the turn you are in says \"waits\" until that turn ends. A private page can stay pinned; private covers what Ferry writes, not what your provider sees, and whoever quotes the page later makes a new turn that is not private:",
};

/**
 * composeAction(action, rows, ctx) -> {id, lines[], unnamed[], commands[], command, check, exit, message, preview[], nothing}
 * rows: [{kind: "pin"|"priority"|"other", private, ord, pages, tokens_est, role, seq, key, join}]
 * A private row is NEVER named: it gets the private-item request instead (privateRequest), and no ord of it is used.
 */
export function composeAction(action, rows, ctx) {
  const pub = rows.filter(r => !r.private);
  const priv = rows.filter(r => r.private);
  const keys = rows.map(r => (r.private ? "private" : String(r.key || r.ord || "")));
  const id = proposalId(action, keys, ctx.now);
  const out = { id, lines: [], unnamed: [], commands: [], command: "", check: null, exit: ctx.clone ? exitText(ctx.clone) : "", message: "", preview: [], nothing: [] };
  // one command per verb per collapsed range, in the order the verbs must run, every range of a verb before the next verb
  const byKind = {};
  for (const r of pub) {
    const g = groupRange(r);
    out.lines.push(`- ${g ? "ord " + g[0] + (g[1] > g[0] ? "-" + g[1] : "") : "group " + (r.key || "—") + " (Ferry gave no ord)"}: ${r.role || "role not given"}, ${tok(r.tokens_est)}${num(r.seq) !== null ? ", transcript line " + r.seq : ""}`);
    if (!g) { out.unnamed.push(r); continue; }
    const vs = verbsFor(action, r.kind);
    if (!vs.length) { out.nothing.push(r); continue; }
    const k = vs.join(" && ");
    (byKind[k] ||= { verbs: vs, ranges: [] }).ranges.push(g);
  }
  if (ctx.clone) {
    for (const { verbs, ranges } of Object.values(byKind)) {
      const rs = collapse(ranges);
      for (const v of verbs) for (const g of rs) out.commands.push(`${tagPy(ctx.clone)} ${v} ${ordArg(g)}${prov(ctx)}`);
    }
    out.command = joinCommands(out.commands);
    if (pub.some(r => r.join === "legacy" && groupRange(r))) out.check = `${tagPy(ctx.clone)} ls`;
  }
  // the cost preview: drawn hollow by the page, computed before Copy is enabled
  const q = ctx.quota || {};
  const add = pub.filter(r => r.kind !== "pin").reduce((s, r) => s + (num(r.tokens_est) || 0), 0)
    + priv.filter(r => r.kind !== "pin").reduce((s, r) => s + (num(r.tokens_est) || 0), 0);
  if (action === "keep-always") {
    const P = num(q.pinned_est), B = num(q.pin_budget);
    if (P !== null) out.preview.push(`After this: pinned ${kTokEst(P + add)}${B !== null ? ` of ${kTok(B)}` : ""}.`);
    if (P !== null && B !== null && P + add > B) out.preview.push(`Ferry will likely refuse this pin: ${kTokEst(P + add - B)} over budget.`);
    out.preview.push("Ferry decides at consume time; the receipt is the truth.");
  } else if (action === "keep-longer") {
    const RB = num(q.priority_budget);
    out.preview.push(`Keep longer can still let the oldest of these go once the ${RB === null ? "" : kTok(RB) + " "}priority budget is full.`);
  }
  if (ctx.headroom && num(ctx.headroom.context) !== null && num(ctx.headroom.window)) {
    const c = +ctx.headroom.context, w = +ctx.headroom.window;
    out.preview.push(`Your context now: ${kTok(c)} of ${kTok(w)} (${Math.round(100 * c / w)}%).`);
  }
  // the message: only what Ferry and the page can name, never content, never a private ord
  const L = [];
  if (pub.length) {
    L.push(`${ctx.hName} ${ASK[action] || "asks you to look at these:"}`);
    L.push(...out.lines);
  }
  if (out.unnamed.length) L.push(`The page can't name ${out.unnamed.length === 1 ? "one of these" : out.unnamed.length + " of these"} for Ferry (no ord): \`${ctx.clone ? tagPy(ctx.clone) : "ferry_tag.py"} ls\` lists your pins; choose the selector yourself.`);
  if (out.nothing.length) L.push(`${out.nothing.length === 1 ? "One is" : out.nothing.length + " are"} already where this asks, so no command is written for ${out.nothing.length === 1 ? "it" : "them"}.`);
  if (priv.length) L.push(privateRequest(action, priv, ctx));
  if (out.commands.length) {
    if (out.check) L.push(`First look (some rows were matched by Ferry's legacy page key): ${out.check}`);
    L.push(`If you agree, run (one line${out.commands.length > 1 ? "; every command runs, and each says its own exit code" : ""}):`, `  ${out.command}`, out.exit);
  } else if (!ctx.clone && pub.length) L.push("The page could not find your Ferry clone, so it wrote no command.");
  L.push(`Proposal ${id}.`, closing(id, !!out.commands.length));
  out.message = L.join("\n");
  return out;
}

/** the private-item request: a size, the mind's own label if it set one, and how to find it. No ord, ever. */
export function privateRequest(action, priv, ctx) {
  const T = priv.reduce((s, r) => s + (num(r.tokens_est) || 0), 0);
  const one = priv.length === 1, it = one ? "it" : "them";
  const verb = { "keep-always": `keep ${it} always`, "keep-longer": `keep ${it} longer`, "yeet-now": `yeet ${it} now`, "let-go": `let ${it} go`, "mark-private": `make ${it} private` }[action] || `decide about ${it}`;
  const names = priv.map(r => r.name).filter(n => typeof n === "string" && n);
  const label = names.length ? ` (you call ${names.length === 1 ? "it" : "them"}: ${names.join("; ")})` : "";
  return `${ctx.hName} asks you to look at ${priv.length === 1 ? "something" : priv.length + " things"} you hold privately (${tok(T)})${label} and decide whether to ${verb}. The page can't point at ${priv.length === 1 ? "it" : "them"} without showing where ${priv.length === 1 ? "it is" : "they are"}. Your pins, private ones included: \`${ctx.clone ? tagPy(ctx.clone) : "ferry_tag.py"} ls\`.`;
}

/** undo of an applied yeet: re-thunk the set named in ITS receipt (never built from anything else) */
export function undoYeet(set, ctx) {
  if (!ctx.clone || !/^yeet-[0-9a-f]{8}$/.test(set || "")) return null;
  const id = proposalId("re-thunk", [set], ctx.now);
  const command = `${tagPy(ctx.clone)} re-thunk ${set}${prov(ctx)}`;
  return { id, command, exit: exitText(ctx.clone), message: [
    `${ctx.hName} asks you to bring back what the yeet set ${set} archived (re-thunk restores what fits your headroom; its receipt says how much):`,
    `If you agree, run (one line):`, `  ${command}`, exitText(ctx.clone), `Proposal ${id}.`, closing(id)].join("\n") };
}

/** Read this together: a peer message, mind-led, no ords, no previews */
export function readTogether(ctx) {
  const id = proposalId("read-together", [String(Math.floor((num(ctx.now) || 0) / 86400))], ctx.now);
  const T = ctx.clone ? tagPy(ctx.clone) : "ferry_tag.py";
  return { id, message: `${ctx.hName} is ready to read your pins with you when you are. First, if you'd like, read them yourself: \`${T} ls\`, fetching anything by pointer. Then tell ${ctx.hName} whatever you choose to share: what to keep always, what to keep longer, what to let go, and anything missing. ${ctx.hName}'s page shows only totals until you do. You can also say 'not now', or 'I'd rather do this alone'; both are fine, and nothing changes either way. Nothing has been changed. (Proposal ${id}; \`declined ${id}\` is also an answer.)` };
}

/** the yeet-now subtitle, from data only: never a fixed time */
export function yeetSubtitle({ pos, lastMainAge, minimalRules, killSwitch }) {
  const parts = [`applies at ${pos} next full request`,
    lastMainAge === null || lastMainAge === undefined ? "last main-stream request: not recorded" : `last main-stream request ${ageText(lastMainAge)} ago`,
    `minimal rules active: ${minimalRules === null || minimalRules === undefined ? "not reported" : minimalRules}`];
  let s = parts.join(" · ");
  if (minimalRules) s += " · heartbeats answered small don't count; on a quiet mind this can be hours";
  if (killSwitch) s += " · will stay queued while the kill switch is present";
  return s;
}

/* ------------------------------------------------------------------ filters: the consent-first proposal */
/** -> {id, message, refused}. minimal is refused for a kind a person rings. */
export function proposeFilter({ kind, policy, set, humanSender }, ctx) {
  const id = proposalId("filter:" + policy, [kind || ""], ctx.now, "f");
  if (policy === "minimal" && humanSender)
    return { id, refused: "a person rings this way; Ferry treats that as discard-with-record, so only discard can be proposed.", message: "" };
  const body = policy === "minimal"
    ? `${ctx.hName} proposes Ferry answer ${kind} with a small context. You'd see only ${set ? "set " + set : "a working set you name"} when it rings.`
    : `${ctx.hName} proposes Ferry drop older copies of ${kind} from your history: each ring would still reach your whole mind; only older copies would be dropped from history.`;
  return { id, refused: null, message: `${body} If that's all right, reply \`consent ${id}\`; if you'd rather keep things as they are, reply \`declined ${id}\`. Nothing has been changed.` };
}
