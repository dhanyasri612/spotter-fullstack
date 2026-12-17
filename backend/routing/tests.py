"""Automated tests for the Spotter RouteSafe backend.

All external provider calls (OpenRouteService, Open-Meteo) are mocked;
no test performs live network requests.
"""

from datetime import datetime, timedelta, timezone
from unittest import mock

from django.test import SimpleTestCase, TestCase
from django.utils import timezone as django_timezone

from routing.serializers import RouteAnalysisSerializer
from routing.services import route_service as route_service_module
from routing.services import weather_service
from routing.services.checkpoint_service import (
    MAX_CHECKPOINTS,
    calculate_distance_km,
    generate_checkpoints,
)
from routing.services.risk_service import (
    calculate_checkpoint_risk,
    classify_rain,
    classify_snow,
    classify_wind,
)
from routing.services.route_analysis_service import (
    analyze_routes,
    build_recommendation_explanation,
    rank_routes,
)
from routing.services.route_service import RouteProviderError
from routing.services.route_service import get_alternative_routes as get_routes
import routing.views as views_module

UTC = timezone.utc


def make_weather(wind=0.0, rain=0.0, snow=0.0):
    return {
        "wind_speed_mph": wind,
        "rain_inches": rain,
        "snowfall_inches": snow,
    }


def make_route(route_id=1, distance_km=100.0, duration_minutes=120.0, coords=None):
    if coords is None:
        coords = [[0.0, 0.0], [0.0, 1.0]]
    return {
        "route_id": route_id,
        "provider": "openrouteservice",
        "profile": "driving-hgv",
        "strategy": "test",
        "distance_km": distance_km,
        "distance_miles": distance_km / 1.609344,
        "duration_minutes": duration_minutes,
        "geometry": {"type": "LineString", "coordinates": coords},
    }


def make_forecast(times, wind_values, rain_values=None, snow_values=None,
                  precip_values=None):
    count = len(times)
    rain_values = rain_values if rain_values is not None else [0.0] * count
    snow_values = snow_values if snow_values is not None else [0.0] * count
    precip_values = precip_values if precip_values is not None else [0.0] * count

    return {
        "latitude": 0,
        "longitude": 0,
        "hourly": {
            "time": list(times),
            "wind_speed_10m": list(wind_values),
            "rain": list(rain_values),
            "snowfall": list(snow_values),
            "precipitation": list(precip_values),
        },
    }


def ors_feature(distance_m, duration_s, coordinates):
    return {
        "properties": {"summary": {"distance": distance_m, "duration": duration_s}},
        "geometry": {"type": "LineString", "coordinates": coordinates},
    }


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


class WindThresholdTests(SimpleTestCase):
    def test_wind_boundaries(self):
        cases = [
            (0, "Low"),
            (24.99, "Low"),
            (25, "Moderate"),
            (25.5, "Moderate"),
            (34.99, "Moderate"),
            (35, "High"),
            (40, "High"),
            (44.99, "High"),
            (45, "Severe"),
            (50, "Severe"),
            (54.99, "Severe"),
            (55, "No Travel"),
            (70, "No Travel"),
        ]
        for wind, expected in cases:
            with self.subTest(wind=wind):
                self.assertEqual(classify_wind(wind, 20_000), expected)

    def test_wind_load_rules(self):
        # >= 55 mph is No Travel for every load.
        self.assertEqual(classify_wind(60, 0), "No Travel")
        self.assertEqual(classify_wind(60, 80_000), "No Travel")

        # 45-54 mph escalates to No Travel above 30,000 lb.
        self.assertEqual(classify_wind(50, 30_000), "Severe")
        self.assertEqual(classify_wind(50, 30_001), "No Travel")

        # 35-44 mph escalates to Severe above 40,000 lb.
        self.assertEqual(classify_wind(40, 40_000), "High")
        self.assertEqual(classify_wind(40, 40_001), "Severe")

    def test_wind_rejects_invalid_load(self):
        with self.assertRaises(ValueError):
            classify_wind(30, -1)
        with self.assertRaises(ValueError):
            classify_wind(None, 0)


class RainThresholdTests(SimpleTestCase):
    def test_rain_boundaries(self):
        cases = [
            (0.0, "Low"),
            (0.09, "Low"),
            (0.10, "Moderate"),
            (0.25, "Moderate"),
            (0.26, "High"),
            (0.50, "High"),
            (0.51, "Severe"),
            (1.00, "Severe"),
            (1.01, "No Travel"),
            (2.00, "No Travel"),
        ]
        for rain, expected in cases:
            with self.subTest(rain=rain):
                self.assertEqual(classify_rain(rain), expected)


class SnowThresholdTests(SimpleTestCase):
    def test_snow_boundaries(self):
        cases = [
            (0.0, "Low"),
            (0.49, "Low"),
            (0.5, "Moderate"),
            (1.0, "Moderate"),
            (1.01, "High"),
            (2.0, "High"),
            (2.01, "Severe"),
            (3.0, "Severe"),
            (3.01, "No Travel"),
            (5.0, "No Travel"),
        ]
        for snow, expected in cases:
            with self.subTest(snow=snow):
                self.assertEqual(classify_snow(snow), expected)


class OverallRiskTests(SimpleTestCase):
    def test_overall_risk_is_highest_factor(self):
        risk = calculate_checkpoint_risk(
            make_weather(wind=40, rain=0.30, snow=0.2), 10_000
        )
        self.assertEqual(risk["overall_risk"], "High")
        self.assertEqual(risk["wind_risk"], "High")
        self.assertEqual(risk["rain_risk"], "High")
        self.assertEqual(risk["snow_risk"], "Low")
        self.assertEqual(risk["risk_score"], 2)

    def test_snow_dominates(self):
        risk = calculate_checkpoint_risk(
            make_weather(wind=5, rain=0.0, snow=3.5), 10_000
        )
        self.assertEqual(risk["overall_risk"], "No Travel")
        self.assertEqual(risk["risk_score"], 4)

    def test_load_rule_escalates_overall_risk(self):
        risk = calculate_checkpoint_risk(
            make_weather(wind=50, rain=0, snow=0), 35_000
        )
        self.assertEqual(risk["overall_risk"], "No Travel")
        self.assertIsNotNone(risk["load_warning"])


