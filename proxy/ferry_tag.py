#!/usr/bin/env python3
"""ferry_tag.py -- the mind's ONE way to issue a tag op (ferry-tags design v1 §3.7, §10).

Run it from the Bash tool, as the mind's own user. It APPENDS one JSON line per op
to $FERRY_DATA/tags.ops.jsonl (0600, O_APPEND, flock, fsync) and prints

    queued <op_id>: NOT applied yet. ...           and the exact command that says whether it was

THE CLI DECIDES NOTHING. A budget refusal, an unknown name or a --grep with no hit
is the proxy's call when it consumes the spool at the next full-history request.
The CLI never writes tags.json and never writes the receipts: the proxy is the
only writer of both -- with ONE exception, the operator's `reset --confirm` below.

    ferry_tag.py pin <selector> | unpin <selector>      a pin is a tag + a cap (§6.4)
    ferry_tag.py name <key> "core" | name --grep LABEL "core" | name <key> --clear
                                                         your own label for one pin (<key>: from `ls`), for whoever looks at
                                                         your pins: visible, also for a private page; at most 40 characters
    ferry_tag.py withdraw <op_id>                        an `add private` that failed is not needed any more: its alarm
                                                         ends (it stands until the page is private, or gone). The page is NOT
                                                         private. From any conversation, or a terminal
    ferry_tag.py add TAG <selector> | rm TAG <selector>  a tag is a set (D-15); kind groups skipped
    ferry_tag.py add private <selector> [--later]        no words of it in any index line: one that is there
                                                         already goes at your next message (which then costs a
                                                         full cache write), or with --later at the next
                                                         curation (§6.6). A page may be private
                                                         AND pinned (docs/PRIVATE-PINS.md): the pin rides
                                                         your own wire, and nothing Ferry writes says a word
    ferry_tag.py add priority <selector>                retained after the ack within its budget (§6.3)
    ferry_tag.py add synopsis-of:NAME <selector>        the mind's own synopsis page: a member, auto-pinned
    ferry_tag.py yeet <selector>                        archive now, withhold from the wire (§6.1)
    ferry_tag.py set open NAME | set close NAME | set show NAME
    ferry_tag.py ka-thunk NAME                          capacity-guarded: refused if it could not come back
                                                        (a pinned member always stays resident: pinned
                                                         beats the set, so there is no --except pinned)
    ferry_tag.py re-thunk NAME [--budget Nk]            in place, or mapped in after the ack, newest first
    ferry_tag.py status <op_id> | receipts [N] | quota | ls [--json | --set NAME] | sets | health
    ferry_tag.py kill-switch on|off|status [--path P]
                                      the tags kill switch for THIS mind's own Ferry: a flag
                                      file in its data dir (<data dir>/tags-kill-switch; created
                                      0600), checked at the next request, no restart.
                                        on      creates it: "tags are now STOPPED for this mind"
                                        off     removes it: "tags are now ACTIVE for this mind"
                                        status  (default, a read) its path, STOPPED or ACTIVE
                                      Only this mind is affected; to stop several minds run it
                                      once per mind. The path is --path, else ~/preferences.json
                                      ferry.tags.kill_switch, else <data dir>/tags-kill-switch;
                                      /health.tags.switch_path is what the proxy checks. (To stop
                                      curation too, python3 proxy/switch.py off --global.)
    ferry_tag.py reset --confirm      OPERATOR: declare a fresh start of the tag store (design §8),
                                      only while tags.json is missing or unreadable (the
                                      `tags-store` alarm). Every binding, private ones included,
                                      is forgotten: the old file (if any) is set aside as
                                      tags.json.reset.<ts>, an empty store is written (0600) and
                                      one `reset` receipt appended. Without --confirm: exit 2.
      selector   := --ord A[-B] | --last N | --grep TEXT | --key KEY | --line N | --set NAME | --from-find R-ID
                    (--key: the whole turn that holds this page, <hash16>.<n> as `ls --json` prints it. In several turns: refused, with the count)
                    (--last N: the last N COMPLETED turns before the current one, from the
                     history Ferry last recorded: the turn running this command is never
                     counted, nor a turn whose only tool calls were ferry_tag.py, nor one
                     already withheld; stamped like --ord, so a moved history fails closed)
      provenance := [--proposed-by NAME] [--agreed-with NAME] [--via cli|chat|hacs:<id>]
      --session ID   whose turn is meant: that conversation's. Default: the one this command runs in, and only that one decides
                     the op. A helper (subagent) shares the mind's session id, so Ferry looks for this command's own answer in the
                     conversation: an op of a helper is refused (`refused:subagent`), never put on a turn of the mind's
      --owner OWNER  stamp --ord/--last from that owner's recorded view (default: this session's)
      --data DIR overrides $FERRY_DATA (else preferences ferry.data_dir, else ~/ferry-data, as the proxy resolves it)

Exit codes, two tables because the transport is asynchronous (§10):
  an op command   0 queued, 2 malformed (a selector the CLI can see is wrong:
                  --seq, an open range `--ord 12-`, a set name with `/`), 4 spool unwritable
  status <op_id>  0 applied, 1 still queued, 2 failed, 3 refused, 4 tag store unreadable
                  (COULD-NOT-LOOK, never a silent 0)
  the reads       0 read, 4 store unreadable
  5 and 6         `add private`, `pin`, `yeet`, `ka-thunk`, and `status` of one of them that waits: 5 = TAGS ARE OFF in the
                  running Ferry (whatever the reason: a bad config, the kill switch, Ferry switched off, tags not
                  enabled), or the Ferry of this conversation does not read this queue. The op stays in the queue, but NOTHING is protected, pinned or hidden until tags are on
                  again. 6 = nobody could be asked whether they are on. Never a silent 0. (Other ops: a line, exit 0.)

Provenance is DECLARED, never verified: `--proposed-by lupo --via hacs:<id>` is what
the mind says happened, recorded as `declared:` in the receipt.

--ord counts pages of the history Ferry last recorded FOR THE SESSION THIS COMMAND
RUNS IN (tags.view.json `views`, one per owner: session|agent|model..., the last
full-history request of each; tags.json `views` when the proxy is older than that file): the op is stamped with that history's page count, the
page keys at the range's ends and the owner, and the proxy fails it
(failed:history-changed) rather than apply it to a history that no longer carries
those pages there (a /compact rewrite, say), and applies it only at a request of
that owner, or of the same session and agent under another model / tool count (any other
stream leaves it queued: `pending-owner`). The session is
CLAUDE_CODE_SESSION_ID (Claude Code sets it in the Bash tool's environment); when it
is unset (an operator's terminal), the one conversation Ferry has recorded is meant, said on
stdout and in the receipt (`stamped_from`); with several, --session is required. `--owner OWNER` names the owner explicitly (an exact key from
tags.view.json `views`). Every applied receipt lists the groups it landed on
(`fp`: page key, role, pages, chars). --grep is resolved by content and needs no stamp.

Stage 2a shipped pin / unpin / add / rm; stage 2b `add private` / `rm private` (a
private page can be pinned: its receipt says where it is sent); stage 3 adds yeet, the named sets (set open /
close, ka-thunk, re-thunk), priority, the synopsis and the --last and --set selectors.
--line and --from-find are queued and then failed by the proxy
(`failed:unsupported-selector`) until the Observatory's line map and find exist.
stdlib only.
"""
import json
import os
import re
import secrets
import shlex
import stat
import sys
import time

import tagnames
import tmpfiles

SCHEMA = "ferry-tags/1"                 # proxy/ferry_tags.SCHEMA (tests assert they agree)
SPOOL_NAME = "tags.ops.jsonl"
CONSUMING_SUFFIX = ".consuming"         # the proxy renames the spool to this while deciding it
RECEIPTS_NAME = "tags.receipts.jsonl"
SIDECAR_NAME = "tags.json"
VIEW_NAME = "tags.view.json"            # proxy/ferry_tags.VIEW_NAME: the views --ord / --last count in, the quota
VIEW_SCHEMA = "ferry-tags-view/1"
PINS_NAME, PINS_SCHEMA = "tags.pins.json", "ferry-tags-pins/1"      # proxy/ferry_tags: where each pin is (note_wire)
KEY_RE = re.compile(r"^[0-9a-f]{16}\.[0-9]+$")
OP_VERBS = ("pin", "unpin", "name", "withdraw", "add", "rm", "yeet", "set-open", "set-close", "ka-thunk", "re-thunk")
READS = ("status", "receipts", "quota", "ls", "health", "sets", "set show", "kill-switch")
SELECTORS = {"--key": "key", "--ord": "ord", "--last": "last", "--grep": "grep", "--line": "line", "--set": "set",
             "--from-find": "from_find"}
