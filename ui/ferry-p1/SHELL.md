# Context Observatory v0.4: the shell and `common.js`

This is the contract for whoever writes `tabs/now.js`, `tabs/tide.js`, `tabs/events.js`,
`tabs/yeeted.js` and `tabs/voice.js`. The spec is
`design/context-tools/40-ui-v03-concept-and-spec.md`. Where this file and the spec disagree, the
spec wins and this file is the bug.

All six tabs are built (v0.3.1, integrated 2026-11-27). Section 8 lists what the integration added
to this contract. **Section 9 is the v0.4 foundation** (spec `design/context-tools/42-v04-spec.md`,
"Shell (every tab)"): identity, battery, settings, names, twisties, breadcrumbs, the touch helper and
the chunky tokens. Read 9 before changing a tab for v0.4.

## Files

| file | what it is |
|---|---|
| `index.html` | The shell: the title bar (identity, baby battery, Ferry dot, crumb chip, Explain, gear → settings), nav (phone segmented control, desktop left rail, 200 px), hash routing with breadcrumbs, the live favicon, the "What this can't show" sheet, footer canary. It holds the layout CSS and the shared component classes (`.co-*`). |
| `common.js` | The shared ES module. It is the only place colours, the type → colour map, number formats and chart helpers are defined. |
| `tabs/<id>.js` | One module per tab. |
| `tabs/<id>.css` | One stylesheet per tab. **The shell loads it** (every tab has one, even if nearly empty). A tab never injects its own `<link>`. |
| `shots-v03/shoot.mjs` | A headless-Chrome screenshot script for every tab at 384×694 and 1440×900. Run it with `node --experimental-websocket shoot.mjs <port> <outdir>`. |
| `shots-v04/v04-shoot.mjs` | v0.4: every tab at both sizes, plus the settings sheet, names, favicon, breadcrumbs (chip and the browser's back), twisty memory, and synthetic two-finger touch on the Events chart (`Input.dispatchTouchEvent`). `node --experimental-websocket v04-shoot.mjs <port> <outdir> [tabs\|shell\|touch]`; `HOST=` for a non-loopback server. Content panes are blurred before every shot. |

The server must serve `/common.js` and `/tabs/*.js` as `text/javascript`. The v0.3 `server.py`
does. **The v0.2 server does not**: on an old server the page shows a banner, "The page shell
did not start", instead of going blank.

## The tab module contract

```js
// tabs/<id>.js
import { … } from "../common.js";

export const id = "now";                       // must equal the file name and the hash (#now)
export const label = "Now";                    // optional: short nav label (default: id, capitalised)
export const group = "CAPACITY";               // "CAPACITY" | "CHANGE" | "DEBUG"
export const question = "What's in her mind right now?";
export const explain = "Like you, a mind can only hold so much at once. …";  // ONE plain sentence

export function mount(el, api) {               // may be async
  // el: an empty <div class="tabbody">, full content width. Render into it.
  return {                                     // every hook is optional
    refresh() {},   // called every 15 s while this tab is visible and the page is not hidden
    resize() {},    // the window was resized while visible, or the tab is shown after a resize
    shown() {},     // the tab became visible again (it stays mounted when hidden)
    hidden() {},    // the tab was hidden
    unmount() {},   // reserved. The shell keeps tabs mounted today.
    focus(params) {}, // another tab linked here: #events?i=443 -> focus({i: "443"}). Open that item.
    // v0.4 breadcrumbs (§9.5), all optional:
    snapshot() {},    // -> a small JSON-able object of what to restore (selection ids, zoom). Called just
                      //    before this tab jumps elsewhere with api.navigate().
    restore(snap) {}, // coming BACK to this view (crumb chip or the browser's back): re-apply snapshot().
    crumbLabel() {},  // -> the crumb's detail ("#1498", "2 layers"); default: the jump's i param.
  };
}
```

- **The shell renders the question and the explain sentence.** Do not repeat them in `el`. The
  sentence sits above your chart. It is visible only while Explain is on.
- **Tabs are mounted lazily** on first visit and then **kept alive**. Your zoom and selection
  state survive tab switches.
- **Big:** the main chart takes the full width of `el` and **at least 60% of the viewport
  height**. Use `chartHeight()`. On phone the top bar takes about 120 px.
- **No horizontal page scroll** at 384 px. Use 44 px targets for buttons (`.co-chip` chips are
  36 px tall and are the only exception).
- **Privacy (D-01):** never render content for an event with `private: true`. Draw it with
  `PRIVATE_COLOR` and its size only.
- `api.get` returns errors as values. **Render the failure** ("not served yet", "unreachable")
  in the chart's place. Never render it as zero or as an empty chart that looks like data.

### `api` (the second argument to `mount`)

| member | what it does |
|---|---|
| `api.get(path, opts)` | Same as `getJSON` (below). Paths are relative: `"api/v1/events"`. |
| `api.meta(force=false)` | `/api/v1/meta`, cached for 30 s and shared by all tabs. Resolves to a `getJSON` result. |
| `api.explainOn()` | Returns `true` if Explain mode is on. |
| `api.onExplain(fn)` | Subscribes `fn(on)`. Returns an unsubscribe function. You rarely need it: see Explain below. |
| `api.onTheme(fn)` | Subscribes `fn("dark"\|"light")`. Redraw anything that baked a **resolved** colour. Not needed if you use `var(--…)` colours. |
| `api.navigate(id, params?)` | Switches tab. With params, `#id?k=v`: the target's `focus(params)` hook runs after it mounts (or at once if it is already showing). Events and Voice take `{i}` (the event number). **v0.4: it also pushes a breadcrumb** (§9.5): the title bar shows "← back to Now · #1498", and the chip or the phone's back button returns to this tab, its scroll position and its `snapshot()`. |
| `api.names()`, `api.onNames(fn)` | v0.4: `{mind, mindLabel, human, glyph, color}` (§9.2). Never write a name into a tab. |
| `api.weights()`, `api.onWeight(fn)` | v0.4: the chunky tokens (§9.3); read them at DRAW time. The shell already calls your `resize()` after a weight change. |
| `api.twisty(opts)` | v0.4: `C.twisty()` with this tab's id filled in (§9.4). |
| `api.openSheet({title, html})` | Opens the shared bottom sheet (a dialog on desktop). |
| `api.isActive()` | Returns `true` while this tab is the visible one. |
| `api.tab` | `{id, label, group, question, explain}` as the shell resolved them. |

## `common.js` exports

### 1. Fetch with schema check

| export | signature / value |
|---|---|
| `UI_VERSION` | `"0.3.0"` |
| `ACCEPTED_SCHEMAS` | `["ferry-p1.v2", "ferry-observatory.v3"]`. v2 = meta/series/witness; v3 = events/event/window/archive/voice. |
| `getJSON(path, {accept?, timeoutMs?=15000})` | `Promise<Result>`. **Never throws.** |
| `seen` | `{schema, server_version, errors}`: the last schema and version seen, plus failures keyed by path. The footer canary and banners read it. |
| `pick(obj, "a.b.0.c", fallback)` | A safe deep read. Returns `fallback` only when a step is **missing**. A `null` the server sent comes back as `null`: blank is not zero, and a blank that was sent is not a field that is missing. |
| `arr(x)` | Returns `x` if it is an array, else `[]`. |

The `Result` object:

```js
{ ok: true,  data, schema, status }
{ ok: false, kind, message, status, schema, data }
// kind: "unreachable" | "timeout" | "not-json" | "not-found" | "http" | "schema"
// "not-found" = HTTP 404: the endpoint is not served (yet). Show "not built yet".
// "schema"    = the response's schema is not in `accept`. It is NOT drawn.
```

### 2. Formatting

Numbers sit in elements with class `num`, or in SVG text, both of which are tabular-nums. Blank is
never zero.

| export | example |
|---|---|
| `BLANK` | `"—"` |
| `fmt(n, blank="—")` | `391949` → `"391,949"`. Negative numbers use a true minus. `null` → `"—"`. |
| `fmtSigned(n)` | `-5` → `"−5"`, `12` → `"+12"`. |
| `fmtK(n)` | `950` → `"950"`, `391949` → `"392k"`, `1.2e6` → `"1.2M"`. This is the axis default. |
| `fmtPct(fraction, digits=1)` | `0.3957` → `"39.6%"`. |
| `fmtDur(sec)` | `"45 s"`, `"36 min"`, `"2.4 h"`, `"1.5 d"`. |
| `tUTC(epochSec, withDate=false)` | `"05:42:01Z"` / `"2026-11-26 05:42:01Z"`. Every time on the page is UTC. |
| `tShort(epochSec, spanSec)` | An axis label sized to the span: `"05:42"`, `"11/26 05h"` or `"11/26"`. |
| `esc(s)` | HTML-escapes `s`. Use it on **every** server string you put in `innerHTML`. |
| `shortModel(m)` | `"claude-opus-5-5-20261101"` → `"opus-5-5"`. |
| `numHTML(t)` | Returns `<span class="num">t</span>`. |
| `TAG_OK`, `tagReq(what)`, `tagHyp(what?)` | The D-14 tags: AVAILABLE TODAY / REQUIRES: … / HYPOTHESIS: … (Voice: `tagHyp()` gives "HYPOTHESIS: no noise floor measured yet"). |

### 3. Colour: the one type → colour map

**Never hard-code a colour in a tab.** Use these exports. Every colour is a CSS variable, so the
light/dark switch needs no redraw.

| export | what it is |
|---|---|
| `FAMILIES` | The families, keyed by who put the event there: `mind, human, others, tools, system, ferry, other, private` (v0.4; were `zara, lupo`). Each has `{label, short, dark, light}`. `mind`/`human` labels are filled in from the names (§9.2). |
| `FAMILY_ORDER` | The legend order. |
| `TYPES` | The spec's event types → `{family, label, alpha}`. `alpha` separates registers inside one family (mind final 1, narration .7, thinking .6; tool result 1, tool call .65). v0.3 keys (`zara-*`, `user-lupo-*`) still resolve, for one version. |
| `ID_ALIASES`, `canonId(id)` | v0.4: v0.3 id → v0.4 id (`user-lupo-terminal` → `human-terminal`, `zara-thinking` → `mind-thinking`, `zara` → `mind`, …). `typeInfo` canonicalises for you; use `canonId` where a tab compares ids itself. |
| `typeInfo(type, {private?})` | Returns `{type, base, family, label, alpha, color, colorVar}`. `"tool-call:Bash"` → base `tool-call`, label `"Tool call: Bash"`. An unknown type → family `other`, label `"Other (<type>)"`. `private:true` → the grey family. |
| `typeColor(type, {private?})` | Returns `"var(--fam-<family>)"`. Use it in `style` (`style:{fill: typeColor(t)}`); SVG presentation attributes do not reliably take `var()`. |
| `SPEAKERS` | Maps speaker → family, for the speakers summary on Now. |
| `FERRY_COLOR`, `PRIVATE_COLOR`, `ALARM_COLOR` | CSS var strings. **All Ferry events are `FERRY_COLOR`.** Errors and lockouts use `ALARM_COLOR` and always carry a label. |
| `resolveColor(c)`, `cssVar(name)` | The computed colour, for a canvas or a baked value. |
| `TOKENS`, `installTheme()`, `getTheme()`, `setTheme(t)`, `onTheme(fn)` | The theme tokens. The shell installs them. Dark is the default (Lupo reads on black). |

The UI tokens tabs may use in CSS: `--bg --surface --surface-2 --ink --muted --faint --rule
--grid --accent --alarm --alarm-bg --warn --warn-bg --ok --req --req-bg --tip-bg --hatch
--trigger --target --window --model`, plus `--fam-<family>`.

**The colour contract, checked with the dataviz validator on 2026-11-26.**
- **Dark:** all-pairs CVD separation worst ΔE 9.4 (PASS), normal-vision worst 16.5 (PASS),
  contrast with the surface ≥ 3:1. The lightness band fails on purpose: brighter reads better on
  black.
- **Light:** normal-vision worst 18.4 (PASS), CVD worst ΔE **5.4** (magenta ↔ aqua, deutan:
  FAIL). In light mode, colour alone does not carry type identity.

**Rule, both modes: type is never encoded by colour alone.** Ship a legend (`swatchHTML`). Ship
hover/tap highlighting of one type. Name the type in the tooltip. Use direct labels where they
fit.

**Estimates never look like measurements.** A measured mark is solid. An estimated mark is hollow
(`swatchHTML(t, {hollow:true})`) or hatched (`ensureHatch(svg)` as the fill, or
`swatchHTML(t, {hatch:true})`). Label this once in the legend.

### 4. The SVG chart toolkit

| export | signature |
|---|---|
| `SVGNS` | The SVG namespace. |
| `svgEl(tag, attrs, parent?)` | Creates an element. `attrs.style` takes an object or a string; `attrs.text` sets the text content. Attributes that are `null`, `undefined` or `false` are skipped. |
| `createSVG(container, {height, label})` | Returns `{svg, width, height, resize(h?), clear()}`. The width is the container's width, with a pixel-exact viewBox, so 12 px text stays 12 px. Call `resize()` from your `resize` hook. |
| `scaleLinear([d0,d1],[r0,r1])` | `s(v)`, `s.invert(px)`, `s.domain()`, `s.range()`, `s.ticks(n)`, `s.copy()`, `s.clamp(true)`. |
| `scaleBand(keys, [r0,r1], {padding})` | `s(key)` gives the left px. Also `s.bandwidth()`, `s.step()`, `s.keys()`. Use it for lanes and event-sequence slots. |
| `niceStep(span, n)`, `ticks(d0, d1, n)` | Nice 1/2/2.5/5 × 10ᵏ ticks. |
| `axisY(g, y, {x, x2, n, format=fmtK, grid=true, label})` | Left axis. Labels are right-aligned at `x-4`; gridlines run from `x` to `x2`. |
| `axisX(g, x, {y, n, format(v,span)=tShort, tickValues, label})` | Bottom axis. The first and last labels are anchored inward, so they never clip. For the event-sequence axis, pass `format: v => "#" + v`. |
| `hLine(g, y, value, {x1, x2, color, dash="6 3", label, labelSide, width, below})` | A horizontal marker line (trigger, target, window, high/low water). The label carries a halo. Returns `null` (draws nothing) if the value is off-scale or not finite. |
| `vLine(g, x, value, {y1, y2, color, dash, label, width})` | A vertical seam (curation, model change: D-07, D-08). |
| `ensureHatch(svg, id?, color?)` | Returns `"url(#co-hatch)"`, a 45° hatch for **estimates only**. |
| `createTooltip(container)` | Returns `{show(html, clientX, clientY), hide(), el}`. The tooltip is clamped inside the container (`.co-chart` is `position:relative`). `html` is trusted, so `esc()` server strings. |
| `zoomPan(el, {get, set, plot, bounds, minSpan, axis="x", y?, oneFinger?})` | Zoom and pan, built on `gestures()` (§9.6). Wheel zooms around the cursor; shift-wheel or horizontal wheel pans; drag pans. **Touch: two-finger pinch zooms around the fingers, two-finger drag pans (both at once), one-finger drag along the axis pans, one finger across it scrolls the page.** Two fingers on a chart never scroll or zoom the page. A drag over 5 px swallows the next click. Returns `{reset(), zoom(k, f), pan(frac), destroy()}`. `plot()` returns `{left, width}` in px relative to `el`. `bounds` is an array or a function. `y: {get, set, bounds, minSpan, plot, zoom, mouse}` adds a second axis (a two-finger VERTICAL drag pans it; `mouse: false` keeps a mouse drag x-only). Fix round: on an x chart two fingers decide once per gesture (pinch or sideways → x; mostly vertical → y, or the PAGE when there is no `y`), see §9.6. |
| `gestures(el, {oneFinger, start, move, end, wheel})` | v0.4: the raw touch helper for surfaces that are not a domain (Now's vessel). §9.6. Every tracked pointer's move/up/cancel is followed on `window` (capture phase), so a chart may rebuild its SVG under the fingers: a finger whose node vanished is still released (v0.4 integration; it used to stay counted and kill the next pinch). Not `setPointerCapture`, which would retarget the click and break tap-to-select. |
| `createSelection()` | Returns `{has, get, toggle(id,item), add, remove, set(items,key), clear, items(), ids(), size, subscribe(fn)}`. Key items by `seq`. This one object feeds the proposal composer. |
| `chartHeight({frac=.6, min=300, max})` | Returns a px height of at least `frac` of the viewport height. |
| `observeWidth(el, fn)` | Calls `fn(width)` when the element's width changes (rAF-debounced). Returns `disconnect()`. |
| `swatchHTML(typeOr{color,alpha}, {hollow, hatch})` | An inline legend swatch. |

Chart CSS classes come from the shell: `.co-chart` (the wrapper: relative, `touch-action:pan-y`, no
text selection), `.co-svg`, `.co-grid`, `.co-axis`, `.co-tick`, `.co-axislabel`, `.co-marklabel`
(halo), `.co-tip`.

### 5. Explain mode

Explain mode is **off by default**. It is remembered per tab session.

| export | what it does |
|---|---|
| `Explain.isOn()`, `Explain.set(bool)`, `Explain.toggle()`, `Explain.subscribe(fn)` | State. |
| `Explain.register(key, sentence)`, `Explain.get(key)` | Shared keyed sentences, e.g. `"ferry.ledger"`. |
| `Explain.node(keyOrText, tag="p")`, `Explain.html(keyOrText)` | An element (or HTML) with class `explain`. **CSS shows it only while Explain is on**, so you never need to subscribe. |

Use extra sentences sparingly. The tab's own `explain` export is the one that matters. Write it
in Lupo's words where possible (L-06), for someone who has never seen a mind's context.

### 6. The proposal composer (spec "Actions"; D-03, D-11)

| export | what it does |
|---|---|
| `composeProposal(kind, events, {requester="Lupo", mind="Zara", headroom})` | Returns the peer-message **text**. `kind` is `"yeet"` or `"yoink"`. Each event is `{seq, type, tokens, provenance?, ts?, private?, pointer?}`. A private event is listed as `[private, N tokens]` with its type withheld. The message never carries content: only seq, type label, time, size (with whether it is measured or estimated) and the `ferry-fetch` pointer. `headroom` `{context, window}` adds "Your context now: …". |
| `mountProposal(container, {selection, kinds=["yeet","yoink"], requester, mind, headroom: () => ({context, window})})` | Renders "Propose yeet (N)" / "Propose yoink (N)", Clear, the composed text and **Copy**, plus the line "The page never acts on its own … REQUIRES F4 tags + F9 control". It updates itself when the selection changes. Returns `{update(), destroy()}`. |
| `copyText(text)` | Copies through the clipboard API, with a textarea fallback. Returns `Promise<boolean>`. |

Now and Events each create a `createSelection()`. Selecting layers or candles adds
`{seq, type, tokens, provenance, ts, private}`. Then call
`mountProposal(below the chart, {selection, headroom})`. Executing a proposal is out of scope:
the page never acts.

### 7. The sheet

`openSheet({title, html})` opens the shared dialog. On a phone it is a bottom sheet. The footer's
"What this can't show" uses it. A tab can use it for a long explanation, but the details pane
under the chart (spec: Events "pushes the page down") is **not** a sheet. Render that one into
`el`.

## Per-tab notes for the builders

- **Main chain is the transcript's main-loop calls, not Ferry's "interleaved" label.** v0.2's
  headline bug was exactly that confusion. `/api/v1/witness` `points` are main-loop calls,
  de-duplicated by requestId. The Ferry tab's "Reached her main loop" line uses them, and
  reproduces Ferry's own time-to-relief for each curation.
- **Voice:** `tagHyp()` goes on the chart itself. Points under 100 words are hollow. No composite
  score (D-05). Ferry curations and model changes are `vLine` seams through both lanes.
- **Events:** candles are hollow when context grows and filled when it shrinks. All shrinks are
  `FERRY_COLOR`. Collapse gaps over 10 min into a seam (`vLine`, dashed) with the gap labelled
  (`fmtDur`).
- **Tide:** draw ebbs as shaded drops in `FERRY_COLOR` at low alpha. Use `hLine` for high and low
  water. Planned vs actual landing is `tagReq("F2 CSV column")` until the column exists.
- **Yeeted:** a private row shows `[private, N tokens]` and no gist. Every row gives its exact
  `ferry-fetch` pointer.
- **Now:** the bottom band, "carried by Ferry: the index of what was yeeted", is `ferry-index`
  in `FERRY_COLOR`. Hover or tap a legend type to highlight its layers, with total and share.

## 8. Added at integration (v0.3.1)

Every item here answers a "needs" line in a TAB-*-REPORT.md. Use these instead of local copies.

| export | what it is | replaced |
|---|---|---|
| `GAP_SEAM_S` | 600: a gap between events longer than this is a seam (Events AND Voice; Voice used 1 h) | per-tab constants |
| `NOT_FERRY_DROP_COLOR`, `NOT_FERRY_DROP_LABEL` | the one colour (`--fam-other` grey) and wording ("drop, not Ferry") for a shrink Ferry did not cause. **Only `ferry-index` is Ferry pink.** | three local greys |
| `SERIES` | three validated slots `{color, dash, css}` for non-type series (Voice's metric lines). Three, because no fourth slot passed the validator all-pairs; each slot has its own dash. | `--vo-m1..4` (unvalidated) |
| `textW(text, px)` | a width estimate for 12 px UI text | |
| `axisX` | now drops a label that would overlap the previous one | tide's n=3 workaround |
| `createLabelPlacer({x0, x1, rows, gap, align})` | greedy, collision-free seam labels; `place(px, text)` → `{x, anchor, row}` or null; `place.hidden` counts the dropped | three local placers |
| `axisEvents(g, x, {y, x0, x1, from, to, at})` | the event-sequence axis: `#i` with the UTC time below | Events and Voice copies |
| `isEstimate`, `provShort`, `provText`, `whoLabel` | provenance and speaker wording | copies in Now, Events, Voice |
| `eventShrinks`, `eventColor`, `eventLabel`, `eventSwatchHTML`, `eventRef`, `eventTokensText` | the one colour/label rule for an event record; `eventRef` = `#i · line seq` | |
| `eventTipHTML(e, {extra, ctx})` | the ONE hover/tap tooltip for an event: Now, Events and Voice all use it | three tooltips |
| `kvHTML`, `eventFactRows`, `eventSizeRows` | the detail pane's two columns | Events, Voice copies |
| `renderParts`, `loadContent(box, api, e, isCurrent)` | content from `/api/v1/event/<seq>`, `textContent` only; **never requests a private event** | Events, Voice copies |
| `VOICE_METRICS`, `VOICE_REGISTERS`, `voiceValue` | the Tier A metric names and formats | Events, Voice copies |
| `sourceStateText`, `failureHTML(r, endpoint)` | the one "nothing is drawn" message | per-tab copies |
| `estimateSwatchHTML()` | the one legend swatch for "estimate (chars ÷ 2.7)"; the hatch is now `--bg` stripes over the colour, visible on saturated fills | `swatchHTML(faint, hatch)` copies |
| `createSelection().addMany(items, key)`, `.removeMany(ids)` | bulk changes, one notification | `set([...items(), ...new])` |
| `composeProposal` | items without `seq` are named by pointer (never "seq undefined"); a line reads `line <seq> (#i)`; archive lines are routed to `composeArchiveYoink` | |
| `composeArchiveYoink(items, {headroom})`, `fetchCommands(items)` | the yoink message for archive lines, ranges collapsed | Yeeted's local composer |
| `NEVER_ACTS_HTML` | the one "the page never acts … the person decides … REQUIRES F4 + F9" line (v0.4: no name in it) | two copies |
| `mountProposal(…, {emptyText})` | the hint with nothing selected | "Select layers or candles first" everywhere |
| `TYPES["zara-thinking"].alpha` | .45 → .6: at .45 thinking read as private grey on black | |

Shell: an inline SVG favicon (no `/favicon.ico` 404), tab CSS loading, hash params + `focus()`, and the
shared detail-pane classes `.co-detail .co-dh .co-cols .co-links .co-part .co-pk .co-note .co-priv
.co-err .co-warntext`, plus `.co-scrollrow` (a chip row that scrolls sideways inside itself on a phone).

Cross-tab links: Voice detail → "This event on Events"; Events detail → "This message on Voice" (when it
has a voice reading), and for a Ferry candle → Yeeted and Tide; Now → "Open on Events" for the last
band picked. Hover means the same everywhere: the shared tooltip. Click means "open details" on Events
and Voice, and "select" on Now (the vessel's job is choosing what to yeet; its details live on Events).

## 9. The v0.4 foundation (shell, every tab)

Spec: `design/context-tools/42-v04-spec.md`, "Shell (every tab)". Lupo's words: interview record L-07
(desktop) and L-08 (phone). Everything here is built and checked (see `V04-FOUNDATION-REPORT.md`). The
per-tab v0.4 work (Now's battery headline, Events' candles, Yeeted's memory strip, Ferry's big light, …)
builds ON this section; do not re-invent any of it inside a tab.

### 9.1 The title bar (the shell draws it; tabs never touch it)

`[glyph] Name · [battery] 70% · (●) …… [← back to Now · #1498] [Explain] [⚙]`, sticky at every width.

- **Identity**: the mind's glyph on its colour (Zara: ✳ on #05336b, from `~/.claude-mirror/profile.json`
  via the server) and its short name. A v0.3 server sends no glyph: the tile shows the name's first
  letter on the neutral surface, never a made-up mark. The tile links to Now.
- **Baby battery**: fill = latest exact main-chain reading ÷ the DECLARED window; colour by fullness
  (calm green below the target, amber past the target, red past Ferry's trigger); target and trigger
  ticks inside. Links to Now. Its tooltip says "declared window" and how old the reading is. Blank is
  not zero: no reading → a dashed empty battery and "—".
- **Ferry dot**: `ferryStatus(meta)` (§9.7): green ok, amber held or stale, red down or LOCKED OUT,
  grey could-not-look. Links to the Ferry tab. Its label names the condition and its duration, never a
  remedy.
- **Live favicon**: the same battery, redrawn every time the reading is fetched (15 s while visible,
  60 s while the browser tab is in the background, because that is when the favicon is what you see).
  The document title leads with the percentage: `70% · Now · Zara · Context Observatory`.
- **Crumb chip**: §9.5. **Gear**: §9.2.

On a phone the bar is one row (≈52 px) over the segmented nav; the tab's question now sits at the top
of the page (17 px), not in the sticky bar. Total sticky height: 111 px (was ≈ 120); a crumb row adds
about 48 px only while there is somewhere to go back to. Desktop: the rail is 200 px (was 260).

### 9.2 Settings (gear) and names

The gear opens a sheet: **Theme** (dark/light), **Explain at start** (whether a new session opens with
Explain on; the Explain button still toggles the current session), **Line weight** (normal/chunky, with
a live sample), **Names** (what THIS browser calls the mind and the human; blank = the server's), and
the **Mark** (read-only: glyph, colour, and where they came from: profile ok / absent / unreadable /
not configured). Everything is per viewer, in `localStorage` (try/catch: a blocked store means defaults).

| export | what it is |
|---|---|
| `Settings.get(k)`, `.set(k, v)`, `.all()`, `.subscribe(fn(k, v))` | keys `explainDefault` (bool), `weight` ("normal" \| "chunky"), `mindName`, `humanName` (viewer overrides; "" = server). Theme stays in `getTheme()/setTheme()`. |
| `names()` | `{mind, mindLabel, human, glyph, color}`: the server's identity (`/api/v1/meta` `identity`) with the viewer's overrides. Before /meta answers: "the mind" / "the human". |
| `setIdentity(metaBody)` | the shell calls it with every /meta; a v0.3 body (no `identity`) falls back to `mind` minus its `-xxxx` suffix. |
| `serverIdentity()` | the raw `identity` block (null on a v0.3 server). |
| `onNames(fn)` | after a change, `FAMILIES.mind/human`, the `mind-*`/`human-*` `TYPES` labels and `VOICE_REGISTERS` are already relabelled; the shell then calls the active tab's `refresh()` (others: `resize()` when next shown). |

**Rule: no name in a tab.** Write `names().mindLabel` / `names().human`, or use `FAMILIES`/`TYPES`/
`VOICE_REGISTERS` labels, which follow the names. ("her" and "she" stay: they are the page's voice.)
`composeProposal` / `composeArchiveYoink` default `requester` and `mind` to `names()`; pass `null` (not a
literal) from a tab.

### 9.3 Chunky tokens (the line weight)

Lupo, L-07: "human eyes like the info bigger". **Chunky is the default.** Read the tokens at DRAW time:

```js
import { weights, onWeight } from "../common.js";
const w = weights();   // {line, thin, seam, mark, outline, candleMin, wick, strip, gapScale, name}
svgEl("path", { d, "stroke-width": w.line, … });
const bw = Math.max(w.candleMin, step * 0.7);   // candles never thinner than candleMin px
```

| token | normal (= v0.3) | chunky (default) | for |
|---|---|---|---|
| `line` | 1.75 | 3.5 | data lines (Tide's tide, Voice's metric lines) |
| `thin` | 1 | 2 | secondary lines, gap paths, hollow-point strokes |
| `seam` | 1.25 | 2.25 | vertical seams and horizontal markers; `hLine`/`vLine` default to it |
| `mark` | 4.5 | 7 | point radius |
| `outline` | 1.4 | 2.5 | candle / bar outlines |
| `candleMin` | 3 | 7 | minimum candle and vertical-bar width in px (Ferry/drop bars too: they must scale with candles) |
| `wick` | 1.25 | 2.5 | candle wicks |
| `strip` | 16 | 28 | row height of a receipts strip / memory strip |
| `gapScale` | 1 | 0.6 | multiply decorative padding by it ("less empty space") |

The same values are CSS custom properties on `:root` (`--w-line`, `--w-thin`, `--w-seam`, `--w-mark`,
`--w-outline`, `--w-candleMin`, `--w-wick`, `--w-strip`, `--w-gap`) and `:root[data-weight]` is
`normal`/`chunky`, for tab CSS. After a change the shell calls the active tab's `resize()`.

### 9.4 Twisties (collapsible sections, remembered per tab)

Every secondary section is collapsible with ▸/▾; the viewer's choice is remembered per tab
(`localStorage` key `co-tw:<tab>:<id>`).

```js
const t = api.twisty({ id: "made-of", title: "What it's made of", open: true, openPhone: false });
el.appendChild(t.el);           // <details class="co-twisty" data-twisty="made-of">
t.body.innerHTML = "…";         // the section's content
t.summary.insertAdjacentHTML("beforeend", `<span class="co-tw-aside">177k</span>`);  // optional aside
t.isOpen(); t.setOpen(false);   // setOpen also remembers
```

- `open` / `openPhone`: the FIRST-visit state on desktop / phone; afterwards the viewer's choice wins.
- **Tabs that render HTML strings** need no JS: write `<details class="co-twisty" data-twisty="id"
  data-open-phone="false">…</details>`. The shell restores and remembers every `details[data-twisty]`
  (and every existing `details.co-details[data-d]`) in the visible tab (`rememberTwisties(root, tab)`),
  including ones re-rendered later.
- Only the viewer's own clicks are saved (v0.4 integration). The browser fires `toggle` ASYNCHRONOUSLY,
  also for a `<details open>` parsed from HTML; the page's own opens are marked and their toggle is not
  saved, so "first visit" lasts until the viewer actually chooses. A `twisty()` element is wired once.
- Summary rows are 44 px. Put a one-number aside in `.co-tw-aside` so a closed section still says what
  is inside it.

### 9.5 Breadcrumbs (hash history; the phone's back button works)

`api.navigate(tid, params)` is the only cross-tab jump. It:
1. saves, in the CURRENT history entry, `window.scrollY` and your `snapshot()` (if you have one);
2. moves to `#tid?params` and gives that entry the crumb list (`[{label, hash}]`, last 12);
3. the title bar shows **"← back to `<Tab>` · `<detail>`"** (detail = your `crumbLabel()`, else
   `#<params.i>`), "· N back" when deeper.

The chip calls `history.back()`; so does the phone's back button. Either way the shell shows the
previous tab, calls `restore(snapshot)` and scrolls back to the saved position (retrying while the tab
draws). Plain nav clicks (rail, segmented control) make no crumb. Checked: Now (scrolled to 260) → pick a
layer → "Open on Events" → chip → Now at 260; forward, then the browser's back → Now at 260.

### 9.6 The touch helper: `gestures()` and `zoomPan()`

The contract, on every chart surface: **two-finger pinch = zoom the chart, two-finger drag = pan the
chart, one-finger drag along the chart's axis = pan; one finger across it scrolls the PAGE.** Outside
charts the page is untouched. Pointer events do the work; touch events are used only to cancel the
browser's own handling while two fingers are down (so a two-finger drag never scrolls the page and a
pinch never zooms it).

- Domain charts (Tide, Events, Voice, Ferry's strip, Yeeted's strip): `zoomPan(el, {get, set, plot,
  bounds, minSpan})`, unchanged API. Add `y: {get, set, bounds, minSpan, plot: () => ({top, height}),
  zoom}` to pan (and with `zoom: true` pinch) a second axis with two fingers.
- **Two fingers decide once per gesture** (v0.4 fix round, goldfish #7; L-08 "2 finger up down left right"):
  after 12 px of travel or an 8% change in finger spread, a pinch or a mostly-sideways drag is an x gesture
  (zoom + pan x, as before); a mostly-vertical drag (|dy| > 2|dx|, spread steady) pans `y` when the chart
  has one (Events), and otherwise scrolls the PAGE by the same distance, so it is never a dead gesture.
  Deciding once is what keeps a pinch from also nudging y (which would switch Events' y axis to manual).
- Anything else (Now's vessel, which is a scroll container): the raw helper. On a touch screen
  (`pointer: coarse`) the vessel is `overflow-y: hidden` (fix round, goldfish #6): one finger scrolls the
  page, also over the vessel; two fingers zoom and move it; the gauge and "Newest ↑" jump it (scrollTop is
  still set from script). With a mouse it is an ordinary scroll box.

```js
const g = gestures(vesselEl, {
  oneFinger: "none",                 // "x" (default) | "y" | "xy" | "none": what ONE finger may do here
  start(s) { s0 = {zoom: S.zoom, top: scrollEl.scrollTop}; },   // re-called whenever a finger is added/lifted
  move(m) {                          // m = {n, dx, dy, scale, x0, y0, x, y, pointerType}
    if (m.n >= 2) { setZoom(s0.zoom * m.scale, m.y); scrollEl.scrollTop = s0.top - m.dy; }
  },
  end() {},
  wheel(ev) {},                      // optional, already preventDefault-ed
});
```

`oneFinger` sets the element's `touch-action` (`x` → `pan-y`, `y` → `pan-x`, `xy` → `none`, `none` →
`pan-x pan-y`). `dx/dy` are the fingers' centroid movement since `start`; `scale` is finger distance now
÷ at start. A drag over 5 px swallows the following click (tap-to-select keeps working).

Measured 2026-11-28 (v0.4.0, my test server) on the Events chart with synthetic CDP touches at 384×694 (event range shown, page scrollY):
before #1590–#1630, y 222 · pinch out (60 → 220 px apart) #1605–#1616, y 222 · two-finger drag right
100 px #1601–#1612 · two fingers straight down 150 px: range and y unchanged (222) · one finger left:
#1606–#1617 · one finger up 200 px: page y 222 → 435, range unchanged · pinch in: #1586–#1630 ·
`visualViewport.scale` 1. Control: the same two-finger drag OFF the chart scrolls the page (0 → 145).

Re-measured 2026-11-29 (fix round, `shots-v04/fx-shoot.mjs`, 384×694 touch, after a pinch-out so every pan
has room): on all six charts pinch out / in, two-finger ← → and one-finger ← → change the chart with page
dy 0 (Now: the vessel's vertical axis instead); two fingers ↑ ↓ move Events' y axis (page dy 0) and scroll
the page ±105 px on Tide, Yeeted, Voice and Ferry (chart unchanged); two fingers ↑ ↓ on Now move the vessel
±120 px; one finger ↑ scrolls the page 216–236 px on all six, Now included (vessel scrollTop unchanged).
`visualViewport.scale` 1 throughout; 0 console errors.

### 9.7 Battery, status, favicon helpers

| export | what it is |
|---|---|
| `batteryState({ctx, window, target, trigger})` | `{frac, pct, level: "calm"\|"warm"\|"hot"\|"unknown", color, colorVar, label, …}`. `frac` null when not known. |
| `batterySVG(state, {w, h, ticks, resolved, bg})` | the battery as an inline SVG string. `resolved:true` bakes hex colours (for places without CSS variables). Now's v0.4 headline battery should use the same state and colours. |
| `faviconURL(state)` | the live favicon's data URL. Only the shell sets the icon. |
| `ferryStatus(meta)` | `{level: "ok"\|"held"\|"down"\|"unknown", word, sentence, color}`. ONE rule for the title-bar dot and the Ferry tab's big light. held = disabled, a non-ok status, a `curation_mode` other than `ferry`, or no Ferry row for > 10 min ("stale: … a duration, not a diagnosis"). down = /health unreachable or erroring, or curation LOCKED OUT. unknown = /meta failed or has no health. |

Tokens: `--st-ok --st-held --st-down --st-unknown` (status), `--batt-calm --batt-warm --batt-hot
--batt-unknown --batt-empty --batt-shell` (battery). Both themes.

### 9.8 Ids: `mind-*` / `human-*`

The server emits `human-terminal`, `human-web`, `mind-text-final`, `mind-text-narration`,
`mind-thinking`, speakers `mind` / `human`, and Voice registers `mind-final`, `mind-narration`,
`human-terminal`, `human-web`. A v0.3.2 server (one may still be running) sends the old ids:
`typeInfo` and `SPEAKERS` accept both, `TYPES` / `VOICE_REGISTERS` answer to the old keys, and Voice reads
`points[reg] ?? points[legacy]`. When you compare ids yourself, `canonId()` first. Remove the aliases in
v0.5.

## 10. v0.5: copy is a template (`say`), never a name or a pronoun

A tab never writes a name, a pronoun or "the human" into user-facing copy. It writes a **template** and
lets `say()` (common.js) fill it from config, so a mind with other pronouns, or none declared, reads right:

| token | the mind | token | the collaborator |
|---|---|---|---|
| `{name}` `{Name}` | its short name | `{h.name}` `{h.Name}` | the `--human` name, else "collaborator" |
| `{sub}` `{Sub}` | subject pronoun, else the name | `{h.sub}` `{h.Sub}` | same |
| `{obj}` `{Obj}` | object pronoun, else the name | `{h.obj}` | same |
| `{pos}` `{Pos}` | possessive, else "Name's" | `{h.pos}` `{h.Pos}` | same |
| `{has\|have}` | verb agreement: the second form when the subject is "they" (or "we"/"you") | `{h.has\|have}` | same |

- `say(tpl)` → plain text (for `textContent`, `title`, `aria-label`, SVG text).
- `sayHTML(tpl)` → the same with the filled-in values HTML-escaped; the template itself is trusted markup.
- `sayEl(tpl, tag, cls)` → markup whose text is re-filled in place when the names change (`data-say`).
- A tab's `question` and `explain` exports are templates; the shell fills them (`h1[data-say]`,
  `Explain.node`) and re-fills them on a name change. `Explain.node(tpl)` and `Explain.html(tpl)` apply
  `say()` themselves.
- `who()` returns both people's words if a tab needs them programmatically; `identityColors()` says
  whether the mind's family colour is the bright variant of its profile colour or the default, and why.

The O12 test (`tests/test_identity.py`) greps every tab, `common.js` and `index.html` (comments stripped)
for she/her/hers/herself, "the human", Zara and Lupo: 0 hits, with a control that plants one and fails.
