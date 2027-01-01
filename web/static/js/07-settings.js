/* noiserisk web UI — Shutdown, CLAP prompts/triggers and DASM settings.
 * Classic script; files load in numeric order and share globals.
 */
// ── Shutdown ──────────────────────────────────────────────────────
const shutdownBtn = document.getElementById('shutdown-btn');
const shutdownOverlay = document.getElementById('shutdown-overlay');
const shutdownTitle = document.getElementById('shutdown-title');
const shutdownMessage = document.getElementById('shutdown-message');
const shutdownLoader = document.getElementById('shutdown-loader');
const shutdownSafe = document.getElementById('shutdown-safe');
const shutdownHost = document.getElementById('shutdown-host');

// The "switched off" page (?shutdown=1, see probePi) opens the sensor again when it is back. Drop the
// marker then, or a later WiFi problem would also say "switched off" in this tab.
{
  const url = new URL(window.location.href);
  if (url.searchParams.has('shutdown')) {
    url.searchParams.delete('shutdown');
    window.history.replaceState(window.history.state, '', url);
  }
}

let shutdownProbeTimer = null;
let shutdownFinished = false;

/* Is the Pi still there? 'up', 'gone', or 'offline-page' when it is gone and this address has
 * blissplot's own offline page (the sensor-page Worker in noiserisk-map, which marks its answers).
 * Through the Cloudflare tunnel there is always an answer: 52x/530 means Cloudflare can't reach the
 * Pi; 502-504 that only the web page has stopped, so the Pi is still shutting down. */
async function probePi() {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 2500);
  try {
    const r = await fetch('/login', {
      credentials: 'same-origin',
      cache: 'no-store',
      signal: ctrl.signal,
    });
    if (r.status < 520) return 'up';
    return r.headers.get('X-Blissplot-Offline-Page') ? 'offline-page' : 'gone';
  } catch {
    return 'gone';
  } finally {
    clearTimeout(timer);
  }
}

function clearShutdownWatchers() {
  if (shutdownProbeTimer) {
    clearInterval(shutdownProbeTimer);
    shutdownProbeTimer = null;
  }
}

function markShutdownSafe() {
  if (shutdownFinished) return;
  shutdownFinished = true;
  shutdownTitle.textContent = 'Pi is offline';
  shutdownMessage.textContent =
    'This page can no longer reach the Pi — power off has completed.';
  if (shutdownLoader) shutdownLoader.hidden = true;
  shutdownSafe.hidden = false;
  shutdownOverlay.setAttribute('aria-busy', 'false');
}

function showShutdownOverlay(data) {
  shutdownFinished = false;
  clearShutdownWatchers();
  shutdownOverlay.classList.add('active');
  shutdownBtn.disabled = true;
  shutdownBtn.classList.add('btn-disabled');
  shutdownHost.textContent = data.hostname ? `Device: ${data.hostname}` : '';

  if (data.stopped_recording) {
    shutdownMessage.textContent =
      'Recording stopped. Powering off now — keep this page open until the Pi goes offline.';
  } else {
    shutdownMessage.textContent =
      'Powering off now — keep this page open until the Pi goes offline.';
  }

  let failStreak = 0;
  const FAIL_NEEDED = 2;
  const startedAt = Date.now();
  const giveUpMs = 120 * 1000;
  if (shutdownLoader) shutdownLoader.hidden = false;
  shutdownSafe.hidden = true;
  shutdownTitle.textContent = 'Shutting down…';
  shutdownOverlay.setAttribute('aria-busy', 'true');

  let probing = false;
  const poll = async () => {
    if (probing) return;
    probing = true;
    const state = await probePi();
    probing = false;
    if (!shutdownProbeTimer) return;
    const timeUp = Date.now() - startedAt >= giveUpMs;
    if (state === 'up') {
      failStreak = 0;
      if (timeUp) {
        clearShutdownWatchers();
        if (shutdownFinished) return;
        shutdownTitle.textContent = 'Still reachable';
        shutdownMessage.textContent =
          'The Pi is still responding. Power off may have failed — check sudoers setup, or watch the activity LED before unplugging.';
        if (shutdownLoader) shutdownLoader.hidden = true;
        shutdownOverlay.setAttribute('aria-busy', 'false');
        shutdownFinished = true;
      }
      return;
    }
    failStreak += 1;
    if (failStreak < FAIL_NEEDED) return;
    if (state === 'offline-page') {
      clearShutdownWatchers();
      window.location.replace('/data?shutdown=1');
      return;
    }
    // Keep asking for a while: the offline page can come after a few requests without an answer.
    markShutdownSafe();
    if (timeUp) clearShutdownWatchers();
  };

  // First probe after a short delay so the shutdown response is not raced.
  shutdownProbeTimer = setInterval(poll, 1500);
  setTimeout(poll, 800);
}

shutdownBtn.addEventListener('click', async () => {
  if (guardViewerAction()) return;
  const ok = window.confirm(
    'Shut down this Raspberry Pi?\n\n' +
    'Any active recording will be stopped. ' +
    'Keep this page open until you are told it is safe to unplug power.'
  );
  if (!ok) return;

  shutdownBtn.disabled = true;
  shutdownBtn.textContent = 'Shutting down…';

  try {
    const r = await fetch('/api/shutdown', {
      method: 'POST',
      credentials: 'same-origin',
    });
    const data = await r.json();
    if (!r.ok || !data.ok) {
      throw new Error(data.error || 'Shutdown failed');
    }
    showShutdownOverlay(data);
  } catch (err) {
    shutdownBtn.disabled = false;
    shutdownBtn.textContent = '⏻ Shut down';
    alert(
      'Could not start shutdown. On the Pi, run once:\n\n' +
      'sudo bash web/setup-shutdown-sudoers.sh'
    );
  }
});

