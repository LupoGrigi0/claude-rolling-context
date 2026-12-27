# Ferry alarms: what they mean and how to check them

Ferry never blocks a mind over an alarm. It records the problem where a human or a
script can see it, and keeps serving.

## How to check (for scripts)

An alarm lives in two places, both machine-readable:

1. **`<ferry-data>/status.json`** (default `~/ferry-data/status.json`, owner-only):
   - healthy: `{"ok": true, ...}`
   - alarm:   `{"ok": false, "alarm": "<sentence>", "kind": "<kind>", "at": "<UTC>", ...}`

   ```bash
   python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print('OK' if d.get('ok') else 'ALARM %s: %s' % (d.get('kind'), d.get('alarm')))" ~/ferry-data/status.json
   ```
2. **`GET http://127.0.0.1:<port>/health`**, field `"alarm"`: `null` when healthy, the
   same object as above otherwise.

   ```bash
   curl -s 127.0.0.1:5623/health | python3 -c "import json,sys; a=json.load(sys.stdin)['alarm']; print('OK' if a is None else 'ALARM %s: %s' % (a.get('kind'), a.get('alarm')))"
   ```

`preferences.json` is configuration, not state: nothing there changes when an alarm is
raised. Every alarm is also a row in `metrics.csv` (`event=alarm`) and an `[FERRY] ALARM:`
line in the proxy log. The mind (and `ferry.alert_to`) also gets a HACS message from
`tools/ferry-watchdog` for the alarms it acts on.

`ferry-canary` stays exit 0 for alarms that a restart cannot fix (they print as
warnings), so the watchdog never restarts a healthy proxy over one.

**Persistent** alarms are not cleared by an ordinary successful turn; only the condition
ending clears them. The others clear on the next successful turn. An alarm left in
`status.json` by a previous process is shown with `carried_over` and clears normally.

There is one alarm slot. `curation-not-landing` never takes it from another alarm: while one
stands, that one carries `"also": "curation-not-landing"` and `also_detail`; when it clears,
`curation-not-landing` takes the slot. Every later alarm takes the slot from it and shows it as
`also`, `carry` and `model-leak` too; only `carry-agent`, the lowest, waits. A script should look
at `kind` and `also`.

## The alarms

| kind | Means | What to do | Persistent |
|---|---|---|---|
| `off-over-trigger` | Ferry is OFF (machine-wide, this session, or a marker) and the context has been over the trigger for 3 requests: nothing is curating | Turn it back on (`/rolling-context:on`), or find what turned it off; the alarm names the scope | yes |
| `curation-failing` | 2+ curations in a row failed (the error is in the alarm). `lane`: `main` is the mind's own; `helper` its subagents', which does not hold back the mind's and does not take the slot from it | Read the proxy log's `[BG] Compression failed` line; file it | yes |
| `curation-not-landing` | Two curations in a row were finished and not used by the conversation they were made for: it goes out raw and is curated again and again. `curation_1` / `curation_2` name each: when it started, on how many messages, how many it replaces, why (no match; match refused; its prefix, instruction files included, no smaller; evicted). Not a lockout: curation goes on | RUNBOOK §4. Usually the history changes between requests, or the model was changed. Clears by itself at the first turn that carries a prefix, when that conversation starts anew (a /compact), or an hour after it was last seen | yes |
| `thrash` | Curations of a conversation (`session`, `agent`; an empty agent is a main loop) keep landing above target: curation of that conversation is locked out, the others go on. Shown while it lives; an hour after it was last seen no longer | Raise the target above the unevictable floor (system + tools + CLAUDE.md), restart | yes |
| `raw-size` | Claude Code's own history (raw chars) is over `tags.raw_size_alarm_chars` (off by default) | Plan a boundary fix (`docs/RUNBOOK-boundary-fix.md`) at a calm moment | yes |
| `model-leak` | A `claude-*` model was sent through a non-Anthropic upstream (unpinned alias) | Pin the alias in settings, or set `ferry.allow_claude_models` if deliberate | yes |
| `carry` | (Only with `"carry_instructions": true`.) An instruction file (CLAUDE.md, rules, MEMORY.md) is missing after a curation, or its newest text is nowhere on the wire: the session's transcript is not found, has no record of it, not its whole text, or a new form; or the carry itself failed; or system + tools + instruction files take over 0.75 of the target. The alarm names the session and the reason | RUNBOOK §4b. `model-leak` takes the slot over it | yes |
| `carry-agent` | (Only with `"carry_instructions": true`.) The same for a subagent. Of lower rank: only while the slot is free; `carry`, `model-leak` and `curation-not-landing` take it over | RUNBOOK §4b, "Subagents" | yes |
| `key-file` | The configured upstream key file is empty or unreadable: requests are refused with 502 | Fix the file (write it atomically: tmp, fsync, rename) | no |
| `archive-torn-tail` | The archive ends in a torn line the batch ledger names, or the ledger is unreadable: the archive write was skipped, no curation this cycle | Look at the archive file's tail; do not hand-edit without a backup | no |
| *(no kind)* `upstream 400 ... could not shrink` / `upstream 400 TWICE` | The provider refused the request and Ferry's emergency curation could not make it fit | The mind needs a human: usually a boundary fix, or a model switch to undo | no |
| *(no kind)* `DEAF ...` | Written by `ferry_config`/`ferry-restart` when a key-file mind's Ferry is down: the mind cannot reach its model | Restart Ferry (`bin/ferry-restart`) | carried |
| `tags-config`, `tags-module` | Tags are declared and OFF: the config is refused, or the module did not start. What is private stays private; a page marked private now is NOT protected | RUNBOOK §6; fix, restart | yes, until then |
| `tags-kill-switch` | Somebody switched the tags off (`ferry_tag.py kill-switch on`). The same as above for private pages | Ask them; `ferry_tag.py kill-switch off` | yes, until then |
| `tags-rule` | One rule of `ferry.tags.rules` is bad and left out; the rest of the tags layer is on. `/health.tags.bad_rules` has it | Fix the rule in `~/preferences.json`, restart | yes, until then |
| `tags-*` | A tags-layer problem (config, module, sidecar, spool, pins, sets, overlay, minimal, ring rule). Tags are off by default | See RUNBOOK §6; `ferry_tag.py kill-switch on` turns tags off for this mind | most |

The four `tags-` kinds above stand below every other: any alarm takes the slot from them and has the field `tags_off` while it holds
it; when it ends, they are back. When a kind is added, add it here.
