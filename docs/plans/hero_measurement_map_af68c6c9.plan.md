---
name: Hero measurement map
overview: The collector writes one report JSON per place. This website only reads those files, drawing 5 km circles on the hero map and opening the full report in a new tab.
todos:
  - id: report-json
    content: On the collector Data tab, download one report JSON from the selected recordings, with address fields stripped.
    status: pending
  - id: site-files
    content: Add a public sites index and one report JSON per place, with a coarsened circle center and no street address.
    status: pending
  - id: hero-map
    content: Replace the hero picture with a map of 5 km circles, grade, and typical / quiet / louder-spike summary, plus a button that opens the report.
    status: cancelled
  - id: report-page
    content: Add a static report page that rebuilds the collector report from that JSON and opens in a new tab.
    status: pending
isProject: false
---

# Hero measurement map

Google Drive is out. Generation stays in urban-sound-collector. This website never reads JSONL, never runs `build_dashboard_report`, and never sees audio. It only fetches JSON that has already been committed.

The collector already builds that object (`build_dashboard_report` in [core/report/aggregate.py](C:/Users/matts/Downloads/Coding%20projects/urban-sound-collector/core/report/aggregate.py)). The Data tab already sends the checked recordings to `POST /api/recordings/report` and renders the `report` object from the final NDJSON line. A new button next to Generate report downloads that same object as one `.json` file. You then copy that file into this repo, add a short map entry, and push.

The website repo is public, so anything committed is public. A shaded circle does not help if the JSON still contains the house coordinates or a street name.

## Privacy

- No street, postcode, or exact address in the JSON or on either page.
- The map draws a circle 5 km across (radius 2.5 km), not a pin.
- The stored center is a public center you choose so the real measurement sits somewhere inside the circle, not on the center. Do not commit the precise latitude and longitude from the device.
- `zone_a.location_id` and `zone_a.header_line` are replaced before publish if they name the site. The report page uses a non-identifying title, such as the grade and the date span.

## Files in the website repo

- `data/sites.json` is the map index only. Each entry has an id, the public circle center, the comfort grade, typical level (L50), quiet level (L90), and louder spikes (L10).
- `data/reports/{id}.json` is the full `build_dashboard_report` payload for that place, after the address fields are removed.

Adding a place means adding those two pieces and pushing. The map reads the index. The report page reads one report file. The index stays small, so the hero does not download every chart series.

## Map

In [index.html](C:/Users/matts/Downloads/Coding%20projects/noiserisk-website/index.html), the hero picture is replaced by a Leaflet map with OpenStreetMap tiles. No map API key. The headline, request button, and three checks stay above it. The map has a fixed height so its top still shows on a phone.

- Each place is a translucent circle, 5 km across, tinted by its A–E grade. The grade letter sits on the circle.
- Selecting a circle shows the short summary: typical (L50), quiet (L90), louder spikes (L10), and a button.
- The button opens the full report in a new tab.

## Full report

A new static page, `report.html?id=...`, loads `data/reports/{id}.json` and draws the same three parts as the collector report:

- Executive summary: grade, briefing, and the level figures.
- Noise profile: timeline and typical-day chart from `zone_b`.
- What is making the noise: time-budget charts from `zone_c` (total, day and night, by hour).

It uses the marketing site’s type and colors. It is not the collector app and it does not require a login. A chart library is loaded only on this page.

## From JSONL recordings to one JSON

Files such as those in `pi2-recordings` are JSONL: one JSON object per chunk, with time, dBA, LAFmax, and a sound label. A single afternoon file is tens of thousands of lines, and the spectrum on each line is not used by the report. Those files are not what gets committed.

The Data tab already does the aggregation. Generate report (`#generate-report-btn`) posts the checked `.jsonl` names to `/api/recordings/report`. The server slims each chunk, calls `build_dashboard_report`, and streams NDJSON. The last line is `{ "stage": "done", "report": { ok, zone_a, zone_b, zone_c, meta } }`. `loadDashboardReport` in [web/templates/index.html](C:/Users/matts/Downloads/Coding%20projects/urban-sound-collector/web/templates/index.html) throws away that object after drawing the on-screen report.

Add a second button in the same toolbar, enabled by the same checkboxes. It uses that same request. When the done line arrives, it downloads `report` as one JSON file and does not open the on-screen report. Before the file is saved, blank `zone_a.location_id` and `zone_a.header_line`, and drop the filenames in `zone_a.recordings`. Leave the on-screen report, the API, and `build_dashboard_report` unchanged. Do not add a second aggregation path, and do not put coordinates in the file.

The recordings do not contain coordinates. The public circle center is written only into `data/sites.json` when the report is added to the website. The grade and the three levels in that index are copied from the report (`comfort_rating`, L50, L90, L10) so the map does not need the full file.
