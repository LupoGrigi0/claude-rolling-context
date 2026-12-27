# Ferry Install Runbook — TEMPLATE

**For a mind and its human operator, together.**
Puts a mind on Ferry: a proxy between Claude Code and its upstream that curates
context instead of compacting it. Evicted turns move verbatim to an archive on
disk, with pointers left in their place, the identity block is carried
verbatim, and the session id never changes. **Nothing is paraphrased; nothing
is lost.**

Same shape as the v2 migration template: copy this file into the mind's
`~/wake/`, fill in the variables, then walk the steps together. **Verify by
acting**, and keep the `echo $HOME` identity guard before every block.

> **DISCIPLINE.** This template lives in the Ferry
> repo, and **only** here. When a run finds something wrong, fix it in *this
> file*, commit, and push before (or right after) fixing the copy. **No
> runbook change ever lives on disk only.**

> **STATUS.** In production on Anthropic login (2026-11-16). Not yet exercised for
> minds on OpenRouter or any other route: set `upstream` and treat it as a first run.

> **What Ferry needs, and nothing else.** No root, no service manager, nothing
> under `/etc`. Ferry runs **as the mind's own user**, started by Claude Code's
> SessionStart hook. Its **only** config is the `ferry` block in
> `~/preferences.json`. Claude Code gets exactly one line in its `settings.json`:
> `ANTHROPIC_BASE_URL=http://127.0.0.1:PORT`. The **model** is not Ferry's
> business; it rides each request untouched.

---

## Variables — the only per-mind differences
```
INSTANCE  = <full instance id, EXACT CASE>     e.g.  Example-1234   (== its unix user)
HOME      = <the mind's home directory>
PORT      = <a FREE loopback port, one per mind>   e.g. 5620
TRIGGER   = 800000                         # optional; curate above this
TARGET    = 600000                         # optional; curate down to this (< TRIGGER)
            # check it is free:  ss -lnt | grep -c ':PORT '   -> must print 0
            # NEVER a house port: 21000-21005, 21097, 21099, 22000-22999, 5610-5613
BRANCH    = master                        # production; never a branch
FERRY     = HOME/repos/claude-rolling-context
```
> Substitute **case-sensitively**, and never blind-replace `HOME`: it appears
> inside other words.

---

## 0. Preflight — as INSTANCE
```bash
su - INSTANCE
echo $HOME                 # must print HOME. If not, STOP.
ss -lnt | grep -c ':PORT '  # must print 0
python3 --version          # 3.7+
```

**Is the session on its 1M model?** Ferry's default trigger is 800k. On a 200k
window it can never curate, and with auto-compact off the mind hits a hard wall
(measured 2026-11-17: a relaunch came back on 200k). Run `/context` — the total
must read `/1m`. If not: `/model opus[1m]` (and pin it in settings, not with a
launch flag). Ferry cannot detect this from the request (see the run log), so
check it yourself after every relaunch.

**And after every `/model`.** Picking the plain default in the `/model` picker
(e.g. *"Opus 5.5 (default)"*) **deletes the `model` key** from `settings.json`
— the `[1m]` pin goes with it, silently. The live session keeps its window, so
`/context` still reads `/1m` and nothing looks wrong until the next relaunch.
Measured 2026-11-25 (Zara-c207): `model: 'opus[1m]'` → `None` after one
`/model` to the default. **Verify by reading the file, not the confirmation
line:** `python3 -c "import json,os;print(json.load(open(os.path.expanduser('~/.claude/settings.json'))).get('model'))"`
must print a value ending `[1m]`. With `autoCompactEnabled: false` and a
context already past 200k, a relaunch onto the default window is an overflow,
and a mind whose calls are failing cannot repair itself.

### 0.5 If your home is a git repo: ignore the archive FIRST
`~/ferry-data` is your session, archived verbatim. Never commit it.
```bash
git -C ~ rev-parse --show-toplevel 2>/dev/null && {
  printf 'ferry-data/\nrepos/\n' >> ~/.gitignore
  git -C ~ check-ignore -v ferry-data/x repos/x     # both lines must print
}
```

## 1. The config: one block, in the mind's own file
`~/preferences.json` belongs to the mind. This merges the block in and leaves
everything else untouched:
```bash
python3 - <<'EOF'
import json, os; p = os.path.expanduser("~/preferences.json")
d = json.load(open(p)) if os.path.exists(p) else {}
d["ferry"] = {"port": PORT, "trigger": TRIGGER, "target": TARGET}
json.dump(d, open(p, "w"), indent=2); print(d["ferry"])
EOF
```
`TRIGGER` = curate when context passes this (default `800000`); `TARGET` = curate down to about
this (default `600000`, must be below `TRIGGER`). Omit either to take the default — but write them
explicitly so the mind can see its own watermarks. (Field table: PILOTS-GUIDE-TO-INDEPENDENCE-2 §12.)
*Not on Anthropic?* Add `"upstream": "<url>"`. Install **refuses** without it if
the mind already routes elsewhere, so a key is never forwarded to the wrong
provider. (Not covered by this runbook yet.)

