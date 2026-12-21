"""Test support: a scripted local HTTP(S) server, openssl-made certificates, and a tiny
async client for the live tests. Standard library and the ``openssl`` command only."""

from __future__ import annotations

import asyncio
import http.server
import json
import json as _json
import os
import shutil
import ssl
import subprocess
import threading
from dataclasses import dataclass, field

from pythia._net import fetch

# ── scripted HTTP server ──────────────────────────────────────────────────────


@dataclass
class Recorded:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes


@dataclass
class Script:
    """One canned response. ``headers`` are sent exactly as given (no automatic
    Content-Length), the body goes out chunk by chunk, then the connection closes."""

    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    chunks: list[bytes] = field(default_factory=list)


def json_script(payload: object, status: int = 200) -> Script:
    body = json.dumps(payload).encode("utf-8")
    return Script(
        status, {"Content-Type": "application/json", "Content-Length": str(len(body))}, [body]
    )


class FakeServer:
    """Serves ``scripts`` in order (the last one repeats) on 127.0.0.1, optionally over TLS."""

    def __init__(
        self, *scripts: Script, ssl_context: ssl.SSLContext | None = None, route=None
    ) -> None:
        self.scripts = list(scripts) or [Script()]
        self.requests: list[Recorded] = []
        self._route = route  # optional callable(Recorded) -> Script, wins over the list
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def _serve(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                rec = Recorded(self.command, self.path, dict(self.headers), body)
                outer.requests.append(rec)
                if outer._route is not None:
                    script = outer._route(rec)
                else:
                    index = min(len(outer.requests) - 1, len(outer.scripts) - 1)
                    script = outer.scripts[index]
                self.send_response(script.status)
                for key, value in script.headers.items():
                    self.send_header(key, value)
                self.end_headers()
                try:
                    for chunk in script.chunks:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the client gave up early (size cap): expected

            do_GET = do_POST = do_PUT = do_DELETE = _serve

            def log_message(self, *args: object) -> None:
                pass

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        if ssl_context is not None:
            self._httpd.socket = ssl_context.wrap_socket(self._httpd.socket, server_side=True)
        self._scheme = "https" if ssl_context is not None else "http"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host = "localhost" if self._scheme == "https" else "127.0.0.1"
        return f"{self._scheme}://{host}:{self._httpd.server_address[1]}"

    def __enter__(self) -> FakeServer:
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


# ── certificates made with the openssl command ────────────────────────────────


def _openssl(*args: str, cwd: str) -> None:
    exe = shutil.which("openssl")
    assert exe, "openssl is required for the TLS tests"
    subprocess.run([exe, *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


class TestCA:
    """A throwaway CA plus leaf certificates, all written under ``directory``."""

    __test__ = False  # not a pytest class

    def __init__(self, directory: str) -> None:
        self.dir = directory
        self.cert = os.path.join(directory, "ca.pem")
        self._key = os.path.join(directory, "ca.key")
        _openssl(
            "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
            "-nodes", "-keyout", self._key, "-out", self.cert, "-subj", "/CN=pythia-test-ca",
            "-days", "2",
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            cwd=directory,
        )

    def issue(self, name: str, *, san: str, usage: str) -> tuple[str, str]:
        """Issue a leaf; returns ``(cert_pem_path, key_pem_path)``. ``usage`` is serverAuth
        or clientAuth."""
        key, csr, cert, ext = (os.path.join(self.dir, f"{name}.{x}") for x in
                               ("key", "csr", "pem", "ext"))
        with open(ext, "w") as handle:
            handle.write(
                f"subjectAltName={san}\nextendedKeyUsage={usage}\n"
                "keyUsage=critical,digitalSignature\nbasicConstraints=CA:FALSE\n"
            )
        _openssl(
            "req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
            "-keyout", key, "-out", csr, "-subj", f"/CN={name}", cwd=self.dir,
        )
        _openssl(
            "x509", "-req", "-in", csr, "-CA", self.cert, "-CAkey", self._key,
            "-CAcreateserial", "-out", cert, "-days", "2", "-extfile", ext, cwd=self.dir,
        )
        return cert, key

    def server_context(self, *, require_client_cert: bool = False) -> ssl.SSLContext:
        cert, key = self.issue("server", san="DNS:localhost,IP:127.0.0.1", usage="serverAuth")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        if require_client_cert:
            ctx.verify_mode = ssl.CERT_REQUIRED
            ctx.load_verify_locations(self.cert)
        return ctx


# ── small helpers for the live tests ──────────────────────────────────────────


def llm_up(base_url: str) -> bool:
    """True when an OpenAI-compatible server answers GET {base_url}/models with 200."""
    try:
        return fetch("GET", f"{base_url}/models", timeout=2.0, cap=1 << 20).status == 200
    except Exception:
        return False


@dataclass
class Reply:
    status_code: int
    text: str

    def json(self) -> object:
        return json.loads(self.text)


class AsyncClient:
    """Just enough of an async HTTP client for the live integration tests."""

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout

    async def __aenter__(self) -> AsyncClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def request(self, method: str, url: str, *, json=None, headers=None) -> Reply:  # noqa: A002
        body = None if json is None else _json.dumps(json).encode("utf-8")
        resp = await asyncio.to_thread(
            fetch, method, url, headers=headers, body=body, timeout=self.timeout, cap=1 << 26
        )
        return Reply(resp.status, resp.body.decode("utf-8", errors="replace"))

    async def post(self, url: str, **kwargs):
        return await self.request("POST", url, **kwargs)

    async def get(self, url: str, **kwargs):
        return await self.request("GET", url, **kwargs)


# ── a deterministic fake embeddings endpoint ──────────────────────────────────


def hashed_embedding(text: str, dims: int = 64, bias: float = 2.0**0.5) -> list[float]:
    """A unit-length bag-of-words vector plus a constant component: texts that share words
    score above 0.8 in cosine similarity, unrelated texts about 0.67. Not a language
    model; it only gives the controller tests a stable, offline ranking."""
    import hashlib
    import math

    counts = [0.0] * dims
    for word in text.lower().replace(".", " ").replace(",", " ").split():
        counts[int(hashlib.sha256(word.encode()).hexdigest(), 16) % dims] += 1.0
    norm = math.sqrt(sum(c * c for c in counts)) or 1.0
    return [c / norm for c in counts] + [bias]


def hashed_embeddings_route(request: Recorded) -> Script:
    payload = json.loads(request.body)
    data = [
        {"object": "embedding", "index": i, "embedding": hashed_embedding(t)}
        for i, t in enumerate(payload["input"])
    ]
    return json_script({"object": "list", "data": data})
