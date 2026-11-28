---
name: Acoustic event dashboard
overview: Rebuild the multi-run report around physics-first acoustic event segmentation (energy envelope + label voting), dual-track analytics, and a three-zone Data-tab dashboard with Europe/Amsterdam local hourly profiles and duration-weighted sound diet.
todos:
  - id: report-core-segment
    content: core/report segment/votes/macros + dashboard_label_map.json (envelope, grace gaps, event vote, tire-hiss)
    status: completed
  - id: report-aggregate-tz
    content: aggregate/copy/timeutil with Europe/Amsterdam; duration-weighted Zone C diet; Zone A/B Leq
    status: completed
  - id: report-api-ui
    content: POST /api/runs/report, GET /report, Data-tab multi-select, three-zone Chart.js UI (spanGaps)
    status: completed
  - id: report-tests-docs
    content: Tests for 1s grace gap, duration diet vs count, Amsterdam TZ/DST; README + .env.example
    status: completed
isProject: false
---

# Acoustic event segmentation and three-zone dashboard

## Core philosophy

**Physics first, AI second.** YAMNet’s 1 s snapshots flicker (Wind → Vehicle → Truck). Continuous **energy** (`dBA_spl` / `LAFmax_dB`) defines *when* an event exists; YAMNet labels only *vote* on *what* it was. Tire-hiss-style heuristics are event-level overrides, not endless per-misclassification rules.

```mermaid
flowchart TB
  subgraph ingestion [1_Ingestion]
    raw[JSONL_runs] --> parse[Chronological_merge_plus_Amsterdam_local_time]
  end
  subgraph dualPrep [2_Dual_prep]
    parse --> allChunks[All_chunks_with_dBA]
    parse --> votes[Eligible_vote_labels]
  end
  subgraph segment [3_Envelope_segmentation]
    allChunks --> envelope[Active_vs_quiet_on_dBA]
    envelope --> events[Time_bounded_acoustic_events]
    votes --> events
  end
  subgraph resolve [4_Resolution]
    events --> vote[Majority_vote_plus_tire_hiss_heuristic]
    vote --> macro[Map_to_4_macros]
  end
  subgraph tracks [5_Dual_track]
    allChunks --> trackA[Acoustic_track_Zones_A_B]
    macro --> trackB[Classification_track_Zone_C]
  end
  subgraph dash [6_Dashboard]
    trackA --> ZoneA[Executive_summary]
    trackA --> ZoneB[24h_Leq_profile]
    trackB --> ZoneC[Sound_diet_and_takeaway]
  end
```

**Important dual-track nuance (locked):** Do **not** drop quiet/gated rows from the stream before segmentation or Leq. Quiet samples are required for (1) true ambient Leq / hourly profile and (2) detecting valleys / grace gaps between events. Hygiene filters apply only to **which labels may vote**, not to whether a chunk exists on the acoustic timeline.

## Locked product choices

- **UI:** Data tab multi-select → **Generate report** → full-page three-zone `/report` (same shell pattern as `/analyze`).
- **Merge:** Selected `.jsonl` files stream-parsed, merged chronologically.
- **Timezone:** `SITE_TIMEZONE` from `.env`, **default `Europe/Amsterdam`** (IANA — handles CET/CEST DST automatically). Used for Zone B hour buckets, night shading (22:00–06:59 local), header dates, peak local time, takeaway. Invalid/missing → `Europe/Amsterdam` + `meta` warning. Do **not** document bare `CET` as the default (fixed UTC+1 would mis-bucket summer evenings and DST transition nights).
- **DST / repeated hours:** Bucket Zone B by local civil `hour` after `ZoneInfo` conversion. On autumn fall-back, hour 2 occurs twice — both contribute to hour-slot `2` (correct for a multi-day “hour-of-day” profile). Spring spring-forward simply has no samples in the skipped hour → `null` unless other days fill it.
- **Zone B gaps:** hourly `leq_db: null` when no samples; Chart.js **`spanGaps: true`** (no invented Leq).
- **Sound diet (duration-weighted, not event-count):** For each macro,

  \(\mathrm{pct} = 100 \times \frac{\sum \mathrm{duration\_s\ of\ events\ in\ macro}}{\sum \mathrm{duration\_s\ of\ all\ resolved\ events}}\)

  A 1 s bird chirp and a 30 s truck must **not** count equally. Payload still may expose `events` (count) for debugging, but **charts and takeaway use `event_seconds` / duration pct only**. (Energy-weighted diet is out of scope this pass; duration is the locked experience metric.)