// ── Prompts tab ───────────────────────────────────────────────────
const promptsTbody = document.getElementById('prompts-tbody');
const promptsStatus = document.getElementById('prompts-status');
const promptsSyncBadge = document.getElementById('prompts-sync-badge');
const promptsOnnxBadge = document.getElementById('prompts-onnx-badge');
const promptsSyncDetail = document.getElementById('prompts-sync-detail');

function renderSync(sync, onnx) {
  if (!sync) {
    promptsSyncBadge.className = 'badge idle';
    promptsSyncBadge.innerHTML = '<span class="dot"></span>Unknown';
    promptsSyncDetail.textContent = '';
  } else {
    const inSync = !!sync.in_sync;
    promptsSyncBadge.className = 'badge ' + (inSync ? 'ok' : 'warn');
    promptsSyncBadge.innerHTML =
      '<span class="dot"></span>' + (inSync ? 'Embeddings in sync' : 'Embeddings out of sync');
    let detail =
      `${sync.prompt_count || 0} prompts · ${sync.embedding_count || 0} embeddings` +
      (sync.prompts_hash ? ` · hash ${sync.prompts_hash}` : '');
    if (sync.compat_error) detail += ` · ${sync.compat_error}`;
    promptsSyncDetail.textContent = detail;
  }
  if (promptsOnnxBadge) {
    if (!onnx) {
      promptsOnnxBadge.className = 'badge idle';
      promptsOnnxBadge.innerHTML = '<span class="dot"></span>ONNX unknown';
    } else if (onnx.ready) {
      promptsOnnxBadge.className = 'badge ok';
      promptsOnnxBadge.innerHTML = '<span class="dot"></span>ONNX ready';
      promptsOnnxBadge.title = onnx.model_version
        ? `${onnx.model_name} · ${onnx.model_version}`
        : (onnx.model_name || 'ONNX');
    } else {
      promptsOnnxBadge.className = 'badge warn';
      promptsOnnxBadge.innerHTML = '<span class="dot"></span>ONNX missing';
      promptsOnnxBadge.title = onnx.hint || (onnx.missing || []).join(', ');
    }
  }
}

