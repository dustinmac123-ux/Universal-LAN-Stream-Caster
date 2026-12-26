const rokuSelect = document.getElementById('rokuSelect');
const rokuIpInput = document.getElementById('rokuIp');
const deviceSelectLabel = document.getElementById('deviceSelectLabel');
const deviceIpLabel = document.getElementById('deviceIpLabel');
const firetvModeWrap = document.getElementById('firetvModeWrap');
const firetvModeSelect = document.getElementById('firetvMode');
const deviceHint = document.getElementById('deviceHint');
const remoteLabel = document.getElementById('remoteLabel');

const DEVICE_META = {
  roku: {
    label: 'Roku',
    hint: 'Tip: YouTube/Vimeo/Tubi launch natively. For Cast Tab, Local Files, or IPTV on Roku OS 14–16, enable Settings → Apple AirPlay and HomeKit → AirPlay: On (Require Code: Off).',
  },
  chromecast: {
    label: 'Chromecast',
    hint: 'Tip: Works with Chromecast, Google TV, and Android TV devices on your local network (port 8009).',
  },
  appletv: {
    label: 'Apple TV',
    hint: 'Tip: On Apple TV, set Settings → AirPlay and HomeKit → Allow Access → "Anyone on the Same Network" for passwordless casting.',
  },
  firetv: {
    label: 'Fire TV Stick',
    hint: 'Tip: For ADB mode, enable Developer Options → ADB Debugging on Fire TV and install VLC or Kodi. For DLNA mode, open Kodi or AirScreen first.',
  },
};
let activeDevice = localStorage.getItem('caster_active_device') || 'roku';
if (!DEVICE_META[activeDevice]) activeDevice = 'roku';
const videoUrlInput = document.getElementById('videoUrl');
const extractorModeSelect = document.getElementById('extractorMode');
const qualityModeSelect = document.getElementById('qualityMode');
const formatPickerWrap = document.getElementById('formatPickerWrap');
const formatIdSelect = document.getElementById('formatIdSelect');
const formatsBtn = document.getElementById('formatsBtn');
const webQueueBtn = document.getElementById('webQueueBtn');
const webFavBtn = document.getElementById('webFavBtn');
const nativeAppCheckbox = document.getElementById('nativeApp');
const forceRemuxCheckbox = document.getElementById('forceRemux');
const useHwEncodeCheckbox = document.getElementById('useHwEncode');
const hwEncodeLabel = document.getElementById('hwEncodeLabel');
const useProxyCheckbox = document.getElementById('useProxy');
const localSubtitles = document.getElementById('localSubtitles');
const encoderBar = document.getElementById('encoderBar');
const encoderText = document.getElementById('encoderText');
const stopStreamBtn = document.getElementById('stopStreamBtn');
const queueList = document.getElementById('queueList');
const favList = document.getElementById('favList');
const historyList = document.getElementById('historyList');
const playNextBtn = document.getElementById('playNextBtn');
const clearQueueBtn = document.getElementById('clearQueueBtn');
const clearHistoryBtn = document.getElementById('clearHistoryBtn');
const qrImg = document.getElementById('qrImg');
const phoneUrlText = document.getElementById('phoneUrlText');
const phonePinText = document.getElementById('phonePinText');
const phoneHintText = document.getElementById('phoneHintText');
const pinOverlay = document.getElementById('pinOverlay');
const pinInput = document.getElementById('pinInput');
const pinSubmitBtn = document.getElementById('pinSubmitBtn');
const pinErr = document.getElementById('pinErr');
const refererWrap = document.getElementById('refererWrap');
const customRefererInput = document.getElementById('customReferer');
const scanBtn = document.getElementById('scanBtn');
const castBtn = document.getElementById('castBtn');
const extractBtn = document.getElementById('extractBtn');
const statusBox = document.getElementById('statusBox');
const nowPlaying = document.getElementById('nowPlaying');
const thumbImg = document.getElementById('thumbImg');
const metaTitle = document.getElementById('metaTitle');
const metaSub = document.getElementById('metaSub');
const streamUrlBox = document.getElementById('streamUrlBox');
const capBadges = document.getElementById('capBadges');

// Live tab/screen capture elements
const captureQuality = document.getElementById('captureQuality');
const captureStartBtn = document.getElementById('captureStartBtn');
const captureStopBtn = document.getElementById('captureStopBtn');
let captureStream = null;
let captureRecorder = null;
let captureJobId = null;
let captureCastSent = false;
let captureUploadChain = Promise.resolve();

// Local files & library elements
const localDirInput = document.getElementById('localDirInput');
const localLoadBtn = document.getElementById('localLoadBtn');
const addCurrentDirBtn = document.getElementById('addCurrentDirBtn');
const localForceRemux = document.getElementById('localForceRemux');
const localList = document.getElementById('localList');
const scanLibraryBtn = document.getElementById('scanLibraryBtn');
const libCount = document.getElementById('libCount');
const libSearchInput = document.getElementById('libSearchInput');
const libFolderFilter = document.getElementById('libFolderFilter');
const libSortSelect = document.getElementById('libSortSelect');
const libraryList = document.getElementById('libraryList');
const suggestedFoldersRow = document.getElementById('suggestedFoldersRow');
const addMediaFolderInput = document.getElementById('addMediaFolderInput');
const addMediaFolderBtn = document.getElementById('addMediaFolderBtn');
const savedFoldersList = document.getElementById('savedFoldersList');
let localLoadedOnce = false;
let libraryData = { folders: [], suggested: [], items: [] };
let activeLibCategory = 'all';

// IPTV elements
const m3uUrlInput = document.getElementById('m3uUrlInput');
const m3uLoadBtn = document.getElementById('m3uLoadBtn');
const m3uRawInput = document.getElementById('m3uRawInput');
const m3uParseRawBtn = document.getElementById('m3uParseRawBtn');
const m3uFilter = document.getElementById('m3uFilter');
const m3uList = document.getElementById('m3uList');
let m3uChannels = [];

function getTargetPayload() {
  return {
    device_type: activeDevice,
    target_ip: rokuIpInput.value.trim(),
    roku_ip: rokuIpInput.value.trim(),
    firetv_mode: firetvModeSelect.value,
  };
}

function applyDeviceTab(device, doScan = false) {
  activeDevice = device;
  document.body.dataset.theme = device;
  localStorage.setItem('caster_active_device', device);
  const meta = DEVICE_META[device];

  document.querySelectorAll('#deviceTabs [data-device]').forEach((b) => {
    b.classList.toggle('active', b.dataset.device === device);
  });
  deviceSelectLabel.textContent = `Discovered ${meta.label} Devices`;
  deviceIpLabel.textContent = `${meta.label} IP Address`;
  castBtn.textContent = `Extract & Cast to ${meta.label}`;
  remoteLabel.textContent = `${meta.label} Remote`;
  document.querySelectorAll('[data-remote-panel]').forEach((panel) => {
    panel.classList.toggle('active', panel.dataset.remotePanel === device);
  });
  deviceHint.textContent = meta.hint;
  firetvModeWrap.style.display = device === 'firetv' ? 'block' : 'none';
  nativeAppCheckbox.closest('label').style.display = device === 'roku' ? 'flex' : 'none';

  const saved = localStorage.getItem('caster_ip_' + device) || (device === 'roku' ? localStorage.getItem('roku_caster_ip') : '') || '';
  rokuIpInput.value = saved;
  rokuSelect.innerHTML = `<option value="">Click "Scan Network" or enter ${meta.label} IP manually</option>`;
  if (doScan) scanRokus();
}

