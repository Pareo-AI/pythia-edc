"""Local LLM client (LM Studio) - shared renderer for Explainer and Synthesizer.

The model is a renderer only: it never decides trust and never invents data.
Runs against a local LM Studio server (OpenAI-compatible API) so no query, data,
or error leaves the machine (preserves Pythia's offline-privacy property).

LM Studio exposes an OpenAI-compatible server at ``http://localhost:1234/v1``
(Developer tab -> "Start Server"). Point Pythia elsewhere with the
``PYTHIA_LLM_BASE_URL`` / ``PYTHIA_LLM_MODEL`` environment variables, or by
passing ``base_url`` / ``model`` explicitly. The ``model`` must match the id LM
Studio reports at ``GET /v1/models`` for the currently loaded model.

The same endpoint serves embeddings for ``ds.ask()`` ranking (``POST /v1/embeddings``,
see :func:`embed`).
"""

from __future__ import annotations

import json
import os

from ._net import afetch, fetch
from .config import TLSConfig
from .errors import ConnectorError, EmbeddingError

# LM Studio's OpenAI-compatible server. The base URL includes the ``/v1`` prefix.
DEFAULT_BASE_URL = os.environ.get("PYTHIA_LLM_BASE_URL", "http://localhost:1234/v1")
DEFAULT_MODEL = os.environ.get("PYTHIA_LLM_MODEL", "google/gemma-4-e4b")

# An LLM answer or an embedding batch is small; this is a sanity bound, not a feature.
_MAX_LLM_RESPONSE_BYTES = 64 * 1024 * 1024


def _post_json(
    url: str, payload: dict, timeout: float, tls: TLSConfig, *, sync: bool
):
    kwargs = dict(
        headers={"Content-Type": "application/json"},
        body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        timeout=timeout,
        context=tls.ssl_context(),
        cap=_MAX_LLM_RESPONSE_BYTES,
    )
    return (fetch if sync else afetch)("POST", url, **kwargs)  # type: ignore[arg-type]


def _check(resp, url: str) -> bytes:
    if resp.status >= 400:
        raise ConnectorError(
            f"HTTP {resp.status} from {url}",
            status_code=resp.status,
            body=resp.body[:500].decode("utf-8", errors="replace"),
        )
    return resp.body


class LMStudioClient:
    """Minimal async client for LM Studio's OpenAI-compatible chat API."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        timeout: float = 60.0,
        tls: TLSConfig | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._tls = tls or TLSConfig()

    async def generate(self, prompt: str, system: str | None = None) -> str:
        messages: list[dict] = []
        if system is not None:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        payload: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.0,
            "stream": False,
        }

        url = f"{self.base_url}/chat/completions"
        resp = await _post_json(url, payload, self.timeout, self._tls, sync=False)
        data = json.loads(_check(resp, url))
        return data["choices"][0]["message"]["content"].strip()


def embed(
    texts: list[str],
    *,
    base_url: str | None = None,
    model: str | None = None,
    timeout: float = 60.0,
    tls: TLSConfig | None = None,
) -> list[list[float]]:
    """Embed ``texts`` through an OpenAI-compatible ``/embeddings`` endpoint (blocking).

    The endpoint is ``base_url``, else ``PYTHIA_EMBED_BASE_URL``, else ``PYTHIA_LLM_BASE_URL``.
    The model is ``model``, else ``PYTHIA_EMBED_MODEL``, else the granite multilingual
    embedding model. With no endpoint configured, raises :class:`EmbeddingError`.
    """
    base = (
        base_url
        or os.environ.get("PYTHIA_EMBED_BASE_URL")
        or os.environ.get("PYTHIA_LLM_BASE_URL")
    )
    if not base:
        raise EmbeddingError(
            "ds.ask() needs an embeddings endpoint: set PYTHIA_EMBED_BASE_URL (or "
            "PYTHIA_LLM_BASE_URL) to an OpenAI-compatible server such as LM Studio "
            "(http://localhost:1234/v1) with an embedding model loaded."
        )
    name = model or os.environ.get("PYTHIA_EMBED_MODEL") or DEFAULT_EMBED_MODEL
    url = f"{base.rstrip('/')}/embeddings"
    try:
        resp = _post_json(
            url, {"model": name, "input": texts}, timeout, tls or TLSConfig(), sync=True
        )
        data = json.loads(_check(resp, url))["data"]
        by_index = sorted(data, key=lambda item: item["index"])
        vectors = [[float(x) for x in item["embedding"]] for item in by_index]
    except (ConnectorError, KeyError, TypeError, ValueError) as exc:
        raise EmbeddingError(f"embedding request to {url} failed: {exc}") from exc
    if len(vectors) != len(texts):
        raise EmbeddingError(
            f"embedding endpoint returned {len(vectors)} vectors for {len(texts)} texts"
        )
    return vectors


DEFAULT_EMBED_MODEL = "ibm-granite/granite-embedding-97m-multilingual-r2"
