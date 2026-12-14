#!/usr/bin/env python3
"""First Grok slice: one streamed text turn, and the failure beside it.

Two live cases against a mock that only speaks /v1/responses:

  1. FERRY_BACKEND unset. Stock Ferry forwards /v1/messages. The mock
     answers 404 and records the path. That 404 is the known failure.
  2. FERRY_BACKEND=grok. The same turn is rewritten to /v1/responses and
     the Responses SSE comes back as Anthropic events.

An image turn is refused with 501 and never reaches the mock.

The Grok bearer comes from a temp auth file this test writes. The client's
own Authorization is a decoy and must not reach the mock. Nothing here
reads ~/.grok/auth.json.

Run: python3 tests/test_grok_stream.py
"""
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROXY = os.path.join(HERE, "..", "proxy")
MOCK = os.path.join(HERE, "grok_responses_mock.py")

passed = 0
failed = []


def check(name, cond, detail=None):
    global passed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed.append(name)
        print(f"  FAIL  {name}" + (f" — {detail}" if detail else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_port(port, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), 0.3).close()
            return True
        except OSError:
            time.sleep(0.05)
    return False


def text_turn():
    return {
        "model": "grok-4.7",
        "max_tokens": 64,
        "stream": True,
        "system": [{
            "type": "text",
            "text": "be brief",
            "cache_control": {"type": "ephemeral"},
        }],
        "messages": [{
            "role": "user",
            "content": [{
                "type": "text",
                "text": "say hello",
                "cache_control": {"type": "ephemeral"},
            }],
        }],
    }


def post(port, payload, path="/v1/messages"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    raw = json.dumps(payload).encode()
    conn.request("POST", path, body=raw, headers={
        "content-type": "application/json",
        "authorization": "Bearer probe-token",
    })
    resp = conn.getresponse()
    body = resp.read()
    status = resp.status
    conn.close()
    return status, body


def read_log(path):
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def sse_text(body: bytes) -> str:
    out = []
    for line in body.decode("utf-8", errors="replace").split("\n"):
        if not line.startswith("data: "):
            continue
        try:
            data = json.loads(line[6:])
        except json.JSONDecodeError:
            continue
        delta = (data.get("delta") or {}) if isinstance(data.get("delta"), dict) else {}
        if data.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
            out.append(delta.get("text") or "")
    return "".join(out)


FILE_TOKEN = "grok-access-from-file"


def write_auth(root):
    """Issuer-keyed shape, with a refresh token that must never be forwarded."""
    path = os.path.join(root, "auth.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({
            "https://auth.x.ai::test-client": {
                "key": FILE_TOKEN,
                "refresh_token": "refresh-must-not-leak",
                "expires_at": "2099-01-01T00:00:00Z",
            }
        }, f)
    return path


def start_pair(root, backend):
    home = os.path.join(root, "home")
    os.makedirs(os.path.join(home, ".claude"), exist_ok=True)
    log = os.path.join(root, "mock.jsonl")
    mock_port, proxy_port = free_port(), free_port()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ROLLING_CONTEXT_", "FERRY_", "ANTHROPIC_"))
           and k != "CLAUDE_CONFIG_DIR"}
    env.update(
        HOME=home,
        USERPROFILE=home,
        ROLLING_CONTEXT_PORT=str(proxy_port),
        ROLLING_CONTEXT_UPSTREAM=f"http://127.0.0.1:{mock_port}",
        ROLLING_CONTEXT_DISABLE="1",
        ROLLING_CONTEXT_LOG=os.path.join(root, "debug.log"),
    )
    if backend:
        env["FERRY_BACKEND"] = backend
        env["FERRY_GROK_CLIENT_VERSION"] = "1.0.112"
        env["FERRY_GROK_AUTH_FILE"] = write_auth(root)
    mock = subprocess.Popen([sys.executable, MOCK, str(mock_port), log],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proxy = subprocess.Popen([sys.executable, "server.py"], cwd=PROXY, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return mock, proxy, mock_port, proxy_port, log


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(5)


print("unit: access token")
sys.path.insert(0, PROXY)
import grok_backend  # noqa: E402
auth_dir = tempfile.mkdtemp(prefix="ferry-grok-auth-")
os.environ["FERRY_GROK_AUTH_FILE"] = os.path.join(auth_dir, "missing.json")
try:
    grok_backend.access_token()
    check("a missing auth file is refused", False)
except grok_backend.NotThisSlice as exc:
    check("a missing auth file is refused", "cannot read" in str(exc), exc)
expired = os.path.join(auth_dir, "expired.json")
with open(expired, "w", encoding="utf-8") as f:
    json.dump({"key": "stale", "expires_at": "2020-01-01T00:00:00Z"}, f)
os.environ["FERRY_GROK_AUTH_FILE"] = expired
try:
    grok_backend.access_token()
    check("an expired token is refused and not returned", False)
except grok_backend.NotThisSlice as exc:
    check("an expired token is refused and not returned",
          "expired" in str(exc) and "stale" not in str(exc), exc)
os.environ.pop("FERRY_GROK_AUTH_FILE", None)
shutil.rmtree(auth_dir, ignore_errors=True)

print("\nunit: prepare_turn")

body, path = grok_backend.prepare_turn(text_turn())
req = json.loads(body)
check("path is /v1/responses", path == "/v1/responses", path)
check("model is copied", req["model"] == "grok-4.7")
check("instructions are the system text", req["instructions"] == "be brief")
check("user text is the input", req["input"] == [{"role": "user", "content": "say hello"}])
check("max_tokens became max_output_tokens", req["max_output_tokens"] == 64)
check("cache_control is not in the body", "cache_control" not in body.decode())

tool_turn = text_turn()
tool_turn["tools"] = [{
    "name": "ping",
    "description": "Return pong.",
    "input_schema": {"type": "object", "properties": {"n": {"type": "integer"}}},
    "cache_control": {"type": "ephemeral"},
}]
tool_turn["tool_choice"] = {"type": "tool", "name": "ping"}
tool_turn["messages"] = [
    {"role": "user", "content": "call ping"},
    {"role": "assistant", "content": [
        {"type": "text", "text": "calling"},
        {"type": "tool_use", "id": "call-mock-1", "name": "ping", "input": {"n": 1}},
    ]},
    {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "call-mock-1", "content": "pong-from-tool"},
    ]},
]
body, path = grok_backend.prepare_turn(tool_turn)
req = json.loads(body)
check("tool round-trip path is still /v1/responses", path == "/v1/responses")
check("tool schema became a function",
      req["tools"] == [{
          "type": "function",
          "name": "ping",
          "parameters": {"type": "object", "properties": {"n": {"type": "integer"}}},
          "description": "Return pong.",
      }], req.get("tools"))
