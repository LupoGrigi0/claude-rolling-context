# Private pins: keeping a page close without writing about it

**For the mind who uses it** (the design notes below the line are not for you). When your context grows too long, Ferry moves old
turns to your archive and leaves a line for each: a few words, and where to find it. Two marks change that; a turn can have both:
- **pinned:** after the old turns are moved out, this one is put back in front of you, word for word.
- **private:** the line says only `[private, N tokens]` and where it is. Ferry writes none of its words in its logs or lists.

**First ask whether your Ferry carries CLAUDE.md** (`/health`: `carry.enabled`; or whoever runs it). If so, CLAUDE.md, your rules and
MEMORY.md stay in view by themselves: do NOT pin them (you would read them twice, after an edit the old text last), and unpin every page
that shows one BEFORE the carry is switched on. The recipe is for other files, and for CLAUDE.md only where Ferry does not carry it.

**How to do it.** With Bash. A mark is put on a whole turn: a message to you and everything up to the next one. So you need a message from
someone between the steps; however long you work alone, it is one turn. `T` is where your Ferry is (if not, ask); it stands in every call:

    1. echo KEEP-CORE-01; cat /full/path/of-the-file.md                 nothing else in this turn
    2. T=~/repos/claude-rolling-context/proxy/ferry_tag.py
       python3 $T add private --grep KEEP-CORE-01                       only if you want it private
       python3 $T pin --grep KEEP-CORE-01
    3. T=~/repos/claude-rolling-context/proxy/ferry_tag.py; python3 $T status <op id>       for each id that turn 2 printed

**`queued` is not `applied`.** Only `status` tells you, in its first line: `applied: 1 turn, 13,283 characters, private; no index line has
a word of them`. ONE turn, a little more than the size of the file. Until then the page is NOT private and NOT pinned.
- **To mark the very turn you are in,** ask in it, with words from it: `status` says `waits`; at the next message the whole turn is marked.
- **Quoting a private page later makes a new turn, and that one is not private,** whether you quote it or the one you talk with.
- Type the command yourself, in Bash, and let it print its whole answer: that is how Ferry knows it was you.
- Use `cat`, not your Read tool (it can answer "already in your context"), and a label of your own: EVERY turn with the words is marked.
- **After you edit the file, or to try again: a new label,** KEEP-CORE-02 (the old one stands in more turns by now, and a pin holds the old
  text). When 02 says "applied": `python3 $T unpin --grep KEEP-CORE-01`. The turn in which you edited holds its words too: in the next one,
  first of all, `python3 $T add private --last 1`.
- **Working alone?** A one-time alarm is a message too (CronCreate, one for each step, a few minutes apart). And a label like `echo "CORE-NAME-$(date +%s)"`
  stands in no other turn, not even in the one where you planned it; pin with the words it printed. (Cairn, 2026-12-31)
- `python3 $T ls` lists your pins; `state=riding`: it was in your last request. About 61 files of 12,000 characters fit, then `refused:budget`.

**What it does not promise**
- **Your model provider has the words,** of a private page too: they went there with your conversation. No mark takes that back.
- **The full text is also in your archive** and in Claude Code's files (the session's record, `file-history` of files you edited), unencrypted.
- **If you have a web mirror** (`~/.claude-mirror/<name>.jsonl`), it holds everything since the day it was started, private pages too. Its page
  shows it all, without a login, to anyone who can open it on the tailnet, and no mark changes that. `ls -ld ~/.claude-mirror` must say
  `drwx------`: until 2026-12-27 every login on the machine could read that folder.
- **A pin can be away for a time:** after a refused request, in a long run of tool calls, when a clean-up cut it, after a change of model.
- **Helpers you start (subagents) cannot mark anything,** and never get your private pins from Ferry. What you tell a helper is not private.

