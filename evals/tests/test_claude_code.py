"""Driving Claude Code, with a pretend ``claude`` in place of the real one."""

from __future__ import annotations

import functools
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest

from apsim_evals import claude_code
from apsim_evals.claude_code import (
    ClaudeError,
    UsageLimit,
    WrongModel,
    clean_env,
    command,
    converse,
    split_name,
)

FAKE = [sys.executable, str(Path(__file__).with_name("fake_claude.py"))]
NAME = "claude-opus-4-8@high"


def _talk(turns, tmp_path, name=NAME, engine="standin", timeout=60):
    return anyio.run(functools.partial(converse, name, "Be brief.", turns, engine=engine, workdir=tmp_path,
                                       claude=FAKE, timeout=timeout))


def test_two_turns_in_one_process(tmp_path):
    s = _talk(["one", "two"], tmp_path)
    assert s.replies == ["reply 1", "reply 2"]
    assert [(c.tool, c.ok) for c in s.calls] == [("run_model", True), ("read_output", True)] * 2
    assert s.seconds == 3.0 and s.cost_usd == 0.02 and s.usage["output_tokens"] == 10
    assert [x["role"] for x in s.steps][:6] == ["user", "call", "tool", "call", "tool", "assistant"]


@pytest.mark.parametrize(("mode", "error"), [
    ("limit", UsageLimit), ("other model", WrongModel), ("no tools", ClaudeError),
    ("extra tool", ClaudeError), ("dies", ClaudeError), ("api key", UsageLimit), ("extra usage", UsageLimit)])
def test_faults_that_are_not_the_models_raise(tmp_path, monkeypatch, mode, error):
    monkeypatch.setenv("FAKE_MODE", mode)
    with pytest.raises(error):
        _talk(["one"], tmp_path)


def test_running_out_of_context_is_the_models_fault(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "too long")
    s = _talk(["one", "two"], tmp_path)
    assert s.cut_off == "context" and s.replies == ["Prompt is too long"]


def test_running_out_of_time_has_a_time_but_no_cost(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "stalls")
    s = _talk(["one", "two"], tmp_path, timeout=4)
    assert (s.cut_off, s.cost_usd, s.replies) == ("time", None, ["reply 1"]) and s.seconds >= 4


@pytest.mark.parametrize("wakes_with_news", [False, True])
def test_a_computer_that_slept_is_a_fault_not_a_miss(monkeypatch, wakes_with_news):
    monkeypatch.setattr(claude_code, "SILENCE", 0.2)

    class Stream:
        async def receive(self):
            time.sleep(0.4)  # nothing else runs meanwhile, as when a computer sleeps
            if not wakes_with_news:
                await anyio.sleep(9)
            return b'{"type": "result"}\n'

    class Process(SimpleNamespace):
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def send(self, _): pass

    async def start(*_, **__):
        p = Process(stdout=Stream(), returncode=0)
        p.stdin = p
        return p

    async def nothing(): pass
    monkeypatch.setattr(anyio, "open_process", start)
    monkeypatch.setattr(Process, "wait", lambda self: nothing(), raising=False)
    with pytest.raises(ClaudeError, match="sleep"):
        anyio.run(functools.partial(converse, NAME, "", ["one"], claude=["x"], timeout=0.3))


