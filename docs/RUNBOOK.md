# Ferry runbook — one page, for 3am

Ferry runs **as the mind's own user**, started by Claude Code's SessionStart
hook. No root, no service, nothing in `/etc`. `USER` = the mind's unix user.
Run every command below **as that user** (`sudo -u USER -i`, or from the mind).
**A mind whose proxy is dead cannot fix itself — its API calls are the broken thing.**

## 0. Where everything is

| What | Where |
|---|---|
| Config — the ONLY source | `~USER/preferences.json`, key `"ferry"`: `port` (required), `upstream` (default `https://api.anthropic.com`), `data_dir` (default `~/ferry-data`) |
| The switch Claude Code reads | `env.ANTHROPIC_BASE_URL` in `$CLAUDE_CONFIG_DIR/settings.json` if the mind has `CLAUDE_CONFIG_DIR`, else `~USER/.claude/settings.json` (call it `S`) |
| Hook log, proxy stdout, pidfile | `rolling-context-hook.log`, `rolling-context-proxy.log`, `rolling-context-proxy.pid` next to `S` |
| Proxy debug log (rotates, 10 MB × 3) | `~USER/.claude/rolling-context-debug-<basename of data_dir>.log` (in the dir of `S` if `~/.claude` does not exist) |
| Metrics / archive (never delete) | `<data_dir>/metrics.csv`, `<data_dir>/` |

**Which file holds what of a mind's words.** The archive (`<data_dir>/archive/`): everything, verbatim.
`proxy-state.json`: the stored prefixes, so one line (a gist) per archived page and the carry; a private page has its size
there. Everything else (`tags*.json*`, `metrics.csv`, `status.json`, the debug log, the proxy log, `/health`): sizes, names and
page keys, no text. One name is there on purpose: when a doorbell ring is removed, `metrics.csv` and `tags.json` keep its
SENDER, so that a mind can see which ring went. Text typed after `ferry_tag.py --grep` is in the spool until the op is read.
A file written by an older Ferry may still hold text: debug logs from before 2026-12-25 print up to 500 characters of a page.

**A provider's error** can repeat the request, so its words are not written: the log gives the status, the error type, the size
and which KNOWN phrase it contains (`prompt is too long (250,000 > 200,000 tokens)`, `unexpected or unsupported beta`, ...), or
`message withheld, N chars`. To read one in full while you look for a fault: start the proxy with `FERRY_LOG_ERROR_BODY=1` in
its environment (`FERRY_LOG_ERROR_BODY=1 bin/ferry-restart`). The first 500 characters of each error then go to the debug log,
private pages included, and `/health` says `log_error_body: true`. Restart without it when you are done, and then
**delete the debug log and its rotated copies** (`~/.claude/rolling-context-debug-<data dir name>.log` and `.log.1` to `.log.3`, or what
`ROLLING_CONTEXT_LOG` names): what was written stays there until the log has rotated three times.

## 1. Is Ferry broken for this mind?

```sh
python3 ~/claude-rolling-context/tools/ferry-canary; echo "exit=$?"
```

| Output | Meaning | Go to |
|---|---|---|
| `OK: ... upstream answered HTTP 401` | Fine. 401 is expected (the canary sends no key). | — |
| `FAIL: nothing listening` | Proxy dead. Mind's calls fail (connection refused). | §3, else §2 |
| `FAIL: ... another mind's proxy` | Wrong proxy on this mind's port — two minds share a port. | §2, fix `ferry.port` |
| `FAIL: ... could not reach its upstream (HTTP 502)` | Proxy up; `ferry.upstream` unreachable from it. | check network / `upstream`; §2 if it persists |
| `FAIL: curation disabled (thrash lockout)` | Passing through **uncurated**. Not an outage. | §4 |
| `COULD-NOT-LOOK: config: ...` | `preferences.json` `"ferry"` missing/broken, or the route guard (§5). | fix it, §3 |

Also: `[FERRY] ERROR: ...` at the top of the mind's session is the hook failing — it says why.

## 2. Rollback: take the mind off Ferry

> **The emergency off-switch for Ferry is to SET ANTHROPIC_BASE_URL to https://api.anthropic.com (or your real upstream). Never DELETE it: a running session ignores a deleted key and keeps sending to the dead port.**

1. Run `bash ~/claude-rolling-context/uninstall.sh` (it replaces only what Ferry wrote with your
   real route: `https://api.anthropic.com`, or a declared non-Anthropic `ferry.upstream`).
   By hand: SET `env.ANTHROPIC_BASE_URL` to `https://api.anthropic.com`. Do NOT delete it:
   a running session ignores the deletion (measured 2026-11-26, 14 h of ECONNREFUSED).
   **Not on Anthropic?** Set `env.ANTHROPIC_BASE_URL` to the `ferry.upstream` value instead of deleting — deleting sends that key to Anthropic.
2. Stop the hook re-pointing it next session: uninstall (above), or remove Ferry's
   `SessionStart` entry from `S` (`hooks` → the command running `.../hooks/start-proxy.sh`).
3. **No restart needed, because step 1 SETS the key:** Claude Code picks up a set or changed
   value live (install: 25 s on Linux 2026-11-16, 8 s on Windows 2026-11-25; a set to
   api.anthropic.com: seconds, Crossing 2026-11-26). It does NOT pick up a deletion. n=1 per
   direction, Claude Code 2.1.285; if in doubt, read the receiver (metrics.csv stops growing). Never `claude --bg --resume` a running session — it forks.

Restore later: `bash install.sh` again, canary. No restart.

## 3. Restart the proxy — the mind can do this itself

Ferry is its own process. Claude Code only knows `127.0.0.1:<port>`, which does
not change when the proxy restarts, and curation state is on disk — so **the
mind does not need landing.** Run from the mind's own Bash tool, nothing is in
flight (its last request finished; its next leaves after this returns):

```sh
~/repos/claude-rolling-context/bin/ferry-restart
```

It stops only **this user's** Ferry `server.py` on the configured port (anything
else on the port is refused, never killed), starts the new proxy through the
hook, verifies the port, and runs the canary. Exit 0 = serving, in Ferry mode.
Use it after `git pull`, or after editing the `ferry` block. Never `pkill -f
server.py` — that kills other minds' proxies.

**"does not match preferences.json"** at session start: you changed `ferry.upstream`
or `data_dir`, but the running proxy still has the old one. The hook has taken
Ferry's pointer back (the session runs direct). Run `ferry-restart`.

### The watermark

`~/preferences.json` → `"ferry"`: `trigger` (default `800000`) is when Ferry
curates; `target` (default `600000`) is about where it curates down to. Must be
`target < trigger`. Edit, then `ferry-restart`. Check what is running:

```sh
curl -s 127.0.0.1:<port>/health | grep -oE '"(curation_mode|trigger_tokens|target_tokens)": [^,]+'
```
`curation_mode` must be `"ferry"`. Anything else **summarises** (paraphrases).

### Changing models on a long session
**The only pair measured safe is claude-opus-5-5 <-> claude-opus-5-6, and on older Claude Code only
with a condition** (measured 2026-12-27; `claude --version`):

| Claude Code | opus-5-5 <-> opus-5-6 |
|---|---|
| 2.1.358 | the stored prefix matched in every case tried |
| 2.1.353 | **not safe once `/effort` was used in the session** |
| 2.1.285 | **not safe after a `/compact` or a boundary** |

In the two unsafe cases a small effort message near the start of the history comes or goes with the
model. A prefix that begins there is lost. After a `/compact` on 2.1.285: with two or more curations since,
the newest prefix still matched; with only one, the full raw history went out once. If that is larger than
the window, Ferry catches the 400, curates and retries inside the same request. So: wait for two curations
after the `/compact` or boundary (on 2.1.353: after the last `/effort`; there two is assumed, not measured),
and change the model then.

For any other change: a boundary (`tools/ferry-boundary`) or a fresh session FIRST, then change. What Claude Code
2.1.353 does to the history it already holds depends on the model it sends it to:

