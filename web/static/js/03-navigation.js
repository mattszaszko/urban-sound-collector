/* noiserisk web UI — Page navigation, page state from the server, viewer locks, shared helpers.
 * Classic script; files load in numeric order and share globals.
 */
// ── Path-based page navigation (sidebar) ──────────────────────────
const PAGE_PATHS = {
  record: '/record',
  data: '/data',
  'settings-system': '/settings/system',
  'settings-recording': '/settings/recording',
  'settings-ml': '/settings/ml',
  'settings-data': '/settings/data',
  'settings-labels': '/settings/labels',
};
const PAGE_CRUMBS = {
  record: 'record',
  data: 'data-store',
  'settings-system': 'settings / system',
  'settings-recording': 'settings / options',
  'settings-ml': 'settings / ml',
  'settings-data': 'settings / data',
  'settings-labels': 'settings / labels',
  analyze: 'inspect',
  report: 'report',
};
const SETTINGS_PAGES = new Set([
  'settings-system',
  'settings-recording',
  'settings-ml',
  'settings-data',
  'settings-labels',
]);
const tabPanels = {
  record: document.getElementById('panel-record'),
  data: document.getElementById('panel-data'),
  'settings-system': document.getElementById('panel-settings-system'),
  'settings-recording': document.getElementById('panel-settings-recording'),
  'settings-ml': document.getElementById('panel-settings-ml'),
  'settings-data': document.getElementById('panel-settings-data'),
  'settings-labels': document.getElementById('panel-settings-labels'),
  analyze: document.getElementById('panel-analyze'),
  report: document.getElementById('panel-report'),
};
let promptsLoaded = false;
let triggersLoaded = false;
let systemHealthTimer = null;

function currentPageName() {
  return document.body.getAttribute('data-active-page') || 'record';
}

function navActiveForPage(page) {
  if (page === 'analyze' || page === 'report' || page === 'data') return 'data';
  return page;
}

function isSettingsPage(page) {
  return SETTINGS_PAGES.has(page);
}

function setSidebarOpen(open) {
  document.body.classList.toggle('sidebar-open', !!open);
  const btn = document.getElementById('sidebar-toggle');
  const backdrop = document.getElementById('sidebar-backdrop');
  if (btn) btn.setAttribute('aria-expanded', open ? 'true' : 'false');
  if (backdrop) backdrop.hidden = !open;
}

function showPage(name, { push = false } = {}) {
  const page = PAGE_PATHS[name] ? name : 'record';

  document.body.setAttribute('data-active-page', page);
  document.body.setAttribute('data-nav-active', navActiveForPage(page));

  Object.entries(tabPanels).forEach(([key, panel]) => {
    if (!panel) return;
    const on = key === page;
    panel.classList.toggle('active', on);
    panel.hidden = !on;
  });

  document.querySelectorAll('.sidebar-nav .nav-link[data-nav]').forEach((link) => {
    const on = link.getAttribute('data-nav') === navActiveForPage(page);
    link.classList.toggle('active', on);
    if (on) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });

  const settingsOpen = isSettingsPage(page);
  const settingsGroup = document.getElementById('nav-settings-group');
  const settingsToggle = document.getElementById('nav-settings-toggle');
  const settingsSub = document.getElementById('nav-settings-sub');
  if (settingsGroup) settingsGroup.classList.toggle('is-open', settingsOpen);
  if (settingsToggle) settingsToggle.setAttribute('aria-expanded', settingsOpen ? 'true' : 'false');
  if (settingsSub) settingsSub.hidden = !settingsOpen;

  const crumb = document.getElementById('topbar-path');
  if (crumb) crumb.textContent = PAGE_CRUMBS[page] || page;

  const titles = JSON.parse(document.body.dataset.pageTitles || '{}');
  document.title = `${document.body.dataset.sensorName} · ${titles[page] || page}`;

  if (push && PAGE_PATHS[page]) {
    history.pushState({ page }, '', PAGE_PATHS[page]);
  }

  setSidebarOpen(false);

  queueMicrotask(() => {
    if (page === 'settings-ml') {
      if (typeof loadPrompts === 'function') loadPrompts();
      if (typeof loadTriggersPanel === 'function') loadTriggersPanel();
      if (typeof loadDasmSettings === 'function') loadDasmSettings();
    }
    if (page === 'settings-labels' && typeof loadLabelsPage === 'function') loadLabelsPage();
    if (page === 'settings-system') {
      if (typeof startSystemHealthPolling === 'function') startSystemHealthPolling();
    } else if (typeof stopSystemHealthPolling === 'function') {
      stopSystemHealthPolling();
    }
  });
}

