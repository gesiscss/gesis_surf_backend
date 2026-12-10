"""
Serializers for the mobile health API.
"""

from rest_framework import serializers


class HealthResponseSerializer(
    serializers.Serializer
):  # pylint: disable=abstract-method
    """
    Serializer for the health response. The request body is deliberately not
    validated, so it has no serializer.
    """

    ok = serializers.BooleanField()
    request_id = serializers.UUIDField()
