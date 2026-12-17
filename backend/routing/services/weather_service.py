"""Open-Meteo weather integration.

Open-Meteo semantics used here:

* ``wind_speed_10m`` requested with ``wind_speed_unit=mph``.
* ``rain`` and ``snowfall`` requested with ``precipitation_unit=inch``.
  Open-Meteo's hourly ``snowfall`` is the increase in snow depth for the
  hour (snow-depth increment, not liquid-water equivalent), converted to
  inches by the API when ``precipitation_unit=inch``.
* Forecasts are requested with ``timezone=UTC`` and
  ``forecast_hours=49`` so the series covers exactly hours 0..48 from the
  current hour, matching the forecast slider and the 0-48 hour window.

Multiple coordinates are fetched in batched requests (Open-Meteo accepts
comma-separated ``latitude``/``longitude`` lists) and cached with a TTL to
avoid repeated API traffic.
"""

import logging
import time
from datetime import datetime, timedelta, timezone

import requests

logger = logging.getLogger("routing.weather_service")

WEATHER_API_URL = "https://api.open-meteo.com/v1/forecast"

HOURLY_VARIABLES = (
    "wind_speed_10m",
    "precipitation",
    "rain",
    "snowfall",
)

FORECAST_HOURS = 48  # hour 0 through hour 48 -> 49 hourly samples for the hourly risk series
# Open-Meteo supports up to 16 forecast days. We request 7 days (168 hours)
# so that trips departing within the next 5–6 days still receive weather
# data at every checkpoint.  The 0-48 hour hourly risk series used by the
# frontend heatmap is built from the first 49 entries only; the extended
# window is used solely to look up checkpoint arrival times.
FORECAST_DAYS = 7
FORECAST_TOTAL_HOURS = FORECAST_DAYS * 24  # 168
FORECAST_BATCH_SIZE = 15
CACHE_TTL_SECONDS = 15 * 60

# Tolerance (minutes) between estimated arrival and the nearest forecast hour.
ARRIVAL_MATCH_TOLERANCE_MINUTES = 45

_forecast_cache = {}


class WeatherProviderError(ValueError):
    """Raised when the weather provider cannot be reached at all."""


def _cache_key(latitude, longitude):
    return (round(float(latitude), 2), round(float(longitude), 2))


def _normalize_forecast(data):
    hourly = data.get("hourly") or {}

    times = hourly.get("time") or []

    if not times:
        raise ValueError("No hourly weather data available.")

    normalized = {
        "latitude": data.get("latitude"),
        "longitude": data.get("longitude"),
        "hourly": {
            "time": list(times),
        },
    }

    for variable in HOURLY_VARIABLES:
        values = hourly.get(variable)
        if values is None:
            normalized["hourly"][variable] = [None] * len(times)
        else:
            normalized["hourly"][variable] = list(values)[: len(times)]

    return normalized