document.querySelectorAll('#deviceTabs [data-device]').forEach((btn) => {
  btn.addEventListener('click', () => applyDeviceTab(btn.dataset.device, true));
});

rokuIpInput.addEventListener('change', () => {
  localStorage.setItem('caster_ip_' + activeDevice, rokuIpInput.value.trim());
});
rokuSelect.addEventListener('change', () => {
  if (rokuSelect.value) {
    rokuIpInput.value = rokuSelect.value;
    localStorage.setItem('caster_ip_' + activeDevice, rokuSelect.value);
    const opt = rokuSelect.options[rokuSelect.selectedIndex];
    if (activeDevice === 'firetv' && opt && opt.dataset.mode) {
      firetvModeSelect.value = opt.dataset.mode;
    }
  }
});

function updateRefererVisibility() {
  refererWrap.style.display = (extractorModeSelect.value === 'direct' || useProxyCheckbox.checked) ? 'block' : 'none';
}
extractorModeSelect.addEventListener('change', updateRefererVisibility);
useProxyCheckbox.addEventListener('change', updateRefererVisibility);

// Source Tabs
document.querySelectorAll('.tab-btn[data-tab]').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab-btn[data-tab]').forEach((b) => b.classList.remove('active'));
    document.querySelectorAll('.tab-panel').forEach((p) => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('tab-' + btn.dataset.tab).classList.add('active');
    if (btn.dataset.tab === 'local' && !localLoadedOnce) {
      localLoadedOnce = true;
      loadLibrary();
      loadLocalDir('');
    }
    if (btn.dataset.tab === 'queue') loadState();
    if (btn.dataset.tab === 'phone') loadPhoneRemote();
  });
});

const toastBanner = document.getElementById('toastBanner');
let toastTimer = null;

function showToast(msg, kind = 'info') {
  if (!toastBanner || !msg) return;
  toastBanner.textContent = msg;
  toastBanner.className = 'toast-banner show ' + (kind || 'info');
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toastBanner.classList.remove('show');
  }, 3400);
}

function setStatus(msg, kind = 'info') {
  statusBox.textContent = msg;
  statusBox.className = 'status show ' + kind;
  showToast(msg, kind);
}

function showMediaInfo(data) {
  metaTitle.textContent = data.title || 'Untitled Video';
  const parts = [];
  if (data.source) parts.push('Source: ' + data.source);
  if (data.video_format) parts.push('Format: ' + data.video_format.toUpperCase());
  if (data.resolution) parts.push(data.resolution);
  if (data.remuxed) parts.push('ffmpeg HLS');
  if (data.proxied) parts.push('Proxied');
  metaSub.textContent = parts.join(' • ');
  streamUrlBox.textContent = data.cast_url || data.stream_url || '';
  if (data.thumbnail && (data.thumbnail.startsWith('http://') || data.thumbnail.startsWith('https://'))) {
    thumbImg.src = data.thumbnail;
    thumbImg.style.display = 'block';
  } else {
    thumbImg.style.display = 'none';
  }
  nowPlaying.classList.add('show');
}

async function loadCapabilities() {
  try {
    const res = await fetch('/api/capabilities');
    if (res.status === 401) {
      pinOverlay.classList.add('show');
      return;
    }
    const caps = await res.json();
    const vf = document.getElementById('versionFooter');
    if (vf && caps.version) {
      vf.textContent = `Universal LAN Stream Caster v${caps.version} (Build ${caps.build || ''})`;
    }
    if (caps.hw_encoder && caps.hw_encoder !== 'libx264') {
      hwEncodeLabel.textContent = `Use GPU hardware encoding (${caps.hw_encoder} detected — auto-fallback to CPU)`;
    }
    const items = [
      ['yt-dlp', caps.yt_dlp],
      ['Streamlink', caps.streamlink],
      ['ffmpeg', caps.ffmpeg],
      ['GPU: ' + (caps.hw_encoder || 'CPU'), caps.hw_encoder && caps.hw_encoder !== 'libx264'],
      ['Chromecast', caps.chromecast],
      ['Apple TV', caps.appletv],
      ['Fire TV ADB', caps.firetv_adb],
      ['Playwright (optional)', caps.playwright],
    ];
    capBadges.innerHTML = items.map(([label, ok]) =>
      `<span class="badge ${ok ? 'ok' : ''}">${label} ${ok ? '✓' : '—'}</span>`
    ).join('');
    const vlcBtn = document.getElementById('installVlcPluginBtn');
    if (vlcBtn) {
      if (caps.vlc_plugin_installed) {
        vlcBtn.textContent = 'VLC Plugin ✓ (Reinstall)';
        vlcBtn.classList.add('active');
      } else {
        vlcBtn.textContent = '+ Add VLC Plugin';
        vlcBtn.classList.remove('active');
      }
    }
    const ffPathInput = document.getElementById('firefoxManifestPathInput');
    if (ffPathInput && caps.firefox_manifest_path) {
      ffPathInput.value = caps.firefox_manifest_path;
    }
  } catch {}
}

const firefoxModal = document.getElementById('firefoxModal');
const addFirefoxPluginBtn = document.getElementById('addFirefoxPluginBtn');
const closeFirefoxModalBtn = document.getElementById('closeFirefoxModalBtn');
const copyFirefoxDebugBtn = document.getElementById('copyFirefoxDebugBtn');
const copyFirefoxPathBtn = document.getElementById('copyFirefoxPathBtn');
const firefoxManifestPathInput = document.getElementById('firefoxManifestPathInput');

if (addFirefoxPluginBtn && firefoxModal) {
  addFirefoxPluginBtn.addEventListener('click', () => {
    firefoxModal.classList.add('show');
  });
}
if (closeFirefoxModalBtn && firefoxModal) {
  closeFirefoxModalBtn.addEventListener('click', () => {
    firefoxModal.classList.remove('show');
  });
}
if (firefoxModal) {
  firefoxModal.addEventListener('click', (e) => {
    if (e.target === firefoxModal) firefoxModal.classList.remove('show');
  });
}
if (copyFirefoxDebugBtn) {
  copyFirefoxDebugBtn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText('about:debugging#/runtime/this-firefox');
      copyFirefoxDebugBtn.textContent = 'Copied ✓';
      setTimeout(() => { copyFirefoxDebugBtn.textContent = 'Copy about:debugging URL'; }, 1800);
    } catch {}
  });
}
if (copyFirefoxPathBtn && firefoxManifestPathInput) {
  copyFirefoxPathBtn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(firefoxManifestPathInput.value);
      copyFirefoxPathBtn.textContent = 'Copied ✓';
      setTimeout(() => { copyFirefoxPathBtn.textContent = 'Copy Path'; }, 1800);
    } catch {}
  });
}

