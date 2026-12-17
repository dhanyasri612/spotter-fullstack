"""Checkpoint generation along real route geometry.

Checkpoints are interpolated on the actual route polyline at the requested
sampling interval, always include the origin and destination, and carry an
estimated truck arrival time derived from route progress and the departure
time.
"""

from datetime import timedelta
from math import radians, sin, cos, sqrt, atan2

EARTH_RADIUS_KM = 6371.0
MILES_TO_KM = 1.609344
KM_TO_MILES = 1 / MILES_TO_KM

ALLOWED_INTERVALS = (10, 25, 50)

# Upper bound on checkpoints per route so a 10-mile interval on a
# cross-country trip cannot produce thousands of weather lookups. When the
# cap triggers, spacing is widened uniformly (never silently skipping a
# section) and a warning is surfaced to the API response.
MAX_CHECKPOINTS = 60


def calculate_distance_km(point1, point2):
    """Haversine distance between two [lon, lat] points, in kilometers."""

    lon1, lat1 = point1
    lon2, lat2 = point2

    lat1_rad = radians(lat1)
    lat2_rad = radians(lat2)

    delta_lat = lat2_rad - lat1_rad
    delta_lon = radians(lon2 - lon1)

    a = (
        sin(delta_lat / 2) ** 2
        + cos(lat1_rad) * cos(lat2_rad) * sin(delta_lon / 2) ** 2
    )

    return 2 * EARTH_RADIUS_KM * atan2(sqrt(a), sqrt(1 - a))


def interpolate_point(point1, point2, fraction):
    """Linear interpolation between two [lon, lat] points."""

    lon = point1[0] + (point2[0] - point1[0]) * fraction
    lat = point1[1] + (point2[1] - point1[1]) * fraction
    return [lon, lat]


def _cumulative_distances_km(coordinates):
    cumulative = [0.0]
    for index in range(1, len(coordinates)):
        cumulative.append(
            cumulative[-1]
            + calculate_distance_km(
                coordinates[index - 1],
                coordinates[index],
            )
        )
    return cumulative


def _coordinate_at_distance(
    coordinates, cumulative, target_km
):
    for index in range(1, len(cumulative)):
        if cumulative[index] >= target_km:
            previous = cumulative[index - 1]
            segment_length = cumulative[index] - previous
            fraction = (
                (target_km - previous) / segment_length
                if segment_length > 0
                else 0
            )
            return interpolate_point(
                coordinates[index - 1],
                coordinates[index],
                fraction,
            )

    # Target sits at (or beyond) the end of the geometry.
    return list(coordinates[-1])


def generate_checkpoints(route, departure_time, interval_miles=25):
    """Generate checkpoints along ``route``.

    Returns ``(checkpoints, effective_interval_miles, warning)`` where
    ``warning`` is ``None`` unless checkpoint spacing had to be widened to
    respect :data:`MAX_CHECKPOINTS`.
    """

    if interval_miles not in ALLOWED_INTERVALS:
        raise ValueError("Interval must be 10, 25, or 50 miles.")

    if departure_time.tzinfo is None:
        raise ValueError("Departure time must include a timezone.")

    coordinates = (route.get("geometry") or {}).get("coordinates") or []

    if len(coordinates) < 2:
        raise ValueError("Route geometry must contain at least two coordinates.")

    total_duration_minutes = float(route["duration_minutes"])

    cumulative = _cumulative_distances_km(coordinates)
    total_geometry_km = cumulative[-1]

    if total_geometry_km <= 0:
        raise ValueError("Route distance must be greater than zero.")

    total_miles = total_geometry_km * KM_TO_MILES

    interval_km = interval_miles * MILES_TO_KM
    target_distances_km = []
    distance = interval_km
    while distance < total_geometry_km:
        target_distances_km.append(distance)
        distance += interval_km

    checkpoint_count = len(target_distances_km) + 2  # origin + interior + destination
    effective_interval_miles = float(interval_miles)
    warning = None

    if checkpoint_count > MAX_CHECKPOINTS:
        # Widen spacing uniformly across the whole route.
        effective_interval_miles = total_miles / (MAX_CHECKPOINTS - 1)
        effective_interval_km = effective_interval_miles * MILES_TO_KM
        target_distances_km = []
        index = 1
        while index < MAX_CHECKPOINTS - 1:
            target_distances_km.append(index * effective_interval_km)
            index += 1
        effective_interval_miles = round(effective_interval_miles, 2)
        warning = (
            f"Checkpoint spacing was widened from every {interval_miles} miles "
            f"to approximately every {effective_interval_miles} miles to keep "
            f"the analysis within {MAX_CHECKPOINTS} checkpoints per route."
        )

    all_distances_km = [0.0] + target_distances_km + [total_geometry_km]

    checkpoints = []

    for checkpoint_number, target_km in enumerate(all_distances_km, start=0):
        coordinate = _coordinate_at_distance(coordinates, cumulative, target_km)

        progress = target_km / total_geometry_km
        arrival_time = departure_time + timedelta(
            minutes=total_duration_minutes * progress
        )

        if checkpoint_number == 0:
            label = "Origin"
        elif checkpoint_number == len(all_distances_km) - 1:
            label = "Destination"
        else:
            label = None

        checkpoints.append(
            {
                "checkpoint_number": checkpoint_number,
                "label": label,
                "distance_from_start_miles": round(target_km * KM_TO_MILES, 2),
                "progress_fraction": round(progress, 4),
                "longitude": coordinate[0],
                "latitude": coordinate[1],
                "estimated_arrival": arrival_time.isoformat(),
            }
        )

    return checkpoints, effective_interval_miles, warning
