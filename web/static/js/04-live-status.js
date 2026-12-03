/* noiserisk web UI — Live log (SSE), status polling and the live loudness chart.
 * Classic script; files load in numeric order and share globals.
 */
// ── Live log via SSE (connects when the panel is expanded) ───────
let liveLogEs = null;
let liveLogSeenFirst = false;

function ensureLiveLogStream() {
  const box = document.getElementById('log-box');
  const placeholder = document.getElementById('log-placeholder');
  if (liveLogEs || !box) return;
  if (placeholder) placeholder.textContent = 'Connecting…';
  liveLogEs = new EventSource('/api/log-stream');
  liveLogEs.onmessage = (e) => {
    if (!liveLogSeenFirst && placeholder) {
      placeholder.remove();
      liveLogSeenFirst = true;
    }
    const p = document.createElement('p');
    p.textContent = JSON.parse(e.data);
    box.appendChild(p);
    while (box.children.length > 200) box.firstChild.remove();
    box.scrollTop = box.scrollHeight;
  };
  liveLogEs.onerror = () => {
    if (!liveLogSeenFirst && placeholder) placeholder.textContent = 'Not connected.';
  };
}

const liveLogDetails = document.getElementById('live-log-details');
if (liveLogDetails && !ANALYZE_RECORDING && !REPORT_RECORDINGS.length) {
  liveLogDetails.addEventListener('toggle', () => {
    if (liveLogDetails.open) ensureLiveLogStream();
  });
}

// ── Status polling + live loudness chart (every 1 s) ──────────────
function fmtElapsed(s) {
  if (!s) return '—';
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  return `${h}:${String(m).padStart(2,'0')}:${String(sec).padStart(2,'0')}`;
}

/** Layperson duration: "45 s", "8 min 12 s", "2 h 5 min" — never days. */
function fmtHumanDuration(seconds) {
  if (seconds == null || Number.isNaN(Number(seconds))) return null;
  const total = Math.max(0, Math.round(Number(seconds)));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const sec = total % 60;
  if (h > 0) {
    const parts = [`${h} h`];
    if (m) parts.push(`${m} min`);
    if (sec) parts.push(`${sec} s`);
    return parts.join(' ');
  }
  if (m > 0) return sec ? `${m} min ${sec} s` : `${m} min`;
  return `${sec} s`;
}

function truncateLabel(s, max) {
  const t = String(s || '');
  return t.length > max ? `${t.slice(0, max - 1)}…` : t;
}

function yamnetLabelSpans(points, minConfidence) {
  const floor = Number(minConfidence);
  const minConf = Number.isFinite(floor) ? floor : 0;
  const out = [];
  let run = null;

  const flush = () => {
    if (!run) return;
    const mid = (run.x0 + run.x1) / 2;
    out.push({
      x: mid,
      y: run.y,
      x0: run.x0,
      x1: run.x1,
      label: run.label,
      confidence: run.conf,
    });
    run = null;
  };

  for (const p of points) {
    const label = p.yamnet;
    const x = Date.parse(p.t);
    const confRaw = p.yamnet_conf;
    const conf = confRaw == null ? null : Number(confRaw);
    const below = conf != null && Number.isFinite(conf) && conf < minConf;
    if (
      !Number.isFinite(x)
      || p.gated
      || !label
      || label === 'gated'
      || p.dba == null
      || below
    ) {
      flush();
      continue;
    }
    if (!run || run.label !== label) {
      flush();
      run = {
        label,
        x0: x,
        x1: x,
        y: p.dba,
        conf: Number.isFinite(conf) ? conf : null,
      };
    } else {
      run.x1 = x;
      if (run.conf == null && Number.isFinite(conf)) run.conf = conf;
      else if (run.conf != null && Number.isFinite(conf)) run.conf = Math.min(run.conf, conf);
    }
  }
  flush();
  return out;
}

function clapMarkers(points, minConfidence) {
  const floor = Number(minConfidence);
  const minConf = Number.isFinite(floor) ? floor : 0;
  const out = [];
  for (const p of points) {
    if (p.clap_status !== 'triggered' || !p.clap || p.dba == null) continue;
    const conf = p.clap_conf == null ? null : Number(p.clap_conf);
    if (conf != null && Number.isFinite(conf) && conf < minConf) continue;
    const marker = { x: Date.parse(p.t), y: p.dba, label: p.clap };
    if (!Number.isFinite(marker.x)) continue;
    if (Number.isFinite(conf)) marker.confidence = conf;
    const secs = Number(p.clap_event_seconds ?? p.event_seconds);
    if (Number.isFinite(secs) && secs > 0) marker.event_seconds = secs;
    out.push(marker);
  }
  return out;
}

/**
 * Keep open-vocab labels whose clip_confidence clears the chart floor.
 * Only real model spans (t0/t1) are kept — never invent a full-window bar.
 * Clip-level labels with empty spans still appear on markers / tooltips.
 */
function filterDasmLabelsForChart(
  rawLabels,
  minConfidence,
  fallbackTop,
  fallbackConf,
  _eventSeconds,
) {
  const floor = Number(minConfidence);
  const minConf = Number.isFinite(floor) ? floor : 0;
  const src = Array.isArray(rawLabels) ? rawLabels : [];
  const kept = [];
  for (const item of src) {
    if (!item || typeof item.label !== 'string' || !item.label) continue;
    const clip = item.clip_confidence == null ? null : Number(item.clip_confidence);
    if (clip != null && Number.isFinite(clip) && clip < minConf) continue;
    if (clip == null && minConf > 0) continue;
    const spans = Array.isArray(item.spans)
      ? item.spans.filter((sp) => {
        const t0 = Number(sp && sp.t0_s);
        const t1 = Number(sp && sp.t1_s);
        return Number.isFinite(t0) && Number.isFinite(t1) && t1 > t0;
      }).map((sp) => ({
        t0_s: Number(sp.t0_s),
        t1_s: Number(sp.t1_s),
        confidence: sp.confidence == null ? null : Number(sp.confidence),
      }))
      : [];
    kept.push({
      label: item.label,
      clip_confidence: Number.isFinite(clip) ? clip : null,
      spans,
    });
  }
  if (!kept.length && fallbackTop) {
    const clip = fallbackConf == null ? null : Number(fallbackConf);
    if (clip == null || !Number.isFinite(clip) || clip >= minConf) {
      kept.push({
        label: String(fallbackTop),
        clip_confidence: Number.isFinite(clip) ? clip : null,
        spans: [],
      });
    }
  }
  kept.sort((a, b) => (Number(b.clip_confidence) || 0) - (Number(a.clip_confidence) || 0));
  return kept;
}

