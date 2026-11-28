---
name: YAMNet dynamic preprocess
overview: "Assess current Branch B against industry YAMNet preprocessing practices, then replace fixed `--yamnet-gain` with a stateful dynamic pipeline: HPF, RMS normalization with peak safety limiter, gain smoothing over 3–5 chunks, and a silence gate — without touching loudness or spectrum branches."
todos:
  - id: yamnet-preprocess-module
    content: Create core/yamnet_preprocess.py with HPF, silence gate, smoothed RMS normalize, peak limiter, resample
    status: completed
  - id: main-wire
    content: Remove --yamnet-gain from main.py; wire YamnetPreprocessor into stream_live()
    status: completed
  - id: events-metadata
    content: Add yamnet_preprocess metadata to core/events.py JSONL schema
    status: completed
  - id: web-ui-cleanup
    content: Remove YAMNET gain from web UI and .env.example; update defaults in web/app.py
    status: completed
  - id: tests
    content: Add tests/test_yamnet_preprocess.py
    status: completed
  - id: readme
    content: Update README Branch B documentation
    status: completed
isProject: false
---

# YAMNet Branch B: current state vs best practices

## How your code maps to each practice

| Practice | Current Branch B | Verdict |
|---|---|---|
| **1. Dynamic loudness normalization** | Fixed `--yamnet-gain` (default **15.0**) applied after resample; hard `clip(-1, 1)` | **Not aligned** — no per-chunk RMS/peak targeting, no safety limiter before clip |
| **2. High-pass filter (150–200 Hz)** | None on YAMNet path | **Missing** — wind/rumble can dominate headroom before gain |
| **3. Gain smoothing (3–5 s window)** | Same fixed gain every ~0.975 s chunk | **Missing** — no sliding-window gain; risk of chunk-to-chunk pumping if dynamic gain were added naively |
| **4. Silence gate (noise floor)** | YAMNet always runs; quiet chunks boosted by fixed gain → hallucinations | **Missing** — [`chunk_stats()`](core/pcm.py) exists but is unused on Branch B |
| **5. float32 @ 16 kHz in [-1, 1]** | **Correct** — [`int32_frames_to_float32()`](core/pcm.py) → [`to_yamnet_waveform()`](core/resampler.py) → [`YamnetTFLiteClassifier.predict()`](core/classifier_tflite.py) | **Already aligned** |

### What you already do well (keep as-is)

```text
ALSA S32_LE → int32 >> 8 / 2^23 → float32 [-1,1]   ✓  (practice 5)
resample_poly 48 kHz → 16 kHz, 15 600 samples       ✓  (practice 5)
float32 into TFLite                                 ✓  (practice 5)
```

Branches A (loudness) and C (spectrum) correctly stay **ungained** — changes below are **Branch B only**.

### Current Branch B (simplified)

```mermaid
flowchart LR
    pcm[PCM float32 48kHz]
    resample[resample_poly]
    fixedGain["× fixed yamnet_gain"]
    clip[clip to -1,1]
    yamnet[YAMNet TFLite]

    pcm --> resample --> fixedGain --> clip --> yamnet
```

---

## Target Branch B pipeline

Replace fixed gain entirely (**your choice: dynamic-only**).

```mermaid
flowchart LR
    pcm[PCM float32 48kHz ungained]
    hpf["Butterworth HPF 2nd order ~175 Hz"]
    gate{raw RMS below gate?}
    silence[Return Silence labels]
    smooth["Gain from 5-chunk RMS window"]
    norm["RMS normalize to target + peak limiter"]
    resample[resample_poly to 16 kHz]
    yamnet[YAMNet TFLite]

    pcm --> hpf
    hpf --> gate
    gate -->|yes| silence
    gate -->|no| smooth --> norm --> resample --> yamnet
```

**Processing order rationale:** HPF at **48 kHz** (native rate, before downsampling) removes wind/DC that would otherwise pollute RMS measurement and survive aliasing into 16 kHz.

---

## Implementation plan

### 1. New module: [`core/yamnet_preprocess.py`](core/yamnet_preprocess.py)

Stateful `YamnetPreprocessor` (mirrors [`LoudnessEngine`](core/loudness.py) pattern):

| Step | Implementation |
|---|---|
| **HPF** | `scipy.signal.butter(2, fc, btype='high', fs=48000, output='sos')` + `sosfilt` with persistent `zi` |
| **Silence gate** | RMS of HPF output (pre-normalization); if `< -60 dBFS` → return gated result, skip TFLite |
| **Gain smoothing** | Ring buffer of last **5 chunks** (~4.9 s) of HPF RMS; gain computed from **smoothed RMS**, applied to **current chunk** |
| **RMS normalize** | Target **-23 dBFS** linear ≈ `10^(-23/20)` ≈ 0.071; `gain = target / rms_smoothed` |
| **Peak safety limiter** | If `peak * gain > 0.9`, cap `gain = 0.9 / peak` (peak target -1 dBFS ≈ 0.894; use **0.9**) |
| **Resample** | Move resample call here (or call existing [`to_yamnet_waveform(..., gain=1.0)`](core/resampler.py) after normalization at 48k — prefer normalize at 48k then downsample) |

