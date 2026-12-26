#!/usr/bin/env python3
"""Unit tests for core modules: StateStore, HlsRemuxManager, M3U parser, device_backends, and static serving."""

from __future__ import annotations

import http.client
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import caster
import device_backends as backends
import roku_caster
from hls_manager import HlsRemuxManager, probe_media_codecs, sanitize_headers, validate_http_url
from state_store import StateStore


class BackwardsCompatibilityTests(unittest.TestCase):
    def test_roku_caster_shim_is_caster_module(self) -> None:
        self.assertIs(roku_caster, caster)


class StateStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.state_path = Path(self._tmpdir.name) / "state.json"
        self.store = StateStore(self.state_path)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_favorites_add_dedup_remove_and_persistence(self) -> None:
        self.store.add_favorite("Video A", "https://example.com/a.mp4", "web")
        self.store.add_favorite("Video B", "https://example.com/b.mp4", "web")
        # Adding same URL again moves it to front without duplicating
        self.store.add_favorite("Video A Updated", "https://example.com/a.mp4", "web")

        snap = self.store.snapshot()
        self.assertEqual(len(snap["favorites"]), 2)
        self.assertEqual(snap["favorites"][0]["title"], "Video A Updated")

        # Reload from disk
        reloaded = StateStore(self.state_path)
        self.assertEqual(len(reloaded.snapshot()["favorites"]), 2)

        fav_id = snap["favorites"][0]["id"]
        self.store.remove_favorite(fav_id)
        self.assertEqual(len(self.store.snapshot()["favorites"]), 1)

    def test_queue_fifo_pop_and_clear(self) -> None:
        self.store.add_queue("First", "https://example.com/1.mp4", "web")
        self.store.add_queue("Second", "https://example.com/2.mp4", "web")

        nxt = self.store.pop_queue()
        self.assertIsNotNone(nxt)
        self.assertEqual(nxt["title"], "First")
        self.assertEqual(len(self.store.snapshot()["queue"]), 1)

        self.store.clear_queue()
        self.assertIsNone(self.store.pop_queue())

    def test_history_and_media_folders(self) -> None:
        self.store.add_history("Clip", "https://example.com/clip.mp4", "web", "roku", "yt-dlp")
        self.assertEqual(len(self.store.snapshot()["history"]), 1)
        self.store.clear_history()
        self.assertEqual(self.store.snapshot()["history"], [])

        folders = self.store.add_media_folder(self._tmpdir.name, "Temp Media")
        self.assertEqual(len(folders), 1)
        self.assertEqual(folders[0]["label"], "Temp Media")
        folders = self.store.remove_media_folder(self._tmpdir.name)
        self.assertEqual(folders, [])


class M3uParserTests(unittest.TestCase):
    def test_parse_m3u_playlist_extracts_metadata_and_skips_unsafe_urls(self) -> None:
        sample = """#EXTM3U
#EXTINF:-1 tvg-logo="https://img.example/1.png" group-title="News",World News HD
https://stream.example/news.m3u8
#EXTINF:-1 group-title="Sports",Local File Attempt
file:///etc/passwd
#EXTINF:-1,Plain Channel
http://stream.example/plain.mp4
"""
        channels = caster.parse_m3u_playlist(sample)
        self.assertEqual(len(channels), 2)
        self.assertEqual(channels[0]["name"], "World News HD")
        self.assertEqual(channels[0]["group"], "News")
        self.assertEqual(channels[0]["logo"], "https://img.example/1.png")
        self.assertEqual(channels[0]["url"], "https://stream.example/news.m3u8")
        self.assertEqual(channels[1]["name"], "Plain Channel")
        self.assertEqual(channels[1]["url"], "http://stream.example/plain.mp4")