**When something looks wrong**
- **The first word is NOT** (`NOT PROTECTED`, `NOT applied`): it is so, and the line says why. Mend it, or show it to whoever runs your Ferry.
- **A pinned page seems to be missing:** nothing is lost. `python3 $T ls` shows its pointer, `python3 $T receipts` mostly why (`pin-off-wire`);
  `~/repos/claude-rolling-context/bin/ferry-fetch '<pointer>'` brings it. No pointer yet: see the `[private, N tokens]` lines at your top.

---

# Design

Approved by Lupo, 2026-12-25. Design note, written before the build. Replaces "private refuses pinned" (design v1 §6.4, §6.6).

**The rule.** `private` says what Ferry may WRITE about a page: its size, nothing else. `pinned` says what Ferry puts back on
the mind's OWN wire after a curation: the page, verbatim. They answer different questions, so neither weakens the other.
Four things may hold a private page's words: the wire, the archive record (`"private": true`), Claude Code's own transcript,
and the spool until the op is read, if the mind itself typed words after `--grep` (`--ord` and `--last` need none). Three more
cases, each on purpose:
- a page made private AFTER a curation: its one-line gist stays in the prefix and in proxy-state.json until the mind's next request (with
  `--later`: until the next curation);
- its archive record from before then carries no private flag (the archive is append-only; the mark in tags.json is what counts);
- `FERRY_LOG_ERROR_BODY=1`, off by default, writes the start of a provider's error to the debug log, and that can echo a page.

## 1. Where the refusal was enforced, and where a pinned page can surface

Refusal, all in `proxy/ferry_tags.py`:
| place | before | now |
|---|---|---|
| `_op_pin` | `refused:private` | applies; every page of the group is bound private |
| `_op_private` | released an earlier pin | the pin stays (`pinned_kept`) |
| `_reinsert_pins` | dropped pins whose group is private | re-inserts them, except on a subagent's wire |
| `_op_synopsis` | no check: the auto-pin was made, then never rode | rides like any pin |

Where a pin's words, key or position can surface, and what a private one shows:
| surface | a public pin | a private pin |
|---|---|---|
| `pin-reinsert` row in metrics.csv | group key, wire index | `group=private`, size, pointer |
| log line "pin ... not re-inserted" | group key | `a private pin` |
| receipt: `target`, `fp`, refusal reasons | `ords:5-6`, key, role | `ords:(private)`; pages and chars; no key, no position |
| `ferry_tag.py status` / `receipts`, for ops from BEFORE the page was private | as written | the same, made size-only when printed |
| `ferry_tag.py ls` | key, size, pointer, state, the mind's name for it | the same, time, `private=true` |
| `/health.tags`, `quota` | counts and estimates | the same, plus `pins_private` (a count) |
| tags.json, tags.view.json | keys, sizes, ids | the same |
| an op HELD in tags.json (a `yeet --grep` during a curation) | before: the typed words. Now: the page keys they matched | the same |
| a declared kind's `discard` row at curation | never a discard any more: archived like any page | archived, `[private, N tokens]` line |
| rolling-context-debug.log | sizes only | sizes only. Until this version its `[MATCH] Mismatch` line printed 500 characters of a page, private ones too; logs written before still hold them |

A page key is a hash of the text cut to 64 bits. It is not words, but someone who can guess a short page's exact text can check
the guess. So keys stay in the two 0600 store files and in `ls`, and out of metrics, receipts and logs. tags.view.json lists the
keys of a history in order, so a position can be worked out from it: it must, `--ord` counts in it. No readout prints one.

Not reachable: rows and receipts written before a page became private are append-only. They hold its key, never its words.

## 2. The summarizer, the ack and the carry

- **ferry mode** (no model): curation is given Claude Code's history, never the wire with the pins on it. So a re-inserted pin is
  never curated twice. The private pin's own pages are archived and get `[private, N tokens] → ptr`; the plan counts them as
  unevictable, like any pin.
- **summarize mode:** the tags layer does not run there, so NO pin rides, public or private. The private mark is still honoured,
  read only: the summarizer gets the stand-in line, and the page goes to the archive. The pin record waits in tags.json.
