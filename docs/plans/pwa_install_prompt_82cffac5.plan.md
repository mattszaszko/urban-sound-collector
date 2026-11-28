---
name: PWA Install Prompt
overview: Add browser-vs-PWA detection, a Settings badge when not installed, an Install app action that uses the native Chromium install prompt when available, and platform-specific visual explainers for iOS and other browsers that cannot install programmatically. Re-enable the Flutter service worker so Android Chrome can offer a real install prompt.
todos:
  - id: restore-sw
    content: Stop unregistering service workers; keep no-cache headers for updates
    status: completed
  - id: pwa-bridge
    content: Add JS beforeinstallprompt bridge + Dart pwa_install helper
    status: completed
  - id: settings-ui
    content: Settings badge + Install app button wired to prompt/explainers
    status: completed
  - id: explainers
    content: iOS and Android visual Add-to-Home-Screen explainer sheets
    status: completed
isProject: false
---

# PWA install prompt

## Important constraint (included in the work)

Chrome/Android only fires `beforeinstallprompt` (the real one-tap install) if the site is installable — including a **service worker**. Today [`web/index.html`](web/index.html) **unregisters** all service workers on every load to avoid stale builds. That blocks the native install flow.

**Approach:** stop unregistering the Flutter SW; keep the existing `no-cache` headers on `index.html`, `flutter_service_worker.js`, `main.dart.js`, and `version.json` in [`firebase.json`](firebase.json) so reopening the PWA still picks up updates. Users open the app again after a deploy → new version. No reinstall needed.

## Detection

Running as installed PWA if any of:

- `display-mode: standalone` (or `fullscreen` / `minimal-ui`) media query
- iOS: `navigator.standalone === true`

Otherwise treat as **browser** → show Settings badge + Install button.

Non-web builds: never show badge/button.

```mermaid
flowchart TD
  open[App opens] --> detect{Standalone or iOS standalone?}
  detect -->|yes| hide[Hide badge and Install button]
  detect -->|no| show[Show Settings badge + Install button]
  show --> tap[User taps Install app]
  tap --> prompt{beforeinstallprompt available?}
  prompt -->|yes| native[Call prompt and await choice]
  prompt -->|no| platform{iOS or Android/other}
  platform -->|iOS| iosSheet[iOS Add to Home Screen explainer]
  platform -->|Android/other| androidSheet[Browser menu / Add to Home Screen explainer]
```

## Native install (Android / Chromium)

1. Small script in [`web/index.html`](web/index.html) (or `web/pwa_install.js`) that:
   - listens for `beforeinstallprompt`, calls `preventDefault()`, stores the event
   - exposes `window.looPwa.promptInstall()` → `event.prompt()` + `userChoice`
   - exposes whether a deferred prompt is available
2. Dart helper (e.g. [`lib/pwa_install.dart`](lib/pwa_install.dart)) via `dart:js_interop` / `package:web` to read “is standalone”, “can prompt”, and trigger prompt. Stub implementation for non-web.
3. Settings **Install app** button:
   - If prompt available → trigger it immediately
   - If user accepts → hide badge/button
   - If prompt not available → open explainer for that platform

## Settings UI

In [`lib/main.dart`](lib/main.dart):

- **`_BottomNav`**: amber notification **dot** on the Settings destination when `!isInstalled` (badge on the icon, not a snackbar).
- **`ProfilePage`**: primary-style **Install app** button (above Privacy/Terms or above Sign out) when `!isInstalled`. Tapping runs the flow above.
- Pass install state from `MainShell` (or a tiny `ChangeNotifier` / ValueNotifier) so badge and button stay in sync after a successful install in the same session.

## Explainers (when native install is impossible)

Full-screen modal or bottom sheet with short steps + **simple in-app visuals** (icon/phone mock steps — not OS screenshots that go stale):

**iOS (Safari)**
1. Tap Share
2. Scroll to Add to Home Screen
3. Tap Add

Note: if the user is in Chrome/Edge on iPhone, say open the site in **Safari** first (only Safari can add to Home Screen reliably).

**Android (no deferred prompt)**
1. Tap the browser menu (⋮)
2. Tap Install app / Add to Home screen
3. Confirm

Detect platform with user-agent (iOS vs Android vs other) only to pick which explainer; keep copy short.

## Files to touch

- [`web/index.html`](web/index.html) — remove SW kill script; add install-prompt bridge
- New: [`lib/pwa_install.dart`](lib/pwa_install.dart) (+ optional `pwa_install_stub.dart` / web conditional import)
- [`lib/main.dart`](lib/main.dart) — badge, Install button, wire prompt/explainers
- New small widgets for explainers (same file or `lib/pwa_install_ui.dart`)

## Out of scope

- Auto popup / interstitial on first launch (you asked for Settings badge + button only)
- Push notifications / offline-first caching changes beyond restoring Flutter’s default SW behavior
