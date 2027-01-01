# CLAUDE.md

Urban Sound Collector ("blissplot" in the UI, formerly "noiserisk"; customers know the device as "the blissplot sensor"): a Raspberry Pi edge collector for urban noise plus a FastAPI web dashboard. See `README.md` for the full architecture and `docs/MULTI-PI.md` for multi-device setup. Past feature plans live in `docs/plans/` (historical design notes, not instructions).

## Layout

- `main.py` — collector CLI: ALSA capture → loudness/spectrum/YAMNet (optional CLAP/DASM) → JSONL events.
- `core/` — pipeline modules (`loudness.py`, `spectrum.py`, `yamnet_preprocess.py`, `classifier_*.py`, `events.py`, `recording_overview.py`, …).
- `core/report/` — dashboard report aggregation: `aggregate.py` (builds `zone_a/b/c`), `comfort.py` (A–E rating), `lived_experience.py`, `copy.py` (briefing text), `segment.py` (events + relabel rules), `macros.py`, `votes.py` + `label_settings.py` (label map with local UI edits), `periods.py`.
- `core/report/export.py` — blissplot map export (repo `noiserisk-map`): one `<address_id>.measurement.json` per measured site (format `noiserisk.measurement/1`, contract in noiserisk-map `docs/measurement-contract.md`). Run `python scripts/export_measurements.py --out <folder>` or "Export for map" on the Data page (admin only; a browser download built in memory, of the ticked recordings or else every recording with a site; one file per address, never merged across addresses, named `<street>-<number>-<city>_<address_id>.measurement.json`; several addresses = a zip). Totals only: never audio, snippets, per-second data, event times or the site note.
- `core/label_summary.py` — per-recording `<name>.labels.json` label counts (written by the collector, back-filled by `web/labels.py`).
- `core/site.py` — optional per-recording `<name>.site.json`: where the device was (BAG address ID from PDOK, side, floor, mounting, `publish` consent for the blissplot map, note). Set in the start form or on the Data page (`POST /api/recordings/site`); UI in `web/static/js/09-measurement-site.js`. The calibration offset (`DISPLAY_DB_OFFSET`, "Calibration offset" in Settings) is per device; match it by `device_id`. Mounting is `facade` or `free_field` (old `window`/`indoor` records read as not set); façade recordings get a −3 dB wall correction on every reading in reports and the map export, applied per recording like the calibration offset and part of the summary cache key.
- `web/app.py` — creates the FastAPI app (lifespan startup, static files) and includes the routers in `web/routes/` (`auth`, `pages`, `control`, `recordings`, `labels`, `ml`, `health`: token-protected `GET /api/live`, `GET /api/summary` (public page, own token, logic in `core/public_summary.py`) and `GET /api/health` for the all-devices overview). Shared logic: `web/config.py` (paths + `.env`; always use `config.NAME` so runtime changes and test patches are seen), `web/collector.py` (start/stop/status), `web/recordings.py` (files, Inspect overviews, report streaming, delete), `web/system_health.py`, `web/guards.py` (auth guards), `web/auth.py`, `web/labels.py`.
- `web/templates/index.html` holds the HTML for every page plus a small `window.NOISERISK_PAGE` state object. Styles are in `web/static/css/app.css`; JavaScript is split into `web/static/js/NN-*.js` but served as ONE concatenated script at `/assets/app.js` (keeps single-script semantics: functions hoist across files). Add new JS to the file for its area; `python scripts/check_template_js.py` checks each file and the bundle.
- `wifi_setup/` — customer WiFi setup page (Dutch/English) on the sensor's own network; replaces the web page of Comitup, which does the WiFi switching. Standard library only: it runs from a root-owned copy outside the venv, installed by `scripts/install_wifi_setup.sh`. Nothing may load from the internet there. Preview: `python -m wifi_setup.server --fake`. See `docs/WIFI-SETUP.md`.
- `config/*.json`, `models/` — label maps, prompts, bundled `yamnet.tflite`. Large CLAP/DASM weights are gitignored (`scripts/download_clap_models.py`).
- `recordings/`, `logs/`, `.env` — local only, gitignored.

## Run and test

Development happens on Windows (PowerShell); the app runs on a Raspberry Pi.