function dasmMarkers(points, minConfidence) {
  const out = [];
  for (const p of points) {
    if (p.dasm_status !== 'triggered' || p.dba == null) continue;
    const secs = Number(p.dasm_event_seconds);
    if (!Number.isFinite(secs) || secs <= 0) continue;
    const labels = filterDasmLabelsForChart(
      p.dasm_labels,
      minConfidence,
      p.dasm,
      p.dasm_conf,
      secs,
    );
    if (!labels.length) continue;
    const top = labels[0];
    const marker = {
      x: Date.parse(p.t),
      y: p.dba,
      label: labels.map((l) => l.label).join(' · '),
      labels,
      event_seconds: secs,
    };
    if (!Number.isFinite(marker.x)) continue;
    if (top && top.clip_confidence != null) marker.confidence = top.clip_confidence;
    out.push(marker);
  }
  return out;
}

const DEFAULT_YAM_CONF_MIN = 0.30;
const DEFAULT_CLAP_CONF_MIN = 0.55;
const DEFAULT_DASM_CONF_MIN = 0.0;
const YAM_CONF_KEY = 'usc-yam-conf-min';
const CLAP_CONF_KEY = 'usc-clap-conf-min';
const DASM_CONF_KEY = 'usc-dasm-conf-min';

function readConfThreshold(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    if (raw == null || raw === '') return fallback;
    const v = Number(raw);
    if (!Number.isFinite(v)) return fallback;
    return Math.max(0, Math.min(1, v));
  } catch {
    return fallback;
  }
}

function writeConfThreshold(key, value) {
  try {
    localStorage.setItem(key, String(value));
  } catch { /* ignore */ }
}

let yamConfMin = readConfThreshold(YAM_CONF_KEY, DEFAULT_YAM_CONF_MIN);
let clapConfMin = readConfThreshold(CLAP_CONF_KEY, DEFAULT_CLAP_CONF_MIN);
let dasmConfMin = readConfThreshold(DASM_CONF_KEY, DEFAULT_DASM_CONF_MIN);
let liveSeriesPoints = [];
let liveSeriesWindowS = 120;
let liveHeavyMl = 'off';
let overviewHeavyMl = 'off';

function syncConfInputs() {
  ['live-yam-conf-min', 'ov-yam-conf-min'].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.value = String(yamConfMin);
  });
  ['live-clap-conf-min', 'ov-clap-conf-min'].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.value = String(clapConfMin);
  });
  ['live-dasm-conf-min', 'ov-dasm-conf-min'].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.value = String(dasmConfMin);
  });
}

function selectedHeavyMl() {
  const el = document.querySelector('#settings-heavy-ml [name="settings_heavy_ml"]:checked')
    || document.getElementById('start-heavy-ml');
  return normalizeHeavyMl(el && el.value);
}

function normalizeHeavyMl(value) {
  const v = String(value || '').toLowerCase();
  if (v === 'clap' || v === 'dasm') return v;
  return 'off';
}

/** Show conf filters + legend rows that match the active heavy ML mode. */
function applyHeavyMlChrome(mode, { live = false, inspect = false } = {}) {
  const heavy = normalizeHeavyMl(mode);
  const showClap = heavy === 'clap';
  const showDasm = heavy === 'dasm';
  if (live) {
    const clapWrap = document.getElementById('live-clap-conf-wrap');
    const dasmWrap = document.getElementById('live-dasm-conf-wrap');
    const heavyStat = document.getElementById('stat-heavy-ml');
    if (clapWrap) clapWrap.hidden = !showClap;
    if (dasmWrap) dasmWrap.hidden = !showDasm;
    if (heavyStat) heavyStat.hidden = !(showClap || showDasm);
    document.querySelectorAll('#live-chart-legend [data-heavy-legend]').forEach((el) => {
      const kind = el.getAttribute('data-heavy-legend');
      el.hidden = !(kind === heavy);
    });
  }
  if (inspect) {
    const clapWrap = document.getElementById('ov-clap-conf-wrap');
    const dasmWrap = document.getElementById('ov-dasm-conf-wrap');
    if (clapWrap) clapWrap.hidden = !showClap;
    if (dasmWrap) dasmWrap.hidden = !showDasm;
    document.querySelectorAll('#ov-chart-legend [data-heavy-legend]').forEach((el) => {
      const kind = el.getAttribute('data-heavy-legend');
      el.hidden = !(kind === heavy);
    });
  }
}

function syncLiveHeavyMlChrome() {
  // While a recording is live, status.heavy_ml is authoritative (including "off").
  // Do not fall back to Recording Options — that would show CLAP/DASM conf filters
  // for models that are not actually running.
  const statusCard = document.getElementById('status-card');
  const live = !!(statusCard && !statusCard.hidden);
  const mode = live ? normalizeHeavyMl(liveHeavyMl) : 'off';
  applyHeavyMlChrome(mode, { live: true });
}

function syncInspectHeavyMlChrome() {
  applyHeavyMlChrome(overviewHeavyMl, { inspect: true });
}

function refreshChartsForConf() {
  if (liveSeriesPoints.length) {
    updateLoudnessChart({
      recording: true,
      points: liveSeriesPoints,
      window_s: liveSeriesWindowS,
    });
  }
  if (overviewWindowPoints && overviewWindowPoints.length) {
    rebuildOverviewLabelSeries();
    updateOverviewChartWindow(overviewPlayheadMs);
  }
}

