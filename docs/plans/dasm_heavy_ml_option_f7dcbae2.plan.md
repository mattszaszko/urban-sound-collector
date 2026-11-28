---
name: DASM heavy ML option
overview: "Add DASM as a mutually exclusive heavy-ML backend beside CLAP: shared Heavy ML Triggers, separate prompts/capture settings, fixed ±5s DASM window, multilabel frame timelines in Live/Inspect only, Heavy ML Settings UI with CLAP/DASM tabs, engineered for Pi 4 2GB and removable if the spike fails."
todos:
  - id: spike
    content: "Phase 0: export HTS-AT DASM to ONNX; bench RSS/latency on Pi 4 4GB (SSH) for 10s (±5s) windows; provisional go/no-go; re-validate on 2GB when available"
    status: completed
  - id: core-dasm
    content: "Phase 1: core/dasm_* modules, ±5s fixed window, shared triggers via evaluate_arm, exclusive main.py wiring, JSONL dasm payload"
    status: pending
  - id: web-charts
    content: "Phase 2: Heavy ML Settings (shared Triggers + CLAP|DASM tabs), Start Off|CLAP|DASM, Live+Inspect overlays"
    status: pending
  - id: harden
    content: "Phase 3: mocked tests, report isolation, 2GB unload path + docs"
    status: pending
isProject: false
---

# DASM as optional heavy ML (exclusive with CLAP)

## Decisions locked

- **Exclusive backend:** recording starts with YAMNet always-on, plus at most one of **CLAP** or **DASM** (never both resident).
- **Triggers are shared:** one **Heavy ML Triggers** config (today’s [`config/clap_triggers.json`](config/clap_triggers.json) + `evaluate_arm`) arms whichever heavy backend is selected. Label modes, cooldown, and ambiguous dBA threshold are shared.
- **Backend-specific settings are separate:** CLAP prompts + dynamic snippet/capture knobs vs DASM prompts + ±5 s window knobs — not shared, not cross-written.
- **DASM window:** fixed **5 seconds either side** of the arm instant → **10 s** total `[t_arm − 5s, t_arm + 5s]` (clipped at stream start/end). No `DynamicClapCapture` for DASM. Light HPF + peak-norm only.
- **Prompts:** separate `dasm_prompts.json` + offline precomputed query vectors (not CLAP’s list).
- **Output:** full **multilabel frame timeline** on the armed window; Live + Inspect show labels, durations, confidence along X; shade the DASM window like CLAP bands.
- **Reports:** no DASM (and still no CLAP) in aggregate/report paths.
- **Rip-out:** all DASM code/config/UI behind a clear boundary so deletion is mechanical if the spike fails.
- **Hardware target:** design for **Pi 4 2GB** as the hard ceiling; **Phase 0 may run on the available Pi 4 4GB (SSH)** first, then re-check on 2GB when you have one.

## Feasibility (2GB-first)

DASM paper stack (HTS-AT ~31M + CNN ~1.7M + decoder ~7.9M ≈ **~40M params**) is the only candidate; **PaSST (~86M) is out**.

**Edge export strategy (aligned with recommended DASM deployment):**

- Export the **dual-branch** SED path (Transformer backbone + fine-grained CNN + dual-stream decoder) to **ONNX**.
- Apply **INT8 post-training quantization (PTQ)** for Pi CPU / ORT.
- **Split into separate ONNX sub-graphs** (e.g. audio feature encoder vs cross-modality decoder) so ORT can load/run only what’s needed and keep peak RSS lower — same idea as keeping CLAP audio-only resident.
- **Query path stays off-device at record time:** text/audio queries via CLAP are used **offline** to precompute query vectors (`.npz`). The Pi does **not** run the CLAP text/audio query tower during recording. That matches multi-modal DASM capability without paying multi-modal cost on the edge.

| Constraint | Approach |
|---|---|
| RAM | INT8 PTQ ONNX sub-graphs only; **never** load MGA-CLAP query encoders on the Pi at record time; queries from `.npz` |
| Resident set | Split ORT sessions (encoder / decoder as practical), 1 intra/inter thread; exclusive with CLAP |
| Optional for 2GB | **Lazy-load** DASM on first arm, unload after idle cooldown if RSS requires it |
| CPU | Event-driven only (shared trigger cooldown); **10 s** window is the spike workload |
| Risk | No official Pi/ONNX release today — **Phase 0 spike is a hard gate** |

