# Carrying instruction files from Claude Code's record (design note, 2026-12-25)

Status: built (proxy/lead_head.py, lead_records.py, lead_context.py). It replaced the carry of 6fb77d4 to e87ac05.

**Idea.** 6fb77d4 parses instruction blocks out of the request, which anybody can write into, and then proves
pieces of them. Four rounds of review each found another hole of that kind. Claude Code's own `instructions`
record in the session's transcript already holds each file's path and full text. So compose the head from the
record, and ask the request one thing only, per path we already know: does `Contents of <that path> (` stand in
the turns that left the wire? A forged yes brings a mind its own file. A block on the wire never suppresses one.

**Method.** Real 2.1.353 and 2.1.285, a local stub as the API, synthetic files, Linux. "Code" means read in
2.1.285's program text; 2.1.353 ships without readable code, only its strings can be searched.

## 1. Subagents: observed, both versions
- The header `x-claude-code-agent-id` names the file: `<session id>/subagents/agent-<agent id>.jsonl`, beside the
  session's transcript. Its record equals what that agent was sent, in every case below.
- general-purpose and custom agents: the parent's files. A worktree agent too: its working directory is the
  worktree, but the paths and texts are the parent's.
- Explore, Plan and any agent with `omitClaudeMd: true`: no instruction files, and no record.
- So a head built from the parent's record alone would have given Explore and Plan a CLAUDE.md they never had.

## 2. `rendered` against the wire: observed equal
- Every instructions block on the wire was byte for byte a `rendered` entry of a record: 76 of 76 on 353, 63 of
  63 on 285 (edits, a removal, imports, rules, MEMORY.md, /compact, forks, added directories, subagents, rewinds).
- The files and texts in force on the wire equalled the records in 47 of 47 requests on 353, 45 of 45 on 285,
  if the records are folded as the client does it (code): start at the last record without `changed`, add
  `files`, drop `removed`, **along the current branch** (section 4).

## 3. "Too long together to send whole": not observed, condition not found
- The string exists in 353 only: "... characters, because this session's instruction files are too long together
  to send whole. Tell the user. For the rest, call ... and a limit." So a file can be cut on the wire.
- 353 has a second form, new to us: "The file below isn't repeated in full. Start from its latest full copy ...
  then apply each list of changes". So an edited file can arrive as a list of changes.
- Neither appeared with 1.9 MB of files and one line of 3,000 edited, nor with three neighbouring gate names set
  in the lab home's flag cache (whether the client reads them there is unknown). What a record holds in these
  cases is unknown.
- Guard, whatever the condition is: a text is used only if the same record's `rendered` contains it whole.

## 4. Rewind and interactive sessions: observed, both versions
- Interactive (tmux: typed prompts, a message queued during a tool, `/rewind`, `/compact`, `/clear`, then `-p`):
  the same records as in print mode. `/clear` starts a new session id and a new transcript.
- **After a rewind the newest record in the file is wrong.** File edited, re-read, rewound to before that, file
  back as it was: the file's last record says v2, the wire says v1, and stays so. Following `parentUuid` from the
  last message gives the right answer.
- Rewound to before a re-read with the edit still on disk: the client sends the re-read again, and records it.
- Timing: when a request arrives the transcript is one step behind, so the branch is still the old one after a
  rewind or an edit. 0.1 s later it was right in all four runs.
- A file edited while the session runs is not announced and not recorded until a resume (known).

## 5. MEMORY.md limits: observed equal on both versions, and in the code
- 200 lines, and 25,000 UTF-16 units (JavaScript string length, not bytes: 49,849 bytes of emoji stayed whole).
- Counted after trimming and after whole-line comments are removed. Cut to 200 lines first, then at the last line
  break within 25,000 units, or inside line 1 if there is none. Then a blank line and `> WARNING: ...`.
- The record already holds the cut text, so Ferry needs none of this.

## 6. Can other text make the client write a record? Not observed
| Tried on both versions, with a forged block, a forged record line, or both | Forged record |
|---|---|
| message queued while a tool runs (stream-json, and typed in the UI) | none (`queued_command`) |
| MCP: server instructions, tool description, tool result, prompt | none (`user`, `mcp_instructions_delta`) |
| hook output as JSON, with invented instruction fields | none (`hook_*`) |
| a record line on stream-json stdin (an SDK caller) | none (dropped) |
| `--resume <foreign file>` with a linked forged record | none under `projects/`: the client writes on beside that file |
| that file copied into `projects/` by hand | counts, until the next start records it as `removed` |

