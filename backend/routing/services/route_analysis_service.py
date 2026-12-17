"""Route analysis orchestration: routes -> checkpoints -> weather -> risk.

Correctness rules enforced here:

* Risk statistics are computed ONLY from checkpoints with valid ("ok")
  weather snapshots. Missing or unavailable weather never contributes a
  risk level, never counts as Low, and is never zero-filled.
* Weather coverage (known / total checkpoints) is calculated per route and
  drives recommendation confidence.
* Exposure miles are mutually exclusive buckets (Low / Moderate / High /
  Severe / No Travel / Unknown); every inter-checkpoint segment lands in
  exactly one bucket, so the buckets reconcile with the sampled route
  mileage. A segment whose downstream checkpoint weather is unknown lands in
  the Unknown bucket, never in Low.
* Ranking prioritizes No Travel exposure, then Severe, then High, then
  Unknown exposure miles (so a route cannot win merely because its
  unassessed checkpoints carry zero risk), then average risk score over
  valid samples, then duration.
"""

import logging
from datetime import datetime

from routing.services.checkpoint_service import generate_checkpoints
from routing.services.route_service import get_alternative_routes
from routing.services.risk_service import calculate_checkpoint_risk
from routing.services.weather_service import (
    build_hourly_risk_series,
    forecast_window,
    get_forecasts,
    get_weather_at_arrival,
)

logger = logging.getLogger("routing.analysis")

ALLOWED_INTERVALS = (10, 25, 50)

# Weather-coverage confidence bands (percentage of checkpoints with valid
# weather snapshots).
CONFIDENCE_HIGH_MIN_PCT = 80.0
CONFIDENCE_PROVISIONAL_MIN_PCT = 40.0

# Tolerance (miles) when reconciling exposure buckets against sampled miles.
RECONCILIATION_TOLERANCE_MILES = 1.0

DATA_LIMITATIONS = [
    "Weather is sampled at route checkpoints, not continuously along every "
    "mile of the route; exposure miles are estimates derived from the "
    "selected checkpoint interval.",
    "Snowfall values follow Open-Meteo hourly snowfall semantics (snow-depth "
    "increment per hour, requested in inches).",
    "Forecasts are retrieved from Open-Meteo for a 7-day window from the "
    "current time. Checkpoint arrivals beyond that window (trips departing "
    "more than ~5–6 days from now, depending on route length) are reported "
    "as Unknown rather than approximated.",
    "Unknown exposure miles are route sections whose checkpoint weather "
    "could not be assessed; they are excluded from every risk bucket and "
    "reduce the recommendation's confidence.",
    "The 0-48 hour forecast timeline on the Weather Intelligence page shows "
    "near-term hourly data. Checkpoints with arrivals beyond 48 hours use "
    "the same 7-day forecast for their arrival snapshot but do not appear "
    "in the 48-hour slider series.",
]

EXPOSURE_BUCKETS = (
    "no_travel",
    "severe",
    "high",
    "moderate",
    "low",
    "unknown",
)


def _risk_level_bucket(level):
    mapping = {
        "No Travel": "no_travel",
        "Severe": "severe",
        "High": "high",
        "Moderate": "moderate",
        "Low": "low",
    }
    return mapping.get(level, "unknown")


def _confidence_for_coverage(coverage_pct):
    if coverage_pct >= CONFIDENCE_HIGH_MIN_PCT:
        return "high"
    if coverage_pct >= CONFIDENCE_PROVISIONAL_MIN_PCT:
        return "provisional"
    return "insufficient"


