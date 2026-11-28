---
name: YAMNet gain sweep
overview: Add a temporary CLI-only `--yamnet-gain-sweep` flag with coarse gain steps (default step 5) so each ~975 ms chunk stays real-time on Pi 4 while keeping spectrum enabled for 10+ hour runs. One ALSA capture, one TFLite model, multiple sequential predicts per chunk.
todos:
  - id: resampler-gain-helper
    content: Add apply_classifier_gain() to core/resampler.py
    status: pending
  - id: cli-sweep-flag
    content: Add --yamnet-gain-sweep range/step parsing (default 0-20 step 5) and wire into stream_live()
    status: pending
  - id: events-schema
    content: Extend build_noise_event() with optional yamnet_gain_sweep array + reference gain for legacy fields
    status: pending
  - id: chunk-timing
    content: Log per-chunk processing ms in sweep mode; warn if exceeding ~900 ms budget
    status: pending
  - id: tests
    content: Add tests/test_gain_sweep.py for range/step parsing, clipping, and multi-predict loop
    status: pending
  - id: readme
    content: Document real-time budget, recommended steps for 10h+spectrum runs, and reversibility
    status: pending
isProject: false
---

# YAMNet multi-gain sweep (CLI, reversible, real-time + spectrum)

## Your constraint: stay within ~975 ms/chunk, keep spectrum, run 10+ hours

The chunk window is fixed at **~0.975 s** ([`core/audio_constants.py`](core/audio_constants.py)). If processing one chunk takes longer than that, the pipeline falls behind capture, ALSA buffers fill, and you lose sync — bad for a 10-hour run.

**You cannot do 21 YAMNet inferences/chunk + spectrum + loudness on Pi 4 and stay real-time.** Coarser gain steps are the right fix.

### Per-chunk CPU budget (Pi 4 estimate)

| Stage | Typical cost |
|---|---|
| Loudness (Branch A) | ~1–5 ms |
| Spectrum Welch (Branch C) | ~20–50 ms |
| Resample once (16 kHz base) | ~5–15 ms |
| **One YAMNet TFLite invoke** | **~30–80 ms** |
| **Total budget** | **~975 ms** |

Rough algebra (conservative):

```text
975 ms  −  ~60 ms (loudness + spectrum + resample)
         ≈  915 ms left for YAMNet

915 / 80 ms per invoke  ≈  11 inferences max (optimistic)
915 / 50 ms per invoke  ≈  18 inferences max (best case)
```

In practice, leave **~100 ms headroom** for OS jitter → target **≤ ~850 ms total processing/chunk**.

| Sweep step | Gains (0–20) | YAMNet calls/chunk | Real-time + spectrum? |
|---|---|---|---|
| **5 (recommended default)** | 0, 5, 10, 15, 20 | **5** | **Yes — safe for 10 h** |
| **4** | 0, 4, 8, 12, 16, 20 | **6** | **Yes — good balance** |
| **2** | 0, 2, 4, …, 20 | **11** | **Borderline** — benchmark on your Pi first |
| **1** | 0, 1, 2, …, 20 | **21** | **No** — will fall behind with spectrum |

**Plan default:** `--yamnet-gain-sweep` → **`0-20:5`** (5 levels).

You can still request finer steps explicitly (`0-20:2`) if a short benchmark on your Pi shows headroom.

---

## 10-hour run sizing

| | Normal run | Sweep step 5 + spectrum |
|---|---|---|
| Events | ~36,000 (1 Hz × 10 h) | Same — stays 1 Hz if real-time |
| Extra JSONL per line | — | ~4 extra gain blocks ≈ +0.8 KB |
| **10 h total (approx.)** | ~100–120 MB | ~130–150 MB |

Well within SD card capacity. No `--rotate-hours` required unless you prefer smaller files.

---

## Architecture (unchanged — still one capture, one model)

```mermaid
flowchart TD
    alsa[Single ALSA capture]
    pcm[One PCM chunk]
    branchA[Loudness + Spectrum once]
    resample["Resample once @ gain=1.0"]
    loop["For each gain in sweep e.g. 0,5,10,15,20"]
    predict[Single TFLite predict]
    jsonl[One JSONL line per chunk]

    alsa --> pcm
    pcm --> branchA
    pcm --> resample
    resample --> loop
    loop --> predict
    predict --> loop
    branchA --> jsonl
    loop --> jsonl
```

- **No** parallel processes (ALSA exclusive)
- **No** duplicate TFLite interpreters
- Spectrum and loudness computed **once** per chunk (ungained)
- Resample **once**, then cheap `gain × clip` + `predict` per step

---

## Implementation (CLI-only, easily reversible)