const installVlcPluginBtn = document.getElementById('installVlcPluginBtn');
const pluginStatus = document.getElementById('pluginStatus');
if (installVlcPluginBtn) {
  installVlcPluginBtn.addEventListener('click', async () => {
    installVlcPluginBtn.disabled = true;
    installVlcPluginBtn.textContent = 'Installing VLC Plugin...';
    try {
      const res = await fetch('/api/vlc-plugin/install', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'VLC plugin install failed');
      installVlcPluginBtn.textContent = 'VLC Plugin ✓ (Reinstall)';
      installVlcPluginBtn.classList.add('active');
      const paths = (data.installed_paths || []).join(', ');
      const msg = `${data.message}${paths ? ' (' + paths + ')' : ''}`;
      setStatus(msg, 'ok');
      if (pluginStatus) {
        pluginStatus.style.display = 'block';
        pluginStatus.style.color = '#7ee2a8';
        pluginStatus.textContent = msg;
      }
    } catch (err) {
      installVlcPluginBtn.textContent = '+ Add VLC Plugin';
      const errMsg = err.message || 'Could not install VLC plugin.';
      setStatus(errMsg, 'err');
      if (pluginStatus) {
        pluginStatus.style.display = 'block';
        pluginStatus.style.color = '#ff9aa5';
        pluginStatus.textContent = errMsg;
      }
    } finally {
      installVlcPluginBtn.disabled = false;
    }
  });
}

async function scanRokus() {
  const label = DEVICE_META[activeDevice].label;
  scanBtn.disabled = true;
  scanBtn.textContent = 'Scanning...';
  setStatus(`Scanning local network for ${label} devices...`, 'info');
  try {
    const res = await fetch('/api/discover?device=' + encodeURIComponent(activeDevice));
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Discovery failed');
    rokuSelect.innerHTML = '';
    if (!data.devices.length) {
      rokuSelect.innerHTML = `<option value="">No ${label} devices found (enter IP manually)</option>`;
      setStatus(`No ${label} devices found automatically. You can still enter its IP manually.`, 'info');
    } else {
      for (const d of data.devices) {
        const opt = document.createElement('option');
        opt.value = d.ip;
        if (d.mode) opt.dataset.mode = d.mode;
        opt.textContent = d.model ? `${d.name} (${d.model} - ${d.ip})` : `${d.name} (${d.ip})`;
        rokuSelect.appendChild(opt);
      }
      if (!rokuIpInput.value.trim()) {
        rokuIpInput.value = data.devices[0].ip;
        localStorage.setItem('caster_ip_' + activeDevice, data.devices[0].ip);
        if (activeDevice === 'firetv' && data.devices[0].mode) {
          firetvModeSelect.value = data.devices[0].mode;
        }
      }
      setStatus(`Found ${data.devices.length} ${label} device(s).`, 'ok');
    }
  } catch (err) {
    setStatus(err.message, 'err');
  } finally {
    scanBtn.disabled = false;
    scanBtn.textContent = 'Scan Network';
  }
}