## Module layout

New package [`core/report/`](core/report/):

| File | Role |
|------|------|
| [`timeutil.py`](core/report/timeutil.py) | UTC → local via `ZoneInfo` (default `Europe/Amsterdam`) |
| [`votes.py`](core/report/votes.py) | Vote eligibility + blacklist |
| [`segment.py`](core/report/segment.py) | Energy-envelope segmentation + `finalize_event` (vote, heuristic, Leq, duration) |
| [`macros.py`](core/report/macros.py) | Label → theme → 4 macros via config + catalog |
| [`aggregate.py`](core/report/aggregate.py) | `build_dashboard_report` → Zone A/B/C JSON; **duration-weighted** diet |
| [`copy.py`](core/report/copy.py) | Two-sentence takeaway |
| [`config/dashboard_label_map.json`](config/dashboard_label_map.json) | Thresholds, blacklist, tire-hiss, theme→macro |

Wire via [`web/app.py`](web/app.py): `POST /api/runs/report`, `GET /report`; Data-tab checkboxes in [`web/templates/index.html`](web/templates/index.html). Keep [`core/run_overview.py`](core/run_overview.py) / `/analyze` as the per-run scrubber.

## Pipeline steps

### Step A — Ingestion and hygiene (votes only)

- Stream-parse selected runs; attach local datetimes; sort by time.
- For each chunk, compute `vote_label`:
  - **Ineligible** (no vote) if `yamnet_preprocess.gated` or `top_label == "gated"` or `clap_status == "gated"` or `top_confidence < 0.25` or label on blacklist (Printer, Heart sounds, … / Domestic theme defaults).
  - Else `vote_label = top_label`.
- Acoustic fields (`dBA_spl`, `LAFmax_dB`) always kept when finite.

### Step B — Energy envelope segmentation (core)

Collector chunks are ~**0.975 s** each (`CAPTURE` rate / chunk size). Segmentation gaps are therefore counted in **chunks**, which map ~1:1 to seconds:

```json
"segmentation": {
  "active_dba_threshold": 45.0,
  "max_gap_chunks": 2,
  "min_event_chunks": 2
}
```

- `max_gap_chunks: 2` ≈ bridge up to ~2 s of below-threshold dip inside one event (e.g. truck engine lull).
- A **single** quiet chunk (~1 s) mid-pass **must not** split the event.

Algorithm (`segment_acoustic_events`):

1. Walk **all** acoustic chunks in order.
2. `is_active = dBA_spl >= active_dba_threshold`.
3. Active → start/continue event; reset quiet-gap counter; track chunks, `max_dba`, `max_lafmax`, vote labels.
4. Inactive → if event open, increment quiet-gap; while `gap <= max_gap_chunks`, keep event open (still append for continuity); if `gap > max_gap_chunks`, **finalize** and clear.
5. End of stream → finalize; drop events with `chunk_count < min_event_chunks`.

Envelope metrics: start/end (UTC + local), `duration_s` (from chunk count × nominal chunk duration or timestamp delta), peak LAFmax, event Leq from member `dBA_spl`.

**Test / debug requirement:** unit test asserts a truck-like high-SPL run with **one** interleaved quiet chunk yields **exactly one** event; optionally assert an internal `bridged_gap_chunks` counter (or equivalent) incremented ≥1 for that fixture. A second fixture with **3** consecutive quiet chunks (gap &gt; 2) yields **two** events.