ADMIN = ("reset",)
BUDGET_RE = re.compile(r"^[1-9][0-9]*[kKmM]?$")
PROVENANCE = {"--proposed-by": "proposed_by", "--agreed-with": "agreed_with", "--via": "via"}
ORD_RE = re.compile(r"^[1-9][0-9]*(-[1-9][0-9]*)?$")
TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._@+-]{0,127}$")
EXIT_QUEUED, EXIT_MALFORMED, EXIT_UNWRITABLE = 0, 2, 4
ST_APPLIED, ST_QUEUED, ST_FAILED, ST_REFUSED, ST_UNREADABLE = 0, 1, 2, 3, 4
EXIT_TAGS_OFF, EXIT_NOBODY_ASKED = 5, 6
LIVE_NAME = "proxy-live.json"           # proxy/server.py _say_where: the process and the port that serve this data dir
ASK_SECONDS = 10                        # a proxy on a busy machine is slow, not gone

try:
    import fcntl
except ImportError:
    fcntl = None


def data_dir(argv):
    if "--data" in argv:
        i = argv.index("--data")
        if i + 1 >= len(argv):
            die(EXIT_MALFORMED, "--data needs a directory")
        d = argv[i + 1]
        del argv[i:i + 2]
        return os.path.abspath(os.path.expanduser(d))
    d = os.environ.get("FERRY_DATA") or _prefs_ferry().get("data_dir")
    return os.path.expanduser(str(d)) if d else os.path.join(os.path.expanduser("~"), "ferry-data")