function wireConfInputs() {
  syncConfInputs();
  const onYam = (ev) => {
    const v = Number(ev.target.value);
    if (!Number.isFinite(v)) return;
    yamConfMin = Math.max(0, Math.min(1, v));
    writeConfThreshold(YAM_CONF_KEY, yamConfMin);
    syncConfInputs();
    refreshChartsForConf();
  };
  const onClap = (ev) => {
    const v = Number(ev.target.value);
    if (!Number.isFinite(v)) return;
    clapConfMin = Math.max(0, Math.min(1, v));
    writeConfThreshold(CLAP_CONF_KEY, clapConfMin);
    syncConfInputs();
    refreshChartsForConf();
  };
  const onDasm = (ev) => {
    const v = Number(ev.target.value);
    if (!Number.isFinite(v)) return;
    dasmConfMin = Math.max(0, Math.min(1, v));
    writeConfThreshold(DASM_CONF_KEY, dasmConfMin);
    syncConfInputs();
    refreshChartsForConf();
  };
  const liveYam = document.getElementById('live-yam-conf-min');
  const ovYam = document.getElementById('ov-yam-conf-min');
  const liveClap = document.getElementById('live-clap-conf-min');
  const ovClap = document.getElementById('ov-clap-conf-min');
  const liveDasm = document.getElementById('live-dasm-conf-min');
  const ovDasm = document.getElementById('ov-dasm-conf-min');
  if (liveYam) liveYam.addEventListener('change', onYam);
  if (ovYam) ovYam.addEventListener('change', onYam);
  if (liveClap) liveClap.addEventListener('change', onClap);
  if (ovClap) ovClap.addEventListener('change', onClap);
  if (liveDasm) liveDasm.addEventListener('change', onDasm);
  if (ovDasm) ovDasm.addEventListener('change', onDasm);

  document.querySelectorAll('#settings-heavy-ml [name="settings_heavy_ml"]').forEach((el) => {
    el.addEventListener('change', () => {
      syncStartSettingsFromForm();
      if (liveHeavyMl === 'off') syncLiveHeavyMlChrome();
    });
  });
  syncLiveHeavyMlChrome();
  syncInspectHeavyMlChrome();
}

const labelMarkerPlugin = {
  id: 'labelMarkers',
  afterDatasetsDraw(chart) {
    const { ctx } = chart;
    chart.data.datasets.forEach((ds, di) => {
      if (!ds.showPointLabels) return;
      const meta = chart.getDatasetMeta(di);
      meta.data.forEach((el, i) => {
        const pt = ds.data[i];
        if (!pt || !pt.label) return;
        const { x, y } = el.getProps(['x', 'y'], true);
        ctx.save();
        ctx.font = '600 10px system-ui,sans-serif';
        ctx.fillStyle = ds.pointLabelColor || cssVar('--text');
        ctx.textAlign = 'center';
        ctx.textBaseline = 'bottom';
        ctx.fillText(truncateLabel(pt.label, 18), x, y - 8);
        ctx.restore();
      });
    });
  },
};

/** Draw ┌──┐ brackets over consecutive same YAMNet label runs. */
const yamnetBracketPlugin = {
  id: 'yamnetBrackets',
  afterDatasetsDraw(chart) {
    const { ctx, chartArea, scales } = chart;
    if (!chartArea || !scales.x || !scales.y) return;
    const yamDs = chart.data.datasets.find((ds) => ds.label === 'YAMNet');
    if (!yamDs || !Array.isArray(yamDs.data) || !yamDs.data.length) return;
    const xScale = scales.x;
    const yScale = scales.y;
    const tick = 6;
    ctx.save();
    ctx.beginPath();
    ctx.rect(chartArea.left, chartArea.top, chartArea.right - chartArea.left, chartArea.bottom - chartArea.top);
    ctx.clip();
    ctx.strokeStyle = yamDs.borderColor || cssVar('--yam-border') || '#22c55e';
    ctx.fillStyle = yamDs.pointLabelColor || cssVar('--yam-label');
    ctx.lineWidth = 1.5;
    ctx.font = '600 10px system-ui,sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'bottom';
    for (const pt of yamDs.data) {
      const x0v = Number(pt && pt.x0);
      const x1v = Number(pt && pt.x1);
      const yv = Number(pt && pt.y);
      if (!Number.isFinite(x0v) || !Number.isFinite(x1v) || !Number.isFinite(yv)) continue;
      let x0 = xScale.getPixelForValue(x0v);
      let x1 = xScale.getPixelForValue(Math.max(x1v, x0v + 400));
      x0 = Math.max(chartArea.left, Math.min(chartArea.right, x0));
      x1 = Math.max(chartArea.left, Math.min(chartArea.right, x1));
      if (x1 - x0 < 4) {
        x0 = Math.max(chartArea.left, x0 - 2);
        x1 = Math.min(chartArea.right, x0 + 4);
      }
      const y = yScale.getPixelForValue(yv);
      if (y < chartArea.top || y > chartArea.bottom) continue;
      ctx.beginPath();
      ctx.moveTo(x0, y + tick);
      ctx.lineTo(x0, y);
      ctx.lineTo(x1, y);
      ctx.lineTo(x1, y + tick);
      ctx.stroke();
      if (pt.label) {
        const midX = (x0 + x1) / 2;
        ctx.fillText(truncateLabel(pt.label, 18), midX, y - 4);
      }
    }
    ctx.restore();
  },
};