check("tool_choice names the function",
      req["tool_choice"] == {"type": "function", "name": "ping"}, req.get("tool_choice"))
check("history is user text, assistant text, function_call, function_call_output",
      req["input"] == [
          {"role": "user", "content": "call ping"},
          {"role": "assistant", "content": "calling"},
          {"type": "function_call", "call_id": "call-mock-1", "name": "ping", "arguments": "{\"n\":1}"},
          {"type": "function_call_output", "call_id": "call-mock-1", "output": "pong-from-tool"},
      ], req.get("input"))
check("cache_control on the tool did not ride along", "cache_control" not in body.decode())

try:
    grok_backend.prepare_turn({**text_turn(), "messages": [{
        "role": "user",
        "content": [{"type": "image", "source": {"type": "base64", "data": "aa"}}],
    }]})
    check("an image block is refused", False)
except grok_backend.NotThisSlice as exc:
    check("an image block is refused", "image" in str(exc), exc)

quiet = text_turn()
quiet["stream"] = False
body, _ = grok_backend.prepare_turn(quiet)
check("a non-streaming turn is sent with stream false",
      json.loads(body)["stream"] is False)

with_system = text_turn()
with_system["messages"] = [
    {"role": "user", "content": "say hello"},
    {"role": "system", "content": "remember the routing test"},
]
body, _ = grok_backend.prepare_turn(with_system)
req = json.loads(body)
check("a system-role message joins instructions",
      req["instructions"] == "be brief\n\nremember the routing test"
      and req["input"] == [{"role": "user", "content": "say hello"}], req)
