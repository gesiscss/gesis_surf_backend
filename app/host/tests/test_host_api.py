"""
Test cases for the host app.
"""

from contextvars import Context
from unittest.mock import Mock, patch

from core.models import Host
from core.signals import suppress_host_version_notifications
from core.task_results import register_reference_task
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from host.serializers import HostSerializer
from rest_framework import status
from rest_framework.test import APIClient

HOST_URL = reverse("host:host-list")


def create_user(**params):
    """
    Create a user object.
    """
    return get_user_model().objects.create_user(**params)


def create_host(**params):
    """
    Create a host object.
    """
    return Host.objects.create(**params)


def detail_url(host_id):
    """
    Return host detail URL.
    """
    return reverse("host:host-detail", args=[host_id])


class PublicHostApiTests(TestCase):
    """
    Test the host API (public).
    """

    def setUp(self):
        self.client = APIClient()

    def test_auth_required(self):
        """
        Test that authentication is required.
        """
        res = self.client.get(HOST_URL)
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)


class PrivateHostApiTests(TestCase):
    """
    Test the host API (private).
    """

    def setUp(self):
        self.client = APIClient()
        self.create_user = create_user(user_id="test", password="test")
        self.client.force_authenticate(self.create_user)

    def test_auth_required(self):
        """
        Test that authentication is required.
        """
        res = self.client.get(HOST_URL)
        self.assertEqual(res.status_code, status.HTTP_200_OK)

    def test_retrive_hosts(self):
        """
        Test retrieving a list of hosts.
        """
        create_host(hostname="test1")
        create_host(hostname="test2")

        res = self.client.get(HOST_URL)
        hosts = Host.objects.all()
        serializer = HostSerializer(hosts, many=True)

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data, serializer.data)

    def test_participant_cannot_create_host(self):
        """
        Participant POST is rejected — host writes schedule version
        pushes to every participant extension (audit P0 #3).
        """
        payload = {"hostname": "attacker.example"}
        res = self.client.post(HOST_URL, payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(
            Host.objects.filter(
                hostname="attacker.example"
            ).exists()  # pylint: disable=no-member
        )

    def test_participant_cannot_update_host(self):
        """
        Participant PATCH is rejected (audit P0 #3).
        """
        host = create_host(hostname="example.com")
        res = self.client.patch(
            detail_url(host.id), {"hostname": "evil.example"}, format="json"
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        host.refresh_from_db()
        self.assertEqual(host.hostname, "example.com")

    def test_participant_cannot_delete_host(self):
        """
        Participant DELETE is rejected (audit P0 #3).
        """
        host = create_host(hostname="example.com")
        res = self.client.delete(detail_url(host.id))
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(
            Host.objects.filter(pk=host.pk).exists()
        )  # pylint: disable=no-member

    def test_participant_cannot_bulk_create_hosts(self):
        """
        Participant bulk_hosts is rejected (tamper channel).
        """
        res = self.client.post(
            reverse("host:host-bulk-hosts"),
            [{"hostname": "a.example"}, {"hostname": "b.example"}],
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(Host.objects.count(), 0)  # pylint: disable=no-member

    def test_participant_can_trigger_async_hosts_and_fetch_once(self):
        """
        Participant can trigger the async host task and fetch its result
        exactly once (extension host sync contract).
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

        fake = SingleUseTaskResult([{"hostname": "sync.example"}])
        result_url = reverse("host:host-task-result", args=["fake-task-id"])

        with patch("host.views.get_hosts_async") as dispatch:
            dispatch.delay.return_value.id = "fake-task-id"
            triggered = self.client.get(reverse("host:host-async-hosts"))
            self.assertEqual(triggered.status_code, status.HTTP_200_OK)

        with patch("core.task_results.AsyncResult", return_value=fake):
            first = self.client.get(result_url)
            self.assertEqual(first.status_code, status.HTTP_200_OK)
            self.assertIn("sync.example", first.content.decode())

            second = self.client.get(result_url)
            self.assertEqual(second.status_code, status.HTTP_202_ACCEPTED)

    def test_task_result_unknown_id_returns_processing(self):
        """
        Unknown/expired task IDs return 202 Processing (indistinguishable
        from a not-yet-finished task) without leaking anything.
        """
        res = self.client.get(reverse("host:host-task-result", args=["nonexistent"]))
        self.assertEqual(res.status_code, status.HTTP_202_ACCEPTED)
        self.assertIn("Processing", res.content.decode())

    def test_failed_task_returns_terminal_error_without_forgetting(self):
        """Keep failed task state so repeated polls never become Processing."""
        task = Mock(id="failed-host-task", state="FAILURE")
        task.ready.return_value = True
        task.successful.return_value = False
        task.result = ValueError("private failure detail")
        register_reference_task(task.id, self.create_user.pk, "hosts")
        url = reverse("host:host-task-result", args=[task.id])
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
        """A response-construction error must not consume a successful result."""
        task = Mock(id="bad-json")
        task.ready.return_value = True
        task.successful.return_value = True
        task.result = object()
        register_reference_task(task.id, self.create_user.pk, "hosts")
        with patch("core.task_results.AsyncResult", return_value=task):
            with self.assertRaises(TypeError):
                self.client.get(reverse("host:host-task-result", args=["bad-json"]))
        task.forget.assert_not_called()


class AdminHostApiTests(TestCase):
    """
    Test the host API (admin).

    Admins retain full management: mutations, bulk, and the
    async/task-result endpoints.
    """

    def setUp(self):
        self.client = APIClient()
        self.admin = create_user(
            user_id="admin", is_staff=True, password="adminpass123"
        )
        self.admin.is_superuser = True
        self.admin.save()
        self.client.force_authenticate(self.admin)

    def test_admin_can_create_host(self):
        """
        Admin POST works.
        """
        payload = {"hostname": "admin.example"}
        res = self.client.post(HOST_URL, payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

    def test_admin_can_list_hosts(self):
        """
        Admin reads work.
        """
        create_host(hostname="adminhost.example")
        res = self.client.get(HOST_URL)
        self.assertEqual(res.status_code, status.HTTP_200_OK)

    def test_admin_can_trigger_async_hosts(self):
        """
        Admin async task trigger works (task dispatch mocked — the real
        broker round-trip is covered by QA on the compose stack).
        """
        with patch("host.views.get_hosts_async") as mock_task:
            mock_task.delay.return_value.id = "fake-id"
            res = self.client.get(reverse("host:host-async-hosts"))
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("task_id", res.data)
        mock_task.delay.assert_called_once()

    def test_bulk_import_does_not_suppress_another_context(self):
        """A concurrent request still schedules its own Host notification."""
        original_save = HostSerializer.save
        concurrent_hosts = []

        def interleaved_save(serializer, **kwargs):
            if not concurrent_hosts:
                concurrent_hosts.append(
                    Context().run(create_host, hostname="concurrent.example")
                )
            return original_save(serializer, **kwargs)

        with (
            patch.object(
                HostSerializer, "save", autospec=True, side_effect=interleaved_save
            ),
            patch(
                "core.signals.update_extension_versions_task.apply_async"
            ) as schedule,
        ):
            response = self.client.post(
                reverse("host:host-bulk-hosts"),
                [{"hostname": "first.example"}, {"hostname": "last.example"}],
                format="json",
            )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["created"], 2)
        self.assertEqual(schedule.call_count, 2)
        scheduled_ids = {
            str(call.kwargs["args"][0]) for call in schedule.call_args_list
        }
        last_host = Host.objects.get(hostname="last.example")
        self.assertEqual(
            scheduled_ids, {str(last_host.pk), str(concurrent_hosts[0].pk)}
        )

    def test_nested_suppression_is_restored_after_exception(self):
        """Nested imports and exceptions cannot permanently suppress notifications."""
        with patch(
            "core.signals.update_extension_versions_task.apply_async"
        ) as schedule:
            with self.assertRaisesRegex(ValueError, "import aborted"):
                with suppress_host_version_notifications():
                    with suppress_host_version_notifications():
                        create_host(hostname="inner.example")
                    create_host(hostname="outer.example")
                    schedule.assert_not_called()
                    raise ValueError("import aborted")
            host = create_host(hostname="after.example")
        schedule.assert_called_once()
        self.assertEqual(str(schedule.call_args.kwargs["args"][0]), str(host.pk))
