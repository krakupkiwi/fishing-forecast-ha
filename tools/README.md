# tools/

Standalone scripts. They import the scoring core (`custom_components.fishing_forecast`)
but not Home Assistant, and use only the stdlib otherwise. Run from the repo root.

## `backtest.py`

Run the scoring engine over the Open-Meteo historical archive to sanity-check the
model against real conditions (not catch data — see `docs/calibration.md`).

```
python tools/backtest.py --start 2024-01-01 --end 2025-08-31 --profile beach_sport
```

Prints a score distribution, monthly + hourly means, and the top-N days; writes a
per-day CSV. `--profile` = any of the fishing-style profiles.

Note: it calls the hourly engine directly, not `core.build_forecast`, so it has no
harmonic tide fallback, window coverage or recommendation rules. For the
production path use `coverage_replay.py` or `scoring_variants.py`.

## `coverage_replay.py`

Replay the saved Mindarie captures through the production path under the current
outlook weights, a fallback-tide candidate, and a marine outage, and print each
day's best remaining window, the score step at the coverage boundary, and the
day-rank moves (`docs/coverage.md`).

```
python tools/coverage_replay.py [--profile beach_sport] [--now 2026-09-10T02:00:00+00:00]
```

## `scoring_variants.py`

Replay the saved Mindarie captures through the production path with simpler
weight sets (weather-only, weather+tide, no-solunar, no-pressure, fallback-tide)
and report which days' best windows and ranks move (`docs/validation.md` §5).

```
python tools/scoring_variants.py [--profile beach_sport] [--now 2026-09-10T02:00:00+00:00]
```

## `derive_tide_constituents.py`

Fit tidal constituents for a station from a UHSLC tide-gauge record, to build the
tables in `custom_components/fishing_forecast/tide_harmonic.py` (see `docs/tide.md`).

```
python tools/derive_tide_constituents.py --uhslc 175 --name fremantle --lat -32.065 --lon 115.747
```

Prints a `TideStation(...)` block ready to paste. WA ports with UHSLC gauges:
Fremantle (175), Hillarys, Geraldton, Esperance, Broome, Port Hedland — look up
the station number at <https://uhslc.soest.hawaii.edu/stations/>.

## `card-preview/`

Render the Lovelace card outside Home Assistant to iterate on it.

```
python tools/card-preview/dump_fixture.py     # builds card-fixture.json from tests/fixtures/
python -m http.server 8777                    # then open tools/card-preview/preview.html
```

`preview.html` stubs `ha-card` / `ha-icon`, feeds the card a mock `hass` from the
fixture (two preview spots: the Mindarie capture and a marine-less copy), freezes
the page clock at the fixture time, and shows it light + dark at 300 / 380 /
560 px with open-day, window-list, failed-refresh and failed-hourly toggles.
`dump_fixture.py --now <UTC ISO>` views the forecast at another instant.
`preview.html?single` shows only the Mindarie spot (no selector); the README
screenshots in `screenshots/` are the dark card at 380 px from that view. Chromium only — Firefox loading is verified in a real HA instance
(`docs/card.md`). `card-fixture.json` is git-ignored (regenerate it).
