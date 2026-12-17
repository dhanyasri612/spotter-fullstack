"""OpenRouteService integration for truck route alternatives.

Coordinates must always be ``[longitude, latitude]``.

The ORS ``alternative_routes`` algorithm only works when the approximated
route distance is <= 100 km (HTTP 400, error code 2004). This module keeps
that algorithm for short trips and falls back to a legitimate multi-request
strategy (route preferences / avoid features) for longer journeys. Only
genuinely distinct routes are returned; duplicates are dropped and reported
as warnings so the API never fabricates alternatives.
"""

import logging
import math
from math import radians, sin, cos, sqrt, atan2

import requests
from django.conf import settings


logger = logging.getLogger("routing.route_service")

ORS_DIRECTIONS_PATH = "/v2/directions/driving-hgv/geojson"

# ORS documents this limit for the alternative_routes algorithm.
ALTERNATIVE_ROUTES_MAX_DISTANCE_M = 100_000.0

# Safety margin applied to the straight-line estimate of route length.
ROUTE_DISTANCE_ESTIMATE_FACTOR = 1.4
ALTERNATIVE_DISTANCE_SAFETY_MARGIN = 0.9

MAX_ALTERNATIVES = 3

# Duplicate detection tolerances.
DUPLICATE_DISTANCE_TOLERANCE = 0.02
DUPLICATE_DURATION_TOLERANCE = 0.05


class RouteProviderError(ValueError):
    """Raised when the routing provider cannot return usable routes."""


def _ors_directions_url():
    base = getattr(settings, "ORS_BASE_URL", None) or (
        "https://api.heigit.org/openrouteservice"
    )
    return base.rstrip("/") + ORS_DIRECTIONS_PATH


def _straight_line_distance_m(origin, destination):
    """Great-circle distance between two [lon, lat] points, in meters."""

    earth_radius_m = 6_371_000.0
    lon1, lat1 = origin
    lon2, lat2 = destination

    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    delta_lat = lat2_rad - lat1_rad
    delta_lon = math.radians(lon2 - lon1)

    a = (
        sin(delta_lat / 2) ** 2
        + cos(lat1_rad) * cos(lat2_rad) * sin(delta_lon / 2) ** 2
    )

    return 2 * earth_radius_m * atan2(sqrt(a), sqrt(1 - a))


def _validate_coordinates(origin, destination):
    for name, point in (("origin", origin), ("destination", destination)):
        if (
            not isinstance(point, (list, tuple))
            or len(point) != 2
        ):
            raise RouteProviderError(
                f"{name.capitalize()} must be a [longitude, latitude] pair."
            )
        longitude, latitude = point
        if not -180 <= longitude <= 180 or not -90 <= latitude <= 90:
            raise RouteProviderError(
                f"{name.capitalize()} coordinates are out of range."
            )


