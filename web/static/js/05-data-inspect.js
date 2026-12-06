/* noiserisk web UI — Data tab: download options, recordings list and Inspect overview.
 * Classic script; files load in numeric order and share globals.
 */
// ── Download field options ────────────────────────────────────────
const spectrumToggle = document.getElementById('dl-include-spectrum');
const preprocessToggle = document.getElementById('dl-include-preprocess');

function updateDownloadLinks() {
  if (!spectrumToggle || !preprocessToggle) return;
  const spectrum = spectrumToggle.checked ? '1' : '0';
  const preprocess = preprocessToggle.checked ? '1' : '0';
  document.querySelectorAll('.dl-btn[data-filename]').forEach((link) => {
    const name = link.getAttribute('data-filename');
    link.href = `/recordings/${encodeURIComponent(name)}?spectrum=${spectrum}&yamnet_preprocess=${preprocess}`;
  });
}

if (spectrumToggle && preprocessToggle) {
  spectrumToggle.addEventListener('change', updateDownloadLinks);
  preprocessToggle.addEventListener('change', updateDownloadLinks);
  updateDownloadLinks();
}

// ── Data tab recording overview (scrub + optional audio) ────────────────
const recordingOverviewEl = document.getElementById('recording-overview');
const ovStatus = document.getElementById('ov-status');
const ovImpact = document.getElementById('ov-impact');
const ovLabels = document.getElementById('ov-labels');
const ovTitle = document.getElementById('ov-title');
const ovSub = document.getElementById('ov-sub');
const ovScrub = document.getElementById('ov-scrub');
const ovDetail = document.getElementById('ov-detail');
const ovLoudThr = document.getElementById('ov-loud-thr');
const ovAudioWrap = document.getElementById('ov-audio-wrap');
const ovAudio = document.getElementById('ov-audio');
const ovAudioNote = document.getElementById('ov-audio-note');
const ovAudioTransport = document.getElementById('ov-audio-transport');
const ovAudioPlay = document.getElementById('ov-audio-play');
const ovAudioScrub = document.getElementById('ov-audio-scrub');
const ovAudioTime = document.getElementById('ov-audio-time');

const OVERVIEW_WINDOW_MS = 120_000;
/** Capture chunk length written to sibling audio (matches YAMNet window). */
let AUDIO_CHUNK_SECONDS = 0.975;

let overviewData = null;
let overviewScrubPoints = [];
let overviewWindowPoints = [];
let overviewAudioDurationS = null;
let overviewAudioScrubbing = false;
let overviewSeries = { dba: [], l90: [], yam: [], clap: [] };
let overviewPlayheadMs = null;
let overviewStartedMs = null;
let overviewEndedMs = null;
let overviewSyncFromAudio = false;
let overviewSelectedName = null;
let overviewRaf = 0;
let overviewSeriesGen = 0;
let overviewSeriesTimer = 0;
let overviewSeriesPendingMs = null;
let overviewLoadedRange = { min: null, max: null };
const SERIES_FETCH_DEBOUNCE_MS = 140;
/** Fetch slightly more than the visible 2 min window so edge scrubbing stays filled. */
const SERIES_FETCH_WINDOW_S = 180;

const overviewPlayheadPlugin = {
  id: 'overviewPlayhead',
  afterDatasetsDraw(chart) {
    if (overviewPlayheadMs == null) return;
    const { ctx, chartArea, scales } = chart;
    const x = scales.x.getPixelForValue(overviewPlayheadMs);
    if (x < chartArea.left || x > chartArea.right) return;
    ctx.save();
    ctx.strokeStyle = cssVar('--playhead');
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(x, chartArea.top);
    ctx.lineTo(x, chartArea.bottom);
    ctx.stroke();
    ctx.restore();
  },
};

function fmtNum(v, digits = 1) {
  if (v == null || Number.isNaN(Number(v))) return '—';
  return Number(v).toFixed(digits);
}