def test_nothing_is_billed_to_an_api_account(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK"):
        monkeypatch.setenv(name, "x")
    assert not [k for k in clean_env() if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_"))]


def test_settings_that_override_the_effort_are_dropped(monkeypatch):
    for name in ("CLAUDE_CODE_EFFORT_LEVEL", "MAX_THINKING_TOKENS"):
        monkeypatch.setenv(name, "0")
        assert name not in clean_env()


@pytest.mark.parametrize(("said", "ok"), [
    (b'{"authMethod": "claude.ai", "apiKeySource": "/login managed key"}', True), (b'{"apiKeySource": "none"}', True), (b"error: what?", True),
    (b"[]", True), (b'{"apiKeySource": {}}', True), (b'{"apiKeySource": "/login managed key"}', False), (b'{"apiKeySource": "apiKeyHelper"}', False)])
def test_an_api_key_sign_in_is_refused_before_anything_is_sent(monkeypatch, said, ok):
    claude_code.signed_in_claude.cache_clear()
    monkeypatch.setattr(claude_code, "find_claude", lambda: "claude")
    monkeypatch.setattr(claude_code.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=said))
    if ok:
        assert claude_code.signed_in_claude() == "claude"
    else:
        with pytest.raises(UsageLimit, match="API key"):
            claude_code.signed_in_claude()
    claude_code.signed_in_claude.cache_clear()


@pytest.mark.parametrize(("info", "ok"), [
    (None, True), ("odd", True), ({}, True), ({"status": "new"}, True),
    ({"status": "allowed", "overageStatus": "allowed", "isUsingOverage": False}, True),
    ({"status": "allowed_warning", "overageStatus": "rejected"}, True),
    ({"status": "allowed_warning", "overageStatus": "allowed"}, False),
    ({"status": "allowed", "isUsingOverage": True}, False)])
def test_paid_extra_usage_stops_the_run(info, ok):
    event = functools.partial(claude_code.read_event, {"type": "rate_limit_event", "rate_limit_info": info},
                              claude_code.Session(), {}, False)
    if ok:
        event()
    else:
        with pytest.raises(UsageLimit, match="extra usage"):
            event()


def test_the_model_gets_only_our_tools(tmp_path):
    cmd = command("claude", NAME, tmp_path / "s", tmp_path / "m", 5)
    assert cmd[cmd.index("--tools") + 1] == "" and cmd[cmd.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in cmd and cmd[cmd.index("--effort") + 1] == "high"
    assert "--mcp-config" not in command("claude", NAME, tmp_path / "s", None, 5)


def test_names():
    assert split_name("claude-haiku-4-5") == ("claude-haiku-4-5", None)
    with pytest.raises(ValueError, match="effort"):
        split_name("claude-opus-5-6@huge")


def test_an_effort_the_version_lacks_is_refused():
    from apsim_evals.provider import ClaudeCode

    for name in ("claude-opus-4-6@max", "claude-haiku-4-5", "claude-not-listed@xhigh"):
        ClaudeCode(name)
    for name in ("claude-opus-4-6@xhigh", "claude-haiku-4-5@high"):
        with pytest.raises(ValueError, match="effort"):
            ClaudeCode(name)


def test_a_cut_result_still_counts_as_a_success():
    assert claude_code.read_result('{"ok": true, "rows": [1, 2', False)["ok"] is True
    assert claude_code.read_result('{"ok": false, "error": "no"}', False)["ok"] is False
    assert claude_code.read_result("it broke", True)["ok"] is False


@pytest.fixture
def scored(tmp_path, monkeypatch):
    """Score one eval through Inspect with the pretend claude."""
    from inspect_ai import eval as run

    from apsim_evals import provider, tasks

    fake = functools.partial(converse, claude=FAKE)
    monkeypatch.setattr(tasks, "converse", fake)
    monkeypatch.setattr(provider, "converse", fake)

    def go(id: str, reply: str, **kw):
        monkeypatch.setenv("FAKE_REPLY", reply)
        [log] = run(tasks.agent(**kw), model=f"claude-code/{NAME}", sample_id=id, log_dir=str(tmp_path),
                    display="none")
        assert log.status == "success", log.error
        [sample] = log.samples
        return sample.scores["all_checks"]

    return go


def test_an_attempt_is_scored_through_inspect(scored):
    known = json.loads(Path(__file__).with_name("standin_answers.json").read_text("utf-8"))
    right = scored("run_mean_yield", f"```json\n{json.dumps(known['run_mean_yield'])}\n```", judge="none")
    assert right.value["passed"] == 1, right.explanation
    assert right.metadata["seconds"] == 1.5 and right.metadata["cost_usd"] == 0.01
    assert scored("run_mean_yield", "I don't know", judge="none").value["passed"] == 0


@pytest.mark.parametrize("verdict", [True, False])
def test_the_judge_decides_a_judged_eval(scored, verdict):
    from apsim_evals.case import CASES

    n = len(CASES["advice_crown_rot_cost"].rubric)
    reply = json.dumps({"verdicts": [{"n": i + 1, "quote": "x", "true": verdict} for i in range(n)]})
    got = scored("advice_crown_rot_cost", reply)  # the pretend model and the pretend judge both say this
    assert got.metadata["judge"].startswith("claude-code/") and len(got.metadata["verdicts"]) == n
    assert [v["true"] for v in got.metadata["verdicts"]] == [verdict] * n
    assert got.value["passed"] in ((0, 1) if verdict else (0,))


def test_the_server_asks_for_long_results_in_full(tmp_path):
    from apsim_evals.client import connect

    async def main():
        async with connect("standin", tmp_path) as t:
            return await t.session.list_tools()

    tools = anyio.run(main)
    assert tools and all((t.meta or {}).get("anthropic/maxResultSizeChars") for t in tools)
