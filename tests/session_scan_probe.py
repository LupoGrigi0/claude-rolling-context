#!/usr/bin/env python3
"""Unit cases for server._session_disabled, run out-of-process by test_toggle.py.

Importing server.py resolves the upstream endpoint at module level, so this
runs as its own process under a fake HOME rather than inside the test runner.
Prints one JSON object: {"cases": [[name, ok], ...]}.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "proxy"))

import server  # noqa: E402
import switch  # noqa: E402

import os as _os_log_guard
# Keep the suite OUT of the production debug log: importing server.py
# installs a FileHandler on ~/.claude/rolling-context-debug.log, so every
# test run appended THRASH WARNINGS to the file a real incident is
# diagnosed from. Six of them were sitting above a genuine strike.
_os_log_guard.environ.setdefault("ROLLING_CONTEXT_LOG", __import__("_testlog").private_log())

OFF = switch.MARKER_OFF
ON = switch.MARKER_ON


def stdout_block(marker):
    return f"<local-command-stdout>{marker}\nrolling-context is now set.</local-command-stdout>"


def user(text):
    return {"role": "user", "content": text}


def blocks(*texts):
    return {"role": "user",
            "content": [{"type": "text", "text": t} for t in texts]}


CASES = [
    ("no marker anywhere -> None (follow machine setting)",
     [user("hello"), user("world")], None),

    ("off marker in command output -> True",
     [user("hello"), user(stdout_block(OFF))], True),

    ("on marker in command output -> False",
     [user(stdout_block(ON))], False),

    ("newest marker wins: off then on -> False",
     [user(stdout_block(OFF)), user("work"), user(stdout_block(ON))], False),

    ("newest marker wins: on then off -> True",
     [user(stdout_block(ON)), user("work"), user(stdout_block(OFF))], True),

    ("two markers in ONE message: last one wins",
     [user(stdout_block(ON) + "\n" + stdout_block(OFF))], True),

    ("found inside list-shaped content blocks",
     [blocks("chatter", stdout_block(OFF))], True),

    # INVERTED 2026-12-25 (Hark): a marker inside a tool_result is something a
    # tool PRINTED (a subagent reading Ferry's own tests), not a slash command.
    # Counting it switched a whole session off for 9 hours.
    ("IGNORED inside a nested tool_result content list",
     [{"role": "user", "content": [
         {"type": "tool_result", "content": [
             {"type": "text", "text": stdout_block(OFF)}]}]}], None),
    ("IGNORED inside a tool_result with string content",
     [{"role": "user", "content": [
         {"type": "tool_result", "content": stdout_block(OFF)}]}], None),

    # The false-positive guard. Reading or grepping the plugin's own source in
    # a conversation puts the literal marker in a tool result, which is a
    # user-role message. It must NOT toggle anything.
    ("bare marker outside a command block is IGNORED (Read of switch.py)",
     [user(f'MARKER_OFF = "{OFF}"  # source code in a tool result')], None),

    ("marker discussed in prose is IGNORED",
     [user(f"why does {OFF} not work?")], None),

    ("bare marker after a real one does not override it",
     [user(stdout_block(ON)), user(f"here is the source: {OFF}")], False),

    ("unterminated command block is IGNORED",
     [user(f"<local-command-stdout>{OFF}")], None),

    ("non-text content is skipped safely",
     [{"role": "user", "content": [{"type": "image", "source": {"data": "x"}}]},
      user(stdout_block(OFF))], True),

    ("empty history -> None", [], None),
]


def main():
    results = []
    for name, messages, want in CASES:
        try:
            got = server._session_disabled(messages)
            ok = got is want
        except Exception as e:  # a crash here would take the proxy down
            ok = False
            name += f" [raised {type(e).__name__}: {e}]"
        results.append([name, ok])

    # The marker must survive hashing untouched in one direction and be
    # invisible in the other: <local-command-stdout> is stripped for hashing,
    # so toggling must not invalidate compressions computed before it.
    plain = user("some real conversation turn")
    tagged = user("some real conversation turn" + stdout_block(OFF))
    results.append(["toggling does not change a message's hash",
                    server._hash_message(plain) == server._hash_message(tagged)])

    print(json.dumps({"cases": results}))


if __name__ == "__main__":
    main()
