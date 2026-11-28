---
name: Live loudness status chart
overview: Add a 5-minute rolling loudness chart to the Run tab status card, fed by a slim JSONL history API, with dBA + display-shifted gate L90 lines and sparse YAMNet/CLAP label markers for live monitoring feedback.
todos:
  - id: series-api
    content: Add JSONL tail helper + GET /api/status/series slim points
    status: completed
  - id: chart-ui
    content: Status card Chart.js rolling 5 min chart + YAMNet/CLAP markers
    status: completed
  - id: poll-wire
    content: Poll series every 1s; clear on idle; keep existing status stats
    status: completed
  - id: readme-chart
    content: README note for live loudness chart
    status: completed
isProject: false
---

# Live loudness status chart

## Goal

While a run is active, the Run tab **Status** card shows a rolling ~**5 min** chart: loudness vs time, gate L90 as a second line, and sparse **YAMNet** / **CLAP** label markers so a remote watcher gets immediate feedback without downloading JSONL.

## Locked design

- **Loudness series**: `dBA_spl` (LAeq≈1s), one point per chunk (~1 Hz).
- **L90 series**: Branch B `yamnet_preprocess.ambient_noise_floor_dbfs` **shifted by `+120`** for display (same default `calib_offset`), labeled **Gate L90 (rel.)**. Same numeric ballpark as `dBA_spl`, but post-HPF **unweighted** vs A-weighted — good enough for monitoring; no new collector metric this pass.
- **YAMNet markers**: YAMNet classifies every open chunk (~1/s). Plot a marker **only when** `top_label` changes while not gated (`top_label != "gated"`), so the chart stays readable. Current label stays in the existing status strip.
- **CLAP markers**: only when `clap_status === "triggered"` (after the hybrid window), using `clap_top_label`.
- **Window**: last **300 s** (~310 chunks); chart scrolls with wall time.
- **Stack**: Chart.js 4.x from CDN (no npm); vanilla JS in [`web/templates/index.html`](web/templates/index.html).
- **Data path**: new authenticated `GET /api/status/series` that tails the active run’s JSONL (not client-only accumulation, so refresh/backfill works).

```mermaid
flowchart LR
  jsonl[runs_active.jsonl]
  api["GET /api/status/series"]
  poll[poll every 1s]
  chart[Chart.js canvas]
  jsonl --> api --> poll --> chart
```

## 1. Backend: series API

In [`web/app.py`](web/app.py):

- Add `_tail_jsonl_events(path, max_lines=320) -> list[dict]` — efficient end-of-file read (chunked seek), parse last N JSON objects.
- Add `_active_output_path()` reuse if already present from delete work; else extract from collector cmdline.
- `GET /api/status/series?window_s=300`:
  - Auth required; if not running → `{ok:true, running:false, points:[]}`.
  - Tail active JSONL; keep points with `created_at` within the last `window_s` (default 300, clamp 60–900).
  - Return slim points only:

```json
{
  "ok": true,
  "running": true,
  "window_s": 300,
  "calib_offset": 120,
  "points": [
    {
      "t": "2026-09-11T14:00:01.000Z",
      "dba": 62.3,
      "l90_rel": 41.2,
      "yamnet": "Vehicle",
      "gated": false,
      "clap_status": "triggered",
      "clap": "truck horn"
    }
  ]
}
```

  - `l90_rel = ambient_noise_floor_dbfs + calib_offset` when preprocess present; else `null`.
  - Omit bulky `spectrum` / full `predictions` from the payload.

## 2. Frontend: chart in Status card

In [`web/templates/index.html`](web/templates/index.html):

- Below the existing stat grid, add a card section: `<canvas id="live-loudness-chart">`, short legend (dBA / Gate L90 / YAMNet / CLAP), empty state when idle.
- Load Chart.js via CDN script tag.
- Chart config:
  - X: time (linear from `Date.parse(t)`), fixed window ending at “now” or last point.
  - Y: auto-scale with modest padding (e.g. min/max of visible series ± a few dB).
  - Line datasets: `dBA`, `Gate L90 (rel.)`.
  - Scatter datasets: YAMNet change-points, CLAP triggers; plugin or custom `afterDraw` for short label text above points (truncate long labels).
- Client-side derive YAMNet markers from consecutive points where `yamnet` changes and `!gated`.
- Extend `pollStatus` (or a sibling `pollSeries` on the same 1 s timer): fetch `/api/status/series`, update chart datasets; clear chart when `running:false`.
- Keep existing numeric stats (`last_dba`, `last_label`); optionally show last CLAP label in a fifth stat if present on latest point.

## 3. Docs

Brief README note under Web UI features: live 5‑minute loudness chart with gate L90 (relative) and YAMNet/CLAP markers.

## Out of scope

- True A-weighted L90 emitted by the collector.
- Markers on every YAMNet chunk.
- Live audio waveform / spectrogram.
- Chart when no run is active (empty state only).
- Changing collector JSONL schema for this feature.

## Verify

- Start a short run; chart fills within a few seconds; L90 line appears after ambient buffer warms.
- Speak/noise near mic → dBA line moves; gate open → YAMNet label markers on label changes.
- With CLAP enabled + trigger → CLAP marker appears only on `triggered` rows.
- Refresh mid-run → series backfills from JSONL tail.
- Stop run → chart clears / idle empty state.