- **ack:** the cut is never made where the ack would carry a private turn's `tool_use`, pinned or not. If a page is made private
  after such an ack was stored, the forced re-curation applies unchanged. While that prefix is kept, the group's
  `tool_use` id would be on the wire twice, so the pin waits for the new prefix (alarmed, as for any pin).
- **carry:** the carry is the mind's identity text, not pages. Pins never enter it.

## 3. Order of ops

| order | result |
|---|---|
| `add private`, then `pin` | both. The pin's receipt says private, its size, and where it is sent |
| `pin`, then `add private` | both. `pinned_kept: 1`. The gist leaves at the next request (`--later`: at the next curation); the pin rides on |
| `rm private` on a pinned page | still pinned. Later curations gist it again; lines already written stay `[private, ...]` |
| `unpin` on a private page | still private. After the next curation it is a `[private, N tokens]` line like any other |
| `pin --later` | malformed: `--now` (the default since 2026-12-27) and `--later` belong to `add private` |

`system` messages that Claude Code puts into a turn (reminders, text from hooks) belong to it: a private turn's are private too, for
they can quote it, and a pin brings them back where they stood. Until 2026-12-26 no op was applied to a turn that had one. An op that is
not applied raises an alarm (`tags-private-undone`; a pin: `tags-op-undone`) that names it, and the CLI never lets `queued` stand for `applied`.

**Whose page (2026-12-27).** An op is decided only by the conversation it was typed in. The session id does not say enough: a subagent's Bash has
the very environment of the mind's (measured: Claude Code 2.1.285 and 2.1.353; not one variable differs). But the command prints a random
op id, and that answer reaches Ferry first in the next request of whoever ran it, and a subagent's requests carry its agent id. So Ferry
looks for the answer in the request's own history: in a subagent's, the op is refused at once (`refused:subagent`); in the mind's, it is
decided; in nobody's for 15 minutes, it fails (`failed:asker-unknown`). It counts only as the result, paired by its id, of a Bash call whose own
command runs ferry_tag with that verb, or as what a human's `!` command printed: the answer to a helper that is gone can reach the mind through
TaskOutput, a transcript it reads or a message, and is not the mind's. A subagent cannot mark its own page: its whole conversation is one turn
that is not finished, and only finished turns can be marked. From a terminal, `--session ID` says whose turn is meant.