async function runCast(doCast) {
  const url = videoUrlInput.value.trim();
  const target = getTargetPayload();
  const label = DEVICE_META[activeDevice].label;
  if (!url) return setStatus('Please paste a website or video URL first.', 'err');
  if (doCast && !target.target_ip) return setStatus(`Please scan for a ${label} or enter its IP address.`, 'err');

  castBtn.disabled = true;
  extractBtn.disabled = true;
  setStatus(doCast ? `Extracting stream and casting to ${label}...` : 'Extracting stream...', 'info');

  try {
    const res = await fetch(doCast ? '/api/cast' : '/api/extract', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...target,
        url,
        extractor_mode: extractorModeSelect.value,
        quality_mode: qualityModeSelect.value,
        format_id: formatIdSelect.value,
        native_app: activeDevice === 'roku' && nativeAppCheckbox.checked,
        force_remux: forceRemuxCheckbox.checked,
        use_hw_encode: useHwEncodeCheckbox.checked,
        use_proxy: useProxyCheckbox.checked,
        referer: customRefererInput.value.trim(),
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Request failed');

    showMediaInfo(data);
    if (doCast) {
      localStorage.setItem('caster_ip_' + activeDevice, target.target_ip);
      setStatus(`Casting "${data.title}" to ${label} (${target.target_ip})!`, 'ok');
    } else {
      setStatus(`Extracted stream for "${data.title}".`, 'ok');
    }
  } catch (err) {
    setStatus(err.message, 'err');
  } finally {
    castBtn.disabled = false;
    extractBtn.disabled = false;
  }
}

// Local Files
async function loadLocalDir(dirPath) {
  localList.innerHTML = '<div class="list-item"><span class="list-item-sub">Loading...</span></div>';
  try {
    const qs = dirPath ? '?dir=' + encodeURIComponent(dirPath) : '';
    const res = await fetch('/api/local/list' + qs);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Could not open folder');
    localDirInput.value = data.dir;
    localList.innerHTML = '';

    function makeListRow(titleText, subText, btnText, btnClass, onClick) {
      const row = document.createElement('div');
      row.className = 'list-item';
      const main = document.createElement('div');
      main.className = 'list-item-main';
      const titleEl = document.createElement('div');
      titleEl.className = 'list-item-title';
      titleEl.textContent = titleText;
      main.appendChild(titleEl);
      if (subText) {
        const subEl = document.createElement('div');
        subEl.className = 'list-item-sub';
        subEl.textContent = subText;
        main.appendChild(subEl);
      }
      const btn = document.createElement('button');
      btn.className = btnClass;
      btn.type = 'button';
      btn.textContent = btnText;
      btn.onclick = onClick;
      row.appendChild(main);
      row.appendChild(btn);
      return row;
    }

    if (data.parent) {
      localList.appendChild(
        makeListRow('📁 .. (Parent folder)', '', 'Up', 'btn-secondary btn-sm', () => loadLocalDir(data.parent))
      );
    }

    for (const f of data.folders) {
      localList.appendChild(
        makeListRow('📁 ' + f.name, '', 'Open', 'btn-secondary btn-sm', () => loadLocalDir(f.path))
      );
    }

    for (const v of data.files) {
      const badge = v.needs_remux ? ' • auto ffmpeg HLS' : ' • direct';
      const subTag = v.subtitle ? ' • CC' : '';
      const sub = `${v.size_mb} MB • ${v.ext.toUpperCase()}${badge}${subTag}`;
      const row = makeListRow('🎬 ' + v.name, sub, 'Cast', 'btn-primary btn-sm', () => castLocalFile(v.path, v.name));
      const qBtn = document.createElement('button');
      qBtn.className = 'btn-secondary btn-sm';
      qBtn.type = 'button';
      qBtn.textContent = '+ Queue';
      qBtn.onclick = () => addToQueue(v.name, v.path, 'local');
      row.insertBefore(qBtn, row.lastChild);
      localList.appendChild(row);
    }

    if (!data.folders.length && !data.files.length) {
      localList.innerHTML = '<div class="list-item"><span class="list-item-sub">No subfolders or video files in this directory.</span></div>';
    }
  } catch (err) {
    setStatus(err.message, 'err');
  }
}

async function castLocalFile(filePath, fileName) {
  const target = getTargetPayload();
  const label = DEVICE_META[activeDevice].label;
  if (!target.target_ip) return setStatus(`Please scan for a ${label} or enter its IP address first.`, 'err');
  setStatus(`Preparing "${fileName}" for ${label}...`, 'info');
  try {
    const res = await fetch('/api/local/cast', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...target,
        path: filePath,
        force_remux: localForceRemux.checked,
        use_hw_encode: useHwEncodeCheckbox.checked,
        use_subtitles: localSubtitles.checked,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Failed to cast local file');
    showMediaInfo(data);
    setStatus(`Casting "${data.title}" to ${label} (${target.target_ip})!`, 'ok');
  } catch (err) {
    setStatus(err.message, 'err');
  }
}

// IPTV / M3U
function renderM3uChannels() {
  const q = m3uFilter.value.trim().toLowerCase();
  const filtered = q
    ? m3uChannels.filter((c) => c.name.toLowerCase().includes(q) || c.group.toLowerCase().includes(q))
    : m3uChannels;

  m3uList.innerHTML = '';
  if (!filtered.length) {
    m3uList.innerHTML = '<div class="list-item"><span class="list-item-sub">No matching channels.</span></div>';
    return;
  }
  for (const ch of filtered.slice(0, 200)) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const main = document.createElement('div');
    main.className = 'list-item-main';
    const titleEl = document.createElement('div');
    titleEl.className = 'list-item-title';
    titleEl.textContent = ch.name;
    const subEl = document.createElement('div');
    subEl.className = 'list-item-sub';
    subEl.textContent = ch.group ? `${ch.group} • ${ch.url}` : ch.url;
    main.appendChild(titleEl);
    main.appendChild(subEl);
    const btn = document.createElement('button');
    btn.className = 'btn-primary btn-sm';
    btn.type = 'button';
    btn.textContent = 'Cast';
    btn.onclick = () => castM3uChannel(ch);
    row.appendChild(main);
    row.appendChild(btn);
    m3uList.appendChild(row);
  }
}

async function loadM3u(payload) {
  setStatus('Loading M3U playlist...', 'info');
  try {
    const res = await fetch('/api/m3u/parse', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Failed to parse M3U');
    m3uChannels = data.channels || [];
    renderM3uChannels();
    setStatus(`Loaded ${m3uChannels.length} channel(s).`, 'ok');
  } catch (err) {
    setStatus(err.message, 'err');
  }
}

async function castM3uChannel(ch) {
  const target = getTargetPayload();
  const label = DEVICE_META[activeDevice].label;
  if (!target.target_ip) return setStatus(`Please scan for a ${label} or enter its IP address first.`, 'err');
  setStatus(`Casting "${ch.name}" to ${label}...`, 'info');
  try {
    const res = await fetch('/api/cast', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...target,
        url: ch.url,
        title_override: ch.name,
        extractor_mode: 'direct',
        native_app: false,
        use_proxy: false,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Cast failed');
    showMediaInfo(data);
    setStatus(`Casting "${ch.name}" to ${label} (${target.target_ip})!`, 'ok');
  } catch (err) {
    setStatus(err.message, 'err');
  }
}

// Live Tab / Screen Capture -> ffmpeg HLS -> Roku
async function startLiveCapture() {
  const target = getTargetPayload();
  const label = DEVICE_META[activeDevice].label;
  if (!target.target_ip) return setStatus(`Please scan for a ${label} or enter its IP address first.`, 'err');
  if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
    return setStatus('Your browser does not support screen/tab capture here. Open http://localhost:8088 in Chrome, Edge, or Firefox.', 'err');
  }

  const h = captureQuality.value === '1080' ? 1080 : 720;
  const w = captureQuality.value === '1080' ? 1920 : 1280;

  try {
    captureStream = await navigator.mediaDevices.getDisplayMedia({
      video: { width: { ideal: w }, height: { ideal: h }, frameRate: { ideal: 30 } },
      audio: true,
    });
  } catch (err) {
    return setStatus('Tab/screen capture cancelled: ' + err.message, 'info');
  }

  captureStartBtn.disabled = true;
  captureStopBtn.disabled = false;
  captureCastSent = false;
  captureUploadChain = Promise.resolve();
  setStatus('Starting live HLS encoder — buffering first few seconds for Roku...', 'info');

  try {
    const startRes = await fetch('/api/capture/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...target, use_hw_encode: useHwEncodeCheckbox.checked }),
    });
    const startData = await startRes.json();
    if (!startRes.ok) throw new Error(startData.error || 'Could not start capture encoder');
    captureJobId = startData.job_id;
    const hlsUrl = startData.hls_url;

    const preferredTypes = [
      'video/webm;codecs=vp8,opus',
      'video/webm;codecs=vp9,opus',
      'video/webm',
    ];
    const mimeType = preferredTypes.find((t) => MediaRecorder.isTypeSupported(t)) || '';
    captureRecorder = new MediaRecorder(
      captureStream,
      mimeType ? { mimeType, videoBitsPerSecond: h === 1080 ? 4_500_000 : 2_500_000 } : undefined
    );

    captureRecorder.ondataavailable = (ev) => {
      if (!ev.data || !ev.data.size || !captureJobId) return;
      const jobId = captureJobId;
      const blob = ev.data;
      captureUploadChain = captureUploadChain.then(async () => {
        if (captureJobId !== jobId) return;
        const res = await fetch('/api/capture/chunk?job_id=' + encodeURIComponent(jobId), {
          method: 'POST',
          headers: { 'Content-Type': 'application/octet-stream' },
          body: blob,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Chunk upload failed');
        if (data.ready && !captureCastSent) {
          captureCastSent = true;
          const castRes = await fetch('/api/capture/cast', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ...target, job_id: jobId, hls_url: hlsUrl }),
          });
          const castData = await castRes.json();
          if (!castRes.ok) throw new Error(castData.error || 'Failed to cast live stream');
          showMediaInfo(castData);
          setStatus(`Live casting browser tab/screen to ${label} (${target.target_ip})!`, 'ok');
        }
      }).catch((err) => {
        setStatus(err.message, 'err');
        stopLiveCapture();
      });
    };

    captureStream.getVideoTracks().forEach((track) => {
      track.addEventListener('ended', () => stopLiveCapture());
    });

    captureRecorder.start(1000);
  } catch (err) {
    setStatus(err.message, 'err');
    await stopLiveCapture();
  }
}

