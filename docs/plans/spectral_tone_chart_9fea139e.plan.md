---
name: Spectral tone chart
overview: "Surface A-weighted spectral centroid and existing low/mid/high energy shares on live and Inspect charts: color the dBA line by frequency balance, and add a Spectrum status widget labeled Dark / Mid / Bright (timbre, not ML sound types)."
todos:
  - id: slim-spectrum
    content: Add A-weighted centroid_hz + spectrum band percents to slim_event_point, downsample, /api/status
    status: completed
  - id: chart-color
    content: Chart.js segment coloring + shared hzToColor; wire live + Inspect dBA series
    status: completed
  - id: spectrum-widget
    content: Spectrum status widget on Record; matching readout on Inspect scrub/detail
    status: completed
  - id: tests-docs
    content: Slim-point unit test + brief README note
    status: completed
isProject: false
---

# Spectral line coloring + Spectrum widget

## Decisions (locked)

- **Reuse** existing spectrum bands from [`core/spectrum.py`](core/spectrum.py): low `31.5–500`, mid `500–2000`, high `2000–16000` Hz (`energy_pct`).
- **A-weighted only** (`spectrum.a.centroid_hz`, `spectrum.a.energy_pct`).
- **UI names avoid ML-label confusion** (these describe *frequency balance / timbre*, not *what* made the sound):
  - **Dark** ← low (`energy_pct.low`) — more energy below ~500 Hz
  - **Mid** ← mid (`energy_pct.mid`) — more energy ~500 Hz–2 kHz
  - **Bright** ← high (`energy_pct.high`) — more energy above ~2 kHz
- Widget title: **Spectrum** (not a classifier label).
- Short hint under the widget / chart legend: “Frequency balance (A-weighted), not a sound type.”
- Dominant label = `argmax(energy_pct)` mapped to Dark / Mid / Bright.
- No change to Welch / 1/3-octave computation; only plumb slim fields into chart APIs + UI.
- If spectrum was disabled or missing on a chunk: keep solid accent color; widget shows `—`.

## Data plumbing

Today [`slim_event_point`](core/recording_overview.py) drops `spectrum`. Extend it to attach compact A-weighted fields only:

```python
# when spectrum.a present:
"centroid_hz": float,
"spectrum_bands": {"dark": pct_low, "mid": pct_mid, "bright": pct_high}
```

API/UI keys use `dark` / `mid` / `bright` so product language stays consistent; values still come from stored `low` / `mid` / `high`.

Also:

- Preserve them through [`downsample_points`](core/recording_overview.py) (when keeping the max-dBA sample in a bucket, keep its centroid/bands).
- `/api/status/series` already uses slim points → live chart gets them automatically.
- `/api/status`: add `last_centroid_hz` + `last_spectrum_bands` for the header widget.
- Inspect overview slim `scrub_points` / `points` pick up the same fields after the slim change.

Payload stays tiny (no `levels_db` / peaks).

## Shared front-end helpers ([`web/templates/index.html`](web/templates/index.html))

Add:

- `hzToColor(centroidHz)` — log-map Hz (~80…8k) across indigo → teal → amber (`#6366F1` → `#10B981` → `#EAB308`).
- `dominantSpectrumBand(bands)` → `"dark"|"mid"|"bright"|null`.
- `SPECTRUM_COLORS` / `SPECTRUM_LABELS` (`Dark` / `Mid` / `Bright`).

Chart.js 4: color the **dBA line only** via `segment: { borderColor(ctx) { … } }` using point `centroid_hz`. Store `centroid_hz` on each `{x,y,centroid_hz}` in `updateLoudnessChart` and `buildOverviewSeries`.

Update `applyLoudnessDatasetColors` so theme refresh does **not** wipe segment coloring (accent only as fallback when no centroid).

Legend: gradient swatch for dBA + “colored by spectrum (A-weighted)” plus Dark/Mid/Bright color keys.

## Feature A — both charts

- **Live** [`updateLoudnessChart`](web/templates/index.html): centroid on dBA points; segment coloring in `ensureLoudnessChart`.
- **Inspect** [`buildOverviewSeries`](web/templates/index.html) + `ensureOverviewChart`: same.
- L90 / YAMNet / CLAP unchanged.

## Feature B — Spectrum widget

**Record status card** (`.stat-grid`): add a cell:

- Label: **Spectrum**
- Value: `DARK` / `MID` / `BRIGHT` (or `—`)
- Mini 3-segment bar (`dark|mid|bright` %), CSS width transition ~0.25s
- Hint: frequency balance, not a sound type
- Update from `/api/status` in `pollStatus`

**Inspect**: same Dark/Mid/Bright readout for the scrubbed point in overview detail (or a compact bar in the overview head).

## Graceful degradation

- No spectrum in JSONL / `--no-spectrum`: charts as today; Spectrum shows `—`.
- Missing centroid on a segment: fall back to accent.

## Tests / docs

- Unit test: slim extracts A-weighted centroid + dark/mid/bright percents; ignores Z; missing spectrum → no fields.
- README: Spectrum widget = Dark/Mid/Bright from existing L/M/H A-weighted shares (timbre balance, distinct from YAMNet/CLAP labels); dBA line colored by centroid.

## Out of scope

- Changing band Hz cutoffs
- Full spectrogram / 1/3-octave strip
- Recoloring Gate L90
- Event-like names (Rumble / Voice / Hiss / etc.)
