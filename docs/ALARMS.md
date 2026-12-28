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

## Who has the slot

There is one slot, and **the worst alarm that stands has it**. Nothing that stands is hidden: every other one is inside
it, whole, in `others` (a list, the worst first), or in a field of its own. When the one in the slot ends, the next worst takes it,
at once. Within a rank the newest is first.

| rank | kinds | what it means for the mind | while a worse one has the slot |
|---|---|---|---|
| 9 | *(no kind)* `upstream 400 ...`, `key-file` | its requests fail | `others` |
| 8 | `tags-private-undone`, `tags-reset-private`, `tags-private-provider`, `tags-store`, `private-discard-starvation`, `private-recurate-impossible`, `tags-private-unknown` | the words of private pages may be written or sent where the mind believes they are not | `others` |
| 7 | `off-over-trigger`, `curation-failing`, `thrash` | it is not curated and grows towards its wall | `others` |
| 6 | `raw-size`, `pin-starvation`; `curation-failing` and `thrash` of a **subagent** | trouble that is coming, or not the mind's own | `others` |
| 5 | `tags-config`, `tags-module`, `tags-spool`; `tags-op-undone`; every other `tags-*`, and a kind that is not in this table | tags are declared and off: a new private mark does not hold; or one thing in the tags layer | `others`; the first two also `tags_off`, the sentence |
| 4 | `model-leak` | costs money | `others` |
| 3 | `carry` | an instruction file is missing | `others` |
| 2 | `curation-not-landing` | its history goes out raw, curation goes on | `also`, and the numbers in `also_detail` |
| 1.5 | `carry-agent`, `tags-helper-undone` | a subagent's instruction file; a subagent asked for something private and was refused | `others`; `carry-agent` is not raised beside `carry` or `curation-not-landing` |
| 1 | `tags-kill-switch`, `tags-rule` | tags are off because a human wanted it; one rule is off | `others`, and `tags_off`, the sentence |
| 0 | any with `carried_over` | of an earlier process, perhaps not true any more | `others` |

The order follows one rule: prevent what cannot be undone, allow what can. A curation that stopped can be started again; words that went
out cannot be called back. That is why private stands above "not curated". (`private-discard-starvation` covers two cases; in one of them a stored
prefix still holds a private tool call, so it stands here.) `curation-not-landing` stands low although it is serious: it is always shown, in `also`, whatever has the slot. A script looks at `kind`,
`others[].kind`, `also` and `tags_off`; `ferry-canary` prints a line for each. An ordinary successful turn ends every alarm that is not
persistent and stood when the request came in, also the ones in `others`. (Until 2026-12-27 the slot was the last speaker's: `raw-size`
stood over a lockout, and a refused pin took the slot from `curation-failing` and left it empty.)

## The alarms

