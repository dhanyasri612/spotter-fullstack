"""Load-aware weather risk classification.

Thresholds (fixed by specification):

Wind speed (mph):
    < 25            -> Low
    25 to < 35      -> Moderate
    35 to < 45      -> High
    45 to < 55      -> Severe
    >= 55           -> No Travel

Load-dependent wind rules (applied on top of the wind bands):
    >= 55 mph                              -> No Travel for every load
    45-54 mph and load > 30,000 lb          -> No Travel
    35-44 mph and load > 40,000 lb          -> Severe

Rain (inches per hour):
    < 0.10                 -> Low
    0.10 to 0.25 (incl.)   -> Moderate
    > 0.25 to 0.50 (incl.) -> High
    > 0.50 to 1.00 (incl.) -> Severe
    > 1.00                 -> No Travel

Snowfall (inches per hour):
    < 0.5                  -> Low
    0.5 to 1.0 (incl.)     -> Moderate
    > 1.0 to 2.0 (incl.)   -> High
    > 2.0 to 3.0 (incl.)   -> Severe
    > 3.0                  -> No Travel

Boundary conventions follow the specification text literally: band
lower bounds are inclusive where the spec writes "0.10-0.25" style ranges
(e.g. rain of exactly 0.25 in/hr is Moderate, exactly 0.50 is High, snow of
exactly 1.0 in/hr is Moderate, exactly 2.0 is High, exactly 3.0 is Severe).
"""

RISK_LEVELS = {
    "Low": 0,
    "Moderate": 1,
    "High": 2,
    "Severe": 3,
    "No Travel": 4,
}

NO_TRAVEL_LOAD_THRESHOLD_LB = 30_000
SEVERE_LOAD_THRESHOLD_LB = 40_000


def classify_wind(wind_speed_mph, load_weight_lb):
    """Classify wind risk, including load-dependent restrictions."""

    if wind_speed_mph is None:
        raise ValueError("Wind speed is required.")

    if load_weight_lb is None or load_weight_lb < 0:
        raise ValueError("Load weight cannot be negative.")

    wind_speed_mph = float(wind_speed_mph)
    load_weight_lb = float(load_weight_lb)

    if wind_speed_mph >= 55:
        return "No Travel"

    if wind_speed_mph >= 45:
        if load_weight_lb > NO_TRAVEL_LOAD_THRESHOLD_LB:
            return "No Travel"
        return "Severe"

    if wind_speed_mph >= 35:
        if load_weight_lb > SEVERE_LOAD_THRESHOLD_LB:
            return "Severe"
        return "High"

    if wind_speed_mph >= 25:
        return "Moderate"

    return "Low"


def classify_rain(rain_inches):
    """Classify hourly rainfall risk, in inches per hour."""

    if rain_inches is None:
        raise ValueError("Rainfall is required.")

    rain_inches = float(rain_inches)

    if rain_inches > 1.00:
        return "No Travel"
    if rain_inches > 0.50:
        return "Severe"
    if rain_inches > 0.25:
        return "High"
    if rain_inches >= 0.10:
        return "Moderate"
    return "Low"


def classify_snow(snowfall_inches):
    """Classify hourly snowfall risk, in inches per hour."""

    if snowfall_inches is None:
        raise ValueError("Snowfall is required.")

    snowfall_inches = float(snowfall_inches)

    if snowfall_inches > 3.00:
        return "No Travel"
    if snowfall_inches > 2.00:
        return "Severe"
    if snowfall_inches > 1.00:
        return "High"
    if snowfall_inches >= 0.50:
        return "Moderate"
    return "Low"


def calculate_checkpoint_risk(weather, load_weight_lb):
    """Overall checkpoint risk is the highest factor after load rules."""

    wind_risk = classify_wind(weather["wind_speed_mph"], load_weight_lb)
    rain_risk = classify_rain(weather["rain_inches"])
    snow_risk = classify_snow(weather["snowfall_inches"])

    risks = {
        "wind": wind_risk,
        "rain": rain_risk,
        "snow": snow_risk,
    }

    overall_risk = max(risks.values(), key=lambda risk: RISK_LEVELS[risk])

    return {
        "wind_risk": wind_risk,
        "rain_risk": rain_risk,
        "snow_risk": snow_risk,
        "overall_risk": overall_risk,
        "risk_score": RISK_LEVELS[overall_risk],
        "load_warning": _load_warning(wind_risk, load_weight_lb),
    }


def _load_warning(wind_risk, load_weight_lb):
    if wind_risk == "No Travel" and float(load_weight_lb) > NO_TRAVEL_LOAD_THRESHOLD_LB:
        return (
            f"Wind advisory with load of {int(load_weight_lb)} lb: "
            "no travel recommended for heavily loaded trucks."
        )
    if (
        wind_risk == "Severe"
        and float(load_weight_lb) > SEVERE_LOAD_THRESHOLD_LB
    ):
        return (
            f"Wind advisory with load of {int(load_weight_lb)} lb: "
            "risk escalated to Severe for heavily loaded trucks."
        )
    return None
