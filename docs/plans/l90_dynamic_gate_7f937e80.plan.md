---
name: L90 dynamic gate
overview: "Replace fixed day/night gate presets with an L90-style dynamic gate: a 300-chunk rolling buffer of all post-HPF RMS levels, 10th-percentile ambient floor, +8 dB open threshold, 3 dB hysteresis — with per-chunk thresholds written to JSONL metadata."
todos:
  - id: dynamic-gate-core
    content: Implement L90 rolling buffer, dynamic thresholds, and metadata in core/yamnet_preprocess.py
    status: completed
  - id: remove-presets
    content: Delete core/gate_presets.py and unwind preset wiring from web/app.py and index.html
    status: completed
  - id: cli-main
    content: Replace fixed gate CLI flags with sensitivity/hysteresis/window flags in main.py
    status: completed
  - id: tests
    content: Update test_yamnet_preprocess.py; remove test_gate_presets.py; add L90 spike/warmup/hysteresis tests
    status: completed
  - id: docs
    content: Update README JSONL schema, flags table, and web UI feature list
    status: completed
isProject: false
---

# L90 Dynamic Silence Gate

## Goal

Replace preset-based fixed thresholds with a **statistical background floor (L90)** that adapts to urban conditions without being skewed by passing vehicles. Peaks stay in the buffer but the **10th percentile** ignores them when setting the gate.

## Current state

- Gate logic lives in [`core/yamnet_preprocess.py`](core/yamnet_preprocess.py): fixed `silence_gate_open_dbfs` / `silence_gate_close_dbfs` + hysteresis state `_gate_open`.
- Day/night presets in [`core/gate_presets.py`](core/gate_presets.py), wired through [`web/app.py`](web/app.py), [`web/templates/index.html`](web/templates/index.html), and CLI flags in [`main.py`](main.py).
- Chunk duration is **0.975 s** ([`core/audio_constants.py`](core/audio_constants.py)), so 300 chunks ≈ 5 minutes.

## Algorithm (per chunk)

```mermaid
flowchart TD
    pcm[Raw PCM 48kHz] --> hpf[High-pass 175 Hz]
    hpf --> rms[raw_rms_dbfs]
    rms --> floor["ambient_noise_floor = P10(buffer)"]
    floor --> open["open = floor + 8 dB"]
    open --> close["close = open - 3 dB"]
    close --> hysteresis[Hysteresis gate decision]
    hysteresis --> append[Append raw_rms_dbfs to 300-chunk deque]
    hysteresis -->|gated| silence[Synthetic Silence predictions]
    hysteresis -->|open| yamnet[Normalize + YAMNet]
```

**Order matters:** compute floor and thresholds from the buffer **before** appending the current chunk, then append after the decision. This avoids the current sample influencing its own threshold.

**Warmup (0–300 chunks):** `numpy.percentile` over however many samples exist (1…299). No special “discard until full” path — partial buffer percentile is the initialization behavior you requested.

**Empty buffer bootstrap (chunk 0):** if `len(buffer) == 0`, set `ambient_noise_floor = raw_rms_dbfs` so the first chunk is always gated (open = raw + 8 > raw).

## Core changes — [`core/yamnet_preprocess.py`](core/yamnet_preprocess.py)

Replace fixed threshold fields with tunable dynamic-gate parameters:

| Parameter | Default | Meaning |
|---|---|---|
| `ambient_window_chunks` | `300` | 5-minute rolling history |
| `gate_sensitivity_db` | `8.0` | Open offset above L90 floor |
| `gate_hysteresis_db` | `3.0` | Close = open − hysteresis |
| `ambient_percentile` | `10.0` | L90 floor (10th percentile) |

Add state:

- `_ambient_rms_dbfs: deque[float]` with `maxlen=ambient_window_chunks`
- Per-chunk computed values stored for metadata: `ambient_noise_floor_dbfs`, `silence_gate_open_dbfs`, `silence_gate_close_dbfs`

