---
name: Dashboard report pipeline
overview: Add acoustic-event segmentation (energy envelope + label voting), cleaning/relabeling, and three-zone dashboard aggregations—multi-select Data-tab report with CET-local hourly buckets and continuous Zone B charts.
todos:
  - id: report-config-clean
    content: "config/dashboard_label_map.json + clean filters/tire-hiss + acoustic segment.py (envelope, gaps, majority vote)"
  - id: report-aggregate
    content: "core/report/aggregate.py + copy.py with SITE_TIMEZONE=CET local hour bucketing and Zone A/B/C from acoustic events"
  - id: report-api-ui
    content: "POST /api/runs/report, GET /report, Data-tab multi-select, three-zone Chart.js UI (spanGaps)"
  - id: report-tests-docs
    content: "Tests for segment/vote/tire-hiss/timezone; README + .env.example SITE_TIMEZONE=CET default"
isProject: false
---

# Multi-run noise report dashboard

## Locked design choices

- **UI scope:** Full three-zone report page in the web UI (not JSON-only).
- **Multi-run merge:** Parse selected runs, attach local timestamps, then **merge chronologically** into one stream for a single dashboard. Header shows site from `SITE_LABEL` when set, else dominant `device_id`, plus the overall **local** date range.
- **Two tracks of data (important):**
  - **Acoustic track (Zones A/B + event boundaries):** all chunks with valid `dBA_spl` / `LAFmax_dB`, including silence-gated ones — acoustic truth must not drop quiet periods.
  - **Classification track (labels inside events):** filtered / chunk-relabeled YAMNet tags used only as **votes** when resolving what an acoustic event was.
- **Gate filter (classification votes only):** a chunk’s label is ineligible for voting if `yamnet_preprocess.gated` **or** `top_label == "gated"` **or** `clap_status == "gated"` **or** `top_confidence < 0.25` (configurable). The chunk may still belong to an acoustic event via loudness.
- **Primary grouping = acoustic event segmentation (not label matching):** carve multi-chunk events from the **energy envelope** (`dBA_spl`, with `LAFmax_dB` available for peak stats). Labels may flicker (Wind → Vehicle → Truck); continuity of elevated SPL glues them into one event. This is the generalization beyond one-off tire-hiss rules.
- **Label resolution:** majority vote over eligible labels inside each acoustic event, then config heuristics (tire-hiss / wind cluster → traffic) when the dominant vote is still a known false-positive class at high event `max_dba`. Map `resolved_label` → macro.
- **Chunk-level tire-hiss** remains as a **pre-vote** assist (absolute + rolling-median relative rule). Event-level heuristic still applies after voting so mixed Wind/Vehicle passes resolve as traffic even when Wind wins the count.
- **Timezone:** convert UTC `created_at` via **`SITE_TIMEZONE`**; **default `CET`**. Night = local **22:00–06:59**; day = **07:00–21:59**. Invalid/missing → `CET` with `meta` warning. Overrides allowed (e.g. `Europe/Amsterdam` for DST-aware civil time).
- **Zone B empty hours:** `leq_db: null` (no acoustic interpolation); Chart.js **`spanGaps: true`**.

## Architecture

```mermaid
flowchart TB
  select[Data_tab_multi_select] --> api["POST /api/runs/report"]
  api --> load[Stream_parse_selected_JSONLs]
  load --> tz[Attach_local_timestamps_SITE_TIMEZONE]
  tz --> acoustic[Acoustic_track]
  tz --> votes[Eligible_classification_votes]
  acoustic --> segment[Energy_envelope_segmentation]
  votes --> segment
  segment --> resolve[Majority_vote_plus_heuristics]
  resolve --> macros[Map_to_macro_categories]
  acoustic --> zoneA[Zone_A_header_Leq_peak]
  acoustic --> zoneB[Zone_B_hourly_Leq_local]
  macros --> zoneC[Zone_C_sound_diet_takeaway]
  zoneA --> page["/report page"]
  zoneB --> page
  zoneC --> page
```

## Module layout (new)

Put report logic under [`core/report/`](core/report/):

| File | Responsibility |
|------|----------------|
| [`core/report/timeutil.py`](core/report/timeutil.py) | UTC `created_at` → local via `ZoneInfo(SITE_TIMEZONE)` (default `CET`) |
| [`core/report/clean.py`](core/report/clean.py) | Vote eligibility filter; chunk-level tire-hiss pre-vote; label→theme→macro helpers |
| [`core/report/segment.py`](core/report/segment.py) | Acoustic envelope segmentation + event finalize (vote, heuristics, Leq, duration) |
| [`core/report/aggregate.py`](core/report/aggregate.py) | Zone A/B/C builders from acoustic track + resolved events |
| [`core/report/copy.py`](core/report/copy.py) | 2-sentence takeaway |
| [`config/dashboard_label_map.json`](config/dashboard_label_map.json) | Blacklist, tire-hiss, segmentation thresholds, theme→macro, display overrides |