def _analyze_checkpoints(route, checkpoints, forecasts, departure_time, load_weight_lb):
    analyzed_checkpoints = []
    risk_counts = {level: 0 for level in (
        "No Travel", "Severe", "High", "Moderate", "Low", "Unknown"
    )}
    exposure_miles = {bucket: 0.0 for bucket in EXPOSURE_BUCKETS}
    sampled_route_miles = checkpoints[-1]["distance_from_start_miles"] if checkpoints else 0.0
    total_risk_score = 0.0
    known_checkpoints = 0
    window = None

    for checkpoint in checkpoints:
        arrival_time = datetime.fromisoformat(checkpoint["estimated_arrival"])

        forecast = forecasts.get(
            (
                round(checkpoint["latitude"], 2),
                round(checkpoint["longitude"], 2),
            )
        )

        weather = get_weather_at_arrival(forecast, arrival_time)

        if forecast is not None and window is None:
            window = forecast_window(forecast)

        forecast_available = weather.get("status") == "ok"
        risk = None

        if forecast_available:
            risk = calculate_checkpoint_risk(weather, load_weight_lb)
            known_checkpoints += 1
            total_risk_score += risk["risk_score"]

        overall_risk = risk["overall_risk"] if risk else "Unknown"
        risk_counts[overall_risk] += 1

        segment_miles = checkpoint["distance_from_start_miles"] - (
            analyzed_checkpoints[-1]["distance_from_start_miles"]
            if analyzed_checkpoints else 0.0
        )

        # Every segment lands in exactly one mutually exclusive bucket,
        # keyed by the risk observed at the checkpoint that closes it.
        if segment_miles > 0:
            exposure_miles[_risk_level_bucket(overall_risk)] += segment_miles

        analyzed_checkpoints.append(
            {
                **checkpoint,
                "forecast_available": forecast_available,
                "weather": weather,
                "weather_reason": weather.get("reason"),
                "risk": risk,
                "overall_risk": overall_risk,
                "segment_miles": round(segment_miles, 2),
                "hourly": build_hourly_risk_series(
                    forecast, load_weight_lb, calculate_checkpoint_risk
                ),
            }
        )

    return (
        analyzed_checkpoints,
        exposure_miles,
        risk_counts,
        known_checkpoints,
        total_risk_score,
        sampled_route_miles,
        window,
    )


