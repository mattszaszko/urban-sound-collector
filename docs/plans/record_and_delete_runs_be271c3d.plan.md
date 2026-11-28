---
name: Record and delete runs
overview: Add an optional full-run mic WAV recorder (web toggle + CLI), expose WAV download on the Data tab next to each JSONL, and add authenticated delete for run artifacts (JSONL + sibling WAV).
todos:
  - id: wav-writer
    content: Add core/wav_writer.py + CLI --record-wav/--wav-path; hook stream_live after float32 convert
    status: completed
  - id: wav-tests
    content: Unit tests for WavWriter (format, scaling, valid file)
    status: completed
  - id: web-record-toggle
    content: Run tab checkbox + /api/start passes --record-wav
    status: completed
  - id: data-download-delete
    content: Data tab WAV download + delete endpoint (JSONL+WAV, block active run)
    status: completed
  - id: docs-gitignore
    content: README note; confirm wav ignored under runs/
    status: completed
isProject: false
---

# Record audio + Data tab download/delete

## Locked decisions

- **Scope**: full-run recording when enabled (not a time-capped clip). Toggle **off** by default.
- **Format**: mono **16-bit PCM WAV @ 48 kHz** (ungained float32 after `int32_frames_to_float32`, same feed as Branch A/C).
- **Layout**: sibling file next to JSONL, same stem — e.g. `runs/evening-2026-09-11T14-00Z.jsonl` + `runs/evening-2026-09-11T14-00Z.wav`.
- **Disk note**: UI shows ~330 MB/hour so remote testers know an 8 h run is ~2.6 GB.
- **Delete**: removes that run’s **JSONL + sibling `.wav`** (if present). Leaves `logs/`. Blocks delete while that JSONL is the active collector `-o` path.

```mermaid
flowchart LR
  mic[ALSA_pcm] --> float32[int32_to_float32]
  float32 --> loud[Branch_A]
  float32 --> spec[Branch_C]
  float32 --> yam[Branch_B]
  float32 --> wav[WavWriter_optional]
  wav --> disk["runs/stem.wav"]
  jsonl[JsonlWriter] --> disk2["runs/stem.jsonl"]
```

## 1. Collector: `WavWriter` + CLI

Add [`core/wav_writer.py`](core/wav_writer.py):

- Open with stdlib `wave` (`wave.open(..., "wb")`), set channels=1, sampwidth=2, framerate=`CAPTURE_SAMPLE_RATE`.
- `write_float32(pcm)`: clip to [-1, 1], scale to int16, `writeframes`.
- `close()` always (finalize RIFF sizes). Use try/finally in the capture loop so `timeout`/`SIGTERM` still closes cleanly when the process exits the loop (same pattern as `JsonlWriter`).

Wire in [`main.py`](main.py):

- Flags: `--record-wav` (store_true); `--wav-path` optional (default: `Path(output).with_suffix(".wav")` when recording).
- In `stream_live`, after `pcm = int32_frames_to_float32(raw_chunk)`, if writer present: `wav_writer.write_float32(pcm)`.
- Log path when recording starts.

Unit tests in `tests/test_wav_writer.py`: short buffer → file opens, sample rate/channels correct, peak near full-scale maps to int16, close produces valid header size.

## 2. Web Run tab: record toggle

In [`web/templates/index.html`](web/templates/index.html) Control form (next to Enable CLAP):

- Checkbox `record_audio` value `on`, default unchecked.
- Short note: records ungained mic to sibling `.wav`; ~330 MB/hour.

In [`web/app.py`](web/app.py) `POST /api/start`:

- Accept `record_audio: str = Form("")`.
- If on, append `--record-wav` (WAV path defaults from `-o` stem; no separate form field).

## 3. Data tab: list WAV, download, delete

Extend `_list_runs()` in [`web/app.py`](web/app.py):

- For each `*.jsonl`, look for sibling `.wav`.
- Add fields: `has_wav`, `wav_name`, `wav_size_kb` (and keep existing JSONL meta).

UI row actions in Data tab:

- **↓ JSONL** (existing download + spectrum/preprocess query params).
- **↓ Audio** — only if `has_wav`; link to `/runs/{wav_name}` (reuse existing path-safe `GET /runs/{filename}` which already serves any file under `RUNS_DIR` via `FileResponse` — confirm audio/wav media type or let Starlette sniff).
- **Delete** — `POST /api/runs/delete` with `filename` (JSONL basename only). Confirm with `confirm()` in the template before submit.

Delete endpoint:

- Auth required; resolve under `RUNS_DIR` (same traversal guard as download).
- Reject non-`.jsonl` names.
- If collector is running and cmdline `-o` equals that path → redirect `/?error=run_in_use` (or JSON error) and show banner.
- Unlink JSONL; unlink sibling `.wav` if it exists.
- Redirect back to `/#` Data tab (or `/?tab=data` if a tab query already exists — otherwise keep hash `#panel-data` / existing tab JS).

## 4. Docs / gitignore

- Brief README note under web UI / flags: `--record-wav`, Data tab audio + delete.
- Ensure `*.wav` is ignored if not already covered by `runs/`.

## Out of scope

- Streaming/live listen in the browser.
- Compressing to Opus/MP3.
- Deleting log files from the UI.
- Per-chunk or event-triggered short clips only.
- Async CLAP (unrelated).

## Verify

- Unit tests for `WavWriter`.
- Manual: start short run with Record audio → sibling `.wav` appears → download plays → delete removes both; delete blocked while that run is active.
