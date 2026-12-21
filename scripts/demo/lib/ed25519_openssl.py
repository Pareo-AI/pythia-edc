"""Ed25519 signing for the demo and the tests, through the ``openssl`` command line.

The library only verifies (``pythia._ed25519``); minting demo credentials and test
fixtures needs a signer. This one writes a PKCS#8 key into a private temporary
directory and runs ``openssl pkeyutl -sign -rawin``. No shell, no data in arguments.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import tempfile

_PKCS8_PREFIX = bytes.fromhex("302e020100300506032b657004220420")


def _openssl() -> str:
    exe = shutil.which("openssl")
    if exe is None:
        raise RuntimeError("openssl is required to sign demo credentials")
    return exe


class PublicKey:
    def __init__(self, raw: bytes) -> None:
        self.raw = raw


class PrivateKey:
    def __init__(self, seed: bytes) -> None:
        if len(seed) != 32:
            raise ValueError("an Ed25519 seed is 32 bytes")
        self._seed = seed
        self._public: PublicKey | None = None

    @classmethod
    def generate(cls) -> PrivateKey:
        return cls(os.urandom(32))

    @classmethod
    def from_private_bytes(cls, seed: bytes) -> PrivateKey:
        return cls(seed)

    def _pem(self) -> bytes:
        body = base64.encodebytes(_PKCS8_PREFIX + self._seed).decode("ascii")
        return f"-----BEGIN PRIVATE KEY-----\n{body}-----END PRIVATE KEY-----\n".encode("ascii")

    def _run(self, args: list[str], files: dict[str, bytes], out: str | None) -> bytes:
        with tempfile.TemporaryDirectory(prefix="pythia-sign-") as tmp:
            for name, data in {"key.pem": self._pem(), **files}.items():
                fd = os.open(os.path.join(tmp, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
            done = subprocess.run(
                [_openssl(), *[a.replace("@", tmp + os.sep) for a in args]],
                capture_output=True,
                check=True,
                stdin=subprocess.DEVNULL,
                timeout=30,
            )
            if out is None:
                return done.stdout
            with open(os.path.join(tmp, out), "rb") as handle:
                return handle.read()

    def public_key(self) -> PublicKey:
        if self._public is None:
            der = self._run(
                ["pkey", "-in", "@key.pem", "-pubout", "-outform", "DER"], {}, None
            )
            self._public = PublicKey(der[-32:])
        return self._public

    def sign(self, message: bytes) -> bytes:
        return self._run(
            ["pkeyutl", "-sign", "-inkey", "@key.pem", "-rawin", "-in", "@msg.bin",
             "-out", "@sig.bin"],
            {"msg.bin": message},
            "sig.bin",
        )
