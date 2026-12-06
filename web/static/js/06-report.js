/* noiserisk web UI — Multi-recording report dashboard.
 * Classic script; files load in numeric order and share globals.
 */
// ── Multi-recording report dashboard ────────────────────────────────────
const generateReportBtn = document.getElementById('generate-report-btn');
const bulkDeleteBtn = document.getElementById('bulk-delete-btn');
const bulkDeleteOverlay = document.getElementById('bulk-delete-overlay');
const bulkDeleteSummary = document.getElementById('bulk-delete-summary');
const bulkDeletePasswordWrap = document.getElementById('bulk-delete-password-wrap');
const bulkDeletePassword = document.getElementById('bulk-delete-password');
const bulkDeleteError = document.getElementById('bulk-delete-error');
const bulkDeleteCancel = document.getElementById('bulk-delete-cancel');
const bulkDeleteConfirm = document.getElementById('bulk-delete-confirm');
const recordingsSelectAll = document.getElementById('recordings-select-all');
const recordingsTbody = document.getElementById('recordings-tbody');
// v2: new default event threshold ("rolling"); older saved choices are ignored once.
const REPORT_OPTIONS_KEY = 'usc-report-options-v2';
let recordingsSortKey = 'started';
let recordingsSortDir = 'desc';

const TIME_BUDGET_COLORS = {
  'Traffic & Transit': '#0ea5e9',
  'Human & Community': '#f59e0b',
  'Environmental & Weather': '#22c55e',
  'Infrastructure & Mechanical': '#a855f7',
};

function budgetColor(category, index) {
  // Quiet background reads as a soft neutral, not a loud category colour.
  if (category === 'Quiet background') {
    return cssVar('--chart-gap') || '#94a3b8';
  }
  if (TIME_BUDGET_COLORS[category]) return TIME_BUDGET_COLORS[category];
  const fallback = ['#14b8a6', '#e11d48', '#6366f1', '#84cc16', '#f97316'];
  return fallback[index % fallback.length];
}

function budgetLegendInk(category, index) {
  if (category === 'Quiet background') {
    return cssVar('--muted') || '#94a3b8';
  }
  return budgetColor(category, index);
}

function budgetCategoryIcon(category, color) {
  const ink = color || '#94a3b8';
  const common = `xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" aria-hidden="true"`;
  if (category === 'Traffic & Transit') {
    // Side-view car
    return `<svg ${common} fill="${ink}"><path d="M5.5 15.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3zm13 0a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3z"/><path d="M4.2 11.2 6.1 7.6A2.2 2.2 0 0 1 8 6.5h7.2c.7 0 1.35.36 1.72.95l2.2 3.5c.9.2 1.88.95 1.88 2.15v1.4c0 .55-.45 1-1 1h-.7a2.5 2.5 0 0 0-4.8 0H9.5a2.5 2.5 0 0 0-4.8 0H4c-.55 0-1-.45-1-1v-1.2c0-.9.5-1.7 1.2-2.1zM8.2 8.2l-1.2 2.3h9.3l-1.35-2.15a.4.4 0 0 0-.33-.15H8.5a.4.4 0 0 0-.3.15z"/></svg>`;
  }
  if (category === 'Human & Community') {
    // Person silhouette
    return `<svg ${common} fill="${ink}"><circle cx="12" cy="7" r="3.2"/><path d="M6.2 19.2c.4-3.4 2.7-5.4 5.8-5.4s5.4 2 5.8 5.4c.05.45-.3.8-.75.8H6.95c-.45 0-.8-.35-.75-.8z"/></svg>`;
  }
  if (category === 'Environmental & Weather') {
    // Bird
    return `<svg ${common} fill="${ink}"><path d="M3.5 14.2c2.4-1.1 4.2-1.4 5.6-1.2-.2-1.6.3-3.3 1.6-4.5 1.6-1.5 3.9-1.7 5.7-.8l1.8-1.8c.35-.35.95-.15 1.05.35l.55 2.7 2.5.4c.45.07.65.6.35.95l-2.35 2.5c.05 2.1-.85 4.1-2.55 5.35-2.55 1.85-6.05 1.55-8.2-.55-1.35-1.3-1.7-2.85-1.55-4.2-1.15.15-2.55.55-4.05 1.35-.4.2-.85-.15-.7-.55.25-.7.85-1.5 1.65-2.15z"/></svg>`;
  }
  if (category === 'Infrastructure & Mechanical') {
    // Gear
    return `<svg ${common} fill="${ink}"><path d="M19.1 12.6v-1.2l1.55-1.2c.15-.12.2-.32.12-.5l-1.45-2.5a.4.4 0 0 0-.48-.18l-1.85.75a6.4 6.4 0 0 0-1.05-.6l-.28-1.95A.4.4 0 0 0 14.25 4h-2.9a.4.4 0 0 0-.4.35l-.28 1.95c-.37.16-.72.36-1.05.6l-1.85-.75a.4.4 0 0 0-.48.18L5.84 8.83a.4.4 0 0 0 .12.5L7.5 10.5v1.2L5.96 12.9a.4.4 0 0 0-.12.5l1.45 2.5c.1.18.3.26.48.18l1.85-.75c.33.24.68.44 1.05.6l.28 1.95c.03.2.2.35.4.35h2.9c.2 0 .37-.15.4-.35l.28-1.95c.37-.16.72-.36 1.05-.6l1.85.75c.18.08.38 0 .48-.18l1.45-2.5a.4.4 0 0 0-.12-.5L19.1 12.6zM12.8 14.7a2.7 2.7 0 1 1 0-5.4 2.7 2.7 0 0 1 0 5.4z"/></svg>`;
  }
  if (category === 'Quiet background') {
    // Soft mute / quiet
    return `<svg ${common} fill="none" stroke="${ink}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 10v4h3l4 3V7l-4 3H4z"/><path d="M16 9.5 20.5 14"/><path d="M20.5 9.5 16 14"/></svg>`;
  }
  if (category === 'Unclassified / Ambient') {
    // Soft ambient waves
    return `<svg ${common} fill="none" stroke="${ink}" stroke-width="1.8" stroke-linecap="round"><path d="M4 12c1.6-2.2 3.2-3.3 4.8-3.3S11.9 9.8 13.5 12s3.2 3.3 4.8 3.3S21.4 14.2 23 12"/><path d="M4 16.5c1.6-2.2 3.2-3.3 4.8-3.3s3.1 1.1 4.7 3.3"/></svg>`;
  }
  // Fallback: filled circle in category color
  return `<svg ${common} fill="${ink}"><circle cx="12" cy="12" r="5.5"/></svg>`;
}

function applyBudgetDatasetColors(chart) {
  if (!chart || !chart.data || !chart.data.datasets) return;
  const silence = budgetColor('Quiet background', 0);
  const surface = cssVar('--surface') || '#0f172a';
  chart.data.datasets.forEach((ds) => {
    if (Array.isArray(ds.backgroundColor) && Array.isArray(chart.data.labels)) {
      // Doughnut / pie: per-slice colors aligned to labels.
      ds.backgroundColor = chart.data.labels.map((lab, i) => budgetColor(lab, i));
      ds.borderColor = surface;
      return;
    }
    if (ds.label === 'Quiet background') {
      ds.backgroundColor = silence;
    } else if (typeof ds.label === 'string' && TIME_BUDGET_COLORS[ds.label]) {
      ds.backgroundColor = TIME_BUDGET_COLORS[ds.label];
    }
  });
}

function selectedRecordingNames() {
  return Array.from(document.querySelectorAll('.recording-select:checked')).map((el) => el.value);
}

function syncReportButton() {
  const n = selectedRecordingNames().length;
  if (generateReportBtn) generateReportBtn.disabled = n === 0;
  if (bulkDeleteBtn) bulkDeleteBtn.disabled = n === 0 || IS_VIEWER;
  document.querySelectorAll('.recording-row').forEach((row) => {
    const cb = row.querySelector('.recording-select');
    row.classList.toggle('selected', !!(cb && cb.checked));
  });
  if (recordingsSelectAll) {
    const boxes = Array.from(document.querySelectorAll('.recording-select'));
    const checked = boxes.filter((el) => el.checked).length;
    recordingsSelectAll.checked = boxes.length > 0 && checked === boxes.length;
    recordingsSelectAll.indeterminate = checked > 0 && checked < boxes.length;
  }
}

function syncRecordingsSortHeaders() {
  document.querySelectorAll('.recordings-table .th-sort').forEach((btn) => {
    const key = btn.getAttribute('data-sort');
    if (key === recordingsSortKey) {
      btn.setAttribute('aria-sort', recordingsSortDir === 'asc' ? 'ascending' : 'descending');
    } else {
      btn.removeAttribute('aria-sort');
    }
  });
}

function sortRecordingsTable(key, { toggle = true } = {}) {
  if (!recordingsTbody) return;
  if (toggle && key === recordingsSortKey) {
    recordingsSortDir = recordingsSortDir === 'asc' ? 'desc' : 'asc';
  } else {
    recordingsSortKey = key;
    // Newest / largest first feels natural for time and size columns.
    recordingsSortDir = (key === 'name' || key === 'ml' || key === 'site') ? 'asc' : 'desc';
  }
  const rows = Array.from(recordingsTbody.querySelectorAll('tr.recording-row'));
  const attr = `data-sort-${key}`;
  const dir = recordingsSortDir === 'asc' ? 1 : -1;
  rows.sort((a, b) => {
    const rawA = a.getAttribute(attr);
    const rawB = b.getAttribute(attr);
    if (key === 'name' || key === 'ml' || key === 'site') {
      return dir * String(rawA || '').localeCompare(String(rawB || ''), undefined, {
        numeric: true,
        sensitivity: 'base',
      });
    }
    const na = Number(rawA);
    const nb = Number(rawB);
    const va = Number.isFinite(na) ? na : -1;
    const vb = Number.isFinite(nb) ? nb : -1;
    if (va === vb) {
      return String(a.getAttribute('data-sort-name') || '')
        .localeCompare(String(b.getAttribute('data-sort-name') || ''), undefined, { numeric: true });
    }
    return dir * (va - vb);
  });
  rows.forEach((row) => recordingsTbody.appendChild(row));
  syncRecordingsSortHeaders();
}

