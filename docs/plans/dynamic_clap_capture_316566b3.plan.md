---
name: Dynamic CLAP Capture
overview: "Replace fixed 7+3 HybridClapCapture with YAMNet-armed, energy-sliced event capture: retroactive onset from a short PCM+telemetry ring, forward offset until gate/energy settles (max 7s), then existing repeatpad for CLAP."
todos:
  - id: event-buffer
    content: Add PCM+telemetry lookback buffer (default 4s) for retroactive onset
    status: completed
  - id: dynamic-capture
    content: Refactor HybridClapCapture into IDLE→onset→offset→READY state machine (max 7s, settle=2)
    status: completed
  - id: main-wire
    content: Wire main.py arm/append/ready path + clap_meta window fields
    status: completed
  - id: config-ui
    content: Replace pre/post roll with lookback/pad/settle/max_event in config, API, Triggers UI, README
    status: completed
  - id: tests
    content: "Unit tests: short clip+repeatpad, 7s cap, retroactive T_start, settle offset"
    status: completed
isProject: false
---

# Dynamic CLAP capture (Trigger-on-Label, Slice-on-Energy)

## Context

Today CLAP arms on YAMNet label / ambiguous+dBA ([`core/clap_trigger.py`](core/clap_trigger.py)), then [`HybridClapCapture`](core/clap_capture.py) always takes **7 s pre + 3 s post** from [`AudioRingBuffer`](core/audio_ring_buffer.py). [`pad_or_truncate`](core/clap_preprocess.py) already implements **`repeatpad`** (tile short clips to 480 000 samples / 10 s). There is **no CLAP worker queue** — inference stays **inline** in [`main.py`](main.py) when the job is ready.

Your morning JSONL (`morning-2026-09-19T08-33Z.jsonl`) is telemetry-only (no PCM/CLAP fields) but confirms gate runs are variable-length (~median 6 s open), so fixed 7+3 is a poor event window. Use it as a **telemetry oracle** for offline onset/offset unit tests; live PCM tests stay synthetic.

```mermaid
stateDiagram-v2
  [*] --> IDLE
  IDLE --> RETROACTIVE_ONSET: YAMNet arm
  RETROACTIVE_ONSET --> CAPTURING_OFFSET: T_start resolved
  CAPTURING_OFFSET --> READY: T_end or max 7s
  READY --> IDLE: inline CLAP then clear
  IDLE --> IDLE: gated / cooldown / no_match
```

## Chosen behavior (locked)

- **Arm:** unchanged YAMNet gatekeeper (`evaluate_arm`).
- **Slice:** energy/gate boundaries, not fixed rolls.
- **Ring history:** **4.0 s** default (within your 3–5 s range) of PCM + per-chunk telemetry.
- **Pre-onset pad:** **150 ms** before detected onset.
- **Offset:** gate closed **or** level back near ambient for **2 consecutive chunks**.
- **Hard cap:** **7.0 s** of event audio (then READY even if still open).
- **CLAP input:** extracted slice → existing `repeatpad` / truncate in `extract_clap_features` (still 10 s model input).
- **Long events:** if capped at 7 s while still open, keep captured `[T_start, T_start+7s]` (onset-aligned), not “last 7 s of ambient pre-roll.”

## Implementation

### 1. Telemetry-aware ring

Extend or wrap [`AudioRingBuffer`](core/audio_ring_buffer.py) (prefer a small new helper in [`core/clap_capture.py`](core/clap_capture.py) or `core/clap_event_buffer.py`) to store aligned frames:

- `pcm` (float32 mono @ 48 kHz)
- `gate_open: bool`
- `dBA_spl: float`
- `raw_rms_dbfs: float | None`
- `ambient_noise_floor_dbfs: float | None` (from `yamnet_preprocess`)
- chunk index / monotonic time for debug meta

Capacity ≈ `lookback_seconds * CAPTURE_SAMPLE_RATE` samples, with telemetry at **chunk** granularity (~0.975 s) while PCM stays sample-accurate. Onset search walks chunk telemetry backward, then maps to sample index + 150 ms pad.

### 2. Replace `HybridClapCapture` state machine

Refactor [`core/clap_capture.py`](core/clap_capture.py) (keep name as alias during migration or rename to `DynamicClapCapture` and update imports):

| State | Behavior |
|--------|----------|
| `IDLE` | Append every chunk to ring; no active job |
| `RETROACTIVE_ONSET` | On arm: walk lookback for first `gate_open==True` in this open run, else first chunk where `dBA_spl` rises above ambient+margin; apply 150 ms pad; seed job PCM from ring `[T_start … now]` |
| `CAPTURING_OFFSET` | Append live PCM; track consecutive “settled” chunks (gate closed **or** dBA/RMS near ambient); end after 2; also end at **7.0 s** from `T_start` |
| `READY` | `waveform()` returns slice; `main.py` runs `ClapClassifier.predict` (HPF + peak-norm + `extract_clap_features` / repeatpad) |

Expose: `active`, `ready`, `start_from_trigger(...)`, `append_chunk(pcm, telemetry)`, `waveform()`, `clear()`, plus meta (`t_start_reason`, `event_seconds`, `capped`, `window: "dynamic_energy"`).

### 3. Wire `main.py`

In the CLAP block (~L416–690):

- Size ring to lookback (≈4–5 s), not `max(10, pre_roll+1)`.
- On arm: call dynamic start (retroactive onset) instead of `clap_ring.last_n(pre_samples)`.
- While capturing: `append_chunk` with gate/dBA/RMS from loudness + `prep.metadata`.
- On `ready`: same inline `predict` path; update `clap_meta` (`window`, `event_seconds`, drop hybrid pre/post fields).

Keep cooldown measured from arm time.

### 4. Config + web Triggers UI

Replace `pre_roll_seconds` / `post_roll_seconds` in [`ClapTriggerConfig`](core/clap_trigger.py), [`config/clap_triggers.json`](config/clap_triggers.json), [`web/app.py`](web/app.py) GET/PUT, and Triggers tab in [`web/templates/index.html`](web/templates/index.html) with:

- `lookback_seconds` (default 4.0)
- `pre_onset_pad_ms` (default 150)
- `end_settle_chunks` (default 2)
- `max_event_seconds` (default 7.0)
- `onset_dba_margin_db` (default ~3 — dBA above ambient for onset fallback)

Migrate: if old JSON still has pre/post only, ignore them and use defaults (log once).

Update README CLAP section (hybrid 7+3 → dynamic energy slice + repeatpad).

### 5. Tests

Expand [`tests/test_clap.py`](tests/test_clap.py):

- **Short transient (&lt;1 s):** onset near trigger → slice short → `pad_or_truncate(..., repeatpad)` length 480 000, content tiled.
- **Max duration:** sustained open &gt;7 s → READY at 7 s, `capped=True`.
- **Retroactive `T_start`:** buffer has closed…closed, open, open, trigger on later chunk → `T_start` at first open (+ pad), not at trigger chunk.
- **Settle end:** two consecutive closed (or below-ambient) chunks after trigger → READY before max.
- **Arm policy unchanged:** gated / cooldown / no_match still skip (`evaluate_arm` tests stay).
- Optional: replay gate/dBA sequences inspired by the morning JSONL open-run stats (no PCM required).

Do **not** require the external JSONL in CI; keep fixtures in-test.

## Out of scope

- Async CLAP worker/queue (stay inline).
- Arming on every gate-open without YAMNet.
- Changing CLAP prompt set or ONNX model input length (still 10 s via repeatpad).
- Report-page event segmentation ([`core/report/segment.py`](core/report/segment.py)) — separate post-hoc path.
