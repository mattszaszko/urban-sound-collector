---
name: Dual-OS Portfolio Scaffold
overview: Bootstrap Next.js 14+ in the empty workspace, then scaffold a Dual-OS shell with exactly three apps (Projects, WhoAmI, Contact), Zustand window/mobile state, Framer Motion drag/modals, and a light/dark theme toggle.
todos:
  - id: bootstrap
    content: create-next-app + install framer-motion, zustand, lucide-react; strict TS
    status: completed
  - id: types-store-hook
    content: Add types/os.ts (3 AppIds), useOSStore (incl. theme), useResponsiveOS
    status: completed
  - id: apps-placeholders
    content: Scaffold ProjectsApp, WhoAmIApp, ContactApp + shared app map
    status: completed
  - id: os-engine
    content: Implement OSRoot, DesktopOS, MobileOS, PhoneMockupFrame
    status: completed
  - id: desktop-ui
    content: DesktopTopBar (lang + preview + theme + clock), Grid, Window, Dock
    status: completed
  - id: mobile-ui
    content: MobileStatusBar, 3-app HomeScreen, AppModal, Dock
    status: completed
  - id: app-entry
    content: Wire layout.tsx, page.tsx, globals.css; verify typecheck/build
    status: completed
isProject: false
---

# Dual-OS Portfolio Scaffold (3 Apps)

## Context

Workspace is empty. Scaffold from zero with a **limited app set**: only `projects`, `whoami`, and `contact`. Keep language toggle, mobile preview, and **light/dark theme** switcher.

## 1. Bootstrap Next.js + deps

```powershell
npx create-next-app@latest . --typescript --tailwind --eslint --app --no-src-dir --import-alias "@/*" --use-npm --turbopack
npm install framer-motion zustand lucide-react
```

Confirm [`tsconfig.json`](tsconfig.json) `"strict": true`. No `src/` directory.

## 2. Directory layout

```
app/layout.tsx, page.tsx, globals.css
components/os/{OSRoot,DesktopOS,MobileOS,PhoneMockupFrame}.tsx
components/desktop/{DesktopTopBar,DesktopGrid,DesktopWindow,DesktopDock}.tsx
components/mobile/{MobileStatusBar,MobileHomeScreen,MobileAppModal,MobileDock}.tsx
components/apps/{ProjectsApp,WhoAmIApp,ContactApp}.tsx
hooks/useResponsiveOS.ts
stores/useOSStore.ts
types/os.ts
```

## 3. Types — [`types/os.ts`](types/os.ts)

```ts
export type AppId = 'projects' | 'whoami' | 'contact';
export type Language = 'EN' | 'NL';
export type OSMode = 'desktop' | 'mobile';
export type Theme = 'light' | 'dark';

export interface WindowConfig {
  id: AppId;
  title: string;
  iconName: string;
  isOpen: boolean;
  isMinimized: boolean;
  zIndex: number;
  position: { x: number; y: number };
  size: { width: number; height: number };
}
```

Export `APP_META: Record<AppId, { title; iconName; defaultSize }>` for launchers/docks (e.g. Lucide keys: `FolderKanban`, `User`, `Mail`).

## 4. Store — [`stores/useOSStore.ts`](stores/useOSStore.ts)

| State | Actions |
|-------|---------|
| `language` | `toggleLanguage()` |
| `theme` | `toggleTheme()` (kept per request; wire in DesktopTopBar) |
| `isMobilePreviewForced` | `toggleMobilePreview()` |
| `activeMobileApp` | `openMobileApp(id)` / `closeMobileApp()` |
| `windows` (3 entries) | `openWindow`, `closeWindow`, `minimizeWindow`, `focusWindow`, `updateWindowPosition` |

Pre-populate windows for all three apps with staggered positions and sizes (~640×420). `openWindow` / `focusWindow` set `zIndex` to `max + 1`.

## 5. Hook — [`hooks/useResponsiveOS.ts`](hooks/useResponsiveOS.ts)

- `isMobileViewport = width < 768`
- Desktop-first SSR default (`false`), sync on mount + `resize`
- [`OSRoot`](components/os/OSRoot.tsx) waits until mounted to avoid hydration mismatch

## 6. App placeholders — [`components/apps/`](components/apps/)

- **ProjectsApp**: placeholder case-study sections
- **WhoAmIApp**: placeholder profile timeline + CV download button (non-functional `href="#"` or disabled)
- **ContactApp**: Email, LinkedIn, Utrecht location links + coffee-chat booking placeholder

Shared map in [`components/apps/index.ts`](components/apps/index.ts): `Record<AppId, ComponentType>` used by desktop windows and mobile modals.

## 7. OS engine

```mermaid
flowchart TD
  page[app/page.tsx] --> root[OSRoot]
  root --> hook[useResponsiveOS]
  root --> store[useOSStore]
  hook -->|width lt 768| mobile[MobileOS]
  hook -->|width gte 768| desktopBranch{isMobilePreviewForced}
  desktopBranch -->|true| phone[PhoneMockupFrame + MobileOS]
  desktopBranch -->|false| desktop[DesktopOS]
```

- **DesktopOS**: wallpaper + TopBar + Grid + open/non-minimized Windows + Dock
- **MobileOS**: StatusBar + HomeScreen + AnimatePresence Modal + Dock
- **PhoneMockupFrame**: ~390×844 bezel, clips MobileOS, exit clears preview flag

## 8. Desktop UI

- **DesktopTopBar**: left system title + `EN|NL`; center Preview Mobile; right Amsterdam clock (`Europe/Amsterdam`) + **theme toggle** (Sun/Moon)
- **DesktopGrid**: 3 launchers → `openWindow`
- **DesktopWindow**: Framer `drag`, close `[x]` / minimize `[-]`, click → `focusWindow`; body from app map
- **DesktopDock**: floating bottom dock with the same 3 apps; hover scale

Drag + z-index fully wired; `size` from config CSS. Resize handles deferred (store has no size updater).

## 9. Mobile UI

- **MobileStatusBar**: clock, battery, WiFi, cellular, language pill
- **MobileHomeScreen**: 3-app touch grid → `openMobileApp`
- **MobileAppModal**: slide-up (`y: 100%` → `0`), Back + ✕ → `closeMobileApp`
- **MobileDock**: fixed bottom with all 3 apps

## 10. App entry + visuals

- [`layout.tsx`](app/layout.tsx): metadata + expressive `next/font` sans
- [`page.tsx`](app/page.tsx): client `<OSRoot />`
- [`globals.css`](app/globals.css): CSS variables for light/dark wallpaper & glass (cool slate; avoid purple/cream AI defaults); `theme` class or `data-theme` on root from store

## 11. Verification

- `npm run build` / `tsc --noEmit` passes
- ≥768 → Desktop; &lt;768 → Mobile; Preview → phone mockup
- Opening any of the 3 apps works on desktop (window) and mobile (modal)
- Language + theme toggles work

## Out of scope

Real case-study/CV/booking content, full i18n copy, window resize handles, persistence. Scaffold + state wiring only.