def _post_directions(payload):
    """POST a directions request and return parsed JSON features."""

    api_key = getattr(settings, "ORS_API_KEY", None)

    if not api_key:
        raise RouteProviderError(
            "Routing provider is not configured. Set the ORS_API_KEY "
            "environment variable (see backend/.env.example)."
        )

    try:
        response = requests.post(
            _ors_directions_url(),
            json=payload,
            headers={
                "Authorization": api_key,
                "Content-Type": "application/json",
            },
            timeout=30,
        )
    except requests.Timeout as exc:
        raise RouteProviderError(
            "Routing provider timed out. Please retry in a moment."
        ) from exc
    except requests.RequestException as exc:
        raise RouteProviderError(
            "Routing provider request failed. Please retry in a moment."
        ) from exc

    if response.status_code != 200:
        detail = _safe_error_detail(response)
        logger.warning(
            "ORS directions failed with HTTP %s: %s",
            response.status_code,
            detail,
        )
        if response.status_code == 429:
            raise RouteProviderError(
                "Routing provider rate limit reached. Please retry shortly."
            )
        raise RouteProviderError(
            f"Routing provider error (HTTP {response.status_code}). {detail}"
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise RouteProviderError(
            "Routing provider returned an unreadable response."
        ) from exc

    features = data.get("features") or []
    if not isinstance(features, list):
        raise RouteProviderError(
            "Routing provider returned an unexpected response shape."
        )

    return features


def _safe_error_detail(response):
    """Extract a short, secret-free error detail from a provider response."""

    try:
        body = response.json()
        error = body.get("error", body) or {}
        code = error.get("code")
        message = error.get("message") or body.get("message") or ""
    except Exception:  # noqa: BLE001 - provider error bodies are best-effort
        message = ""
        code = None

    detail = str(message).strip()[:300]
    if code is not None:
        detail = f"code {code}: {detail}" if detail else f"code {code}"
    return detail


def _is_alternative_routes_unsupported(response):
    """Detect ORS error 2004 (alternative routes over the distance limit)."""

    try:
        body = response.json()
    except Exception:  # noqa: BLE001 - best-effort classification
        return False
    return body.get("error", {}).get("code") == 2004


def _geometry_signature(geometry):
    """Stable signature of a route geometry for duplicate detection."""

    coordinates = geometry.get("coordinates") or []
    if not coordinates:
        return ()
    step = max(1, len(coordinates) // 200)
    sampled = coordinates[::step]
    return tuple(
        (round(float(lon), 4), round(float(lat), 4))
        for lon, lat in sampled
    )


def _route_from_feature(feature, strategy):
    properties = feature.get("properties") or {}
    summary = properties.get("summary") or {}
    geometry = feature.get("geometry") or {}
    coordinates = geometry.get("coordinates") or []

    if len(coordinates) < 2:
        return None

    distance_m = float(summary.get("distance") or 0)
    duration_s = float(summary.get("duration") or 0)

    if distance_m <= 0 or duration_s <= 0:
        return None

    return {
        "provider": "openrouteservice",
        "profile": "driving-hgv",
        "strategy": strategy,
        "distance_km": round(distance_m / 1000, 2),
        "distance_miles": round(distance_m / 1609.344, 2),
        "duration_minutes": round(duration_s / 60, 2),
        "geometry": geometry,
        "geometry_signature": _geometry_signature(geometry),
    }


def _routes_from_features(features, strategy):
    routes = []
    for feature in features:
        route = _route_from_feature(feature, strategy)
        if route is not None:
            routes.append(route)
    return routes


def _is_duplicate(candidate, existing_routes):
    for route in existing_routes:
        same_geometry = (
            candidate["geometry_signature"] == route["geometry_signature"]
        )
        close_summary = (
            abs(candidate["distance_km"] - route["distance_km"])
            <= route["distance_km"] * DUPLICATE_DISTANCE_TOLERANCE
            and abs(candidate["duration_minutes"] - route["duration_minutes"])
            <= route["duration_minutes"] * DUPLICATE_DURATION_TOLERANCE
        )
        if same_geometry or close_summary:
            return True
    return False


def _dedupe_routes(routes):
    """Keep only genuinely distinct routes, reporting dropped duplicates."""

    kept = []
    duplicates = 0

    for route in routes:
        if _is_duplicate(route, kept):
            duplicates += 1
            continue
        kept.append(route)

    warnings = []
    if duplicates:
        warnings.append(
            f"{duplicates} routing variant(s) returned by the provider were "
            "geometric or summary duplicates and were discarded."
        )

    return kept, warnings


def _base_payload(origin, destination, **extra):
    payload = {
        "coordinates": [list(origin), list(destination)],
        "instructions": False,
        "elevation": False,
        "preference": "recommended",
    }
    payload.update(extra)
    return payload


def _try_alternative_routes(origin, destination):
    """Use the ORS alternative_routes algorithm for short journeys."""

    payload = _base_payload(
        origin,
        destination,
        preference=None,
        alternative_routes={
            "target_count": MAX_ALTERNATIVES,
            "weight_factor": 1.6,
            "share_factor": 0.6,
        },
    )
    payload.pop("preference", None)

    api_key = getattr(settings, "ORS_API_KEY", None)
    if not api_key:
        raise RouteProviderError(
            "Routing provider is not configured. Set the ORS_API_KEY "
            "environment variable (see backend/.env.example)."
        )

    response = requests.post(
        _ors_directions_url(),
        json=payload,
        headers={
            "Authorization": api_key,
            "Content-Type": "application/json",
        },
        timeout=30,
    )

    if response.status_code != 200:
        if _is_alternative_routes_unsupported(response):
            return None
        detail = _safe_error_detail(response)
        if response.status_code == 429:
            raise RouteProviderError(
                "Routing provider rate limit reached. Please retry shortly."
            )
        raise RouteProviderError(
            f"Routing provider error (HTTP {response.status_code}). {detail}"
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise RouteProviderError(
            "Routing provider returned an unreadable response."
        ) from exc

    features = data.get("features") or []
    routes = _routes_from_features(features, "alternative_routes")

    if not routes:
        return None

    return {
        "strategy": "alternative_routes",
        "routes": routes,
        "warnings": [],
    }


# Long-distance fallback: genuine single-route requests whose routing
# options differ. Each variant produces a materially different route or
# fails; duplicates are removed later.
FALLBACK_VARIANTS = (
    ("recommended", lambda payload: None),
    (
        "shortest",
        lambda payload: payload.update({"preference": "shortest"}),
    ),
    (
        "avoid_tollways_ferries",
        lambda payload: payload.update(
            {"options": {"avoid_features": ["tollways", "ferries"]}}
        ),
    ),
    (
        "avoid_highways",
        lambda payload: payload.update(
            {"options": {"avoid_features": ["highways"]}}
        ),
    ),
)


def _fallback_variant_routes(origin, destination):
    routes = []
    warnings = []
    failed_variants = []

    for strategy, apply_variant in FALLBACK_VARIANTS:
        if len(routes) >= MAX_ALTERNATIVES:
            break

        payload = _base_payload(origin, destination)
        apply_variant(payload)

        try:
            routes.extend(
                _routes_from_features(
                    _post_directions(payload),
                    strategy,
                )
            )
        except RouteProviderError as exc:
            failed_variants.append(strategy)
            warnings.append(
                f"Routing variant '{strategy}' was unavailable ({exc})."
            )

    if not routes:
        raise RouteProviderError(
            "Routing provider returned no usable routes for this journey."
        )

    if failed_variants:
        warnings.append(
            "Some routing variants could not be generated; fewer genuine "
            "alternatives are available for this journey."
        )

    return {
        "strategy": "multi_request_variants",
        "routes": routes,
        "warnings": warnings,
    }


def get_alternative_routes(origin, destination):
    """Return up to three genuine truck route alternatives.

    Returns a dict with ``strategy``, ``routes`` and ``warnings``. Never
    returns duplicated geometry as separate alternatives.
    """

    _validate_coordinates(origin, destination)

    straight_line_m = _straight_line_distance_m(origin, destination)
    estimated_route_m = straight_line_m * ROUTE_DISTANCE_ESTIMATE_FACTOR
    alternative_eligible = (
        estimated_route_m
        <= ALTERNATIVE_ROUTES_MAX_DISTANCE_M * ALTERNATIVE_DISTANCE_SAFETY_MARGIN
    )

    result = None

    if alternative_eligible:
        try:
            result = _try_alternative_routes(origin, destination)
        except requests.RequestException as exc:
            logger.warning("Alternative-route request failed: %s", exc)
            result = None

    if result is None:
        result = _fallback_variant_routes(origin, destination)

    routes, dedupe_warnings = _dedupe_routes(result["routes"])
    result["routes"] = routes
    result["warnings"] = result.get("warnings", []) + dedupe_warnings

    if len(routes) < MAX_ALTERNATIVES:
        result["warnings"].append(
            f"Only {len(routes)} genuine distinct route alternative(s) were "
            "available from the routing provider for this journey."
        )

    for route_id, route in enumerate(routes, start=1):
        route["route_id"] = route_id
        route.pop("geometry_signature", None)

    return result
