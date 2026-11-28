---
name: Add CLAP alongside YAMNet
overview: "Event-driven hybrid: YAMNet triggers occasional CLAP on a 10 s ring buffer. Web UI has Run, Prompts (CLAP label/prompt pairs + embed rebuild), and Triggers (all 521 YAMNet labels as themed checkboxes for direct vs ambiguous wake rules)."
todos:
  - id: schema
    content: Extend JSONL with clap_* fields (labels only) plus clap_status triggered/carried/skipped/gated
    status: pending
  - id: prompt-config
    content: Add config/clap_prompts.json as label+prompt pairs and clap_triggers.json for wake rules
    status: pending
  - id: yamnet-catalog
    content: Sync all 521 YAMNet labels + AudioSet theme groups into config/yamnet_label_catalog.json
    status: pending
  - id: clap-module
    content: ONNX CLAP audio embed + cosine rank vs cached text embeddings keyed by label
    status: pending
  - id: embed-pipeline
    content: Script/API to rebuild text embeddings whenever prompt pairs change
    status: pending
  - id: ring-buffer
    content: 10 s ungained 48 kHz ring buffer updated every chunk
    status: pending
  - id: trigger-logic
    content: YAMNet+dBA triggers from saved checkbox sets, 5 s cooldown, gate veto
    status: pending
  - id: web-prompts-tab
    content: Web UI Prompts tab CRUD for label/prompt pairs + Rebuild embeddings
    status: pending
  - id: web-triggers-tab
    content: Web UI Triggers tab themed YAMNet checkboxes (trigger vs ambiguous) + dBA/cooldown
    status: pending
  - id: main-wire
    content: Wire --enable-clap; log trigger rate and inference ms
    status: pending
  - id: tests-docs
    content: Tests for triggers, catalog themes, embed rebuild, prompt CRUD; README
    status: pending
isProject: false
---

# Event-Driven Hybrid: YAMNet Trigger → CLAP Zero-Shot

## Fit verdict

YAMNet stays the continuous ~1 Hz listener. CLAP runs rarely on a 10 s ungained 48 kHz ring buffer when YAMNet (plus optional dBA) says an event is interesting. CLAP must **not** reuse YAMNet’s HPF/AGC/16 kHz path.

```mermaid
flowchart TD
  pcm["PCM chunk ~0.975s @ 48kHz"] --> loud[Branch A loudness]
  pcm --> spec[Branch C spectrum]
  pcm --> ring["Append to 10s ring buffer"]
  pcm --> gate[L90 silence gate]
  gate -->|gated| ySkip[YAMNet gated]
  gate -->|open| yprep[YAMNet HPF AGC 16k]
  yprep --> yam[YAMNet TFLite]
  yam --> trigger{"Trigger and cooldown ok?"}
  trigger -->|no| carryOrSkip[CLAP carried or skipped]
  trigger -->|yes| clap["CLAP audio embed on 10s buffer"]
  clap --> rank["Cosine vs cached text embeds"]
  rank --> jsonl["JSONL clap_top_label = short label"]
  yam --> jsonl
  carryOrSkip --> jsonl
  loud --> jsonl
  spec --> jsonl
```

## Chosen hybrid behavior

1. **YAMNet** every open chunk (~1 Hz).
2. **Ring buffer** always appends ungained 48 kHz PCM; capacity `10 * 48000`. First CLAP waits until buffer is full (no silent pad in v1).
3. **CLAP** only when trigger fires and cooldown elapsed.
4. **JSONL** always has YAMNet fields; when `--enable-clap`, also `clap_*` with explicit status.

## Why 5 s cooldown

YAMNet can flag the same pass-by/siren on many consecutive 1 Hz chunks. Without cooldown, CLAP would run every second for the whole event and overload the Pi. Default **`clap_cooldown_seconds = 5`**. Between invokes, rows use **`carried`** (TTL default 30 s). Tunable in Triggers UI / `config/clap_triggers.json`.

## Trigger rules (v1)

Hard veto: L90 `gated` → `clap_status = "gated"`.

Fire when gate open, buffer full, cooldown OK, and either:

- **Direct trigger**: YAMNet `top_label` is checked in the **Trigger** set, or
- **Ambiguous + loud**: `top_label` is checked in the **Ambiguous** set and `dBA_spl >= clap_dba_threshold` (default **55**)

