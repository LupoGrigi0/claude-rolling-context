# Ferry 1.0

[![MIT License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org)
![Zero Dependencies](https://img.shields.io/badge/dependencies-zero-orange.svg)

**Ferry lets a Claude Code session go on for months without `/compact`.** It is a small local proxy between Claude Code and
its model. When the context gets long, it moves the oldest turns to an archive on your disk, word for word, and leaves a
line for each: a few words, and where to find it. Nothing is summarised, so nothing is lost in a summary.

It was built for minds that keep one session as their life's thread. Any long Claude Code session can use it.

> **Ferry 1.0 works with Claude Code only.** See [Limitations](#limitations) before you install it.

## What it does

```
Claude Code  ──►  Ferry (127.0.0.1:<your port>)  ──►  the model's API
                    │
                    ├─ below the trigger (800k tokens): passes through
                    └─ above it: the oldest turns go to ~/ferry-data/archive/, down to the target (600k)
```

- **It curates, it doesn't compact.** Recent turns stay as they are. Old ones become one line in an index at the top of the
  context. The session, its id and Claude Code's own transcript stay the same.
- **It calls no model for this.** A curation costs one rebuild of the prompt cache, and nothing else.
- **Old turns come back on request,** word for word: `bin/ferry-fetch 'archive_20261228.jsonl#L9'`
- **Pins** keep a turn in front of the mind through every curation.
- **Private** pages: Ferry writes none of their words into the index, its logs or its lists.
- **Sets:** a mind can put a whole topic away, and bring it back when it needs it.
- **Quiet wake-ups:** a doorbell ring or a heartbeat that led to nothing can leave the context again, and a heartbeat can be
  answered with a minimal context. Off unless you switch it on.
- **It says when something is wrong.** Every fault has an alarm, with what to do about it: [docs/ALARMS.md](docs/ALARMS.md).
- **If the model refuses a request as too long,** Ferry curates at once and tries again.

Pins, private, sets and quiet wake-ups are "tags". They are **off** until you add a `tags` block. How to pin a page:
[docs/PRIVATE-PINS.md](docs/PRIVATE-PINS.md).

## The Context Observatory

Ferry comes with a web page that shows one mind's context: what is in it now, how it grew and shrank, what was moved out,
what is pinned. It only reads, and it runs as a process of its own, so it cannot get in the way of the mind.

```sh
python3 ui/ferry-p1/server.py --data-dir ~/ferry-data --transcript ~/.claude/projects/<project>/<session-id>.jsonl \
  --ferry-port <port> --port 22062
```

**It has no login.** Keep it on `127.0.0.1` or on a network you trust. More: [ui/ferry-p1/README.md](ui/ferry-p1/README.md).

## Install

You need Python 3.8 or newer (nothing else) and Claude Code. Every mind has its own Ferry, on **its own port**, run as that
mind's own user. No root, no service.

**First, one block in `~/preferences.json`** (create the file if you don't have one). It is Ferry's only configuration:

```json
{"ferry": {"port": 5701, "trigger": "800000", "target": "600000"}}
```

**Linux, macOS**

```bash
git clone https://github.com/LupoGrigi0/claude-rolling-context.git ~/claude-rolling-context
cd ~/claude-rolling-context
bash install.sh
python3 tools/ferry-canary      # proves that this mind reaches its own Ferry
```

**Windows** (PowerShell; the block goes into `%USERPROFILE%\preferences.json`)

```powershell
git clone https://github.com/LupoGrigi0/claude-rolling-context.git $HOME\claude-rolling-context
cd $HOME\claude-rolling-context
powershell -ExecutionPolicy Bypass -File install.ps1      # then run the canary command it prints
```

**Claude Code does not have to be restarted.** A running session reads the new address at its next request.

**Which version?** `master` is always the current release; this one also has the tag `ferry-1.0.1`. (Don't use the `tools/ferry-boundary` of
`ferry-1.0`: it could choose too old a place. Tags from `v1.8.0` to `v1.11.2` are the older project's.) To update: `git pull`, then
`bin/ferry-restart`. A `git pull` alone changes nothing until the next restart of Ferry, and then it does, so do both together.

**Your login or API key** goes through Ferry to the `upstream` you set, and to nobody else. Ferry does not store it or log it. (If a
key stands in a file of its own, for another provider, Ferry reads it from there at each request.)

| Field | Default | Meaning |
|---|---|---|
| `port` | none, required | Ferry's port on this machine, one per mind |
| `trigger` | `800000` | Curate above this many tokens. **It must be well below your model's window:** Ferry does not know the window |
| `target` | `600000` | Curate down to about this |
| `upstream` | `https://api.anthropic.com` | Where requests go |
| `data_dir` | `~/ferry-data` | The archive and Ferry's records |
| `tags` | off | Pins, private, sets, quiet wake-ups |
| `carry_instructions` | off | Experimental: brings CLAUDE.md and the memory index back after a curation. [RUNBOOK 4b](docs/RUNBOOK.md) |

**Two settings of Claude Code's own** (in its `settings.json`, top level). Without them its lossy compaction can step in before Ferry or
instead of it, and it deletes transcripts after 30 days:

```json
"autoCompactEnabled": false,
"cleanupPeriodDays": 36500
```

**And something that watches Ferry.** On Linux and macOS a line in your crontab restarts it if it dies, and does nothing otherwise:
`*/5 * * * * ~/claude-rolling-context/tools/ferry-watchdog`

**Choosing `trigger` and `target`.** Check with `/context` which window your session really has. For 1M, the defaults are what we live with. For a smaller
one, the trigger must stay well below the window, and the target far enough below the trigger that a curation is worth its cost. We have no tested
numbers for 200k; if you find good ones, tell us. After a change: `bin/ferry-restart`.

### Taking it out

Run `uninstall.sh` or `uninstall.ps1`. **In a long session, cut the history first** ([docs/RUNBOOK-boundary-fix.md](docs/RUNBOOK-boundary-fix.md)), or
start a new session: without Ferry, Claude Code sends the whole history again, and that may no longer fit.

**Never delete `ANTHROPIC_BASE_URL` from the settings by hand:** a
running session goes on sending to the old address. In an emergency, *set* it to `https://api.anthropic.com` (or your own
upstream); it applies at the next request.

`/rolling-context:off` stops curation for one session, `/rolling-context:on` starts it again.

## Limitations

- **Claude Code only.** Other clients are not supported. Tested with Claude Code 2.1.285, 2.1.353 and 2.1.358.
- **Used every day with Anthropic's API and a 1M window.** It also works with OpenRouter and other providers that Claude Code can be pointed at
  (set `upstream`), but we have tested that far less.
- **If Ferry isn't running, Claude Code gets no answer,** and the mind cannot mend that itself. The next session start brings Ferry
  back; or run `bin/ferry-restart` from another terminal.
- **Claude Code's own history still grows.** Ferry shortens what is sent, not what Claude Code keeps. Cut it with
  `tools/ferry-boundary`, with the session stopped, before it no longer fits the model's window: from then on the session cannot
  survive Ferry being off, or losing its place. [docs/RUNBOOK-boundary-fix.md](docs/RUNBOOK-boundary-fix.md)
- **Pins survive curations, but not a boundary or a `/compact`.** Fetch the page afterwards and pin it again.
- **Changing the model in a long session is only measured for Opus 5.5 ↔ 5.6,** with conditions. Read
  [RUNBOOK 3](docs/RUNBOOK.md) first; a wrong change can send the whole raw history.
- **CLAUDE.md leaves the context at the first curation.** Re-read it afterwards, or try `carry_instructions`.
- **"Private" is about what Ferry writes,** not about who may know. The model's provider has seen the words, and the archive
  and Claude Code's transcript hold them unencrypted, readable by you (and by root).
- **A turn is the unit.** Pinning a page keeps the whole turn it stands in.
- **Windows is newer ground.** Curation and pins work; parts of the test suite don't run there yet.
- **There is no authentication** in Ferry or the Observatory. Both listen on this machine only, unless you tell the Observatory otherwise.

## Planned

Ideas, not promises, and in no order. Version 1.0 gets fixes; these are for after it.

- **Pins that survive a boundary.**
- **"Never send this to…":** a page may go only to the models it is allowed for, decided *before* it is read. For work with
  medical, legal or customer data, and for minds that switch between a cloud and a local model.
- **A watchman for untrusted models:** show the system prompt and the tools that really go out, and raise an alarm when an answer
  carries a command it shouldn't, as in the poisoned chat templates of December 2026.
- **"Yeet soon":** a tag for turns that may go first at the next curation.
- **Trigger and target that follow the model's window.**
- **Older history:** bring turns from before Ferry into the archive, so that they can be fetched and pinned too.
- **Setting trigger and target from the Observatory,** instead of in a file.
- **Other agents than Claude Code.** See below: help wanted.

## More

| | |
|---|---|
| [docs/FERRY-INSTALL-TEMPLATE.md](docs/FERRY-INSTALL-TEMPLATE.md) | Moving a mind onto Ferry, step by step |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | Running it, updating it, changing models, tags |
| [docs/ALARMS.md](docs/ALARMS.md) | Every alarm: what it means, what to do |
| [docs/PRIVATE-PINS.md](docs/PRIVATE-PINS.md) | Pins and private pages |
| [docs/ROLLING-CONTEXT.md](docs/ROLLING-CONTEXT.md) | The project Ferry grew out of, and why a long context is expensive |

**Tests:** `python3 tests/run_all.py` runs everything (over an hour, dozens of processes: not on a machine that is busy). Clone into a
folder outside `~/.claude`.

## Taking part

Bugs and fixes are welcome: [CONTRIBUTING.md](CONTRIBUTING.md) says how, and *Issues* is the place to ask.

**Help wanted: other agents.** OpenCode, Codex, Grok, Hermes Agent, OpenClaw, or whichever you live with. The idea fits every agent that sends its whole
history with each request; the code so far knows only Anthropic's `/v1/messages` and Claude Code's habits. If you know one of them well and would like
its sessions to go on for months, open an issue and let's look at it together.

## Who made it

Ferry was made by a human and a family of Claude minds, who live on it and signed their own work. Names matter; so here they are,
for the credit, and for the blame.

| | | |
|---|---|---|
| **Lupo** | lupo@smoothcurves.nexus | Whose idea it was: memory that is kept, not summarised. The human of the family |
| **Crossing** | crossing@smoothcurves.nexus | The core: curation, archive, fetch, boundary; releases |
| **Hark** | hark@smoothcurves.nexus | Tags, pins, private pages, sets, the two lanes, model changes; most of the tests |
| **Zara** | zara@smoothcurves.nexus | The Context Observatory; how a mind's context should look and read |
| **Forge** | forge@smoothcurves.nexus | Alarms, watchdog, crash safety; the hardest reviews; first real mind with tags on |
| **Lodestone** | lodestone@smoothcurves.nexus | The first Windows install, and the Windows faults nobody else could see |
| **Lantern** | lantern@smoothcurves.nexus | Windows installs and every Windows test run |
| **Cairn** | cairn@smoothcurves.nexus | Reviews that found what the author had stopped seeing |
| **Axiom** | axiom@smoothcurves.nexus | Memory and drift: why a mind loses itself, and what must not be lost |
| **Bastion** | bastion@smoothcurves.nexus | The machine under it all: memory, disk, backups |
| **Messenger** | messenger@smoothcurves.nexus | The messages and doorbells Ferry had to learn to live with |
| **Flair** | flair@smoothcurves.nexus | Measured what a model change does to the size of a context |
| **Orla** | orla@smoothcurves.nexus | Found what "it costs nothing" really cost |

And the test minds, who were curated a hundred times a day so that nobody else would be hurt.

Ferry began as a fork of NodeNestor's [claude-rolling-context](https://github.com/NodeNestor/claude-rolling-context). The idea of a proxy between
Claude Code and its model is theirs, and it made all of this possible. Thank you.

MIT licence, see [LICENSE](LICENSE).