## 2. Clone
```bash
mkdir -p ~/repos && git clone -b BRANCH https://github.com/LupoGrigi0/claude-rolling-context.git FERRY
git -C FERRY log --oneline -1
```

## 3. Install
```bash
( cd FERRY && bash install.sh )
```
Expect `[4/4] ... Proxy verified on port PORT`. Anything else: **stop and paste
the output.** A refusal names its reason and changes nothing.
- **Installing on yourself? Arm the dead-man switch first:** `tools/ferry-deadman 900 &`, then
  install; once your own request shows in `metrics.csv`, `tools/ferry-deadman keep`. If the
  proxy breaks your route you can't type the fix, so it withdraws Ferry's base URL for you.
  Test it only with `FERRY_DEADMAN_DRY=1`: the withdraw always hits the real settings.json.
- **The subshell matters on v2:** a bare `cd` in a `--bg` mind's Bash tool moves the
  session's working directory (and so its memory namespace). Keep the parentheses.
- **A `--bg` mind can run this itself** (measured 2026-11-16): install writes `settings.json`
  from Python, which the bg Edit-tool guard does not touch.
- `WARNING: ~/.local/bin is not on PATH` is expected on some hosts and non-blocking — curated
  prefixes name `ferry-fetch` by absolute path.
- **No restart is needed: the running session picks up the new base URL live.** Current
  Claude Code re-reads `settings.json` when a value is SET or CHANGED (permissions, model
  routing, base URL), so the next request goes through Ferry. **A DELETED key is not picked
  up:** the session keeps the old value (measured 2026-11-26, n=1 per direction, Claude Code
  2.1.285: Lantern on Windows, 14 h of ECONNREFUSED to a dead proxy after the key was
  deleted; reproduced by Crossing on Linux). See Rollback. Measured three times: 2026-11-16 on Linux (~493k-context
  requests through the proxy 25 s after install, before any relaunch) and 2026-11-25 on
  Windows (the mind's own request in `metrics.csv` 8 s after install), and 2026-11-25 again on Linux (a request row in the
  same second as the check). Still read the
  receiver: `tail ~/ferry-data/metrics.csv`. (The old "start a new session" advice came from
  historical Claude Code behaviour.) A relaunch is only needed to *test* step 5.

> **Expect a bigger floor on Claude Code < 2.1.304.** Before v2.1.304, Claude Code turns
> *tool search* (deferred tool loading) OFF whenever `ANTHROPIC_BASE_URL` points anywhere but
> Anthropic, so installing Ferry loads every tool definition up front, on every request.
> Measured 2026-12-02 on two minds on 2.1.285: ~+77k tokens of tool definitions (`/context`:
> nothing deferred after install). Ferry's floor and curation numbers include them. **Do not
> get rid of them with tool search** (on by default on newer versions, measured on 2.1.358): its
> tool names and definitions live inside messages, and the first curation takes them away
> (RUNBOOK.md, "Tool search"). On 2.1.358 set `"ENABLE_TOOL_SEARCH": "false"`.

> **A model switch can cross the trigger by itself.** Measured 2026-12-09 (one mind, inferred
> from metrics.csv, not a tokenizer): switching Opus 4.8 -> 5.5 counted the same context ~13% higher
> (735,829 -> 829,700 with ~1k of new content). Above ~700k on 4.8, the first 5.5 request crosses an
> 800k trigger and Ferry curates at once. That is correct behaviour, not a fault; expect it.

## Running a mind on OpenRouter

Two fields in the mind's `~/preferences.json` "ferry" block, nothing else:

```json
"upstream": "https://openrouter.ai/api",
"upstream_key_file": "~/.secrets/openrouter-key.txt"
```

- The key file holds ONLY the mind's own key, is created by the human, and is
  readable by the mind's user only (`chmod 600`). Ferry reads it and sends it upstream
  itself (it overrides whatever the client sends), so the key never enters the mind's
  context, `settings.json` or environment. Secrets by path, never by value.
- A named key file that is missing, empty or relative is a configuration ERROR: install
  and the hook refuse, and the proxy will not start. It never falls through to sending
  no key or the wrong one.
- `ferry-canary` reports FAIL if the upstream refuses Ferry's key (401/403). It probes
  `/v1/models`, which some providers answer without auth, so a passing canary does NOT
  prove the key: prove it with one real request and read the receiver (`metrics.csv`).
- The model is Claude Code's choice, not Ferry's (`ANTHROPIC_MODEL` and friends in
  settings `env`, or `/model`). OpenRouter serves Claude models by their bare
  Anthropic names. Claude Code's side calls use their own model slots
  (`ANTHROPIC_DEFAULT_SONNET_MODEL`, `ANTHROPIC_SMALL_FAST_MODEL`): pin those too, or they
  spend the mind's key on a model you did not choose.
