---
name: Adaptive gain warmth
overview: Tie the AGC gain cap to the same L90 ambient floor as the gate so max boost adapts to any site. Aim YAMNet near −23 dBFS, but never allow boosting the ambient floor all the way to target; skip/release chunks that still cannot reach within 12 dB of target after the dynamic cap.
todos:
  - id: adaptive-max-gain
    content: Derive max_gain_db from L90 floor via target - floor - margin, clamped
    status: completed
  - id: warmth-gate
    content: Require gate_level+max_gain >= target-slack to open; cold hold uses release
    status: completed
  - id: cli-meta
    content: Wire CLI/metadata for margin, slack, gain clamp bounds; remove fixed 24-only cap path
    status: completed
  - id: tests-docs
    content: Unit tests for floor-relative max gain + warmth; README rationale
    status: completed
isProject: false
---

# Dynamic L90-tied gain + cold-skip

## Problem

Fixed `max_gain_db = 24` leaves quiet sites feeding YAMNet at ~−50 dBFS. A discrete “if floor &lt; −70 use 36” switch only fits *this* quiet location. Gating is already site-adaptive via a 300-chunk L90 floor — gain should use that same floor.

Yes: the gate’s ambient floor is the 10th percentile of the last **300** full-chunk post-HPF RMS values (~5 min). That is the calibration signal for dynamic gain too.

## Chosen logic (location-agnostic)

AGC already computes ideal gain toward **`target_dbfs = −23`**. The only site-sensitive piece is the **cap**. Derive it from the live L90 floor:

```text
max_gain_db = clamp(
  target_dbfs - ambient_floor_dbfs - ambient_gain_margin_db,
  max_gain_min_db,
  max_gain_ceiling_db
)
```

Meaning: at full allowed boost, the **ambient floor** would land at `target − margin`, not at target. Pure background is never normalized into YAMNet’s sweet spot; events louder than the floor can still climb toward −23.

Warmth (approach-3 cold skip), also relative to target:

```text
effective_dbfs = gate_level_dbfs + max_gain_db
allow if effective_dbfs >= target_dbfs - effective_slack_db
```

```mermaid
flowchart TD
  buf["L90 buffer 300 chunks"]
  buf --> floor[ambient_floor]
  floor --> maxG["max_gain = clamp(target - floor - margin)"]
  lvl[gate_level]
  maxG --> eff["effective = gate_level + max_gain"]
  eff -->|"effective >= target - slack"| allow[Open or hold]
  eff -->|"too cold"| deny[Block open / release hold]
  allow --> agc["AGC toward target, capped by max_gain"]
  agc --> yam[YAMNet]
```

### Defaults and why

| Constant | Default | Role |
|---|---|---|
| `target_dbfs` | **−23** | YAMNet-oriented aim (unchanged) |
| `ambient_gain_margin_db` | **18** | How far below target the *floor* may sit after max boost. At floor −77 → `max_gain = −23 − (−77) − 18 = 36` (matches the quiet-site suggestion). At floor −60 → `max_gain = 19`. At floor −50 → hits the min clamp. |
| `effective_slack_db` | **12** | Open only if we can reach at least **−35 dBFS** (`target − 12`). With margin 18 this needs roughly `gate_level ≳ floor + 6` — slightly stricter than L90 open at floor+5, so barely-open cold chunks stay gated. |
| `max_gain_ceiling_db` | **40** | Hard safety vs old uncapped +45…+70 chaos |
| `max_gain_min_db` | **12** | Always allow modest boost in loud environments |

Worked examples:

- Floor **−77** (your log): max_gain **36**; warmth needs gate_level ≥ **−71**; open threshold ≈ **−72** → borderline L90 opens fail warmth; real events a few dB louder pass and can approach −23.
- Floor **−60** (busier street): max_gain **19**; warmth needs gate_level ≥ **−54**; open ≈ **−55**.
- Floor **−50**: max_gain **12** (min); warmth needs ≥ **−47**.

Same formulas everywhere — no −70 site switch.

### Behavior in code

In [`core/yamnet_preprocess.py`](core/yamnet_preprocess.py):

1. After thresholds from L90 floor, compute **`_effective_max_gain_db()`** with the formula above.
2. **Warmth** using that max gain and `target − slack`.
3. **Open** (l90/delta) only if warmth passes; else stay closed.
4. **Hold**: if warmth fails, treat as below-open (release streak → close in 2 chunks) so cold tails die quickly.
5. **AGC**: ideal gain to target, peak limit, then clamp to dynamic max gain.
6. **Metadata**: `ambient_noise_floor_dbfs`, `max_gain_db` (effective), `ambient_gain_margin_db`, `effective_slack_db`, `min_effective_dbfs` (`target − slack`), `effective_level_dbfs`, clamp bounds. Remove the fixed single-cap mental model from docs.

CLI in [`main.py`](main.py):

- Keep `--yamnet-target-dbfs`
- Replace fixed-only cap UX with:
  - `--yamnet-ambient-gain-margin-db` (18)
  - `--yamnet-effective-slack-db` (12)
  - `--yamnet-max-gain-ceiling-db` (40)
  - `--yamnet-max-gain-min-db` (12)
- Drop or repurpose `--yamnet-max-gain-db` (no discrete 24/36 quiet switch)

Tests: floor −77 → max≈36; floor −60 → max≈19; warmth blocks gate_level just below threshold; AGC respects dynamic cap; loud floor uses min clamp.

README: one short “gain tracks L90 floor” note with the formula.

## Out of scope

- Changing L90 window (300), sensitivity (5), delta, or release chunks
- Confidence-based label filters
- Removing the ceiling entirely
