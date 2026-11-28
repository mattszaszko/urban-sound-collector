---
name: Lived Experience Report
overview: Add a deterministic "Lived Experience & Health Impact" card under the Soundscape briefing, driven internally by Lden/Lnight plus fixed Dutch glazing attenuation (Lden never shown in the UI), and move Top 3 disturbances into the "What is making the noise?" zone.
todos:
  - id: lived-py
    content: Add lived_experience.py builder + attach zone_a.lived_experience in aggregate.py
    status: completed
  - id: lived-ui
    content: Render Lived Experience card under briefing with badges/grid CSS
    status: completed
  - id: move-top3
    content: Move Top 3 disturbances from Zone A impact into Zone C
    status: completed
  - id: methodology-tests
    content: Update methodology copy and add unit tests for attenuation/badges/internal Lden (UI never shows Lden)
    status: completed
isProject: false
---

# Lived Experience & Health Impact report card

## Current layout (what changes)

Executive summary today ([web/templates/index.html](web/templates/index.html) `#report-zone-a`):

1. Typical level + Acoustic comfort KPIs
2. **Top 3 disturbances** (in `#rpt-impact`)
3. Soundscape briefing (`#rpt-takeaway`)

Target order:

1. KPIs (unchanged)
2. Soundscape briefing
3. **New: Lived Experience & Health Impact**
4. Noise profile (unchanged)
5. **What is making the noise?** with **Top 3 disturbances moved here** (above the budget charts)

```mermaid
flowchart TB
  zoneA[Executive summary]
  briefing[Soundscape briefing]
  lived[Lived Experience card]
  zoneB[Noise profile]
  zoneC[What is making the noise]
  top3[Top 3 disturbances]
  budget[Time budget charts]

  zoneA --> briefing --> lived --> zoneB --> zoneC
  zoneC --> top3 --> budget
```

## Metrics & attenuation (Python)

There is **no** `lden` / indoor attenuation today. Closest night metric is `comfort_rating.inputs.l_night_db` in [core/report/comfort.py](core/report/comfort.py) (`NIGHT_REF_DB = 40`).

Add a small builder module [core/report/lived_experience.py](core/report/lived_experience.py) and attach `zone_a.lived_experience` from [core/report/aggregate.py](core/report/aggregate.py).

**Exterior inputs (from existing chunks) — computed internally:**

- `lnight_db` — energetic L<sub>eq</sub> of night chunks (use EU night 23:00–06:59 for L<sub>den</sub> consistency; sleep badges use this night mean)
- `lden_db` — EU-style L<sub>den</sub> from day / evening / night energetic means with weights +0 / +5 / +10 (day 07:00–18:59, evening 19:00–22:59, night 23:00–06:59). If a period has no coverage, omit that term and renormalize duration weights; mark `insufficient_data` when night (for sleep) or L<sub>den</sub> (for office) cannot be formed.

**L<sub>den</sub> is calculation-only — never shown in the report UI.** Do not print “Lden”, “L<sub>den</sub>”, or the raw L<sub>den</sub> dB value on the Lived Experience card, KPIs, or briefing. Prose talks about “outside levels”, “daytime traffic”, “at night”, and windows open/closed only. The JSON payload may keep `lden_db` under `lived_experience.metrics` for tests/debug; the renderer ignores it.

**Fixed Dutch façade assumptions (constants, documented in methodology):**

- Windows closed (double glazing): **−30 dB**
- Windows open (ventilation): **−15 dB**

Indoor estimates: `indoor_closed = exterior − 30`, `indoor_open = exterior − 15` (clamped at a sensible floor, e.g. 20 dBA).

**Category badges (place-style labels per dimension):**

| Dimension | Driver | Badge ladder (examples) |
|-----------|--------|-------------------------|
| Sleep | `lnight` indoor open/closed vs ~30 / 40 / 45 indoor | `Well protected` → `Protected if windows closed` → `Easily disrupted when open` → `High sleep disruption risk` |
| Home office | **`lden` indoor** open/closed vs ~35 / 45 / 50 (WHO-style annoyance framing, described in plain language) | `Focus-friendly closed` / `Calls need windows closed` / `Distracting even closed` |
| Baby rest | night (+ day) indoor open, plus peak LAFmax from `top_disturbances` | `Protected naps (closed)` → `Sensitive when open` → `Sensitive Environment Alert` |

Each dimension returns: `id`, `title`, `badge` `{label, tone: ok|watch|alert}`, `summary` (1–2 sentence prose). Optional numeric helpers for copy generation stay out of the rendered UI unless needed as plain “about X dBA indoors with windows closed” phrasing — still no L<sub>den</sub> label.

Copy stays deterministic and empathetic (same spirit as [core/report/copy.py](core/report/copy.py) `build_takeaway`) — no LLM.

Wire into `zone_a` next to `briefing` in `aggregate.py` (around the existing `zone_a = { ... "comfort_rating": ... }` block ~688–709).

## UI (HTML / CSS / JS)

**1. Lived Experience card** — new empty host under briefing in `#report-zone-a`:

```html
<div class="lived-experience-box" id="rpt-lived-experience" hidden></div>
```

Render from `applyReportPayload` after `renderReportBriefing`:

- Card title: **Lived Experience & Health Impact**
- Short plain-language subline only (e.g. how closed vs open windows change indoor experience) — **no L<sub>den</sub> / L<sub>night</sub> labels or metric dump**
- 3-column responsive grid (stack on mobile) for Sleep / Home office / Baby
- Soft badges (`ok` green-muted, `watch` soft yellow, `alert` soft red) + small check/info SVG icons
- Match existing report tokens (`--bg`, `--border`, `--muted`, impact-card patterns already used for comfort)

**2. Move Top 3 disturbances**

- Stop embedding `renderTopDisturbancesCard` inside `renderReportImpact` ([web/templates/index.html](web/templates/index.html) ~5963–5974)
- Add `#rpt-zone-c-disturbances` at the top of `#report-zone-c` (before budget toggles)
- Call `renderTopDisturbancesCard` from `applyReportPayload` into that host; keep snippet charts / Inspect links as today
- Retitle panel copy slightly if needed (“Loudest moments”) while keeping “Top 3” wording recognizable

**3. Methodology** — add a short paragraph under “How this report is built” (technical readers only):

- Lived Experience indoor stories use fixed −30 / −15 dB façade assumptions (not measured indoor levels)
- Scoring uses outdoor night L<sub>eq</sub> for sleep and EU L<sub>den</sub> for daytime/annoyance framing; the dashboard does not display L<sub>den</sub>
- Badge thresholds reference WHO-oriented indoor night (~30 dBA) / speech (~35–45 dBA) heuristics
- Top 3 peaks now live under “What is making the noise?”

## Tests

Extend or add focused unit tests under `tests/`:

- Attenuation + badge boundaries for sleep/office/baby (fixture night/day levels)
- L<sub>den</sub> helper with missing evening/night coverage
- Aggregate smoke: `zone_a.lived_experience` present when chunks exist

## Out of scope

- Measuring real indoor levels or user-configurable glazing dB
- Changing comfort A–E scoring
- Rewriting Soundscape briefing text (it can stay; lived card is the new human layer below it)