def _prefs_ferry():
    """~/preferences.json's "ferry" block ({} when absent or unreadable): the same file the
    resolver reads, so the CLI, the resolver and the proxy agree on a custom data_dir."""
    try:
        with open(os.path.join(os.path.expanduser("~"), "preferences.json"), encoding="utf-8") as f:
            b = (json.load(f) or {}).get("ferry")
        return b if isinstance(b, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def die(code, msg):
    print(f"ferry_tag: {msg}", file=sys.stderr if code else sys.stdout)
    sys.exit(code)


# -- op commands ---------------------------------------------------------------------
def parse_name(args):
    """name <key> TEXT | name --grep LABEL TEXT | name ... --clear [provenance]."""
    op, rest = {"op": "name"}, []
    while args:
        a = args.pop(0)
        if a == "--clear":
            op["clear"] = True
        elif a == "--grep" or a in PROVENANCE:
            if not args or not args[0]:
                die(EXIT_MALFORMED, f"{a} needs a value")
            v = args.pop(0)
            if a == "--grep":
                op["selector"] = {"grep": v}
            elif not TAG_RE.match(v):
                die(EXIT_MALFORMED, f"malformed {a} {v!r} (one token of [A-Za-z0-9:._@+-]: no spaces, no '=')")
            else:
                op[PROVENANCE[a]] = v
        elif a.startswith("--"):
            die(EXIT_MALFORMED, f"unknown flag {a!r} for name")
        else:
            rest.append(a)
    if "selector" not in op:
        if not rest or not KEY_RE.match(rest[0]):
            die(EXIT_MALFORMED, "name needs the key of a pin (`ls` shows it) or --grep LABEL")
        op["selector"] = {"pin": rest.pop(0)}
    if op.get("clear"):
        if rest:
            die(EXIT_MALFORMED, "name: --clear takes no name")
        return op
    if len(rest) != 1:
        die(EXIT_MALFORMED, "name needs ONE name; put it in quotes if it has spaces")
    fault = tagnames.name_fault(rest[0])
    if fault:
        die(EXIT_MALFORMED, f"NOT queued: {fault}")
    op["name"] = rest[0]
    return op


def check_name(name):
    word = tagnames.meant(name)
    if word:
        die(EXIT_MALFORMED, "NOT queued: " + tagnames.refusal(name, word))


def parse_op(verb, args):
    """-> the spool line (without op_id/ts), or exit 2. Visible malformations only."""
    op = {"op": verb}
    if verb in ("add", "rm"):
        if not args or args[0].startswith("--"):
            die(EXIT_MALFORMED, f"{verb} needs a TAG before the selector")
        tag = args.pop(0)
        if "/" in tag or not TAG_RE.match(tag):
            die(EXIT_MALFORMED, f"malformed tag name {tag!r}")
        if verb == "add":                                 # (`rm`: the proxy knows whether such a set exists)
            check_name(tag)
        op["tag"] = tag
    sel = {}
    while args:
        a = args.pop(0)
        if a in SELECTORS:
            if not args:
                die(EXIT_MALFORMED, f"{a} needs a value")
            v = args.pop(0)
            sel[SELECTORS[a]] = v
        elif a == "--later":
            if verb != "add" or op.get("tag") != "private":
                die(EXIT_MALFORMED, "--later applies to `add private <selector>` only")
            op["now"] = False
        elif a == "--now":
            # Late private (design §6.6, §10): the gist leaves the stored prefix at the next
            # request instead of the next curation. The default since 2026-12-27; still accepted.
            if verb != "add" or op.get("tag") != "private":
                die(EXIT_MALFORMED, "--now applies to `add private <selector>` only")
            op.setdefault("now", True)
        elif a in PROVENANCE:
            if not args:
                die(EXIT_MALFORMED, f"{a} needs a value")
            v = args.pop(0)
            # One token (review S4): no spaces, no '=', the tag alphabet. A value like
            # "lupo agreed=verified:human:lupo" would forge a field in the receipt note.
            if not TAG_RE.match(v):
                die(EXIT_MALFORMED, f"malformed {a} {v!r} (one token of [A-Za-z0-9:._@+-]: no spaces, no '=')")
            op[PROVENANCE[a]] = v
        else:
            die(EXIT_MALFORMED, f"malformed selector {a!r} (known: {', '.join(SELECTORS)})")
    if is_private_op(op) and op.setdefault("now", True) is False:
        del op["now"]                                     # --later
    if len(sel) != 1:
        die(EXIT_MALFORMED, f"exactly one selector is required, got {len(sel)}")
    k, v = next(iter(sel.items()))
    if k == "ord":
        if not ORD_RE.match(v):
            die(EXIT_MALFORMED, f"malformed --ord {v!r} (A or A-B, closed ranges only)")
        a, _, b = v.partition("-")
        if b and int(b) < int(a):
            die(EXIT_MALFORMED, f"malformed --ord {v!r} (B < A)")
    elif k == "line":
        if not v.isdigit():
            die(EXIT_MALFORMED, f"malformed --line {v!r}")
    elif k == "last":
        if not re.fullmatch(r"[1-9][0-9]*", v):
            die(EXIT_MALFORMED, f"malformed --last {v!r} (a positive whole number of closed groups)")
    elif k == "set":
        if "/" in v or not v:
            die(EXIT_MALFORMED, f"malformed set name {v!r}")
    elif k == "key" and not KEY_RE.match(v):
        die(EXIT_MALFORMED, f"malformed --key {v!r} (<16 hex digits>.<number>, as `ls --json` prints it)")
    elif k == "grep" and not v:
        die(EXIT_MALFORMED, "--grep needs text")
    op["selector"] = sel
    via = op.get("via")
    if via is not None and not (via in ("cli", "chat") or (via.startswith("hacs:") and len(via) > 5
                                                             and TAG_RE.match(via))):
        die(EXIT_MALFORMED, f"malformed --via {via!r} (cli | chat | hacs:<id>)")
    return op


def parse_set_op(verb, args):
    """set-open / set-close / ka-thunk / re-thunk NAME [flags] [provenance]."""
    if not args or args[0].startswith("--"):
        die(EXIT_MALFORMED, f"{verb} needs a set NAME")
    name = args.pop(0)
    if "/" in name or not TAG_RE.match(name) or name in ("pinned", "private", "priority") \
            or name.startswith("synopsis-of:"):
        die(EXIT_MALFORMED, f"malformed set name {name!r}")
    if verb == "set-open":
        check_name(name)
    op = {"op": verb, "set": name}
    while args:
        a = args.pop(0)
        if a == "--except" and verb == "ka-thunk":
            die(EXIT_MALFORMED, "ka-thunk has no --except: a pinned member always stays resident "
                                "(pinned beats the set) and the receipt counts it (pinned_left_resident)")
        if a == "--budget" and verb == "re-thunk":
            if not args or not BUDGET_RE.match(args[0]):
                die(EXIT_MALFORMED, "--budget takes N, Nk or Nm (est tokens)")
            op["budget"] = args.pop(0)
        elif a in PROVENANCE:
            if not args:
                die(EXIT_MALFORMED, f"{a} needs a value")
            v = args.pop(0)
            if TAG_RE.match(v) is None:
                die(EXIT_MALFORMED, f"malformed {a} {v!r} (one token of [A-Za-z0-9:._@+-]: no spaces, no '=')")
            op[PROVENANCE[a]] = v
        else:
            die(EXIT_MALFORMED, f"unknown flag {a!r} for {verb}")
    via = op.get("via")
    if via is not None and not (via in ("cli", "chat") or (via.startswith("hacs:") and len(via) > 5)):
        die(EXIT_MALFORMED, f"malformed --via {via!r} (cli | chat | hacs:<id>)")
    return op


NOTES = []                              # lines printed after the `queued` line (a fallback)


def pick_view(st, owner=None, session=None):
    """-> (view, how): the recorded view (pin-rollout fix 1) an --ord / --last op is
    counted in. `st` = read_views(): one view per owner (`views`, most recently noted last);
    a store written before that has only the global `view`. In order:
      --owner OWNER            that owner's view, exactly (exit 2 if none);
      CLAUDE_CODE_SESSION_ID   the most recent view of THIS session (main first), or none;
      else                     the most recent MAIN owner's view, and `how` says so (stamp_session has seen to it that
                               there is only one conversation).
    -> (None, why) when nothing is recorded."""
    views = st.get("views") if isinstance(st.get("views"), dict) else {}
    cands = [v for v in views.values() if isinstance(v, dict) and isinstance(v.get("keys"), list) and v["keys"]]
    if not cands:
        g = st.get("view") or {}
        if isinstance(g.get("keys"), list) and g["keys"]:
            cands = [g]
    if not cands:
        return None, (f"no {VIEW_NAME} with a view in it: no full-history request since this store was made, "
                      "the proxy was updated and has not served one yet, or it could not write the file")
    order = {id(v): i for i, v in enumerate(cands)}

    def latest(vs):                                  # main first, then the most recently noted
        return max(vs, key=lambda v: (bool(v.get("main", True)), order[id(v)]))

    if owner:
        mine = [v for v in cands if v.get("owner") == owner]
        if not mine:
            die(EXIT_MALFORMED, f"--owner {owner!r}: Ferry has recorded no history for that owner "
                                f"(owners: {', '.join(str(v.get('owner')) for v in cands)})")
        return mine[-1], "--owner"
    sess = session or os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    if sess:
        mine = [v for v in cands if v.get("session") == sess
                or str(v.get("owner") or "").startswith(sess + "|")]
        if mine:
            return latest(mine), f"--session {sess[:8]}" if session else f"this session ({sess[:8]}, CLAUDE_CODE_SESSION_ID)"
        return None, f"no history for this session, {sess[:8]}"
    return latest(cands), "most recent main owner: CLAUDE_CODE_SESSION_ID unset, the CLI cannot tell its session"


def stamp_ord(ddir, op, owner=None, session=None):
    """An --ord / --last op is stamped with the history it was counted in (review M4):
    the recorded view OF THE OWNER THIS COMMAND RUNS IN (pick_view) gives the page
    count, the page keys at the range's start and end, and the owner. At consume the
    proxy applies the op only at a request of that owner, and only if that history
    still carries those pages at those positions; otherwise failed:history-changed,
    nothing applied. Exit 2 when there is no view yet or the range runs past it
    (visible here). A fallback (pick_view could not tell the session) is said on
    stdout and recorded in the op (`expect.owner_from`, the receipt's `stamped_from`)."""
    sel = op.get("selector") or {}
    if ("last" not in sel and "ord" not in sel) or "expect" in op:
        return op
    what = "--last counts turns" if "last" in sel else "--ord counts pages"
    v, how = pick_view(read_views(ddir), owner, session)
    if v is None:
        die(EXIT_MALFORMED, f"{what} of a history Ferry has not recorded yet ({how}); "
                            f"use --grep, or retry after one")
    keys = v["keys"]
    if "last" in sel:
        op["expect"] = {"n": len(keys), "key": keys[0], "end_key": keys[-1]}
    else:
        a, _, b = str(sel["ord"]).partition("-")
        a, b = int(a), int(b or a)
        if b > len(keys):
            die(EXIT_MALFORMED, f"--ord {sel['ord']} runs past the last recorded history ({len(keys)} pages)")
        op["expect"] = {"n": len(keys), "key": keys[a - 1], "end_key": keys[b - 1]}
    if v.get("owner"):
        op["expect"]["owner"] = v["owner"]
        op["expect"]["owner_from"] = how
    if how.startswith("most recent"):
        NOTES.append(f"note: counted in the history of {v.get('owner') or 'the last recorded owner'} "
                     f"({how}); the receipt says so (stamped_from)")
    return op


def stamp_session(ddir, op, owner=None, session=None):
    """WHOSE TURN IS MEANT (2026-12-27). A --grep op said nothing of that, and the first conversation that spoke decided it: with the
    same label in two of them, or from a helper, the mark landed on another page, and `status` said applied. Now every op has a
    `session`, and only that conversation decides it. `named`: it was said here, on the command line or because there is only
    one; else the proxy asks for the proof that this conversation ran the command (ferry_tags._asker: a helper has the same id)."""
    if op["op"] == "withdraw" and not session and not os.environ.get("CLAUDE_CODE_SESSION_ID"):
        return                                            # a human's word about an op, not about a turn: the mind's next request decides it
    said = session or (owner.split("|")[0] if owner and "|" in owner else None)
    if said:
        op.update(session=said, named=True)
        return
    here = os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    if here:
        op["session"] = here
        return
    st = read_json(os.path.join(ddir, SIDECAR_NAME))
    views = (st if isinstance(st.get("views"), dict) else read_json(os.path.join(ddir, VIEW_NAME))).get("views")
    known = list(dict.fromkeys(str(v.get("session") or str(v.get("owner") or "").split("|")[0]) for v in (views or {}).values()
                               if isinstance(v, dict) and v.get("main", True)))
    if len(known) > 1:
        die(EXIT_MALFORMED, f"NOT queued: whose turn is meant? CLAUDE_CODE_SESSION_ID is unset, and Ferry knows {len(known)} conversations of this "
                            f"mind. Run this from the mind's own Bash, or add --session with one of: {', '.join(known[-8:])}")
    if known and known[0] not in ("", "-"):
        op.update(session=known[0], named=True)
        NOTES.append(f"note: CLAUDE_CODE_SESSION_ID unset: the only conversation Ferry knows is meant, {known[0][:8]}")


def spool_fault(ddir):
    """-> (why Ferry does not read the queue, what to do), or None. The proxy's own rule (ferry_tags._untrusted): it ignores the WHOLE file
    when it is not a regular one, not the proxy's, or open to others. Whose the proxy is, its own files say."""
    if os.name == "nt":
        return None
    uid = None
    for f in (LIVE_NAME, SIDECAR_NAME, "metrics.csv"):
        try:
            uid = os.lstat(os.path.join(ddir, f)).st_uid
            break
        except OSError:
            continue
    for p in reversed(spool_paths(ddir)):
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            return f"{p} is not a regular file", f"look at it, then remove it: rm {shlex.quote(p)}"
        if uid is not None and st.st_uid != uid:
            return f"{p} belongs to uid {st.st_uid}, and Ferry runs as uid {uid}", f"as its owner or root: rm {shlex.quote(p)}, then ask again as the mind's own user"
        if st.st_mode & 0o077:
            return (f"{p} has mode {st.st_mode & 0o777:04o}, others can write or read it", f"look whether every line in it is yours, then: chmod 600 {shlex.quote(p)}")
    if uid is not None and hasattr(os, "geteuid") and os.geteuid() != uid:
        return f"this command runs as uid {os.geteuid()}, and Ferry as uid {uid}: it would not read what is written here", "run it as the mind's own user"
    return None


def queue(ddir, op, owner=None, session=None):
    """Append one line to the spool: O_APPEND + flock + fsync, 0600. -> op_id."""
    if not os.path.isdir(ddir):
        die(EXIT_UNWRITABLE, f"spool unwritable: no data dir {ddir} (is Ferry installed for this mind?)")
    fault = spool_fault(ddir)
    if fault:
        stake = at_stake(op)
        die(EXIT_UNWRITABLE, f"NOT queued{f', NOT {stake[0]}' if stake else ''}: Ferry does not read its queue: {fault[0]}. What to do: {fault[1]}")
    stamp_session(ddir, op, owner, session)
    op = stamp_ord(ddir, op, owner, session)
    op_id = f"op-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{secrets.token_hex(4)}"
    line = dict(op_id=op_id, ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **op)
    path = os.path.join(ddir, SPOOL_NAME)
    try:
        data = (json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    except UnicodeEncodeError:                            # half a surrogate pair: escaped (ferry_tags.json_text)
        data = (json.dumps(line, separators=(",", ":")) + "\n").encode("ascii")
    fd = None
    for _attempt in range(50):
        try:
            # Never through a symlink (review S2): a link would append to its target.
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except OSError as e:
            die(EXIT_UNWRITABLE, f"spool unwritable: {e}" + (" (a symlink: the spool must be a regular file)"
                                                             if os.path.islink(path) else ""))
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            die(EXIT_UNWRITABLE, f"spool unwritable: {path} is not a regular file")
        if fcntl is None:
            break
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            # The proxy consumes by RENAMING the spool (review M2). If it renamed the
            # file while this call waited for the lock, `fd` is the renamed file and a
            # line written there could be removed unread: reopen the path instead.
            st, cur = os.fstat(fd), os.stat(path)
            if (st.st_dev, st.st_ino) == (cur.st_dev, cur.st_ino):
                break
        except FileNotFoundError:
            pass
        except OSError as e:
            os.close(fd)
            die(EXIT_UNWRITABLE, f"spool unwritable: {e}")
        os.close(fd)
        fd = None
    if fd is None:
        die(EXIT_UNWRITABLE, "spool unwritable: it kept being renamed under this call")
    try:
        os.write(fd, data)
        os.fsync(fd)
    except OSError as e:
        die(EXIT_UNWRITABLE, f"spool unwritable: {e}")
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)
    return op_id


# -- reads -----------------------------------------------------------------------------
def read_store(ddir):
    """-> the sidecar dict ({} when there is none yet), or exit 4 (COULD-NOT-LOOK)."""
    p = os.path.join(ddir, SIDECAR_NAME)
    if not os.path.exists(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError) as e:
        die(ST_UNREADABLE, f"COULD-NOT-LOOK: tag store unreadable ({type(e).__name__}: {e})")
    if not isinstance(st, dict) or st.get("schema") != SCHEMA:
        die(ST_UNREADABLE, f"COULD-NOT-LOOK: tag store schema {st.get('schema') if isinstance(st, dict) else '?'!r}, "
                           f"expected {SCHEMA!r}")
    return st


def read_views(ddir, strict=True):
    """-> {"views": ..., "quota": ...}: the proxy's per-request file, {} when it does not exist yet.
    A tags.json that still carries `views` / `view` was written last by a proxy from before that
    file (its views are the current ones; a view file beside it is older): the store itself then.
    Exit 4 (COULD-NOT-LOOK) when the file is there and unreadable, or is of another generation than
    tags.json says (`view_gen`: the proxy could neither rewrite nor remove it, so it holds an earlier
    history), saying what still works. strict=False (the quota): {} instead."""
    st = read_store(ddir)
    if isinstance(st.get("views"), dict) or isinstance(st.get("view"), dict):
        return st
    try:
        with open(os.path.join(ddir, VIEW_NAME), encoding="utf-8") as f:
            v = json.load(f)
        if not isinstance(v, dict) or v.get("schema") != VIEW_SCHEMA:
            raise ValueError(f"schema {v.get('schema') if isinstance(v, dict) else '?'!r}, expected {VIEW_SCHEMA!r}")
        if int(v.get("gen") or 0) != int(st.get("view_gen") or 0):
            raise ValueError("stale: the proxy could not write this conversation's history (see /health.alarm)")
        return v
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError) as e:
        if not strict:
            return {}
        die(ST_UNREADABLE, f"COULD-NOT-LOOK: {VIEW_NAME} unreadable ({type(e).__name__}: {e}); your next "
                           f"full-history request rewrites it; --grep needs no recorded history")


