/* noiserisk web UI — Settings -> Sound labels page.
 * Classic script; files load in numeric order and share globals.
 */
// ── Settings → Sound labels ───────────────────────────────────────
const labelsState = { data: null, local: { min_confidence: null, labels: {} }, dirty: false };

function labelsCategoryName(cat, data) {
  if (cat === 'ignore') return 'Ignore';
  if (data && cat === data.unidentified_category) return 'Unidentified (hidden)';
  return cat || '—';
}

function labelsEntry(label) {
  return labelsState.local.labels[label] || {};
}

function labelsSetEntry(label, patch) {
  const next = { ...labelsEntry(label), ...patch };
  Object.keys(next).forEach((k) => {
    if (next[k] === null || next[k] === '' || next[k] === undefined) delete next[k];
  });
  if (Object.keys(next).length) labelsState.local.labels[label] = next;
  else delete labelsState.local.labels[label];
  labelsMarkDirty();
}

function labelsMarkDirty(dirty = true) {
  labelsState.dirty = dirty;
  const btn = document.getElementById('labels-save-btn');
  if (btn) btn.disabled = !dirty || !(labelsState.data && labelsState.data.editable);
}

function labelsEffectiveCategory(row) {
  return labelsEntry(row.label).category || row.default_category;
}

function renderLabelsFilters() {
  const data = labelsState.data;
  const filter = document.getElementById('labels-filter');
  const bulkTheme = document.getElementById('labels-bulk-theme');
  const bulkCat = document.getElementById('labels-bulk-category');
  const prev = filter.value || 'seen';
  const cats = data.categories || [];
  filter.innerHTML = [
    ['seen', 'Seen in recordings'],
    ['all', 'All labels'],
    ['changed', 'Changed here'],
    ['unidentified', 'Unidentified (hidden)'],
    ['ignore', 'Ignored'],
    ...cats.map((c) => [`cat:${c}`, c]),
  ].map(([v, t]) => `<option value="${escapeHtml(v)}">${escapeHtml(t)}</option>`).join('');
  filter.value = prev;
  bulkTheme.innerHTML = (data.themes || [])
    .map((t) => `<option value="${escapeHtml(t)}">${escapeHtml(t)}</option>`).join('');
  bulkCat.innerHTML = [['', 'Default'], ...cats.map((c) => [c, c]), ['ignore', 'Ignore']]
    .map(([v, t]) => `<option value="${escapeHtml(v)}">${escapeHtml(t)}</option>`).join('');
}

