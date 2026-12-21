"""Internal HTTP session with EDC auth and error handling (standard library only)."""

from __future__ import annotations

import json

from ._net import Response, ResponseTooLarge, afetch
from .config import DEFAULT_MAX_RESPONSE_BYTES, TLSConfig
from .errors import ConnectorError


class EDCClient:
    """
    Thin async client for the EDC Management API, on ``urllib`` in a worker thread.

    Handles:
    - Auth header injection
    - Content-Type / Accept headers
    - HTTP error -> ConnectorError mapping (transport failures too)
    - A hard cap on the response body size (memory-DoS guard): responses are
      read in chunks and aborted past ``max_response_bytes``. Catalog payloads are
      proxied provider data and thus attacker-influenced, so the management
      plane is capped too, not just the data-plane fetch.
    - No redirects are followed.
    """

    def __init__(
        self,
        management_url: str,
        api_key: str = "password",
        api_key_header: str = "X-Api-Key",
        timeout: float = 30.0,
        tls: TLSConfig | None = None,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    ) -> None:
        # Normalise: strip trailing slash
        self.base_url = management_url.rstrip("/")
        self.max_response_bytes = max_response_bytes
        self.timeout = timeout
        self._tls = tls or TLSConfig()
        self._context = self._tls.ssl_context()
        self._headers = {
            api_key_header: api_key,
            "Content-Type": "application/json",
        }

    async def post(self, path: str, body: dict) -> dict:
        return await self._request("POST", path, json_body=body)

    async def get(self, path: str) -> dict:
        return await self._request("GET", path)

    async def _request(self, method: str, path: str, *, json_body: dict | None = None) -> dict:
        url = f"{self.base_url}{path}"
        data = (
            None
            if json_body is None
            else json.dumps(json_body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        )
        try:
            resp = await afetch(
                method,
                url,
                headers=self._headers,
                body=data,
                timeout=self.timeout,
                context=self._context,
                cap=self.max_response_bytes,
            )
        except ResponseTooLarge as big:
            if big.declared is not None:
                raise ConnectorError(
                    f"EDC response from {url} declares {big.declared} bytes, over the "
                    f"{self.max_response_bytes}-byte cap",
                    status_code=big.status,
                ) from None
            raise ConnectorError(
                f"EDC response from {url} exceeded the {self.max_response_bytes}-byte cap",
                status_code=big.status,
            ) from None
        return self._parse(resp, url)

    def _parse(self, resp: Response, url: str) -> dict:
        raw = resp.body
        if resp.status >= 400:
            body = raw[:500].decode("utf-8", errors="replace")
            raise ConnectorError(
                f"EDC returned HTTP {resp.status} for {url}",
                status_code=resp.status,
                body=body,
            )
        try:
            return json.loads(raw)
        except ValueError as exc:
            snippet = raw[:200].decode("utf-8", errors="replace")
            raise ConnectorError(
                f"EDC returned non-JSON response from {url}: {snippet}"
            ) from exc

    async def aclose(self) -> None:
        """Nothing to release: each request opens and closes its own connection."""

    async def __aenter__(self) -> EDCClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()
