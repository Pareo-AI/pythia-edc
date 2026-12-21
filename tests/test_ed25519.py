"""Ed25519 verification through the openssl command line (pythia._ed25519)."""

from __future__ import annotations

import os
import stat

import ed25519_openssl
import pytest

from pythia import _ed25519
from pythia._ed25519 import Ed25519Unavailable, verify


@pytest.fixture(autouse=True)
def _fresh_probe():
    _ed25519._probe.cache_clear()
    yield
    _ed25519._probe.cache_clear()




def test_rfc_8032_vector_verifies():
    key = bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
    sig = bytes.fromhex(
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
        "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"
    )
    assert verify(key, sig, b"\x72") is True
    assert verify(key, sig, b"\x73") is False


def test_signature_from_the_demo_signer_verifies_and_tampering_fails():
    key = ed25519_openssl.PrivateKey.from_private_bytes(b"k" * 32)
    message = b"header." + b'{"a":1}'
    sig = key.sign(message)
    pub = key.public_key().raw
    assert len(sig) == 64 and len(pub) == 32
    assert verify(pub, sig, message) is True
    assert verify(pub, sig, message + b" ") is False
    flipped = bytes([sig[0] ^ 1]) + sig[1:]
    assert verify(pub, flipped, message) is False
    other = ed25519_openssl.PrivateKey.from_private_bytes(b"j" * 32).public_key().raw
    assert verify(other, sig, message) is False


@pytest.mark.parametrize(
    "key,sig,msg",
    [(b"", b"\0" * 64, b"m"), (b"\0" * 31, b"\0" * 64, b"m"), (b"\1" * 32, b"", b"m"),
     (b"\1" * 32, b"\0" * 63, b"m"), (b"\1" * 32, b"\0" * 65, b"m"), (b"\1" * 32, b"\0" * 64, b"")],
)
def test_wrong_sizes_are_invalid_not_errors(key, sig, msg):
    assert verify(key, sig, msg) is False


def test_missing_openssl_is_refused_not_valid(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))  # no openssl here
    with pytest.raises(Ed25519Unavailable, match="openssl was not found"):
        verify(b"\1" * 32, b"\0" * 64, b"m")


def _fake_openssl(directory, body: str) -> None:
    path = directory / "openssl"
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def test_openssl_without_ed25519_is_refused(monkeypatch, tmp_path):
    _fake_openssl(tmp_path, "echo 'Error: unknown algorithm' >&2; exit 1")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + "/usr/bin")
    with pytest.raises(Ed25519Unavailable, match="cannot verify Ed25519"):
        verify(b"\1" * 32, b"\0" * 64, b"m")


def test_an_openssl_that_always_says_yes_is_caught_by_the_probe(monkeypatch, tmp_path):
    _fake_openssl(tmp_path, "echo 'Signature Verified Successfully'; exit 0")
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + "/usr/bin")
    with pytest.raises(Ed25519Unavailable):
        verify(b"\1" * 32, b"\0" * 64, b"m")


def test_exit_zero_without_the_success_line_is_not_valid(monkeypatch):
    real_run = _ed25519._run
    calls = []

    def run(key, sig, msg):
        calls.append(1)
        return real_run(key, sig, msg) if len(calls) <= 2 else False

    monkeypatch.setattr(_ed25519, "_run", run)
    assert verify(b"\1" * 32, b"\0" * 64, b"m") is False


def test_nothing_is_passed_in_arguments_or_a_shell(monkeypatch):
    """Only file paths reach the command line, and no shell is used."""
    seen = {}
    real = _ed25519.subprocess.run

    def spy(args, **kwargs):
        seen["args"], seen["kwargs"] = args, kwargs
        return real(args, **kwargs)

    monkeypatch.setattr(_ed25519.subprocess, "run", spy)
    secret = b"SECRET-MESSAGE-BYTES"
    verify(b"\1" * 32, b"\0" * 64, secret)
    assert isinstance(seen["args"], list) and not seen["kwargs"].get("shell")
    assert all(secret.decode() not in a for a in seen["args"])
    assert seen["args"][1:4] == ["pkeyutl", "-verify", "-pubin"]
