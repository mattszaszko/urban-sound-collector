/* noiserisk web UI — Settings -> System health, then page start-up.
 * Classic script; files load in numeric order and share globals.
 */
// ── Settings: Pi system health ────────────────────────────────────
function fmtUptime(totalSec) {
  const s = Math.max(0, Math.floor(Number(totalSec) || 0));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}

function setSysMeter(id, { level, valueText, fillPct, note }) {
  const card = document.getElementById(id);
  const val = document.getElementById(`${id}-val`);
  const fill = document.getElementById(`${id}-fill`);
  const noteEl = document.getElementById(`${id}-note`);
  if (!card) return;
  card.classList.remove('ok', 'warn', 'critical', 'unknown');
  card.classList.add(level || 'unknown');
  if (val) val.textContent = valueText || '—';
  if (fill) {
    const pct = Math.max(0, Math.min(100, Number(fillPct) || 0));
    fill.style.width = `${pct}%`;
  }
  if (noteEl) noteEl.textContent = note || '';
}

function throttleFlagLabel(key) {
  const map = {
    under_voltage: 'low voltage',
    freq_capped: 'CPU speed capped',
    throttled: 'throttled',
    soft_temp_limit: 'soft temperature limit',
  };
  return map[key] || key;
}

function renderSystemHealth(data) {
  if (!data || !data.ok) {
    setSysMeter('sys-cpu', { level: 'unknown', valueText: '—', fillPct: 0, note: 'Unavailable' });
    setSysMeter('sys-mem', { level: 'unknown', valueText: '—', fillPct: 0, note: 'Unavailable' });
    setSysMeter('sys-temp', { level: 'unknown', valueText: '—', fillPct: 0, note: 'Unavailable' });
    setSysMeter('sys-disk', { level: 'unknown', valueText: '—', fillPct: 0, note: 'Unavailable' });
    setSysMeter('sys-net', { level: 'unknown', valueText: '—', fillPct: 0, note: 'Unavailable' });
    return;
  }

  const cpuNoteParts = [];
  if (data.cpu_count) cpuNoteParts.push(`${data.cpu_count} cores`);
  if (data.load_1 != null) cpuNoteParts.push(`load ${data.load_1} / ${data.load_5} / ${data.load_15}`);
  setSysMeter('sys-cpu', {
    level: data.cpu_level || 'unknown',
    valueText: data.cpu_percent != null ? `${Number(data.cpu_percent).toFixed(0)}%` : '—',
    fillPct: data.cpu_percent,
    note: cpuNoteParts.join(' · ') || 'CPU use',
  });

  const memNote = (data.memory_used_label && data.memory_total_label)
    ? `${data.memory_used_label} of ${data.memory_total_label}`
      + (data.memory_available_label ? ` · ${data.memory_available_label} free` : '')
    : 'Memory use';
  setSysMeter('sys-mem', {
    level: data.memory_level || 'unknown',
    valueText: data.memory_percent != null ? `${Number(data.memory_percent).toFixed(0)}%` : '—',
    fillPct: data.memory_percent,
    note: memNote,
  });

  const tempC = data.temp_c;
  // Map 40–85°C onto the bar so “full” ≈ hard throttle zone.
  const tempFill = tempC == null ? 0 : Math.max(0, Math.min(100, ((tempC - 40) / 45) * 100));
  let tempNote = 'SoC temperature';
  if (tempC != null) {
    if (tempC >= 80) tempNote = 'Hot — Pi may slow itself to cool down';
    else if (tempC >= 70) tempNote = 'Warm — watch under sustained load';
    else tempNote = 'Normal operating range';
  } else {
    tempNote = 'Temperature not available on this device';
  }
  setSysMeter('sys-temp', {
    level: data.temp_level || 'unknown',
    valueText: tempC != null ? `${Number(tempC).toFixed(1)}°C` : '—',
    fillPct: tempFill,
    note: tempNote,
  });

  const disk = data.disk || {};
  const usedPct = (disk.ok && disk.total_bytes)
    ? Math.max(0, Math.min(100, 100 - Number(disk.free_pct || 0)))
    : null;
  setSysMeter('sys-disk', {
    level: disk.level || 'unknown',
    valueText: usedPct != null ? `${usedPct.toFixed(0)}%` : '—',
    fillPct: usedPct,
    note: disk.line || 'Recordings storage',
  });

  const net = data.network || {};
  setSysMeter('sys-net', {
    level: net.level || 'unknown',
    valueText: net.value_text || '—',
    fillPct: net.signal_pct,
    note: net.note || 'Wi‑Fi signal and internet reply time',
  });
  const flagsEl = document.getElementById('sys-health-flags');
  const throttle = data.throttle;
  if (flagsEl) {
    if (throttle && (throttle.active.length || throttle.historical.length)) {
      const bits = [];
      if (throttle.active.length) {
        bits.push(`Right now: ${throttle.active.map(throttleFlagLabel).join(', ')}`);
      }
      if (throttle.historical.length) {
        bits.push(`Since boot: ${throttle.historical.map(throttleFlagLabel).join(', ')}`);
      }
      flagsEl.hidden = false;
      flagsEl.className = `sys-health-flags ${throttle.level || 'warn'}`;
      flagsEl.textContent = bits.join(' · ');
    } else {
      flagsEl.hidden = true;
      flagsEl.textContent = '';
    }
  }

  const meta = document.getElementById('sys-health-meta');
  if (meta) {
    const parts = [];
    if (data.hostname) parts.push(data.hostname);
    if (data.uptime_s != null) parts.push(`up ${fmtUptime(data.uptime_s)}`);
    parts.push('refreshes every 3 s');
    meta.textContent = parts.join(' · ');
  }
  const sidebarUp = document.getElementById('sidebar-uptime');
  if (sidebarUp) {
    sidebarUp.textContent = data && data.uptime_s != null
      ? `up ${fmtUptime(data.uptime_s)}`
      : '—';
  }
}

async function pollSystemHealth() {
  const { ok, data } = await apiFetch('/api/system');
  if (!ok || !data) {
    renderSystemHealth(null);
    return;
  }
  renderSystemHealth(data);
}

function startSystemHealthPolling() {
  if (systemHealthTimer) return;
  pollSystemHealth();
  systemHealthTimer = setInterval(pollSystemHealth, 3000);
}

function stopSystemHealthPolling() {
  if (!systemHealthTimer) return;
  clearInterval(systemHealthTimer);
  systemHealthTimer = null;
}

if (document.getElementById('panel-settings-system')?.classList.contains('active')) {
  startSystemHealthPolling();
} else {
  // Sidebar uptime even when System Health is not open.
  (async () => {
    const { ok, data } = await apiFetch('/api/system');
    if (!ok || !data) return;
    const sidebarUp = document.getElementById('sidebar-uptime');
    if (sidebarUp && data.uptime_s != null) {
      sidebarUp.textContent = `up ${fmtUptime(data.uptime_s)}`;
    }
  })();
}
if (document.getElementById('panel-settings-ml')?.classList.contains('active')) {
  if (typeof loadPrompts === 'function') loadPrompts();
  if (typeof loadTriggersPanel === 'function') loadTriggersPanel();
  if (typeof loadDasmSettings === 'function') loadDasmSettings();
}
if (document.getElementById('panel-settings-labels')?.classList.contains('active')) {
  loadLabelsPage();
}

applyViewerLocks();
