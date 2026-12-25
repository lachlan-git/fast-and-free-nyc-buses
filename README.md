# Fast + free? NYC bus scenario explorer

[Open the interactive map](https://lachlan-git.github.io/fast-and-free-nyc-buses/)

An illustrative neighborhood-level comparison of **current fare and observed bus speeds** with **free local buses plus assumed bus-lane speed improvements**. It routes across the actual MTA bus and subway stops and weekday services, then summarizes cash, door-to-door time, and their combined value by 2020 NYC Neighborhood Tabulation Area (NTA) and by NTA-income decile.

**It is not a forecast or the official policy plan.** [NYC/NY State's *Next Stop* announcement](https://www.governor.ny.gov/news/governor-hochul-and-mayor-mamdani-unveil-historic-plan-build-fastest-best-bus-system-new-york) identifies 50 priority corridors and five first-phase rapid-bus corridors, but does not enact free fares or bus lanes everywhere. The model tests that broader hypothetical idea; it does not claim to map the announced corridors.

## Run it

```sh
uv venv
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python analysis.py
python3 -m http.server 8000 --directory docs
```

Open `http://localhost:8000`. The first run downloads MTA GTFS, NYC boundaries, NYC Population FactFinder data and aggregated observed bus speeds into `.cache/` (not committed). `docs/data.json` is the reproducible, derived static site data. To refresh raw inputs, delete the relevant cached file(s); the script never automatically overwrites a cached snapshot. Python 3.10+ recommended. Run `python3 -m unittest discover -s tests` after installing dependencies.

## Business logic and assumptions

1. **Network.** Seven [MTA GTFS static feeds](https://www.mta.info/developers): five borough NYCT buses, MTA Bus Company, and subway. Choose scheduled trips active on Wednesday **2026-12-16**; derive directed stop-to-stop ride edges from trips in the **7–10 a.m.** window. Scheduled median travel time per edge; half the three-hour route/stop headway (2–20 minutes) for boarding. Walk up to 650 m to/from the sample points, and up to 180 m between stops at 4.5 km/h. Express bus, ferry and commuter rail are excluded. Access to a vehicle route, transfers and fares are in a Dijkstra search; it optimizes time plus fare at $20/hour.
2. **Observed baseline.** Query [MTA Bus Route Segment Speeds](https://data.ny.gov/Transportation/MTA-Bus-Route-Segment-Speeds-Beginning-2025/kufs-yh3x) for **November 2026 weekdays, hours 7–9**. Average each directed route/timepoint pair's observed travel minutes and road mph. Align those endpoints with consecutive GTFS stops on the route. Allocate observed time to constituent stop edges in proportion to their scheduled times. **2,852 timepoint pairs / 13,454 edges matched** in the published build. Unmatched bus edges and all subway edges use GTFS scheduled times. Observed averages are not a particular day's journey.
3. **Hypothetical lane performance.** For matched edges, `target_mph = max(observed_mph, min(12, observed_mph × 1.30))`. Model 70% of observed time as improvable and 30% as fixed dwell/signals: `after_time = observed_time × (0.30 + 0.70 × observed_mph / target_mph)`. This *does not* assert that every lane delivers 30% faster service or that 12 mph is an official target. Unmatched edges have no speed benefit. Frequency/wait times are held fixed; no automatic extra buses or demand response.
4. **Fare.** Current full-price local-bus/subway trip: **$3**, including a free bus–subway transfer. Scenario: bus-only trip **$0**; any subway leg **$3**. Neither route uses more than one paid fare in this simplified model. No fare cap, reduced fare or non-commute travel.
5. **Illustrative OD, not measured flows.** Start from one interior point in each residential NTA; compare three *equally weighted example destinations* per borough (coordinates in `DESTINATIONS`). Each destination's optimal before and after paths can differ. A person could also walk, drive or travel somewhere else; this analysis does not estimate their real travel diary.
6. **Scaling.** [NYC Population FactFinder](https://popfactfinder.planning.nyc.gov/) ACS **2020–2024** provides median household income, households and public-transit commuters by NTA. These are *all public-transit workers*, not known bus commuters. Per-person cash saving = mean per-trip fare change × 2 trips × 220 workdays. Household saving = that amount × transit workers / households. Per-person time = mean one-way time change × 440 / 60 hours. Combined value = fare saving + time hours × **$20/hour**. Negative time savings are possible if a free, slower bus path becomes preferable.
7. **Deciles.** Sort residential NTAs by *median* household income, divide into ten groups of roughly equal NTA counts, not ten equally sized population or household-income brackets. Household figures are household-weighted within a group; per-worker figures use transit-worker weights. ACS sampling uncertainty is not propagated.

The browser map uses [NYC's 2020 NTA boundaries](https://data.cityofnewyork.us/City-Government/2020-Neighborhood-Tabulation-Areas-NTAs-/9nt8-h7nd), [Leaflet](https://leafletjs.com/) and [OpenStreetMap tiles](https://www.openstreetmap.org/copyright). No backend is needed after generating `docs/data.json`.

## Important limitations

- The segment-speed observations are **not a map of future bus lanes**. The assumed uplift is applied to matched bus segments citywide, not only to the announced priority corridors. The 12 mph ceiling, 30% speed multiplier and 70% movable share are transparent sensitivity parameters, not empirically estimated lane effects. Some observed timepoint averages include stopping/dwell; the fixed share is an approximation.
- Stop access, boarding, schedule frequencies and transfers are simplified. Static GTFS omits most temporary changes and real-time congestion. A 3-hour aggregate is not a time-dependent timetable or an exact scheduled departure itinerary. Route/path assignment is modeled, not validated against trip records.
- A single representative journey and an NTA median cannot describe individual households. Public-transit commuters may use subway only; household spending therefore can be overstated. Free-fare induced travel, fare caps, reduced fares, disability access, reliability, operating and capital costs, and road-space tradeoffs are not estimated.
- **Do not use these numbers as a budget, official forecast, measured policy effect or neighborhood-level causal claim.** The site is meant to make assumptions inspectable and compare *one* scenario.