msg = grok_backend.responses_to_anthropic({
    "output": [{
        "type": "message",
        "content": [{"type": "output_text", "text": "pong"}],
    }],
    "usage": {"input_tokens": 12, "output_tokens": 1},
}, "grok-4.7")
check("a completed Responses object is an anthropic message",
      msg["type"] == "message" and msg["content"] == [{"type": "text", "text": "pong"}]
      and msg["stop_reason"] == "end_turn", msg)

print("\nunit: a function_call stream becomes tool_use")
stream = grok_backend.AnthropicStream("grok-4.7")
raw = (
    'data: {"type":"response.output_item.added","item_id":"fc_mock","item":'
    '{"type":"function_call","call_id":"call-mock-1","name":"ping","arguments":""}}\n\n'
    'data: {"type":"response.function_call_arguments.delta","item_id":"fc_mock","delta":"{\\"n\\":1}"}\n\n'
    'data: {"type":"response.function_call_arguments.done","item_id":"fc_mock","arguments":"{\\"n\\":1}"}\n\n'
    'data: {"type":"response.completed","response":{"usage":{"input_tokens":4,"output_tokens":2}}}\n\n'
).encode()
out = stream.feed(raw) + stream.finish()
check("tool_use id is the call_id", b'"id":"call-mock-1"' in out, out)
deltas = []
for line in out.decode().split("\n"):
    if not line.startswith("data: "):
        continue
    try:
        ev = json.loads(line[6:])
    except json.JSONDecodeError:
        continue
    if (ev.get("delta") or {}).get("type") == "input_json_delta":
        deltas.append(ev["delta"]["partial_json"])
check("arguments are emitted once", deltas == ['{"n":1}'], deltas)
check("stop_reason is tool_use", b'"stop_reason":"tool_use"' in out)

print("\nunit: responses SSE becomes anthropic SSE")
stream = grok_backend.AnthropicStream("grok-4.7")
raw = b"".join([
    b'data: {"type":"response.output_text.delta","delta":"ab"}\n',
    b'\n',
    b'data: {"type":"response.completed","response":{"usage":{"input_tokens":12,"output_tokens":3}}}\n\n',
])
# Split mid-line on purpose. The second read has to finish the event.
half = raw[:28]
out = stream.feed(half) + stream.feed(raw[len(half):]) + stream.finish()
check("split read still yields the text", sse_text(out) == "ab", sse_text(out))
check("message_stop is present", b'"type":"message_stop"' in out)
check("input tokens ride message_delta", b'"input_tokens":12' in out)

print("\nlive: stock ferry against a responses-only mock (the known failure)")
root = tempfile.mkdtemp(prefix="ferry-grok-off-")
mock, proxy, mock_port, proxy_port, log = start_pair(root, backend=None)
try:
    check("mock up", wait_port(mock_port))
    check("proxy up", wait_port(proxy_port))
    status, resp = post(proxy_port, text_turn())
    rows = read_log(log)
    check("stock path returns the mock's 404", status == 404, status)
    check("stock path posted /v1/messages",
          rows and rows[0]["path"] == "/v1/messages", rows)
    check("the 404 body names the path the mock saw",
          b"/v1/messages" in resp, resp[:300])
finally:
    stop(proxy)
    stop(mock)
shutil.rmtree(root, ignore_errors=True)

