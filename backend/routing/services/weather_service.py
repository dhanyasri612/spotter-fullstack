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
import os
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta, timezone


import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("routing.weather_service")

WEATHER_API_URL = "https://api.open-meteo.com/v1/forecast"
VISUAL_CROSSING_API_URL = (
    "https://weather.visualcrossing.com/"
    "VisualCrossingWebServices/rest/services/timeline"
)

VISUAL_CROSSING_API_KEY = os.getenv("VISUAL_CROSSING_API_KEY")
FALLBACK_CACHE_TTL_SECONDS = 30 * 60

# Keep fallback concurrency modest to reduce provider load and request latency.
VISUAL_CROSSING_MAX_WORKERS = 5
VISUAL_CROSSING_TIMEOUT_SECONDS = 12
OPEN_METEO_TIMEOUT_SECONDS = 15
OPEN_METEO_DEFAULT_COOLDOWN_SECONDS = 15 * 60
OPEN_METEO_MAX_COOLDOWN_SECONDS = 24 * 60 * 60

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
_open_meteo_cooldown_until = 0.0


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

    global _open_meteo_cooldown_until

    # Avoid repeatedly calling Open-Meteo while it has asked us to wait.
    if time.monotonic() < _open_meteo_cooldown_until:
        raise WeatherProviderError(
            "Open-Meteo is temporarily cooling down after a rate limit."
        )

    response = requests.get(
        WEATHER_API_URL,
        params=params,
        timeout=OPEN_METEO_TIMEOUT_SECONDS,
    )

    if response.status_code == 429:
        retry_after = response.headers.get("Retry-After")
        cooldown_seconds = OPEN_METEO_DEFAULT_COOLDOWN_SECONDS

        if retry_after:
            try:
                cooldown_seconds = int(float(retry_after))
            except (TypeError, ValueError):
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    cooldown_seconds = max(
                        0,
                        int((retry_at - datetime.now(timezone.utc)).total_seconds()),
                    )
                except (TypeError, ValueError, OverflowError):
                    cooldown_seconds = OPEN_METEO_DEFAULT_COOLDOWN_SECONDS

        # Respect Retry-After, with a bounded in-process cooldown.
        cooldown_seconds = min(
            max(cooldown_seconds, OPEN_METEO_DEFAULT_COOLDOWN_SECONDS),
            OPEN_METEO_MAX_COOLDOWN_SECONDS,
        )
        _open_meteo_cooldown_until = time.monotonic() + cooldown_seconds

        logger.warning(
            "Open-Meteo rate limit. Response: %s | Retry-After: %s | "
            "cooldown_seconds: %s",
            response.text[:300],
            retry_after,
            cooldown_seconds,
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


def _fetch_visual_crossing(latitude, longitude):
    """
    Fetch a seven-day-compatible hourly forecast from Visual Crossing
    and normalize it to the existing Open-Meteo forecast structure.
    """

    if not VISUAL_CROSSING_API_KEY:
        logger.warning("Visual Crossing API key is not configured.")
        return None

    location = f"{float(latitude):.4f},{float(longitude):.4f}"

    params = {
        "key": VISUAL_CROSSING_API_KEY,
        "unitGroup": "us",
        "include": "hours",
        "elements": (
            "datetime,datetimeEpoch,windspeed,"
            "precip,preciptype,snow"
        ),
        "contentType": "json",
    }

    try:
        response = requests.get(
            f"{VISUAL_CROSSING_API_URL}/{location}",
            params=params,
            timeout=VISUAL_CROSSING_TIMEOUT_SECONDS,
        )

        response.raise_for_status()
        data = response.json()

        times = []
        wind_values = []
        precipitation_values = []
        rain_values = []
        snow_values = []

        for day in data.get("days", []):
            for hour in day.get("hours", []):
                epoch = hour.get("datetimeEpoch")

                if epoch is None:
                    continue

                # datetimeEpoch represents an absolute UTC timestamp.
                utc_time = datetime.fromtimestamp(
                    float(epoch), tz=timezone.utc
                )

                times.append(
                    utc_time.strftime("%Y-%m-%dT%H:%M")
                )

                wind = hour.get("windspeed")
                precipitation = hour.get("precip")
                snow = hour.get("snow")
                precipitation_types = hour.get("preciptype")

                if isinstance(precipitation_types, str):
                    precipitation_types = [precipitation_types]

                precipitation_types = precipitation_types or []

                wind_values.append(wind)
                precipitation_values.append(precipitation)

                # Do not interpret total precipitation as rain when
                # the provider identifies snow or leaves its type unknown.
                if precipitation == 0:
                    rain_values.append(0.0)
                    snow_values.append(0.0)
                else:
                    rain_values.append(
                        precipitation
                        if "rain" in precipitation_types
                        else None
                    )

                    snow_values.append(
                        snow
                        if snow is not None
                        else (
                            0.0
                            if "snow" not in precipitation_types
                            else None
                        )
                    )

        if not times:
            logger.warning(
                "Visual Crossing returned no hourly data for %s",
                location,
            )
            return None

        normalized = {
            "latitude": data.get("latitude", latitude),
            "longitude": data.get("longitude", longitude),
            "hourly": {
                "time": times,
                "wind_speed_10m": wind_values,
                "precipitation": precipitation_values,
                "rain": rain_values,
                "snowfall": snow_values,
            },
        }

        logger.info(
            "Visual Crossing fallback succeeded for %s",
            location,
        )

        return normalized

    except requests.RequestException as exc:
        logger.warning(
            "Visual Crossing request failed for %s: %s",
            location,
            exc,
        )
        return None

    except (ValueError, TypeError, KeyError) as exc:
        logger.warning(
            "Could not normalize Visual Crossing response for %s: %s",
            location,
            exc,
        )
        return None

def get_forecasts(points):
    """Return forecasts keyed by rounded coordinates.

    Open-Meteo is attempted first unless it is in its rate-limit cooldown.
    Missing primary forecasts are fetched from Visual Crossing concurrently
    with a conservative worker limit. Failed forecasts remain None (Unknown
    to the risk engine); they are never converted to zero-valued weather.
    """

    results = {}
    missing = []
    missing_keys = []
    now = time.monotonic()

    # Deduplicate coordinates while preserving the first occurrence.
    for latitude, longitude in points:
        key = _cache_key(latitude, longitude)
        cached = _forecast_cache.get(key)

        if cached:
            provider = cached.get("provider", "open_meteo")
            ttl = (
                FALLBACK_CACHE_TTL_SECONDS
                if provider == "visual_crossing"
                else CACHE_TTL_SECONDS
            )
            if now - cached["fetched_at"] < ttl:
                results[key] = cached["forecast"]
                continue

        if key not in missing_keys:
            results[key] = None
            missing.append((latitude, longitude))
            missing_keys.append(key)

    for start in range(0, len(missing), FORECAST_BATCH_SIZE):
        batch = missing[start : start + FORECAST_BATCH_SIZE]

        try:
            if time.monotonic() < _open_meteo_cooldown_until:
                raise WeatherProviderError(
                    "Open-Meteo is in rate-limit cooldown; using fallback."
                )

            forecasts = _fetch_batch(batch)

            # A malformed/short provider response must not silently drop
            # coordinates. Treat missing entries as unavailable from primary.
            if len(forecasts) < len(batch):
                forecasts = list(forecasts) + [None] * (
                    len(batch) - len(forecasts)
                )
            elif len(forecasts) > len(batch):
                forecasts = forecasts[: len(batch)]

        except (requests.RequestException, WeatherProviderError) as exc:
            logger.warning(
                "Open-Meteo unavailable. Trying Visual Crossing fallback: %s",
                exc,
            )
            forecasts = [None] * len(batch)

        fallback_jobs = [
            (index, latitude, longitude)
            for index, ((latitude, longitude), forecast)
            in enumerate(zip(batch, forecasts))
            if forecast is None
        ]

        fallback_results = {}
        if fallback_jobs and VISUAL_CROSSING_API_KEY:
            # Each coordinate remains an independent request, but a small
            # thread pool prevents dozens of sequential network waits.
            with ThreadPoolExecutor(
                max_workers=min(
                    VISUAL_CROSSING_MAX_WORKERS,
                    len(fallback_jobs),
                )
            ) as executor:
                future_to_job = {
                    executor.submit(
                        _fetch_visual_crossing,
                        latitude,
                        longitude,
                    ): (index, latitude, longitude)
                    for index, latitude, longitude in fallback_jobs
                }

                for future, job in future_to_job.items():
                    index, latitude, longitude = job
                    try:
                        fallback_results[index] = future.result()
                    except Exception as exc:
                        logger.warning(
                            "Visual Crossing fallback raised an error for %s: %s",
                            _cache_key(latitude, longitude),
                            exc,
                        )
                        fallback_results[index] = None

        for index, ((latitude, longitude), forecast) in enumerate(
            zip(batch, forecasts)
        ):
            key = _cache_key(latitude, longitude)
            provider = "open_meteo"

            if forecast is None:
                forecast = fallback_results.get(index)
                provider = "visual_crossing"

            if forecast is None:
                logger.warning(
                    "Both weather providers failed for checkpoint %s",
                    key,
                )
                results[key] = None
                continue

            _forecast_cache[key] = {
                "forecast": forecast,
                "fetched_at": time.monotonic(),
                "provider": provider,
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