function addPromptRow(label = '', prompt = '') {
  const tr = document.createElement('tr');
  tr.innerHTML =
    '<td class="col-label"><input type="text" class="prompt-label" placeholder="label"></td>' +
    '<td><textarea class="prompt-text" rows="2" placeholder="text prompt"></textarea></td>' +
    '<td class="col-actions"><button type="button" class="btn-danger-sm prompt-del">Delete</button></td>';
  tr.querySelector('.prompt-label').value = label;
  tr.querySelector('.prompt-text').value = prompt;
  tr.querySelector('.prompt-del').addEventListener('click', () => {
    if (guardViewerAction()) return;
    tr.remove();
  });
  promptsTbody.appendChild(tr);
  if (IS_VIEWER) {
    tr.querySelectorAll('input, textarea, button').forEach((el) => {
      lockForViewer(el, { block: el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' });
    });
  }
}

function collectPrompts() {
  const rows = [];
  promptsTbody.querySelectorAll('tr').forEach((tr) => {
    const label = tr.querySelector('.prompt-label').value.trim();
    const prompt = tr.querySelector('.prompt-text').value.trim();
    if (label || prompt) rows.push({ label, prompt });
  });
  return rows;
}

async function loadPrompts() {
  setInlineStatus(promptsStatus, 'Loading…');
  const { ok, data } = await apiFetch('/api/clap/prompts');
  if (!ok || !data || !data.ok) {
    setInlineStatus(promptsStatus, (data && data.error) || 'Failed to load prompts', 'err');
    return;
  }
  promptsTbody.innerHTML = '';
  (data.prompts || []).forEach((p) => addPromptRow(p.label, p.prompt));
  if (!promptsTbody.children.length) addPromptRow();
  renderSync(data.sync, data.onnx);
  setInlineStatus(promptsStatus, '');
  promptsLoaded = true;
  applyViewerLocks();
}

document.getElementById('prompts-add-btn').addEventListener('click', () => {
  if (guardViewerAction()) return;
  addPromptRow();
});

async function savePromptsToServer(prompts, statusMsg) {
  if (IS_VIEWER) return false;
  setInlineStatus(promptsStatus, 'Saving…');
  const { ok, data } = await apiFetch('/api/clap/prompts', {
    method: 'PUT',
    body: JSON.stringify({ prompts }),
  });
  if (!ok || !data || !data.ok) {
    const msg = (data && data.error) || 'Save failed';
    setInlineStatus(promptsStatus, msg, 'err');
    alert(msg);
    return false;
  }
  setInlineStatus(
    promptsStatus,
    statusMsg || `Saved ${data.count} prompt(s). Rebuild embeddings if needed.`,
    'ok'
  );
  await loadPrompts();
  return true;
}

document.getElementById('prompts-save-btn').addEventListener('click', async () => {
  if (guardViewerAction()) return;
  await savePromptsToServer(collectPrompts());
});

document.getElementById('prompts-export-btn').addEventListener('click', () => {
  const prompts = collectPrompts();
  downloadJson('clap_prompts.json', { prompts });
  setInlineStatus(promptsStatus, `Exported ${prompts.length} prompt(s).`, 'ok');
});

document.getElementById('prompts-import-btn').addEventListener('click', () => {
  if (guardViewerAction()) return;
  document.getElementById('prompts-import-file').click();
});

document.getElementById('prompts-import-file').addEventListener('change', async (ev) => {
  if (guardViewerAction()) return;
  const input = ev.target;
  const file = input.files && input.files[0];
  input.value = '';
  if (!file) return;
  try {
    const raw = await readJsonFile(file);
    const prompts = normalizePromptsPayload(raw);
    if (!confirm(`Replace prompts with ${prompts.length} from "${file.name}" and save to this Pi?`)) {
      return;
    }
    promptsTbody.innerHTML = '';
    prompts.forEach((p) => addPromptRow(p.label, p.prompt));
    await savePromptsToServer(
      prompts,
      `Imported and saved ${prompts.length} prompt(s). Rebuild embeddings before enabling CLAP.`
    );
  } catch (err) {
    const msg = err && err.message ? err.message : 'Import failed';
    setInlineStatus(promptsStatus, msg, 'err');
    alert(msg);
  }
});

document.getElementById('prompts-rebuild-btn').addEventListener('click', async () => {
  if (guardViewerAction()) return;
  setInlineStatus(promptsStatus, 'Rebuilding embeddings…');
  const { ok, data } = await apiFetch('/api/clap/embeddings/rebuild', { method: 'POST' });
  if (!ok || !data || data.ok === false) {
    const msg = (data && data.error) || 'Rebuild failed';
    setInlineStatus(promptsStatus, msg, 'err');
    alert(msg);
    return;
  }
  setInlineStatus(promptsStatus, 'Embeddings rebuilt successfully.', 'ok');
  await loadPrompts();
});

// ── DASM settings ─────────────────────────────────────────────────
const dasmPromptsTbody = document.getElementById('dasm-prompts-tbody');
const dasmPromptsStatus = document.getElementById('dasm-prompts-status');
const dasmPromptsSyncBadge = document.getElementById('dasm-prompts-sync-badge');
const dasmPromptsOnnxBadge = document.getElementById('dasm-prompts-onnx-badge');
const dasmPromptsSyncDetail = document.getElementById('dasm-prompts-sync-detail');
const dasmWindowStatus = document.getElementById('dasm-window-status');
const DASM_OPEN_VOCAB_SLOTS_DEFAULT = 16;
let dasmOpenVocabSlots = DASM_OPEN_VOCAB_SLOTS_DEFAULT;
let dasmSettingsLoaded = false;

function renderDasmSync(sync, onnx) {
  if (!dasmPromptsSyncBadge) return;
  if (!sync) {
    dasmPromptsSyncBadge.className = 'badge idle';
    dasmPromptsSyncBadge.innerHTML = '<span class="dot"></span>Unknown';
    if (dasmPromptsSyncDetail) dasmPromptsSyncDetail.textContent = '';
  } else {
    const inSync = !!sync.in_sync;
    const slots = Number(sync.open_vocab_slots) || dasmOpenVocabSlots;
    dasmPromptsSyncBadge.className = 'badge ' + (inSync ? 'ok' : 'warn');
    dasmPromptsSyncBadge.innerHTML =
      '<span class="dot"></span>' + (inSync ? 'Embeddings in sync' : 'Bake on PC, then pull');
    let detail =
      `${sync.prompt_count || 0} / ${slots} prompts · ${sync.embedding_count || 0} embeddings` +
      (sync.prompts_hash ? ` · hash ${sync.prompts_hash}` : '');
    if (sync.compat_error) detail += ` · ${sync.compat_error}`;
    if (dasmPromptsSyncDetail) dasmPromptsSyncDetail.textContent = detail;
  }
  if (dasmPromptsOnnxBadge) {
    if (!onnx) {
      dasmPromptsOnnxBadge.className = 'badge idle';
      dasmPromptsOnnxBadge.innerHTML = '<span class="dot"></span>ONNX unknown';
    } else if (onnx.ready) {
      dasmPromptsOnnxBadge.className = 'badge ok';
      dasmPromptsOnnxBadge.innerHTML = '<span class="dot"></span>ONNX ready';
      dasmPromptsOnnxBadge.title = onnx.model_version
        ? `${onnx.model_name} · ${onnx.model_version}`
        : (onnx.model_name || 'ONNX');
    } else {
      dasmPromptsOnnxBadge.className = 'badge warn';
      dasmPromptsOnnxBadge.innerHTML = '<span class="dot"></span>ONNX missing';
      dasmPromptsOnnxBadge.title = onnx.hint || (onnx.missing || []).join(', ');
    }
  }
}

function addDasmPromptRow(label = '', prompt = '') {
  if (!dasmPromptsTbody) return;
  const tr = document.createElement('tr');
  tr.innerHTML =
    '<td class="col-label"><input type="text" class="prompt-label" placeholder="label"></td>' +
    '<td><textarea class="prompt-text" rows="2" placeholder="text prompt"></textarea></td>' +
    '<td class="col-actions"><button type="button" class="btn-danger-sm prompt-del">Delete</button></td>';
  tr.querySelector('.prompt-label').value = label;
  tr.querySelector('.prompt-text').value = prompt;
  tr.querySelector('.prompt-del').addEventListener('click', () => {
    if (guardViewerAction()) return;
    tr.remove();
  });
  dasmPromptsTbody.appendChild(tr);
  if (IS_VIEWER) {
    tr.querySelectorAll('input, textarea, button').forEach((el) => {
      lockForViewer(el, { block: el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' });
    });
  }
}

function collectDasmPrompts() {
  const rows = [];
  if (!dasmPromptsTbody) return rows;
  dasmPromptsTbody.querySelectorAll('tr').forEach((tr) => {
    const label = tr.querySelector('.prompt-label').value.trim();
    const prompt = tr.querySelector('.prompt-text').value.trim();
    if (label || prompt) rows.push({ label, prompt });
  });
  return rows;
}

async function loadDasmPrompts() {
  if (!dasmPromptsTbody) return;
  setInlineStatus(dasmPromptsStatus, 'Loading…');
  const { ok, data } = await apiFetch('/api/dasm/prompts');
  if (!ok || !data || !data.ok) {
    setInlineStatus(dasmPromptsStatus, (data && data.error) || 'Failed to load DASM prompts', 'err');
    return;
  }
  const slots = Number(data.open_vocab_slots);
  dasmOpenVocabSlots = Number.isFinite(slots) && slots > 0
    ? slots
    : DASM_OPEN_VOCAB_SLOTS_DEFAULT;
  dasmPromptsTbody.innerHTML = '';
  (data.prompts || []).forEach((p) => addDasmPromptRow(p.label, p.prompt));
  if (!dasmPromptsTbody.children.length) addDasmPromptRow();
  renderDasmSync(data.sync, data.onnx);
  setInlineStatus(dasmPromptsStatus, '');
  applyViewerLocks();
}

async function loadDasmWindow() {
  const { ok, data } = await apiFetch('/api/dasm/window');
  if (!ok || !data || !data.ok) {
    setInlineStatus(dasmWindowStatus, (data && data.error) || 'Failed to load window', 'err');
    return;
  }
  const pre = document.getElementById('dasm-pre-roll');
  const post = document.getElementById('dasm-post-roll');
  const thr = document.getElementById('dasm-frame-thr');
  const minSpan = document.getElementById('dasm-min-span');
  if (pre) pre.value = data.pre_roll_s ?? 5;
  if (post) post.value = data.post_roll_s ?? 5;
  if (thr) thr.value = data.frame_threshold ?? 0.35;
  if (minSpan) minSpan.value = data.min_span_s ?? 0.15;
  setInlineStatus(dasmWindowStatus, '');
}

async function loadDasmSettings() {
  await Promise.all([loadDasmPrompts(), loadDasmWindow()]);
  dasmSettingsLoaded = true;
}

async function saveDasmPromptsToServer(prompts, statusMsg) {
  if (IS_VIEWER) return false;
  if (prompts.length > dasmOpenVocabSlots) {
    const msg =
      `DASM allows at most ${dasmOpenVocabSlots} prompts (ONNX pad budget); got ${prompts.length}.`;
    setInlineStatus(dasmPromptsStatus, msg, 'err');
    alert(msg);
    return false;
  }
  setInlineStatus(dasmPromptsStatus, 'Saving…');
  const { ok, data } = await apiFetch('/api/dasm/prompts', {
    method: 'PUT',
    body: JSON.stringify({ prompts }),
  });
  if (!ok || !data || !data.ok) {
    const msg = (data && data.error) || 'Save failed';
    setInlineStatus(dasmPromptsStatus, msg, 'err');
    alert(msg);
    return false;
  }
  setInlineStatus(
    dasmPromptsStatus,
    statusMsg ||
      `Saved ${data.count} prompt(s). On a PC: bake_dasm_embeddings.py → commit npz → pull on Pi.`,
    'ok'
  );
  await loadDasmPrompts();
  return true;
}

const dasmPromptsAddBtn = document.getElementById('dasm-prompts-add-btn');
if (dasmPromptsAddBtn) {
  dasmPromptsAddBtn.addEventListener('click', () => {
    if (guardViewerAction()) return;
    const n = dasmPromptsTbody ? dasmPromptsTbody.querySelectorAll('tr').length : 0;
    if (n >= dasmOpenVocabSlots) {
      const msg = `DASM allows at most ${dasmOpenVocabSlots} prompt rows.`;
      setInlineStatus(dasmPromptsStatus, msg, 'err');
      alert(msg);
      return;
    }
    addDasmPromptRow();
  });
}

const dasmPromptsSaveBtn = document.getElementById('dasm-prompts-save-btn');
if (dasmPromptsSaveBtn) {
  dasmPromptsSaveBtn.addEventListener('click', async () => {
    if (guardViewerAction()) return;
    await saveDasmPromptsToServer(collectDasmPrompts());
  });
}

const dasmPromptsExportBtn = document.getElementById('dasm-prompts-export-btn');
if (dasmPromptsExportBtn) {
  dasmPromptsExportBtn.addEventListener('click', () => {
    const prompts = collectDasmPrompts();
    downloadJson('dasm_prompts.json', { prompts });
    setInlineStatus(dasmPromptsStatus, `Exported ${prompts.length} prompt(s).`, 'ok');
  });
}

const dasmPromptsImportBtn = document.getElementById('dasm-prompts-import-btn');
const dasmPromptsImportFile = document.getElementById('dasm-prompts-import-file');
if (dasmPromptsImportBtn && dasmPromptsImportFile) {
  dasmPromptsImportBtn.addEventListener('click', () => {
    if (guardViewerAction()) return;
    dasmPromptsImportFile.click();
  });
  dasmPromptsImportFile.addEventListener('change', async (ev) => {
    if (guardViewerAction()) return;
    const input = ev.target;
    const file = input.files && input.files[0];
    input.value = '';
    if (!file) return;
    try {
      const raw = await readJsonFile(file);
      const prompts = normalizePromptsPayload(raw);
      if (!confirm(`Replace DASM prompts with ${prompts.length} from "${file.name}" and save?`)) {
        return;
      }
      dasmPromptsTbody.innerHTML = '';
      prompts.forEach((p) => addDasmPromptRow(p.label, p.prompt));
      await saveDasmPromptsToServer(
        prompts,
        `Imported and saved ${prompts.length} prompt(s). Bake on PC, commit npz, pull on Pi.`
      );
    } catch (err) {
      const msg = err && err.message ? err.message : 'Import failed';
      setInlineStatus(dasmPromptsStatus, msg, 'err');
      alert(msg);
    }
  });
}

const dasmWindowSaveBtn = document.getElementById('dasm-window-save-btn');
if (dasmWindowSaveBtn) {
  dasmWindowSaveBtn.addEventListener('click', async () => {
    if (guardViewerAction()) return;
    setInlineStatus(dasmWindowStatus, 'Saving…');
    const body = {
      pre_roll_s: parseFloat(document.getElementById('dasm-pre-roll').value) || 5,
      post_roll_s: parseFloat(document.getElementById('dasm-post-roll').value) || 5,
      frame_threshold: parseFloat(document.getElementById('dasm-frame-thr').value) || 0.35,
      min_span_s: parseFloat(document.getElementById('dasm-min-span').value) || 0.15,
    };
    const { ok, data } = await apiFetch('/api/dasm/window', {
      method: 'PUT',
      body: JSON.stringify(body),
    });
    if (!ok || !data || !data.ok) {
      const msg = (data && data.error) || 'Save failed';
      setInlineStatus(dasmWindowStatus, msg, 'err');
      alert(msg);
      return;
    }
    setInlineStatus(dasmWindowStatus, 'Window settings saved.', 'ok');
  });
}

// ── Triggers tab ──────────────────────────────────────────────────
const themesContainer = document.getElementById('themes-container');
const triggersStatus = document.getElementById('triggers-status');
const trigSearch = document.getElementById('trig-search');
let catalogLabels = [];
let triggerSet = new Set();
let ambiguousSet = new Set();
let lastTriggerMeta = {
  lookback_seconds: 4,
  pre_onset_pad_ms: 150,
  end_settle_chunks: 2,
  max_event_seconds: 5,
  onset_dba_margin_db: 3,
  peak_decay_db: 5,
};

function radioNameFor(label) {
  return 'trig-mode-' + encodeURIComponent(label).replace(/%/g, '_');
}

function currentMode(label) {
  if (triggerSet.has(label)) return 'trigger';
  if (ambiguousSet.has(label)) return 'ambiguous';
  return 'off';
}

function setMode(label, mode, rowEl) {
  if (IS_VIEWER) return;
  triggerSet.delete(label);
  ambiguousSet.delete(label);
  if (mode === 'trigger') triggerSet.add(label);
  else if (mode === 'ambiguous') ambiguousSet.add(label);
  const row = rowEl || themesContainer.querySelector(`.label-row[data-label="${CSS.escape(label)}"]`);
  if (!row) return;
  const input = row.querySelector(`input[type="radio"][value="${mode}"]`);
  if (input) input.checked = true;
}

function applyModeToTheme(theme, mode) {
  themesContainer.querySelectorAll('.label-row').forEach((row) => {
    if (row.dataset.theme !== theme) return;
    setMode(row.dataset.label, mode, row);
  });
}

function filterLabels() {
  const q = (trigSearch.value || '').trim().toLowerCase();
  themesContainer.querySelectorAll('.label-row').forEach((row) => {
    const name = (row.dataset.label || '').toLowerCase();
    row.classList.toggle('hidden', q !== '' && !name.includes(q));
  });
  themesContainer.querySelectorAll('.theme-block').forEach((block) => {
    const visible = block.querySelectorAll('.label-row:not(.hidden)').length;
    block.style.display = visible ? '' : 'none';
    if (q && visible) block.classList.add('open');
  });
}

function renderCatalog(themes, labels) {
  catalogLabels = labels || [];
  themesContainer.innerHTML = '';
  if (!themes || !themes.length) {
    themesContainer.innerHTML = '<div class="empty">No catalog themes. Click Refresh catalog.</div>';
    return;
  }
  const byTheme = {};
  catalogLabels.forEach((item) => {
    const t = item.theme || 'Other';
    if (!byTheme[t]) byTheme[t] = [];
    byTheme[t].push(item);
  });
  themes.forEach((theme) => {
    const items = byTheme[theme] || [];
    if (!items.length) return;
    const block = document.createElement('div');
    block.className = 'theme-block';
    block.dataset.theme = theme;

    const head = document.createElement('div');
    head.className = 'theme-head';
    const titleWrap = document.createElement('div');
    const chevron = document.createElement('span');
    chevron.className = 'theme-chevron';
    chevron.textContent = '▶';
    const title = document.createElement('span');
    title.className = 'theme-title';
    title.textContent = theme;
    const count = document.createElement('span');
    count.className = 'theme-count';
    count.textContent = `(${items.length})`;
    titleWrap.appendChild(chevron);
    titleWrap.appendChild(title);
    titleWrap.appendChild(count);

    const actions = document.createElement('div');
    actions.className = 'theme-actions';
    [['trigger', 'All trigger'], ['ambiguous', 'All ambiguous'], ['off', 'Clear']].forEach(([action, text]) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = text;
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        applyModeToTheme(theme, action);
      });
      actions.appendChild(b);
    });
    head.appendChild(titleWrap);
    head.appendChild(actions);
    head.addEventListener('click', (e) => {
      if (e.target.closest('.theme-actions')) return;
      block.classList.toggle('open');
    });
    block.appendChild(head);

    const body = document.createElement('div');
    body.className = 'theme-body';
    items.forEach((item) => {
      const label = item.display_name;
      const row = document.createElement('div');
      row.className = 'label-row';
      row.dataset.label = label;
      row.dataset.theme = theme;
      const nameEl = document.createElement('div');
      nameEl.className = 'label-name';
      nameEl.textContent = label;
      const radios = document.createElement('div');
      radios.className = 'radio-group';
      const rname = radioNameFor(label);
      const mode = currentMode(label);
      [['off', 'Off'], ['trigger', 'Trigger'], ['ambiguous', 'Ambiguous']].forEach(([val, text]) => {
        const lab = document.createElement('label');
        const inp = document.createElement('input');
        inp.type = 'radio';
        inp.name = rname;
        inp.value = val;
        inp.checked = mode === val;
        inp.addEventListener('change', () => {
          if (inp.checked) setMode(label, val, row);
        });
        lab.appendChild(inp);
        lab.appendChild(document.createTextNode(' ' + text));
        radios.appendChild(lab);
      });
      row.appendChild(nameEl);
      row.appendChild(radios);
      body.appendChild(row);
    });
    block.appendChild(body);
    themesContainer.appendChild(block);
  });
  filterLabels();
  if (IS_VIEWER) {
    themesContainer.querySelectorAll('input[type="radio"], .theme-actions button').forEach((el) => {
      lockForViewer(el);
    });
  }
}

async function loadCatalogAndApply() {
  const cat = await apiFetch('/api/clap/yamnet-catalog');
  if (!cat.ok || !cat.data || !cat.data.ok) {
    themesContainer.innerHTML =
      `<div class="empty">${(cat.data && cat.data.error) || 'Catalog missing. Click Refresh catalog.'}</div>`;
    return false;
  }
  renderCatalog(cat.data.themes, cat.data.labels);
  return true;
}

async function loadTriggerConfig() {
  const { ok, data } = await apiFetch('/api/clap/triggers');
  if (!ok || !data || !data.ok) {
    setInlineStatus(triggersStatus, (data && data.error) || 'Failed to load triggers', 'err');
    return false;
  }
  document.getElementById('trig-cooldown').value = data.cooldown_seconds ?? 5;
  document.getElementById('trig-dba').value = data.dba_threshold ?? 55;
  document.getElementById('trig-lookback').value = data.lookback_seconds ?? 4;
  document.getElementById('trig-pad').value = data.pre_onset_pad_ms ?? 150;
  document.getElementById('trig-settle').value = data.end_settle_chunks ?? 2;
  document.getElementById('trig-max-event').value = data.max_event_seconds ?? 5;
  document.getElementById('trig-onset-margin').value = data.onset_dba_margin_db ?? 3;
  document.getElementById('trig-peak-decay').value = data.peak_decay_db ?? 5;
  lastTriggerMeta = {
    lookback_seconds: data.lookback_seconds ?? 4,
    pre_onset_pad_ms: data.pre_onset_pad_ms ?? 150,
    end_settle_chunks: data.end_settle_chunks ?? 2,
    max_event_seconds: data.max_event_seconds ?? 5,
    onset_dba_margin_db: data.onset_dba_margin_db ?? 3,
    peak_decay_db: data.peak_decay_db ?? 5,
  };
  triggerSet = new Set(data.trigger_labels || []);
  ambiguousSet = new Set(data.ambiguous_labels || []);
  // Re-apply radios if catalog already rendered
  themesContainer.querySelectorAll('.label-row').forEach((row) => {
    const label = row.dataset.label;
    const mode = currentMode(label);
    const name = radioNameFor(label);
    const inp = row.querySelector(`input[name="${name}"][value="${mode}"]`);
    if (inp) inp.checked = true;
  });
  return true;
}

function collectTriggersPayload() {
  const triggers = [];
  const ambiguous = [];
  themesContainer.querySelectorAll('.label-row').forEach((row) => {
    const label = row.dataset.label;
    const checked = row.querySelector('input[type="radio"]:checked');
    const mode = checked ? checked.value : 'off';
    if (mode === 'trigger') triggers.push(label);
    else if (mode === 'ambiguous') ambiguous.push(label);
  });
  return {
    cooldown_seconds: parseFloat(document.getElementById('trig-cooldown').value) || 0,
    dba_threshold: parseFloat(document.getElementById('trig-dba').value) || 0,
    lookback_seconds: parseFloat(document.getElementById('trig-lookback').value) || 4,
    pre_onset_pad_ms: parseFloat(document.getElementById('trig-pad').value) || 0,
    end_settle_chunks: parseInt(document.getElementById('trig-settle').value, 10) || 2,
    max_event_seconds: parseFloat(document.getElementById('trig-max-event').value) || 5,
    onset_dba_margin_db: parseFloat(document.getElementById('trig-onset-margin').value) || 0,
    peak_decay_db: parseFloat(document.getElementById('trig-peak-decay').value) || 0,
    trigger_labels: triggers,
    ambiguous_labels: ambiguous,
  };
}

function applyTriggersPayload(cfg) {
  document.getElementById('trig-cooldown').value = cfg.cooldown_seconds;
  document.getElementById('trig-dba').value = cfg.dba_threshold;
  document.getElementById('trig-lookback').value = cfg.lookback_seconds ?? 4;
  document.getElementById('trig-pad').value = cfg.pre_onset_pad_ms ?? 150;
  document.getElementById('trig-settle').value = cfg.end_settle_chunks ?? 2;
  document.getElementById('trig-max-event').value = cfg.max_event_seconds ?? 5;
  document.getElementById('trig-onset-margin').value = cfg.onset_dba_margin_db ?? 3;
  document.getElementById('trig-peak-decay').value = cfg.peak_decay_db ?? 5;
  lastTriggerMeta = {
    lookback_seconds: cfg.lookback_seconds ?? 4,
    pre_onset_pad_ms: cfg.pre_onset_pad_ms ?? 150,
    end_settle_chunks: cfg.end_settle_chunks ?? 2,
    max_event_seconds: cfg.max_event_seconds ?? 5,
    onset_dba_margin_db: cfg.onset_dba_margin_db ?? 3,
    peak_decay_db: cfg.peak_decay_db ?? 5,
  };
  triggerSet = new Set(cfg.trigger_labels || []);
  ambiguousSet = new Set(cfg.ambiguous_labels || []);
  themesContainer.querySelectorAll('.label-row').forEach((row) => {
    const label = row.dataset.label;
    const mode = currentMode(label);
    const name = radioNameFor(label);
    const inp = row.querySelector(`input[name="${name}"][value="${mode}"]`);
    if (inp) inp.checked = true;
  });
}

async function saveTriggersToServer(body, statusMsg) {
  if (IS_VIEWER) return false;
  setInlineStatus(triggersStatus, 'Saving…');
  const { ok, data } = await apiFetch('/api/clap/triggers', {
    method: 'PUT',
    body: JSON.stringify(body),
  });
  if (!ok || !data || !data.ok) {
    const msg = (data && data.error) || 'Save failed';
    setInlineStatus(triggersStatus, msg, 'err');
    alert(msg);
    return false;
  }
  triggerSet = new Set(body.trigger_labels || []);
  ambiguousSet = new Set(body.ambiguous_labels || []);
  lastTriggerMeta = {
    lookback_seconds: body.lookback_seconds ?? lastTriggerMeta.lookback_seconds,
    pre_onset_pad_ms: body.pre_onset_pad_ms ?? lastTriggerMeta.pre_onset_pad_ms,
    end_settle_chunks: body.end_settle_chunks ?? lastTriggerMeta.end_settle_chunks,
    max_event_seconds: body.max_event_seconds ?? lastTriggerMeta.max_event_seconds,
    onset_dba_margin_db: body.onset_dba_margin_db ?? lastTriggerMeta.onset_dba_margin_db,
    peak_decay_db: body.peak_decay_db ?? lastTriggerMeta.peak_decay_db,
  };
  setInlineStatus(
    triggersStatus,
    statusMsg ||
      `Saved (${(body.trigger_labels || []).length} trigger, ${(body.ambiguous_labels || []).length} ambiguous).`,
    'ok'
  );
  return true;
}

async function loadTriggersPanel() {
  setInlineStatus(triggersStatus, 'Loading…');
  await loadTriggerConfig();
  await loadCatalogAndApply();
  setInlineStatus(triggersStatus, '');
  triggersLoaded = true;
}

trigSearch.addEventListener('input', filterLabels);

document.getElementById('triggers-save-btn').addEventListener('click', async () => {
  if (guardViewerAction()) return;
  await saveTriggersToServer(collectTriggersPayload());
});

document.getElementById('triggers-export-btn').addEventListener('click', () => {
  const body = collectTriggersPayload();
  downloadJson('clap_triggers.json', body);
  setInlineStatus(
    triggersStatus,
    `Exported (${body.trigger_labels.length} trigger, ${body.ambiguous_labels.length} ambiguous).`,
    'ok'
  );
});

document.getElementById('triggers-import-btn').addEventListener('click', () => {
  if (guardViewerAction()) return;
  document.getElementById('triggers-import-file').click();
});

document.getElementById('triggers-import-file').addEventListener('change', async (ev) => {
  if (guardViewerAction()) return;
  const input = ev.target;
  const file = input.files && input.files[0];
  input.value = '';
  if (!file) return;
  try {
    const raw = await readJsonFile(file);
    const cfg = normalizeTriggersPayload(raw);
    if (!confirm(
      `Replace trigger settings with "${file.name}" ` +
      `(${cfg.trigger_labels.length} trigger, ${cfg.ambiguous_labels.length} ambiguous) and save?`
    )) {
      return;
    }
    if (!themesContainer.querySelector('.label-row')) {
      await loadCatalogAndApply();
    }
    applyTriggersPayload(cfg);
    await saveTriggersToServer(
      cfg,
      `Imported and saved (${cfg.trigger_labels.length} trigger, ${cfg.ambiguous_labels.length} ambiguous).`
    );
  } catch (err) {
    const msg = err && err.message ? err.message : 'Import failed';
    setInlineStatus(triggersStatus, msg, 'err');
    alert(msg);
  }
});

document.getElementById('catalog-refresh-btn').addEventListener('click', async () => {
  if (guardViewerAction()) return;
  setInlineStatus(triggersStatus, 'Syncing catalog…');
  const { ok, data } = await apiFetch('/api/clap/yamnet-catalog/sync', { method: 'POST' });
  if (!ok || !data || !data.ok) {
    const msg = (data && data.error) || 'Catalog sync failed';
    setInlineStatus(triggersStatus, msg, 'err');
    alert(msg);
    return;
  }
  setInlineStatus(
    triggersStatus,
    `Catalog refreshed (${data.label_count || 0} labels).`,
    'ok'
  );
  await loadCatalogAndApply();
});

// Prefetch prompts + triggers + DASM data on page load (silent)
loadPrompts().catch(() => {});
loadTriggersPanel().catch(() => {});
loadDasmSettings().catch(() => {});

const clapCaptureSaveBtn = document.getElementById('clap-capture-save-btn');
const clapCaptureStatus = document.getElementById('clap-capture-status');
if (clapCaptureSaveBtn) {
  clapCaptureSaveBtn.addEventListener('click', async () => {
    if (guardViewerAction()) return;
    const ok = await saveTriggersToServer(
      collectTriggersPayload(),
      'CLAP capture settings saved (shared trigger file).'
    );
    if (ok) {
      setInlineStatus(clapCaptureStatus, 'CLAP capture settings saved.', 'ok');
    } else {
      setInlineStatus(clapCaptureStatus, 'Save failed.', 'err');
    }
  });
}

const displayOffsetInput = document.getElementById('settings-display-db-offset');
const displayOffsetSave = document.getElementById('settings-display-offset-save');
const displayOffsetStatus = document.getElementById('settings-display-offset-status');
if (displayOffsetSave) {
  displayOffsetSave.addEventListener('click', async () => {
    if (guardViewerAction()) return;
    const raw = displayOffsetInput ? parseFloat(displayOffsetInput.value) : 0;
    if (!Number.isFinite(raw)) {
      setInlineStatus(displayOffsetStatus, 'Enter a number between -40 and 40.', 'err');
      return;
    }
    setInlineStatus(displayOffsetStatus, 'Saving…');
    displayOffsetSave.disabled = true;
    const { ok, data } = await apiFetch('/api/settings/display-db-offset', {
      method: 'PUT',
      body: JSON.stringify({ display_db_offset: raw }),
    });
    displayOffsetSave.disabled = IS_VIEWER;
    if (!ok || !data || !data.ok) {
      setInlineStatus(
        displayOffsetStatus,
        (data && (data.message || data.error)) || 'Could not save the calibration offset.',
        'err'
      );
      return;
    }
    if (displayOffsetInput) displayOffsetInput.value = String(data.display_db_offset);
    syncDisplayCalHint(data.display_db_offset);
    setInlineStatus(
      displayOffsetStatus,
      `Saved calibration offset ${formatDisplayCalHint(data.display_db_offset) || '0.0 dB (off)'}.`,
      'ok'
    );
  });
}
syncDisplayCalHint(displayDbOffset);
wireConfInputs();

const audioFormatSelect = document.getElementById('settings-audio-format');
const audioFormatSave = document.getElementById('settings-audio-format-save');
const audioFormatStatus = document.getElementById('settings-audio-format-status');
if (audioFormatSave) {
  audioFormatSave.addEventListener('click', async () => {
    if (guardViewerAction()) return;
    const fmt = audioFormatSelect ? String(audioFormatSelect.value || '').toLowerCase() : '';
    if (fmt !== 'flac' && fmt !== 'wav') {
      setInlineStatus(audioFormatStatus, 'Choose FLAC or WAV.', 'err');
      return;
    }
    setInlineStatus(audioFormatStatus, 'Saving…');
    audioFormatSave.disabled = true;
    const { ok, data } = await apiFetch('/api/settings/audio-format', {
      method: 'PUT',
      body: JSON.stringify({ audio_format: fmt }),
    });
    audioFormatSave.disabled = IS_VIEWER;
    if (!ok || !data || !data.ok) {
      setInlineStatus(
        audioFormatStatus,
        (data && (data.message || data.error)) || 'Could not save audio format.',
        'err'
      );
      return;
    }
    if (audioFormatSelect) audioFormatSelect.value = data.audio_format;
    syncStartSettingsFromForm();
    setInlineStatus(
      audioFormatStatus,
      `Saved audio format ${String(data.audio_format || '').toUpperCase()}.`,
      'ok'
    );
  });
}

