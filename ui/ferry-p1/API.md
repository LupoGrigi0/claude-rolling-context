# Context Observatory v0.5: server API

The contract the tab modules code against. `server.py` 0.4.0 (v0.3.1 and v0.4 additions listed at the end), Python stdlib only, read-only, one
instance per mind (D-12). Examples show the SHAPE with made-up but realistic numbers. No content is
reproduced here.

## Conventions (all endpoints)

- No authentication: per-mind tools rely on the fleet-wide HACS authentication planned after Independence V2.
- **Version canary.** Every JSON response carries `schema` and `server_version`. v0.3 endpoints send
  `"schema": "ferry-observatory.v3"`. The v0.2 endpoints (`meta`, `series`, `witness`) keep
  `"schema": "ferry-p1.v2"` so the v0.2 page still works. Check `schema` before drawing. If it doesn't
  match, say "this page's server speaks X, this page expects Y" and draw nothing.
- **Times** are epoch seconds (float, UTC). **Tokens** are floats rounded to 0.1, because a share is a
  fraction. Round them for display.
- **Blank is not zero.** `null` means "not known / not applicable", never 0.
- **Errors**: `{"schema", "server_version", "error": "<short reason>"}` with HTTP 400/404/500. A 500
  returns the exception TYPE only, never data.
- **gzip**: responses over 8 KB are gzipped when the request sends `Accept-Encoding: gzip`, which
  browsers do on their own.
- **Read-only**: POST/PUT/DELETE/PATCH return 405.
- **Source state** (`source.state`): `ok` · `absent` · `unreadable` · `not_configured` (no
  `--transcript`). Name each one differently on the page.
- **Caching**: the transcript is parsed incrementally, line by line, and every derived view is cached on
  (inode, mtime, size). A cold parse of a 16 MB transcript takes about 0.5 s. A warm request takes
  about 25 ms. Polling every 5 to 10 s is fine.

## Static files

| path | serves |
|---|---|
| `/` | `index.html` |
| `/tabs/<name>.js` (`.css`, `.html`, `.json`, `.svg`) | files in `ui/ferry-p1/tabs/`. One flat level only. Names must match `[A-Za-z0-9_][A-Za-z0-9_.-]*`. |
| `/<name>.js`, `/<name>.css` | top-level files in `ui/ferry-p1/` (e.g. `/common.js`) |
| `/favicon.ico` | 204 No Content (the page carries its own inline SVG icon; this stops a console 404) |

JS is served as `text/javascript`, so `import` works as a native ES module. The CSP is
`default-src 'self'`, which allows no CDN.

---

## Event types and speakers

`type` is one of:
`human-terminal`, `human-web`, `doorbell`, `peer`, `hacs-message-read`, `task-notification`,
`system`, `mind-text-final`, `mind-text-narration`, `mind-thinking`, `tool-call:<tool name>`,
`tool-result`, `agent-return`, `compact-summary`, `ferry-index`, `other`, `private`.

- `private` replaces the real type of every D-01 event (see below).
- `ferry-index` appears as ONE synthetic event per Ferry injection that reached the main chain, and as
  one layer in `/window`.
- `tool-call:<name>`: group these by prefix in the legend (`tool-call:*`). Names are open-ended.

`speaker` is one of: `mind`, `human`, `other-minds`, `tools`, `system`, `ferry`, or `null` (private).

**v0.4 renamed the ids** (names are config, not code): `user-lupo-terminal` → `human-terminal`,
`user-lupo-web` → `human-web`, `zara-text-final` → `mind-text-final`, `zara-text-narration` →
`mind-text-narration`, `zara-thinking` → `mind-thinking`; speakers `zara` → `mind`, `lupo` → `human`;
Voice registers `zara-final` → `mind-final`, `zara-narration` → `mind-narration`, `lupo-terminal` →
`human-terminal`, `lupo-web` → `human-web`. **No number changed**: every number in `/events`, `/window`,
`/voice`, `/archive`, `/series` and `/witness` is identical to v0.3.2 once the ids are mapped (checked
2026-11-28 against the live transcript, two servers side by side: 36,347 and then 36,564 numbers in two runs, 0 differing paths;
control: the raw, unmapped `/events` of the two servers differ, so the comparison is not vacuous). The server emits only the
new ids. v0.4 published the old → new table in `/meta` as `type_aliases` for one version; v0.5 removed it
(a page still reads the key if an older server sends it). No endpoint takes an id as input, so there is nothing else to accept.

How events are classified (from `origin.kind`, then string markers):

- `human-terminal`: human typed.
- `human-web`: a peer message carrying the web-bridge marker (`--web-mark`; default empty = off).
- `doorbell`: a HACS channel push. Its speaker is `human` if the `from` attribute contains `--human-match` (default empty = off), otherwise
  `other-minds`.
- `hacs-message-read`: the result of a HACS read tool (`drain_events`, `read_message`, `get_message`,
  …). Speaker `other-minds`.
- `agent-return`: the result of `Agent`/`Task`/`Workflow`. Speaker `other-minds`.
- `tool-result`: any other tool result. Speaker `tools`.
- `mind-text-final`: text in an API call that ended `end_turn`.
- `mind-text-narration`: text in an API call that ended `tool_use`.
- Slash/local commands, interrupts, and system records: `system`.

## Privacy (D-01)

An event is `private: true` ("private by name or diary call") when one of these holds:

- its tool name contains `diary` or `recover_context`;
- its tool input (Write content, Bash command, Edit text, and any path) contains a HACS diary call name
  (`add_diary_entry`, `get_diary`, `recover_context`), `diary.md`, a `diary-*.py` script, or `private_PIA`
  (spec 43 D.1: Lodestone writes an entry as a small script, then runs it; no tool name says "diary");
- it is the result of such a call.

**Content can still be private.** A call that names none of these but reads diary text back (a Read or
a shell cat of a file not named like a diary) is NOT caught. A count of 0 private events never means
"nothing private".

A private event is served as:
`{"type": "private", "speaker": null, "chars": null, "private": true, "tokens": <size>, ...}`.
Its position (`i`, `seq`, `ts`) and size are kept. It has no content, no tool name, no model and no
voice metrics. Draw it as an opaque grey layer with its size only. `/event/<seq>` returns
`content: null` for it. In `/archive`, a private line has `gist: null`. Render it as
"[private, N tokens]".

The rule over-includes on purpose. A Bash command or a brief that only mentions `diary.md` is private
too.

---

## Declaring private paths