| from opus-5-5 to | what changes in the old messages | stored prefix |
|---|---|---|
| opus-5-6 (and back) | the other model's thinking blocks go; they return on the way back | matches (with the fix below) |
| sonnet-5 | thinking goes AND message 1 (a `system` message) is reworded | a prefix whose span holds message 1 is lost, and any made only of repeated turns |
| haiku-4-5, sonnet-4-6, opus-4-6 | every `system` message is folded away and `messages[0]` goes from 3 blocks to 9 | none can match: the full raw history goes out |

A model not in this table is unmeasured: treat it like the last row. Page keys change with the
messages, so on those models pins and sets on changed pages are not found. A `private` mark holds
for its whole group while ONE page of the group is still what it was; a group whose every page
changed (a short one at the very start, whose reply had thinking too) is not recognised: **do not let Ferry curate a history with private pages there.**

**Claude Code also changes model BY ITSELF if a fallback is configured** (`--fallback-model`,
or `fallbackModel` in its settings; off by default): on 529 or 404 it resends the same history
to the other model and tries the main one again at the next turn. On a long session never
configure any fallback but the measured pair.

The rest of this section is about that pair.

First, does the mind's RUNNING Ferry have the fix (2026-12-24)? Pulling the code is not
enough, the proxy must have been restarted since:
```sh
curl -s 127.0.0.1:<port>/health | grep -o '"page_key_version": [0-9]*'
```
- **`2` or higher: the fix is running. It does not say the stored chains are converted.** So, always:
  **after upgrading Ferry, send one full turn on the OLD model, then change the model.** That
  turn matches each stored chain by its old hashes, thinking included, and converts it. Without
  it Ferry can only convert from the archive, which does not hold every page (replies of
  discarded kinds) and cannot prove a chain made only of repeated keepalives.
- **`3`** also keeps a page's name in two more cases. Measured: Claude Code sends the newest
  message as a list and the same message as a string on the next request, which renamed the
  message just typed. Precaution: a block that is only a reminder is ignored, in case Claude
  Code ever drops one from an old message. That is UNOBSERVED (as of 2026-12-25: 10 sessions,
  about 640 request pairs, 2.1.353 and 2.1.285). Stores of versions 1 and 2 still match.
- Then the stored prefix is injected on both models of the pair. Thinking from turns that were curated on
  the other model stays in Claude Code's own transcript only.
- **Nothing printed: NOT safe on a long session.** No stored prefix with thinking in its
  span matches after the change, so the raw history goes out, or almost all of it behind an
  old, short prefix (the row still says `injected`). Past the window every request is
  refused and the mind is stuck. **Curating first does not help**: a curation shortens what
  Ferry sends, not what Claude Code holds, and its prefix is the very thing that stops
  matching. Only a boundary (`/compact`) or a fresh session shortens the raw history.
  Upgrade and `ferry-restart` first, send the one turn, then change model.
- **Already stuck?** Change back to the old model: the thinking is sent again and the stored
  prefix matches.

### File modes are owner-only on purpose
Every file Ferry's scripts create -- ~/ferry-data/*, the watchdog log and lock,
and `settings.json` when Ferry rewrites it -- is 0600 (dirs 0700). That includes
`settings.json` going from 0644 to 0600: the same user reads it, so it is
harmless and intentional. **Do not "fix" it back.** (Forge, 2026-11-27.)

### metrics.csv columns are append-only, so rollback is safe
New columns are only ever APPENDED (seq, then session and stream). A newer
proxy upgrades an older file's header in place, once, atomically. After a
rollback to older code, new rows simply leave the newer columns blank. Do not
insert or reorder columns. (Forge, fixture drill, 2026-11-29.)

### Exit codes, so a 3am log reads right
| tool | 0 | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|---|
| `tools/ferry-canary` | OK | FAIL (Ferry broken) | COULD-NOT-LOOK | -- | UPSTREAM-DOWN (Ferry fine; wait) | -- |
| `bin/ferry-restart` | serving new code | WITHDRAWN (mind direct, uncurated) | -- | ROLLED BACK (serving old commit) | -- | DEAF (key-file mind: cannot go direct; needs a human) |

A tags problem (pin starvation, a tags state or alarm) is never one of these exits: the canary prints a `TAGS ...` WARNING line and exits 0 (card T43).

### Automatic repair (tools/ferry-watchdog, run from the mind's own cron)
`*/5 * * * * <clone>/tools/ferry-watchdog` -- no `>> log`: it writes its own
`~/ferry-data/watchdog.log`, owner-only (a shell redirect would create it world-readable).
- **Healthy:** silent. **Upstream down** (canary exit 4, `UPSTREAM-DOWN`): it
  WAITS -- a network blip is not Ferry's fault and never triggers a restart.
- **Ferry broken:** `ferry-restart` restarts; if the new code fails it **rolls
  back** to the last good commit; if nothing works it **withdraws** Ferry (the
  mind goes direct, uncurated). Each outcome ALERTS the mind and `alert_to`.
- **After a rollback** the mind runs fine on an OLD commit, on a detached HEAD,
  and looks healthy. The watchdog alerts once; recover with
  `git -C <clone> checkout master && <clone>/bin/ferry-restart`.
- **After a rollback to a commit from before `tags.view.json`** (2026-12-25), send ONE plain request
  before any `ferry_tag.py re-thunk`: that code finds no record of what is behind the prefix, answers
  `in-place`, and the groups do not come back (issue the re-thunk again if it happened). This code
  waits for that request by itself (`queued`).

## 4. Thrash lockout ("curation disabled")

The unevictable floor (system prompt + tools, plus the CLAUDE.md block Ferry
carries in front of its prefix on every request) is above `target`;
Ferry passes requests through untouched and clears itself when the context
changes enough. Not an emergency. `grep -n "CURATION DISABLED" <debug log>`
names the floor. Fix: raise `target` in the `ferry` block above it, then
`ferry-restart`.

**Small windows:** before the version whose request rows carry `landing=` marks (2026-12-25), large
turns arriving during a curation could lead to a FALSE lockout on a mind that converged. Upgrade
before raising `target`.

**Whose lockout.** Every conversation (session and agent) has its own strikes and its own lockout: a
subagent that thrashes does not stop the mind's curation, nor the reverse, and a healthy one does
not wipe the other's strikes. Only a conversation's own turns count, not its side calls (titles and
the like, which share its session): a small side call ends no lockout. `/health` `locked_conversations` lists them. `curation_locked_out`,
and with it `ferry-canary`'s FAIL, is about main loops; for a subagent it prints a WARNING. An hour
after a conversation was last seen its lockout is no longer reported; if it comes back, so does the
lockout.

**Two lanes.** The mind's main loop has its own lane for curations and all its subagents share a second
one. Each lane: one curation at a time, one landing awaited, 300 s of cooldown after a failure, and as a
rule at most 4 in 300 s, 10 s apart. That last rule is not a hard limit: while a request over the trigger
is smaller than the one that started the lane's last curation, Ferry takes it that curation is working
and holds neither to the 4 nor to the 10 s (`recovery mode` in the debug log; master with its one lane
does the same). Up to 9 in 300 s in one lane and 12 in both were seen. So a subagent that uses up its slots or keeps failing never delays the
mind's own curation, and at most two curations run at once. Two main sessions on one proxy (a fork)
share the main lane. Gate rows of the helpers' lane end in `[subagents]`. An error row
`lane reservation: ... taken away` should never be seen: a request that was about to start a curation
kept its lane for 120 s or ended without giving it back. Curation goes on by itself; file it.
`curation not started: ...`: a fault in the plan; the next request tries again. `after the answer was begun: ...`: the client had its
answer, or the provider broke off in the middle of it; Ferry closed the connection. `held: a side call`: a call
without the tools is over the trigger; the conversation's next own turn starts the curation, or the
fourth such call in a row.