print("\nlive: FERRY_BACKEND=grok, one streamed text turn")
root = tempfile.mkdtemp(prefix="ferry-grok-on-")
mock, proxy, mock_port, proxy_port, log = start_pair(root, backend="grok")
try:
    check("mock up", wait_port(mock_port))
    check("proxy up", wait_port(proxy_port))
    status, resp = post(proxy_port, text_turn())
    rows = read_log(log)
    check("translated turn returns 200", status == 200, (status, resp[:400]))
    check("mock saw /v1/responses",
          len(rows) == 1 and rows[0]["path"] == "/v1/responses", rows)
    sent = rows[0]["body"] if rows else {}
    check("mock saw instructions and input, not messages",
          sent.get("instructions") == "be brief"
          and sent.get("input") == [{"role": "user", "content": "say hello"}]
          and "messages" not in sent, sent)
    check("the client bearer was replaced by the auth-file token",
          rows and rows[0]["authorization"] == "Bearer " + FILE_TOKEN,
          rows[0]["authorization"] if rows else None)
    check("the refresh token was not forwarded",
          rows and "refresh-must-not-leak" not in json.dumps(rows[0]))
    check("x-grok-client-version was set from FERRY_GROK_CLIENT_VERSION",
          rows and rows[0].get("x-grok-client-version") == "1.0.112",
          rows[0].get("x-grok-client-version") if rows else None)
    check("client received the text as anthropic deltas",
          sse_text(resp) == "hello from grok", sse_text(resp))
    check("client received message_stop", b"message_stop" in resp)

    before = len(read_log(log))
    status, resp = post(proxy_port, text_turn(), path="/v1/messages/count_tokens")
    check("count_tokens is a local 200", status == 200, (status, resp[:200]))
    try:
        counted = json.loads(resp).get("input_tokens")
    except json.JSONDecodeError:
        counted = None
    check("count_tokens returns a token estimate", isinstance(counted, int) and counted > 0, counted)
    check("count_tokens never reached the mock", len(read_log(log)) == before, len(read_log(log)))

    probe = text_turn()
    probe["stream"] = False
    probe["messages"] = [{"role": "user", "content": "hi"}]
    status, resp = post(proxy_port, probe)
    try:
        got = json.loads(resp)
    except json.JSONDecodeError:
        got = {}
    check("a non-streaming turn returns 200", status == 200, (status, resp[:300]))
    check("the client got an anthropic message, not a Responses object",
          got.get("type") == "message" and got.get("content") == [{"type": "text", "text": "pong"}]
          and "output" not in got, got)

    call = text_turn()
    call["tools"] = [{
        "name": "ping",
        "description": "Return pong.",
        "input_schema": {"type": "object", "properties": {"n": {"type": "integer"}}},
    }]
    call["messages"] = [{"role": "user", "content": "call ping"}]
    status, resp = post(proxy_port, call)
    check("a tool-bearing turn returns 200", status == 200, (status, resp[:400]))
    check("the client got a tool_use with the upstream call_id",
          b'"type":"tool_use"' in resp and b'"id":"call-mock-1"' in resp, resp[:600])
    check("stop_reason is tool_use", b'"stop_reason":"tool_use"' in resp)

    follow = text_turn()
    follow["tools"] = call["tools"]
    follow["messages"] = [
        {"role": "user", "content": "call ping"},
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": "call-mock-1", "name": "ping", "input": {"n": 1}},
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "call-mock-1", "content": "pong-from-tool"},
        ]},
    ]
    status, resp = post(proxy_port, follow)
    rows = read_log(log)
    sent = rows[-1]["body"] if rows else {}
    kinds = [it.get("type") for it in (sent.get("input") or []) if isinstance(it, dict)]
    check("the follow-up returns 200", status == 200, (status, resp[:400]))
    check("the mock saw function_call and function_call_output",
          kinds == ["message", "function_call", "function_call_output"] or
          "function_call" in kinds and "function_call_output" in kinds, kinds)
    # role/content messages have no type key. Check the typed items directly.
    typed = [it for it in (sent.get("input") or []) if isinstance(it, dict) and it.get("type")]
    check("call_id survived the round trip",
          typed == [
              {"type": "function_call", "call_id": "call-mock-1", "name": "ping", "arguments": "{\"n\":1}"},
              {"type": "function_call_output", "call_id": "call-mock-1", "output": "pong-from-tool"},
          ], typed)
    check("the tool result came back as text", sse_text(resp) == "used the tool", sse_text(resp))

    before = len(read_log(log))
    image = text_turn()
    image["messages"] = [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "data": "aa"}},
    ]}]
    status, resp = post(proxy_port, image)
    check("an image turn is 501", status == 501, (status, resp[:300]))
    check("an image turn never reached the mock",
          len(read_log(log)) == before, len(read_log(log)))
finally:
    stop(proxy)
    stop(mock)
    if failed:
        debug = os.path.join(root, "debug.log")
        if os.path.exists(debug):
            print("--- proxy log tail ---")
            lines = open(debug, encoding="utf-8", errors="replace").read().splitlines()
            print("\n".join(lines[-40:]))
shutil.rmtree(root, ignore_errors=True)

print(f"\n{passed} passed, {len(failed)} failed")
sys.exit(1 if failed else 0)
