
from django.urls import path
from routing.views import (
    health_check,
    analyze_routes_api,
    geocode_location_api,
)

urlpatterns = [
    path("health/", health_check, name="health-check"),
    path("analyze-routes/", analyze_routes_api, name="analyze-routes"),
    path("geocode/", geocode_location_api, name="geocode"),
]