Env ([`.env.example`](.env.example), [`docs/MULTI-PI.md`](docs/MULTI-PI.md)):

- `SITE_TIMEZONE=CET` (default when unset; invalid → `CET` + `meta` warning)

### Label map config (seeded, editable)

Theme → 4 macros (plus Unclassified):

- **Traffic & Transit** ← `Vehicles` (+ tire-hiss / traffic-event targets)
- **Human & Community** ← `Human voice`, `Human non-speech`, `Music`, `Animals`
- **Environmental & Weather** ← `Nature and weather`, `Environments / noise`
- **Infrastructure & Mechanical** ← `Tools and industry`, `Alarms and signals`
- **Blacklist / drop from votes** ← `Domestic / interior` defaults (Printer, Heart sounds, …) plus explicit name list
- **Unclassified / Ambient** ← `Other`, unmapped, empty vote set after filters

### Chunk-level tire-hiss (pre-vote assist)

```json
"tire_hiss": {
  "source_labels": ["Wind", "White noise", "Mechanical fan"],
  "target_label": "Vehicle / Tire Rolling",
  "target_macro": "Traffic & Transit",
  "min_dba": 50.0,
  "rolling_window_chunks": 60,
  "margin_db": 5.0
}
```

Chunk rule: label ∈ `source_labels` **and** `dBA_spl > max(min_dba, rolling_median_dba + margin_db)` → rewrite label before voting. Rolling median from prior acoustic-track levels.

### Acoustic segmentation config

```json
"segmentation": {
  "active_dba_threshold": 45.0,
  "max_gap_chunks": 2,
  "min_event_chunks": 2,
  "confused_ambient_labels": ["Wind", "White noise", "Mechanical fan"],
  "confused_override_label": "Vehicle / Traffic Event",
  "confused_override_macro": "Traffic & Transit",
  "confused_min_event_max_dba": 52.0
}
```

- **`active_dba_threshold`:** chunk is “active” if `dBA_spl >=` threshold (energy peak/plateau).
- **`max_gap_chunks`:** allow up to N consecutive **below-threshold** chunks inside an open event (grace for brief dips mid truck-pass) before closing. Exceeding the gap finalizes the event.
- **`min_event_chunks`:** discard tiny blips shorter than this after finalize (optional; default 2 ≈ 2 s).

## Part 1 — Cleaning + acoustic event pipeline

After local timestamp attach and chronological merge:

### A. Prepare streams

1. **Acoustic chunks:** every record with finite `dBA_spl` (and optional `LAFmax_dB`).
2. **Vote labels:** for each chunk, if eligible after gate/confidence/blacklist filters, apply chunk tire-hiss rewrite; store `vote_label` (else `null`).

### B. Segment by energy envelope (`segment_acoustic_events`)

Walk acoustic chunks in order (mountain / valley model):

1. Active (`dBA_spl >= active_dba_threshold`) → start or continue current event; track `max_dba`, `max_lafmax`, chunk list, vote labels.
2. Inactive → if an event is open, count quiet gap; if gap ≤ `max_gap_chunks`, keep event open (still append chunk for timing continuity but votes from quiet/gated chunks usually null); if gap exceeds limit, **finalize** and clear.
3. End of stream → finalize any open event.

This glues Wind→Vehicle→Truck→Vehicle into **one** event when SPL stays elevated, without needing a rule per misclassification.

### C. Finalize event (voting + heuristics)

For each raw event:

1. `Counter` over non-null `vote_label`s → `dominant_label`.
2. If no votes → `resolved_label = "Unclassified / Ambient"` (or leave unlabeled ambient elevated noise).
3. Else if `dominant_label ∈ confused_ambient_labels` **and** `event.max_dba >= confused_min_event_max_dba` → `resolved_label = confused_override_label` (covers tire-hiss-like majority-Wind truck passes).
4. Else → `resolved_label = dominant_label`.
5. Map to **macro**; compute `duration_s`, event Leq from member `dBA_spl`, local start/end.
6. Drop if `chunk_count < min_event_chunks`.

Emit `acoustic_events[]` for Zone C / takeaway (replace pure label-persistence macro-events).

**Note:** Label persistence smoothing (3-chunk sticky macros) is **not** the primary Zone C grouping anymore; energy segmentation + voting supersedes it. No separate disco-flicker pass required once events are envelope-based.

