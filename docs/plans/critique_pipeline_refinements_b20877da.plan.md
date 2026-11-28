---
name: Critique pipeline refinements
overview: "Apply acoustic/ML critiques 1–4 now: HPF 80 Hz, LAeq/LAFmax + A-weight pre-warp, Welch 16384, CLAP peak-normalize. Async CLAP worker is deferred unless capture overruns show up on the Pi."
todos:
  - id: hpf-80
    content: Lower default Branch B HPF to 80 Hz; update CLI/tests/README
    status: completed
  - id: loudness-lafmax
    content: Pre-warp A-weight; add LAFmax_dB; document dBA_spl as LAeq,1s
    status: completed
  - id: spectrum-16384
    content: Raise Welch nperseg default to 16384 with safe min()
    status: completed
  - id: clap-peaknorm
    content: Peak-normalize CLAP window before audio ONNX
    status: completed
  - id: clap-async
    content: "DEFERRED: Async CLAP worker — only if Pi shows ALSA overruns / filter glitches during inference"
    status: cancelled
  - id: docs-tests
    content: README + unit tests for HPF, LAFmax, spectrum, peak-norm
    status: completed
isProject: false
---

# Critique-driven pipeline refinements

## Locked defaults (this pass)

- **HPF**: change default `hpf_hz` from **175 → 80** Hz; keep **order 4**.
- **Branch A**: keep `dBA_spl` as LAeq,1s-style field (compat); **add** `LAFmax_dB`; A-weight **frequency pre-warping** before bilinear.
- **Branch C**: raise Welch `nperseg` default to **16384** (fallback `min(16384, n)`). Already had 8192.
- **CLAP scaling**: **peak-normalize** the hybrid window before audio ONNX; still no Branch B AGC.
- **CLAP async**: **out of scope for this pass** (see below).

## Why async CLAP is not required right now

Inline CLAP blocks the capture loop for ~**1.8 s** on the Pi when a hybrid window finishes. That *can* cause ALSA overruns and glitch stateful HPF/A-weight filters — the critique is valid in principle.

But in *this* design it happens **rarely** (only after an armed 2+8 window, throttled by cooldown), not every chunk. Your ONNX test runs already completed without reported dropouts. Async is the largest refactor (new worker, `inferring` status, result attachment on a later row) for a problem you may not have.

**Defer async** until you see symptoms: ALSA overrun logs, gaps in `chunk_index` / timestamps, or weird gate/HPF behavior right when `CLAP triggered` fires. Then revisit a worker thread/queue.

## Implementation steps (this pass)

### 1. Branch B — lower HPF

- [`DEFAULT_HPF_HZ`](core/yamnet_preprocess.py) `175.0 → 80.0`.
- CLI default / help in [`main.py`](main.py); tests that hard-code 175; README note.

### 2. Branch A — LAeq + LAFmax + pre-warp

In [`core/loudness.py`](core/loudness.py):

- Pre-warp IEC critical frequencies before `bilinear_zpk`; keep ~0 dB at 1 kHz.
- Keep JSONL `dBA_spl` / `rms_a_weighted`; document as **LAeq,1s** over ~0.975 s.
- Fast τ = 125 ms on A-weighted signal; max over chunk → **`LAFmax_dB`** (same `calib_offset`).
- Wire [`build_noise_event`](core/events.py); tests for steady tone vs burst.

### 3. Branch C — Welch resolution

- [`core/spectrum.py`](core/spectrum.py): `WELCH_NPERSEG = 16384`; `nperseg = min(...)`.
- Comment/README: Δf ≈ 2.93 Hz @ 48 kHz for 31.5 Hz 1/3-octave.

### 4. CLAP window peak-normalize

- Peak-normalize in [`ClapClassifier.predict`](core/classifier_clap.py) or [`AudioEncoder.embed`](core/clap_onnx.py) before mel/ONNX.
- Unit test + README note.

### 5. Docs / tests

- README updates for 1–4 only.
- `python -m unittest discover -s tests -v`.

## Out of scope (this pass)

- Async CLAP worker / `inferring` status.
- Multiprocessing CLAP.
- Gate/AGC retune beyond HPF default.
- Hybrid 2+8 geometry changes.
- Full IEC 61672 type approval.

## Verify

- Unit tests green.
- Pi smoke: Enable CLAP still works; JSONL has `LAFmax_dB`; `yamnet_preprocess.hpf_hz` is 80 when using defaults.
