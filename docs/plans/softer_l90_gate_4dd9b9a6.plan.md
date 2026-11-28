---
name: Softer L90 gate
overview: Tune the L90 dynamic silence gate to recover daytime near-misses and nighttime transients by lowering sensitivity to +5 dB, adding a ΔRMS derivative open trigger, and evaluating open/close against peak 200 ms sub-window RMS while keeping the ambient floor on full-chunk RMS.
todos:
  - id: gate-core
    content: Change default sensitivity to 5 dB; add subwindow peak RMS + delta trigger + open_reason metadata in yamnet_preprocess.py
    status: completed
  - id: cli
    content: Wire --yamnet-gate-delta-db and --yamnet-gate-subwindow-ms in main.py
    status: completed
  - id: tests
    content: Add unit tests for +5 open, delta bypass, and 200ms impulse detection
    status: completed
  - id: docs
    content: Update README defaults and yamnet_preprocess field docs
    status: completed
isProject: false
---

# Soften L90 Gate + Transient Triggers

## Problem (from your logs)

Absolute open at **floor + 8 dB** is too high for urban monitoring:

- Daytime: many chunks sit +3…+7.9 dB above L90 and stay gated (~41% near-miss).
- Night: short impulses raise energy for part of the 0.975 s frame, but **full-chunk RMS** often stays under +8 dB, so the gate never opens.

## Approach

Keep the existing L90 floor + hysteresis design in [`core/yamnet_preprocess.py`](core/yamnet_preprocess.py). Change **defaults** and add two detection paths that can force/open the gate without abandoning L90.

```mermaid
flowchart TD
    hpf[HPF 175 Hz] --> fullRms["full_chunk_rms_dbfs"]
    hpf --> subRms["peak 200ms subwindow rms_dbfs"]
    fullRms --> l90["L90 floor from 300-chunk buffer"]
    l90 --> absOpen["open = floor + 5"]
    absOpen --> absClose["close = open - 3 = floor + 2"]
    subRms --> absDecide[Absolute hysteresis vs open/close]
    subRms --> delta["delta = subRms_t - subRms_t-1"]
    delta -->|"delta >= 4 dB"| forceOpen[Force gate open]
    absDecide --> gateState[Gate state]
    forceOpen --> gateState
    fullRms --> appendL90[Append to L90 buffer]
```

### 1. Lower absolute sensitivity (defaults)

| Parameter | Today | New default |
|---|---|---|
| `gate_sensitivity_db` (open above floor) | 8 | **5** |
| `gate_hysteresis_db` | 3 | **3** (unchanged) |
| Effective close above floor | +5 | **+2** |

Update `DEFAULT_GATE_SENSITIVITY_DB` in [`core/yamnet_preprocess.py`](core/yamnet_preprocess.py). Web UI and CLI already read that constant, so the start-form default becomes 5 automatically.

### 2. Derivative trigger (ΔRMS)

Track previous chunk’s **gate level** (`_prev_gate_level_dbfs`).

If `gate_level_dbfs - prev >= gate_delta_db` (default **4.0**):

- Force `_gate_open = True` for this chunk (bypass absolute open).
- Normal close hysteresis still applies afterward (must fall below close to re-gate).

New config / CLI:

- `--yamnet-gate-delta-db` (default `4.0`; set `0` to disable)

### 3. Peak 200 ms sub-window RMS for open/close (and delta)

Do **not** replace full-chunk RMS for the L90 floor (ambient should stay stable). Split responsibilities:

| Metric | Use |
|---|---|
| Full-chunk post-HPF RMS | L90 buffer + existing `raw_rms_dbfs` field |
| Max RMS over non-overlapping **200 ms** sub-windows | Absolute open/close comparison + ΔRMS |

At 48 kHz, 200 ms = 9600 samples; a ~0.975 s chunk yields ~4 full windows (ignore a short remainder, or include a final partial window if ≥100 ms — implement: non-overlapping windows of `subwindow_samples`, drop trailing remainder shorter than half a window).

New config / CLI:

- `--yamnet-gate-subwindow-ms` (default `200`; `0` = use full-chunk level only, for A/B)

### 4. Gate decision order in `prepare()`

After HPF:

1. Compute `raw_rms_dbfs` (full chunk) and `gate_level_dbfs` (peak sub-window, or full chunk if subwindow disabled).
2. Compute L90 floor from ambient buffer (pre-append), then `open` / `close`.
3. Apply hysteresis using `gate_level_dbfs`.
4. If not open and delta ≥ threshold → force open; record reason.
5. Append **full-chunk** `raw_rms_dbfs` to L90 buffer.
6. Store `gate_level` as `_prev_gate_level_dbfs`.

### 5. JSONL metadata additions

Extend `yamnet_preprocess` (keep existing fields):

```json
"gate_sensitivity_db": 5,
"gate_hysteresis_db": 3,
"gate_delta_db": 4,
"gate_subwindow_ms": 200,
"gate_level_dbfs": -71.2,
"delta_rms_dbfs": 5.1,
"gate_open_reason": "delta"
```

`gate_open_reason` values: `closed` | `l90` | `delta` | `hold` (open and still above close / in dead band).

Useful later to quantify how many nighttime opens came from ΔRMS vs absolute L90.

### 6. Tests ([`tests/test_yamnet_preprocess.py`](tests/test_yamnet_preprocess.py))

- Defaults: open = floor+5, close = floor+2.
- Near-miss: level at floor+6 opens (would have failed at +8).
- Delta: jump ≥4 dB opens even when absolute level is below open.
- Sub-window: short loud impulse diluted in full-chunk RMS but max 200 ms window crosses open / contributes to delta.
- L90 buffer still ignores spikes via 10th percentile (existing test stays).

### 7. Docs / UI copy

- README defaults and JSONL field notes.
- Web helper text: sensitivity default 5; mention delta/subwindow are CLI-advanced for now (UI keeps sensitivity only unless you want extra fields later — **plan keeps UI to sensitivity only**).

## Files to touch

- [`core/yamnet_preprocess.py`](core/yamnet_preprocess.py) — core logic + defaults + metadata
- [`main.py`](main.py) — new CLI flags wired into `YamnetPreprocessor`
- [`tests/test_yamnet_preprocess.py`](tests/test_yamnet_preprocess.py)
- [`README.md`](README.md)
- Web template helper text only if it hardcodes “+8” (currently generic; update if needed)

No change to Branch A/C or download filter.