| kind | Means | What to do | Persistent |
|---|---|---|---|
| `off-over-trigger` | Ferry is OFF (machine-wide, this session, or a marker) and the context has been over the trigger for 3 requests: nothing is curating | Turn it back on (`/rolling-context:on`), or find what turned it off; the alarm names the scope | yes |
| `curation-failing` | 2+ curations in a row failed (the error is in the alarm). `lane`: `main` is the mind's own; `helper` its subagents', which does not hold back the mind's and stands below it | Read the proxy log's `[BG] Compression failed` line; file it | yes |
| `curation-not-landing` | Two curations in a row were finished and not used by the conversation they were made for: it goes out raw and is curated again and again. `curation_1` / `curation_2` name each: when it started, on how many messages, how many it replaces, why (no match; match refused; its prefix, instruction files included, no smaller; evicted). Not a lockout: curation goes on | RUNBOOK §4. Usually the history changes between requests, or the model was changed. Clears by itself at the first turn that carries a prefix, when that conversation starts anew (a /compact), or an hour after it was last seen | yes |
| `thrash` | Curations of a conversation (`session`, `agent`; an empty agent is a main loop) keep landing above target: curation of that conversation is locked out, the others go on. Shown while it lives; an hour after it was last seen no longer | Raise the target above the unevictable floor (system + tools + CLAUDE.md), restart | yes |
| `raw-size` | Claude Code's own history (raw chars) is over `tags.raw_size_alarm_chars` (off by default) | Plan a boundary fix (`docs/RUNBOOK-boundary-fix.md`) at a calm moment | yes |
| `model-leak` | A `claude-*` model was sent through a non-Anthropic upstream (unpinned alias) | Pin the alias in settings, or set `ferry.allow_claude_models` if deliberate | yes |
| `carry` | (Only with `"carry_instructions": true`.) An instruction file (CLAUDE.md, rules, MEMORY.md) is missing after a curation, or its newest text is nowhere on the wire: the session's transcript is not found, has no record of it, not its whole text, or a new form; or the carry itself failed; or system + tools + instruction files take over 0.75 of the target. The alarm names the session and the reason | RUNBOOK §4b | yes |
| `carry-agent` | (Only with `"carry_instructions": true`.) The same for a subagent | RUNBOOK §4b, "Subagents" | yes |
| `key-file` | The configured upstream key file is empty or unreadable: requests are refused with 502 | Fix the file (write it atomically: tmp, fsync, rename) | no |
| `archive-torn-tail` | (An `alarm` row and a log line only: it is never in the slot; `curation-failing` follows if it goes on.) The archive ends in a torn line the batch ledger names, or the ledger is unreadable: the archive write was skipped, no curation this cycle | Look at the archive file's tail; do not hand-edit without a backup | no |
| *(no kind)* `upstream 400 ... could not shrink` / `upstream 400 TWICE` | The provider refused the request and Ferry's emergency curation could not make it fit | The mind needs a human: usually a boundary fix, or a model switch to undo | no |
| *(no kind)* `DEAF ...` | Written by `ferry_config`/`ferry-restart` when a key-file mind's Ferry is down: the mind cannot reach its model | Restart Ferry (`bin/ferry-restart`) | carried |
| `tags-config`, `tags-module` | Tags are declared and OFF: the config is refused, or the module did not start. What is private stays private; a page marked private now is NOT protected | RUNBOOK §6; fix, restart | yes, until then |
| `tags-kill-switch` | Somebody switched the tags off (`ferry_tag.py kill-switch on`). The same as above for private pages | Ask them; `ferry_tag.py kill-switch off` | yes, until then |
| `tags-rule` | One rule of `ferry.tags.rules` is bad and left out; the rest of the tags layer is on. `/health.tags.bad_rules` has it | Fix the rule in `~/preferences.json`, restart | yes, until then |
| `tags-private-undone` | An `add private` failed: a page that a mind asked to be private is NOT. `open`: one entry for each such op, newest first, at most 10 of `open_total`: `op_id`, `whose` (`mind`; `unknown`: the command's output was seen nowhere, so a helper may have asked), `why`, `pages` (how many are known, `null`: none), `ts`. WHICH pages: `private_undone` in tags.json, by the op id; not here, for /health answers every login of the machine and a key is a hash of the text | RUNBOOK §6, "How to end": ask again, or `ferry_tag.py withdraw <op id>` | yes, until it is put, withdrawn, or about nothing any more |
| `tags-helper-undone` | A helper (subagent) asked for `add private` and was refused. Low, and for an hour only: nothing of the mind's is open that the mind believes private, and the helper was told at once. It is said at all because the mind may have told the helper to do it. Fields as above, `whose`: `helper` | Nothing for Ferry; the mind marks its own page itself | yes, for an hour |
| `tags-private-unknown` | Ferry cannot tell which pages are private (`reason`: its tags module cannot be loaded, the store cannot be read, or the question itself failed). Curation goes on, and every line it writes is `[private, N tokens]`: nothing leaks, the index has no words | RUNBOOK §6, the same name | yes, until a curation knows again; when the module is missing, until the restart |
| `tags-fault` | Something in the tags layer broke while a request went through (`reason`: where). The mind was answered, as if tags had nothing to say there: a mark, a pin or a hidden set may not hold | RUNBOOK §6, the same name | yes, until 20 requests without one |
| `tags-plan` | A curation ran without knowing the pins and hidden sets: it can land above target, or archive a hidden page twice. Nothing is lost, and what is private is decided elsewhere | RUNBOOK §6; a fault in Ferry, file it with the debug log | yes, until a curation knows them again |
| `tags-spool` | Ferry does not read the mind's queue of tag ops: wrong mode or owner, or not a file. Nothing asked for is done, a private mark neither; `ferry_tag.py` says so and queues nothing | RUNBOOK §6, `spool-untrusted` | yes, until it can be read |
| `tags-*` | A tags-layer problem (config, module, sidecar, spool, pins, sets, overlay, minimal, ring rule). Tags are off by default | See RUNBOOK §6; `ferry_tag.py kill-switch on` turns tags off for this mind | most |

When a kind is added, add it here and to the ranks (`_ALARM_RANKS` in proxy/server.py; a test compares the two).