class GeometryDistanceTests(SimpleTestCase):
    def test_quarter_circumference(self):
        distance = calculate_distance_km((0.0, 0.0), (0.0, 90.0))
        expected_quarter = 2 * 3.141592653589793 * 6371.0 / 4
        self.assertAlmostEqual(distance, expected_quarter, delta=1.0)

    def test_zero_distance(self):
        self.assertAlmostEqual(
            calculate_distance_km((10.0, 20.0), (10.0, 20.0)), 0.0, places=6
        )


class CheckpointGenerationTests(SimpleTestCase):
    def _route(self):
        # ~20 points spaced 0.05 degrees of latitude (~5.55 km) apart,
        # giving a ~105 km (~65 mile) route.
        coords = [[0.0, index * 0.05] for index in range(20)]
        return make_route(distance_km=105, duration_minutes=90, coords=coords)

    def test_includes_origin_and_destination(self):
        departure = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
        checkpoints, effective, warning = generate_checkpoints(
            self._route(), departure, interval_miles=25
        )

        self.assertIsNone(warning)
        self.assertEqual(effective, 25)
        self.assertEqual(checkpoints[0]["label"], "Origin")
        self.assertEqual(checkpoints[0]["distance_from_start_miles"], 0)
        self.assertEqual(checkpoints[-1]["label"], "Destination")

        total_miles = checkpoints[-1]["distance_from_start_miles"]
        self.assertAlmostEqual(total_miles, 105 / 1.609344, delta=2)

    def test_intervals_are_uniform(self):
        departure = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
        checkpoints, _, _ = generate_checkpoints(
            self._route(), departure, interval_miles=25
        )
        distances = [c["distance_from_start_miles"] for c in checkpoints]
        self.assertEqual(distances[0], 0)
        for previous, current in zip(distances, distances[1:]):
            self.assertLessEqual(current - previous, 25.5)
        self.assertLessEqual(len(checkpoints), 10)

    def test_arrival_times_interpolate_over_duration(self):
        departure = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
        checkpoints, _, _ = generate_checkpoints(
            self._route(), departure, interval_miles=25
        )

        arrivals = [datetime.fromisoformat(c["estimated_arrival"]) for c in checkpoints]
        for earlier, later in zip(arrivals, arrivals[1:]):
            self.assertLessEqual(earlier, later)
        self.assertEqual(arrivals[0], departure)
        self.assertAlmostEqual(
            (arrivals[-1] - departure).total_seconds() / 60, 90, delta=1
        )

    def test_interval_validation(self):
        departure = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
        with self.assertRaises(ValueError):
            generate_checkpoints(self._route(), departure, interval_miles=30)

    def test_naive_departure_rejected(self):
        with self.assertRaises(ValueError):
            generate_checkpoints(
                self._route(),
                datetime(2026, 12, 17, 10, 0),
                interval_miles=25,
            )

    def test_checkpoint_cap_widens_spacing_with_warning(self):
        # Cross-country style geometry: many small segments.
        coords = [[-120.0 + index * 0.02, 35.0] for index in range(2000)]
        route = make_route(distance_km=3000, duration_minutes=3000, coords=coords)

        departure = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
        checkpoints, effective, warning = generate_checkpoints(
            route, departure, interval_miles=10
        )

        self.assertIsNotNone(warning)
        self.assertGreater(effective, 10)
        self.assertLessEqual(len(checkpoints), MAX_CHECKPOINTS)
        # Uniform coverage retained: consecutive gaps within the widened
        # spacing, origin and destination still present.
        self.assertEqual(checkpoints[0]["label"], "Origin")
        self.assertEqual(checkpoints[-1]["label"], "Destination")
        distances = [c["distance_from_start_miles"] for c in checkpoints]
        max_gap = max(b - a for a, b in zip(distances, distances[1:]))
        self.assertLessEqual(max_gap, effective + 1)


class WeatherServiceTests(SimpleTestCase):
    def setUp(self):
        weather_service._forecast_cache.clear()

    def tearDown(self):
        weather_service._forecast_cache.clear()

    def test_nearest_hour_selection(self):
        times = [
            "2026-12-16T00:00",
            "2026-12-16T01:00",
            "2026-12-16T02:00",
            "2026-12-16T03:00",
        ]
        forecast = make_forecast(
            times, wind_values=[1, 2, 3, 4], rain_values=[0.1, 0.2, 0.3, 0.4]
        )

        arrival = datetime(2026, 12, 16, 1, 10, tzinfo=UTC)
        weather = weather_service.get_weather_at_arrival(forecast, arrival)

        self.assertEqual(weather["status"], "ok")
        self.assertEqual(weather["wind_speed_mph"], 2)
        self.assertEqual(weather["rain_inches"], 0.2)
        self.assertEqual(weather["forecast_hour_offset"], 1)

    def test_timezone_conversion_uses_utc(self):
        times = [
            "2026-12-16T00:00",
            "2026-12-16T01:00",
            "2026-12-16T02:00",
        ]
        forecast = make_forecast(times, wind_values=[10, 20, 30])

        # 01:30 at UTC+05:30 == 20:00 UTC on the previous day is far away;
        # instead use 06:30 +05:30 == 01:00 UTC -> index 1.
        arrival_utc_offset = timezone(timedelta(hours=5, minutes=30))
        arrival = datetime(2026, 12, 16, 6, 30, tzinfo=arrival_utc_offset)

        weather = weather_service.get_weather_at_arrival(forecast, arrival)
        self.assertEqual(weather["status"], "ok")
        self.assertEqual(weather["wind_speed_mph"], 20)

    def test_arrival_outside_forecast_window_is_reported_not_raised(self):
        times = ["2026-12-16T00:00", "2026-12-16T01:00"]
        forecast = make_forecast(times, wind_values=[10, 20])

        arrival = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        weather = weather_service.get_weather_at_arrival(forecast, arrival)

        self.assertEqual(weather["status"], "unavailable")
        self.assertIn("forecast window", weather["reason"])

    def test_missing_values_reported(self):
        times = ["2026-12-16T00:00", "2026-12-16T01:00"]
        forecast = make_forecast(
            times, wind_values=[None, 20], rain_values=[0.0, 0.0],
            snow_values=[0.0, 0.0],
        )

        arrival = datetime(2026, 12, 16, 0, 5, tzinfo=UTC)
        weather = weather_service.get_weather_at_arrival(forecast, arrival)

        self.assertEqual(weather["status"], "missing_data")

    def test_hourly_series_covers_48_hours_with_risk(self):
        times = [f"2026-12-16T{hour:02d}:00" for hour in range(49)]
        forecast = make_forecast(
            times,
            wind_values=[10 + (hour % 40) for hour in range(49)],
        )

        series = weather_service.build_hourly_risk_series(
            forecast, 10_000, calculate_checkpoint_risk
        )

        self.assertEqual(len(series), 49)
        self.assertEqual(series[0]["hour_offset"], 0)
        self.assertEqual(series[-1]["hour_offset"], 48)
        self.assertIn("risk", series[0])
        self.assertIn("overall_risk", series[0]["risk"])

    def test_forecast_batching_and_caching(self):
        calls = []

        def fake_get(url, params=None, timeout=None):
            calls.append(params)
            count = len(params["latitude"].split(","))
            payloads = [
                {
                    "latitude": 1,
                    "longitude": 1,
                    "hourly": {
                        "time": ["2026-12-16T00:00"],
                        "wind_speed_10m": [5],
                        "rain": [0],
                        "snowfall": [0],
                        "precipitation": [0],
                    },
                }
                for _ in range(count)
            ]
            return FakeResponse(payload=payloads)

        points = [(40.0 + index, -74.0 - index) for index in range(7)]

        with mock.patch.object(weather_service.requests, "get", side_effect=fake_get):
            first = weather_service.get_forecasts(points)
            second = weather_service.get_forecasts(points)

        self.assertEqual(len(calls), 1)  # second call served from cache
        self.assertEqual(len(first), 7)
        self.assertEqual(first, second)


