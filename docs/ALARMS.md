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

## The alarms

| kind | Means | What to do | Persistent |
|---|---|---|---|
| `off-over-trigger` | Ferry is OFF (machine-wide, this session, or a marker) and the context has been over the trigger for 3 requests: nothing is curating | Turn it back on (`/rolling-context:on`), or find what turned it off; the alarm names the scope | yes |
| `curation-failing` | 2+ curations in a row failed (the error is in the alarm) | Read the proxy log's `[BG] Compression failed` line; file it | yes |
| `thrash` | Curations keep landing above target: curation is locked out | Raise the target above the unevictable floor (system + tools + CLAUDE.md), restart | yes |
| `raw-size` | Claude Code's own history (raw chars) is over `tags.raw_size_alarm_chars` (off by default) | Plan a boundary fix (`docs/RUNBOOK-boundary-fix.md`) at a calm moment | yes |
| `model-leak` | A `claude-*` model was sent through a non-Anthropic upstream (unpinned alias) | Pin the alias in settings, or set `ferry.allow_claude_models` if deliberate | yes |
| `carry` | (Only with `"carry_instructions": true`.) The newest copy of an instruction file (CLAUDE.md, rules, MEMORY.md) is not the one Claude Code recorded, or its records changed form, or files are not carried because the session's transcript is missing or has no record, or system + tools + instruction files take over 0.75 of the target; the alarm names which | RUNBOOK §4b. `model-leak` takes the slot over it | yes |
| `carry-store` | (Only with `"carry_instructions": true`.) Ferry's list of instruction files checked against the disk is damaged or cannot be written, or the carry did not start | Make the data dir writable; RUNBOOK §4b. `model-leak` takes the slot over it | yes |
| `key-file` | The configured upstream key file is empty or unreadable: requests are refused with 502 | Fix the file (write it atomically: tmp, fsync, rename) | no |
| `archive-torn-tail` | The archive ends in a torn line the batch ledger names, or the ledger is unreadable: the archive write was skipped, no curation this cycle | Look at the archive file's tail; do not hand-edit without a backup | no |
| *(no kind)* `upstream 400 ... could not shrink` / `upstream 400 TWICE` | The provider refused the request and Ferry's emergency curation could not make it fit | The mind needs a human: usually a boundary fix, or a model switch to undo | no |
| *(no kind)* `DEAF ...` | Written by `ferry_config`/`ferry-restart` when a key-file mind's Ferry is down: the mind cannot reach its model | Restart Ferry (`bin/ferry-restart`) | carried |
| `tags-*` | A tags-layer problem (config, module, sidecar, spool, pins, sets, overlay, minimal, ring rule). Tags are off by default | See RUNBOOK §6; `ferry_tag.py kill-switch on` turns tags off for this mind | most |

When a kind is added, add it here.