async function stopLiveCapture() {
  const hadJob = Boolean(captureJobId);
  captureJobId = null;
  captureCastSent = false;
  try { if (captureRecorder && captureRecorder.state !== 'inactive') captureRecorder.stop(); } catch {}
  captureRecorder = null;
  if (captureStream) {
    captureStream.getTracks().forEach((t) => t.stop());
    captureStream = null;
  }
  captureStartBtn.disabled = false;
  captureStopBtn.disabled = true;
  if (hadJob) {
    try { await fetch('/api/capture/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }); } catch {}
    setStatus('Stopped live tab/screen cast.', 'info');
  }
}

captureStartBtn.addEventListener('click', startLiveCapture);
captureStopBtn.addEventListener('click', stopLiveCapture);

scanBtn.addEventListener('click', scanRokus);
castBtn.addEventListener('click', () => runCast(true));
extractBtn.addEventListener('click', () => runCast(false));
localLoadBtn.addEventListener('click', () => loadLocalDir(localDirInput.value));
m3uLoadBtn.addEventListener('click', () => {
  const url = m3uUrlInput.value.trim();
  if (!url) return setStatus('Enter an M3U playlist URL first.', 'err');
  loadM3u({ url });
});
m3uParseRawBtn.addEventListener('click', () => {
  const content = m3uRawInput.value.trim();
  if (!content) return setStatus('Paste M3U playlist text first.', 'err');
  loadM3u({ content });
});
m3uFilter.addEventListener('input', renderM3uChannels);

videoUrlInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') runCast(true); });
localDirInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') loadLocalDir(localDirInput.value); });

document.querySelectorAll('[data-key]').forEach((btn) => {
  btn.addEventListener('click', async () => {
    const target = getTargetPayload();
    const label = DEVICE_META[activeDevice].label;
    const statusEl = document.querySelector(`[data-device-remote-status="${activeDevice}"]`);
    if (!target.target_ip) {
      const msg = `Enter or select a ${label} IP above first.`;
      setStatus(msg, 'err');
      if (statusEl) { statusEl.textContent = msg; statusEl.className = 'roku-remote-status err'; }
      return;
    }
    try {
      const res = await fetch('/api/keypress', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...target, key: btn.dataset.key }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Keypress failed');
      const okMsg = `Sent ${btn.dataset.key} to ${label} (${target.target_ip}).`;
      if (statusEl) { statusEl.textContent = okMsg; statusEl.className = 'roku-remote-status ok'; }
      showToast(okMsg, 'ok');
    } catch (err) {
      setStatus(err.message, 'err');
      if (statusEl) { statusEl.textContent = err.message; statusEl.className = 'roku-remote-status err'; }
    }
  });
});

// ---- Dedicated Roku Remote Section ----
const rokuLed = document.getElementById('rokuLed');
const rokuRemoteStatus = document.getElementById('rokuRemoteStatus');
const rokuTextInput = document.getElementById('rokuTextInput');
const rokuTextSendBtn = document.getElementById('rokuTextSendBtn');
const rokuKeyboardNav = document.getElementById('rokuKeyboardNav');
const toggleRokuRemoteBtn = document.getElementById('toggleRokuRemoteBtn');
const rokuRemoteBodyWrap = document.getElementById('rokuRemoteBodyWrap');

function getRokuIpForRemote() {
  if (activeDevice === 'roku' && rokuIpInput.value.trim()) {
    return rokuIpInput.value.trim();
  }
  return (localStorage.getItem('caster_ip_roku') || localStorage.getItem('roku_caster_ip') || '').trim();
}

function setRokuRemoteStatus(msg, kind = '') {
  if (!rokuRemoteStatus) return;
  rokuRemoteStatus.textContent = msg;
  rokuRemoteStatus.className = 'roku-remote-status' + (kind ? ' ' + kind : '');
  if (kind) showToast(msg, kind);
}

function blinkRokuLed() {
  if (!rokuLed) return;
  rokuLed.classList.add('blink');
  setTimeout(() => rokuLed.classList.remove('blink'), 180);
}

async function sendRokuRemoteKey(key) {
  const rokuIp = getRokuIpForRemote();
  if (!rokuIp) {
    setRokuRemoteStatus('Enter or scan your Roku IP in the Roku tab above first.', 'err');
    return;
  }
  blinkRokuLed();
  try {
    const res = await fetch('/api/keypress', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ device_type: 'roku', target_ip: rokuIp, roku_ip: rokuIp, key }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Keypress failed');
    setRokuRemoteStatus(`Sent ${key} to Roku (${rokuIp}).`, 'ok');
  } catch (err) {
    setRokuRemoteStatus(err.message, 'err');
  }
}

document.querySelectorAll('[data-roku-key]').forEach((btn) => {
  btn.addEventListener('click', () => sendRokuRemoteKey(btn.dataset.rokuKey));
});

document.querySelectorAll('[data-roku-app]').forEach((btn) => {
  btn.addEventListener('click', async () => {
    const rokuIp = getRokuIpForRemote();
    if (!rokuIp) {
      setRokuRemoteStatus('Enter or scan your Roku IP in the Roku tab above first.', 'err');
      return;
    }
    blinkRokuLed();
    try {
      const res = await fetch('/api/roku/launch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target_ip: rokuIp, roku_ip: rokuIp, app: btn.dataset.rokuApp }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Channel launch failed');
      setRokuRemoteStatus(`Launched ${data.app || btn.dataset.rokuApp} on Roku.`, 'ok');
    } catch (err) {
      setRokuRemoteStatus(err.message, 'err');
    }
  });
});

async function sendRokuText() {
  if (!rokuTextInput) return;
  const text = rokuTextInput.value;
  if (!text) return;
  const rokuIp = getRokuIpForRemote();
  if (!rokuIp) {
    setRokuRemoteStatus('Enter or scan your Roku IP in the Roku tab above first.', 'err');
    return;
  }
  blinkRokuLed();
  try {
    const res = await fetch('/api/roku/text', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target_ip: rokuIp, roku_ip: rokuIp, text }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Failed to send text');
    rokuTextInput.value = '';
    setRokuRemoteStatus(`Typed "${text}" on Roku.`, 'ok');
  } catch (err) {
    setRokuRemoteStatus(err.message, 'err');
  }
}

if (rokuTextSendBtn) rokuTextSendBtn.addEventListener('click', sendRokuText);
if (rokuTextInput) {
  rokuTextInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      sendRokuText();
    }
  });
}

if (toggleRokuRemoteBtn && rokuRemoteBodyWrap) {
  toggleRokuRemoteBtn.addEventListener('click', () => {
    const hidden = rokuRemoteBodyWrap.style.display === 'none';
    rokuRemoteBodyWrap.style.display = hidden ? '' : 'none';
    toggleRokuRemoteBtn.textContent = hidden ? 'Hide Remote' : 'Show Remote';
  });
}

document.addEventListener('keydown', (e) => {
  if (!rokuKeyboardNav || !rokuKeyboardNav.checked) return;
  const tag = (document.activeElement && document.activeElement.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
  const map = {
    ArrowUp: 'Up',
    ArrowDown: 'Down',
    ArrowLeft: 'Left',
    ArrowRight: 'Right',
    Enter: 'Select',
    Backspace: 'Back',
    ' ': 'Play',
  };
  const rokuKey = map[e.key];
  if (rokuKey) {
    e.preventDefault();
    sendRokuRemoteKey(rokuKey);
  }
});

// Quality / Resolution Picker
async function loadFormats() {
  const url = videoUrlInput.value.trim();
  if (!url) return setStatus('Paste a video URL first to load available qualities.', 'err');
  formatsBtn.disabled = true;
  setStatus('Checking available video qualities...', 'info');
  try {
    const res = await fetch('/api/formats', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Could not load formats');
    formatIdSelect.innerHTML = '<option value="">Auto (Best Compatible)</option>';
    for (const f of data.formats || []) {
      const opt = document.createElement('option');
      opt.value = f.id;
      opt.textContent = f.label;
      formatIdSelect.appendChild(opt);
    }
    formatPickerWrap.style.display = 'block';
    setStatus(`Loaded ${(data.formats || []).length} quality option(s) for "${data.title}".`, 'ok');
  } catch (err) {
    setStatus(err.message, 'err');
  } finally {
    formatsBtn.disabled = false;
  }
}

// Queue, Favorites, History
function renderSimpleList(container, items, emptyText, buttonsBuilder) {
  container.innerHTML = '';
  if (!items || !items.length) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const span = document.createElement('span');
    span.className = 'list-item-sub';
    span.textContent = emptyText;
    row.appendChild(span);
    container.appendChild(row);
    return;
  }
  for (const item of items) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const main = document.createElement('div');
    main.className = 'list-item-main';
    const t = document.createElement('div');
    t.className = 'list-item-title';
    t.textContent = item.title || item.url;
    const s = document.createElement('div');
    s.className = 'list-item-sub';
    s.textContent = item.url;
    main.appendChild(t);
    main.appendChild(s);
    row.appendChild(main);
    const grp = document.createElement('div');
    grp.className = 'btn-group';
    buttonsBuilder(item).forEach((b) => grp.appendChild(b));
    row.appendChild(grp);
    container.appendChild(row);
  }
}