class HlsManagerAndSanitizerTests(unittest.TestCase):
    def test_sanitize_headers_strips_crlf_and_blocks_disallowed(self) -> None:
        clean = sanitize_headers(
            {
                "Referer": "https://example.com/watch\r\nX-Injected: evil",
                "User-Agent": "TestAgent/1.0",
                "Authorization": "Bearer secret",
                "Cookie": "session=123",
            }
        )
        self.assertEqual(clean["Referer"], "https://example.com/watchX-Injected: evil")
        self.assertEqual(clean["User-Agent"], "TestAgent/1.0")
        self.assertNotIn("Authorization", clean)
        self.assertNotIn("Cookie", clean)

    def test_validate_http_url_rejects_non_http_schemes(self) -> None:
        self.assertEqual(validate_http_url("https://example.com/a.m3u8"), "https://example.com/a.m3u8")
        for bad in ("file:///etc/passwd", "javascript:alert(1)", "ftp://example.com/a.mp4", "not-a-url"):
            with self.assertRaises(ValueError):
                validate_http_url(bad)

    def test_hls_manager_idle_and_path_traversal_guards(self) -> None:
        mgr = HlsRemuxManager()
        st = mgr.status()
        self.assertFalse(st["active"])
        self.assertIsNone(st["job_id"])

        for bad_name in ("../secret.txt", "sub/index.m3u8", "index.txt", "..\\index.m3u8"):
            self.assertIsNone(mgr.get_file("anyjob", bad_name))

        with self.assertRaises(RuntimeError):
            mgr.write_capture_chunk("missing", b"data")

    def test_ffprobe_passes_option_terminator(self) -> None:
        from unittest import mock

        fake_proc = mock.Mock(
            returncode=0,
            stdout='{"streams":[{"codec_type":"video","codec_name":"h264"},{"codec_type":"audio","codec_name":"aac"}]}',
        )
        with mock.patch("hls_manager.shutil.which", return_value="/usr/bin/ffprobe"), mock.patch(
            "hls_manager.subprocess.run", return_value=fake_proc
        ) as mock_run:
            codecs = probe_media_codecs("-leading-dash.mp4")

        self.assertEqual(codecs, ("h264", "aac"))
        cmd = mock_run.call_args[0][0]
        self.assertEqual(cmd[-2:], ["--", "-leading-dash.mp4"])

    def test_ytdlp_and_streamlink_cli_pass_option_terminator(self) -> None:
        from unittest import mock

        yt_proc = mock.Mock(returncode=0, stdout='{"title":"Demo","url":"https://cdn.example/v.mp4"}', stderr="")
        with mock.patch("caster.shutil.which", return_value="/usr/bin/yt-dlp"), mock.patch(
            "caster.subprocess.run", return_value=yt_proc
        ) as mock_run:
            caster._extract_ytdlp_cli("https://example.com/watch?v=1", "best")
        yt_cmd = mock_run.call_args[0][0]
        self.assertEqual(yt_cmd[-2:], ["--", "https://example.com/watch?v=1"])

        sl_proc = mock.Mock(returncode=0, stdout="https://cdn.example/live.m3u8\n", stderr="")
        with mock.patch.dict(sys.modules, {"streamlink": None}), mock.patch(
            "caster.shutil.which", return_value="/usr/bin/streamlink"
        ), mock.patch("caster.subprocess.run", return_value=sl_proc) as mock_run:
            caster.extract_with_streamlink("https://example.com/live")
        sl_cmd = mock_run.call_args[0][0]
        self.assertEqual(sl_cmd[-3:], ["--", "https://example.com/live", "best"])

    def test_detect_hw_encoder_cross_platform(self) -> None:
        from unittest import mock
        import hls_manager

        orig_cache = hls_manager.HW_ENCODER_CACHE
        try:
            # macOS Apple Silicon / Intel VideoToolbox
            hls_manager.HW_ENCODER_CACHE = None
            with mock.patch("hls_manager.shutil.which", return_value="/usr/bin/ffmpeg"), mock.patch(
                "hls_manager.sys.platform", "darwin"
            ), mock.patch("hls_manager.subprocess.check_output", return_value=" V..... h264_videotoolbox\n"):
                self.assertEqual(hls_manager.detect_hw_encoder(), "h264_videotoolbox")

            # Windows AMD AMF
            hls_manager.HW_ENCODER_CACHE = None
            with mock.patch("hls_manager.shutil.which", return_value="C:\\ffmpeg.exe"), mock.patch(
                "hls_manager.sys.platform", "win32"
            ), mock.patch("hls_manager.subprocess.check_output", return_value=" V..... h264_amf\n"):
                self.assertEqual(hls_manager.detect_hw_encoder(), "h264_amf")

            # Raspberry Pi / ARM Linux V4L2 M2M (/dev/video11)
            hls_manager.HW_ENCODER_CACHE = None
            with mock.patch("hls_manager.shutil.which", return_value="/usr/bin/ffmpeg"), mock.patch(
                "hls_manager.sys.platform", "linux"
            ), mock.patch(
                "hls_manager.subprocess.check_output", return_value=" V..... h264_v4l2m2m\n"
            ), mock.patch(
                "hls_manager.Path.exists", side_effect=lambda self_p: str(self_p) == "/dev/video11", autospec=True
            ):
                self.assertEqual(hls_manager.detect_hw_encoder(), "h264_v4l2m2m")

            # Fallback to software libx264
            hls_manager.HW_ENCODER_CACHE = None
            with mock.patch("hls_manager.shutil.which", return_value="/usr/bin/ffmpeg"), mock.patch(
                "hls_manager.sys.platform", "linux"
            ), mock.patch("hls_manager.subprocess.check_output", return_value=" V..... libx264\n"):
                self.assertEqual(hls_manager.detect_hw_encoder(), "libx264")
        finally:
            hls_manager.HW_ENCODER_CACHE = orig_cache

    def test_parse_m3u_playlist_sanitizes_urls_logos_and_resets_meta(self) -> None:
        m3u = (
            '#EXTM3U\n'
            '#EXTINF:-1 tvg-logo="javascript:alert(1)" group-title="Bad",Evil Entry\n'
            'file:///etc/passwd\n'
            'https://streams.example/bare.m3u8\n'
            '#EXTINF:-1 tvg-logo="javascript:alert(2)" group-title="Live",Good Channel\n'
            'https://streams.example/good.m3u8\n'
            '#EXTINF:-1 tvg-logo="https://img.example/logo.png" group-title="News",News HD\n'
            'https://streams.example/news.m3u8\n'
        )
        chans = caster.parse_m3u_playlist(m3u)
        self.assertEqual(len(chans), 3)
        # Bare URL after rejected file:// entry must NOT inherit stale Evil Entry metadata
        self.assertEqual(chans[0]["name"], "bare.m3u8")
        self.assertEqual(chans[0]["group"], "")
        self.assertEqual(chans[0]["logo"], "")
        # Unsafe javascript: logo stripped while channel stays valid
        self.assertEqual(chans[1]["name"], "Good Channel")
        self.assertEqual(chans[1]["logo"], "")
        # Safe https:// logo preserved
        self.assertEqual(chans[2]["logo"], "https://img.example/logo.png")