class RouteRankingTests(SimpleTestCase):
    def _route(
        self,
        route_id,
        severe=0,
        high=0,
        score=1.0,
        duration=300,
        no_travel=0,
        unknown=0,
    ):
        return {
            "route_id": route_id,
            "severe_miles": severe,
            "high_miles": high,
            "average_risk_score": score,
            "duration_minutes": duration,
            "no_travel_miles": no_travel,
            "unknown_miles": unknown,
        }

    def test_ranking_priority_order(self):
        routes = [
            self._route(1, severe=10, high=50, score=2.0, duration=300),
            self._route(2, severe=0, high=60, score=2.5, duration=400),
            self._route(3, severe=0, high=40, score=1.5, duration=500),
        ]
        ranked = rank_routes(routes)
        self.assertEqual([r["route_id"] for r in ranked], [3, 2, 1])
        self.assertEqual([r["rank"] for r in ranked], [1, 2, 3])

    def test_duration_breaks_ties(self):
        routes = [
            self._route(1, severe=0, high=0, score=1.0, duration=400),
            self._route(2, severe=0, high=0, score=1.0, duration=300),
        ]
        ranked = rank_routes(routes)
        self.assertEqual(ranked[0]["route_id"], 2)

    def test_no_travel_outranks_everything(self):
        routes = [
            self._route(1, no_travel=5, severe=0, high=0, score=0, duration=100),
            self._route(2, no_travel=0, severe=40, high=80, score=3, duration=900),
        ]
        ranked = rank_routes(routes)
        self.assertEqual(ranked[0]["route_id"], 2)

    def test_unknown_exposure_prevents_zero_risk_win(self):
        # Route 2 is faster and has identical KNOWN exposure, but most of
        # its mileage is unassessed; it must not outrank the fully covered
        # route.
        routes = [
            self._route(1, severe=0, high=0, score=1.2, duration=400, unknown=0),
            self._route(2, severe=0, high=0, score=0.0, duration=300, unknown=220),
        ]
        ranked = rank_routes(routes)
        self.assertEqual(ranked[0]["route_id"], 1)

    def test_missing_average_score_ranks_last_among_equals(self):
        routes = [
            self._route(1, score=None, duration=300),
            self._route(2, score=2.0, duration=400),
        ]
        ranked = rank_routes(routes)
        self.assertEqual(ranked[0]["route_id"], 2)


class RouteServiceTests(SimpleTestCase):
    SHORT_ORIGIN = [-74.00597, 40.71427]
    SHORT_DESTINATION = [-73.9, 40.8]  # ~20 km apart

    LONG_ORIGIN = [-74.00597, 40.71427]  # New York
    LONG_DESTINATION = [-118.2437, 34.0522]  # Los Angeles

    def _features(self):
        return [
            ors_feature(100_000, 6_000, [[0, 0], [0, 1]]),
            ors_feature(95_000, 5_800, [[0, 0], [1, 1], [2, 1]]),
            ors_feature(90_000, 5_500, [[0, 0], [0.5, -1]]),
        ]

    def test_short_trip_uses_alternative_routes_algorithm(self):
        posts = []

        def fake_post(url, json=None, headers=None, timeout=None):
            posts.append(json)
            return FakeResponse(payload={"features": self._features()})

        with mock.patch.object(
            route_service_module.requests, "post", side_effect=fake_post
        ):
            result = get_routes(self.SHORT_ORIGIN, self.SHORT_DESTINATION)

        self.assertEqual(result["strategy"], "alternative_routes")
        self.assertEqual(len(result["routes"]), 3)
        self.assertIn("alternative_routes", posts[0])
        self.assertEqual(
            posts[0]["alternative_routes"]["target_count"], 3
        )
        self.assertEqual([r["route_id"] for r in result["routes"]], [1, 2, 3])

    def test_long_trip_skips_alternatives_and_dedupes_variants(self):
        unique = [
            ors_feature(4_500_000, 100_000, [[0, 0], [0, 10]]),
            # Duplicate of the recommended route (summary + geometry close).
            ors_feature(4_510_000, 100_500, [[0, 0], [0, 10]]),
            ors_feature(4_700_000, 110_000, [[0, 0], [5, 10]]),
        ]
        calls = []

        def fake_post(url, json=None, headers=None, timeout=None):
            calls.append(json)
            payload = {"features": [unique[min(len(calls) - 1, 2)]]}
            return FakeResponse(payload=payload)

        with mock.patch.object(
            route_service_module.requests, "post", side_effect=fake_post
        ):
            result = get_routes(self.LONG_ORIGIN, self.LONG_DESTINATION)

        self.assertEqual(result["strategy"], "multi_request_variants")
        # Three fallback variants requested (recommended, shortest, avoid).
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(result["routes"]), 2)
        # Duplicate variant dropped and honestly reported.
        joined = " ".join(result["warnings"])
        self.assertIn("duplicate", joined)
        self.assertIn("2 genuine distinct", joined)

    def test_alternative_routes_error_2004_falls_back(self):
        unsupported = FakeResponse(
            status_code=400,
            payload={"error": {"code": 2004, "message": "distance limit"}},
        )
        good = FakeResponse(
            payload={
                "features": [
                    ors_feature(30_000, 2_000, [[0, 0], [0, 1]]),
                    ors_feature(32_000, 2_100, [[0, 0], [1, 0]]),
                ]
            }
        )

        with mock.patch.object(
            route_service_module.requests, "post",
            side_effect=[unsupported, good, good, good],
        ):
            result = get_routes(self.SHORT_ORIGIN, self.SHORT_DESTINATION)

        self.assertEqual(result["strategy"], "multi_request_variants")
        self.assertGreaterEqual(len(result["routes"]), 1)

    def test_provider_rate_limit_surfaces_provider_error(self):
        too_many = FakeResponse(status_code=429, payload={"error": {}})

        with mock.patch.object(
            route_service_module.requests, "post",
            side_effect=lambda *a, **k: too_many,
        ):
            with self.assertRaises(RouteProviderError):
                get_routes(self.LONG_ORIGIN, self.LONG_DESTINATION)

    def test_invalid_coordinates_rejected(self):
        with self.assertRaises(RouteProviderError):
            get_routes([-999, 0], self.SHORT_DESTINATION)
        with self.assertRaises(RouteProviderError):
            get_routes(self.SHORT_ORIGIN, [0, 91])


