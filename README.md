# 🎣 Fishing Forecast for Home Assistant

Know which days — and which two-to-three-hour windows — are worth taking the rod
out from the shore.

Fishing Forecast rates every hour for the next 1–2 weeks from the conditions that
matter for **land-based** fishing: wind, swell, tide, sun and moon, air pressure
and rain. It tells you the next session worth going for, the best session in the
forecast, and each day's best remaining window, and puts it all on a dashboard
card.

Tuned for the Perth metro coast (first location: **Mindarie, WA**), but it works
anywhere you can give it a latitude and longitude.

![The Fishing Forecast card](https://raw.githubusercontent.com/krakupkiwi/fishing-forecast-ha/main/screenshots/card-overview.png)

## What you get

- **Next session** — the earliest upcoming 2–3 hour window rated Fair or better,
  with its rating, whether it rests on the full forecast or an outlook, and the
  two conditions that most lifted it. A session in progress shows as
  **Underway**.
- **Best in forecast** — the highest-rated upcoming session, preferring windows
  with full forecast data.
- **A strip of days** with each day's best *remaining* window. Windows that have
  started drop out on the hour, even between forecast refreshes.
- **Tap any day** for detail below the strip: an hourly chart with the session
  highlighted, wind, swell, rain, pressure, temperatures, the tide curve with
  highs and lows, sunrise/sunset, nautical twilight, moon and solunar periods.
- **Several spots** on one card — switch between your configured locations.
- **Sensors** for the next session, the best session, and the next high and low
  tide — use them in automations and notifications.
- **Fishing-style profiles** — tell it what you target and the scoring adapts.

Everything runs on free, no-key data from [Open-Meteo](https://open-meteo.com)
plus offline sun/moon calculations. No account, no API key.

## Screenshots

| All windows | Tap a day for detail |
|---|---|
| ![Best windows list](https://raw.githubusercontent.com/krakupkiwi/fishing-forecast-ha/main/screenshots/card-best-windows.png) | ![Hourly day-detail chart](https://raw.githubusercontent.com/krakupkiwi/fishing-forecast-ha/main/screenshots/card-day-detail.png) |

## Install

### HACS

1. HACS → **⋮** → **Custom repositories**. Add
   `https://github.com/krakupkiwi/fishing-forecast-ha` with category
   **Integration**.
2. Search HACS for **Fishing Forecast**, **Download** it, then **restart Home
   Assistant**.
3. **Settings → Devices & Services → Add Integration → Fishing Forecast**. Enter
   your location and pick a fishing style.

### Manual

Copy `custom_components/fishing_forecast/` into your `config/custom_components/`
folder, restart Home Assistant, then add the integration as in step 3 above.

## Add the card

The card ships with the integration and registers itself — no resource setup
needed. Add it to any dashboard:

```yaml
type: custom:fishing-forecast-card
entity: sensor.mindarie_best_fishing_day
```

Use the **Best fishing day** sensor for your location. With more than one
location set up, the card offers a spot selector listing all of them; to limit
it, add `entities:` with the **Best fishing day** sensors you want. Other options
(title, how many window rows to show before "show all", chart hours) are in
[`docs/card.md`](docs/card.md).

## Fishing style

Pick this when you add the integration; change it any time in its options. It
reshapes how much wind, swell, tide and darkness count.

| Profile | Target |
|---|---|
| **Calm water** | herring, whiting, squid, garfish — calm, clean water |
| **Beach sport** *(default)* | tailor, Australian salmon — some wash, dawn/dusk, weather fronts |
| **Rock wall / groyne** | pink snapper, mulloway off the walls — swell, after storms |
| **Estuary / marina** | mulloway, bream inside the marina — run-in tide, night |

## Good to know

- A window is **full forecast** only when every hour in it has the fine marine
  forecast and modelled tide (about the first 9 days). Otherwise it is
  **outlook**, with the reason shown — e.g. "Fine swell forecast ends before this
  session" or "Tide estimated from Fremantle".
- All times are shown in the fishing spot's own time zone, whatever time zone
  your browser is in.
- The modelled tide is validated against the Fremantle gauge (r = 0.98) but is
  **not** an official tide table.
- The 0–100 score **ranks the days against each other**. It is not a probability
  of catching fish.

## Under the hood

Design notes, every scoring constant, and the calibration work live in
[`docs/`](docs/): [architecture](docs/architecture.md) ·
[scoring](docs/scoring.md) · [research](docs/research.md) ·
[calibration](docs/calibration.md) · [tide](docs/tide.md) ·
[card](docs/card.md) · [forecast coverage](docs/coverage.md) ·
[validation](docs/validation.md) ·
[local fishing knowledge](docs/fishing-knowledge.md).

The scoring core imports nothing from Home Assistant and is tested against stored
API fixtures. To work on it: `pip install -e ".[dev]"`, then `ruff check .`,
`mypy`, and `pytest`. Integration tests need Linux or macOS.

## Credits & licence

Weather and marine data © [Open-Meteo](https://open-meteo.com) (CC-BY 4.0),
derived from Météo-France, NOAA/NCEP, DWD and ECMWF models. Sun and moon
positions via [ephem](https://pypi.org/project/ephem/). This project is not
affiliated with Open-Meteo or any weather service.

MIT — see [`LICENSE`](LICENSE).