Unit tests in `tests/test_report_segment.py` + `tests/test_report_clean.py`:

- Mixed labels under continuous high SPL → single event; dominant or confused-override as expected.
- Two loud bursts separated by >`max_gap_chunks` quiet → two events.
- Relative tire-hiss chunk rewrite; event-level Wind majority + high `max_dba` → traffic override.
- Blacklisted / low-confidence labels excluded from votes but loud gated chunks still shape envelope.

## Part 2 — Aggregations (`aggregate.py`)

Output shape (stable contract for the UI):

```python
{
  "ok": True,
  "zone_a": {
    "location_id": "...",
    "timezone": "CET",
    "date_start": "YYYY-MM-DD",
    "date_end": "YYYY-MM-DD",
    "header_line": "Site: … | Oct 11 – Oct 14",
    "leq_db": 54.2,
    "leq_context": "Normal Conversation",
    "peak_lafmax_db": 82.1,
    "peak_lafmax_at_local": "2026-10-12 14:03:21",
    "peak_lafmax_at_utc": "...Z",
    "runs": [{"name": "...", "chunks": N}, ...],
    "chunk_count": N,
  },
  "zone_b": {
    "timezone": "CET",
    "hourly": [{"hour": 0, "leq_db": 48.1, "period": "night"}, ...],
    "night_hours": [22, 23, 0, 1, 2, 3, 4, 5, 6],
  },
  "zone_c": {
    "sound_diet": [{"macro": "...", "pct": ..., "event_seconds": ..., "events": ...}, ...],
    "acoustic_events_top": [
      {"resolved_label": "...", "macro": "...", "start_local": "...", "duration_s": ..., "max_dba": ..., "leq_db": ...}
    ],
    "takeaway": "Two sentences...",
  },
  "meta": {
    "min_confidence": 0.25,
    "timezone": "CET",
    "segmentation": {"active_dba_threshold": 45.0, "max_gap_chunks": 2, ...},
    "tire_hiss": {"min_dba": 50.0, "margin_db": 5.0, ...},
  }
}
```

- **Leq / context / hourly:** unchanged acoustics math on full acoustic track; hourly buckets use **local** hour.
- **Sound diet:** share of **acoustic-event duration** (sum of event `duration_s` or active member chunks) per resolved **macro**. Below-threshold ambient between events is **not** forced into the diet as a fifth “silence” category unless we later add an explicit Ambient time share; this pass attributes only segmented elevated events (document in UI copy: “of detected noise events”).
- **Takeaway:** peak local daytime hour band; top macro from diet; night-floor from nighttime hourly Leqs; may mention dominant resolved event class when useful.

## Web API + UI

### Backend ([`web/app.py`](web/app.py))

- Read `SITE_TIMEZONE` (default `CET`) alongside `SITE_LABEL`.
- `POST /api/runs/report` — auth; `{ "files": [...], "min_confidence": 0.25 }`; path-guard; stream-parse; `build_dashboard_report(...)`.
- `GET /report?runs=` — report shell; JS POSTs file list.

### Data tab ([`web/templates/index.html`](web/templates/index.html))

- Checkboxes + **Generate report** → `/report?runs=...`; Select all optional.

### Report page

- Zone A / B / C as before; Zone C shows diet + short **top acoustic events** list (resolved label, duration, max dBA) and takeaway.
- Zone B: `spanGaps: true`, night styling.

## Tests / docs

- Segment + vote + gap + confused-override fixtures.
- Aggregate timezone CET shift, null hours, diet by event duration.
- README + `.env.example`: multi-run report, acoustic segmentation overview, `SITE_TIMEZONE=CET`.

## Out of scope (this pass)

- Full spectral similarity clustering (MFCC/embedding distances) — energy envelope + voting only; spectrum fields may be used later.
- PDF export; live inference changes; replacing `/analyze` scrub UI.
- CLAP labels as primary votes (YAMNet `top_label` after cleaning only; CLAP can be a future vote source).
- Interpolating Leq for offline hours.

## Verify

- Truck-like fixture: Wind / Vehicle / Truck / Vehicle under continuous high SPL → **one** acoustic event; resolved traffic-ish label/macro.
- Two horns separated by 5 quiet chunks → two events.
- Tire-hiss chunk rewrite still works; event with majority Wind + high `max_dba` → traffic override even without chunk rewrite.
- Quiet corridor median prevents constant Wind→tire at ambient.
- Zones A/B ignore label flicker; Zone C diet reflects event macros.
- `meta.timezone` defaults to `CET`; hourly night band is local.
- Empty hours `null` + continuous chart line.
