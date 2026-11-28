---
name: YAMNet Label Taxonomy
overview: Design a YAMNet label→family taxonomy for urban sensing, move mitigation rules onto families (with dBA-aware remaps), and optionally use family continuity to refine acoustic event grouping without reintroducing 1-second flicker.
todos: []
isProject: false
---

# YAMNet label taxonomy for urban mitigation and grouping

## How this fits what you already have

Today you have two separate systems:

1. **Acoustic grouping** ([`src/lib/eventAnalytics.ts`](src/lib/eventAnalytics.ts)) — merges chunks by gap / dBA / centroid; **ignores labels**
2. **Label mitigation** ([`src/lib/yamnetMitigation.ts`](src/lib/yamnetMitigation.ts)) — sparse string sets + remaps (fan→traffic, heartbeat→traffic, loud insects→traffic)

Your proposal unifies them with a third layer in between:

```mermaid
flowchart TD
  raw[YAMNet raw label]
  family[Label family taxonomy]
  acoustic[Acoustic continuity: gap + dBA + centroid]
  familyGate[Family continuity gate]
  event[SoundEvent segment]
  mitigate[Family-based urban mitigation]
  category[Homeowner category]

  raw --> family
  acoustic --> familyGate
  family --> familyGate
  familyGate --> event
  event --> mitigate
  family --> mitigate
  mitigate --> category
```

**Key idea:** grouping uses *family* (stable), not *exact label* (flickery). Mitigation remaps *families* under urban priors, not one-off strings.

---

## Step 1 — Build the taxonomy (label → family)

YAMNet has ~521 AudioSet classes. You do **not** need to hand-curate all of them on day one.

**Practical approach:**

1. Export the official YAMNet / AudioSet class list (521 names).
2. Define ~15–25 **urban families** that match how you reason about outdoor sound, e.g.:

| Family ID | Examples | Urban prior |
|---|---|---|
| `road_vehicle` | Vehicle, Car, Truck, Motorcycle, Traffic noise | Likely real |
| `engine_pulse` | Engine, Heartbeat*, Fan* (post-remap candidates) | Often engine misread |
| `tire_hiss` | White noise, Static, Ocean | Wet-road / tire |
| `siren_alarm` | Siren, Emergency vehicle | Likely real |
| `speech_human` | Speech, Crowd, Footsteps, Music | Likely real |
| `weather` | Wind, Rain, Thunderstorm | Real at moderate dBA |
| `bird_nature` | Bird, Chirp, Rustling leaves | Likely real |
| `insect` | Bee, Insect, Fly | Implausible when loud outdoors |
| `mechanical_fan` | Fan, Mechanical fan, Helicopter, Lawnmower | Scooter/engine at ≥42 dBA |
| `indoor_room` | Inside small room, Silence | Context / filter |
| `other_unmapped` | everything else | Review bucket |

3. Map each YAMNet label → exactly one family (exact match + a few aliases). Unmapped → `other_unmapped`.
4. Seed the map from **labels that actually appear in your JSONL**, then expand coverage over time — don’t block on full 521 coverage.

**File shape (new):** [`src/lib/yamnetTaxonomy.ts`](src/lib/yamnetTaxonomy.ts)

```ts
export type YamnetFamily =
  | "road_vehicle" | "engine_pulse" | "tire_hiss" | "siren_alarm"
  | "speech_human" | "weather" | "bird_nature" | "insect"
  | "mechanical_fan" | "indoor_room" | "other_unmapped";

export function familyForLabel(rawLabel: string): YamnetFamily;
export function familiesAreCompatible(a: YamnetFamily, b: YamnetFamily): boolean;
```

Compatibility matrix is the grouping refinement: e.g. `road_vehicle` ↔ `mechanical_fan` ↔ `tire_hiss` are compatible (same physical street scene); `speech_human` ↔ `insect` are not.

---

## Step 2 — Move mitigation onto families

Replace today’s scattered `Set`s in [`yamnetMitigation.ts`](src/lib/yamnetMitigation.ts) with **rules on families**:

```ts
// Pseudocode
function classifyFamily(family: YamnetFamily, dBA: number): MitigatedCategory {
  if (family === "insect" && dBA >= 45) return "Traffic & Street Motion"; // urban prior
  if (family === "insect") return "Nature & Ambient";
  if (family === "mechanical_fan" && dBA >= 42) return "Traffic & Street Motion";
  if (family === "engine_pulse") return "Traffic & Street Motion"; // heartbeat etc.
  if (family === "tire_hiss") return "Traffic & Street Motion";
  if (family === "weather" && dBA > 52) return "Traffic & Street Motion";
  if (family === "weather") return "Nature & Ambient";
  // ... direct family → homeowner category
}
```

This keeps your current urban logic (“loud insects aren’t insects; they’re traffic”) but makes it **maintainable**: adding a new YAMNet insect synonym is one taxonomy row, not a new mitigation branch.

Keep the existing **quality filter** (confidence / dBA) and the dashboard **mitigation toggle** — toggle would switch between “family + urban remaps” vs “family → category with no remaps.”

---

## Step 3 — Use families to refine acoustic grouping

Do **not** switch to “same exact label only” (that restores flicker). Instead keep acoustic-first and add a **soft family gate**:

**Proposed merge rule (in order):**

1. Gap ≤ 2s (unchanged)
2. dBA jump ≤ 8 (unchanged)
3. Centroid jump ≤ 400 Hz when spectrum exists (unchanged)
4. **NEW:** family of next chunk must be **compatible** with the segment’s running dominant family  
   - Compatible → merge (Vehicle + Fan + White noise stay one street event)  
   - Incompatible **and** both above quality → split (Vehicle then Speech → two events)  
   - If either side is `other_unmapped` / low confidence → fall back to acoustic-only (don’t over-split on junk labels)

Segment dominant family = confidence-weighted vote of chunk families (same pattern as today’s `dominantLabel`, but on families).

That way flickering `Vehicle` ↔ `Car` ↔ `Motor vehicle` never splits; flickering `Vehicle` ↔ `Speech` can.

---

## Step 4 — How to discover and maintain the map

1. Script or one-off analysis: tally `top_label` frequency across `/data/*.jsonl`.
2. Manually assign high-frequency labels to families first (covers most minutes of listening).
3. Add an “unmapped labels” debug view (or Technical details section) listing labels still in `other_unmapped` so you can grow the taxonomy from real data.
4. Unit tests: taxonomy coverage for known remaps; grouping tests that Vehicle+Fan merge but Vehicle+Speech split when dBA similar.

---

## Suggested implementation order (when you build it)

1. **Taxonomy module** + seed from current mitigation label lists + your real top labels
2. **Rewrite mitigation** to family rules (behavior-preserving tests first)
3. **Family-compatible merge gate** in `canExtendSegment` (feature-flagged or always-on after tests)
4. Optional UI: show family + raw label on Sound Events rows so you can validate merges

---

## What this does *not* require

- Training a new model
- Changing the Pi / JSONL schema
- Mapping all 521 classes before shipping — start with observed labels + current remap sets

## Open decision (before coding)

Confirm whether you want the first implementation to be:

- **A)** Taxonomy + family-based mitigation only (grouping stays acoustic-only), or  
- **B)** Taxonomy + mitigation + family-compatible acoustic merge gate together

Recommendation: **A then B** — prove remaps look right with the mitigation toggle, then turn on family-aware grouping so you can A/B merge behavior separately.
