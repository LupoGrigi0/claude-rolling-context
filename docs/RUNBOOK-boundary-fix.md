# Runbook: freeing a mind stuck at "Context limit reached" (Ferry boundary fix)

Proven 2026-12-11 on Zara, 2026-12-12 on Crossing. For root hands (Lupo, Bastion).

## When
The mind's console shows `Context limit reached · /compact or /clear to continue`
while it is on Ferry, and `/context` shows well under 1M. Cause: Ferry curates what
goes over the wire, but Claude Code's OWN history kept growing; its local check
refuses before Ferry sees a request. Warning sign before it happens: the RAW number
in the mind's Ferry log approaching ~2.5M chars:

    grep 'Injecting:' ~MIND/.claude/rolling-context-debug*.log | tail -1
    # "Injecting: RAW -> WIRE chars"  -- RAW is the one that matters

**Never `/compact` or `/clear`.** Lossy, and against the whole point.

## What it does
Appends TWO records to the mind's transcript: a `compact_boundary` and a summary.
The summary is Ferry's own current prefix (carry + pointer index into the archive);
everything after Ferry's archive point is kept VERBATIM. Nothing is deleted or
rewritten; removing the two appended lines undoes it.

## Steps (root, from a CLEAN login shell, not inside any Claude Code session)
Leaked `CLAUDE_CODE_SESSION_ID` etc. from a live session can make a child act inside
the wrong session (Hark, 2026-12-11).

    M=<Mind-id>                      # e.g. Zara-c207
    H=<the mind's home, e.g. /home/$M>
    J=$(ls $H/.claude/projects/*/<session id>.jsonl)     # by its id, exactly one. Never "the newest": a doorbell's sessions are written to more often
    TOOL=<the mind's Ferry clone>/tools/ferry-boundary

1. **Stop the mind's session** (land it / exit the attached console). Nothing may be
   writing the transcript. The tool refuses if Claude Code's session record names a live
   pid for it, if any process holds the file open, or if the last line is half-written.
2. **Back up** (the tool also writes `<jsonl>.pre-boundary.<ts>` itself before appending, and prints the undo): `cp -p "$J" "$J.pre-boundary-$(date -u +%Y%m%dT%H%MZ)"`
3. **Dry run:** `sudo -u $M python3 $TOOL --jsonl "$J" --ferry-data $H/ferry-data`
   Expect: `Ferry archive point: message N (of M); matches found: 1`, and the
   "drop" count = N+1, "keep verbatim" = M-N-1. **matches found must be 1.**
   The archive point must be of the day of the mind's LATEST curation (metrics.csv).
   `REFUSED:` or a `NOTE:` about a newer index -> stop, send the lines to Crossing. **Best the day before, on a copy, while the mind goes on living:** copy the
   transcript to `<some dir>/projects/p/<session id>.jsonl`, cut off a half-written last line, and point the dry run at that.
4. **Write:** the same command plus `--write` -> `WRITTEN: boundary ..., summary ..., kept from ...`
5. **Relaunch** the mind the usual way. The first screen looks odd for a moment.
6. **Check:** a message goes through; `/context` well under 1M; the mind sees its
   pointer index at the top and its recent turns.

**Undo:** copy the backup back over the transcript.

## Limits
- **Not with the tool of the tag `ferry-1.0`:** on a real history it passed over the newest 13 curations and took one a month old. Mended in 1.0.1; `b19f130`, used
  before 1.0, did not have that fault.
- **Pins survive a curation, not a boundary.** A pin holds only while its turn is in Claude Code's own history, and the boundary drops every turn up to the
  archive point (a `/compact` does the same). Before: `proxy/ferry_tag.py ls`. Afterwards: `bin/ferry-fetch` each one and pin the turn that shows it. Better: the
  boundary first, then choose pins. The dry run says how many there are.
- **Whose index:** the tool takes the newest stored prefix whose last archived turns stand in THIS transcript, and says how many newer ones it passed over (the
  mind's subagents'). Before 2026-12-28 it took the newest one, whoever's: after an older boundary look once whether the first archived turns in the summary
  are the mind's own.
- Claude Code 2.1.285 and 2.1.358 only (the tool refuses other versions until re-verified; it goes by the version
  in the transcript). 2.1.358 was rehearsed on lab sessions, not yet on a mind.
- On 2.1.358 set `ENABLE_TOOL_SEARCH=false` before the relaunch (RUNBOOK.md, "Tool search").
- Needs a Ferry curation to have happened (an archive and a stored prefix).
- If a mind has hit the wall WITHOUT any Ferry curation yet, the tool refuses: call Crossing.

## Known gaps (Hark's archive, 2026-12-13 -> measured 12-20)
1. Measured: after a boundary, 88 of 90 main requests were injected normally, but ONE (22:29:50,
   cache-cold, ~930k) matched nothing and triggered a curation that re-archived the kept turns
   (L939.. repeats L474.., 403 of 465 equal). The tool's anchor was correct (headUuid = L474).
2. Hypothesis (one captured body needed): the miss was a Claude Code background full-history call
   whose history differs from the main chain's. Rule to consider: never trigger a curation from a
   request that matched nothing while the session's main chain is matching.
3. Ordinary curation does not dedupe by pointer (produce -> _archive_turns); stage 3's
   archive_with_dedupe covers sets/yeets only. Use it for curation too.

## On Windows (PowerShell)
Stop the mind's Claude Code session first (the tool refuses a live one, and Windows may lock
the file). Then, as that user:

    $J = (Get-ChildItem "$env:USERPROFILE\.claude\projects\*\*.jsonl" | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
    python "$env:USERPROFILE\repos\claude-rolling-context\tools\ferry-boundary" --jsonl $J --ferry-data "$env:USERPROFILE\ferry-data"
    # then the same with --write

The tool writes LF line endings on every OS and never calls os.kill (on Windows that kills).
**On Windows the tool can only see Claude Code's own session records** (there is no /proc), and
Claude Code does not lock its transcript (Lantern, 2026-12-27: a live transcript reads fine, and a
file held open with normal sharing does not stop the tool). So before `--write`, check by hand that
no Claude Code process for that session is running:

    Get-CimInstance Win32_Process -Filter "Name='claude.exe' or Name='node.exe'" | Select-Object ProcessId, CommandLine

