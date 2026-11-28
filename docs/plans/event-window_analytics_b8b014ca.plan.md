---
name: Event-window analytics
overview: Introduce acoustic event segmentation that merges 1-second chunks into sustained windows by loudness/spectrum continuity, then applies mitigation once per event — producing human-meaningful sound events for analytics and dashboard views.
todos:
  - id: event-types-lib
    content: Add SoundEvent types and eventAnalytics.ts with acoustic segmentation + mitigateEvent + tests
    status: completed
  - id: refactor-hourly
    content: Refactor hourlyAnalytics and comfortScore to consume events for categories, traffic, and disturbances
    status: completed
  - id: sound-events-ui
    content: Build SoundEventsTable and demote raw chunk log to technical panel
    status: completed
  - id: update-panels
    content: Update MitigatedCategoryChart, ComfortScorePanel, HourlyLevelsChart, and plainLanguage for event metrics
    status: completed
  - id: spectrum-events
    content: Add per-event spectrum aggregation and optional LevelChart event bands
    status: completed
  - id: readme-docs
    content: Document event-window approach and commit to GitHub
    status: completed
isProject: false
---

# Event-Window Analytics Refactor

## Problem

Raw data confirms the limitation of per-chunk analysis:

- **~67% of label runs are only 1 second** (median run length = 1s across files)
- **46–65% of consecutive chunks** flip `top_label` every second
- YAMNet confidence is often low on single-chunk blips (median ~0.15) but higher when a label persists
- Urban sounds (traffic pass-by, wind gusts, speech) typically last **several seconds**, so chunk-level stats over-count flicker and under-count sustained disturbance

The dashboard today treats each chunk as 1 second of category time, lists "events" as individual chunks in [`EventLogTable.tsx`](src/components/EventLogTable.tsx), and computes spikes/disturbances per chunk in [`hourlyAnalytics.ts`](src/lib/hourlyAnalytics.ts).

## Why acoustic-first, not mitigate-first?

The original plan merged chunks **after** per-chunk mitigation (same mitigated category). That was chosen because mitigation rules already exist per chunk and category charts speak in mitigated terms.

**That order has a flaw:** YAMNet labels flicker within a single physical sound (Wind → Rustling leaves → Vehicle over 10s at similar dBA). Mitigating each second separately can **split one real-world sound into multiple categories** before merging ever gets a chance to fix it.

Example from [`spectrum-test-2-minutes-2026-08-31T13-18Z.jsonl`](data/spectrum-test-2-minutes-2026-08-31T13-18Z.jsonl):

```
Wind → Rustle → Rustling leaves → Wind  (4 labels in 4 seconds, similar dBA ~45–48)
```

- **Mitigate-first:** 4 different chunk-level outcomes → fragmented or merged only if categories happen to match
- **Acoustic-first:** 1 segment (~4s) → dominant label "Wind" + mean dBA 46 → **one mitigation decision**

**Agreed approach (confirmed): acoustic segment first, then mitigate once per window.**

Physical continuity (time + loudness + spectrum) defines the event; semantic classification (YAMNet + mitigation rules) applies to the **aggregated** window.

## Recommended architecture

```mermaid
flowchart LR
  chunks[AudioChunk stream]
  segment[segmentAcousticEvents]
  aggregate[aggregateEventFeatures]
  mitigate[mitigateEvent once]
  hourly[computeHourlyStats from events]
  run[computeRunAnalytics rollup]
  ui[Dashboard panels]

  chunks --> segment --> aggregate --> mitigate
  mitigate --> hourly --> run --> ui
  mitigate --> ui
```

### Stage 1 — Acoustic segmentation (no labels)

Merge consecutive chunks into **acoustic segments** using:

| Rule | Default | Purpose |
|---|---|---|
| `MAX_GAP_SECONDS` | 2 | Allow brief dropout without splitting |
| `MAX_DBA_JUMP` | 8 | Don't merge unrelated loudness levels (pass-by vs quiet background) |
| `MIN_SEGMENT_SECONDS` | 1 | Always emit at least 1 chunk as a segment |

Optional when spectrum present on both chunks:

- `MAX_CENTROID_JUMP_HZ` | 400 | Keep spectrally similar audio together

**Do not merge by `top_label`** — labels are unreliable at 1s resolution.

### Stage 2 — Aggregate segment features

For each acoustic segment, compute:

| Feature | Method |
|---|---|
| `dominantLabel` | Mode of `top_label` (tie-break by total confidence) |
| `meanConfidence` | Mean of `top_confidence` |
| `peakDba` | Max `dBA_spl` |
| `meanDba` / `L50` | Mean or median dBA across chunks |
| `durationSeconds` | Wall-clock span (or chunk count) |
| `passesQuality` | ≥50% of chunks pass existing quality filter, OR peak dBA ≥ 40 with mean confidence ≥ 0.25 |
| `spectrum` | Median `energy_pct` + `centroid_hz` from A-weighted spectrum (when present) |

### Stage 3 — Mitigate once per segment

Add `mitigateEvent(features)` in [`yamnetMitigation.ts`](src/lib/yamnetMitigation.ts) — same rule table as `mitigateChunk`, but inputs are **event aggregates**:

- Use `dominantLabel` as the label input
- Use `L50` (or `peakDba` for spike-like blips) as the dBA input for threshold rules (Wind 52, insect 45, fan 42, etc.)
- Quality filter uses event-level `passesQuality`

This reuses existing remap logic without reclassifying every second independently.

### Stage 4 — Blip tagging

After mitigation, tag `isBlip` when:

- `durationSeconds < MIN_EVENT_SECONDS` (default 3), **unless**
- `peakDba >= MIN_BLIP_DBA` (default 55) — loud short bursts still surface as notable

## Event model

Add types in [`src/types/events.ts`](src/types/events.ts):

```typescript
interface SoundEvent {
  eventId: string;
  start: string;
  end: string;
  durationSeconds: number;
  chunkCount: number;
  dominantLabel: string;
  meanConfidence: number;
  peakDba: number;
  meanDba: number;
  passesQuality: boolean;
  category: MitigatedCategory;
  mitigationReason: string;
  isBlip: boolean;
  spectrum?: EventSpectrumStats;
}
```

Export from [`src/lib/eventAnalytics.ts`](src/lib/eventAnalytics.ts):

- `segmentAcousticEvents(chunks): AcousticSegment[]`
- `mitigateSegment(segment): SoundEvent`
- `segmentIntoEvents(chunks): SoundEvent[]` — full pipeline
- `computeRunEventAnalytics(events): RunEventAnalytics`

## Refactor analytics to consume events

### [`hourlyAnalytics.ts`](src/lib/hourlyAnalytics.ts)

| Metric today | Event-based replacement |
|---|---|
| Category `durationSeconds` | Sum of **event durations** by mitigated category |
| `trafficDurationSeconds` | Sum of traffic event durations |
| `spikeSeconds` | Duration of blip/loud events above hourly L90+15 |
| Hourly L90/L50/L10 | Keep **chunk-based** (level percentiles need per-second samples) |

### [`comfortScore.ts`](src/lib/comfortScore.ts)

- Spike penalty: based on **disturbance event-seconds** or event count, not raw chunk count
- Traffic penalty: traffic **event-seconds** per hour > 15 min

### [`plainLanguage.ts`](src/lib/plainLanguage.ts)

Event language: *"3 traffic bursts lasting 45s (18% of session)"*

## Dashboard changes

### New primary view: **Sound Events**

New [`SoundEventsTable.tsx`](src/components/SoundEventsTable.tsx) (replaces chunk log as default):

- Columns: start, duration, category, dominant label, peak dBA, blip badge
- Sort by duration / peak dBA; filter by category and "sustained only"
- Raw per-chunk log moves to **Technical details**

### Update existing panels

| Panel | Change |
|---|---|
| [`MitigatedCategoryChart.tsx`](src/components/MitigatedCategoryChart.tsx) | Event-seconds, not chunk-seconds |
| [`ComfortScorePanel.tsx`](src/components/ComfortScorePanel.tsx) | Event-based disturbance/traffic shares |
| [`HourlyLevelsChart.tsx`](src/components/HourlyLevelsChart.tsx) | Disturbance events per hour |
| [`SpectrumPanel.tsx`](src/components/SpectrumPanel.tsx) | Event-weighted hourly energy when spectrum present |
| [`LevelChart.tsx`](src/components/LevelChart.tsx) | Optional category-colored event bands |

### [`Dashboard.tsx`](src/components/Dashboard.tsx)

```typescript
const events = useMemo(() => segmentIntoEvents(filteredChunks), [filteredChunks]);
const analytics = useMemo(() => computeRunAnalytics(filteredChunks, events), ...);
```

## Backward compatibility

- No spectrum required — segmentation uses time + dBA; spectrum refines when available
- No API changes — events computed client-side from `/api/chunks`
- Existing mitigation tests unchanged; add event-level tests in [`eventAnalytics.test.ts`](src/lib/__tests__/eventAnalytics.test.ts)

## README update

Document:

- Acoustic-first pipeline (segment → aggregate → mitigate)
- Why labels flicker at 1s but events represent real sounds
- Tunable constants (`MAX_GAP_SECONDS`, `MAX_DBA_JUMP`, `MIN_EVENT_SECONDS`)

## Implementation order

1. Types + `eventAnalytics.ts` + `mitigateEvent()` + tests
2. Refactor `hourlyAnalytics` + `comfortScore` for events
3. `SoundEventsTable` + Dashboard wiring
4. Update category/comfort/hourly panels + plain language
5. Event-weighted spectrum + LevelChart bands
6. README + commit

## Expected outcome on spectrum test file

[`spectrum-test-2-minutes-2026-08-31T13-18Z.jsonl`](data/spectrum-test-2-minutes-2026-08-31T13-18Z.jsonl):

- Wind/Rustle label flicker at stable dBA → **one nature segment** (~4–12s) instead of many 1s rows
- Vehicle x13 at rising dBA → **one traffic event** (~13s)
- ~61 label runs → ~15–25 acoustic events after segmentation
- Dashboard reflects **what happened outside**, not per-second classifier noise