**Phase 0 host (current):** Pi 4 **4GB** via SSH is enough to start. Use it for export attempts (if CPU/RAM allow) and for the primary latency/RSS bench.

Go/no-go on **4GB** (collector + web running, DASM path exercised):

- Peak process RSS with model loaded **&lt; ~2.2GB** (leaves OS + YAMNet + web headroom on 4GB).
- Single inference on a **10 s** window **&lt; ~3–5 s** wall time.
- No OOM / heavy swap over a 30‑min trigger-heavy soak.

**Provisional vs final for 2GB:**

- **Provisional go (4GB):** proceed to Phase 1 scaffolding if the above passes; treat 2GB as unproven.
- **Final 2GB gate (when available):** re-bench; need peak RSS **&lt; ~1.6GB** (or proven lazy-load/unload under that). If 4GB only barely fits (~2GB+ RSS), plan lazy-load before calling 2GB supported.
- Fail hard on 4GB (OOM, multi‑tens-of-seconds inference) → stop before product UI.

## Architecture

```mermaid
flowchart LR
  chunk[YAMNet_chunk] --> arm[evaluate_arm_shared_triggers]
  arm -->|armed| backend{heavy_backend}
  backend -->|clap| clapPath[DynamicClapCapture_plus_CLAP]
  backend -->|dasm| win[FixedWindow_plus_minus_5s]
  win --> dasmPath[DASM_ORT_multilabel]
  clapPath --> jsonl[JSONL_event]
  dasmPath --> jsonl
  jsonl --> live[Live_chart]
  jsonl --> inspect[Inspect_chart]
  jsonl -.->|ignored| report[Reports]
```

**Rip-out boundary (delete these if abandoned):**

- `core/dasm_*.py`, `scripts/*dasm*`, `models/dasm/`, `config/dasm_*` (prompts + window settings only)
- Web: Heavy ML → DASM tab, `/api/dasm/...`, chart dataset/plugin gated by `dasm` fields
- CLI/UI: `--enable-dasm` / Start-form choice — remove without touching YAMNet, shared triggers, or CLAP cores

**Shared and kept:** `evaluate_arm`, [`config/clap_triggers.json`](config/clap_triggers.json) (UI renamed to Heavy ML Triggers). Optional later rename of the file to `heavy_ml_triggers.json` with a load-time fallback from the old name — only if we want cleaner naming; not required for v1.

## Snippet design (DASM)

New helper [`core/dasm_capture.py`](core/dasm_capture.py):

- PCM lookback ring ≥ 5 s (thin buffer; not CLAP’s onset/settle state machine).
- On arm: emit float32 mono @ 48 kHz for **`[t_arm − 5.0, t_arm + 5.0]`** (defaults; stored in DASM-only settings as `pre_roll_s` / `post_roll_s`, both default **5.0**).
- Record `window_start` / `window_end` / `event_seconds` (~10) for shading (same idea as `clapWindowBandsPlugin` in [`web/templates/index.html`](web/templates/index.html)).

CLAP keeps its existing dynamic capture knobs, moved under the CLAP settings tab (see UI below).

## Config files

| Scope | Files |
|---|---|
| **Shared** | `config/clap_triggers.json` — label Trigger/Ambiguous/Off, cooldown, ambiguous dBA threshold (Heavy ML Triggers) |
| **CLAP-only** | `config/clap_prompts.json`, CLAP embeddings npz; snippet/capture numerics (lookback, pad, settle, max event, onset margin, peak decay) — keep in triggers file *or* split into `clap_capture.json` when moving UI; either way only CLAP reads them |
| **DASM-only** | `config/dasm_prompts.json`, query-vectors npz, `config/dasm_window.json` (or equivalent) for ±5 s pre/post roll |

## Runtime / JSONL contract

Namespace all fields under `dasm`:

```json
"dasm": {
  "status": "triggered",
  "window_start_utc": "...",
  "window_end_utc": "...",
  "event_seconds": 10.0,
  "labels": [
    {
      "label": "Emergency vehicle",
      "clip_confidence": 0.81,
      "spans": [
        {"t0_s": 1.2, "t1_s": 3.8, "confidence": 0.74}
      ]
    }
  ]
}
```

