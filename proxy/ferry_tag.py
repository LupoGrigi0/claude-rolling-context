#!/usr/bin/env python3
"""ferry_tag.py -- the mind's ONE way to issue a tag op (ferry-tags design v1 §3.7, §10).

Run it from the Bash tool, as the mind's own user. It APPENDS one JSON line per op
to $FERRY_DATA/tags.ops.jsonl (0600, O_APPEND, flock, fsync) and prints

    queued <op_id>: applies at your next full-history request; ferry_tag.py status <op_id> to confirm

THE CLI DECIDES NOTHING. A budget refusal, an unknown name or a --grep with no hit
is the proxy's call when it consumes the spool at the next full-history request.
The CLI never writes tags.json and never writes the receipts: the proxy is the
only writer of both -- with ONE exception, the operator's `reset --confirm` below.

    ferry_tag.py pin <selector> | unpin <selector>      a pin is a tag + a cap (§6.4)
    ferry_tag.py add TAG <selector> | rm TAG <selector>  a tag is a set (D-15); kind groups skipped
    ferry_tag.py add private <selector> [--now]          no gist anywhere; late private: the gist
                                                         leaves at the next curation, or (--now) at
                                                         the next request (§6.6). Refuses nothing;
                                                         a pin on those pages is released
    ferry_tag.py add priority <selector>                retained after the ack within its budget (§6.3)
    ferry_tag.py add synopsis-of:NAME <selector>        the mind's own synopsis page: a member, auto-pinned
    ferry_tag.py yeet <selector>                        archive now, withhold from the wire (§6.1)
    ferry_tag.py set open NAME | set close NAME | set show NAME
    ferry_tag.py ka-thunk NAME                          capacity-guarded: refused if it could not come back
                                                        (a pinned member always stays resident: pinned
                                                         beats the set, so there is no --except pinned)
    ferry_tag.py re-thunk NAME [--budget Nk]            in place, or mapped in after the ack, newest first
    ferry_tag.py status <op_id> | receipts [N] | quota | ls [--set NAME] | sets | health
    ferry_tag.py reset --confirm      OPERATOR: declare a fresh start of the tag store (design §8),
                                      only while tags.json is missing or unreadable (the
                                      `tags-store` alarm). Every binding, private ones included,
                                      is forgotten: the old file (if any) is set aside as
                                      tags.json.reset.<ts>, an empty store is written (0600) and
                                      one `reset` receipt appended. Without --confirm: exit 2.
      selector   := --ord A[-B] | --last N | --grep TEXT | --line N | --set NAME | --from-find R-ID
                    (--last N: the last N COMPLETED turns before the current one, from the
                     history Ferry last recorded: the turn running this command is never
                     counted, nor a turn whose only tool calls were ferry_tag.py, nor one
                     already withheld; stamped like --ord, so a moved history fails closed)
      provenance := [--proposed-by NAME] [--agreed-with NAME] [--via cli|chat|hacs:<id>]
      --data DIR overrides $FERRY_DATA (else ~/ferry-data, as the proxy resolves it)

Exit codes, two tables because the transport is asynchronous (§10):
  an op command   0 queued, 2 malformed (a selector the CLI can see is wrong:
                  --seq, an open range `--ord 12-`, a set name with `/`), 4 spool unwritable
  status <op_id>  0 applied, 1 still queued, 2 failed, 3 refused, 4 tag store unreadable
                  (COULD-NOT-LOOK, never a silent 0)
  the reads       0 read, 4 store unreadable

Provenance is DECLARED, never verified: `--proposed-by lupo --via hacs:<id>` is what
the mind says happened, recorded as `declared:` in the receipt.

--ord counts pages of the history Ferry last recorded (tags.json `view`, the last
full-history request): the op is stamped with that history's page count and the
page keys at the range's ends, and the proxy fails it (failed:history-changed)
rather than apply it to a history that no longer carries those pages there (a
/compact rewrite, say). Every applied receipt lists the groups it landed on
(`fp`: page key, role, pages, chars). --grep is resolved by content and needs no stamp.

Stage 2a shipped pin / unpin / add / rm; stage 2b `add private` / `rm private` (a pin
of a private page is refused: status 3); stage 3 adds yeet, the named sets (set open /
close, ka-thunk, re-thunk), priority, the synopsis and the --last and --set selectors.
--line and --from-find are queued and then failed by the proxy
(`failed:unsupported-selector`) until the Observatory's line map and find exist.
stdlib only.
"""
import json
import os
import re
import secrets
import stat
import sys
import time