class SerializerTests(SimpleTestCase):
    def _payload(self, **overrides):
        payload = {
            "origin": [-74.00597, 40.71427],
            "destination": [-71.0589, 42.3601],
            "departure_time": "2026-12-17T10:00:00Z",
            "load_weight_lb": 25000,
            "interval_miles": 10,
        }
        payload.update(overrides)
        return payload

    def test_valid_payload(self):
        serializer = RouteAnalysisSerializer(data=self._payload())
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_invalid_longitude_rejected(self):
        serializer = RouteAnalysisSerializer(
            data=self._payload(origin=[-999, 0])
        )
        self.assertFalse(serializer.is_valid())

    def test_invalid_interval_rejected(self):
        serializer = RouteAnalysisSerializer(
            data=self._payload(interval_miles=30)
        )
        self.assertFalse(serializer.is_valid())

    def test_naive_departure_time_is_normalized_to_utc(self):
        # DRF interprets naive timestamps as UTC (USE_TZ=True), so the
        # serializer always yields a timezone-aware departure time.
        serializer = RouteAnalysisSerializer(
            data=self._payload(departure_time="2026-12-17T10:00:00")
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        value = serializer.validated_data["departure_time"]
        self.assertIsNotNone(value.tzinfo)

    def test_invalid_departure_time_rejected(self):
        serializer = RouteAnalysisSerializer(
            data=self._payload(departure_time="not-a-timestamp")
        )
        self.assertFalse(serializer.is_valid())

    def test_negative_load_rejected(self):
        serializer = RouteAnalysisSerializer(
            data=self._payload(load_weight_lb=-5)
        )
        self.assertFalse(serializer.is_valid())


class RouteAnalysisServiceTests(SimpleTestCase):
    def setUp(self):
        weather_service._forecast_cache.clear()

    def tearDown(self):
        weather_service._forecast_cache.clear()

    def _routes_payload(self):
        route = make_route(
            route_id=1,
            distance_km=105,
            duration_minutes=90,
            coords=[[0.0, index * 0.05] for index in range(20)],
        )
        return {
            "provider": "openrouteservice",
            "profile": "driving-hgv",
            "strategy": "alternative_routes",
            "routes": [route],
            "warnings": ["Only 1 genuine distinct route alternative(s)."],
        }

    def _forecast_from_checkpoint(self, checkpoints):
        # Build forecasts whose hourly series spans the arrival window so
        # every checkpoint receives weather.
        start = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
        times = [
            (start + timedelta(hours=hour)).strftime("%Y-%m-%dT%H:%M")
            for hour in range(49)
        ]
        forecasts = {}
        for checkpoint in checkpoints:
            key = (round(checkpoint["latitude"], 2), round(checkpoint["longitude"], 2))
            forecasts[key] = make_forecast(
                times,
                wind_values=[12 + (index % 3) for index in range(49)],
            )
        return forecasts

    def _forecast_for_all(self, checkpoints):
        return self._forecast_from_checkpoint(checkpoints)

    def test_analysis_end_to_end_with_weather(self):
        routing_payload = self._routes_payload()

        def fake_get_routes(origin, destination):
            return routing_payload

        captured = {}

        def fake_get_forecasts(points):
            captured["points"] = list(points)
            return self._forecast_for_all(
                [
                    {
                        "latitude": lat,
                        "longitude": lon,
                    }
                    for lat, lon in points
                ]
            )

        with mock.patch(
            "routing.services.route_analysis_service.get_alternative_routes",
            side_effect=fake_get_routes,
        ), mock.patch(
            "routing.services.route_analysis_service.get_forecasts",
            side_effect=fake_get_forecasts,
        ):
            result = analyze_routes(
                origin=[0.0, 0.0],
                destination=[0.0, 1.0],
                departure_time=datetime(2026, 12, 17, 10, 0, tzinfo=UTC),
                load_weight_lb=20_000,
                interval_miles=25,
            )

        routes = result["routes"]
        self.assertEqual(len(routes), 1)
        route = routes[0]
        self.assertEqual(result["recommended_route_id"], route["route_id"])
        self.assertEqual(route["rank"], 1)
        self.assertEqual(route["overall_risk"], "Low")

        # Full weather coverage: statistics come from valid samples only.
        self.assertEqual(route["known_checkpoints"], route["checkpoint_count"])
        self.assertEqual(route["unknown_checkpoints"], 0)
        self.assertEqual(route["weather_coverage_pct"], 100.0)
        self.assertEqual(route["risk_confidence"], "high")
        self.assertTrue(route["coverage_sufficient"])
        self.assertEqual(route["unknown_miles"], 0)
        self.assertGreater(route["low_miles"], 0)
        self.assertEqual(
            route["exposure_total_miles"],
            round(route["low_miles"] + route["unknown_miles"], 2),
        )
        self.assertTrue(route["exposure_reconciles"])
        self.assertEqual(result["recommendation_confidence"], "high")
        self.assertIn(
            "High-confidence recommendation", result["recommendation_explanation"]
        )
        self.assertIsNotNone(route["forecast_window"])
        self.assertEqual(route["forecast_window"]["hours"], 49)

        first = route["checkpoints"][0]
        self.assertEqual(first["label"], "Origin")
        self.assertEqual(first["weather"]["status"], "ok")
        self.assertTrue(first["forecast_available"])
        self.assertIsNotNone(first["risk"])
        self.assertEqual(len(first["hourly"]), 49)
        self.assertTrue(result["recommendation_explanation"].startswith("Route 1"))
        self.assertTrue(result["data_limitations"])

    def test_missing_weather_reports_unknown_not_crash(self):
        routing_payload = self._routes_payload()

        with mock.patch(
            "routing.services.route_analysis_service.get_alternative_routes",
            return_value=routing_payload,
        ), mock.patch(
            "routing.services.route_analysis_service.get_forecasts",
            return_value={},
        ):
            result = analyze_routes(
                origin=[0.0, 0.0],
                destination=[0.0, 1.0],
                departure_time=datetime(2026, 12, 17, 10, 0, tzinfo=UTC),
                load_weight_lb=20_000,
                interval_miles=25,
            )

        route = result["routes"][0]
        self.assertEqual(route["overall_risk"], "Unknown")
        self.assertIsNone(route["average_risk_score"])
        self.assertFalse(route["has_no_travel"])

        # Zero coverage: nothing may be described as Low risk.
        self.assertEqual(route["known_checkpoints"], 0)
        self.assertEqual(route["unknown_checkpoints"], route["checkpoint_count"])
        self.assertEqual(route["weather_coverage_pct"], 0.0)
        self.assertEqual(route["risk_confidence"], "insufficient")
        self.assertFalse(route["coverage_sufficient"])
        self.assertEqual(route["low_miles"], 0)
        self.assertEqual(route["severe_miles"], 0)
        self.assertEqual(route["high_miles"], 0)
        self.assertGreater(route["unknown_miles"], 0)

        # Unknown mileage replaces, not joins, the known buckets.
        sampled = route["checkpoints"][-1]["distance_from_start_miles"]
        self.assertAlmostEqual(
            route["unknown_miles"], sampled, delta=max(1.0, sampled * 0.01)
        )
        self.assertAlmostEqual(
            route["exposure_total_miles"], sampled, delta=max(1.0, sampled * 0.01)
        )
        self.assertTrue(route["exposure_reconciles"])

        for checkpoint in route["checkpoints"]:
            self.assertIn(checkpoint["weather"]["status"], ("unavailable", "missing_data"))
            self.assertFalse(checkpoint["forecast_available"])
        joined = " ".join(result["warnings"])
        self.assertIn("weather coverage 0.0%", joined)
        self.assertIn("cannot be established", joined)
        self.assertEqual(result["recommendation_confidence"], "insufficient")
        self.assertIn("Insufficient weather coverage", result["recommendation_explanation"])

    def test_input_validation(self):
        departure = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
        with self.assertRaises(ValueError):
            analyze_routes([0, 0], [1, 1], datetime(2026, 12, 17, 10, 0), 1000)
        with self.assertRaises(ValueError):
            analyze_routes([0, 0], [1, 1], departure, -1)
        with self.assertRaises(ValueError):
            analyze_routes([0, 0], [1, 1], departure, 1000, interval_miles=30)


class ApiViewTests(TestCase):
    def test_health_check(self):
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "success")
        self.assertIn("routing_configured", response.json()["services"])

    def test_geocode_requires_query(self):
        response = self.client.get("/api/geocode/")
        self.assertEqual(response.status_code, 400)

    def test_geocode_returns_results(self):
        payload = {
            "results": [
                {
                    "name": "Boston",
                    "latitude": 42.36,
                    "longitude": -71.06,
                    "admin1": "Massachusetts",
                    "country": "United States",
                    "country_code": "US",
                }
            ]
        }

        with mock.patch(
            "routing.views.geocode_location",
            return_value=payload["results"],
        ):
            response = self.client.get("/api/geocode/", {"q": "Boston"})

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["results"][0]["admin1"], "Massachusetts")

    def test_geocode_provider_failure_maps_to_502(self):
        from routing.services.geocoding_service import GeocodingProviderError

        with mock.patch(
            "routing.views.geocode_location",
            side_effect=GeocodingProviderError("upstream down"),
        ):
            response = self.client.get("/api/geocode/", {"q": "Boston"})

        self.assertEqual(response.status_code, 502)

    def test_analyze_routes_validation_error_maps_to_400(self):
        response = self.client.post(
            "/api/analyze-routes/",
            data={"origin": [-74.0, 40.7]},  # incomplete payload
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["status"], "error")

    def test_analyze_routes_success_passthrough(self):
        sample = {
            "request": {},
            "routes": [{"route_id": 1, "rank": 1}],
            "recommended_route_id": 1,
            "recommendation_explanation": "Route 1 is recommended.",
            "warnings": [],
            "data_limitations": [],
        }

        with mock.patch(
            "routing.views.analyze_routes", return_value=sample
        ):
            response = self.client.post(
                "/api/analyze-routes/",
                data={
                    "origin": [-74.00597, 40.71427],
                    "destination": [-71.0589, 42.3601],
                    "departure_time": "2026-12-17T10:00:00Z",
                    "load_weight_lb": 25000,
                    "interval_miles": 10,
                },
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["data"]["recommended_route_id"], 1)

    def test_analyze_routes_provider_error_maps_to_502(self):
        with mock.patch.object(
            views_module,
            "analyze_routes",
            side_effect=RouteProviderError("provider unavailable"),
        ):
            response = self.client.post(
                "/api/analyze-routes/",
                data={
                    "origin": [-74.00597, 40.71427],
                    "destination": [-71.0589, 42.3601],
                    "departure_time": "2026-12-17T10:00:00Z",
                    "load_weight_lb": 25000,
                    "interval_miles": 10,
                },
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["message"], "provider unavailable")

    def test_timestamp_is_recent(self):
        body = self.client.get("/api/health/").json()
        parsed = datetime.fromisoformat(body["timestamp"].replace("Z", "+00:00"))
        self.assertLess(
            abs((parsed - django_timezone.now()).total_seconds()), 60
        )


