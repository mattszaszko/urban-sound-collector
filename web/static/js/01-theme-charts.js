/* noiserisk web UI — Color mode and shared chart/format helpers.
 * Classic script; files load in numeric order and share globals.
 */
// ── Color mode (light/dark) ───────────────────────────────────────
const COLOR_MODE_KEY = 'usc-color-mode';

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function currentColorMode() {
  return document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
}

function syncColorModeToggle() {
  const btn = document.getElementById('color-mode-toggle');
  if (!btn) return;
  const dark = currentColorMode() === 'dark';
  btn.setAttribute('aria-checked', dark ? 'true' : 'false');
  btn.title = dark ? 'Switch to light mode' : 'Switch to dark mode';
  const label = btn.querySelector('.color-mode-label');
  if (label) label.textContent = dark ? 'Light' : 'Dark';
}

function applyChartScaleColors(chart) {
  if (!chart || !chart.options || !chart.options.scales) return;
  const tick = cssVar('--chart-tick');
  const grid = cssVar('--chart-grid');
  Object.values(chart.options.scales).forEach((scale) => {
    if (!scale) return;
    if (scale.ticks) scale.ticks.color = tick;
    if (scale.grid) scale.grid.color = grid;
    if (scale.title) scale.title.color = tick;
  });
}

function applyLoudnessDatasetColors(chart) {
  if (!chart || !chart.data || !chart.data.datasets) return;
  const ds = chart.data.datasets;
  if (ds[0]) {
    // The data colour is the fallback when a segment has no centroid; segment.borderColor wins per edge.
    ds[0].borderColor = cssVar('--data');
    if (ds[0].backgroundColor) ds[0].backgroundColor = cssVar('--data-soft');
  }
  if (ds[1]) ds[1].borderColor = cssVar('--muted');
  if (ds[2]) {
    ds[2].backgroundColor = cssVar('--yam-point');
    ds[2].borderColor = cssVar('--yam-border');
    ds[2].pointLabelColor = cssVar('--yam-label');
  }
  if (ds[3]) {
    ds[3].backgroundColor = cssVar('--clap-point');
    ds[3].borderColor = cssVar('--clap-border');
    ds[3].pointLabelColor = cssVar('--clap-label');
  }
}

const SPECTRUM_COLORS = { dark: '#6366F1', mid: '#10B981', bright: '#EAB308' };
const SPECTRUM_LABELS = { dark: 'Dark', mid: 'Mid', bright: 'Bright' };

function _hexToRgb(hex) {
  const h = String(hex || '').replace('#', '');
  if (h.length !== 6) return null;
  return {
    r: parseInt(h.slice(0, 2), 16),
    g: parseInt(h.slice(2, 4), 16),
    b: parseInt(h.slice(4, 6), 16),
  };
}

function lerpColor(a, b, t) {
  const ca = _hexToRgb(a);
  const cb = _hexToRgb(b);
  if (!ca || !cb) return a;
  const u = Math.max(0, Math.min(1, Number(t) || 0));
  const r = Math.round(ca.r + (cb.r - ca.r) * u);
  const g = Math.round(ca.g + (cb.g - ca.g) * u);
  const bl = Math.round(ca.b + (cb.b - ca.b) * u);
  return `#${[r, g, bl].map((v) => v.toString(16).padStart(2, '0')).join('')}`;
}

function hzToColor(centroidHz) {
  const hz = Number(centroidHz);
  if (!Number.isFinite(hz) || hz <= 0) return cssVar('--data');
  const lo = Math.log10(80);
  const hi = Math.log10(8000);
  const t = Math.max(0, Math.min(1, (Math.log10(Math.max(hz, 1)) - lo) / (hi - lo)));
  if (t < 0.5) return lerpColor(SPECTRUM_COLORS.dark, SPECTRUM_COLORS.mid, t * 2);
  return lerpColor(SPECTRUM_COLORS.mid, SPECTRUM_COLORS.bright, (t - 0.5) * 2);
}

function dominantSpectrumBand(bands) {
  if (!bands || typeof bands !== 'object') return null;
  let best = null;
  let bestVal = -1;
  for (const key of ['dark', 'mid', 'bright']) {
    const v = Number(bands[key]);
    if (!Number.isFinite(v)) continue;
    if (v > bestVal) {
      bestVal = v;
      best = key;
    }
  }
  return best;
}