/** Shade [marker.x − event_seconds, marker.x] for CLAP / DASM capture windows. */
const clapWindowBandsPlugin = {
  id: 'clapWindowBands',
  beforeDatasetsDraw(chart) {
    const { ctx, chartArea, scales } = chart;
    if (!chartArea || !scales.x) return;
    const bands = [
      { label: 'CLAP', fill: '--clap-window', stroke: '--clap-point', text: '--clap-label' },
      { label: 'DASM', fill: '--dasm-window', stroke: '--dasm-point', text: '--dasm-label' },
    ];
    const xScale = scales.x;
    ctx.save();
    ctx.beginPath();
    ctx.rect(chartArea.left, chartArea.top, chartArea.right - chartArea.left, chartArea.bottom - chartArea.top);
    ctx.clip();
    for (const band of bands) {
      const ds = chart.data.datasets.find((d) => d.label === band.label);
      if (!ds || !Array.isArray(ds.data) || !ds.data.length) continue;
      for (const pt of ds.data) {
        const secs = Number(pt && pt.event_seconds);
        const endMs = Number(pt && pt.x);
        if (!Number.isFinite(secs) || secs <= 0 || !Number.isFinite(endMs)) continue;
        const startMs = endMs - secs * 1000;
        const x0 = Math.max(chartArea.left, xScale.getPixelForValue(startMs));
        const x1 = Math.min(chartArea.right, xScale.getPixelForValue(endMs));
        if (x1 <= x0) continue;
        ctx.fillStyle = cssVar(band.fill);
        ctx.fillRect(x0, chartArea.top, x1 - x0, chartArea.bottom - chartArea.top);
        ctx.strokeStyle = cssVar(band.stroke);
        ctx.globalAlpha = 0.55;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x0, chartArea.top);
        ctx.lineTo(x0, chartArea.bottom);
        ctx.moveTo(x1, chartArea.top);
        ctx.lineTo(x1, chartArea.bottom);
        ctx.stroke();
        ctx.globalAlpha = 1;
        const label = Number.isInteger(secs) || Math.abs(secs - Math.round(secs)) < 0.05
          ? `${Math.round(secs)} s`
          : `${secs.toFixed(1)} s`;
        const midX = (x0 + x1) / 2;
        ctx.font = '600 10px system-ui,sans-serif';
        ctx.fillStyle = cssVar(band.text);
        ctx.textAlign = 'center';
        ctx.textBaseline = 'bottom';
        ctx.fillText(label, midX, chartArea.bottom - 3);
      }
    }
    ctx.restore();
  },
};

/** Draw multilabel DASM spans (t0_s/t1_s relative to window start) as labeled bars. */
const dasmSpansPlugin = {
  id: 'dasmSpans',
  afterDatasetsDraw(chart) {
    const { ctx, chartArea, scales } = chart;
    if (!chartArea || !scales.x || !scales.y) return;
    const dasmDs = chart.data.datasets.find((ds) => ds.label === 'DASM');
    if (!dasmDs || !Array.isArray(dasmDs.data) || !dasmDs.data.length) return;
    const xScale = scales.x;
    const yScale = scales.y;
    const rowH = 11;
    ctx.save();
    ctx.beginPath();
    ctx.rect(chartArea.left, chartArea.top, chartArea.right - chartArea.left, chartArea.bottom - chartArea.top);
    ctx.clip();
    ctx.font = '600 9px system-ui,sans-serif';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    for (const pt of dasmDs.data) {
      const endMs = Number(pt && pt.x);
      const winSecs = Number(pt && pt.event_seconds);
      const yv = Number(pt && pt.y);
      if (!Number.isFinite(endMs) || !Number.isFinite(winSecs) || winSecs <= 0) continue;
      const winStart = endMs - winSecs * 1000;
      const labels = Array.isArray(pt.labels) ? pt.labels : [];
      let row = 0;
      for (const lab of labels) {
        const spans = Array.isArray(lab && lab.spans) ? lab.spans : [];
        for (const sp of spans) {
          const t0 = Number(sp && sp.t0_s);
          const t1 = Number(sp && sp.t1_s);
          if (!Number.isFinite(t0) || !Number.isFinite(t1) || t1 <= t0) continue;
          const x0 = Math.max(chartArea.left, xScale.getPixelForValue(winStart + t0 * 1000));
          const x1 = Math.min(chartArea.right, xScale.getPixelForValue(winStart + t1 * 1000));
          if (x1 <= x0) continue;
          const yBase = Number.isFinite(yv)
            ? yScale.getPixelForValue(yv)
            : chartArea.bottom - 14;
          const y = Math.min(chartArea.bottom - 6, Math.max(chartArea.top + 8, yBase + 12 + row * rowH));
          ctx.globalAlpha = 0.35;
          ctx.fillStyle = cssVar('--dasm-span');
          ctx.fillRect(x0, y - 4, Math.max(2, x1 - x0), 8);
          ctx.globalAlpha = 1;
          ctx.strokeStyle = cssVar('--dasm-point');
          ctx.lineWidth = 1.5;
          ctx.beginPath();
          ctx.moveTo(x0, y);
          ctx.lineTo(x1, y);
          ctx.stroke();
          const clip = lab.clip_confidence != null && Number.isFinite(Number(lab.clip_confidence))
            ? Number(lab.clip_confidence).toFixed(2)
            : null;
          const text = clip ? `${lab.label} ${clip}` : String(lab.label || '');
          if (text) {
            ctx.fillStyle = cssVar('--dasm-label');
            ctx.fillText(truncateLabel(text, 22), x0 + 3, y);
          }
          row += 1;
        }
      }
    }
    ctx.restore();
  },
};

