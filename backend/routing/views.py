"""API views for the routing application."""

import logging

from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from routing.serializers import RouteAnalysisSerializer
from routing.services.geocoding_service import (
    GeocodingProviderError,
    geocode_location,
)
from routing.services.route_analysis_service import analyze_routes
from routing.services.route_service import RouteProviderError

logger = logging.getLogger("routing.views")


@api_view(["POST"])
def analyze_routes_api(request):
    serializer = RouteAnalysisSerializer(data=request.data)

    if not serializer.is_valid():
        return Response(
            {"status": "error", "errors": serializer.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        result = analyze_routes(**serializer.validated_data)
    except RouteProviderError as exc:
        logger.warning("Route analysis provider failure: %s", exc)
        return Response(
            {"status": "error", "message": str(exc)},
            status=status.HTTP_502_BAD_GATEWAY,
        )
    except ValueError as exc:
        return Response(
            {"status": "error", "message": str(exc)},
            status=status.HTTP_400_BAD_REQUEST,
        )
    except Exception:  # noqa: BLE001 - never leak stack traces to clients
        logger.exception("Unexpected failure during route analysis")
        return Response(
            {
                "status": "error",
                "message": "Route analysis failed. Please try again.",
            },
            status=status.HTTP_502_BAD_GATEWAY,
        )

    return Response(
        {"status": "success", "data": result},
        status=status.HTTP_200_OK,
    )


@api_view(["GET"])
def health_check(request):
    from django.conf import settings

    return Response(
        {
            "status": "success",
            "message": "Spotter RouteSafe API is running!",
            "version": "1.0.0",
            "timestamp": timezone.now().isoformat(),
            "services": {
                "routing_configured": bool(getattr(settings, "ORS_API_KEY", None)),
            },
        },
        status=status.HTTP_200_OK,
    )


@api_view(["GET"])
def geocode_location_api(request):
    query = request.query_params.get("q", "").strip()

    if not query:
        return Response(
            {"status": "error", "message": "Please provide a location."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if len(query) > 100:
        return Response(
            {"status": "error", "message": "Location query is too long."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        results = geocode_location(query)
    except GeocodingProviderError as exc:
        logger.warning("Geocoding provider failure: %s", exc)
        return Response(
            {"status": "error", "message": str(exc)},
            status=status.HTTP_502_BAD_GATEWAY,
        )
    except ValueError as exc:
        return Response(
            {"status": "error", "message": str(exc)},
            status=status.HTTP_400_BAD_REQUEST,
        )

    return Response({"status": "success", "results": results})
