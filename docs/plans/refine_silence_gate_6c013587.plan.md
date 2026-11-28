---
name: Refine silence gate
overview: Tighten the L90 gate with max AGC +24 dB, ΔRMS absolute floor −55 dBFS, and a 2-chunk release close below open. Keep gate after HPF (correct for YAMNet). Drop hysteresis/close-threshold fields — no legacy metadata for continuity.
todos:
  - id: cap-gain
    content: Add max_gain_db (+24) clamp in prepare() + CLI/metadata
    status: completed
  - id: delta-floor
    content: Require gate_level >= -55 dBFS for delta opens
    status: completed
  - id: release-hold
    content: Replace hysteresis close with release_chunks below open; remove close/hysteresis API
    status: completed
  - id: hpf-order4
    content: Raise HPF Butterworth order from 2 to 4 at 175 Hz
    status: completed
  - id: tests-docs
    content: Unit tests + README; strip obsolete hysteresis/close fields from CLI/UI/docs
    status: completed
isProject: false
---

# Refine silence gate after new-gate test

## Gate before vs after HPF (decision)

**Keep the gate after the HPF.** That is already how [`prepare()`](core/yamnet_preprocess.py) works, and it is the right order for Branch B.

| Order | What the gate “hears” | When it makes sense |
|---|---|---|
| **Gate → HPF → YAMNet** | Full-band mic energy (DC, wind rumble, HVAC thump) | Wake on *any* physical activity (power, logging) |
| **HPF → Gate → YAMNet** (ours) | Energy in the band YAMNet will actually get | Skip inference when only non-useful LF remains |

Rule of thumb: **measure the same signal the downstream model will classify.** YAMNet (and our AGC) already run on high-passed audio. Opening the gate on pre-HPF rumble wakes YAMNet for energy the HPF then removes — then AGC boosts residual noise into Wind / fan / Heart sounds. That is exactly the failure mode in the test log.

Gemini’s “compute RMS after HPF” advice is directionally right about *intent*, but it is not a missing code change: RMS/`gate_level` are already post-HPF. Branch C `low%` / centroids are ungained **unfiltered** capture audio — they do not mean the gate saw pre-HPF levels. What still hurts is incomplete LF rejection (weak 2nd-order HPF), a too-permissive hold, uncapped AGC, and floor-level deltas.

Pre-HPF gating would only be justified if the product goal were “any vibration = event.” For “only run YAMNet when there is usable mid/high content,” post-HPF is correct. Stronger HPF (order 4) reinforces that choice; moving the gate before HPF would fight it.

```mermaid
flowchart LR
  pcm[pcm_48k] --> hpf[HPF 175 Hz]
  hpf --> lvl[gate_level]
  lvl --> openChk{open or delta?}
  openChk -->|yes| agc[AGC capped]
  openChk -->|no| skip[gated skip]
  agc --> yam[YAMNet]
```

## What the log actually shows

From the test file (~1833 chunks): deep silence gates correctly; `hold` dominates (~80%); 814 `hold` opens with `gate_level < -60`; open-chunk gains often +30…+45 dB equivalent; all 11 `delta` opens were at about −67…−74 dBFS.

Root hold bug: `close ≈ floor + 2` ≈ −70, so almost any residual post-HPF energy latches the gate for many seconds.

## Chosen approach

Defaults: **max gain +24 dB**, **delta min level −55 dBFS**, **close after 2 chunks below `open`**. No data-continuity constraint: remove fields that the new logic does not use.

### 1. Cap AGC at +24 dB

After target/peak gain in `prepare()`: clamp to `10 ** (24/20)`. Metadata + `--yamnet-max-gain-db`.

### 2. Absolute floor for ΔRMS

Delta open only if `delta >= gate_delta_db` **and** `gate_level_dbfs >= -55`. CLI `--yamnet-gate-delta-min-dbfs`.

### 3. Release-chunk close — delete hysteresis close path

- Open: `level >= open` → `l90`, or qualifying delta → `delta`
- While open: `level >= open` → reset streak, reason `hold`; else increment streak and **close when streak ≥ 2**
- **Remove** `gate_hysteresis_db`, `silence_gate_close_dbfs`, and `--yamnet-gate-hysteresis-db` (and any web UI control for it). Do not keep writing unused close/hysteresis fields “because old logs had them.”
- Metadata keeps what the new gate uses: floor, open, release_chunks, streak (if useful), reason, gain cap, delta min

### 4. Stronger HPF (same 175 Hz cutoff)

Butterworth order **2 → 4**. Still gate-after-HPF. Branch A/C unchanged.

## Files to touch

- [`core/yamnet_preprocess.py`](core/yamnet_preprocess.py) — gain cap, delta min, release close, order-4 HPF; delete hysteresis/close state
- [`main.py`](main.py) — new flags; drop hysteresis flag
- Web templates/app if hysteresis is exposed — remove it
- [`tests/test_yamnet_preprocess.py`](tests/test_yamnet_preprocess.py) — rewrite hysteresis tests around release chunks; add gain/delta-floor cases
- [`README.md`](README.md) — new defaults; document gate-after-HPF rationale in one short note

## Out of scope

- Moving gate before HPF
- CLAP / label blacklists
- Changing L90 window, sensitivity (5), or delta dB (4) unless a retest still fails

## Verification (next Pi run)

- No `delta` with `gate_level < -55`
- After an event, `gated: true` within ~2 chunks once level drops below `open`
- `applied_gain` ≤ ~15.85 when capped
- Logs no longer contain `gate_hysteresis_db` / `silence_gate_close_dbfs`