### 1. Resampler helper — [`core/resampler.py`](core/resampler.py)

```python
def apply_classifier_gain(waveform_16k: np.ndarray, gain: float) -> np.ndarray:
    if gain == 1.0:
        return waveform_16k
    return np.clip(waveform_16k * np.float32(gain), -1.0, 1.0)
```

### 2. CLI — [`main.py`](main.py)

```bash
--yamnet-gain-sweep              # default: 0-20 step 5 → [0,5,10,15,20]
--yamnet-gain-sweep 0-20:5       # explicit (same as default)
--yamnet-gain-sweep 0-20:4       # 6 levels — finer, still usually real-time
--yamnet-gain-sweep 0-20:2       # 11 levels — use only after benchmarking
```

Parsing:

- **`MIN-MAX:STEP`** — inclusive range, integer step (e.g. `0-20:5` → `[0,5,10,15,20]`)
- **`--yamnet-gain-sweep`** alone → same as `0-20:5`
- Reject negative gains; log full gain list at startup
- When sweep active, ignore `--yamnet-gain`
- No web UI changes

### 3. Real-time safeguard — [`main.py`](main.py)

In sweep mode, time each chunk (monotonic clock):

- Every **60 chunks**, log: `chunk processing: XXX ms (N gains, spectrum=on)`
- If **> 900 ms**, log **WARNING** — user should increase step (e.g. 4→5) or use `--no-spectrum`

This lets you verify on your Pi during the first few minutes before committing to 10 h.

### 4. JSONL schema — [`core/events.py`](core/events.py)

Optional `yamnet_gain_sweep` array (5 entries with default step):

```json
{
  "dBA_spl": 51.2,
  "spectrum": { "z": {...}, "a": {...} },
  "top_label": "Vehicle",
  "predictions": [ "... reference gain 15 ..." ],
  "yamnet_gain_sweep": [
    {"gain": 0,  "top_label": "Silence", "predictions": [...]},
    {"gain": 5,  "top_label": "...", "predictions": [...]},
    {"gain": 10, "top_label": "...", "predictions": [...]},
    {"gain": 15, "top_label": "Vehicle", "predictions": [...]},
    {"gain": 20, "top_label": "...", "predictions": [...]}
  ]
}
```

- Legacy `top_label` / `predictions` from **reference gain 15** (or nearest sweep value)
- When sweep off: field omitted entirely

### 5. Tests — [`tests/test_gain_sweep.py`](tests/test_gain_sweep.py)

- Default parse → `[0, 5, 10, 15, 20]`
- `0-20:4` → 6 gains; `0-20:2` → 11 gains
- Reject invalid/negative ranges
- Clipping at gain 20
- Mock classifier: assert N predict calls for N gains

### 6. Docs — [`README.md`](README.md)

- Real-time budget table (why step 5 default)
- 10 h example command **with spectrum on**
- First 5 min: watch logs for `chunk processing` ms
- Reversibility note

---

## Recommended 10-hour command

```bash
pkill -f "main.py" 2>/dev/null

cd ~/urban-sound-collector
source .venv/bin/activate

timeout 10h python main.py \
  --backend arecord \
  --alsa-device plughw:CARD=sndrpigooglevoi,DEV=0 \
  --yamnet-gain-sweep \
  --quiet \
  -o runs/gain-sweep-$(date -u +%Y-%m-%dT%H-%MZ).jsonl \
  2>&1 | tee logs/gain-sweep-manual.log
```

Spectrum stays **on** (no `--no-spectrum`). Watch the first timing log lines; if warnings appear, restart with `--yamnet-gain-sweep 0-20:5` (already default) or step 6 only if step 5 still warns.

---

## Analysis with coarse steps

You get 5 points on the gain curve per chunk — enough to see:

- At what gain `Silence` → `Noise` / `Traffic` transitions
- Where clipping at gain 15–20 changes top label
- How `spectrum.z` (hum/rumble) correlates with gain-dependent labels

If you need finer resolution after the 10 h run, re-run a **short** targeted sweep (e.g. `0-20:2` or `10-20:1`) with `--no-spectrum` on a interesting time window — not as a 10 h default.

---

## Reversibility

| What | How to undo |
|---|---|
| Runtime | Omit `--yamnet-gain-sweep` |
| Code | Single commit; revert removes flag + schema + tests |
| Web UI | Untouched |

---

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| Step 2/1 too slow with spectrum | Default step 5; timing warnings; README benchmark guidance |
| ALSA busy | Stop web collector before sweep |
| 10 h JSONL size | ~130–150 MB — fine; optional `--rotate-hours 24` |
| gain=0 baseline | Always included in sweep |