function ensureLoudnessChart() {
  if (loudnessChart) return loudnessChart;
  if (typeof Chart === 'undefined') return null;
  const canvas = document.getElementById('live-loudness-chart');
  if (!canvas) return null;
  Chart.register(labelMarkerPlugin, yamnetBracketPlugin, clapWindowBandsPlugin, dasmSpansPlugin);
  loudnessChart = new Chart(canvas.getContext('2d'), {
    type: 'line',
    data: {
      datasets: [
        {
          label: 'dBA',
          data: [],
          borderColor: cssVar('--accent'),
          backgroundColor: cssVar('--accent-soft'),
          borderWidth: 2,
          pointRadius: 0,
          tension: 0.15,
          spanGaps: true,
          segment: { borderColor: spectrumSegmentBorderColor },
        },
        {
          label: 'Gate L90 (rel.)',
          data: [],
          borderColor: cssVar('--muted'),
          borderWidth: 1.5,
          borderDash: [5, 4],
          pointRadius: 0,
          tension: 0.1,
          spanGaps: true,
        },
        {
          label: 'YAMNet',
          type: 'scatter',
          data: [],
          showLine: false,
          pointRadius: 0,
          pointHoverRadius: 4,
          backgroundColor: cssVar('--yam-point'),
          borderColor: cssVar('--yam-border'),
          borderWidth: 1,
          showPointLabels: false,
          pointLabelColor: cssVar('--yam-label'),
        },
        {
          label: 'CLAP',
          type: 'scatter',
          data: [],
          showLine: false,
          pointRadius: 5,
          pointHoverRadius: 6,
          backgroundColor: cssVar('--clap-point'),
          borderColor: cssVar('--clap-border'),
          borderWidth: 1,
          showPointLabels: true,
          pointLabelColor: cssVar('--clap-label'),
        },
        {
          label: 'DASM',
          type: 'scatter',
          data: [],
          showLine: false,
          pointRadius: 4,
          pointHoverRadius: 6,
          backgroundColor: cssVar('--dasm-point'),
          borderColor: cssVar('--dasm-border'),
          borderWidth: 1,
          // Multilabel text is drawn by dasmSpansPlugin.
          showPointLabels: false,
          pointLabelColor: cssVar('--dasm-label'),
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: 'nearest', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            title(items) {
              if (!items.length) return '';
              const x = items[0].parsed.x;
              return Number.isFinite(x) ? fmtSiteClock(x, { withSeconds: true }) : '';
            },
            label(ctx) {
              return heavyMlTooltipLines(ctx);
            },
          },
        },
      },
      scales: {
        x: {
          type: 'linear',
          ticks: {
            color: cssVar('--chart-tick'),
            maxRotation: 0,
            autoSkip: true,
            maxTicksLimit: 6,
            callback(v) {
              return fmtSiteClock(v);
            },
          },
          grid: { color: cssVar('--chart-grid') },
        },
        y: {
          title: { display: true, text: 'dB (rel.)', color: cssVar('--chart-tick'), font: { size: 10 } },
          ticks: { color: cssVar('--chart-tick') },
          grid: { color: cssVar('--chart-grid') },
        },
      },
    },
  });
  return loudnessChart;
}

function heavyMlTooltipLines(ctx) {
  const raw = ctx.raw || {};
  const y = ctx.parsed.y;
  const base = `${ctx.dataset.label}: ${y == null ? '—' : Number(y).toFixed(1)}`;
  if (ctx.dataset.label === 'DASM' && Array.isArray(raw.labels) && raw.labels.length) {
    const lines = [base];
    raw.labels.forEach((lab) => {
      const clip = lab.clip_confidence != null && Number.isFinite(Number(lab.clip_confidence))
        ? Number(lab.clip_confidence).toFixed(2)
        : '—';
      const nSpans = Array.isArray(lab.spans) ? lab.spans.length : 0;
      lines.push(`  ${lab.label} · ${clip} · ${nSpans} span${nSpans === 1 ? '' : 's'}`);
    });
    return lines;
  }
  if (raw.label) {
    const conf = raw.confidence != null && Number.isFinite(Number(raw.confidence))
      ? ` · ${Number(raw.confidence).toFixed(2)}`
      : '';
    return `${base} · ${raw.label}${conf}`;
  }
  if (ctx.dataset.label === 'dBA' && raw.centroid_hz != null && Number.isFinite(Number(raw.centroid_hz))) {
    return `${base} · ${Math.round(Number(raw.centroid_hz))} Hz`;
  }
  return base;
}

function clearLoudnessChart() {
  const empty = document.getElementById('live-chart-empty');
  if (empty) empty.hidden = false;
  const chart = ensureLoudnessChart();
  if (!chart) return;
  chart.data.datasets.forEach((ds) => { ds.data = []; });
  chart.update('none');
  const clapEl = document.getElementById('stat-clap');
  if (clapEl) clapEl.textContent = '—';
  updateSpectrumWidget(null);
}

function updateLoudnessChart(payload) {
  const empty = document.getElementById('live-chart-empty');
  const points = (payload && payload.points) || [];
  if (!payload || !payload.recording || !points.length) {
    liveSeriesPoints = [];
    clearLoudnessChart();
    return;
  }
  liveSeriesPoints = points;
  liveSeriesWindowS = payload.window_s || 120;
  if (empty) empty.hidden = true;
  const chart = ensureLoudnessChart();
  if (!chart) return;

  const windowMs = (payload.window_s || 120) * 1000;
  const lastT = Date.parse(points[points.length - 1].t);
  const end = Number.isFinite(lastT) ? lastT : Date.now();
  const start = end - windowMs;

  const dba = [];
  const l90 = [];
  for (const p of points) {
    const x = Date.parse(p.t);
    if (!Number.isFinite(x)) continue;
    if (p.dba != null) {
      const pt = { x, y: p.dba };
      if (p.centroid_hz != null && Number.isFinite(Number(p.centroid_hz))) {
        pt.centroid_hz = Number(p.centroid_hz);
      }
      dba.push(pt);
    }
    if (p.l90_rel != null) l90.push({ x, y: p.l90_rel });
  }
  const yam = yamnetLabelSpans(points, yamConfMin);
  const heavy = normalizeHeavyMl(liveHeavyMl);
  const clap = heavy === 'clap' ? clapMarkers(points, clapConfMin) : [];
  const dasm = heavy === 'dasm' ? dasmMarkers(points, dasmConfMin) : [];
  syncLiveHeavyMlChrome();

  chart.data.datasets[0].data = dba;
  chart.data.datasets[1].data = l90;
  chart.data.datasets[2].data = yam;
  chart.data.datasets[3].data = clap;
  if (chart.data.datasets[4]) chart.data.datasets[4].data = dasm;
  chart.options.scales.x.min = start;
  chart.options.scales.x.max = end;

  const ys = []
    .concat(
      dba.map((p) => p.y),
      l90.map((p) => p.y),
      yam.map((p) => p.y),
      clap.map((p) => p.y),
      dasm.map((p) => p.y),
    )
    .filter((v) => typeof v === 'number' && Number.isFinite(v));
  if (ys.length) {
    const lo = Math.min(...ys);
    const hi = Math.max(...ys);
    const pad = Math.max(2, (hi - lo) * 0.12);
    chart.options.scales.y.min = Math.floor(lo - pad);
    chart.options.scales.y.max = Math.ceil(hi + pad);
  }
  chart.update('none');

  const clapEl = document.getElementById('stat-clap');
  if (clapEl) {
    let lastHeavy = '—';
    for (let i = points.length - 1; i >= 0; i -= 1) {
      const p = points[i];
      if (p.dasm_status === 'triggered') {
        const labs = filterDasmLabelsForChart(
          p.dasm_labels,
          dasmConfMin,
          p.dasm,
          p.dasm_conf,
          p.dasm_event_seconds,
        );
        if (!labs.length) continue;
        lastHeavy = labs
          .slice(0, 4)
          .map((l) => (
            l.clip_confidence != null
              ? `${l.label} ${Number(l.clip_confidence).toFixed(2)}`
              : l.label
          ))
          .join(' · ');
        if (labs.length > 4) lastHeavy += ` · +${labs.length - 4}`;
        break;
      }
      if (p.clap_status === 'triggered' && p.clap) {
        const conf = p.clap_conf == null ? null : Number(p.clap_conf);
        lastHeavy = Number.isFinite(conf)
          ? `${p.clap} (${conf.toFixed(2)})`
          : p.clap;
        break;
      }
    }
    clapEl.textContent = lastHeavy;
  }
}