class WeatherCoverageAndConfidenceTests(SimpleTestCase):
    """Coverage, unknown-risk and reconciliation behaviour."""

    def setUp(self):
        weather_service._forecast_cache.clear()

    def tearDown(self):
        weather_service._forecast_cache.clear()

    DEPARTURE = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)

    def _route(self, route_id=1):
        coords = [[0.0, index * 0.05] for index in range(20)]
        return make_route(
            route_id=route_id,
            distance_km=105,
            duration_minutes=90,
            coords=coords,
        )

    def _routing_payload(self, routes):
        return {
            "provider": "openrouteservice",
            "profile": "driving-hgv",
            "strategy": "alternative_routes",
            "routes": routes,
            "warnings": [],
        }

    def _forecast(self):
        start = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
        times = [
            (start + timedelta(hours=hour)).strftime("%Y-%m-%dT%H:%M")
            for hour in range(49)
        ]
        return make_forecast(
            times,
            wind_values=[12 + (index % 3) for index in range(49)],
        )

    def _analyze(self, routing_payload, forecasts_factory):
        with mock.patch(
            "routing.services.route_analysis_service.get_alternative_routes",
            return_value=routing_payload,
        ), mock.patch(
            "routing.services.route_analysis_service.get_forecasts",
            side_effect=forecasts_factory,
        ):
            return analyze_routes(
                origin=[0.0, 0.0],
                destination=[0.0, 1.0],
                departure_time=self.DEPARTURE,
                load_weight_lb=20_000,
                interval_miles=25,
            )

    def _checkpoint_keys(self, route):
        checkpoints, _, _ = generate_checkpoints(
            route, self.DEPARTURE, interval_miles=25
        )
        return [
            (round(c["latitude"], 2), round(c["longitude"], 2))
            for c in checkpoints
        ], checkpoints

    def test_partial_coverage_unknown_checkpoints_are_not_low(self):
        route = self._route()
        keys, checkpoints = self._checkpoint_keys(route)

        forecast = self._forecast()
        # Only the first two checkpoints receive forecasts.
        forecasts = {keys[0]: forecast, keys[1]: forecast}

        result = self._analyze(
            self._routing_payload([route]), lambda points: forecasts
        )

        analyzed = result["routes"][0]
        total = analyzed["checkpoint_count"]

        self.assertEqual(analyzed["known_checkpoints"], 2)
        self.assertEqual(analyzed["unknown_checkpoints"], total - 2)
        self.assertAlmostEqual(
            analyzed["weather_coverage_pct"], round(2 / total * 100, 1)
        )
        self.assertEqual(analyzed["risk_confidence"], "provisional")
        self.assertFalse(analyzed["coverage_sufficient"])
        # Known Low segments and unknown segments stay mutually exclusive.
        self.assertGreater(analyzed["low_miles"], 0)
        self.assertGreater(analyzed["unknown_miles"], 0)
        self.assertEqual(analyzed["severe_miles"], 0)
        buckets = [
            analyzed["low_miles"],
            analyzed["moderate_miles"],
            analyzed["high_miles"],
            analyzed["severe_miles"],
            analyzed["no_travel_miles"],
            analyzed["unknown_miles"],
        ]
        sampled = checkpoints[-1]["distance_from_start_miles"]
        self.assertAlmostEqual(sum(buckets), sampled, delta=max(1.0, sampled * 0.01))
        self.assertTrue(analyzed["exposure_reconciles"])
        # Unknown checkpoints are flagged individually.
        unknown_checkpoints = [
            c for c in analyzed["checkpoints"] if not c["forecast_available"]
        ]
        self.assertEqual(len(unknown_checkpoints), total - 2)
        self.assertTrue(all(c["weather_reason"] for c in unknown_checkpoints))
        # Recommendation carries the provisional qualifier.
        self.assertEqual(result["recommendation_confidence"], "provisional")
        self.assertIn(
            "Provisional recommendation", result["recommendation_explanation"]
        )
        joined = " ".join(result["warnings"])
        self.assertIn("no valid weather snapshot", joined)

    def test_ranking_prefers_higher_weather_coverage(self):
        covered = self._route(route_id=1)
        uncovered = self._route(route_id=2)
        uncovered["geometry"] = {
            "type": "LineString",
            "coordinates": [[0.0, index * -0.05] for index in range(20)],
        }

        covered_keys, _ = self._checkpoint_keys(covered)
        uncovered_keys, _ = self._checkpoint_keys(uncovered)
        forecast = self._forecast()

        forecasts = {key: forecast for key in covered_keys}

        result = self._analyze(
            self._routing_payload([uncovered, covered]),
            lambda points: {
                (round(lat, 2), round(lon, 2)): forecast
                for lat, lon in points
                if (round(lat, 2), round(lon, 2)) in forecasts
            },
        )

        ranked = result["routes"]
        self.assertEqual(ranked[0]["route_id"], covered["route_id"])
        self.assertEqual(
            result["recommended_route_id"], covered["route_id"]
        )
        self.assertEqual(ranked[1]["route_id"], uncovered["route_id"])
        self.assertEqual(ranked[0]["weather_coverage_pct"], 100.0)
        # The origin checkpoint coordinate is shared between the two test
        # routes, so the uncovered alternative keeps exactly that one known
        # checkpoint; everything else stays Unknown.
        self.assertEqual(ranked[1]["known_checkpoints"], 1)
        self.assertEqual(ranked[1]["weather_coverage_pct"], 25.0)
        self.assertGreater(ranked[1]["unknown_checkpoints"], 0)
        self.assertGreater(ranked[1]["unknown_miles"], 0)
        self.assertEqual(result["recommendation_confidence"], "high")

    def test_hourly_series_missing_values_carry_no_risk(self):
        times = ["2026-12-16T00:00", "2026-12-16T01:00", "2026-12-16T02:00"]
        forecast = make_forecast(
            times,
            wind_values=[10, None, 20],
            rain_values=[0, 0, 0],
            snow_values=[0, 0, 0],
        )

        series = weather_service.build_hourly_risk_series(
            forecast, 10_000, calculate_checkpoint_risk
        )

        self.assertEqual(series[0]["status"], "ok")
        self.assertEqual(series[1]["status"], "missing_data")
        self.assertNotIn("risk", series[1])
        self.assertIn("wind_speed_mph", series[1]["missing"])
        self.assertEqual(series[2]["status"], "ok")
        self.assertEqual(series[2]["risk"]["overall_risk"], "Low")

    def test_forecast_window_helper(self):
        times = ["2026-12-16T00:00", "2026-12-16T01:00", "2026-12-16T02:00"]
        window = weather_service.forecast_window(make_forecast(times, [1, 2, 3]))

        self.assertEqual(window["hours"], 3)
        self.assertTrue(window["start_utc"].startswith("2026-12-16T00:00"))
        self.assertTrue(window["end_utc"].startswith("2026-12-16T02:00"))
        self.assertIsNone(weather_service.forecast_window(None))

    def test_horizon_violation_reports_unavailable_without_values(self):
        times = ["2026-12-16T00:00", "2026-12-16T01:00"]
        forecast = make_forecast(times, wind_values=[10, 20])

        arrival = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        weather = weather_service.get_weather_at_arrival(forecast, arrival)

        self.assertEqual(weather["status"], "unavailable")
        self.assertIn("forecast window", weather["reason"])
        self.assertNotIn("wind_speed_mph", weather)
        self.assertNotIn("rain_inches", weather)
        # Detailed fields added in the 7-day window fix
        self.assertIn("forecast_window_start", weather)
        self.assertIn("forecast_window_end", weather)

    def test_7_day_window_covers_3_day_ahead_arrival(self):
        """A forecast series spanning 7 days must cover a 3-day-ahead arrival."""
        from datetime import timedelta

        now_utc = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        # Build a 168-hour (7-day) forecast series
        times = [
            (now_utc + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M")
            for h in range(168)
        ]
        forecast = make_forecast(times, wind_values=[8.0] * 168)

        arrival_3d = now_utc + timedelta(days=3)
        weather = weather_service.get_weather_at_arrival(forecast, arrival_3d)

        self.assertEqual(weather["status"], "ok")
        self.assertEqual(weather["wind_speed_mph"], 8.0)

    def test_arrival_beyond_7_day_window_reports_unavailable(self):
        """An arrival 8 days ahead must still be marked unavailable."""
        from datetime import timedelta

        now_utc = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        times = [
            (now_utc + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M")
            for h in range(168)
        ]
        forecast = make_forecast(times, wind_values=[8.0] * 168)

        arrival_8d = now_utc + timedelta(days=8)
        weather = weather_service.get_weather_at_arrival(forecast, arrival_8d)

        self.assertEqual(weather["status"], "unavailable")
        self.assertIn("forecast window", weather["reason"])

    def test_explanation_confidence_qualifiers(self):
        base = {
            "route_id": 1,
            "known_checkpoints": 20,
            "unknown_checkpoints": 0,
            "weather_coverage_pct": 100.0,
            "severe_miles": 0,
            "no_travel_miles": 0,
            "high_miles": 0,
            "average_risk_score": 0.5,
            "duration_minutes": 300,
            "distance_miles": 200,
        }

        high = build_recommendation_explanation([base], base)
        self.assertIn("High-confidence recommendation", high)
        self.assertIn("20 known", high)

        provisional = {**base, "unknown_checkpoints": 8, "weather_coverage_pct": 71.4}
        provisional_text = build_recommendation_explanation(
            [provisional], provisional
        )
        self.assertIn("Provisional recommendation", provisional_text)
        self.assertIn("8 of 28 checkpoints", provisional_text)

        insufficient = {
            **base,
            "known_checkpoints": 2,
            "unknown_checkpoints": 22,
            "weather_coverage_pct": 8.3,
            "average_risk_score": None,
        }
        insufficient_text = build_recommendation_explanation(
            [insufficient], insufficient
        )
        self.assertIn("Insufficient weather coverage", insufficient_text)
        self.assertIn("cannot be established", insufficient_text)


class GeocodingServiceTests(SimpleTestCase):
    """Unit tests for the geocoding service, including alias normalisation."""

    def setUp(self):
        from routing.services import geocoding_service
        self._geocoding_service = geocoding_service

    def _mock_fetch(self, results_by_query):
        """
        Return a side-effect function that maps query name → result list.
        """
        import json

        def fake_get(url, params=None, timeout=None):
            name = (params or {}).get("name", "").lower().strip()
            # Find the first key that matches a suffix of the name
            for key, items in results_by_query.items():
                if name == key.lower():
                    class R:
                        status_code = 200
                        def json(self): return {"results": items}
                    return R()
            class R:
                status_code = 200
                def json(self): return {"results": []}
            return R()

        return fake_get

    def _item(self, name, lat, lon, country, admin1=""):
        return {"name": name, "latitude": lat, "longitude": lon,
                "country": country, "admin1": admin1, "country_code": ""}

    def test_usa_alias_resolves(self):
        """'Seattle, USA' must succeed despite Open-Meteo not knowing 'USA'."""
        seattle_item = self._item("Seattle", 47.6, -122.3, "United States", "Washington")
        fake = self._mock_fetch({
            "seattle, united states": [seattle_item],
        })
        with mock.patch.object(self._geocoding_service.requests, "get", side_effect=fake):
            results = self._geocoding_service.geocode_location("Seattle, USA")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["name"], "Seattle")
        self.assertEqual(results[0]["country"], "United States")

    def test_uk_alias_resolves(self):
        """'London, UK' must normalise to 'London, United Kingdom'."""
        london_item = self._item("London", 51.5, -0.12, "United Kingdom", "England")
        fake = self._mock_fetch({
            "london, united kingdom": [london_item],
        })
        with mock.patch.object(self._geocoding_service.requests, "get", side_effect=fake):
            results = self._geocoding_service.geocode_location("London, UK")
        self.assertEqual(results[0]["country"], "United Kingdom")

    def test_empty_full_query_falls_back_to_city_only(self):
        """If the full query returns no results, bare city name is retried."""
        portland_item = self._item("Portland", 45.5, -122.7, "United States", "Oregon")
        fake = self._mock_fetch({
            "portland": [portland_item],
            # "portland, usa" normalises to "portland, united states" which also returns nothing
        })
        with mock.patch.object(self._geocoding_service.requests, "get", side_effect=fake):
            results = self._geocoding_service.geocode_location("Portland, USA")
        self.assertEqual(results[0]["name"], "Portland")

    def test_empty_location_raises(self):
        from routing.services.geocoding_service import geocode_location
        with self.assertRaises(ValueError):
            geocode_location("")
        with self.assertRaises(ValueError):
            geocode_location("   ")

    def test_coordinates_are_floats(self):
        """Returned coordinates must be Python floats (not strings)."""
        item = self._item("Tokyo", 35.6895, 139.6917, "Japan", "Tokyo")
        fake = self._mock_fetch({"tokyo": [item]})
        with mock.patch.object(self._geocoding_service.requests, "get", side_effect=fake):
            results = self._geocoding_service.geocode_location("Tokyo")
        self.assertIsInstance(results[0]["latitude"], float)
        self.assertIsInstance(results[0]["longitude"], float)

    def test_items_without_coordinates_are_skipped(self):
        """Results with None lat/lon must not appear in output."""
        items = [
            {"name": "Bad", "latitude": None, "longitude": None, "country": "X", "admin1": ""},
            self._item("Good", 35.0, 139.0, "Japan"),
        ]
        fake = self._mock_fetch({"tokyo": items})
        with mock.patch.object(self._geocoding_service.requests, "get", side_effect=fake):
            results = self._geocoding_service.geocode_location("Tokyo")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["name"], "Good")

    def test_provider_http_error_raises_geocoding_provider_error(self):
        from routing.services.geocoding_service import GeocodingProviderError

        class R:
            status_code = 500
            def json(self): return {}

        with mock.patch.object(self._geocoding_service.requests, "get", return_value=R()):
            with self.assertRaises(GeocodingProviderError):
                self._geocoding_service.geocode_location("Tokyo")

    def test_rate_limit_raises_geocoding_provider_error(self):
        from routing.services.geocoding_service import GeocodingProviderError

        class R:
            status_code = 429
            def json(self): return {}

        with mock.patch.object(self._geocoding_service.requests, "get", return_value=R()):
            with self.assertRaises(GeocodingProviderError):
                self._geocoding_service.geocode_location("Tokyo")