*(v2 ship card rows P1-P6, 2026-12-08.)* A mind declares what is private in its **own** `~/preferences.json`
(or `--preferences PATH` / `FERRY_UI_PREFERENCES`), next to the `ferry` block. The server only reads it; it never
writes it.

```json
"observatory": {
  "default": "withhold",
  "safe_paths": ["~/documents", "~/projects"],
  "private_paths": ["~/documents/private_PIA/**", "~/diary.md", "~/handoffs/**", "~/wake/**",
                    "~/.claude/**", "~/mail/**"],
  "private_events": [1234]
}
```

- **`default: "withhold"`** (default-deny): every event that touches a path (a tool's `file_path`/`path`, a Glob
  pattern, any path-like word in a Bash command) is private **unless every path it touches is under a safe path**.
  Events that touch no path (conversation, thinking) follow the v1 rules. **`default: "show"`**: the v1 rules plus
  `private_paths`. A block with no `default` means `withhold`.
- **`private_paths` always win**, over a safe path and in both modes. A path named anywhere in a tool's input (an
  agent prompt, a Write's content) or in a tool's **result** makes that record private.
- Matching is by **path components**, after `~`/`$HOME` expansion, relative paths resolved against the record's
  `cwd`, `..`/`.`/`//` folded, and against the symlink-resolved form as well: `~/client-a` never covers `~/client-a-work`;
  a link into `~/client-a` is private; a link out of a safe dir is not safe. A trailing `/` or `/**` is accepted; any
  other wildcard is not.
- **`private_events`**: single events by `seq` (the transcript line number). A marked tool call takes its result
  with it. Every non-private `/api/v1/event/<seq>` carries `mark_private.line`, the exact line to add.
- **Fail closed.** No file, or no `observatory` block: `show` (v1 behaviour). A block that is present and invalid
  (bad JSON, a misspelt or unknown key, an unknown mode, a relative path, a mid-path wildcard, a non-integer seq)
  or a file that cannot be read: every event with a path or a command is withheld, and the page says
  "privacy rules could not be read — withholding" with the reason.
  Only for a mind that declared privacy: `--privacy-required` (env `FERRY_UI_PRIVACY_REQUIRED=1`; then a missing
  file or block withholds too), or a valid block read since the server started. Otherwise a broken file shows,
  with `privacy.degraded: true` and "privacy rules could not be read; this mind has no declared privacy, showing".
- **Retroactive.** The file is re-read whenever it changes; the transcript and the archive are re-weighed from
  scratch under the new rules. Declaring later protects the past.
- **Archive gists.** An index gist is withheld (`gist: null`, `role: null`, `gist_withheld: "[private, N tokens]"`)
  when its archive line, the transcript event it came from, or the gist's own text falls under the rules.
- **Private means size only**: no content, time, duration, speaker, tool, metrics or gist. `/meta`, `/events` and
  `/archive` carry `privacy: {state, mode, fail_closed, degraded?, declared: {counts}, message?, why?}`; the declared paths
  themselves are never served.
- **The knowledge map** (not built yet) must ingest through `map_ingest_files(rules)`: only files under a safe path
  (in both modes), never a declared private path, never a diary, `private_PIA`, credential-like name, `.claude`,
  `.ssh`, `mail`, `handoffs`, `wake`, `keepsakes`, `memory-books`, `gestalt.md` or `preferences.json`, and nothing
  when the rules failed closed.
- Proof: `python3 tests/run_all.py --only P1,P2,P3,P4,P5,P6` (each row with a control that must fail).

## `GET /api/v1/events[?after_i=N]`

One record per transcript **event** on the live leaf chain since the last compaction boundary.
Attachments, abandoned branches and sidechains are excluded. Two kinds of synthetic event are added: a
`ferry-index` event wherever a main-chain reading dropped after a Ferry curation, and an `other` event
for a drop with no curation before it.

`after_i=N` returns only events with `i > N`, for incremental polling. Use `i` as the x-axis: it is
the ordinal on the event axis. `seq` is the jsonl line number, and it is `null` on synthetic events.

```json
{
  "schema": "ferry-observatory.v3", "server_version": "0.3.0", "generated_at": 1795736124.6,
  "source": {"state": "ok", "bytes": 16432231, "mtime": 1795735652.9, "lines": 6649, "partial_tail_bytes": 0},
  "boundary": {"seq": 2894, "ts": 1789175409.8},
  "leaf": {"seq": 6649, "ts": 1795735652.7},
  "last_prompt_leaf_on_chain": true,
  "definitions": {"event": "...", "main_chain": "...", "tokens": "...", "seq": "...", "i": "..."},
  "counts": {
    "events": 1399, "events_synthetic": 2,
    "by_type": {"tool-call:Bash": 200, "mind-thinking": 315, "private": 26, "ferry-index": 1},
    "by_provenance": {"measured-share": 1355, "estimate:2.7": 42, "measured: main-chain readings": 2},
    "private": 26, "attachments_weighed_not_listed": 422, "attachment_tokens": 103294.0,
    "readings": 379,
    "intervals_by_kind": {"measured": 375, "shrink": 2, "model-change": 1, "before-first-reading": 1, "after-last-reading": 1},
    "unattributed_tokens": 0.0, "chain_records": 1819,
    "transcript": {"lines": 6649, "parse_errors": 0, "conversation_records": 3507}
  },
  "latest_reading": {"t": 1795735644.9, "ctx": 563714, "seq": 6638, "model": "claude-opus-5-5"},
  "model_changes": [{"t": 1795650120.2, "seq": 4822, "from": "claude-opus-5", "to": "claude-opus-5-5"}],
  "curations": [{
    "cycle": 1, "t": 1795669540.0, "seq": 396, "trigger_ctx": 816522, "evicted_estimate": 331452,
    "target": 600000, "trigger": 800000, "basis": "main chain = ...",
    "main_before":            {"t": 1795669355.3, "ctx": 814167, "seq": 5879, "model": "claude-opus-5-5"},
    "peak_while_waiting":     {"t": 1795670762.2, "ctx": 876520, "seq": 6129, "model": "claude-opus-5-5"},
    "last_main_before_relief":{"t": 1795670762.2, "ctx": 876520, "seq": 6129, "model": "claude-opus-5-5"},
    "relief":                 {"t": 1795671726.4, "ctx": 390836, "seq": 6135, "model": "claude-opus-5-5"},
    "time_to_relief_s": 2186.4, "growth_while_waiting": 62353, "undershoot": 209164,
    "relief_after_next_curation": false,
    "planned_landing": null, "planned_landing_requires": "F2 (a planned-landing column in metrics.csv)"
  }],
  "events": [
    {"i": 17, "seq": 2924, "ts": 1789175500.1, "type": "tool-call:Agent", "speaker": "mind",
     "chars": 1652, "tokens": 611.8, "provenance": "measured-share",
     "ctx_before": 80211.0, "ctx_after": 80822.8, "private": false,
     "model": "claude-opus-5", "reading": 80211, "dur_s": 41.3},
    {"i": 18, "seq": 2925, "ts": 1789175541.4, "type": "agent-return", "speaker": "other-minds",
     "chars": 1071, "tokens": 396.6, "provenance": "measured-share",
     "ctx_before": 80822.8, "ctx_after": 81219.4, "private": false, "tool": "Agent", "dur_s": 2.0},
    {"i": 510, "seq": 4476, "ts": 1791500000.0, "type": "private", "speaker": null, "chars": null,
     "tokens": 912.4, "provenance": "measured-share", "ctx_before": 401000.0, "ctx_after": 401912.4,
     "private": true, "dur_s": 3.1},
    {"i": 1208, "seq": null, "id": "ferry-2", "synthetic": true, "ts": 1795671726.4,
     "type": "ferry-index", "speaker": "ferry", "chars": null, "tokens": null,
     "provenance": "measured: main-chain readings", "ctx_before": 880384.4, "ctx_after": 390836,
     "delta": -489548.4, "private": false, "cycle": 1, "reading_seq": 6135,
     "note": "Ferry's curated prefix reached the main chain", "dur_s": 0.0}
  ]
}
```