- Frame probs → **thresholded spans** before write; raw frames debug-only, off by default.
- Live/Inspect: map `spans` on X; shade full ±5 s window.

[`core/report/`](core/report/) and report UI: **no reads** of `dasm` / `clap`.

## UI / config surfaces

### Start recording

Replace “Enable CLAP” with **Heavy ML: Off | CLAP | DASM** (mutually exclusive) → `--enable-clap` **xor** `--enable-dasm`.

### Settings: reorganize into **Heavy ML Settings**

```
Heavy ML Settings
  ├── Heavy ML Triggers          ← renamed from “CLAP triggers”; SHARED
  │     label Trigger / Ambiguous / Off table
  │     + cooldown, ambiguous dBA threshold
  ├── tab: CLAP
  │     ├── CLAP prompts (+ rebuild embeddings, ONNX badge)
  │     └── Snippet / capture   ← move here from today’s trigger form:
  │           lookback, pre-onset pad, end settle, max event, onset margin, peak decay
  └── tab: DASM
        ├── DASM prompts (+ rebuild query vectors, ONNX badge)
        └── Window
              pre-roll / post-roll (default 5.0 s each side of arm)
```

Notes:

- **One** Heavy ML Triggers panel above (or beside) the tabs — both backends use it.
- CLAP dynamic-snippet knobs live only under the **CLAP** tab.
- DASM does not expose CLAP onset/settle/peak-decay; only the ±5 s window controls under the **DASM** tab.

### Live / Inspect

DASM window shade + multilabel span overlay; legend; conf-min filter (DASM’s own client preference key, not shared with CLAP’s hide-below).

## Implementation phases

### Phase 0 — Spike (gate)

1. Obtain HTS-AT DASM checkpoint; export **dual-branch** graph to ONNX; apply **INT8 PTQ**.
2. Prefer **split ONNX sub-graphs** (audio encoder branch vs decoder / matching) if a monolith fails size or ORT limits; document the final cut.
3. Confirm offline query-vector pipeline (CLAP text prompts → vectors) so multi-modal query support does **not** require CLAP on the Pi.
4. Bench on the available Pi 4 **4GB** (SSH): RSS per sub-graph load, latency for **10 s (±5 s)** windows, soak with concurrent multilabel outputs.
5. `docs/DASM-SPIKE.md` with export recipe + 4GB numbers + **provisional** go/no-go; note “2GB re-validation pending.”
6. When a 2GB Pi is available: re-run the same bench; upgrade to final go/no-go for 2GB support.

### Phase 1 — Core backend (after go)

1. `core/dasm_onnx.py` — ORT over the exported INT8 sub-graphs, 1 thread, load/unload for 2GB.
2. `core/dasm_prompts.py` + DASM window settings loader.
3. `core/dasm_preprocess.py` + `core/classifier_dasm.py` — window → spans.
4. `core/dasm_capture.py` — ±5 s fixed window.
5. [`main.py`](main.py) — exclusive backend; **shared** `load_trigger_config` / `evaluate_arm` for arming; JSONL `dasm` payload.
6. Scripts + gitignored `models/dasm/`.

### Phase 2 — Web + charts

1. Start-form exclusive selector.
2. Settings IA: **Heavy ML Settings** = shared **Heavy ML Triggers** + **CLAP | DASM** tabs; move CLAP snippet knobs under CLAP; DASM prompts/window under `/api/dasm/...`.
3. Live + Inspect overlays; docs / 2GB guidance.

### Phase 3 — Hardening

1. Tests: shared triggers arm both backends; DASM ±5 s window; exclusivity; reports ignore `dasm`.
2. 2GB soak + unload path if needed.

## Recommendation on “can it run?”

- **4GB Pi (what you have now):** Correct machine to start Phase 0 and to ship a first working path if the spike passes.
- **2GB Pi:** Still the design ceiling, but **not required to begin**. Re-validate later; enable lazy-load/unload if 4GB RSS suggests 2GB would be tight. If 2GB never passes, document DASM as 4GB+ only rather than shipping a thrashing path.

