# Window coverage and the outlook weights

docs/improvement-plan.md §2. Reproduce with:

```
python tools/coverage_replay.py
```

## What changed

- Each hour records the source of its marine and tide inputs (`marine_source`:
  fine / coarse / missing; `tide_source`: modelled / harmonic / missing). See
  docs/scoring.md §15.
- Coverage is now judged over the selected window, not the day's 06:00–21:00
  hours. A window is **Full forecast** only when every hour has fine marine data
  and modelled tide; otherwise **Outlook**, with plain-language reasons.
- "Why this window" only cites a tide or swell condition when that component
  carried weight in the window's hours.

## Replay results (saved Mindarie captures, as of 2026-09-10 10:00 Perth)

Three variants per profile through the production path (`build_forecast` +
`view_at`):

- **current**: the shipped weights. Outlook hours compute a harmonic tide score
  but give it no weight (112 such hours for Beach sport, none used).
- **tide**: candidate where outlook hours also weight the harmonic tide at the
  profile's full-forecast tide weight.
- **no-marine**: current weights with both marine feeds removed.

The coverage boundary in this capture is the hour starting 2026-09-19 00:00 UTC.
The "step" is the change in hourly score across that boundary. It mixes the
source switch with the normal hour-to-hour change, so compare it between
variants rather than reading it as a pure source effect.

| Profile | Step, current | Step, tide | Best in forecast, current / tide | Day-rank moves with tide |
|---|---|---|---|---|
| beach_sport | −13.4 | −11.0 | 16 Sep 22:00 / same | 16 Sep 3→1, 21 Sep 1→2, 20 Sep 2→3, 10 Sep 5→4, 23 Sep 4→5 |
| calm_water | −10.3 | −7.2 | 16 Sep 22:00 / same | 16 Sep 4→3, 23 Sep 3→4 |
| estuary_marina | −19.2 | −17.2 | 16 Sep 21:00 / same | 21 Sep 4→2, 20 Sep 2→4, 22 Sep 11→9, 15 Sep 9→10, 17 Sep 10→11 |
| rock_snapper | −10.5 | −8.2 | 16 Sep 22:00 / same | 10 Sep 4→2, 21 Sep 5→3, 23 Sep 2→4, 11 Sep 6→5, 20 Sep 3→6 |

(Best-in-forecast times above are Perth local; the tool prints UTC.)

With **no marine data**, recommendations are still made from wind, tide
(harmonic), solunar, sun, rain and pressure, and every window carries "No swell
forecast for this session". The day ranking reshuffles heavily: 13–14 Sep, which
rank low with swell scored, move to the top when swell is missing (e.g. Beach
sport 14 Sep 10→1). The coverage notes and the forecast-status line are what
tell the angler this.

## Decision

**No weight change.** Weighting the fallback tide in outlook hours softens the
boundary step by 2–3 points in every profile, and it does not change any
profile's best-in-forecast pick. It does move the outlook-day ranking. The plan
enables fallback tide only where it adds a credible input. That needs the tide
timing comparison against public reference data (Release 3,
docs/validation.md) first. This replay covers one saved forecast, so it shows
the direction of the effect, not its size in general.
