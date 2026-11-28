---
name: Dashboard UI redesign
overview: Replace the top tab bar with a Stitch-inspired SaaS shell (sidebar + top bar) and path-based URLs for Record, Data, Settings, Inspect, and Report—keeping the existing monolith template and CSS variables rather than adopting Tailwind CDN.
todos:
  - id: routes-context
    content: Add /record /data /settings routes, active_page context, / → /record, migrate ?tab= redirects
    status: completed
  - id: shell-css
    content: Build sidebar + top bar shell in index.html using CSS variables (Stitch look)
    status: completed
  - id: client-nav
    content: Replace switchTab with pushState/popstate navigation; fix legacy links
    status: completed
  - id: data-polish
    content: Restyle Data cards/rows to match Stitch mock without API changes
    status: completed
  - id: responsive-verify
    content: Mobile sidebar collapse; smoke-test auth, viewer, inspect, report, dark mode
    status: completed
isProject: false
---

# Dashboard shell + path routing redesign

## Approach (locked decisions)

- **Visual system:** Port the Stitch look (slate/sky SaaS shell, card density, sidebar) into the existing CSS-variable design in [`web/templates/index.html`](web/templates/index.html). **Do not** ship Tailwind CDN (Pi may be offline / no CDN; 7k-line template already has tokens).
- **Routing:** Real FastAPI paths that re-render the same template with an `active_page` context (same pattern as today’s `/analyze/{filename}` and `/report`). Client `switchTab` becomes `navigateTo(page)` that uses `history.pushState` for in-app switches **and** works on full reload via the server route.
- **Scope for first ship:** Global shell + Record / Data / Settings / Inspect / Report wired to URLs. Content of Record/Settings stays functionally the same; Data list/report cards get the Stitch card/row polish shown in the mock. Mobile: collapse sidebar behind a header menu button.

## Current state (what we are changing)

- One monolith: [`web/templates/index.html`](web/templates/index.html) (~7.2k lines) with top tabs (`data-tab`) and `switchTab()`; optional `?tab=` query ([~1915–1985](web/templates/index.html)).
- Server already special-cases Inspect/Report on the same template: `/`, `/analyze/{filename}`, `/report` in [`web/app.py`](web/app.py).
- Light/dark via `html[data-theme]` CSS variables (keep; map Stitch “Dark Mode” toggle to existing control).

## Target URL map

| Path | Page |
|------|------|
| `/` | Redirect → `/record` |
| `/record` | Live capture |
| `/data` | Past recordings + report/download options |
| `/settings` | Settings (incl. Heavy ML sub-tabs unchanged) |
| `/analyze/{filename}` | Inspect (keep path for existing links; highlight Data in sidebar) |
| `/report?recordings=…` | Report (keep; highlight Data) |
| `/login`, `/logout`, `/help/dasm-bake` | Unchanged |

Legacy: `/?tab=data` (and aliases) → 303 to `/data` (etc.). Update redirects that currently use `?tab=` (delete errors, viewer forbid, etc.).

```mermaid
flowchart LR
  sidebar[Sidebar nav]
  routes[FastAPI paths]
  shell[Shared shell in index.html]
  panels[page panels record data settings inspect report]
  sidebar -->|pushState or full load| routes
  routes -->|active_page context| shell
  shell --> panels
```

## Implementation plan

### 1. Server routes + template context
In [`web/app.py`](web/app.py):
- Extend `_index_context` with `active_page` (`record` | `data` | `settings` | `analyze` | `report`).
- Add `GET /record`, `GET /data`, `GET /settings` rendering `index.html`.
- Change `GET /` to redirect authenticated users to `/record`.
- Point existing error/forbid redirects at `/data?...` / `/record?...` instead of `/?tab=`.
- Leave `/analyze/...` and `/report` as-is aside from `active_page`.

### 2. Shell markup (Stitch → CSS vars)
Replace top `<header>` + `.tab-bar` with:
- **Left sidebar:** brand (mic icon + title/subtitle), device card (`site_label` / `device_id` / host), nav links to `/record`, `/data`, `/settings` (active state from `active_page`), footer (uptime if available, refresh hint, dark-mode toggle, shutdown, sign out).
- **Main column:** thin top bar (breadcrumb e.g. `Node telemetry / data-store`, daemon/status chip from existing status polling, optional version/role badge).
- Wrap `#panel-record`, `#panel-data`, `#panel-settings`, analyze/report blocks as main scroll regions; show the correct panel from `active_page` (same idea as today’s `analyze-mode` / `report-mode`).

CSS: new layout utilities (`.app-shell`, `.sidebar`, `.main-column`, card headers) using existing `--bg`, `--surface`, `--accent`, etc.; light theme should match Stitch slate/sky; dark theme keeps current dark tokens. No emoji in brand mark (SVG mic like the mock).

### 3. Client navigation
- Replace `switchTab` with navigation that:
  - Updates sidebar active state + visible panel.
  - `history.pushState` to `/record|data|settings` when switching without full reload (preserves live chart state on Record).
  - `popstate` handler to sync UI.
- Keep settings lazy-load behavior (prompts/DASM/health) when entering Settings.
- Update Inspect/report entry points and any hardcoded `/?tab=` links in JS.

### 4. Data page visual polish (Stitch mock)
Restyle Data section only enough to match the mock: section header + disk warning, report-options card, download-options card, recording rows (selected ring, mono filename, Inspect / ↓ JSONL / Delete). **Do not** change report generation or delete APIs.

### 5. Responsive + a11y
- Sidebar collapses on narrow viewports; hamburger in top bar.
- Preserve viewer locks / shutdown / auth behavior.
- Keyboard: nav links remain real `<a href>` so middle-click and shareable URLs work.

### 6. Out of scope (this pass)
- Splitting `index.html` into multiple templates/JS bundles.
- Redesigning every Record chart/settings control pixel-perfect.
- Renaming `/analyze` → `/data/...` (can alias later).
- Tailwind build pipeline.

## Verification
- Full reload of `/record`, `/data`, `/settings`, `/analyze/...`, `/report?...` shows correct panel + sidebar highlight.
- In-app sidebar clicks update URL without breaking live recording poll/chart.
- Legacy `/?tab=data` redirects.
- Dark mode, viewer mode, shutdown, Inspect, Generate report still work.
