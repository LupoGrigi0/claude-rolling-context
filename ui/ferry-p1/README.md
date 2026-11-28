# Context Observatory (v0.3) — one mind's context, read-only

Six views of one mind's context window, each named by the question a visitor brings. Built from the
Claude Code transcript (the mind's own record of every message, tool call and API usage) and from
Ferry's `metrics.csv`, archive and `proxy-state.json`. The page reads; it never writes, never acts.

> **Claim boundary (it is on the page too, under "What this can't show").** These views show what a
> mind was *given* to think with, and what Ferry did to it. They cannot show that the mind is still
> thinking, or that it is fine. A flat or quiet page is not evidence about the mind at all. Ask the mind.

The spec is `design/context-tools/40-ui-v03-concept-and-spec.md` (Zara-c207, 2026-11-26).
`SHELL.md` is the contract for tab modules; `API.md` is the server contract.

## Run it

```sh
python3 ui/ferry-p1/server.py \
  --data-dir ~/ferry-data \
  --transcript ~/.claude/projects/<project>/<session-id>.jsonl \
  --ferry-port 5626 --port 22062            # bind defaults to 127.0.0.1
# open http://127.0.0.1:22062/   (Now is the default tab; #tide, #events, #yeeted, #voice, #ferry)
```

- Python 3 standard library only. No pip, no build step, no CDN, no external libraries. The browser loads
  `index.html`, `common.js` and `tabs/<id>.js` / `tabs/<id>.css` as native ES modules and stylesheets.
- It runs as **its own process**, never inside the proxy, so a bug here cannot break the mind's
  connection. The only thing it asks Ferry is `GET /health`.
- `--window N` is the **declared** model window (default 1,000,000 for `opus[1m]`), drawn as "declared,
  not measured": Ferry does not know the window.
- `--bind` refuses a non-loopback address unless you also pass `--allow-remote` (the page serves this
  mind's context sizes and, for non-private events, content).
- `--transcript` is optional. Without it, every transcript view says "not configured" (named, never drawn
  as zero) and the Ferry tab still works.
- **Upgrading a running server:** the page and the server ship together. A server started before v0.3
  does not serve `common.js` or `tabs/*.js`; the page then shows "The page shell did not start" rather
  than going blank. Restart the server with the same flags.

## The six tabs, and the question each answers

| tab | group | the question | what it draws |
|---|---|---|---|
| **Now** | CAPACITY | *What's in her mind right now?* | The vessel: the current window as a stack of layers, one per event (small ones merged into runs), height ∝ tokens, newest on top. The bottom band is "carried by Ferry: the index of what was yeeted". Trigger, target, window and the measured reading are lines on the vessel. Beside it: what it is made of (by type) and who put it there (by speaker), both with hover/tap highlight and "Select these". |
| **Tide** | CAPACITY | *How has Ferry been doing?* | Context over time on the **main chain** only, high and low water, each curation as an ebb (wait band, drop, undershoot as regret), and a card per curation with **time to relief** (curation → her first main-chain reading below low water). Compactions and other drops not made by Ferry are labelled as such. |
| **Events** | CAPACITY | *What happened, one thing at a time?* | Lupo's candle chart on the event axis (x = event #, not time): bottom = context before, top = after. Open box = grew; filled pink = Ferry cleared room; filled grey = a drop Ferry did not make. Click → a detail pane under the chart (type, who, time, size and how it is known, content unless private, Tier A metrics). |
| **Yeeted** | CAPACITY | *What did she forget?* | What the window holds vs what the archive holds, on one time axis and by type; then the archive line by line with Ferry's one-line note and the exact `ferry-fetch` pointer. Private lines: `[private, N tokens]`, no note. |
| **Voice** | CHANGE | *How is she sounding, and how am I?* | A seismograph on the same event axis as Events: Zara's lane on top (final text and narration, never pooled), Lupo's below (terminal and web). Up to three Tier A metric lines. Points under 100 words are hollow ("too short to trust"). Seams at Ferry curations, model changes and drops. Labelled **HYPOTHESIS: no noise floor measured yet**. Other minds: opt-in, not enabled. |
| **Ferry** | DEBUG | *Is Ferry healthy, and what did it do?* | The ledger: every Ferry row (curation, archive_write, gate, restart, error, proxy_start) as receipts, newest first, filterable; health, mode, set-points, the data-format canary, unknown columns. v0.2's detail lives here. |

**Explain** (top right, off by default) adds one plain sentence above each chart, in Lupo's words where
possible, for someone who has never seen a mind's context. **What this can't show** (footer) holds the
claim boundary and every REQUIRES. Dark is the default theme; light is one tap away.

### One vocabulary, one set of rules, across tabs

- **#i** is the event number (the x axis on Events and Voice, the label on Now). **line N** is the
  transcript line it came from. Every tab shows both the same way.
- **Hover** (or a first tap on a phone) shows the same tooltip for an event on Now, Events and Voice.
  **Click** opens the detail pane on Events and Voice; on Now it selects (the vessel's job is choosing),
  and "Open on Events →" takes the last band picked to its details.
- Cross-links: Voice → "This event on Events"; Events → "This message on Voice", and from a Ferry candle
  to Yeeted and Tide. Links are `#tab?i=N`, so they can be shared.
- **Colours** come only from `common.js`: one hue per family (Zara, Lupo, others, tools, system, Ferry),
  registers by opacity. Only Ferry's own curation is pink; a drop Ferry did not make is grey and says so.
  Private is a flat grey. In light mode colour alone does not separate every pair for colour-blind
  readers, so type is always also named (legend, tooltip, labels).
- **An estimate never looks like a measurement:** estimates are hatched or dashed, and named once in
  each legend. Blank is never drawn as zero.
- Gaps of more than 10 minutes between events are seams on both Events and Voice.

### Vocabulary (proposed; Lupo decides)

These words are **proposed, not settled**. They are on the page because they are short and Lupo used
the first two himself; Lupo decides whether they stay.

- **yeet**: move content out of the window into the archive. **yoink**: bring archived content back.
- **ka-thunk / re-thunk**: yeet / yoink a whole tagged set in one move.
- **curate**: Ferry's automatic yeet at the high watermark. **fetch**: the mind yoinks one pointer.
  **rehydrate**: a query-driven yoink of a whole thread. **plop**: one mind hands another a packaged set.

**"Propose yeet" / "Propose yoink" never act.** Selecting layers (Now), candles (Events) or archive lines
(Yeeted) composes a message *to the mind*: sequence numbers or pointers, types and sizes, never content.
A person copies it and sends it; Lupo decides to ask, and the mind agrees or says why not (D-03, D-11).
Carrying it out in Ferry REQUIRES F4 (tags) and F9 (control).

## API

`API.md` is the contract. In short (D-12: one server per mind; a fleet view would aggregate these):

| path | schema | for |
|---|---|---|
| `/api/v1/meta` | ferry-p1.v2 | sources and their states, set-points, declared window, REQUIRES |
| `/api/v1/series` | ferry-p1.v2 | Ferry's rows (Ferry tab; Tide's set-point history and gate rows) |
| `/api/v1/witness[?range=ferry\|all]` | ferry-p1.v2 | the main chain (transcript usage), curations with time to relief, compactions, shrinks |
| `/api/v1/events[?after_i=N&fields=…]` | ferry-observatory.v3 | one record per event since the last compaction, with tokens and how they are known |
| `/api/v1/event/<seq>` | ferry-observatory.v3 | the content of one event; never for a private one |
| `/api/v1/window` | ferry-observatory.v3 | the current window's layers, totals and the residual |
| `/api/v1/archive` | ferry-observatory.v3 | Ferry's archive summary, notes (gists) and pointers; private lines have no note |
| `/api/v1/voice` | ferry-observatory.v3 | Tier A metrics per message, registers kept apart, seams and the event axis |

Every response carries `schema` and `server_version`; the page draws nothing from a schema it does not
know and says so in the footer canary.

**Main chain** means the transcript's own main-loop API calls (non-sidechain, one per requestId), not
Ferry's "interleaved" label. Confusing the two was v0.2's headline bug.

## Privacy (D-01)

- **Private events** are any whose tool name contains `diary`, or whose tool input or path touches
  `diary.md` or `private_PIA`. They are served as type `private` with their size only: no content, no
  speaker, no type, no metrics, everywhere (Now, Events, Voice, Yeeted, proposals). The page never even
  requests their content. A private archive line shows `[private, N tokens]` with no note and no role.
- The server reads the transcript in memory to weigh events (characters) and compute voice metrics.
  It serves content only through `/api/v1/event/<seq>`, one non-private event at a time, tool inputs and
  results cut at 20,000 characters. Thinking is not recoverable from the transcript and is never shown.
- The injected index (Ferry's prefix) is not served raw, because it carries notes for private lines; the
  archive endpoint serves the notes with private ones withheld.
- Nothing from the transcript or the archive is logged. The request log has method, path and status only.
  Error responses carry an exception class name only.
- Screenshots in `shots-v03/` mask all content and notes before capture.

## Files

| file | what it is |
|---|---|
| `server.py` | the read-only server (stdlib) |
| `index.html` | the shell: nav, routing (`#tab?i=N`), Explain, theme, the "can't show" sheet, shared CSS |
| `common.js` | the shared module: fetch + schema check, colours, formats, chart toolkit, event helpers, the proposal composer |
| `tabs/<id>.js`, `tabs/<id>.css` | one module and one stylesheet per tab |
| `SHELL.md`, `API.md` | the contracts |
| `shots-v03/integrate.mjs` | renders every tab at 384×694 and 1440×900 in headless Chrome and checks the key facts against the API: `node --experimental-websocket shots-v03/integrate.mjs <port> shots-v03` |
| `*-REPORT.md` | build and integration reports |
