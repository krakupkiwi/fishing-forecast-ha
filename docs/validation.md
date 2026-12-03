# Environmental validation (Release 3)

Status of the checks in [improvement-plan.md](improvement-plan.md) §4. Everything
here is reproducible offline from the saved Open-Meteo captures in
`tests/fixtures/` (Mindarie, captured 2026-09-10). The score is a relative rating of
conditions; catch probability is not measured anywhere in this document.

## Summary

| Check | Status |
| --- | --- |
| Sun / moon event times vs a second source | Done (Open-Meteo daily fields, 16 days). See §2. |
| Solunar centres, widths, midnight | Done. See §3. |
| Clear changes in conditions | Done, 6 scenario tests. See §4. |
| Production scoring replay | Done for saved forecasts. See §5. |
| Simpler scoring variants | Done. See §5. |
| Fresh vs existing install, session store never read | Done. See §6. |
| Weather / swell vs station and buoy observations | **Not done.** No usable data source. See §1. |
| Tide events vs predictions and gauge observations | **Not done.** No usable data source. See §1. |
| Forecast error by lead time | **Not done.** Needs archived forecasts. See §1. |

## 1. External reference data: gaps

The approved sources were WA Department of Transport (DoT) and the Bureau of
Meteorology (BOM). Downloaded data was to be fetched at run time and never
committed. Before fetching anything, the terms of use were read on 2026-12-03:

- **WA DoT.** The coastal-data disclaimer page states a CC BY 4.0 licence for coastal
  data. The site-wide [terms of use](https://www.transport.wa.gov.au/about-us/legal-information/terms-use)
  prohibit using "bots, scraper tools etc" and accessing the website "using
  automated means". Commercial reuse also needs written permission. Historical
  tide and wave data is offered only through an interactive map, and current-year
  data through a request form. No documented file endpoint was found. A scripted
  download would conflict with the stated terms.
- **BOM.** The tide-table, copyright and disclaimer pages all refused the automated
  fetch (HTTP 403). The licence and access terms could not be read, so they are
  unverified.

The rule set for this release was to stop if the terms restrict automated
download, so **no DoT or BOM data was fetched**, and no comparison script was
written against a guessed file format. These items remain open:

1. **Tides: Two Rocks gauge, and suitable stations for Preston Beach and Perth.**
   The DoT Two Rocks page gives heights to LAT (Lowest Astronomical Tide). The
   integration's modelled tide is relative to mean sea level, and its harmonic
   fallback is relative to the Fremantle gauge datum (see [tide.md](tide.md)). So
   heights cannot be compared until a common datum is confirmed; event timing can
   be.
2. **Weather and swell.** DoT lists wave buoys at Rottnest Island, Cottesloe and
   Mandurah, moored in 30–60 m of water. Their data "has not been quality
   controlled". Near-shore swell at a beach may differ from these buoys.
3. **Lead time.** Errors by forecast lead time need forecasts archived as they were
   issued. The only capture is a single run (2026-09-10). Open-Meteo archives were
   not approved as a source.

Ways forward, all needing your decision:

- You download a DoT extract manually (map or request form), or request permission
  for scripted access.
- You read BOM's copyright page in a browser.
- The integration starts saving its own forecast runs, to build a lead-time
  archive.

Any of these would allow the comparison scripts to be written against real file
formats.

## 2. Sun and moon

Reference: Open-Meteo's daily `sunrise`, `sunset`, `moonrise`, `moonset` and
`moon_phase` in `tests/fixtures/weather_mindarie.json`. Open-Meteo uses a
different algorithm from `ephem`, run for the same grid point and dates (10–25
Sep 2026, Australia/Perth). It is a second source, not an authoritative ephemeris.

| Event | Days compared | Error range, ours minus reference (min) | Max abs (min) |
| --- | ---: | --- | ---: |
| Sunrise | 16 | −0.4 … +0.6 | 0.6 |
| Sunset | 16 | +0.1 … +1.0 | 1.0 |
| Moonrise | 16 | −0.7 … +0.3 | 0.7 |
| Moonset | 15 | −0.1 … +1.8 | 1.8 |
| Moon phase (fraction of cycle) | 16 | −0.001 … +0.028 | 0.028 |

- 17 Sep has no moonset in **both** sources.
- The sunset and moonset errors are mostly positive, meaning ours are slightly
  later. This is consistent with a small refraction or horizon convention
  difference; that explanation is not verified.
- The moon-phase difference grows steadily across the 16 days, from 0.002 to
  0.028. The two sources therefore define or sample the phase slightly
  differently. 0.028 of a cycle is about 20 hours. That is within the card's
  phase-name buckets most of the time, but it could flip a "new/full moon"
  label on a boundary day.

Locked in by `tests/test_astronomy_reference.py`:

- sun events within 2 min
- moon events within 3 min
- moonrise/moonset missing on the same days in both sources
- phase within 0.03

## 3. Solunar

Solunar periods are checked against their own documented conventions in
[scoring.md](scoring.md) §6, using `tests/test_astronomy_reference.py` over 14–30
days:

- Every major period is centred on a lunar upper or lower transit and lasts 120
  min. Every minor period is centred on moonrise or moonset and lasts 60 min.
- Every transit, moonrise and moonset produces exactly one period; de-duplication
  drops none.
- Periods that cross local midnight end on the next local date with their full
  width. Each period is stored as one UTC span and is not split per day.

These are the integration's conventions. Published solunar tables differ, for
example 120-minute minors. A difference from such a
table (the `bite-times` reference in scoring.md §6, for example) is a difference
in convention, not an error.

## 4. Clear changes in conditions

`tests/test_scenarios.py` edits the Mindarie capture for a few hours. It replays
the capture through `core.build_forecast` and `view_at` with the default
configuration, then checks each result against the documented rule:

| Scenario | Rule (scoring.md) | Result |
| --- | --- | --- |
| 30 km/h dead onshore over the best window | §3: wind ≈ 3.5, class onshore | Best in forecast moves to another window with a score no higher |
| Dead calm for a day | §3: wind = speed sub-score (100) | Every edited hour scores ≥ before; swell unchanged |
| Gusts ≥ 1.6× speed and > 25 km/h | §3: × 0.85 | Wind score exactly 0.85 × before |
| 1.8 m swell at 6 s / 10 s / 16 s | §4.2: longer period counts as bigger | Swell score 6 s ≥ 10 s > 16 s |
| Changing tide (all full-coverage hours) | §5 curve | ≥ 90 up to 2 h before high, ≥ 85 to 1 h after, 50 within 30 min of low |
| Fine marine lost from 12 Sep | §1, §15 | Those hours become Outlook with no swell or tide weight. Best in forecast is the top full-coverage window before the cut |

## 5. Production replay and scoring variants

Both tools use the production path. That means the same window selection,
remaining-window rules, coverage rules and harmonic tide fallback as the
integration. Note that `tools/backtest.py` predates this and does **not** use
the production path.

- `tools/coverage_replay.py` tests outlook weighting and marine outages. Results
  are in [coverage.md](coverage.md).
- `tools/scoring_variants.py` compares the full score with simpler variants:

```
python tools/scoring_variants.py --profile beach_sport --now 2026-09-10T02:00:00+00:00
```

Weights are renormalised in both the full and outlook sets. "Weather" means wind,
rain and pressure. In weather+tide, tide is only weighted where it is weighted
today, which is full-coverage hours. Results for beach_sport, as of 10 Sep 10:00
Perth, over 14 days:

| Variant | Best in forecast | Next session | Days whose best window moved | Day-rank changes | Mean change in day's best score |
| --- | --- | --- | ---: | ---: | ---: |
| full (as shipped) | 16 Sep 22:00 (79.8) | 10 Sep 11:00 (73.3) | – | – | – |
| weather-only | 10 Sep 14:00 (88.3) | 10 Sep 11:00 (76.6) | 11 | 9 | 9.9 |
| weather+tide | 13 Sep 21:00 (85.8) | 10 Sep 11:00 (72.0) | 10 | 9 | 7.1 |
| no-solunar | 16 Sep 22:00 (82.1) | 10 Sep 11:00 (71.8) | 8 | 8 | 2.0 |
| no-pressure | 16 Sep 22:00 (81.4) | 10 Sep 11:00 (73.3) | 1 | 2 | 1.6 |
| fallback-tide | 16 Sep 22:00 (79.8) | 10 Sep 11:00 (73.3) | 0 | 5 | 0.5 |

What this shows, for this one capture only:

- **Dropping swell, solunar and sun changes most picks.** The weather-only and
  weather+tide variants both leave out swell, solunar and sun. Both move the
  best window on 10–11 of 14 days and change the best in forecast. The next
  session never changes.
- **Solunar mostly changes *when* the best window is.** It moves 8 days' best
  window, but changes day scores by only 2 points on average. Solunar windows and
  fishing windows are shown separately on the card (labelled bands vs the
  outlined session).
- **Pressure barely matters here.** It moves 1 day's window and 2 ranks.
- **Weighting the fallback tide moves no window times.** It reorders 5 outlook
  days by small amounts. This matches [coverage.md](coverage.md).

No weights were changed. As in coverage.md, any change should wait for observed
tide and wind references (§1) and logged sessions.

## 6. Reproducibility and the session store

`tests/integration/test_reproducibility.py` runs inside Home Assistant (WSL/CI):

- **Existing install.** Starts with an existing `.storage/fishing_forecast_sessions`
  holding two logged sessions. One has a stored model snapshot whose scores
  differ from the fixtures.
- **Store never read.** Spies on every `Store.async_load` and asserts setup and
  refresh never load the session store. As a control, the spy does see the read
  when `log_session` runs.
- **Same as a fresh install.** The coordinator's forecast must equal one built by
  the pure core from the same entry, inputs and forecast time, with no Home
  Assistant state. This compares every hourly score and every window.
- **Logging changes nothing.** Logging a session and refreshing leaves the forecast
  unchanged.

## 7. Per-spot inputs and coverage

| Spot | Saved forecast | Reference station / buoy | Comparison |
| --- | --- | --- | --- |
| Mindarie (test fixture) | 2026-09-10 capture, 16 days. Fine marine and modelled tide to ~9.5 days, then coarse swell and Fremantle harmonic tide | — | Astronomy (§2), scenarios (§4), replays (§5) |
| Two Rocks | none | DoT Two Rocks tide gauge (LAT datum) | Not done (§1) |
| Preston Beach | none | not chosen (plan suggests Bunbury or Cape Bouvard; Cape Bouvard not seen on DoT's lists) | Not done (§1) |
| Perth coast | none | not chosen (DoT lists Fremantle and Perth Barrack St tide gauges, Cottesloe and Rottnest wave buoys) | Not done (§1) |

The initial spots are added by you, so no coordinates were invented here. Once a
spot exists, capturing its Open-Meteo forecast (`tests/fixtures/_capture.py`) makes
§2–§5 runnable for it too.