def _fetch_batch(points):
    """Fetch forecasts for up to FORECAST_BATCH_SIZE coordinates."""

    latitudes = ",".join(f"{lat:.4f}" for lat, lon in points)
    longitudes = ",".join(f"{lon:.4f}" for lat, lon in points)

    params = {
        "latitude": latitudes,
        "longitude": longitudes,
        "hourly": ",".join(HOURLY_VARIABLES),
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "UTC",
        "forecast_days": FORECAST_DAYS,
    }

    response = requests.get(WEATHER_API_URL, params=params, timeout=30)

    if response.status_code == 429:
        logger.warning(
            "Open-Meteo rate limit. Response: %s | Retry-After: %s",
            response.text[:500],
            response.headers.get("Retry-After"),
        )
        raise WeatherProviderError(
            "Weather provider rate limit reached. Please retry shortly."
        )
    if response.status_code != 200:
        raise WeatherProviderError(
            f"Weather provider error (HTTP {response.status_code})."
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise WeatherProviderError(
            "Weather provider returned an unreadable response."
        ) from exc

    if isinstance(data, dict):
        data = [data]

    forecasts = []
    for entry in data:
        try:
            forecasts.append(_normalize_forecast(entry))
        except ValueError:
            forecasts.append(None)

    return forecasts


def get_forecasts(points):
    """Return forecasts for a list of ``(latitude, longitude)`` tuples.

    Results are returned as a dict keyed by cache key, so repeated or
    nearby coordinates resolve from cache instead of new API calls.
    """

    results = {}
    missing = []
    missing_keys = []
    now = time.monotonic()

    for latitude, longitude in points:
        key = _cache_key(latitude, longitude)
        cached = _forecast_cache.get(key)

        if cached and now - cached["fetched_at"] < CACHE_TTL_SECONDS:
            results[key] = cached["forecast"]
            continue

        results.setdefault(key, None)
        if results[key] is None and key not in missing_keys:
            missing.append((latitude, longitude))
            missing_keys.append(key)

    for start in range(0, len(missing), FORECAST_BATCH_SIZE):
        batch = missing[start : start + FORECAST_BATCH_SIZE]
        try:
            forecasts = _fetch_batch(batch)
        except requests.RequestException as exc:
            logger.warning("Weather batch request failed: %s", exc)
            continue
        except WeatherProviderError as exc:
            logger.warning("Weather provider error: %s", exc)
            continue

        for (latitude, longitude), forecast in zip(batch, forecasts):
            key = _cache_key(latitude, longitude)
            if forecast is None:
                continue
            _forecast_cache[key] = {
                "forecast": forecast,
                "fetched_at": time.monotonic(),
            }
            results[key] = forecast

    return results


def get_weather_forecast(latitude, longitude):
    """Retrieve the hourly forecast for a single point (cached)."""

    forecasts = get_forecasts([(latitude, longitude)])
    forecast = forecasts.get(_cache_key(latitude, longitude))

    if forecast is None:
        raise WeatherProviderError(
            "Weather forecast is temporarily unavailable for this checkpoint."
        )

    return forecast


def _parsed_forecast_times(forecast):
    hourly = forecast["hourly"]
    return [
        datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
        for value in hourly["time"]
    ]


def _nearest_index(forecast_times, arrival_utc):
    best_index = None
    best_difference = None

    for index, forecast_time in enumerate(forecast_times):
        difference = abs((forecast_time - arrival_utc).total_seconds())
        if best_difference is None or difference < best_difference:
            best_index = index
            best_difference = difference

    return best_index, (best_difference / 60 if best_difference else 0)


def _value(hourly, variable, index):
    try:
        return hourly[variable][index]
    except (IndexError, TypeError):
        return None


def get_weather_at_arrival(forecast, arrival_time):
    """Select the hourly forecast nearest to the estimated arrival time.

    Returns a weather dict whose ``status`` is ``ok``, ``missing_data`` or
    ``unavailable``; callers must check the status instead of assuming
    numeric values exist. Unavailable forecasts are reported, never
    substituted with unrelated data.
    """

    if arrival_time.tzinfo is None:
        raise ValueError("Arrival time must include a timezone.")

    if forecast is None:
        return {
            "status": "unavailable",
            "reason": "Weather forecast could not be retrieved.",
        }

    arrival_utc = arrival_time.astimezone(timezone.utc)
    hourly = forecast["hourly"]

    forecast_times = _parsed_forecast_times(forecast)
    if not forecast_times:
        return {
            "status": "unavailable",
            "reason": "No hourly forecast times were returned.",
        }

    if arrival_utc < forecast_times[0] - _window_slack():
        return {
            "status": "unavailable",
            "reason": (
                "Estimated arrival precedes the available forecast window "
                f"(window starts {forecast_times[0].isoformat()[:16]} UTC)."
            ),
            "arrival_utc": arrival_utc.isoformat(),
            "forecast_window_start": forecast_times[0].isoformat(),
            "forecast_window_end": forecast_times[-1].isoformat(),
        }

    if arrival_utc > forecast_times[-1] + _window_slack():
        days_ahead = round((arrival_utc - datetime.now(timezone.utc)).total_seconds() / 86400, 1)
        return {
            "status": "unavailable",
            "reason": (
                f"Estimated arrival ({arrival_utc.isoformat()[:16]} UTC, "
                f"~{days_ahead} days from now) is beyond the available "
                f"{FORECAST_DAYS}-day forecast window "
                f"(ends {forecast_times[-1].isoformat()[:16]} UTC). "
                "Open-Meteo provides up to 16-day forecasts; this trip "
                "departs further ahead than the configured window."
            ),
            "arrival_utc": arrival_utc.isoformat(),
            "forecast_window_start": forecast_times[0].isoformat(),
            "forecast_window_end": forecast_times[-1].isoformat(),
        }

    index, difference_minutes = _nearest_index(forecast_times, arrival_utc)

    weather_values = {
        "wind_speed_mph": _value(hourly, "wind_speed_10m", index),
        "precipitation_inches": _value(hourly, "precipitation", index),
        "rain_inches": _value(hourly, "rain", index),
        "snowfall_inches": _value(hourly, "snowfall", index),
    }

    forecast_time = forecast_times[index]

    result = {
        "status": "ok",
        "forecast_time": forecast_time.isoformat(),
        "arrival_utc": arrival_utc.isoformat(),
        "minutes_from_arrival": round(difference_minutes, 2),
        "forecast_hour_offset": index,
        **weather_values,
    }

    if not _has_required_values(weather_values):
        result["status"] = "missing_data"
        result["reason"] = (
            "Forecast values were missing for the nearest available hour."
        )

    return result


def _has_required_values(weather_values):
    # The risk engine classifies wind, rain and snowfall together, so all
    # three are required for a checkpoint snapshot. Precipitation totals are
    # informational and may be absent.
    return all(
        weather_values[key] is not None
        for key in ("wind_speed_mph", "rain_inches", "snowfall_inches")
    )


def _window_slack():
    return timedelta(minutes=ARRIVAL_MATCH_TOLERANCE_MINUTES)


def forecast_window(forecast):
    """Return the UTC window covered by a forecast, if any."""

    if forecast is None:
        return None

    times = forecast.get("hourly", {}).get("time") or []
    if not times:
        return None

    return {
        "start_utc": datetime.fromisoformat(times[0])
        .replace(tzinfo=timezone.utc)
        .isoformat(),
        "end_utc": datetime.fromisoformat(times[-1])
        .replace(tzinfo=timezone.utc)
        .isoformat(),
        "hours": len(times),
        "days": FORECAST_DAYS,
    }


def build_hourly_risk_series(forecast, load_weight_lb, risk_calculator):
    """Build the 0-48 hour per-checkpoint risk series for the heatmap.

    ``risk_calculator`` is a callable ``(weather_values, load_weight_lb)``
    returning a risk dict, injected to avoid a circular import with the
    risk service.

    Hours with any missing wind/rain/snow value are reported with status
    ``missing_data`` and carry NO risk classification: missing weather is
    never zero-filled into a Low reading.
    """

    if forecast is None:
        return []

    hourly = forecast["hourly"]
    times = hourly.get("time") or []
    series = []

    for index, _time in enumerate(times[: FORECAST_HOURS + 1]):
        weather_values = {
            "wind_speed_mph": _value(hourly, "wind_speed_10m", index),
            "rain_inches": _value(hourly, "rain", index),
            "snowfall_inches": _value(hourly, "snowfall", index),
        }

        required_missing = [
            key for key, value in weather_values.items() if value is None
        ]

        if required_missing:
            series.append(
                {
                    "hour_offset": index,
                    "status": "missing_data",
                    "missing": required_missing,
                }
            )
            continue

        risk = risk_calculator(
            {
                **weather_values,
                "precipitation_inches": _value(hourly, "precipitation", index),
            },
            load_weight_lb,
        )

        series.append(
            {
                "hour_offset": index,
                "status": "ok",
                "wind_speed_mph": weather_values["wind_speed_mph"],
                "precipitation_inches": _value(hourly, "precipitation", index),
                "rain_inches": weather_values["rain_inches"],
                "snowfall_inches": weather_values["snowfall_inches"],
                "risk": risk,
            }
        )

    return series
