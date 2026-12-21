"""
Offline tests for the MCP server surface.

The live demo smoke tests (tests/test_demo_smoke.py) only run against a running
EDC stack, so nothing else in CI exercises pythia.mcp. These tests pin the JSON-RPC
wiring (initialize and version negotiation, tools/list, tools/call, ping, errors, the
stdio loop) without needing a connector, by driving only the paths that return before
any DataSpace call. Message shapes follow the MCP specification and match what the
former SDK-based server answered.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import pytest
from support import FakeServer, json_script

from pythia.mcp import SUPPORTED_PROTOCOL_VERSIONS, create_server

_TOOL_NAMES = {"ask_dataspace", "browse_catalog"}
_INIT = {
    "protocolVersion": "2025-06-18",
    "capabilities": {},
    "clientInfo": {"name": "test", "version": "1"},
}


def _server():
    return create_server(
        management_url="http://localhost:19193/management",
        api_key="test-key",
        providers=[],
    )


async def _rpc(server, method, params=None, msg_id=1):
    message = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        message["params"] = params
    return await server.handle_message(message)


async def _initialized(server):
    reply = await _rpc(server, "initialize", _INIT, msg_id=0)
    assert "result" in reply
    return server


@pytest.mark.asyncio
async def test_registers_tool_handlers():
    server = await _initialized(_server())

    for method in ("tools/list", "tools/call"):
        reply = await _rpc(server, method, {"name": "x"} if method == "tools/call" else None)
        assert reply.get("error", {}).get("code") != -32601, f"no handler for {method}"


@pytest.mark.asyncio
async def test_list_tools_returns_declared_schemas():
    server = await _initialized(_server())

    reply = await _rpc(server, "tools/list")
    tools = reply["result"]["tools"]

    assert {t["name"] for t in tools} == _TOOL_NAMES
    for tool in tools:
        assert tool["description"]
        # camelCase on the wire, as the MCP specification names it.
        assert tool["inputSchema"]["type"] == "object"

    ask = next(t for t in tools if t["name"] == "ask_dataspace")
    assert ask["inputSchema"]["required"] == ["query"]


@pytest.mark.asyncio
async def test_call_tool_rejects_unknown_tool():
    server = await _initialized(_server())

    reply = await _rpc(server, "tools/call", {"name": "no_such_tool", "arguments": {}})

    assert reply["result"]["isError"] is True
    assert reply["result"]["content"][0]["text"] == "Unknown tool: no_such_tool"


@pytest.mark.asyncio
async def test_browse_catalog_without_providers_reports_error():
    """No providers configured, so this returns before touching the connector."""
    server = await _initialized(_server())

    reply = await _rpc(server, "tools/call", {"name": "browse_catalog", "arguments": {}})

    assert reply["result"]["isError"] is True
    assert "PYTHIA_PROVIDERS" in reply["result"]["content"][0]["text"]


# ── protocol behaviour (the same answers the SDK server gave) ─────────────────


@pytest.mark.asyncio
async def test_initialize_echoes_a_supported_version():
    reply = await _rpc(_server(), "initialize", _INIT)
    result = reply["result"]
    assert reply["id"] == 1 and reply["jsonrpc"] == "2.0"
    assert result["protocolVersion"] == "2025-06-18"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"]["name"] == "pythia-edc"


@pytest.mark.asyncio
async def test_initialize_offers_newest_version_for_an_unknown_one():
    reply = await _rpc(_server(), "initialize", {**_INIT, "protocolVersion": "1999-01-01"})
    assert reply["result"]["protocolVersion"] == SUPPORTED_PROTOCOL_VERSIONS[0] == "2025-11-25"


@pytest.mark.asyncio
@pytest.mark.parametrize("version", SUPPORTED_PROTOCOL_VERSIONS)
async def test_every_supported_version_is_echoed(version):
    reply = await _rpc(_server(), "initialize", {**_INIT, "protocolVersion": version})
    assert reply["result"]["protocolVersion"] == version


@pytest.mark.asyncio
async def test_initialize_rejects_bad_params():
    reply = await _rpc(_server(), "initialize", {})
    assert reply["error"]["code"] == -32602


@pytest.mark.asyncio
async def test_requests_before_initialize_are_refused_but_ping_answers():
    server = _server()
    early = await _rpc(server, "tools/list")
    assert early["error"]["code"] == -32602
    assert "before initialization" in early["error"]["message"]
    assert (await _rpc(server, "ping"))["result"] == {}


@pytest.mark.asyncio
async def test_ping_returns_empty_result_and_keeps_string_ids():
    server = await _initialized(_server())
    reply = await _rpc(server, "ping", msg_id="abc")
    assert reply == {"jsonrpc": "2.0", "id": "abc", "result": {}}


@pytest.mark.asyncio
async def test_notifications_get_no_reply():
    server = _server()
    for method in ("notifications/initialized", "notifications/cancelled", "notifications/x"):
        assert await server.handle_message({"jsonrpc": "2.0", "method": method}) is None


@pytest.mark.asyncio
async def test_unknown_method_is_method_not_found():
    server = await _initialized(_server())
    reply = await _rpc(server, "resources/list")
    assert reply["error"] == {
        "code": -32601, "message": "Method not found", "data": "resources/list"
    }


@pytest.mark.asyncio
async def test_tools_call_without_name_is_invalid_params():
    server = await _initialized(_server())
    reply = await _rpc(server, "tools/call", {"arguments": {}})
    assert reply["error"]["code"] == -32602


@pytest.mark.asyncio
async def test_ask_dataspace_without_query_is_a_tool_error():
    server = await _initialized(_server())
    reply = await _rpc(server, "tools/call", {"name": "ask_dataspace", "arguments": {}})
    assert reply["result"]["isError"] is True
    assert "query" in reply["result"]["content"][0]["text"]


@pytest.mark.asyncio
async def test_ask_dataspace_failure_is_reported_as_a_tool_error(monkeypatch):
    """No embeddings endpoint: the failure reaches the client as isError, not a crash."""
    monkeypatch.delenv("PYTHIA_EMBED_BASE_URL", raising=False)
    monkeypatch.delenv("PYTHIA_LLM_BASE_URL", raising=False)
    asset = {"@id": "a", "title": "CO2", "hasPolicy": [{"@id": "o", "target": "a"}]}
    catalog = {"dataset": [asset]}
    with FakeServer(json_script(catalog)) as edc:
        server = create_server(
            management_url=edc.url + "/management",
            providers=[{"dsp": "http://127.0.0.1:9/protocol", "id": "p"}],
        )
        await _initialized(server)
        reply = await _rpc(
            server, "tools/call", {"name": "ask_dataspace", "arguments": {"query": "x"}}
        )
    assert reply["result"]["isError"] is True
    assert "PYTHIA_EMBED_BASE_URL" in reply["result"]["content"][0]["text"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad", [[], "text", 5, {"id": 1}, {"jsonrpc": "1.0", "id": 1, "method": "ping"}]
)
async def test_malformed_messages_get_invalid_request(bad):
    reply = await _server().handle_message(bad)
    assert reply["error"]["code"] == -32600
    assert reply["id"] is None


# ── the stdio loop ────────────────────────────────────────────────────────────


def _lines(*messages: object) -> io.BytesIO:
    return io.BytesIO(
        b"".join((m if isinstance(m, bytes) else json.dumps(m).encode()) + b"\n" for m in messages)
    )


@pytest.mark.asyncio
async def test_serve_answers_each_line_and_skips_notifications():
    stdin = _lines(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": _INIT},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        b"this is not json",
        {"jsonrpc": "2.0", "id": 3, "method": "ping"},
    )
    stdout = io.BytesIO()

    await _server().serve(stdin, stdout)

    replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
    by_id = {r["id"]: r for r in replies}
    assert set(by_id) == {1, 2, 3, None}
    assert by_id[None]["error"]["code"] == -32700
    assert {t["name"] for t in by_id[2]["result"]["tools"]} == _TOOL_NAMES
    assert by_id[3]["result"] == {}


def test_pythia_mcp_process_speaks_json_rpc_over_stdio():
    """The real entry point (python -m pythia.mcp), one request per line on stdin."""
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
    env = {**os.environ, "PYTHONPATH": src, "PYTHIA_PROVIDERS": "[]"}
    requests = b"".join(
        json.dumps(m).encode() + b"\n"
        for m in (
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": _INIT},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "browse_catalog", "arguments": {}}},
        )
    )
    done = subprocess.run(
        [sys.executable, "-m", "pythia.mcp"], input=requests, env=env,
        capture_output=True, timeout=60, check=True,
    )
    replies = {r["id"]: r for r in map(json.loads, done.stdout.splitlines())}
    assert replies[1]["result"]["serverInfo"]["name"] == "pythia-edc"
    assert replies[2]["result"]["isError"] is True


def test_library_print_output_never_reaches_the_protocol_stream():
    """ds.ask() prints progress lines; on the stdio server they must go to stderr."""
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
    env = {
        **os.environ,
        "PYTHONPATH": src,
        "PYTHIA_MANAGEMENT_URL": "http://127.0.0.1:9/management",
        "PYTHIA_PROVIDERS": '[{"dsp": "http://127.0.0.1:9/protocol", "id": "p"}]',
    }
    requests = b"".join(
        json.dumps(m).encode() + b"\n"
        for m in (
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": _INIT},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "ask_dataspace", "arguments": {"query": "co2"}}},
        )
    )
    done = subprocess.run(
        [sys.executable, "-m", "pythia.mcp"], input=requests, env=env,
        capture_output=True, timeout=60, check=True,
    )
    replies = [json.loads(line) for line in done.stdout.splitlines()]  # every line is JSON
    assert {r["id"] for r in replies} == {1, 2}
    assert b"[pythia]" in done.stderr