What was judged: the request row a curation landed on has `landing=<net>, late=<tokens>` in its
note, and `context_tokens` is the whole request; the debug log gives the same two sizes. `late`
is what arrived after the curation started and is not held against it. `landing=unused` is a
strike of the other kind: the curation finished, and the same history still goes out with an
older prefix.

**`curation-not-landing`** (an alarm, not a lockout): two curations in a row were not used by their
own conversation, which goes out raw. Ferry keeps curating, since the next one may land. Look at
the reason in `curation_1` / `curation_2`. `no match`: the old messages change between requests
(the model was changed: §3 "Changing models"; or something rewrites them). `match refused`: the
stored turns are too few or too repetitive to say which conversation they are from. Watch the raw
size meanwhile; if it nears the window, a boundary (`tools/ferry-boundary`). It clears at the first
turn that carries a prefix, when that conversation starts anew (a `/compact`), or an hour after it
was last seen. `the first message ... is another one`: something rewrites the first message with
every request, so no stored prefix can fit. `prefix ... no smaller than what it replaces`: with the carry on (4b) the
instruction files count in it: they are too large for this history.

What no curation can evict counts in `landing` as ever: system, tools, the carried instruction
files (4b) and the pinned pages. If those are over the target, the lockout is right. A page pinned
WHILE a curation runs counts too, though that curation could not know it: one false strike at most.

Where `late` is from, the row says too. `late_from=count`: the provider's own counts, from the request
that started the curation to the last one before the landing, thinking and images included; only the
last turn is estimated. `late_from=estimate(<why>)`: characters. An image is then 1,500 tokens, text
at most one token per 2.5 bytes, and **thinking is not taken off**: near the ceiling (target x 1.25) a
good landing can get a strike for it. Why: `no-count-at-the-start`, `no-count-between` (nothing was
sent while the curation ran), `no-count-at-the-landing` (OpenRouter and converters give none to go
by; nor does a retry after a 400), `model`, `tools`, `frame` (system prompt or carried files), `wire`
(a pin, a hidden page), `history` (a rewind), `smaller`, `too-large`.

**Small targets.** The plan aims the turns it keeps at `target`; the index it writes comes on top. A line
is about 29 tokens: 200 older ones in detail (the default, `FERRY_INDEX_DETAIL_LINES`), roughly 6,000
tokens, and one for every message this curation moves out. The ceiling is target x 1.25, so below a target of about 35,000 the index alone can use up the
margin, and a mind with nothing wrong can be locked out. Set `target` higher than that. The row of the
plan has the index as `index_est`.

**Known limits** (review of 04fa75e, 2026-12-27; written down, not built):
- **A conversation that lives for one or two curations is never locked out:** it takes three landings.
  Many short subagents, each over the ceiling, are each curated once or twice for nothing. No count
  runs across conversations. An idea: an alarm after about 6 bad landings in a row in one lane.
- **Recovery compares with the lane's last curation, whosever it was.** Two conversations of different
  size in one lane can make each other look as if they were shrinking, and so pass the cap. It should
  compare within one conversation.
- **After a crash the archive can hold some turns twice**: when the curation is made again it may cut the history at
  another place, or after midnight in another file, and then it is another batch. Nothing is lost. A copy no index
  line points to is not found by a later `add private`: its record carries no mark (the mark in `tags.json` is what counts).
- **A page made private after it was archived keeps its first record without the mark**, also when a crash makes Ferry archive that
  batch again: the turns are found there and not written a second time. As it always was (docs/PRIVATE-PINS.md).
- **The plan does not count the index** (above). It should take it off before it decides what to keep.

## 4b. Instruction files (CLAUDE.md) after a curation

Claude Code sends CLAUDE.md, rules, imports and MEMORY.md at the head of user turns, which a
curation evicts. Ferry can put the latest text of each file back in front of its prefix, on the
wire only. **This is OFF by default**, also after an upgrade: a mind then loses these files at its first
curation, as it always did, until it resumes or compacts. It is switched on mind by mind. While it is off,
`/health` says `carry.enabled: false`, nothing is read or stored for it and it raises no alarm; only `carry.frame`
is measured. While it is on, `/health` `carry.paths` lists what stands at the head: each file and where it is `from`;
`carry.on_the_wire` every file the session has by Claude Code's record: `true` if the last full request held its newest TEXT, whole, at
the head or in its own turn (for a file Claude Code itself sent cut: what it sent). A message that only names the file, an older text, or
the file read with `cat` does not count. It speaks of the request that went out: what Ferry has mended since is `true` with the next one.
Claude Code writes its record a moment after the request, so Ferry looks twice, 1.5 seconds apart. Never text.

