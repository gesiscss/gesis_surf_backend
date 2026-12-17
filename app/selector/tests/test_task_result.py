"""
Test for selector API — task-result single-use semantics.

The selector async flow is the extension's ONLY selector fetch path
(async_selectors -> poll task-result), so it stays participant-open.
The result is single-use: it is forgotten from the backend right after
it is fetched (audit P0 #5, A-lite decision).
"""

from unittest.mock import Mock, patch

from core.task_results import register_reference_task
from core.tests.helpers import create_user
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

ASYNC_SELECTORS_URL = reverse("selector:selectorconfig-async-selectors")


class SelectorTaskResultTests(TestCase):
    """
    Selector task-result contract: participant-open, single-use results.
    """

    def setUp(self):
        self.client = APIClient()
        self.user = create_user(user_id="participant", password="testpass12345")
        self.client.force_authenticate(self.user)

    def test_task_result_single_use(self):
        """
        A fetched selector task result cannot be fetched again.
        """

        class SingleUseTaskResult:
            """
            Behavioral model of a result that is forgotten after fetch.
            """

            def __init__(self, payload):
                self._payload = payload
                self.fetched = False

            def ready(self):
                """Report availability until the result is consumed."""
                return not self.fetched

            def successful(self):
                """The completed reference-data task succeeded."""
                return True

            @property
            def result(self):
                """Expose the task payload."""
                return self._payload

            def forget(self):
                """Mark this result as consumed."""
                self.fetched = True

        fake = SingleUseTaskResult([{"provider": "facebook"}])
        result_url = reverse("selector:selector-task-result", args=["fake-task-id"])

        with patch("selector.views.get_selectors_async") as dispatch:
            dispatch.delay.return_value.id = "fake-task-id"
            triggered = self.client.get(ASYNC_SELECTORS_URL)
            self.assertEqual(triggered.status_code, status.HTTP_200_OK)

        with patch("core.task_results.AsyncResult", return_value=fake):
            first = self.client.get(result_url)
            self.assertEqual(first.status_code, status.HTTP_200_OK)
            self.assertIn("facebook", first.content.decode())

            second = self.client.get(result_url)
            self.assertEqual(second.status_code, status.HTTP_202_ACCEPTED)

    def test_unknown_task_id_returns_processing(self):
        """
        Unknown task IDs behave like pending ones: 202, no data.
        """
        res = self.client.get(
            reverse("selector:selector-task-result", args=["nonexistent"])
        )
        self.assertEqual(res.status_code, status.HTTP_202_ACCEPTED)

    def test_auth_required(self):
        """
        Anonymous access is rejected.
        """
        client = APIClient()
        res = client.get(reverse("selector:selector-task-result", args=["any-id"]))
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_failed_task_returns_terminal_error_without_forgetting(self):
        """Repeated polls retain the failure instead of becoming Processing."""
        task = Mock(id="failed-selector-task", state="FAILURE")
        task.ready.return_value = True
        task.successful.return_value = False
        task.result = ValueError("private failure detail")
        register_reference_task(task.id, self.user.pk, "selectors")
        url = reverse("selector:selector-task-result", args=[task.id])
        with (
            patch("core.task_results.AsyncResult", return_value=task),
            self.assertLogs("core.task_results", level="ERROR"),
        ):
            for _ in range(2):
                response = self.client.get(url)
                self.assertEqual(
                    response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR
                )
                self.assertEqual(response.json()["status"], "Failed")
                self.assertNotIn("private failure detail", response.content.decode())
        task.forget.assert_not_called()

    def test_unserializable_result_is_not_forgotten(self):
        """A serialization error must not delete an otherwise successful result."""
        task = Mock(id="bad-json")
        task.ready.return_value = True
        task.successful.return_value = True
        task.result = object()
        register_reference_task(task.id, self.user.pk, "selectors")
        with patch("core.task_results.AsyncResult", return_value=task):
            with self.assertRaises(TypeError):
                self.client.get(
                    reverse("selector:selector-task-result", args=["bad-json"])
                )
        task.forget.assert_not_called()

    def test_unrelated_task_ids_are_rejected_before_backend_result_access(self):
        """Reject unknown IDs, another endpoint's IDs and another user's IDs."""
        other_user = create_user(user_id="other-participant", password="testpass12345")
        cases = [
            ("hosts", "host:host-task-result", self.user.pk),
            ("selectors", "selector:selector-task-result", self.user.pk),
            ("hosts", "selector:selector-task-result", self.user.pk),
            ("selectors", "host:host-task-result", self.user.pk),
            ("selectors", "selector:selector-task-result", other_user.pk),
            ("hosts", "host:host-task-result", other_user.pk),
        ]
        for index, (scope, endpoint, owner) in enumerate(cases):
            with self.subTest(scope=scope, endpoint=endpoint, owner=owner):
                task_id = f"issued-task-{index}"
                register_reference_task(task_id, owner, scope)
                expected_allowed = owner == self.user.pk and (
                    (scope == "hosts" and endpoint == "host:host-task-result")
                    or (
                        scope == "selectors"
                        and endpoint == "selector:selector-task-result"
                    )
                )
                with patch("core.task_results.AsyncResult") as result:
                    result.return_value.ready.return_value = False
                    response = self.client.get(reverse(endpoint, args=[task_id]))
                self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
                if expected_allowed:
                    result.assert_called_once_with(task_id)
                else:
                    result.assert_not_called()

        with patch("core.task_results.AsyncResult") as result:
            for endpoint in ("host:host-task-result", "selector:selector-task-result"):
                response = self.client.get(reverse(endpoint, args=["unregistered-id"]))
                self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
            result.assert_not_called()