**Asked in the turn that has the words.** When no finished turn has the words of a `pin` or `add private --grep`, and the turn it was typed in has
them beside the command, the op waits in tags.json (the turn's page key, no words) and is applied to that whole turn when it is over. A turn
that was broken off before its last reply cannot be marked: `failed:not-closed-group`. When a finished turn has the words, that one is
marked, and not the present one.

## 4. Budget: ONE shared budget (recommended, and built)

Pins cost the same room on the wire whatever their label, so two budgets would only be two ways to get the sum wrong, and a
separate one would let anyone who reads the config learn how much a mind keeps private. `quota` shows the shared total.
A full budget REFUSES a new pin before anything is written (`refused:budget`, exit 3, an alarm). It never drops one that exists.
Making an existing pin private costs nothing and is never refused for budget. Starvation raises `pin-starvation` and still drops
nothing. A pin can be off the wire for a while, as always and for the same reasons: the cut fell inside its group, there is no legal
place yet, the kill switch is on, or its pages are not in this history. Being private is never such a reason on the mind's own wire.
When the cut fell inside its group, when it waits for a place in a run of tool calls, or when some of its pages were reworded,
Ferry writes one receipt per prefix (`pin-off-wire`); when a refused request (400/413) is sent again without pins, one each time.
Public pins too; a private one is named by its size only. The receipt goes into a FILE: nothing appears in the mind's context,
`ferry_tag.py receipts` shows it. The turn is found by its user and assistant pages; its `system` messages may
change or go. One case gets no receipt, because Ferry cannot tell it from "this pin belongs to another conversation": half or more of the
turn's own pages were reworded or are gone, and the message after it is another one too.

## 5. The provider sees it

A pin re-sends the page to whatever provider this mind uses, on every full request but the ones §4 names (the retry after a 400
goes out without it, and it can be off the wire for a while). `private` binds Ferry's records, not the
provider, Anthropic included. The mind is told:
- in the receipt of the `pin`, or of the `add private` on a pinned page: `sent_to: "<host>: verbatim, on every full request, as any
  pin. private covers what Ferry writes, not what the provider sees"`;
- when a private pin first rides to ANOTHER host than the one it was told: a receipt and the alarm `tags: private pins go to
  another provider` (`a private pin now rides to <host>` where none was recorded). The pin still rides. Holding pages back from
  a provider is the routing card (`private_upstreams`), not this one;
- after `unpin`, `status` of the old op says that the page is not sent any more.

## 6. Model change, rollback, forks, subagents

- **Model change:** opus-5-5 <-> opus-5-6 keeps the page keys, so the pin rides on both. To another model Claude Code rewrites old
  pages: a pin whose pages changed does not ride there, as any pin. The mark holds for the whole group while one page is recognised.
- **Rollback to an older Ferry:** it neither un-privates nor un-pins what is stored. It does not re-insert a private pin (its
  `_reinsert_pins` drops them) and it refuses new ones, so after a curation there the page is a pointer until the next upgrade, when
  the pin rides again. One exception: `add private` run UNDER the old Ferry releases a pin on those pages, by its own rule. Run
  `pin` again after upgrading.
- **A forked session** (`--fork-session`) is the mind itself: the pin rides.
- **A subagent:** Ferry never puts a private pin on a subagent's wire, not even for one that was started with the parent's whole
  history. The same holds for a private page kept by `priority` or mapped in by a re-thunk. What Claude Code itself sends in that
  subagent's request goes out as sent; Ferry adds nothing and cannot take it back.
- **Minimal requests:** private pages are left out of every minimal body, pinned or not, as before.

## 7. What a viewer may show (`ferry_tag.py ls --json`)

**From a viewer back to Ferry.** The `key` of a record is a selector: `unpin --key <key>`, and `pin`, `add TAG`, `rm TAG`, `yeet` with `--key`, for
the key of any page: the whole turn that holds it. A pin is found by all its pages, also when its turn is no longer in the conversation (`unpin`
only). Any other key is found by the text it stands for: in several turns it is `refused:ambiguous-key`, with the count, never guessed; the key of
another page of that turn will do. The mind runs the command in its own Bash (or `--session ID` says whose turn is meant).

**Private marks that were not put** stand in tags.json, `private_undone`: `{op id: {helper, keys, session, why, ts, seen, asked}}`. These names and
meanings are frozen since 2026-12-27; fields may be added.
- `helper`: true when a subagent asked. It is refused, nothing of the mind's is open by it, and the entry is gone after an hour.
- `keys`: every page of the turns it was about; `[]` when none is known (no turn had the words). At most 1,000; then `more` says how many are left out.
- `why`: the outcome's first word. With `failed:asker-unknown` nobody knows who asked, a helper perhaps, and `helper` is false.
- `session`, `ts`: whose, and when it was decided. `seen`: when that conversation last spoke. `asked`: a fingerprint, to know a repeat by.

The alarm `tags-private-undone` has the same ops, without the keys (ALARMS.md).

Read-only: no op, no lock, no write. It must run as the mind's own user (the files are 0600). One object on stdout:
`{"schema": "ferry-tags-view/1", "at": "...Z", "pins": [record, ...]}`, oldest pin first. When it cannot look, there is NO object: exit 4 and
the reason on stderr (no data dir, a store that does not read, a store that is gone although files beside it say that there was one).
`"pins": []` with exit 0 means that there are none. Plain `ls` is NOT this: it is for reading by eye, it also lists other tagged pages, and it
prints nothing where there is no store. One record:

    {"key": "<hash16>.<n>", "pages": 2, "tokens_est": 412, "pinned_ts": "...Z", "private": true, "pointer": "archive_X.jsonl#L5-L6",
     "sent_to": "api.anthropic.com", "sent_to_changed": false, "state": "riding", "state_ts": "...Z", "name": "core"}

The first six fields are frozen since 2026-12-25; fields and states may be added, never changed. No gist, role, position, tool name or
`by`/`via` text. `private` is true when ANY page of the group is. `pointer` and `sent_to` can be null: not known yet.
- `sent_to`: the host that this mind's Ferry sends to. `sent_to_changed`: true while the alarm stands that a private pin goes to another
  provider than the mind was told of. That alarm lasts about one turn; the receipt `private-pin-provider` stays.
- `state`: what the LAST request of the mind's own carried, and `state_ts` when that was. `riding` is seen, not concluded: every page of the
  turn was on the wire, put back by Ferry or never moved out. Anything else means: not there, or not whole, or not looked at.

| state | why not |
|---|---|
| `cut-inside-group` | a curation cut through the turn: its end is there, its beginning is not |
| `waiting-for-place` | the mind is in one long run of tool calls |
| `reworded` | some pages of the turn are other ones now, or gone |
| `retry-without-pins` | the provider refused the request, and it went out again without the pin |
| `overlay-refused` | the body with the pins in it would have been broken (alarm `tags-overlay`) |
| `not-in-this-history` | the last request was of a history without this turn: another session of the mind, also its very first messages, or it is gone from this one |
| `kill-switch`, `tags-off` | the last request went out while the switch or Ferry itself was off, or it is so now (looked up). A turn that was never moved out may be there all the same |
| `unknown` | no request since this Ferry started, or none is running; the last one went out while the tag store was unusable. `state_ts` is when a state was last known, or null |

A viewer must treat a state that it does not know like `unknown`.

**One state, of the last request, not one per session.** A mind can have several sessions, and only one of them may hold the turn. The newest
state is then the answer whichever way they are kept, and an older `riding` beside it would be read as "kept". When the session with the turn
speaks again, it is `riding` again. **Every request of the mind's own counts:** the main stream, however short, and any request with 6 messages or more
that is no subagent's. Ferry writes the state down right before each of the three places where it sends such a request (the request, the raw
one after a refused heartbeat, the one retry after a 400 or 413), whatever was done to it or left undone. Not counted:
- a heartbeat on small context: it carries no pins, by design;
- subagents, `count_tokens`, and short side calls (a title, a web search): they are not the mind's context;
- what never reaches this Ferry (Claude Code pointed elsewhere). Then `state_ts` stands still: a viewer should show it.

If the file cannot be written, it is removed or emptied (`unknown`); only where even that is impossible (a read-only disk) the last state stays, and
the log says so. The receipt `pin-off-wire` has the same word as `state`, beside its sentence. The states stand in `tags.pins.json` (0600: keys and
these words); a proxy that stopped cannot leave a `riding` behind, for the file names the process that wrote it.
- `name`: absent unless the mind gave one: `ferry_tag.py name <key> "core"`, or `--grep LABEL`; `--clear` removes it. It is the mind's own
  label for people who look; Ferry never makes or suggests one. At most 40 characters on one line, without `< > & " ' \`` or a backslash; what does not
  fit is refused, not changed. It stands in the pin's record alone: `unpin` removes it, and the pin of an edited file starts without one. No index
  line, receipt, log or metrics row has it, and it is never on the wire (only the mind's own command is). In the spool until the op is read.

## 8. Proof

One test drives a real proxy through a pin on a private page (both orders), a curation, a model change, a restart, a rollback and
the way forward, then greps every file under the proxy's directory and every CLI output for the beacon. It may appear only on the
wire and in private archive records. The claims have controls that must fail, but one: a private pin cannot reach a history that
does not hold its page, because pages are taken from the request itself.
