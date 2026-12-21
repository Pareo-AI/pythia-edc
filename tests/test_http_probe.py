"""The probe that replaces curl in the demo scripts and the container health checks."""

import http.server
import os
import sys
import threading

import pytest

sys.path.insert(
    0,
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "demo", "lib"),
)
import http_probe  # noqa: E402


class _Handler(http.server.BaseHTTPRequestHandler):
    seen: dict = {}

    def _answer(self):
        length = int(self.headers.get("Content-Length") or 0)
        _Handler.seen = {
            "method": self.command,
            "key": self.headers.get("X-Api-Key"),
            "body": self.rfile.read(length).decode(),
        }
        code = 400 if self.path == "/bad" else 200
        self.send_response(code)
        self.end_headers()

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


@pytest.fixture
def base_url():
    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_2xx_succeeds_and_prints_status(base_url, capsys):
    assert http_probe.main([base_url + "/"]) == 0
    assert capsys.readouterr().out.strip() == "200"
    assert _Handler.seen["method"] == "GET"


def test_non_2xx_fails_unless_any(base_url, capsys):
    assert http_probe.main([base_url + "/bad"]) == 1
    assert http_probe.main([base_url + "/bad", "--any"]) == 0
    assert capsys.readouterr().out.split() == ["400", "400"]


def test_data_makes_a_post_with_headers(base_url):
    code = http_probe.main([base_url + "/", "-H", "X-Api-Key: password", "--data", '{"a":1}'])
    assert code == 0
    assert _Handler.seen == {"method": "POST", "key": "password", "body": '{"a":1}'}


def test_unreachable_server_fails_even_with_any():
    assert http_probe.main(["http://127.0.0.1:9/", "--any", "--timeout", "1"]) == 1