**Defaults (CLI-configurable):**

| Parameter | Default |
|---|---|
| HPF cutoff | 175 Hz |
| RMS target | -23 dBFS |
| Peak ceiling | 0.9 linear (-1 dBFS) |
| Silence gate | -60 dBFS (pre-gain RMS) |
| Smoothing window | 5 chunks |

**Return value** from `prepare_chunk(pcm) -> YamnetPrepResult`:

- `waveform_16k: np.ndarray | None` (None if gated)
- `gated: bool`
- `applied_gain: float`
- `raw_rms_dbfs: float` (post-HPF, pre-gain)
- `smoothed_rms_dbfs: float`

**Silence short-circuit:** return synthetic predictions `[{"label": "Silence", "confidence": 1.0}, ...]` without invoking TFLite (matches YAMNet's existing Silence class).

### 2. Simplify [`core/resampler.py`](core/resampler.py)

- Keep `to_yamnet_waveform()` for resample-only (`gain=1.0` always on Branch B path).
- Remove fixed-gain logic from the YAMNet path (or deprecate `gain` param internally — resample only).

### 3. Wire [`main.py`](main.py)

- Remove `--yamnet-gain` argument entirely.
- Instantiate `YamnetPreprocessor` once in `stream_live()`.
- Replace:

```python
waveform = to_yamnet_waveform(pcm, gain=yamnet_gain)
predictions = classifier.predict(waveform)
```

with:

```python
prep = yamnet_preprocessor.prepare(pcm)
predictions = (
    silence_predictions()
    if prep.gated
    else classifier.predict(prep.waveform_16k)
)
```

- Add optional CLI tuning flags (or `.env` vars): `--yamnet-hpf-hz`, `--yamnet-target-dbfs`, `--yamnet-silence-gate-dbfs`, `--yamnet-gain-smooth-chunks`.

### 4. JSONL metadata — [`core/events.py`](core/events.py)

Add optional Branch B diagnostics (small, useful for tuning):

```json
"yamnet_preprocess": {
  "gated": false,
  "applied_gain": 4.2,
  "raw_rms_dbfs": -42.1,
  "smoothed_rms_dbfs": -41.8,
  "hpf_hz": 175,
  "target_dbfs": -23
}
```

Existing `top_label`, `predictions`, `model_name` unchanged.

### 5. Web UI — [`web/app.py`](web/app.py), [`web/templates/index.html`](web/templates/index.html)

- **Remove** YAMNet gain input from start form (no longer meaningful).
- Optionally show read-only `applied_gain` / `gated` from latest event in status poll (nice-to-have; can defer to phase 2).
- Remove `YAMNET_GAIN` from [`.env.example`](.env.example) or repurpose as preprocessor defaults.

### 6. Tests — [`tests/test_yamnet_preprocess.py`](tests/test_yamnet_preprocess.py)

- Silence: near-zero PCM → `gated=True`, no waveform
- Tone at 1 kHz: HPF passes, gain brings RMS near target
- Low 50 Hz tone: HPF attenuates; less spurious boost
- Peak limiter: impulse-like peak → `applied_gain` capped, output peak ≤ 0.9
- Smoothing: sudden RMS drop does not instantly max out gain (compare chunk 1 vs chunk 5)

### 7. Docs — [`README.md`](README.md)

- Document new Branch B pipeline and removed `--yamnet-gain`
- Explain silence gate and why fixed gain caused Gain-20 hallucinations
- Note: loudness/spectrum unchanged; only classifier input changes

---

## What we are NOT changing

- Branch A loudness / `dBA_spl` (still A-weighted, ungained)
- Branch C spectrum (Z + A, ungained)
- PCM alignment ([`core/pcm.py`](core/pcm.py))
- TFLite model / class map

---

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| HPF + normalize adds CPU per chunk | HPF IIR is cheap (~same order as A-weighting); benchmark on Pi 4; still 1× YAMNet |
| Stateful filter transients at run start | Initialize `zi` like `LoudnessEngine`; first 1–2 chunks may be soft — acceptable |
| Silence gate too aggressive | Make threshold configurable; log `% gated` in heartbeat |
| `-23 dBFS` target wrong for your mic | Expose `--yamnet-target-dbfs`; tune with field data |
| Web UI users expect gain knob | Remove field; document dynamic behavior |

---

## Suggested tuning workflow after deploy

1. Run 10 min indoors — confirm `% gated` reasonable, no constant hallucinations
2. Run at window with traffic — compare labels vs old fixed-gain JSONL
3. Inspect `yamnet_preprocess.applied_gain` distribution (expect ~1–10, not fixed 15)
4. If wind-heavy site, try HPF 200 Hz; if speech weak, try -20 dBFS target