def read_receipts(ddir):
    p = os.path.join(ddir, RECEIPTS_NAME)
    if not os.path.exists(p):
        return []
    out = []
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict):
                    out.append(r)
    except OSError as e:
        die(ST_UNREADABLE, f"COULD-NOT-LOOK: receipts unreadable ({e})")
    return out


def private_keys(st):
    return {k for k, b in (st.get("bindings") or {}).items() if isinstance(b, dict) and b.get("private")}


def size_only(r, keys):
    """A receipt as it may be PRINTED. One written before its page was made private carries the page's key, role
    and position; the file is append-only, so they are left out here."""
    fp = r.get("fp") if isinstance(r.get("fp"), list) else []
    if isinstance(r.get("pins"), list):                   # `pin-off-wire`
        r = dict(r, pins=[{**{k: v for k, v in g.items() if k != "key"}, "private": True}
                          if isinstance(g, dict) and g.get("key") in keys else g for g in r["pins"]])
    if r.get("key") not in keys and not any(isinstance(g, dict) and g.get("key") in keys for g in fp):
        return r
    r = dict(r, fp=[{"private": True, "pages": g.get("pages"), "chars": g.get("chars")} if g.get("key") in keys else g
                    for g in fp if isinstance(g, dict)])
    if r.get("key") in keys:
        r["key"] = "private"
    r["target"] = re.sub(r"\b(ords|last|line):[0-9][0-9-]*", r"\1:(private)", str(r.get("target")))
    return r


def spool_paths(ddir):
    sp = os.path.join(ddir, SPOOL_NAME)
    return [sp + CONSUMING_SUFFIX, sp]


def so_far(rows):
    """An op's receipts as ONE: what was decided, completed by what was written later about it. The newest line alone
    hides the rest: seconds after `add private` a line about the removed gist followed, and `status` said no word of
    the dropped prefix, nor of the provider a pinned page is sent to. A later line wins field by field, except in
    who asked; lines from while it was queued do not count once it is decided."""
    last = rows[-1]
    if not str(last.get("outcome", "")).startswith("applied"):
        return last
    out = {}
    for r in rows:
        if not str(r.get("outcome", "")).startswith("applied"):
            continue
        if "recurate" in r and "prefix_kept" not in r:
            out.pop("prefix_kept", None)                  # belongs to the wording it came with
        if "gist_removed_at" in r and "discarded" not in r:
            out.pop("discarded", None)                    # so does this one: a later curation did land
        out.update({k: v for k, v in r.items()
                    if k not in out or (v is not None and k not in ("by", "agreed", "via", "provenance", "owner", "target"))})
    return out


def still_pinned(st, op_id):
    """Is a page this op pinned, or made private while pinned, still pinned? Its receipt says where it is SENT, and
    `unpin` is another op with a receipt of its own. (`told_ops`: the ops whose receipt said so of a pin.)"""
    return any(op_id in (p.get("told_ops") or []) for p in (st.get("pins") or {}).values())


def pages_of(st, op_id):
    """The bindings of the pages this `add private` was about, as far as they are private still."""
    return [b for b in (st.get("bindings") or {}).values() if isinstance(b, dict) and b.get("private")
            and (b.get("private_op") == op_id or op_id in (b.get("private_ops") or []))]