function ensureOverviewChart() {
  if (overviewChart) return overviewChart;
  if (typeof Chart === 'undefined') return null;
  const canvas = document.getElementById('overview-loudness-chart');
  if (!canvas) return null;
  Chart.register(
    labelMarkerPlugin,
    yamnetBracketPlugin,
    clapWindowBandsPlugin,
    dasmSpansPlugin,
    overviewPlayheadPlugin,
  );
  overviewChart = new Chart(canvas.getContext('2d'), {
    type: 'line',
    data: {
      datasets: [
        {
          label: 'dBA',
          data: [],
          borderColor: cssVar('--accent'),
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
          backgroundColor: cssVar('--dasm-point'),
          borderColor: cssVar('--dasm-border'),
          borderWidth: 1,
          showPointLabels: false,
          pointLabelColor: cssVar('--dasm-label'),
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      onClick(evt) {
        const xScale = overviewChart.scales.x;
        const x = xScale.getValueForPixel(evt.x);
        if (!Number.isFinite(x)) return;
        setOverviewPlayheadMs(x, { seekAudio: true });
      },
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
            maxTicksLimit: 8,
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
  return overviewChart;
}

function nearestScrubIndex(ms) {
  if (!overviewScrubPoints.length) return 0;
  let best = 0;
  let bestDist = Infinity;
  for (let i = 0; i < overviewScrubPoints.length; i += 1) {
    const t = Date.parse(overviewScrubPoints[i].t);
    if (!Number.isFinite(t)) continue;
    const d = Math.abs(t - ms);
    if (d < bestDist) {
      bestDist = d;
      best = i;
    }
  }
  return best;
}

function overviewWindowBounds(playheadMs) {
  const start = overviewStartedMs;
  const end = overviewEndedMs;
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    return { min: playheadMs - OVERVIEW_WINDOW_MS / 2, max: playheadMs + OVERVIEW_WINDOW_MS / 2 };
  }
  const span = Math.max(0, end - start);
  if (span <= OVERVIEW_WINDOW_MS) {
    return { min: start, max: Math.max(end, start + 1000) };
  }
  let min = playheadMs - OVERVIEW_WINDOW_MS / 2;
  let max = playheadMs + OVERVIEW_WINDOW_MS / 2;
  if (min < start) {
    min = start;
    max = start + OVERVIEW_WINDOW_MS;
  } else if (max > end) {
    max = end;
    min = end - OVERVIEW_WINDOW_MS;
  }
  return { min, max };
}

function filterSeriesInWindow(series, min, max, padMs = 2000) {
  const lo = min - padMs;
  const hi = max + padMs;
  return series.filter((p) => {
    if (p.x0 != null && p.x1 != null) {
      return Number(p.x1) >= lo && Number(p.x0) <= hi;
    }
    return p.x >= lo && p.x <= hi;
  });
}

function updateOverviewChartWindow(playheadMs) {
  const chart = ensureOverviewChart();
  if (!chart || !Number.isFinite(playheadMs)) return;
  const { min, max } = overviewWindowBounds(playheadMs);
  const dba = filterSeriesInWindow(overviewSeries.dba, min, max);
  const l90 = filterSeriesInWindow(overviewSeries.l90, min, max);
  const yam = filterSeriesInWindow(overviewSeries.yam, min, max);
  const clap = filterSeriesInWindow(overviewSeries.clap, min, max);
  const dasm = filterSeriesInWindow(overviewSeries.dasm || [], min, max);
  chart.data.datasets[0].data = dba;
  chart.data.datasets[1].data = l90;
  chart.data.datasets[2].data = yam;
  chart.data.datasets[3].data = clap;
  if (chart.data.datasets[4]) chart.data.datasets[4].data = dasm;
  chart.options.scales.x.min = min;
  chart.options.scales.x.max = max;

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
}

function overviewPointsForAudioSync() {
  // Prefer dense window (has every chunk_index); fall back to coarse scrub points.
  if (overviewWindowPoints && overviewWindowPoints.length) return overviewWindowPoints;
  return overviewScrubPoints || [];
}

function overviewChunkPointsSorted() {
  const pts = overviewPointsForAudioSync().filter(
    (p) => p && p.chunk_index != null && Number.isFinite(Number(p.chunk_index))
  );
  pts.sort((a, b) => Number(a.chunk_index) - Number(b.chunk_index));
  return pts;
}

function knownAudioDurationS() {
  if (Number.isFinite(overviewAudioDurationS) && overviewAudioDurationS > 0) {
    return overviewAudioDurationS;
  }
  const pts = overviewChunkPointsSorted();
  if (pts.length) {
    const last = Number(pts[pts.length - 1].chunk_index);
    if (Number.isFinite(last)) return (last + 1) * AUDIO_CHUNK_SECONDS;
  }
  const browserDur = ovAudio && ovAudio.duration;
  if (Number.isFinite(browserDur) && browserDur > 0 && browserDur < 1e7) return browserDur;
  return null;
}

function fmtAudioClock(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, '0')}`;
}

function updateOverviewAudioTransport(sec) {
  const dur = knownAudioDurationS();
  const t = Math.max(0, Number(sec) || 0);
  if (ovAudioTime) {
    ovAudioTime.textContent = `${fmtAudioClock(t)} / ${fmtAudioClock(dur || 0)}`;
  }
  if (ovAudioScrub && !overviewAudioScrubbing && dur && dur > 0) {
    ovAudioScrub.value = String(Math.round((t / dur) * 1000));
  }
  if (ovAudioPlay) {
    const playing = ovAudio && !ovAudio.paused && !ovAudio.ended;
    ovAudioPlay.textContent = playing ? '❚❚' : '▶';
    ovAudioPlay.setAttribute('aria-label', playing ? 'Pause' : 'Play');
  }
}

function seekOverviewAudioSeconds(sec, { syncTransport = true } = {}) {
  if (!ovAudio || !ovAudio.getAttribute('src')) return;
  const dur = knownAudioDurationS();
  let t = Math.max(0, Number(sec) || 0);
  if (dur != null) t = Math.min(t, Math.max(0, dur - 0.05));
  try {
    ovAudio.currentTime = t;
  } catch { /* ignore seek errors before metadata */ }
  if (syncTransport) updateOverviewAudioTransport(t);
}

/** Chart wall-time → audio seconds via chunk_index (not wall clock; ML delay skews created_at). */
function audioSecondsForPlayheadMs(ms) {
  const pts = overviewChunkPointsSorted();
  if (!pts.length || !Number.isFinite(ms)) {
    if (!Number.isFinite(overviewStartedMs)) return 0;
    return Math.max(0, (ms - overviewStartedMs) / 1000);
  }
  let lo = 0;
  let hi = pts.length - 1;
  if (ms <= Date.parse(pts[0].t)) {
    return Math.max(0, Number(pts[0].chunk_index) * AUDIO_CHUNK_SECONDS);
  }
  if (ms >= Date.parse(pts[hi].t)) {
    return Math.max(0, Number(pts[hi].chunk_index) * AUDIO_CHUNK_SECONDS);
  }
  while (lo < hi - 1) {
    const mid = (lo + hi) >> 1;
    if (Date.parse(pts[mid].t) <= ms) lo = mid;
    else hi = mid;
  }
  const p0 = pts[lo];
  const p1 = pts[hi];
  const t0 = Date.parse(p0.t);
  const t1 = Date.parse(p1.t);
  const c0 = Number(p0.chunk_index);
  const c1 = Number(p1.chunk_index);
  if (!(t1 > t0) || c1 === c0) return Math.max(0, c0 * AUDIO_CHUNK_SECONDS);
  const frac = Math.min(1, Math.max(0, (ms - t0) / (t1 - t0)));
  // Stay on the earlier chunk's audio until the next event stamp (created_at is after classify).
  return Math.max(0, (c0 + frac * (c1 - c0)) * AUDIO_CHUNK_SECONDS);
}

/** Audio seconds → chart playhead; floor chunk so labels don't lead the sound. */
function playheadMsForAudioSeconds(sec) {
  const t = Math.max(0, Number(sec) || 0);
  const pts = overviewChunkPointsSorted();
  if (!pts.length) {
    if (Number.isFinite(overviewStartedMs)) return overviewStartedMs + t * 1000;
    return null;
  }
  const idx = Math.floor(t / AUDIO_CHUNK_SECONDS + 1e-9);
  let best = null;
  for (const p of pts) {
    const c = Number(p.chunk_index);
    if (c === idx) {
      best = p;
      break;
    }
    if (c < idx) best = p;
    if (c > idx) break;
  }
  if (!best) best = pts[0];
  const ms = Date.parse(best.t);
  return Number.isFinite(ms) ? ms : null;
}
function setOverviewPlayheadMs(ms, { seekAudio = false, fromAudio = false } = {}) {
  if (!Number.isFinite(ms)) return;
  if (!overviewScrubPoints.length && overviewStartedMs == null) return;
  // Keep continuous time for chart/audio; scrubber thumb only tracks the nearest coarse index.
  overviewPlayheadMs = ms;
  if (overviewScrubPoints.length && ovScrub) {
    ovScrub.value = String(nearestScrubIndex(overviewPlayheadMs));
  }
  renderOverviewDetailForMs(overviewPlayheadMs);
  updateOverviewChartWindow(overviewPlayheadMs);
  if (overviewChart) overviewChart.update('none');
  scheduleOverviewSeriesFetch(overviewPlayheadMs);

  if (
    seekAudio &&
    !fromAudio &&
    ovAudio &&
    ovAudio.getAttribute('src') &&
    ovAudioWrap &&
    !ovAudioWrap.hidden
  ) {
    seekOverviewAudioSeconds(audioSecondsForPlayheadMs(overviewPlayheadMs));
  }
}
function impactCard(k, v, hint) {
  return `<div class="impact-card"><div class="k">${k}</div><div class="v">${v}</div>` +
    (hint ? `<div class="hint">${hint}</div>` : '') + '</div>';
}

function chipsHtml(items) {
  if (!items || !items.length) return '<span class="hint">None</span>';
  return `<div class="label-chips">${items.map((it) =>
    `<span class="label-chip">${it.label} · ${it.count}</span>`
  ).join('')}</div>`;
}

function renderOverviewSummary(data) {
  const s = data.summary || {};
  const loud = s.loudness || {};
  const dist = s.disturbances || {};
  const yam = s.yamnet || {};
  const clap = s.clap || {};
  const dasm = s.dasm || {};
  overviewHeavyMl = normalizeHeavyMl(data.heavy_ml || s.heavy_ml);
  syncInspectHeavyMlChrome();
  ovTitle.textContent = data.name || 'Recording analysis';
  const heavyLabel = overviewHeavyMl === 'clap'
    ? 'CLAP'
    : (overviewHeavyMl === 'dasm' ? 'DASM' : 'YAMNet only');
  ovSub.textContent = [
    s.device_id || '',
    s.recording_id || '',
    fmtElapsed(s.duration_s),
    `${s.chunks || 0} chunks`,
    heavyLabel,
  ].filter(Boolean).join(' · ');

  ovImpact.innerHTML = [
    impactCard('Duration', fmtElapsed(s.duration_s), `${s.chunks || 0} chunks`),
    impactCard('Mean dBA', fmtNum(loud.dba_mean), `L50 ${fmtNum(loud.dba_l50)}`),
    impactCard('L10 / L90 dBA', `${fmtNum(loud.dba_l10)} / ${fmtNum(loud.dba_l90)}`, 'Louder 10% / quieter 90%'),
    impactCard('Max LAFmax', fmtNum(loud.lafmax_max), `Mean ${fmtNum(loud.lafmax_mean)}`),
    impactCard(
      '% loud',
      `${fmtNum(dist.loud_pct, 1)}%`,
      `LAFmax ≥ ${fmtNum(dist.threshold_lafmax_db, 0)} · ${dist.loud_chunks || 0} chunks`
    ),
    impactCard('Gate open', `${fmtNum(dist.gate_open_pct, 1)}%`, `Gated ${fmtNum(dist.gated_pct, 1)}%`),
  ].join('');

  const labelCards = [
    impactCard(
      'YAMNet labels',
      `${yam.classified_chunks || 0} classified`,
      chipsHtml(yam.top_labels) +
        `<div class="hint" style="margin-top:.35rem">Gated chunks: ${yam.gated_chunks || 0}</div>`
    ),
  ];
  if (overviewHeavyMl === 'dasm') {
    labelCards.push(impactCard(
      'DASM labels',
      String(dasm.triggered || 0),
      chipsHtml(dasm.top_labels)
    ));
  } else if (overviewHeavyMl === 'clap') {
    labelCards.push(impactCard(
      'CLAP labels',
      String(clap.triggered || 0),
      chipsHtml(clap.top_labels)
    ));
  } else {
    labelCards.push(impactCard(
      'Heavy ML',
      'Off',
      '<div class="hint">This recording used YAMNet only (no CLAP or DASM).</div>'
    ));
  }
  ovLabels.innerHTML = labelCards.join('');
}

function rebuildOverviewLabelSeries() {
  const source = overviewWindowPoints || [];
  overviewSeries.yam = yamnetLabelSpans(source, yamConfMin);
  overviewSeries.clap = overviewHeavyMl === 'clap'
    ? clapMarkers(source, clapConfMin)
    : [];
  overviewSeries.dasm = overviewHeavyMl === 'dasm'
    ? dasmMarkers(source, dasmConfMin)
    : [];
  syncInspectHeavyMlChrome();
}

function buildOverviewSeriesFromWindow(data) {
  const source = (data && data.points) || [];
  const dba = [];
  const l90 = [];
  for (const p of source) {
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
  overviewWindowPoints = source;
  overviewSeries = { dba, l90, yam: [], clap: [], dasm: [] };
  rebuildOverviewLabelSeries();

  let min = null;
  let max = null;
  if (dba.length || l90.length) {
    const xs = dba.concat(l90).map((p) => p.x);
    min = Math.min(...xs);
    max = Math.max(...xs);
  } else if (Number.isFinite(data.center_ms)) {
    const half = ((data.window_s || 120) * 1000) / 2;
    min = data.center_ms - half;
    max = data.center_ms + half;
  }
  overviewLoadedRange = { min, max };
}

function overviewSeriesCoversDisplay(playheadMs) {
  if (!Number.isFinite(playheadMs)) return false;
  const { min, max } = overviewWindowBounds(playheadMs);
  const lo = overviewLoadedRange.min;
  const hi = overviewLoadedRange.max;
  if (lo == null || hi == null) return false;
  // Loaded dense series must cover the visible chart window (small slack).
  return lo <= min + 1500 && hi >= max - 1500;
}

function seriesFetchCenterMs(playheadMs) {
  // Match the clamped visible window — not raw playhead±half, which underfills at the start/end.
  const { min, max } = overviewWindowBounds(playheadMs);
  return (min + max) / 2;
}

async function fetchOverviewWindowSeries(playheadMs) {
  const name = overviewSelectedName;
  if (!name || !Number.isFinite(playheadMs)) return;
  const gen = ++overviewSeriesGen;
  const centerMs = seriesFetchCenterMs(playheadMs);
  const windowS = SERIES_FETCH_WINDOW_S;
  const { ok, data } = await apiFetch(
    `/api/recordings/${encodeURIComponent(name)}/overview/series` +
      `?t_ms=${encodeURIComponent(String(centerMs))}` +
      `&window_s=${encodeURIComponent(String(windowS))}`
  );
  if (gen !== overviewSeriesGen) return;
  if (!ok || !data || !data.ok) return;
  buildOverviewSeriesFromWindow(data);
  if (Number.isFinite(overviewPlayheadMs)) {
    renderOverviewDetailForMs(overviewPlayheadMs);
    updateOverviewChartWindow(overviewPlayheadMs);
    if (overviewChart) overviewChart.update('none');
  }
}

function scheduleOverviewSeriesFetch(playheadMs, { immediate = false } = {}) {
  if (!Number.isFinite(playheadMs)) return;
  if (!immediate && overviewSeriesCoversDisplay(playheadMs)) return;

  if (immediate) {
    if (overviewSeriesTimer) {
      clearTimeout(overviewSeriesTimer);
      overviewSeriesTimer = 0;
    }
    overviewSeriesPendingMs = null;
    fetchOverviewWindowSeries(playheadMs);
    return;
  }

  // Keep the latest target; do not reset the timer on every scrub/audio frame (that prevents fetch).
  overviewSeriesPendingMs = playheadMs;
  if (overviewSeriesTimer) return;
  overviewSeriesTimer = setTimeout(() => {
    overviewSeriesTimer = 0;
    const target = overviewSeriesPendingMs;
    overviewSeriesPendingMs = null;
    if (Number.isFinite(target) && !overviewSeriesCoversDisplay(target)) {
      fetchOverviewWindowSeries(target);
    }
  }, SERIES_FETCH_DEBOUNCE_MS);
}

function nearestPointInList(points, ms) {
  if (!points || !points.length || !Number.isFinite(ms)) return null;
  let best = points[0];
  let bestDist = Infinity;
  for (const p of points) {
    const t = Date.parse(p.t);
    if (!Number.isFinite(t)) continue;
    const d = Math.abs(t - ms);
    if (d < bestDist) {
      bestDist = d;
      best = p;
    }
  }
  return best;
}

function spectrumTipHtml(bands) {
  const dark = Math.max(0, Number(bands && bands.dark) || 0);
  const mid = Math.max(0, Number(bands && bands.mid) || 0);
  const bright = Math.max(0, Number(bands && bands.bright) || 0);
  const total = dark + mid + bright;
  const pct = (v) => (total > 0 ? (100 * v / total) : 0);
  const col = (key, value) => {
    const p = pct(value);
    return `<div class="spectrum-tip-col">` +
      `<div class="bar-track"><div class="bar-fill ${key}" style="height:${p.toFixed(1)}%"></div></div>` +
      `<span class="pct">${value.toFixed(1)}%</span>` +
      `<span class="lbl">${SPECTRUM_LABELS[key]}</span>` +
      `</div>`;
  };
  return `<div class="spectrum-tip" role="tooltip">` +
    `<div class="spectrum-tip-title">Frequency balance (A-weighted)</div>` +
    `<div class="spectrum-tip-graph">${col('dark', dark)}${col('mid', mid)}${col('bright', bright)}</div>` +
    `<div class="spectrum-tip-note">Not a sound type — share of energy in each band.</div>` +
    `</div>`;
}

function renderOverviewDetailForPoint(p) {
  if (!p || !ovDetail) return;
  const tMs = Date.parse(p.t);
  const tLabel = Number.isFinite(tMs) ? fmtSiteDateTime(tMs) : (p.t || '—');
  const bits = [
    `<strong>${tLabel}</strong>`,
    `dBA ${fmtNum(p.dba)}`,
    `LAFmax ${fmtNum(p.lafmax)}`,
    `L90 ${fmtNum(p.l90_rel)}`,
    p.gated ? 'gated' : (p.yamnet || '—'),
  ];
  if (!p.gated && p.yamnet && p.yamnet_conf != null) {
    bits[bits.length - 1] = `${p.yamnet} (${Number(p.yamnet_conf).toFixed(2)})`;
  }
  if (p.clap_status === 'triggered' && p.clap) {
    const c = p.clap_conf != null ? ` (${Number(p.clap_conf).toFixed(2)})` : '';
    bits.push(`CLAP ${p.clap}${c}`);
  } else if (p.clap_status) bits.push(`clap:${p.clap_status}`);
  if (p.dasm_status === 'triggered') {
    const labs = filterDasmLabelsForChart(
      p.dasm_labels,
      dasmConfMin,
      p.dasm,
      p.dasm_conf,
      p.dasm_event_seconds,
    );
    if (labs.length) {
      const parts = labs.map((l) => {
        const c = l.clip_confidence != null
          ? Number(l.clip_confidence).toFixed(2)
          : '—';
        const n = Array.isArray(l.spans) ? l.spans.length : 0;
        return `${l.label} ${c} (${n}sp)`;
      });
      bits.push(`DASM ${parts.join(', ')}`);
    }
  } else if (p.dasm_status) bits.push(`dasm:${p.dasm_status}`);
  const dominant = dominantSpectrumBand(p.spectrum_bands);
  if (dominant) {
    const bands = p.spectrum_bands;
    bits.push(
      `<span class="overview-spectrum" tabindex="0">` +
      `Spectrum <strong>${SPECTRUM_LABELS[dominant]}</strong>` +
      `<span class="spectrum-bar" aria-hidden="true">` +
      `<span class="band-dark" style="width:${Math.max(0, Number(bands.dark) || 0)}%"></span>` +
      `<span class="band-mid" style="width:${Math.max(0, Number(bands.mid) || 0)}%"></span>` +
      `<span class="band-bright" style="width:${Math.max(0, Number(bands.bright) || 0)}%"></span>` +
      `</span>${spectrumTipHtml(bands)}</span>`
    );
  }
  ovDetail.innerHTML = bits.join(' · ');
}

function renderOverviewDetailForMs(ms) {
  const fromWindow = nearestPointInList(overviewWindowPoints, ms);
  if (fromWindow) {
    renderOverviewDetailForPoint(fromWindow);
    return;
  }
  const idx = nearestScrubIndex(ms);
  renderOverviewDetailForPoint(overviewScrubPoints[idx]);
}

function setupOverviewAudio(data) {
  if (!ovAudioWrap || !ovAudio) return;
  stopOverviewAudioLoop();
  ovAudio.pause();
  ovAudio.removeAttribute('src');
  ovAudio.load();
  overviewAudioDurationS = null;
  overviewAudioScrubbing = false;
  if (data.audio_chunk_seconds != null && Number(data.audio_chunk_seconds) > 0) {
    AUDIO_CHUNK_SECONDS = Number(data.audio_chunk_seconds);
  }
  if (data.audio_duration_s != null && Number(data.audio_duration_s) > 0) {
    overviewAudioDurationS = Number(data.audio_duration_s);
  }
  if (!data.has_wav || !data.wav_name) {
    ovAudioWrap.hidden = true;
    if (ovAudioNote) ovAudioNote.hidden = true;
    if (ovAudioTransport) ovAudioTransport.hidden = true;
    updateOverviewAudioTransport(0);
    return;
  }
  ovAudioWrap.hidden = false;
  if (data.recording_active) {
    if (ovAudioNote) ovAudioNote.hidden = false;
    if (ovAudioTransport) ovAudioTransport.hidden = true;
    updateOverviewAudioTransport(0);
    return;
  }
  if (ovAudioNote) ovAudioNote.hidden = true;
  if (ovAudioTransport) ovAudioTransport.hidden = false;
  ovAudio.src = `/recordings/${encodeURIComponent(data.wav_name)}`;
  ovAudio.load();
  updateOverviewAudioTransport(0);
}

function stopOverviewAudioLoop() {
  if (overviewRaf) {
    cancelAnimationFrame(overviewRaf);
    overviewRaf = 0;
  }
}

function tickOverviewAudioSync() {
  if (!ovAudio || ovAudio.paused) {
    overviewRaf = 0;
    updateOverviewAudioTransport(ovAudio ? ovAudio.currentTime : 0);
    return;
  }
  const t = ovAudio.currentTime || 0;
  updateOverviewAudioTransport(t);
  const ms = playheadMsForAudioSeconds(t);
  if (ms != null) {
    overviewSyncFromAudio = true;
    setOverviewPlayheadMs(ms, { fromAudio: true });
    overviewSyncFromAudio = false;
  }
  overviewRaf = requestAnimationFrame(tickOverviewAudioSync);
}

let overviewBuildPollTimer = 0;

async function loadRecordingOverview(name, { loudThreshold } = {}) {
  if (!recordingOverviewEl) return;
  overviewSelectedName = name;
  setInlineStatus(ovStatus, 'Loading overview…');
  const thr = loudThreshold != null
    ? loudThreshold
    : (parseFloat(ovLoudThr && ovLoudThr.value) || 65);
  const { ok, data } = await apiFetch(
    `/api/recordings/${encodeURIComponent(name)}/overview?loud_threshold=${encodeURIComponent(thr)}`
  );
  if (ok && data && data.building) {
    // Long recording seen for the first time: the server builds its overview in the
    // background (minutes on a Pi). Poll until it's ready.
    const pct = Math.round(100 * (Number(data.progress) || 0));
    setInlineStatus(ovStatus, `${data.message || 'Preparing overview…'} ${pct}%`);
    clearTimeout(overviewBuildPollTimer);
    overviewBuildPollTimer = setTimeout(() => {
      if (overviewSelectedName === name) loadRecordingOverview(name, { loudThreshold });
    }, 2500);
    return;
  }
  if (!ok || !data || !data.ok) {
    setInlineStatus(ovStatus, (data && data.error) || 'Failed to load overview', 'err');
    return;
  }
  overviewData = data;
  overviewScrubPoints = data.scrub_points || data.points || [];
  overviewWindowPoints = [];
  overviewSeries = { dba: [], l90: [], yam: [], clap: [] };
  overviewLoadedRange = { min: null, max: null };
  overviewSeriesGen += 1;
  overviewSeriesPendingMs = null;
  if (overviewSeriesTimer) {
    clearTimeout(overviewSeriesTimer);
    overviewSeriesTimer = 0;
  }
  overviewStartedMs = data.summary && data.summary.started_at
    ? Date.parse(data.summary.started_at)
    : (overviewScrubPoints[0] ? Date.parse(overviewScrubPoints[0].t) : null);
  overviewEndedMs = data.summary && data.summary.ended_at
    ? Date.parse(data.summary.ended_at)
    : (overviewScrubPoints.length
      ? Date.parse(overviewScrubPoints[overviewScrubPoints.length - 1].t)
      : overviewStartedMs);
  if (ovLoudThr && data.summary && data.summary.disturbances) {
    ovLoudThr.value = data.summary.disturbances.threshold_lafmax_db;
  }
  renderOverviewSummary(data);
  ensureOverviewChart();
  if (ovScrub) {
    ovScrub.max = String(Math.max(0, overviewScrubPoints.length - 1));
    ovScrub.value = '0';
  }
  setupOverviewAudio(data);
  if (overviewScrubPoints.length) {
    let seekMs = Date.parse(overviewScrubPoints[0].t);
    try {
      const tParam = new URLSearchParams(window.location.search).get('t');
      if (tParam) {
        const parsed = Date.parse(tParam);
        if (Number.isFinite(parsed)) seekMs = parsed;
      }
    } catch { /* ignore bad ?t= */ }
    if (Number.isFinite(overviewStartedMs)) seekMs = Math.max(overviewStartedMs, seekMs);
    if (Number.isFinite(overviewEndedMs)) seekMs = Math.min(overviewEndedMs, seekMs);
    setOverviewPlayheadMs(seekMs, { seekAudio: true });
    scheduleOverviewSeriesFetch(overviewPlayheadMs, { immediate: true });
  }
  setInlineStatus(
    ovStatus,
    [
      data.points_full
        ? ''
        : 'Long recording: scrubber is coarse; chart loads full resolution for the visible 2 min window.',
      (data.display_db_offset
        ? formatDisplayCalHint(data.display_db_offset)
        : ''),
      (data.mounting_correction_db
        ? `Corrected for the wall: −${Math.abs(Number(data.mounting_correction_db)).toFixed(0)} dB (sensor on the façade)`
        : ''),
    ].filter(Boolean).join(' · '),
    data.points_full && !data.display_db_offset && !data.mounting_correction_db ? '' : 'ok'
  );
}

if (ovScrub) {
  ovScrub.addEventListener('input', () => {
    const idx = parseInt(ovScrub.value, 10) || 0;
    const p = overviewScrubPoints[idx];
    if (!p) return;
    setOverviewPlayheadMs(Date.parse(p.t), { seekAudio: true });
  });
}

/** One JSONL chunk ≈ 1 s; keyboard scrub steps in chunk time, not coarse scrub indices. */
const OVERVIEW_CHUNK_MS = 1000;
const OVERVIEW_KEY_ACCEL_AFTER_MS = 450;
const OVERVIEW_KEY_ACCEL_RAMP_MS = 1800;
const OVERVIEW_KEY_MAX_CHUNKS = 20; // max chunks per key-repeat event while holding
let overviewArrowHoldStarted = 0;

function overviewArrowStepMs(e) {
  const baseChunks = e.shiftKey ? 10 : 1;
  if (!e.repeat) {
    overviewArrowHoldStarted = performance.now();
    return baseChunks * OVERVIEW_CHUNK_MS;
  }
  const held = performance.now() - overviewArrowHoldStarted;
  let chunks = 1;
  if (held > OVERVIEW_KEY_ACCEL_AFTER_MS) {
    const t = Math.min(1, (held - OVERVIEW_KEY_ACCEL_AFTER_MS) / OVERVIEW_KEY_ACCEL_RAMP_MS);
    // Ease-in so early hold stays near 1× base, then ramps up.
    chunks = 1 + Math.round(t * t * (OVERVIEW_KEY_MAX_CHUNKS - 1));
  }
  return chunks * baseChunks * OVERVIEW_CHUNK_MS;
}

function nudgeOverviewPlayheadByMs(deltaMs) {
  let base = overviewPlayheadMs;
  if (!Number.isFinite(base)) {
    if (overviewScrubPoints.length) base = Date.parse(overviewScrubPoints[0].t);
    else if (Number.isFinite(overviewStartedMs)) base = overviewStartedMs;
  }
  if (!Number.isFinite(base)) return false;
  let next = base + deltaMs;
  if (Number.isFinite(overviewStartedMs)) next = Math.max(overviewStartedMs, next);
  if (Number.isFinite(overviewEndedMs)) next = Math.min(overviewEndedMs, next);
  setOverviewPlayheadMs(next, { seekAudio: true });
  return true;
}

function isTypingTarget(el) {
  if (!el || el === ovScrub) return false;
  const tag = (el.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return true;
  if (el.isContentEditable) return true;
  return false;
}

document.addEventListener('keydown', (e) => {
  if (!ANALYZE_RECORDING && !overviewSelectedName) return;
  if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
  if (isTypingTarget(e.target)) return;
  const panel = document.getElementById('panel-analyze');
  if (panel && panel.hidden) return;
  const stepMs = overviewArrowStepMs(e);
  if (nudgeOverviewPlayheadByMs(e.key === 'ArrowLeft' ? -stepMs : stepMs)) {
    e.preventDefault();
  }
});

document.addEventListener('keyup', (e) => {
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    overviewArrowHoldStarted = 0;
  }
});

if (ovLoudThr) {
  let thrTimer = null;
  ovLoudThr.addEventListener('change', () => {
    if (!overviewSelectedName) return;
    clearTimeout(thrTimer);
    thrTimer = setTimeout(() => {
      loadRecordingOverview(overviewSelectedName, { loudThreshold: parseFloat(ovLoudThr.value) || 65 });
    }, 150);
  });
}

if (ovAudio) {
  ovAudio.addEventListener('play', () => {
    stopOverviewAudioLoop();
    overviewRaf = requestAnimationFrame(tickOverviewAudioSync);
    updateOverviewAudioTransport(ovAudio.currentTime || 0);
  });
  ovAudio.addEventListener('pause', () => {
    stopOverviewAudioLoop();
    updateOverviewAudioTransport(ovAudio.currentTime || 0);
  });
  ovAudio.addEventListener('ended', () => {
    stopOverviewAudioLoop();
    updateOverviewAudioTransport(knownAudioDurationS() || ovAudio.currentTime || 0);
  });
  ovAudio.addEventListener('loadedmetadata', () => {
    const browserDur = ovAudio.duration;
    if (
      (!Number.isFinite(overviewAudioDurationS) || overviewAudioDurationS <= 0) &&
      Number.isFinite(browserDur) &&
      browserDur > 0 &&
      browserDur < 1e7
    ) {
      overviewAudioDurationS = browserDur;
    }
    updateOverviewAudioTransport(ovAudio.currentTime || 0);
  });
  ovAudio.addEventListener('seeked', () => {
    updateOverviewAudioTransport(ovAudio.currentTime || 0);
    if (overviewSyncFromAudio || overviewAudioScrubbing) return;
    const ms = playheadMsForAudioSeconds(ovAudio.currentTime);
    if (ms != null) setOverviewPlayheadMs(ms, { fromAudio: true });
  });
}

if (ovAudioPlay && ovAudio) {
  ovAudioPlay.addEventListener('click', () => {
    if (!ovAudio.getAttribute('src')) return;
    if (ovAudio.paused) {
      const p = ovAudio.play();
      if (p && typeof p.catch === 'function') p.catch(() => {});
    } else {
      ovAudio.pause();
    }
  });
}

if (ovAudioScrub && ovAudio) {
  const onAudioScrub = () => {
    const dur = knownAudioDurationS();
    if (!dur) return;
    overviewAudioScrubbing = true;
    const t = (Number(ovAudioScrub.value) / 1000) * dur;
    seekOverviewAudioSeconds(t, { syncTransport: false });
    if (ovAudioTime) ovAudioTime.textContent = `${fmtAudioClock(t)} / ${fmtAudioClock(dur)}`;
    const ms = playheadMsForAudioSeconds(t);
    if (ms != null) {
      overviewSyncFromAudio = true;
      setOverviewPlayheadMs(ms, { fromAudio: true });
      overviewSyncFromAudio = false;
    }
  };
  ovAudioScrub.addEventListener('input', onAudioScrub);
  ovAudioScrub.addEventListener('change', () => {
    onAudioScrub();
    overviewAudioScrubbing = false;
    updateOverviewAudioTransport(ovAudio.currentTime || 0);
  });
}

if (ANALYZE_RECORDING) {
  loadRecordingOverview(ANALYZE_RECORDING);
}

