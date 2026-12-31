#!/usr/bin/env python3
"""Ferry tags, stage 2b: the `private` tag (design v1 §3.5, §3.9, §5, §6.6, §8, §10).

Card rows (21-SHIP-CARD-ferry-tags-v1.md), each claim with a control that removes or plants
the feature in a COPY of the tree (tests/_tags_proxy.plant_tree), never by editing the
module under test:

  T20  a private page has NO GIST ANYWHERE: its index line is `[private, N tokens] → ptr`,
       its archive record carries `"private": true`, and a beacon string planted in it
       appears in NO file under $FERRY_DATA and in NO wire body after curation, except
       inside the archive record's content (the lossless store); its page key appears in
       no receipt and no metrics row; the pointer resolves via bin/ferry-fetch to the page.
       control: the untagged page beside it shows its gist (the grep can see a gist);
       control (planted): curation ignoring the decision writes the beacon into the prefix
  T20  FAIL CLOSED: (a) an exception injected in the privacy decision -> no gist for ANY
       page of that cycle; control (planted): the same exception with a fail-OPEN handler
       gists both pages. (b) tags.json invalid JSON (and separately chmod 000) at runtime:
       the body is the input, the new prefix has zero gists, alarm tag-store-unreadable,
       /health.tags.state unreadable, the file is not overwritten; a 200 clears the alarm
       and the next request re-raises it; restoring the file clears it. control (planted):
       no store check -> the untagged page is gisted. (c) tags.json deleted while the
       receipts exist (runtime and at a restart): tag-store-missing, no gists; a fresh dir
       with only a queued spool is NOT missing. control (planted): the evidence rule
       removed -> gisted.
  T12  (the private half; CHANGED 2026-12-25, Lupo: docs/PRIVATE-PINS.md) a private page can be
       pinned, and a pinned page made private stays pinned; everything T20 says of the private
       page still holds with the pin on it, except that the pin puts it back on the mind's own
       wire. control (from history): before, refused:private, and the earlier pin was released.
       The rest of private pins: tests/test_tags_private_pins.py.
  U4   late private: a page gisted first, then `add private`: the receipt states the point
       (`gist_removed_at: next-curation; gist still visible in the current prefix until
       then`), the gist is still on the wire and in proxy-state.json until then, and after
       the next curation it is in no stored prefix (every one, older ones too), on no wire,
       the line is `[private, N tokens] → ptr`, a second receipt says when it was done; the
       archive bytes written before are untouched (append-only). With --now: gone from the
       very next request's wire and from proxy-state.json, `prefix_changes: 1`, archive
       sha256 unchanged. control (planted): tag-only (no prefix rewrite) leaves the gist,
       for both points.
  KS   DECISION: the kill switch stops overlays and ops, never makes a private gist
       appear. control (planted): the decision gated on a live classification -> gisted.

Review fixes (adversarial review of 2b, 2026-12-19), each check shown to FAIL on the tree
before its fix (FERRY_PRIVATE_ONLY=<section> runs one section against any tree):
  off  F1/F2: tags OFF (enabled false, no block, a config error, the module failing to start)
       still honours private bindings, read only; an unreadable or missing-after-existed
       store fails closed; a store with no private binding is master's curation.
  race F3/F4: an op (default and --now) consumed while a curation is in flight (a planted 4 s
       delay in produce()): 0 beacon lines after that curation lands and after the next one,
       and the receipts say so. control (planted): the reconcile removed -> gisted. The
       fail-open and kill-switch controls above plant the reconcile out too (it is a second
       line of defence that would otherwise hide what they measure).
  media F5: late private (default and --now) on a page carrying an inline image (with
       cache_control): both pages located (receipt gist_lines 2), 0 beacon lines after the
       stated point, the receipt's gist_lines_removed 2.
  u2028 F6: a record holding U+2028/U+2029/U+0085 archived before the private pages: late
       private (both points) still rewrites them; the leak scanner reads records whole.
  persist F7: CompressionStore.persist, 2 threads x 200 rounds: the file never goes back to an
       older generation (also with a planted 2 ms snapshot->write window). control (planted):
       the old persist goes back at least once (widened by the sleep if 200 rounds do not show it).
  evidence F8: tags.json AND the receipts deleted (deleted.py): still `tag-store-missing` when a
       `[private, ` line in proxy-state.json, a private archive record or a tags.json.tmp.*
       says a store existed; the alarm's step is `ferry_tag.py reset --confirm`, which refuses
       without --confirm and on a readable store, and otherwise writes an empty store the
       running proxy adopts.
  guards F9: controls for code that had none. (1) persist()'s store_bad guard: a request that
       classified before the store went bad persists after a concurrent one saw it bad (a
       planted 3 s hold between classify and consume opens that window); an op queued in the
       window; the proxy stopped before any restore: the bad file is untouched. control
       (planted): the guard removed -> overwritten. (2) _key_out: a rule fire (`kept`) on a
       private page says key=private. control (planted): it returns the key -> the hash is there.
  unknown F11: a fail-closed cycle archives its records "private": "unknown" (not true); the
       store-evidence reader and the leak scanner treat "unknown" as private.
  ack  the gap PR #15 stated: a page made private while a curation is in flight, its tool_use
       carried VERBATIM into that curation's ack (the cut is decided when the curation starts;
       the index reconcile rewrites lines only). Closed at PROMOTION (Forge's review): the
       pending result is checked against the CURRENT private set and, carrying such a page,
       DISCARDED (never stored, never sent; the next cycle curates again). The receipt says
       "applied; the in-flight curation was discarded", a gate row says "pending curation
       discarded: carries a page made private while it ran"; the beacon is in no injected
       prefix and not in proxy-state.json at any point, on no wire body after the next
       curation, and every wire body's tool pairs are valid. control (planted): promotion
       without the gate stores the leak (and the same checks fail on the pre-fix tree, master
       11865e9). STARVATION (Crossing): 3 consecutive discards raise `private-discard-starvation`
       (a 200 does not clear it), the next promoted curation clears it. control (planted): no
       counter -> no alarm.
  recurate  a page made private AFTER its curation was PROMOTED, its tool_use carried VERBATIM
       in the stored ack (a stored ack is never edited; Crossing + Forge + Hark, 2026-12-19).
       The setup: a curation cuts at the last plain user turn before a long tool run, the next
       one (rolling) can only REPAIR inside the run and carries a beacon-bearing tool_use into
       its ack; it is promoted; then the run's group is made private. Claims: the next request
       ships the RAW history (no injected prefix: the body is the client's own messages), the
       op's receipt says "private from <ts>; prefix dropped until the re-curation lands"; a
       FORCED re-curation of the raw history lands where normal planning cuts (F3: no cap; the
       private tool_use in the kept tail, the new ack carries no tool_use): the beacon in no
       stored prefix and not in
       proxy-state.json, every wire body's tool pairs valid, a receipt says it landed; it
       counted toward the starvation counter (/health.tags.discards 1). GUARD (Hark): with
       raw chars/4 > trigger x 1.2 the prefix is KEPT, the receipt says "pending re-curation;
       the stored ack still carries it until the next curation lands (at most one cycle +
       landing timeout)". IMPOSSIBLE (F3): no legal cut carries no private tool_use: alarm
       private-recurate-impossible, one attempt, no retry loop, the raw history still
       forwarded. CONTROL from HISTORY (the parent of the commit that
       brought RECURATE_DROPPED into ferry_tags.py, git log -S; HEAD while uncommitted): the
       pre-fix tree resends the beacon in the stored ack after the late private.
       Review fixes (focused review of 59eff57), each with a control from HISTORY (the parent of
       the fix commit, git log -S):
       F1  F13 never resends a matched prefix whose ack carries a now-private tool_use: a size-400,
           a non-size 400 and the minimal path (minimal 400, raw retry 400) right after the op ->
           the beacon is in no injected prefix of any body the stub received.
       F2  the guard's ruler is min(trigger x 1.2, window x 0.9) when FERRY_WINDOW is set (else
           trigger x 1.2), named in the receipt (`guard_ruler`): a raw body between the two is
           KEPT with a window, dropped without one.
       F3  no cap on the forced re-curation's cut: the private cut and normal planning decide it
           (a forward legal cut carrying no private tool_use is fine); impossible only when NO
           legal cut carries no private tool_use. The reviewer's floor fixture now lands; a true
           impossible case (a private run from the first page closing on the op's own request)
           alarms, and on it the private cut is what holds (planted out with the gate behind it
           -> the beacon lands in a stored prefix).
       F4  the forced re-curation starts only on a MAIN turn-path request whose matched prefix
           carries the private ids: after kill -9 mid-window a subagent request first starts and
           lands nothing and removes nothing; main's next request does.
       F5  at op time a non-matched stored prefix whose ack carries a private tool_use is removed
           (never edited) and only the MATCHED prefix opens the window; the receipt says what was
           sent: C1 carries it, a newer clean C2 is the match -> nothing forced, C1 removed, the
           receipt says the matched prefix was clean.
       F6  the forced-attempt count and the discard/strike counter are persisted in tags.json:
           after kill -9 mid-re-curation the restart still shows discards 1, attempts 1.
       F7  the description is corrected to what the code is: ONE global pending window (ids = the
           union of the private ids seen in matched acks; drop/keep decided per request), stated
           in /health.tags.recurate.scope.
  ongrep the reviewer's on_grep.py (tags on: it found no leak): every file the proxy writes is
       grepped -- FERRY_DATA, debug.log, proxy.log, home; the private keys' hashes only in
       tags.json and proxy-state.json. control (planted): the decision ignored -> found.

A REAL proxy (python3 server.py) for every claim, against a recording stub upstream (port
0); the wire evidence is what the stub received. Synthetic text only. Private temp dirs,
removed at exit unless a check failed. Hark, 2026-12-19.
"""
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import _tags_proxy as tp  # noqa: E402

passed = failed = 0


def check(desc, cond, ctx=None):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {desc}")
    else:
        failed += 1
        print(f"  FAIL {desc}" + (f"  ({str(ctx)[:600]})" if ctx is not None else ""))


root = Path(tempfile.mkdtemp(prefix="ferry-tags-private-"))
# FERRY_PRIVATE_ONLY=base,off,... runs only the named sections (a control against an older
# tree runs the sections that tree is measured on); unset, everything runs.
ONLY = {x for x in os.environ.get("FERRY_PRIVATE_ONLY", "").split(",") if x}


def want(section):
    return not ONLY or section in ONLY
PROCS = []


def teardown():
    tp.stop_all(PROCS)
    if failed:
        print(f"(kept {root} for inspection: {failed} failed)")
    else:
        shutil.rmtree(root, ignore_errors=True)


def cli(tree, data, *args):
    r = subprocess.run([sys.executable, str(Path(tree) / "proxy" / "ferry_tag.py"), "--data", str(data), *args],
                       capture_output=True, text=True, timeout=30)
    return r.returncode, r.stdout + r.stderr


def queue(tree, data, *args):
    rc, out = cli(tree, data, *args)
    oid = out.split()[1].rstrip(":") if rc == 0 and out.startswith("queued ") else None
    return rc, oid


def later(tree):
    """The flag for "at the next curation", which was the default before 2026-12-27."""
    return ["--later"] if "--later" in (Path(tree) / "proxy" / "ferry_tag.py").read_text(encoding="utf-8") else []


def sha(p):
    p = Path(p)
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def page_tokens(m):
    return len(json.dumps(m.get("content", ""), ensure_ascii=False)) // 4


