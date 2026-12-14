# FINDING — Ferry has one watermark for every model, and it cannot see the window

2026-12-14. TagsOr-03, while wiring a Grok subscription behind Ferry. Not fixed
here. Lupo's call: out of scope for the Grok trial. Recorded so a later
dynamic provider switch does not rediscover it by compacting a mind into a
wall.

## What is true today

`~/preferences.json` `"ferry"` carries one `trigger` and one `target` for the
whole proxy. `trigger` is when curation starts. `target` is about where a
cycle tries to land. `target` must be below `trigger`. The running proxy
reads those numbers once, at start. `docs/RUNBOOK.md` is the operator form
of this.

The production defaults are trigger 800000 and target 600000, chosen for a
1M window (the comment in `hooks/ferry_config.py` calls 800k the high
watermark). OpenRouter minds have been kept on 1M-window models, so the
blanket numbers happened to fit. That is why this did not show up earlier.

Ferry does not know a model's context window.

- It does not ask the provider. The only provider traffic in the architecture
  is the turn itself, plus the curation request, which is built as an
  Anthropic `/v1/messages` call.
- It does not ask Claude Code. A `/context-window` change in the client is
  invisible to the proxy.
- `FERRY_WINDOW` can be set by hand for the metrics chart. Nothing reads it
  to place the trigger.

So the numbers are only as good as the person who typed them, and a window
that changes mid-run leaves the proxy on the watermark it started with until
somebody edits preferences and runs `bin/ferry-restart`.

## Why a Grok 500k window makes it a cutover bug

Grok 4.7 on the subscription route lists 256000 and 500000. A proxy still
carrying 800k/600k would try to curate a conversation that cannot exist, or
would not curate one that is about to hit the real wall. The curation
request would also be the wrong shape: the summarizer still speaks
Anthropic, and `cli-chat-proxy.grok.com` speaks the Responses API. Pointing
`ferry.upstream` at Grok without a translator on that path fails the
compaction, not the chat turn.

## What has to be solved before dynamic switching works

1. Per-model trigger and target, or trigger and target as a fraction of that
   model's window. One pair cannot serve a 200k model and a 1M model on the
   same proxy.
2. A source for the window size. Static config that a human types, a query
   to the provider, or a value Claude Code already has. Whichever it is, a
   missing value has to stay loud. A guessed window would move the watermark
   to a fiction.
3. What a mid-run window change means. `/context-window` today does not
   notify Ferry. Maintainers should assume the proxy keeps its start-up
   numbers until restart.
4. The curation request has to be in the upstream's protocol. A Grok turn
   path that translates `/v1/messages` does not translate the summarizer.

## Trial mitigation, not the fix

For the TagsOr-03 Grok trial only: trigger 450000, target 400000, set while
the proxy was still pointed at Anthropic. That is inside a 500k window and
close to the top of it on purpose. It is still one blanket pair. It does not
move if the client later selects 256k.
