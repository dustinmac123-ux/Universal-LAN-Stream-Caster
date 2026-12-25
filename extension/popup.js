const serverUrlInput = document.getElementById('serverUrl');
const rokuIpInput = document.getElementById('rokuIp');
const scanBtn = document.getElementById('scanBtn');
const useRemuxCheckbox = document.getElementById('useRemux');
const castPageBtn = document.getElementById('castPageBtn');
const streamsList = document.getElementById('streamsList');
const statusBox = document.getElementById('statusBox');

let currentTab = null;

function setStatus(msg, kind = 'info') {
  statusBox.textContent = msg;
  statusBox.className = 'status show ' + kind;
}

function getServerBase() {
  return serverUrlInput.value.trim().replace(/\/+$/, '') || 'http://localhost:8088';
}

async function saveSettings() {
  await chrome.storage.local.set({
    serverUrl: getServerBase(),
    rokuIp: rokuIpInput.value.trim(),
    useRemux: useRemuxCheckbox.checked,
  });
}

async function loadSettings() {
  const data = await chrome.storage.local.get(['serverUrl', 'rokuIp', 'useRemux']);
  if (data.serverUrl) serverUrlInput.value = data.serverUrl;
  if (data.rokuIp) rokuIpInput.value = data.rokuIp;
  if (typeof data.useRemux === 'boolean') useRemuxCheckbox.checked = data.useRemux;
}

async function scanRoku() {
  setStatus('Scanning LAN for Roku...', 'info');
  try {
    const res = await fetch(getServerBase() + '/api/discover');
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Discovery failed');
    if (data.devices && data.devices.length) {
      rokuIpInput.value = data.devices[0].ip;
      await saveSettings();
      setStatus(`Found ${data.devices[0].name} (${data.devices[0].ip})`, 'ok');
    } else {
      setStatus('No Roku found via SSDP. Enter IP manually.', 'info');
    }
  } catch (err) {
    setStatus('Cannot reach local server at ' + getServerBase() + '. Is roku_caster.py running?', 'err');
  }
}

async function castStream(stream) {
  const rokuIp = rokuIpInput.value.trim();
  if (!rokuIp) return setStatus('Enter or scan for your Roku IP first.', 'err');
  await saveSettings();
  setStatus('Sending stream to Roku...', 'info');

  try {
    const extraHeaders = { ...(stream.headers || {}) };
    if (currentTab?.url && !extraHeaders.Referer && !extraHeaders.referer) {
      extraHeaders.Referer = currentTab.url;
    }

    const res = await fetch(getServerBase() + '/api/cast', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        url: stream.url,
        title_override: currentTab?.title || 'Browser Video',
        roku_ip: rokuIp,
        extractor_mode: 'direct',
        native_app: false,
        force_remux: useRemuxCheckbox.checked,
        use_proxy: !useRemuxCheckbox.checked,
        extra_headers: extraHeaders,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Cast failed');
    setStatus(`Casting "${data.title}" to Roku (${rokuIp})!`, 'ok');
  } catch (err) {
    setStatus(err.message, 'err');
  }
}

async function castCurrentPage() {
  const rokuIp = rokuIpInput.value.trim();
  if (!rokuIp) return setStatus('Enter or scan for your Roku IP first.', 'err');
  if (!currentTab?.url) return setStatus('No active tab URL.', 'err');
  await saveSettings();
  setStatus('Casting current page URL...', 'info');

  try {
    const res = await fetch(getServerBase() + '/api/cast', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        url: currentTab.url,
        roku_ip: rokuIp,
        extractor_mode: 'auto',
        native_app: true,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Cast failed');
    setStatus(`Casting "${data.title}" to Roku (${rokuIp})!`, 'ok');
  } catch (err) {
    setStatus(err.message, 'err');
  }
}

function renderStreams(streams) {
  streamsList.innerHTML = '';
  if (!streams.length) {
    streamsList.innerHTML = '<div class="empty">No .m3u8 or .mp4 streams detected on this tab yet. Press Play on the video, then reopen this popup.</div>';
    return;
  }
  for (const s of streams) {
    const row = document.createElement('div');
    row.className = 'item';
    const info = document.createElement('div');
    info.className = 'item-info';
    const badge = document.createElement('span');
    badge.className = 'badge';
    badge.textContent = (s.format || 'video').toUpperCase();
    const urlDiv = document.createElement('div');
    urlDiv.className = 'item-url';
    urlDiv.title = s.url;
    urlDiv.textContent = s.url;
    info.appendChild(badge);
    info.appendChild(urlDiv);

    const btn = document.createElement('button');
    btn.className = 'btn-primary';
    btn.textContent = 'Cast';
    btn.onclick = () => castStream(s);

    row.appendChild(info);
    row.appendChild(btn);
    streamsList.appendChild(row);
  }
}

serverUrlInput.addEventListener('change', saveSettings);
rokuIpInput.addEventListener('change', saveSettings);
useRemuxCheckbox.addEventListener('change', saveSettings);
scanBtn.addEventListener('click', scanRoku);
castPageBtn.addEventListener('click', castCurrentPage);

(async () => {
  await loadSettings();
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  currentTab = tab || null;
  if (currentTab) {
    chrome.runtime.sendMessage({ type: 'GET_STREAMS', tabId: currentTab.id }, (resp) => {
      renderStreams(resp?.streams || []);
    });
  }
  if (!rokuIpInput.value.trim()) {
    scanRoku();
  }
})();