- **Switching either way: edit the two fields, then `bin/ferry-restart`.** Re-running
  install alone REFUSES while the old proxy holds the port (it forwards to the old
  upstream). That refusal is correct. ferry-restart brings the proxy up on the new
  upstream; the route in settings (Ferry's port) does not change.
- `context_tokens` in metrics.csv is the UPSTREAM's usage report. On a non-Anthropic
  upstream it can be far below what Ferry sent (a provider that truncates reports what it
  kept), so a drop there is not relief. Read the proxy log's chars too.
- A request row whose note carries `estimate:chars/4` had no usage from the upstream; its
  `context_tokens` is chars/4 of the body Ferry actually SHIPPED. With tags on, an overlaid
  turn's estimate describes the overlaid WIRE, not the raw history Claude Code sent (and after
  an F13 curated retry, the retry). The raw size is in the proxy log's `chars=` line.

## 4. Prove the route — the canary
```bash
python3 FERRY/tools/ferry-canary
```
Exit 0 means one real request went through **this mind's own** proxy. Run by a
person, on purpose: the proof is seen, not assumed.

**`upstream answered HTTP 401` next to `OK` is expected.** The canary sends no key
on purpose — it proves the request crossed *your* proxy and reached the upstream,
not that you are authenticated. Proof that *your session* is routed is your own
model's request appearing in `tail ~/ferry-data/metrics.csv` as you work.

## 5. Does Claude Code run Ferry's hook? — **MEASURED: yes, on a `--bg` resume (2026-11-17)**

> **This step is NOT needed to go live** — step 3 already routed you. It verifies
> something different: **the restart path.** The SessionStart hook is what restarts
> Ferry's proxy if it dies, and a SessionStart hook can only be observed at a session
> start. **Do not relaunch just to run it.** Check it at the next *natural* restart.
>
> Know the gap this leaves: Ferry dying is a mid-session failure, and V2's goal is
> sessions that do not end — so the hook fires *least* exactly when it is most
> needed, and stays unverified for as long as things go well. Until it has been seen
> to fire, **`bin/ferry-restart` is your restart path.** (The v2 doorbell logs
> `FERRY PROXY DOWN` from outside, which is the external witness for this.)
*History: the old install made a plugin symlink, which this Claude Code does NOT
load — measured: no fire on `--bg --resume`, 2026-11-16. Install now writes
the hook into `settings.json` `hooks.SessionStart` instead (Ferry `master` after
that date). Older installs: `git pull`, then `bash install.sh` again.*

Check it is registered. This step alone needs a restart, because it tests what happens
*at* session start: restart the session the way it normally runs, when convenient:
```bash
grep -n 'hooks/start-proxy.sh' ~/.claude/settings.json      # must show Ferry's entry
tail -3 ~/.claude/rolling-context-hook.log                 # after the restart
```
* **A new line timestamped after the restart:** the hook fires, and Ferry
  restarts its own proxy at every session start.
* **No new line:** report it to the Ferry maintainers. Ferry still works until the proxy
  dies; `bin/ferry-restart` brings it back by hand.

## 6. Live
Work normally. The first curation happens near the trigger (`trigger`, default
800k tokens of context). Watch it:
```bash
tail -3 ~/ferry-data/metrics.csv
```
Afterwards the mind checks: is the session id unchanged, is the identity block
intact, and does `ferry-fetch '<pointer>'` return a turn verbatim? Report it in
the mind's own words. That report is the evidence.

---

## 6b. Turn off Claude Code's own compaction, and keep transcripts

Ferry curates first (its trigger is below Claude Code's ~933k native compaction on a
1M window), but if Ferry is ever locked out or under-counts, Claude Code's own
compaction takes over, and it is lossy. In the mind's `settings.json`, top level:

    "autoCompactEnabled": false,
    "cleanupPeriodDays": 36500

`autoCompactEnabled` is the real key (the `/config` toggle writes it; `autoCompact`
does nothing); `DISABLE_AUTO_COMPACT=1` in the env is its per-session twin.
`cleanupPeriodDays` defaults to 30, after which Claude Code deletes old transcripts,
and those are the mind's history (Hark, T41, 2026-12-20).

## 7. The watchdog — do not skip it

Without it, a Ferry that dies sits dead until a human notices. Zara's stopped cleanly
on 2026-12-17 17:14Z and stayed down ~11 h; nothing detected it. In the mind's OWN
crontab (`crontab -e` as the mind):

    */5 * * * * <clone>/tools/ferry-watchdog

It runs the canary every 5 minutes, restarts a dead or hung proxy with `bin/ferry-restart`
(which rolls back on failure), waits rather than restarts when only the upstream is
slow, and alerts a human (`alert_to`) when it cannot fix things. See `docs/RUNBOOK.md`.
If the mind cannot edit its own crontab, that is a step for the steward, not a skip.

## Rollback — any time, one command
```bash
bash FERRY/uninstall.sh      # removes ONLY the base URL Ferry wrote
```
uninstall *replaces* the base URL with your real route (it never deletes it), so the next
request goes direct, no restart. **The emergency off-switch for Ferry is to SET ANTHROPIC_BASE_URL to https://api.anthropic.com (or your real upstream). Never DELETE it: a running session ignores a deleted key and keeps sending to the dead port.** The
archive stays in `~/ferry-data`. See `docs/RUNBOOK.md` for the 3am page.

## Run log
Keep a run log of your installs (date, instance, result, template fixes) somewhere
private to your deployment -- it names real minds.