function closeBulkDeleteDialog() {
  if (!bulkDeleteOverlay) return;
  bulkDeleteOverlay.classList.remove('active');
  bulkDeleteOverlay.hidden = true;
  if (bulkDeletePassword) bulkDeletePassword.value = '';
  if (bulkDeletePasswordWrap) bulkDeletePasswordWrap.hidden = false;
  if (bulkDeleteError) {
    bulkDeleteError.textContent = '';
    bulkDeleteError.classList.remove('ok', 'err');
  }
  if (bulkDeleteConfirm) {
    bulkDeleteConfirm.disabled = false;
    bulkDeleteConfirm.textContent = 'Delete permanently';
  }
}

function openBulkDeleteDialog() {
  if (guardViewerAction()) return;
  const names = selectedRecordingNames();
  if (!names.length || !bulkDeleteOverlay) return;
  const audioCount = names.reduce((acc, name) => {
    const row = document.querySelector(`.recording-row[data-recording-name="${CSS.escape(name)}"]`);
    return acc + (row && row.getAttribute('data-has-wav') === '1' ? 1 : 0);
  }, 0);
  const single = names.length === 1;
  if (bulkDeleteSummary) {
    bulkDeleteSummary.textContent =
      `Permanently delete ${names.length} recording${names.length === 1 ? '' : 's'}` +
      (audioCount
        ? ` (including ${audioCount} audio file${audioCount === 1 ? '' : 's'})`
        : '') +
      '. This cannot be undone.' +
      (single ? '' : ' Re-type the admin password to confirm.');
  }
  if (bulkDeletePasswordWrap) bulkDeletePasswordWrap.hidden = single;
  if (bulkDeletePassword) bulkDeletePassword.value = '';
  if (bulkDeleteError) {
    bulkDeleteError.textContent = '';
    bulkDeleteError.classList.remove('ok', 'err');
  }
  bulkDeleteOverlay.hidden = false;
  bulkDeleteOverlay.classList.add('active');
  if (single) {
    if (bulkDeleteConfirm) bulkDeleteConfirm.focus();
  } else if (bulkDeletePassword) {
    bulkDeletePassword.focus();
  }
}

async function submitBulkDelete() {
  if (guardViewerAction()) return;
  const names = selectedRecordingNames();
  if (!names.length) {
    closeBulkDeleteDialog();
    return;
  }
  const single = names.length === 1;
  const password = bulkDeletePassword ? bulkDeletePassword.value : '';
  if (!single && !password) {
    if (bulkDeleteError) {
      bulkDeleteError.textContent = 'Enter the admin password to confirm.';
      bulkDeleteError.classList.add('err');
    }
    if (bulkDeletePassword) bulkDeletePassword.focus();
    return;
  }
  if (bulkDeleteConfirm) {
    bulkDeleteConfirm.disabled = true;
    bulkDeleteConfirm.textContent = 'Deleting…';
  }
  if (bulkDeleteError) {
    bulkDeleteError.textContent = '';
    bulkDeleteError.classList.remove('ok', 'err');
  }
  const payload = { files: names };
  if (!single) payload.password = password;
  const { ok, status, data } = await apiFetch('/api/recordings/delete-bulk', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  if (ok && data && data.failed_count === 0) {
    window.location.href = '/data';
    return;
  }
  if (status === 403 && data && data.error === 'bad_password') {
    if (bulkDeleteError) {
      bulkDeleteError.textContent = 'Incorrect admin password.';
      bulkDeleteError.classList.add('err');
    }
    if (bulkDeletePassword) {
      bulkDeletePassword.value = '';
      bulkDeletePassword.focus();
    }
  } else if (data && Array.isArray(data.failed) && data.failed.length) {
    const bits = data.failed.slice(0, 4).map((f) => `${f.name}: ${f.error}`);
    if (bulkDeleteError) {
      bulkDeleteError.textContent =
        `Deleted ${data.deleted_count || 0}. Failed: ${bits.join('; ')}` +
        (data.failed.length > 4 ? '…' : '');
      bulkDeleteError.classList.add('err');
    }
    if ((data.deleted_count || 0) > 0) {
      // Partial success — refresh so removed rows disappear.
      setTimeout(() => { window.location.href = '/data'; }, 1600);
      return;
    }
  } else {
    if (bulkDeleteError) {
      bulkDeleteError.textContent = (data && (data.message || data.error)) || 'Bulk delete failed.';
      bulkDeleteError.classList.add('err');
    }
  }
  if (bulkDeleteConfirm) {
    bulkDeleteConfirm.disabled = false;
    bulkDeleteConfirm.textContent = 'Delete permanently';
  }
}

function syncThresholdModeFields() {
  const mode = (document.querySelector('input[name="rpt-threshold-mode"]:checked') || {}).value || 'rolling';
  const rolling = document.getElementById('rpt-opt-rolling-fields');
  const abs = document.getElementById('rpt-opt-abs-fields');
  const l90 = document.getElementById('rpt-opt-l90-fields');
  if (rolling) rolling.classList.toggle('active', mode === 'rolling');
  if (abs) abs.classList.toggle('active', mode === 'absolute');
  if (l90) l90.classList.toggle('active', mode === 'l90_offset');
}

function readReportOptionsFromForm() {
  const minEl = document.getElementById('rpt-opt-min-event');
  const gapEl = document.getElementById('rpt-opt-max-gap');
  const thrEl = document.getElementById('rpt-opt-threshold-db');
  const offEl = document.getElementById('rpt-opt-l90-offset');
  const rollEl = document.getElementById('rpt-opt-rolling-offset');
  const dipEl = document.getElementById('rpt-opt-split-dip');
  const mode = (document.querySelector('input[name="rpt-threshold-mode"]:checked') || {}).value || 'rolling';
  const minEvent = Math.max(0, parseInt(minEl && minEl.value, 10));
  const maxGap = Math.max(0, parseInt(gapEl && gapEl.value, 10));
  const thresholdDb = Number(thrEl && thrEl.value);
  const l90Offset = Number(offEl && offEl.value);
  const rollingOffset = Number(rollEl && rollEl.value);
  const splitDip = Number(dipEl && dipEl.value);
  return {
    min_event_chunks: Number.isFinite(minEvent) ? minEvent : 2,
    max_gap_chunks: Number.isFinite(maxGap) ? maxGap : 2,
    threshold_mode: ['rolling', 'absolute', 'l90_offset'].includes(mode) ? mode : 'rolling',
    threshold_db: Number.isFinite(thresholdDb) ? thresholdDb : 45,
    l90_offset_db: Number.isFinite(l90Offset) ? l90Offset : 5,
    rolling_offset_db: Number.isFinite(rollingOffset) ? rollingOffset : 6,
    split_dip_db: Number.isFinite(splitDip) && splitDip >= 0 ? splitDip : 6,
  };
}

function applyReportOptionsToForm(opts) {
  if (!opts) return;
  const minEl = document.getElementById('rpt-opt-min-event');
  const gapEl = document.getElementById('rpt-opt-max-gap');
  const thrEl = document.getElementById('rpt-opt-threshold-db');
  const offEl = document.getElementById('rpt-opt-l90-offset');
  if (minEl && opts.min_event_chunks != null) minEl.value = String(opts.min_event_chunks);
  if (gapEl && opts.max_gap_chunks != null) gapEl.value = String(opts.max_gap_chunks);
  if (thrEl && opts.threshold_db != null) thrEl.value = String(opts.threshold_db);
  if (offEl && opts.l90_offset_db != null) offEl.value = String(opts.l90_offset_db);
  const rollEl = document.getElementById('rpt-opt-rolling-offset');
  if (rollEl && opts.rolling_offset_db != null) rollEl.value = String(opts.rolling_offset_db);
  const dipEl = document.getElementById('rpt-opt-split-dip');
  if (dipEl && opts.split_dip_db != null) dipEl.value = String(opts.split_dip_db);
  const mode = ['rolling', 'absolute', 'l90_offset'].includes(opts.threshold_mode)
    ? opts.threshold_mode
    : 'rolling';
  document.querySelectorAll('input[name="rpt-threshold-mode"]').forEach((el) => {
    el.checked = el.value === mode;
  });
  syncThresholdModeFields();
}

function persistReportOptions(opts) {
  try { localStorage.setItem(REPORT_OPTIONS_KEY, JSON.stringify(opts)); } catch (e) { /* ignore */ }
}

function loadPersistedReportOptions() {
  try {
    const raw = localStorage.getItem(REPORT_OPTIONS_KEY);
    if (!raw) return null;
    return JSON.parse(raw);
  } catch (e) {
    return null;
  }
}

function reportOptionsFromQuery() {
  const q = new URLSearchParams(window.location.search);
  if (!q.has('min_event_chunks') && !q.has('threshold_mode') && !q.has('max_gap_chunks')) {
    return null;
  }
  const minEvent = Math.max(0, parseInt(q.get('min_event_chunks') || '2', 10));
  const maxGap = Math.max(0, parseInt(q.get('max_gap_chunks') || '2', 10));
  const qMode = q.get('threshold_mode');
  const mode = ['rolling', 'absolute', 'l90_offset'].includes(qMode) ? qMode : 'rolling';
  const thresholdDb = Number(q.get('threshold_db') || '45');
  const l90Offset = Number(q.get('l90_offset_db') || '5');
  const rollingOffset = Number(q.get('rolling_offset_db') || '6');
  const splitDip = Number(q.has('split_dip_db') ? q.get('split_dip_db') : '6');
  return {
    min_event_chunks: Number.isFinite(minEvent) ? minEvent : 2,
    max_gap_chunks: Number.isFinite(maxGap) ? maxGap : 2,
    threshold_mode: mode,
    threshold_db: Number.isFinite(thresholdDb) ? thresholdDb : 45,
    l90_offset_db: Number.isFinite(l90Offset) ? l90Offset : 5,
    rolling_offset_db: Number.isFinite(rollingOffset) ? rollingOffset : 6,
    split_dip_db: Number.isFinite(splitDip) && splitDip >= 0 ? splitDip : 6,
  };
}

function currentReportOptions() {
  return reportOptionsFromQuery()
    || readReportOptionsFromForm()
    || {
      min_event_chunks: 2, max_gap_chunks: 2, threshold_mode: 'rolling',
      threshold_db: 45, l90_offset_db: 5, rolling_offset_db: 6, split_dip_db: 6,
    };
}

(function initReportOptionsUi() {
  applyReportOptionsToForm(loadPersistedReportOptions());
  syncThresholdModeFields();
  document.querySelectorAll('input[name="rpt-threshold-mode"]').forEach((el) => {
    el.addEventListener('change', () => {
      syncThresholdModeFields();
      persistReportOptions(readReportOptionsFromForm());
    });
  });
  ['rpt-opt-min-event', 'rpt-opt-max-gap', 'rpt-opt-threshold-db', 'rpt-opt-l90-offset', 'rpt-opt-rolling-offset', 'rpt-opt-split-dip'].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener('change', () => persistReportOptions(readReportOptionsFromForm()));
  });
})();