Which AudioSet/`display_name` values sit in each set is **fully managed in the Web UI** (see Triggers tab), not hard-coded forever. Sensible urban defaults are pre-checked on first install.

Saved shape in [`config/clap_triggers.json`](config/clap_triggers.json):

```json
{
  "cooldown_seconds": 5,
  "carry_ttl_seconds": 30,
  "dba_threshold": 55,
  "trigger_labels": ["Vehicle", "Siren", "Speech"],
  "ambiguous_labels": ["Noise", "White noise", "Environmental noise"]
}
```

Matching is exact against YAMNet `display_name` strings (same strings as JSONL `top_label`).

## YAMNet label catalog (all 521) + themes

Source of truth for checkboxes:

1. **Canonical list**: the 521 YAMNet / AudioSet class names already shipped as [`models/yamnet_class_map.csv`](models/yamnet_class_map.csv) (`index`, `mid`, `display_name`) — must match the bundled TFLite model.
2. **Online sync script**: `scripts/sync_yamnet_label_catalog.py` downloads/refreshes from the official upstream class map (and AudioSet ontology for hierarchy), then writes [`config/yamnet_label_catalog.json`](config/yamnet_label_catalog.json). Run on demand from CLI or a **Refresh labels** control on the Triggers tab (Pi needs network).
3. If sync fails, UI falls back to the local CSV / last catalog file.

**Theme grouping** uses AudioSet ontology top-level (and one useful split under “Sounds of things” for vehicles/alarms). Each of the 521 labels gets a `theme` field, e.g.:

| Theme | Examples |
|---|---|
| Human voice | Speech, Shout, Conversation, Whispering |
| Human non-speech | Laughter, Crying, Breathing, Footsteps |
| Animals | Dog, Bird, Insect |
| Music | Music, Guitar, Singing (instrumental/music mids) |
| Vehicles | Vehicle, Car, Truck, Bus, Motorcycle, Aircraft, Train |
| Alarms and signals | Siren, Car horn, Smoke detector, Alarm |
| Tools and industry | Jackhammer, Power tool, Chainsaw |
| Domestic / interior | Door, Tap, Dishes, Vacuum cleaner |
| Nature and weather | Rain, Wind, Thunder |
| Environments / noise | Silence, Noise, White noise, Static, Field recording |
| Other | Anything not mapped cleanly |

Implementation: map each class `mid` via AudioSet ontology parents into these UI themes (curated mid→theme table in the sync script so the Web UI stays readable). Catalog entry shape:

```json
{
  "labels": [
    {
      "index": 0,
      "mid": "/m/09x0r",
      "display_name": "Speech",
      "theme": "Human voice"
    }
  ],
  "themes": ["Human voice", "Human non-speech", "Animals", "..."],
  "source": "yamnet_class_map + audioset ontology",
  "synced_at": "2026-09-07T..."
}
```

## Prompt set: label ↔ prompt pairs (CLAP outputs)

CLAP text tower needs a **descriptive sentence**. JSONL needs a **short stable label**:

```json
{
  "prompts": [
    {
      "label": "ambulance_siren",
      "prompt": "An ambulance emergency siren wailing outdoors on a city street"
    }
  ]
}
```

| Field | Used for |
|---|---|
| `label` | JSONL `clap_top_label` / `clap_predictions[].label` |
| `prompt` | Text encoder input when building embeddings only |

File: [`config/clap_prompts.json`](config/clap_prompts.json).

### How text embedding generation works

1. **Text encoder** — each `prompt` → vector (precomputed)
2. **Audio encoder** — 10 s waveform → vector (live, on trigger only)

```mermaid
flowchart LR
  ui[Web Prompts tab Save]
  ui --> json[clap_prompts.json]
  json --> rebuild[Rebuild embeddings job]
  rebuild --> textOnnx[CLAP text ONNX]
  textOnnx --> npy["clap_prompt_embeddings.npz"]
  live[Live CLAP trigger] --> audioOnnx[CLAP audio ONNX]
  audioOnnx --> cosine[Cosine vs npz]
  npy --> cosine
  cosine --> labelOut[Emit winning label]
```