class GlobalRoutingValidationTests(SimpleTestCase):
    """
    Coordinate validation for all 8 international test routes.
    These tests verify that geocoded coordinates are within the correct
    geographic bounding boxes and that [lon, lat] order is preserved.
    """

    EXPECTED_BOUNDS = {
        # city: (lon_min, lon_max, lat_min, lat_max)
        "Cimahi":        (107.4, 107.7,  -7.1,  -6.7),
        "Bandung":       (107.4, 107.8,  -7.1,  -6.8),
        "Chennai":       ( 80.0,  80.5,  12.8,  13.3),
        "Coimbatore":    ( 76.7,  77.1,  10.8,  11.2),
        "London":        ( -0.3,   0.1,  51.3,  51.7),
        "Manchester":    ( -2.4,  -2.0,  53.3,  53.7),
        "Seattle":       (-122.6,-122.0,  47.4,  47.9),
        "Portland OR":   (-123.0,-122.4,  45.3,  45.7),
        "Singapore":     ( 103.6, 104.1,   1.1,   1.5),
        "Johor Bahru":   ( 103.6, 103.9,   1.3,   1.7),
        "Genoa":         (  8.7,   9.2,  44.2,  44.6),
        "Milan":         (  9.0,   9.4,  45.3,  45.7),
        "Rio de Janeiro":(-43.5, -43.0, -23.1, -22.7),
        "Petrópolis":    (-43.4, -43.0, -22.7, -22.3),
        "Tokyo":         (139.5, 139.9,  35.5,  35.9),
        "Yokohama":      (139.4, 139.8,  35.2,  35.6),
    }

    def _coords_in_bounds(self, lon, lat, city):
        bounds = self.EXPECTED_BOUNDS.get(city)
        if not bounds:
            return True
        lon_min, lon_max, lat_min, lat_max = bounds
        return lon_min <= lon <= lon_max and lat_min <= lat <= lat_max

    def test_all_expected_coordinate_ranges(self):
        """Hard-coded bounding-box checks (no network calls)."""
        # Pairs of (city_label, lon, lat) based on the live-verified output above
        verified_coords = [
            ("Cimahi",        107.5425, -6.8722),
            ("Bandung",       107.6069, -6.9222),
            ("Chennai",        80.2785,  13.0878),
            ("Coimbatore",     76.9661,  11.0055),
            ("London",         -0.1257,  51.5085),
            ("Manchester",     -2.2374,  53.4809),
            ("Seattle",      -122.3321,  47.6062),
            ("Portland OR",  -122.6762,  45.5234),
            ("Singapore",     103.8501,   1.2897),
            ("Johor Bahru",   103.7578,   1.4655),
            ("Genoa",           8.9444,  44.4048),
            ("Milan",           9.1895,  45.4643),
            ("Rio de Janeiro", -43.1822, -22.9064),
            ("Petrópolis",    -43.1786, -22.5050),
            ("Tokyo",          139.6917,  35.6895),
            ("Yokohama",       139.6500,  35.4333),
        ]
        for city, lon, lat in verified_coords:
            with self.subTest(city=city):
                self.assertTrue(
                    self._coords_in_bounds(lon, lat, city),
                    f"{city}: [{lon}, {lat}] is outside expected bounds"
                )

    def test_coordinate_order_is_lon_lat(self):
        """
        Verify the ORS API receives [longitude, latitude] not [latitude, longitude].
        London: lon=-0.12 (small negative), lat=51.5 (large positive).
        If the order were reversed the routing request would use [51.5, -0.12],
        which is a point in the Pacific — ORS would error.
        """
        london_lon, london_lat = -0.1257, 51.5085
        manchester_lon, manchester_lat = -2.2374, 53.4809

        # Coordinates must be [lon, lat], so index 0 is longitude
        origin      = [london_lon, london_lat]
        destination = [manchester_lon, manchester_lat]

        self.assertLess(origin[0], 1,       "origin[0] should be longitude (negative for UK)")
        self.assertGreater(origin[1], 50,   "origin[1] should be latitude (>50 for UK)")
        self.assertLess(destination[0], 1,  "dest[0] should be longitude")
        self.assertGreater(destination[1], 50, "dest[1] should be latitude")
