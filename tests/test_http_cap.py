"""EDCClient response-size cap: the management/catalog plane is streamed and
bounded too, since catalog payloads are proxied (attacker-influenced) provider
data. Complements test_transfer.py, which covers the data-plane fetch."""

from __future__ import annotations

import pytest
from support import FakeServer, Script

from pythia._http import EDCClient
from pythia.errors import ConnectorError


def _serve(chunks: list[bytes], headers: dict, status: int = 200) -> FakeServer:
    return FakeServer(Script(status, headers, chunks))


async def _client(server: FakeServer) -> EDCClient:
    return EDCClient(management_url=server.url + "/management", max_response_bytes=8)


@pytest.mark.asyncio
async def test_ok_response_under_cap_parses():
    with _serve([b'{"a"', b":1}"], {"Content-Length": "7"}) as server:  # 7 bytes < 8-byte cap
        client = await _client(server)
        assert await client.get("/anything") == {"a": 1}


@pytest.mark.asyncio
async def test_streamed_overflow_raises_connector_error():
    with _serve([b"aaaa", b"bbbb", b"cccc"], {}) as server:  # 12 > 8, no Content-Length
        client = await _client(server)
        with pytest.raises(ConnectorError, match="exceeded the 8-byte cap"):
            await client.get("/anything")


@pytest.mark.asyncio
async def test_declared_length_over_cap_fails_fast():
    with _serve([b"x"], {"Content-Length": "1000000"}) as server:
        client = await _client(server)
        with pytest.raises(ConnectorError, match="over the 8-byte cap"):
            await client.post("/catalog/request", {"q": 1})