```powershell
python -m unittest discover -s tests -v          # all tests
python -m unittest tests.test_report_lived_experience -v   # one module
python -m uvicorn web.app:app --host 0.0.0.0 --port 8080   # local web UI (needs .env)
python scripts/check_template_js.py              # syntax-check the JS inside index.html
python -m ruff check .                           # lint (config in ruff.toml; CI runs it)
```

- Dependencies are pinned to exact versions taken from the Pis (Python 3.12+; pinned scipy has no 3.11 wheels, so a fresh install on this PC's Python 3.11 won't resolve). Bump deliberately, run the tests, then `scripts/update.sh` installs changed requirements on each Pi.
- CI (`.github/workflows/tests.yml`) runs the unittest suite and the template JS check on every push to `master`. Dev-only deps (httpx for `TestClient`) are in `requirements-dev.txt`.

- `pytest` is **not** installed; use `unittest`.
- PowerShell here does not support `&&`; chain with `;` or run commands separately.
- `.gitignore` ignores `*.json` except `requirements.txt`, `config/*.json` and a few model files. Whitelist new tracked JSON explicitly.
- Git warns "CRLF will be replaced by LF"; that is expected (`.gitattributes` enforces LF). Ignore it.

## Deploy (Raspberry Pi)

The web UI runs as systemd unit `urban-sound-web` (uvicorn on :8080), behind a Cloudflare tunnel.