/** @deprecated use showPage — kept for any leftover callers */
function switchTab(name) {
  showPage(name, { push: true });
}

(function initHeavySettingsTabs() {
  const tabs = document.querySelectorAll('[data-heavy-tab]');
  const panels = document.querySelectorAll('[data-heavy-panel]');
  if (!tabs.length || !panels.length) return;
  function showHeavyTab(name) {
    tabs.forEach((btn) => {
      const on = btn.getAttribute('data-heavy-tab') === name;
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    panels.forEach((panel) => {
      panel.hidden = panel.getAttribute('data-heavy-panel') !== name;
    });
    if (name === 'dasm' && typeof loadDasmSettings === 'function') {
      loadDasmSettings();
    }
    if (name === 'clap' && typeof loadPrompts === 'function') {
      loadPrompts();
    }
    if (name === 'triggers' && typeof loadTriggersPanel === 'function') {
      loadTriggersPanel();
    }
  }
  tabs.forEach((btn) => {
    btn.addEventListener('click', () => showHeavyTab(btn.getAttribute('data-heavy-tab')));
  });
})();

(function initSidebarNav() {
  document.querySelectorAll('.sidebar-nav .nav-link[data-nav]').forEach((link) => {
    link.addEventListener('click', (ev) => {
      const name = link.getAttribute('data-nav');
      if (!PAGE_PATHS[name]) return;
      // Allow open-in-new-tab / modified clicks.
      if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey || ev.button !== 0) return;
      ev.preventDefault();
      showPage(name, { push: true });
    });
  });
  const settingsToggle = document.getElementById('nav-settings-toggle');
  if (settingsToggle) {
    settingsToggle.addEventListener('click', () => {
      // Expand Settings and land on System Health by default.
      showPage('settings-system', { push: true });
    });
  }
  window.addEventListener('popstate', (ev) => {
    const page = (ev.state && ev.state.page) || pageFromPathname(window.location.pathname);
    if (PAGE_PATHS[page]) showPage(page, { push: false });
    else window.location.reload();
  });
  const toggle = document.getElementById('sidebar-toggle');
  const backdrop = document.getElementById('sidebar-backdrop');
  if (toggle) {
    toggle.addEventListener('click', () => {
      setSidebarOpen(!document.body.classList.contains('sidebar-open'));
    });
  }
  if (backdrop) {
    backdrop.addEventListener('click', () => setSidebarOpen(false));
  }
})();

function pageFromPathname(pathname) {
  const p = (pathname || '').replace(/\/+$/, '') || '/';
  if (p === '/record' || p === '/') return 'record';
  if (p === '/data') return 'data';
  if (p === '/settings' || p === '/settings/system') return 'settings-system';
  if (p === '/settings/recording') return 'settings-recording';
  if (p === '/settings/ml') return 'settings-ml';
  if (p === '/settings/data') return 'settings-data';
  if (p === '/settings/labels') return 'settings-labels';
  if (p.startsWith('/analyze/')) return 'analyze';
  if (p === '/report') return 'report';
  return currentPageName();
}

// Seed history state for back/forward.
if (PAGE_PATHS[currentPageName()]) {
  history.replaceState({ page: currentPageName() }, '', window.location.pathname + window.location.search);
}

function syncStartSettingsFromForm() {
  const device = document.getElementById('settings-device-id');
  const alsa = document.getElementById('settings-alsa-device');
  const gate = document.getElementById('settings-gate-sensitivity');
  const audioFmt = document.getElementById('settings-audio-format');
  const recordAudio = document.getElementById('settings-record-audio');
  const startDevice = document.getElementById('start-device-id');
  const startAlsa = document.getElementById('start-alsa-device');
  const startGate = document.getElementById('start-gate-sensitivity');
  const startAudioFmt = document.getElementById('start-audio-format');
  const startHeavy = document.getElementById('start-heavy-ml');
  const startRecordAudio = document.getElementById('start-record-audio');
  if (device && startDevice) startDevice.value = device.value;
  if (alsa && startAlsa) startAlsa.value = alsa.value;
  if (gate && startGate) startGate.value = gate.value;
  if (audioFmt && startAudioFmt) startAudioFmt.value = audioFmt.value;
  if (startHeavy) startHeavy.value = selectedHeavyMl();
  if (startRecordAudio) {
    startRecordAudio.value = (recordAudio && recordAudio.checked) ? 'on' : '';
  }
  updateRecordAudioHint();
}

function updateRecordAudioHint() {
  const hint = document.getElementById('record-audio-hint');
  const fmtEl = document.getElementById('settings-audio-format')
    || document.getElementById('start-audio-format');
  if (!hint || !fmtEl) return;
  const fmt = String(fmtEl.value || 'flac').toLowerCase();
  if (fmt === 'wav') {
    hint.textContent =
      'Saves ungained mic WAV next to the JSONL (~330 MB/hour @ 48 kHz mono 16-bit). Download from Data.';
  } else {
    hint.textContent =
      'Saves ungained mic FLAC next to the JSONL (lossless; typically much smaller than WAV). Download from Data.';
  }
}

function syncContinuousDurationUi() {
  const continuous = document.getElementById('start-continuous');
  const fields = document.getElementById('start-duration-fields');
  const hours = document.getElementById('start-hours');
  const minutes = document.getElementById('start-minutes');
  const on = !!(continuous && continuous.checked);
  if (fields) fields.classList.toggle('is-disabled', on);
  [hours, minutes].forEach((el) => {
    if (!el) return;
    el.disabled = on;
  });
}


['settings-device-id', 'settings-alsa-device', 'settings-gate-sensitivity', 'settings-audio-format'].forEach((id) => {
  const el = document.getElementById(id);
  if (el) el.addEventListener('change', syncStartSettingsFromForm);
  if (el) el.addEventListener('input', syncStartSettingsFromForm);
});
document.querySelectorAll('#settings-heavy-ml [name="settings_heavy_ml"]').forEach((el) => {
  el.addEventListener('change', syncStartSettingsFromForm);
});
const settingsRecordAudio = document.getElementById('settings-record-audio');
if (settingsRecordAudio) {
  settingsRecordAudio.addEventListener('change', syncStartSettingsFromForm);
}
const startContinuous = document.getElementById('start-continuous');
if (startContinuous) {
  startContinuous.addEventListener('change', syncContinuousDurationUi);
}
syncStartSettingsFromForm();
syncContinuousDurationUi();

async function apiFetch(url, options = {}) {
  const opts = {
    credentials: 'same-origin',
    ...options,
    headers: {
      ...(options.body ? { 'Content-Type': 'application/json' } : {}),
      ...(options.headers || {}),
    },
  };
  const r = await fetch(url, opts);
  let data = null;
  try { data = await r.json(); } catch { /* non-JSON */ }
  return { ok: r.ok, status: r.status, data };
}

function setInlineStatus(el, msg, kind) {
  if (!el) return;
  el.textContent = msg || '';
  el.classList.remove('ok', 'err');
  if (kind) el.classList.add(kind);
}

function downloadJson(filename, obj) {
  const blob = new Blob([JSON.stringify(obj, null, 2) + '\n'], {
    type: 'application/json',
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function readJsonFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      try {
        resolve(JSON.parse(String(reader.result || '')));
      } catch (err) {
        reject(new Error('Invalid JSON file'));
      }
    };
    reader.onerror = () => reject(new Error('Could not read file'));
    reader.readAsText(file);
  });
}

