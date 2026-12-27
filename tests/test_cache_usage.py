"""Usage is weighted by input tokens, not request counts or per-request percentages."""
from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from freehand import ui
from freehand.runtime import agent, providers, wsclient


def test_total_cache_text_uses_reads_only():
    assert ui.session_cache_text({"input_tokens": 0, "cached_tokens": 0}) == ""
    totals = {"input_tokens": 35909806, "cached_tokens": 33488492, "cache_write_tokens": 30000}
    assert ui.session_cache_text(totals) == " (93.26% cached)"


def test_recent_cache_counts_steered_responses_separately_and_includes_misses(tmp_path):
    log = tmp_path / "log"
    log.mkdir()
    rows = [{"kind": "model_call", "request": 1, "input_tokens": 50000, "cached_tokens": 50000}]
    rows += [{"kind": "model_call", "request": i, "input_tokens": 100, "cached_tokens": 0} for i in range(2, 21)]
    rows.extend([{"kind": "cache_keepalive", "input_tokens": 1000, "cached_tokens": 1000},
                 {"kind": "model_call", "request": 20, "input_tokens": 8100, "cached_tokens": 8000,
                  "cache_write_tokens": 100}, {"kind": "tool_result"}])
    data = "".join(json.dumps(row) + "\n" for row in rows)
    (log / "journal.jsonl").write_text(data + '{"kind":', encoding="utf-8")
    assert ui.recent_cache_lines(tmp_path) == ["Last 20 calls: 80.00% cached · 8,000 / 10,000 input tokens",
                                               "Last call: 98.77% cached · 8,000 / 8,100 input tokens"]


def test_recent_cache_short_history_and_unknown_usage(tmp_path):
    assert ui.recent_cache_lines(tmp_path) == []
    log = tmp_path / "log"
    log.mkdir()
    path = log / "journal.jsonl"
    path.write_text('{"kind":"model_call","input_tokens":50,"cached_tokens":0}\n')
    assert ui.recent_cache_lines(tmp_path) == ["Last call: 0.00% cached · 0 / 50 input tokens"]
    with path.open("a") as f:
        f.write('{"kind":"model_call","input_tokens":0,"cached_tokens":0}\n')
    assert ui.recent_cache_lines(tmp_path) == ["Last 2 calls: 0.00% cached · 0 / 50 input tokens",
                                               "Last call: cache data unavailable"]


@pytest.mark.parametrize("disconnect", [True, False])
def test_steered_ws_accounts_each_finished_response_once(tmp_path, disconnect):
    a = agent.Agent(tmp_path / "test")
    a.cfg.update(model="gpt-6.3-astra", cache_instructions=True)
    a.prompt = "test"
    a.meta["turn"] = 1
    a._req = 7

    def events():
        yield {"type": "response.created", "response": {"id": "one"}}
        assert a._steer("another message")
        yield {"type": "response.steer.accepted"}
        yield {"type": "response.completed", "response": {"output": [], "usage": {
            "input_tokens": 2000, "input_tokens_details": {"cached_tokens": 1800}, "output_tokens": 10}}}
        yield {"type": "response.created", "response": {"id": "two"}}
        if disconnect:
            raise OSError("test interruption")
        yield {"type": "response.completed", "response": {"output": [], "usage": {
            "input_tokens": 2200, "input_tokens_details": {"cached_tokens": 1997}, "output_tokens": 15}}}

    with patch.object(wsclient, "WebSocket") as socket:
        socket.return_value.recv_json.side_effect = events()
        if disconnect:
            with pytest.raises(providers.StreamInterrupted):
                a.provider.send_ws(a, "https://example.invalid/responses", {}, a.provider.body(a, True))
        else:
            a.account(a.provider.send_ws(a, "https://example.invalid/responses", {}, a.provider.body(a, True)))
    assert a.meta["model_calls"] == (1 if disconnect else 2)
    assert a.meta["cached_tokens"] == (1800 if disconnect else 3797)
    assert a.meta["input_tokens"] == (2000 if disconnect else 4200)
    assert a.meta["output_tokens"] == (10 if disconnect else 25)