document.querySelectorAll('.recording-select').forEach((el) => {
  el.addEventListener('click', (e) => e.stopPropagation());
  el.addEventListener('change', syncReportButton);
});
if (recordingsSelectAll) {
  recordingsSelectAll.addEventListener('change', () => {
    document.querySelectorAll('.recording-select').forEach((el) => {
      el.checked = recordingsSelectAll.checked;
    });
    syncReportButton();
  });
}
document.querySelectorAll('.recordings-table .th-sort').forEach((btn) => {
  btn.addEventListener('click', () => {
    const key = btn.getAttribute('data-sort');
    if (!key) return;
    sortRecordingsTable(key, { toggle: true });
  });
});
syncRecordingsSortHeaders();
if (generateReportBtn) {
  generateReportBtn.addEventListener('click', () => {
    const names = selectedRecordingNames();
    if (!names.length) return;
    const opts = readReportOptionsFromForm();
    persistReportOptions(opts);
    const params = new URLSearchParams();
    params.set('recordings', names.join(','));
    params.set('min_event_chunks', String(opts.min_event_chunks));
    params.set('max_gap_chunks', String(opts.max_gap_chunks));
    params.set('threshold_mode', opts.threshold_mode);
    params.set('threshold_db', String(opts.threshold_db));
    params.set('l90_offset_db', String(opts.l90_offset_db));
    if (opts.rolling_offset_db != null) params.set('rolling_offset_db', String(opts.rolling_offset_db));
    if (opts.split_dip_db != null) params.set('split_dip_db', String(opts.split_dip_db));
    window.location.href = `/report?${params.toString()}`;
  });
}
if (bulkDeleteBtn) {
  bulkDeleteBtn.addEventListener('click', () => openBulkDeleteDialog());
}
if (bulkDeleteCancel) {
  bulkDeleteCancel.addEventListener('click', () => closeBulkDeleteDialog());
}
if (bulkDeleteConfirm) {
  bulkDeleteConfirm.addEventListener('click', () => { submitBulkDelete(); });
}
if (bulkDeletePassword) {
  bulkDeletePassword.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      submitBulkDelete();
    } else if (e.key === 'Escape') {
      closeBulkDeleteDialog();
    }
  });
}
if (bulkDeleteOverlay) {
  bulkDeleteOverlay.addEventListener('click', (e) => {
    if (e.target === bulkDeleteOverlay) closeBulkDeleteDialog();
  });
}
document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  if (bulkDeleteOverlay && bulkDeleteOverlay.classList.contains('active')) {
    closeBulkDeleteDialog();
  }
});
syncReportButton();

function fmtReportDb(v) {
  return v == null || Number.isNaN(Number(v)) ? '—' : `${Number(v).toFixed(1)} dBA`;
}

function disturbanceInspectHref(row) {
  const file = row && row.source_file;
  const at = row && row.at_utc;
  if (!file || !at) return null;
  return `/analyze/${encodeURIComponent(file)}?t=${encodeURIComponent(at)}`;
}

const distPeakMarkerPlugin = {
  id: 'distPeakMarker',
  afterDatasetsDraw(chart) {
    const idx = chart.$peakIndex;
    if (idx == null || idx < 0) return;
    const meta = chart.getDatasetMeta(0);
    const pt = meta && meta.data ? meta.data[idx] : null;
    if (!pt || !Number.isFinite(pt.x)) return;
    const { ctx, chartArea } = chart;
    ctx.save();
    ctx.strokeStyle = cssVar('--playhead') || '#f472b6';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(pt.x, chartArea.top);
    ctx.lineTo(pt.x, chartArea.bottom);
    ctx.stroke();
    ctx.restore();
  },
};

function destroyDisturbanceSnippetCharts() {
  (reportDisturbanceCharts || []).forEach((chart) => {
    try { chart.destroy(); } catch (e) { /* ignore */ }
  });
  reportDisturbanceCharts = [];
}

function shortLocalClock(ts) {
  if (!ts) return '';
  const m = String(ts).match(/\b(\d{2}:\d{2})(?::\d{2})?\b/);
  return m ? m[1] : String(ts);
}

function applyDisturbanceSnippetColors(chart) {
  if (!chart || !chart.data || !chart.data.datasets || !chart.data.datasets[0]) return;
  chart.data.datasets[0].borderColor = cssVar('--green') || '#22c55e';
  chart.data.datasets[0].backgroundColor = 'transparent';
}

