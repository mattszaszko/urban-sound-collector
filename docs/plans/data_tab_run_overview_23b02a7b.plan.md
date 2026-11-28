---
name: Data tab run overview
overview: "Add a selectable past-run overview on the Data tab: scrubbable loudness timeline synced with optional WAV playback, plus human-impact stats from slim JSONL fields."
todos:
  - id: overview-api
    content: Add GET /api/runs/{file}/overview with summary + slim/downsampled series + markers + has_wav
    status: completed
  - id: overview-ui
    content: "Data tab: selectable run + impact cards + scrubbable Chart.js overview"
    status: completed
  - id: overview-audio
    content: Synced HTML5 WAV player (seek from scrub/playhead; playhead follows playback)
    status: completed
  - id: overview-tests-docs
    content: Unit test for loud-% / percentile helpers; README Data-tab note
    status: completed
isProject: false
---

# Data tab: select run, scrub timeline, audio + noise-impact overview

## Goal

On the **Data** tab, click a past run to open an overview: a **scrubbable** loudness timeline (same visual language as the live chart), **synced WAV playback** when a sibling recording exists, plus a compact **human-impact** summary of loudness, disturbances, and YAMNet/CLAP labels — so you can hear what the metrics describe.

## Locked design choices

- **Loud disturbance %**: share of chunks with **`LAFmax_dB >= threshold`** (default **65**). Threshold editable in the overview UI (range 50–80).
- **Chart series**: `dBA_spl` + Gate L90 (rel. = `ambient_noise_floor_dbfs + 120`), YAMNet label-change markers, CLAP `triggered` markers — same as live chart.
- **Scrubbing**: vertical playhead + range slider; detail strip shows values at the scrubbed chunk.
- **Audio**: if sibling `.wav` exists (`has_wav`), show an HTML5 `<audio>` player under the chart. Scrub/seek and play/pause stay in sync with the playhead.
- **Long runs**: server returns **slim points only** (no `spectrum` / full predictions). If `n > 2000`, chart uses **bucketed downsample** while stats use **all** chunks. Separate full-data `yamnet_markers` / `clap_markers` so labels survive downsampling.

```mermaid
flowchart LR
  row[Select_run_row] --> api["GET /api/runs/file/overview"]
  api --> stats[Summary_stats]
  api --> points[Slim_series]
  api --> hasWav[has_wav]
  stats --> cards[Impact_cards]
  points --> chart[Chart_plus_scrubber]
  chart --> detail[Chunk_detail_strip]
  hasWav --> player[HTML5_audio]
  scrub[Scrub_or_play] --> chart
  scrub --> player
```

## 1. Backend overview API

Add in [`web/app.py`](web/app.py) (reuse `_safe_runs_path`, `_slim_series_point` helpers):

`GET /api/runs/{filename}/overview?loud_threshold=65`

- Auth + path guard; only `.jsonl`.
- Stream-parse every line once; ignore spectrum.
- Return summary + slim `points` + `yamnet_markers` / `clap_markers` + `has_wav` / `wav_name`.
- Include `started_at` / `ended_at` / `duration_s` for audio time mapping.
- Loudness percentiles L10/L50/L90 on `dBA_spl`; YAMNet excludes `gated`; CLAP only `triggered`.
- Downsample chart points when `chunks > 2000` (~1500 buckets).

Existing [`GET /runs/{filename}`](web/app.py) already serves sibling WAVs as `audio/wav`. Ensure **HTTP Range** works for seek (Starlette `FileResponse` supports ranges by default) so long recordings can start mid-file without downloading everything.

## 2. Data tab UI — overview + scrubber

In [`web/templates/index.html`](web/templates/index.html):

- Make each run row **selectable**; highlight selected.
- `#run-overview` panel below the list:
  - Impact cards (duration; mean / L10 / L90 dBA; max LAFmax; **% loud (LAFmax≥T)** with threshold input; gate-open %; YAMNet / CLAP top labels).
  - Chart + scrubber + playhead (Chart.js; click chart to scrub).
  - Detail strip at playhead: time, dBA, LAFmax, YAMNet, CLAP, gated.
- Keep row Download / Delete / ↓ Audio actions.
- Re-fetch overview when loud threshold changes.
- Active-run JSONL: overview allowed (read-only); delete still blocked. If the run is **still recording**, hide or disable playback (WAV header may be incomplete) and show a short note.

## 3. Synced WAV playback

When `has_wav`:

- `<audio controls src="/runs/{wav_name}">` (auth cookie already sent for same-origin).
- **Time base**: audio `t=0` = first JSONL `created_at` / run start; scrub offset seconds = `(playheadTime - started_at)`.
- **Scrub → audio**: on slider/chart scrub (and when not playing), set `audio.currentTime = offsetSec` (clamped to duration).
- **Audio → chart**: on `timeupdate` / `requestAnimationFrame` while playing, move playhead + update detail strip to the nearest overview point.
- **Play from anywhere**: user scrubs, then Play; playback continues from that offset.
- **Pause** stops advancing the playhead (leave playhead where audio paused).
- If no WAV: omit player; scrubber still works for metrics-only review.
- Large files: rely on browser + Range seeks; no waveform rendering this pass.

## 4. Shared helpers / tests / docs

- Keep slim-point + marker logic consistent with live `/api/status/series`.
- Unit test percentile / loud-% helpers on fixture dicts.
- README: Data tab select-run overview, LAFmax loud %, and synced WAV listen-when-recorded.

## Out of scope

- Waveform / spectrogram visualization.
- Multi-run compare.
- Transcoding to Opus/MP3.
- Changing collector JSONL schema.
- Playing audio for a run that is still actively writing the WAV.

## Verify

- Select a run with WAV: chart + player appear; scrub seeks audio; Play from mid-run advances playhead with sound.
- Select a run without WAV: overview works; no player.
- Loud threshold change updates %; stats match offline counts on the sample-style file.
- Long JSONL: downsampled chart, full stats; seeking mid-WAV does not require full download (Range).
- Mobile: stacked layout; audio controls usable.