function normalizePromptsPayload(raw) {
  let list = null;
  if (Array.isArray(raw)) list = raw;
  else if (raw && typeof raw === 'object' && Array.isArray(raw.prompts)) list = raw.prompts;
  else throw new Error('Expected { "prompts": [ { "label", "prompt" }, ... ] }');
  const prompts = [];
  const seen = new Set();
  for (const item of list) {
    if (!item || typeof item !== 'object') {
      throw new Error('Each prompt must be an object with label and prompt');
    }
    const label = String(item.label || '').trim();
    const prompt = String(item.prompt || '').trim();
    if (!label || !prompt) {
      throw new Error('Each prompt needs a non-empty label and prompt');
    }
    if (seen.has(label)) throw new Error(`Duplicate label: ${label}`);
    seen.add(label);
    prompts.push({ label, prompt });
  }
  if (!prompts.length) throw new Error('Prompt list is empty');
  return prompts;
}

function normalizeTriggersPayload(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('Expected a triggers JSON object');
  }
  const trigger_labels = Array.isArray(raw.trigger_labels)
    ? raw.trigger_labels.map((x) => String(x).trim()).filter(Boolean)
    : [];
  const ambiguous_labels = Array.isArray(raw.ambiguous_labels)
    ? raw.ambiguous_labels.map((x) => String(x).trim()).filter(Boolean)
    : [];
  // Legacy suppress_labels are remapped to Off (omitted from trigger/ambiguous).
  const suppressLegacy = new Set(
    (Array.isArray(raw.suppress_labels) ? raw.suppress_labels : [])
      .map((x) => String(x).trim().toLowerCase())
      .filter(Boolean)
  );
  const num = (v, fallback) => {
    const n = Number(v);
    return Number.isFinite(n) ? n : fallback;
  };
  return {
    cooldown_seconds: num(raw.cooldown_seconds, 5),
    dba_threshold: num(raw.dba_threshold, 55),
    lookback_seconds: num(raw.lookback_seconds, 4),
    pre_onset_pad_ms: num(raw.pre_onset_pad_ms, 150),
    end_settle_chunks: num(raw.end_settle_chunks, 2),
    max_event_seconds: num(raw.max_event_seconds, 5),
    onset_dba_margin_db: num(raw.onset_dba_margin_db, 3),
    peak_decay_db: num(raw.peak_decay_db, 5),
    trigger_labels: trigger_labels.filter((x) => !suppressLegacy.has(x.toLowerCase())),
    ambiguous_labels: ambiguous_labels.filter((x) => !suppressLegacy.has(x.toLowerCase())),
  };
}

