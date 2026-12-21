"""Tests for pythia.config — TLSConfig and ConnectorConfig."""

from __future__ import annotations

import ssl

import pytest
from support import TestCA

from pythia.config import ConnectorConfig, TLSConfig

# ── real cert material (ssl_context eagerly loads CA / client cert files) ─────


@pytest.fixture(scope="module")
def _ca(tmp_path_factory):
    return TestCA(str(tmp_path_factory.mktemp("cfg-tls")))


@pytest.fixture(scope="module")
def ca_file(_ca) -> str:
    return _ca.cert


@pytest.fixture(scope="module")
def client_pem(_ca, tmp_path_factory) -> dict:
    cert, key = _ca.issue("client", san="DNS:client.pythia.test", usage="clientAuth")
    combined = tmp_path_factory.mktemp("cfg-cc") / "combined.pem"
    with open(cert) as c, open(key) as k:
        combined.write_text(c.read() + k.read())
    return {"cert": cert, "key": key, "combined": str(combined)}


# ── TLSConfig.ssl_context ───────────────────────────────────────────────────


def test_tls_defaults():
    ctx = TLSConfig().ssl_context()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


def test_tls_verify_false():
    ctx = TLSConfig(verify=False).ssl_context()
    assert ctx.verify_mode == ssl.CERT_NONE
    assert ctx.check_hostname is False


def test_tls_ca_bundle_builds_verifying_context(ca_file):
    ctx = TLSConfig(ca_bundle=ca_file).ssl_context()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED


def test_tls_client_cert_and_key_builds_context(ca_file, client_pem):
    ctx = TLSConfig(
        ca_bundle=ca_file, client_cert=client_pem["cert"], client_key=client_pem["key"]
    ).ssl_context()
    assert isinstance(ctx, ssl.SSLContext)


def test_tls_client_cert_only_combined_pem(client_pem):
    # A single PEM holding both cert and key, no separate key file.
    ctx = TLSConfig(client_cert=client_pem["combined"]).ssl_context()
    assert isinstance(ctx, ssl.SSLContext)


def test_tls_verify_false_with_ca_disables_verification(ca_file):
    ctx = TLSConfig(verify=False, ca_bundle=ca_file).ssl_context()
    assert ctx.verify_mode == ssl.CERT_NONE
    assert ctx.check_hostname is False


# ── TLSConfig.from_env ──────────────────────────────────────────────────────


def test_tls_from_env_defaults(monkeypatch):
    for k in ("PYTHIA_VERIFY_SSL", "PYTHIA_CA_BUNDLE", "PYTHIA_CLIENT_CERT", "PYTHIA_CLIENT_KEY"):
        monkeypatch.delenv(k, raising=False)
    tls = TLSConfig.from_env()
    assert tls == TLSConfig()


def test_tls_from_env_all_set(monkeypatch):
    monkeypatch.setenv("PYTHIA_VERIFY_SSL", "false")
    monkeypatch.setenv("PYTHIA_CA_BUNDLE", "/ca.pem")
    monkeypatch.setenv("PYTHIA_CLIENT_CERT", "/c.pem")
    monkeypatch.setenv("PYTHIA_CLIENT_KEY", "/k.pem")
    tls = TLSConfig.from_env()
    assert tls == TLSConfig(
        verify=False, ca_bundle="/ca.pem", client_cert="/c.pem", client_key="/k.pem"
    )


def test_tls_from_env_prefix(monkeypatch):
    monkeypatch.setenv("FOO_VERIFY_SSL", "no")
    monkeypatch.setenv("FOO_CA_BUNDLE", "/ca.pem")
    tls = TLSConfig.from_env(prefix="FOO_")
    assert tls.verify is False
    assert tls.ca_bundle == "/ca.pem"


def test_tls_from_env_bool_variants(monkeypatch):
    for raw, expected in [
        ("true", True),
        ("True", True),
        ("1", True),
        ("yes", True),
        ("on", True),
        ("false", False),
        ("False", False),
        ("0", False),
        ("no", False),
        ("off", False),
    ]:
        monkeypatch.setenv("PYTHIA_VERIFY_SSL", raw)
        assert TLSConfig.from_env().verify is expected


def test_tls_from_env_empty_uses_default(monkeypatch):
    monkeypatch.setenv("PYTHIA_VERIFY_SSL", "")
    assert TLSConfig.from_env().verify is True


# ── ConnectorConfig.from_env ────────────────────────────────────────────────


def test_connector_defaults():
    cfg = ConnectorConfig(management_url="http://x/management")
    assert cfg.api_key == "password"
    assert cfg.api_key_header == "X-Api-Key"
    assert cfg.api_version == "v3"
    assert cfg.providers == []
    assert cfg.timeout == 30.0
    assert cfg.tls == TLSConfig()


def test_connector_from_env_defaults(monkeypatch):
    for k in (
        "PYTHIA_MANAGEMENT_URL",
        "PYTHIA_API_KEY",
        "PYTHIA_API_KEY_HEADER",
        "PYTHIA_API_VERSION",
        "PYTHIA_PROVIDERS",
        "PYTHIA_TIMEOUT",
    ):
        monkeypatch.delenv(k, raising=False)
    cfg = ConnectorConfig.from_env()
    assert cfg.management_url == "http://localhost:29193/management"
    assert cfg.api_key == "password"
    assert cfg.api_key_header == "X-Api-Key"
    assert cfg.api_version == "v3"
    assert cfg.providers == []
    assert cfg.timeout == 30.0
    assert cfg.tls == TLSConfig()


def test_connector_from_env_all_set(monkeypatch):
    monkeypatch.setenv("PYTHIA_MANAGEMENT_URL", "https://edc.example/management")
    monkeypatch.setenv("PYTHIA_API_KEY", "secret")
    monkeypatch.setenv("PYTHIA_API_KEY_HEADER", "Authorization")
    monkeypatch.setenv("PYTHIA_API_VERSION", "v4")
    monkeypatch.setenv(
        "PYTHIA_PROVIDERS", '[{"dsp": "http://p/protocol", "id": "provider"}]'
    )
    monkeypatch.setenv("PYTHIA_TIMEOUT", "12.5")
    monkeypatch.setenv("PYTHIA_VERIFY_SSL", "false")
    cfg = ConnectorConfig.from_env()
    assert cfg.management_url == "https://edc.example/management"
    assert cfg.api_key == "secret"
    assert cfg.api_key_header == "Authorization"
    assert cfg.api_version == "v4"
    assert cfg.providers == [{"dsp": "http://p/protocol", "id": "provider"}]
    assert cfg.timeout == 12.5
    assert cfg.tls.verify is False