function mountDisturbanceSnippetCharts(rows) {
  destroyDisturbanceSnippetCharts();
  if (typeof Chart === 'undefined') return;
  Chart.register(distPeakMarkerPlugin);
  const list = Array.isArray(rows) ? rows.slice(0, 3) : [];
  list.forEach((row, i) => {
    const snip = row && row.snippet;
    const values = snip && Array.isArray(snip.dba) ? snip.dba.map(Number).filter(Number.isFinite) : [];
    if (!values.length) return;
    const canvas = document.getElementById(`dist-snip-${i}`);
    if (!canvas) return;
    const peakIndex = Math.max(0, Math.min(values.length - 1, Number(snip.peak_index) || 0));
    const labels = values.map((_, idx) => {
      if (idx === 0) return shortLocalClock(snip.start_local);
      if (idx === values.length - 1) return shortLocalClock(snip.end_local);
      return '';
    });
    const lo = Math.min(...values);
    const hi = Math.max(...values);
    const pad = Math.max(2, (hi - lo) * 0.15);
    const chart = new Chart(canvas.getContext('2d'), {
      type: 'line',
      data: {
        labels,
        datasets: [{
          data: values,
          borderWidth: 2,
          pointRadius: 0,
          pointHoverRadius: 0,
          tension: 0.25,
          spanGaps: true,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        plugins: {
          legend: { display: false },
          tooltip: { enabled: false },
        },
        scales: {
          x: {
            grid: { color: 'rgba(148,163,184,.18)', drawTicks: false },
            ticks: {
              color: cssVar('--muted') || '#94a3b8',
              maxRotation: 0,
              autoSkip: false,
              font: { size: 9 },
              callback(val, idx) {
                return labels[idx] || '';
              },
            },
            border: { display: false },
          },
          y: {
            min: Math.floor(lo - pad),
            max: Math.ceil(hi + pad),
            grid: { color: 'rgba(148,163,184,.18)', drawTicks: false },
            ticks: {
              color: cssVar('--muted') || '#94a3b8',
              maxTicksLimit: 3,
              font: { size: 9 },
              callback(v) { return `${v}`; },
            },
            border: { display: false },
          },
        },
      },
    });
    chart.$peakIndex = peakIndex;
    applyDisturbanceSnippetColors(chart);
    applyChartScaleColors(chart);
    reportDisturbanceCharts.push(chart);
  });
}

function renderTopDisturbancesCard(rows) {
  const list = Array.isArray(rows) ? rows.slice(0, 3) : [];
  if (!list.length) {
    return `<div class="disturbance-panel"><div class="k">Top 3 disturbances · Loudest moments</div>` +
      `<div class="hint">No loud peaks in this selection</div></div>`;
  }
  const items = list.map((row, i) => {
    const href = disturbanceInspectHref(row);
    const label = row.label && row.label !== row.category
      ? `${row.label}`
      : '';
    const metaBits = [
      label || null,
      row.at_local || null,
      row.source_file || null,
    ].filter(Boolean);
    const inspect = href
      ? `<a class="dist-inspect" href="${href}" target="_blank" rel="noopener">Inspect</a>`
      : `<span class="dist-inspect" aria-disabled="true">Inspect</span>`;
    const hasSnip = row.snippet && Array.isArray(row.snippet.dba) && row.snippet.dba.length;
    const chart = hasSnip
      ? `<div class="dist-chart-wrap"><canvas id="dist-snip-${i}" aria-label="Sound level around peak ${i + 1}"></canvas></div>`
      : '';
    return `<article class="disturbance-card">
      ${chart}
      <div class="dist-head">
        <span class="dist-rank" aria-hidden="true">${i + 1}</span>
        <div class="dist-level">${fmtReportDb(row.lafmax_db)}</div>
      </div>
      <div class="dist-cat">${escapeHtml(row.category || 'Unidentified sound')}</div>
      <div class="dist-meta">${metaBits.join(' · ')}</div>
      ${inspect}
    </article>`;
  }).join('');
  return `<div class="disturbance-panel">
    <div class="k">Top 3 disturbances · Loudest moments</div>
    <div class="disturbance-cards">${items}</div>
  </div>`;
}

function livedBadgeIcon(tone) {
  if (tone === 'ok') {
    return '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M6.5 11.2 3.3 8l1.1-1.1 2.1 2.1 4.9-4.9L12.5 5.2z"/></svg>';
  }
  if (tone === 'alert') {
    return '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 1.5 14.5 13H1.5L8 1.5zm0 3.2-.9 5h1.8l-.9-5zM7.2 12.2h1.6V14H7.2z"/></svg>';
  }
  return '<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M8 1.5A6.5 6.5 0 1 0 14.5 8 6.51 6.51 0 0 0 8 1.5zm.7 9.3H7.3V9.5h1.4zm0-2.8H7.3V4.8h1.4z"/></svg>';
}

function livedDimensionIcon(icon) {
  // Material Symbols Outlined ligatures
  const map = {
    sleep: 'bedtime',
    office: 'laptop_mac',
    baby: 'crib',
    who: 'health_and_safety',
  };
  const name = map[String(icon || '')] || 'health_and_safety';
  return `<span class="material-symbols-outlined" aria-hidden="true">${name}</span>`;
}

function fmtLivedDb(v) {
  if (v == null || !Number.isFinite(Number(v))) return '—';
  return `${Number(v).toFixed(1)} dBA`;
}

function fmtLivedDelta(delta, meets) {
  if (delta == null || !Number.isFinite(Number(delta))) return '—';
  const n = Number(delta);
  if (n === 0) return 'At limit';
  const mag = Math.abs(n).toFixed(1) + ' dB';
  return meets ? mag + ' under' : mag + ' over';
}

function livedLevelsHtml(dim) {
  if (dim.id === 'who') {
    const checks = Array.isArray(dim.checks) ? dim.checks : [];
    if (!checks.length) {
      return '<div class="lived-who-checks"><div class="lived-who-row">' +
        '<div class="lived-who-row-top"><span class="who-label">WHO comparison</span>' +
        '<span class="who-verdict">No data</span></div></div></div>';
    }
    return '<div class="lived-who-checks">' + checks.map((c) => {
      const meets = !!c.meets;
      const cls = meets ? 'meets' : 'exceeds';
      const verdict = meets ? 'Within guideline' : 'Above guideline';
      return `<div class="lived-who-row ${cls}">
        <div class="lived-who-row-top">
          <span class="who-label">${escapeHtml(c.label || '')}</span>
          <span class="who-verdict">${verdict}</span>
        </div>
        <div class="lived-who-metrics">
          <div class="lived-who-metric">
            <div class="wk">Measured</div>
            <div class="wv">${fmtLivedDb(c.measured_db)}</div>
          </div>
          <div class="lived-who-metric">
            <div class="wk">WHO limit</div>
            <div class="wv">${fmtLivedDb(c.guideline_db)}</div>
          </div>
          <div class="lived-who-metric delta">
            <div class="wk">Difference</div>
            <div class="wv">${fmtLivedDelta(c.delta_db, meets)}</div>
          </div>
        </div>
      </div>`;
    }).join('') + '</div>';
  }
  const closed = dim.indoor_closed_db;
  const open = dim.indoor_open_db;
  if (closed == null && open == null) return '';
  return `<div class="lived-levels">
    <div class="lived-level">
      <div class="lk">Windows closed</div>
      <div class="lv">${fmtLivedDb(closed)}</div>
    </div>
    <div class="lived-level">
      <div class="lk">Windows open</div>
      <div class="lv">${fmtLivedDb(open)}</div>
    </div>
  </div>`;
}

function livedNightEventsHtml(ev) {
  if (!ev) return '';
  const fmt = (v) => (Number.isInteger(v) ? String(v) : Number(v).toFixed(1));
  const nights = ev.nights > 1 ? ` (avg of ${ev.nights} nights)` : '';
  return `<div class="lived-events">
    Loud peaks per night${nights}: <strong>${fmt(ev.per_night_open)}</strong> windows open,
    <strong>${fmt(ev.per_night_closed)}</strong> closed.
    <span class="lived-events-note">WHO advice: at most ${ev.guideline_min}–${ev.guideline_max}.</span>
  </div>`;
}

function renderLivedExperience(lived) {
  const el = document.getElementById('rpt-lived-experience');
  if (!el) return;
  if (!lived || !Array.isArray(lived.dimensions) || !lived.dimensions.length) {
    el.hidden = true;
    el.innerHTML = '';
    return;
  }
  const cards = lived.dimensions.map((dim) => {
    const badge = dim.badge || {};
    const tone = badge.tone === 'ok' || badge.tone === 'alert' ? badge.tone : 'watch';
    const period = dim.period_label
      ? `<div class="lived-period">${escapeHtml(dim.period_label)}</div>`
      : '';
    return `<article class="lived-card" data-dim="${escapeHtml(dim.id || '')}">
      <div class="lived-card-head">
        <span class="lived-dim-icon" aria-hidden="true">${livedDimensionIcon(dim.icon || dim.id)}</span>
        <div>
          <h3 class="lived-title">${escapeHtml(dim.title || '')}</h3>
          ${period}
        </div>
      </div>
      <span class="lived-badge tone-${tone}">${livedBadgeIcon(tone)}${escapeHtml(badge.label || '')}</span>
      ${livedLevelsHtml(dim)}
      ${livedNightEventsHtml(dim.night_events)}
      <p class="lived-summary">${escapeHtml(dim.summary || '')}</p>
    </article>`;
  }).join('');
  const warn = lived.warning
    ? `<div class="lived-warning">${escapeHtml(lived.warning)}</div>`
    : '';
  el.hidden = false;
  el.innerHTML =
    `<div class="lived-k">${escapeHtml(lived.title || 'Lived Experience & Health Impact')}</div>` +
    `<p class="lived-intro">${escapeHtml(lived.intro || '')}</p>` +
    (lived.basis ? `<p class="lived-basis">${escapeHtml(lived.basis)}</p>` : '') +
    warn +
    `<div class="lived-grid">${cards}</div>`;
}

function renderZoneCDisturbances(rows) {
  const host = document.getElementById('rpt-zone-c-disturbances');
  if (!host) return;
  host.innerHTML = renderTopDisturbancesCard(rows);
  mountDisturbanceSnippetCharts(rows);
}

const COMFORT_GRADES = [
  { grade: 'A', name: 'Tranquil' },
  { grade: 'B', name: 'Balanced' },
  { grade: 'C', name: 'Active' },
  { grade: 'D', name: 'Vibrant' },
  { grade: 'E', name: 'Intense' },
];

function comfortRatingHtml(zoneA) {
  const rating = zoneA && zoneA.comfort_rating;
  if (!rating || !rating.grade) {
    return `<div class="impact-card comfort-card">
      <div class="k">Acoustic comfort</div>
      <div class="hint" style="margin-top:.35rem">Not enough data to rate.</div>
    </div>`;
  }
  const label = rating.label || (
    (COMFORT_GRADES.find((g) => g.grade === rating.grade) || {}).name || ''
  );
  const score = rating.score != null && Number.isFinite(Number(rating.score))
    ? Number(rating.score)
    : null;
  const cells = COMFORT_GRADES.map((g) => {
    const active = g.grade === rating.grade ? ' active' : '';
    return `<span class="comfort-nutri-cell${active}" data-grade="${g.grade}" title="${g.grade} · ${g.name}">
      <span class="letter">${g.grade}</span>
    </span>`;
  }).join('');
  const warn = rating.insufficient_data && rating.warning
    ? `<div class="comfort-warning">${rating.warning}</div>`
    : '';
  const sub = score != null
    ? `Grade ${rating.grade} of A–E · score ${score}/100`
    : `Grade ${rating.grade} of A–E`;
  return `<div class="impact-card comfort-card">
    <div class="k">Acoustic comfort</div>
    <div class="comfort-body">
      <div class="comfort-grade-block" data-grade="${rating.grade}">
        <span class="comfort-grade-mark" aria-hidden="true">${rating.grade}</span>
        <div class="comfort-grade-copy">
          <span class="grade-name">${label}</span>
          <span class="grade-sub">${sub}</span>
        </div>
      </div>
      <div class="comfort-nutri" data-grade="${rating.grade}">
        <div class="comfort-nutri-bar" role="img"
             aria-label="Acoustic comfort grade ${rating.grade}, ${label}">
          ${cells}
        </div>
        <div class="comfort-nutri-legend" aria-hidden="true">
          <span>Tranquil</span><span>Intense</span>
        </div>
        ${warn}
      </div>
    </div>
  </div>`;
}

function renderTypicalLevelCard(zoneA) {
  const soundsLike = zoneA.leq_context && zoneA.leq_context !== '—'
    ? zoneA.leq_context
    : null;
  const quiet = zoneA.l90_db != null
    ? `<div class="typical-range-item">
        <div class="typical-range-k">Quiet moments</div>
        <div class="typical-range-v">${fmtReportDb(zoneA.l90_db)}</div>
      </div>`
    : '';
  const loud = zoneA.l10_db != null
    ? `<div class="typical-range-item">
        <div class="typical-range-k">Louder spikes</div>
        <div class="typical-range-v">${fmtReportDb(zoneA.l10_db)}</div>
      </div>`
    : '';
  const range = (quiet || loud)
    ? `<div class="typical-range">${quiet}${loud}</div>`
    : `<div class="hint">Most-of-the-time neighborhood level</div>`;
  const context = soundsLike
    ? `<div class="typical-sounds-like">Sounds like: <em>${soundsLike}</em></div>`
    : '';
  const typical = zoneA.typical || {};
  const dayL50 = typical.daytime ? typical.daytime.l50_db : null;
  const nightL50 = typical.night ? typical.night.l50_db : null;
  const hero = (dayL50 != null || nightL50 != null)
    ? `<div class="typical-split">
        <div><div class="tk">Daytime</div><div class="v">${fmtReportDb(dayL50)}</div></div>
        <div><div class="tk">Night</div><div class="v">${fmtReportDb(nightL50)}</div></div>
      </div>${context}`
    : `<div class="typical-hero">
        <div class="v">${fmtReportDb(zoneA.l50_db)}</div>
        ${context}
      </div>`;
  return `<div class="impact-card typical-card">
    <div class="k">Typical level</div>
    ${hero}
    ${range}
  </div>`;
}

function renderReportImpact(zoneA) {
  const el = document.getElementById('rpt-impact');
  if (!el) return;
  el.innerHTML = `
    <div class="report-summary-kpis">
      ${renderTypicalLevelCard(zoneA)}
      ${comfortRatingHtml(zoneA)}
    </div>`;
}

function destroyChart(chart) {
  if (chart) {
    try { chart.destroy(); } catch (e) { /* ignore */ }
  }
  return null;
}

function playBudgetChartIntro(chart) {
  if (!chart || chart.$introPlayed) return;
  chart.$introPlayed = true;
  try {
    chart.options.animation = { duration: 1100, easing: 'easeOutQuart' };
    chart.options.animations = BUDGET_BAR_ANIMATIONS;
    chart.resize();
    chart.reset();
    chart.update();
  } catch (e) { /* ignore */ }
}

function setReportBudgetView(view) {
  const next = (view === 'daynight' || view === 'hourly') ? view : 'total';
  reportBudgetView = next;
  document.querySelectorAll('[data-budget-view]').forEach((btn) => {
    btn.classList.toggle('active', btn.getAttribute('data-budget-view') === next);
  });
  ['total', 'daynight', 'hourly'].forEach((name) => {
    const panel = document.getElementById(`rpt-budget-${name}`);
    if (panel) panel.classList.toggle('active', name === next);
  });
  // Play intro only once the panel is visible (charts built while hidden skip a sideways pop).
  requestAnimationFrame(() => {
    if (next === 'hourly') playBudgetChartIntro(reportBudgetHourlyChart);
  });
}

document.querySelectorAll('[data-budget-view]').forEach((btn) => {
  btn.addEventListener('click', () => setReportBudgetView(btn.getAttribute('data-budget-view')));
});

/** Stacked bars: grow upward from y=0; disable horizontal fly-in. */
const BUDGET_BAR_ANIMATIONS = {
  colors: false,
  x: false,
  y: {
    duration: 1100,
    easing: 'easeOutQuart',
    from(ctx) {
      if (ctx.type !== 'data') return;
      const yScale = ctx.chart.scales.y;
      if (!yScale) return;
      return yScale.getPixelForValue(0);
    },
  },
  base: {
    duration: 1100,
    easing: 'easeOutQuart',
    from(ctx) {
      if (ctx.type !== 'data') return;
      const yScale = ctx.chart.scales.y;
      if (!yScale) return;
      return yScale.getPixelForValue(0);
    },
  },
};

function renderBudgetBars(elId, rows, { emptyText = 'No recordings in this period' } = {}) {
  const el = document.getElementById(elId);
  if (!el) return;
  const list = (rows || []).filter((r) => Number(r.pct) > 0);
  if (!list.length) {
    el.innerHTML = `<div class="hint">${emptyText}</div>`;
    return;
  }
  el.innerHTML = list.map((r, i) => {
    const pct = Math.max(0, Math.min(100, Number(r.pct) || 0));
    const ink = budgetLegendInk(r.category, i);
    const dur = r.seconds != null ? `<span class="bb-dur"> · ${fmtHumanDuration(r.seconds)}</span>` : '';
    return `<div class="budget-bar-row" title="${escapeHtml(r.category)}: ${pct.toFixed(1)}%">
      <span class="bb-label"><span class="leg-icon">${budgetCategoryIcon(r.category, ink)}</span>${escapeHtml(r.category)}</span>
      <span class="bb-track"><i style="width:0;background:${ink}" data-w="${pct}"></i></span>
      <span class="bb-val"><strong>${pct.toFixed(pct < 10 ? 1 : 0)}%</strong>${dur}</span>
    </div>`;
  }).join('');
  requestAnimationFrame(() => {
    el.querySelectorAll('.bb-track > i').forEach((bar) => { bar.style.width = `${bar.dataset.w}%`; });
  });
}

function renderBudgetHidden(budget) {
  const el = document.getElementById('rpt-budget-hidden');
  if (!el) return;
  const hidden = budget && budget.unidentified ? Number(budget.unidentified.total) : 0;
  el.textContent = hidden > 0
    ? `Shares are of all recorded time, so they don’t add up to 100%: about ${hidden.toFixed(hidden < 10 ? 1 : 0)}% couldn’t be identified and isn’t shown.`
    : 'Shares are of all recorded time.';
}

function renderBudgetLegend(categories) {
  const el = document.getElementById('rpt-budget-legend');
  if (!el) return;
  el.innerHTML = (categories || []).map((cat, i) => {
    const ink = budgetLegendInk(cat, i);
    return `<span title="${cat}"><span class="leg-icon">${budgetCategoryIcon(cat, ink)}</span>${cat}</span>`;
  }).join('');
}

function renderBudgetMeta(meta, budget) {
  const el = document.getElementById('rpt-budget-meta');
  if (!el) return;
  const seg = (meta && meta.segmentation) || {};
  const opts = (meta && meta.report_options) || {};
  const mode = opts.threshold_mode || seg.threshold_mode || 'rolling';
  let thrLine;
  if (mode === 'rolling') {
    const off = opts.rolling_offset_db ?? seg.rolling_offset_db ?? 6;
    const capMin = Math.round(((opts.max_event_chunks ?? seg.max_event_chunks ?? 180) * 0.975) / 60);
    thrLine = `Events: ${Number(off).toFixed(1)} dB above the last 10 min’s L90 · split after ${capMin} min`;
  } else if (mode === 'l90_offset') {
    const l90 = opts.l90_db_used != null ? opts.l90_db_used : seg.l90_db_used;
    const off = opts.l90_offset_db != null ? opts.l90_offset_db : seg.l90_offset_db;
    thrLine = `Active threshold L90${l90 != null ? ` ${Number(l90).toFixed(1)}` : ''} + ${Number(off).toFixed(1)} = ${Number(opts.active_dba_threshold ?? seg.active_dba_threshold).toFixed(1)} dBA`;
  } else {
    thrLine = `Active threshold ${Number(opts.active_dba_threshold ?? seg.active_dba_threshold ?? 45).toFixed(1)} dBA (absolute)`;
  }
  const dipDb = opts.split_dip_db ?? seg.split_dip_db;
  const bits = [
    thrLine,
    dipDb ? `new event at ${Number(dipDb).toFixed(0)} dB dips` : null,
    `min event ${opts.min_event_chunks ?? seg.min_event_chunks ?? 2} chunk(s)`,
    `bridge ${opts.max_gap_chunks ?? seg.max_gap_chunks ?? 2}`,
    budget && budget.seconds_total != null
      ? `${fmtHumanDuration(budget.seconds_total)} recorded`
      : null,
  ].filter(Boolean);
  el.textContent = bits.join(' · ');
}

function renderTimeBudget(zoneC, meta) {
  const budget = (zoneC && zoneC.time_budget) || {};
  renderBudgetMeta(meta, budget);
  renderBudgetHidden(budget);
  renderBudgetLegend(budget.categories || []);
  renderBudgetBars('rpt-bars-total', budget.total || [], { emptyText: 'No recordings selected' });
  renderBudgetBars('rpt-bars-day', budget.day || []);
  renderBudgetBars('rpt-bars-evening', budget.evening || []);
  renderBudgetBars('rpt-bars-night', budget.night || []);
  renderHourlyBudgetStack(budget);
}

const SOUND_EVENT_RULE_NAMES = {
  tire_hiss: 'tire noise (wind/fan-like hiss)',
  wet_road_water: 'wet road (water sounds)',
  wet_road_rain: 'wet road (rain with traffic)',
};

function soundEventListHtml(title, rows, valueFn) {
  if (!rows || !rows.length) return '';
  const items = rows.map((r) => {
    const href = disturbanceInspectHref(r);
    const inspect = href ? ` · <a href="${href}" target="_blank" rel="noopener">Inspect</a>` : '';
    return `<li>
      <span class="ev-label">${escapeHtml(r.label || '')}</span>
      <span class="ev-level">${valueFn(r)}</span>
      <span class="ev-meta">${escapeHtml(r.category || '')} · ${escapeHtml(r.start_local || '')}${inspect}</span>
    </li>`;
  }).join('');
  return `<div class="events-list"><h4>${title}</h4><ol>${items}</ol></div>`;
}

function renderSoundEvents(summary) {
  const host = document.getElementById('rpt-zone-c-events');
  if (!host) return;
  if (!summary || !summary.total) {
    host.innerHTML = '';
    return;
  }
  const fmtHour = (h) => `${String(h).padStart(2, '0')}:00`;
  const rows = (summary.categories || []).map((c, i) => {
    const ink = budgetLegendInk(c.category, i);
    const p = c.periods || {};
    const busy = c.busiest_hour
      ? `${fmtHour(c.busiest_hour.hour)}–${fmtHour((c.busiest_hour.hour + 1) % 24)} (~${c.busiest_hour.events_per_hour}/h)`
      : '—';
    return `<tr>
      <td class="cat"><span class="leg-icon">${budgetCategoryIcon(c.category, ink)}</span>${escapeHtml(c.category)}</td>
      <td>${c.events}</td>
      <td>${p.day || 0} / ${p.evening || 0} / ${p.night || 0}</td>
      <td>${busy}</td>
      <td>${fmtHumanDuration(c.seconds)}</td>
    </tr>`;
  }).join('');
  const hiddenNote = summary.unidentified
    ? ` ${summary.unidentified} event${summary.unidentified === 1 ? '' : 's'} without a usable label ${summary.unidentified === 1 ? 'is' : 'are'} counted but not listed.`
    : '';
  const ruleBits = Object.entries(summary.rules || {})
    .map(([name, n]) => `${n} as ${SOUND_EVENT_RULE_NAMES[name] || name}`);
  const rules = ruleBits.length
    ? `<div class="events-rules">Relabelled by special rules: ${escapeHtml(ruleBits.join(', '))}.</div>`
    : '';
  const lists = soundEventListHtml('Longest events', summary.longest,
    (r) => fmtHumanDuration(r.duration_s)) +
    soundEventListHtml('Loudest events', summary.loudest, (r) => fmtReportDb(r.max_db));
  host.innerHTML = `<div class="events-panel">
    <div class="k">Sound events · ${summary.total} detected</div>
    <p class="events-intro">An event is a continuous stretch above the activity threshold, named by the
      label most of its seconds agreed on.${hiddenNote}</p>
    <table class="events-table">
      <thead><tr><th>Category</th><th>Events</th><th>Day / evening / night</th><th>Busiest hour</th><th>Total time</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
    <div class="events-lists">${lists}</div>
    ${rules}
  </div>`;
}

function reportHourTickLabel(rows, value, index, ticks, { forceHoursOnly = false } = {}) {
  const dataIndex = typeof value === 'number' ? value : parseInt(String(value), 10);
  const row = rows[Number.isFinite(dataIndex) ? dataIndex : index];
  if (!row) return '';
  if (row.is_gap) return '···';
  const hh = `${String(row.hour).padStart(2, '0')}:00`;
  if (forceHoursOnly || !row.date_short) return hh;

  let showDate = Number(row.hour) === 0;
  if (!showDate && index > 0 && ticks && ticks[index - 1]) {
    const prevVal = ticks[index - 1].value;
    const prevIdx = typeof prevVal === 'number' ? prevVal : parseInt(String(prevVal), 10);
    const prevRow = rows[prevIdx];
    if (prevRow && prevRow.date_short && prevRow.date_short !== row.date_short) {
      showDate = true;
    }
  }
  if (!showDate && Number.isFinite(dataIndex) && dataIndex > 0) {
    const prevData = rows[dataIndex - 1];
    if (prevData && prevData.date_short && prevData.date_short !== row.date_short) {
      showDate = true;
    }
    // After a collapsed gap, always restate the date so the jump is obvious.
    if (prevData && prevData.is_gap) showDate = true;
  }
  // Two-line tick keeps the date above the hour so wide date text doesn't
  // collide with neighbouring hour labels on the same baseline.
  return showDate ? [row.date_short, hh] : hh;
}

function selectTimelineHourTicks(rows, maxTicks = 16) {
  const n = rows.length;
  if (!n) return [];
  const must = new Set([0, n - 1]);
  const dateBoundaries = new Set();
  for (let i = 0; i < n; i++) {
    if (rows[i].is_gap) {
      must.add(i);
      continue;
    }
    if (Number(rows[i].hour) === 0) {
      must.add(i);
      dateBoundaries.add(i);
    }
    if (
      i > 0
      && rows[i].date_short
      && rows[i - 1]
      && !rows[i - 1].is_gap
      && rows[i].date_short !== rows[i - 1].date_short
    ) {
      must.add(i);
      dateBoundaries.add(i);
    }
    if (i > 0 && rows[i - 1] && rows[i - 1].is_gap) {
      must.add(i);
      dateBoundaries.add(i);
    }
  }
  const chosen = new Set(must);
  const step = Math.max(1, Math.ceil(n / maxTicks));
  for (let i = 0; i < n; i += step) chosen.add(i);
  let indices = Array.from(chosen).sort((a, b) => a - b);
  // Drop optional ticks that sit right next to a date-boundary tick.
  indices = indices.filter((i) => {
    if (must.has(i)) return true;
    for (const b of dateBoundaries) {
      if (Math.abs(i - b) <= 1) return false;
    }
    return true;
  });
  if (indices.length > maxTicks) {
    const keepMust = Array.from(must).sort((a, b) => a - b);
    const optional = indices.filter((i) => !must.has(i));
    const slots = Math.max(0, maxTicks - keepMust.length);
    const picked = [];
    if (slots > 0 && optional.length) {
      if (slots === 1) {
        picked.push(optional[Math.floor(optional.length / 2)]);
      } else {
        for (let s = 0; s < slots; s++) {
          const idx = Math.round(s * (optional.length - 1) / (slots - 1));
          picked.push(optional[idx]);
        }
      }
    }
    indices = Array.from(new Set([...keepMust, ...picked])).sort((a, b) => a - b);
  }
  return indices;
}

function drawTimelineGapBands(chart) {
  const { ctx, chartArea, scales } = chart;
  if (!chartArea || !scales.x) return;
  const rows = chart.$reportRows || [];
  if (!rows.length) return;
  const xScale = scales.x;
  const gapColor = (cssVar('--chart-gap') || 'rgba(148,163,184,.45)').trim();
  rows.forEach((row, i) => {
    if (!row || !row.is_gap) return;
    const x = xScale.getPixelForValue(i);
    const half = (xScale.getPixelForValue(1) - xScale.getPixelForValue(0)) / 2;
    if (!Number.isFinite(x) || !Number.isFinite(half)) return;
    const left = x - half * 0.72;
    const width = Math.max(6, half * 1.44);
    ctx.save();
    ctx.beginPath();
    ctx.rect(left, chartArea.top, width, chartArea.bottom - chartArea.top);
    ctx.clip();
    ctx.fillStyle = gapColor;
    ctx.globalAlpha = 0.18;
    ctx.fillRect(left, chartArea.top, width, chartArea.bottom - chartArea.top);
    ctx.globalAlpha = 0.85;
    ctx.strokeStyle = gapColor;
    ctx.lineWidth = 1;
    const step = 5;
    for (let y = chartArea.top - width; y < chartArea.bottom + width; y += step) {
      ctx.beginPath();
      ctx.moveTo(left, y);
      ctx.lineTo(left + width, y + width);
      ctx.stroke();
    }
    // Break chevrons on the midline
    const midY = (chartArea.top + chartArea.bottom) / 2;
    ctx.globalAlpha = 1;
    ctx.fillStyle = cssVar('--muted') || gapColor;
    ctx.font = '700 11px system-ui,sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('···', x, midY);
    ctx.restore();
  });
}

function setReportGapNote(rows, { legendId = 'rpt-gap-legend', noteId = 'rpt-gap-note' } = {}) {
  const gaps = (rows || []).filter((r) => r && r.is_gap);
  const legend = document.getElementById(legendId);
  const note = document.getElementById(noteId);
  if (legend) legend.hidden = gaps.length === 0;
  if (!note) return;
  if (!gaps.length) {
    note.textContent = '';
    note.classList.remove('visible');
    return;
  }
  const labels = gaps.map((g) => g.label || 'gap').filter(Boolean);
  const unique = Array.from(new Set(labels));
  const summary = unique.length <= 3
    ? unique.join(', ')
    : `${unique.slice(0, 2).join(', ')} +${unique.length - 2} more`;
  note.textContent = `Empty hours collapsed — breaks mark skipped time (${summary}).`;
  note.classList.add('visible');
}

function renderHourlyBudgetStack(budget) {
  const canvas = document.getElementById('report-budget-hourly-chart');
  if (!canvas || typeof Chart === 'undefined') {
    reportBudgetHourlyChart = destroyChart(reportBudgetHourlyChart);
    return;
  }
  const hours = budget.hourly || [];
  const categories = budget.categories || [];
  const labels = hours.map((_, i) => String(i));
  const datasets = categories.map((cat, idx) => ({
    label: cat,
    data: hours.map((h) => {
      if (h && h.is_gap) return null;
      const row = (h.shares || []).find((s) => s.category === cat);
      return row ? Number(row.pct) || 0 : 0;
    }),
    backgroundColor: budgetColor(cat, idx),
    borderWidth: 0,
    stack: 'budget',
  }));
  if (reportBudgetHourlyChart) {
    reportBudgetHourlyChart.$reportRows = hours;
    reportBudgetHourlyChart.data.labels = labels;
    reportBudgetHourlyChart.data.datasets = datasets;
    applyChartScaleColors(reportBudgetHourlyChart);
    reportBudgetHourlyChart.$introPlayed = false;
    reportBudgetHourlyChart.options.animation = false;
    reportBudgetHourlyChart.options.animations = BUDGET_BAR_ANIMATIONS;
    reportBudgetHourlyChart.update('none');
    return;
  }
  reportBudgetHourlyChart = new Chart(canvas.getContext('2d'), {
    type: 'bar',
    data: { labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      animations: BUDGET_BAR_ANIMATIONS,
      scales: {
        x: {
          stacked: true,
          afterBuildTicks(axis) {
            const rows = (reportBudgetHourlyChart && reportBudgetHourlyChart.$reportRows) || [];
            if (!rows.length) return;
            const indices = selectTimelineHourTicks(rows, 16);
            axis.ticks = indices.map((i) => ({ value: i }));
          },
          ticks: {
            color: cssVar('--chart-tick'),
            maxRotation: 0,
            autoSkip: false,
            padding: 4,
            font: { size: 10 },
            callback(value, index, ticks) {
              const rows = (reportBudgetHourlyChart && reportBudgetHourlyChart.$reportRows) || [];
              return reportHourTickLabel(rows, value, index, ticks);
            },
          },
        },
        y: {
          stacked: true,
          min: 0,
          max: 100,
          title: { display: true, text: '% of hour' },
        },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          filter(item) {
            const rows = (reportBudgetHourlyChart && reportBudgetHourlyChart.$reportRows) || [];
            const row = rows[item.dataIndex];
            return !(row && row.is_gap);
          },
          callbacks: {
            title(items) {
              const i = items && items[0] ? items[0].dataIndex : -1;
              const rows = (reportBudgetHourlyChart && reportBudgetHourlyChart.$reportRows) || [];
              const row = rows[i];
              if (!row) return '';
              if (row.is_gap) return row.label || 'Time gap';
              const hh = `${String(row.hour).padStart(2, '0')}:00`;
              return row.date_short ? `${row.date_short} ${hh}` : hh;
            },
            label(ctx) {
              return ` ${ctx.dataset.label}: ${Number(ctx.parsed.y).toFixed(1)}%`;
            },
            footer(items) {
              const i = items && items[0] ? items[0].dataIndex : -1;
              const rows = (reportBudgetHourlyChart && reportBudgetHourlyChart.$reportRows) || [];
              const row = rows[i];
              const hidden = row && Number(row.unidentified_pct);
              return hidden > 0 ? `Unidentified (not shown): ${hidden.toFixed(1)}%` : '';
            },
          },
        },
      },
    },
    plugins: [{
      id: 'timelineGapMarksBudget',
      afterDatasetsDraw(chart) { drawTimelineGapBands(chart); },
    }],
  });
  reportBudgetHourlyChart.$reportRows = hours;
  reportBudgetHourlyChart.$introPlayed = false;
  applyChartScaleColors(reportBudgetHourlyChart);
}

function ensureReportHourlyChart() {
  if (reportHourlyChart) return reportHourlyChart;
  if (typeof Chart === 'undefined') return null;
  const canvas = document.getElementById('report-hourly-chart');
  if (!canvas) return null;
  reportHourlyChart = new Chart(canvas.getContext('2d'), {
    type: 'bar',
    data: {
      labels: [],
      datasets: [
        {
          type: 'bar',
          $role: 'noisy',
          label: 'Noisy moments %',
          data: [],
          yAxisID: 'yGated',
          backgroundColor: cssVar('--gated-bar'),
          borderWidth: 0,
          barPercentage: 0.85,
          categoryPercentage: 0.9,
          order: 3,
        },
        {
          type: 'line',
          $role: 'l10',
          label: 'Louder spikes',
          data: [],
          yAxisID: 'y',
          borderColor: cssVar('--range-edge'),
          backgroundColor: cssVar('--range-fill'),
          borderWidth: 1,
          pointRadius: 0,
          spanGaps: false,
          tension: 0.2,
          fill: '+1',
          order: 2,
        },
        {
          type: 'line',
          $role: 'l90',
          label: 'Quieter moments',
          data: [],
          yAxisID: 'y',
          borderColor: cssVar('--range-edge'),
          backgroundColor: 'transparent',
          borderWidth: 1,
          pointRadius: 0,
          spanGaps: false,
          tension: 0.2,
          fill: false,
          order: 2,
        },
        {
          type: 'line',
          $role: 'leq',
          label: 'Overall level',
          data: [],
          yAxisID: 'y',
          borderColor: cssVar('--accent'),
          backgroundColor: cssVar('--accent-soft'),
          borderWidth: 2,
          pointRadius: 3,
          spanGaps: false,
          tension: 0.2,
          fill: false,
          order: 1,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          filter(item) {
            const rows = (reportHourlyChart && reportHourlyChart.$reportRows) || [];
            const row = rows[item.dataIndex];
            if (row && row.is_gap) return false;
            // Hide the upper band edge from tooltips; show quieter + overall + noisy.
            return item.dataset.$role !== 'l10';
          },
          callbacks: {
            title(items) {
              const i = items && items[0] ? items[0].dataIndex : -1;
              const rows = (reportHourlyChart && reportHourlyChart.$reportRows) || [];
              const row = rows[i];
              if (!row) return '';
              if (row.is_gap) return row.label || 'Time gap';
              if (row.label) return String(row.label);
              return `${String(row.hour).padStart(2, '0')}:00`;
            },
            label(ctx) {
              const rows = (reportHourlyChart && reportHourlyChart.$reportRows) || [];
              const row = rows[ctx.dataIndex];
              if (row && row.is_gap) return null;
              const v = ctx.parsed.y;
              if (v == null) return null;
              const role = ctx.dataset.$role;
              if (role === 'noisy' || ctx.dataset.yAxisID === 'yGated') {
                return `Noisy moments ${Number(v).toFixed(0)}%`;
              }
              if (role === 'l90') return `Quieter moments ${Number(v).toFixed(1)} dBA`;
              if (role === 'leq') return `Overall level ${Number(v).toFixed(1)} dBA`;
              return `${Number(v).toFixed(1)} dBA`;
            },
            afterBody(items) {
              if (!items.length) return [];
              const i = items[0].dataIndex;
              const rows = (reportHourlyChart && reportHourlyChart.$reportRows) || [];
              const row = rows[i];
              if (!row || row.is_gap || row.l10_db == null) return [];
              return [`Louder spikes ${Number(row.l10_db).toFixed(1)} dBA`];
            },
          },
        },
      },
      scales: {
        x: {
          afterBuildTicks(axis) {
            const rows = (reportHourlyChart && reportHourlyChart.$reportRows) || [];
            if (!rows.length) return;
            if (reportProfileView === 'typical') return;
            const indices = selectTimelineHourTicks(rows, 16);
            axis.ticks = indices.map((i) => ({ value: i }));
          },
          ticks: {
            color: cssVar('--chart-tick'),
            maxRotation: 0,
            autoSkip: false,
            padding: 4,
            font: { size: 10 },
            callback(value, index, ticks) {
              const rows = (reportHourlyChart && reportHourlyChart.$reportRows) || [];
              return reportHourTickLabel(rows, value, index, ticks, {
                forceHoursOnly: reportProfileView === 'typical',
              });
            },
          },
          grid: { color: cssVar('--chart-grid') },
        },
        y: {
          position: 'left',
          title: { display: true, text: 'Sound level (dBA)', color: cssVar('--chart-tick'), font: { size: 10 } },
          ticks: { color: cssVar('--chart-tick') },
          grid: { color: cssVar('--chart-grid') },
        },
        yGated: {
          position: 'right',
          min: 0,
          max: 100,
          title: { display: true, text: 'Noisy moments %', color: cssVar('--chart-tick'), font: { size: 10 } },
          ticks: {
            color: cssVar('--chart-tick'),
            callback(v) { return `${v}%`; },
          },
          grid: { drawOnChartArea: false },
        },
      },
    },
    plugins: [{
      id: 'comfortAndNightBands',
      beforeDatasetsDraw(chart) {
        const { ctx, chartArea, scales } = chart;
        if (!chartArea || !scales.x) return;
        const nightFlags = chart.$nightFlags || [];
        if (!nightFlags.length) return;
        const xScale = scales.x;
        nightFlags.forEach((isNight, i) => {
          const rows = chart.$reportRows || [];
          if (rows[i] && rows[i].is_gap) return;
          const fill = (isNight ? cssVar('--chart-night') : cssVar('--chart-day')).trim();
          if (!fill || fill === 'transparent') return;
          const x = xScale.getPixelForValue(i);
          const half = (xScale.getPixelForValue(1) - xScale.getPixelForValue(0)) / 2;
          if (!Number.isFinite(x) || !Number.isFinite(half)) return;
          ctx.save();
          ctx.fillStyle = fill;
          ctx.fillRect(x - half, chartArea.top, half * 2, chartArea.bottom - chartArea.top);
          ctx.restore();
        });
      },
      afterDatasetsDraw(chart) {
        drawTimelineGapBands(chart);
        const { ctx, chartArea, scales } = chart;
        if (!chartArea || !scales.y) return;
        const yScale = scales.y;
        const yMin = yScale.min;
        const yMax = yScale.max;
        const zones = [
          { lo: Number.NEGATIVE_INFINITY, hi: 40, color: cssVar('--band-quiet-mark'), short: '<40' },
          { lo: 40, hi: 55, color: cssVar('--band-converse-mark'), short: '40–55' },
          { lo: 55, hi: 70, color: cssVar('--band-busy-mark'), short: '55–70' },
          { lo: 70, hi: Number.POSITIVE_INFINITY, color: cssVar('--band-loud-mark'), short: '>70' },
        ];
        const railX = chartArea.left + 1;
        const railW = 4;
        zones.forEach((zone) => {
          if (!(zone.hi > yMin && zone.lo < yMax)) return;
          const yTop = yScale.getPixelForValue(Math.min(zone.hi, yMax));
          const yBot = yScale.getPixelForValue(Math.max(zone.lo, yMin));
          const top = Math.max(chartArea.top, Math.min(yTop, yBot));
          const bottom = Math.min(chartArea.bottom, Math.max(yTop, yBot));
          const h = bottom - top;
          if (!(h > 6)) return;
          ctx.save();
          // Slim vertical rail for the zone
          ctx.fillStyle = zone.color;
          ctx.globalAlpha = 0.9;
          ctx.beginPath();
          const rr = Math.min(2, h / 2);
          ctx.moveTo(railX + railW - rr, top);
          ctx.arcTo(railX + railW, top, railX + railW, top + rr, rr);
          ctx.lineTo(railX + railW, bottom - rr);
          ctx.arcTo(railX + railW, bottom, railX + railW - rr, bottom, rr);
          ctx.lineTo(railX + rr, bottom);
          ctx.arcTo(railX, bottom, railX, bottom - rr, rr);
          ctx.lineTo(railX, top + rr);
          ctx.arcTo(railX, top, railX + rr, top, rr);
          ctx.closePath();
          ctx.fill();
          // Bracket ticks
          ctx.globalAlpha = 1;
          ctx.strokeStyle = zone.color;
          ctx.lineWidth = 1.25;
          ctx.beginPath();
          ctx.moveTo(railX, top + 0.5);
          ctx.lineTo(railX + railW + 6, top + 0.5);
          ctx.moveTo(railX, bottom - 0.5);
          ctx.lineTo(railX + railW + 6, bottom - 0.5);
          ctx.stroke();
          // Colour pill tag beside the rail when there's room
          if (h >= 28) {
            ctx.font = '600 9px system-ui,sans-serif';
            const label = zone.short;
            const padX = 5;
            const padY = 2;
            const tw = ctx.measureText(label).width;
            const th = 12;
            const tx = railX + railW + 8;
            const ty = (top + bottom) / 2 - th / 2;
            ctx.globalAlpha = 0.92;
            ctx.fillStyle = zone.color;
            const pr = 6;
            ctx.beginPath();
            ctx.moveTo(tx + pr, ty);
            ctx.arcTo(tx + tw + padX * 2, ty, tx + tw + padX * 2, ty + th, pr);
            ctx.arcTo(tx + tw + padX * 2, ty + th + padY * 2, tx, ty + th + padY * 2, pr);
            ctx.arcTo(tx, ty + th + padY * 2, tx, ty, pr);
            ctx.arcTo(tx, ty, tx + tw + padX * 2, ty, pr);
            ctx.closePath();
            ctx.fill();
            ctx.fillStyle = '#0f172a';
            ctx.globalAlpha = 0.9;
            ctx.textAlign = 'left';
            ctx.textBaseline = 'middle';
            ctx.fillText(label, tx + padX, ty + (th + padY * 2) / 2);
          }
          ctx.restore();
        });
      },
    }],
  });
  return reportHourlyChart;
}

let reportZoneB = null;
let reportProfileView = 'timeline';

const REPORT_COMFORT_BANDS = [
  { key: 'quiet', lo: Number.NEGATIVE_INFINITY, hi: 40, text: 'Under 40 — sounds like a quiet bedroom' },
  { key: 'converse', lo: 40, hi: 55, text: '40–55 — sounds like a conversational backdrop' },
  { key: 'busy', lo: 55, hi: 70, text: '55–70 — sounds like a busy street or TV' },
  { key: 'loud', lo: 70, hi: Number.POSITIVE_INFINITY, text: 'Over 70 — sounds like a lawnmower or peak traffic' },
];

function updateReportBandLegend(yMin, yMax, hasGatedBars) {
  const el = document.getElementById('rpt-band-legend');
  if (!el) return;
  const visible = REPORT_COMFORT_BANDS.filter((b) => b.hi > yMin && b.lo < yMax);
  const parts = [
    '<span class="report-band-legend-intro">Y-axis colour marks are loudness analogies (how loud it feels), not detected sound types:</span>',
  ];
  visible.forEach((b) => {
    parts.push(`<span><i class="band-swatch ${b.key}" aria-hidden="true"></i>${b.text}</span>`);
  });
  el.innerHTML = parts.join('');
}

function setReportProfileView(view) {
  reportProfileView = view === 'typical' ? 'typical' : 'timeline';
  document.querySelectorAll('[data-view]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.view === reportProfileView);
  });
  if (reportZoneB) renderReportHourly(reportZoneB);
}

