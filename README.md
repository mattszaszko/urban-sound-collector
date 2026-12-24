# Urban Sound Collector

The collector and dashboard behind the **blissplot sensor** ([blissplot.com/measurement](https://blissplot.com/measurement)). The UI was called noiserisk before.

Raspberry Pi edge collector for live urban noise monitoring.

Captures audio from an **INMP441 I2S microphone**, aligns 24-bit PCM from ALSA,
computes **A-weighted loudness (relative dBA)**, classifies sound events with
**bundled YAMNet TFLite**, and streams results as **JSON Lines** for logging or
later dashboard ingestion.

---

## Refactor goals

The original prototype used `sounddevice` + TensorFlow Hub SavedModel with a
`x15` software gain hack to compensate for quiet INMP441 levels. That worked for
near-field sounds but corrupted loudness telemetry and made outdoor traffic hard
to classify reliably.

This refactor targets a **modular, Pi-native edge pipeline**:

| Before | After |
|---|---|
| `sounddevice` float capture | ALSA `S32_LE` int32 @ 48 kHz |
| Global digital gain | Correct 24-bit PCM alignment (`>> 8`, `/ 2^23`) |
| TensorFlow Hub SavedModel | Bundled **YAMNet TFLite** (lighter, offline) |
| Single RMS metric | **Dual branch**: loudness + classification |
| WAV/file testing path | Live capture only |

Classifier input uses **dynamic preprocessing** (HPF → L90 adaptive silence gate →
RMS normalize with peak limiting / L90-tied gain cap / smoothing). The gate and the
AGC boost ceiling both track the same ~5-minute L90 ambient floor so behavior
adapts across quiet and loud sites. Loudness and spectrum stay ungained.

---

## Architecture

Each ~0.975 s window flows through two parallel branches from one PCM buffer:

```text
INMP441 (I2S) → ALSA S32_LE @ 48 kHz
        │
        ▼
  int32 → PCM align → float32 [-1, 1]
        │
        │  (first ~2 s discarded: mic/ALSA startup pop)
        │
        ├─ Branch A (48 kHz) ──────────────────────────────┐
        │   A-weighting IIR (pre-warped, stateful)         │
        │   rms_*, dBA_spl (LAeq,1s), LAFmax_dB            │
        │                                                  │
        ├─ Branch C (48 kHz) ──────────────────────────────┤
        │   Welch PSD (nperseg=16384) → Z + A 1/3-oct      │
        │   (ungained; peaks, centroid, rolloff, L/M/H)    │
        │                                                  │
        └─ Branch B (16 kHz) ──────────────────────────────┤
            HPF ~80 Hz (order 4) → L90 silence gate → RMS normalize │
            (smoothed gain, peak limiter) → resample     │
            YAMNet TFLite → top-3 predictions            │
                                                           ▼
                                              JSONL event per chunk
```

```mermaid
flowchart LR
    mic[INMP441 I2S]
    alsa[ALSA S32_LE 48kHz]
    pcm[PCM align]
    loud[LoudnessEngine]
    spec[SpectrumEngine]
    res[resample_poly]
    yam[YAMNet TFLite]
    json[JSONL event]

    mic --> alsa --> pcm
    pcm --> loud
    pcm --> spec
    pcm --> yprep[YamnetPreprocessor]
    yprep --> yam
    loud --> json
    spec --> json
    yam --> json
```

---

## Project structure

```text
urban-sound-collector/
├── main.py                     # CLI entry: capture loop, JSONL output
├── requirements.txt            # collector deps (numpy, scipy, pyalsaaudio)
├── .env.example                # web UI config template
├── .gitattributes              # enforce LF line endings
├── README.md
├── core/
│   ├── audio_constants.py      # 48 kHz capture / 16 kHz YAMNet window sizes
│   ├── capture_alsa.py         # ALSA capture (pyalsa or arecord backend)
│   ├── pcm.py                  # int32 → aligned float32 normalization
│   ├── host_identity.py        # Hostname / DEVICE_ID defaults (multi-Pi)
│   ├── loudness.py             # A-weighting + relative dBA SPL
│   ├── spectrum.py             # Z + A 1/3-octave spectral summaries
│   ├── wav_writer.py           # Optional ungained mono WAV recorder
│   ├── audio_writer.py         # WAV/FLAC factory for optional mic audio
│   ├── yamnet_preprocess.py    # HPF, dynamic normalize, silence gate
│   ├── resampler.py            # 48 kHz → 16 kHz for YAMNet
│   ├── classifier_tflite.py    # Bundled YAMNet TFLite inference
│   └── events.py               # JSONL event schema builder
├── tests/
│   ├── test_spectrum.py        # Spectrum unit tests (sine tones)
│   └── test_yamnet_preprocess.py
├── web/
│   ├── app.py                  # FastAPI web server
│   ├── auth.py                 # Session-based password login
│   ├── requirements-web.txt    # web-only deps (fastapi, uvicorn, …)
│   ├── install.sh              # First-time setup script (deps + cloudflared)
│   ├── urban-sound-web.service # systemd unit — auto-start web UI on boot
│   └── templates/
│       └── index.html          # Mobile-friendly UI
├── models/
│   ├── yamnet.tflite           # Bundled classifier (~4 MB)
│   └── yamnet_class_map.csv
├── recordings/                 # Local JSONL output (gitignored)
└── logs/                       # Collector + web server logs (gitignored)
```

### Module responsibilities

| Module | Role |
|---|---|
| `main.py` | Argument parsing, orchestrates capture → analysis → JSONL |
| `capture_alsa.py` | Opens ALSA device, yields fixed-size int32 chunks |
| `pcm.py` | INMP441 24-bit alignment into unit-scale float samples |
| `loudness.py` | Pre-warped A-weighting; `dBA_spl` ≈ LAeq,1s; `LAFmax_dB` (Fast) |
| `spectrum.py` | Welch PSD (`nperseg` 16384), 1/3-octave Z + A bands, peaks, centroid, rolloff |
| `yamnet_preprocess.py` | Branch B HPF, RMS normalize, gain smooth, silence gate |
| `resampler.py` | Polyphase resample 48 kHz → 16 kHz |
| `classifier_tflite.py` | Loads TFLite model, returns top-3 AudioSet labels |
| `events.py` | Builds one JSON object per chunk |

---

## JSONL event schema

One JSON object per line (~1 Hz):

```json
{
  "device_id": "pi-test-01",
  "created_at": "2026-08-12T14:14:34.317Z",
  "chunk_index": 0,
  "recording_id": "2026-08-12T14-14-27Z",
  "rms_unweighted": 0.00851457,
  "rms_a_weighted": 0.0045808,
  "dBA_spl": 73.2,
  "LAFmax_dB": 75.1,
  "top_label": "Vehicle",
  "top_confidence": 0.26171875,
  "predictions": [
    {"label": "Vehicle", "confidence": 0.26171875},
    {"label": "White noise", "confidence": 0.109375},
    {"label": "Car", "confidence": 0.08203125}
  ],
  "model_name": "yamnet",
  "model_version": "tflite/1",
  "spectrum": {
    "band_type": "third_octave",
    "centers_hz": [31.5, 40, 50, "..."],
    "z": {
      "levels_db": [-38.2, -35.1, "..."],
      "peaks": [{"hz": 50.2, "db": -15.1}, {"hz": 240.1, "db": -22.7}],
      "centroid_hz": 420.0,
      "rolloff_85_hz": 1800.0,
      "energy_pct": {"low": 62.0, "mid": 28.0, "high": 10.0}
    },
    "a": {
      "levels_db": [-42.0, -38.5, "..."],
      "peaks": [{"hz": 980.0, "db": -18.2}],
      "centroid_hz": 890.0,
      "rolloff_85_hz": 2100.0,
      "energy_pct": {"low": 35.0, "mid": 48.0, "high": 17.0}
    }
  },
  "yamnet_preprocess": {
    "gate_mode": "dynamic_l90",
    "gated": false,
    "applied_gain": 4.2,
    "raw_rms_dbfs": -42.1,
    "smoothed_rms_dbfs": -41.8,
    "hpf_hz": 80,
    "hpf_order": 4,
    "target_dbfs": -23,
    "max_gain_db": 36.0,
    "ambient_gain_margin_db": 18,
    "effective_slack_db": 12,
    "max_gain_min_db": 12,
    "max_gain_ceiling_db": 40,
    "min_effective_dbfs": -35.0,
    "effective_level_dbfs": -35.2,
    "ambient_noise_floor_dbfs": -78.2,
    "ambient_sample_count": 145,
    "ambient_window_chunks": 300,
    "ambient_percentile": 10,
    "gate_sensitivity_db": 5,
    "gate_delta_db": 4,
    "gate_delta_min_dbfs": -55,
    "gate_subwindow_ms": 200,
    "gate_release_chunks": 2,
    "below_open_streak": 0,
    "silence_gate_open_dbfs": -73.2,
    "gate_level_dbfs": -71.2,
    "delta_rms_dbfs": 5.1,
    "gate_open_reason": "delta",
    "gate_open": true,
    "gain_smooth_chunks": 5
  }
}
```

- **`created_at`**: UTC timestamp for time-series use
- **`chunk_index`**: per-recording counter (resets on restart)
- **`recording_id`**: UTC start stamp for this recording (legacy files may still have `run_id`; readers accept either)
- **`dBA_spl`**: relative LAeq,1s-style level over the ~0.975 s chunk (A-weighted RMS + calib; not absolute SPL)
- **`LAFmax_dB`**: Fast (τ=125 ms) maximum A-weighted level in the chunk (same calib offset)
- **`yamnet_preprocess`**: Branch B diagnostics (dynamic gain, L90 silence gate)
- **`yamnet_preprocess.gated`**: `true` when YAMNet was skipped (`top_label` = `gated`)
- **`yamnet_preprocess.gate_open`**: gate state — `false` when gated
- **`ambient_noise_floor_dbfs`**: L90 background floor (10th percentile of last ~5 min)
- **`silence_gate_open_dbfs`**: per-chunk open threshold (floor + sensitivity)
- **`gate_release_chunks`**: close after this many consecutive chunks below open (or too cold)
- **`gate_level_dbfs`**: peak 200 ms sub-window RMS (post-HPF) used for open/ΔRMS
- **`delta_rms_dbfs`**: change in `gate_level_dbfs` vs previous chunk (`null` on first chunk)
- **`gate_open_reason`**: `closed` | `l90` | `delta` | `hold`
- **`gate_delta_min_dbfs`**: absolute floor required for a ΔRMS force-open
- **`max_gain_db`**: effective AGC ceiling this chunk — `clamp(target − floor − margin, min, ceiling)`
- **`effective_level_dbfs`**: `gate_level + max_gain`; must be ≥ `min_effective_dbfs` (`target − slack`) to open
- **`gate_sensitivity_db` / `gate_delta_db`**: absolute and derivative tuning
- **`spectrum.z`**: unweighted (physical) frequency content — use for hum/rumble
- **`spectrum.a`**: A-weighted bands — aligns with human perception / `dBA_spl`
- **`spectrum.*.levels_db`**: relative band levels (not absolute per-band SPL); Welch `nperseg` defaults to 16384 (Δf ≈ 2.93 Hz @ 48 kHz) so the lowest 1/3-octave (31.5 Hz) is resolved
- **`spectrum.*.energy_pct`**: low 31.5–500 Hz, mid 500–2000 Hz, high 2–16 kHz.
  The web UI maps these A-weighted shares to **Dark / Mid / Bright** (timbre /
  frequency balance — not YAMNet/CLAP sound-type labels) for the Spectrum status
  widget and for coloring the live / Inspect dBA line by spectral centroid.
- **`DISPLAY_DB_OFFSET`** ("Calibration offset" in Settings): the per-Pi calibration
  result (dB), applied in the web UI (live status, Inspect, reports). Raw `dBA_spl` /
  `LAFmax_dB` in JSONL are never modified, so true levels = stored value + this offset.
  It belongs to the device: match it by `device_id` (e.g. `-5.4`).

Disable spectrum with **`--no-spectrum`** (Branch A + B only).

---

## Requirements

- Raspberry Pi 4/5, 64-bit OS (Bookworm)
- INMP441 on I2S (L/R → GND for mono Left)
- Python 3.12 or 3.13 venv (pinned scipy 1.18 has no 3.11 wheels) with `ai-edge-litert` for YAMNet (`tflite-runtime` only exists for 3.11)

---

## Setup (Pi)

```bash
sudo apt update
sudo apt install -y python3-venv python3-dev libasound2-dev alsa-utils libsndfile1
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Find your ALSA device:

```bash
arecord -l
# typically plughw:3,0 for Google Voice HAT / INMP441
```

---

## Durability (crash / power loss)

JSONL is **appended and flushed** after every chunk (~1 Hz), so a crash of the
collector loses nothing. It is forced to the SD card (`fsync`) at most every
5 s to limit card wear, so a power cut can lose up to the last ~5 s. Set
`USC_FSYNC_INTERVAL_S=0` in `.env` to force every line (old behaviour).

Status/errors go to a **new file per recording** under `logs/` (not `/tmp`, never
overwritten):

```text
logs/<device_id>_<recording_id>.log
```

Heartbeat lines are written about once per minute so you can confirm progress
after a crash.

Do **not** redirect logs to `/tmp/urban-sound.log` — that path is wiped on
reboot and overwrites itself if reused.

---

## Run

```bash
mkdir -p recordings logs
nohup timeout 3h python main.py \
  --device-id pi-test-01 \
  --alsa-device plughw:3,0 \
  --backend arecord \
  --quiet \
  -o "recordings/evening-$(date -u +%Y-%m-%dT%H-%MZ).jsonl" \
  >/dev/null 2>&1 &
```

Collector logs still land in `logs/` (stderr is duplicated there). Check later:

```bash
pgrep -af "main.py"
ls -lh recordings/ logs/
tail -n 20 logs/*.log
```

### Useful flags

| Flag | Default | Purpose |
|---|---|---|
| `--alsa-device` | `plughw:3,0` | ALSA capture device |
| `--backend` | `auto` | `pyalsa`, `arecord`, or `auto` |
| `--yamnet-hpf-hz` | `80` | Branch B high-pass cutoff (Hz; order 4) |
| `--yamnet-target-dbfs` | `-23` | Branch B RMS normalization target |
| `--yamnet-ambient-gain-margin-db` | `18` | L90-tied cap: `max_gain = target − floor − margin` |
| `--yamnet-effective-slack-db` | `12` | Require `gate_level + max_gain ≥ target − slack` |
| `--yamnet-max-gain-min-db` | `12` | Floor of dynamic AGC cap |
| `--yamnet-max-gain-ceiling-db` | `40` | Hard ceiling of dynamic AGC cap |
| `--yamnet-gate-sensitivity-db` | `5` | Open offset above L90 ambient floor (dB) |
| `--yamnet-gate-release-chunks` | `2` | Close after N chunks below open (or too cold) |
| `--yamnet-gate-ambient-chunks` | `300` | Rolling window for ambient floor (~5 min) |
| `--yamnet-gate-percentile` | `10` | Ambient floor percentile (L90 = 10) |
| `--yamnet-gate-delta-db` | `4` | Force open on ΔRMS jump (0 disables) |
| `--yamnet-gate-delta-min-dbfs` | `-55` | Min `gate_level` for ΔRMS force-open |
| `--yamnet-gate-subwindow-ms` | `200` | Peak RMS sub-window for gate level (0 = full chunk) |
| `--yamnet-gain-smooth-chunks` | `5` | Gain smoothing window (chunks) |
| `--calib-offset` | `120.0` | Relative dBA offset |
| `--quiet` | off | Suppress JSON on stdout |
| `-o` | `recordings/<device>_<recording_id>.jsonl` | JSONL output (append + fsync) |
| `--no-spectrum` | off | Disable Branch C spectral analysis |
| `--enable-clap` | off | Event-driven CLAP zero-shot; dynamic energy slice + repeatpad, same HPF as YAMNet + peak-norm (requires ONNX + rebuilt embeddings) |
| `--record-audio` | off | Write ungained mono 16-bit PCM @ 48 kHz (sibling of `-o`) |
| `--audio-format` | `flac` | `flac` (lossless, smaller) or `wav` when recording audio |
| `--audio-path` | (from `-o`) | Explicit audio path (implies recording) |
| `--record-wav` | off | Deprecated alias for `--record-audio --audio-format wav` |
| `--wav-path` | (from `-o`) | Deprecated alias for `--audio-path` (forces WAV) |
| `--log-dir` | `logs` | Per-recording log directory |

Stop with **Ctrl+C**, or let `timeout` end the recording.

### CLAP (optional, event-driven)

YAMNet still runs every open chunk. With **`--enable-clap`**, a short
lookback buffer feeds Xenova/LAION **clap-htsat-unfused** quantized ONNX when a
YAMNet trigger fires (see web **Triggers** tab). CLAP uses a **dynamic energy
slice**: when armed, onset is traced back to the start of the current gate-open
(or elevated-RMS) run plus a small pre-onset pad; capture continues until
**either** SPL drops ≥5 dB below the event peak for N chunks (default 2), the
gate closes for N chunks, **or** a hard max event duration (default **5 s**).
Leave wind / broadband YAMNet labels on **Off** so they never arm CLAP. Short
clips are **`repeatpad`**-tiled to the model’s 10 s input; longer clips are
truncated. The same **~80 Hz Butterworth HPF** as Branch B and
**peak-normalization** run before audio ONNX (still **no** Branch B RMS AGC).
Predictions are written on the completing chunk with link meta
(`trigger_chunk_index`, `t_start_reason`, `t_end_reason`, `event_seconds`, etc.).
Statuses: `scheduled` → `pending` → `triggered` (no carry). `clap_model_name`
should be `clap-htsat-unfused-onnx`.

One-time on each Pi (after `pip install -r requirements.txt`):

```bash
python scripts/download_clap_models.py   # ~160 MB under models/clap/
python scripts/rebuild_clap_embeddings.py
```

Or use the web UI: **Prompts** → confirm **ONNX ready** → **Rebuild embeddings**,
then **Start recording** with Enable CLAP. Text ONNX loads only during rebuild (then freed);
audio ONNX stays resident while CLAP is enabled. Default cooldown is 5 s between
**arms** (new dynamic captures; measured from arm time, not inference complete).

### Tests

```bash
python -m unittest discover -s tests -v
```

---

## Web UI (remote control + monitoring)

A FastAPI web interface lets you start/stop recordings and monitor status from any
device — phone, PC, anywhere on the internet — via a **Cloudflare Tunnel**
(free, no port forwarding, automatic HTTPS).

### Features

- Start a recording from the **Record** tab with:
  - **Hours** input (e.g. `8`, or `168` for a week)
  - **Output file name** prefix (prefilled from time of day: `morning` /
    `day` / `evening` / `night`); UTC start stamp is always appended
  - Device ID and ALSA device
  - **Gate sensitivity (dB above ambient)** — default `5`; L90 dynamic gate adapts
    to urban background over a ~5-minute window (300 chunks); AGC max boost also
    tracks that floor (`target − floor − 18 dB`, clamped 12–40); YAMNet only runs
    when `gate_level + max_gain` can reach within 12 dB of target; ΔRMS (with
    absolute floor) and 200 ms peak sub-windows catch short impulses; gate closes
    after 2 chunks below open or too cold
  - Optional **Record audio** — ungained mic FLAC (default) or WAV next to the JSONL
    (WAV ~330 MB/hour; FLAC usually much smaller, lossless)
  - Optional **Where is the device?** — the home's address (PDOK search, BAG address
    ID), side, floor, mounting, a note, and whether the customer agrees to show the
    measurement on the blissplot map. Saved as `<name>.site.json` next to the JSONL
    (`core/site.py`); the last site is remembered for the next start
- Stop an active recording
- Live status: chunk count, elapsed time, last label, dBA, last CLAP, Spectrum
  Dark/Mid/Bright (A-weighted frequency balance; polls every 1 s)
- Settings **system health** card: CPU, memory, SoC temperature (when available),
  disk, internet (Wi‑Fi dBm when available + ping RTT), and Raspberry Pi
  throttle / low-voltage flags (polls while Settings is open)
- Live **2‑minute loudness chart** (dBA colored by A-weighted spectral centroid +
  Gate L90 relative, YAMNet label-change markers, CLAP triggers)
- **Live log** (collapsed by default; expands to tail collector output via SSE)
- **Data** tab: download past JSONL (optional omit `spectrum` /
  `yamnet_preprocess`), download sibling WAV, delete a recording (JSONL + WAV; blocked
  while that recording is active). **View** opens a per-recording analysis screen
  (`/analyze/<name>.jsonl`) with scrubbable loudness + optional synced WAV.
  The Inspect chart loads a **full-resolution ~2 min window** on demand as you
  scrub (so long overnight files stay dense in view); the scrubber itself may be
  coarse on very long recordings.
  The **Site** column shows where each recording was made; click it (or select
  rows → **Set site**) to add or change the site for existing recordings. A report
  whose recordings share one site names its address in the header.
  Multi-select recordings → **Generate report** opens `/report` with a three-zone
  dashboard: ambient L<sub>eq</sub> + peak LAFmax, a chronological hourly
  L<sub>eq</sub> timeline (optional **Typical day** clock-hour view; local time via
  `SITE_TIMEZONE`, default `Europe/Amsterdam`), and a
  **duration-weighted** sound diet from energy-envelope acoustic events
  (YAMNet labels vote inside each event; tire-hiss heuristic for Wind/fan at
  high SPL)
- Password-protected login (session cookie, 7-day expiry) with **Admin** and
  **Viewer** modes. Admin uses `USC_PASSWORD` (full control). Viewer uses
  `USC_VIEWER_PASSWORD` (browse / download / inspect / generate reports; start,
  stop, delete, settings, and shutdown are blocked). Leave the viewer password
  empty to disable that option. Optional `USC_VIEWER_SHARE_TOKEN` enables a
  portfolio magic link: `https://<your-host>/demo/<token>` signs in as viewer
  with no password form (rotate the token anytime; never put the admin password
  in a public URL).
- **Prompts / Triggers** tabs: edit CLAP config; **Export / Import JSON**
  (`clap_prompts.json`, `clap_triggers.json`) to copy sets between Pis — rebuild
  embeddings after importing prompts
- Optional **systemd** unit so the web UI auto-starts on Pi reboot
- Named Cloudflare Tunnel for a stable public URL (e.g. `https://noise.mattszaszko.com`)

---

### How Cloudflare Tunnel works

```
Your phone / browser (anywhere on the internet)
          ↓  HTTPS
  *.trycloudflare.com  ←  Cloudflare's global network
          ↓  encrypted outbound tunnel
  cloudflared process on the Pi
          ↓  localhost:8080
  FastAPI web server
```

The Pi makes an **outbound** connection to Cloudflare — no open router ports,
no static IP, no DNS setup required. Cloudflare relays browser traffic back
through the tunnel.

The free `trycloudflare.com` URL is **random and changes** every time
`cloudflared` restarts. For a permanent URL, set up a named tunnel tied to a
domain (free at [dash.cloudflare.com](https://dash.cloudflare.com)).

---

### First-time setup on the Pi

**1. Push the code** (from PowerShell on your PC):

```powershell
scp -r "C:\path\to\urban-sound-collector\web" matt@192.168.178.11:~/urban-sound-collector/
scp "C:\path\to\urban-sound-collector\.env.example" matt@192.168.178.11:~/urban-sound-collector/
```

**2. Run the install script** (on the Pi):

```bash
cd ~/urban-sound-collector
source .venv/bin/activate
# Strip Windows line endings if pushed from a Windows PC
sed -i 's/\r//' web/install.sh web/requirements-web.txt
bash web/install.sh
```

The script will:
- Install the 7 web Python packages
- Create `.env` from the template and prompt you to set a password (`nano .env`)
- Install `cloudflared` (ARM64 `.deb`)
- Start the web server in the background
- Start a Cloudflare Tunnel and print your public HTTPS URL

**3. Open the URL** on any device, enter your password, done.

---

### Named tunnel (stable URL)

Preferred setup: a named Cloudflare Tunnel on your domain, e.g.
`https://noise.mattszaszko.com` → `http://localhost:8080` on the Pi.

Install `cloudflared` as a systemd service from the Cloudflare Zero Trust
dashboard (Debian / 64-bit connector). Once that service is enabled, the tunnel
survives reboots automatically.

---

### Auto-start the web UI on boot (systemd)

Install the unit file so uvicorn starts after every reboot (no manual `nohup`):

```bash
# On the Pi — copy the unit and enable it
sudo cp ~/urban-sound-collector/web/urban-sound-web.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now urban-sound-web
sudo systemctl status urban-sound-web
```

Useful commands:

```bash
sudo systemctl status urban-sound-web   # is it running?
sudo systemctl restart urban-sound-web  # after code/config changes
sudo journalctl -u urban-sound-web -f   # live logs
```

Stop any old manual uvicorn first so port 8080 is free:

```bash
pkill -f "uvicorn web.app:app" 2>/dev/null
```

After reboot you should have:

| Component | Status |
|---|---|
| `cloudflared` | Auto-starts (named tunnel) |
| `urban-sound-web` | Auto-starts (uvicorn on :8080) |
| Collector recording | Manual via web UI when you want |

**Shut down from the web UI:** the **Power** section has a **Shut down Pi** button. It stops any active recording and powers off immediately. Keep the page open until it detects the Pi is offline and you see **Safe to unplug power now**. One-time setup so the web user can power off without a password:

```bash
sudo bash ~/urban-sound-collector/web/setup-shutdown-sudoers.sh
```

---

### Environment variables (`.env`)

| Variable | Default | Purpose |
|---|---|---|
| `USC_PASSWORD` | `changeme` | Web UI **admin** password (full control) |
| `USC_VIEWER_PASSWORD` | *(empty)* | Web UI **viewer** password (read-only); empty disables viewer login |
| `USC_VIEWER_SHARE_TOKEN` | *(empty)* | Optional secret for `/demo/<token>` auto viewer login (portfolio links); requires viewer password |
| `SECRET_KEY` | `change-me-please` | Session cookie signing key (auto-generated by `install.sh`) |
| `PORT` | `8080` | Web server port |
| `DEVICE_ID` | *(hostname)* | Logical id in JSONL; empty = Pi hostname |
| `SITE_LABEL` | *(empty)* | Human label shown in web UI (set per Pi) |
| `SITE_TIMEZONE` | `Europe/Amsterdam` | IANA zone for multi-recording report hours / night shading |
| `DISPLAY_DB_OFFSET` | `0` | Calibration offset in dB (±40), "Calibration offset" in Settings; not written into JSONL |
| `AUDIO_FORMAT` | `flac` | Container when Record audio is on (`flac` or `wav`) |
| `PUBLIC_URL` | *(empty)* | This Pi's public URL (set per Pi) |
| `ALSA_DEVICE` | `plughw:CARD=sndrpigooglevoi,DEV=0` | Default ALSA device in UI |
| `HEALTH_TOKEN` | *(empty)* | Bearer token for `GET /api/health` (device status for the all-devices overview); empty = endpoint off (404). Unique per Pi |
| `SUMMARY_TOKEN` | *(empty)* | Bearer token for `GET /api/summary` (15-minute averages on the public page); empty = this Pi is not public (404) |

The `.env` file is gitignored — never commit it. Copy `.env.example` on each Pi.

### Device status (`GET /api/health`)

A small read-only status for the later all-devices overview at `dashboard.blissplot.com`, fetched
server-side with `Authorization: Bearer <HEALTH_TOKEN>` (no session cookie). It returns
`device_id`, `site_label`, `public_url`, `version` (git short hash), `uptime_s` (Pi) and `web_uptime_s`,
`recording` (`running`, `name`, `started_at`, `last_write_age_s` from the JSONL file's mtime), `disk`
(free/total bytes), `cpu_temp_c`, `calibration_offset_db` (`DISPLAY_DB_OFFSET`),
`wall_correction_db` (−3 on the façade, 0 free-standing, `null` without a recording or when its mounting
isn't filled in) and `backfill` (startup cache backfill `running`/`done`/`total`). It never reads a recording.
No `HEALTH_TOKEN` → 404; a missing or wrong token → 401 and counts towards the same 15-minute
IP lockout as the login form (then 429).

```bash
curl -H "Authorization: Bearer $HEALTH_TOKEN" https://sensor-01.blissplot.com/api/health
```

### Live levels (`GET /api/live`)

The last two minutes of the running recording for the sensor live view at `dashboard.blissplot.com`,
with the same token and lockout as `/api/health`. Per reading only `t`, `dba` (with the calibration
offset and the wall correction, as in the report), `label` and `group`. Labels pass the same filter as the reports, so hidden and unsure labels
are `null`. No audio, file name or place.

### Public summary (`GET /api/summary`)

For the public page `blissplot.com/live`. Off (404) until `SUMMARY_TOKEN` is set in `.env`: fill it in only
when the resident agrees, with another value than `HEALTH_TOKEN` (it opens nothing else). It gives, per
5 minutes over the last 6 hours, the average level of the 15 minutes before in whole dB (same corrections) and the sound group
heard most (`core/public_summary.py`). The last 15 minutes are never included. The first call after a
restart reads up to 6 hours of the recording; later calls only read what is new.

---

## Multi-Pi deployment

Multiple Pis can run **at the same time**. Each Pi needs:

- Its own **Cloudflare tunnel** and **subdomain** (e.g. `noise.mattszaszko.com`, `noise-site-b.mattszaszko.com`)
- Its own **`.env`** with unique `SITE_LABEL`, `PUBLIC_URL`, and `SECRET_KEY`
- The same codebase (`git clone` on each device)

Do **not** install the same tunnel token on two Pis — traffic will be split randomly.

Full guide: **[docs/MULTI-PI.md](docs/MULTI-PI.md)**

---

## Crash durability

JSONL is **appended and flushed** after every chunk (~1 Hz), so a crash of the
collector loses nothing. It is forced to the SD card (`fsync`) at most every
5 s to limit card wear, so a power cut can lose up to the last ~5 s. Set
`USC_FSYNC_INTERVAL_S=0` in `.env` to force every line (old behaviour).

Logs go to `logs/<device>_<recording_id>.log` — one file per recording, never overwritten,
not in `/tmp`. A heartbeat line is written every ~60 chunks (~1 min) so you
can confirm progress after a crash.

Use `nohup ... & disown` when starting long recordings so that closing SSH does not
kill the collector.

---

## Future work

- Firestore upload from the Pi (edge writer only)
- Optional overlap / shorter hop for faster label updates
