"""Request validation for the routing API."""

import math

from rest_framework import serializers

ALLOWED_INTERVALS = (10, 25, 50)
MAX_LOAD_WEIGHT_LB = 200_000


class CoordinatePairField(serializers.ListField):
    child = serializers.FloatField()

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if len(value) != 2:
            raise serializers.ValidationError(
                "Exactly two values are required: [longitude, latitude]."
            )
        if not all(math.isfinite(number) for number in value):
            raise serializers.ValidationError(
                "Coordinates must be finite numbers."
            )
        return value


class RouteAnalysisSerializer(serializers.Serializer):
    origin = CoordinatePairField(min_length=2, max_length=2)
    destination = CoordinatePairField(min_length=2, max_length=2)
    departure_time = serializers.DateTimeField()
    load_weight_lb = serializers.FloatField(
        min_value=0, max_value=MAX_LOAD_WEIGHT_LB
    )
    interval_miles = serializers.ChoiceField(
        choices=[(value, f"{value} miles") for value in ALLOWED_INTERVALS],
        default=25,
    )

    def validate_origin(self, value):
        longitude, latitude = value
        if not -180 <= longitude <= 180:
            raise serializers.ValidationError("Invalid origin longitude.")
        if not -90 <= latitude <= 90:
            raise serializers.ValidationError("Invalid origin latitude.")
        return value

    def validate_destination(self, value):
        longitude, latitude = value
        if not -180 <= longitude <= 180:
            raise serializers.ValidationError("Invalid destination longitude.")
        if not -90 <= latitude <= 90:
            raise serializers.ValidationError("Invalid destination latitude.")
        return value

    def validate_departure_time(self, value):
        if value.tzinfo is None:
            raise serializers.ValidationError(
                "Departure time must include a timezone offset."
            )
        return value