function mkBtn(text, cls, fn) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = cls;
  b.textContent = text;
  b.onclick = fn;
  return b;
}

async function castSavedItem(item) {
  if (item.kind === 'local') {
    await castLocalFile(item.url, item.title);
  } else {
    videoUrlInput.value = item.url;
    if (item.kind === 'direct') extractorModeSelect.value = 'direct';
    await runCast(true);
  }
}

function renderState(data) {
  renderSimpleList(queueList, data.queue, 'Queue is empty. Add videos with "+ Queue".', (item) => [
    mkBtn('Cast', 'btn-primary btn-sm', () => castSavedItem(item)),
    mkBtn('✕', 'btn-secondary btn-sm', async () => {
      const r = await fetch('/api/queue/remove', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: item.id }) });
      if (r.ok) renderState(await r.json());
    }),
  ]);
  renderSimpleList(favList, data.favorites, 'No favorites yet. Click "★ Favorite" on any URL.', (item) => [
    mkBtn('Cast', 'btn-primary btn-sm', () => castSavedItem(item)),
    mkBtn('+ Q', 'btn-secondary btn-sm', () => addToQueue(item.title, item.url, item.kind)),
    mkBtn('✕', 'btn-secondary btn-sm', async () => {
      const r = await fetch('/api/favorites/remove', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: item.id }) });
      if (r.ok) renderState(await r.json());
    }),
  ]);
  renderSimpleList(historyList, data.history, 'No recent casts yet.', (item) => [
    mkBtn('Cast', 'btn-primary btn-sm', () => castSavedItem(item)),
    mkBtn('★', 'btn-secondary btn-sm', () => addFavorite(item.title, item.url, item.kind)),
  ]);
}

async function loadState() {
  try {
    const res = await fetch('/api/state');
    if (res.ok) renderState(await res.json());
  } catch {}
}

async function addToQueue(title, url, kind = 'web') {
  if (!url) return setStatus('Enter a URL first.', 'err');
  const res = await fetch('/api/queue/add', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title: title || url, url, kind }),
  });
  if (res.ok) {
    renderState(await res.json());
    setStatus(`Added "${title || url}" to queue.`, 'ok');
  }
}

async function addFavorite(title, url, kind = 'web') {
  if (!url) return setStatus('Enter a URL first.', 'err');
  const res = await fetch('/api/favorites/add', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title: title || url, url, kind }),
  });
  if (res.ok) {
    renderState(await res.json());
    setStatus(`Saved "${title || url}" to favorites.`, 'ok');
  }
}

async function loadPhoneRemote() {
  try {
    const res = await fetch('/api/phone-remote');
    if (!res.ok) return;
    const data = await res.json();
    phoneUrlText.textContent = data.lan_url;
    if (data.qr_svg) {
      qrImg.src = data.qr_svg;
      qrImg.style.display = 'block';
    }
    if (data.allow_lan_ui) {
      phonePinText.textContent = data.pin ? `Phone Remote PIN: ${data.pin}` : 'Phone Remote is enabled (no PIN).';
      phoneHintText.textContent = 'Scan this QR code on your phone (connected to the same Wi-Fi) to open the remote.';
    } else {
      phonePinText.textContent = 'LAN Phone Remote is currently disabled for security.';
      phoneHintText.textContent = 'To enable it, start the server with: python3 roku_caster.py --allow-lan-ui (auto-generates a 4-digit PIN).';
    }
  } catch {}
}

async function pollEncoderStatus() {
  try {
    const res = await fetch('/api/status');
    if (!res.ok) return;
    const st = await res.json();
    if (st.active) {
      encoderText.textContent = `ffmpeg active: ${st.mode} (${st.encoder}) • ${st.elapsed_s}s`;
      encoderBar.classList.add('show');
    } else {
      encoderBar.classList.remove('show');
    }
  } catch {}
}

pinInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') pinSubmitBtn.click(); });
pinSubmitBtn.addEventListener('click', async () => {
  pinErr.textContent = '';
  const res = await fetch('/api/auth/pin', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pin: pinInput.value.trim() }),
  });
  if (res.ok) {
    pinOverlay.classList.remove('show');
    // Local Media Library, Scanner & Menu System
document.querySelectorAll('#localSubTabs [data-localview]').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#localSubTabs [data-localview]').forEach((b) => b.classList.remove('active'));
    document.querySelectorAll('#tab-local .subpanel').forEach((p) => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('localview-' + btn.dataset.localview).classList.add('active');
    if (btn.dataset.localview === 'browse' && !localDirInput.value) loadLocalDir('');
  });
});

document.querySelectorAll('#libCategoryPills [data-cat]').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#libCategoryPills [data-cat]').forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    activeLibCategory = btn.dataset.cat;
    renderLibrary();
  });
});

function renderFoldersManager() {
  const savedPaths = new Set((libraryData.folders || []).map((f) => f.path));

  // Suggested quick-add chips (including detected external drives / SD cards)
  suggestedFoldersRow.innerHTML = '';
  for (const s of libraryData.suggested || []) {
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = savedPaths.has(s.path) ? 'pill-btn active' : 'pill-btn';
    chip.textContent = (savedPaths.has(s.path) ? '✓ ' : '+ ') + s.label;
    chip.title = s.path;
    chip.onclick = () => addLibraryFolder(s.path, s.label);
    suggestedFoldersRow.appendChild(chip);
  }

  // Folder filter dropdown in Library view
  const prevFilter = libFolderFilter.value;
  libFolderFilter.innerHTML = '<option value="">All Folders</option>';
  for (const f of libraryData.folders || []) {
    const opt = document.createElement('option');
    opt.value = f.label;
    opt.textContent = f.label;
    libFolderFilter.appendChild(opt);
  }
  libFolderFilter.value = prevFilter;

  // Saved scan folders list
  savedFoldersList.innerHTML = '';
  if (!(libraryData.folders || []).length) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const sp = document.createElement('span');
    sp.className = 'list-item-sub';
    sp.textContent = 'No media folders saved yet. Click a quick-add button above or add a path.';
    row.appendChild(sp);
    savedFoldersList.appendChild(row);
    return;
  }
  for (const f of libraryData.folders) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const main = document.createElement('div');
    main.className = 'list-item-main';
    const t = document.createElement('div');
    t.className = 'list-item-title';
    t.textContent = '📁 ' + f.label;
    const sub = document.createElement('div');
    sub.className = 'list-item-sub';
    sub.textContent = f.path;
    main.appendChild(t);
    main.appendChild(sub);
    const rm = document.createElement('button');
    rm.type = 'button';
    rm.className = 'btn-secondary btn-sm';
    rm.textContent = 'Remove';
    rm.onclick = () => removeLibraryFolder(f.path);
    row.appendChild(main);
    row.appendChild(rm);
    savedFoldersList.appendChild(row);
  }
}