Per-event fields:

| field | meaning |
|---|---|
| `i` | ordinal on the event axis (0..n-1). Use it for the x-axis. |
| `seq` | jsonl line number (1-based). `null` on synthetic events. This is the key for `/event/<seq>`. |
| `ts` | record timestamp. |
| `type`, `speaker` | see above. |
| `chars` | visible characters weighed (text, tool input JSON, tool result text). Thinking is 0, because its text is not in the file. `null` when private. |
| `tokens` | the event's size (see weigh-the-truck below). `null` on synthetic events. |
| `provenance` | `measured-share`: the interval total is exact and the split is estimated by chars. `estimate:2.7`: chars/2.7, used when no usable pair of readings brackets the event. `measured: main-chain readings`: synthetic events, where both ends are readings. |
| `ctx_before`, `ctx_after` | running context around the event. Within a measured interval this runs from one exact reading to the next and lands on it exactly. |
| `reading` | present only when this event starts an API call: the EXACT main-chain reading for that call. Use it for a candle's wick and for solid markers. |
| `delta` | synthetic events only: `ctx_after - ctx_before`. Negative means a shrink. |
| `model` | assistant events: the model. Use it for D-07 seams (also in `model_changes`). |
| `tool` | tool-result / hacs-message-read / agent-return: the name of the paired call. |
| `images` | number of images in the record. Their tokens are NOT in `chars`. |
| `weight_basis` | mind-thinking: how its weight was set (`output_tokens - visible/2.7`, or `none`). |
| `wire: false` | system bookkeeping records (turn_duration, away_summary, …) that never reach the model. They weigh 0. |
| `dur_s` | seconds until the next event on the chain. For a tool call, that is roughly its run time. |
| `private` | D-01 flag. |

**Weigh the truck.** Main-chain readings are the non-sidechain assistant records on the live chain,
one per `requestId`: `input + cache_creation + cache_read`. Each transcript record belongs to the
interval that ends at the first reading whose API call **starts after** it. When the readings at both
ends of an interval are the same model and the delta is ≥ 0, the delta is shared over the interval's
records by weight. Weight is visible chars. For thinking, weight is `(output_tokens - visible
chars/2.7) × 2.7`. Attachments take their share of the delta but are not listed as events. The
interval is `estimate:2.7` (chars/2.7) when any of these holds:

- it is before the first reading after the boundary (anchored back from that reading);
- it is after the latest reading (tail);
- a model change sits between its readings (D-07);
- the context shrank across it.

**Curations / time-to-relief** are computed on the MAIN CHAIN, which is the transcript's own main-loop
usage. Ferry's `interleaved` label is not used. The fields:

- `relief`: the first main-chain reading after the curation row that is below `target`;
- `time_to_relief_s`: `relief.t - t`;
- `growth_while_waiting`: `peak_while_waiting.ctx - main_before.ctx`;
- `undershoot`: `target - relief.ctx` (draw it as regret).

While relief is pending, `relief` is `null` and `relief_state` says so. The same list is also in
`/api/v1/witness` as `curations_relief`, built from all witness points, for the Tide tab.

## `GET /api/v1/event/<seq>`

The content of one event, re-read from disk on request. It is never cached and never logged.

```json
{"schema": "ferry-observatory.v3", "server_version": "0.3.0", "generated_at": 1795736200.0,
 "seq": 6288, "ts": 1795700000.0, "private": false, "type": "tool-result", "tokens": 15601.2,
 "provenance": "measured-share", "tool": "Bash",
 "parts": [{"kind": "tool_result", "text": "<up to 20000 chars>", "chars": 42098,
            "truncated": true, "note": "truncated at 20000 of 42098 chars"}]}
```

- `parts[].kind` is one of `text`, `tool_input` (pretty JSON), `tool_result`, `thinking` (`text: null`,
  note "not recoverable"), or `image` (`text: null`). A tool result can carry `is_error: true`. System
  records carry `subtype`.
- Tool inputs and results are cut at 20,000 chars. Other text is cut at 100,000. `truncated` and `note`
  say so.
- **Private**: `{"private": true, "type": "private", "content": null, "note": "private (D-01): ...", "tokens": N}`.
  There are no `parts`.
- 404: no such event on the live chain since the boundary (that includes attachments). 400: `seq` is
  not an integer.

## `GET /api/v1/window`

What the window holds now: the **Now** tab's vessel.

After a Ferry injection has reached the main chain, the window is:

- the injected index as ONE layer (`ferry-index`, drawn as the bottom band "carried by Ferry: the index
  of what was yeeted");
- every event after the **archive cut**, which is the newest transcript record whose tool id appears in
  Ferry's archive.

Before any injection reaches the main chain, the window is every event since the compaction boundary.

```json
{"schema": "ferry-observatory.v3", "server_version": "0.3.0", "generated_at": 1795736153.0,
 "source": {"state": "ok", "...": "..."},
 "basis": "events after the newest transcript record whose tool id is in Ferry's archive ...",
 "archive_cut_seq": 4858, "ferry_injection_reached_main_chain": true, "start_after_seq": 4858,
 "latest_reading": {"t": 1795735644.9, "ctx": 563714, "seq": 6638, "model": "claude-opus-5-5"},
 "declared_window": 1000000, "pct_of_declared_window": 0.5637,
 "setpoints": {"trigger": 800000, "target": 600000, "source": "last proxy_start note in metrics.csv"},
 "totals": {
   "events_tokens_to_latest_reading": 565563.1, "harness_attachments_tokens": 22911.0,
   "ferry_index_tokens_estimate": 22230.7, "sum_of_layers": 610704.8,
   "residual": -46990.8, "residual_label": "...", "residual_negative": true,
   "thinking_before_injection_tokens": 156824.2,
   "residual_if_thinking_before_injection_dropped": 109833.4, "thinking_hypothesis": "HYPOTHESIS ...",
   "tail_events_tokens_estimate": 1294.0, "tail_attachments_tokens_estimate": 0.0,
   "now_estimate": 565008.0, "now_label": "latest reading + chars/2.7 for records written after it"},
 "by_type":    {"mind-thinking": {"n": 203, "tokens": 184288.4, "share_of_latest_reading": 0.3269}},
 "by_speaker": {"mind": {"n": 450, "tokens": 334828.2, "share_of_latest_reading": 0.594},
                "private": {"n": 16, "tokens": 24923.6, "share_of_latest_reading": 0.0442}},
 "layers": [
   {"type": "ferry-index", "speaker": "ferry", "seq": null, "i": null, "tokens": 22230.7,
    "provenance": "estimate:2.7", "private": false, "note": "carried by Ferry: the index of what was yeeted"},
   {"i": 667, "seq": 4860, "ts": 1795650187.8, "type": "mind-thinking", "speaker": "mind",
    "tokens": 812.0, "provenance": "measured-share", "private": false, "before_injection": true}
 ]}
```

- `layers` are oldest first. Newest-at-top is a drawing choice. Merging small runs is the page's job.
  Every layer carries `i`/`seq`, so a click can call `/event/<seq>`.
- **Residual** = latest reading − sum of layers. It stands for the frame (system prompt + tool
  definitions) plus whatever the transcript cannot see. It is **not measured**. When it is
  **negative** (it is, today), the layers over-count. The leading hypothesis is that thinking written
  before the injection was not carried into the full-history request. Those layers carry
  `before_injection: true`. Draw them hatched or ghosted and label them HYPOTHESIS. Never hide a
  negative residual.
- `by_*` `share_of_latest_reading` is tokens divided by the latest exact reading. Shares can sum past 1
  when the residual is negative.
- The `private` key in `by_speaker` collects private layers, whose speaker is withheld.

## `GET /api/v1/archive`

Ferry's archive summary plus the pointer index. Archive bodies are never served. Gists come from
`proxy-state.json` (Ferry's own 80-char index lines). Private lines get no gist.

```json
{"schema": "ferry-observatory.v3", "server_version": "0.3.0", "generated_at": 1795736174.8,
 "state": "ok",
 "files": [{"name": "archive_20261126.jsonl", "bytes": 1331173, "mtime": 1795669540.8, "lines": 594,
            "roles": {"user": 204, "assistant": 204, "system": 186}, "private_lines": 10,
            "archived_ts_min": 1795669540.0, "archived_ts_max": 1795669540.0, "parse_errors": 0,
            "batches": [{"first": 1, "last": 594, "batch_chars": 1325808, "ts": "2026-11-26T05:05:40Z"}],
            "tokens_estimate": 322827.8,
            "by_kind": {"user:tool_result": {"n": 175, "tokens_estimate": 90000.0}}}],
 "index": {"state": "ok", "bytes": 74383, "mtime": 1795669576.9, "compressions": 1, "original_hashes": 594,
           "prefix_chars": 60023, "prefix_tokens_estimate": 22230.7, "unparsed_lines": 0, "error": null,
           "source": "proxy-state.json ..."},
 "entries": [{"file": "archive_20261126.jsonl", "line": 12, "role": "user", "gist": "<<=80 chars>",
              "private": false, "tokens_estimate": 410.2, "in_archive": true,
              "pointer": "archive_20261126.jsonl#L12", "fetch": "ferry-fetch 'archive_20261126.jsonl#L12'"},
             {"file": "archive_20261126.jsonl", "line": 40, "role": "assistant", "gist": null,
              "private": true, "tokens_estimate": 233.0, "in_archive": true, "pointer": "...", "fetch": "..."}],
 "ranges": [{"file": "archive_20261126.jsonl", "from": 1, "to": 200, "n": 200, "pointer": "...#L1-L200",
             "fetch": "ferry-fetch '...#L1-L200'", "private_lines": 3}],
 "transcript": {
   "archive_cut_seq": 4858, "basis": "...",
   "archived":  {"n": 683, "tokens": 380753.4, "first_ts": 1789174960.9, "last_ts": 1795650156.9,
                 "first_seq": 2895, "last_seq": 4858, "by_type": {"tool-call:Bash": {"n": 109, "tokens": 51000.0}}},
   "in_window": {"n": 714, "tokens": 566857.1, "first_ts": 1795650187.8, "last_ts": 1795735652.7,
                 "first_seq": 4860, "last_seq": 6649, "by_type": {}},
   "check_tool_events_before_cut_missing_from_archive": 0, "check_tool_events_before_cut": 375}}
```

- `state` is `ok`, `not-yet-created` (Ferry has never curated), or `unreadable`. `index.state` uses the
  same values.
- `ranges` appear only when Ferry collapsed older index lines into `[archived] N turn(s)` ranges
  (beyond `FERRY_INDEX_DETAIL_LINES`).
- Archive `tokens_estimate` is the visible chars of each archived wire message divided by 2.7. It
  excludes thinking signatures, so it is lower than Ferry's own `batch_chars`. The `transcript` side is
  weighed by the same method as `/events`. Use `transcript.archived` against `transcript.in_window`
  for the two bars of the Yeeted tab on one time axis.

## `GET /api/v1/voice`

Tier A metrics per event. They are deterministic: the same text gives the same numbers, with no LLM
(D-09). There are four registers, and they are **never pooled** (D-06).

```json
{"schema": "ferry-observatory.v3", "server_version": "0.3.0", "generated_at": 1795736200.0,
 "label": "HYPOTHESIS: no noise floor measured yet (D-02, D-06). Per-event readings are state, not trait.",
 "lexicon": "voice-lex-1", "method": "...", "registers": {"mind-final": "...", "...": "..."},
 "never_pooled": "...", "other_minds": "not shown (D-01: opt-in)",
 "points": {
   "mind-final": [{"i": 40, "seq": 3068, "ts": 1789180000.0, "n_words": 291, "n_sentences": 19,
                   "valid": true, "mattr": 0.8412, "mean_sentence_len": 15.32, "question_rate": 0.0526,
                   "hedge_density": 0.344, "booster_density": 0.687, "i_rate": 2.405, "we_rate": 0.344,
                   "you_rate": 1.718, "modal_density": 1.031}],
   "mind-narration": [{"i": 52, "seq": 3115, "ts": 1789181000.0, "n_words": 28, "valid": false, "...": "..."}],
   "human-terminal": [], "human-web": []},
 "seams": [{"kind": "shrink", "i": 443, "ts": 1791001678.3, "cycle": null},
           {"kind": "model-change", "i": 668, "ts": 1795650120.2, "from": "claude-opus-5", "to": "claude-opus-5-5"},
           {"kind": "curation", "i": 1208, "ts": 1795671726.4, "cycle": 1}],
 "counts": {"mind-final": {"points": 67, "valid": 56}, "mind-narration": {"points": 106, "valid": 3}}}
```

- `i` is the same axis as `/events`, so Voice and Events line up.
- `valid: false` means fewer than 100 words. Draw it hollow ("too short to trust"), never solid. When
  `n_words` is 0, every metric is `null`.
- Densities and rates are per 100 words. `question_rate` is the share of sentences ending in `?`.
  `mean_sentence_len` is words per sentence. MATTR uses a 50-word window. Under 50 words it falls back
  to plain TTR, and such a point is invalid anyway.
- Before counting, the text drops fenced code, inline code, URLs/emails and `<tags>`. For `human-web`,
  only the text after the web-bridge marker is used. Word lists are in `server.py` under
  `VOICE_LEXICON_VERSION`. If they change, the version changes.
- Seams: `curation` is a Ferry injection reaching the main chain (D-08). `model-change` is D-07.
  `shrink` is a main-chain drop no curation was matched to (classify_shrinks). Draw all three through both lanes.
- Private events never get metrics. Other minds are not shown.

## v0.2 endpoints (unchanged shape)

`/api/v1/meta`, `/api/v1/series`, `/api/v1/witness`: see `README.md`. Two additions:

- `server_version` on every response;
- `witness.curations_relief`: the same shape as `events.curations`, built from the witness's main-loop
  points.

The Tide and Ferry tabs use these.

---

## v0.3.1 additions (integration, 2026-11-27)

All additive. The schema strings are unchanged; `server_version` is `0.3.1`. Each one answers a "needs"
item from a tab builder's report.

| where | field | what it is | asked for by |
|---|---|---|---|
| `/events` | `events[].gap_before_s` | seconds since the previous event started (`null` on the first). A gap over `definitions.gap_seam_s` (600 s, the spec's 10 min) is drawn as a seam. | Events, Voice |
| `/events` | `?fields=a,b,c` | return only these fields per event (`i` always included); the response says `fields`. Names must match `[a-z_]{1,32}`. | Voice |
| `/window` | `layers[].chars`, `layers[].dur_s` | the event's weighed characters (`null` when private) and its duration, so a tooltip needs no second call | Now |
| `/archive` | `entries[].seq`, `entries[].ts` | the transcript record the archive line came from, matched by tool id and role (assistant `tool_use` id, user `tool_result` id). Plain-text lines carry no tool id, so they stay `null`: today 350 of 594 match. `entries_matched_to_transcript` counts them. | Yeeted |
| `/archive` | `ranges[].tokens_estimate` | characters ÷ 2.7 over the range's lines; `null` if any line of the range is missing from the archive file | Yeeted |
| `/witness` | `compactions[]` | `{t}` for each `compact_boundary` system record (main chain only). Timestamps only: the line is decoded, the timestamp copied, the rest dropped. | Tide |
| `/witness` | `shrinks[]`, `shrinks_rule`, `shrinks_kinds` | every main-chain drop: consecutive same-model readings, the later more than 20,000 lower; a drop a curation explains counts at any size (a landing above target may take off less than a quarter), any other drop only when the later is also below 75% of the earlier. `{t, t_prev, from, to, kind, label, curation_ts, cycle, target, landed_vs_target}`. v0.6.2: ONE classifier (`classify_shrinks`) for witness, Tide and Events. `kind` = `ferry` (a curation row in `(t_prev, t]`, or the most recent unmatched curation since the previous shrink: the curated prefix lands on the next full-history request, maybe many minutes later; `curation_ts` names it), `compaction` (a boundary in `(t_prev, t]`), `unknown` (metrics.csv unread: could not look) or `unexplained` (nothing explains it; NOT a claim about who made it). `label` is what every surface prints: `Ferry`, `compaction`, `cause unknown (could not look)`, `unexplained drop`. | Tide, Events |
| `/witness` | `curations_relief[].relief`, `landed`, `landed_vs_target` | v0.6.2: "felt it" = the FIRST shrink attributed to that curation (above or below target). `landed_vs_target` = landing − target (+ above, − under); `undershoot` = its negative. `/events` `curations[]` carries the same. | Tide, Events |
| `/witness` | `model_changes[].jump`, `.label`, `model_jump_rule` | D-07: within one request of a model change, a reading ≥ 5% and ≥ 5,000 above the one before it. `label` = "model changed — tokenizer may count differently", else null. A label only: no size is claimed. | Tide |
| `/events` | synthetic events: `kind`, `curation_ts`, `label` | the same classifier's answer for that drop (`/witness` `shrinks[]`, matched by reading time). A drop under the shrink rule is `kind: "dip"`, not classified. | Events |
| `/voice` | `axis` | `{n_events, i0, i1, t0, t1, gap_seam_s, gaps:[{i, gap_s, ts}]}`: the event axis and its seams, so Voice draws without `/events` | Voice |

Declined, with the reason:

- **The injected index text for a Ferry candle** (`/event?id=ferry-N`). The index carries Ferry's one-line
  note for every archived line, including the private (D-01) ones, which `/archive` withholds. Serving it
  raw would leak those notes. The Events tab's Ferry candle links to the Yeeted tab, which shows the notes
  with private ones withheld.
- **Per-interval attachment positions in `/window`.** Attachments stay one total ("spread through, not
  listed"). Placing them would need one layer per attachment record; not needed for any question the spec asks.


---

## v0.4 additions (foundation, 2026-11-28)

`server_version` is `0.4.0`; the schema strings are unchanged. Additive, except the id rename above.

### Names and identity are config

| flag | env | default (= the value v0.3 hardcoded) | what it sets |
|---|---|---|---|
| `--mind` | `FERRY_UI_MIND` | the unix user (`Zara-c207`) | the mind's full name |
| `--mind-label` | `FERRY_UI_MIND_LABEL` | `--mind` without a trailing `-xxxx` (`Zara`) | the short name in labels |
| `--glyph` | `FERRY_UI_GLYPH` | from `--profile` | the mind's mark |
| `--color` | `FERRY_UI_COLOR` | from `--profile` | the mark's colour; only `#rgb` / `#rrggbb` is served |
| `--profile` | `FERRY_UI_PROFILE` | `~/.claude-mirror/profile.json` (`''` = none) | the web mirror's `{glyph, color}` |
| `--human` | `FERRY_UI_HUMAN` | `human` | the human's name |
| `--web-mark` | `FERRY_UI_WEB_MARK` | empty (off) | marks a peer message as the human's (`human-web`) |
| `--human-match` | `FERRY_UI_HUMAN_MATCH` | empty (off) | a doorbell whose `from=` contains it is the human's |

A flag beats its env variable; both beat the default. With nothing set, classification is exactly v0.3's.

### `/api/v1/meta`: `identity`, `context`

```json
{"identity": {"mind": "Zara-c207", "mind_label": "Zara", "glyph": "✳", "color": "#05336b",
              "glyph_source": "profile", "color_source": "profile", "human": "Lupo",
              "web_mark": "[Lupo@web via web-bridge]", "human_match": "lupo",
              "profile": {"path": "/…/.claude-mirror/profile.json", "state": "ok"}},
 "context": {"state": "ok", "t": 1795905553.2, "ctx": 698879, "seq": 7271, "model": "claude-opus-5-5",
             "basis": "latest exact main-chain reading in the transcript (input + cache_creation + cache_read)"}}
```

- `identity.profile.state`: `ok` · `absent` · `unreadable` (with `error`, the exception type) ·
  `not_configured`. An absent profile is a state, not a fault: glyph and colour are then `null` and the
  page shows the name's initial.
- `context` is the number `/events` and `/window` call `latest_reading`, from the cached derivation (no
  extra parse). `state` is `not_configured` without `--transcript`, otherwise the transcript's state or
  `no_reading`. The title-bar battery and the live favicon read it. A v0.3 server has no `context`; the
  page then asks `/api/v1/events?after_i=999999999&fields=i` for its `latest_reading` (a tiny response).

## v0.5 additions (v1 finish, 2026-11-30)

`server_version` is `0.5.1`. Shapes only grow, with one announced removal: `/meta` `type_aliases` (the v0.3 → v0.4
id table, promised for one version in v0.4) is gone in 0.5.1. A page that reads it treats it as optional.

0.5.1 (fix round, 2026-11-30): the private rule also matches diary calls and diary scripts in the tool input
(spec 43 D.1, see Privacy); the server imports and runs without `pwd` / `os.getuid` (Windows, D.2).

### `/api/v1/meta` `identity`: pronouns and the collaborator

```json
{"identity": {"mind": "Kestrel-4e7a", "mind_label": "Kestrel",
              "pronouns": null, "pronouns_source": null,
              "human": null, "human_pronouns": null, "...": "as v0.4"}}
```

- `pronouns`: `{"subject", "object", "possessive"}` (free text, each <= 24 chars, a slot may be null) or
  `null`. From `--pronouns a/b/c` / `FERRY_UI_PRONOUNS` (`pronouns_source: "flag/env"`), else the
  mind's own profile's `"pronouns"` (object, or `"a/b/c"`; `"profile"`), else `null`. **null means no
  pronoun**: the page uses the name in every slot.
- `human`: the collaborator's name from `--human` / `FERRY_UI_HUMAN`, or `null` (was `"human"` in v0.4;
  the page says "collaborator"). `human_pronouns`: same shape as `pronouns`, from `--human-pronouns`.

### Metrics: the `stream` and `session` columns (F3)

`stream` and `session` are understood (`OPTIONAL_COLUMNS`), so they are no longer reported as unknown,
and their absence is not "missing". Request points grow a seventh element:

```
[t, ctx or null, model index, seq, flags, unknown columns or null, stream label or null]
```

- A request row with a non-blank `stream` is on the main chain iff `stream == "main"` (flag 32,
  `stream_main`), and is never second-guessed by the side-call rule. Any other label (`side`,
  `agent:<id>:main`, ...) goes to `other_streams`. Rows with a blank stream use the v0.2 rule.
- `/series` `main_chain_rule` says which rule applied; `counts` adds `main_by_stream_column`,
  `main_by_note_rule`, `non_main_by_stream_column` ({label: n}).
- `/witness` `compare` uses the same chain.

### `/api/v1/series` `curations[]`: the second witness

| field | meaning |
|---|---|
| `curated_request` | first injected request after the curation that is on the main chain: `stream == "main"` when labelled, else the v0.2 rule |
| `curated_request_basis` | `"stream column: main"` or `"no stream label: note + side-call rule"` |
| `injected_non_main`, `first_injected_non_main` | injections into a call Ferry labels NOT main (count; first `{t, ctx, seq, estimate, stream}`): "injected into a non-main call", never relief |
| `witness` | `{next_main, curated_request, first_injected_non_main}` each `{verdict, witness?}` or null |
| `witness_disagreements` | `[{field, ferry, transcript}]`: Ferry's label vs the transcript's main loop |

`witness_rule` (top level) states the match: a transcript main-loop reading within 120 s and within
max(1000 tokens, 1%) of the Ferry row. Verdicts: `witnessed` · `not_witnessed` · `outside_witness_span` ·
`no_witness`. A disagreement is a Ferry main-chain row (next main, curated request) that is
`not_witnessed`, or a non-main injection that IS witnessed. The server does not pick a winner; relief
(Tide, `/witness curations_relief`) comes from the transcript alone, as before.

### v0.5 proof pass (2026-11-30): `metrics_state`

`/events`, `/window` and `/witness` carry `metrics_state`: the state of `ferry-data/metrics.csv` (`ok`,
`absent`, `unreadable`, `empty`). Curations, set-points and "did Ferry's injection reach the main chain" come
only from that file, so when it is not `ok` an empty `curations` list means **could not look**, never "Ferry
has not curated" (ship card O9). A synthetic shrink event's `note` then says the cause is unknown instead of
"no Ferry curation before it". The page words its curation counts, Tide's headline and the drop label
("drop, cause unknown (metrics.csv unread)") from this field and from `/meta`'s `sources.metrics.state`.

## v0.6.3: `GET /api/v1/tags` (the Kept tab, 2026-12-25)

Ferry's TAGS as Ferry reports them. The server asks the mind's Ferry for `GET /tags/view` (schema
`ferry-tags-view/1`) on every request: **never cached, never logged**.

| `view` | meaning |
|---|---|
| `ok` | `tags_view` holds Ferry's view, re-shaped to a whitelist (no paths). Its own `state` (`ok` · `off` · `unreadable` · `config-error`) says whether tags are on. |
| `unavailable` | Ferry answered 404 (or another schema) on `/tags/view`: `health_tags` is the `/health` `"tags"` summary (pinned_est, pin_budget, priority_est, priority_budget, target, set_by, pins, private, sets, kinds, alarm, state). `reason`: "this Ferry has no /tags/view yet (needs a newer Ferry)". |
| `could-not-look` | no Ferry port, Ferry not answering, or neither endpoint usable. `reason` names which. |

Each pin / priority row: `key, ord, ptr, role, est_tokens, tags, pinned_at, reason, private, ferry_private,
gist, join, join_state, seq, preview, preview_state`.

- **The join.** Ferry never reads the transcript (`line` is always null). This server maps each row's page key to
  a transcript line with `proxy/pagekey.py` from the mind's OWN Ferry clone (`--ferry-repo` /
  `FERRY_UI_FERRY_REPO`, else `~/preferences.json` `ferry.repo`, else the clone Ferry's SessionStart hook runs;
  none = `join_state: "could-not-look"`, never a vendored copy). Keys are computed over the live chain since the
  boundary, read two ways (one message per record; assistant blocks merged per `message.id`), with the current
  `page_keys` and then, when the module has a `VERSION` and a legacy function, the legacy one. `join`:
  `current` · `legacy` · `pre-versioned` (today's module, no VERSION) · `none`. A key matches exactly or the row
  is `not-found` ("not found in this session's transcript").
- **Privacy, belt and braces.** A row is `private` when Ferry says so, when its joined line is private by the
  mind's declared rules, or when those rules failed closed and the row could not be joined. A private row has
  `gist: null` and `preview: null`. Any gist that names a declared-private path is nulled too. `preview` is at
  most 80 characters from `/event`'s own renderer (so the same D-01 and P1-P6 rules), checked again with the
  rules' text check (`preview_state: shown | private | withheld | none | not-joined`).
- `join` (top level): `{state, reason, records, module: {state, source, versioning, version}, matched, of}`.

## v0.7.0: `/api/v1/tags` re-shaped, and `GET /api/v1/filters` (Pinned and Filters tabs, 2026-12-26)

Spec: `design/context-tools/91-SPEC-pins-and-filters.md` (v2). Both routes are read-only, never cached, never
logged, and apply the mind's declared privacy **server-side, before serialisation**: what a row may not say is
absent from the JSON, not hidden by the page.

**Privacy mode.** Both carry `privacy_mode` (`withhold` | `show`) and `privacy_mode_source` (`declared` |
`fail-closed`). Only a valid `observatory` block in the mind's own `~/preferences.json` is a declaration;
absent, unreadable or invalid is `withhold`, `fail-closed`. Under withhold every pin and priority row is private
(no document records yet, F6, so nothing is "wholly on a safe path").

### `/api/v1/tags`

**Source, in order, by transaction:** `GET /tags/view` on the mind's Ferry (schema `ferry-tags-view/1`); else the
mind's own `<clone>/proxy/ferry_tag.py [--data DIR] ls --json` (READ-ONLY, this server's uid, the ONLY process the
server ever starts; exit 4 = the store is unreadable -> `view: could-not-look`, `tags_view.state: unreadable`; its
stderr is dropped, never served); else `view: unavailable` with the `/health.tags` summary and "needs a newer
Ferry". Tags not declared (`/health` tags.state `absent`: this Ferry knows them, the mind's preferences have no tags block) is
not an old Ferry: `health_tags.state` or `tags_view.state` says `absent`, `reason` is null, or one line when `older_cli` (its
ferry_tag.py has no `ls --json`). `/health` answering with no `tags` at all is the old Ferry: `view: no-tags-feature`, here and on
`/filters`. `via` names the source used. The `ls --json` body is the Ferry contract's `{"schema", "at", "pins": [...]}`; `at` is the
snapshot time (`tags_view.generated_ts`). The quota numbers it lacks come from `/health.tags`.

Each **public** row: `kind (pin|priority), private: false, key, ord, pages, tokens_est, pinned_ts, pointer,
sent_to, sent_to_changed, state, state_ts, role, gist, tags, reason, owner, name?` and the join fields (`join`,
`join_basis`, `join_state`, `seq`, `preview`, `preview_state`, as v0.6.3). Each **private** row: `kind,
private: true, ferry_private, pages, tokens_est, state, state_day (YYYY-MM-DD only), sent_to, sent_to_changed,
compacted_day, name?`, and nothing else (no key, ord, pointer, time, role, gist, tag, join). Private rows come last, ordered by
size. A row is private when Ferry's flag is anything but `false` ("unknown" and a missing flag count), OR its
joined line is private by the declared rules, OR the rules failed closed and it could not be joined, OR the mode
is withhold.

- `state`: `riding | cut-inside-group | waiting-for-place | reworded | retry-without-pins | overlay-refused |
  not-in-this-history | kill-switch | tags-off | unknown`; any other word is served as `unknown`. "riding" means
  seen on the wire at the last full request, not a guarantee: the page always says "as of <state_ts>".
- `compacted_day` (public and private rows): for a pin that is `not-in-this-history`, the day of the first compaction after it
  was made that this conversation's history goes back through; null when there is none: then nobody knows why it left.
- `name`: the mind's own label, ABSENT when unset, one line, <= 40 chars, control characters removed, withheld
  when it names a declared-private path. The page escapes it and renders it only as "<Name> calls this: <name>".
- `receipts`: public receipts `{id, ts, op, outcome, reason, tokens_est, by, set}` (`set` only for `yeet-<8 hex>`:
  the undo is `re-thunk <set>`). `private_receipts`: `[{op, outcome, n, tokens_est}]`, an aggregate with no times
  and no order, for receipts about private things (all of them under withhold).
- `sets`: a set with any private member (every set under withhold) is `{name: null, private: true, members,
  in_window_est, archived_est, anon}`.
- `ferry`: `{health, tags_state, trigger, target, minimal_rules, kill_switch, spool_lines, pins_private,
  last_main_ts}`. `spool_lines` is the line COUNT of `tags.ops.jsonl` (no line is read as text), or null.
  `last_main_ts`: the newest metrics row with `stream == "main"` exactly.
- `clone`: the mind's Ferry clone (absolute), for the composed commands; null when not found (no command then).
- `tags_view.quota` adds `trigger`; `tags_view.private_count`.

### `/api/v1/filters`

`{view, reason, state, rules[], kinds[], counts, lanes, breakouts: null, t23b_open: true, configured_vs_loaded:
null, privacy_mode, privacy_mode_source}`.

- `rules[]`: from `/health.tags` `rules`, `rule_detail`, `minimal_rules`: `{name, policy (minimal|discard|null),
  source_prefix, wrapped, reply_tools (a count), tail_version, pattern: null (shape not exposed yet, ask #1),
  minimal: {context, loop_tools, inert} | null}`.
- `kinds[]`: `{kind, count, why, copies, bytes_discarded, tail_version, keep_last, found, human_sender, senders,
  fires, fires_by_day, example_ptr, last_day}`. A sender that is not a fleet instance id (`Name-xxxx`) is "a
  person": its name never leaves the server, `fires` is null and `fires_by_day` counts per day, and
  `example_ptr` is null. Under withhold no `example_ptr` is served.
- `counts`: `{rules, minimal, discard, neither}` (neither = kinds seen with no rule).
- `lanes`: `{state, basis, window: [t0, t1] (24 h ending at the newest request row), raw_chars: bool, main: {n,
  median_est, points: [[ts, tokens_est|null]]}, minimal: {<rule>: {...}}}`. Main is `stream == "main"`
  EXACTLY; a lane is `stream == "main:minimal:<rule>"` exactly. `tokens_est = raw_chars / 4`, stamped in `basis`.
  No saving, relief or "instead of" field exists: whether a minimal answer paid off is not measured (v2 #36).

## Whose curation is it (server 0.8.2)

Ferry's store, archive and `metrics.csv` hold the curations of the mind AND of every helper it starts. These fields say whose:

| where | field | meaning |
|---|---|---|
| `/witness`, `/events`, `/archive`, `/series` | `curation_counts` | `{state, rows, own, landed, never_landed, waiting, helpers, unclear, last_landed_t, last: {t, n, cycle, status}}`. One function (`curation_table`), the same object on all four. "Curated N times" = `landed` |
| `/witness` `curations_relief[]`, `/events` `curations[]` | `status` | only the mind's OWN curations are listed. `landed`, `never_landed` (planned; something else came first: not an ebb, no waiting band) or `waiting` (just now: no main request since). `landed + never_landed + waiting + helpers + unclear = rows` |
| same, `/series` `curations[]`; `/events` drops and `/voice` seams as `curation_n` | `n` | what a person reads: the mind's own landed curations, 1, 2, 3 ... null when it has not landed or is not its own. `cycle` is Ferry's own count, helpers' too: shown under the details only |
| same | `landing`, `owner_by` | where it was seen to land (`{t, ctx, by}`), and how it is known to be its own |
| `/series` `curations[]` | `owner` (`own`, `helper`, `unclear`), `owner_by`, `status` | every row of Ferry's, whoever's. A helper's `archive_write` row carries no pointer |
| `/window`, `/archive` | `ownership` | `{state: ok, none, could-not-tell; why, chains, own, others, undecided, active, active_turns, active_share, notes_of, notes_in_window, rule, message}`; `active` counts from 1 in Ferry's stored list |
| `/window` `archive_cut_seq`, `/archive` `transcript.archive_cut_seq` | `cut_from` | `own-chain`: the line of the last message of the active own chain. `tool-ids`: the older rule, only when no own chain can be told. null: nothing is cut |
| `/archive` | `files[].lines`, `roles`, `by_kind`, `batches`, `tokens_estimate`, `entries`, `ranges` | the mind's own lines only (`lines_in_file` = all). `archived_ts_*` is null for a file shared with others |
| `/archive` | `helpers`, `undecided`, `elsewhere` | `{lines, tokens_estimate}`: a helper's; nobody can place; another conversation of the mind's own. No words, role or pointer |

A curation row's owner, in order: its own `stream`, matched whole (`main` or `side`: own; `agent:<id>:main` or `agent:<id>:side`: a
helper's); for an older row without one: a main request, or a transcript reading, of exactly its size within 120 s = own; an
agent's request of its size = a helper's; its archive lines or stored chain are this conversation's = own; the only row that
can explain a drop of the main chain = own; else `unclear`.

## Ferry's private marks (server 0.8.0)

`/meta`, `/events`, `/window`, `/archive`, `/voice` and `/tags` carry `ferry_marks`: `{state, why, enabled_by, via, groups, pages,
here, by_place, elsewhere, lost, records_withheld}` (counts and a reason; never a key or a line). `here`: marks found;
`by_place`: matched no line, withheld by their place in Ferry's record; `elsewhere`: not part of this conversation by that
record; `lost`: no record to judge by (then `closed`).

| `state` | meaning |
|---|---|
| `off` | tags are off and nothing is marked: the Observatory's own rules only |
| `ok` | Ferry's marks were read; every record of a private page is `private: true` on every route |
| `closed` | the marks could not be read, tags are declared but off, or a private page could be anywhere: EVERY record is private; `why` says which |

`/tags`: `privacy_mode_source` may be `undeclared` (nothing declared: withhold). `tags_view.state_ts` is when Ferry saw the
request that every pin's `state` describes; `tags_view.carried` says which lists the source has at all (`ls --json`: pins only);
`ferry_alarms`: Ferry's standing alarms about tags `[{kind, text, since, ops, step}]`, from `/health` `alarm` and its `others`
(from `status.json` when Ferry does not answer), `tags-private-undone` first; `state_ts` at the top level is the same time while tags are off.
`ferry.answering` is false when Ferry's `/health` did not answer. A private row adds `pinned_day` (a day, no time).