function renderLabelsTable() {
  const data = labelsState.data;
  const tbody = document.getElementById('labels-tbody');
  if (!data || !tbody) return;
  const q = (document.getElementById('labels-search').value || '').trim().toLowerCase();
  const filter = document.getElementById('labels-filter').value || 'seen';
  const cats = data.categories || [];
  const rows = (data.labels || []).filter((r) => {
    if (q && !r.label.toLowerCase().includes(q) && !(r.theme || '').toLowerCase().includes(q)) return false;
    const eff = labelsEffectiveCategory(r);
    if (filter === 'seen') return r.seen > 0;
    if (filter === 'changed') return Boolean(labelsState.local.labels[r.label]);
    if (filter === 'unidentified') return eff === data.unidentified_category;
    if (filter === 'ignore') return eff === 'ignore';
    if (filter.startsWith('cat:')) return eff === filter.slice(4);
    return true;
  }).sort((a, b) => (b.seen - a.seen) || a.label.localeCompare(b.label));
  const disabled = data.editable ? '' : ' disabled';
  const globalConf = labelsState.local.min_confidence ?? data.default_min_confidence;
  tbody.innerHTML = rows.map((r) => {
    const entry = labelsEntry(r.label);
    const idx = data.labels.indexOf(r);
    const opts = [
      ['', `Default (${labelsCategoryName(r.default_category, data)})`],
      ...cats.map((c) => [c, c]),
      ['ignore', 'Ignore'],
    ].map(([v, t]) => `<option value="${escapeHtml(v)}"${(entry.category || '') === v ? ' selected' : ''}>${escapeHtml(t)}</option>`).join('');
    const conf = entry.min_confidence != null ? entry.min_confidence : '';
    const seen = r.seen
      ? `${r.seen.toLocaleString()}<div class="sub">${r.seen_passing.toLocaleString()} passed</div>`
      : '<span class="sub">—</span>';
    return `<tr class="${labelsState.local.labels[r.label] ? 'changed' : ''}">
      <td>${escapeHtml(r.label)}<div class="sub">${escapeHtml(r.theme || '')}</div></td>
      <td><select data-label-idx="${idx}" data-field="category"${disabled}>${opts}</select></td>
      <td><input type="number" min="0" max="1" step="0.05" data-label-idx="${idx}" data-field="min_confidence"
                 placeholder="${Number(globalConf).toFixed(2)}" value="${conf}"${disabled}></td>
      <td class="num">${seen}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="4" class="sub">No labels match.</td></tr>';
}

function renderLabelsStatus() {
  const data = labelsState.data;
  const el = document.getElementById('labels-status');
  if (!el || !data) return;
  const bf = data.backfill || {};
  const bits = [`Seen counts from ${data.recordings_summarized} recording${data.recordings_summarized === 1 ? '' : 's'}`];
  if (bf.running) bits.push(`counting older recordings… ${bf.done}/${bf.total}`);
  if (!data.editable) bits.push('read-only for viewers');
  bits.push('“passed” = readings at or above the label’s confidence threshold');
  el.textContent = bits.join(' · ');
  if (bf.running) {
    clearTimeout(labelsState.pollTimer);
    labelsState.pollTimer = setTimeout(() => loadLabelsPage({ keepEdits: true }), 4000);
  }
}

async function loadLabelsPage({ keepEdits = false } = {}) {
  try {
    const res = await fetch('/api/labels');
    const data = await res.json();
    if (!data.ok) throw new Error(data.error || 'load failed');
    labelsState.data = data;
    if (!keepEdits || !labelsState.dirty) {
      labelsState.local = {
        min_confidence: data.local.min_confidence ?? null,
        labels: JSON.parse(JSON.stringify(data.local.labels || {})),
      };
      labelsMarkDirty(false);
    }
    const g = document.getElementById('labels-global-conf');
    g.placeholder = Number(data.default_min_confidence).toFixed(2);
    g.value = labelsState.local.min_confidence ?? '';
    g.disabled = !data.editable;
    ['labels-bulk-apply', 'labels-import-btn', 'labels-reset-btn'].forEach((id) => {
      const b = document.getElementById(id);
      if (b) b.disabled = !data.editable;
    });
    renderLabelsFilters();
    renderLabelsTable();
    renderLabelsStatus();
  } catch (e) {
    const el = document.getElementById('labels-status');
    if (el) el.textContent = `Could not load labels: ${e.message}`;
  }
}

(function initLabelsPage() {
  const tbody = document.getElementById('labels-tbody');
  if (!tbody) return;
  tbody.addEventListener('change', (ev) => {
    const t = ev.target;
    const idx = Number(t.dataset.labelIdx);
    const row = labelsState.data && labelsState.data.labels[idx];
    if (!row) return;
    if (t.dataset.field === 'category') labelsSetEntry(row.label, { category: t.value || null });
    if (t.dataset.field === 'min_confidence') {
      const v = t.value === '' ? null : Math.max(0, Math.min(1, Number(t.value)));
      labelsSetEntry(row.label, { min_confidence: Number.isFinite(v) ? v : null });
    }
    const tr = t.closest('tr');
    if (tr) tr.classList.toggle('changed', Boolean(labelsState.local.labels[row.label]));
  });
  document.getElementById('labels-search').addEventListener('input', renderLabelsTable);
  document.getElementById('labels-filter').addEventListener('change', renderLabelsTable);
  document.getElementById('labels-global-conf').addEventListener('change', (ev) => {
    const v = ev.target.value === '' ? null : Math.max(0, Math.min(1, Number(ev.target.value)));
    labelsState.local.min_confidence = Number.isFinite(v) ? v : null;
    labelsMarkDirty();
    renderLabelsTable();
  });
  document.getElementById('labels-bulk-apply').addEventListener('click', () => {
    const theme = document.getElementById('labels-bulk-theme').value;
    const cat = document.getElementById('labels-bulk-category').value;
    (labelsState.data.labels || []).filter((r) => r.theme === theme)
      .forEach((r) => labelsSetEntry(r.label, { category: cat || null }));
    renderLabelsTable();
  });
  document.getElementById('labels-save-btn').addEventListener('click', async () => {
    const btn = document.getElementById('labels-save-btn');
    btn.disabled = true;
    try {
      const res = await fetch('/api/labels', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(labelsState.local),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
      labelsMarkDirty(false);
      await loadLabelsPage();
      document.getElementById('labels-status').textContent += ' · Saved. New reports use these settings.';
    } catch (e) {
      labelsMarkDirty(true);
      document.getElementById('labels-status').textContent = `Save failed: ${e.message}`;
    }
  });
  document.getElementById('labels-export-btn').addEventListener('click', () => {
    const blob = new Blob([JSON.stringify(labelsState.local, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'label_settings.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
  const fileInput = document.getElementById('labels-import-file');
  document.getElementById('labels-import-btn').addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', async () => {
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      labelsState.local = {
        min_confidence: parsed.min_confidence ?? null,
        labels: parsed.labels && typeof parsed.labels === 'object' ? parsed.labels : {},
      };
      labelsMarkDirty();
      document.getElementById('labels-global-conf').value = labelsState.local.min_confidence ?? '';
      renderLabelsTable();
      document.getElementById('labels-status').textContent = 'Imported — review, then Save changes.';
    } catch (e) {
      document.getElementById('labels-status').textContent = `Import failed: ${e.message}`;
    }
    fileInput.value = '';
  });
  document.getElementById('labels-reset-btn').addEventListener('click', () => {
    if (!window.confirm('Reset every label to the shipped defaults? This takes effect when you save.')) return;
    labelsState.local = { min_confidence: null, labels: {} };
    document.getElementById('labels-global-conf').value = '';
    labelsMarkDirty();
    renderLabelsTable();
  });
})();