class DeviceBackendsTests(unittest.TestCase):
    def test_validate_lan_ip(self) -> None:
        self.assertEqual(backends.validate_lan_ip("192.168.1.42"), "192.168.1.42")
        self.assertEqual(backends.validate_lan_ip("10.0.0.5"), "10.0.0.5")
        self.assertEqual(backends.validate_lan_ip("127.0.0.1"), "127.0.0.1")
        for bad in ("8.8.8.8", "1.1.1.1", "evil.example", "192.168.1.1; rm -rf /", ""):
            with self.assertRaises(ValueError):
                backends.validate_lan_ip(bad)

    def test_detect_native_roku_app(self) -> None:
        yt = backends.detect_native_roku_app("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertIsNotNone(yt)
        self.assertEqual(yt["app_id"], "837")
        self.assertEqual(yt["content_id"], "dQw4w9WgXcQ")

        yt_short = backends.detect_native_roku_app("https://youtu.be/dQw4w9WgXcQ")
        self.assertIsNotNone(yt_short)
        self.assertEqual(yt_short["content_id"], "dQw4w9WgXcQ")

        vimeo = backends.detect_native_roku_app("https://vimeo.com/123456789")
        self.assertIsNotNone(vimeo)
        self.assertEqual(vimeo["app_id"], "13842")

        self.assertIsNone(backends.detect_native_roku_app("https://example.com/video.mp4"))

    def test_mime_for_format(self) -> None:
        self.assertEqual(backends._mime_for_format("hls"), "application/x-mpegurl")
        self.assertEqual(backends._mime_for_format("mp4"), "video/mp4")

    def test_ssdp_and_dlna_reject_non_lan_and_cap_reads(self) -> None:
        from unittest import mock

        with mock.patch("urllib.request.urlopen") as mock_open:
            self.assertIsNone(backends._parse_dlna_device("http://8.8.8.8:1234/desc.xml"))
            mock_open.assert_not_called()

        with mock.patch("urllib.request.urlopen") as mock_open:
            with self.assertRaises(ValueError):
                backends._dlna_soap("http://8.8.8.8:1234/ctl", "Play", "<InstanceID>0</InstanceID>")
            mock_open.assert_not_called()

        for bad_url in (
            "http://8.8.8.8:8060/desc.xml",
            "file:///etc/passwd",
            "http://evil.example/desc.xml",
            "https://192.168.1.25/desc.xml",
        ):
            with self.assertRaises(ValueError):
                backends.validate_lan_http_url(bad_url)
        self.assertEqual(
            backends.validate_lan_http_url("http://192.168.1.25:49152/desc.xml"),
            "http://192.168.1.25:49152/desc.xml",
        )

        evil_dlna_xml = (
            b"<root><device><friendlyName>TV</friendlyName><serviceList><service>"
            b"<serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>"
            b"<controlURL>http://8.8.8.8:9999/ctl</controlURL>"
            b"</service></serviceList></device></root>"
        )
        fake_resp = mock.MagicMock()
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.read.return_value = evil_dlna_xml
        with mock.patch("urllib.request.urlopen", return_value=fake_resp):
            self.assertIsNone(backends._parse_dlna_device("http://192.168.1.25:49152/desc.xml"))
        fake_resp.read.assert_called_once_with(backends.MAX_DISCOVERY_XML_BYTES)

        with self.assertRaises(ValueError):
            backends._query_roku_device_info("8.8.8.8")
        roku_resp = mock.MagicMock()
        roku_resp.__enter__.return_value = roku_resp
        roku_resp.read.return_value = b"<device-info><friendly-device-name>Living Room</friendly-device-name></device-info>"
        with mock.patch("urllib.request.urlopen", return_value=roku_resp):
            info = backends._query_roku_device_info("192.168.1.30")
        self.assertEqual(info["name"], "Living Room")
        roku_resp.read.assert_called_once_with(backends.MAX_DISCOVERY_XML_BYTES)

        fake_sock = mock.MagicMock()
        fake_sock.recvfrom.side_effect = [
            (b"HTTP/1.1 200 OK\r\nLOCATION: http://8.8.8.8:8060/\r\n\r\n", ("192.168.1.9", 1900)),
            (b"HTTP/1.1 200 OK\r\nLOCATION: http://192.168.1.30:8060/\r\n\r\n", ("192.168.1.30", 1900)),
            OSError("done"),
        ]
        with mock.patch("device_backends.socket.socket", return_value=fake_sock), mock.patch.object(
            backends, "_query_roku_device_info", side_effect=lambda ip: {"ip": ip}
        ) as mock_query:
            found = backends.discover_rokus(timeout=0.05)
        self.assertEqual(found, [{"ip": "192.168.1.30"}])
        mock_query.assert_called_once_with("192.168.1.30")

        with self.assertRaises(ValueError):
            caster.query_roku_device_info("8.8.8.8")
        fake_sock2 = mock.MagicMock()
        fake_sock2.recvfrom.side_effect = [
            (b"HTTP/1.1 200 OK\r\nLOCATION: http://8.8.8.8:8060/\r\n\r\n", ("192.168.1.9", 1900)),
            (b"HTTP/1.1 200 OK\r\nLOCATION: http://192.168.1.31:8060/\r\n\r\n", ("192.168.1.31", 1900)),
            OSError("done"),
        ]
        with mock.patch("caster.socket.socket", return_value=fake_sock2), mock.patch.object(
            caster, "query_roku_device_info", side_effect=lambda ip: {"ip": ip}
        ) as mock_query2:
            found2 = caster.discover_rokus(timeout=0.05)
        self.assertEqual(found2, [{"ip": "192.168.1.31"}])
        mock_query2.assert_called_once_with("192.168.1.31")


class StaticAssetServingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), caster.RokuCasterHandler)
        cls.port = cls.server.server_port
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def _get(self, path: str, headers: dict[str, str] | None = None) -> tuple[int, http.client.HTTPMessage, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            req_headers = {"Host": f"localhost:{self.port}"}
            if headers:
                req_headers.update(headers)
            conn.request("GET", path, headers=req_headers)
            resp = conn.getresponse()
            return resp.status, resp.headers, resp.read()
        finally:
            conn.close()

    def test_static_css_and_js_served_with_security_headers(self) -> None:
        status, hdrs, body = self._get("/static/style.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", hdrs.get("Content-Type", ""))
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
        self.assertIn(b"--accent", body)

        status, hdrs, body = self._get("/static/app.js")
        self.assertEqual(status, 200)
        self.assertIn("application/javascript", hdrs.get("Content-Type", ""))
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
        self.assertIn(b"loadCapabilities", body)

        status, hdrs, body = self._get("/static/manifest.json")
        self.assertEqual(status, 200)
        self.assertIn("application/manifest+json", hdrs.get("Content-Type", ""))
        import json
        manifest = json.loads(body.decode("utf-8"))
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"], "/")

    def test_mobile_app_projects_present_and_valid_xml(self) -> None:
        import xml.etree.ElementTree as ET

        android_manifest = ROOT_DIR / "android-app" / "app" / "src" / "main" / "AndroidManifest.xml"
        ios_plist = ROOT_DIR / "ios-app" / "UniversalLANCaster" / "Info.plist"
        self.assertTrue(android_manifest.is_file())
        self.assertTrue(ios_plist.is_file())
        ET.parse(android_manifest)
        ET.parse(ios_plist)
        self.assertTrue((ROOT_DIR / "android-app" / "app" / "src" / "main" / "java" / "com" / "universallancaster" / "app" / "MainActivity.kt").is_file())
        self.assertTrue((ROOT_DIR / "ios-app" / "UniversalLANCaster" / "ContentView.swift").is_file())

    def test_static_path_traversal_and_bad_host_blocked(self) -> None:
        status, _, _ = self._get("/static/../caster.py")
        self.assertEqual(status, 404)

        status, _, _ = self._get("/static/app.js", headers={"Host": f"evil.example:{self.port}"})
        self.assertEqual(status, 403)

    def test_no_duplicate_media_library_js_in_app_js(self) -> None:
        status, _, body = self._get("/static/app.js")
        self.assertEqual(status, 200)
        js = body.decode("utf-8")
        self.assertEqual(js.count("function renderFoldersManager("), 1)
        self.assertEqual(js.count("function renderLibrary("), 1)
        self.assertEqual(js.count("scanLibraryBtn.addEventListener('click'"), 1)

    def test_btn_row_css_defined(self) -> None:
        status, _, body = self._get("/static/style.css")
        self.assertEqual(status, 200)
        self.assertIn(b".btn-row {", body)

    def test_roku_remote_ui_and_endpoints(self) -> None:
        import json
        from unittest import mock

        status, _, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn(b'id="rokuRemoteSection"', html)
        self.assertIn(b'data-remote-panel="roku"', html)
        self.assertIn(b'data-remote-panel="chromecast"', html)
        self.assertIn(b'data-remote-panel="appletv"', html)
        self.assertIn(b'data-remote-panel="firetv"', html)
        self.assertNotIn(b'class="remote-grid"', html)
        self.assertIn(b'data-roku-key="Power"', html)
        self.assertIn(b'data-roku-key="Select"', html)
        self.assertIn(b'data-roku-app="netflix"', html)
        self.assertIn(b'id="rokuTextInput"', html)

        with mock.patch.object(backends, "_roku_post") as mock_post:
            # Launch shortcut channel
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request(
                "POST",
                "/api/roku/launch",
                body=json.dumps({"target_ip": "192.168.1.50", "app": "youtube"}),
                headers={"Host": f"localhost:{self.port}", "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertEqual(data["app"], "YouTube")
            mock_post.assert_called_with("192.168.1.50", "/launch/837")

            # Send keyboard text
            mock_post.reset_mock()
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request(
                "POST",
                "/api/roku/text",
                body=json.dumps({"target_ip": "192.168.1.50", "text": "hi!"}),
                headers={"Host": f"localhost:{self.port}", "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertEqual(data["sent"], 3)
            self.assertEqual(mock_post.call_count, 3)

            # Unsupported channel rejected
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request(
                "POST",
                "/api/roku/launch",
                body=json.dumps({"target_ip": "192.168.1.50", "app": "unknown"}),
                headers={"Host": f"localhost:{self.port}", "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 400)


class HttpsListenerTests(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("openssl"), "openssl not installed")
    def test_self_signed_https_server_and_secure_cookie(self) -> None:
        import json
        import os
        import ssl

        orig_allow_lan = caster.ALLOW_LAN_UI
        orig_pin = caster.LAN_PIN
        orig_https_port = caster.HTTPS_PORT
        orig_tokens = set(caster.AUTH_TOKENS)
        orig_failures = dict(caster.PIN_FAILURES)

        with tempfile.TemporaryDirectory() as tmpdir:
            tls_dir = Path(tmpdir) / "tls"
            cert_path, key_path = caster.ensure_self_signed_cert(tls_dir, "192.168.1.50")
            self.assertTrue(cert_path.is_file())
            self.assertTrue(key_path.is_file())
            if os.name != "nt":
                self.assertEqual(os.stat(key_path).st_mode & 0o777, 0o600)

            # Second call with same IP reuses existing files
            cert_mtime = cert_path.stat().st_mtime_ns
            cert_path2, _ = caster.ensure_self_signed_cert(tls_dir, "192.168.1.50")
            self.assertEqual(cert_path2.stat().st_mtime_ns, cert_mtime)

            https_server = caster.create_https_server(
                host="127.0.0.1",
                https_port=0,
                media_http_port=8088,
                cert_path=cert_path,
                key_path=key_path,
            )
            https_port = https_server.server_port
            t = threading.Thread(target=https_server.serve_forever, daemon=True)
            t.start()
            try:
                caster.ALLOW_LAN_UI = True
                caster.LAN_PIN = "7788"
                caster.HTTPS_PORT = https_port
                caster.AUTH_TOKENS.clear()
                caster.PIN_FAILURES.clear()

                client_ctx = ssl.create_default_context()
                client_ctx.check_hostname = False
                client_ctx.verify_mode = ssl.CERT_NONE

                # 1. GET /api/capabilities over HTTPS
                conn = http.client.HTTPSConnection("127.0.0.1", https_port, context=client_ctx, timeout=5)
                conn.request("GET", "/api/capabilities", headers={"Host": f"localhost:{https_port}"})
                resp = conn.getresponse()
                caps = json.loads(resp.read().decode("utf-8"))
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertIn("version", caps)

                # 2. POST /api/auth/pin over HTTPS sets Secure cookie
                conn = http.client.HTTPSConnection("127.0.0.1", https_port, context=client_ctx, timeout=5)
                conn.request(
                    "POST",
                    "/api/auth/pin",
                    body=json.dumps({"pin": "7788"}),
                    headers={
                        "Host": f"192.168.1.50:{https_port}",
                        "Origin": f"https://192.168.1.50:{https_port}",
                        "Content-Type": "application/json",
                    },
                )
                resp = conn.getresponse()
                resp.read()
                cookie = resp.headers.get("Set-Cookie") or ""
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertIn("Secure", cookie)
                self.assertIn("HttpOnly", cookie)

                # 3. GET /api/phone-remote returns https:// URL
                conn = http.client.HTTPSConnection("127.0.0.1", https_port, context=client_ctx, timeout=5)
                conn.request("GET", "/api/phone-remote", headers={"Host": f"localhost:{https_port}"})
                resp = conn.getresponse()
                pr = json.loads(resp.read().decode("utf-8"))
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertTrue(pr["https_enabled"])
                self.assertTrue(pr["lan_url"].startswith("https://"))
                self.assertTrue(pr["lan_url"].endswith(f":{https_port}"))
            finally:
                https_server.shutdown()
                https_server.server_close()
                t.join(timeout=5)
                caster.ALLOW_LAN_UI = orig_allow_lan
                caster.LAN_PIN = orig_pin
                caster.HTTPS_PORT = orig_https_port
                caster.AUTH_TOKENS.clear()
                caster.AUTH_TOKENS.update(orig_tokens)
                caster.PIN_FAILURES.clear()
                caster.PIN_FAILURES.update(orig_failures)


if __name__ == "__main__":
    unittest.main()
