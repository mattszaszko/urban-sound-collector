---
name: Product Builder Positioning
overview: Reposition site copy around Product Builder, and turn the hidden Services app into a dedicated Product Builder explainer with your copy and infographic.
todos:
  - id: content-module
    content: Add lib/productBuilder.ts + public infographic asset from provided PNG
    status: completed
  - id: pb-app
    content: Replace ServicesApp with Product Builder UI (sections + infographic)
    status: completed
  - id: wire-icons
    content: Retitle/unhide services slot as Product Builder in dock, desktop, mobile; update pixel icon
    status: completed
  - id: copy-pass
    content: Update Intro, Who Am I title/summary, and site metadata to Product Builder
    status: completed
  - id: preview
    content: Verify locally on desktop and mobile layouts before commit
    status: completed
isProject: false
---

# Product Builder positioning + new app

## Copy changes (existing surfaces)

These are the high-impact places that still read as “Product / Design” or generic consulting and should shift to **Product Builder**:

1. **Intro window** — [`components/apps/IntroductionContent.tsx`](components/apps/IntroductionContent.tsx)
   - Tagline: something like “Product Builder — discovery, design, and AI-native builds before big budgets.”
   - Body: frame you as one owner who validates with working prototypes (not only “product & brand design”).
   - Tips: mention the new Product Builder app in the dock.

2. **Who Am I** — [`lib/whoami.ts`](lib/whoami.ts)
   - `title`: `Product Builder` (replace `Product / Design`).
   - `summary`: keep your psychology / multi-continent / AI flavor, but lead with end-to-end ownership (eval → build → launch → adoption) instead of “verge of Product and Design.”
   - Experience bullets can stay as-is for this pass (they already show builder-like outcomes).

3. **Site metadata** — [`app/layout.tsx`](app/layout.tsx)
   - Description still says “Sales / Solutions Engineer”; update to Product Builder + portfolio framing.

4. **Light OS polish (optional but cheap)**
   - Sticky note / intro tips can nudge toward “ship prototypes” language.
   - Leave Terminal stack and project case studies mostly unchanged (they already support the builder story).

**Out of scope for this pass:** FAQ accordion (easy follow-up once the app exists).

## New app: Product Builder (repurpose Services)

Services is already wired but **hidden** from dock/desktop/mobile. Cleanest path: reuse that slot rather than a brand-new `AppId`.

| Piece | Change |
|---|---|
| Display | [`types/os.ts`](types/os.ts) — `APP_META.services.title` → `Product Builder`; show `services` again in `DOCK_APP_IDS`, `DESKTOP_ICON_IDS`, `MOBILE_APP_IDS` |
| Content data | New [`lib/productBuilder.ts`](lib/productBuilder.ts) with your three sections (Evolution, Day to Day / 5 stages, Benefits) |
| UI | Replace [`components/apps/ServicesApp.tsx`](components/apps/ServicesApp.tsx) with a Product Builder app (same scroll + section nav pattern as Who Am I / Services) |
| Icon | Add a pixel glyph in [`components/apps/AppIcon.tsx`](components/apps/AppIcon.tsx) (or keep briefcase briefly) — prefer a distinct “builder” glyph |
| Infographic | Copy the provided PNG into `public/` (e.g. `public/product-builder/infographic.png`) and render it full-width under Evolution (or its own subsection) via `FadeImage` |

Section structure for the app:

1. **Evolution** — relay-race → AI collapse → Product Builder definition (+ infographic)
2. **How it works** — the five stages as a clear list/cards
3. **Why it matters** — outcomes, less waste, one accountable owner

```mermaid
flowchart LR
  Intro[Intro copy]
  WhoAmI[Who Am I title]
  PBApp[Product Builder app]
  Dock[Dock and desktop icons]
  Intro --> PBApp
  WhoAmI --> PBApp
  Dock --> PBApp
```

## Implementation order

1. Add content module + infographic asset.
2. Build Product Builder app UI; wire it in place of Services.
3. Unhide and retitle the dock/desktop/mobile entry.
4. Update Intro, Who Am I, and metadata copy.
5. Local preview (dev server already available) before commit.

## Success check

- First viewport / intro clearly says Product Builder.
- Who Am I header shows Product Builder.
- New app opens from dock with your copy + infographic readable on desktop and mobile.
- No leftover “Sales / Solutions Engineer” in metadata.