function reportDs(chart, role) {
  return chart.data.datasets.find((d) => d.$role === role);
}

function renderReportHourly(zoneB) {
  const chart = ensureReportHourlyChart();
  if (!chart) return;
  const useTypical = reportProfileView === 'typical';
  const rows = useTypical
    ? (zoneB.typical_day || zoneB.hourly || [])
    : (zoneB.timeline && zoneB.timeline.length
      ? zoneB.timeline
      : (zoneB.typical_day || zoneB.hourly || []));
  chart.$reportRows = rows;
  chart.$nightFlags = rows.map((h) => h.period === 'night');
  chart.data.labels = rows.map((_, i) => String(i));
  const leq = rows.map((h) => (h.is_gap || h.leq_db == null ? null : h.leq_db));
  const l90 = rows.map((h) => (h.is_gap || h.l90_db == null ? null : h.l90_db));
  const l10 = rows.map((h) => (h.is_gap || h.l10_db == null ? null : h.l10_db));
  const noisy = rows.map((h) => {
    if (h.is_gap) return null;
    if (h.leq_db == null && !(h.chunk_count > 0)) return null;
    if (h.gated_pct == null) return null;
    return Math.max(0, Math.min(100, Math.round((100 - Number(h.gated_pct)) * 10) / 10));
  });
  const noisyDs = reportDs(chart, 'noisy');
  const l10Ds = reportDs(chart, 'l10');
  const l90Ds = reportDs(chart, 'l90');
  const leqDs = reportDs(chart, 'leq');
  if (noisyDs) noisyDs.data = noisy;
  if (l10Ds) l10Ds.data = l10;
  if (l90Ds) l90Ds.data = l90;
  if (leqDs) leqDs.data = leq;
  applyReportHourlyDatasetColors(chart);

  const finite = []
    .concat(leq, l90, l10)
    .filter((v) => v != null && Number.isFinite(v));
  let yMin = 35;
  let yMax = 65;
  if (finite.length) {
    const dataMin = Math.min(...finite);
    const dataMax = Math.max(...finite);
    yMin = dataMin - 5;
    yMax = dataMax + 5;
    if (yMax - yMin < 10) {
      const mid = (yMin + yMax) / 2;
      yMin = mid - 5;
      yMax = mid + 5;
    }
  }
  chart.options.scales.y.min = yMin;
  chart.options.scales.y.max = yMax;
  updateReportBandLegend(yMin, yMax, noisy.some((v) => v != null));
  setReportGapNote(useTypical ? [] : rows);
  chart.update('none');
}

