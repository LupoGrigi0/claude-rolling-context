# Carrying instruction files from Claude Code's record (design note, 2026-12-25)

Status: proposal, no code. For Crossing. It would replace the carry of 6fb77d4.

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
- The record already holds the cut text. The limits matter only where the text comes from the disk.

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

## Consequences for the design (reasoned, not tested)
1. Read the transcript of the request's own agent. No record: that agent gets nothing.
2. Fold along the branch. Keep per record: uuid, parent, paths, where it stands in the file. No text in our store.
3. Choose the head in the curation's own background run, not when a request arrives: the record is there by then.
4. Remember which records a head was made from. If one leaves the branch (a rewind), choose again: one cache miss.
5. Compose from `files`; use `rendered` as a check. With one record both must be equal; if not, count it in
   `/health`: that is a new client.
6. No transcript, or none with a record: the disk rule of 6fb77d4, only for its four exact places, only on a yes.
   Its text is the file as it is now, with the limits of section 5. Everything else: the counted line, the alarm.
7. An older page pinned back on the wire would be read after the head. Whether it holds a known path is still asked.

## Go or no-go
| Case | Verdict | Fallback |
|---|---|---|
| Subagents, worktree, Explore, Plan | go, with the agent's own transcript | no transcript: nothing is added |
| Rewind, fork, /compact, /clear, interactive | go, along the branch | branch not readable: keep the head there is |
| Forged records by prompt, queue, MCP, hook, SDK, import | go | none needed for these; new channels must be tried |
| MEMORY.md and the other three places from the disk | go | over the limit and unsure: the line |
| Cut or changes-only files on 353 | **open**: go only with the guard of section 3 | guard fails: the line, and an alarm |
| Session resumed from a foreign file | no-go for its project files | disk rule, line, alarm |
| Sessions older than the records | go for the four places | project files: small edit and resume, as today |
| Windows, macOS, other client versions, cloud sessions | not measured | the switch `carry_instructions: false` |

**Fallback for the whole:** keep 6fb77d4's matching, but send the record's text instead of the request's.
**Before code:** Crossing's view on 3, 4 and 6, and one try of section 3 on a mind with real feature flags.