def analyze_route(
    route,
    departure_time,
    load_weight_lb,
    interval_miles,
    prepared_checkpoints=None,
    shared_forecasts=None,
):
    """Analyze one route using prepared checkpoints and shared weather data.

    The optional arguments allow analyze_routes() to generate checkpoints
    for all alternatives and fetch weather once, avoiding repeated provider
    requests for coordinates shared by multiple routes.
    """

    if prepared_checkpoints is None:
        checkpoints, effective_interval_miles, spacing_warning = (
            generate_checkpoints(
                route,
                departure_time,
                interval_miles=interval_miles,
            )
        )
    else:
        checkpoints, effective_interval_miles, spacing_warning = (
            prepared_checkpoints
        )

    if shared_forecasts is None:
        forecasts = get_forecasts(
            [
                (checkpoint["latitude"], checkpoint["longitude"])
                for checkpoint in checkpoints
            ]
        )
    else:
        forecasts = shared_forecasts

    (
        analyzed_checkpoints,
        exposure_miles,
        risk_counts,
        known_checkpoints,
        total_risk_score,
        sampled_route_miles,
        window,
    ) = _analyze_checkpoints(
        route,
        checkpoints,
        forecasts,
        departure_time,
        load_weight_lb,
    )

    checkpoint_count = len(analyzed_checkpoints)
    unknown_checkpoints = checkpoint_count - known_checkpoints
    coverage_pct = (
        round(known_checkpoints / checkpoint_count * 100, 1)
        if checkpoint_count else 0.0
    )
    risk_confidence = _confidence_for_coverage(coverage_pct)

    average_risk_score = (
        round(total_risk_score / known_checkpoints, 2)
        if known_checkpoints else None
    )

    # Overall risk is derived ONLY from checkpoints with valid weather.
    overall_risk = "Unknown"
    if known_checkpoints:
        for level in ("No Travel", "Severe", "High", "Moderate", "Low"):
            if risk_counts.get(level):
                overall_risk = level
                break

    exposure_total_miles = round(
        sum(exposure_miles[bucket] for bucket in EXPOSURE_BUCKETS), 2
    )
    exposure_reconciles = (
        abs(exposure_total_miles - sampled_route_miles)
        <= max(RECONCILIATION_TOLERANCE_MILES, sampled_route_miles * 0.005)
    )

    route_result = {
        "route_id": route["route_id"],
        "provider": route.get("provider"),
        "profile": route.get("profile"),
        "strategy": route.get("strategy"),
        "distance_km": route["distance_km"],
        "distance_miles": route["distance_miles"],
        "duration_minutes": route["duration_minutes"],
        "geometry": route["geometry"],
        "checkpoints": analyzed_checkpoints,
        "checkpoint_count": checkpoint_count,
        "effective_interval_miles": effective_interval_miles,
        # Weather coverage (valid snapshots only).
        "known_checkpoints": known_checkpoints,
        "unknown_checkpoints": unknown_checkpoints,
        "weather_coverage_pct": coverage_pct,
        "risk_confidence": risk_confidence,
        "coverage_sufficient": coverage_pct >= CONFIDENCE_HIGH_MIN_PCT,
        "forecast_window": window,
        "forecast_days_configured": 7,
        # Risk summary over known checkpoints only.
        "overall_risk": overall_risk,
        "has_no_travel": risk_counts.get("No Travel", 0) > 0,
        "has_severe": risk_counts.get("Severe", 0) > 0,
        "risk_counts": risk_counts,
        "average_risk_score": average_risk_score,
        # Mutually exclusive exposure buckets; unknown sections are never
        # folded into Low or any risk bucket.
        "low_miles": round(exposure_miles["low"], 2),
        "moderate_miles": round(exposure_miles["moderate"], 2),
        "high_miles": round(exposure_miles["high"], 2),
        "severe_miles": round(exposure_miles["severe"], 2),
        "no_travel_miles": round(exposure_miles["no_travel"], 2),
        "unknown_miles": round(exposure_miles["unknown"], 2),
        "exposure_total_miles": exposure_total_miles,
        "exposure_reconciles": exposure_reconciles,
        "load_warnings": [
            checkpoint["risk"]["load_warning"]
            for checkpoint in analyzed_checkpoints
            if checkpoint["risk"] and checkpoint["risk"].get("load_warning")
        ],
        "warnings": _route_warnings(
            unknown_checkpoints,
            checkpoint_count,
            coverage_pct,
            risk_confidence,
            spacing_warning,
            exposure_reconciles,
            sampled_route_miles,
            exposure_total_miles=exposure_total_miles,
        ),
    }

    return route_result


def _route_warnings(
    unknown_checkpoints,
    checkpoint_count,
    coverage_pct,
    risk_confidence,
    spacing_warning,
    exposure_reconciles,
    sampled_route_miles,
    exposure_total_miles=None,
):
    warnings = []

    if spacing_warning:
        warnings.append(spacing_warning)

    if unknown_checkpoints:
        warnings.append(
            f"{unknown_checkpoints} of {checkpoint_count} checkpoints have no "
            f"valid weather snapshot (weather coverage {coverage_pct}%). "
            "Those sections are reported as Unknown risk and are excluded "
            "from every risk bucket."
        )

    if risk_confidence == "insufficient":
        warnings.append(
            "Weather coverage is below 40%: a complete weather safety "
            "assessment cannot be established for this route."
        )
    elif risk_confidence == "provisional":
        warnings.append(
            "Weather coverage is partial: the safety assessment covers only "
            "the checkpoints with available forecasts."
        )

    if not exposure_reconciles and exposure_total_miles is not None:
        warnings.append(
            f"Exposure buckets total {exposure_total_miles} miles, which did "
            f"not reconcile with the sampled route mileage "
            f"({round(sampled_route_miles, 2)} mi) within tolerance."
        )

    return warnings