Update a Pi with one command (over SSH or in Raspberry Pi Connect's shell; one Pi is only reachable via Connect). If the new version can't install its dependencies or doesn't answer within 60 s, the script puts the previous version back and exits with an error (tests: `tests/test_update_script.py`):

```bash
~/urban-sound-collector/scripts/update.sh      # pull, install changed deps, restart, wait, print status
```

Manual equivalent and diagnostics:

```bash
cd ~/urban-sound-collector && git pull
sudo systemctl restart urban-sound-web
sudo systemctl status urban-sound-web
sudo journalctl -u urban-sound-web -f
pgrep -af main.py        # is a recording still running?
```

Recordings are separate `main.py` processes (`start_new_session=True`, unit uses `KillMode=process`), so restarting or crashing the web UI does **not** stop a recording. Only Stop in the UI or a Pi shutdown does.

Inspect never loads a whole recording: `core/overview_cache.py` streams the JSONL once into `<name>.overview.json` (stats, histograms, ≤ 3,000 chart points, a byte-offset index) and afterwards only reads appended lines or the ~2-minute window being viewed. First builds over 20 MB run in a background thread while the page polls for progress; the startup backfill pre-builds caches for older recordings. Keep heavy file work out of `async` handlers (use `run_in_threadpool`). Reports never hold readings in memory: each recording is streamed once into a `ReportPartial` (`core/report/partial.py`: 0.1 dB histograms + energy sums, hourly buckets, night totals, category counts, compact events, top peak candidates with snippets), cached as `<name>.report.json` keyed by a settings fingerprint (`core/report/cache.py`), then partials are merged (`aggregate.report_from_partials`). Events and the rolling background restart per recording. Peak memory is ~20 MB for a 3.4-day file; repeat reports only load the small summaries. Bump `REPORT_LOGIC_VERSION` in `core/report/cache.py` when report logic changes. Reports run in a worker thread with a progress line every 3 s (keeps the Cloudflare tunnel alive); a closed browser cancels the build.

## Product and UI conventions

- **Lden is internal only.** `core/report/lived_experience.py` computes EU Lden for scoring, but the UI must never show the word "Lden" or its raw value. The payload may keep `metrics.lden_db` for tests and debugging; the renderer ignores it.
- **Lived Experience card** (`zone_a.lived_experience`, rendered under the Soundscape briefing): four cards — Sleep, Home office, Baby, WHO guideline. Fixed Dutch glazing assumptions: windows closed −30 dB, open −15 dB (indoor estimates, not measurements). WHO card compares outdoor night (≤45 dBA) and around-the-clock (≤53 dBA) road-traffic limits, showing Measured / WHO limit / Difference with a consistently placed verdict tag. Keep copy short; one sentence per card.
- Card icons are Material Symbols Outlined (`bedtime`, `laptop_mac`, `crib`, `health_and_safety`), loaded from Google Fonts in `index.html`.
- **Top 3 disturbances** render at the bottom of "What is making the noise?" (Zone C), below the time-budget bars and the Sound events card, not in the executive summary.
- **Events stand out from the local background.** Default event threshold is the rolling L90 of the previous 10 minutes + 6 dB (`segmentation.threshold_mode = "rolling"`), events end at time gaps/file boundaries, split at dips of `split_dip_db` (6 dB, ≥ 2 s) between peaks so each car in continuous traffic is its own event, and are capped at `max_event_chunks` (~3 min); a fixed 45 dBA threshold made busy streets one 15-hour event. Readings inside an event take the event's voted (and rule-adjusted) label; readings outside events keep their own label; gate-closed readings are "Quiet background". The catch-all "Unclassified / Ambient" is never shown: shares are a percentage of *all* recorded time and must not be renormalized, so visible shares may sum to < 100% (bars, not pies; a header line states the hidden share).
- **Relabel rules** live in `relabel_rules` in `config/dashboard_label_map.json` (tire hiss, wet road from water labels, wet road from rain only with ≥ 20% vehicle votes).
- **Device settings never live in tracked files.** CLAP prompts/triggers/embeddings and the DASM window (edited in the web UI) are read and written via `core.user_config.user_config_path`, i.e. `config/local/` (gitignored), seeded from `config/` on first use. DASM prompts/embeddings stay tracked (baked on a PC, pulled). `scripts/update.sh` restores line-ending-only diffs and tracked defaults whose edits are already in `config/local/`.
- **Label settings** (Settings → Sound labels) save to untracked `config/local/label_settings.json`, layered over the tracked label map so `git pull` never conflicts. Seen counts come from `.labels.json` summaries; never parse whole recordings inside a request.
- The comfort A–E scoring (`comfort.py`) is separate from the lived-experience badges; don't merge them.
- Branding is **blissplot** (renamed from noiserisk, see noiserisk-map `docs/REBRAND.md`): always lower case; the wordmark is Pacifico with a mint dot (`blissplot.`), UI text is Plus Jakarta Sans, with a Beta badge. Logo and icons are in `web/static/brand/`, copied from noiserisk-map `web/assets/`.
- **Colours:** mint `--brand` (#5CCB9F) only for buttons, switches and the logo dot, always with ink text (`--on-brand`). `--accent` is the deep or light mint for links, focus and selection. Mint is never data or a verdict: charts and data bars use `--data` (sky).
- **Internal names stay noiserisk** (customers never see them): the `noiserisk.web` logger, `window.NOISERISK_PAGE`, the `noiserisk.measurement/1` export format (renaming breaks the map contract; only with a `/2`), the systemd units and the repo name.
- Time zone for reports comes from `SITE_TIMEZONE` (default `Europe/Amsterdam`); every report module uses the EU periods from `core/report/periods.py` (day 07–19, evening 19–23, night 23–07; "daytime" = 07–23). Sleep/WHO night verdicts and Lden require coverage (a full night = ≥ 6 h of 23–07; Lden needs ≥ 75% of each period) and are never extrapolated from partial data.

## Security

- The web UI refuses to start while `USC_PASSWORD` or `SECRET_KEY` is the default (or the key is < 16 chars); `USC_ALLOW_DEFAULT_SECRETS=1` is for local development only.
- Login and `/demo/<token>` lock an IP out for 15 min after 5 failures. The visitor IP comes from `CF-Connecting-IP`, trusted only when the TCP peer is loopback (cloudflared on the Pi).
- The session cookie is `Secure` when the request arrived over HTTPS (tunnel), so plain-HTTP LAN access still works.

## Workflow preferences

- When asked to "commit and push", commit to `master` and push to `origin`. Commit messages are short imperative-style sentences ending with a period, with an optional one-line body.
- Never commit `.env`, recordings, logs, or model weights.
- After substantive Python changes, run the relevant unittest module before reporting done.
- Parse recording lines with `core.jsonfast.loads` (orjson, ~2x faster, stdlib fallback), not `json.loads`.
- The collector flushes every JSONL line but `fsync`s at most every 5 s (`USC_FSYNC_INTERVAL_S`, 0 = every line) to spare the SD card.
- App startup lives in the FastAPI `lifespan` in `web/app.py` (no `@app.on_event`); use `logging`, not `print`.
