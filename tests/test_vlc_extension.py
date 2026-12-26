#!/usr/bin/env python3
"""Tests for the VLC Lua extension (vlc-extension/universal_lan_caster.lua)."""

from __future__ import annotations

import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import roku_caster
from state_store import StateStore

LUA_EXT_PATH = ROOT_DIR / "vlc-extension" / "universal_lan_caster.lua"
LUA_BIN = shutil.which("lua")
LUAC_BIN = shutil.which("luac")


class VlcExtensionTests(unittest.TestCase):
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
        roku_caster.STATE_STORE = StateStore(Path(self._tmpdir.name) / "state.json")

    def tearDown(self) -> None:
        roku_caster.STATE_STORE = self._orig_state_store
        self._tmpdir.cleanup()

    @unittest.skipUnless(LUAC_BIN, "luac not installed")
    def test_lua_syntax_compiles_cleanly(self) -> None:
        proc = subprocess.run(
            [LUAC_BIN, "-p", str(LUA_EXT_PATH)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    @unittest.skipUnless(LUA_BIN, "lua not installed")
    def test_lua_loads_in_vlc_stripped_sandbox_without_G(self) -> None:
        """VLC scans descriptor() in a stripped Lua env where _G is nil."""
        check_code = (
            f"local env = {{ string = string, table = table, math = math, "
            f"pairs = pairs, ipairs = ipairs, tonumber = tonumber, tostring = tostring, type = type }}; "
            f"local fn = assert(loadfile({str(LUA_EXT_PATH)!r}, 't', env)); "
            f"fn(); "
            f"local d = env.descriptor(); "
            f"assert(d.title == 'Universal LAN Stream Caster')"
        )
        proc = subprocess.run(
            [LUA_BIN, "-e", check_code],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    @unittest.skipUnless(LUA_BIN, "lua not installed")
    def test_vlc_extension_end_to_end_against_live_server(self) -> None:
        tmp = Path(self._tmpdir.name)
        sample_video = tmp / "My Test Video.mp4"
        sample_video.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        tcp_bridge = tmp / "tcp_bridge.py"
        tcp_bridge.write_text(
            "import socket, sys\n"
            "host, port = sys.argv[1], int(sys.argv[2])\n"
            "req = sys.stdin.buffer.read()\n"
            "with socket.create_connection((host, port), timeout=5) as s:\n"
            "    s.sendall(req)\n"
            "    chunks = []\n"
            "    while True:\n"
            "        data = s.recv(8192)\n"
            "        if not data:\n"
            "            break\n"
            "        chunks.append(data)\n"
            "sys.stdout.buffer.write(b''.join(chunks))\n",
            encoding="utf-8",
        )

        lua_runner = tmp / "run_ext_tests.lua"
        lua_runner.write_text(
            f"""
_G.__ROKU_CASTER_TEST__ = true

local config_dir = {self._tmpdir.name!r}
local sample_uri = "file://" .. string.gsub({str(sample_video)!r}, " ", "%%20")
local server_url = "http://127.0.0.1:{self.port}"
local py_bin = {sys.executable!r}
local bridge_py = {str(tcp_bridge)!r}

local paused = false
local conns = {{}}
local next_fd = 1

local function make_widget(initial)
    local w = {{ _text = initial or "", _val = 1, _checked = initial == true }}
    function w:set_text(t) self._text = tostring(t or "") end
    function w:get_text() return self._text end
    function w:add_value(_, idx) self._last_idx = idx end
    function w:get_value() return self._val end
    function w:get_checked() return self._checked end
    return w
end

vlc = {{
    config = {{
        userdatadir = function() return config_dir end,
    }},
    input = {{
        item = function()
            return {{
                uri = function() return sample_uri end,
                name = function() return "My Test Video.mp4" end,
            }}
        end,
    }},
    playlist = {{
        status = function() return paused and "paused" or "playing" end,
        pause = function() paused = true end,
    }},
    dialog = function(_)
        local d = {{ widgets = {{}} }}
        function d:add_html(t) local w = make_widget(t); self.widgets[#self.widgets+1] = w; return w end
        function d:add_label(t) local w = make_widget(t); self.widgets[#self.widgets+1] = w; return w end
        function d:add_text_input(t) local w = make_widget(t); self.widgets[#self.widgets+1] = w; return w end
        function d:add_dropdown() local w = make_widget(); self.widgets[#self.widgets+1] = w; return w end
        function d:add_check_box(_, checked) local w = make_widget(checked); self.widgets[#self.widgets+1] = w; return w end
        function d:add_button() return make_widget() end
        function d:delete() end
        return d
    end,
    deactivate = function() end,
    net = {{
        POLLIN = 1,
        connect_tcp = function(host, port)
            local fd = next_fd
            next_fd = next_fd + 1
            conns[fd] = {{ host = host, port = port, buf = "", resp = nil, offset = 1 }}
            return fd
        end,
        send = function(fd, data)
            local c = conns[fd]
            c.buf = c.buf .. data
            return #data
        end,
        poll = function() return 1 end,
        recv = function(fd, max_len)
            local c = conns[fd]
            if c.resp == nil then
                local req_file = config_dir .. "/req_" .. tostring(fd) .. ".bin"
                local resp_file = config_dir .. "/resp_" .. tostring(fd) .. ".bin"
                local wf = assert(io.open(req_file, "wb"))
                wf:write(c.buf)
                wf:close()
                local cmd = string.format('"%s" "%s" "%s" %d < "%s" > "%s"', py_bin, bridge_py, c.host, c.port, req_file, resp_file)
                os.execute(cmd)
                local rf = assert(io.open(resp_file, "rb"))
                c.resp = rf:read("*a")
                rf:close()
            end
            if c.offset > #c.resp then
                return ""
            end
            local chunk = string.sub(c.resp, c.offset, c.offset + max_len - 1)
            c.offset = c.offset + #chunk
            return chunk
        end,
        close = function(fd) conns[fd] = nil end,
    }},
}}

dofile({str(LUA_EXT_PATH)!r})
local exp = _G.__VLC_EXT_EXPORTS__

-- 1. Descriptor
local desc = descriptor()
assert(desc.title == "Universal LAN Stream Caster")
assert(desc.capabilities[1] == "input-listener")

-- 2. URI decoding (Linux & Windows)
assert(exp.uri_to_local_path("file:///home/deck/Videos/My%20Movie.mp4") == "/home/deck/Videos/My Movie.mp4")
assert(exp.uri_to_local_path("file:///C:/Users/Test/My%20Clip.mkv") == "C:/Users/Test/My Clip.mkv")
assert(exp.uri_to_local_path("https://example.com/live.m3u8") == nil)

-- 3. JSON encode / decode round-trip
local encoded = exp.json_encode({{ title = 'Test "Quote" \\\\ Path', ok = true, count = 3 }})
local decoded = exp.json_decode(encoded)
assert(decoded.title == 'Test "Quote" \\\\ Path')
assert(decoded.ok == true)
assert(decoded.count == 3)

-- 4. Activate & point to live test server
activate()
exp.settings.server_url = server_url
exp.settings.device_ip = "192.168.1.99"

-- 5. Live HTTP GET /api/capabilities
local caps_resp, caps_err = exp.http_request("GET", server_url, "/api/capabilities", nil)
assert(caps_err == nil, tostring(caps_err))
assert(caps_resp.status == 200, "expected 200, got " .. tostring(caps_resp.status))
assert(caps_resp.data ~= nil and caps_resp.data.version ~= nil)

-- 6. Live POST /api/queue/add via on_queue_clicked()
local q_resp, q_err = exp.http_request("POST", server_url, "/api/queue/add", {{
    title = "My Test Video.mp4",
    url = {str(sample_video)!r},
    kind = "local",
}})
assert(q_err == nil, tostring(q_err))
assert(q_resp.status == 200, "expected 200, got " .. tostring(q_resp.status))

-- 7. Live POST /api/stream/stop
local stop_resp, stop_err = exp.http_request("POST", server_url, "/api/stream/stop", {{}})
assert(stop_err == nil, tostring(stop_err))
assert(stop_resp.status == 200)
assert(stop_resp.data.ok == true)

-- 8. Live POST /api/local/cast (mocked backend on Python side)
local cast_resp, cast_err = exp.http_request("POST", server_url, "/api/local/cast", {{
    path = {str(sample_video)!r},
    device_type = "roku",
    target_ip = "192.168.1.99",
    roku_ip = "192.168.1.99",
    firetv_mode = "adb",
    force_remux = false,
    use_subtitles = false,
}})
assert(cast_err == nil, tostring(cast_err))
assert(cast_resp.status == 200, "expected 200, got " .. tostring(cast_resp.status) .. " " .. tostring(cast_resp.body))
assert(cast_resp.data.title == "My Test Video.mp4")

-- 9. Live POST /api/keypress (mocked backend on Python side)
local key_resp, key_err = exp.http_request("POST", server_url, "/api/keypress", {{
    device_type = "roku",
    target_ip = "192.168.1.99",
    roku_ip = "192.168.1.99",
    firetv_mode = "adb",
    key = "Play",
}})
assert(key_err == nil, tostring(key_err))
assert(key_resp.status == 200)
assert(key_resp.data.ok == true)

-- 10. Settings persistence
deactivate()
local cf = assert(io.open(config_dir .. "/universal_lan_caster.conf", "r"))
local conf_text = cf:read("*a")
cf:close()
assert(string.find(conf_text, "server_url=", 1, true) ~= nil)

print("ALL_LUA_CHECKS_PASSED")
""",
            encoding="utf-8",
        )

        with (
            mock.patch.object(roku_caster.backends, "cast_media") as mock_cast,
            mock.patch.object(roku_caster.backends, "send_remote_command") as mock_key,
        ):
            proc = subprocess.run(
                [LUA_BIN, str(lua_runner)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            self.assertIn("ALL_LUA_CHECKS_PASSED", proc.stdout)
            mock_cast.assert_called_once()
            mock_key.assert_called_once_with(
                device_type="roku",
                target_ip="192.168.1.99",
                key="Play",
                firetv_mode="adb",
            )
            queue = roku_caster.STATE_STORE.snapshot()["queue"]
            self.assertEqual(len(queue), 1)
            self.assertEqual(queue[0]["title"], "My Test Video.mp4")

    def test_vlc_plugin_install_endpoint_and_ui_button(self) -> None:
        import http.client
        import json

        fake_vlc_dir = Path(self._tmpdir.name) / "vlc" / "lua" / "extensions"

        # 1. Button is present in the HTML UI
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/", headers={"Host": f"localhost:{self.port}"})
        resp = conn.getresponse()
        html = resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertIn('id="installVlcPluginBtn"', html)
        self.assertIn('src="/static/app.js"', html)

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/static/app.js", headers={"Host": f"localhost:{self.port}"})
        js_resp = conn.getresponse()
        js_body = js_resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(js_resp.status, 200)
        self.assertIn("/api/vlc-plugin/install", js_body)

        # 2. Cross-origin POST is rejected with 403
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(
            "POST",
            "/api/vlc-plugin/install",
            body="{}",
            headers={
                "Host": f"localhost:{self.port}",
                "Origin": "https://evil.example",
                "Content-Type": "application/json",
            },
        )
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 403)

        # 3. Valid local POST installs universal_lan_caster.lua into VLC extensions dir
        with mock.patch.object(roku_caster, "get_vlc_extension_dirs", return_value=[fake_vlc_dir]):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request(
                "POST",
                "/api/vlc-plugin/install",
                body="{}",
                headers={
                    "Host": f"localhost:{self.port}",
                    "Origin": f"http://localhost:{self.port}",
                    "Content-Type": "application/json",
                },
            )
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            conn.close()

            self.assertEqual(resp.status, 200)
            self.assertTrue(data["ok"])
            installed_file = fake_vlc_dir / "universal_lan_caster.lua"
            self.assertTrue(installed_file.is_file())
            self.assertIn(str(installed_file), data["installed_paths"])
            self.assertTrue(roku_caster.is_vlc_plugin_installed())

        # 4. Non-loopback (LAN Phone Remote) client is rejected with 403 even with ALLOW_LAN_UI=True
        orig_allow_lan = roku_caster.ALLOW_LAN_UI
        roku_caster.ALLOW_LAN_UI = True
        try:
            with mock.patch.object(roku_caster.RokuCasterHandler, "_is_loopback_client", return_value=False):
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                conn.request(
                    "POST",
                    "/api/vlc-plugin/install",
                    body="{}",
                    headers={
                        "Host": f"192.168.1.50:{self.port}",
                        "Origin": f"http://192.168.1.50:{self.port}",
                        "Content-Type": "application/json",
                    },
                )
                resp = conn.getresponse()
                resp.read()
                conn.close()
                self.assertEqual(resp.status, 403)
        finally:
            roku_caster.ALLOW_LAN_UI = orig_allow_lan

    def test_firefox_plugin_download_and_ui_button(self) -> None:
        import http.client
        import io
        import json
        import zipfile

        # 1. Button & modal are present in the HTML UI
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/", headers={"Host": f"localhost:{self.port}"})
        resp = conn.getresponse()
        html = resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertIn('id="addFirefoxPluginBtn"', html)
        self.assertIn("/api/firefox-plugin/download", html)

        # 2. Cross-origin GET to download endpoint is rejected with 403
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(
            "GET",
            "/api/firefox-plugin/download",
            headers={
                "Host": f"localhost:{self.port}",
                "Origin": "https://evil.example",
            },
        )
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 403)

        # 3. Local GET returns a valid .xpi zip containing the Firefox extension files
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(
            "GET",
            "/api/firefox-plugin/download",
            headers={"Host": f"localhost:{self.port}"},
        )
        resp = conn.getresponse()
        xpi_bytes = resp.read()
        content_type = resp.headers.get("Content-Type")
        conn.close()

        self.assertEqual(resp.status, 200)
        self.assertEqual(content_type, "application/x-xpinstall")
        with zipfile.ZipFile(io.BytesIO(xpi_bytes), "r") as zf:
            names = set(zf.namelist())
            self.assertTrue(
                {"manifest.json", "background.js", "popup.html", "popup.js"}.issubset(names),
                f"Unexpected XPI contents: {names}",
            )
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            self.assertEqual(manifest["manifest_version"], 3)
            self.assertIn("gecko", manifest["browser_specific_settings"])

    def test_android_and_ios_install_buttons_and_zip_downloads(self) -> None:
        import http.client
        import io
        import zipfile

        # 1. Both buttons & download links exist in index.html
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/", headers={"Host": f"localhost:{self.port}"})
        resp = conn.getresponse()
        html = resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertIn('id="addAndroidAppBtn"', html)
        self.assertIn('id="addIosAppBtn"', html)
        self.assertIn("/api/android-app/download", html)
        self.assertIn("/api/ios-app/download", html)

        # 2. Cross-origin GET rejected with 403
        for path in ("/api/android-app/download", "/api/ios-app/download"):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request(
                "GET",
                path,
                headers={"Host": f"localhost:{self.port}", "Origin": "https://evil.example"},
            )
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 403, path)

        # 3. Local GET returns valid zip archives with expected project files
        expected = {
            "/api/android-app/download": "android-app/app/src/main/AndroidManifest.xml",
            "/api/ios-app/download": "ios-app/UniversalLANCaster/Info.plist",
        }
        for path, must_contain in expected.items():
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("GET", path, headers={"Host": f"localhost:{self.port}"})
            resp = conn.getresponse()
            data = resp.read()
            ctype = resp.headers.get("Content-Type")
            conn.close()
            self.assertEqual(resp.status, 200, path)
            self.assertEqual(ctype, "application/zip", path)
            with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
                self.assertIn(must_contain, set(zf.namelist()))


if __name__ == "__main__":
    unittest.main()