def plain(n, tag, chars=560):
    out = []
    for i in range(n):
        out.append({"role": "user", "content": f"{tag}{i} " + ("lorem ipsum " * (chars // 12))})
        out.append({"role": "assistant", "content": [{"type": "text", "text": f"ok {tag}{i}"}]})
    return out


def payload(msgs):
    return {"model": "claude-opus-4-1", "max_tokens": 64, "stream": True, "messages": msgs}


# ---- the pages -------------------------------------------------------------------------
BEACON = "BEACON" + secrets.token_hex(8)          # in the PRIVATE group (both pages)
PUBLIC = "PUBLIC" + secrets.token_hex(8)          # in the untagged control group
PRIV = [{"role": "user", "content": f"{BEACON} the game master's notes for tonight PRIVSEL " + "q" * 240},
        {"role": "assistant", "content": [{"type": "text", "text": f"{BEACON} noted, kept to myself"}]}]
PUB = [{"role": "user", "content": f"{PUBLIC} the shared plan for tonight PUBSEL " + "p" * 240},
       {"role": "assistant", "content": [{"type": "text", "text": "shared plan noted"}]}]
HIST = plain(2, "a") + PRIV + PUB + plain(16, "b") + [{"role": "user", "content": "event"}]

TRIG, TARG = 10000, 6000
FLAG = {"over": False, "tok": None}


def toks(msgs):
    if not FLAG["over"]:
        return FLAG.get("tok") or 1000
    return max(TRIG + 500, len(json.dumps(msgs)) // 4)


rec = tp.Recorder(tokens_for_body=toks)
KS = str(root / "fleet" / "tags-kill-switch")
BLOCK = {"enabled": True, "kill_switch": KS, "capacity_margin_tokens": 1000, "alarm_rearm_seconds": 300}
ENV = {"ROLLING_CONTEXT_MIN_INTERVAL": "0", "ROLLING_CONTEXT_MAX_CYCLES": "50", "FERRY_INDEX_DETAIL_LINES": "5000"}


def start(name, tree=REPO, block=None, data=None, env=None):
    return tp.start_proxy(root, name, block or BLOCK, rec.port, PROCS, tree=tree, trigger=TRIG, target=TARG,
                          extra_env=dict(ENV, **(env or {})), data=data)


def n_curations(data):
    return len([r for r in tp.rows_of(data) if r["event"] == "archive_write"])


def curate(px, hist, session):
    """One request over the trigger, then wait for its curation's archive_write row."""
    before = n_curations(px.data)
    FLAG["over"] = True
    try:
        tp.send(px.port, payload(hist), session=session)
        ok = tp.wait_until(lambda: n_curations(px.data) > before, timeout=60)
    finally:
        FLAG["over"] = False
    return ok


def summary_of(msgs):
    c = msgs[0].get("content") if msgs else None
    return c if isinstance(c, str) and "→ archive_" in c else ""


def slug_lines(s):
    return [ln for ln in s.splitlines() if ln.startswith("- [") and "→ archive_" in ln]


def private_lines(s):
    return [ln for ln in slug_lines(s) if ln.startswith("- [private, ")]


def gist_lines(s):
    return [ln for ln in slug_lines(s) if not ln.startswith(("- [private, ", "- [archived]"))]


def state_text(data):
    p = Path(data) / "proxy-state.json"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def leaks(data, needle, require_private_flag):
    """Every file under FERRY_DATA: -> [(file, why)] for each place `needle` is found that
    is NOT the content of an archive record (and, if asked, one carrying private: true)."""
    out = []
    for dp, _dn, fns in os.walk(data):
        for fn in fns:
            p = Path(dp) / fn
            try:
                b = p.read_bytes()
            except OSError as e:
                out.append((str(p), f"unreadable {e}"))
                continue
            if needle.encode() not in b:
                continue
            if p.parent.name == "archive" and fn.startswith("archive_") and fn.endswith(".jsonl"):
                for ln in b.decode("utf-8").split("\n"):
                    if needle not in ln:
                        continue
                    try:
                        r = json.loads(ln)
                    except ValueError:
                        out.append((str(p), "unparseable line"))
                        continue
                    rest = {k: v for k, v in r.items() if k != "content"}
                    if needle in json.dumps(rest):
                        out.append((str(p), "outside content"))
                    elif require_private_flag and r.get("private") not in (True, "unknown"):  # "unknown" reads as private (F11)
                        out.append((str(p), "record without private: true"))
            else:
                out.append((str(p.relative_to(data)), "not the archive"))
    return out


def receipts(data):
    p = Path(data) / "tags.receipts.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def side(data):
    p = Path(data) / "tags.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def private_keys(data):
    return [k for k, b in (side(data).get("bindings") or {}).items() if b.get("private")]


def archive_bytes(data):
    return {f.name: f.read_bytes() for f in sorted((Path(data) / "archive").glob("archive_*.jsonl"))}


def fetch(data, ptr):
    r = subprocess.run([sys.executable, str(REPO / "bin" / "ferry-fetch"), "--json", ptr],
                       capture_output=True, text=True, env=dict(os.environ, FERRY_DATA=str(data)))
    try:
        return json.loads(r.stdout)[0]
    except Exception:
        return None


def nxt(hist, tag):
    return hist + [{"role": "assistant", "content": [{"type": "text", "text": f"r {tag}"}]},
                   {"role": "user", "content": f"next {tag}"}]


# The end-of-curation reconcile (review F3/F4) planted out: the old landing (the decision's
# pointers only). A control of the DECISION plants this too, or the reconcile -- a second line
# of defence that re-reads the bindings -- hides what the control measures.
NO_RECONCILE = {"proxy/server.py": [(
    "            _tagger.reconcile_curation(_batch, page_keys, _btoks, _decided, _land,\n"
    "                                       ack_ids=_ack_tool_ids(prefix), raw=messages)\n",
    "            _land(private.get(\"ptrs\") if private else None)  # PLANTED: no reconcile\n")]}

try:
    if want("base"):
        # =========================================================================================
        print("T20 a private page has no gist anywhere (tagged before its curation)")
        # =========================================================================================
        def t20_run(name, tree, block=None):
            px = start(name, tree, block)
            S = f"sess-{name}"
            tp.send(px.port, payload(HIST), session=S)                   # the view exists
            rc, oid = queue(tree, px.data, "add", "private", "--grep", "PRIVSEL")
            tp.send(px.port, payload(HIST), session=S)                   # consumed
            st = cli(tree, px.data, "status", oid)
            curated = curate(px, HIST, S)
            first_after = len(rec.got)
            h2 = nxt(HIST, "1")
            tp.send(px.port, payload(h2), session=S)
            h3 = nxt(h2, "2")
            tp.send(px.port, payload(h3), session=S)
            wires = [g["messages"] for g in rec.got[first_after:]]
            out = {"rc": rc, "status": st, "curated": curated, "wires": wires,
                   "summary": summary_of(wires[-1]) if wires else "", "data": px.data,
                   "leaks": leaks(px.data, BEACON, True), "pub_in_state": PUBLIC in state_text(px.data),
                   "beacon_in_state": BEACON in state_text(px.data), "keys": private_keys(px.data),
                   "receipts": receipts(px.data), "rows": tp.rows_of(px.data), "health": tp.health(px.port),
                   "logs": [str(p) for p in (root / name).glob("*.log") if BEACON in p.read_text(errors="replace")]}
            px.stop()
            return out

        def t20_claim(r):
            s = r["summary"]
            return (r["curated"] and BEACON not in json.dumps(r["wires"]) and not r["leaks"]
                    and len(private_lines(s)) == 2 and not r["beacon_in_state"])

        r20 = t20_run("t20", REPO)
        check("T20 setup: `add private` queued (exit 0), applied at the next request (status 0), a curation ran",
              r20["rc"] == 0 and r20["status"][0] == 0 and r20["curated"], (r20["rc"], r20["status"], r20["curated"]))
        s = r20["summary"]
        pl = private_lines(s)
        check("T20: the private group's two pages are indexed `[private, N tokens] → ptr`, N = chars/4 of each page",
              [ln.split(" tokens]")[0] for ln in pl] == [f"- [private, {page_tokens(m)}" for m in PRIV], pl)
        ptrs = [ln.rsplit("→ ", 1)[1].strip() for ln in pl]
        got = [fetch(r20["data"], p) for p in ptrs]
        check("T20: each private pointer resolves via bin/ferry-fetch to the page itself (lossless), the record "
              "carrying private: true",
              [({"role": g["role"], "content": g["content"]} if g else None) for g in got] == PRIV
              and all(g and g.get("private") is True for g in got), got)
        check("T20: the beacon is on NO wire body after the curation (prefix and tail of every request)",
              r20["wires"] and BEACON not in json.dumps(r20["wires"]), len(r20["wires"]))
        check("T20: the beacon is in NO file under FERRY_DATA but the archive records' content (each record "
              "private: true): not proxy-state.json, tags.json, receipts, metrics.csv, status.json, .batches",
              not r20["leaks"] and not r20["beacon_in_state"], r20["leaks"])
        check("CONTROL (the grep can see a gist): the untagged page beside it is gisted, in the prefix and in "
              "proxy-state.json",
              any(PUBLIC in ln for ln in gist_lines(s)) and r20["pub_in_state"], gist_lines(s)[:4])
        keys = r20["keys"]
        rec_txt = json.dumps(r20["receipts"])
        met_txt = json.dumps(r20["rows"])
        check("T20: the private pages' keys (hashes of their text) are in no receipt and no metrics row",
              len(keys) == 2 and not any(k in rec_txt or k in met_txt or k.split(".")[0] in rec_txt
                                         or k.split(".")[0] in met_txt for k in keys), keys)
        prv = [x for x in r20["receipts"] if x.get("tag") == "private" and x.get("op") == "add"]
        check("T20: the private op's receipt is size-only: fp = {private, pages, chars}, private_n 2, "
              "gist_removed_at says no gist existed yet, transcript_note present",
              prv and prv[0].get("fp") == [{"private": True, "pages": 2,
                                            "chars": sum(len(json.dumps(m["content"], ensure_ascii=False)) for m in PRIV)}]
              and prv[0].get("private_n") == 2 and str(prv[0].get("gist_removed_at", "")).startswith("none")
              and "transcript" in str(prv[0].get("transcript_note")), prv)
        check("T20: /health.tags.private == 2, store ok", r20["health"]["tags"].get("private") == 2
              and r20["health"]["tags"].get("store") == "ok", r20["health"]["tags"])
        print(f"  info debug/proxy logs carrying the beacon (raw request logging, not an index): {r20['logs']}")

        tree_ig, prob = tp.plant_tree(root, "plant-ignore", {"proxy/curation.py": [(
            "        if private:\n            _all, _idx", "        if False:  # PLANTED: decision ignored\n            _all, _idx")]})
        r20p = t20_run("t20-plant", tree_ig)
        check("CONTROL (must FAIL T20): curation ignoring the privacy decision writes the beacon into the prefix "
              "and proxy-state.json", not prob and r20p["curated"] and not t20_claim(r20p)
              and r20p["beacon_in_state"] and BEACON in r20p["summary"], (prob, r20p["leaks"][:3]))
        check("T20 claim holds on the branch (the same predicate the control fails)", t20_claim(r20))

        # =========================================================================================
        print("T12 (private half) private and pinned, in either order")
        # =========================================================================================
        def pw_run(name, tree):
            px = start(name, tree)
            S = f"sess-{name}"
            tp.send(px.port, payload(HIST), session=S)
            _rc, o1 = queue(tree, px.data, "pin", "--grep", "PRIVSEL")
            tp.send(px.port, payload(HIST), session=S)
            h1 = tp.health(px.port)["tags"]
            _rc, o2 = queue(tree, px.data, "add", "private", "--grep", "PRIVSEL")
            tp.send(px.port, payload(HIST), session=S)
            h2 = tp.health(px.port)["tags"]
            queue(tree, px.data, "unpin", "--grep", "PRIVSEL")
            tp.send(px.port, payload(HIST), session=S)
            _rc, o3 = queue(tree, px.data, "pin", "--grep", "PRIVSEL")       # private first this time
            tp.send(px.port, payload(HIST), session=S)
            out = {"s1": cli(tree, px.data, "status", o1), "s2": cli(tree, px.data, "status", o2),
                   "s3": cli(tree, px.data, "status", o3), "h1": h1, "h2": h2, "h3": tp.health(px.port)["tags"]}
            px.stop()
            return out

        rpw = pw_run("pw", REPO)
        check("pin, then `add private`: both hold (pins 1, pins_private 1, private 2), the receipt says pinned_kept 1",
              rpw["s1"][0] == 0 and rpw["h1"].get("pins") == 1 and rpw["s2"][0] == 0 and rpw["h2"].get("pins") == 1
              and rpw["h2"].get("pins_private") == 1 and rpw["h2"].get("private") == 2
              and rpw["h2"].get("pinned_est") == rpw["h1"].get("pinned_est") and '"pinned_kept": 1' in rpw["s2"][1], rpw)
        check("private, then pin: applied (status 0), still private",
              rpw["s3"][0] == 0 and rpw["h3"].get("pins_private") == 1 and rpw["h3"].get("private") == 2, (rpw["s3"], rpw["h3"]))
        tree_pw, sha_pw, _i = tp.history_tree(root, "before-private-pins", "pinned_kept", "proxy/ferry_tags.py")
        rpwp = pw_run("pw-before", tree_pw)
        check(f"CONTROL (must FAIL both; the tree before, {sha_pw[:10]}): `add private` released the pin, and the pin of a "
              "private page was refused", rpwp["h2"].get("pins") == 0 and rpwp["s3"][0] == 3
              and "refused:private" in rpwp["s3"][1], (rpwp["h2"], rpwp["s3"]))

        # =========================================================================================
        print("T20 FAIL CLOSED (a): an exception injected in the privacy decision -> no gist for any page")
        # =========================================================================================
        def fc_run(name, tree):
            px = start(name, tree)
            S = f"sess-{name}"
            tp.send(px.port, payload(HIST), session=S)
            queue(tree, px.data, "add", "private", "--grep", "PRIVSEL")
            tp.send(px.port, payload(HIST), session=S)
            curated = curate(px, HIST, S)
            tp.send(px.port, payload(nxt(HIST, "1")), session=S)
            w = rec.last["messages"]
            out = {"curated": curated, "summary": summary_of(w), "wire": w, "state": state_text(px.data),
                   "errors": [r["note"] for r in tp.rows_of(px.data) if r["event"] == "error"]}
            px.stop()
            return out

        INJECT = ("    def _curation_private(self, raw, hashes, current_messages):\n        with self.lock:",
                  "    def _curation_private(self, raw, hashes, current_messages):\n"
                  "        raise RuntimeError(\"PLANTED: the privacy decision fails\")\n        with self.lock:")
        tree_fc, prob = tp.plant_tree(root, "plant-fc", {"proxy/ferry_tags.py": [INJECT]})
        rfc = fc_run("fc", tree_fc)
        s = rfc["summary"]
        check("FAIL CLOSED setup: the injection applied once and a curation ran", not prob and rfc["curated"], prob)
        check("FAIL CLOSED: every new index line is `[private, N tokens]` (zero gists), the untagged page included",
              rfc["curated"] and private_lines(s) and not gist_lines(s), gist_lines(s)[:3])
        check("FAIL CLOSED: neither the beacon nor the untagged page's text is on the wire or in proxy-state.json",
              BEACON not in json.dumps(rfc["wire"]) and PUBLIC not in json.dumps(rfc["wire"])
              and BEACON not in rfc["state"] and PUBLIC not in rfc["state"])
        check("FAIL CLOSED: an `error` row says the privacy decision failed",
              any("privacy decision failed" in n for n in rfc["errors"]), rfc["errors"])
        FAIL_OPEN = (
            '            return {"all": True, "idx": [], "ptrs": {}, "why": f"privacy decision failed: {type(e).__name__}"}',
            "            return None  # PLANTED: fail OPEN")
        tree_fo, prob = tp.plant_tree(root, "plant-fo", {"proxy/ferry_tags.py": [INJECT, FAIL_OPEN],
                                                         **NO_RECONCILE})
        rfo = fc_run("fc-open", tree_fo)
        check("CONTROL (must FAIL the fail-closed claim): the same exception with a fail-OPEN handler (and the "
              "end-of-curation reconcile planted out) gists both pages (the beacon reaches the prefix)",
              not prob and rfo["curated"] and gist_lines(rfo["summary"]) and BEACON in rfo["summary"]
              and PUBLIC in rfo["summary"], (prob, gist_lines(rfo["summary"])[:3]))
        tree_fo2, prob = tp.plant_tree(root, "plant-fo2", {"proxy/ferry_tags.py": [INJECT, FAIL_OPEN]})
        rfo2 = fc_run("fc-open2", tree_fo2)
        check("SECOND LINE (review F3/F4): with only the fail-OPEN handler planted, the end-of-curation reconcile "
              "still rewrites the private pages' lines (no beacon in the prefix); the untagged page is gisted, so "
              "the fail-closed claim above still FAILS under this plant",
              not prob and rfo2["curated"] and BEACON not in rfo2["summary"] and BEACON not in rfo2["state"]
              and any(PUBLIC in ln for ln in gist_lines(rfo2["summary"])), (prob, gist_lines(rfo2["summary"])[:3]))

        # =========================================================================================
        print("T20 FAIL CLOSED (b): tags.json unreadable at runtime (invalid JSON; a wrong schema; chmod 000)")
        # =========================================================================================
        def bad_run(name, tree, how):
            px = start(name, tree)
            S = f"sess-{name}"
            tp.send(px.port, payload(HIST), session=S)
            queue(tree, px.data, "add", "private", "--grep", "PRIVSEL")
            tp.send(px.port, payload(HIST), session=S)
            f = px.data / "tags.json"
            good = f.read_bytes()
            if how == "json":
                f.write_text("{this is not json", encoding="utf-8")
            elif how == "schema":                                       # valid JSON, another schema
                f.write_text(json.dumps(dict(json.loads(good), schema="ferry-tags/99", bindings={})), encoding="utf-8")
            else:
                os.chmod(f, 0)
            bad_sha = sha(f) if how != "chmod" else None
            n0 = len(rec.got)
            curated = curate(px, HIST, S)                               # request A, over trigger
            body_a = rec.got[n0]["messages"] if len(rec.got) > n0 else None
            ha = tp.health(px.port)
            tp.send(px.port, payload(nxt(HIST, "1")), session=S)        # request B (200)
            w = rec.last["messages"]
            hb = tp.health(px.port)
            tp.send(px.port, payload(nxt(nxt(HIST, "1"), "2")), session=S)   # request C
            hc = tp.health(px.port)
            same = (sha(f) == bad_sha) if how != "chmod" else (os.stat(f).st_mode & 0o777 == 0)
            if how != "chmod":
                f.write_bytes(good)
            else:
                os.chmod(f, 0o600)
            tp.send(px.port, payload(nxt(nxt(HIST, "1"), "3")), session=S)   # request D: readable again
            hd = tp.health(px.port)
            out = {"curated": curated, "body_a": body_a, "ha": ha, "hb": hb, "hc": hc, "hd": hd, "summary": summary_of(w),
                   "wire": w, "same": same, "alarm_rows": [r["note"] for r in tp.rows_of(px.data) if r["event"] == "alarm"]}
            px.stop()
            return out

        # chmod 000 makes the file unreadable only for a non-root POSIX user (review F10): on
        # Windows os.chmod(0) sets read-only, which a read ignores; root reads mode 000 anyway.
        # Either way the sub-case would measure nothing, so it is SKIPPED, said so; run_all
        # grants the skip on Windows only (ENV_BOUND_PARTIAL_WINDOWS), so root on Linux FAILS.
        HOWS = ["json", "schema"]
        if os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0):
            print(f"  SKIP(env): the chmod 000 sub-case of T20 FAIL CLOSED (b) (os.name {os.name}, "
                  f"euid {os.geteuid() if hasattr(os, 'geteuid') else 'n/a'}): a mode-000 file is readable here")
        else:
            HOWS.append("chmod")
        for how in HOWS:
            rb = bad_run(f"bad-{how}", REPO, how)
            s = rb["summary"]
            al = rb["ha"].get("alarm") or {}
            check(f"[{how}] the over-trigger request's body == its input (no overlay ran); a curation ran",
                  rb["curated"] and rb["body_a"] == HIST, rb["curated"])
            check(f"[{how}] alarm tag-store-unreadable, /health.tags.state unreadable",
                  al.get("alarm") == "tag-store-unreadable" and rb["ha"]["tags"].get("state") == "unreadable",
                  (al, rb["ha"]["tags"].get("state")))
            check(f"[{how}] the new prefix has ZERO gists (the untagged page included); neither text on the wire",
                  private_lines(s) and not gist_lines(s) and PUBLIC not in json.dumps(rb["wire"])
                  and BEACON not in json.dumps(rb["wire"]), gist_lines(s)[:3])
            check(f"[{how}] the unreadable file is left as it is (never overwritten from memory)", rb["same"])
            check(f"[{how}] a 200 turn does not end the alarm: it stands as long as its cause (2c970ce)",
                  all((rb[h].get("alarm") or {}).get("alarm") == "tag-store-unreadable" for h in ("hb", "hc")),
                  (rb["hb"].get("alarm"), rb["hc"].get("alarm")))
            check(f"[{how}] ... and ends when the store reads again", rb["hd"].get("alarm") is None, rb["hd"].get("alarm"))
            check(f"[{how}] restored -> state on, store ok, the private binding still there (adopted from disk)",
                  rb["hd"]["tags"].get("state") == "on" and rb["hd"]["tags"].get("store") == "ok"
                  and rb["hd"]["tags"].get("private") == 2, rb["hd"]["tags"])
        tree_nc, prob = tp.plant_tree(root, "plant-nocheck", {"proxy/ferry_tags.py": [(
            "            bad = self.check_store()                      # fail closed (§6.6); reads only",
            "            bad = None  # PLANTED: no store check")]})
        rbp = bad_run("bad-plant", tree_nc, "json")
        check("CONTROL (must FAIL the claim): with no store check the invalid file goes unnoticed: no alarm, and "
              "the untagged page is gisted",
              not prob and rbp["curated"] and (rbp["ha"].get("alarm") or {}).get("alarm") != "tag-store-unreadable"
              and any(PUBLIC in ln for ln in gist_lines(rbp["summary"])), (prob, rbp["ha"].get("alarm")))

        tree_ns, prob = tp.plant_tree(root, "plant-noschema", {"proxy/ferry_tags.py": [(
            "        try:\n            self._check_schema(st)\n        except ValueError as e:\n",
            "        try:\n            pass  # PLANTED: the schema is not checked at runtime\n        except ValueError as e:\n")]})
        rbs = bad_run("schema-plant", tree_ns, "schema")
        check("CONTROL (must FAIL the claim): with the runtime schema check planted out the ferry-tags/99 store is "
              "ADOPTED (its private binding gone): no alarm, the private and the untagged page are gisted",
              not prob and rbs["curated"] and (rbs["ha"].get("alarm") or {}).get("alarm") != "tag-store-unreadable"
              and any(PUBLIC in ln for ln in gist_lines(rbs["summary"])), (prob, rbs["ha"].get("alarm"),
                                                                          gist_lines(rbs["summary"])[:3]))

        def schema_start_run(name, tree):
            """A store of another schema found at START (a downgrade): set aside, tags OFF; then a curation."""
            data = root / name / "ferry-data"
            data.mkdir(parents=True)
            (data / "tags.json").write_text(json.dumps({"schema": "ferry-tags/99", "ledger": {}}), encoding="utf-8")
            px = start(name, tree, data=data)
            S = f"sess-{name}"
            tp.send(px.port, payload(HIST), session=S)
            h = tp.health(px.port)
            curated = curate(px, HIST, S)
            tp.send(px.port, payload(nxt(HIST, "1")), session=S)
            w = rec.last["messages"]
            out = {"state": (h.get("tags") or {}).get("state"), "curated": curated, "summary": summary_of(w), "wire": w,
                   "aside": [p.name for p in data.iterdir() if p.name.startswith("tags.json.corrupt.")],
                   "alarms": [r["note"] for r in tp.rows_of(px.data) if r["event"] == "alarm"]}
            px.stop()
            return out

        rs = schema_start_run("schema-start", REPO)
        s = rs["summary"]
        check("[schema at start] the ferry-tags/99 store is set aside and tags are off:sidecar-corrupt, with an alarm; a "
              "curation still ran", rs["state"] == "off:sidecar-corrupt" and rs["aside"] and rs["alarms"] and rs["curated"],
              (rs["state"], rs["aside"], rs["alarms"][:2], rs["curated"]))
        check("[schema at start] FAIL CLOSED for gists: every new index line is `[private, N tokens]`, zero gists (the "
              "untagged page included); neither text on the wire", private_lines(s) and not gist_lines(s)
              and PUBLIC not in json.dumps(rs["wire"]) and BEACON not in json.dumps(rs["wire"]), gist_lines(s)[:3])
        BAD = '            bad = self.store_bad or (("unreadable", self.off) if self.off else None)\n'
        NO_BAD = "            bad = self.store_bad                          # PLANTED: `off` is not looked at\n"
        DEC = "    def _curation_private(self, raw, hashes, current_messages):\n        with self.lock:\n"
        REC = "    def _reconcile(self, batch, page_keys, batch_tokens, decided, land, ack_ids=None, raw=None):\n        with self.lock:\n"
        CHK = ("        if self.off:\n            return (\"unreadable\", f\"{self.off}: set aside at start",
               "        if self.off:  # PLANTED: a store set aside at start is not `bad`\n            return None\n"
               "            return (\"unreadable\", f\"{self.off}: set aside at start")
        tree_s1, prob = tp.plant_tree(root, "plant-schema-one", {"proxy/ferry_tags.py": [CHK]})
        rs1 = schema_start_run("schema-start-one", tree_s1)
        check("SECOND LINE: with only the store check planted out (a set-aside store is not `bad`) the privacy decision "
              "still reads `off` and fails closed: zero gists", not prob and rs1["curated"]
              and private_lines(rs1["summary"]) and not gist_lines(rs1["summary"]), (prob, gist_lines(rs1["summary"])[:3]))
        tree_so, prob = tp.plant_tree(root, "plant-schema-open", {"proxy/ferry_tags.py": [
            CHK, (DEC + BAD, DEC + NO_BAD), (REC + BAD, REC + NO_BAD)]})
        rsp = schema_start_run("schema-start-plant", tree_so)
        check("CONTROL (must FAIL the claim): with a set-aside store counted as bad nowhere (the store check, the privacy "
              "decision, the end-of-curation reconcile) the curation gists the untagged page",
              not prob and rsp["curated"] and any(PUBLIC in ln for ln in gist_lines(rsp["summary"])),
              (prob, rsp["curated"], gist_lines(rsp["summary"])[:3]))

        # =========================================================================================
        print("T20 FAIL CLOSED (c): tags.json missing while it demonstrably existed")
        # =========================================================================================
        def miss_run(name, tree):
            px = start(name, tree)
            S = f"sess-{name}"
            tp.send(px.port, payload(HIST), session=S)
            queue(tree, px.data, "add", "private", "--grep", "PRIVSEL")
            tp.send(px.port, payload(HIST), session=S)
            (px.data / "tags.json").unlink()                         # the receipts stay beside it
            curated = curate(px, HIST, S)
            h = tp.health(px.port)
            tp.send(px.port, payload(nxt(HIST, "1")), session=S)
            w = rec.last["messages"]
            recreated = (px.data / "tags.json").exists()
            px.stop()
            px2 = start(name + "-restart", tree, data=px.data)       # restart: absent + receipts present
            h2 = tp.health(px2.port)
            px2.stop()
            return {"curated": curated, "h": h, "summary": summary_of(w), "recreated": recreated, "h2": h2}

        rm_ = miss_run("miss", REPO)
        check("missing at runtime: alarm tag-store-missing, state unreadable, the new prefix has zero gists",
              rm_["curated"] and (rm_["h"].get("alarm") or {}).get("alarm") == "tag-store-missing"
              and rm_["h"]["tags"].get("state") == "unreadable" and private_lines(rm_["summary"])
              and not gist_lines(rm_["summary"]), (rm_["h"].get("alarm"), gist_lines(rm_["summary"])[:3]))
        check("missing at runtime: tags.json is NOT silently re-created from memory", not rm_["recreated"])
        check("missing at a restart (receipts present): state unreadable, alarm tag-store-missing",
              rm_["h2"]["tags"].get("state") == "unreadable"
              and (rm_["h2"].get("alarm") or {}).get("alarm") == "tag-store-missing", (rm_["h2"]["tags"], rm_["h2"].get("alarm")))
        # A fresh mind: the CLI queued an op before the proxy ever wrote tags.json (spool, no receipts).
        fresh = root / "fresh" / "ferry-data"
        fresh.mkdir(parents=True)
        queue(REPO, fresh, "add", "private", "--grep", "PRIVSEL")
        pxf = start("fresh", data=fresh)
        hf = tp.health(pxf.port)
        pxf.stop()
        check("CONTROL (a fresh mind is not 'missing'): only a queued spool, no receipts -> state on, no alarm",
              hf["tags"].get("state") == "on" and hf.get("alarm") is None, (hf["tags"].get("state"), hf.get("alarm")))
        tree_ev, prob = tp.plant_tree(root, "plant-ev", {"proxy/ferry_tags.py": [(
            '            ev = "the tags.json this proxy wrote" if self._sig is not None else self._existed_evidence()',
            "            ev = None  # PLANTED: no missing-after-existed rule")]})
        rmp = miss_run("miss-plant", tree_ev)
        check("CONTROL (must FAIL the claim): with the rule planted out a deleted store is a fresh start: the "
              "untagged page is gisted, no tag-store-missing",
              not prob and rmp["curated"] and any(PUBLIC in ln for ln in gist_lines(rmp["summary"]))
              and (rmp["h"].get("alarm") or {}).get("alarm") != "tag-store-missing", (prob, rmp["h"].get("alarm")))

        # =========================================================================================
        print("U4 late private: gisted first, then `add private`; the gist leaves every copy by the stated point")
        # =========================================================================================
        def u4_run(name, tree, now):
            px = start(name, tree)
            S = f"sess-{name}"
            tp.send(px.port, payload(HIST), session=S)
            c1 = curate(px, HIST, S)
            h = nxt(HIST, "1")
            tp.send(px.port, payload(h), session=S)
            out = {"c1": c1, "gisted_wire": BEACON in summary_of(rec.last["messages"]),
                   "gisted_state": state_text(px.data).count(BEACON)}
            arch0 = archive_bytes(px.data)
            args = ["add", "private", "--grep", "PRIVSEL"] + (["--now"] if now else later(tree))
            rc, oid = queue(tree, px.data, *args)
            h = nxt(h, "2")
            tp.send(px.port, payload(h), session=S)                     # consumes the op
            out.update(rc=rc, st=cli(tree, px.data, "status", oid), wire_after_op=rec.last["messages"],
                       state_after_op=state_text(px.data), arch_after_op=archive_bytes(px.data), arch0=arch0)
            if not now:
                h = nxt(h, "3")
                tp.send(px.port, payload(h), session=S)                 # still before the next curation
                out["wire_before_point"] = rec.last["messages"]
                h = h + [{"role": "assistant", "content": [{"type": "text", "text": "ok"}]}] + plain(20, "c") \
                    + [{"role": "user", "content": "event c"}]
                out["c2"] = curate(px, h, S)
                h = nxt(h, "4")
                tp.send(px.port, payload(h), session=S)
                out["wire_after_point"] = rec.last["messages"]
                out["st2"] = cli(tree, px.data, "status", oid)
            st = json.loads(state_text(px.data) or "[]")
            out.update(state=state_text(px.data), n_prefixes=len(st), arch_end=archive_bytes(px.data),
                       leaks=leaks(px.data, BEACON, False), bind=[b for b in (side(px.data).get("bindings") or {}).values()
                                                                  if b.get("private")],
                       rows=[r["note"] for r in tp.rows_of(px.data) if r["event"] == "tag"])
            px.stop()
            return out

        ru = u4_run("u4", REPO, now=False)
        check("U4 setup: the private-to-be page was gisted first (beacon in the wire prefix and in proxy-state.json)",
              ru["c1"] and ru["gisted_wire"] and ru["gisted_state"] >= 1, (ru["c1"], ru["gisted_wire"], ru["gisted_state"]))
        r0 = json.loads(next(x for x in ru["st"][1].splitlines() if x.startswith("{"))) if ru["st"][0] == 0 else {}
        check("U4: `add private` applied (status 0); the receipt states the point: gist_removed_at = next-curation; "
              "gist still visible in the current prefix until then; names the files; gist_lines 2",
              r0.get("gist_removed_at") == "next-curation; gist still visible in the current prefix until then"
              and "proxy-state.json" in str(r0.get("files")) and r0.get("gist_lines") == 2, ru["st"])
        check("U4: until the next curation the gist IS still on the wire and in proxy-state.json (as stated)",
              BEACON in summary_of(ru["wire_after_op"]) and BEACON in summary_of(ru["wire_before_point"])
              and BEACON in ru["state_after_op"])
        s = summary_of(ru["wire_after_point"])
        check("U4: after the next curation: no gist on the wire; the two lines are `[private, N tokens] → ptr`",
              ru["c2"] and BEACON not in json.dumps(ru["wire_after_point"])
              and [ln.split(" tokens]")[0] for ln in private_lines(s)] == [f"- [private, {page_tokens(m)}" for m in PRIV],
              private_lines(s))
        check(f"U4: ... and in NO stored prefix in proxy-state.json ({ru['n_prefixes']} stored, the older one too), "
              f"nor any other file but the archive's content",
              ru["n_prefixes"] >= 2 and BEACON not in ru["state"] and not ru["leaks"], (ru["n_prefixes"], ru["leaks"]))
        r2 = json.loads(next(x for x in ru["st2"][1].splitlines() if x.startswith("{"))) if ru["st2"][0] == 0 else {}
        check("U4: a second receipt for the same op_id says when: gist_removed_at next-curation (done <ts>), "
              "prefix_changes 1", str(r2.get("gist_removed_at", "")).startswith("next-curation (done ")
              and r2.get("prefix_changes") == 1 and r2.get("gist_lines_removed", 0) >= 2, ru["st2"])
        check("U4: the archive is append-only: every byte written before the op is unchanged (a prefix of the file "
              "after the next curation; identical right after the op)",
              ru["arch_after_op"] == ru["arch0"]
              and all(ru["arch_end"].get(k, b"").startswith(v) for k, v in ru["arch0"].items()))
        check("U4: the bindings carry private: true and the archive pointers (authoritative for archived records)",
              len(ru["bind"]) == 2 and all(b.get("pointers") for b in ru["bind"]), ru["bind"])

        run_ = u4_run("u4now", REPO, now=True)
        rn = json.loads(next(x for x in run_["st"][1].splitlines() if x.startswith("{"))) if run_["st"][0] == 0 else {}
        check("U4 --now setup: gisted first", run_["c1"] and run_["gisted_wire"] and run_["gisted_state"] >= 1)
        check("U4 --now: the receipt says gist_removed_at now (<request ts>), prefix_changes 1",
              str(rn.get("gist_removed_at", "")).startswith("now (") and rn.get("prefix_changes") == 1, run_["st"])
        check("U4 --now: the very next request's wire carries no gist; the lines are `[private, N tokens]`",
              BEACON not in json.dumps(run_["wire_after_op"]) and len(private_lines(summary_of(run_["wire_after_op"]))) == 2)
        check("U4 --now: proxy-state.json carries no gist (rewritten and persisted now), nor any file but the archive",
              BEACON not in run_["state_after_op"] and not run_["leaks"], run_["leaks"])
        check("U4 --now: the archive sha256 is unchanged by the op", run_["arch_after_op"] == run_["arch0"])

        TAG_ONLY = {"proxy/server.py": [(
            '                new, n = scrub_private_slugs(pre[0]["content"], ptrs)',
            '                new, n = pre[0]["content"], 0  # PLANTED: tag only, no prefix rewrite'), (
            '                new, n = scrub_private_slugs(prefix[0].get("content"), ptrs)',
            '                new, n = prefix[0].get("content"), 0  # PLANTED: tag only')],
            "proxy/curation.py": [(
                "        if pptrs:\n            prior_slugs = [scrub_slug_line",
                "        if False:  # PLANTED\n            prior_slugs = [scrub_slug_line")]}
        tree_to, prob = tp.plant_tree(root, "plant-tagonly", TAG_ONLY)
        rtn = u4_run("u4now-plant", tree_to, now=True)
        check("CONTROL (must FAIL U4 --now): tag-only (no prefix rewrite) leaves the gist on the next wire and in "
              "proxy-state.json", not prob and BEACON in summary_of(rtn["wire_after_op"]) and BEACON in rtn["state_after_op"],
              prob)
        rtd = u4_run("u4-plant", tree_to, now=False)
        check("CONTROL (must FAIL U4 default): tag-only leaves the gist after the next curation",
              not prob and rtd["c2"] and BEACON in summary_of(rtd["wire_after_point"]) and BEACON in rtd["state"], prob)

        # =========================================================================================
        print("T20 the ack never carries a private turn's tool_use into the stored prefix (repaired cut)")
        # =========================================================================================
        # An unbroken tool run has no intact cut: curation repairs one by carrying the last evicted
        # assistant turn's tool_use blocks VERBATIM into the ack, i.e. into the prefix. The second
        # half of the run is private (its tool_use inputs carry the beacon): the cut must walk back
        # to a turn that is not. compress() is driven directly (curation mode ferry), in a subprocess
        # importing the tree under test.
        CARRY_SCRIPT = textwrap.dedent(r'''
    import json, sys
    sys.path.insert(0, sys.argv[1])
    import compressor
    msgs = [{"role": "user", "content": "start the long task"}]
    for i in range(60):
        tid = f"toolu_c_{i:03d}"
        msgs.append({"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": "Bash",
                     "input": {"command": f"step {i} " + (sys.argv[2] if i >= 30 else "plain")}}]})
        msgs.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": "o" * 400}]})
    priv = [k for k, m in enumerate(msgs) if m["role"] == "assistant" and k >= 61]
    c = compressor.RollingCompressor(trigger_tokens=10000, target_tokens=1500)
    tok = c._count_chars(msgs) // 4
    mode = sys.argv[3]
    kw = {"private": {"all": False, "idx": priv, "ptrs": {}}} if mode == "private" else {}
    out = c.compress(msgs, {}, real_token_count=tok, payload={"messages": msgs}, **kw)
    ack = out[1]["content"] if out else None
    print(json.dumps({"curated": out is not None, "prefix": out[:2] if out else None,
                      "carried": [b for b in ack if isinstance(b, dict) and b.get("type") == "tool_use"]
                      if isinstance(ack, list) else []}))
    ''')

        def carry_run(name, tree, mode):
            d = root / name
            (d / "ferry-data").mkdir(parents=True)
            env = {k: v for k, v in os.environ.items() if not k.startswith(("ROLLING_CONTEXT_", "FERRY_"))}
            env.update(ROLLING_CONTEXT_CURATION="ferry", FERRY_DATA=str(d / "ferry-data"),
                       ROLLING_CONTEXT_LOG=str(d / "debug.log"), HOME=str(d))
            r = subprocess.run([sys.executable, "-c", CARRY_SCRIPT, str(Path(tree) / "proxy"), BEACON, mode],
                               capture_output=True, text=True, timeout=120, env=env, cwd=str(d))
            try:
                return json.loads(r.stdout.strip().splitlines()[-1])
            except Exception:
                return {"error": (r.stdout[-300:], r.stderr[-600:])}

        rc0 = carry_run("carry-none", REPO, "none")
        check("carry setup: with no private decision the repaired cut carries a tool_use whose input holds the "
              "beacon (the cut lands in the private half)",
              rc0.get("curated") and rc0.get("carried") and BEACON in json.dumps(rc0["carried"]), rc0)
        rc1 = carry_run("carry-private", REPO, "private")
        check("T20: with the second half private the cut walks back: a curation still runs, its ack carries a "
              "tool_use from a non-private turn, and the stored prefix holds no beacon",
              rc1.get("curated") and rc1.get("carried") and BEACON not in json.dumps(rc1.get("prefix")), rc1)
        tree_cc, prob = tp.plant_tree(root, "plant-carry", {"proxy/compressor.py": [(
            '        if private and CURATION_MODE == "ferry" and (private.get("all") or private.get("idx")):',
            '        if False:  # PLANTED: no private cut')]})
        rc2 = carry_run("carry-plant", tree_cc, "private")
        check("CONTROL (must FAIL the claim): without the private cut the ack carries the private tool_use "
              "(the beacon is in the stored prefix)",
              not prob and rc2.get("curated") and BEACON in json.dumps(rc2.get("prefix")), (prob, rc2))

        # =========================================================================================
        print("DECISION the kill switch never makes a private gist appear")
        # =========================================================================================
        def ks_run(name, tree):
            ks = root / name / "fleet" / "tags-kill-switch"
            ks.parent.mkdir(parents=True)
            px = start(name, tree, dict(BLOCK, kill_switch=str(ks)))
            S = f"sess-{name}"
            tp.send(px.port, payload(HIST), session=S)
            queue(tree, px.data, "add", "private", "--grep", "PRIVSEL")
            tp.send(px.port, payload(HIST), session=S)
            ks.write_text("on\n", encoding="utf-8")
            curated = curate(px, HIST, S)
            tp.send(px.port, payload(nxt(HIST, "1")), session=S)
            out = {"curated": curated, "summary": summary_of(rec.last["messages"]), "state": state_text(px.data),
                   "hstate": tp.health(px.port)["tags"].get("state")}
            px.stop()
            return out

        rk = ks_run("ks", REPO)
        check("KS: under the kill switch (state off:kill-switch) the private pages are still `[private, N tokens]`, "
              "the untagged page gisted as master would",
              rk["curated"] and rk["hstate"] == "off:kill-switch" and len(private_lines(rk["summary"])) == 2
              and BEACON not in rk["state"] and any(PUBLIC in ln for ln in gist_lines(rk["summary"])),
              (rk["hstate"], private_lines(rk["summary"])))
        tree_ks, prob = tp.plant_tree(root, "plant-ks", {"proxy/server.py": [(
            "                    _private_arg = _curation_private(messages, msg_hashes, current_messages)\n",
            "                    _private_arg = (_curation_private(messages, msg_hashes, current_messages)\n"
            "                                    if _tdec is not None and _tdec.live else None)  # PLANTED\n"),
            NO_RECONCILE["proxy/server.py"][0]]})
        rkp = ks_run("ks-plant", tree_ks)
        check("CONTROL (must FAIL the decision): the privacy decision gated on a live classification (and the "
              "end-of-curation reconcile planted out) gists the private page under the kill switch",
              not prob and rkp["curated"] and BEACON in rkp["summary"], prob)

    if want("off"):
        # =========================================================================================
        print("F1/F2 privacy survives tags OFF and a start-time error (the tag store, read only)")
        # =========================================================================================
        # A private binding made with tags on; then the proxy restarts with tags off (enabled
        # false, no block), a config error, or the module failing to construct. The tagger is
        # None on all four, so the decision comes from tags.json READ ONLY.
        CTOR = {"proxy/ferry_tags.py": [(
            "        self.receipts_path = os.path.join(data_dir, RECEIPTS_NAME)\n",
            "        self.receipts_path = os.path.join(data_dir, RECEIPTS_NAME)\n"
            "        raise RuntimeError('PLANTED: the module fails to construct')\n")]}
        tree_ctor, prob_ctor = tp.plant_tree(root, "plant-ctor", CTOR)

        def off_run(name, block2, tree2=REPO, tag=True, late=False, mutate=None):
            """tags ON: (late: curate first, gisting the page) `add private` [or nothing] ->
            stop -> `mutate(data)` -> restart from tree2 with block2 -> curate -> one more turn."""
            data = root / name / "ferry-data"
            px = start(name + "-on", data=data)
            S = f"sess-{name}"
            tp.send(px.port, payload(HIST), session=S)
            h = HIST
            if late:
                curate(px, HIST, S)
                h = nxt(HIST, "1")
                tp.send(px.port, payload(h), session=S)
            if tag:
                queue(REPO, data, "add", "private", "--grep", "PRIVSEL")
                h = nxt(h, "2")
                tp.send(px.port, payload(h), session=S)
            px.stop()
            if mutate:
                mutate(data)
            px2 = tp.start_proxy(root, name + "-off", block2, rec.port, PROCS, tree=tree2, trigger=TRIG,
                                 target=TARG, extra_env=ENV, data=data)
            hl = tp.health(px2.port)
            h = h + [{"role": "assistant", "content": [{"type": "text", "text": "ok"}]}] + plain(20, "c") \
                + [{"role": "user", "content": "event c"}]
            c = curate(px2, h, S)
            h = nxt(h, "3")
            tp.send(px2.port, payload(h), session=S)
            w = rec.last["messages"]
            out = {"curated": c, "health": hl, "h_after": tp.health(px2.port), "summary": summary_of(w),
                   "wire": w, "state": state_text(data), "leaks": leaks(data, BEACON, False)}
            px2.stop()
            return out

        def honoured(r):
            s = r["summary"]
            return (r["curated"] and len(private_lines(s)) >= 2 and BEACON not in json.dumps(r["wire"])
                    and BEACON not in r["state"] and not r["leaks"])

        OFFS = [("disabled", {"enabled": False}, REPO), ("noblock", None, REPO),
                ("badconfig", dict(BLOCK, pin_budget_tokens=-5), REPO), ("ctorfail", BLOCK, tree_ctor)]
        for label, blk, tr in OFFS:
            r = off_run(f"off-{label}", blk, tr)
            st = (r["health"].get("tags") or {}).get("state")
            check(f"[{label}] tags are off (state {st}) and the private pages are STILL `[private, N tokens]` "
                  f"after a curation: the beacon on no wire, in no stored prefix, in no file but the archive",
                  (label != "ctorfail" or not prob_ctor) and st != "on" and honoured(r),
                  (prob_ctor, st, gist_lines(r["summary"])[:2], r["leaks"][:2]))
            check(f"[{label}] ... the untagged page is gisted as master would (it is not a fail-closed cycle), "
                  f"and /health.tags.private_readonly == 2",
                  any(PUBLIC in ln for ln in gist_lines(r["summary"]))
                  and (r["h_after"].get("tags") or {}).get("private_readonly") == 2,
                  (r["h_after"].get("tags"), gist_lines(r["summary"])[:2]))

        r = off_run("off-late", {"enabled": False}, late=True)
        check("[late, tags off] a page gisted with tags on, then `add private` (default point), then tags off: "
              "the next curation still rewrites every stored prefix (no gist on the wire or in proxy-state.json)",
              honoured(r), (gist_lines(r["summary"])[:3], BEACON in r["state"]))

        def corrupt(data):
            (data / "tags.json").write_text("{not json", encoding="utf-8")

        def delete(data):
            (data / "tags.json").unlink()

        for label, mut in (("unreadable", corrupt), ("missing", delete)):
            r = off_run(f"off-{label}", {"enabled": False}, mutate=mut)
            s = r["summary"]
            check(f"[tags off, store {label}] FAIL CLOSED: every new index line `[private, N tokens]`, zero gists, "
                  f"neither text on the wire; /health.tags.private_readonly = {label!r}",
                  r["curated"] and private_lines(s) and not gist_lines(s) and BEACON not in json.dumps(r["wire"])
                  and PUBLIC not in json.dumps(r["wire"])
                  and (r["h_after"].get("tags") or {}).get("private_readonly") == label,
                  (gist_lines(s)[:3], r["h_after"].get("tags")))

        r = off_run("off-noprivate", {"enabled": False}, tag=False)
        check("[tags off, a store with no private binding] master's curation: both pages gisted, no "
              "[private] line, /health.tags.private_readonly == 0",
              r["curated"] and not private_lines(r["summary"]) and any(BEACON in ln for ln in gist_lines(r["summary"]))
              and any(PUBLIC in ln for ln in gist_lines(r["summary"]))
              and (r["h_after"].get("tags") or {}).get("private_readonly") == 0, r["h_after"].get("tags"))

    if want("race"):
        # =========================================================================================
        print("F3/F4 a page made private WHILE a curation runs: its line is rewritten before the prefix is used")
        # =========================================================================================
        # A planted hold inside produce() (it announces itself with $FERRY_DATA/IN_PRODUCE and
        # waits while $FERRY_DATA/SLOW exists, 60 s at most) keeps a curation in flight until
        # the test releases it, so the window never depends on the box's speed; the op is
        # consumed by a request inside that window. The
        # curation's decision was taken before the op, so it writes the page's gist: the
        # end-of-curation reconcile must rewrite it before its prefix can be promoted.
        SLOW = {"proxy/curation.py": [(
            "        evicted = messages[start_idx:keep_from_idx]\n        if not evicted:\n",
            "        evicted = messages[start_idx:keep_from_idx]\n"
            "        import time as _t\n"
            "        if (self.data_dir / 'SLOW').exists():  # PLANTED: a curation held in flight\n"
            "            (self.data_dir / 'IN_PRODUCE').write_text('1')\n"
            "            _w = _t.monotonic()\n"
            "            while (self.data_dir / 'SLOW').exists() and _t.monotonic() - _w < 60:\n"
            "                _t.sleep(0.05)\n"
            "        if not evicted:\n")]}
        tree_slow, prob_slow = tp.plant_tree(root, "plant-slow", SLOW)

        def blines(msgs):
            return sum(BEACON in ln for ln in summary_of(msgs).splitlines())

        def op_receipts(data, oid):
            return [x for x in receipts(data) if x.get("op_id") == oid]

        def more(h, tag):
            return h + [{"role": "assistant", "content": [{"type": "text", "text": "ok"}]}] + plain(20, tag) \
                + [{"role": "user", "content": f"event {tag}"}]

        def race_run(name, now, tree=None):
            tree = tree or tree_slow
            px = start(name, tree)
            S = f"sess-{name}"
            data = px.data
            tp.send(px.port, payload(HIST), session=S)
            out = {}
            h = HIST
            if now:                                            # gisted first by a quick curation
                out["c0"] = curate(px, HIST, S)
                h = nxt(HIST, "0")
                tp.send(px.port, payload(h), session=S)
                out["gisted0"] = blines(rec.last["messages"])
                h = more(h, "c")
            (data / "SLOW").write_text("1", encoding="utf-8")
            n0 = n_curations(data)
            FLAG["over"] = True
            try:
                tp.send(px.port, payload(h), session=S)        # the curation starts; sleeps in produce()
            finally:
                FLAG["over"] = False
            out["held"] = tp.wait_until(lambda: (data / "IN_PRODUCE").exists(), timeout=30)
            args = ["add", "private", "--grep", "PRIVSEL"] + (["--now"] if now else later(tree))
            _rc, oid = queue(tree, data, *args)
            h = nxt(h, "1")
            tp.send(px.port, payload(h), session=S)            # consumes the op inside the window
            out["in_window"] = out["held"] and n_curations(data) == n0
            out["r1"] = (op_receipts(data, oid) or [{}])[0]
            (data / "SLOW").unlink()                           # release the curation
            out["landed"] = tp.wait_until(lambda: n_curations(data) > n0, timeout=30)
            # its landing receipt (the reconcile's), else (a control) a moment for the landing
            tp.wait_until(lambda: any(str(x.get("gist_removed_at", "")).startswith("next-curation (done ")
                                      for x in op_receipts(data, oid)), timeout=10)
            time.sleep(0.5)
            wires = []
            for i in range(2, 5):
                h = nxt(h, str(i))
                tp.send(px.port, payload(h), session=S)
                wires.append(blines(rec.last["messages"]))
            out.update(after_landing=wires, state_after_landing=state_text(data).count(BEACON))
            out["c_next"] = curate(px, more(h, "d"), S)
            h = nxt(more(h, "d"), "5")
            tp.send(px.port, payload(h), session=S)
            out.update(after_next=blines(rec.last["messages"]), state_end=state_text(data).count(BEACON),
                       receipts=op_receipts(data, oid), leaks=leaks(data, BEACON, False),
                       ptrs=[b.get("pointers") for b in (side(data).get("bindings") or {}).values()
                             if b.get("private")])
            px.stop()
            return out

        for now in (False, True):
            lab = "--now" if now else "default"
            r = race_run(f"race-{'now' if now else 'def'}", now)
            check(f"[{lab}] setup: the plant applied, the op was consumed while the curation was in flight, "
                  f"and that curation then landed" + (", the page gisted first" if now else ""),
                  not prob_slow and r["in_window"] and r["landed"] and (not now or (r["c0"] and r["gisted0"] >= 1)),
                  (prob_slow, r.get("in_window"), r.get("landed"), r.get("gisted0")))
            check(f"[{lab}] after the in-flight curation lands: 0 beacon lines on the wire (3 requests) and "
                  f"none in proxy-state.json",
                  r["after_landing"] == [0, 0, 0] and r["state_after_landing"] == 0,
                  (r["after_landing"], r["state_after_landing"]))
            check(f"[{lab}] ... and after the NEXT curation: 0 on the wire, none in proxy-state.json, none in any "
                  f"file but the archive's content; the bindings carry the pointers",
                  r["c_next"] and r["after_next"] == 0 and r["state_end"] == 0 and not r["leaks"]
                  and r["ptrs"] and all(r["ptrs"]), (r["after_next"], r["state_end"], r["leaks"][:2], r["ptrs"]))
            g1 = str(r["r1"].get("gist_removed_at", ""))
            done = [x for x in r["receipts"] if str(x.get("gist_removed_at", "")).startswith("next-curation (done ")]
            check(f"[{lab}] the receipt tells the truth: the first says a curation is in flight (not 'none' / not "
                  f"only 'now'), a second says when its line was rewritten (gist_lines_removed >= 2)",
                  "in flight" in g1 and (not now or g1.startswith("now (")) and len(done) == 1
                  and done[0].get("gist_lines_removed", 0) >= 2, (g1, r["receipts"]))
        tree_snr, prob = tp.plant_tree(root, "plant-slow-norec", {**NO_RECONCILE, **SLOW})
        r = race_run("race-norec", False, tree_snr)
        check("CONTROL (must FAIL F3/F4): with the end-of-curation reconcile planted out, the in-flight "
              "curation's gist of the page is on the wire after it lands",
              not prob and r["landed"] and r["after_landing"][0] >= 1, (prob, r["after_landing"]))

    def late_run(name, hist, now):
        """Late private: curate (the page is gisted), `add private` [--now], then (default)
        one more curation. -> what the wire, proxy-state.json and the receipts say."""
        px = start(name)
        S = f"sess-{name}"
        tp.send(px.port, payload(hist), session=S)
        out = {"c1": curate(px, hist, S)}
        h = nxt(hist, "1")
        tp.send(px.port, payload(h), session=S)
        out["before"] = sum(BEACON in ln for ln in summary_of(rec.last["messages"]).splitlines())
        _rc, oid = queue(REPO, px.data, "add", "private", "--grep", "PRIVSEL", *(["--now"] if now else later(REPO)))
        h = nxt(h, "2")
        tp.send(px.port, payload(h), session=S)
        out["r1"] = ([x for x in receipts(px.data) if x.get("op_id") == oid] or [{}])[0]
        if not now:
            h = h + [{"role": "assistant", "content": [{"type": "text", "text": "ok"}]}] + plain(20, "c") \
                + [{"role": "user", "content": "event c"}]
            out["c2"] = curate(px, h, S)
        h = nxt(h, "3")
        tp.send(px.port, payload(h), session=S)
        out.update(after=sum(BEACON in ln for ln in summary_of(rec.last["messages"]).splitlines()),
                   state=state_text(px.data).count(BEACON),
                   receipts=[x for x in receipts(px.data) if x.get("op_id") == oid])
        px.stop()
        return out

    if want("media"):
        # =========================================================================================
        print("F5 late private finds the gist of a page carrying inline media (archived as a ferry_blob)")
        # =========================================================================================
        import base64
        IMG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"synthetic image bytes " * 4).decode()
        PRIV_M = [{"role": "user", "content": [
                      {"type": "text", "text": f"{BEACON} the map for tonight PRIVSEL " + "q" * 200},
                      {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": IMG},
                       "cache_control": {"type": "ephemeral"}}]},
                  {"role": "assistant", "content": [{"type": "text", "text": f"{BEACON} seen the map"}]}]
        HIST_M = plain(2, "a") + PRIV_M + PUB + plain(16, "b") + [{"role": "user", "content": "event"}]
        for now in (False, True):
            lab = "--now" if now else "default"
            r = late_run(f"media-{'now' if now else 'def'}", HIST_M, now)
            check(f"[{lab}] setup: the media page and its reply were gisted first (2 beacon lines)",
                  r["c1"] and r["before"] == 2, r["before"])
            check(f"[{lab}] both pages are located in the archive: the op's receipt says gist_lines 2",
                  r["r1"].get("gist_lines") == 2, r["r1"])
            check(f"[{lab}] after the stated point: 0 beacon lines on the wire, none in proxy-state.json",
                  (now or r.get("c2")) and r["after"] == 0 and r["state"] == 0, (r["after"], r["state"]))
            last = r["receipts"][-1] if r["receipts"] else {}
            check(f"[{lab}] the receipt counts what was rewritten: gist_lines_removed 2, prefix_changes 1",
                  last.get("gist_lines_removed") == 2 and last.get("prefix_changes") == 1, r["receipts"])

    if want("u2028"):
        # =========================================================================================
        print("F6 an archive record holding U+2028 / U+2029 / U+0085 never shifts the line numbers")
        # =========================================================================================
        # json.dumps(ensure_ascii=False) writes those three characters raw; str.splitlines()
        # breaks a line at each of them, so every record after one is read at the wrong number.
        SEP = [{"role": "user", "content": "pasted from a web page: second line third\x85fourth " + "z" * 200},
               {"role": "assistant", "content": [{"type": "text", "text": "got it"}]}]
        HIST_U = plain(1, "a") + SEP + PRIV + PUB + plain(16, "b") + [{"role": "user", "content": "event"}]
        for now in (False, True):
            lab = "--now" if now else "default"
            r = late_run(f"u2028-{'now' if now else 'def'}", HIST_U, now)
            check(f"[{lab}] setup: the private pages were gisted first, after a record holding the separators",
                  r["c1"] and r["before"] == 2, r["before"])
            check(f"[{lab}] both private pages located at their real line numbers (receipt gist_lines 2), and "
                  f"after the stated point 0 beacon lines on the wire and none in proxy-state.json",
                  r["r1"].get("gist_lines") == 2 and (now or r.get("c2")) and r["after"] == 0 and r["state"] == 0,
                  (r["r1"].get("gist_lines"), r["after"], r["state"]))
        # The test's own leak scanner reads the archive the same way (a private page holding a
        # separator must not read as an unparseable fragment, i.e. a false leak).
        PRIV_U = [{"role": "user", "content": f"{BEACON} notes line two PRIVSEL " + "q" * 240},
                  {"role": "assistant", "content": [{"type": "text", "text": f"{BEACON} kept to myself"}]}]
        HIST_PU = plain(2, "a") + PRIV_U + PUB + plain(16, "b") + [{"role": "user", "content": "event"}]
        px = start("u2028-scan")
        S = "sess-u2028-scan"
        tp.send(px.port, payload(HIST_PU), session=S)
        queue(REPO, px.data, "add", "private", "--grep", "PRIVSEL")
        tp.send(px.port, payload(HIST_PU), session=S)
        cu = curate(px, HIST_PU, S)
        lk = leaks(px.data, BEACON, True)
        arch = b"".join(archive_bytes(px.data).values()).decode("utf-8")
        px.stop()
        rec_lines = [ln for ln in arch.split("\n") if BEACON in ln]
        check("the leak scanner reads the private records whole: 2 records, each private: true, no false leak",
              cu and len(rec_lines) == 2 and all(json.loads(ln).get("private") is True for ln in rec_lines)
              and not lk, (cu, len(rec_lines), lk))
        def _parses(ln):
            try:
                json.loads(ln)
                return True
            except ValueError:
                return False

        n_nl = len([ln for ln in arch.split("\n") if ln])
        n_sl = [ln for ln in arch.splitlines() if ln]
        check("CONTROL (what F6 removes): str.splitlines() cuts the same archive into MORE lines than it has "
              "records, pieces that do not parse (every later record read at the wrong number)",
              len(n_sl) > n_nl and sum(not _parses(ln) for ln in n_sl) >= 2, (len(n_sl), n_nl))

    if want("persist"):
        # =========================================================================================
        print("F7 CompressionStore.persist: an older snapshot never lands after a newer one")
        # =========================================================================================
        # Two threads each set a new generation G on the store (under its _lock, as a curation or
        # a scrub does) and persist, 200 rounds. After a persist returns, the file must hold a
        # generation >= the newest one whose persist had already returned: the file never goes
        # BACK. server.py is imported in a subprocess from the tree under test (private HOME).
        PERSIST_SCRIPT = textwrap.dedent(r'''
            import importlib.util, itertools, json, os, sys, threading
            tree, path, rounds = sys.argv[1], sys.argv[2], int(sys.argv[3])
            spec = importlib.util.spec_from_file_location("srv_persist", os.path.join(tree, "proxy", "server.py"))
            srv = importlib.util.module_from_spec(spec)
            sys.path.insert(0, os.path.join(tree, "proxy"))
            spec.loader.exec_module(srv)
            store = srv.CompressionStore(persist_path=path)
            entry = store.add()
            entry["original_hashes"] = ["h"]
            gen, mon = itertools.count(1), threading.Lock()
            state = {"returned_max": 0, "back": 0, "reads": 0}

            def on_disk():
                with open(path, encoding="utf-8") as f:
                    return int(json.load(f)[0]["prefix"][0]["content"])

            def worker():
                for _ in range(rounds):
                    with mon:
                        g = next(gen)
                    with store._lock:
                        entry["prefix"] = [{"role": "user", "content": str(g)}]
                    store.persist()
                    with mon:
                        state["returned_max"] = max(state["returned_max"], g)
                        floor = state["returned_max"]
                    d = on_disk()
                    with mon:
                        state["reads"] += 1
                        if d < floor:
                            state["back"] += 1

            ts = [threading.Thread(target=worker) for _ in range(2)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            leftover = [f for f in os.listdir(os.path.dirname(path)) if ".tmp." in f]
            print(json.dumps(dict(state, final=on_disk(), last=next(gen) - 1, leftover=leftover)))
        ''')

        def persist_run(name, tree):
            d = root / name
            (d / "home" / ".claude").mkdir(parents=True)
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_")) and k != "CLAUDE_CONFIG_DIR"}
            env.update(HOME=str(d / "home"), USERPROFILE=str(d / "home"), CLAUDE_CONFIG_DIR=str(d / "home" / ".claude"),
                       ROLLING_CONTEXT_HOME=str(d / "rch"), ROLLING_CONTEXT_LOG=str(d / "debug.log"),
                       FERRY_DATA=str(d / "ferry-data"))
            r = subprocess.run([sys.executable, "-c", PERSIST_SCRIPT, str(tree), str(d / "proxy-state.json"), "200"],
                               capture_output=True, text=True, timeout=300, env=env, cwd=str(d))
            try:
                return json.loads(r.stdout.strip().splitlines()[-1])
            except Exception:
                return {"error": (r.stdout[-300:], r.stderr[-800:])}

        OLD_PERSIST = (
            "        with self._persist_lock:\n"
            "            with self._lock:\n"
            "                self._unsaved = False\n"
            "                snapshot = [self._saved(e)\n"
            "                            for e in self._compressions if e.get(\"prefix\")]\n"
            "            tmp = f\"{self._persist_path}.tmp.{os.getpid()}.{threading.get_ident()}\"\n",
            "        if True:  # PLANTED: the old persist, no _persist_lock\n"
            "            with self._lock:\n"
            "                self._unsaved = False\n"
            "                snapshot = [self._saved(e)\n"
            "                            for e in self._compressions if e.get(\"prefix\")]\n"
            "            tmp = f\"{self._persist_path}.tmp.{os.getpid()}.{threading.get_ident()}\"\n")
        WIDEN = (
            "                            for e in self._compressions if e.get(\"prefix\")]\n"
            "            tmp = f\"{self._persist_path}.tmp.{os.getpid()}.{threading.get_ident()}\"\n",
            "                            for e in self._compressions if e.get(\"prefix\")]\n"
            "            time.sleep(0.002)  # PLANTED: widen the snapshot -> write window\n"
            "            tmp = f\"{self._persist_path}.tmp.{os.getpid()}.{threading.get_ident()}\"\n")
        rp = persist_run("persist", REPO)
        check("2 threads x 200 persists: the file never goes back (0 reads below the newest returned generation), "
              "ends at the last generation, no tmp file left",
              rp.get("reads") == 400 and rp.get("back") == 0 and rp.get("final") == rp.get("last") == 400
              and rp.get("leftover") == [], rp)
        tree_pw, prob_w = tp.plant_tree(root, "plant-persist-widen", {"proxy/server.py": [WIDEN]})
        rpw = persist_run("persist-widen", tree_pw)
        check("... and still 0 with a planted 2 ms sleep between snapshot and write (the lock holds the window)",
              not prob_w and rpw.get("reads") == 400 and rpw.get("back") == 0, (prob_w, rpw))
        tree_po, prob_o = tp.plant_tree(root, "plant-persist-old", {"proxy/server.py": [OLD_PERSIST]})
        rpo = persist_run("persist-old", tree_po)
        how = "200 rounds"
        if not prob_o and rpo.get("back") == 0:
            tree_po, prob_o = tp.plant_tree(root, "plant-persist-old-widen", {"proxy/server.py": [OLD_PERSIST, WIDEN]})
            rpo = persist_run("persist-old-widen", tree_po)
            how = "200 rounds, widened by the planted 2 ms sleep"
        check(f"CONTROL (must FAIL F7): the old persist (no _persist_lock) lands an older snapshot after a newer "
              f"one at least once ({how})", not prob_o and rpo.get("back", 0) >= 1, (prob_o, rpo))

    if want("evidence"):
        # =========================================================================================
        print("F8 a deleted store is 'missing' on any evidence it existed; `ferry_tag.py reset --confirm`")
        # =========================================================================================
        # deleted.py: tags.json AND the receipts removed. What else proves a store existed: a
        # `[private, ` line in proxy-state.json, a private archive record, a tags.json.tmp.*.
        def ev_run(name, remove, extra=None, curated=True):
            data = root / name / "ferry-data"
            px = start(name + "-1", data=data)
            S = f"sess-{name}"
            tp.send(px.port, payload(HIST), session=S)
            queue(REPO, data, "add", "private", "--grep", "PRIVSEL")
            tp.send(px.port, payload(HIST), session=S)
            if curated:
                curate(px, HIST, S)

                def _landed():                             # the next request promotes + persists it
                    tp.send(px.port, payload(nxt(HIST, "p")), session=S)
                    return "- [private, " in state_text(data)
                tp.wait_until(_landed, timeout=20)
            px.stop()
            for f in remove:
                p = data / f
                if p.is_dir():
                    shutil.rmtree(p)
                elif p.exists():
                    p.unlink()
            if extra:
                extra(data)
            px2 = start(name + "-2", data=data)
            out = {"h": tp.health(px2.port), "px": px2, "data": data, "S": S}
            return out

        variants = [
            ("ev-state", ["tags.json", "tags.receipts.jsonl", "archive"], None, True, "proxy-state.json"),
            ("ev-archive", ["tags.json", "tags.receipts.jsonl", "proxy-state.json"], None, True, "archive/"),
            ("ev-tmp", ["tags.json", "tags.receipts.jsonl"],
             lambda d: (d / "tags.json.tmp.4242").write_text("{", encoding="utf-8"), False, "tags.json.tmp."),
        ]
        kept = None
        for name, rm, extra, cur, needle in variants:
            r = ev_run(name, rm, extra, cur)
            al = r["h"].get("alarm") or {}
            check(f"[{name}] tags.json and the receipts deleted, the only evidence {needle}...: state unreadable, "
                  f"alarm tag-store-missing naming it",
                  r["h"]["tags"].get("state") == "unreadable" and al.get("alarm") == "tag-store-missing"
                  and needle in str(al.get("reason")), (r["h"]["tags"].get("state"), al))
            if name == "ev-archive":
                h2 = HIST + [{"role": "assistant", "content": [{"type": "text", "text": "ok"}]}] \
                    + plain(20, "c") + [{"role": "user", "content": "event c"}]
                c = curate(r["px"], h2, r["S"])
                tp.send(r["px"].port, payload(nxt(h2, "1")), session=r["S"])
                s = summary_of(rec.last["messages"])
                check(f"[{name}] ... and a curation in that state writes no gist (fail closed)",
                      c and private_lines(s) and not gist_lines(s), gist_lines(s)[:3])
            if name == "ev-state":
                kept = r
            else:
                r["px"].stop()
        check("the alarm's operator step is `ferry_tag.py reset --confirm`",
              "ferry_tag.py reset --confirm" in str((kept["h"].get("alarm") or {}).get("step")),
              (kept["h"].get("alarm") or {}).get("step"))
        data = kept["data"]
        rc0, out0 = cli(REPO, data, "reset")
        check("reset without --confirm: exit 2, says what it forgets, writes nothing",
              rc0 == 2 and "--confirm" in out0 and not (data / "tags.json").exists(), (rc0, out0))
        rc1, out1 = cli(REPO, data, "reset", "--confirm")
        st = side(data)
        rr = [x for x in receipts(data) if x.get("op") == "reset"]
        mode = (data / "tags.json").stat().st_mode & 0o777 if (data / "tags.json").exists() else None
        check("reset --confirm: exit 0, an empty store of the right schema (no bindings), one `reset` receipt",
              rc1 == 0 and st.get("schema") == "ferry-tags/1" and st.get("bindings") == {} and len(rr) == 1
              and (os.name == "nt" or mode == 0o600), (rc1, out1, st.get("schema"), rr, oct(mode or 0)))
        tp.send(kept["px"].port, payload(HIST), session=kept["S"])
        h3 = tp.health(kept["px"].port)
        check("the running proxy adopts the reset store at its next request: state on, store ok, private 0",
              h3["tags"].get("state") == "on" and h3["tags"].get("store") == "ok" and h3["tags"].get("private") == 0,
              h3["tags"])
        kept["px"].stop()                                 # (the proxy wrote the store at that request: only the command may be looked at now)
        was = (data / "tags.json").read_bytes()
        rc2, out2 = cli(REPO, data, "reset", "--confirm")
        check("reset --confirm on a READABLE store: refused (exit 2), the store untouched",
              rc2 == 2 and "readable" in out2 and (data / "tags.json").read_bytes() == was, (rc2, out2))

    if want("guards"):
        # =========================================================================================
        print("F9 controls: the persist() store_bad guard; _key_out on a rule fire")
        # =========================================================================================
        # (1) The guard only matters for a request that classified BEFORE the store went bad and
        # persists AFTER a concurrent request saw it bad (every other write sits behind a null
        # decision). A planted hold (while $FERRY_DATA/HOLD exists, announced by HELD) between H1 and the
        # spool consume opens that window in both runs; the control also plants the guard out.
        import threading
        HOLD = ("        if _tdec is not None and _tdec.live:\n            _tagger.consume(_tdec, payload)\n",
                "        if _tdec is not None and _tdec.live:\n"
                "            if os.path.exists(os.path.join(_ferry_data, 'HOLD')):  # PLANTED: hold\n"
                "                open(os.path.join(_ferry_data, 'HELD'), 'w').close()\n"
                "                _w = time.monotonic()\n"
                "                while os.path.exists(os.path.join(_ferry_data, 'HOLD')) and time.monotonic() - _w < 60:\n"
                "                    time.sleep(0.05)\n"
                "            _tagger.consume(_tdec, payload)\n")
        NO_GUARD = ("        if self.store_bad:\n            return False\n        if not self._dirty and not force:",
                    "        if False:  # PLANTED: no store_bad guard\n            return False\n"
                    "        if not self._dirty and not force:")

        def guard_run(name, tree):
            px = start(name, tree)
            S = f"sess-{name}"
            data = px.data
            tp.send(px.port, payload(HIST), session=S)
            (data / "HOLD").write_text("1", encoding="utf-8")
            ta = threading.Thread(target=lambda: tp.send(px.port, payload(nxt(HIST, "a")), session=S))
            ta.start()                                         # A: classified with the store good, held
            held = tp.wait_until(lambda: (data / "HELD").exists(), timeout=30)
            f = data / "tags.json"
            f.write_text("{bad store", encoding="utf-8")       # the store goes bad
            bad = sha(f)
            (data / "HELD").unlink()
            rc, oid = queue(tree, data, "pin", "--grep", "PUBSEL")   # an op queued in the bad window
            tp.send(px.port, payload(nxt(HIST, "b")), session=S)    # B: sees it bad (store_bad set)
            hb = tp.health(px.port)["tags"].get("state") if held and not (data / "HELD").exists() else None
            (data / "HOLD").unlink()                           # release A
            ta.join(timeout=30)                                # A consumes the op and tries to persist
            px.stop()                                          # stopped BEFORE anything is restored
            return {"rc": rc, "hb": hb, "same": sha(f) == bad, "now": f.read_text(encoding="utf-8")[:60]}

        tree_g, prob = tp.plant_tree(root, "plant-hold", {"proxy/server.py": [HOLD]})
        rg = guard_run("guard", tree_g)
        check("store_bad guard: a request classified before the store went bad persists after B saw it bad: "
              "the bad file is NOT overwritten from memory (proxy stopped before any restore)",
              not prob and rg["rc"] == 0 and rg["hb"] == "unreadable" and rg["same"], (prob, rg))
        # Two layers since 2026-12-25: `store_bad`, and the re-read of a file this process did not write
        # (_merge_other_writer raises on one it cannot read). Either alone saves the evidence.
        NO_REREAD = ("            self._merge_other_writer()                    # raises: refused, the file stays as it is\n",
                     "            pass  # PLANTED: another writer's file is not looked at\n")
        for name, out_, what in (("store-bad", NO_REREAD, "the store_bad guard"), ("reread", NO_GUARD, "the re-read before a write")):
            tree_g1, prob = tp.plant_tree(root, f"plant-hold-{name}", {"proxy/server.py": [HOLD], "proxy/ferry_tags.py": [out_]})
            rg1 = guard_run(f"guard-{name}", tree_g1)
            check(f"one layer at a time: {what} alone keeps the bad file from being overwritten",
                  not prob and rg1["hb"] == "unreadable" and rg1["same"], (prob, rg1))
        tree_gn, prob = tp.plant_tree(root, "plant-hold-noguard", {"proxy/server.py": [HOLD],
                                                                   "proxy/ferry_tags.py": [NO_GUARD, NO_REREAD]})
        rgn = guard_run("guard-plant", tree_gn)
        check("CONTROL (must FAIL the guard): with both planted out the same sequence writes memory over "
              "the evidence", not prob and rgn["hb"] == "unreadable" and not rgn["same"], (prob, rgn))

        # (2) _key_out: a rule fire (the found-mail keepalive: a `kept` row) on a PRIVATE page names
        # it "private", never by its page key (a hash of its text). In-process, the tree under test
        # imported first so the shared fixtures bind to it.
        KEYOUT_SCRIPT = textwrap.dedent(r'''
            import json, sys
            tree, repo, data = sys.argv[1], sys.argv[2], sys.argv[3]
            sys.path.insert(0, tree + "/proxy")
            import ferry_tags
            sys.path.insert(1, repo + "/tests")
            import _tags_fixtures as fx
            assert fx.ft is ferry_tags
            t, _d, rows, _a = fx.make(data, "keyout")
            ka = fx.keepalive_found_mail_group()
            msgs = fx.slab(3) + ka + fx.event("go")
            keys = ferry_tags.Tags.page_keys_of(fx.hash_messages(msgs))
            priv = keys[3:3 + len(ka)]
            for k in priv:
                t.state.setdefault("bindings", {})[k] = {"tags": ["private"], "private": True, "pointers": [],
                                                         "tokens_est": 1, "pointer": None}
            d, _w = fx.turn(t, msgs)
            print(json.dumps({"kept": [r.get("note") for r in rows.tags("kept")], "priv": priv,
                              "dkept": [key for _k, key, _why in d.kept]}))
        ''')

        def keyout_run(name, tree):
            d = root / name
            d.mkdir(parents=True)
            r = subprocess.run([sys.executable, "-c", KEYOUT_SCRIPT, str(tree), str(REPO), str(d)],
                               capture_output=True, text=True, timeout=120, cwd=str(d))
            try:
                return json.loads(r.stdout.strip().splitlines()[-1])
            except Exception:
                return {"error": (r.stdout[-300:], r.stderr[-800:])}

        rk = keyout_run("keyout", REPO)
        hashes_ = [k.split(".")[0] for k in rk.get("priv", [])]
        check("_key_out: a `kept: keepalive-check found something` row for the PRIVATE group says key=private "
              "and carries no private page key (nor its hash)",
              rk.get("kept") and any("key=private" in n for n in rk["kept"])
              and not any(h in n for n in rk["kept"] for h in hashes_) and set(rk.get("dkept", [])) & set(rk["priv"]),
              rk)
        tree_ko, prob = tp.plant_tree(root, "plant-keyout", {"proxy/ferry_tags.py": [(
            '        return "private" if b and b.get("private") else key',
            "        return key  # PLANTED: the page key, private or not")]})
        rkp = keyout_run("keyout-plant", tree_ko)
        check("CONTROL (must FAIL _key_out): planted to return the key, the row carries the private page's key",
              not prob and any(h in n for n in rkp.get("kept", []) for h in hashes_), (prob, rkp))

    if want("unknown"):
        # =========================================================================================
        print("F11 a fail-closed cycle marks its records \"private\": \"unknown\", not true; readers treat it as private")
        # =========================================================================================
        def records(data):
            out = []
            for b in archive_bytes(data).values():
                for ln in b.decode("utf-8").split("\n"):
                    if ln.strip():
                        out.append(json.loads(ln))
            return out

        data = root / "unk" / "ferry-data"
        px = start("unk", data=data)
        S = "sess-unk"
        tp.send(px.port, payload(HIST), session=S)
        queue(REPO, data, "add", "private", "--grep", "PRIVSEL")
        tp.send(px.port, payload(HIST), session=S)
        (data / "tags.json").write_text("{bad store", encoding="utf-8")
        cu = curate(px, HIST, S)
        px.stop()
        recs = records(data)
        flags = [r.get("private") for r in recs]
        check("a fail-closed cycle (store unreadable): every record of its batch says \"private\": \"unknown\" "
              "(privacy not known), none says true -- the known-private pages included, since the store that "
              "knew them could not be read",
              cu and recs and all(f == "unknown" for f in flags), (cu, flags))
        for f in ("tags.json", "tags.receipts.jsonl", "proxy-state.json"):
            if (data / f).exists():
                (data / f).unlink()
        px2 = start("unk-2", data=data)
        h = tp.health(px2.port)
        px2.stop()
        al = h.get("alarm") or {}
        check("the store-evidence reader counts an \"unknown\" record as private: tags.json, receipts and "
              "proxy-state.json deleted -> tag-store-missing naming the archive",
              h["tags"].get("state") == "unreadable" and al.get("alarm") == "tag-store-missing"
              and "archive/" in str(al.get("reason")), (h["tags"].get("state"), al))
        check("the test's leak scanner (require private) accepts \"unknown\" records: no leak reported",
              not leaks(data, BEACON, True), leaks(data, BEACON, True)[:2])

    if want("ack"):
        # =========================================================================================
        print("ACK a page made private while a curation runs, its tool_use carried into that curation's ack")
        # =========================================================================================
        # An autonomous tool run: no plain user turn between the task and the event, so the only
        # cut is a REPAIRED one (compressor carries the last evicted tool_use into the ack). Every
        # tool_use input holds the beacon; their gists are `[tool_use: Bash]`, so the ack is the
        # only place the beacon can sit in a curated prefix. The same test-released hold as `race`.
        SLOW_A = {"proxy/curation.py": [(
            "        evicted = messages[start_idx:keep_from_idx]\n        if not evicted:\n",
            "        evicted = messages[start_idx:keep_from_idx]\n"
            "        import time as _t\n"
            "        if (self.data_dir / 'SLOW').exists():  # PLANTED: a curation held in flight\n"
            "            (self.data_dir / 'IN_PRODUCE').write_text('1')\n"
            "            _w = _t.monotonic()\n"
            "            while (self.data_dir / 'SLOW').exists() and _t.monotonic() - _w < 60:\n"
            "                _t.sleep(0.05)\n"
            "        if not evicted:\n")]}
        NO_GATE = ("    if _tagger is not None:\n        with store._lock:\n            others = []\n",
                   "    if False:  # PLANTED: promotion without the re-check\n        with store._lock:\n"
                   "            others = []\n")
        DISCARDED = "applied; the in-flight curation was discarded"
        DNOTE = "pending curation discarded: carries a page made private while it ran"
        TOOLS = [{"role": "user", "content": "start the long synthetic task"}]
        for i in range(60):
            tid = f"toolu_ack_{i:03d}"
            TOOLS.append({"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": "Bash",
                          "input": {"command": f"step {i} {BEACON} PRIVSEL"}}]})
            TOOLS.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid,
                                                        "content": "o" * 500}]})
        TOOLS += [{"role": "assistant", "content": [{"type": "text", "text": "the task is done"}]},
                  {"role": "user", "content": "event"}]

        def pairs_ok(msgs):
            """Every tool_result answers a tool_use of the message right before it, and every
            tool_use id appears once (what the API enforces; _validate_tool_pairs drops none)."""
            seen = []
            for i, m in enumerate(msgs):
                c = m.get("content") if isinstance(m.get("content"), list) else []
                seen += [b.get("id") for b in c if isinstance(b, dict) and b.get("type") == "tool_use"]
                res = {b.get("tool_use_id") for b in c if isinstance(b, dict) and b.get("type") == "tool_result"}
                if res:
                    pc = msgs[i - 1].get("content") if i else None
                    uses = {b.get("id") for b in pc if isinstance(b, dict) and b.get("type") == "tool_use"} \
                        if isinstance(pc, list) else set()
                    if not res <= uses:
                        return False
            return len(seen) == len(set(seen))

        def in_prefix(msgs):
            """The beacon inside the INJECTED prefix [summary, ack] of one wire body (the raw pages
            after it are the mind's own live history: private never removes those)."""
            return bool(summary_of(msgs)) and BEACON in json.dumps(msgs[:2])

        def log_count(name, needle):
            p = root / name / "debug.log"
            return p.read_text(encoding="utf-8", errors="replace").count(needle) if p.exists() else 0

        def gate_rows(data):
            return [r for r in tp.rows_of(data) if r["event"] == "gate" and DNOTE in (r.get("note") or "")]

        def ack_run(name, tree):
            px = start(name, tree)
            S = f"sess-{name}"
            data = px.data
            out = {"state": []}
            w0 = len(rec.got)
            tp.send(px.port, payload(TOOLS), session=S)
            (data / "SLOW").write_text("1", encoding="utf-8")
            n0, ready0 = n_curations(data), log_count(name, "Compression ready")
            FLAG["over"] = True
            try:
                tp.send(px.port, payload(TOOLS), session=S)    # the curation starts; held in produce()
            finally:
                FLAG["over"] = False
            out["held"] = tp.wait_until(lambda: (data / "IN_PRODUCE").exists(), timeout=30)
            _rc, oid = queue(tree, data, "add", "private", "--grep", "PRIVSEL")
            h = nxt(TOOLS, "1")
            tp.send(px.port, payload(h), session=S)            # consumes the op inside the window
            out["in_window"] = out["held"] and n_curations(data) == n0
            out["state"].append(state_text(data).count(BEACON))
            (data / "SLOW").unlink()                           # release the curation
            out["landed"] = tp.wait_until(lambda: log_count(name, "Compression ready") > ready0, timeout=30)
            out["carried"] = log_count(name, "carried 1 tool_use block(s) into the ack")
            for i in range(2, 5):                              # the first one meets the pending result
                h = nxt(h, str(i))
                tp.send(px.port, payload(h), session=S)
                out["state"].append(state_text(data).count(BEACON))
            out["after_promotion"] = state_text(data).count(BEACON)
            out["receipts1"] = [x for x in receipts(data) if x.get("op_id") == oid]
            out["gates"] = gate_rows(data)
            out["health"] = tp.health(px.port)
            h = h + [{"role": "assistant", "content": [{"type": "text", "text": "ok"}]}] + plain(30, "d") \
                + [{"role": "user", "content": "event d"}]
            out["c_next"] = curate(px, h, S)
            time.sleep(0.5)
            wires_after = []
            for i in range(5, 8):
                h = nxt(h, str(i))
                tp.send(px.port, payload(h), session=S)
                wires_after.append(BEACON in json.dumps(rec.last["messages"]))
                out["state"].append(state_text(data).count(BEACON))
            got = rec.got[w0:]
            out.update(after_next=wires_after, injected_after=bool(summary_of(rec.last["messages"])),
                       prefix_hits=sum(in_prefix(g["messages"]) for g in got),
                       leaks=leaks(data, BEACON, False), receipts=[x for x in receipts(data) if x.get("op_id") == oid],
                       pairs=[pairs_ok(g["messages"]) for g in got])
            px.stop()
            out["drops"] = sum(ln.count("orphaned tool_result") for f in ("debug.log", "proxy.log")
                               if (root / name / f).exists()
                               for ln in (root / name / f).read_text(encoding="utf-8", errors="replace").splitlines())
            return out

        tree_sa, prob_sa = tp.plant_tree(root, "plant-ack-slow", SLOW_A)
        r = ack_run("ack-fix", tree_sa)
        check("setup: the plant applied, the op was consumed while the curation was in flight, the curation "
              "landed a result whose ack carries a tool_use (the case)",
              not prob_sa and r["in_window"] and r["landed"] and r["carried"] >= 1,
              (prob_sa, r.get("in_window"), r.get("landed"), r.get("carried")))
        rc1 = r["receipts1"]
        check(f"the pending result is DISCARDED at promotion: a gate row says \"{DNOTE}\" (ack_blocks=1), and the "
              f"op's receipt says \"{DISCARDED}\" (no done receipt claiming more)",
              len(r["gates"]) == 1 and "ack_blocks=1" in r["gates"][0].get("note", "")
              and any(x.get("gist_removed_at") == DISCARDED for x in rc1)
              and not any(str(x.get("gist_removed_at", "")).startswith("next-curation (done ") for x in rc1),
              (r["gates"], rc1))
        check("the beacon was in NO injected prefix of any wire body and never in proxy-state.json (sampled after "
              "every request: in the window, after the discard, after the next curation)",
              r["prefix_hits"] == 0 and r["state"] and all(n == 0 for n in r["state"]) and r["after_promotion"] == 0,
              (r["prefix_hits"], r["state"]))
        check("the next cycle curates again: after it the beacon is on no wire body at all (3 requests, injected), "
              "in no file but the archive's content; every wire body's tool pairs are valid, nothing dropped",
              r["c_next"] and r["injected_after"] and r["after_next"] == [False, False, False] and not r["leaks"]
              and r["pairs"] and all(r["pairs"]) and r["drops"] == 0,
              (r["c_next"], r["injected_after"], r["after_next"], r["leaks"][:2], r["pairs"], r["drops"]))
        check("one discard is not starvation: no private-discard-starvation alarm, /health.tags.discards == 1",
              ((r["health"].get("alarm") or {}).get("kind") != "private-discard-starvation")
              and (r["health"].get("tags") or {}).get("discards") == 1, (r["health"].get("alarm"),
                                                                       (r["health"].get("tags") or {}).get("discards")))
        # The late-private window (private-recurate) is a second line of defence behind the gate:
        # a promoted ack carrying a now-private tool_use is dropped from the wire and re-curated
        # away. It is planted out too, or it hides what this control measures.
        NO_RECURATE_DROP = ('                _rc_ids = _private_ack_ids(match["prefix"])\n',
                            '                _rc_ids = set()  # PLANTED: no late-private window\n')
        tree_ng, prob = tp.plant_tree(root, "plant-ack-nogate",
                                      {**SLOW_A, "proxy/server.py": [NO_GATE, NO_RECURATE_DROP]})
        rn = ack_run("ack-nogate", tree_ng)
        check("CONTROL (must FAIL the claim): promotion without the re-check (and without the late-private window "
              "behind it) stores the leak (the beacon in an injected prefix and in proxy-state.json)",
              not prob and rn["landed"] and rn["carried"] and rn["after_promotion"] >= 1 and rn["prefix_hits"] >= 1,
              (prob, rn.get("after_promotion"), rn.get("prefix_hits")))

        # =========================================================================================
        print("STARVATION three consecutive discards raise private-discard-starvation; a promotion clears it")
        # =========================================================================================
        # Discards without a hold: a curation lands (pending), then a request consumes an op making
        # one of its just-evicted pages private BEFORE promoting it: the gate sees a gisted line of
        # a now-private page and discards. Three rounds, three pages; a fourth curation promotes.
        SELS = [f"STARVE{k}SEL{secrets.token_hex(3)}" for k in range(3)]
        SHIST = []
        for k, sel in enumerate(SELS):
            SHIST += [{"role": "user", "content": f"{sel} synthetic note {k} " + "s" * 300},
                      {"role": "assistant", "content": [{"type": "text", "text": f"noted {k}"}]}]
        SHIST += plain(20, "sv") + [{"role": "user", "content": "event"}]

        def starve_run(name, tree):
            px = start(name, tree)
            S = f"sess-{name}"
            data = px.data
            h, out = SHIST, {"rounds": [], "alarms": []}
            tp.send(px.port, payload(h), session=S)
            for k in range(4):
                ready0 = log_count(name, "Compression ready")
                cu = curate(px, h, S)
                landed = tp.wait_until(lambda: log_count(name, "Compression ready") > ready0, timeout=30)
                if k < 3:
                    queue(tree, data, "add", "private", "--grep", SELS[k], *later(tree))   # (else: rewritten in place, nothing to discard)
                h = nxt(h, f"s{k}")
                tp.send(px.port, payload(h), session=S)        # consumes the op, then the promotion gate
                tp.send(px.port, payload(nxt(h, f"t{k}")), session=S)   # a 200 does not clear it
                hl = tp.health(px.port)
                out["rounds"].append((cu, landed, len(gate_rows(data)), bool(summary_of(rec.last["messages"]))))
                out["alarms"].append((hl.get("alarm") or {}).get("kind"))
                h = nxt(h, f"u{k}")
            px.stop()
            return out

        st = starve_run("starve", REPO)
        rnd = st["rounds"]
        check("setup: four curations ran and landed; rounds 1-3 each discarded (gate rows 1, 2, 3), round 4 promoted "
              "(the wire carries a curated prefix)",
              len(rnd) == 4 and all(x[0] and x[1] for x in rnd) and [x[2] for x in rnd] == [1, 2, 3, 3]
              and not any(x[3] for x in rnd[:3]) and rnd[3][3], rnd)
        check("no alarm after 1 and 2 discards; private-discard-starvation after the 3rd (and after a later 200)",
              st["alarms"][0] != "private-discard-starvation" and st["alarms"][1] != "private-discard-starvation"
              and st["alarms"][2] == "private-discard-starvation", st["alarms"])
        check("the next promoted curation clears it", st["alarms"][3] != "private-discard-starvation", st["alarms"])
        tree_nc, prob = tp.plant_tree(root, "plant-nocounter", {"proxy/ferry_tags.py": [(
            "            self._discards += 1\n            n = self._discards\n            if self._dirty:",
            "            n = 0  # PLANTED: no counter\n            if self._dirty:")]})
        stc = starve_run("starve-nocounter", tree_nc)
        check("CONTROL (must FAIL the claim): with no counter three discards raise no alarm",
              not prob and [x[2] for x in stc["rounds"]][:3] == [1, 2, 3]
              and "private-discard-starvation" not in stc["alarms"], (prob, stc["rounds"], stc["alarms"]))

    if want("recurate"):
        # =========================================================================================
        print("RECURATE a page made private AFTER its curation was promoted, its tool_use carried in the stored ack")
        # =========================================================================================
        RDROP = "private from {ts}; prefix dropped until the re-curation lands"
        RKEPT = ("pending re-curation; the stored ack still carries it until the next curation lands "
                 "(at most one cycle + landing timeout)")
        HOLD = ("        evicted = messages[start_idx:keep_from_idx]\n        if not evicted:\n",
                "        evicted = messages[start_idx:keep_from_idx]\n"
                "        import time as _t\n"
                "        if (self.data_dir / 'SLOW').exists():  # PLANTED: a curation held in flight\n"
                "            (self.data_dir / 'IN_PRODUCE').write_text('1')\n"
                "            _w = _t.monotonic()\n"
                "            while (self.data_dir / 'SLOW').exists() and _t.monotonic() - _w < 60:\n"
                "                _t.sleep(0.05)\n"
                "        if not evicted:\n")
        START = {"role": "user", "content": "start the long synthetic task"}

        def run_pages(lo, hi, res):
            out = []
            for i in range(lo, hi):
                tid = f"toolu_rc_{i:03d}"
                out.append({"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": "Bash",
                            "input": {"command": f"step {i} {BEACON} PRIVSEL"}}]})
                out.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid,
                                                          "content": "o" * res}]})
            return out

        def rc_pairs_ok(msgs):
            seen = []
            for i, m in enumerate(msgs):
                c = m.get("content") if isinstance(m.get("content"), list) else []
                seen += [b.get("id") for b in c if isinstance(b, dict) and b.get("type") == "tool_use"]
                res_ = {b.get("tool_use_id") for b in c if isinstance(b, dict) and b.get("type") == "tool_result"}
                if res_:
                    pc = msgs[i - 1].get("content") if i else None
                    uses = {b.get("id") for b in pc if isinstance(b, dict) and b.get("type") == "tool_use"} \
                        if isinstance(pc, list) else set()
                    if not res_ <= uses:
                        return False
            return len(seen) == len(set(seen))

        def rc_in_prefix(msgs):
            return bool(summary_of(msgs)) and BEACON in json.dumps(msgs[:2])

        def rc_log(name, needle):
            p_ = root / name / "debug.log"
            return p_.read_text(encoding="utf-8", errors="replace").count(needle) if p_.exists() else 0

        def rc_gates(data, needle):
            return [r_ for r_ in tp.rows_of(data) if r_["event"] == "gate" and needle in (r_.get("note") or "")]

        def apply_plant(tree, rel, needle, repl):
            f = Path(tree) / rel
            src = f.read_text(encoding="utf-8")
            if src.count(needle) != 1:
                return f"{rel}: needle found {src.count(needle)} times"
            f.write_text(src.replace(needle, repl, 1), encoding="utf-8")
            return None

        def rc_run(name, tree, lead, res, fixed=True, tail=None, step=None, tok=None):
            """lead: the pages before the run's opening user turn (a plain prefix: the normal case;
            none: the floor case). -> evidence. `fixed` False: the pre-fix control (no forced
            re-curation to wait for). `tail`: what H2 appends to the run (default: a closing reply and a plain user turn);
            `step`: how each later request grows (default nxt); `tok`: the input tokens the stub
            reports for the op's request (the forced re-curation's ruler; default 1000)."""
            step = step or nxt
            px = start(name, tree)
            S = f"sess-{name}"
            data = px.data
            out = {"state": [], "wires": [], "w_pending": []}
            H0 = lead + [START] + run_pages(0, 20, res)
            tp.send(px.port, payload(H0), session=S)
            ready0 = rc_log(name, "Compression ready")
            out["c0"] = curate(px, H0, S) if lead else True
            if lead:
                tp.wait_until(lambda: rc_log(name, "Compression ready") > ready0, timeout=30)
            H1 = H0 + run_pages(20, 40, res)
            ready1, carried0 = rc_log(name, "Compression ready"), rc_log(name, "carried 1 tool_use block(s) into the ack")
            out["c1"] = curate(px, H1, S)
            out["c1_ready"] = tp.wait_until(lambda: rc_log(name, "Compression ready") > ready1, timeout=30)
            out["carried"] = rc_log(name, "carried 1 tool_use block(s) into the ack") - carried0
            H2 = H1 + (tail if tail is not None else
                       [{"role": "assistant", "content": [{"type": "text", "text": "the task is done"}]},
                        {"role": "user", "content": "next rc"}])
            w0 = len(rec.got)
            tp.send(px.port, payload(H2), session=S)           # promotes C1: its ack carries a tool_use
            w2 = rec.last["messages"]
            ack = w2[1].get("content") if len(w2) > 1 else None
            out["p_ids"] = [b.get("id") for b in ack if isinstance(b, dict) and b.get("type") == "tool_use"] \
                if isinstance(ack, list) else []
            out["promoted_with_beacon"] = rc_in_prefix(w2)
            out["state_before"] = state_text(data).count(BEACON)
            _rc, oid = queue(tree, data, "add", "private", "--grep", "PRIVSEL")
            out["oid"] = oid
            if fixed:
                (data / "SLOW").write_text("1", encoding="utf-8")   # hold the forced re-curation in flight
            H3 = step(H2, "1")
            ready3 = rc_log(name, "Compression ready")
            FLAG["tok"] = tok
            try:
                tp.send(px.port, payload(H3), session=S)       # consumes the op; the late private applies
            finally:
                FLAG["tok"] = None
            out["w_pending"].append((rec.last["messages"], H3))
            out["held"] = tp.wait_until(lambda: (data / "IN_PRODUCE").exists(), timeout=(20 if fixed else 3))
            H4 = step(H3, "2")
            tp.send(px.port, payload(H4), session=S)           # still pending: in the window
            out["w_pending"].append((rec.last["messages"], H4))
            out["state"].append(state_text(data).count(BEACON))
            out["receipts1"] = [x for x in receipts(data) if x.get("op_id") == oid]
            out["health_pending"] = tp.health(px.port)
            if (data / "SLOW").exists():
                (data / "SLOW").unlink()
            out["landed"] = tp.wait_until(lambda: rc_log(name, "Compression ready") > ready3,
                                          timeout=(30 if fixed else 3))
            time.sleep(0.3)
            h = H4
            for i in range(3, 6):                              # the first one promotes the re-curation
                h = step(h, str(i))
                tp.send(px.port, payload(h), session=S)
                out["wires"].append(rec.last["messages"])
                out["state"].append(state_text(data).count(BEACON))
            out["state_end"] = state_text(data)
            out["receipts"] = [x for x in receipts(data) if x.get("op_id") == oid]
            out["health"] = tp.health(px.port)
            out["forced_rows"] = len(rc_gates(data, "private-recurate: forced re-curation"))
            out["pairs"] = [rc_pairs_ok(g["messages"]) for g in rec.got[w0:]]
            out["leaks"] = leaks(data, BEACON, False)
            px.stop()
            return out

        LEAD = plain(4, "rc")
        tree_rh, prob_rh = tp.plant_tree(root, "plant-rc-hold", {"proxy/curation.py": [HOLD]})
        r = rc_run("rc-fix", tree_rh, LEAD, 300)
        check("setup: the hold planted; the first curation cut before the run, the second could only repair "
              "inside it and carried a tool_use (its input holds the beacon) into the ack, and that curation "
              "was PROMOTED (the beacon is in the injected ack and in proxy-state.json) before the private tag",
              not prob_rh and r["c0"] and r["c1"] and r["c1_ready"] and r["carried"] >= 1 and len(r["p_ids"]) == 1
              and r["promoted_with_beacon"] and r["state_before"] >= 1,
              (prob_rh, r.get("c0"), r.get("c1"), r.get("carried"), r.get("p_ids"), r.get("promoted_with_beacon")))
        rc1 = r["receipts1"]
        app = [x for x in rc1 if x.get("outcome") == "applied" and x.get("applied_ts")]
        check("the op's receipt states the window exactly: \"private from <applied_ts>; prefix dropped until the "
              "re-curation lands\"",
              len(app) == 1 and app[0].get("recurate") == RDROP.format(ts=app[0]["applied_ts"]), rc1)
        pend_raw = [w == hist for (w, hist) in r["w_pending"]]
        check("while the re-curation is pending (held in flight, 2 requests) the RAW history is forwarded: no "
              "injected prefix, the body is the client's own messages, the stored ack is not resent",
              r["held"] and pend_raw == [True, True] and not any(rc_in_prefix(w) for (w, _h) in r["w_pending"]),
              (r["held"], pend_raw))
        w = r["wires"][0] if r["wires"] else []
        tail_ids = [b.get("id") for m in w[2:] if isinstance(m.get("content"), list) for b in m["content"]
                    if isinstance(b, dict) and b.get("type") == "tool_use"]
        check("the forced re-curation lands where normal planning cuts (no cap of its own, review F3; here under "
              "target: the first legal cut forward): the next body carries a curated prefix whose ack carries no "
              "tool_use, and the private tool_use is in the kept tail (verbatim, the mind's own history)",
              r["landed"] and bool(summary_of(w)) and isinstance(w[1].get("content"), str)
              and r["p_ids"] and r["p_ids"][0] in tail_ids,
              (r["landed"], bool(summary_of(w)), w[1].get("content") if len(w) > 1 else None,
               w[2] if len(w) > 2 else None))
        # In the window the stored ack is still on disk (never edited; the drop keeps it off the
        # wire): proxy-state.json holds it until the landing removes that prefix, then never again.
        check("after it lands the beacon is in no injected prefix (3 requests) and not in proxy-state.json (every "
              "sample after the landing; in the window the unedited stored ack is still on disk, off the wire), in "
              "no file under FERRY_DATA but archive records' content; every wire body's tool pairs are valid",
              not any(rc_in_prefix(x) for x in r["wires"]) and len(r["state"]) == 4 and r["state"][0] >= 1
              and all(n == 0 for n in r["state"][1:])
              and BEACON not in r["state_end"] and not r["leaks"] and r["pairs"] and all(r["pairs"]),
              (r["state"], r["leaks"][:2], r["pairs"]))
        landed_r = [x for x in r["receipts"] if str(x.get("recurate", "")).startswith("re-curation landed (done ")]
        hl = r["health"].get("tags") or {}
        RSCOPE = ("global: one window for the proxy; ids = the union of the private tool_use ids seen in "
                  "matched acks; drop/keep is decided per request on its matched prefix; closes when no "
                  "stored prefix carries any private tool_use")
        check("F7: the pending window says what it is: /health.tags.recurate.scope names ONE global window (the "
              "union of the private ids seen in matched acks; drop/keep per request), while it is pending",
              ((r["health_pending"].get("tags") or {}).get("recurate") or {}).get("scope") == RSCOPE,
              ((r["health_pending"].get("tags") or {}).get("recurate")))
        check("a receipt says the re-curation landed (1 stored prefix removed, never edited); /health.tags.recurate "
              "is closed",
              len(landed_r) == 1 and landed_r[0].get("stored_prefixes_removed") == 1 and hl.get("recurate") is None,
              (landed_r, hl.get("recurate")))
        check("the forced re-curation counted toward the starvation counter: /health.tags.discards 1 while pending "
              "and after it landed (its own promotion does not reset it), one forced row, no starvation alarm",
              ((r["health_pending"].get("tags") or {}).get("discards") == 1 and hl.get("discards") == 1
               and r["forced_rows"] == 1
               and (r["health"].get("alarm") or {}).get("kind") != "private-discard-starvation"),
              ((r["health_pending"].get("tags") or {}).get("discards"), hl.get("discards"), r["forced_rows"]))

        # ---- the guard: raw > trigger x 1.2 -> the prefix is kept, said so ----
        rg_ = rc_run("rc-guard", tree_rh, LEAD, 1300)
        rcg = [x for x in rg_["receipts1"] if x.get("outcome") == "applied" and x.get("applied_ts")]
        raw_toks = len(json.dumps(payload(rg_["w_pending"][0][1]))) // 4 if rg_["w_pending"] else 0
        check(f"GUARD setup: the same case with a raw body of ~{raw_toks} tokens (chars/4) > trigger {TRIG} x 1.2, "
              f"and the curation promoted with the beacon in its ack",
              raw_toks > TRIG * 1.2 and rg_["carried"] >= 1 and rg_["promoted_with_beacon"], (raw_toks, rg_["carried"]))
        check("GUARD: the prefix is KEPT while pending (both bodies carry the injected prefix) and the receipt says "
              "so, exactly: \"pending re-curation; the stored ack still carries it until the next curation lands "
              "(at most one cycle + landing timeout)\"",
              len(rcg) == 1 and rcg[0].get("recurate") == RKEPT and "trigger" in str(rcg[0].get("prefix_kept"))
              and all(bool(summary_of(w_)) for (w_, _h) in rg_["w_pending"]), (rcg, [bool(summary_of(w_)) for (w_, _h)
                                                                                  in rg_["w_pending"]]))
        check("GUARD: ... and when the re-curation lands, the beacon is in no injected prefix and not in "
              "proxy-state.json",
              rg_["landed"] and not any(rc_in_prefix(x) for x in rg_["wires"]) and BEACON not in rg_["state_end"]
              and rg_["pairs"] and all(rg_["pairs"]), (rg_["landed"], rg_["pairs"]))

        # ---- the floor (review F3): the reviewer's fixture now LANDS ----
        # A run from the first page; a legal intact cut exists AFTER the run (the plain user turn
        # that closes it). With the cap gone the forced re-curation takes it: not impossible.
        rl = rc_run("rc-floor", tree_rh, [], 300)
        hl_ = rl["health"]
        landed_l = [x for x in rl["receipts"] if str(x.get("recurate", "")).startswith("re-curation landed (done ")]
        check("FLOOR setup (the reviewer's fixture): a run from the first page, its tool_use carried into the "
              "promoted ack", rl["c1"] and rl["carried"] >= 1 and rl["promoted_with_beacon"], (rl["c1"], rl["carried"]))
        check("FLOOR (review F3): a legal cut carrying no private tool_use exists after the run -> the forced "
              "re-curation LANDS: no private-recurate-impossible alarm, a landed receipt, the window closed, the "
              "beacon in no injected prefix and not in proxy-state.json",
              rl["landed"] and (hl_.get("alarm") or {}).get("kind") != "private-recurate-impossible"
              and len(landed_l) == 1 and (hl_.get("tags") or {}).get("recurate") is None
              and not any(rc_in_prefix(x) for x in rl["wires"]) and BEACON not in rl["state_end"],
              (rl["landed"], hl_.get("alarm"), landed_l, (hl_.get("tags") or {}).get("recurate")))
        tree_f3, sha_f3 = tp.history_tree_before(root, "rc-f3-before", "_first_clean_cut", "proxy/compressor.py")
        pf3 = apply_plant(tree_f3, "proxy/curation.py", *HOLD) if tree_f3 else sha_f3
        rlc = rc_run("rc-floor-ctl", tree_f3, [], 300) if tree_f3 and not pf3 else None
        check(f"CONTROL from HISTORY (must FAIL F3): the tree before the F3 fix ({str(sha_f3)[:10]}, git log -S) caps "
              f"the cut before the private turn: on the same fixture it raises private-recurate-impossible and "
              f"never lands",
              rlc is not None and (rlc["health"].get("alarm") or {}).get("kind") == "private-recurate-impossible"
              and not any(str(x.get("recurate", "")).startswith("re-curation landed") for x in rlc["receipts"]),
              (pf3, None if rlc is None else (rlc["health"].get("alarm"), [x.get("recurate") for x in rlc["receipts"]])))

        # ---- IMPOSSIBLE (review F3): no legal cut anywhere carries no private tool_use ----
        # A private tag lands on whole CLOSED groups, and a closed group ends with an assistant turn
        # with no tool_use: the plain user turn after it is an intact cut, so planning repairs
        # inside a private group only when it starts the history AND the only plain user turn
        # after it is the current event (a cut must keep more than the last message). That is this
        # fixture: the run from the first page closes on the op's own request ("r 1", "next 1"),
        # and the stub reports 9000 input tokens for it (over target: the plan cuts inside the run).
        # Every legal cut is then a repair carrying a private tool_use -> impossible.
        IMP = dict(tail=run_pages(40, 41, 300), tok=9000)
        rf = rc_run("rc-impossible", tree_rh, [], 300, **IMP)
        hf = rf["health"]
        rec_f = (hf.get("tags") or {}).get("recurate") or {}
        imp = [x for x in rf["receipts"] if str(x.get("recurate", "")).startswith("impossible: ")]
        check("IMPOSSIBLE setup: an unbroken private run from the first page, its tool_use carried into the promoted "
              "ack", rf["c1"] and rf["carried"] >= 1 and rf["promoted_with_beacon"], (rf["c1"], rf["carried"]))
        check("IMPOSSIBLE: alarm private-recurate-impossible (still up after four 200s), a receipt says impossible "
              "and not retried",
              (hf.get("alarm") or {}).get("kind") == "private-recurate-impossible" and len(imp) == 1,
              (hf.get("alarm"), imp))
        check("IMPOSSIBLE: no retry loop: one forced attempt over five more requests (attempts 1, one forced row, "
              "discards 1), and the raw history is still forwarded (no injected prefix carries the beacon)",
              rec_f.get("attempts") == 1 and rec_f.get("impossible") is True and rf["forced_rows"] == 1
              and (hf.get("tags") or {}).get("discards") == 1
              and not any(rc_in_prefix(x) for x in rf["wires"]) and all(w_ == h_ for (w_, h_) in rf["w_pending"]),
              (rec_f, rf["forced_rows"], (hf.get("tags") or {}).get("discards")))

        # ---- planted controls: each piece removed in a COPY of the tree ----
        tree_ng_, prob = tp.plant_tree(root, "plant-rc-noguard", {"proxy/curation.py": [HOLD], "proxy/ferry_tags.py": [(
            "        if tok and isinstance(raw_bytes, int) and raw_bytes // 4 > tok:",
            "        if False and tok and isinstance(raw_bytes, int) and raw_bytes // 4 > tok:")]})  # PLANTED: no guard
        rgn = rc_run("rc-noguard", tree_ng_, LEAD, 1300)
        rcgn = [x for x in rgn["receipts1"] if x.get("outcome") == "applied" and x.get("applied_ts")]
        check("CONTROL (must FAIL GUARD): the size guard planted out -> the oversized raw body is forwarded (no "
              "prefix) and the receipt claims the dropped window",
              not prob and rcgn and rcgn[0].get("recurate") != RKEPT
              and not any(bool(summary_of(w_)) for (w_, _h) in rgn["w_pending"]), (prob, rcgn))
        tree_nc_, prob = tp.plant_tree(root, "plant-rc-nocount", {"proxy/curation.py": [HOLD], "proxy/ferry_tags.py": [(
            "            self._discards += 1\n            n = self._discards\n            self._dirty = True\n",
            "            n = self._discards  # PLANTED: not counted\n            self._dirty = True\n")]})
        rnc = rc_run("rc-nocount", tree_nc_, LEAD, 300)
        check("CONTROL (must FAIL the counter claim): the forced re-curation not counted -> /health.tags.discards 0",
              not prob and rnc["landed"] and ((rnc["health"].get("tags") or {}).get("discards") or 0) == 0,
              (prob, (rnc["health"].get("tags") or {}).get("discards")))
        tree_ni_, prob = tp.plant_tree(root, "plant-rc-noimp", {"proxy/curation.py": [HOLD], "proxy/server.py": [(
            '                _imp = res.recurate_impossible\n',
            '                _imp = False  # PLANTED: impossibility not reported\n')]})
        rni = rc_run("rc-noimp", tree_ni_, [], 300, **IMP)
        rec_ni = ((rni["health"].get("tags") or {}).get("recurate") or {})
        check("CONTROL (must FAIL IMPOSSIBLE): impossibility not reported -> no private-recurate-impossible alarm and the "
              "re-curation is forced again (a second forced row: nothing marks it impossible)",
              not prob and (rni["health"].get("alarm") or {}).get("kind") != "private-recurate-impossible"
              and rni["forced_rows"] > 1, (prob, rec_ni, rni["forced_rows"]))

        # ---- the case that DEPENDS on the privacy mechanism (review F3) ----
        # On the raw history the private cut can only bite where planning repairs inside a private
        # group, i.e. the IMPOSSIBLE shape above (in the LEAD case an intact cut precedes the run,
        # and the plan never repairs there). Planted out there -- with the promotion gate behind it,
        # the second line of defence that would hide what this measures -- the forced re-curation
        # repairs inside the private run and the beacon lands in a stored prefix.
        tree_np_, prob = tp.plant_tree(root, "plant-rc-noprivcut", {
            "proxy/curation.py": [HOLD],
            "proxy/compressor.py": [(
                '        if private and CURATION_MODE == "ferry" and (private.get("all") or private.get("idx")):\n'
                '            keep_from_idx = self._private_cut(',
                '        if False:  # PLANTED: no private cut\n'
                '            keep_from_idx = self._private_cut(')],
            "proxy/ferry_tags.py": [("                hit_a = [t for t in ack if t in tids]\n",
                                     "                hit_a = []  # PLANTED: no ack gate\n")]})
        rmp = rc_run("rc-noprivcut", tree_np_, [], 300, **IMP)
        check("CONTROL (must FAIL IMPOSSIBLE; the privacy mechanism): the private cut (and the promotion gate behind "
              "it) planted out -> the forced re-curation repairs inside the private run and lands: no impossible "
              "alarm, and the beacon is in a stored prefix (proxy-state.json)",
              not prob and rmp["landed"] and (rmp["health"].get("alarm") or {}).get("kind") != "private-recurate-impossible"
              and BEACON in rmp["state_end"], (prob, rmp["landed"], rmp["health"].get("alarm")))

        # ---- the control, from HISTORY: the tree before this fix ----
        tree_b, sha_b = tp.history_tree_before(root, "rc-before", "RECURATE_DROPPED", "proxy/ferry_tags.py")
        pb = apply_plant(tree_b, "proxy/curation.py", *HOLD) if tree_b else sha_b
        rb = rc_run("rc-before", tree_b, LEAD, 300, fixed=False) if tree_b and not pb else None
        check(f"CONTROL (must FAIL the claim): the pre-fix tree ({str(sha_b)[:10]}, the parent of the commit that "
              f"brought RECURATE_DROPPED in) resends the beacon in the stored ack after the late private (the "
              f"injected prefix carries it, and proxy-state.json still holds it)",
              rb is not None and rb["carried"] >= 1 and rb["promoted_with_beacon"]
              and all(rc_in_prefix(w_) for (w_, _h) in rb["w_pending"]) and BEACON in rb["state_end"],
              (pb, None if rb is None else ([rc_in_prefix(w_) for (w_, _h) in rb["w_pending"]],
                                            BEACON in rb["state_end"])))

        # ---- review F1: F13 never resends a matched prefix whose ack carries a private tool_use ----
        def rc_promoted(name, tree, lead, res, block=None, pl=payload, pre=None, env=None):
            """The recurate setup up to C1 PROMOTED with the beacon-bearing tool_use in its ack.
            `pre(px, S, H0)`: run after the first request (e.g. tag a working set). -> (px, S, H2)
            or (px, S, None) when the setup did not come up."""
            px = start(name, tree, block=block, env=env)
            S = f"sess-{name}"
            H0 = lead + [START] + run_pages(0, 20, res)
            tp.send(px.port, pl(H0), session=S)
            if pre is not None:
                pre(px, S, H0)
            ready0 = rc_log(name, "Compression ready")
            if lead:
                FLAG["over"] = True
                try:
                    b0 = n_curations(px.data)
                    tp.send(px.port, pl(H0), session=S)
                    tp.wait_until(lambda: n_curations(px.data) > b0, timeout=60)
                finally:
                    FLAG["over"] = False
                tp.wait_until(lambda: rc_log(name, "Compression ready") > ready0, timeout=30)
            H1 = H0 + run_pages(20, 40, res)
            ready1 = rc_log(name, "Compression ready")
            FLAG["over"] = True
            try:
                b1 = n_curations(px.data)
                tp.send(px.port, pl(H1), session=S)
                tp.wait_until(lambda: n_curations(px.data) > b1, timeout=60)
            finally:
                FLAG["over"] = False
            tp.wait_until(lambda: rc_log(name, "Compression ready") > ready1, timeout=30)
            H2 = H1 + [{"role": "assistant", "content": [{"type": "text", "text": "the task is done"}]},
                       {"role": "user", "content": "next rc"}]
            tp.send(px.port, pl(H2), session=S)
            return px, S, (H2 if rc_in_prefix(rec.last["messages"]) else None)

        BIG400 = json.dumps({"type": "error", "error": {"type": "invalid_request_error",
                             "message": "prompt is too long: 250000 tokens > 200000 maximum"}}).encode()
        ODD400 = json.dumps({"type": "error", "error": {"type": "invalid_request_error",
                             "message": "messages: synthetic malformed request"}}).encode()

        def rc_f13(name, tree, statuses, minimal=False):
            """C1 promoted; the late private op; the very next request answered by `statuses`
            (400s): -> every body the stub received for that request (and the next one)."""
            if minimal:
                import _tags_min as TM                       # the stage-4 keepalive rule, minimal
                blk = dict(BLOCK, rules=[TM.KEEP, TM.HB], set_op_max_per_window=50)
                pl = TM.fx.payload
                lead = TM.GUIDE + LEAD

                def pre(px, S, H0):
                    queue(tree, px.data, "add", "for:heartbeat", "--grep", "PILOTS-GUIDE")
                    tp.send(px.port, pl(H0), session=S)
            else:
                blk, pl, lead, pre = None, payload, LEAD, None
            px, S, H2 = rc_promoted(name, tree, lead, 300, block=blk, pl=pl, pre=pre)
            out = {"setup": H2 is not None}
            if H2 is None:
                px.stop()
                return out
            _rc, out["oid"] = queue(tree, px.data, "add", "private", "--grep", "PRIVSEL")
            H3 = H2 + [{"role": "assistant", "content": [{"type": "text", "text": "r 1"}]},
                       (TM.u(TM.KA) if minimal else {"role": "user", "content": "next 1"})]
            g0 = len(rec.got)
            rec.statuses.extend(statuses)
            try:
                tp.send(px.port, pl(H3), session=S)
            except Exception as e:                           # a 400 relayed to the client is allowed
                out["client_error"] = type(e).__name__
            del rec.statuses[:]
            time.sleep(0.5)
            H4 = nxt(H3, "2")
            try:
                tp.send(px.port, pl(H4), session=S)
            except Exception as e:
                out["client_error2"] = type(e).__name__
            out["bodies"] = [g["messages"] for g in rec.got[g0:] if "count_tokens" not in g["path"]]
            out["first_raw"] = bool(out["bodies"]) and out["bodies"][0] == json.loads(json.dumps(H3))
            out["first_min"] = (minimal and bool(out["bodies"])
                                and out["bodies"][0][0] == json.loads(json.dumps(TM.GUIDE[0])))
            out["state_end"] = state_text(px.data)
            px.stop()
            return out

        def no_beacon_prefix(o):
            return o.get("setup") and len(o.get("bodies") or []) >= 2 and not any(rc_in_prefix(b) for b in o["bodies"])

        f_big = rc_f13("rc-f13-size", tree_rh, [(400, BIG400)])
        check("F1: a size-400 right after the op: the raw history 400'd and F13 ran; the beacon is in NO injected "
              "prefix of any body the stub received (F13 did not resend the stored ack; it curated instead)",
              f_big.get("first_raw") and no_beacon_prefix(f_big),
              (f_big.get("setup"), f_big.get("first_raw"), [rc_in_prefix(b) for b in f_big.get("bodies") or []]))
        f_odd = rc_f13("rc-f13-odd", tree_rh, [(400, ODD400)])
        check("F1: a NON-size 400 right after the op: the beacon is in no injected prefix of any body",
              f_odd.get("first_raw") and no_beacon_prefix(f_odd),
              (f_odd.get("setup"), f_odd.get("first_raw"), [rc_in_prefix(b) for b in f_odd.get("bodies") or []]))
        f_min = rc_f13("rc-f13-min", tree_rh, [(400, ODD400), (400, BIG400)], minimal=True)
        check("F1: the MINIMAL path: the minimal body 400'd, its raw retry 400'd, F13 ran; the beacon is in no "
              "injected prefix of any body",
              f_min.get("first_min") and len(f_min.get("bodies") or []) >= 3 and no_beacon_prefix(f_min),
              (f_min.get("setup"), f_min.get("first_min"), [rc_in_prefix(b) for b in f_min.get("bodies") or []]))
        tree_f1, sha_f1 = tp.history_tree_before(root, "rc-f13-before", "F13 will not resend the matched prefix",
                                                 "proxy/server.py")
        pf1 = apply_plant(tree_f1, "proxy/curation.py", *HOLD) if tree_f1 else sha_f1
        for _nm, _st, _mn in (("size", [(400, BIG400)], False), ("odd", [(400, ODD400)], False),
                              ("min", [(400, ODD400), (400, BIG400)], True)):
            fb = rc_f13(f"rc-f13-ctl-{_nm}", tree_f1, _st, minimal=_mn) if tree_f1 and not pf1 else {}
            check(f"CONTROL from HISTORY (must FAIL F1, {_nm}): the tree before the F1 fix ({str(sha_f1)[:10]}, the "
                  f"parent of the commit git log -S names) resends the stored ack on F13's retry (the beacon in an "
                  f"injected prefix)",
                  bool(fb.get("setup")) and any(rc_in_prefix(b) for b in fb.get("bodies") or []),
                  (pf1, fb.get("setup"), [rc_in_prefix(b) for b in fb.get("bodies") or []]))

        # ---- review F2: the guard measures the provider window when Ferry knows it ----
        def rc_op(name, tree, env=None):
            """C1 promoted; the late private op consumed on H3. -> the op request's body and receipt."""
            px, S, H2 = rc_promoted(name, tree, LEAD, 300, env=env)
            out = {"setup": H2 is not None}
            if H2 is not None:
                _rc, oid = queue(tree, px.data, "add", "private", "--grep", "PRIVSEL")
                H3 = nxt(H2, "1")
                tp.send(px.port, payload(H3), session=S)
                out["body"] = rec.last["messages"]
                out["raw"] = out["body"] == json.loads(json.dumps(H3))
                out["raw_toks"] = len(json.dumps(payload(H3))) // 4
                out["receipt"] = ([x for x in receipts(px.data) if x.get("op_id") == oid
                                   and x.get("outcome") == "applied" and x.get("applied_ts")] or [{}])[0]
                out["health_recurate"] = (tp.health(px.port).get("tags") or {}).get("recurate")
            px.stop()
            return out

        WIN = {"FERRY_WINDOW": "6000"}
        o_w = rc_op("rc-f2-win", tree_rh, WIN)
        rw = o_w.get("receipt") or {}
        check(f"F2: FERRY_WINDOW=6000 (x 0.9 = 5400 < trigger {TRIG} x 1.2): a raw body of ~{o_w.get('raw_toks')} "
              f"tokens (between the two) is measured against the WINDOW -> the prefix is KEPT, the receipt says the "
              f"kept window and names the ruler (min(trigger x 1.2, window x 0.9) = 5400, the window)",
              o_w.get("setup") and 5400 < (o_w.get("raw_toks") or 0) <= TRIG * 1.2 and not o_w.get("raw")
              and bool(summary_of(o_w.get("body") or [])) and rw.get("recurate") == RKEPT
              and "window 6000 x 0.9" in str(rw.get("guard_ruler")) and "= 5400 tokens" in str(rw.get("guard_ruler"))
              and "window" in str(rw.get("prefix_kept")), (o_w.get("raw_toks"), o_w.get("raw"), rw))
        o_n = rc_op("rc-f2-nowin", tree_rh)
        rn = o_n.get("receipt") or {}
        check("F2: no FERRY_WINDOW: the same body is measured against trigger x 1.2 -> dropped (raw forwarded), the "
              "receipt names that ruler and says the window is not known",
              o_n.get("setup") and o_n.get("raw") and str(rn.get("recurate", "")).startswith("private from ")
              and "trigger 10000 x 1.2 = 12000 tokens" in str(rn.get("guard_ruler"))
              and "not known" in str(rn.get("guard_ruler")), (o_n.get("raw"), rn))
        tree_f2, sha_f2 = tp.history_tree_before(root, "rc-f2-before", "RECURATE_WINDOW_FACTOR", "proxy/ferry_tags.py")
        pf2 = apply_plant(tree_f2, "proxy/curation.py", *HOLD) if tree_f2 else sha_f2
        o_c = rc_op("rc-f2-ctl", tree_f2, WIN) if tree_f2 and not pf2 else {}
        check(f"CONTROL from HISTORY (must FAIL F2): the tree before the F2 fix ({str(sha_f2)[:10]}) measures the "
              f"trigger only: with FERRY_WINDOW=6000 the ~{o_c.get('raw_toks')}-token raw body (above the window x 0.9) "
              f"is forwarded raw, and the receipt claims the dropped window",
              o_c.get("setup") and o_c.get("raw")
              and str((o_c.get("receipt") or {}).get("recurate", "")).startswith("private from "),
              (pf2, o_c.get("setup"), o_c.get("raw"), o_c.get("receipt")))

        # ---- review F4 (and F6): kill -9 mid-window, then a SUBAGENT request first ----
        import signal as _signal

        def rc_kill(name, tree):
            """C1 promoted; the op; the forced re-curation held in flight; kill -9; a restart; four
            SUBAGENT requests first, then main's next ones. -> evidence."""
            px, S, H2 = rc_promoted(name, tree, LEAD, 300)
            out = {"setup": H2 is not None}
            if H2 is None:
                px.stop()
                return out
            data = px.data
            _rc, oid = queue(tree, data, "add", "private", "--grep", "PRIVSEL")
            (data / "SLOW").write_text("1", encoding="utf-8")
            H3 = nxt(H2, "1")
            tp.send(px.port, payload(H3), session=S)
            out["held"] = tp.wait_until(lambda: (data / "IN_PRODUCE").exists(), timeout=20)
            hk = tp.health(px.port).get("tags") or {}
            out["before_kill"] = (hk.get("discards"), (hk.get("recurate") or {}).get("attempts"))
            px.proc.send_signal(_signal.SIGKILL)
            px.proc.wait()
            for f in ("SLOW", "IN_PRODUCE"):
                if (data / f).exists():
                    (data / f).unlink()
            nb = name + "-b"
            px2 = start(nb, tree, data=data)
            hr = tp.health(px2.port).get("tags") or {}
            out["after_restart"] = (hr.get("discards"), (hr.get("recurate") or {}).get("attempts"))
            out["state_restart"] = BEACON in state_text(data)
            sub, subh = plain(5, "sub"), {"x-claude-code-agent-id": "agent-sub-1"}
            for i in range(4):                                 # the subagent comes first
                hs = sub + [{"role": "user", "content": f"sub {i}"}]
                sub = hs + [{"role": "assistant", "content": [{"type": "text", "text": f"sa {i}"}]}]
                tp.send(px2.port, payload(hs), session=S, extra_headers=subh)
            time.sleep(1.5)
            out["sub_forced"] = rc_log(nb, "private-recurate: forcing a re-curation")
            out["sub_refused"] = rc_log(nb, "private-recurate: not started on this request")
            out["sub_landed"] = [x for x in receipts(data) if x.get("op_id") == oid
                                 and str(x.get("recurate", "")).startswith("re-curation landed")]
            out["sub_state"] = BEACON in state_text(data)       # main's prefix C1 still stored
            out["sub_open"] = (tp.health(px2.port).get("tags") or {}).get("recurate") is not None
            ready = rc_log(nb, "Compression ready")
            H4 = nxt(H3, "2")
            tp.send(px2.port, payload(H4), session=S)           # main: its matched prefix carries it
            out["main_raw"] = rec.last["messages"] == json.loads(json.dumps(H4))
            out["main_landed"] = tp.wait_until(lambda: rc_log(nb, "Compression ready") > ready, timeout=30)
            time.sleep(0.3)
            H5 = nxt(H4, "3")
            tp.send(px2.port, payload(H5), session=S)
            out["w5"] = rec.last["messages"]
            out["landed"] = [x for x in receipts(data) if x.get("op_id") == oid
                             and str(x.get("recurate", "")).startswith("re-curation landed")]
            out["state_end"] = state_text(data)
            out["main_forced"] = rc_log(nb, "private-recurate: forcing a re-curation") - out["sub_forced"]
            px2.stop()
            return out

        k = rc_kill("rc-kill", tree_rh)
        check("F4 setup: the forced re-curation was held in flight and the proxy killed -9; after the restart the "
              "window is still open and main's stored prefix (its ack carries the beacon) is still stored",
              k.get("setup") and k.get("held") and k.get("state_restart"), (k.get("setup"), k.get("held")))
        check("F4: four SUBAGENT requests first: no forced re-curation starts (each one refused, logged), none "
              "lands, the window stays open and main's prefix is not removed",
              k.get("sub_forced") == 0 and (k.get("sub_refused") or 0) >= 1 and not k.get("sub_landed")
              and k.get("sub_state") and k.get("sub_open"),
              (k.get("sub_forced"), k.get("sub_refused"), k.get("sub_landed"), k.get("sub_state"), k.get("sub_open")))
        check("F4: main's next request (its matched prefix carries the private tool_use) ships raw and starts the "
              "forced re-curation; it lands: a landed receipt, the beacon in no injected prefix and not in "
              "proxy-state.json",
              k.get("main_raw") and k.get("main_forced") == 1 and k.get("main_landed") and len(k.get("landed") or []) == 1
              and not rc_in_prefix(k.get("w5") or []) and BEACON not in (k.get("state_end") or BEACON),
              (k.get("main_raw"), k.get("main_forced"), k.get("main_landed"), k.get("landed")))
        tree_f4, sha_f4 = tp.history_tree_before(root, "rc-f4-before", "it waits for the stream that carries it",
                                                 "proxy/server.py")
        pf4 = apply_plant(tree_f4, "proxy/curation.py", *HOLD) if tree_f4 else sha_f4
        kc = rc_kill("rc-kill-ctl", tree_f4) if tree_f4 and not pf4 else {}
        check(f"CONTROL from HISTORY (must FAIL F4): the tree before the F4 fix ({str(sha_f4)[:10]}) starts the forced "
              f"re-curation on the SUBAGENT's history",
              kc.get("setup") and (kc.get("sub_forced") or 0) >= 1, (pf4, kc.get("setup"), kc.get("sub_forced")))

        # ---- review F5: a dead older prefix forces nothing; it is removed at op time ----
        RCLEAN = ("the matched prefix was clean (its ack carries no private tool_use): it is sent; no "
                  "re-curation forced")

        def rc_dead(name, tree):
            """C1 promoted (its ack carries the beacon); a newer CLEAN curation C2 promoted and
            matched; then the late private op. -> evidence."""
            px, S, H2 = rc_promoted(name, tree, LEAD, 300)
            out = {"setup": H2 is not None}
            if H2 is None:
                px.stop()
                return out
            data = px.data
            Hc = H2 + [{"role": "assistant", "content": [{"type": "text", "text": "ok next"}]}] + plain(12, "post") \
                + [{"role": "user", "content": "more"}]
            ready = rc_log(name, "Compression ready")
            out["c2"] = curate(px, Hc, S) and tp.wait_until(lambda: rc_log(name, "Compression ready") > ready, 30)
            Hd = nxt(Hc, "c2")
            tp.send(px.port, payload(Hd), session=S)           # promotes C2 (the newer, furthest match)
            wd = rec.last["messages"]
            out["c2_clean"] = bool(summary_of(wd)) and not rc_in_prefix(wd) and isinstance(wd[1].get("content"), str)
            out["state_c1"] = BEACON in state_text(data)        # the dead C1 is still stored
            _rc, oid = queue(tree, data, "add", "private", "--grep", "PRIVSEL")
            He = nxt(Hd, "e")
            tp.send(px.port, payload(He), session=S)           # consumes the op
            out["we"] = rec.last["messages"]
            out["state_op"] = BEACON in state_text(data)
            time.sleep(1.5)
            Hf = nxt(He, "f")
            tp.send(px.port, payload(Hf), session=S)
            out["wf"] = rec.last["messages"]
            out["forced"] = rc_log(name, "private-recurate: forcing a re-curation")
            out["receipt"] = ([x for x in receipts(data) if x.get("op_id") == oid
                               and x.get("outcome") == "applied" and x.get("applied_ts")] or [{}])[0]
            out["open"] = (tp.health(px.port).get("tags") or {}).get("recurate")
            px.stop()
            return out

        dd = rc_dead("rc-dead", tree_rh)
        rd = dd.get("receipt") or {}
        check("F5 setup: C1 (its ack carries the beacon) promoted, then a newer clean curation C2 promoted and "
              "matched; C1 still stored", dd.get("setup") and dd.get("c2") and dd.get("c2_clean") and dd.get("state_c1"),
              (dd.get("setup"), dd.get("c2"), dd.get("c2_clean"), dd.get("state_c1")))
        check("F5: the late private with C2 the match: no re-curation forced, no window opened, C1 removed at op "
              "time (the beacon leaves proxy-state.json), the receipt says the matched prefix was clean and was "
              "sent (C2's prefix on the op's own request and the next)",
              dd.get("forced") == 0 and dd.get("open") is None and not dd.get("state_op")
              and rd.get("recurate") == RCLEAN and rd.get("stored_prefixes_removed") == 1
              and bool(summary_of(dd.get("we") or [])) and not rc_in_prefix(dd.get("we") or [])
              and bool(summary_of(dd.get("wf") or [])) and not rc_in_prefix(dd.get("wf") or []),
              (dd.get("forced"), dd.get("open"), dd.get("state_op"), rd.get("recurate"), rd.get("stored_prefixes_removed")))
        tree_f5, sha_f5 = tp.history_tree_before(root, "rc-f5-before", "RECURATE_CLEAN", "proxy/ferry_tags.py")
        pf5 = apply_plant(tree_f5, "proxy/curation.py", *HOLD) if tree_f5 else sha_f5
        dc = rc_dead("rc-dead-ctl", tree_f5) if tree_f5 and not pf5 else {}
        rdc = dc.get("receipt") or {}
        check(f"CONTROL from HISTORY (must FAIL F5): the tree before the F5 fix ({str(sha_f5)[:10]}) opens the window "
              f"on the dead C1: the receipt claims the prefix was dropped while C2's prefix was sent, C1 stays in "
              f"proxy-state.json",
              dc.get("setup") and str(rdc.get("recurate", "")).startswith("private from ")
              and bool(summary_of(dc.get("we") or [])) and dc.get("state_op"),
              (pf5, dc.get("setup"), rdc.get("recurate"), dc.get("state_op"), dc.get("forced")))

        # ---- review F6: the forced-attempt count and the strike counter survive a crash ----
        check("F6: kill -9 with the forced re-curation in flight (discards 1, attempts 1): after the restart "
              "/health.tags.discards is still 1 and the window's attempts still 1 (both persisted in tags.json, "
              "so a crash-restart loop cannot reset the strikes)",
              k.get("before_kill") == (1, 1) and k.get("after_restart") == (1, 1),
              (k.get("before_kill"), k.get("after_restart")))
        tree_f6, sha_f6 = tp.history_tree_before(root, "rc-f6-before", "def _discards(self)", "proxy/ferry_tags.py")
        pf6 = apply_plant(tree_f6, "proxy/curation.py", *HOLD) if tree_f6 else sha_f6
        k6 = rc_kill("rc-kill-f6ctl", tree_f6) if tree_f6 and not pf6 else {}
        check(f"CONTROL from HISTORY (must FAIL F6): the tree before the F6 fix ({str(sha_f6)[:10]}) restarts with the "
              f"strike counter (and the attempt) reset",
              k6.get("setup") and k6.get("before_kill") == (1, 1) and k6.get("after_restart") != (1, 1)
              and (k6.get("after_restart") or (None,))[0] == 0,
              (pf6, k6.get("setup"), k6.get("before_kill"), k6.get("after_restart")))

        # ---- review F7: the control for the stated scope, from HISTORY ----
        tree_f7, sha_f7 = tp.history_tree_before(root, "rc-f7-before", "RECURATE_SCOPE", "proxy/ferry_tags.py")
        pf7 = apply_plant(tree_f7, "proxy/curation.py", *HOLD) if tree_f7 else sha_f7
        k7 = rc_op("rc-f7-ctl", tree_f7) if tree_f7 and not pf7 else {}
        check(f"CONTROL from HISTORY (must FAIL F7): the tree before the F7 fix ({str(sha_f7)[:10]}) states no scope for "
              f"the pending window (the receipt and /health say nothing of it being one global union)",
              k7.get("setup") and "scope" not in (k7.get("health_recurate") or {"scope": 1}),
              (pf7, k7.get("setup"), k7.get("health_recurate")))

    if want("ongrep"):
        # =========================================================================================
        print("on_grep: tags ON, tagged then curated: grep EVERY file the proxy writes (data, logs, home)")
        # =========================================================================================
        def grep_run(name, tree):
            px = start(name, tree)
            S = f"sess-{name}"
            tp.send(px.port, payload(HIST), session=S)
            queue(tree, px.data, "add", "private", "--grep", "PRIVSEL")
            tp.send(px.port, payload(HIST), session=S)
            cu = curate(px, HIST, S)
            h = nxt(HIST, "1")
            tp.send(px.port, payload(h), session=S)
            tp.send(px.port, payload(nxt(h, "2")), session=S)
            px.stop()
            keys = private_keys(px.data)
            outside = []                                       # the proxy's own dir: logs, home, rch
            for p in (root / name).rglob("*"):
                if p.is_file() and px.data not in p.parents and BEACON.encode() in p.read_bytes():
                    outside.append(str(p.relative_to(root / name)))
            where_keys = sorted({str(p.relative_to(px.data)) for p in px.data.rglob("*") if p.is_file()
                                 for k in keys if k.split(".")[0].encode() in p.read_bytes()})
            return {"curated": cu, "leaks": leaks(px.data, BEACON, True), "outside": outside, "keys": keys,
                    "where_keys": where_keys}

        rg = grep_run("ongrep", REPO)
        check("the beacon is in no file under FERRY_DATA but the private archive records, and in no file under "
              "the proxy's own dir (debug.log, proxy.log, home)",
              rg["curated"] and not rg["leaks"] and not rg["outside"], (rg["leaks"][:2], rg["outside"]))
        check("the private pages' key hashes are only in tags.json, tags.view.json and proxy-state.json (the binding, "
              "the recorded history and the match table's original_hashes: hashes, never text)",
              len(rg["keys"]) == 2
              and set(rg["where_keys"]) <= {"tags.json", "tags.view.json", "proxy-state.json"}, rg["where_keys"])
        tree_ig2, prob = tp.plant_tree(root, "plant-ongrep", {"proxy/curation.py": [(
            "        if private:\n            _all, _idx", "        if False:  # PLANTED: decision ignored\n            _all, _idx")],
            **NO_RECONCILE})
        rgp = grep_run("ongrep-plant", tree_ig2)
        check("CONTROL (the grep can see a leak): curation ignoring the decision (and no reconcile) -> the beacon "
              "is found outside the archive records", not prob and rgp["curated"] and rgp["leaks"], (prob, rgp["leaks"][:2]))
finally:
    teardown()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