function setRecordingLayout(recording, recordingId, chunkCount) {
  const live = !!recording && Number(chunkCount || 0) >= 1;
  const layout = document.getElementById('record-layout');
  const statusCard = document.getElementById('status-card');
  const controlCard = document.getElementById('control-card');
  const idEl = document.getElementById('status-recording-id');
  if (layout) layout.classList.toggle('is-live', live);
  if (statusCard) statusCard.hidden = !live;
  if (controlCard) controlCard.hidden = live;
  if (idEl) idEl.textContent = live && recordingId ? recordingId : '';
  const recordingOn = !!recording;
  const chip = document.getElementById('daemon-chip');
  const chipLabel = document.getElementById('daemon-chip-label');
  if (chip) chip.classList.toggle('is-active', recordingOn);
  if (chipLabel) chipLabel.textContent = recordingOn ? 'Recording' : 'Idle';
  const liveDot = document.getElementById('sidebar-live-dot');
  if (liveDot) {
    liveDot.classList.toggle('is-idle', !recordingOn);
    liveDot.title = recordingOn ? 'Recording' : 'Idle';
  }
}

let statusPollInFlight = false;
async function pollStatus() {
  if (statusPollInFlight) return;
  statusPollInFlight = true;
  try {
    const [statusRes, seriesRes] = await Promise.all([
      fetch('/api/status', { credentials: 'same-origin' }),
      fetch('/api/status/series?window_s=120', { credentials: 'same-origin' }),
    ]);
    if (statusRes.ok) {
      const d = await statusRes.json();
      liveHeavyMl = d.recording
        ? normalizeHeavyMl(d.heavy_ml)
        : 'off';
      setRecordingLayout(!!d.recording, d.recording_id || '', d.chunk_count || 0);
      syncLiveHeavyMlChrome();
      const chunksEl = document.getElementById('stat-chunks');
      const elapsedEl = document.getElementById('stat-elapsed');
      const labelEl = document.getElementById('stat-label');
      const dbaEl = document.getElementById('stat-dba');
      if (chunksEl) chunksEl.textContent = d.chunk_count || '—';
      if (elapsedEl) elapsedEl.textContent = fmtElapsed(d.elapsed_s);
      if (labelEl) labelEl.textContent = d.last_label || '—';
      if (dbaEl) dbaEl.textContent = d.last_dba || '—';
      if (d.display_db_offset != null) syncDisplayCalHint(d.display_db_offset);
      updateSpectrumWidget(d.last_spectrum_bands || null);
      if (!d.recording) clearLoudnessChart();
    }
    if (seriesRes.ok) {
      const series = await seriesRes.json();
      updateLoudnessChart(series);
    }
  } catch {}
  finally {
    statusPollInFlight = false;
  }
}

if (!ANALYZE_RECORDING && !REPORT_RECORDINGS.length) {
  ensureLoudnessChart();
  setInterval(pollStatus, 1000);
  pollStatus();
}

const START_ERROR_HINTS = {
  unauthorized: 'Sign in again, then retry.',
  already_recording: 'Stop the active recording before starting another.',
  no_capture_device: 'No capture hardware or the configured ALSA device could not be opened.',
  start_timeout: 'Collector did not produce a first chunk in time. Expand Live log and check ALSA device.',
  start_failed: 'Collector process exited before the first chunk.',
  network: 'Network/tunnel error while starting.',
  bad_response: 'Unexpected response from the start API.',
  heavy_ml_exclusive: 'CLAP and DASM cannot both be enabled.',
  invalid_duration: 'Set hours and/or minutes, or enable Continuous.',
};

const START_LOADER_STEPS = ['request', 'launch', 'models', 'settle', 'chunk', 'live'];
const START_LOADER_ICON_SVGS = {
  request: '<svg viewBox="0 0 24 24"><path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4 20-7z"/></svg>',
  launch: '<svg viewBox="0 0 24 24"><polygon points="5 3 19 12 5 21 5 3"/></svg>',
  models: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M9 9h6M9 15h6M9 12h6"/></svg>',
  settle: '<svg viewBox="0 0 24 24"><path d="M12 1a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v1a7 7 0 0 1-14 0v-1"/><path d="M12 19v4M8 23h8"/></svg>',
  chunk: '<svg viewBox="0 0 24 24"><path d="M3 12h3l2-5 3 10 2-6 2 3h6"/></svg>',
  live: '<svg viewBox="0 0 24 24"><path d="M20 6L9 17l-5-5"/></svg>',
  check: '<svg viewBox="0 0 24 24"><path d="M20 6L9 17l-5-5"/></svg>',
  error: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg>',
};

