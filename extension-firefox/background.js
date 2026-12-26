// Detects .m3u8 / .mp4 media requests per tab and stores them with their request headers.

const tabStreams = new Map(); // tabId -> Map(url -> { url, format, headers, title, ts })
const pendingHeaders = new Map(); // requestId -> { Referer?, Origin?, 'User-Agent'? }

const MEDIA_URL_RE = /\.(m3u8|mp4|m4v)(\?|#|$)/i;
const IGNORE_URL_RE = /\.(ts|m4s|vtt|srt|jpg|jpeg|png|webp|gif|css|js)(\?|#|$)/i;

function classifyMedia(url, contentType = '') {
  const lowerUrl = (url || '').toLowerCase();
  const lowerCt = (contentType || '').toLowerCase();
  if (IGNORE_URL_RE.test(lowerUrl)) return null;
  if (lowerUrl.includes('.m3u8') || lowerCt.includes('mpegurl') || lowerCt.includes('x-mpegurl')) {
    return 'hls';
  }
  if (MEDIA_URL_RE.test(lowerUrl) || lowerCt.includes('video/mp4')) {
    return 'mp4';
  }
  return null;
}

function updateBadge(tabId) {
  const map = tabStreams.get(tabId);
  const count = map ? map.size : 0;
  try {
    const p1 = chrome.action.setBadgeText({ tabId, text: count > 0 ? String(count) : '' });
    if (p1 && typeof p1.catch === 'function') p1.catch(() => {});
    if (count > 0) {
      const p2 = chrome.action.setBadgeBackgroundColor({ tabId, color: '#7c4dff' });
      if (p2 && typeof p2.catch === 'function') p2.catch(() => {});
    }
  } catch {}
}

function recordStream(tabId, url, format, headers) {
  if (tabId < 0 || !url.startsWith('http')) return;
  let map = tabStreams.get(tabId);
  if (!map) {
    map = new Map();
    tabStreams.set(tabId, map);
  }
  const existing = map.get(url);
  map.set(url, {
    url,
    format,
    headers: { ...(existing?.headers || {}), ...(headers || {}) },
    ts: Date.now(),
  });
  // Keep at most 25 entries per tab
  if (map.size > 25) {
    const oldestKey = map.keys().next().value;
    map.delete(oldestKey);
  }
  updateBadge(tabId);
}

function onBeforeSendHeaders(details) {
  if (details.tabId < 0) return;
  const picked = {};
  for (const h of details.requestHeaders || []) {
    const lower = h.name.toLowerCase();
    if (lower === 'referer' || lower === 'origin' || lower === 'user-agent') {
      picked[h.name] = h.value || '';
    }
  }
  pendingHeaders.set(details.requestId, picked);
  setTimeout(() => pendingHeaders.delete(details.requestId), 15000);

  const fmt = classifyMedia(details.url, '');
  if (fmt) {
    recordStream(details.tabId, details.url, fmt, picked);
  }
}

try {
  // Chrome/Chromium supports 'extraHeaders'; Firefox throws if it is passed.
  chrome.webRequest.onBeforeSendHeaders.addListener(
    onBeforeSendHeaders,
    { urls: ['<all_urls>'] },
    ['requestHeaders', 'extraHeaders']
  );
} catch {
  chrome.webRequest.onBeforeSendHeaders.addListener(
    onBeforeSendHeaders,
    { urls: ['<all_urls>'] },
    ['requestHeaders']
  );
}

chrome.webRequest.onHeadersReceived.addListener(
  (details) => {
    if (details.tabId < 0) return;
    const ctHeader = (details.responseHeaders || []).find(
      (h) => h.name.toLowerCase() === 'content-type'
    );
    const ct = ctHeader ? ctHeader.value || '' : '';
    const fmt = classifyMedia(details.url, ct);
    if (fmt) {
      const reqHeaders = pendingHeaders.get(details.requestId) || {};
      recordStream(details.tabId, details.url, fmt, reqHeaders);
    }
  },
  { urls: ['<all_urls>'] },
  ['responseHeaders']
);

chrome.tabs.onRemoved.addListener((tabId) => {
  tabStreams.delete(tabId);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo.status === 'loading' && changeInfo.url) {
    tabStreams.delete(tabId);
    updateBadge(tabId);
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg.type === 'GET_STREAMS') {
    const map = tabStreams.get(msg.tabId);
    const list = map ? Array.from(map.values()).sort((a, b) => b.ts - a.ts) : [];
    sendResponse({ streams: list });
    return true;
  }
  if (msg.type === 'CLEAR_STREAMS') {
    tabStreams.delete(msg.tabId);
    updateBadge(msg.tabId);
    sendResponse({ ok: true });
    return true;
  }
  return false;
});