- **To switch it on for a mind:** first let the mind unpin every page that shows its CLAUDE.md, rules or MEMORY.md (`ferry_tag.py ls`, then `unpin`):
  one that it read itself (`cat`) stays as old as it was, and is read after the new text. Then the check in 1. Then `"carry_instructions": true` in the `ferry` block of
  `~/preferences.json` (the JSON value `true`; anything else, `"true"` too, is off) and `ferry-restart`. Then the
  checks in 2 and 3. Watch the first mind for a day before the next one.
  1. **Before: the frame.** After one turn, `/health` `carry.frame` (also at the end of `ferry-canary`'s OK line): system prompt + tools + one copy of
     each instruction file, in tokens and as a `share` of `target`. Up to 0.75 is safe. Measured:
     trigger/target 100k/75k is safe up to about 55k, marginal at 60k, and locks itself out from
     70k; 800k/600k and 200k/140k were safe at 90k. Above it: raise `target` first, or leave it
     off. With the carry on, more than 0.75 is an alarm of kind `carry`, with the numbers; it ends below 0.72.
  2. **After its next turn: the transcript.** `/health` `carry.enabled` is `true` and `carry.transcript.state` is
     `ok`, `records` is at least 1, and `carry.on_the_wire` says `true` for the mind's CLAUDE.md. `no record in it`: the session has not
     been resumed since Claude Code keeps these records; resume it. `not found`: see "Alarm `carry`". `carry.session` is the session it speaks of.
  3. **After the first curation: the files.** `/health` `carry.paths` has the mind's CLAUDE.md,
     `carry.not_carried` is empty (`ferry-canary`: no `TAGS carry-not-carried` warning) and there is no alarm.
     Then ask the mind for a line of its CLAUDE.md, and whether it has pinned that file itself (`ferry_tag.py ls`): then it unpins it.
- **Where the text comes from.** Not from the requests: Ferry asks them one thing only, whether the turns that left name a file
  it already knows. Claude Code writes down which files it sent, with the finished blocks, in the session's transcript
  (`<config dir>/projects/<folder>/<session id>.jsonl`; for a subagent `<session id>/subagents/agent-<id>.jsonl`). At
  each curation Ferry takes the newest text of each file from there, as of the conversation's current branch. What a
  prompt, a hook, a tool or another agent says is never read for it. Whoever can write into `~/.claude` as this user can write a record: this protects against text, not
  against the account.
- **Subagents** get back what Claude Code sent them, from their own transcript: Explore and Plan are sent no
  CLAUDE.md (measured on 2.1.285 and 2.1.353), so there is none to carry. What a subagent lost is the alarm `carry-agent`: a lower kind,
  shown only while the slot is free, and it gives way to the mind's own `carry`. `/health` `carry` is about the mind's own session.
- **Never carried: a CLAUDE.md in a subfolder, and a rule with `paths:`.** Claude Code sends them when a file there is read, and keeps
  no `instructions` record of them. They leave with the turn that brought them. `/health`
  `carry.transcript.nested_files_not_carried` counts those the session was sent. What must stay belongs in the project's CLAUDE.md, or in a pinned turn.
- **A session whose transcript is not to be found, or has no record** gets no text back, from nowhere. Its first message says so (`[Ferry: the
  instruction files of this session ... are not carried ...]`), with a line for each file Ferry knows by its place, and the alarm says what helps.
- **Alarm `carry`** names the session and the reason. It comes only after the second look, about 1.5 seconds after a request, and after ten
  seconds at the latest where requests follow each other faster. **It ends** with the first request that holds the newest text of every file
  again (a new record alone does not end it), or an hour after the session was last seen. **After a rewind** send one more
  request before you do anything else: the first may still have the text from after the place you went back to.
  - "a request went out without the instruction files: a slow disk, or a fault, which is named here too then": it says so itself in its first
    message (`[Ferry: the instruction files of this session ... are missing from this request ...]`), the alarm and the log say it at once, and it
    ends with the next request that has the files. A restart of Ferry alone is no reason: it knows the files again from the history in the
    request, by their hash, and reads no disk for it. For a file that is not carried a line stands at the head: `[Ferry: instructions from <path> were in the turns left out
  here; that text is not carried. Read the file if you need it.]`, and `carry.not_carried` lists it.
  - "instruction files left the wire and are not carried: this session's transcript has no record of them. Resume the session": it runs since
    before Claude Code kept these records. **Leave it and resume it, no edit is needed** (measured on 2.1.285 and 2.1.353): the
    resume sends all files again, whole, and records them. The alarm ends with that request, 1.5 seconds later. The line names what Ferry knows by its place
    (the user's files, the project's CLAUDE.md, MEMORY.md); a project's rules and imports are lost too, without a line of their own.
  - "... is not under Ferry's config dir": Claude Code runs with another `CLAUDE_CONFIG_DIR` than Ferry, or with
    `--no-session-persistence`, or the session was resumed from a file elsewhere (Ferry cannot tell them apart): give both
    the same config dir, or switch the carry off for that mind.
  - "a project folder that is a link to another user's": the project's folder under `projects/` must belong to the mind's user.
  - "<path>: its text is not whole in Claude Code's own record": Claude Code sent this file cut, or as a list of
    changes. A resume sends nothing new while nothing was edited; `/compact` sends all files again. If they are too long together
    they are cut again: make them shorter.
  - "Claude Code writes its record ... in a form Ferry does not know": a new client. Files are not carried until Ferry
    knows the new form: tell the maintainers, with the client's version.
  - "<path>: this session has it, and it is neither on the wire nor carried": Claude Code's record says that it sent the file, and its
    text is in no message of the history. (Before 2026-12-27 this also came, wrongly or rightly, for whoever was gone on with behind a tool
    result, mostly subagents that had handed in their report: Claude Code puts the files INTO that result, where Ferry did not look. An
    upgrade and `ferry-restart` give them back with the second request.) `/compact` sends all files again. If the alarm comes back, tell the maintainers: the history has
    a shape Ferry does not know.
  - "the carry failed: <error> in <step>": a fault in Ferry. Requests and curations go on (a fault in every function of the carry was
    tried), but until that step works again the files may be missing: read the mind's CLAUDE.md to it, or switch the carry off. It stays
    until the step works for that session, or for an hour. Send the maintainers the `[CARRY]` lines of the debug log. "... in Heads": the carry did not
    start, `carry.enabled` is `false`; `ferry-restart` tries again.
  - "the carry has been waiting for over 10 s for a file to be read": the disk with the transcripts does not answer (a network
    folder?). Requests and curations go on. A request waits a second at most (five for a head it had before a restart), one that the provider
    refused two seconds in all, a curation in the background ten. A session that Ferry already knows keeps its files. One that is curated meanwhile may miss
    them until the disk answers, and says so; if one project folder hangs that can be any session, for the transcripts are looked for in all folders.
  - "system, tools and instruction files take ~N tokens": see 1. above.
- **When the head changes:** only with a curation. A file that Claude Code sends again is in the kept turns until then. Three
  exceptions, one cache miss each: a rewind to before the last re-read; a kept page with an instruction file that ferry-tags
  takes off the wire; a request that went out without its files (alarm "went out without").
- **A pinned turn with Claude Code's own block in it** (tags; the first turn of a session, say): it is on the wire as it was, and a file whose
  newest text it holds is left out of the head, so nothing is sent twice. Holds it an older text, the head goes behind it: both are
  there, the newest one last. **Not so for a turn in which the mind read the file itself** (`cat`, the recipe of [PRIVATE-PINS.md](PRIVATE-PINS.md)):
  Ferry does not see that this is the same file. The text is there twice, and after an edit the pinned, old one is read AFTER the new one. A mind
  that pinned its CLAUDE.md that way unpins it when the carry is switched on.
- **Which record a file came from:** the debug log says it once per curation, `[CARRY] session 1a2b3c4d: <path> from record
  <uuid>`; `/health` `carry.paths` has the uuid too. `grep <uuid>` in the transcript finds the line.
- **`/health` `carry.transcript`:** the state (above; `not read yet`: no request since Ferry started), `records`, `nested_files_not_carried` (above), `read_to` of `bytes`, `skipped_lines` (over 8 MB, not parsed).
  `carry.unwritten`: `carry-heads.json` in the data dir cannot be written, so a restart may choose another head: make it
  writable. That file (per head: a record's uuid, paths, lengths and SHA-256 hashes, and a checksum, never a file's text) can be deleted; a damaged entry is chosen again. `carry-verified.json` and `carry-transcripts.json` are
  of an older Ferry and can be deleted too.
- **Outdated text and no word about it**, until the next resume: a file edited while the session runs, which Claude Code
  announces only at a resume. For a subagent that is the first message to it after Claude Code itself was started again (measured on 2.1.285):
  as long as the same Claude Code runs, it keeps the text it was sent, however often it is written to.
- **Switch it off** again: take `"carry_instructions"` out of the `ferry` block of `~/preferences.json` (or set it to
  `false`), then `ferry-restart`. An alarm of kind `carry` or `carry-agent` ends with it.
- **Other people's text.** Nothing of it is ever carried, but the mind READS it where it stands, and a block in Claude Code's own form
  looks like instructions. A hook should print counts and ids, not other people's text raw. **A program that hands
  someone else's text to `claude` as the prompt puts words of its own FIRST** ("Message from X:"): measured, a prompt that starts
  with such a block becomes a block of its own on 2.1.353, on 2.1.285 when prompts were queued or interrupted, and on both
  from an SDK caller that sends several blocks.

## 5. Install / hook refuses: "routes this mind to ..."

The mind is already routed somewhere that may not be Anthropic (a non-Ferry
`ANTHROPIC_BASE_URL` in `S` or the launcher env, an `apiKeyHelper`, or an
`ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_API_KEY`) and `ferry.upstream` is not declared.
The message prints the exact line to add to the `"ferry"` block — add it, run
again. Ferry never edits `preferences.json` itself.

## 6. Tags (ferry-tags; stage 0 ships the scaffold only)

`/health` carries a `tags` object: `state` is `absent` (no `ferry.tags` block),
`off` (block present, `enabled: false`), `scaffold` (block present, `enabled:
true`, no tags module in this build yet) or `config-error`; `switch_path` is
the kill-switch flag file THIS proxy would check -- this mind's own, inside its own
data dir -- `ferry.tags.kill_switch` when set, else `<data dir>/tags-kill-switch`
(the data dir is `FERRY_DATA`, else `ferry.data_dir`, else `~/ferry-data`; the same on
every OS; nothing machine-wide); `switch_dir_exists` says
whether that file's DIRECTORY exists right now (always, for the default: Ferry creates
its data dir at start); `raw_size_alarm_chars`
is the raw-size alarm limit. **Default OFF (null)** until T41 measures Claude Code's local
limit per version; a steward sets it from that measurement (Forge: an absolute default fired on a
healthy mind at 2.84M raw chars). When set, the alarm is the state of the LAST MAIN TURN: a main
request over the limit raises it, a main request under it clears it, side calls never touch it; a
mind idle after a big main turn keeps it held, correctly. It is for a human: `/health.alarm`,
`status.json`, the alarm row, and one HACS message from `tools/ferry-watchdog` per window (an
hour, or `alarm_rearm_seconds` when longer; stamp `<data dir>/raw-size-alerted`; a message that reached nobody is tried again after about ten
minutes, and a stamp in the future is ignored). The watchdog
never restarts on it: a restart cannot shrink a transcript.