document.querySelectorAll('[data-view]').forEach((btn) => {
  btn.addEventListener('click', () => setReportProfileView(btn.dataset.view));
});

const REPORT_ERROR_HINTS = {
  unauthorized: 'Sign in again, then retry.',
  bad_request: 'The report request was invalid.',
  no_files: 'Select at least one recording on the Data tab.',
  too_many_files: 'Select 32 recordings or fewer.',
  not_found: 'One of the selected files is missing on disk.',
  io_error: 'Could not read a recording file from disk.',
  oom: 'Out of memory on the Pi. Try fewer/shorter recordings.',
  aggregate_failed: 'Aggregation crashed while building charts/events.',
  internal: 'Unexpected server error while building the report.',
  network: 'Network/tunnel dropped before the report finished.',
  stream_error: 'Could not read the progress stream from the server.',
};

function setReportProgress({ title, message, code, busy, err }) {
  const box = document.getElementById('rpt-progress');
  const titleEl = document.getElementById('rpt-progress-title');
  const msgEl = document.getElementById('rpt-progress-msg');
  const codeEl = document.getElementById('rpt-progress-code');
  if (!box || !titleEl || !msgEl || !codeEl) return;
  box.hidden = false;
  box.classList.toggle('busy', !!busy);
  box.classList.toggle('err', !!err);
  titleEl.textContent = title || 'Building report';
  msgEl.textContent = message || '';
  if (code) {
    const hint = REPORT_ERROR_HINTS[code] || '';
    codeEl.hidden = false;
    codeEl.textContent = hint ? `Error code: ${code} — ${hint}` : `Error code: ${code}`;
  } else {
    codeEl.hidden = true;
    codeEl.textContent = '';
  }
}