def plainly(r, st, op_id):
    """The first line of `status`: what became of the op, in words. The receipt follows."""
    out = str(r.get("outcome", ""))
    if out.startswith(("refused", "failed")):
        what = "the page is NOT private" if is_private_op(r) else "the page is NOT pinned" if r.get("op") == "pin" else "nothing changed"
        if out == "refused:subagent":
            return f"NOT applied: {what}. A helper (subagent) cannot mark a page, neither its own nor the mind's: what it was told and said gets an index line like any other."
        why = out.partition(" ")[0]
        said = {"refused:ambiguous-key": f"{re.sub(r'[^0-9]', '', out.partition('(')[2].partition(' ')[0]) or 'Several'} turns hold a page with this very text, and Ferry does not guess. "
                                         "Take the key of another page of the turn you mean, or --grep with words that stand in it alone.",
                "failed:no-such-key": "No turn of this conversation holds that page.",
                "failed:no-match": "No finished turn has these words (a turn is finished when the next message to you comes), nor has the turn this was asked in, "
                                   "beside the command. Look at the label and ask again. (A turn in which ferry_tag.py ran is not searched: --last finds it.)"
                }.get(why, "That turn was broken off before its last reply, and only whole turns can be marked: write the page once more, in a new turn, and mark "
                           "that." if why.startswith("failed:not-closed-group") else "Ask for it again once that is gone.")
        return f"NOT applied: {what}. The reason: {why}. {said}"
    if out == "queued" and r.get("own_turn"):
        return ("waits: the words are in the turn this was asked in. That whole turn is marked when it is over, at the next message to you; "
                f"until then it is NOT {'private' if is_private_op(r) else 'pinned'}. Look again after that message.")
    if out != "applied":
        return "queued: not decided yet" + (", the page is NOT private" if is_private_op(r) else "")
    if r.get("op") in ("name", "withdraw"):
        return f"applied: {r.get('note')}"
    fp = [g for g in r.get("fp") or [] if isinstance(g, dict)]
    if r.get("op") == "unpin" and not fp and r.get("note"):
        return f"applied: {r['note']}"
    if r.get("op") not in ("pin", "unpin", "add", "rm") or not fp:
        return f"applied: {r.get('op')} {r.get('set') or r.get('tag') or ''}".rstrip()
    n = len(fp) + int(r.get("fp_more") or 0)
    size = f"applied: {n} turn{'s' if n != 1 else ''}{' (the one it was asked in)' if r.get('own_turn') else ''}, {'at least ' if r.get('fp_more') else ''}{sum(int(g.get('chars') or 0) for g in fp):,} characters"
    if r["op"] != "pin" and not is_private_op(r):
        return f"{size}, {r['op']} {r.get('tag') or ''}".rstrip()
    is_ = [w for w, yes in (("private", all(g.get("private") for g in fp)), ("pinned", r["op"] == "pin" or r.get("pinned_kept"))) if yes]
    mine = [p for p in (st.get("pins") or {}).values() if p.get("op_id") == op_id or op_id in (p.get("told_ops") or [])]
    gone = (["pinned"] if "pinned" in is_ and not mine and (r.get("groups") or r.get("pinned_kept")) else []) + (
        ["private"] if is_private_op(r) and (r.get("private_n") or r.get("pages_known")) and not pages_of(st, op_id) else [])
    return f"{size}, {' and '.join(is_)}" + (f"; no longer {' and '.join(gone)} now" if gone else "")


def still_said(ddir, r, st, op_id):
    """Is a word of these pages in an index line NOW? Looked up, not concluded: every stored prefix (proxy-state.json) is searched for
    the archive lines of the pages; the receipt only says what was meant to happen."""
    mine = pages_of(st, op_id)
    if not mine:                                          # decided by a Ferry from before 2026-12-27, about pages that were private already
        return "; which pages that were is not recorded, so whether an index line has their words cannot be said here: ask for it once more"
    ptrs = {p for b in mine for p in b.get("pointers") or []}
    left, state = 0, None

    def lines(x):
        if isinstance(x, str):
            yield from x.split("\n")
        elif isinstance(x, (list, dict)):
            for v in x.values() if isinstance(x, dict) else x:
                yield from lines(v)
    try:
        with open(os.path.join(ddir, "proxy-state.json"), encoding="utf-8") as f:
            state = json.load(f)
        left = len({ln for ln in lines(state) if ln.startswith("- [") and not ln.startswith(("- [private", "- [archived]", "- [set:")) and ln.rpartition("→ ")[2].strip() in ptrs})
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        return "; whether an index line still has their first words could not be looked up (proxy-state.json)"
    if left:
        return (f"; {left} index line{'s' if left != 1 else ''} STILL SAY their first words and go out with every request, until the next curation; "
                "`add private` once more, without --later, takes them out at your next message")
    gone = str(r.get("gist_removed_at") or "")
    if "in flight" in gone and "(done" not in gone:
        return "; a curation is running and may still write their first words down; it takes them out before it is used. Ask again after your next message"
    return "; no index line has a word of them"


def waiting_op(ddir, op_id):
    """The op as it stands in the queue, or None. Never exits: for a warning ahead of an error."""
    for sp in spool_paths(ddir):
        try:
            with open(sp, encoding="utf-8") as f:
                for line in f:
                    if op_id in line and json.loads(line).get("op_id") == op_id:
                        return json.loads(line)
        except (OSError, ValueError, AttributeError):
            continue
    return None


def status(ddir, op_id):
    try:
        st = read_store(ddir)
    except SystemExit:                             # it cannot be read: then nothing is applied either
        op, off = waiting_op(ddir, op_id), tags_off(ddir)
        if op and off:
            sys.exit(warn_off(op, off) or ST_UNREADABLE)
        raise
    rows = [r for r in read_receipts(ddir) if r.get("op_id") == op_id]
    if not rows:                                   # the sidecar ring (if the file append failed)
        rows = [r for r in st.get("receipts", []) if r.get("op_id") == op_id]
    if rows:
        r = size_only(so_far(rows), private_keys(st))
        if r.get("sent_to") and not still_pinned(st, op_id):
            r["sent_to"] = "nobody any more: what this op was about is not pinned now"
        out = str(r.get("outcome", ""))
        waits = out != "applied" and not out.startswith(("refused", "failed"))
        off = tags_off(ddir) if waits or out == "applied" and at_stake(r) else None
        if waits and off:
            code = warn_off(r, off)
            print(json.dumps(r, ensure_ascii=False))
            sys.exit(code or ST_QUEUED)
        now = ("" if not off or off[0] != "off" else f"; tags are off NOW ({off[1]}): "
               + ("curations still honour this mark" if is_private_op(r) else "it is not in effect until they are on again"))
        first = plainly(r, st, op_id)
        still = still_said(ddir, r, st, op_id) if out == "applied" and is_private_op(r) and "no longer" not in first else ""
        print(first + still + now)
        und = st.get("private_undone") or {}
        if op_id in und:
            print(f"An alarm stands until the page is private, or until you say that it need not be: `withdraw {op_id}`.")
        elif und and is_private_op(r):
            print(f"NOT private is still what these asked for: {', '.join(list(und)[-5:])} (`status` of each says why; `withdraw <op id>` if it is not needed).")
        if still:
            print(f"The words themselves went to {r.get('already_sent') or 'the provider'} with the conversation, before this mark; no mark takes that back.")
        print(json.dumps(r, ensure_ascii=False))
        if out == "applied":
            sys.exit(ST_APPLIED)
        if out.startswith(("refused", "failed")):
            sys.exit(ST_REFUSED if out.startswith("refused") else ST_FAILED)
        sys.exit(ST_QUEUED)                         # queued / pending-*: not decided yet
    for sp in spool_paths(ddir):                    # the spool, and one being decided right now
        try:
            with open(sp, encoding="utf-8") as f:
                for line in f:
                    try:
                        op = json.loads(line)
                        if op.get("op_id") == op_id:
                            off = tags_off(ddir)
                            code = warn_off(op, off) if off else 0
                            print(f"queued {op_id}: pending: waiting for a full-history request" + (" with tags on" if off and off[0] == "off" else ""))
                            sys.exit(code or ST_QUEUED)
                    except (ValueError, AttributeError):
                        continue
        except FileNotFoundError:
            pass
        except OSError as e:
            die(ST_UNREADABLE, f"COULD-NOT-LOOK: spool unreadable ({e})")
    die(ST_FAILED, f"failed: unknown op id {op_id!r} (no receipt, not in the spool)")


def quota(ddir):
    st = read_store(ddir)
    q = read_views(ddir, strict=False).get("quota") or st.get("quota") or {}
    pinned = q.get("pinned_est", 0)
    budget = q.get("pin_budget_tokens")
    total = q.get("pinned_total", pinned)
    keys = private_keys(st)
    quiet = sum(1 for p in (st.get("pins") or {}).values() if not keys.isdisjoint(p.get("keys") or []))
    # pinned counts the pins resolving in the live session's history (they spend its cap);
    # the total is every pin in the store, across sessions (pin-rollout fix 2).
    print(f"pinned {pinned:,} / cap {budget if budget is None else format(budget, ',')} (est, this session); "
          f"pinned_total {total:,} across sessions; pins {len(st.get('pins') or {})}"
          f"{f' ({quiet} private)' if quiet else ''}; "
          f"set by: {q.get('set_by') or 'not yet written by the proxy'}")
    sys.exit(0)


