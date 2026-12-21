"""End-to-end TLS tests: a real HTTPS handshake against an in-process server.

test_tls_wiring.py only asserts the SSL context reaches the request. These tests
go further: they stand up a self-signed HTTPS server (certificates made with openssl) and verify the
actual TLS behavior the remote-connector feature promises —

  - a CA bundle trusts a server cert signed by that CA,
  - verify=True (system trust) rejects a self-signed cert,
  - verify=False connects anyway,
  - mutual TLS works with a client cert and is rejected without one,
  - transfer.fetch_data (the data-plane fetch — the original bug) honors TLS.
"""

from __future__ import annotations

import ssl

import pytest
from support import FakeServer, Script, TestCA

from pythia._http import EDCClient
from pythia.config import TLSConfig
from pythia.errors import ConnectorError
from pythia.models import EDRToken
from pythia.transfer import TransferController

BODY = b'{"ok": true, "value": 42}'
_SCRIPT = Script(
    200, {"Content-Type": "application/json", "Content-Length": str(len(BODY))}, [BODY]
)


# ── fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def ca(tmp_path_factory) -> TestCA:
    return TestCA(str(tmp_path_factory.mktemp("tls")))


@pytest.fixture(scope="module")
def ca_bundle(ca) -> str:
    return ca.cert


@pytest.fixture(scope="module")
def client_cert(ca) -> tuple[str, str]:
    return ca.issue("client", san="DNS:client.pythia.test", usage="clientAuth")


@pytest.fixture
def https_server(ca):
    """One-way TLS server (server cert only)."""
    with FakeServer(_SCRIPT, ssl_context=ca.server_context()) as srv:
        yield srv.url


@pytest.fixture
def mtls_server(ca):
    """Mutual TLS server: requires a client cert signed by our CA."""
    with FakeServer(_SCRIPT, ssl_context=ca.server_context(require_client_cert=True)) as srv:
        yield srv.url


# ── one-way TLS ─────────────────────────────────────────────────────────────


async def test_ca_bundle_trusts_good_cert(https_server, ca_bundle):
    client = EDCClient(management_url=https_server, tls=TLSConfig(ca_bundle=ca_bundle))
    try:
        data = await client.get("/anything")
    finally:
        await client.aclose()
    assert data["value"] == 42


async def test_default_verify_rejects_self_signed(https_server):
    # verify=True against system trust store — the self-signed cert must be rejected.
    client = EDCClient(management_url=https_server, tls=TLSConfig())
    with pytest.raises(ConnectorError):
        await client.get("/anything")
    await client.aclose()


async def test_verify_false_connects_to_self_signed(https_server):
    client = EDCClient(management_url=https_server, tls=TLSConfig(verify=False))
    try:
        data = await client.get("/anything")
    finally:
        await client.aclose()
    assert data["ok"] is True


async def test_transfer_fetch_data_over_https(https_server, ca_bundle):
    # The original bug: the data-plane fetch ignored TLS. Prove it handshakes now.
    ctrl = TransferController(client=object(), tls=TLSConfig(ca_bundle=ca_bundle))
    edr = EDRToken(endpoint=f"{https_server}/data", authorization="tok")
    out = await ctrl.fetch_data(edr)
    assert out == BODY


# ── mutual TLS ───────────────────────────────────────────────────────────────


async def test_mtls_with_client_cert_succeeds(mtls_server, ca_bundle, client_cert):
    cert, key = client_cert
    client = EDCClient(
        management_url=mtls_server,
        tls=TLSConfig(ca_bundle=ca_bundle, client_cert=cert, client_key=key),
    )
    try:
        data = await client.get("/anything")
    finally:
        await client.aclose()
    assert data["value"] == 42


async def test_mtls_without_client_cert_rejected(mtls_server, ca_bundle):
    client = EDCClient(management_url=mtls_server, tls=TLSConfig(ca_bundle=ca_bundle))
    # The rejection here comes from the *server* (a TLSV13_ALERT_CERTIFICATE_REQUIRED
    # alert), unlike test_default_verify_rejects_self_signed where the client itself
    # refuses the peer. Whether that alert lands inside the connect path, and so
    # arrives wrapped as a ConnectorError, or after it, and so surfaces as the raw
    # ssl.SSLError, depends on how the handshake interleaves with the server thread.
    # Both mean the same thing, and the HTTP layer does not promise to wrap every SSL error, so
    # asserting on TransportError alone made this test lose a race under CPU load.
    with pytest.raises((ConnectorError, ssl.SSLError)):
        await client.get("/anything")
    await client.aclose()