let startLoaderActiveStep = null;

function startLoaderStepEl(step) {
  return document.querySelector(`#start-loader-steps [data-step="${step}"]`);
}

function setStartLoaderIcon(stepEl, kind) {
  if (!stepEl) return;
  const icon = stepEl.querySelector('.start-loader-icon');
  if (!icon) return;
  if (kind === 'spin') {
    icon.innerHTML = '<span class="start-loader-spin" aria-hidden="true"></span>';
    return;
  }
  icon.innerHTML = START_LOADER_ICON_SVGS[kind] || START_LOADER_ICON_SVGS.request;
}

function modelsStepCopy(heavy) {
  if (heavy === 'dasm') {
    return {
      title: 'Load YAMNet + DASM',
      detail: 'Warming up the multilabel DASM window…',
    };
  }
  if (heavy === 'clap') {
    return {
      title: 'Load YAMNet + CLAP',
      detail: 'Warming up event-driven CLAP…',
    };
  }
  return {
    title: 'Load YAMNet',
    detail: 'Warming up the classifier…',
  };
}

function showStartLoader({ heavy } = {}) {
  const formView = document.getElementById('control-form-view');
  const loaderView = document.getElementById('control-loader-view');
  const heading = document.getElementById('start-loader-heading');
  const sub = document.getElementById('start-loader-sub');
  const err = document.getElementById('start-loader-error');
  const actions = document.getElementById('start-loader-actions');
  const formErr = document.getElementById('start-form-error');
  if (formErr) {
    formErr.hidden = true;
    formErr.textContent = '';
  }
  if (formView) formView.hidden = true;
  if (loaderView) loaderView.hidden = false;
  if (heading) heading.textContent = 'Starting recording';
  if (sub) sub.textContent = 'Preparing the collector…';
  if (err) {
    err.hidden = true;
    err.innerHTML = '';
  }
  if (actions) actions.hidden = true;
  startLoaderActiveStep = null;

  const modelCopy = modelsStepCopy(normalizeHeavyMl(heavy));
  START_LOADER_STEPS.forEach((step) => {
    const el = startLoaderStepEl(step);
    if (!el) return;
    el.classList.remove('is-active', 'is-done', 'is-error');
    el.classList.add('is-pending');
    setStartLoaderIcon(el, step);
    if (step === 'models') {
      const titleEl = el.querySelector('[data-step-title]');
      const detailEl = el.querySelector('[data-step-detail]');
      if (titleEl) titleEl.textContent = modelCopy.title;
      if (detailEl) detailEl.textContent = modelCopy.detail;
    }
  });
}

function setStartLoaderStep(step, { detail, sub } = {}) {
  if (!START_LOADER_STEPS.includes(step)) return;
  const idx = START_LOADER_STEPS.indexOf(step);
  START_LOADER_STEPS.forEach((id, i) => {
    const el = startLoaderStepEl(id);
    if (!el) return;
    el.classList.remove('is-pending', 'is-active', 'is-done', 'is-error');
    if (i < idx) {
      el.classList.add('is-done');
      setStartLoaderIcon(el, 'check');
    } else if (i === idx) {
      el.classList.add('is-active');
      setStartLoaderIcon(el, 'spin');
      if (detail) {
        const detailEl = el.querySelector('[data-step-detail]');
        if (detailEl) detailEl.textContent = detail;
      }
    } else {
      el.classList.add('is-pending');
      setStartLoaderIcon(el, id);
    }
  });
  startLoaderActiveStep = step;
  const heading = document.getElementById('start-loader-heading');
  const subEl = document.getElementById('start-loader-sub');
  if (heading) heading.textContent = 'Starting recording';
  if (subEl && sub) subEl.textContent = sub;
}

function finishStartLoaderStep(step, { detail } = {}) {
  const el = startLoaderStepEl(step);
  if (!el) return;
  el.classList.remove('is-pending', 'is-active', 'is-error');
  el.classList.add('is-done');
  setStartLoaderIcon(el, 'check');
  if (detail) {
    const detailEl = el.querySelector('[data-step-detail]');
    if (detailEl) detailEl.textContent = detail;
  }
}

function setStartLoaderError({ message, code, step } = {}) {
  const failStep = step || startLoaderActiveStep || 'request';
  const el = startLoaderStepEl(failStep);
  if (el) {
    el.classList.remove('is-pending', 'is-active', 'is-done');
    el.classList.add('is-error');
    setStartLoaderIcon(el, 'error');
  }
  const heading = document.getElementById('start-loader-heading');
  const subEl = document.getElementById('start-loader-sub');
  const err = document.getElementById('start-loader-error');
  const actions = document.getElementById('start-loader-actions');
  if (heading) heading.textContent = 'Start failed';
  if (subEl) subEl.textContent = 'Fix the issue below, then try again.';
  if (err) {
    const hint = code ? (START_ERROR_HINTS[code] || '') : '';
    err.hidden = false;
    err.innerHTML = `<strong>${message || 'Could not start the recording.'}</strong>`
      + (code
        ? `<code>Error code: ${code}${hint ? ` — ${hint}` : ''}</code>`
        : '');
  }
  if (actions) actions.hidden = false;
}

function hideStartLoader() {
  const formView = document.getElementById('control-form-view');
  const loaderView = document.getElementById('control-loader-view');
  if (loaderView) loaderView.hidden = true;
  if (formView) formView.hidden = false;
  startLoaderActiveStep = null;
}

function setStartFormError(message) {
  const formErr = document.getElementById('start-form-error');
  if (!formErr) return;
  if (!message) {
    formErr.hidden = true;
    formErr.textContent = '';
    return;
  }
  formErr.hidden = false;
  formErr.textContent = message;
}