def set_show(ddir, name):
    """One set's per-member state (resident | withheld | archived | mapped-in), its
    pointers and synopsis: "38 of 412 mapped in". No content."""
    st = read_store(ddir)
    s = (st.get("sets") or {}).get(name)
    if s is None:
        die(ST_FAILED, f"failed: unknown set {name!r} (sets: {', '.join(sorted(st.get('sets') or {})) or 'none'})")
    counts = {"resident": 0, "withheld": 0, "archived": 0, "mapped-in": 0}
    for v in (s.get("members") or {}).values():
        counts[v] = counts.get(v, 0) + 1
    n = sum(counts.values())
    print(f"set {name}: {s.get('state')}, session {s.get('session')}, {len(s.get('groups') or {})} groups, "
          f"{counts.get('mapped-in', 0)} of {n} mapped in")
    if s.get("returned"):
        print(f"{s['returned']} group(s) BACK ON THE WIRE: their text is not the archived text any more "
              f"(receipt `returned`); `ka-thunk {name}` archives them as they are now and hides them")
    print("members " + " ".join(f"{k}={v}" for k, v in counts.items()))
    print(f"pointers {' '.join(s.get('pointers') or []) or '-'}")
    print(f"synopsis {len(s.get('synopsis') or [])} group(s), set-session {s.get('synopsis_session')}; "
          f"last ka-thunk {s.get('last_ka_thunk')}; last re-thunk {s.get('last_re_thunk')}; "
          f"restore_headroom_est {s.get('restore_headroom_est')}")
    sys.exit(0)


def sets(ddir):
    st = read_store(ddir)
    for name, s in sorted((st.get("sets") or {}).items()):
        mem = s.get("members") or {}
        mi = sum(1 for v in mem.values() if v == "mapped-in")
        print(f"set {name}: {s.get('state')} groups={len(s.get('groups') or {})} "
              f"{mi} of {len(mem)} mapped in{' (yeet)' if s.get('anon') else ''}"
              + (f"; {s['returned']} group(s) back on the wire" if s.get("returned") else ""))
    sys.exit(0)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            x = json.load(f)
        return x if isinstance(x, dict) else {}
    except (OSError, ValueError):
        return {}


def store_for_view(ddir):
    """read_store, for one who must not take "cannot look" for "no pins": exit 4 also when there is no data dir, or when tags.json
    is gone although a file beside it says that there was one."""
    if not os.path.isdir(ddir):
        die(ST_UNREADABLE, f"COULD-NOT-LOOK: no data dir {ddir}")
    try:
        names = os.listdir(ddir)
    except OSError as e:
        die(ST_UNREADABLE, f"COULD-NOT-LOOK: {ddir} unreadable ({type(e).__name__}: {e})")
    if SIDECAR_NAME not in names:
        was = next((f for f in sorted(names) if f in (RECEIPTS_NAME, PINS_NAME) or f.startswith(("tags.json.corrupt.", "tags.json.tmp."))), None)
        if was:
            die(ST_UNREADABLE, f"COULD-NOT-LOOK: tags.json is missing, but {was} says that there was one")
    return read_store(ddir)


def pin_records(ddir, st):
    """The pins as docs/PRIVATE-PINS.md §7 has them, oldest first. Reads only: the tag store, tags.pins.json (what the proxy saw on its
    last full request), status.json, whether the kill switch is there."""
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    seen = read_json(os.path.join(ddir, PINS_NAME))
    pid = seen.get("pid")
    runs = seen.get("schema") == PINS_SCHEMA and isinstance(pid, int) and pid > 0 and (
        tmpfiles.pid_alive(pid) and seen.get("proc") == tmpfiles.process_id(pid))
    states = seen.get("pins") if runs and isinstance(seen.get("pins"), dict) else {}
    every, at = None, seen.get("at")                      # one state for all of them, or None
    if runs:
        switch = seen.get("switch") or kill_switch_path([], ddir)[0]
        if os.path.exists(switch):
            every, at = "kill-switch", now
    else:
        prefs = _prefs_ferry()
        tags = prefs.get("tags")
        mine = os.path.realpath(data_dir([])) == os.path.realpath(ddir)
        if mine and prefs and not (isinstance(tags, dict) and tags.get("enabled") is True):
            every, at = "tags-off", now
        else:
            every = "unknown"
    alarm = read_json(os.path.join(ddir, "status.json"))
    moved = alarm.get("ok") is False and alarm.get("kind") == "tags-private-provider"
    quiet, out = private_keys(st), []
    for gid, p in sorted((st.get("pins") or {}).items(), key=lambda kv: kv[1].get("pinned_ts") or ""):
        private = not quiet.isdisjoint(p.get("keys") or [])
        rec = {"key": gid, "pages": len(p.get("keys") or []), "tokens_est": p.get("tokens_est"), "pinned_ts": p.get("pinned_ts"),
               "private": private, "pointer": p.get("pointer"), "sent_to": seen.get("upstream") or p.get("sent_to"),
               "sent_to_changed": bool(moved and private and p.get("sent_was")), "state": every or states.get(gid) or "unknown", "state_ts": at}
        if isinstance(p.get("name"), str) and tagnames.name_fault(p["name"]) is None:
            rec["name"] = p["name"]
        out.append(rec)
    return out


