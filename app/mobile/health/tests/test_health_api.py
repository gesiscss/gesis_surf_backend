"""
Tests for the mobile health API.
"""

# pylint: disable=no-member

import json
import uuid
from typing import Any

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

HEALTH_URL = reverse("health:mobile-health")
LOGGER = "app.middleware"

BODY = {
    "schema": 1,
    "install_id": "install-123",
    "session": "logged_in",
    "client": {
        "app_version": "1.0.0",
        "platform": "android",
        "os_version": "13",
        "api_level": 33,
        "manufacturer": "Google",
        "model": "Pixel 7",
    },
}


def health_lines(captured: Any) -> list[str]:
    """
    Return the health log lines of a captured log context.
    """
    return [line for line in captured.output if "mobile health" in line]


class MobileHealthApiTests(TestCase):
    """
    Tests for the open mobile health API.
    """

    def setUp(self) -> None:
        cache.clear()
        self.client = APIClient()

    def post(self, body: Any, **extra: Any) -> Any:
        """
        Post a raw body as JSON.
        """
        raw = body if isinstance(body, (bytes, str)) else json.dumps(body)
        return self.client.post(
            HEALTH_URL, data=raw, content_type="application/json", **extra
        )

    def assert_healthy(self, response: Any) -> str:
        """
        Assert a 200 answer with a new request id and return the id.
        """
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.json()), {"ok", "request_id"})
        self.assertIs(response.json()["ok"], True)
        request_id = response.json()["request_id"]
        self.assertEqual(str(uuid.UUID(request_id, version=4)), request_id)
        return request_id

    def test_without_auth(self) -> None:
        """
        Tests the endpoint answers without any credentials.
        """
        self.assert_healthy(self.post(BODY))

    def test_invalid_authorization_header(self) -> None:
        """
        Tests a stale or invalid token never causes a 401.
        """
        for header in ("Token not-a-real-token", "Bearer garbage", "garbage"):
            with self.subTest(header=header):
                self.assert_healthy(self.post(BODY, HTTP_AUTHORIZATION=header))

    def test_empty_body(self) -> None:
        """
        Tests an empty body is answered and logged as unparsed.
        """
        with self.assertLogs(LOGGER, level="INFO") as captured:
            request_id = self.assert_healthy(self.post(""))

        lines = health_lines(captured)
        self.assertEqual(len(lines), 1)
        self.assertIn(request_id, lines[0])
        self.assertIn("unparsed body", lines[0])

    def test_malformed_and_wrongly_typed_bodies(self) -> None:
        """
        Tests malformed JSON and wrong types still return 200.
        """
        bodies: list[Any] = [
            b"{not json",
            b"\xff\xfe",
            "[1, 2, 3]",
            "null",
            "[" * 3000,
            {"client": "x", "session": 5, "install_id": ["a"], "schema": "one"},
            {"client": {"api_level": {"a": 1}, "model": None, "platform": True}},
        ]
        for body in bodies:
            with self.subTest(body=body):
                self.assert_healthy(self.post(body))

    def test_unknown_extra_fields_are_ignored(self) -> None:
        """
        Tests unknown fields are ignored and not logged.
        """
        body = dict(BODY, extra={"deep": [1, 2]}, token="secret-field")
        with self.assertLogs(LOGGER, level="INFO") as captured:
            self.assert_healthy(self.post(body))

        lines = health_lines(captured)
        self.assertEqual(len(lines), 1)
        self.assertNotIn("secret-field", lines[0])
        self.assertNotIn("deep", lines[0])

    def test_log_line(self) -> None:
        """
        Tests one INFO line holds the request id, the fields and the caller IP,
        but no credentials.
        """
        with self.assertLogs(LOGGER, level="INFO") as captured:
            request_id = self.assert_healthy(
                self.post(BODY, HTTP_AUTHORIZATION="Token secret-token")
            )

        lines = health_lines(captured)
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertTrue(line.startswith("INFO:"))
        for expected in (
            f"request_id={request_id}",
            "ip=127.0.0.1",
            "install_id=install-123",
            "session=logged_in",
            "app_version=1.0.0",
            "platform=android",
            "os_version=13",
            "api_level=33",
            "manufacturer=Google",
            "model=Pixel 7",
        ):
            self.assertIn(expected, line)
        self.assertNotIn("secret-token", "\n".join(captured.output))

    def test_log_values_are_truncated_and_cleaned(self) -> None:
        """
        Tests long values are truncated and control characters cannot break
        the log line.
        """
        body = {
            "install_id": "x" * 500,
            "session": "everything",
            "client": {"model": "a\nb\r" + "y" * 100},
        }
        with self.assertLogs(LOGGER, level="INFO") as captured:
            self.assert_healthy(self.post(body))

        lines = health_lines(captured)
        self.assertEqual(len(lines), 1)
        self.assertIn("x" * 64, lines[0])
        self.assertNotIn("x" * 65, lines[0])
        self.assertIn("session=-", lines[0])
        self.assertIn("model=a?b?", lines[0])
        self.assertNotIn("y" * 65, lines[0])
        self.assertNotIn("\n", lines[0])

    def test_body_too_large(self) -> None:
        """
        Tests a body of more than about 4 KB is rejected with a normal status.
        """
        response = self.post({"install_id": "x" * 5000})

        self.assertEqual(
            response.status_code, status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
        )

    def test_throttle(self) -> None:
        """
        Tests the per-IP throttle answers 429 after 30 requests a minute.
        """
        for _ in range(30):
            self.assertEqual(self.post(BODY).status_code, status.HTTP_200_OK)

        response = self.post(BODY)

        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        other_ip = self.post(BODY, REMOTE_ADDR="10.1.2.3")
        self.assertEqual(other_ip.status_code, status.HTTP_200_OK)
