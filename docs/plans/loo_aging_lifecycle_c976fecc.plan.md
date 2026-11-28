---
name: Loo aging lifecycle
overview: Add a 14-day activity lifecycle for temporary loos (map fade, confirm/inaccessible reporting with ~150m geofence, and backend purge), plus a creator-only permanent loo category with a distinct map icon.
todos:
  - id: schema-model
    content: Extend ToiletPoint + create payload with lastConfirmedAt, isPermanent, inaccessibleBy
    status: completed
  - id: lifecycle-helpers
    content: Add age/fade/expiry/halving helpers and 150m geofence checks
    status: completed
  - id: map-markers
    content: Fade temporary markers by age; distinct permanent icon styling
    status: completed
  - id: sheet-actions
    content: "Bottom sheet: Still there, Not accessible, creator 3-dot permanent toggle"
    status: completed
  - id: purge-rules
    content: Opportunistic expired purge + document/update Firestore security rules
    status: completed
isProject: false
---

# Loo aging, confirmations, and permanent loos

## Lifecycle model

Use an activity clock separate from the original report time:

- Keep existing `timestamp` as “first reported”.
- Add `lastConfirmedAt` (Timestamp). On create, set it equal to `timestamp`.
- Add `isPermanent` (bool, default `false`).
- Add `inaccessibleBy` (array of UIDs).

For temporary loos:

- **Age** = `now - lastConfirmedAt`.
- **Fade** on the map as age approaches 14 days (opacity from `1.0` → about `0.25`).
- **Expire** at 14 days: hide from map and delete Firestore doc + Storage image.
- Permanent loos skip fade, expiry, confirm/inaccessible lifecycle controls (still show photo / maps / creator delete).

```mermaid
flowchart TD
  create[Create loo] --> active[Temporary active]
  active -->|Still there nearby| reset[Reset lastConfirmedAt clear inaccessibleBy]
  reset --> active
  active -->|1st inaccessible nearby| half[Halve remaining life]
  half --> active
  active -->|2nd unique inaccessible| deleteNow[Delete doc and photo]
  active -->|Age reaches 14d| expire[Hide and purge]
  create --> permanent[Mark permanent by creator]
  permanent --> noExpire[No fade or expiry]
```

### “Halve remaining life” (concrete rule)

If remaining time until expiry is `R`, set a new `lastConfirmedAt` so remaining becomes `R / 2`:

`newLastConfirmedAt = now - (14d - R/2)`

Second distinct UID in `inaccessibleBy` triggers immediate delete (same path as manual delete: Storage then Firestore).

### Geofence

100 m is tight for urban GNSS. Use **150 m** as the confirm/report radius, and require a fresh location fix when the sheet opens / button is tapped. Disable both buttons with helper text when farther than 150 m or location is unavailable. Apply the same geofence to **Still there** and **Not accessible** so remote reports cannot kill loos.

Require signed-in users for both actions.

## Data + rules

### Create payload in [`lib/main.dart`](lib/main.dart)

When posting a loo, also write:

- `lastConfirmedAt`: same as report timestamp
- `isPermanent`: `false`
- `inaccessibleBy`: `[]`

### Model updates (`ToiletPoint`)

Parse the new fields with backward-compatible defaults:

- missing `lastConfirmedAt` → use `timestamp`
- missing `isPermanent` → `false`
- missing `inaccessibleBy` → `[]`

### Existing loos — no bulk migration

Schema change is **additive and lazy**. Old documents keep working without a one-off Firestore migration script.

| Existing field / missing field | How the app treats it |
| --- | --- |
| Has `timestamp`, no `lastConfirmedAt` | Activity age uses `timestamp` |
| No `isPermanent` | Treated as temporary (`false`) |
| No `inaccessibleBy` | Treated as `[]` |

**Will old loos be deleted?** Yes, if they are temporary and their effective age (`timestamp` when `lastConfirmedAt` is missing) is **≥ 14 days**. That matches the desired cleanup: stale reports disappear from the map and get opportunistically purged from Firestore + Storage the next time a client loads the toilet stream. Loos reported within the last 14 days stay, fade by age, and only get the new fields written when someone confirms / reports / marks permanent (or on next create for new docs).

No need to backfill every document up front. Optional later: a small admin script could write `lastConfirmedAt` / `isPermanent` / `inaccessibleBy` onto survivors for cleanliness, but it is not required for correctness.

### Firestore rules (console / later `firestore.rules`)

Tighten updates beyond create/delete-only:

- **read**: public (unchanged)
- **create**: auth + `createdBy == uid` + required activity fields
- **update**:
  - creator may toggle only `isPermanent`
  - any auth user may update `lastConfirmedAt` / `inaccessibleBy` for confirm/report (client enforces geofence; rules cannot)
- **delete**: creator, OR temporary loo past 14 days since `lastConfirmedAt`, OR `inaccessibleBy` size ≥ 2

Storage rules stay as-is (auth write/delete under `toilets/`).

### Backend purge without a cron job

A scheduled cron / Cloud Function is **not necessary**.

1. **Client filter**: never show expired temporary loos on the map (correct UX even if old docs still exist briefly).
2. **Opportunistic purge**: when the toilets stream updates, best-effort delete expired temporary docs + their photos (reuse `_deleteToilet` storage cleanup, but allow non-creator for expired/consensus cases). Rules authorize those deletes.

Tradeoff vs cron: expired docs linger in Firestore/Storage only until some client opens the app and runs the purge. For this app that is enough. A later scheduled Cloud Function would only be a hygiene nicety if the DB must stay tidy with zero active users.

## UI changes

### Map markers ([`MapPage`](lib/main.dart))

- Temporary: existing amber loo icon, opacity from age (`lastConfirmedAt`).
- Permanent: distinct treatment — same loo asset but **teal/cyan** ring + icon (or a small “P” badge), full opacity, no fade.

### Bottom sheet ([`_showToiletSheet`](lib/main.dart))

Convert the sheet to a small `StatefulWidget` so proximity can be recomputed after a location refresh.

Add:

- **Still there** — enabled only if auth + ≤150 m; resets `lastConfirmedAt`, clears `inaccessibleBy`.
- **Not accessible** — same geofence; append UID once; on first report halve remaining life; on second unique report delete immediately.
- App bar / trailing **3-dot menu** visible only to creator: **Mark as permanent** / **Unmark permanent** (toggle).
- Keep creator **Delete loo** and **Open in Maps**.
- Show short status text: age / days left for temporary, or “Permanent loo” for permanent.

Disable confirm/report for permanent loos (or hide those buttons).

## Logic placement

Keep behavior in [`lib/main.dart`](lib/main.dart) next to existing toilet CRUD, with small pure helpers (age, opacity, remaining life, haversine meters) either in-file or a tiny `lib/loo_lifecycle.dart` if it stays readable.

Key methods to add on `_MainShellState`:

- `_confirmLooStillThere(toilet)`
- `_reportLooInaccessible(toilet)`
- `_setLooPermanent(toilet, value)`
- `_purgeExpiredToilets(toilets)` (called from the existing StreamBuilder)
- `_distanceMeters(user, toilet)` (reuse existing haversine)

## Testing checklist

- New loo appears fully opaque; after aging (or by temporarily shortening TTL in a debug-only constant if needed) marker fades.
- Confirm within 150 m resets age; outside stays disabled.
- First inaccessible halves remaining days; second different user deletes loo + photo.
- Same user cannot double-count inaccessible.
- Creator marks permanent → icon changes, no fade/expiry, confirm/report hidden; unmark restores temporary lifecycle.
- Expired temporary loo disappears from map and is removed from Firestore/Storage after a client session loads data.