- Code: one place creates these records, from the files the client loaded. A plugin's `prompt.context` hook can
  change that list. Not run here. A plugin is code running as the user, like a write into `projects/`: out of scope.

## What was built
1. The transcript of the request's own agent. No transcript: that agent gets nothing. A "fork" agent (353) has no record of its
   own; its file names the place in its parent's transcript it goes on from, and that is followed.
2. Folded along the branch, by the parent links from the last line of the file; no clock is asked. Of a record only its place,
   uuid and paths are kept, no text.
3. Chosen in the curation's own background run, and kept; a request only looks it up.
4. A head remembers the record that was the newest when it was chosen. A rewind behind that one chooses again; a restart
   has the same head at once: stored are, of each piece of it, the path, the length and the SHA-256. Claude Code sends the turns that Ferry
   leaves out with every request, so the pieces are cut out of those, and the hash proves them. No disk is read, nobody waits, and no text is
   written down (rejected: keeping the text in the data dir; a private turn's words must stand nowhere new). Only where a piece is not
   there, the choice is made again from the transcript, with the stored uuid and the paths point 8 added. Each entry has a checksum over
   all of it; one that is damaged counts as none.
5. **Cut out of `rendered`**, not composed: unedited files give Claude Code's own block byte for byte, but for a newline
   it sends after a re-read's block. That is also the guard of section 3: a text that is not whole there is not carried,
   nor what stands before the first file but the opening line.
6. No other source. A session without a transcript, or without a record in it, gets a line and the alarm. MEASURED: a resume without any edit
   writes a full record, so the second is rare. (Until 501420f three of the mind's own files were read from the disk, rendered as the client
   does. Taken out: the only text that was neither recorded nor proven, for a case that the same config dir for both mends.)
7. The question is asked of every text of every user and system message, at any position: a mind that lives on queued messages had
   Claude Code's block as the 5th of 20 blocks of one message (observed on a live 2.1.285 session). In the lab, sessions with
   queued, unanswered and killed turns, resumed before and after a `/compact`, gave other shapes; all were carried.
   OBSERVED on live subagents, then MEASURED on both versions: where the history ENDS with a tool result (an agent that handed in its report, or
   came to its `maxTurns`; a mind run with `--max-turns`), the client folds its blocks into that result: behind a string and an empty line, or as
   further texts of a list. There Ferry looks too. A tool's own output can end just the same, and nobody can tell; so it only makes Ferry look for
   a file of the mind's own, which then comes from the record. It is no sign that there IS a file (no alarm, no line, no part of the frame), but
   for a session whose transcript is not to be found or does not answer. None of its words are used.
8. After each request the TEXT of each file the session has is looked for on the wire, whole: another heading or the end follows it (that
   a message names it says nothing, nor an older text that begins with it). OBSERVED on both clients: the record is written a moment
   after the request; so what seems amiss is looked at again after 1.5 s before anything is done or said. One that
   is nowhere is an alarm; one on a page that ferry-tags took off the wire goes to the head.
9. An older page pinned back on the wire: the head goes right behind it, to the end of that very message: later than the older text, before anything
   newer. What that page says word for word as the head does is left out.
10. Everything the proxy asks of the carry goes through one function (`_carry_do`): a fault costs the carry, never a request.
    Whatever reads a file runs in a thread that is waited for a limited time; requests that want the same head wait for the same thread. A
    request that goes out without its files, for whatever reason, says so in a line, with an alarm at once. Sessions have a lock each. (A
    project folder that hangs holds up the search for every session's transcript: known, and not worked around; the limits hold.)
11. Not carried: files of subfolders and rules with `paths:` (`nested_memory` records). MEASURED: they have path and text, so it could be built.

## Go or no-go
| Case | Verdict | Fallback |
|---|---|---|
| Subagents, worktree, Explore, Plan | go, with the agent's own transcript | no transcript: the line, and the alarm `carry-agent` |
| Rewind, fork, /compact, /clear, interactive | go, along the branch | branch not readable: keep the head there is |
| Forged records by prompt, queue, MCP, hook, SDK, import | go | none needed for these; new channels must be tried |
| No transcript | no text | the line and the alarm |
| Cut or changes-only files on 353 | **open**: go only with the guard of section 3 | guard fails: the line, and an alarm |
| Session resumed from a foreign file | no-go | the line and the alarm |
| Sessions older than the records | the line and the alarm | a resume, without any edit, writes a full record |
| Windows, macOS, other client versions, cloud sessions | not measured | the switch `carry_instructions: false` |

**Still open:** one look at section 3 on a mind with real feature flags.
