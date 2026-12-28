import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from libs.transcript.limiter import EgressLimiter
from libs.transcript.panel import (
    collect_cues,
    detect_language,
    encode_panel_params,
    fetch_panel_transcript,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    ("video_id", "expected"),
    [
        ("WLPBxfKEHkU", "qgkPCgtXTFBCeGZLRUhrVRgB"),
        ("4U6uNznuO98", "qgkPCgs0VTZ1TnpudU85OBgB"),
    ],
)
def test_encode_panel_params_matches_known_vectors(video_id, expected):
    assert encode_panel_params(video_id) == expected


def test_collect_cues_reads_every_section_and_skips_chapters():
    payload = json.loads((FIXTURES_DIR / "panel_response.json").read_text(encoding="utf-8"))

    cues = collect_cues(payload)

    assert [cue.text for cue in cues] == ["第一句", "第二句", "第二段"]
    assert [cue.timestamp for cue in cues] == ["0:00", "0:05", "1:00"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("大家好，今天我们来聊聊人工智能。", "zh-Hans"),
        ("Hello everyone, welcome back to the channel.", "en"),
        ("[音楽]", "en"),
    ],
)
def test_detect_language(text, expected):
    assert detect_language(text) == expected


class PanelFixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.server.watch_page is None:
            self.send_error(429)
            return
        if not self.path.startswith("/watch"):
            self.send_error(404)
            return
        self._send(self.server.watch_page, "text/html; charset=utf-8")

    def do_POST(self):
        if not self.path.startswith("/youtubei/v1/get_panel"):
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        self.server.last_panel_request = json.loads(self.rfile.read(length))
        self._send(self.server.panel_response, "application/json")

    def _send(self, body: str, content_type: str) -> None:
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        pass


def _start_fixture_server() -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), PanelFixtureHandler)
    server.watch_page = (FIXTURES_DIR / "panel_watch_page.html").read_text(encoding="utf-8")
    server.panel_response = (FIXTURES_DIR / "panel_response.json").read_text(encoding="utf-8")
    server.last_panel_request = None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_fetch_panel_transcript_end_to_end():
    server = _start_fixture_server()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        with httpx.Client(timeout=5) as client:
            text = fetch_panel_transcript("WLPBxfKEHkU", base_url, client)
    finally:
        server.shutdown()
        server.server_close()

    assert text == "第一句 第二句 第二段"
    assert server.last_panel_request["panelId"] == "PAmodern_transcript_view"
    assert server.last_panel_request["params"] == encode_panel_params("WLPBxfKEHkU")
    assert server.last_panel_request["context"]["client"]["clientVersion"] == "2.20250101.00.00"


def test_panel_rate_limit_stops_before_post(tmp_path):
    server = _start_fixture_server()
    server.watch_page = None
    limiter = EgressLimiter(state_path=tmp_path / "state.json")
    try:
        with httpx.Client(timeout=5, trust_env=False) as client:
            url = f"http://127.0.0.1:{server.server_port}"
            assert fetch_panel_transcript("WLPBxfKEHkU", url, client, limiter) is None
    finally:
        server.shutdown()
        server.server_close()
    assert limiter.wait_seconds() > 0
    assert server.last_panel_request is None
