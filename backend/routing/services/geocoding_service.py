"""Open-Meteo geocoding integration.

The Open-Meteo geocoding API accepts a free-form ``name`` parameter. It does
NOT understand aliases such as "USA" or "UK" — these must be normalised to
their full country names ("United States", "United Kingdom") before the query
is sent, otherwise the API returns an empty result set.

Additionally, if the full query returns no results (e.g. "Seattle, USA" after
alias expansion → "Seattle, United States") but the city name alone does, we
fall back to a bare city-name query so the user still gets suggestions.
"""

import logging
import re

import requests

logger = logging.getLogger("routing.geocoding")

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"

# Country-name aliases that Open-Meteo does not recognise. Keys are
# case-insensitive; values are the forms the API does accept.
_COUNTRY_ALIASES = {
    "usa":            "United States",
    "us":             "United States",
    "u.s.a.":         "United States",
    "u.s.":           "United States",
    "america":        "United States",
    "uk":             "United Kingdom",
    "u.k.":           "United Kingdom",
    "great britain":  "Great Britain",
    "uae":            "United Arab Emirates",
    "u.a.e.":         "United Arab Emirates",
    "ussr":           "Russia",
}


def _normalise_query(raw: str) -> str:
    """Replace trailing country aliases with their canonical names."""

    stripped = raw.strip()
    if "," not in stripped:
        return stripped

    # Only replace the last comma-separated token (the country portion)
    head, _, tail = stripped.rpartition(",")
    tail_clean = tail.strip()
    replacement = _COUNTRY_ALIASES.get(tail_clean.lower())
    if replacement:
        return f"{head.strip()}, {replacement}"
    return stripped


def _extract_city(query: str) -> str | None:
    """Return the city-only portion of a 'city, country' string."""
    if "," in query:
        return query.split(",", 1)[0].strip()
    return None


def _fetch(name: str, count: int = 5) -> list:
    """Single request to the geocoding endpoint; returns raw result dicts."""

    try:
        response = requests.get(
            GEOCODING_URL,
            params={
                "name": name.strip(),
                "count": count,
                "language": "en",
                "format": "json",
            },
            timeout=15,
        )
    except requests.Timeout as exc:
        raise GeocodingProviderError(
            "Location search timed out. Please retry."
        ) from exc
    except requests.RequestException as exc:
        raise GeocodingProviderError(
            "Location search is temporarily unavailable."
        ) from exc

    if response.status_code == 429:
        raise GeocodingProviderError(
            "Location search rate limit reached. Please retry shortly."
        )
    if response.status_code != 200:
        raise GeocodingProviderError(
            f"Location search failed (HTTP {response.status_code})."
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise GeocodingProviderError(
            "Location search returned an unreadable response."
        ) from exc

    return data.get("results") or []


def _build_matches(items: list) -> list:
    matches = []
    for item in items:
        latitude  = item.get("latitude")
        longitude = item.get("longitude")
        if latitude is None or longitude is None:
            continue
        matches.append(
            {
                "name":         item.get("name"),
                "latitude":     latitude,
                "longitude":    longitude,
                "admin1":       item.get("admin1", ""),
                "country":      item.get("country", ""),
                "country_code": item.get("country_code", ""),
            }
        )
    return matches


class GeocodingProviderError(ValueError):
    """Raised when the geocoding provider fails."""


def geocode_location(location: str) -> list:
    """Search locations by name, returning display-ready matches.

    Strategy:
    1. Normalise country aliases in the query.
    2. Send the normalised query.
    3. If the result is empty and the query contains a city portion, retry
       with the city name only (the user may have typed a valid city with a
       country suffix the API doesn't understand).
    """

    if not location or not location.strip():
        raise ValueError("Location cannot be empty.")

    normalised = _normalise_query(location)

    # Primary attempt
    items = _fetch(normalised)

    # Fallback: bare city name when the full query failed
    if not items and normalised != location.strip():
        city_only = _extract_city(normalised)
        if city_only:
            logger.info(
                "Geocoding '%s' returned no results; retrying with city only: '%s'",
                normalised,
                city_only,
            )
            items = _fetch(city_only)

    # Second fallback: city portion of the original (unnormalised) query
    if not items:
        city_only = _extract_city(location.strip())
        if city_only and city_only != normalised:
            logger.info(
                "Geocoding '%s' still empty; retrying with bare city: '%s'",
                location,
                city_only,
            )
            items = _fetch(city_only)

    return _build_matches(items)
