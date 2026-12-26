--[[
Universal LAN Stream Caster — VLC Media Player Extension
Casts the currently playing local video or network stream in VLC to
Roku, Chromecast / Google TV, Apple TV (AirPlay), or Fire TV Stick
via your local roku_caster.py server (default: http://localhost:8088).

Install location:
  Linux:          ~/.local/share/vlc/lua/extensions/
  Linux Flatpak:  ~/.var/app/org.videolan.VLC/data/vlc/lua/extensions/
  macOS:          ~/Library/Application Support/org.videolan.vlc/lua/extensions/
  Windows:        %APPDATA%\vlc\lua\extensions\

Then open VLC -> View -> Universal LAN Stream Caster.
--]]

local dlg = nil
local w_now_playing = nil
local w_server_url = nil
local w_device = nil
local w_device_ip = nil
local w_force_remux = nil
local w_use_subtitles = nil
local w_pause_vlc = nil
local w_status = nil

local DEVICES = {
    [1] = { label = "Roku",            device_type = "roku",       firetv_mode = "adb"  },
    [2] = { label = "Chromecast",      device_type = "chromecast", firetv_mode = "adb"  },
    [3] = { label = "Apple TV",        device_type = "appletv",    firetv_mode = "adb"  },
    [4] = { label = "Fire TV (ADB)",   device_type = "firetv",     firetv_mode = "adb"  },
    [5] = { label = "Fire TV (DLNA)",  device_type = "firetv",     firetv_mode = "dlna" },
}

local settings = {
    server_url = "http://localhost:8088",
    device_idx = 1,
    device_ip = "",
    force_remux = false,
    use_subtitles = true,
    pause_vlc = true,
}

-- ============================================================================
-- VLC Extension Descriptor & Lifecycle
-- ============================================================================

function descriptor()
    return {
        title = "Universal LAN Stream Caster",
        version = "1.0.0",
        author = "Universal LAN Stream Caster",
        url = "https://github.com/dustinmac123-ux/Universal-LAN-Stream-Caster",
        shortdesc = "Cast current VLC video/stream to Roku, Chromecast, Apple TV, or Fire TV",
        description = "Sends the currently playing local file or network stream in VLC to your local Universal LAN Stream Caster server (roku_caster.py).",
        capabilities = { "input-listener" },
    }
end

function activate()
    load_settings()
    create_dialog()
    refresh_now_playing()
end

function deactivate()
    save_settings()
    if dlg then
        dlg:delete()
        dlg = nil
    end
end

function close()
    vlc.deactivate()
end

function input_changed()
    refresh_now_playing()
end

function meta_changed()
    refresh_now_playing()
end

-- ============================================================================
-- Helpers: String, URI, and Settings Persistence
-- ============================================================================

local function trim(s)
    if not s then return "" end
    return (string.gsub(tostring(s), "^%s*(.-)%s*$", "%1"))
end

local function percent_decode(s)
    return (string.gsub(s, "%%(%x%x)", function(hex)
        return string.char(tonumber(hex, 16))
    end))
end

local function decode_uri(s)
    if vlc and vlc.strings and vlc.strings.decode_uri then
        local ok, decoded = pcall(vlc.strings.decode_uri, s)
        if ok and decoded then
            return decoded
        end
    end
    return percent_decode(s)
end

local function uri_to_local_path(uri)
    if not uri or not string.match(uri, "^file://") then
        return nil
    end
    local rest = string.sub(uri, 8) -- strip "file://"
    -- Strip optional "localhost" authority: file://localhost/path -> /path
    if string.match(rest, "^localhost/") then
        rest = string.sub(rest, 10)
    end
    local decoded = decode_uri(rest)
    -- Windows drive letter: /C:/Users/... -> C:/Users/...
    if string.match(decoded, "^/[A-Za-z]:") then
        decoded = string.sub(decoded, 2)
    end
    return decoded
end

local function html_escape(s)
    s = tostring(s or "")
    s = string.gsub(s, "&", "&amp;")
    s = string.gsub(s, "<", "&lt;")
    s = string.gsub(s, ">", "&gt;")
    s = string.gsub(s, '"', "&quot;")
    return s
end

local function get_config_path()
    if vlc and vlc.config and vlc.config.userdatadir then
        local ok, dir = pcall(vlc.config.userdatadir)
        if ok and dir and dir ~= "" then
            return dir .. "/universal_lan_caster.conf"
        end
    end
    return nil
end

function load_settings()
    local path = get_config_path()
    if not path then return end
    local f = io.open(path, "r")
    if not f then return end
    for line in f:lines() do
        local k, v = string.match(line, "^([%w_]+)=(.*)$")
        if k == "server_url" and v ~= "" then
            settings.server_url = v
        elseif k == "device_idx" then
            local n = tonumber(v)
            if n and DEVICES[n] then settings.device_idx = n end
        elseif k == "device_ip" then
            settings.device_ip = v
        elseif k == "force_remux" then
            settings.force_remux = (v == "1")
        elseif k == "use_subtitles" then
            settings.use_subtitles = (v == "1")
        elseif k == "pause_vlc" then
            settings.pause_vlc = (v == "1")
        end
    end
    f:close()
end

function save_settings()
    if w_server_url then
        local u = trim(w_server_url:get_text())
        if u ~= "" then settings.server_url = string.gsub(u, "/+$", "") end
    end
    if w_device then
        local idx = w_device:get_value()
        if idx and DEVICES[idx] then settings.device_idx = idx end
    end
    if w_device_ip then
        settings.device_ip = trim(w_device_ip:get_text())
    end
    if w_force_remux then
        settings.force_remux = w_force_remux:get_checked() and true or false
    end
    if w_use_subtitles then
        settings.use_subtitles = w_use_subtitles:get_checked() and true or false
    end
    if w_pause_vlc then
        settings.pause_vlc = w_pause_vlc:get_checked() and true or false
    end

    local path = get_config_path()
    if not path then return end
    local f = io.open(path, "w")
    if not f then return end
    f:write("server_url=" .. settings.server_url .. "\n")
    f:write("device_idx=" .. tostring(settings.device_idx) .. "\n")
    f:write("device_ip=" .. settings.device_ip .. "\n")
    f:write("force_remux=" .. (settings.force_remux and "1" or "0") .. "\n")
    f:write("use_subtitles=" .. (settings.use_subtitles and "1" or "0") .. "\n")
    f:write("pause_vlc=" .. (settings.pause_vlc and "1" or "0") .. "\n")
    f:close()
end

-- ============================================================================
-- Self-Contained Pure-Lua JSON Encoder & Decoder (Lua 5.1 - 5.4 compatible)
-- ============================================================================

local function json_escape_str(s)
    local replacements = {
        ['"']  = '\\"',
        ['\\'] = '\\\\',
        ['\b'] = '\\b',
        ['\f'] = '\\f',
        ['\n'] = '\\n',
        ['\r'] = '\\r',
        ['\t'] = '\\t',
    }
    return '"' .. string.gsub(s, '[%z\1-\31\\"]', function(c)
        return replacements[c] or string.format("\\u%04x", string.byte(c))
    end) .. '"'
end

local function json_encode(val)
    local t = type(val)
    if val == nil then
        return "null"
    elseif t == "boolean" then
        return val and "true" or "false"
    elseif t == "number" then
        return tostring(val)
    elseif t == "string" then
        return json_escape_str(val)
    elseif t == "table" then
        local is_array = true
        local max_idx = 0
        for k, _ in pairs(val) do
            if type(k) ~= "number" or k < 1 or math.floor(k) ~= k then
                is_array = false
                break
            end
            if k > max_idx then max_idx = k end
        end
        local parts = {}
        if is_array and max_idx > 0 then
            for i = 1, max_idx do
                parts[#parts + 1] = json_encode(val[i])
            end
            return "[" .. table.concat(parts, ",") .. "]"
        else
            for k, v in pairs(val) do
                parts[#parts + 1] = json_escape_str(tostring(k)) .. ":" .. json_encode(v)
            end
            return "{" .. table.concat(parts, ",") .. "}"
        end
    end
    return "null"
end

local function json_decode(str)
    if type(str) ~= "string" then return nil end
    local pos = 1
    local len = #str

    local function skip_ws()
        local _, e = string.find(str, "^[ \t\r\n]+", pos)
        if e then pos = e + 1 end
    end

    local parse_value

    local function parse_string()
        pos = pos + 1 -- skip opening quote
        local out = {}
        while pos <= len do
            local c = string.sub(str, pos, pos)
            if c == '"' then
                pos = pos + 1
                return table.concat(out)
            elseif c == "\\" then
                pos = pos + 1
                local esc = string.sub(str, pos, pos)
                pos = pos + 1
                if esc == '"' or esc == "\\" or esc == "/" then
                    out[#out + 1] = esc
                elseif esc == "b" then out[#out + 1] = "\b"
                elseif esc == "f" then out[#out + 1] = "\f"
                elseif esc == "n" then out[#out + 1] = "\n"
                elseif esc == "r" then out[#out + 1] = "\r"
                elseif esc == "t" then out[#out + 1] = "\t"
                elseif esc == "u" then
                    local hex = string.sub(str, pos, pos + 3)
                    pos = pos + 4
                    local cp = tonumber(hex, 16)
                    if cp and cp < 128 then
                        out[#out + 1] = string.char(cp)
                    else
                        out[#out + 1] = "?"
                    end
                end
            else
                out[#out + 1] = c
                pos = pos + 1
            end
        end
        return table.concat(out)
    end

    local function parse_array()
        pos = pos + 1 -- skip '['
        local arr = {}
        skip_ws()
        if string.sub(str, pos, pos) == "]" then
            pos = pos + 1
            return arr
        end
        while pos <= len do
            skip_ws()
            arr[#arr + 1] = parse_value()
            skip_ws()
            local c = string.sub(str, pos, pos)
            if c == "]" then
                pos = pos + 1
                return arr
            elseif c == "," then
                pos = pos + 1
            else
                break
            end
        end
        return arr
    end

    local function parse_object()
        pos = pos + 1 -- skip '{'
        local obj = {}
        skip_ws()
        if string.sub(str, pos, pos) == "}" then
            pos = pos + 1
            return obj
        end
        while pos <= len do
            skip_ws()
            if string.sub(str, pos, pos) ~= '"' then break end
            local key = parse_string()
            skip_ws()
            if string.sub(str, pos, pos) ~= ":" then break end
            pos = pos + 1
            skip_ws()
            obj[key] = parse_value()
            skip_ws()
            local c = string.sub(str, pos, pos)
            if c == "}" then
                pos = pos + 1
                return obj
            elseif c == "," then
                pos = pos + 1
            else
                break
            end
        end
        return obj
    end

    parse_value = function()
        skip_ws()
        local c = string.sub(str, pos, pos)
        if c == '"' then
            return parse_string()
        elseif c == "{" then
            return parse_object()
        elseif c == "[" then
            return parse_array()
        elseif string.sub(str, pos, pos + 3) == "true" then
            pos = pos + 4
            return true
        elseif string.sub(str, pos, pos + 4) == "false" then
            pos = pos + 5
            return false
        elseif string.sub(str, pos, pos + 3) == "null" then
            pos = pos + 4
            return nil
        else
            local s, e = string.find(str, "^%-?%d+%.?%d*[eE]?[%+%-]?%d*", pos)
            if s then
                local num = tonumber(string.sub(str, s, e))
                pos = e + 1
                return num
            end
        end
        return nil
    end

    return parse_value()
end

-- ============================================================================
-- HTTP Client using vlc.net (cross-platform, zero external dependencies)
-- ============================================================================

local function parse_server_url(url)
    url = trim(url)
    url = string.gsub(url, "/+$", "")
    local rest = string.gsub(url, "^https?://", "")
    -- IPv6 literal: [::1]:8088
    local ipv6_host, ipv6_port = string.match(rest, "^(%[[^%]]+%]):(%d+)$")
    if ipv6_host then
        return string.sub(ipv6_host, 2, -2), tonumber(ipv6_port), ipv6_host .. ":" .. ipv6_port
    end
    local host, port = string.match(rest, "^([^:/]+):(%d+)$")
    if host then
        return host, tonumber(port), host .. ":" .. port
    end
    host = string.match(rest, "^([^:/]+)")
    if not host or host == "" then
        return "127.0.0.1", 8088, "127.0.0.1:8088"
    end
    return host, 8088, host .. ":8088"
end

local function http_request(method, server_url, path, payload)
    local host, port, host_header = parse_server_url(server_url)
    local body = ""
    if payload ~= nil then
        body = json_encode(payload)
    end

    local req_lines = {
        method .. " " .. path .. " HTTP/1.1",
        "Host: " .. host_header,
        "User-Agent: UniversalLANCaster-VLC/1.0",
        "Accept: application/json",
        "Connection: close",
    }
    if method == "POST" then
        req_lines[#req_lines + 1] = "Content-Type: application/json"
        req_lines[#req_lines + 1] = "Content-Length: " .. tostring(#body)
    end
    local request_str = table.concat(req_lines, "\r\n") .. "\r\n\r\n" .. body

    local fd = vlc.net.connect_tcp(host, port)
    if not fd or fd < 0 then
        return nil, "Cannot connect to " .. host_header .. ". Is roku_caster.py running?"
    end

    -- Send full request
    local sent_total = 0
    while sent_total < #request_str do
        local n = vlc.net.send(fd, string.sub(request_str, sent_total + 1))
        if not n or n <= 0 then
            vlc.net.close(fd)
            return nil, "Failed sending request to " .. host_header
        end
        sent_total = sent_total + n
    end

    -- Read response until EOF
    local chunks = {}
    local pollfds = {}
    pollfds[fd] = vlc.net.POLLIN
    local max_reads = 4096
    for _ = 1, max_reads do
        if vlc.net.poll then
            vlc.net.poll(pollfds)
        end
        local chunk = vlc.net.recv(fd, 8192)
        if not chunk or #chunk == 0 then
            break
        end
        chunks[#chunks + 1] = chunk
    end
    vlc.net.close(fd)

    local raw = table.concat(chunks)
    if #raw == 0 then
        return nil, "Empty response from " .. host_header
    end

    local sep = string.find(raw, "\r\n\r\n", 1, true)
    local header_block = sep and string.sub(raw, 1, sep - 1) or raw
    local resp_body = sep and string.sub(raw, sep + 4) or ""
    local status = tonumber(string.match(header_block, "^HTTP/%d%.%d%s+(%d%d%d)")) or 0

    local data = json_decode(resp_body)
    return {
        status = status,
        body = resp_body,
        data = data,
    }, nil
end

-- ============================================================================
-- UI Actions
-- ============================================================================

local function set_status(msg, is_error)
    if not w_status then return end
    local color = is_error and "#e53935" or "#2e7d32"
    w_status:set_text('<span style="color:' .. color .. ';">' .. html_escape(msg) .. "</span>")
end

local function get_current_media()
    if not vlc.input or not vlc.input.item then
        return nil
    end
    local item = vlc.input.item()
    if not item then
        return nil
    end
    local uri = item:uri() or ""
    local name = item:name() or uri
    if uri == "" then
        return nil
    end
    local local_path = uri_to_local_path(uri)
    if local_path then
        return { kind = "local", path = local_path, uri = uri, title = name }
    elseif string.match(uri, "^https?://") then
        return { kind = "web", url = uri, uri = uri, title = name }
    else
        return { kind = "unsupported", uri = uri, title = name }
    end
end

function refresh_now_playing()
    if not w_now_playing then return end
    local media = get_current_media()
    if not media then
        w_now_playing:set_text("<i>No video currently loaded in VLC. Play a file or stream first.</i>")
    elseif media.kind == "local" then
        w_now_playing:set_text("<b>Local file:</b> " .. html_escape(media.title))
    elseif media.kind == "web" then
        w_now_playing:set_text("<b>Network stream:</b> " .. html_escape(media.title))
    else
        w_now_playing:set_text("<b>Unsupported source:</b> " .. html_escape(media.uri))
    end
end

local function get_selected_device()
    local idx = w_device and w_device:get_value() or settings.device_idx
    return DEVICES[idx] or DEVICES[1]
end

function on_scan_clicked()
    save_settings()
    local dev = get_selected_device()
    set_status("Scanning LAN for " .. dev.label .. " devices...", false)
    local resp, err = http_request("GET", settings.server_url, "/api/discover?device=" .. dev.device_type, nil)
    if err then
        set_status(err, true)
        return
    end
    if resp.status ~= 200 then
        local msg = (resp.data and resp.data.error) or ("Discovery failed (HTTP " .. tostring(resp.status) .. ")")
        set_status(msg, true)
        return
    end
    local list = resp.data and resp.data.devices
    if list and #list > 0 then
        local first = list[1]
        if first.ip and w_device_ip then
            w_device_ip:set_text(first.ip)
            save_settings()
        end
        local name = first.name or dev.label
        set_status("Found " .. name .. " (" .. tostring(first.ip) .. ") — " .. tostring(#list) .. " device(s).", false)
    else
        set_status("No " .. dev.label .. " devices found automatically. Enter IP manually.", true)
    end
end

function on_cast_clicked()
    save_settings()
    local media = get_current_media()
    if not media then
        set_status("No video is currently playing in VLC.", true)
        return
    end
    if media.kind == "unsupported" then
        set_status("Unsupported VLC source URI: " .. media.uri, true)
        return
    end
    if settings.device_ip == "" then
        set_status("Enter your target device IP or click Scan Network first.", true)
        return
    end

    local dev = get_selected_device()
    set_status("Sending to " .. dev.label .. " (" .. settings.device_ip .. ")...", false)

    local resp, err
    if media.kind == "local" then
        resp, err = http_request("POST", settings.server_url, "/api/local/cast", {
            path = media.path,
            device_type = dev.device_type,
            target_ip = settings.device_ip,
            roku_ip = settings.device_ip,
            firetv_mode = dev.firetv_mode,
            force_remux = settings.force_remux,
            use_subtitles = settings.use_subtitles,
        })
    else
        resp, err = http_request("POST", settings.server_url, "/api/cast", {
            url = media.url,
            title_override = media.title,
            device_type = dev.device_type,
            target_ip = settings.device_ip,
            roku_ip = settings.device_ip,
            firetv_mode = dev.firetv_mode,
            extractor_mode = "direct",
            native_app = false,
            force_remux = settings.force_remux,
            use_proxy = not settings.force_remux,
        })
    end

    if err then
        set_status(err, true)
        return
    end
    if resp.status ~= 200 then
        local msg = (resp.data and resp.data.error) or ("Cast failed (HTTP " .. tostring(resp.status) .. ")")
        set_status(msg, true)
        return
    end

    if settings.pause_vlc and vlc.playlist and vlc.playlist.status then
        local ok, st = pcall(vlc.playlist.status)
        if ok and st == "playing" then
            pcall(vlc.playlist.pause)
        end
    end

    local cast_title = (resp.data and resp.data.title) or media.title
    set_status('Casting "' .. tostring(cast_title) .. '" to ' .. dev.label .. " (" .. settings.device_ip .. ")!", false)
end

function on_queue_clicked()
    save_settings()
    local media = get_current_media()
    if not media or media.kind == "unsupported" then
        set_status("Load a local video or HTTP(S) stream in VLC first.", true)
        return
    end

    local resp, err = http_request("POST", settings.server_url, "/api/queue/add", {
        title = media.title,
        url = (media.kind == "local") and media.path or media.url,
        kind = media.kind,
    })
    if err then
        set_status(err, true)
        return
    end
    if resp.status ~= 200 then
        local msg = (resp.data and resp.data.error) or ("Queue add failed (HTTP " .. tostring(resp.status) .. ")")
        set_status(msg, true)
        return
    end
    set_status('Added "' .. media.title .. '" to Up Next Queue.', false)
end

function on_stop_stream_clicked()
    save_settings()
    local resp, err = http_request("POST", settings.server_url, "/api/stream/stop", {})
    if err then
        set_status(err, true)
        return
    end
    if resp.status ~= 200 then
        local msg = (resp.data and resp.data.error) or ("Stop failed (HTTP " .. tostring(resp.status) .. ")")
        set_status(msg, true)
        return
    end
    set_status("Stopped active server stream / ffmpeg job.", false)
end

local function send_keypress(key)
    save_settings()
    if settings.device_ip == "" then
        set_status("Enter your target device IP first.", true)
        return
    end
    local dev = get_selected_device()
    local resp, err = http_request("POST", settings.server_url, "/api/keypress", {
        device_type = dev.device_type,
        target_ip = settings.device_ip,
        roku_ip = settings.device_ip,
        firetv_mode = dev.firetv_mode,
        key = key,
    })
    if err then
        set_status(err, true)
        return
    end
    if resp.status ~= 200 then
        local msg = (resp.data and resp.data.error) or ("Remote command failed (HTTP " .. tostring(resp.status) .. ")")
        set_status(msg, true)
        return
    end
    set_status("Sent " .. key .. " to " .. dev.label .. ".", false)
end

function on_key_rev()  send_keypress("Rev")  end
function on_key_play() send_keypress("Play") end
function on_key_fwd()  send_keypress("Fwd")  end
function on_key_home() send_keypress("Home") end

-- ============================================================================
-- Dialog Layout
-- ============================================================================

function create_dialog()
    dlg = vlc.dialog("Universal LAN Stream Caster")

    -- Row 1: Now playing + refresh
    w_now_playing = dlg:add_html("<i>Checking current VLC item...</i>", 1, 1, 3, 1)
    dlg:add_button("Refresh", refresh_now_playing, 4, 1, 1, 1)

    -- Row 2: Server URL
    dlg:add_label("Caster Server:", 1, 2, 1, 1)
    w_server_url = dlg:add_text_input(settings.server_url, 2, 2, 3, 1)

    -- Row 3: Target device + Scan (add saved device first so VLC pre-selects it)
    dlg:add_label("Target Device:", 1, 3, 1, 1)
    w_device = dlg:add_dropdown(2, 3, 2, 1)
    local selected_idx = DEVICES[settings.device_idx] and settings.device_idx or 1
    w_device:add_value(DEVICES[selected_idx].label, selected_idx)
    for i = 1, #DEVICES do
        if i ~= selected_idx then
            w_device:add_value(DEVICES[i].label, i)
        end
    end
    dlg:add_button("Scan Network", on_scan_clicked, 4, 3, 1, 1)

    -- Row 4: Device IP
    dlg:add_label("Device IP:", 1, 4, 1, 1)
    w_device_ip = dlg:add_text_input(settings.device_ip, 2, 4, 3, 1)

    -- Row 5: Options
    w_force_remux = dlg:add_check_box("Remux via ffmpeg (HLS)", settings.force_remux, 1, 5, 2, 1)
    w_use_subtitles = dlg:add_check_box("Include subtitles", settings.use_subtitles, 3, 5, 1, 1)
    w_pause_vlc = dlg:add_check_box("Pause VLC on cast", settings.pause_vlc, 4, 5, 1, 1)

    -- Row 6: Primary actions
    dlg:add_button("Cast Current Video", on_cast_clicked, 1, 6, 2, 1)
    dlg:add_button("+ Add to Queue", on_queue_clicked, 3, 6, 1, 1)
    dlg:add_button("Stop Stream", on_stop_stream_clicked, 4, 6, 1, 1)

    -- Row 7: Playback remote
    dlg:add_button("<< Rewind", on_key_rev, 1, 7, 1, 1)
    dlg:add_button("Play / Pause", on_key_play, 2, 7, 1, 1)
    dlg:add_button("Forward >>", on_key_fwd, 3, 7, 1, 1)
    dlg:add_button("Home", on_key_home, 4, 7, 1, 1)

    -- Row 8: Status bar
    w_status = dlg:add_html("Ready. Make sure roku_caster.py is running.", 1, 8, 4, 1)
end

-- Export internal helpers when loaded under a test harness (ignored by VLC)
if _G.__ROKU_CASTER_TEST__ then
    _G.__VLC_EXT_EXPORTS__ = {
        uri_to_local_path = uri_to_local_path,
        json_encode = json_encode,
        json_decode = json_decode,
        parse_server_url = parse_server_url,
        http_request = http_request,
        settings = settings,
    }
end