const ANALYZE_RECORDING = window.NOISERISK_PAGE.analyzeRecording;
const REPORT_RECORDINGS = window.NOISERISK_PAGE.reportRecordings;
const SITE_TIMEZONE = window.NOISERISK_PAGE.siteTimezone;
const USER_ROLE = window.NOISERISK_PAGE.userRole;
const IS_VIEWER = USER_ROLE === 'viewer';
let displayDbOffset = Number(window.NOISERISK_PAGE.displayDbOffset) || 0;
const VIEWER_LOCK_TIP = 'Disabled for viewers';

function formatDisplayCalHint(offset) {
  const v = Number(offset);
  if (!Number.isFinite(v) || v === 0) return '';
  const signed = v > 0 ? `+${v.toFixed(1)}` : v.toFixed(1);
  return `${signed} dB calibration`;
}

function syncDisplayCalHint(offset) {
  displayDbOffset = Number(offset) || 0;
  const el = document.getElementById('stat-dba-cal');
  if (!el) return;
  const text = formatDisplayCalHint(displayDbOffset);
  el.textContent = text;
  el.hidden = !text;
}

function lockForViewer(el, { block = false } = {}) {
  if (!IS_VIEWER || !el) return;
  if (el.classList.contains('viewer-locked') && el.closest('.viewer-lock-wrap')) {
    return;
  }
  if (el.tagName === 'INPUT' || el.tagName === 'BUTTON' || el.tagName === 'SELECT' || el.tagName === 'TEXTAREA') {
    el.disabled = true;
  }
  el.classList.add('viewer-locked');
  if (el.classList.contains('btn') || el.classList.contains('btn-shutdown-sm') || el.classList.contains('del-btn') || el.classList.contains('btn-danger-sm')) {
    el.classList.add('btn-disabled');
  }
  el.setAttribute('aria-disabled', 'true');
  let wrap = el.closest('.viewer-lock-wrap');
  if (!wrap) {
    wrap = document.createElement('span');
    wrap.className = 'viewer-lock-wrap' + (block ? ' block' : '');
    wrap.dataset.tip = VIEWER_LOCK_TIP;
    el.parentNode.insertBefore(wrap, el);
    wrap.appendChild(el);
  } else {
    wrap.dataset.tip = VIEWER_LOCK_TIP;
    if (block) wrap.classList.add('block');
  }
}