### Step C — Resolution and macro-mapping

`finalize_event`:

1. Majority vote over collected vote labels → `dominant_label` (no votes → Unclassified / Ambient).
2. **Tire-hiss / confused-ambient heuristic (event-level):** if `dominant_label ∈ {Wind, White noise, Mechanical fan, …}` and `max_dba > confused_min_event_max_dba` (default **52**), set `resolved_label = "Vehicle / Tire Rolling"` (canonical string in config).
3. Else `resolved_label = dominant_label`.
4. Map to macro: Traffic & Transit | Human & Community | Environmental & Weather | Infrastructure & Mechanical | Unclassified / Ambient.

Theme→macro seeded from [`config/yamnet_label_catalog.json`](config/yamnet_label_catalog.json).

### Step D — Dual-track analytics

- **Acoustic track (A/B):** every chunk with valid levels (including quiet/gated).
  - Zone A Leq = energetic mean; context bands; peak LAFmax + **Amsterdam-local** time.
  - Zone B: Leq per local hour-of-day; night hours shaded.
- **Classification track (C):** resolved events → **duration-weighted** sound diet (`event_seconds` / total event seconds); top events by duration or max_dba; takeaway uses duration-leading macro (never “most frequent event count”).

## API payload (contract)

```python
{
  "ok": True,
  "zone_a": { "location_id", "timezone", "header_line", "leq_db", "leq_context",
              "peak_lafmax_db", "peak_lafmax_at_local", "runs", "chunk_count" },
  "zone_b": { "timezone", "hourly": [{"hour", "leq_db"|null, "period": "day"|"night"}], "night_hours" },
  "zone_c": {
    "sound_diet": [
      {"macro": "Traffic & Transit", "pct": 68.0, "event_seconds": 1200.0, "events": 40}
    ],
    "diet_basis": "duration_seconds",
    "acoustic_events_top": [...],
    "takeaway": "..."
  },
  "meta": {
    "timezone": "Europe/Amsterdam",
    "segmentation": {"active_dba_threshold": 45.0, "max_gap_chunks": 2, ...},
    "min_confidence": 0.25
  }
}
```

`pct` is always derived from `event_seconds`, not `events`. Include `"diet_basis": "duration_seconds"` so the UI cannot accidentally chart counts.

## Web UI

- Data tab: checkbox per run, Select all, **Generate report** → `/report?runs=...`.
- Report page: Zone A / B (`spanGaps`) / C duration diet + takeaway + short top events.
- Env: `SITE_TIMEZONE=Europe/Amsterdam` in [`.env.example`](.env.example) / MULTI-PI (IANA only in docs).

## Tests

- `tests/test_report_segment.py` — flickering labels → one event; **1 quiet chunk bridged** (assert single event + gap bridge); **3 quiet chunks split**; Wind-majority + high max_dba → tire override.
- `tests/test_report_votes.py` — gated/low-conf/blacklist excluded from votes; still on acoustic timeline.
- `tests/test_report_aggregate.py` — Leq math; Amsterdam local hour shift; null hours; **diet: 1 s bird + 30 s truck → truck ≈ 96.8% duration**, not 50%; takeaway smoke.

## Out of scope

- Energy-weighted sound diet variant; spectral clustering; CLAP as primary voter; PDF export; live schema changes; replacing `/analyze`.

## Verify

- Truck fixture with 1 s mid-dip → one event; 3 s valley → two events.
- Bird 1 s + truck 30 s → diet dominated by Traffic by **duration**, not 50/50.
- Quiet nights in Leq/hourly; not in sound diet.
- `meta.timezone` is `Europe/Amsterdam`; summer vs winter evening hours land correctly under DST.
- Empty hours null; chart continuous; multi-select merges date span.
