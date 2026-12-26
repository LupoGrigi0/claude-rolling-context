"""The temp files a proxy killed in the middle of a write left behind (2026-12-25).

Every store is written as `<name>.tmp.<pid>` (proxy-state.json, and the carry's until e87ac05: `<name>.tmp.<pid>.<thread>`) and renamed. A plain stop is
a kill too (SIGTERM is not caught), so a file can stay: a copy of the store, private page keys and gists included.
server.py calls sweep() once at its start, before it writes anything itself.
"""
import json
import os
import re

STORES = ("tags.json", "tags.view.json", "tags.pins.json", "proxy-state.json", "carry-heads.json")
_TMP = re.compile(r"(tags\.json|tags\.view\.json|tags\.pins\.json|proxy-state\.json|carry-(?:heads|verified|transcripts)\.json)\.tmp\.([0-9]+)(?:\.[0-9]+)?")


def pid_alive(pid):
    """Is a process with this pid running? On any doubt: yes."""
    if os.name == "nt":                                   # os.kill(pid, 0) SENDS Ctrl-C there
        try:
            import ctypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.restype = ctypes.c_void_p
            h = k.OpenProcess(0x1000, False, pid)         # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return ctypes.get_last_error() != 87      # ERROR_INVALID_PARAMETER: no such process
            code = ctypes.c_ulong()
            ok = k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
            k.CloseHandle(ctypes.c_void_p(h))
            return not ok or code.value == 259            # STILL_ACTIVE
        except Exception:
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, OverflowError):
        pass
    return True


def process_id(pid):
    """What tells this process from a later one with the same pid: the boot and its start time. "" where that is not to be had."""
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as f:
            boot = f.read().strip()
        with open(f"/proc/{int(pid)}/stat", encoding="utf-8", errors="replace") as f:
            return f"{boot}:{f.read().rpartition(')')[2].split()[19]}"
    except (OSError, ValueError, IndexError):
        return ""


def _tag_store_reads(data_dir):
    try:
        with open(os.path.join(data_dir, "tags.json"), encoding="utf-8") as f:
            st = json.load(f)
        return isinstance(st, dict) and str(st.get("schema", "")).startswith("ferry-tags/")
    except Exception:
        return False


def sweep(data_dir, log=None):
    """Remove the temp files of processes that are gone. Another live process's is its write in progress and stays. Our
    own pid's is an earlier process's: this one has written nothing yet. The tag store's go only while tags.json
    itself reads: without it such a file is the evidence that a store existed (ferry_tags.store_evidence), and
    privacy fails closed on it. -> how many were removed. Never raises."""
    n = 0
    try:
        found = [(f, m) for f in os.listdir(data_dir) for m in [_TMP.fullmatch(f)] if m]
        tags_ok = _tag_store_reads(data_dir) if any(m.group(1).startswith("tags.") for _f, m in found) else False
        for f, m in found:
            pid = int(m.group(2))
            if (m.group(1).startswith("tags.") and not tags_ok) or (pid != os.getpid() and pid_alive(pid)):
                continue
            try:
                os.unlink(os.path.join(data_dir, f))
                n += 1
            except OSError as e:
                if log:
                    log.warning(f"[FERRY] stale {f} could not be removed: {e}")
    except OSError:
        pass                                              # no data dir yet
    except Exception as e:
        if log:
            log.warning(f"[FERRY] stale temp files not looked for: {type(e).__name__}")
    if n and log:
        log.info(f"[FERRY] {n} temp file(s) of a proxy that died while writing removed")
    return n
