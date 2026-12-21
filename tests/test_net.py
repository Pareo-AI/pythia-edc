"""pythia._net: the one standard-library HTTP path every outbound call goes through."""

from __future__ import annotations

import json
import socket
import threading

import pytest
from support import FakeServer, Script

from pythia._net import ResponseTooLarge, fetch
from pythia.errors import ConnectorError

CAP = 1024


def test_get_returns_status_headers_body():
    body = b'{"ok": 1}'
    with FakeServer(Script(200, {"Content-Length": str(len(body)), "X-A": "b"}, [body])) as srv:
        resp = fetch("GET", srv.url + "/p?q=1", cap=CAP)
    assert (resp.status, resp.body, resp.headers["x-a"]) == (200, body, "b")
    assert srv.requests[0].path == "/p?q=1"


def test_post_sends_body_and_headers():
    with FakeServer(Script(201, {"Content-Length": "0"}, [])) as srv:
        resp = fetch("POST", srv.url, headers={"X-Api-Key": "k"}, body=b'{"a":1}', cap=CAP)
    assert resp.status == 201
    request = srv.requests[0]
    assert (request.method, request.body, request.headers["X-Api-Key"]) == ("POST", b'{"a":1}', "k")
    assert request.headers["User-Agent"] == "pythia-edc"


def test_redirects_are_not_followed():
    with FakeServer(
        Script(302, {"Location": "http://127.0.0.1:9/elsewhere", "Content-Length": "0"}, []),
    ) as srv:
        resp = fetch("GET", srv.url, cap=CAP)
    assert resp.status == 302
    assert resp.headers["Location"] == "http://127.0.0.1:9/elsewhere"
    assert len(srv.requests) == 1


def test_error_statuses_are_returned_with_their_body():
    with FakeServer(Script(500, {"Content-Length": "4"}, [b"oops"])) as srv:
        resp = fetch("GET", srv.url, cap=CAP)
    assert (resp.status, resp.body) == (500, b"oops")


def test_error_body_can_be_skipped():
    with FakeServer(Script(404, {"Content-Length": "100000"}, [b"x" * 10])) as srv:
        resp = fetch("GET", srv.url, cap=CAP, skip_error_body=True)
    assert (resp.status, resp.body) == (404, b"")


def test_error_bodies_obey_the_cap_too():
    with FakeServer(Script(500, {}, [b"x" * 600, b"y" * 600])) as srv:
        with pytest.raises(ResponseTooLarge):
            fetch("GET", srv.url, cap=CAP)


def test_declared_length_over_cap_fails_before_reading():
    with FakeServer(Script(200, {"Content-Length": "5000"}, [b"x"])) as srv:
        with pytest.raises(ResponseTooLarge) as exc:
            fetch("GET", srv.url, cap=CAP)
    assert exc.value.declared == "5000" and exc.value.status == 200


def test_unparseable_content_length_falls_back_to_the_streamed_check():
    with FakeServer(Script(200, {"Content-Length": "abc"}, [b"x" * 2000])) as srv:
        with pytest.raises((ResponseTooLarge, ConnectorError)):
            fetch("GET", srv.url, cap=CAP)


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "ftp://example.org/x", "gopher://h/", "/etc/passwd"]
)
def test_only_http_and_https_are_allowed(url):
    with pytest.raises(ConnectorError, match="unsupported URL scheme"):
        fetch("GET", url, cap=CAP)


def test_connection_refused_is_a_connector_error():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(ConnectorError, match="failed"):
        fetch("GET", f"http://127.0.0.1:{port}/", cap=CAP)


def test_read_timeout_is_a_connector_error():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    held = []
    threading.Thread(target=lambda: held.append(listener.accept()), daemon=True).start()
    try:
        with pytest.raises(ConnectorError):
            fetch("GET", f"http://127.0.0.1:{listener.getsockname()[1]}/", timeout=0.3, cap=CAP)
    finally:
        for conn, _ in held:
            conn.close()
        listener.close()


def test_truncated_response_is_a_connector_error():
    with FakeServer(Script(200, {"Content-Length": "100"}, [b"short"])) as srv:
        with pytest.raises(ConnectorError):
            fetch("GET", srv.url, cap=CAP)


def test_json_roundtrip_through_edcclient_error_mapping():
    import asyncio

    from pythia._http import EDCClient

    async def go(script):
        with FakeServer(script) as srv:
            return await EDCClient(srv.url + "/management").get("/x")

    payload = json.dumps({"a": 1}).encode()
    ok = Script(200, {"Content-Length": str(len(payload))}, [payload])
    assert asyncio.run(go(ok)) == {"a": 1}
    with pytest.raises(ConnectorError, match="HTTP 401") as exc:
        asyncio.run(go(Script(401, {"Content-Length": "2"}, [b"no"])))
    assert exc.value.status_code == 401 and exc.value.body == "no"
    with pytest.raises(ConnectorError, match="non-JSON"):
        asyncio.run(go(Script(200, {"Content-Length": "3"}, [b"abc"])))
