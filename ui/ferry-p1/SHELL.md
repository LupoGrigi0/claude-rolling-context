# Context Observatory v0.3: the shell and `common.js`

This is the contract for whoever writes `tabs/now.js`, `tabs/tide.js`, `tabs/events.js`,
`tabs/yeeted.js` and `tabs/voice.js`. The spec is
`design/context-tools/40-ui-v03-concept-and-spec.md`. Where this file and the spec disagree, the
spec wins and this file is the bug.

All six tabs are built (v0.3.1, integrated 2026-11-27). Section 8 lists what the integration added
to this contract: read it before changing a tab.

## Files

| file | what it is |
|---|---|
| `index.html` | The shell: nav (phone segmented control, desktop left rail), hash routing, Explain toggle, theme toggle, the "What this can't show" sheet, footer canary. It holds the layout CSS and the shared component classes (`.co-*`). |
| `common.js` | The shared ES module. It is the only place colours, the type → colour map, number formats and chart helpers are defined. |
| `tabs/<id>.js` | One module per tab. |
| `tabs/<id>.css` | One stylesheet per tab. **The shell loads it** (every tab has one, even if nearly empty). A tab never injects its own `<link>`. |
| `shots-v03/shoot.mjs` | A headless-Chrome screenshot script for every tab at 384×694 and 1440×900. Run it with `node --experimental-websocket shoot.mjs <port> <outdir>`. |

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
| `api.navigate(id, params?)` | Switches tab. With params, `#id?k=v`: the target's `focus(params)` hook runs after it mounts (or at once if it is already showing). Events and Voice take `{i}` (the event number). |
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
| `FAMILIES` | The families, keyed by who put the event there: `zara, lupo, others, tools, system, ferry, other, private`. Each has `{label, short, dark, light}`. |
| `FAMILY_ORDER` | The legend order. |
| `TYPES` | The spec's event types → `{family, label, alpha}`. `alpha` separates registers inside one family (Zara final 1, narration .7, thinking .45; tool result 1, tool call .65). |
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
| `zoomPan(el, {get, set, plot, bounds, minSpan, axis="x"})` | Zoom and pan on one axis. Wheel zooms around the cursor; shift-wheel or horizontal wheel pans; drag pans. On touch, a horizontal one-finger drag pans, a vertical drag scrolls the page (`touch-action: pan-y`), and two fingers pinch-zoom. A drag over 5 px swallows the next click, so tap-to-select still works. Returns `{reset(), zoom(k, f), destroy()}`. `plot()` returns `{left, width}` in px relative to `el`. `bounds` is an array or a function. |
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
| `NEVER_ACTS_HTML` | the one "the page never acts … Lupo decides … REQUIRES F4 + F9" line | two copies |
| `mountProposal(…, {emptyText})` | the hint with nothing selected | "Select layers or candles first" everywhere |
| `TYPES["zara-thinking"].alpha` | .45 → .6: at .45 thinking read as private grey on black | |

Shell: an inline SVG favicon (no `/favicon.ico` 404), tab CSS loading, hash params + `focus()`, and the
shared detail-pane classes `.co-detail .co-dh .co-cols .co-links .co-part .co-pk .co-note .co-priv
.co-err .co-warntext`, plus `.co-scrollrow` (a chip row that scrolls sideways inside itself on a phone).

Cross-tab links: Voice detail → "This event on Events"; Events detail → "This message on Voice" (when it
has a voice reading), and for a Ferry candle → Yeeted and Tide; Now → "Open on Events" for the last
band picked. Hover means the same everywhere: the shared tooltip. Click means "open details" on Events
and Voice, and "select" on Now (the vessel's job is choosing what to yeet; its details live on Events).