function applyViewerLocks() {
  if (!IS_VIEWER) return;
  const ids = [
    'shutdown-btn',
    'start-recording-btn',
    'prompts-add-btn',
    'prompts-save-btn',
    'prompts-rebuild-btn',
    'prompts-import-btn',
    'clap-capture-save-btn',
    'triggers-save-btn',
    'triggers-import-btn',
    'catalog-refresh-btn',
    'dasm-prompts-add-btn',
    'dasm-prompts-save-btn',
    'dasm-prompts-import-btn',
    'dasm-window-save-btn',
    'dasm-pre-roll',
    'dasm-post-roll',
    'dasm-frame-thr',
    'dasm-min-span',
    'settings-device-id',
    'settings-alsa-device',
    'settings-gate-sensitivity',
    'settings-display-db-offset',
    'settings-display-offset-save',
    'settings-record-audio',
    'settings-audio-format',
    'settings-audio-format-save',
    'trig-cooldown',
    'trig-dba',
    'trig-lookback',
    'trig-pad',
    'trig-settle',
    'trig-max-event',
    'trig-onset-margin',
    'trig-peak-decay',
  ];
  ids.forEach((id) => {
    const el = document.getElementById(id);
    if (el) lockForViewer(el, { block: el.tagName === 'INPUT' });
  });
  document.querySelectorAll('#settings-heavy-ml [name="settings_heavy_ml"]').forEach((el) => {
    lockForViewer(el);
  });

  const startForm = document.getElementById('start-recording-form');
  if (startForm) {
    startForm.querySelectorAll('input, button, select, textarea').forEach((el) => {
      lockForViewer(el, { block: el.tagName === 'INPUT' && el.type !== 'checkbox' && el.type !== 'hidden' });
    });
  }
  const stopBtn = document.querySelector('#status-stop-form button');
  if (stopBtn) lockForViewer(stopBtn);

  const bulkDeleteBtn = document.getElementById('bulk-delete-btn');
  if (bulkDeleteBtn) lockForViewer(bulkDeleteBtn);

  document.querySelectorAll('#prompts-tbody input, #prompts-tbody button').forEach((el) => {
    lockForViewer(el, { block: el.tagName === 'INPUT' });
  });
  document.querySelectorAll('#themes-container input[type="radio"], #themes-container .theme-actions button').forEach((el) => {
    lockForViewer(el);
  });
}

function guardViewerAction(ev) {
  if (!IS_VIEWER) return false;
  if (ev) {
    ev.preventDefault();
    ev.stopPropagation();
  }
  return true;
}

function fmtSiteClock(ms, { withSeconds = false } = {}) {
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return '';
  const opts = {
    timeZone: SITE_TIMEZONE || 'Europe/Amsterdam',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  };
  if (withSeconds) opts.second = '2-digit';
  try {
    return new Intl.DateTimeFormat('en-GB', opts).format(d);
  } catch {
    return d.toISOString().slice(11, withSeconds ? 19 : 16);
  }
}

function fmtSiteDateTime(ms) {
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return '';
  try {
    return new Intl.DateTimeFormat('en-GB', {
      timeZone: SITE_TIMEZONE || 'Europe/Amsterdam',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: 'h23',
    }).format(d).replace(',', '');
  } catch {
    return d.toISOString().replace('T', ' ').replace('Z', ' UTC');
  }
}

