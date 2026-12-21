"""Assert TLS config is threaded into the HTTP calls (fast plumbing check).

It proves the config *reaches* the request: the SSL context EDCClient builds, and the
context fetch_data hands to the network layer. Real handshake behaviour (CA trust, mTLS,
cert rejection, https data-plane fetch) is covered end-to-end in test_tls_live.py.
"""

from __future__ import annotations

import ssl
from unittest.mock import patch

from pythia._http import EDCClient
from pythia._net import Response
from pythia.config import TLSConfig
from pythia.models import EDRToken
from pythia.transfer import TransferController


def test_edcclient_passes_verify_false():
    client = EDCClient(management_url="https://edc/management", tls=TLSConfig(verify=False))
    assert client._context.verify_mode == ssl.CERT_NONE
    assert client._context.check_hostname is False


def test_edcclient_default_verify_true():
    client = EDCClient(management_url="https://edc/management")
    assert client._context.verify_mode == ssl.CERT_REQUIRED
    assert client._context.check_hostname is True


async def test_transfer_fetch_data_threads_tls():
    # Regression guard: the data-plane fetch used to ignore TLS entirely.
    seen: dict = {}

    async def fake_afetch(method, url, **kwargs):
        seen.update(kwargs)
        return Response(200, {}, b"payload")  # type: ignore[arg-type]

    ctrl = TransferController(client=object(), tls=TLSConfig(verify=False))  # type: ignore[arg-type]
    edr = EDRToken(endpoint="https://host/data", authorization="tok")
    with patch("pythia.transfer.afetch", fake_afetch):
        out = await ctrl.fetch_data(edr)
    assert out == b"payload"
    assert seen["context"].verify_mode == ssl.CERT_NONE