Rebuild via Web **Rebuild embeddings** or `python scripts/rebuild_clap_embeddings.py`. Live CLAP skips if npz missing or hash ≠ prompts file.

## Web UI tabs

Three-tab shell in [`web/templates/index.html`](web/templates/index.html) + [`web/app.py`](web/app.py):

| Tab | Purpose |
|---|---|
| **Run** | Existing start/stop/status/downloads; Enable CLAP checkbox |
| **Prompts** | CLAP output label ↔ prompt CRUD + rebuild embeddings |
| **Triggers** | Which YAMNet labels wake CLAP + dBA/cooldown |

### Prompts tab

- Rows: `label` | `prompt` | delete; add/edit; Save; Rebuild embeddings; sync status

### Triggers tab

- Settings row: cooldown seconds, carry TTL, ambiguous dBA threshold
- **Search** filter across all 521 names
- For each **theme** (collapsible section):
  - Theme header with “check all trigger” / “check all ambiguous” / clear
  - Each label: two checkboxes side by side — **Trigger** | **Ambiguous** (mutually exclusive per label: checking one clears the other; or radio Off / Trigger / Ambiguous — prefer **three-state radio** per label for clarity: `off` | `trigger` | `ambiguous`)
- Buttons: **Save triggers**, **Refresh label catalog** (runs sync script)
- Show counts: N trigger, N ambiguous, last catalog sync time

Default pre-selection on first run: urban trigger set (Vehicle, Siren, Speech, …) and ambiguous noise set — same spirit as the earlier hard-coded lists, but editable.

API (auth-protected):

- `GET/PUT /api/clap/prompts`
- `POST /api/clap/embeddings/rebuild`
- `GET /api/clap/yamnet-catalog` → themed labels
- `POST /api/clap/yamnet-catalog/sync` → refresh from upstream
- `GET/PUT /api/clap/triggers` → cooldown, dba, selected labels

## JSONL schema (CLAP fields)

```json
"clap_status": "triggered",
"clap_predictions": [{"label": "ambulance_siren", "confidence": 0.31}],
"clap_top_label": "ambulance_siren",
"clap_top_confidence": 0.31,
"clap_model_name": "clap-htsat-unfused-onnx",
"clap_model_version": "1",
"clap_meta": {
  "buffer_seconds": 10.0,
  "trigger_reason": "label:Siren",
  "inference_ms": 420,
  "cooldown_seconds": 5.0
}
```

`clap_status`: `triggered` | `carried` | `skipped` | `gated`.

## Code structure

| Piece | Role |
|---|---|
| [`models/yamnet_class_map.csv`](models/yamnet_class_map.csv) | Bundled 521 labels (model-aligned) |
| **New** `scripts/sync_yamnet_label_catalog.py` | Fetch/refresh + theme mapping → catalog JSON |
| **New** `config/yamnet_label_catalog.json` | Themed catalog for UI |
| **New** `config/clap_prompts.json` | CLAP label/prompt pairs |
| **New** `config/clap_triggers.json` | Trigger/ambiguous sets + thresholds |
| **New** `core/audio_ring_buffer.py` | 10 s ring |
| **New** `core/clap_trigger.py` | should_trigger + cooldown |
| **New** `core/classifier_clap.py` | Audio ONNX + cosine |
| **New** `core/clap_prompts.py` | Pairs + embed I/O |
| **New** `scripts/rebuild_clap_embeddings.py` | CLI embed rebuild |
| [`web/app.py`](web/app.py) + templates | Run / Prompts / Triggers tabs |

## Implementation phases

1. Schema + prompt/trigger config stubs + catalog sync script (offline from local CSV first)
2. Ring buffer + CLAP ONNX + embed rebuild
3. Live hybrid wiring
4. Web: Prompts tab + Triggers tab (themed radios) + Run Enable CLAP

## Risks (accepted)

- 521 checkboxes need search + collapsed themes or the tab is unusable
- Ontology→theme mapping will be imperfect for some classes (“Other” bucket)
- Online sync depends on upstream URL stability; local CSV remains fallback
- 5 s cooldown can delay a second back-to-back event
- First ~10 s cannot trigger CLAP; ONNX optional/heavy
- Embed rebuild required after prompt edits
