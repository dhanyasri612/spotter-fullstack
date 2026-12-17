# Spotter RouteSafe

AI-powered, weather-aware truck route optimization. RouteSafe plans heavy-goods
journeys between an origin and destination, generates genuine route
alternatives, samples weather forecasts along each route's checkpoints, applies
load-dependent safety rules, ranks the routes, and recommends the safest
practical option.

## Features

- Location autocomplete for origin and destination (Open-Meteo geocoding),
  showing location name, state/region and country; both endpoints must be
  selected from suggestions.
- Trip inputs: departure date/time, truck load weight (lb), and checkpoint
  sampling interval (10 / 25 / 50 miles).
- Up to three genuine truck route alternatives using the
  `driving-hgv` profile, including a long-distance strategy that avoids the
  OpenRouteService 100 km alternative-routes limitation (see
  [Routing strategy](#routing-strategy)).
- Checkpoints interpolated along real route geometry with estimated truck
  arrival times derived from route progress and the departure time.
- Weather sampled at each checkpoint for its estimated arrival time from
  Open-Meteo (wind mph, rain inches/hour, snowfall inches/hour), with batched
  requests and TTL caching.
- Honest weather-coverage reporting: known/unknown checkpoint counts,
  coverage percentage, mutually exclusive exposure buckets including
  Unknown mileage, and recommendation confidence (high / provisional /
  insufficient) driven by coverage.
- A risk engine with fixed thresholds (see
  [Risk classification rules](#risk-classification-rules)) including
  load-dependent wind rules.
- Route ranking by severe/no-travel exposure miles, high-risk exposure miles,
  average risk score, then travel time, with a human-readable recommendation
  explanation and prominent safety warnings for No Travel conditions.
- Interactive React Leaflet map with all alternatives, route colors,
  origin/destination markers, risk-colored checkpoint markers with weather
  popups, click-to-select routes and automatic fit-to-bounds.
- Weather heatmap: the selected route's corridor is segmented between
  consecutive checkpoints and colored by the risk level at the forecast hour
  chosen on the 0–48 hour slider; the map corridor updates with the slider.
- Professional fleet-intelligence dashboard (dark navy sidebar, light content,
  blue accents, Lucide icons) with planner, weather monitor and safety analysis
  views, plus loading, error, empty and success states.

## Application Screenshots

### 1. Route Planner

The Route Planner allows users to select their origin and destination, configure departure time and truck load weight, and generate alternative truck routes ranked by safety.

![Route Planner](screenshots/route-planner.png)

### 2. Weather Intelligence

The Weather Intelligence dashboard displays weather conditions along the selected route, including wind speed, rainfall, snowfall, forecast coverage, checkpoint-level weather information, and an interactive 0–48-hour forecast timeline.

![Weather Intelligence](screenshots/weather-intelligence.png)

### 3. Safety Analytics

The Safety Analytics dashboard provides risk distribution, weather coverage, estimated route exposure, load advisories, and the final route recommendation with its explanation.

![Safety Analytics](screenshots/safety-analytics.png)

## Architecture

- `backend/` — Django + Django REST Framework application.
  - `config/` — project settings and root URL configuration.
  - `routing/serializers.py` — request validation for the analysis endpoint.
  - `routing/views.py` — API views with meaningful status codes.
  - `routing/services/route_service.py` — OpenRouteService integration and the
    alternative-route / long-distance fallback strategies.
  - `routing/services/checkpoint_service.py` — geometry interpolation,
    haversine distances, checkpoint generation and arrival estimation.
  - `routing/services/weather_service.py` — Open-Meteo forecast fetching,
    batching, caching, arrival-time selection and the hourly risk series.
  - `routing/services/risk_service.py` — thresholds and load rules.
  - `routing/services/route_analysis_service.py` — orchestration, exposure
    miles, ranking and recommendation explanation.
  - `routing/services/geocoding_service.py` — Open-Meteo geocoding.
- `frontend/` — React + Vite application.
  - `src/components/` — reusable dashboard components (sidebar, trip planner,
    summary cards, route comparison, interactive map, weather panel, forecast
    heatmap, safety panel).
  - `src/services/api.js` — Axios client (`VITE_API_BASE_URL` overridable).
  - `src/utils/risk.js` — shared risk/formatting helpers.

## Technology stack

- Backend: Python 3.11, Django 5, Django REST Framework, requests, python-dotenv.
- Frontend: React 19, Vite, JavaScript, Axios, Leaflet, React Leaflet,
  lucide-react.
- External APIs: OpenRouteService (routing, `driving-hgv` profile) and
  Open-Meteo (forecast + geocoding). No other providers are required.

## Environment configuration

Backend (copy `backend/.env.example` to `backend/.env`):

```
ORS_API_KEY=<your OpenRouteService key>
ORS_BASE_URL=https://api.heigit.org/openrouteservice   # optional
DJANGO_SECRET_KEY=<random secret>               # recommended in production
DJANGO_DEBUG=False                              # recommended in production
```

Frontend (optional `frontend/.env`):

```
VITE_API_BASE_URL=http://127.0.0.1:8000/api
```

Secrets live only in the backend environment. The frontend never receives or
sends an API key; `backend/.env` is git-ignored and must never be committed.

## Backend setup

```
cd backend
python -m venv venv
source venv/bin/activate       # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env           # then set ORS_API_KEY
python manage.py migrate
python manage.py runserver     # serves http://127.0.0.1:8000
```

## Frontend setup

```
cd frontend
npm install
npm run dev                    # serves http://localhost:5173
```

## API documentation

### `GET /api/health/`

Returns status, version, server timestamp and whether the routing provider is
configured.

### `GET /api/geocode/?q=<location name>`

Returns up to five location matches with `name`, `latitude`, `longitude`,
`admin1` (state/region), `country` and `country_code`. Validation errors use
HTTP 400; provider failures use HTTP 502.

### `POST /api/analyze-routes/`

Request body:

```json
{
  "origin": [-74.00597, 40.71427],
  "destination": [-71.0589, 42.3601],
  "departure_time": "2026-12-17T10:00:00Z",
  "load_weight_lb": 25000,
  "interval_miles": 10
}
```

Coordinates are `[longitude, latitude]`. `interval_miles` must be 10, 25 or
50. Responses use `{ "status": "success", "data": {...} }` with HTTP 200, or
`{ "status": "error", ... }` with HTTP 400 (validation/value errors) or 502
(upstream provider failures). Error bodies never contain API keys or stack
traces.

The `data` payload contains:

- `request` — echo of the validated request.
- `routing` — provider, profile, strategy, requested alternative count.
- `routes[]` — per route: `route_id`, `strategy`, `distance_km`,
  `distance_miles`, `duration_minutes`, `geometry` (GeoJSON), `checkpoints[]`
  (number, optional origin/destination label, coordinates,
  `distance_from_start_miles`, `estimated_arrival` UTC ISO 8601,
  `segment_miles`, `forecast_available`, `weather` snapshot with
  status/values or an unavailable/missing reason, `risk` classifications and
  per-checkpoint `hourly` risk series for hours 0–48), `overall_risk`
  (known samples only), `risk_counts` (including Unknown),
  `known_checkpoints`, `unknown_checkpoints`, `weather_coverage_pct`,
  `risk_confidence`, `coverage_sufficient`, `forecast_window`,
  `has_no_travel`, `low_miles`, `moderate_miles`, `high_miles`,
  `severe_miles`, `no_travel_miles`, `unknown_miles`,
  `exposure_total_miles`, `exposure_reconciles`,
  `average_risk_score`, `effective_interval_miles`, `rank`.
- `recommended_route_id`, `recommendation_explanation`,
  `recommendation_confidence`.
- `warnings` — honest limitations (fewer genuine alternatives, forecasts
  outside the 0–48 hour window, widened checkpoint spacing, load advisories).
- `data_limitations` — sampling semantics that always apply.

## Routing strategy

1. The straight-line distance between origin and destination is estimated and
   scaled (×1.4) to approximate route length. When the estimate stays within
   the documented 100 km ORS alternative-routes limit, the request uses the
   `alternative_routes` algorithm with `target_count=3`.
2. If the journey is longer (or the provider rejects the request with error
   code 2004), the backend falls back to legitimate single-route requests
   whose routing options differ: `preference=shortest`, avoiding tollways and
   ferries, and avoiding highways — all on the `driving-hgv` truck profile.
3. Returned routes are de-duplicated by geometry signature and by close
   distance/duration summaries. Only genuinely distinct routes are returned.
   If fewer than three genuine alternatives exist, the response and the UI say
   so explicitly; identical routes are never presented as separate
   alternatives and no route is ever fabricated.

## Risk classification rules

Wind speed (mph): `<25` Low, `25–34` Moderate, `35–44` High, `45–54` Severe,
`≥55` No Travel.

Load-dependent wind rules: `≥55` mph is No Travel for every load; `45–54` mph
with load `> 30,000 lb` is No Travel; `35–44` mph with load `> 40,000 lb` is
Severe.

Rain (inches/hour): `<0.10` Low, `0.10–0.25` Moderate, `>0.25–0.50` High,
`>0.50–1.00` Severe, `>1.00` No Travel.

Snowfall (inches/hour): `<0.5` Low, `0.5–1.0` Moderate, `>1.0–2.0` High,
`>2.0–3.0` Severe, `>3.0` No Travel. Snowfall follows Open-Meteo's hourly
snowfall semantics: the snow-depth increment per hour, requested in inches
(`precipitation_unit=inch`).

The overall checkpoint risk is the highest of the wind/rain/snow levels after
the load rules are applied; the numeric risk score maps Low→0, Moderate→1,
High→2, Severe→3, No Travel→4.

## Route ranking methodology

Routes are ranked by, in order:

1. No Travel exposure miles (highest safety priority).
2. Severe exposure miles.
3. High-risk exposure miles.
4. Unknown exposure miles — a route whose unassessed mileage is larger
   ranks lower, so incomplete weather data can never masquerade as zero
   risk.
5. Average checkpoint risk score, computed over valid weather samples only.
6. Shortest estimated travel duration.

Exposure miles are distance-weighted checkpoint-sampling estimates: each
inter-checkpoint segment is attributed the risk observed at its downstream
checkpoint, because that checkpoint's weather is sampled closest in time to
when the truck traverses the segment. Buckets are mutually exclusive and
reconcile with the sampled route mileage (documented rounding tolerance),
with Unknown mileage reported separately and excluded from every risk
bucket. RouteSafe does not claim continuous mile-by-mile weather accuracy.
A route containing No Travel conditions is never presented as safe merely
because it is faster; the UI shows a prominent safety banner and the
recommendation explanation states the residual risk.

## Weather coverage methodology

Coverage separates known from unknown evidence:

- A checkpoint counts as known only when its arrival-time weather snapshot
  has status `ok` with all wind/rain/snow values present.
- `weather_coverage_pct = known / total checkpoints * 100`, tracked per route.
- Risk statistics (overall risk, per-level counts, average risk score,
  Low/Moderate/High/Severe/No Travel exposure miles) use known samples only.
- Unknown checkpoints and their downstream segments map to the Unknown
  bucket with neutral grey styling everywhere in the UI — never green.
- Missing forecast values are never zero-filled, and unavailable forecasts
  are never replaced with unrelated data.

Recommendation confidence bands derived from coverage:

- `high` — coverage ≥ 80%.
- `provisional` — 40–79.9%. The recommendation is labelled
  "Provisional recommendation — weather data is unavailable for some route
  sections. Complete weather safety cannot be established."
- `insufficient` — below 40%. The API and UI state that a complete weather
  safety assessment cannot be established and that the ranking is
  provisional only.

When an alternative route has materially better coverage than the
recommended one (≥ 20 percentage points), a warning states this explicitly.

## External API information

- OpenRouteService: `POST /v2/directions/driving-hgv/geojson` (served by the
  HeiGIT gateway at `https://api.heigit.org/openrouteservice`, overridable via
  `ORS_BASE_URL`) with `alternative_routes` options for short journeys;
  authenticated with the `ORS_API_KEY` environment variable (never returned
  to clients).
- Open-Meteo forecast: `GET /v1/forecast` with hourly
  `wind_speed_10m`, `precipitation`, `rain`, `snowfall`, UTC timezone,
  `wind_speed_unit=mph`, `precipitation_unit=inch`, and a 0–48 hour forecast
  window; multiple checkpoint coordinates are batched per request and cached
  with a TTL.
- Open-Meteo geocoding: `GET /v1/search` for location autocomplete.

## Testing

Backend (all external APIs are mocked; no network calls):

```
cd backend
source venv/bin/activate
python manage.py check
python manage.py test routing
```

The suite covers wind/rain/snow threshold boundaries, load-dependent wind
rules, overall risk calculation, coordinate validation, checkpoint generation
(including origin/destination inclusion, uniform spacing, arrival-time
interpolation and the widened-spacing cap), haversine distances, timezone
conversion, weather batching/caching and out-of-window handling, hourly-series
missing-data handling (missing values never become Low), unknown/partial/zero
weather coverage behaviour, forecast-window helpers and horizon violations,
exposure-mile reconciliation with Unknown segments tracked separately, ranking
with unequal coverage (unknown mileage penalty, No Travel priority), route
ranking, duplicate-route detection, the long-distance routing fallback,
alternative-route error 2004 fallback, rate-limit error mapping, API
validation, recommendation confidence qualifiers and missing-weather behavior.

Frontend:

```
cd frontend
npm run build
npm run lint
```

## Deployment

Backend (example with gunicorn):

```
cd backend
pip install gunicorn
DJANGO_DEBUG=False DJANGO_SECRET_KEY=<secret> gunicorn config.wsgi:application --bind 0.0.0.0:8000
```

Set `ALLOWED_HOSTS` and the CORS origins in `config/settings.py` for your
domain. Frontend:

```
cd frontend
VITE_API_BASE_URL=https://api.example.com/api npm run build   # output in dist/
```

Serve `frontend/dist/` from any static host (Netlify, Vercel, S3+CloudFront,
nginx). Ensure `backend/.env` is present on the backend host and never
committed to Git.

## Known limitations

- Weather is sampled at checkpoints, not continuously along the route;
  exposure miles are interval-based estimates.
- Forecasts cover a 0–48 hour window from the current hour; checkpoints whose
  estimated arrival falls outside that window are reported as unavailable
  rather than approximated.
- The ORS free tier applies request and rate limits; heavy analyses may be
  throttled and will surface a retry message.
- Truck routing uses ORS's `driving-hgv` profile; truck-specific legal
  restrictions (hazmat, bridge weights) are not evaluated beyond the profile.
- Checkpoint counts are capped per route (uniformly widened spacing, reported
  in warnings) to keep analysis within practical API usage.