def rank_routes(routes):
    """Rank routes by the specified safety-first priority order."""

    def sort_key(route):
        average_score = route.get("average_risk_score")
        average_score = average_score if average_score is not None else 99

        return (
            route.get("no_travel_miles") or 0,
            route.get("severe_miles") or 0,
            route.get("high_miles") or 0,
            # Unassessed mileage ranks a route DOWN so incomplete weather
            # data cannot masquerade as zero risk.
            route.get("unknown_miles") or 0,
            average_score,
            route.get("duration_minutes") or 0,
        )

    ranked = sorted(routes, key=sort_key)

    for rank, route in enumerate(ranked, start=1):
        route["rank"] = rank

    return ranked


def _confidence_qualifier(recommended):
    coverage = recommended.get("weather_coverage_pct") or 0
    known = recommended.get("known_checkpoints") or 0
    unknown = recommended.get("unknown_checkpoints") or 0
    confidence = recommended.get("risk_confidence") or _confidence_for_coverage(
        coverage
    )

    if confidence == "insufficient":
        return (
            f"Insufficient weather coverage ({coverage}%): weather data is "
            "unavailable for most route sections. A complete weather safety "
            "assessment cannot be established; treat this ranking as "
            "provisional only."
        )
    if confidence == "provisional":
        return (
            f"Provisional recommendation — weather data is unavailable for "
            f"some route sections ({unknown} of "
            f"{known + unknown} checkpoints, {coverage}% coverage). "
            "Complete weather safety cannot be established."
        )
    return (
        f"High-confidence recommendation: weather coverage is {coverage}% "
        f"({known} of {known + unknown} checkpoints)."
    )


def build_recommendation_explanation(routes, recommended):
    """Human-readable explanation of why a route is recommended."""

    if recommended is None:
        return "No routes were available to rank."

    known = recommended.get("known_checkpoints") or 0
    unknown = recommended.get("unknown_checkpoints") or 0
    coverage = recommended.get("weather_coverage_pct") or 0
    severe = recommended.get("severe_miles") or 0
    no_travel = recommended.get("no_travel_miles") or 0
    high = recommended.get("high_miles") or 0
    average_score = recommended.get("average_risk_score")
    duration = recommended.get("duration_minutes")
    distance = recommended.get("distance_miles")

    reasons = []

    if no_travel == 0 and severe == 0:
        reasons.append("no Severe or No Travel exposure miles")
    elif no_travel == 0:
        reasons.append(
            f"the fewest Severe exposure miles ({severe} mi) and no No "
            "Travel exposure"
        )
    else:
        reasons.append(
            f"the lowest No Travel exposure among the alternatives "
            f"({no_travel} mi No Travel, {severe} mi Severe)"
        )

    reasons.append(
        f"{high} miles of High-risk exposure" if high
        else "no High-risk exposure miles"
    )

    reasons.append(
        f"an average checkpoint risk score of {average_score} over {known} "
        "valid weather samples"
        if average_score is not None
        else "no valid weather samples to average"
    )

    if duration is not None and distance is not None:
        reasons.append(
            f"an estimated travel time of {round(duration)} minutes over "
            f"{distance} miles"
        )

    reasons.append(
        f"weather coverage of {coverage}% ({known} known / {unknown} unknown "
        "checkpoints)"
    )

    explanation = (
        f"Route {recommended.get('route_id')} ranks first because it has "
        + "; ".join(reasons)
        + ". "
        + _confidence_qualifier(recommended)
    )

    if recommended.get("has_no_travel"):
        explanation += (
            " WARNING: this route contains No Travel checkpoint conditions. "
            "It is the least unsafe option, not a safe option; delaying "
            "departure should be considered."
        )

    return explanation