def ls(ddir, set_name=None, as_json=False):
    if set_name is not None:
        set_show(ddir, set_name)
    st = store_for_view(ddir) if as_json else read_store(ddir)
    recs = pin_records(ddir, st)
    if as_json:
        print(json.dumps({"schema": "ferry-tags-view/1", "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "pins": recs},
                         ensure_ascii=False))
        sys.exit(0)
    for x in recs:
        p = st["pins"][x["key"]]
        name = f" name=\"{x['name']}\"" if "name" in x else ""
        print(f"pinned  group={x['key']} {'private=true ' if x['private'] else ''}pages={x['pages']} est={x['tokens_est']} "
              + (f"pinned_ts={x['pinned_ts']} " if x["private"] else "") + f"pointer={x['pointer']}" + ("" if x["private"] else f" by={p.get('by')}")
              + f" state={x['state']} state_ts={x['state_ts']}{name}")
    for k, b in sorted((st.get("bindings") or {}).items()):
        tags = [t for t in b.get("tags", []) if t != "pinned"]
        if tags and not b.get("alias_of"):       # alias_of: the same page under an older Ferry's key
            print(f"tagged  page={k} tags={','.join(tags)} pointer={b.get('pointer')}")
    sys.exit(0)


def health(ddir):
    st = read_store(ddir)
    queued = 0
    for sp in spool_paths(ddir):
        try:
            with open(sp, encoding="utf-8") as f:
                queued += sum(1 for ln in f if ln.strip())
        except FileNotFoundError:
            pass
        except OSError as e:
            die(ST_UNREADABLE, f"COULD-NOT-LOOK: spool unreadable ({e})")
    print(json.dumps({"store": "absent" if not st else "readable", "schema": st.get("schema"),
                      "written": st.get("written"), "pins": len(st.get("pins") or {}),
                      "private": sum(1 for b in (st.get("bindings") or {}).values()
                                     if isinstance(b, dict) and b.get("private") and not b.get("alias_of")),
                      "queued": queued, "applied_ops": len(st.get("applied_ops") or [])}))
    sys.exit(0)


def kill_switch_path(args, ddir):
    """-> (path, source): --path P, else ~/preferences.json ferry.tags.kill_switch (an
    absolute path, as the proxy accepts it), else `<data dir>/tags-kill-switch` (this
    mind's own Ferry; the data dir resolved as the proxy does)."""
    if "--path" in args:
        i = args.index("--path")
        if i + 1 >= len(args) or not args[i + 1]:
            die(EXIT_MALFORMED, "--path needs the kill-switch file")
        return os.path.expanduser(args[i + 1]), "--path"
    ks = ((_prefs_ferry().get("tags") or {}) if isinstance(_prefs_ferry().get("tags"), dict) else {}).get("kill_switch")
    if isinstance(ks, str) and ks.strip() and os.path.isabs(os.path.expanduser(ks)):
        return os.path.expanduser(ks), "~/preferences.json ferry.tags.kill_switch"
    return os.path.join(ddir, "tags-kill-switch"), "the default, in this mind's data dir"


def kill_switch(args, ddir):
    """`kill-switch [on|off|status] [--path P]`: the tags kill switch of THIS mind's own Ferry.
    `status` (default) is a READ; `on` creates the flag file (0600); `off` removes it. Exit 0."""
    args = list(args)
    action = "status"
    if args and args[0] in ("on", "off", "status"):
        action = args.pop(0)
    path, source = kill_switch_path(args, ddir)
    if "--path" in args:
        i = args.index("--path")
        del args[i:i + 2]
    if args:
        die(EXIT_MALFORMED, f"kill-switch takes `on`, `off` or `status`, and `--path P`, not {' '.join(args)!r}")
    d = os.path.dirname(path)
    if action == "on":
        try:
            if source.startswith("the default"):
                os.makedirs(d, mode=0o700, exist_ok=True)        # this mind's own data dir
            fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
            os.close(fd)
        except OSError as e:
            die(EXIT_UNWRITABLE, f"cannot create the kill switch {path} ({e}); the directory {d} must exist")
        print(f"tags are now STOPPED for this mind (kill switch {path}); effective at the next request")
        print("  other minds' Ferries are not affected; run this once per mind to stop several")
        print("  what is private already stays private. A page marked private FROM NOW ON is not protected, pins are not on the wire, "
              "hidden sets are back on it")
        sys.exit(0)
    if action == "off":
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as e:
            die(EXIT_UNWRITABLE, f"cannot remove the kill switch {path} ({e})")
        print(f"tags are now ACTIVE for this mind (kill switch {path} removed); effective at the next request")
        sys.exit(0)
    on = os.path.exists(path)
    print(f"kill switch: {path} ({source}; /health.tags.switch_path is what the proxy checks)")
    print(f"  state: {'STOPPED: tags are off for this mind at the next request' if on else 'ACTIVE: no file, tags as configured'}")
    if not os.path.isdir(d):
        if source.startswith("the default"):
            print(f"  directory {d}: MISSING (this mind's Ferry has not started yet); `kill-switch on` creates it")
        else:
            print(f"  directory {d}: MISSING (an override pointing at a missing directory): "
                  f"`kill-switch on` fails and the switch would do nothing; create the directory or fix the path")
    print("  this is THIS mind's switch only; to stop several minds, run `kill-switch on` once per mind")
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import switch as _sw
        ferry_off = _sw.is_disabled()
        sw_cmd = f"python3 {os.path.join(os.path.dirname(os.path.abspath(__file__)), 'switch.py')} off --global"
    except Exception:
        ferry_off, sw_cmd = None, "python3 proxy/switch.py off --global"
    print(f"  to stop curation too (Ferry OFF for this user's proxy, tags included): {sw_cmd}"
          f"   [now: {'Ferry OFF' if ferry_off else 'Ferry on' if ferry_off is False else 'unknown'}]")
    sys.exit(0)


def reset(ddir, args):
    """`reset --confirm` (design §8, review F8): the operator's fresh start of a tag store the
    proxy reports missing or unreadable. Refused (exit 2) without --confirm, and while the
    store is READABLE (nothing to reset: a readable store is never discarded from here; the
    running proxy would write its own copy over it). The old file is set aside, never
    deleted; the new store is written atomically 0600; one receipt line is appended. The
    running proxy adopts the new store at its next request (an operator restore); a store
    set aside at the proxy's start (tags.json.corrupt.<ts>) needs a proxy restart."""
    if args != ["--confirm"]:
        die(EXIT_MALFORMED, "reset forgets EVERY tag binding, private ones included (their pages get gists "
                            "again at the next curation); re-run as `ferry_tag.py reset --confirm`")
    p = os.path.join(ddir, SIDECAR_NAME)
    why = None
    if not os.path.lexists(p):
        why = "missing"
    else:
        try:
            with open(p, encoding="utf-8") as f:
                st = json.load(f)
            if not isinstance(st, dict) or st.get("schema") != SCHEMA or not isinstance(st.get("ledger"), dict):
                why = f"unreadable (schema {st.get('schema') if isinstance(st, dict) else '?'!r})"
        except (OSError, ValueError) as e:
            why = f"unreadable ({type(e).__name__})"
    if why is None:
        die(EXIT_MALFORMED, "the tag store is readable: nothing to reset (rm private / unpin change bindings)")
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    for f in (VIEW_NAME, PINS_NAME):                      # rebuilt by the proxy at its next full request
        try:
            os.unlink(os.path.join(ddir, f))
        except OSError:
            pass
    aside = None
    if os.path.lexists(p):
        aside = f"{p}.reset.{ts}"
        os.replace(p, aside)
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import ferry_tags
        fresh = ferry_tags.Tags.fresh_state(None)
    except Exception:
        fresh = {"schema": SCHEMA, "written": None, "config_hash": None, "ledger": {}, "elements": {},
                 "bindings": {}, "sets": {}, "kinds": {}, "proposals": {}, "receipts": [], "applied_ops": [],
                 "open_minimal": {}, "quota": {}, "stale": {}, "next_receipt": 1, "pins": {}}
    fresh["written"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    op_id = f"reset-{ts}-{secrets.token_hex(4)}"
    fresh["reset"] = op_id                                # the running proxy forgets its private marks too, once per id
    tmp = f"{p}.reset-tmp.{os.getpid()}"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(fresh, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except OSError as e:
        die(EXIT_UNWRITABLE, f"store unwritable: {e}")
    line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "op_id": op_id, "op": "reset",
            "outcome": "applied", "by": "operator", "via": "cli",
            "why": f"fresh start declared: the tag store was {why}", "set_aside": os.path.basename(aside) if aside else None}
    try:
        fd = os.open(os.path.join(ddir, RECEIPTS_NAME), os.O_WRONLY | os.O_APPEND | os.O_CREAT
                     | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            os.write(fd, (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as e:
        print(f"ferry_tag: the store was reset but the receipt could not be written ({e})", file=sys.stderr)
    print(f"reset {op_id}: an empty tag store was written ({why} before"
          + (f"; the old file is {os.path.basename(aside)}" if aside else "")
          + "). It takes effect at the running proxy's NEXT request. A request that is in flight right now can "
            "still write the old store back over it, so check after that request: `ferry_tag.py health` must show "
            "private 0 and pins 0; if it does not, the reset was undone. If /health.tags.state still reads "
            "unreadable (a store set aside at the proxy's start), restart the proxy.")
    sys.exit(0)


def is_private_op(op):
    return op.get("op") == "add" and op.get("tag") == "private"


# ---- are tags ON in the Ferry that runs? (2026-12-27) --------------------------------------------------------------
# With tags off an op is not even read. `queued ... NOT applied yet`, exit 0, and a day later `pending`: a mind that marked a page
# private believed it, and the page's first words went into the index of the next curation and to the provider. Only the
# RUNNING proxy knows (a config it refused, a kill switch, a conversation switched off), so it is asked.

def ask_proxy(ddir):
    """-> (/health of the proxy that serves this data dir, None) or (None, why not)."""
    import http.client
    from urllib.parse import urlsplit

    def ask(port, host="127.0.0.1"):
        c = http.client.HTTPConnection(host, port, timeout=ASK_SECONDS)
        c.request("GET", "/health")
        h = json.loads(c.getresponse().read())
        return h if isinstance(h, dict) else {}

    def ours(h):
        return bool(h.get("data_dir")) and os.path.realpath(h["data_dir"]) == os.path.realpath(ddir)
    # The Ferry of THIS conversation is where Claude Code sends it; the file in the data dir names whichever was started last.
    base, mine = os.environ.get("ANTHROPIC_BASE_URL") or "", None
    if base and os.environ.get("CLAUDE_CODE_SESSION_ID"):
        try:
            u = urlsplit(base)
            mine = (u.port or (443 if u.scheme == "https" else 80), u.hostname) if u.hostname else None
        except ValueError:
            mine = None
    ports, why = [], f"{LIVE_NAME} is missing: a Ferry from before 2026-12-27 runs, or none"
    live = read_json(os.path.join(ddir, LIVE_NAME))
    if isinstance(live.get("pid"), int) and isinstance(live.get("port"), int):
        if tmpfiles.pid_alive(live["pid"]) and live.get("proc") == tmpfiles.process_id(live["pid"]):
            ports.append(live["port"])
        else:
            why = f"no Ferry runs: process {live['pid']}, the last one here, is gone"
    prefs = _prefs_ferry()
    if not ports and str(prefs.get("port") or "").isdigit() and os.path.realpath(data_dir([])) == os.path.realpath(ddir):
        ports.append(int(prefs["port"]))                  # (an older Ferry leaves no file)
    if mine and mine[1] not in ("127.0.0.1", "localhost", "::1"):
        return None, f"this conversation goes to {mine[1]}, not to a Ferry on this machine"
    if mine and mine[0] not in ports:
        try:
            h = ask(*mine)
        except (OSError, ValueError, http.client.HTTPException) as e:
            return None, f"this conversation goes to port {mine[0]}, and nothing there answers as Ferry ({type(e).__name__})"
        if not h.get("data_dir"):
            return None, f"this conversation goes to port {mine[0]}, and that is no Ferry with a data dir"
        if not ours(h):
            return None, f"this conversation is served by the Ferry on port {mine[0]}, whose data dir is {h['data_dir']}, not {ddir}: it never reads this queue"
        for port in ports:
            try:
                if ours(ask(port)):
                    h["_two"] = f"TWO Ferries run on this data dir, ports {mine[0]} (this conversation's) and {port}"
            except (OSError, ValueError, http.client.HTTPException):
                pass
        return h, None
    for port in ports:
        try:
            h = ask(port)
            if ours(h):
                return h, None
            why = f"port {port} is served by a Ferry with another data dir"
        except (OSError, ValueError, http.client.HTTPException) as e:
            why = f"Ferry on port {port} did not answer ({type(e).__name__})"
    return None, why


def tags_off(ddir):
    """-> None: on. ("off", why, what to do), ("blocked", why, what to do): on or off, this op does not reach the Ferry that would have
    to read it; or ("unknown", why, what to do)."""
    fault = spool_fault(ddir)
    if fault:
        return "blocked", f"Ferry does not read its queue: {fault[0]}", fault[1]
    h, why = ask_proxy(ddir)
    look = "`ferry-canary` says whether it runs; ask `status` again afterwards"
    if h is None:
        return ("blocked" if why.startswith("this conversation is served by") else "unknown"), why, look
    t = h.get("tags") if isinstance(h.get("tags"), dict) else {}
    state, sess = str(t.get("state") or "?"), os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    here = t.get("off_for") if isinstance(t.get("off_for"), dict) else {}
    if h.get("enabled") is False:
        return "off", "Ferry itself is switched off for this user", "/rolling-context:on --global"
    if state == "off:kill-switch":
        return "off", f"the kill switch is on, {t.get('switch_path')}", "ask whoever set it; then `ferry_tag.py kill-switch off`"
    if state == "config-error":
        return "off", f"its tags config is refused: {t.get('reason')}", 'fix that in the "ferry"."tags" block of ~/preferences.json, then bin/ferry-restart'
    if state in ("absent", "off", "scaffold"):
        return "off", "they are not enabled for this mind", 'set "ferry"."tags"."enabled" to true in ~/preferences.json, then bin/ferry-restart'
    if state != "on":
        return "off", f"state {state}{': ' + str(t['reason']) if t.get('reason') else ''}", "docs/RUNBOOK.md section 6 has the step for this state"
    if h.get("_two"):
        NOTES.append(f"note: {h['_two']}. Both write its stores. Stop the one that no conversation uses (docs/RUNBOOK.md section 6)")
    if sess in here:
        return "off", f"Ferry is off for this conversation ({here[sess]})", "/rolling-context:on"
    if here and not sess:
        return "unknown", "Ferry is off for some conversations, and this command cannot tell which one it runs in (CLAUDE_CODE_SESSION_ID is unset)", look
    return None


def at_stake(op):
    """What an op was to do, when the answer matters: (the word that is NOT true, what happens instead). Else None."""
    if is_private_op(op):
        return "PROTECTED", "the next curation writes the first words of these pages into the index, and they go out with every request"
    if op.get("op") == "pin":
        return "PINNED", "the next curation can take these pages out of your context"
    if op.get("op") in ("yeet", "ka-thunk"):
        return "HIDDEN", "these pages go out with every request, as before"
    return None


def warn_off(op, off):
    """The first lines, before anything else is said. -> the exit code."""
    (how, why, step), stake = off, at_stake(op)
    if how == "blocked":
        print(f"NOT {stake[0] if stake else 'DONE'}: {why}." + (f" As long as that is so, {stake[1]}." if stake else ""))
        print(f"What to do: {step}.")
    elif how == "off":
        print(f"NOT {stake[0] if stake else 'DONE'}: tags are off in the running Ferry ({why})."
              + (f" Until they are on again and this op is applied, {stake[1]}." if stake else " Nothing happens until they are on again."))
        print(f"What to do: {step}. The op stays in the queue.")
    elif stake:
        print(f"CANNOT TELL whether this is {stake[0].lower()}: {why}. If tags are off, {stake[1]}. Do not rely on it until `status` says applied.")
        print(f"What to do: {step}.")
    return EXIT_QUEUED if not stake else EXIT_TAGS_OFF if how in ("off", "blocked") else EXIT_NOBODY_ASKED


def queue_and_say(ddir, op, given, owner=None, session=None):
    """-> the exit code."""
    op_id, off = queue(ddir, op, owner, session), tags_off(ddir)
    code = warn_off(op, off) if off else EXIT_QUEUED
    say_queued(op_id, op, given)
    return code


def say_queued(op_id, op, given):
    """`queued` is not `applied`, and a mind that does not ask never hears of a failure: say so, with the command to ask."""
    print(f"queued {op_id}: NOT applied yet. Ferry decides it at your next message, and it can fail. In your next turn run:")
    print(f"    python3 {shlex.quote(os.path.abspath(__file__))} {f'--data {shlex.quote(given)} ' if given else ''}status {op_id}")
    if is_private_op(op):
        print('Until that says "applied", the page is NOT private.')


def main(argv):
    try:
        sys.stdout.reconfigure(errors="backslashreplace")  # a receipt can hold what this terminal cannot print
    except (AttributeError, ValueError):
        pass
    argv = list(argv)
    given = "--data" in argv
    ddir = data_dir(argv)
    given = ddir if given else None
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    verb, args = argv[0], argv[1:]
    if verb == "set":
        if len(args) < 2 or args[0] not in ("open", "close", "show"):
            die(EXIT_MALFORMED, "set open NAME | set close NAME | set show NAME")
        if args[0] == "show":
            set_show(ddir, args[1])
        verb, args = f"set-{args[0]}", args[1:]
    session = None
    if verb in OP_VERBS and "--session" in args:
        i = args.index("--session")
        if i + 1 >= len(args) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", args[i + 1]):
            die(EXIT_MALFORMED, "--session needs the id of a conversation")
        session = args[i + 1]
        del args[i:i + 2]
    if verb in ("set-open", "set-close", "ka-thunk", "re-thunk"):
        op = parse_set_op(verb, args)
        op.setdefault("via", "cli")
        code = queue_and_say(ddir, op, given, session=session)
        for n in NOTES:
            print(n)
        return code
    if verb == "withdraw":
        if len(args) != 1 or not re.fullmatch(r"op-[A-Za-z0-9-]{1,80}", args[0]):
            die(EXIT_MALFORMED, "withdraw needs the op id of ONE `add private` that failed")
        code = queue_and_say(ddir, {"op": "withdraw", "which": args[0], "via": "cli"}, given, session=session)
        for n in NOTES:
            print(n)
        return code
    if verb == "name":
        op = parse_name(args)
        op.setdefault("via", "cli")
        code = queue_and_say(ddir, op, given, session=session)
        for n in NOTES:
            print(n)
        if not op.get("clear"):
            print("This name is visible to anyone who can read your Observatory; Ferry does not hide it, also for a private page.")
        return code
    if verb in OP_VERBS:
        owner = None
        if "--owner" in args:
            i = args.index("--owner")
            if i + 1 >= len(args) or not args[i + 1]:
                die(EXIT_MALFORMED, "--owner needs an owner key (tags.view.json `views`)")
            owner = args[i + 1]
            del args[i:i + 2]
        op = parse_op(verb, args)
        op.setdefault("via", "cli")
        code = queue_and_say(ddir, op, given, owner, session)
        for n in NOTES:
            print(n)
        return code
    if verb == "status":
        if len(args) != 1:
            die(EXIT_MALFORMED, "status needs exactly one op_id")
        status(ddir, args[0])
    if verb == "receipts":
        n = int(args[0]) if args and args[0].isdigit() else 20
        keys = private_keys(read_store(ddir))
        for r in read_receipts(ddir)[-n:]:
            print(json.dumps(size_only(r, keys), ensure_ascii=False))
        return 0
    if verb == "quota":
        quota(ddir)
    if verb == "ls":
        ls(ddir, args[1] if len(args) >= 2 and args[0] == "--set" else None, "--json" in args)
    if verb == "sets":
        sets(ddir)
    if verb == "health":
        health(ddir)
    if verb == "reset":
        reset(ddir, args)
    if verb == "kill-switch":
        kill_switch(args, ddir)
    die(EXIT_MALFORMED, f"unknown verb {verb!r} (ops: {', '.join(OP_VERBS)}; reads: {', '.join(READS)}; "
                        f"operator: {', '.join(ADMIN)})")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
