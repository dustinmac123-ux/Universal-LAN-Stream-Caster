#!/usr/bin/env python3
"""Regression tests for critical bug and security fixes from code review."""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import device_backends
import roku_caster


class ReviewFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), roku_caster.RokuCasterHandler)
        cls.port = cls.server.server_port
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_allow_lan = roku_caster.ALLOW_LAN_UI
        self._orig_pin = roku_caster.LAN_PIN
        self._orig_max_tokens = roku_caster.MAX_AUTH_TOKENS
        self._orig_auth_tokens = set(roku_caster.AUTH_TOKENS)
        self._orig_auth_expiry = dict(roku_caster.AUTH_TOKEN_EXPIRY)
        self._orig_pin_failures = dict(roku_caster.PIN_FAILURES)
        self._orig_local_files = dict(roku_caster.LOCAL_FILES)
        self._orig_sub_files = dict(roku_caster.SUBTITLE_FILES)

        roku_caster.ALLOW_LAN_UI = False
        roku_caster.LAN_PIN = ""
        roku_caster.AUTH_TOKENS.clear()
        roku_caster.AUTH_TOKEN_EXPIRY.clear()
        roku_caster.PIN_FAILURES.clear()

    def tearDown(self) -> None:
        roku_caster.ALLOW_LAN_UI = self._orig_allow_lan
        roku_caster.LAN_PIN = self._orig_pin
        roku_caster.MAX_AUTH_TOKENS = self._orig_max_tokens
        roku_caster.AUTH_TOKENS.clear()
        roku_caster.AUTH_TOKENS.update(self._orig_auth_tokens)
        roku_caster.AUTH_TOKEN_EXPIRY.clear()
        roku_caster.AUTH_TOKEN_EXPIRY.update(self._orig_auth_expiry)
        roku_caster.PIN_FAILURES.clear()
        roku_caster.PIN_FAILURES.update(self._orig_pin_failures)
        roku_caster.LOCAL_FILES.clear()
        roku_caster.LOCAL_FILES.update(self._orig_local_files)
        roku_caster.SUBTITLE_FILES.clear()
        roku_caster.SUBTITLE_FILES.update(self._orig_sub_files)
        self._tmpdir.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, http.client.HTTPMessage, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            req_headers = {"Host": f"127.0.0.1:{self.port}"}
            if headers:
                req_headers.update(headers)
            conn.putrequest(method, path, skip_host=True)
            for key, value in req_headers.items():
                conn.putheader(key, value)
            if isinstance(body, str):
                body = body.encode("utf-8")
            if body is not None and "Content-Length" not in req_headers:
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders()
            if body is not None:
                conn.send(body)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, resp.headers, data
        finally:
            conn.close()

    def test_no_duplicate_media_library_js_and_btn_row_css_defined(self) -> None:
        self.assertEqual(roku_caster.HTML_PAGE.count("function renderFoldersManager("), 1)
        self.assertEqual(roku_caster.HTML_PAGE.count("function renderLibrary("), 1)
        self.assertEqual(roku_caster.HTML_PAGE.count("scanLibraryBtn.addEventListener('click'"), 1)
        self.assertIn(".btn-row {", roku_caster.HTML_PAGE)

    def test_local_stream_suffix_range_and_empty_file(self) -> None:
        media_file = Path(self._tmpdir.name) / "sample.mp4"
        media_file.write_bytes(b"0123456789")
        token = roku_caster.register_local_file(media_file)

        status, headers, body = self._request(
            "GET",
            f"/local/{token}/sample.mp4",
            headers={"Range": "bytes=-4"},
        )
        self.assertEqual(status, 206)
        self.assertEqual(body, b"6789")
        self.assertEqual(headers.get("Content-Range"), "bytes 6-9/10")

        empty_file = Path(self._tmpdir.name) / "empty.mp4"
        empty_file.write_bytes(b"")
        empty_token = roku_caster.register_local_file(empty_file)

        status_200, headers_200, body_200 = self._request("GET", f"/local/{empty_token}/empty.mp4")
        self.assertEqual(status_200, 200)
        self.assertEqual(headers_200.get("Content-Length"), "0")
        self.assertEqual(body_200, b"")

        status_416, _, _ = self._request(
            "GET",
            f"/local/{empty_token}/empty.mp4",
            headers={"Range": "bytes=0-0"},
        )
        self.assertEqual(status_416, 416)

    def test_head_subtitle_supported(self) -> None:
        sub_file = Path(self._tmpdir.name) / "movie.vtt"
        sub_file.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nHello\n", encoding="utf-8")
        token = roku_caster.register_subtitle_file(sub_file)

        status, headers, body = self._request("HEAD", f"/sub/{token}/sub.vtt")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertGreater(int(headers.get("Content-Length", "0")), 0)

    def test_capture_chunk_malformed_content_length_returns_400(self) -> None:
        status, _, body = self._request(
            "POST",
            "/api/capture/chunk?job_id=abc",
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": "not-a-number",
            },
        )
        self.assertEqual(status, 400)
        self.assertIn(b"Content-Length", body)

    def test_auth_tokens_fifo_eviction_and_expiry(self) -> None:
        roku_caster.ALLOW_LAN_UI = True
        roku_caster.LAN_PIN = "1234"
        roku_caster.MAX_AUTH_TOKENS = 2
        host = f"192.168.1.50:{self.port}"
        origin = f"http://{host}"

        tokens: list[str] = []
        for _ in range(3):
            status, headers, _ = self._request(
                "POST",
                "/api/auth/pin",
                body=json.dumps({"pin": "1234"}),
                headers={
                    "Host": host,
                    "Origin": origin,
                    "Content-Type": "application/json",
                },
            )
            self.assertEqual(status, 200)
            cookie = headers.get("Set-Cookie") or ""
            tok = cookie.split("caster_auth=", 1)[1].split(";", 1)[0]
            tokens.append(tok)

        # Oldest token evicted, newer two remain valid
        self.assertNotIn(tokens[0], roku_caster.AUTH_TOKENS)
        self.assertIn(tokens[1], roku_caster.AUTH_TOKENS)
        self.assertIn(tokens[2], roku_caster.AUTH_TOKENS)

        # Expiring a token causes it to be rejected on next check
        roku_caster.AUTH_TOKEN_EXPIRY[tokens[1]] = time.monotonic() - 1.0
        with mock.patch.object(roku_caster.RokuCasterHandler, "_is_loopback_client", return_value=False):
            status, _, _ = self._request(
                "GET",
                "/api/state",
                headers={
                    "Host": host,
                    "Cookie": f"caster_auth={tokens[1]}",
                },
            )
            self.assertEqual(status, 401)
            self.assertNotIn(tokens[1], roku_caster.AUTH_TOKENS)

    def test_ssdp_and_dlna_urls_reject_non_lan_targets(self) -> None:
        with self.assertRaises(ValueError):
            device_backends.validate_lan_http_url("http://8.8.8.8:8060/desc.xml")
        with self.assertRaises(ValueError):
            device_backends.validate_lan_http_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            device_backends.validate_lan_http_url("http://evil.example/desc.xml")

        # Valid LAN URL passes
        self.assertEqual(
            device_backends.validate_lan_http_url("http://192.168.1.25:49152/desc.xml"),
            "http://192.168.1.25:49152/desc.xml",
        )

        # _parse_dlna_device refuses external URL without calling urlopen
        with mock.patch("urllib.request.urlopen") as mock_open:
            self.assertIsNone(device_backends._parse_dlna_device("http://8.8.8.8:1234/desc.xml"))
            mock_open.assert_not_called()

        # _dlna_soap refuses external control URL
        with self.assertRaises(ValueError):
            device_backends._dlna_soap("http://8.8.8.8:1234/ctl", "Play", "<InstanceID>0</InstanceID>")


if __name__ == "__main__":
    unittest.main()
