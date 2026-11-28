---
name: Acoustic Comfort Rating
overview: Add an A–E Acoustic Comfort Rating to the executive summary (right side), scored from night Leq, day L50, and noisy-moment %, with partial-data rescaling plus a warning, and document the formula in How this report is built.
todos:
  - id: comfort-score
    content: Implement comfort rating score/grade helpers + zone_a.comfort_rating payload
    status: completed
  - id: comfort-tests
    content: Unit tests for penalties, caps, partial-data rescale, grade bands
    status: completed
  - id: comfort-ui
    content: Executive summary right-side A–E scale with highlight, score, insufficient-data warning
    status: completed
  - id: comfort-docs
    content: Document rating formula in How this report is built; fix noisy/gated wording
    status: completed
isProject: false
---

# Acoustic Comfort Rating (A–E)

## Decisions locked in

- **Day/night windows:** reuse existing report hours — night 22:00–06:59, day 07:00–21:59 (`NIGHT_HOURS` / `DAY_HOURS` in [core/report/aggregate.py](core/report/aggregate.py)).
- **L_night:** energetic Leq of night-period chunks.
- **Day baseline:** L50 of day-period chunks.
- **Volatility:** **% noisy moments** = share of ungated chunks over the whole selection (`100 - gated_pct`), same meaning as the noise-profile bars.
- **Missing period data:** omit that factor’s penalty, **rescale** remaining penalties so max still totals 100, and surface an **insufficient-data warning**.
- **UI:** rating scale on the **right** of the executive summary; Typical level + Peak stay on the left.
- **Methodology:** expand “How this report is built” with a full rating explanation.

## Score formula

Start at **100**, subtract capped penalties:

1. **Night floor (max -40)** — if night chunks exist  
   `penalty = min(40, max(0, (L_night - 40) * 2))`

2. **Day baseline (max -35)** — if day chunks exist  
   `penalty = min(35, max(0, (L50_day - 45) * 1.5))`

3. **Volatility (max -25)** — if any chunks exist  
   `noisy_pct = 100 * ungated_count / chunk_count`  
   `penalty = min(25, max(0, (noisy_pct - 10) * 1))`

**Partial coverage rescale:** let `caps` be the sum of maxes for factors that have data (e.g. day + volatility only = 35 + 25 = 60). Multiply each applied penalty by `100 / caps` before summing (so a day-only site can still reach Intense, but is flagged).

`Score = clamp(0..100, round(100 - sum(scaled_penalties)))`

- **85–100 → A Tranquil** (bright green)
- **70–84 → B Balanced** (soft green)
- **55–69 → C Active** (warm yellow)
- **40–54 → D Vibrant** (soft amber)
- **&lt;40 → E Intense** (coral red)

**Insufficient-data warning** when either day or night chunk set is empty. Example copy: “Rated from daytime data only — nighttime wasn’t in this selection.” Payload includes which factors were used.

## Backend

Add pure helpers in [core/report/aggregate.py](core/report/aggregate.py) (or small `core/report/comfort.py` if cleaner):

- Split chunks by existing `NIGHT_HOURS`.
- Compute `l_night_db` (Leq), `l50_day_db`, `noisy_pct`, per-factor raw penalties, scale factor, final `score` / `grade` / `label`.
- Attach under `zone_a.comfort_rating`.

Approx payload:

```json
{
  "score": 72,
  "grade": "B",
  "label": "Balanced",
  "insufficient_data": true,
  "coverage": {"day": true, "night": false},
  "inputs": {"l_night_db": null, "l50_day_db": 54.0, "noisy_pct": 22.0},
  "penalties": {"night": 0, "day": 22.5, "volatility": 12.0, "scale": 1.667}
}
```

Tests in [tests/test_report_aggregate.py](tests/test_report_aggregate.py): full day+night path, day-only rescale + flag, grade boundaries, penalty caps.

## Frontend

In [web/templates/index.html](web/templates/index.html):

- Restructure `#report-zone-a` so `#rpt-impact` (left) and `#rpt-comfort` (right) sit in a two-column row on desktop; stack on mobile.
- Compact **vertical energy-label stack** A→E with category names; **highlight** the active grade with a pointer; show score + label under it.
- If `insufficient_data`, muted warning under the scale.
- Theme-aware grade colors via CSS variables (light + dark).

## Methodology copy

In **How this report is built**, add a subsection covering:

- What A–E means (Tranquil … Intense).
- Exact windows (22:00–06:59 / 07:00–21:59).
- The three penalties, caps, and short examples.
- Noisy moments = ungated share (align with the chart; fix the existing gated/noisy wording mix-up while editing).
- Partial-data rescaling and the warning.

## Out of scope

- Changing global night hours.
- L10−L90 volatility (revisit later if gate-dependence is an issue).
- Screenshots unless requested.
