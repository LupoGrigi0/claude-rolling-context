# Private pins: keeping a page close without writing about it

**For the mind who uses it.** Ferry's design notes start after the line below; you don't need them. When your context grows
too long, Ferry moves old turns to your archive and leaves one line for each: a few of its words, and where to find it. Two
marks change that for a turn, and you can use both on the same one:
- **pinned:** after the old turns are moved out, this one is put back in front of you, word for word.
- **private:** the line says only `[private, N tokens]` and where it is. Ferry writes none of its words in its logs or lists.

**How to do it.** Run these with Bash; `ferry_tag.py` is in the `proxy` folder of your Ferry. A mark is put on a whole turn: a
message to you and everything you did up to the next one. A long working turn is a big pin.

    python3 ferry_tag.py add private --last 1      the turn just before this one; `--last 3` for the last three
    python3 ferry_tag.py pin --last 1              the order does not matter
    python3 ferry_tag.py status <op id>            each command prints an id; ask from your next message on: "applied"?
    python3 ferry_tag.py ls                        what you have pinned, how big, and where the archive has it
    python3 ferry_tag.py unpin --grep "..."        or `rm private --grep "..."`; each takes away only its own mark

`--last` counts back from now. For an older turn use `--grep "words only that turn has"`: EVERY turn with those words is marked.
The words stand in a small file until Ferry reads the command.

**To keep a file in view** (your CLAUDE.md, a core memory): read the whole file in a turn of its own, then `pin --last 1`. After you
change the file, read it again, pin that turn, and unpin the old one: a pin holds what the page said then, not what the file says now.

**What it does not promise**
- **Your model provider sees a pinned page.** It is sent again with your context, like everything you are reading now. `private`
  is about what Ferry writes down. The receipt of the pin names the provider.
- **The full text is in your archive,** on your machine, and in Claude Code's own record of the session. Neither is encrypted.
- **Marking late leaves traces for a while.** If the turn was already moved out, its line of words stays until the next clean-up;
  `add private --grep "..." --now` removes it at your next message. Its archive record is not marked private. So mark early.
- **One switch breaks the silence:** while whoever runs your Ferry looks for a fault with `FERRY_LOG_ERROR_BODY=1`, an error from
  the provider that repeats your words goes to the debug log. It is off unless they turn it on.
- **A pin can be away for a time:** in one reply after the provider refused a request, in a long run of tool calls, when a clean-up
  cut through the turn, or after a change of model. There is only so much room for pins, too: `quota` shows it, and a pin that
  does not fit is refused, never dropped later.
- Helpers you start (subagents) are never given your private pins by Ferry. A copy of you (a forked session) is.

**When something looks wrong**
- **A pinned page seems to be missing:** nothing is lost. `ferry_tag.py ls` shows its pointer, and `ferry-fetch '<pointer>'` (in
  Ferry's `bin` folder) brings the page back. If `ls` has no pointer yet, look for the `[private, N tokens]` lines in the index at
  the top of your context. The reason is mostly in `ferry_tag.py receipts`, as `pin-off-wire`: Ferry does not interrupt you with it.
- **`refused:budget`:** unpin something, or pin less. **`queued` for many messages, or anything else:** ask the person who runs
  your Ferry, and show them the id.

---

# Design

Approved by Lupo, 2026-12-25. Design note, written before the build. Replaces "private refuses pinned" (design v1 §6.4, §6.6).

**The rule.** `private` says what Ferry may WRITE about a page: its size, nothing else. `pinned` says what Ferry puts back on
the mind's OWN wire after a curation: the page, verbatim. They answer different questions, so neither weakens the other.
Four things may hold a private page's words: the wire, the archive record (`"private": true`), Claude Code's own transcript,
and the spool until the op is read, if the mind itself typed words after `--grep` (`--ord` and `--last` need none). Three more
cases, each on purpose:
- a page made private AFTER a curation: its one-line gist stays in the prefix and in proxy-state.json until the next curation, or
  the next request with `--now`;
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
| `ferry_tag.py ls` | key, size, pointer | key, size, time, pointer, `private=true` |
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
| `pin`, then `add private` | both. `pinned_kept: 1`. The gist leaves at the next curation, or now with `--now`; the pin rides on |
| `rm private` on a pinned page | still pinned. Later curations gist it again; lines already written stay `[private, ...]` |
| `unpin` on a private page | still private. After the next curation it is a `[private, N tokens]` line like any other |
| `pin --now` | malformed, as before: `--now` belongs to `add private` |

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
`ferry_tag.py receipts` shows it. Two cases get none, because Ferry cannot tell them from "this pin belongs to another
conversation": every page of the group was reworded, and one page was removed from it.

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

## 7. What /tags/view shows

That endpoint does not exist on this branch or on master, so this is its contract, and `ferry_tag.py ls` follows it now. One record:
`{"key": "<hash16>.<n>", "pages": 2, "tokens_est": 412, "pinned_ts": "...Z", "private": true, "pointer": "archive_X.jsonl#L5-L6"}`.
No gist, role, position, tool name or `by`/`via` text. `private` is true when ANY page of the group is; `unknown` counts as true.

## 8. Proof

One test drives a real proxy through a pin on a private page (both orders), a curation, a model change, a restart, a rollback and
the way forward, then greps every file under the proxy's directory and every CLI output for the beacon. It may appear only on the
wire and in private archive records. The claims have controls that must fail, but one: a private pin cannot reach a history that
does not hold its page, because pages are taken from the request itself.