function hideReportProgress() {
  const box = document.getElementById('rpt-progress');
  if (!box) return;
  box.hidden = true;
  box.classList.remove('busy', 'err');
}

function reportMetaIcon(kind) {
  if (kind === 'recordings') {
    return `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 6h11v12H8z"/><path d="M5 9h3v9H5z"/><path d="M11 10h5"/><path d="M11 14h5"/></svg>`;
  }
  if (kind === 'wall') {
    return `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4v16"/><path d="M5 8h4"/><path d="M5 12h6"/><path d="M5 16h4"/><path d="M14 9l4 3-4 3"/></svg>`;
  }
  if (kind === 'duration') {
    return `<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 8v5l3 2"/></svg>`;
  }
  return `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 14c2-4 3.5-6 5-6s2.5 4 4 4 2.5-6 4-6 3 2 5 6"/></svg>`;
}

function renderReportMeta(zoneA, meta) {
  const el = document.getElementById('rpt-sub');
  if (!el) return;
  const nRec = (zoneA.recordings || []).length;
  const durationLabel = fmtHumanDuration(zoneA.duration_s);
  const eventCount = meta && meta.acoustic_event_count != null
    ? Number(meta.acoustic_event_count)
    : null;
  const items = [];
  if (nRec) {
    items.push({
      kind: 'recordings',
      html: `<strong>${nRec}</strong> recording${nRec === 1 ? '' : 's'}`,
    });
  }
  if (durationLabel) {
    items.push({
      kind: 'duration',
      html: `<strong>${escapeHtml(durationLabel)}</strong>`,
    });
  }
  if (eventCount != null && Number.isFinite(eventCount)) {
    items.push({
      kind: 'events',
      html: `<strong>${eventCount}</strong> acoustic event${eventCount === 1 ? '' : 's'}`,
    });
  }
  const wall = meta && meta.mounting_correction;
  if (wall && wall.recordings > 0) {
    const db = Math.abs(Number(wall.db) || 3).toLocaleString();
    const part = wall.recordings < wall.total ? ` on ${wall.recordings} of ${wall.total} recordings` : '';
    items.push({
      kind: 'wall',
      html: `Corrected for the wall: <strong>−${escapeHtml(db)} dB</strong>${part} (sensor on the façade)`,
    });
  }
  if (!items.length) {
    el.className = 'report-sub';
    el.innerHTML = '';
    return;
  }
  el.className = 'report-sub report-meta';
  el.innerHTML = items.map((item) =>
    `<span class="report-meta-item">${reportMetaIcon(item.kind)}${item.html}</span>`
  ).join('');
}

