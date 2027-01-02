"""H1: the Jev client's real transport bounds a whole request over a loopback server."""

from __future__ import annotations

import http.server
import threading
import time
from typing import cast

import pytest

from raidar.judge.client import RequestsTransport
from tests.jev_support import TransportTimeoutError

pytestmark = pytest.mark.slow


class _TrickleServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int]) -> None:
        self.stop = threading.Event()
        super().__init__(address, _TrickleHandler)


class _TrickleHandler(http.server.BaseHTTPRequestHandler):
    """Answers 200, then sends one byte every 50 ms until stopped or 40 bytes sent."""

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Length", "40")
        self.end_headers()
        stop = cast("_TrickleServer", self.server).stop
        for _ in range(40):
            try:
                self.wfile.write(b" ")
                self.wfile.flush()
            except OSError:
                return
            if stop.wait(0.05):
                return

    def log_message(self, *_args: object) -> None:
        return


def test_requests_transport_timeout_bounds_the_whole_request_not_each_read() -> None:
    server = _TrickleServer(("127.0.0.1", 0))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/decisions"
        started = time.monotonic()
        with pytest.raises(TransportTimeoutError):
            RequestsTransport().post(url, headers={}, body=b"{}", timeout_s=0.4)
        assert time.monotonic() - started < 1.0
    finally:
        server.stop.set()
        server.shutdown()
        server.server_close()
