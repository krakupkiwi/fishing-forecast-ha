# Fishing Forecast improvement plan

Bring the weather, marine conditions, tides, sun and moon times, and solunar windows used to plan shore-fishing trips into Home Assistant. Start with Preston Beach, Two Rocks, and the Perth coast, while keeping Mindarie as the existing regression location. The first release should make upcoming recommendations actionable and keep the card, sensors, and hourly chart in sync.

Forecasts use public weather and marine model data, tide predictions, and locally calculated sun and moon events for each fishing spot. Catch reports, session logs, trip history, ratings, account data, and Home Assistant activity are outside the forecasting pipeline. A configured spot and its time zone select the environmental data. Preferred hours filter the windows offered without changing the environmental score.

## Website views to bring into Home Assistant

Use the three websites as references for the information and trip-planning workflow. The integration generates its own forecasts from environmental feeds and local calculations.

| Reference | Information to bring into Home Assistant |
| --- | --- |
| [FishingReminder for Preston Beach](https://www.fishingreminder.com/fishing-spots/au/western-australia/preston-beach-8348620) | At-a-glance daily outlook, weekly calendar, major and minor solunar windows, sunrise and sunset, nautical twilight, moonrise and moonset, moon phase and illumination, local weather and a named tide station. The reference page uses Bunbury, which is a station candidate to compare for Preston Beach. |
| [Tides4Fishing for Two Rocks](https://tides4fishing.com/au/western-australia/two-rocks) | Hourly coast and marine conditions, wind and gusts, pressure and trend, waves and swell, water temperature, high and low tide times and heights, tide curve, and daily tidal range. |
| [BiteTimes for Perth](https://www.bitetimes.fishing/bite-times/perth) | A compact day-by-day list of major and minor solunar windows next to sun and moon times and tide times and heights. Its Perth page uses Fremantle tides. |

Keep separate weather and marine coordinates for each spot. Use the selected fishing spot's local time zone for all displays and a named tide station where a station prediction is used. Prefer a local station when suitable. Evaluate Two Rocks for Two Rocks, Bunbury and Cape Bouvard as candidates for Preston Beach, and Fremantle for the Perth coast. Treat Mindarie as its own spot. Confirm station suitability and data terms before promoting any candidate into the default forecast. [WA tide stations](https://transport.wa.gov.au/marine/charts-warnings-current-conditions/coastal-data-charts/tide-data) · [WA tide predictions](https://transport.wa.gov.au/marine/charts-warnings-current-conditions/coastal-data-charts/tide-predictions)

## 1. Fix session recommendations

Calculate two recommendations in the backend and share them with the card and sensors.

| Recommendation | What it answers | Proposed selection rule |
| --- | --- | --- |
| **Next session** | When is the next worthwhile time I can go? | Choose the earliest upcoming window rated **Fair** or better. Treat the threshold as a proposed planning default. |
| **Best in forecast** | Which upcoming session is worth planning around? | Choose the highest-ranked upcoming window with full coverage. If none has full coverage, use the best outlook window and label it clearly. |

If nothing qualifies for **Next session**, show “No upcoming window rated Fair or better” and keep lower-rated options available in the daily strip. Keep existing entity IDs stable and expose **Next session** through its own sensor so automations can choose either recommendation.

### Time rules

- Use the forecast generation time to exclude already-started windows from new recommendations. If a previously recommended window is in progress, the card can show it as **Underway** alongside its end time.
- Support preferred hours that cross midnight, such as 20:00–04:00. Check that the whole session fits the range, including its exclusive end boundary. Group overnight sessions by start date and make the following-day end time clear.
- Retain earlier hourly readings in day detail. When today has no remaining qualifying window, say so on today’s row.
- Recheck displayed windows between source refreshes. If the next recommendation cannot be calculated from the current payload, expire the old one until refreshed data arrives.

### Acceptance checks

- In the saved Mindarie replay at 22:00, the 17:00–20:00 session no longer appears as an upcoming recommendation.
- With preferred hours of 20:00–04:00, a 23:00–02:00 session qualifies and a 03:00–06:00 session is excluded.
- The card and sensors agree on selected windows and timestamps. An expired window stops appearing as upcoming even if a forecast refresh is delayed.

## 2. Report coverage for each recommended window

The current coverage label is based on the day’s daytime hours, while the recommendation is based on a particular two- or three-hour window. The label can therefore describe a different set of conditions than those used for the pick. In the saved Mindarie replay, the engine calculated 112 hourly fallback tide scores and used zero of them in the final scores because outlook weights exclude tide.

1. Record the source of the marine and tide inputs used at each hour. Distinguish fine from coarse marine data and modelled tide from harmonic fallback or missing tide.
2. Derive coverage from the inputs used throughout the selected window. Use **Full forecast** when the required inputs have full coverage throughout the window and **Outlook** when coverage is partial or relies on fallback inputs.
3. Give a specific reason when coverage affects the recommendation. Examples include “Fine swell forecast ends before this session” and “Tide estimated from Fremantle.”
4. Show forecast age separately. Coverage describes the available inputs. Forecast age describes when the forecast was generated.
5. Replay the current outlook weights, a candidate that includes fallback tide, and a case with deliberately missing marine data. Compare tide timing with public reference data and inspect ranking changes near the coverage boundary. Enable fallback tide in scoring only where it adds a credible input and avoids abrupt rank changes caused by source transitions.

### Acceptance checks

- A winning window that spans the marine coverage cutoff shows **Outlook**, even if most of the day has full data.
- During a marine outage, the card explains which inputs are missing and displays any recommendations made from the remaining data.
- A tide or swell condition appears under **Why this window** only when it contributed to the score. Other available readings can still appear in hourly detail.

## 3. Rework the Home Assistant card

The card should answer three questions in order. **When can I go? What other days look promising? What conditions should I expect?**

| Card section | What it shows |
| --- | --- |
| **Location and next session** | Choose between configured fishing spots. Show the next session's date, local start and end time, rating, coverage, and the two conditions that most influenced the pick. Show the numeric score in secondary text. |
| **Best in forecast** | A compact row when this is a different session, with its date, time, rating, and coverage. |
| **Day strip** | Selectable days with their best remaining window and rating. Place selected-day detail directly below the strip and keep the full window list expandable. |
| **Weather and marine** | Highlight the recommended interval on an hourly chart. Show wind speed, gusts and direction, rain, pressure and trend, air temperature, cloud cover, and available wave height, swell height, period and direction, and sea surface temperature. Include humidity, visibility, UV, and modelled currents in expanded details where the feed supplies them. |
| **Tides** | Tide curve, high and low times and heights, rising or falling state, and estimated tidal range. Show the station or model and height datum. Use the locally derived range in metres to give context about tidal movement. |
| **Sun, moon and solunar** | Sunrise, sunset, nautical twilight, moonrise, moonset, moon phase and illumination, and upcoming major and minor solunar windows. Align these events with the same hourly view as the weather and tides. |
| **Forecast status** | Last update time and a specific message when a source fails, data is stale, or hourly detail cannot load. |

### Data and interaction changes

- Include the fishing location’s time zone and forecast generation timestamp in both the daily summary and the hourly payload. Use the location’s time zone for window labels, day grouping, chart ticks, and tide markers.
- Key the hourly cache by location and forecast generation. Refresh it when either changes and ignore late responses from an older location or forecast.
- Keep the selected date and keyboard focus through refreshes when the date is still available. Give day buttons readable date labels and a visible selected state.
- Extend the chart range to include the recommended window, including any part of an overnight window that falls on the next day.
- Use Open-Meteo weather and marine feeds for hourly conditions, the existing astronomy code for sun and moon events, and the available tide model or verified station prediction for tides. Show which location, source, and valid time each view uses. Fields can be useful to display even when they have no scoring weight. Mark unavailable fields explicitly and preserve true zero values. [Open-Meteo Marine API](https://open-meteo.com/en/docs/marine-weather-api)
- Keep automations independent of the visual card. Publish compact spot-specific summaries such as next session, best forecast window, and next high and low tide. Continue providing dense hourly series on demand.
- Check the card in a narrow mobile column and a wider dashboard column, in light and dark themes. Exercise a location change, a failed refresh followed by recovery, and a browser set to a different time zone from the fishing location.

### Acceptance checks

- Selecting a day reveals detail directly below the strip, without scrolling past the window list.
- A refresh or location change cannot pair a new summary with an old chart.
- A browser set to UTC displays Mindarie sessions in Perth time.
- A recommended night session is visible in full. Ratings and coverage are readable without relying on colour.
- At each initial spot, the dashboard shows the week's windows and the selected day's weather, swell, tide, and solunar events in one place. Missing fields and fallback data are easy to identify.

## 4. Validate environmental accuracy and ranking behaviour

Validate what can be checked directly with public observations. The 0–100 score is a relative rating of fishing conditions. The environmental checks below establish forecast input accuracy and ranking behaviour. Catch probability remains unmeasured.

### Check timing and forecasts against public references

1. **Weather and swell.** Use time-stamped forecasts and compare predicted wind, gusts, and swell with suitable station or buoy observations where coverage permits. Report sample counts and error by forecast lead time. Record how far the reference site is from the fishing spot, particularly where offshore swell may differ from conditions at the beach. [WA wave monitoring](https://transport.wa.gov.au/marine/charts-warnings-current-conditions/coastal-data-charts/wave-data) · [WA historical tide and wave data](https://www.transport.wa.gov.au/marine/charts-warnings-current-conditions/coastal-data-charts/download-tide-wave-data)
2. **Tides.** Match high and low events by type and time. Compare event timing, rising and falling state, and the number of missing or extra turning points. Compare heights only after confirming a common datum. Use published predictions to check astronomical tide timing and gauge observations to check expected water levels. Start with the Two Rocks gauge and suitable stations for Preston Beach and Perth. [Two Rocks tide data](https://transport.wa.gov.au/marine/charts-warnings-current-conditions/coastal-data-charts/tide-data/two-rocks) · [Bureau of Meteorology WA tide tables](https://www.bom.gov.au/oceanography/projects/ntc/wa_tide_tables.shtml)
3. **Sun, moon and solunar.** Verify sun and moon event times against reference ephemerides for the same coordinates and date. Test solunar windows against their own documented event centres and durations, including midnight. Use the fishing sites to spot-check presentation and explain differences in station choice, time zone, and solunar conventions.

### Check the forecast model

1. **Replay the production scoring path.** Exercise the same window selection, coverage rules, and tide fallback as the integration. Use archived forecasts with known lead times to check forecast accuracy and historical environmental data to check scoring behaviour.
2. **Test clear changes in conditions.** Check calm periods, onshore wind, gusts, long-period swell, changing tide, and marine outages. Verify that changes in the recommended window follow the documented scoring rules.
3. **Compare simpler scoring variants.** Compare the full score with weather-only and weather-plus-tide variants. Inspect how much solunar periods, pressure trends, and fallback inputs move rankings. Keep those effects transparent and tie weight changes to documented environmental assumptions.

### Acceptance checks

- The same environmental inputs, forecast time, and spot configuration produce the same scores on a fresh Home Assistant installation as on an existing one. Coverage includes a regression case with an existing fishing-session store and verifies that forecasting never reads it.
- For each initial spot, report the reference station or buoy, the comparison period, sample size, lead time where applicable, and timing or measurement errors. Record coverage gaps explicitly.
- Each scoring change has a documented rationale and environmental replay results showing which windows move and why. Solunar windows and ranked fishing windows are clearly distinguishable on the dashboard.

## Delivery order

| Release | Deliverables | Ready when |
| --- | --- | --- |
| **1. Reliable recommendations** | Upcoming and overnight window fixes, separate next and best recommendations, hourly cache invalidation, and fishing-location time zone | The Mindarie fixture checks pass and the card agrees with the sensors. |
| **2. Fishing dashboard** | Spot selector, window-level coverage, weekly outlook, and hourly weather, marine, tide and solunar views | Preston Beach, Two Rocks, and the Perth coast can be checked from one card in mobile and desktop layouts. |
| **3. Environmental validation** | Public station and buoy comparisons, tide datum and station checks, astronomy fixtures, and production scoring replay | Each spot has documented inputs and coverage, with reproducible checks for available reference data. |
| **4. Forecast refinements** | Improve source selection and coverage handling, and make targeted adjustments to documented scoring rules | Changes show measurable input improvements or explainable ranking changes in environmental replays. |

The **Fair** threshold and preference for full coverage are proposed defaults. The window timing and tide-weight findings were reproduced using saved Mindarie forecasts. Live Home Assistant behaviour and the proposed station choices still need verification.

Related project documentation includes the [scoring model](scoring.md), [tide model](tide.md), and [Home Assistant card](card.md).
