"""Stands in for the ``claude`` program in tests: same flags, same stream of JSON lines, no model.

FAKE_REPLY is the text of every reply. FAKE_MODE makes it misbehave."""

import json
import os
import sys
import time

args, mode = sys.argv[1:], os.environ.get("FAKE_MODE", "")
model = args[args.index("--model") + 1]
tools = ["mcp__apsim-mcp__run_model", "mcp__apsim-mcp__read_output"] if "--mcp-config" in args else []


def say(**event):
    print(json.dumps(event), flush=True)


def result(**more):
    say(**{"type": "result", "subtype": "success", "is_error": False, "duration_ms": 1500,
           "total_cost_usd": 0.01, "usage": {"input_tokens": 10, "output_tokens": 5}, **more})


for n, line in enumerate(sys.stdin):
    assert json.loads(line)["message"]["role"] == "user"
    say(type="system", subtype="init", claude_code_version="0.0.0", model=model,
        apiKeySource="/login managed key" if mode == "api key" else "none",
        tools=[] if mode == "no tools" else tools + (["Bash"] if mode == "extra tool" else []),
        mcp_servers=[{"name": "apsim-mcp", "status": "failed"}] if mode == "no tools" else [])
    if mode == "extra usage":
        say(type="rate_limit_event", rate_limit_info={"status": "rejected", "isUsingOverage": True})
    if mode == "stalls" and n == 1:
        time.sleep(60)
    if mode == "limit":
        result(is_error=True, result="You've hit your session limit · resets 3pm")
        break
    if mode == "too long":
        result(is_error=True, result="Prompt is too long")
        break
    if mode == "dies":
        sys.exit("something broke")
    who = "claude-something-else" if mode == "other model" else model
    for i, tool in enumerate(tools):
        id = f"t{n}_{i}"
        say(type="assistant", message={"model": who, "content": [
            {"type": "tool_use", "id": id, "name": tool, "input": {"session_id": "s"}}]})
        say(type="user", message={"content": [{"type": "tool_result", "tool_use_id": id, "content": [
            {"type": "text", "text": json.dumps({"ok": True, "pad": "x" * 200_000})}]}]})
    text = os.environ.get("FAKE_REPLY", f"reply {n + 1}")
    say(type="assistant", message={"model": who, "content": [{"type": "text", "text": text}]})
    result(result=text, total_cost_usd=0.01 * (n + 1))
