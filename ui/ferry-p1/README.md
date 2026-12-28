# Context Observatory (v0.5) — one mind's context, read-only

Six views of one mind's context window, each named by the question a visitor brings. Built from the
Claude Code transcript (the mind's own record of every message, tool call and API usage) and from
Ferry's `metrics.csv`, archive and `proxy-state.json`. The page reads; it never writes, never acts.

> **Claim boundary (it is on the page too, under "What this can't show").** These views show what a
> mind was *given* to think with, and what Ferry did to it. They cannot show that the mind is still
> thinking, or that it is fine. A flat or quiet page is not evidence about the mind at all. Ask the mind.

The spec is `design/context-tools/40-ui-v03-concept-and-spec.md` (Zara-c207, 2026-11-26), with the v0.4
round on top: `design/context-tools/42-v04-spec.md` (from Lupo's L-07 desktop and L-08 phone reviews).
`SHELL.md` is the contract for tab modules; `API.md` is the server contract.

## Run it

From the root of the repository that contains `ui/ferry-p1/` (Ferry's repo, or this one):

```sh
python3 ui/ferry-p1/server.py \
  --data-dir ~/ferry-data \
  --transcript ~/.claude/projects/<project>/<session-id>.jsonl \
  --ferry-port <port> --port 22062 \
  --human <your collaborator's name>        # optional; bind defaults to 127.0.0.1
# stdout, ONE line: the URL to open, http://127.0.0.1:22062/
# Now is the default tab; #tide, #events, #yeeted, #voice, #ferry
```

Quick look with no data at all: `python3 ui/ferry-p1/server.py --data-dir /tmp/empty --port 0` starts,
prints its URL, and every tab says what it could not read (never a zero).

### Access

No authentication: per-mind tools rely on the fleet-wide HACS authentication planned after Independence V2.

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
- **Names and pronouns are config, not code.** `--mind`, `--mind-label`, `--glyph`, `--color`, `--profile`
  (default `~/.claude-mirror/profile.json`), `--pronouns`, `--human`, `--human-pronouns`, `--web-mark`
  and `--human-match`, each also an env variable (`FERRY_UI_*`). Defaults are **neutral**: `--web-mark`
  and `--human-match` are empty (those features off until configured), and `--ferry-port` comes from
  `~/preferences.json` `ferry.port`, else Ferry is shown as "could not look" (never a guessed port).
  Ids are `mind-*` / `human-*`; v0.5 no longer reads the v0.3 ids. See `API.md`.
- **Pronouns are the mind's to declare (v0.5).** Put them in the mind's OWN profile:

  ```json
  { "glyph": "✳", "color": "#05336b",
    "pronouns": { "subject": "she", "object": "her", "possessive": "her" } }
  ```

  or pass `--pronouns she/her/her`. **Unset = no pronoun**: the page uses the name ("What's in
  Kestrel's mind right now?"). A subject of "they" takes plural verbs ("How are they sounding?").
- **The collaborator is named, never "the human".** `--human <name>` (and optionally
  `--human-pronouns he/him/his`). Unset, the page says "collaborator". A viewer can rename either
  person for their own browser under Settings.
- **Colours follow the mind.** The mind's own words and thinking are drawn in a bright variant of its
  profile colour (same hue, lifted so it reads on black and on white); the collaborator in a bright violet.
  The hue is kept; per theme the lightness (then saturation) moves the least it must for 3:1 on the surface
  and OKLab ΔE 15 from every other family's colour. Only when no lightness of that hue passes (measured
  2026-11-30 over 36 hues: 3 of 36, the reds at 0°, 340°, 350°, which sit on the Others orange) does the
  page keep the validated default blue, and it says why under Settings.
- **Upgrading a running server:** an older server serves the v0.5 page (it reads the page files from disk),
  but without `identity.pronouns` the page uses names in place of pronouns, and without the v0.5
  `/series` fields the Ferry tab shows no second-witness verdicts. Restart with the same flags.
- **Main chain (v0.5).** When Ferry's `metrics.csv` has a `stream` column, a request row is on the main
  chain only if its stream is `main`. An injection into any other stream (a side call, an agent) is shown
  as "injected into a non-main call", never as relief. Each curation's next main-chain row and curated
  request are checked against the transcript's main loop, and any disagreement is shown, not resolved.
- **Windows (v0.5.1).** The server runs without `pwd` / `os.getuid` (Lodestone's fix, feba090): the default
  `--mind` is your login name (getpass).
  `tests/test_D2_windows.py` simulates this on Linux.
- **Upgrading from before v0.3:** the page and the server ship together. A server started before v0.3
  does not serve `common.js` or `tabs/*.js`; the page then shows "The page shell did not start" rather
  than going blank. Restart the server with the same flags.

### Whose curation is it? (server 0.8.2)

Ferry stores the curations of every conversation that goes through it: the mind's own, and each helper (subagent) it starts.
The newest is nearly always a helper's. The Observatory shows the mind's own, by content:

- **Own** = the messages a stored chain took out run through this transcript in order, up to the last one (page keys, the
  mind's own Ferry clone's `proxy/pagekey.py`). At least 50% of the messages that can decide; measured: 98-100% for a mind's own,
  0% for a helper's. A helper forked from the conversation shares its beginning and fails at its end.
- **The active chain** is the own chain that ends furthest in the history as it is now (Ferry's own rule). Its last message is
  **the cut**, plain text included.
- **Words are served only from the mind's own archive lines.** A helper's lines are one row: how many, how much; no pointer. When
  nobody can tell, no notes are shown, and the page says so. No page keys (no clone found) = nobody can tell.
- **"Curated N times" is one number**, from `curation_table` in server.py, the same on Tide, Yeeted, Events and Ferry: the
  mind's own curations that LANDED (a later main request carries the prefix and is clearly smaller, or the main chain shrank by
  it), called 1, 2, 3 ... on the page. Planned ones that never took effect, helpers' and unclear ones are named apart and never
  drawn; one planned a moment ago is "just now, not felt yet" until the next request. The groups add up to Ferry's rows. Ferry's
  own cycle number counts every conversation's: it stands under the details, because Ferry's logs use it.
- **The first reading takes seconds** (every page of the transcript and the archive is hashed once), so the server starts it by
  itself; a request meanwhile waits for that same reading.

### Pinned, and Ferry's private marks (server 0.8.0)

- **The Pinned tab needs Ferry 751c742 or later.** Before it, a page made private while an emergency curation was
  running could keep a few of its words in Ferry's own index line; this page cannot see that from outside.
- **A page Ferry holds private is private on every tab** (Now, Events, Yeeted, Voice, Pinned): size only. The server reads
  Ferry's marks (`GET /tags/view`, else `<clone>/proxy/ferry_tag.py ls --json`, and the keys in `<data-dir>/tags.json`)
  and finds the pages in the transcript with the page keys of the mind's own Ferry clone (`--ferry-repo`). One page found
  makes its whole TURN private: every call, every result, side branches too. A page that matches no line is placed by
  Ferry's own record of the conversation (`tags.view.json`), and the page says so; without that record, everything is withheld.
- **It fails closed.** Tags on, but the marks unreadable (Ferry not answering, no `ls --json`, the store torn, or
  missing where something says there was one): every event is withheld and a banner says why. The same when tags are
  declared but OFF (a refused config, the kill switch): a page marked private then is not protected. Tags off and not
  declared: pages the store still marks stay private; the rest follows the mind's own `"observatory"` rules.
- **Whoever quotes a private page later makes a new turn, and that one is shown.**
- **The default is withhold** when Ferry's tags are on and the mind declared nothing in `~/preferences.json` `"observatory"`.
- **A pin's state describes the last request Ferry saw, not this moment.** The page prints its time and age, and says "in her
  view now" only while that request is under 10 minutes old.

## What's new in v0.4

From Lupo's desktop (L-07) and phone (L-08) reviews of v0.3.2. Everything he praised stays: the
question-named tabs, "Who put it there", "Open on Events", "Show on chart", "Follow now", the copy.

**Every tab (the shell, `common.js`)**
- A title bar on every tab: the mind's own glyph on its colour and its name, a **baby battery** (context
  share of the declared window: calm below the target, amber past it, red past the trigger) with its
  percentage, and a **Ferry status dot** (green healthy / amber held or stale / red down or locked out /
  grey could not look). The browser tab's **favicon is the same battery**, redrawn on every reading.
- A **gear** opens settings: theme, Explain at start, line weight (normal / **chunky**, the default) and
  names (per browser; blank = the server's).
- **Chunky** is one set of tokens (`weights()` and CSS `--w-*`): lines, marks, candles, seams and strips
  about twice as heavy; every chart reads them when it draws.
- **Touch, the same on every chart** (`gestures()` / `zoomPan()`): two-finger pinch zooms, two-finger
  drag pans, one finger along the chart pans; one finger across it scrolls the page, and two fingers on
  a chart never scroll or zoom the page.
- **Twisties** (▸/▾) on every secondary section, each remembered per tab. Only the viewer's own clicks are
  remembered; a first-visit default is not.
- **Breadcrumbs:** "Open on Events" and the other cross-tab jumps leave a "← back to Now · #1498" chip.
  The chip and the phone's back button return to the same tab, view and scroll.
- A narrower desktop rail (200 px). No "Zara" or "Lupo" in tab code: names come from the server.

**Per tab**
- **Now:** a smaller number with a **battery bar** as the headline graphic (the part written since the
  last reading is striped). Zoom and "Newest ↑" anchor on the **newest layer**, never on the empty top of
  the window. Pinch and two-finger pan on the vessel. "Who put it there" sits right under it, then "Act on
  a selection" (closed) and "What it's made of" (closed on a phone). A selection chip says "N layers
  selected · Propose yeet / yoink · Clear" and what selecting is for.
- **Tide:** a **Time ↔ Sequence** toggle (sequence = the readings side by side, a seam where a pause was).
  The curation card says it plainly: "Ferry curated at 05:05 · she felt it at 05:42 (36 min later)", with
  one line of why; the numbers sit under "The details".
- **Events:** Ferry and drop bars, seams and wicks now **widen with the candles** (one width rule). Chunkier
  candles: a thicker outline, a light fill for growth, solid for a shrink. It opens on the last 30 events
  on desktop and the last 12 on a phone. A selection chip with a count; the legend and "Act on a selection"
  are twisties.
- **Yeeted:** the headline is **one bar**, archive left and window right of Ferry's cut, split by type. The
  by-date chart is replaced by the **memory strip**: the whole conversation since the boundary, width =
  size, each piece coloured by where it lives now. Tap a piece for its archive group and fetch pointer, or
  "Open #i on Events" for a piece still in the window.
- **Ferry:** a **big status light** with one plain sentence (the same rule as the title-bar dot). "curated
  request" is now **"curated & sent"**. Every receipt kind, and the word "receipts", has a tap/hover
  definition. The strip is taller and chunkier; real errors are red crosses. An "upstream 404; not a
  turn" error is drawn as a muted paired side event, never a red error, and only when the note says
  "not a turn"; the raw row stays.
- **Voice:** no new metrics; chunky lines, the shared touch, twisties and config names.

**Fixed in the integration** (`V04-INTEGRATION-REPORT.md`): a chart redrawn under the fingers could strand a
finger and kill the next pinch (Yeeted and Ferry); a mode other than `ferry` read as "healthy and curating";
twisty defaults were saved as if the viewer had chosen them; a private event's missing time printed as
"1/1" on the event axis (since v0.3).

## The six tabs, and the question each answers

| tab | group | the question | what it draws |
|---|---|---|---|
| **Now** | CAPACITY | *What's in {Name}'s mind right now?* | The vessel: the current window as a stack of layers, one per event (small ones merged into runs), height ∝ tokens, newest on top. The bottom band is "carried by Ferry: the index of what was yeeted". Trigger, target, window and the measured reading are lines on the vessel. Beside it: what it is made of (by type) and who put it there (by speaker), both with hover/tap highlight and "Select these". |
| **Tide** | CAPACITY | *How has Ferry been doing?* | Context over time on the **main chain** only, high and low water, each curation as an ebb (wait band, drop, undershoot as regret), and a card per curation with **time to relief** (curation → the mind's first main-chain reading below low water, from the transcript). Compactions and other drops not made by Ferry are labelled as such. |
| **Events** | CAPACITY | *What happened, one thing at a time?* | Lupo's candle chart on the event axis (x = event #, not time): bottom = context before, top = after. Open box = grew; filled pink = Ferry cleared room; filled grey = a drop Ferry did not make. Click → a detail pane under the chart (type, who, time, size and how it is known, content unless private, Tier A metrics). |
| **Yeeted** | CAPACITY | *What did {Name} forget?* | What the window holds vs what the archive holds, on one time axis and by type; then the archive line by line with Ferry's one-line note and the exact `ferry-fetch` pointer. Private lines: `[private, N tokens]`, no note. |
| **Voice** | CHANGE | *How is {Name} sounding, and how am I?* | A seismograph on the same event axis as Events: the mind's lane on top (final text and narration, never pooled), the collaborator's below (terminal and web). Up to three Tier A metric lines. Points under 100 words ("too short to trust") are hidden until "Show short ones" is pressed. Seams at Ferry curations, model changes and drops. Labelled **HYPOTHESIS: no noise floor measured yet**. Other minds: opt-in, not enabled. |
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
- **Colours** come only from `common.js`: one hue per family (the mind, the collaborator, others, tools, system, Ferry),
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

- **Private by name or diary call.** Private events are any whose tool name contains `diary` or
  `recover_context`, or whose tool input (Write content, Bash command, Edit text, any path) contains a HACS
  diary call (`add_diary_entry`, `get_diary`, `recover_context`), `diary.md`, a `diary-*.py` script or
  `private_PIA`; and the results of those calls. The script case is Lodestone's: an entry written as a small
  script, then run by Bash (spec 43 D.1). This is still a **name match**: diary text read back by a call that
  names none of these (a Read or a shell cat of a file not named like a diary) is NOT caught, and the page
  says so wherever it counts private events: "N private by name or diary call (content can still be private)". They are served as type `private` with their size only: no content, no
  speaker, no type, no metrics, everywhere (Now, Events, Voice, Yeeted, proposals). The page never even
  requests their content. A private archive line shows `[private, N tokens]` with no note and no role.
- The server reads the transcript in memory to weigh events (characters) and compute voice metrics.
  It serves content only through `/api/v1/event/<seq>`, one non-private event at a time, tool inputs and
  results cut at 20,000 characters. Thinking is not recoverable from the transcript and is never shown.
- The injected index (Ferry's prefix) is not served raw, because it carries notes for private lines; the
  archive endpoint serves the notes with private ones withheld.
- Nothing from the transcript or the archive is logged. The request log has method, path and status only.
  Error responses carry an exception class name only.
- Screenshots in `shots-v03/` and `shots-v04/` blur all content and notes before capture. The v0.4
  screenshots still carry context sizes, times and tool names, so they are **not committed**; only the
  scripts that take them are.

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
- **Who fails closed.** A mind that declared privacy stays fail-closed; a mind that never declared it does not
  go blank on a transient parse error. With `--privacy-required` (env `FERRY_UI_PRIVACY_REQUIRED=1`) a missing,
  unreadable or invalid file or block always withholds, from startup. Without it, a broken file withholds only if
  this server has read a valid `observatory` block since it started; otherwise it shows, and the page says
  "privacy rules could not be read; this mind has no declared privacy, showing" (`privacy.degraded: true`). A
  mind holding personal data (a PM holding a client's material, say) should launch with `--privacy-required`, so
  a file broken before the server starts can never show it.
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

## Files

| file | what it is |
|---|---|
| `server.py` | the read-only server (stdlib) |
| `index.html` | the shell: nav, routing (`#tab?i=N`), Explain, theme, the "can't show" sheet, shared CSS |
| `common.js` | the shared module: fetch + schema check, colours, formats, chart toolkit, event helpers, the proposal composer |
| `tabs/<id>.js`, `tabs/<id>.css` | one module and one stylesheet per tab |
| `SHELL.md`, `API.md` | the contracts |
| `shots-v03/integrate.mjs` | renders every tab at 384×694 and 1440×900 in headless Chrome and checks the key facts against the API: `node --experimental-websocket shots-v03/integrate.mjs <port> shots-v03` |
| `shots-v04/integrate-shoot.mjs` | v0.4's checks at both sizes: page width, 44 px targets, console, twisty memory, the Ferry status rule, names override, line weights, synthetic two-finger touch on every chart (with an off-chart control), mouse wheel/drag, Yeeted tap, breadcrumbs: `node --experimental-websocket shots-v04/integrate-shoot.mjs <port> shots-v04 [phase]` |
| `shots-v04/v04-compare-ids.py` | compares every number of two servers' APIs after mapping the old ids to the new |
| `tests/run_all.py` | **the v1 proof pass**: one test per ship-card row O1..O16 on a SYNTHETIC fixture, each with a control that breaks the product and must make it FAIL; prints `N passed of 16`, exits non-zero on any FAIL, COULD-NOT-RUN or control that does not fail: `python3 ui/ferry-p1/tests/run_all.py` (needs Chrome + node for O9–O14's page halves; `--only O4,O9`, `--no-controls`, `-v`). O1 also checks this mind's live data when `~/ferry-data` and a transcript exist (else COULD-NOT-RUN) |
| `*-REPORT.md` | build and integration reports |
