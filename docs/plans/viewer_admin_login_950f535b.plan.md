---
name: Viewer admin login
overview: Add dual-role login (admin vs viewer) with separate passwords, enforce write protection on the server, and grey out mutating UI controls for viewers with a “Disabled for viewers” tooltip.
todos:
  - id: auth-roles
    content: Extend session cookie + auth helpers for admin/viewer; dual-password login UI
    status: completed
  - id: api-gates
    content: Gate mutating APIs with require-admin; pass user_role into templates
    status: completed
  - id: viewer-ui
    content: Grey out mutating controls for viewers with Disabled for viewers tooltip
    status: completed
  - id: docs-tests
    content: Update .env.example/README; add auth role unit tests
    status: completed
isProject: false
---

# Viewer vs admin web access

## Approach

Keep the existing session-cookie auth in [`web/auth.py`](web/auth.py), but store a **role** in the signed cookie (`admin` | `viewer`). Login becomes two modes with two passwords from `.env`. The UI shows everything to viewers; mutating controls are disabled client-side, and every write API is blocked server-side (UI is not enough).

```mermaid
flowchart LR
  login[Login page] -->|USC_PASSWORD| adminSession[Cookie role=admin]
  login -->|USC_VIEWER_PASSWORD| viewerSession[Cookie role=viewer]
  adminSession --> fullUI[Full UI + all APIs]
  viewerSession --> readUI[All pages read-only]
  viewerSession --> readAPI[GET + report + download]
  viewerSession -.->|403| writeAPI[start/stop/delete/settings/shutdown]
```

## Auth and login

**Env** ([`.env.example`](.env.example)):
- Keep `USC_PASSWORD` as admin (unchanged)
- Add `USC_VIEWER_PASSWORD` (required for viewer sign-in; if empty, Viewer option still shows but login fails with a clear message)

**Session** ([`web/auth.py`](web/auth.py)):
- Cookie payload: `{ role, pw_hash }` (drop bare `authed`)
- Helpers: `is_authenticated`, `get_role(request) -> "admin"|"viewer"|None`, `is_admin(request)`, `make_session_cookie(password, role)`
- On each auth check, verify `pw_hash` still matches the current password for that role (so rotating a password invalidates old sessions)

**Login page** (rewrite `LOGIN_HTML` in [`web/auth.py`](web/auth.py)):
- Segmented control: **Admin** | **Viewer**
- One password field; POST `/login` with `role` + `password`
- Compare against the matching env password; set cookie with that role; redirect `/`

**Routes** ([`web/app.py`](web/app.py)):
- Pass `role` into `_index_context` / Jinja as `user_role`
- Add `_require_admin_json` / admin gate for mutating endpoints

## Permission matrix

| Action | Viewer | Admin |
|---|---|---|
| Browse Record / Data / Settings / Inspect / Report | yes | yes |
| Live status, series, log stream | yes | yes |
| Download JSONL / WAV | yes | yes |
| Inspect overview | yes | yes |
| Generate report (`POST /api/recordings/report`) | yes | yes |
| Start / stop recording | no | yes |
| Delete recording | no | yes |
| Shutdown Pi | no | yes |
| Save/import prompts, rebuild embeddings | no | yes |
| Save/import triggers, sync catalog | no | yes |
| Change Settings device/ALSA/gate fields | no | yes |

**Block (HTTP 403 JSON, or 303 redirect for form posts):**
- `POST /api/start`, `/api/stop`, `/api/shutdown`
- `POST /api/recordings/delete`
- `PUT /api/clap/prompts`, `POST /api/clap/embeddings/rebuild`
- `PUT /api/clap/triggers`, `POST /api/clap/yamnet-catalog/sync`

Leave GETs and report generation open to any authenticated role.

## Viewer UI (greyed + tooltip)

In [`web/templates/index.html`](web/templates/index.html):
- Inject `const USER_ROLE = {{ user_role | tojson }};` and `const IS_VIEWER = USER_ROLE === 'viewer';`
- CSS: `.viewer-locked` / `:disabled` styling (reduced opacity, `pointer-events` via disabled or wrapper); tooltip via `title="Disabled for viewers"` and a small CSS `::after` / `data-tip` on wrappers so hover works on disabled controls
- On load when `IS_VIEWER`: mark mutating controls with a shared helper, e.g. `lockForViewer(el)`:
  - Record: start form inputs/checkbox/button, stop button
  - Data: delete buttons (keep Download + Inspect + report generate)
  - Header: Shut down Pi
  - Settings: device/ALSA/gate inputs; prompts/triggers save/import/rebuild/sync/catalog-refresh-that-writes; leave search/filter and read-only viewing
- Also short-circuit JS submit handlers (`start`, save prompts/triggers, shutdown) if somehow clicked
- Optional subtle header badge: `Viewer` so the mode is obvious

## Docs / deploy

- Document `USC_VIEWER_PASSWORD` in [`.env.example`](.env.example) and a short README note under Web UI
- Existing admin-only installs keep working; set viewer password on Pis you want to share

## Tests

- Small unit tests on auth helpers (admin vs viewer cookie, wrong password, role gate)
- Optional: one FastAPI test that viewer gets 403 on `/api/start` and 200 on a GET status/report path if easy with existing test harness

## Out of scope

- Multiple named viewer users / accounts
- Per-recording ACLs
- Changing the live Record chart timezone (unrelated)
