---
name: CLAP ONNX model swap
overview: Replace the hash-based clap-placeholder backend with real Xenova/LAION clap-htsat-unfused quantized ONNX (text for rebuild, audio for live triggers), keeping the existing ring buffer, triggers, UI, and JSONL schema.
todos:
  - id: download-assets
    content: Add models/clap layout, download script with SHA256, gitignore ONNX, models README
    status: completed
  - id: preprocess-onnx
    content: Implement clap_preprocess (log-mel) + clap_onnx Text/AudioEncoder wrappers
    status: completed
  - id: swap-classifier
    content: Replace placeholder in classifier_clap; extend npz with model_name/embed_dim; invalidate old cache
    status: completed
  - id: deps-docs
    content: Add onnxruntime/tokenizers to requirements; README Pi setup + ONNX ready status in UI
    status: completed
  - id: tests
    content: Unit tests with mocked ORT; mel shape tests; optional slow integration if models present
    status: completed
isProject: false
---

# CLAP ONNX model swap

## Defaults (locked)

- **Model**: [Xenova/clap-htsat-unfused](https://huggingface.co/Xenova/clap-htsat-unfused) quantized pair — `audio_model_quantized.onnx` (~34 MB) + `text_model_quantized.onnx` (~127 MB) + Xenova `tokenizer.json`.
- **Not using** [laion/larger_clap_general](https://huggingface.co/laion/larger_clap_general) (also has a Xenova ONNX export): better general-audio quality, but ~2× larger quantized audio tower (~78 MB vs ~34 MB) and heavier live inference. Confirmed stay on htsat-unfused for Pi-first bring-up.
- **Hard require ONNX**: remove runtime placeholder. `--enable-clap` / Rebuild fail with a clear “run download script” error if models are missing. Unit tests mock ONNX / inject fake embedders (no 160 MB CI download).
- **No PyTorch on the Pi**: `onnxruntime` + lightweight tokenize + numpy/scipy mel preprocess matching CLAP’s `preprocessor_config.json`.

## Architecture (unchanged outer shell)

```mermaid
flowchart LR
  prompts[clap_prompts.json] --> rebuild[Rebuild embeddings]
  rebuild --> textOnnx[text_model_quantized.onnx]
  textOnnx --> npz[clap_prompt_embeddings.npz]
  ring[10s ungained PCM] --> mel[CLAP log-mel]
  mel --> audioOnnx[audio_model_quantized.onnx]
  audioOnnx --> cosine[Cosine vs npz]
  npz --> cosine
  cosine --> jsonl[clap_top_label]
```

Outer wiring stays: [`core/clap_trigger.py`](core/clap_trigger.py), ring buffer, web Enable CLAP, Prompts/Triggers tabs. Only [`core/classifier_clap.py`](core/classifier_clap.py) and embed I/O change.

## Deliverables

### 1. Model assets + download

- Add `models/clap/` (gitignored `*.onnx`; commit small configs).
- `scripts/download_clap_models.py`: fetch from Hugging Face with SHA256 checks:
  - `audio_model_quantized.onnx`
  - `text_model_quantized.onnx`
  - `tokenizer.json` (Xenova export — must match that tokenizer, not LAION’s alone)
  - `preprocessor_config.json`
- Document in [`models/README.md`](models/README.md) and main README: one-time `python scripts/download_clap_models.py` after pull; ~160 MB disk; rebuild embeddings after first install.
- Update [`.gitignore`](.gitignore) for `models/clap/*.onnx` (keep configs tracked).

### 2. Preprocess + ONNX wrappers

- New [`core/clap_preprocess.py`](core/clap_preprocess.py): 48 kHz mono, pad/truncate to 10 s (`repeatpad` / `rand_trunc` per config), HTK log-mel → `input_features` shape `[1, 1, 1001, 64]`, `is_longer` bool — match Xenova/HF `ClapFeatureExtractor` params (`n_fft=1024`, `hop=480`, `feature_size=64`, 50–14000 Hz). Prefer scipy/numpy only.
- New [`core/clap_onnx.py`](core/clap_onnx.py):
  - `TextEncoder`: load text ONNX + tokenizer; `embed(prompts) -> (N, 512)` L2-normalized; **close session after rebuild** to free Pi RAM.
  - `AudioEncoder`: long-lived session for live path; `embed(pcm_48k) -> (512,)`.
  - Inspect I/O names at load (Xenova vs alternate exports); assert embed dim 512.
- Metadata: `clap_model_name = "clap-htsat-unfused-onnx"`, `clap_model_version` from a short asset fingerprint (e.g. first 12 hex of audio ONNX SHA).

### 3. Swap classifier + embeddings cache

- Rewrite [`core/classifier_clap.py`](core/classifier_clap.py): delete hash embeds; `rebuild_text_embeddings()` uses text tower; `ClapClassifier.predict()` uses audio tower + cosine vs npz (same top-k / confidence mapping as today, but on real sims).
- Extend [`core/clap_prompts.py`](core/clap_prompts.py) npz schema: store `model_name`, `embed_dim` (512). Reject placeholder 64-d or mismatched model on load with “rebuild required”.
- After swap, first Rebuild from UI/CLI is mandatory before Enable CLAP works.

### 4. Deps + Pi install path

- Add `onnxruntime` (and `tokenizers` if used for RoBERTa tokenization) to [`requirements.txt`](requirements.txt) / web install notes. Avoid full `transformers`/`torch` on the Pi.
- README section: download models → rebuild embeddings → Enable CLAP; expected first-trigger latency budget under 5 s cooldown; note RAM (~text only during rebuild, audio resident while clap enabled).
- Optional: web Prompts status shows “ONNX ready / missing” alongside embed sync.

### 5. Tests

- Unit tests for mel shape/padding with a short fixture wav.
- Mock ORT sessions: rebuild writes 512-d npz; predict ranks correctly; missing model raises clear error.
- Keep existing trigger/UI tests unchanged.
- One optional integration test marked slow/skip unless `models/clap/*.onnx` present (manual Pi/dev check).

## Out of scope

- Changing trigger rules, ring size, JSONL field names, or UI tabs.
- Committing ONNX weights to git.
- Pi soak / latency tuning beyond logging `inference_ms` (follow-up after first real run).

## First-time Pi checklist (docs only)

1. Pull code with CLAP wiring + this swap.
2. `pip install -r requirements.txt` (picks up onnxruntime).
3. `python scripts/download_clap_models.py`
4. Restart web UI → Prompts → Rebuild embeddings.
5. Triggers saved as desired → Run with Enable CLAP.
6. Confirm JSONL `clap_model_name` is `clap-htsat-unfused-onnx`, not `clap-placeholder`.