Refactor `_update_gate(raw_rms_dbfs)` → `_compute_thresholds(raw_rms_dbfs) -> tuple[floor, open, close]` + `_apply_gate(raw_rms_dbfs, open, close) -> bool`, then append to deque at end of `prepare()`.

**Remove:** `silence_gate_open_dbfs` / `silence_gate_close_dbfs` as constructor config, `gate_preset`, and `DEFAULT_SILENCE_GATE_*` as user-facing defaults (keep internal computed values only).

**JSONL metadata** (extend `_metadata()`):

```json
"gate_mode": "dynamic_l90",
"ambient_noise_floor_dbfs": -78.2,
"ambient_sample_count": 145,
"ambient_window_chunks": 300,
"ambient_percentile": 10,
"gate_sensitivity_db": 8,
"gate_hysteresis_db": 3,
"silence_gate_open_dbfs": -70.2,
"silence_gate_close_dbfs": -73.2,
"gate_open": true,
"gated": false
```

Keep `silence_gate_open_dbfs` / `silence_gate_close_dbfs` field names so downstream analysis stays compatible — values are now **per-chunk dynamic**, not static run config.

## Remove preset system

Delete and unwind:

- [`core/gate_presets.py`](core/gate_presets.py)
- [`tests/test_gate_presets.py`](tests/test_gate_presets.py)
- [`web/app.py`](web/app.py): imports, `gate_presets` context, `/api/gate-presets`, preset resolution in `/api/start`
- [`web/templates/index.html`](web/templates/index.html): preset dropdown, preset editor form, related error/success banners

## CLI — [`main.py`](main.py)

**Remove flags:**

- `--yamnet-silence-gate-dbfs`
- `--yamnet-silence-gate-close-dbfs`
- `--yamnet-gate-preset`

**Add flags:**

- `--yamnet-gate-sensitivity-db` (default `8`)
- `--yamnet-gate-hysteresis-db` (default `3`)
- `--yamnet-gate-ambient-chunks` (default `300`)

Optional: `--yamnet-gate-percentile` (default `10`) for future tuning without code changes.

Update startup log line to print dynamic-gate config instead of fixed open/close dBFS.

## Web UI — [`web/app.py`](web/app.py) + [`web/templates/index.html`](web/templates/index.html)

Replace preset UI with a single optional field on the start form:

- **Gate sensitivity (dB above ambient)** — default `8`, passed as `--yamnet-gate-sensitivity-db`

Hysteresis (3 dB) and window (300 chunks) stay as code defaults for now; document in UI helper text. Advanced tuning can be added later via `.env` if needed.

## Tests — [`tests/test_yamnet_preprocess.py`](tests/test_yamnet_preprocess.py)

Update existing tests that pass fixed `-60/-63` thresholds to use dynamic defaults or inject low sensitivity for deterministic behavior.

Add focused tests:

1. **`test_l90_ignores_spikes`** — buffer of mostly `-80 dBFS` with a few `-50 dBFS` spikes; floor stays near `-80`, not pulled up to `-50`.
2. **`test_dynamic_open_close_offsets`** — verify `open = floor + 8`, `close = open - 3` in metadata.
3. **`test_warmup_partial_buffer`** — after N chunks (`N < 300`), `ambient_sample_count == N` and floor is P10 of those N values.
4. **`test_hysteresis_with_dynamic_thresholds`** — gate stays open in dead band, closes below dynamic close.
5. **`test_first_chunk_bootstraps_and_gates`** — chunk 0 is gated.

## Docs — [`README.md`](README.md)

- Replace day/night preset section with L90 dynamic gate explanation.
- Update JSONL example and flags table.
- Note: L90 = level exceeded 90% of the time = 10th percentile of the rolling window.

## Deployment note

After implementation, sync to Pi:

- `core/yamnet_preprocess.py`, `main.py`, `web/app.py`, `web/templates/index.html`
- Remove orphaned `core/gate_presets.py` on Pi if present
- `sudo systemctl restart urban-sound-web`

No changes to Branch A (loudness) or Branch C (spectrum).
