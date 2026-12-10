"""
Views for the mobile health API.
"""

import json
import logging
import uuid
from typing import Any

from django.core.exceptions import RequestDataTooBig
from django.http.request import RawPostDataException
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from mobile.health import serializers
from mobile.health.throttles import MobileHealthThrottle
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

# The mobile app has no logger of its own, so this uses the one that is
# configured for the request logging (INFO level, logstash and console).
logger = logging.getLogger("app.middleware")

MAX_BODY_BYTES = 4096
MAX_FIELD_LENGTH = 64
SESSIONS = ("guest", "logged_in", "none")
CLIENT_FIELDS = (
    "app_version",
    "platform",
    "os_version",
    "api_level",
    "manufacturer",
    "model",
)


def clean(value: Any) -> str:
    """
    Make a value safe to log. Only strings and numbers are used, control
    characters are replaced and the result is truncated.
    """
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return "-"
    text = str(value)[:MAX_FIELD_LENGTH]
    text = "".join(char if char.isprintable() else "?" for char in text)
    return text or "-"


def parse_body(raw: bytes) -> dict[str, Any] | None:
    """
    Parse the body as a JSON object. Returns None when it is empty, malformed
    or not an object.
    """
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
        return None
    return data if isinstance(data, dict) else None


def describe_body(data: dict[str, Any]) -> list[str]:
    """
    Return the log fields (name=value) of a parsed body. Missing or wrongly
    typed values are logged as "-"; unknown fields are ignored.
    """
    session = data.get("session")
    client = data.get("client")
    if not isinstance(client, dict):
        client = {}
    fields = [
        f"install_id={clean(data.get('install_id'))}",
        f"session={session if session in SESSIONS else '-'}",
    ]
    fields.extend(f"{name}={clean(client.get(name))}" for name in CLIENT_FIELDS)
    return fields


class MobileHealthView(APIView):
    """
    Open API view that proves the app can reach the server. It needs no token,
    so a stale or invalid one can never cause a 401, and it stores nothing.
    """

    authentication_classes: list[Any] = []
    permission_classes = [
        AllowAny,
    ]
    throttle_classes = [
        MobileHealthThrottle,
    ]
    serializer_class = serializers.HealthResponseSerializer

    @extend_schema(
        request=OpenApiTypes.OBJECT,
        responses={200: serializers.HealthResponseSerializer, 413: None, 429: None},
    )
    def post(self, request: Request) -> Response:
        """
        Log one line about the caller and return a new request id. A body that
        cannot be parsed is logged as such and does not change the answer;
        only a body that is too large is rejected (413).
        """
        request_id = str(uuid.uuid4())
        too_large = Response(
            {"detail": "The request body is too large."},
            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )

        try:
            declared_length = int(request.headers.get("content-length") or 0)
        except ValueError:
            declared_length = 0
        if declared_length > MAX_BODY_BYTES:
            return too_large

        try:
            raw = request.body
        except RequestDataTooBig:
            return too_large
        except (RawPostDataException, OSError):
            raw = b""
        if len(raw) > MAX_BODY_BYTES:
            return too_large

        fields = [
            f"request_id={request_id}",
            f"ip={clean(request.META.get('REMOTE_ADDR'))}",
        ]
        data = parse_body(raw)
        if data is None:
            fields.append("unparsed body")
        else:
            fields.extend(describe_body(data))
        logger.info("mobile health %s", " ".join(fields))

        return Response({"ok": True, "request_id": request_id})
