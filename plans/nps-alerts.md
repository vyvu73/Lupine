# Live NPS alerts

Status: implemented (2026-09-25).

## Goal

Include current NPS alerts (closures, dangers, cautions) in answers so trip
plans don't send people to closed roads or trails. Alerts come live from the
NPS `/alerts` endpoint and are never stored in the database or embedded.

## Design decisions

| # | Decision | Choice |
|---|---|---|
| 1 | Storage | Live at query time plus an in-process cache. Nothing is written to Postgres or the vector store. |
| 2 | Fetch scope | One request with `stateCode=CA` (`/alerts` only honors the first code in a comma-separated `parkCode` list), filtered to the 8 supported park codes and cached as a single entry. `kica` is left out: NPS files Kings Canyon under `seki`. `ingest_nps.py` is not changed. |
| 3 | Cache TTL (success) | 1 hour. The first request after expiry refetches. |
| 4 | Startup | `app.py` warms the cache in a background thread, so the web server can bind its port without waiting for NPS. |
| 5 | Failure | Timeout, 5xx, rate limit, or missing key: log it, return `None`. No stale fallback. |
| 6 | Failure backoff | After a failure, don't call NPS again for 1 hour (`FAILURE_BACKOFF_SECONDS`, kept separate from the success TTL). Answers during that hour get the "check nps.gov" line immediately. |
| 7 | Timeout | 5s (ingestion's 30s is too long for chat). |
| 8 | Concurrency | A `threading.Lock` around fetch-and-store so simultaneous requests on an expired cache trigger one NPS call. |
| 9 | Which park | The router's `park_codes: list[ParkCode]` field (only the 8 supported codes are valid), resolved from the message and history. |
| 10 | No park named | An alerts or closures question with no park in the message or history routes to `ambiguous` and asks which park. |
| 11 | When alerts are included | Every in-scope answer where `park_codes` is non-empty, not only alert questions. |
| 12 | Using alerts in answers | System-prompt rule: mention an alert only when it affects the plan or question, and cite its updated date. |
| 13 | Fields | `title`, `category`, `description`, `url`, plus the park name. |
| 14 | Date | `lastIndexedDate`, labeled "updated", never presented as a start or end date. Today's date goes in the prompt so the model can judge dates written in descriptions. |
| 15 | Order | Park Closure first, then Danger, Caution, and Information. |
| 16 | Prompt text | `alerts_context(park_codes)` in `fetch_alerts.py` builds the finished alerts text: "" when no park, "No active NPS alerts for <park>" when none, the conditions-page fallback when unavailable, else `format_alerts`. `stream_response` takes that string as `alerts`. |

## Flow

```
app start ──► get_alerts([]) in a background thread ──► cache (ok for 1h / failed for 1h)

user message
  └─► route_message ──► RouteDecision(route, standalone_question, park_codes, ...)
        ├─ out_of_scope / ambiguous ──► router's reply, no alerts
        └─ in_scope
             ├─► retrieve_chunks(...)
             ├─► alerts_context(park_codes) ──► get_alerts: cache hit, or fetch if expired
             └─► stream_response(message, chunks, recent=history, alerts=...)
```

## Implementation

### `src/retrieval/fetch_alerts.py`

- Reads `NPS_BASE_URL` and `NPS_API_KEY` from the environment.
- `ALERT_PARK_CODES = list(PARK_DISPLAY_NAMES)` (8 codes; Kings Canyon alerts come under `seki`).
- Module-level cache: `{"fetched_at": float | None, "alerts": list | None}`. `fetched_at is None` means nothing was fetched yet; otherwise `alerts is None` means the last fetch failed.
- Constants: `CACHE_TTL_SECONDS = 3600`, `FAILURE_BACKOFF_SECONDS = 3600`, `TIMEOUT_SECONDS = 5`.
- `get_alerts(park_codes) -> list[dict] | None`
  - Under the lock: if the cache is empty or its entry has expired (TTL for success, backoff for failure), fetch.
  - Returns `None` if the cached state is a failure, otherwise the alerts for `park_codes`, sorted by category.
  - `get_alerts([])` warms the cache.
- `format_alerts(alerts) -> str` renders each alert:
  ```
  [Yosemite National Park] Park Closure: Tioga Road closed for season (updated 2026-09-20)
  <description>
  More: <url>
  ```
- `alerts_context(park_codes) -> str` builds the prompt text (decision 16). When alerts are unavailable, it tells the model to send the user to `https://www.nps.gov/<code>/planyourvisit/conditions.htm`.

### `src/generation/memory.py`

- `RouteDecision` has `park_codes: list[ParkCode]`.
- The router prompt lists each park with its code, fills `park_codes` from the message and history, and sends an alerts or closures question with no resolvable park to `ambiguous`.

### `src/generation/generate_response.py`

- `stream_response` takes an `alerts` string.
- The prompt gets a "Current NPS alerts (live)" section with that string. Today's date is on its own line at the top of the prompt.
- When the string is empty (no park), the section is left out.
- System prompt rule: mention an alert only when it affects the plan or question, and cite its updated date.

### `app.py`

- Calls `get_alerts([])` once at startup, in a daemon thread started before `demo.launch()`.
- In `answer_turn`, for `in_scope` messages: passes `alerts_context(decision.park_codes)` to `stream_response`.

## Tests

### `tests/test_alerts.py` (`requests.get` mocked)

- A second call within the TTL uses the cache (one HTTP call).
- An expired cache fetches again.
- A failure returns `None`, and calls during the backoff make no HTTP call.
- After the backoff, the next call fetches again.
- A missing API key counts as a failure and makes no HTTP call.
- Results are filtered to `park_codes` and sorted by category.
- `alerts_context` covers no park, no alerts, and alerts unavailable.
- `format_alerts` output includes the park name, category, title, updated date, and url.

### `tests/test_router.py` (model mocked)

- The router prompt lists the park codes, and unsupported codes are rejected.
- Not covered, because the model is mocked: whether the router picks the right park from the message or history, and whether "Any closures this week?" with no park goes to `ambiguous`.

## Risks

- A single transient failure (including at startup) means a full hour without alerts. Shorten `FAILURE_BACKOFF_SECONDS` if that shows up in practice.
- The cache lives in process memory, so a restart clears it.
- `lastIndexedDate` is an index date, not a closure date, and real closure dates exist only in description text.