function renderLibrary() {
  const allItems = libraryData.items || [];
  libCount.textContent = String(allItems.length);
  const q = libSearchInput.value.trim().toLowerCase();
  const folderFilter = libFolderFilter.value;
  const sortMode = libSortSelect.value;

  let filtered = allItems.filter((item) => {
    if (activeLibCategory === 'movie' && item.category !== 'movie') return false;
    if (activeLibCategory === 'tv' && item.category !== 'tv') return false;
    if (activeLibCategory === 'subtitles' && !item.subtitle) return false;
    if (folderFilter && item.folder_label !== folderFilter) return false;
    if (q) {
      const hay = `${item.title} ${item.name} ${item.subfolder} ${item.folder_label}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (activeLibCategory === 'recent' || sortMode === 'newest') {
    filtered = [...filtered].sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
  } else if (sortMode === 'largest') {
    filtered = [...filtered].sort((a, b) => (b.size_mb || 0) - (a.size_mb || 0));
  } else {
    filtered = [...filtered].sort((a, b) => (a.title || '').localeCompare(b.title || ''));
  }

  libraryList.innerHTML = '';
  if (!filtered.length) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const sp = document.createElement('span');
    sp.className = 'list-item-sub';
    sp.textContent = allItems.length
      ? 'No videos match your current filter/search.'
      : 'Library is empty. Pick folders in "Scan Folders" and click "Scan Media".';
    row.appendChild(sp);
    libraryList.appendChild(row);
    return;
  }

  for (const v of filtered.slice(0, 250)) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const main = document.createElement('div');
    main.className = 'list-item-main';
    const t = document.createElement('div');
    t.className = 'list-item-title';
    t.textContent = (v.category === 'tv' ? '📺 ' : '🎬 ') + v.title;
    const parts = [v.folder_label];
    if (v.subfolder) parts.push(v.subfolder);
    parts.push(`${v.size_mb} MB`);
    parts.push(v.ext.toUpperCase());
    if (v.subtitle) parts.push('CC');
    if (v.needs_remux) parts.push('auto HLS');
    const sub = document.createElement('div');
    sub.className = 'list-item-sub';
    sub.textContent = parts.join(' • ');
    main.appendChild(t);
    main.appendChild(sub);

    const grp = document.createElement('div');
    grp.className = 'btn-group';
    grp.appendChild(mkBtn('Cast', 'btn-primary btn-sm', () => castLocalFile(v.path, v.title)));
    grp.appendChild(mkBtn('+ Q', 'btn-secondary btn-sm', () => addToQueue(v.title, v.path, 'local')));
    grp.appendChild(mkBtn('★', 'btn-secondary btn-sm', () => addFavorite(v.title, v.path, 'local')));

    row.appendChild(main);
    row.appendChild(grp);
    libraryList.appendChild(row);
  }
}

async function loadLibrary() {
  try {
    const res = await fetch('/api/local/library');
    if (!res.ok) return;
    libraryData = await res.json();
    renderFoldersManager();
    renderLibrary();
  } catch {}
}

async function addLibraryFolder(path, label = '') {
  if (!path) return setStatus('Enter a folder path first.', 'err');
  try {
    const res = await fetch('/api/local/folders/add', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, label }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Could not add folder');
    libraryData = data;
    addMediaFolderInput.value = '';
    renderFoldersManager();
    setStatus(`Added folder "${path}". Click "Scan Media" to index videos.`, 'ok');
  } catch (err) {
    setStatus(err.message, 'err');
  }
}

async function removeLibraryFolder(path) {
  try {
    const res = await fetch('/api/local/folders/remove', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }),
    });
    if (res.ok) {
      libraryData = await res.json();
      renderFoldersManager();
      setStatus('Removed folder from scan list.', 'info');
    }
  } catch {}
}

async function scanMediaLibrary() {
  scanLibraryBtn.disabled = true;
  scanLibraryBtn.textContent = 'Scanning...';
  setStatus('Scanning saved media folders...', 'info');
  try {
    const res = await fetch('/api/local/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Scan failed');
    libraryData = data;
    renderFoldersManager();
    renderLibrary();
    setStatus(`Scan complete! Indexed ${data.scanned_count} video(s) across ${(data.folders || []).length} folder(s).`, 'ok');
  } catch (err) {
    setStatus(err.message, 'err');
  } finally {
    scanLibraryBtn.disabled = false;
    scanLibraryBtn.textContent = 'Scan Media';
  }
}

scanLibraryBtn.addEventListener('click', scanMediaLibrary);
addMediaFolderBtn.addEventListener('click', () => addLibraryFolder(addMediaFolderInput.value.trim()));
addCurrentDirBtn.addEventListener('click', () => addLibraryFolder(localDirInput.value.trim()));
libSearchInput.addEventListener('input', renderLibrary);
libFolderFilter.addEventListener('change', renderLibrary);
libSortSelect.addEventListener('change', renderLibrary);

loadCapabilities();
    applyDeviceTab(activeDevice, true);
  } else {
    pinErr.textContent = 'Incorrect PIN. Check the PIN shown on your computer.';
  }
});

formatsBtn.addEventListener('click', loadFormats);
webQueueBtn.addEventListener('click', () => addToQueue(videoUrlInput.value.trim(), videoUrlInput.value.trim(), extractorModeSelect.value === 'direct' ? 'direct' : 'web'));
webFavBtn.addEventListener('click', () => addFavorite(videoUrlInput.value.trim(), videoUrlInput.value.trim(), extractorModeSelect.value === 'direct' ? 'direct' : 'web'));
playNextBtn.addEventListener('click', async () => {
  const target = getTargetPayload();
  if (!target.target_ip) return setStatus('Select or enter a target device IP first.', 'err');
  setStatus('Playing next item from queue...', 'info');
  const res = await fetch('/api/queue/next', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...target, use_hw_encode: useHwEncodeCheckbox.checked, use_subtitles: localSubtitles.checked }),
  });
  const data = await res.json();
  if (!res.ok) return setStatus(data.error || 'Queue error', 'err');
  showMediaInfo(data);
  setStatus(`Casting "${data.title}" from queue!`, 'ok');
  loadState();
});
clearQueueBtn.addEventListener('click', async () => {
  const r = await fetch('/api/queue/clear', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  if (r.ok) renderState(await r.json());
});
clearHistoryBtn.addEventListener('click', async () => {
  const r = await fetch('/api/history/clear', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  if (r.ok) renderState(await r.json());
});
stopStreamBtn.addEventListener('click', async () => {
  await fetch('/api/stream/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  encoderBar.classList.remove('show');
  setStatus('Stopped active ffmpeg stream.', 'info');
});

// Local Media Library, Scanner & Menu System
document.querySelectorAll('#localSubTabs [data-localview]').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#localSubTabs [data-localview]').forEach((b) => b.classList.remove('active'));
    document.querySelectorAll('#tab-local .subpanel').forEach((p) => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('localview-' + btn.dataset.localview).classList.add('active');
    if (btn.dataset.localview === 'browse' && !localDirInput.value) loadLocalDir('');
  });
});

document.querySelectorAll('#libCategoryPills [data-cat]').forEach((btn) => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#libCategoryPills [data-cat]').forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    activeLibCategory = btn.dataset.cat;
    renderLibrary();
  });
});

function renderFoldersManager() {
  const savedPaths = new Set((libraryData.folders || []).map((f) => f.path));

  // Suggested quick-add chips (including detected external drives / SD cards)
  suggestedFoldersRow.innerHTML = '';
  for (const s of libraryData.suggested || []) {
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = savedPaths.has(s.path) ? 'pill-btn active' : 'pill-btn';
    chip.textContent = (savedPaths.has(s.path) ? '✓ ' : '+ ') + s.label;
    chip.title = s.path;
    chip.onclick = () => addLibraryFolder(s.path, s.label);
    suggestedFoldersRow.appendChild(chip);
  }

  // Folder filter dropdown in Library view
  const prevFilter = libFolderFilter.value;
  libFolderFilter.innerHTML = '<option value="">All Folders</option>';
  for (const f of libraryData.folders || []) {
    const opt = document.createElement('option');
    opt.value = f.label;
    opt.textContent = f.label;
    libFolderFilter.appendChild(opt);
  }
  libFolderFilter.value = prevFilter;

  // Saved scan folders list
  savedFoldersList.innerHTML = '';
  if (!(libraryData.folders || []).length) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const sp = document.createElement('span');
    sp.className = 'list-item-sub';
    sp.textContent = 'No media folders saved yet. Click a quick-add button above or add a path.';
    row.appendChild(sp);
    savedFoldersList.appendChild(row);
    return;
  }
  for (const f of libraryData.folders) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const main = document.createElement('div');
    main.className = 'list-item-main';
    const t = document.createElement('div');
    t.className = 'list-item-title';
    t.textContent = '📁 ' + f.label;
    const sub = document.createElement('div');
    sub.className = 'list-item-sub';
    sub.textContent = f.path;
    main.appendChild(t);
    main.appendChild(sub);
    const rm = document.createElement('button');
    rm.type = 'button';
    rm.className = 'btn-secondary btn-sm';
    rm.textContent = 'Remove';
    rm.onclick = () => removeLibraryFolder(f.path);
    row.appendChild(main);
    row.appendChild(rm);
    savedFoldersList.appendChild(row);
  }
}

function renderLibrary() {
  const allItems = libraryData.items || [];
  libCount.textContent = String(allItems.length);
  const q = libSearchInput.value.trim().toLowerCase();
  const folderFilter = libFolderFilter.value;
  const sortMode = libSortSelect.value;

  let filtered = allItems.filter((item) => {
    if (activeLibCategory === 'movie' && item.category !== 'movie') return false;
    if (activeLibCategory === 'tv' && item.category !== 'tv') return false;
    if (activeLibCategory === 'subtitles' && !item.subtitle) return false;
    if (folderFilter && item.folder_label !== folderFilter) return false;
    if (q) {
      const hay = `${item.title} ${item.name} ${item.subfolder} ${item.folder_label}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (activeLibCategory === 'recent' || sortMode === 'newest') {
    filtered = [...filtered].sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
  } else if (sortMode === 'largest') {
    filtered = [...filtered].sort((a, b) => (b.size_mb || 0) - (a.size_mb || 0));
  } else {
    filtered = [...filtered].sort((a, b) => (a.title || '').localeCompare(b.title || ''));
  }

  libraryList.innerHTML = '';
  if (!filtered.length) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const sp = document.createElement('span');
    sp.className = 'list-item-sub';
    sp.textContent = allItems.length
      ? 'No videos match your current filter/search.'
      : 'Library is empty. Pick folders in "Scan Folders" and click "Scan Media".';
    row.appendChild(sp);
    libraryList.appendChild(row);
    return;
  }

  for (const v of filtered.slice(0, 250)) {
    const row = document.createElement('div');
    row.className = 'list-item';
    const main = document.createElement('div');
    main.className = 'list-item-main';
    const t = document.createElement('div');
    t.className = 'list-item-title';
    t.textContent = (v.category === 'tv' ? '📺 ' : '🎬 ') + v.title;
    const parts = [v.folder_label];
    if (v.subfolder) parts.push(v.subfolder);
    parts.push(`${v.size_mb} MB`);
    parts.push(v.ext.toUpperCase());
    if (v.subtitle) parts.push('CC');
    if (v.needs_remux) parts.push('auto HLS');
    const sub = document.createElement('div');
    sub.className = 'list-item-sub';
    sub.textContent = parts.join(' • ');
    main.appendChild(t);
    main.appendChild(sub);

    const grp = document.createElement('div');
    grp.className = 'btn-group';
    grp.appendChild(mkBtn('Cast', 'btn-primary btn-sm', () => castLocalFile(v.path, v.title)));
    grp.appendChild(mkBtn('+ Q', 'btn-secondary btn-sm', () => addToQueue(v.title, v.path, 'local')));
    grp.appendChild(mkBtn('★', 'btn-secondary btn-sm', () => addFavorite(v.title, v.path, 'local')));

    row.appendChild(main);
    row.appendChild(grp);
    libraryList.appendChild(row);
  }
}

async function loadLibrary() {
  try {
    const res = await fetch('/api/local/library');
    if (!res.ok) return;
    libraryData = await res.json();
    renderFoldersManager();
    renderLibrary();
  } catch {}
}

async function addLibraryFolder(path, label = '') {
  if (!path) return setStatus('Enter a folder path first.', 'err');
  try {
    const res = await fetch('/api/local/folders/add', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, label }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Could not add folder');
    libraryData = data;
    addMediaFolderInput.value = '';
    renderFoldersManager();
    setStatus(`Added folder "${path}". Click "Scan Media" to index videos.`, 'ok');
  } catch (err) {
    setStatus(err.message, 'err');
  }
}

async function removeLibraryFolder(path) {
  try {
    const res = await fetch('/api/local/folders/remove', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }),
    });
    if (res.ok) {
      libraryData = await res.json();
      renderFoldersManager();
      setStatus('Removed folder from scan list.', 'info');
    }
  } catch {}
}

async function scanMediaLibrary() {
  scanLibraryBtn.disabled = true;
  scanLibraryBtn.textContent = 'Scanning...';
  setStatus('Scanning saved media folders...', 'info');
  try {
    const res = await fetch('/api/local/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Scan failed');
    libraryData = data;
    renderFoldersManager();
    renderLibrary();
    setStatus(`Scan complete! Indexed ${data.scanned_count} video(s) across ${(data.folders || []).length} folder(s).`, 'ok');
  } catch (err) {
    setStatus(err.message, 'err');
  } finally {
    scanLibraryBtn.disabled = false;
    scanLibraryBtn.textContent = 'Scan Media';
  }
}

scanLibraryBtn.addEventListener('click', scanMediaLibrary);
addMediaFolderBtn.addEventListener('click', () => addLibraryFolder(addMediaFolderInput.value.trim()));
addCurrentDirBtn.addEventListener('click', () => addLibraryFolder(localDirInput.value.trim()));
libSearchInput.addEventListener('input', renderLibrary);
libFolderFilter.addEventListener('change', renderLibrary);
libSortSelect.addEventListener('change', renderLibrary);

loadCapabilities();
applyDeviceTab(activeDevice, true);
setInterval(pollEncoderStatus, 4000);
