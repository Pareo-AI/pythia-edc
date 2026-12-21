"""Ed25519 signature check through the ``openssl`` command line (no Python package).

``verify(public_key, signature, message)`` writes the key, signature and message to
temporary files and runs ``openssl pkeyutl -verify -rawin``. No shell is involved and no
data goes into the arguments, only file paths. It returns ``True`` only when openssl
exits 0 and says the signature verified. Every other outcome is ``False``, except that a
missing, broken or Ed25519-less openssl raises :class:`Ed25519Unavailable`, so a caller
can tell "invalid" from "cannot check". Nothing is ever reported valid on an error.
"""

from __future__ import annotations

import base64
import functools
import os
import shutil
import subprocess
import tempfile

# DER prefix of a SubjectPublicKeyInfo holding a raw 32-byte Ed25519 key.
_SPKI_PREFIX = bytes.fromhex("302a300506032b6570032100")
_OK = b"Signature Verified Successfully"
_TIMEOUT = 15

# RFC 8032 section 7.1, test 2 (one-byte message 0x72): used once to prove this openssl
# accepts a good signature and rejects a bad one. (OpenSSL 3 cannot verify an empty
# message in one shot, which is why test 1 is not used. A signing input is never empty.)
_PROBE_KEY = bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
_PROBE_SIG = bytes.fromhex(
    "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
    "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"
)


class Ed25519Unavailable(RuntimeError):
    """``openssl`` is missing, broken, or has no Ed25519 support."""


def _pem(public_key: bytes) -> bytes:
    der = base64.encodebytes(_SPKI_PREFIX + public_key).decode("ascii")
    return f"-----BEGIN PUBLIC KEY-----\n{der}-----END PUBLIC KEY-----\n".encode("ascii")


def _run(public_key: bytes, signature: bytes, message: bytes) -> bool:
    exe = shutil.which("openssl")
    if exe is None:
        raise Ed25519Unavailable("openssl was not found on PATH: it is needed to verify signatures")
    with tempfile.TemporaryDirectory(prefix="pythia-ed25519-") as tmp:
        files = {"key.pem": _pem(public_key), "sig.bin": signature, "msg.bin": message}
        for name, data in files.items():
            path = os.path.join(tmp, name)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        try:
            done = subprocess.run(
                [
                    exe, "pkeyutl", "-verify", "-pubin",
                    "-inkey", os.path.join(tmp, "key.pem"),
                    "-rawin", "-in", os.path.join(tmp, "msg.bin"),
                    "-sigfile", os.path.join(tmp, "sig.bin"),
                ],
                capture_output=True,
                timeout=_TIMEOUT,
                check=False,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise Ed25519Unavailable(f"could not run openssl: {exc}") from exc
    return done.returncode == 0 and _OK in done.stdout


@functools.cache
def _probe() -> None:
    """Prove once that this openssl verifies a known-good Ed25519 signature."""
    if not _run(_PROBE_KEY, _PROBE_SIG, b"\x72") or _run(_PROBE_KEY, _PROBE_SIG, b"\x73"):
        raise Ed25519Unavailable(
            "this openssl cannot verify Ed25519 signatures (OpenSSL 1.1.1 or newer is required)"
        )


def verify(public_key: bytes, signature: bytes, message: bytes) -> bool:
    """True only for a valid Ed25519 signature of ``message`` under ``public_key``."""
    if len(public_key) != 32:
        return False
    if len(signature) != 64 or not message:
        return False
    _probe()
    return _run(public_key, signature, message)