function sleepMs(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForFirstChunk({ enableClap, enableDasm, discardSeconds }) {
  const discardMs = Math.max(0, Number(discardSeconds) || 2) * 1000;
  const startedAt = Date.now();
  const deadline = startedAt + 90000;
  let sawProcess = false;
  const secs = Math.max(1, Math.ceil(discardSeconds || 2));

  while (Date.now() < deadline) {
    let status = null;
    try {
      const res = await fetch('/api/status', { credentials: 'same-origin' });
      if (res.ok) status = await res.json();
    } catch {
      setStartLoaderStep('launch', {
        detail: 'Waiting for status from the Pi…',
        sub: 'Reconnecting to the node…',
      });
      await sleepMs(500);
      continue;
    }

    const recording = !!(status && status.recording);
    const chunks = status && status.chunk_count != null ? Number(status.chunk_count) : 0;
    const elapsed = Date.now() - startedAt;

    if (recording) sawProcess = true;

    if (recording && chunks >= 1) {
      finishStartLoaderStep('chunk', {
        detail: `First chunk received (${chunks} so far).`,
      });
      setStartLoaderStep('live', {
        detail: 'Opening the live chart…',
        sub: 'Recording is live.',
      });
      return { ok: true };
    }

    if (!recording && sawProcess) {
      return {
        ok: false,
        code: 'start_failed',
        message: 'Collector process stopped before the first chunk was written.',
        step: 'chunk',
      };
    }

    if (!recording) {
      setStartLoaderStep('launch', {
        detail: 'Starting the capture process…',
        sub: 'Launching collector…',
      });
    } else if (elapsed < 2500) {
      const copy = modelsStepCopy(enableDasm ? 'dasm' : (enableClap ? 'clap' : 'off'));
      setStartLoaderStep('models', {
        detail: copy.detail,
        sub: copy.title + '…',
      });
    } else if (elapsed < 2500 + discardMs + 1500) {
      setStartLoaderStep('settle', {
        detail: `Discarding the first ~${secs} s of startup noise…`,
        sub: 'Settling the microphone…',
      });
    } else {
      setStartLoaderStep('chunk', {
        detail: 'Listening for the first loudness sample…',
        sub: 'Waiting for first chunk…',
      });
    }

    await sleepMs(400);
  }

  return {
    ok: false,
    code: 'start_timeout',
    message: 'Timed out waiting for the first chunk (90 s).',
    step: 'chunk',
  };
}

const startRecordingForm = document.getElementById('start-recording-form');
const startRecordingBtn = document.getElementById('start-recording-btn');
const startLoaderDismiss = document.getElementById('start-loader-dismiss');
if (startLoaderDismiss) {
  startLoaderDismiss.addEventListener('click', () => {
    hideStartLoader();
    if (startRecordingBtn) {
      startRecordingBtn.disabled = false;
      startRecordingBtn.classList.remove('btn-disabled');
    }
  });
}
if (startRecordingForm) {
  startRecordingForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (guardViewerAction()) return;
    setStartFormError('');
    if (startRecordingBtn) {
      startRecordingBtn.disabled = true;
      startRecordingBtn.classList.add('btn-disabled');
    }
    const heavy = selectedHeavyMl();
    syncStartSettingsFromForm();
    const continuousEl = document.getElementById('start-continuous');
    const hoursEl = document.getElementById('start-hours');
    const minutesEl = document.getElementById('start-minutes');
    if (!(continuousEl && continuousEl.checked)) {
      const h = Math.max(0, parseInt(hoursEl && hoursEl.value, 10) || 0);
      const m = Math.max(0, Math.min(59, parseInt(minutesEl && minutesEl.value, 10) || 0));
      if (h === 0 && m === 0) {
        setStartFormError(START_ERROR_HINTS.invalid_duration);
        if (startRecordingBtn) {
          startRecordingBtn.disabled = false;
          startRecordingBtn.classList.remove('btn-disabled');
        }
        return;
      }
      if (hoursEl) hoursEl.value = String(h);
      if (minutesEl) minutesEl.value = String(m);
    }

    showStartLoader({ heavy });
    setStartLoaderStep('request', {
      detail: 'Contacting the node…',
      sub: 'Sending start request…',
    });

    let startData = null;
    try {
      // Disabled duration fields are omitted from FormData; re-enable briefly if needed.
      const wasDisabled = !!(hoursEl && hoursEl.disabled);
      if (wasDisabled) {
        if (hoursEl) hoursEl.disabled = false;
        if (minutesEl) minutesEl.disabled = false;
      }
      const body = new FormData(startRecordingForm);
      if (wasDisabled) syncContinuousDurationUi();
      const res = await fetch('/api/start', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { Accept: 'application/json' },
        body,
      });
      try {
        startData = await res.json();
      } catch {
        startData = null;
      }
      if (!res.ok || !startData || !startData.ok) {
        const code = (startData && startData.code) || `http_${res.status}`;
        setStartLoaderError({
          message: (startData && startData.error) || 'Could not start the collector.',
          code: String(code),
          step: 'request',
        });
        return;
      }
    } catch {
      setStartLoaderError({
        message: 'Network error while contacting /api/start.',
        code: 'network',
        step: 'request',
      });
      return;
    }

    finishStartLoaderStep('request', { detail: 'Start request accepted.' });
    setStartLoaderStep('launch', {
      detail: startData.message || 'Collector process started…',
      sub: 'Launching collector…',
    });

    const wait = await waitForFirstChunk({
      enableClap: !!(startData.enable_clap) || heavy === 'clap',
      enableDasm: !!(startData.enable_dasm) || heavy === 'dasm',
      discardSeconds: startData.startup_discard_s,
    });
    if (!wait.ok) {
      setStartLoaderError({
        message: wait.message || 'Recording did not become live.',
        code: wait.code || 'start_failed',
        step: wait.step || 'chunk',
      });
      return;
    }

    finishStartLoaderStep('live', { detail: 'Live view ready.' });
    window.location.href = '/record';
  });
}