function applyReportPayload(payload) {
  const a = (payload && payload.zone_a) || {};
  const b = (payload && payload.zone_b) || {};
  const c = (payload && payload.zone_c) || {};
  reportZoneB = b;
  reportZoneC = c;
  document.getElementById('rpt-header').textContent = a.header_line || 'Report';
  renderReportMeta(a, payload.meta || {});
  renderReportImpact(a);
  setReportProfileView(b.default_view || 'timeline');
  renderTimeBudget(c, payload.meta || {});
  // After charts exist: show active panel and play unfurl / rise intro once.
  setReportBudgetView(reportBudgetView || 'total');
  renderReportBriefing(a.briefing || c.takeaway || '');
  renderLivedExperience(a.lived_experience);
  renderSoundEvents(c.sound_events);
  renderZoneCDisturbances(a.top_disturbances);
}

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function renderReportBriefing(text) {
  const el = document.getElementById('rpt-takeaway');
  if (!el) return;
  const raw = String(text || '').trim();
  if (!raw) {
    el.hidden = true;
    el.innerHTML = '';
    return;
  }
  const paras = raw.split(/\n\n+/).map((p) => p.trim()).filter(Boolean);
  el.hidden = false;
  el.innerHTML =
    '<div class="takeaway-k">Soundscape briefing</div>' +
    '<div class="takeaway-body">' +
    paras.map((p) => `<p>${escapeHtml(p)}</p>`).join('') +
    '</div>';
}

async function loadDashboardReport(files) {
  const status = document.getElementById('rpt-status');
  setInlineStatus(status, '');
  setReportProgress({
    title: 'Building report',
    message: 'Starting…',
    busy: true,
  });
  document.getElementById('rpt-header').textContent = 'Building report…';
  const subEl = document.getElementById('rpt-sub');
  if (subEl) {
    subEl.className = 'report-sub';
    subEl.innerHTML = '';
  }

  const opts = currentReportOptions();
  let response;
  try {
    response = await fetch('/api/recordings/report', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        files,
        min_event_chunks: opts.min_event_chunks,
        max_gap_chunks: opts.max_gap_chunks,
        threshold_mode: opts.threshold_mode,
        threshold_db: opts.threshold_db,
        l90_offset_db: opts.l90_offset_db,
        rolling_offset_db: opts.rolling_offset_db,
        split_dip_db: opts.split_dip_db,
      }),
    });
  } catch (err) {
    setReportProgress({
      title: 'Report failed',
      message: 'Could not reach the Pi (network or tunnel).',
      code: 'network',
      err: true,
    });
    setInlineStatus(status, 'Failed to build report', 'err');
    return;
  }

  // Early JSON error (auth / validation) before stream starts.
  const contentType = (response.headers.get('content-type') || '').toLowerCase();
  if (!response.ok && contentType.includes('application/json')) {
    let data = null;
    try { data = await response.json(); } catch { /* ignore */ }
    const code = (data && (data.code || data.error)) || `http_${response.status}`;
    setReportProgress({
      title: 'Report failed',
      message: (data && data.error) || 'Request was rejected before building started.',
      code: String(code),
      err: true,
    });
    setInlineStatus(status, 'Failed to build report', 'err');
    return;
  }

  if (!response.body) {
    setReportProgress({
      title: 'Report failed',
      message: 'No response body from the server.',
      code: 'stream_error',
      err: true,
    });
    setInlineStatus(status, 'Failed to build report', 'err');
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let sawDone = false;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split('\n');
      buffer = parts.pop() || '';
      for (const part of parts) {
        const line = part.trim();
        if (!line) continue;
        let msg;
        try {
          msg = JSON.parse(line);
        } catch {
          continue;
        }
        if (msg.stage === 'error' || msg.ok === false) {
          setReportProgress({
            title: 'Report failed',
            message: msg.error || msg.message || 'Unknown failure',
            code: msg.code || 'internal',
            err: true,
          });
          setInlineStatus(status, 'Failed to build report', 'err');
          return;
        }
        if (msg.stage === 'done' && msg.report) {
          sawDone = true;
          applyReportPayload(msg.report);
          hideReportProgress();
          setInlineStatus(status, '');
          return;
        }
        setReportProgress({
          title: 'Building report',
          message: msg.message || `Stage: ${msg.stage || 'working'}`,
          busy: true,
        });
      }
    }
  } catch (err) {
    setReportProgress({
      title: 'Report failed',
      message: 'Connection lost while the report was building (often OOM or tunnel timeout).',
      code: 'network',
      err: true,
    });
    setInlineStatus(status, 'Failed to build report', 'err');
    return;
  }

  if (!sawDone) {
    setReportProgress({
      title: 'Report failed',
      message: 'The server stopped before sending a finished report.',
      code: 'stream_error',
      err: true,
    });
    setInlineStatus(status, 'Failed to build report', 'err');
  }
}

if (REPORT_RECORDINGS && REPORT_RECORDINGS.length) {
  loadDashboardReport(REPORT_RECORDINGS);
}