**How to end `tags-private-undone`** (a mind asked for a page to be private, and it is NOT). `ops` in the alarm has the op ids.
1. `ferry_tag.py status <op id>` says why it failed. Let the mind mend that and ask again. The same words in the same conversation, put this time: it ends.
2. If the mind does not need it any more (a slip in the label, say, and the page was marked under the right one since): `ferry_tag.py withdraw <op id>`, from
   any conversation of the mind or from a terminal; it takes effect at the mind's next request. It ends the alarm, it does not make the page private.
3. By itself: when the pages it was about are private or no longer in their conversation (a /compact, a rewind); when that conversation has been
   silent for 7 days; when no page is known (no turn had the words), 7 days after it was asked.
What went into an index meanwhile leaves it with the mark, at the mind's next message; what went to the provider cannot be called back.

**`tags-private-unknown`: Ferry cannot tell which pages are private.** The rule: what Ferry does not know to be public does not go into the index. So
the mind is answered and curated as ever, and every new index line is `[private, N tokens]` with its pointer; the words are in the archive. `reason` says why:
- `proxy/ferry_tags.py cannot be loaded: ...` (alarm `tags-module` too, `/health.tags.state` = `module-error`): half an update, most likely. `git status` and
  `git log -1` in Ferry's folder; finish or repeat the update; `bin/ferry-restart`. Until then tags are off: `ferry_tag.py` says NOT PROTECTED, exit 5.
- `tags are off, and the tag store is unreadable` / `missing`: `tag-store-unreadable` / `tag-store-missing` in the table below has the step.
- `privacy decision failed`, `end-of-curation reconcile failed`: a fault in Ferry. File it with the debug log's `[TAGS]` lines.
Lines written meanwhile stay without words, also for public pages; `ferry-fetch <pointer>` has the text.

