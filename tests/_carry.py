"""Claude Code's instruction-file blocks as data, for the carry suites (shapes measured from
2.1.285 and 2.1.353, synthetic text), over REAL files in a temp project directory; and the
transcript lines Claude Code writes beside them."""
import json
import os
import re
import uuid
from pathlib import Path

FULL = ("Codebase and user instructions are shown below. Be sure to adhere to these instructions. IMPORTANT: "
        "These instructions OVERRIDE any default behavior and you MUST follow them exactly as written.")
AGAIN = ("Instruction files were re-read when this session started; these differ from their earlier copies — "
         "each replaces its earlier copy, and the instructions preamble above still applies:")
REMOVED = "Instruction files were re-read when this session started."
LABELS = {"Project": "project instructions, checked into the codebase", "Local": "user's private project instructions, not checked in",
          "User": "user's private global instructions for all projects", "AutoMem": "user's auto-memory, persists across conversations"}
CONFIG = {"dir": None}                    # the user's config dir, where a suite has one: its files are of another kind


def kind(path):
    """The `type` Claude Code gives a file in its record; its label on the wire goes by it."""
    folder, name = os.path.split(str(path))
    if CONFIG["dir"] and (os.path.realpath(folder) + os.sep).startswith(os.path.join(str(CONFIG["dir"]), "rules") + os.sep) or (
            CONFIG["dir"] and name == "CLAUDE.md" and os.path.realpath(folder) == str(CONFIG["dir"])):
        return "User"
    return {"MEMORY.md": "AutoMem", "CLAUDE.local.md": "Local"}.get(name, "Project")


def rem(text, end=""):
    return {"type": "text", "text": f"<system-reminder>\n{text}\n</system-reminder>{end}"}


def heading(path):
    return f"Contents of {path} ({LABELS[kind(path)]}):"


def block(*files, opening=FULL, gone=()):
    """files: (path, text as rendered)."""
    return rem(opening + "".join(f"\n\n{heading(p)}\n\n{t}" for p, t in files)
               + "".join(f"\n\nInstructions no longer present: {p}" for p in gone))


def memory(path, text, again=False):
    """2.1.353's own block for MEMORY.md."""
    return rem("Auto-memory is shown below.\n\n" + ("This replaces any earlier copy of the file.\n" if again else "")
               + heading(path) + "\n\nEach line's leading \"> \" was added here: leave it out of edits to the file.\n\n"
               + "\n".join("> " + re.sub(r"^(?:> )+", "", ln) for ln in text.split("\n")), end="\n" if again else "")


def said(*blocks, words="words"):
    return {"role": "user", "content": [*blocks, {"type": "text", "text": words}]}


def folded(*blocks, result="done", words="go on", use="toolu_fold"):
    """What an agent gets that is resumed behind a tool result: Claude Code's blocks are folded into it, behind a string, or as texts of a list."""
    texts = [b["text"].strip() for b in blocks]
    content = "\n\n".join([result, *texts]) if isinstance(result, str) else [*result, *({"type": "text", "text": t} for t in texts)]
    return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use, "content": content}, {"type": "text", "text": words}]}


def asst(text="ok"):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


class Transcript:
    """The file of one session, or of one agent of it, as Claude Code writes it: every line names its parent. record(): its own
    line about instruction files; the first is the full set, later ones say `changed`, unless told otherwise."""
    clock = 0

    def __init__(self, config_dir, folder="-work-proj", sid=None, agent=None, cwd=None):
        self.sid, self.agent, self.cwd = sid or str(uuid.uuid4()), agent, cwd
        top = Path(config_dir) / "projects" / folder
        self.path = top / self.sid / "subagents" / f"agent-{agent}.jsonl" if agent else top / f"{self.sid}.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.last, self.records = None, 0         # uuid of the line the next one goes on from

    def write(self, *lines, end="\n"):
        with open(self.path, "a", encoding="utf-8") as f:
            f.write("\n".join(x if isinstance(x, str) else json.dumps(x, separators=(",", ":"), ensure_ascii=False) for x in lines) + end)
        return self

    @classmethod
    def when(cls):
        cls.clock += 1
        return f"2026-12-25T{cls.clock // 3600:02}:{cls.clock // 60 % 60:02}:{cls.clock % 60:02}.000Z"

    def line(self, kind="user", **more):
        d = {"parentUuid": self.last, "isSidechain": bool(self.agent), "type": kind, "uuid": str(uuid.uuid4()), **more, "timestamp": self.when(),
             "sessionId": self.sid, "version": "2.1.353", **({"cwd": self.cwd} if self.cwd else {})}
        self.last = d["uuid"]
        return d

    def start(self):
        """What stands at the head of a session, with or without records of instruction files."""
        return self.write(self.line(message={"role": "user", "content": "hello"}),
                          self.line("attachment", attachment={"type": "environment", "snapshot": {"workingDirectory": "/"}}))

    def of(self, *files, gone=(), full=None, rendered=None):
        full = not self.records and not gone if full is None else full
        self.records += 1
        blocks = rendered if rendered is not None else [block(*files, opening=FULL if full else AGAIN if files else REMOVED, gone=gone)["text"]]
        return self.line("attachment", attachment={
            "type": "instructions", "files": [{"path": p, "type": kind(p), "content": t} for p, t in files], **({"removed": list(gone)} if gone else {}),
            **({} if full else {"changed": True, "reason": "session_start"})}, rendered=[{"content": blocks[0]}] if len(blocks) == 1 else [
                {"content": [{"type": "text", "text": b} for b in blocks]}])

    def record(self, *files, **kw):
        return self.write(self.of(*files, **kw))


class Project:
    """A directory with instruction files. write() -> (path, text) as Claude Code would show it."""

    def __init__(self, folder):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)

    def write(self, name, text):
        p = Path(name) if Path(name).is_absolute() else self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")
        return str(p), text

    def remove(self, name):
        (self.dir / name).unlink()
        return str(self.dir / name)

    def env(self):
        return rem("# Environment\nYou have been invoked in the following environment: \n"
                   f" - Primary working directory: {self.dir}\n - Platform: linux")
