# Fishing Forecast Card

A Lovelace card that renders the forecast produced by the integration. It ships
inside the integration (`custom_components/fishing_forecast/frontend/`) and is
registered automatically on setup — no manual resource entry needed in the common
case.

Plain custom element, no build step. Rendered with real DOM nodes (no `innerHTML`
string assembly), and it re-renders only when the selected spot's data, the open
day, the window list or the hourly cache change — not on every Home Assistant
state event.

The card never picks windows itself. Next session, best in forecast, underway and
each day's best remaining window come from the `…_best_fishing_day` sensor, so the
card always agrees with the sensors.

## Usage

```yaml
type: custom:fishing-forecast-card
entity: sensor.mindarie_best_fishing_day
```

| Option | Default | Description |
|---|---|---|
| `entity` | — (required) | The `…_best_fishing_day` sensor of the spot shown first. It carries the summary, `health`, `timezone`, `generated` and `entry_id` in its attributes. |
| `entities` | all spots | Optional list of `…_best_fishing_day` sensors for the spot selector. When omitted, every Fishing Forecast spot is offered. |
| `title` | `Fishing Forecast` | Card header text. |
| `collapsed_days` | `7` | Rows shown in the expandable **All windows** list before "Show all" (the day strip always shows the full range). |
| `detail_start_hour` / `detail_end_hour` | `4` / `22` | Local-hour span of the day-detail chart. Widened automatically to include the whole recommended window, including the part of an overnight session after midnight. |

## What it shows

In order: *When can I go? What other days look promising? What conditions should
I expect?*

- **Spot selector** — when more than one spot is configured. The selected day is
  kept when switching if the new spot has it.
- **Next session** — date (Today/Tomorrow), local start–end (with the weekday of
  the end when it runs past midnight), rating in words plus a colour dot,
  coverage (**Full forecast** / **Outlook**), the two conditions that most
  lifted the pick, coverage notes, and the score as secondary text. A previously
  recommended session in progress shows as **Underway** with its end time. With
  nothing qualifying: "No upcoming window rated Fair or better".
- **Best in forecast** — a compact row when it is a different session.
- **Day strip** — every day with its best remaining window's score; the best in
  forecast is starred, outlook days are faded with dashed bars, the selected day
  is outlined (`aria-pressed`), and each button has a readable label (date,
  window, rating, coverage). Today says "No windows left today" when they have all
  started.
- **Day detail** — directly below the strip. The hourly chart (score, wind,
  recommended session outlined, solunar periods shaded and labelled, sunrise/
  sunset, nautical twilight, tide curve with high/low times); **Weather and
  marine** for the session (wind/gusts/direction, rain, pressure and trend, air,
  cloud, waves, swell height/period/direction, sea temperature; humidity,
  visibility, UV, modelled current and marine source under *More conditions*);
  **Tides** (highs/lows with heights, daily range, rising/falling, source and
  height datum); **Sun, moon and solunar** (nautical dawn/dusk, sunrise/sunset,
  moonrise/set, phase and illumination, solunar periods — labelled as *not*
  fishing windows). Missing values read "unavailable"; true zeros are shown.
- **All windows** — expandable list, `collapsed_days` rows then "Show all N days".
- **Forecast status** — when the forecast was generated and how long ago, a note
  when the browser's time zone differs from the spot's, and a specific line when
  a refresh failed (the last good forecast stays on screen and its started
  windows still drop out), the forecast is older than two refresh intervals, a
  source failed, or the hourly detail couldn't load.

## Time zones and caching

All labels, day grouping, chart ticks and tide markers use the spot's
`timezone` attribute via `Intl.DateTimeFormat`, never the browser's zone — a
browser set to UTC still shows Mindarie in Perth time.

Hourly data is cached per `entry_id|generated`. A refresh or spot change gives a
new key, so a new summary is never paired with an old chart, and a late response
for another spot or an older forecast is stored under its own key and never
drawn against the current summary. Keyboard focus and the selected day survive
re-renders.

## How it loads (and the Firefox workaround)

Home Assistant loads an integration's frontend resource with a single
`import("<url>")`. On some Firefox builds that dynamic import of the card module
leaves the custom element unregistered — a blank card, no error. HA does **not**
load the es5 fallback for module-capable browsers, so there is no second chance.

So the integration serves two files and hands HA the loader, not the card:

| Served at | Role |
|---|---|
| `/fishing_forecast/fishing-forecast-loader.js` | Tiny module HA `import()`s. Injects the card as a classic `<script>`. |
| `/fishing_forecast/fishing-forecast-card.js` | The card. Runs as a classic script or a module; guards against a double `define`. |

A classic `<script>` is not subject to module-load failure caching and behaves
the same in every browser.

## Manual install (if auto-registration is disabled or fails)

Add the card under **Settings → Dashboards → Resources**:

```
URL:  /fishing_forecast/fishing-forecast-card.js
Type: JavaScript Module
```

## Notes

- Uses Home Assistant theme variables, so it follows light/dark and custom themes.
- After a HACS update, the browser gets the new card at once but the integration's
  Python code only updates when Home Assistant restarts. If the sensor lacks the
  fields this card needs (no `next_session`), the card says so and asks for a
  restart instead of showing misleading results.
- The day-detail chart favours a few clear layers over a dense multi-axis plot;
  the numeric readout below it covers gust / swell period.
- Iterate on it outside HA with `tools/card-preview/` (see `tools/README.md`). The
  preview has a second, marine-less copy of the Mindarie capture to exercise the
  spot selector and outage messages, plus failed-refresh and failed-hourly toggles.