**`tags-fault`: something in the tags layer broke.** `reason` names the function. The mind is answered and curated all the same; what that function does (a mark, a
pin, a hidden set) may be missing on the wire, and an op may stay `queued`. After an update: was it finished (`git status` in Ferry's folder)? If not, finish it and
`bin/ferry-restart`. Otherwise it is a fault in Ferry: file it with the debug log (`[TAGS] a fault in the tags layer`, with the place). It ends by itself after 20
of the mind's own requests without one (a subagent's don't count). The kill switch turns the layer off meanwhile; what is private stays private.

**`tags-plan`: a curation ran without knowing the pins and hidden sets.** A fault in Ferry (`[TAGS] curation pins failed` in the debug log): file it. Pins and
sets themselves are untouched, and what is private is decided elsewhere.

**Two Ferries on one data dir** (`ferry_tag.py` prints a note): both write its stores, and `proxy-live.json` names whichever started last.
`ANTHROPIC_BASE_URL` in the mind's environment says which one it uses. Stop the other (find it: `ferry-canary --port P` for each port of the note).

**Turning tags off in a hurry (the kill switch).** The switch is a flag file in the
mind's own data dir, and it stops tags for THAT mind's Ferry only, at the next request,
no restart, no sudo. To stop several minds, run the command once per mind.

1. `python3 <plugin>/proxy/ferry_tag.py kill-switch on` prints `tags are now STOPPED for
   this mind`; `kill-switch off` removes the file and prints `tags are now ACTIVE for this
   mind`; `kill-switch status` (a read) prints the path and STOPPED or ACTIVE. Equivalent by
   hand: `touch <data dir>/tags-kill-switch` / `rm` it. The CLI reads the same data dir as
   the proxy (`FERRY_DATA`, else `ferry.data_dir`, else `~/ferry-data`).
2. Also stopping curation: `python3 <plugin>/proxy/switch.py off --global` (undo: `on
   --global`), or `/rolling-context:off` inside one session. That is Ferry's own off for
   the user's proxy: Ferry off = tags off too (overlays lifted, the spool unread, T28).
3. `ferry.tags.kill_switch` (an absolute path in the `"ferry"."tags"` block, then
   `ferry-restart`) overrides the default location; the directory must exist.

**`system` messages inside a turn.** Claude Code puts them there itself (task reminders, text added by hooks, notes about the
budget): 603 of 917 turns in one mind's archive had one. They belong to their turn: pinned, private, hidden and put back with it.
Until 2026-12-26 Ferry could not tag such a turn at all, and only `ferry_tag.py status` said so: whoever marked a page `private`
before then must check that `status`, or `ls`, really has it. After a rollback the older Ferry keeps the private marks of such a turn, page by
page, but does not put a pin on it back on the wire. A doorbell ring with such a message in it is not removed, and a heartbeat with one goes out
on full context: the message can say anything.

**A page shown as `[private, N tokens]` that nobody made private.** Deliberate. A group (a user
turn and everything up to the next one) is private whole as soon as one of its pages is: Claude
Code rewrites old pages when the model changes, and the page still recognised speaks for the ones
that are not. So a later group that contains the same constant text as a private one (a keepalive,
a `[reflect]`, a bare `ok`) is private whole too. It never spreads past that group. It only
withholds a gist: the page is archived and fetchable. To lift it, `ferry_tag.py rm private` on
the group that was tagged, while the history still carries it.

A single line like that in the middle of a public turn is one of Claude Code's notes, word for word the same as one in a private
turn; the turn around it stays public.

Four limits of tags around an upgrade, a rollback and a model change:
- `rm private` on another model than the one the group was tagged on may not reach its
  replies. The receipt then says so (`unmatched_private`); run it again on the first model.
- `rm private` done under a rolled-back (older) Ferry is undone by the next upgrade: the older
  one does not know the second key. Run it again after upgrading.
- A page tagged only while on the second model has no old-style key until a turn on the first
  one. A rollback before that turn does not see the page as private.
- Pins and hidden sets are not kept under a second key: after a rollback an older Ferry may
  not find them (the pages go out in place, nothing is lost) until the next upgrade. One MADE
  under the older Ferry is found again after the upgrade, unless its group holds a page in the
  same words as another page and the two versions count those differently: then make it again.

Marks made by an older Ferry are completed after an update: a private page whose line in the index
was not found then is looked for once more at the first request that carries it, and its gist goes at
the next curation. Observed causes: the reply's thinking was stripped by a model change, or the page
went from a list to a string. Precaution: a reminder in it changed (see below).

**Two curations at the same moment (before 2026-12-26).** If a page was made private while its conversation was being curated, and
another conversation's curation ran in that very moment (an emergency one after a 400), its line in the index could keep its words although
`status` said that it was done; and a line of the other conversation could show as `[private, N tokens]`. Not seen in life, only made in a test.
**Whoever marked pages private on such a version: run `ferry_tag.py add private --grep "..."` once more after the upgrade;** it takes the
words out if any were left. In the same versions the index line of a ka-thunked set
could go into a subagent's index and be missing from the mind's: `ferry_tag.py set show <set>` has the pointers. In every version, an emergency
curation after a 400 builds the index anew from the raw history: the set's own line is gone from it then, but its turns have
lines of their own, and `set show` still has the set's pointers.

**What Claude Code does to old messages: observed, and precaution.** On ONE model it was never seen to
drop or change a `<system-reminder>` in an old message: UNOBSERVED (as of 2026-12-25: 10 sessions,
about 640 request pairs, 2.1.353 and 2.1.285). These exist in case it ever does, and are not a sign that it did:
a reminder-only block is left out of the page key; a hidden page with another reminder goes back on
the wire; a late `private` finds its page all the same. OBSERVED: the newest message is a list and
the same message a string on the next request (same page key since version 3); a model change strips
thinking, and any change but opus-5-5 <-> opus-5-6 rewrites more (the table in §3).

**A pinned page is not in my context.** `ferry_tag.py receipts` has a `pin-off-wire` receipt, one per curated prefix, for
each pin that is wholly or partly off the wire, with the reason. Nothing is lost: `ferry_tag.py ls` shows its pointer, and
ferry-fetch brings the page. `ls` also has each pin's `state` now, `ls --json` is the same for a program (docs/PRIVATE-PINS.md §7). `waits for a place`: the mind is in one long run of tool calls; it rides again after the next
ordinary message. `the provider refused this request`: one reply only, written after a 400. `straddles the cut`: a curation cut inside its group; it rides again after the
next one. `reworded`: Claude Code rewrote some of its pages (a change of model, §3), so they are not the pinned ones: pin the
group again. A private pin is named there by its size only. No receipt, and still not there: half or more
of the turn's own pages were reworded or are gone; Ferry cannot tell that from another conversation.

**A turn in another conversation is hidden and nobody hid it.** A page is known by what it says, not
by its conversation. If another session holds a turn with the same words AND the same reply as a turn
in a ka-thunked set (`go on` / `done`), it is hidden there too. If its reminder differs it is
not: the archive does not hold that text, so there it stays on the wire, and nothing changes in the
conversation that hid it. If that other session hides the set too, the archive holds ITS text from then
on: the first session's pages are back on its wire, and it gets one receipt (`returned`) naming the set. Nothing is lost: `ferry_tag.py set show <set>` gives the pointers. To see it again, take that turn out of the set (`rm <set> --grep "..."`) or
re-thunk the set; either brings it back in both conversations.

**`tags config invalid: <field>`** (status.json `ok:false`, `/health.alarm`, an
`alarm` row; `/health.tags.state = config-error`, `reason` says why). The
proxy is UP with tags OFF -- a tags setting is never a dead port. Fix the named
field in the `"ferry"."tags"` block of `~/preferences.json` (`enabled` true or
false; `raw_size_alarm_chars` a positive whole number; `kill_switch` an
absolute path), then `ferry-restart`. The state is read at start, so a 200 turn
clears the alarm slot but the state stays `config-error` until the restart.
The alarm stands until tags are on again; a good turn does not end it. A worse one can have the alarm slot (docs/ALARMS.md, "Who has the slot"):
then this one is in its `others`, and its sentence in `tags_off`.

While tags are off, this way or by the kill switch (alarm `tags-kill-switch`): pages that WERE private stay private in
every curation (the store is read, nothing is written). **A page marked private meanwhile is NOT**: the op waits, and a curation puts the
page's first words into the index. `ferry_tag.py` asks the running Ferry and says so first, `NOT PROTECTED: tags are off
in the running Ferry (...)`, exit 5; `status` too. The same for `pin`, `yeet` and `ka-thunk`; exit 6 when no Ferry answers. Pins are
not on the wire, and hidden sets are back on it. All of it returns at the next start with a good block; words that got into
the index leave it at the mind's next request (with `--later`: at the next curation).

**`tags: N rule(s) left out, the rest of the tags layer is on`** [tags-rule]: a rule that only adds
something (a minimal rule, `keepalive-check`) is bad; it is off, everything else works.
`/health.tags.bad_rules` names it and says why, `ferry-canary` too. Fix the rule, then `ferry-restart`.
A rule that overrides a built-in kind still turns the whole layer off: without it the built-in kind
would act by its defaults and might discard what the rule keeps. `ferry-install` refuses either.
A rule the module does not act on (a non-builtin `text_prefix` / `text_regex` discard rule, a
`policy: yeet` kind) is left out with the reason `not implemented in this Ferry: <rule> (would be
silently ignored)`: remove the rule.

**The other tags alarm strings** (each is `/health.alarm.alarm`, status.json `ok:false`
and an `alarm` row unless the row says otherwise; `/health.alarm.kind` is in brackets;
`tools/ferry-canary` prints one `ferry-canary: TAGS <state or kind>: <reason> -- see
RUNBOOK §6` WARNING line for every `tags-*` kind, for pin starvation and for
`/health.tags.state` config-error / module-error / unreadable / missing, and exits 0
(never FAIL: the canary's exit drives restarts, and an alarm reaches a human, never
restarts the proxy; the alarm itself is in `/health.alarm` and `status.json`). The proxy
stays UP in every case.

| alarm string | what it means (the condition, from the code) | operator step |
|---|---|---|
| `tag-store-missing` [tags-store] | `tags.json` is absent while it demonstrably existed: this proxy wrote it and it is gone, or (at start) a file beside it proves a store (`tags.receipts.jsonl`, a `tags.json.corrupt.<ts>` / `tags.json.tmp.<pid>`, a `[private, ` index line in proxy-state.json, a private archive record). Fail closed: `/health.tags.state = unreadable`, `store = missing`, no overlay, no gist written, nothing persisted over the evidence; re-raised every `alarm_rearm_seconds` while it holds. | Restore the newest parseable `tags.json.corrupt.<ts>` (or a backup) as `tags.json`; it is adopted at the next request. To declare a fresh start instead (every binding, private ones included, is forgotten): `ferry_tag.py reset --confirm`. |
| `tag-store-unreadable` [tags-store] | `tags.json` changed on disk under the running proxy (its stat signature moved) and no longer reads: not JSON, the wrong schema, or it cannot be opened (a permission error); also raised while the store was set aside at start (`tags: sidecar unusable`). Fail closed as above (`state = unreadable`, `store = unreadable`). | Restore a parseable copy as `tags.json`, or fix its mode (0600, the mind's user); or `ferry_tag.py reset --confirm` for a fresh start. |
| `tags: sidecar unusable` [tags-sidecar] | At START `tags.json` did not parse or carried the wrong schema. It is set aside as `tags.json.corrupt.<ts>` and tags are OFF (`state = off:sidecar-corrupt`) for the life of the process. | Inspect the set-aside file, remove or repair it, `ferry-restart`: tags are off until then. |
| `tags module failed to start` [tags-module] | `ferry_tags.Tags(...)` raised at proxy start (a fixture under `tests/fixtures/tags` missing or disagreeing with its own example, a block shape the module rejects). `state = module-error`, tags off; `reason` names the exception. | Fix the ferry block or the fixtures under `tests/fixtures/tags`, then `ferry-restart`. |
| `tags: overlay refused: <why>` (also `...: pin re-insertion: <why>`, `...: withhold: <why>`) [tags-overlay] | The tag overlay for THIS request would have broken the body (`<why>`: `orphaned tool_result`, `roles would not alternate`, `the final turn would change`, `N messages would remain`, `a tool_use id would appear twice`). The overlay is dropped for this request only: the un-overlaid body ships, never a truncated one. | Nothing breaks; capture the request shape (the debug log line, the session) and file it: the fixture that reproduces it is the fix. |
| `tags: overlay dropped on retry` | The provider refused (400/413) a body Ferry had put tags on (pins, hidden sets, a minimal heartbeat), and it was sent once more without them; `cause` says which. Pins that were not on that one retry are named in a receipt (`pin-off-wire`). If the retry fails too, F13's own alarm follows (`upstream 400 and curation could not shrink...` or `upstream 400 TWICE...`). | Once: nothing, the next request has the tags again. Again and again: the debug log's line about the refusal says what the provider objected to (§0); a second 400 needs a human. |
| `ring-tail-unrecognised` [tags-ring-tail] | Three or more doorbell / chassis rings within `alarm_rearm_seconds` matched the wrapper but NOT a captured harness tail (`doorbell-ring-unrecognised-tail`, `chassis-kind-unrecognised`): each is KEPT on the wire with a `kept` tag row. Usually a Claude Code update changed the tail. | Re-capture a forwarded ring body (`tools/ring-tee.py`) and bump `harness_tail`. |
| `spool-untrusted` [tags-spool] | `tags.ops.jsonl` is not the proxy's to read: a symlink or not a regular file, owned by a uid other than this proxy's, or with any group / other permission bit set (not 0600). The spool is ignored whole (no op applied, none forgotten). | The alarm stands until the queue can be read; meanwhile ferry_tag.py queues nothing (exit 4) and says `NOT PROTECTED` of what waits in it. Look whether every line is the mind's, then `chmod 600` it as the mind's user, or remove it. |
| `pin_starvation` [pin-starvation] | `pinned_est + frame_est >= target - margin` (at a consume step and at every curation plan): with these pins curation cannot land below target. Held until the condition clears; under the kill switch it is relabelled `pin_starvation (suspended: kill switch)` [pin-starvation-suspended] and restored when the switch lifts. `ferry-canary` prints a `TAGS pin-starvation` WARNING line and exits 0 (no line while suspended); the alarm is in `/health.alarm` and `status.json` for a human. | Unpin (`ferry_tag.py ls`, then `unpin`) or raise `target`. |
| `tags: pin refused: budget` [tags-pin-budget] | A pin op would take `pinned_est + new_est` over the pin cap (`pin_budget_tokens`, default 25% of trigger). `pinned_est` counts only the pins whose pages RESOLVE in that request's history (a pin from another conversation cannot be re-inserted there, so it spends nothing); pins persist across sessions, and `/health.tags` shows `pinned_est` (the live session's), `pinned_total` (every pin in the store) and `pins` / `pins_live`; `ferry_tag.py quota` prints both. The op's receipt is `refused:budget` (`ferry_tag.py status` exit 3); nothing pinned. | Unpin something (`ferry_tag.py ls`; `ferry_tag.py unpin --ord A-B`) or pin less. |
| `set_thrash` [tags-set-thrash] | More than `set_op_max_per_window` (default 6) moving set ops (yeet, ka-thunk, re-thunk) in `set_op_window_seconds` (default 600). The op is `refused:set-thrash`; nothing written. | Wait for the window to pass, then re-issue the op. |
| `refused:capacity` (a receipt, not an alarm) | A ka-thunk whose set could not come back whole: `est(set) + frame + pinned + synopsis > target - margin`. Refused BEFORE any archive write or hide; the receipt names the four numbers; `ferry_tag.py status <op>` exits 3. | Unpin something, shrink the set, or raise `target`; then re-issue. |
| `queued ... pending-owner` (a receipt, not an alarm) | An `--ord` / `--last` op is counted in ONE owner's history (tags.view.json `views`: one recorded view per owner, session\|agent\|model...) and applies only at a request of that owner (or of the same session and agent after its model or tool count changed); another stream's request leaves it queued (`status` exit 1). The CLI picks the owner from `CLAUDE_CODE_SESSION_ID`; when that is unset (a terminal) and Ferry knows one conversation, that one is meant, and it says so (stdout `note:` and the receipt's `stamped_from`); with several, `--session ID` is required; a session Ferry has no history for yet is refused (exit 2). | Nothing, if the owner is live: its next request applies it. If the session it names has ended, re-issue the op from the live session (or `--owner <key>` from `tags.view.json` `views`). Since 2026-12-27 every op also has the conversation it was typed in, and one of another conversation waits in the queue file itself, with no receipt. |
| `tags: receipts not written` [tags-receipts] | Appending to `tags.receipts.jsonl` failed (an OSError: disk full, mode, a read-only mount). The decided ops stay queued and are decided again at each request. | Make `tags.receipts.jsonl` (and the data dir) writable by the mind's user; the ops then complete on their own. |
| `tags: private pins go to another provider` [tags-private-provider] | A page that is private AND pinned is re-sent verbatim to the provider this mind uses, as any pin (docs/PRIVATE-PINS.md). The proxy's upstream is now another host (`provider`) than the one the mind was told of when it pinned; `groups` pins are concerned. They ride as before. `tags: a private pin now rides to <host>` is the same where NO host was recorded for the pin (a synopsis page, or a store from before private pins): the host may never have changed. Said once per host, with a receipt `private-pin-provider`. | The mind decides: `ferry_tag.py unpin <selector>` for what this provider must not see. Nothing Ferry writes has changed. |
| `tags: a reset forgot private pages` [tags-reset-private] | `ferry_tag.py reset --confirm` was run and this proxy took it: the `private` marks it held (`private`: how many pages) are gone, and those pages get gists again at the next curation. Only said when the proxy was running at the reset; one started after it has nothing to compare with. | Meant: nothing. Not meant: `add private` them again before the next curation; the old file is `tags.json.reset.<ts>`. |
| `tags: an op is still waiting` [tags-op-waiting] | A tag op was asked for, and while it waited 3 heartbeats were sent FULL instead of minimal, which is what usually lets it be decided. It still waits, so something else holds it (`waiting`: its id, or `spool <file>:<size>`). Heartbeats are minimal again. Said once per op; for all ops together at most 9 heartbeats an hour go FULL. | `ferry_tag.py status <op_id>`. Then: another tags alarm; `tags.ops.jsonl` or `tags.receipts.jsonl` not 0600 or not this mind's; a curation that never ends (debug log). The op is not lost: it is decided when that is fixed. |
| `tags: a page is NOT private: ...` [tags-private-undone] / `tags: a page is NOT pinned: ...` [tags-op-undone] | An `add private` or a pin was decided and NOT applied (`ops`: the op ids and why, no text). The mind saw only `queued` when it asked, and may believe that it worked. (A pin refused for its size has `tags: pin refused: budget` instead.) Also raised as `tags: an op was NOT applied`: a synopsis of an unknown set, an op this Ferry does not know, a tag that only looks like a reserved word (`Private`, `privat`). The one about a pin or another op lives about one turn. **The one about a private mark stands**, over good turns and restarts (tags.json `private_undone`: op ids, times, page keys, no words; at most 50); how it ends: below, "How to end `tags-private-undone`". Both are only in `/health`, status.json and ferry-canary: the mind itself is not told, so its page (docs/PRIVATE-PINS.md) relies on `status`. | Tell the mind; `ferry_tag.py status <op id>` has the reason: `no-match` (no finished turn has those words, nor the one it was asked in; a turn in which ferry_tag.py ran is not searched, `--last` finds it), `history-changed` (ask again), `not-closed-group` (the turn is not finished, or is not one), `near-reserved-tag` (type the word exactly), `refused:subagent` (a helper asked; it cannot mark a page), `asker-unknown` (the command's output was hidden or cut: Ferry knows by it who asked; run it again in plain Bash, or add `--session ID`). |
| `tags: two writers` [tags-two-writers] | Another process wrote `tags.json` since this proxy last did. What it added (`taken_in`: private marks, decided ops, pins, sets) or changed was taken in before writing; where both changed one thing, this proxy's stays. A private mark the other one REMOVED comes back. The same alarm says `N private page(s) the file lacked were kept` when a whole file was taken over between two requests (an older Ferry wrote its memory over it, or a backup was restored) and it lacked marks this proxy holds; only `ferry_tag.py reset --confirm` forgets those. | Right after a restart: nothing, it is the old proxy finishing its last request. If it comes back, two proxies share one data dir: find the second (`lsof <data dir>/tags.json.tmp*`, `ps`) and stop it, or give it a data dir of its own. |
| `tags: hidden pages are back on the wire` [tags-set-returned] | Pages of a ka-thunked set (`sets`: name, groups, size) do not say any more what their archived records say: another `<system-reminder>` or command output in the same words. Raised only for the session that hid the set (another conversation or a subagent with the same words changes nothing), so it means Claude Code changed an old message, which is UNOBSERVED (as of 2026-12-25: 10 sessions, about 640 request pairs, 2.1.353 and 2.1.285): tell Hark or Crossing, with the version. The archive does not hold that text, so those groups ride the wire and are not hidden any longer; `ferry_tag.py set show <set>` says how many, and one receipt `returned` per set does. Said once. | `ferry_tag.py ka-thunk <set>` archives them as they are now and hides them. Watch the context: the pages count again. |
| `tags: state not written` [tags-persist] | A write of `tags.json` or `tags.view.json` (`file`) failed: a full disk, a permission, a read-only mount (`reason`). What the tags layer decided since the last good write is only in this proxy's memory and is lost if it stops now; an op whose decision could not be saved stays queued (`status` exit 1), and no op is decided until a write succeeds. Tried again at every request; raised at most once per `alarm_rearm_seconds`. | Free space, or fix the data dir's owner and mode, BEFORE any restart. The next request writes everything; then check that `ferry_tag.py status <op>` of any op queued meanwhile exits 0. |
| `TAGS kill-switch-unarmed` (a `ferry-canary` WARNING, not an alarm; exit 0) | Tags are enabled and `/health.tags.switch_dir_exists` is false: the kill-switch file's directory does not exist. Only a `ferry.tags.kill_switch` override can do this (the default lives in the data dir Ferry creates), so `touch <switch_path>` would fail and the switch would silently do nothing. | Create that directory, or point `ferry.tags.kill_switch` at a writable absolute path (or delete the override: the default is `<data dir>/tags-kill-switch`), then `ferry-restart`. To switch tags off now: `python3 proxy/ferry_tag.py kill-switch on` (this mind only). |
| `off:kill-switch` (a `/health.tags.state`, not an alarm) | The kill-switch file (`/health.tags.switch_path`) exists: master behaviour at the next request, no overlay, the spool unread (ops stay `queued`, `status` exit 1), the sidecar untouched. Deliberate: `ferry-canary` exits 0 and prints `tags off: kill switch (<path>)`. | Remove the flag file to turn tags back on; every overlay and queued op resumes at the next request. |
| `model-leak` [model-leak] (core, not tags: it fires with tags off or on) | On a NON-Anthropic upstream (OpenRouter, xAI, OpenAI; anything but api.anthropic.com) a request's `model` starts `claude-` (or `anthropic/claude`): a model alias is unpinned and a real Claude model is going THROUGH the provider at Anthropic prices. `/health.alarm` names the `model` and the `stream` (main / side / agent) of the first; every leaking request writes an `alarm` row with note `model-leak request: model=..; stream=..`. The request is never blocked or changed. The alarm outlives a 200 and clears after 20 consecutive requests whose model is not claude (`MODEL_LEAK_CLEAN_N`); a leak restarts the count. `ferry-canary` prints a `TAGS model-leak` WARNING and exits 0; the proxy is never restarted over it. | Pin every alias in the mind's launch/settings env: `ANTHROPIC_DEFAULT_HAIKU_MODEL`, `ANTHROPIC_DEFAULT_SONNET_MODEL`, `ANTHROPIC_DEFAULT_OPUS_MODEL`, `CLAUDE_CODE_SUBAGENT_MODEL` to the provider's model, then restart the mind. If Claude models through this provider are intended, declare `"allow_claude_models": true` in the `"ferry"` block of `~/preferences.json` (env `FERRY_ALLOW_CLAUDE_MODELS=1`) and `ferry-restart`: it silences the alarm and the rows. |

## Three things not to do to a long session (measured 2026-12-26)

- Don't remove or disable a tool that the session has used.
- On Claude Code 2.1.285, after a restart, wait until the MCP servers are connected before the first prompt, and never pass the
  first prompt on the command line.
- Don't downgrade Claude Code. (From 2.1.358 back to 2.1.285 there is a way, with conditions: next section.)

After any of these Claude Code sends some old tool inputs in another form, and the stored prefix no longer matches: the full raw history goes out.

## Updating a mind to Claude Code 2.1.358 (measured 2026-12-27)

Real clients through a real Ferry to a stub, synthetic sessions on opus-5-5, opus-5-6 and opus-4-8, Linux only.
2.1.358 sends the old messages of a 2.1.285 session unchanged, so the stored prefix matches. One exception: step 3.
Also one real session, a copy of Hark's (48 MB, opus-5-6, against a stub): curated from the first request on, and through a curation.

**Before**
1. **Update Ferry first**, `ferry-restart`, `ferry-canary` clean. Then Claude Code, never both at once.
2. **Switch tool search off**, before the first start on 2.1.358: in `~/.claude/settings.json`, `env`:
   `"ENABLE_TOOL_SEARCH": "false"`. Why: see "Tool search" below. Costs about 1,900 tokens more than on 2.1.285 (84 tools).
3. **On opus-5-6, if the session ever had a `/compact` or a boundary:** wait until two curations have happened
   since. Otherwise the full raw history goes out once (2.1.358 adds a small effort message at position 1).
4. **Stop the session and copy its transcript**; keep the copy until the mind has been well for some days:
   ```sh
   J=$(ls -t ~/.claude/projects/*/*.jsonl | head -1)    # check that it is the live session's id
   cp -p "$J" "$J.pre-358"
   ```

**Order:** one mind first, for a day. Then the others, one at a time.

**After the first turn**
- The mind's newest `main` row in `metrics.csv` says `injected`, `/health` has no alarm.
- On opus-5-6: the default effort is now medium, it was high. Want high: `/effort high`.
- After the first curation, ask the mind to name one of its MCP tools. If it can't, step 2 did not take effect.

**Way back to 2.1.285**
- Tool search was off the whole time (step 2): stop the session, install 2.1.285, resume. Measured clean on
  sessions that came from 2.1.285.
- The session has searched for tools, or `/effort` was used on opus-5-6: 2.1.285 sends some old messages in another
  form, and the full raw history may go out. Go back only if a curation has passed those turns, or put the copy
  of step 4 back. **With the copy, the turns since the update are missing from the session**, so keep the newer
  transcript too (Ferry's archive has only the turns that were curated).

### Tool search (`ENABLE_TOOL_SEARCH`)

2.1.358 has it on by default, also behind Ferry. (On 2.1.285 it is off behind Ferry, so all tools are always declared.)
With it on, the mind sees only the NAMES of its MCP tools and of some built-in ones, in one message near the start,
and the definition of a tool once it has searched for it, in the message with the search result.

**A curation takes those messages off the wire, and nothing brings them back.** After it the mind does not know which
tools exist, and has lost the definitions it had loaded. Nothing fails and no alarm is raised: the API accepts
such a request (two real requests, 2026-12-27, haiku-4-5). The tools still run when called and a new search finds them,
but the mind must know that they are there.

- **Every mind behind Ferry on 2.1.358: `"ENABLE_TOOL_SEARCH": "false"`.** Then every tool is declared in every request,
  and no curation can touch that.
- A session taken over from 2.1.285 keeps all its tools until its first `/compact`; then tool search switches itself
  on. So a mind can look well for weeks without the setting. Set it anyway.
- Don't change the setting in a session that has already searched: its old search results are sent in another form.
- **A mind that has lost its tools:** have it call ToolSearch with a word from the tool's name or purpose, or with
  `select:<full tool name>`.

## Switching a mind to a new model (Forge's wording, Hark's measurement, 2026-12-24)

**For a mind whose running Ferry does not report `page_key_version` 2 or higher, and for every change
but opus-5-5 <-> opus-5-6 whatever it reports.** For that pair with version 2, see §3 "Changing
models on a long session"; the cache rebuild and the shifted token counts below still apply.

Don't change a long-lived mind's model. If you
must, check raw_chars in the last request row of metrics.csv: above ~1.5M is a real
risk, and a boundary (tools/ferry-boundary) or a fresh session is the only mitigation; a
curation does not shorten the raw history. Hark (12-24): 737k on Opus 5.5 became
1.098M on the first Opus 5.6 request (over the 1M window; Claude Code halted). Cause (Hark, reproduced with a stub):
between those two Claude Code strips the old model's thinking blocks from the history;
Ferry's match hash includes them, so every assistant hash changes, the stored
curation no longer matches, and the full raw history ships. Expect one full cache
rebuild, and token counts that shift between models; watch the first curation after
the switch. The fix for that pair (thinking left out of the match hash, legacy hashes still
matched) is `page_key_version` 2 or higher. Other models change the history in more ways (the table in §3).