def analyze_routes(
    origin,
    destination,
    departure_time,
    load_weight_lb,
    interval_miles=25,
):
    """Analyze and rank alternative truck routes."""

    if departure_time.tzinfo is None:
        raise ValueError("Departure time must include a timezone.")

    if load_weight_lb is None or load_weight_lb < 0:
        raise ValueError("Load weight cannot be negative.")

    if interval_miles not in ALLOWED_INTERVALS:
        raise ValueError("Interval must be 10, 25, or 50 miles.")

    routing_result = get_alternative_routes(origin, destination)

    # Generate checkpoints for every alternative route first.
    prepared_routes = []
    all_checkpoints = []

    for route in routing_result["routes"]:
        checkpoints, effective_interval_miles, spacing_warning = (
            generate_checkpoints(
                route,
                departure_time,
                interval_miles=interval_miles,
            )
        )

        prepared_checkpoints = (
            checkpoints,
            effective_interval_miles,
            spacing_warning,
        )
        prepared_routes.append((route, prepared_checkpoints))
        all_checkpoints.extend(checkpoints)

    # Fetch weather once for all alternatives. get_forecasts() normalizes
    # coordinates to its cache keys, so shared checkpoints are reused.
    shared_forecasts = get_forecasts(
        [
            (checkpoint["latitude"], checkpoint["longitude"])
            for checkpoint in all_checkpoints
        ]
    )

    # Analyze each route using the same forecast dictionary.
    analyzed_routes = [
        analyze_route(
            route,
            departure_time,
            load_weight_lb,
            interval_miles,
            prepared_checkpoints=prepared_checkpoints,
            shared_forecasts=shared_forecasts,
        )
        for route, prepared_checkpoints in prepared_routes
    ]

    analyzed_routes = rank_routes(analyzed_routes)

    recommended = analyzed_routes[0] if analyzed_routes else None

    warnings = list(routing_result.get("warnings", []))
    for route in analyzed_routes:
        warnings.extend(route.pop("warnings", []))

    load_warning_count = sum(
        len(
            [
                checkpoint
                for checkpoint in route["checkpoints"]
                if checkpoint["risk"] and checkpoint["risk"].get("load_warning")
            ]
        )
        for route in analyzed_routes
    )
    if load_warning_count:
        warnings.append(
            f"{load_warning_count} checkpoint(s) triggered load-dependent "
            "wind restrictions for the configured load weight."
        )

    no_travel_routes = [
        route["route_id"] for route in analyzed_routes if route["has_no_travel"]
    ]
    if no_travel_routes:
        warnings.append(
            "No Travel conditions were detected on route(s) "
            + ", ".join(f"#{route_id}" for route_id in no_travel_routes)
            + ". No route containing No Travel conditions is presented as "
            "safe; review the safety panel before dispatch."
        )

    # Coverage differences between the recommended route and alternatives
    # must be surfaced explicitly in the ranking communication.
    if recommended is not None and len(analyzed_routes) > 1:
        recommended_coverage = recommended.get("weather_coverage_pct") or 0
        for other in analyzed_routes[1:]:
            other_coverage = other.get("weather_coverage_pct") or 0
            if other_coverage - recommended_coverage >= 20:
                warnings.append(
                    f"Route {recommended['route_id']} is recommended although "
                    f"route {other['route_id']} has higher weather coverage "
                    f"({other_coverage}% vs {recommended_coverage}%); the "
                    "unassessed sections of the recommended route are "
                    "reported as Unknown exposure."
                )
                break

    request_echo = {
        "origin": list(origin),
        "destination": list(destination),
        "departure_time": departure_time.isoformat(),
        "load_weight_lb": load_weight_lb,
        "interval_miles": interval_miles,
    }

    return {
        "request": request_echo,
        "routing": {
            "provider": routing_result.get("provider", "openrouteservice"),
            "profile": routing_result.get("profile", "driving-hgv"),
            "strategy": routing_result["strategy"],
            "requested_alternatives": 3,
        },
        "routes": analyzed_routes,
        "recommended_route_id": (
            recommended["route_id"] if recommended else None
        ),
        "recommendation_explanation": build_recommendation_explanation(
            analyzed_routes, recommended
        ),
        "recommendation_confidence": (
            recommended.get("risk_confidence") if recommended else "insufficient"
        ),
        "warnings": warnings,
        "data_limitations": DATA_LIMITATIONS,
    }
