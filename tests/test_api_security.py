#!/usr/bin/env python3
"""Security tests for control API Origin, Host, and Content-Type validation."""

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

import roku_caster
from state_store import StateStore


class ApiSecurityTests(unittest.TestCase):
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
        self._orig_state_store = roku_caster.STATE_STORE
        self._orig_allow_lan = roku_caster.ALLOW_LAN_UI
        self._orig_pin = roku_caster.LAN_PIN
        self._orig_max_tokens = roku_caster.MAX_AUTH_TOKENS
        self._orig_auth_tokens = set(roku_caster.AUTH_TOKENS)
        self._orig_auth_expiry = dict(getattr(roku_caster, "AUTH_TOKEN_EXPIRY", {}))
        self._orig_pin_failures = dict(roku_caster.PIN_FAILURES)
        self._orig_local_files = dict(roku_caster.LOCAL_FILES)
        self._orig_sub_files = dict(roku_caster.SUBTITLE_FILES)

        roku_caster.STATE_STORE = StateStore(Path(self._tmpdir.name) / "state.json")
        roku_caster.ALLOW_LAN_UI = False
        roku_caster.LAN_PIN = ""
        roku_caster.AUTH_TOKENS.clear()
        if hasattr(roku_caster, "AUTH_TOKEN_EXPIRY"):
            roku_caster.AUTH_TOKEN_EXPIRY.clear()
        roku_caster.PIN_FAILURES.clear()

    def tearDown(self) -> None:
        roku_caster.STATE_STORE = self._orig_state_store
        roku_caster.ALLOW_LAN_UI = self._orig_allow_lan
        roku_caster.LAN_PIN = self._orig_pin
        roku_caster.MAX_AUTH_TOKENS = self._orig_max_tokens
        roku_caster.AUTH_TOKENS.clear()
        roku_caster.AUTH_TOKENS.update(self._orig_auth_tokens)
        if hasattr(roku_caster, "AUTH_TOKEN_EXPIRY"):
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
            if body is not None:
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders()
            if body is not None:
                conn.send(body)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, resp.headers, data
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Origin header enforcement (blocks cross-site browser requests)
    # ------------------------------------------------------------------
    def test_cross_origin_get_rejected(self) -> None:
        status, _, _ = self._request(
            "GET",
            "/api/local/list",
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(status, 403)

    def test_cross_origin_simple_post_cannot_add_folder(self) -> None:
        payload = json.dumps({"path": self._tmpdir.name, "label": "pwned"})
        status, _, _ = self._request(
            "POST",
            "/api/local/folders/add",
            body=payload,
            headers={
                "Origin": "https://evil.example",
                "Content-Type": "text/plain",
            },
        )
        self.assertEqual(status, 403)
        self.assertEqual(roku_caster.STATE_STORE.get_media_folders(), [])

    def test_cross_origin_json_post_rejected(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/stream/stop",
            body="{}",
            headers={
                "Origin": "https://evil.example",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 403)

    def test_cross_origin_pin_post_rejected(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/auth/pin",
            body=json.dumps({"pin": "1234"}),
            headers={
                "Origin": "https://evil.example",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 403)

    def test_null_origin_rejected(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/stream/stop",
            body="{}",
            headers={
                "Origin": "null",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 403)

    def test_cross_origin_options_rejected(self) -> None:
        status, resp_headers, _ = self._request(
            "OPTIONS",
            "/api/cast",
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(status, 403)
        self.assertIsNone(resp_headers.get("Access-Control-Allow-Origin"))

    def test_cross_origin_capture_chunk_rejected(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/capture/chunk?job_id=abc",
            body=b"\x00\x01\x02",
            headers={
                "Origin": "https://evil.example",
                "Content-Type": "application/octet-stream",
            },
        )
        self.assertEqual(status, 403)

    def test_other_lan_ip_origin_rejected(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/stream/stop",
            body="{}",
            headers={
                "Host": f"192.168.1.50:{self.port}",
                "Origin": "http://192.168.1.99",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 403)

    # ------------------------------------------------------------------
    # Host header enforcement (blocks DNS rebinding)
    # ------------------------------------------------------------------
    def test_dns_rebinding_host_get_rejected(self) -> None:
        status, _, _ = self._request(
            "GET",
            "/api/local/list",
            headers={"Host": f"evil.example:{self.port}"},
        )
        self.assertEqual(status, 403)

    def test_dns_rebinding_host_and_matching_origin_rejected(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/stream/stop",
            body="{}",
            headers={
                "Host": f"evil.example:{self.port}",
                "Origin": f"http://evil.example:{self.port}",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 403)

    def test_dns_rebinding_localhost_prefix_domain_rejected(self) -> None:
        status, _, _ = self._request(
            "GET",
            "/api/state",
            headers={"Host": f"localhost.evil.example:{self.port}"},
        )
        self.assertEqual(status, 403)

    def test_dns_rebinding_pin_endpoint_rejected(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/auth/pin",
            body=json.dumps({"pin": "0000"}),
            headers={
                "Host": f"evil.example:{self.port}",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 403)

    # ------------------------------------------------------------------
    # Content-Type enforcement on JSON POSTs
    # ------------------------------------------------------------------
    def test_post_text_plain_rejected(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/stream/stop",
            body="{}",
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 415)

    def test_post_form_urlencoded_rejected(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/local/folders/add",
            body="path=/tmp",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 415)
        self.assertEqual(roku_caster.STATE_STORE.get_media_folders(), [])

    def test_post_missing_content_type_rejected(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/stream/stop",
            body="{}",
        )
        self.assertEqual(status, 415)

    def test_pin_post_non_json_rejected(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/auth/pin",
            body="pin=1234",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 415)

    # ------------------------------------------------------------------
    # Legitimate flows (local UI, Phone Remote, extensions, capture, TV)
    # ------------------------------------------------------------------
    def test_localhost_get_and_json_post_allowed(self) -> None:
        status, _, _ = self._request(
            "GET",
            "/api/capabilities",
            headers={"Host": f"localhost:{self.port}"},
        )
        self.assertEqual(status, 200)

        status, resp_headers, _ = self._request(
            "POST",
            "/api/stream/stop",
            body="{}",
            headers={
                "Host": f"localhost:{self.port}",
                "Origin": f"http://localhost:{self.port}",
                "Content-Type": "application/json; charset=utf-8",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            resp_headers.get("Access-Control-Allow-Origin"),
            f"http://localhost:{self.port}",
        )

    def test_phone_remote_lan_ip_host_and_same_origin_allowed(self) -> None:
        host = f"192.168.1.50:{self.port}"
        origin = f"http://{host}"
        status, _, _ = self._request(
            "GET",
            "/api/capabilities",
            headers={"Host": host},
        )
        self.assertEqual(status, 200)

        status, resp_headers, _ = self._request(
            "POST",
            "/api/stream/stop",
            body="{}",
            headers={
                "Host": host,
                "Origin": origin,
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(resp_headers.get("Access-Control-Allow-Origin"), origin)

    def test_ipv6_loopback_host_and_origin_allowed(self) -> None:
        host = f"[::1]:{self.port}"
        origin = f"http://{host}"
        status, _, _ = self._request(
            "GET",
            "/api/capabilities",
            headers={"Host": host, "Origin": origin},
        )
        self.assertEqual(status, 200)

    def test_chrome_and_firefox_extensions_allowed(self) -> None:
        for ext_origin in (
            "chrome-extension://abcdefghijklmnopabcdefghijklmnop",
            "moz-extension://12345678-1234-1234-1234-123456789abc",
        ):
            status, resp_headers, _ = self._request(
                "OPTIONS",
                "/api/cast",
                headers={"Origin": ext_origin},
            )
            self.assertEqual(status, 204, ext_origin)
            self.assertEqual(resp_headers.get("Access-Control-Allow-Origin"), ext_origin)

            status, resp_headers, _ = self._request(
                "GET",
                "/api/state",
                headers={"Origin": ext_origin},
            )
            self.assertEqual(status, 200, ext_origin)
            self.assertEqual(resp_headers.get("Access-Control-Allow-Origin"), ext_origin)

    def test_capture_chunk_binary_upload_exception_allowed(self) -> None:
        status, _, body = self._request(
            "POST",
            "/api/capture/chunk?job_id=nonexistent",
            body=b"\x1a\x45\xdf\xa3",
            headers={
                "Host": f"127.0.0.1:{self.port}",
                "Origin": f"http://127.0.0.1:{self.port}",
                "Content-Type": "application/octet-stream",
            },
        )
        # Reaches chunk handler (400 because job_id does not exist), NOT 403/415.
        self.assertEqual(status, 400, body.decode("utf-8", errors="replace"))

    def test_media_endpoints_not_blocked_for_tv(self) -> None:
        status, _, _ = self._request(
            "GET",
            "/hls/missing/index.m3u8",
            headers={"Host": f"192.168.1.50:{self.port}"},
        )
        self.assertEqual(status, 404)

    def test_non_object_json_body_returns_400(self) -> None:
        status, _, _ = self._request(
            "POST",
            "/api/local/folders/add",
            body="[]",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)

    def test_html_and_api_security_headers(self) -> None:
        status, headers, _ = self._request(
            "GET",
            "/",
            headers={"Host": f"localhost:{self.port}"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")

        status, api_headers, _ = self._request(
            "GET",
            "/api/capabilities",
            headers={"Host": f"localhost:{self.port}"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(api_headers.get("X-Content-Type-Options"), "nosniff")

    def test_pin_auth_flow_with_lan_ui_enabled(self) -> None:
        roku_caster.ALLOW_LAN_UI = True
        roku_caster.LAN_PIN = "4321"
        host = f"192.168.1.50:{self.port}"
        origin = f"http://{host}"

        status, _, _ = self._request(
            "POST",
            "/api/auth/pin",
            body=json.dumps({"pin": "0000"}),
            headers={
                "Host": host,
                "Origin": origin,
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 401)

        status, resp_headers, _ = self._request(
            "POST",
            "/api/auth/pin",
            body=json.dumps({"pin": "4321"}),
            headers={
                "Host": host,
                "Origin": origin,
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 200)
        cookie = resp_headers.get("Set-Cookie") or ""
        self.assertIn("caster_auth=", cookie)
        self.assertIn("HttpOnly", cookie)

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

        # Oldest token evicted; newer two remain valid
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

    def test_pin_failures_bounded_and_locked(self) -> None:
        self.assertTrue(hasattr(roku_caster, "AUTH_LOCK"))
        self.assertTrue(hasattr(roku_caster, "MAX_PIN_FAILURE_ENTRIES"))

        roku_caster.ALLOW_LAN_UI = True
        roku_caster.LAN_PIN = "1234"
        host = f"192.168.1.50:{self.port}"
        origin = f"http://{host}"
        cap = roku_caster.MAX_PIN_FAILURE_ENTRIES

        # Seed PIN_FAILURES up to the cap with oldest active entries
        for idx in range(cap):
            roku_caster.PIN_FAILURES[f"10.0.{idx // 256}.{idx % 256}"] = (1, 0.0)

        status, _, _ = self._request(
            "POST",
            "/api/auth/pin",
            body=json.dumps({"pin": "0000"}),
            headers={
                "Host": host,
                "Origin": origin,
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 401)
        self.assertLessEqual(len(roku_caster.PIN_FAILURES), cap)
        self.assertNotIn("10.0.0.0", roku_caster.PIN_FAILURES)
        self.assertIn("127.0.0.1", roku_caster.PIN_FAILURES)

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

        status_416_suffix, _, _ = self._request(
            "GET",
            f"/local/{empty_token}/empty.mp4",
            headers={"Range": "bytes=-4"},
        )
        self.assertEqual(status_416_suffix, 416)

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


if __name__ == "__main__":
    unittest.main()
