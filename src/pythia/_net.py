"""Standard-library HTTP client used by every outbound call (no third-party packages).

One blocking function, :func:`fetch`, built on ``urllib.request``. Async callers run it
through :func:`afetch` (``asyncio.to_thread``). Rules it keeps:

- only ``http`` and ``https`` URLs (a provider-supplied ``file:`` or ``ftp:`` endpoint is refused);
- redirects are never followed: a 3xx comes back as a plain response;
- the body is read in chunks and aborted past ``cap`` bytes (memory-DoS guard);
- TLS verification, a CA bundle and a client certificate come from a ``TLSConfig``;
- every transport failure becomes a :class:`~pythia.errors.ConnectorError`.
"""

from __future__ import annotations

import asyncio
import http.client
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from email.message import Message
from urllib.parse import urlsplit

from .errors import ConnectorError

_CHUNK = 64 * 1024
_USER_AGENT = "pythia-edc"


class ResponseTooLarge(Exception):
    """The body is over the cap. ``declared`` is the Content-Length when that was the trigger."""

    def __init__(self, status: int, declared: str | None = None) -> None:
        super().__init__("response over the size cap")
        self.status = status
        self.declared = declared


@dataclass(frozen=True)
class Response:
    status: int
    headers: Message
    body: bytes


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:  # type: ignore[override]
        return None


def _opener(context: ssl.SSLContext | None) -> urllib.request.OpenerDirector:
    handlers: list[urllib.request.BaseHandler] = [_NoRedirect()]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)


def _read_capped(resp: object, status: int, headers: Message, cap: int) -> bytes:
    declared = headers.get("Content-Length")
    if declared is not None:
        try:
            if int(declared) > cap:
                raise ResponseTooLarge(status, declared)
        except ValueError:
            pass  # unparseable header: fall through to the streamed check
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = resp.read(_CHUNK)  # type: ignore[attr-defined]
        if not chunk:
            break
        total += len(chunk)
        if total > cap:
            raise ResponseTooLarge(status)
        chunks.append(chunk)
    if declared is not None and declared.isdigit() and total < int(declared):
        # The server closed early: a short body must never pass as the whole answer.
        raise http.client.IncompleteRead(b"", int(declared) - total)
    return b"".join(chunks)


def fetch(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 30.0,
    context: ssl.SSLContext | None = None,
    cap: int,
    skip_error_body: bool = False,
) -> Response:
    """Send one request and return the (size-capped) response.

    Raises ``ConnectorError`` when the request cannot be made or fails in transit and
    ``ResponseTooLarge`` when the body is over ``cap``. A 4xx/5xx is *not* an exception
    here: the caller decides. With ``skip_error_body`` the body of a 4xx/5xx is not read.
    """
    scheme = urlsplit(url).scheme.lower()
    if scheme not in ("http", "https"):
        raise ConnectorError(f"unsupported URL scheme {scheme!r} in {url}")
    all_headers = {"User-Agent": _USER_AGENT, "Accept": "*/*", **(headers or {})}
    req = urllib.request.Request(url, data=body, method=method, headers=all_headers)
    try:
        try:
            with _opener(context).open(req, timeout=timeout) as resp:
                return Response(
                    resp.status, resp.headers, _read_capped(resp, resp.status, resp.headers, cap)
                )
        except urllib.error.HTTPError as err:  # 3xx (no redirect) and 4xx/5xx
            with err:
                if skip_error_body and err.code >= 400:
                    return Response(err.code, err.headers, b"")
                body_bytes = _read_capped(err, err.code, err.headers, cap)
                return Response(err.code, err.headers, body_bytes)
    except (ConnectorError, ResponseTooLarge):
        raise
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ConnectorError(f"request to {url} failed: {reason}") from exc


async def afetch(*args: object, **kwargs: object) -> Response:
    return await asyncio.to_thread(fetch, *args, **kwargs)  # type: ignore[arg-type]