SCHEMA = "ferry-tags/1"                 # proxy/ferry_tags.SCHEMA (tests assert they agree)
SPOOL_NAME = "tags.ops.jsonl"
CONSUMING_SUFFIX = ".consuming"         # the proxy renames the spool to this while deciding it
RECEIPTS_NAME = "tags.receipts.jsonl"
SIDECAR_NAME = "tags.json"
OP_VERBS = ("pin", "unpin", "add", "rm", "yeet", "set-open", "set-close", "ka-thunk", "re-thunk")
READS = ("status", "receipts", "quota", "ls", "health", "sets", "set show")
SELECTORS = {"--ord": "ord", "--last": "last", "--grep": "grep", "--line": "line", "--set": "set",
             "--from-find": "from_find"}
ADMIN = ("reset",)
BUDGET_RE = re.compile(r"^[1-9][0-9]*[kKmM]?$")
PROVENANCE = {"--proposed-by": "proposed_by", "--agreed-with": "agreed_with", "--via": "via"}
ORD_RE = re.compile(r"^[1-9][0-9]*(-[1-9][0-9]*)?$")
TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._@+-]{0,127}$")
EXIT_QUEUED, EXIT_MALFORMED, EXIT_UNWRITABLE = 0, 2, 4
ST_APPLIED, ST_QUEUED, ST_FAILED, ST_REFUSED, ST_UNREADABLE = 0, 1, 2, 3, 4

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
    return os.environ.get("FERRY_DATA") or os.path.join(os.path.expanduser("~"), "ferry-data")


def die(code, msg):
    print(f"ferry_tag: {msg}", file=sys.stderr if code else sys.stdout)
    sys.exit(code)


# -- op commands ---------------------------------------------------------------------
def parse_op(verb, args):
    """-> the spool line (without op_id/ts), or exit 2. Visible malformations only."""
    op = {"op": verb}
    if verb in ("add", "rm"):
        if not args or args[0].startswith("--"):
            die(EXIT_MALFORMED, f"{verb} needs a TAG before the selector")
        tag = args.pop(0)
        if "/" in tag or not TAG_RE.match(tag):
            die(EXIT_MALFORMED, f"malformed tag name {tag!r}")
        op["tag"] = tag
    sel = {}
    while args:
        a = args.pop(0)
        if a in SELECTORS:
            if not args:
                die(EXIT_MALFORMED, f"{a} needs a value")
            v = args.pop(0)
            sel[SELECTORS[a]] = v
        elif a == "--now":
            # Late private (design §6.6, §10): the gist leaves the stored prefix at the next
            # request instead of the next curation. Only `add private` takes it.
            if verb != "add" or op.get("tag") != "private":
                die(EXIT_MALFORMED, "--now applies to `add private <selector>` only")
            op["now"] = True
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


def stamp_ord(ddir, op):
    """An --ord op is stamped with the history it was counted in (review M4): the
    proxy's recorded view (tags.json `view`: the last full-history request's page
    keys) gives the page count and the page keys at the range's start and end. At
    consume the proxy applies the op only if that history still carries those pages
    at those positions; otherwise failed:history-changed, nothing applied. Exit 2
    when there is no view yet or the range runs past it (visible here)."""
    sel = op.get("selector") or {}
    if "last" in sel and "expect" not in op:
        v = read_store(ddir).get("view") or {}
        keys = v.get("keys") if isinstance(v.get("keys"), list) else None
        if not keys:
            die(EXIT_MALFORMED, "--last counts turns of a history Ferry has not recorded yet "
                                "(no full-history request since this store was made); use --grep, or retry after one")
        op["expect"] = {"n": len(keys), "key": keys[0], "end_key": keys[-1]}
        return op
    if "ord" not in sel or "expect" in op:
        return op
    v = read_store(ddir).get("view") or {}
    keys = v.get("keys") if isinstance(v.get("keys"), list) else None
    if not keys:
        die(EXIT_MALFORMED, "--ord counts pages of a history Ferry has not recorded yet "
                            "(no full-history request since this store was made); use --grep, or retry after one")
    a, _, b = str(sel["ord"]).partition("-")
    a, b = int(a), int(b or a)
    if b > len(keys):
        die(EXIT_MALFORMED, f"--ord {sel['ord']} runs past the last recorded history ({len(keys)} pages)")
    op["expect"] = {"n": len(keys), "key": keys[a - 1], "end_key": keys[b - 1]}
    return op