function spectrumSegmentBorderColor(ctx) {
  const p0 = ctx.p0 && ctx.p0.raw;
  const p1 = ctx.p1 && ctx.p1.raw;
  const hz = (p1 && p1.centroid_hz != null) ? p1.centroid_hz
    : (p0 && p0.centroid_hz != null) ? p0.centroid_hz : null;
  if (hz == null || !Number.isFinite(Number(hz))) return cssVar('--data');
  return hzToColor(hz);
}

function setSpectrumBarWidths(barEl, bands) {
  if (!barEl) return;
  const dark = Math.max(0, Number(bands && bands.dark) || 0);
  const mid = Math.max(0, Number(bands && bands.mid) || 0);
  const bright = Math.max(0, Number(bands && bands.bright) || 0);
  const total = dark + mid + bright;
  const darkEl = barEl.querySelector('.band-dark');
  const midEl = barEl.querySelector('.band-mid');
  const brightEl = barEl.querySelector('.band-bright');
  if (!total) {
    if (darkEl) darkEl.style.width = '0%';
    if (midEl) midEl.style.width = '0%';
    if (brightEl) brightEl.style.width = '0%';
    return;
  }
  if (darkEl) darkEl.style.width = `${(100 * dark / total).toFixed(1)}%`;
  if (midEl) midEl.style.width = `${(100 * mid / total).toFixed(1)}%`;
  if (brightEl) brightEl.style.width = `${(100 * bright / total).toFixed(1)}%`;
}

function updateSpectrumWidget(bands) {
  const valueEl = document.getElementById('stat-spectrum');
  const barEl = document.getElementById('stat-spectrum-bar');
  const dominant = dominantSpectrumBand(bands);
  if (valueEl) {
    valueEl.textContent = dominant ? SPECTRUM_LABELS[dominant].toUpperCase() : '—';
  }
  setSpectrumBarWidths(barEl, dominant ? bands : null);
}

function refreshChartsForColorMode() {
  if (loudnessChart) {
    applyLoudnessDatasetColors(loudnessChart);
    applyChartScaleColors(loudnessChart);
    loudnessChart.update('none');
  }
  if (overviewChart) {
    applyLoudnessDatasetColors(overviewChart);
    applyChartScaleColors(overviewChart);
    overviewChart.update('none');
  }
  if (reportHourlyChart) {
    applyReportHourlyDatasetColors(reportHourlyChart);
    applyChartScaleColors(reportHourlyChart);
    reportHourlyChart.update('none');
  }
  [reportBudgetHourlyChart]
    .filter(Boolean)
    .forEach((chart) => {
      applyBudgetDatasetColors(chart);
      applyChartScaleColors(chart);
      chart.update('none');
    });
  (reportDisturbanceCharts || []).forEach((chart) => {
    applyDisturbanceSnippetColors(chart);
    applyChartScaleColors(chart);
    chart.update('none');
  });
  if (reportZoneC && reportZoneC.time_budget) {
    renderBudgetLegend(reportZoneC.time_budget.categories || []);
  }
}

function applyReportHourlyDatasetColors(chart) {
  if (!chart || !chart.data || !chart.data.datasets) return;
  chart.data.datasets.forEach((ds) => {
    if (ds.yAxisID === 'yGated' || ds.type === 'bar') {
      ds.backgroundColor = cssVar('--gated-bar');
      return;
    }
    if (ds.$role === 'l10') {
      ds.borderColor = cssVar('--range-edge');
      ds.backgroundColor = cssVar('--range-fill');
      return;
    }
    if (ds.$role === 'l90') {
      ds.borderColor = cssVar('--range-edge');
      ds.backgroundColor = 'transparent';
      return;
    }
    if (ds.$role === 'leq') {
      ds.borderColor = cssVar('--data');
      ds.backgroundColor = cssVar('--data-soft');
    }
  });
}

function setColorMode(mode) {
  const next = mode === 'light' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', next);
  try { localStorage.setItem(COLOR_MODE_KEY, next); } catch (e) { /* ignore */ }
  syncColorModeToggle();
  refreshChartsForColorMode();
}

let loudnessChart = null;
let overviewChart = null;
let reportHourlyChart = null;
let reportBudgetHourlyChart = null;
let reportDisturbanceCharts = [];
let reportZoneC = null;
let reportBudgetView = 'total';

(function initColorModeToggle() {
  syncColorModeToggle();
  const btn = document.getElementById('color-mode-toggle');
  if (!btn) return;
  btn.addEventListener('click', () => {
    setColorMode(currentColorMode() === 'light' ? 'dark' : 'light');
  });
})();

