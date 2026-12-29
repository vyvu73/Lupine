# Travel costs (flight + driving tools)

Status: partly implemented.

| Part | Status |
|---|---|
| Driving distance, time, and gas cost | Implemented (2026-10-21) |
| Weather forecast tool (not in the original plan) | Implemented (2026-10-21) |
| Flight search | Planned, not implemented |
| Dedicated tests for the travel tools and tool loop | Not written |

## Goal

Answer "how much does it cost to get there?" for a user's home city. The app
answers the driving part today. Once flights are added, the two costs are
listed separately, with no combined total:

- **Driving (estimate):** gas cost, one way and round trip.
- **Flight, round trip, per person (planned):** cheapest fare to the park's
  airport.

Unlike alerts, the router does not fetch anything; the answer model decides
when to call the tools.

## Design decisions

### Driving and shared behavior (implemented)

| # | Decision | Choice |
|---|---|---|
| 1 | Mechanism | OpenAI tool calling inside `stream_response`. The model decides when to call. |
| 2 | Tools | `get_route` (miles, time, origin state), then `get_transportation_cost` (gas cost from those miles). `get_weather` is separate. |
| 3 | Scope | Travel cost only. No rental car, no entrance fee, no airport-to-park drive, no Channel Islands boat fare. |
| 4 | Presentation | Tool numbers are used exactly as returned. The model never adds costs together. |
| 5 | Origin | A city or place the user gives. The model asks for it rather than guessing. |
| 6 | Driving formula | `one_way_miles / mpg = gallons`, `gallons * price_per_gallon = cost`. Computed in Python, never by the model. Shown as an estimate with the working. |
| 7 | Distance | OpenRouteService road route, from the origin to a fixed point per park or to a specific place such as Glacier Point. |
| 8 | Geocoding | OpenRouteService geocoder (same key), US only. A place that names a park is searched within 50 km of it. Also supplies the origin state for the gas price. |
| 9 | MPG | Default 25. Use the user's number if given. |
| 10 | Gas price | EIA weekly retail regular gasoline. Most specific match for the origin: state, then PADD region, then U.S. average. No city-level prices. The tool returns the area used and its week. |
| 11 | Drive direction | One way and round trip (one way × 2). |
| 12 | Tool loop | At most 3 tool rounds; after that the model must answer in text. Several calls in one round are handled. |
| 13 | Tool errors | Caught and returned to the model as a plain-text message. The model tells the user the data is unavailable. The request does not fail. |
| 14 | Caching | Gas prices: 6 hours in process memory, with California's price fetched at app start. Routes and forecasts are not cached. |
| 15 | Timeouts | OpenRouteService and weather: 10s per request. EIA: 30s, because it is slow and uneven. |

### Flights (planned)

| # | Decision | Choice |
|---|---|---|
| 16 | Flight API | SerpApi, `engine=google_flights`. |
| 17 | Park airport | Fixed table (below). |
| 18 | Origin airport | The model passes the IATA code for the user's city as a tool argument. |
| 19 | Flight dates | Required. The model asks the user for travel dates before calling `search_flights`. |
| 20 | Flight shape | Round trip (`type=1`), 1 adult, economy, USD. Priced per person. |
| 21 | Flight output | Cheapest option (price, airlines, stops, total duration), `price_insights` (price level, typical range), and the Google Flights URL. |
| 22 | Flight caching | None. Each flight question uses one SerpApi search (~100 free/month). |

## Park table

The coordinates are `PARK_ROUTE_POINTS` in `src/tools/route.py`, keyed by the
codes in `PARK_DISPLAY_NAMES` and checked against OpenStreetMap on 2026-09-24.
The airports are for the planned flight search and are not in the code yet.

| Code | Route point | Lat, lon | Airport (planned) |
|---|---|---|---|
| chis | Ventura Harbor | 34.2485, -119.2666 | LAX |
| deva | Furnace Creek VC | 36.4614, -116.8670 | LAS |
| jotr | Joshua Tree VC | 34.1339, -116.3156 | PSP |
| lavo | Kohm Yah-mah-nee VC | 40.4378, -121.5338 | RDD |
| pinn | Pinnacles VC (east side) | 36.4937, -121.1464 | SJC |
| redw | Thomas H. Kuchel VC, Orick | 41.2869, -124.0909 | ACV |
| seki | Foothills VC | 36.4909, -118.8252 | FAT |
| yose | Yosemite Valley VC | 37.7487, -119.5872 | FAT |

Channel Islands' driving cost ends at Ventura Harbor; the answer notes the
boat is not included.

## Flow