def queue(ddir, op):
    """Append one line to the spool: O_APPEND + flock + fsync, 0600. -> op_id."""
    if not os.path.isdir(ddir):
        die(EXIT_UNWRITABLE, f"spool unwritable: no data dir {ddir} (is Ferry installed for this mind?)")
    op = stamp_ord(ddir, op)
    op_id = f"op-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{secrets.token_hex(4)}"
    line = dict(op_id=op_id, ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **op)
    path = os.path.join(ddir, SPOOL_NAME)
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
        os.write(fd, (json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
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


def spool_paths(ddir):
    sp = os.path.join(ddir, SPOOL_NAME)
    return [sp + CONSUMING_SUFFIX, sp]


def status(ddir, op_id):
    st = read_store(ddir)
    rows = [r for r in read_receipts(ddir) if r.get("op_id") == op_id]
    if not rows:                                   # the sidecar ring (if the file append failed)
        rows = [r for r in st.get("receipts", []) if r.get("op_id") == op_id]
    if rows:
        r = rows[-1]
        out = str(r.get("outcome", ""))
        print(json.dumps(r, ensure_ascii=False))
        if out == "applied":
            sys.exit(ST_APPLIED)
        if out.startswith("refused"):
            sys.exit(ST_REFUSED)
        if out.startswith("failed"):
            sys.exit(ST_FAILED)
        sys.exit(ST_QUEUED)                         # queued / pending-*: not decided yet
    for sp in spool_paths(ddir):                    # the spool, and one being decided right now
        try:
            with open(sp, encoding="utf-8") as f:
                for line in f:
                    try:
                        if json.loads(line).get("op_id") == op_id:
                            print(f"queued {op_id}: pending: waiting for a full-history request")
                            sys.exit(ST_QUEUED)
                    except (ValueError, AttributeError):
                        continue
        except FileNotFoundError:
            pass
        except OSError as e:
            die(ST_UNREADABLE, f"COULD-NOT-LOOK: spool unreadable ({e})")
    die(ST_FAILED, f"failed: unknown op id {op_id!r} (no receipt, not in the spool)")


def quota(ddir):
    st = read_store(ddir)
    q = st.get("quota") or {}
    pinned = q.get("pinned_est", 0)
    budget = q.get("pin_budget_tokens")
    print(f"pinned {pinned:,} / cap {budget if budget is None else format(budget, ',')} (est); "
          f"pins {len(st.get('pins') or {})}; set by: {q.get('set_by') or 'not yet written by the proxy'}")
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
              f"{mi} of {len(mem)} mapped in{' (yeet)' if s.get('anon') else ''}")
    sys.exit(0)


def ls(ddir, set_name=None):
    if set_name is not None:
        set_show(ddir, set_name)
    st = read_store(ddir)
    for gid, p in sorted((st.get("pins") or {}).items(), key=lambda kv: kv[1].get("pinned_ts") or ""):
        print(f"pinned  group={gid} pages={len(p.get('keys', []))} est={p.get('tokens_est')} "
              f"pointer={p.get('pointer')} by={p.get('by')}")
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
    op_id = f"reset-{ts}-{secrets.token_hex(4)}"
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
          + "). The running proxy adopts it at its next request; if /health.tags.state still reads "
            "unreadable (a store set aside at the proxy's start), restart the proxy.")
    sys.exit(0)


def main(argv):
    argv = list(argv)
    ddir = data_dir(argv)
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
    if verb in ("set-open", "set-close", "ka-thunk", "re-thunk"):
        op = parse_set_op(verb, args)
        op.setdefault("via", "cli")
        op_id = queue(ddir, op)
        print(f"queued {op_id}: applies at your next full-history request; ferry_tag.py status {op_id} to confirm")
        return EXIT_QUEUED
    if verb in OP_VERBS:
        op = parse_op(verb, args)
        op.setdefault("via", "cli")
        op_id = queue(ddir, op)
        print(f"queued {op_id}: applies at your next full-history request; ferry_tag.py status {op_id} to confirm")
        return EXIT_QUEUED
    if verb == "status":
        if len(args) != 1:
            die(EXIT_MALFORMED, "status needs exactly one op_id")
        status(ddir, args[0])
    if verb == "receipts":
        n = int(args[0]) if args and args[0].isdigit() else 20
        read_store(ddir)
        for r in read_receipts(ddir)[-n:]:
            print(json.dumps(r, ensure_ascii=False))
        return 0
    if verb == "quota":
        quota(ddir)
    if verb == "ls":
        ls(ddir, args[1] if len(args) >= 2 and args[0] == "--set" else None)
    if verb == "sets":
        sets(ddir)
    if verb == "health":
        health(ddir)
    if verb == "reset":
        reset(ddir, args)
    die(EXIT_MALFORMED, f"unknown verb {verb!r} (ops: {', '.join(OP_VERBS)}; reads: {', '.join(READS)}; "
                        f"operator: {', '.join(ADMIN)})")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