```
user message
  └─► route_message
        ├─ out_of_scope / ambiguous ──► router's reply, no tools
        └─ in_scope
             ├─► retrieve_chunks(...)
             ├─► alerts_context(...)
             └─► stream_response(message, chunks, recent, alerts)
                   round 1..3:
                     responses.create(tools=TOOLS, stream=True)
                       ├─ text deltas ──► yield to UI
                       └─ function_call items ──► run_tool(name, args)
                             └─► next round with function_call_output items
                   after round 3: tool_choice="none" ──► text only
```

## Implemented

### `src/tools/route.py`

- Env: `ORS_API_KEY`.
- `get_route(origin, destination) -> str`: miles, drive time, and origin state
  as text. Each end is a park code (fixed point) or a place name (geocoded).
- `geocode(place)`: ORS `GET /geocode/search`, `size=1`. State from
  `features[0].properties.region_a`. Raises `PlaceNotFound` if nothing matches.
- `drive(start, end)`: ORS `POST /v2/directions/driving-car`, snapping each
  point to a road within 5 km. Returns miles and seconds.

### `src/tools/transportation_cost.py`

- Env: `EIA_API_KEY`.
- `get_transportation_cost(miles, origin_state, mpg=None) -> str`: gallons,
  price with its area and week, and one-way and round-trip cost as text.
- `gas_price(state) -> (price, area_label, week)`: EIA v2
  `GET /v2/petroleum/pri/gnd/data/`, weekly, `EPMR` (regular), latest week.
  Tries `duoarea` codes in order (checked 2026-09-24):
  - State: `SCA`, `SCO`, `SFL`, `SMA`, `SMN`, `SNY`, `SOH`, `STX`, `SWA`.
  - Region: `STATE_TO_PADD` maps each state to `R10`..`R40`; PADD 5 states
    other than California use `R5XCA` (PADD 5 except California).
  - Fallback: `NUS`.

### `src/tools/weather.py`

- `get_weather(park_code) -> str`: National Weather Service forecast (about
  4 days) for one fixed point per park. No API key.

### `src/tools/__init__.py`

- `TOOLS`: the three Responses API function schemas (`strict: true`). `mpg` is
  a number or null.
- `TOOL_STATUS`: the text shown in the chat while a tool runs.
- `run_tool(name, arguments_json) -> str`: dispatches, catches every
  exception, and returns text.

### `src/generation/generate_response.py`

- `stream_response` allows at most `MAX_TOOL_ROUNDS = 3` tool rounds:
  - Streams text deltas, then reads `function_call` items from the
    `response.completed` event.
  - No calls: done. Otherwise runs each through `run_tool` and calls
    `responses.create` again with `previous_response_id` and the
    `function_call_output` items.
  - The round after the cap uses `tool_choice="none"`.
- `generate_response` has no tools.
- The system prompt's "Tools" section covers when to call each tool, asking
  for a starting point, showing the gas working, and saying the Channel
  Islands boat fare is not included.

### `app.py`

- Warms the California gas price in a background thread at startup.

## Planned: flight search

### `src/tools/flights.py` (to create)

- Env: `SERPAPI_API_KEY`.
- `search_flights(origin_airport, park_code, outbound_date, return_date) -> str`:
  SerpApi `GET https://serpapi.com/search` with `engine=google_flights`,
  `departure_id`, `arrival_id` from the airport column above, dates,
  `type=1`, `adults=1`, `currency=USD`, `hl=en`.
- Picks the cheapest of `best_flights` + `other_flights`. Returns text, like
  the other tools, with the fields in decision 21.
- No flights found: returns a plain message saying so.

### Other changes

- `src/tools/__init__.py`: add the `search_flights` schema, dispatcher entry,
  and status text. `park_code` is an enum of the 8 codes and dates are
  `YYYY-MM-DD`. The description says to use the nearest major airport's IATA
  code for the user's city.
- System prompt: ask for travel dates before searching flights, show the
  fields in decision 21, and never add flight and driving costs together.

## Tests to write

No test should make a live API call.

`tests/test_travel_tools.py` (mock `requests`):
- Driving math: miles / MPG * price, with a custom MPG.
- EIA fallback order: state, then PADD, then U.S.
- `run_tool` turns an exception into a text message.
- With flights: cheapest across `best_flights` and `other_flights`,
  `price_insights` fields, and the no-results message.

`tests/test_tool_loop.py` (mock the OpenAI client):
- Text-only reply streams as before.
- A function call is run and its output sent back with
  `previous_response_id`, then the text streams.
- Two calls in one round both run.
- The loop stops after 3 rounds with `tool_choice="none"`.

## Not doing

Rental cars, entrance fees, airport-to-park driving, boat fares, multiple
travelers, one-way flights.
