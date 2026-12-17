"""
Views for the host app.
"""

from core.models import Host
from core.signals import suppress_host_version_notifications
from core.task_results import register_reference_task, task_result_response
from core.tasks import (
    HOST_VERSION_PROPAGATION_DELAY_SECONDS,
    update_extension_versions_task,
)
from django.db import transaction
from host import serializers
from host.tasks import get_hosts_async
from rest_framework import permissions, status, viewsets
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import action
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response


class IsAdminOrReadOnly(IsAdminUser):
    """
    Allow read-only access to any authenticated user;
    require admin for write operations.
    """

    def has_permission(self, request, view) -> bool:
        is_admin = super().has_permission(request, view)
        if request.method in permissions.SAFE_METHODS:
            return request.user and request.user.is_authenticated
        return is_admin


class HostViewSet(viewsets.ModelViewSet):
    """
    Manage hosts in the database.

    Reads are available to any authenticated user (extension clients fetch
    hosts here). Mutations are admin-only: host writes schedule version
    pushes to every participant extension, so they must not be reachable
    by participants (audit P0 #3).
    """

    serializer_class = serializers.HostSerializer
    # All hosts are readable by any authenticated user.
    queryset = Host.objects.all()  # pylint: disable=no-member
    authentication_classes = [
        TokenAuthentication,
    ]
    permission_classes = [
        IsAdminOrReadOnly,
    ]

    def get_queryset(self):
        """
        Return a fresh queryset on every request: hosts are shared
        reference data, not per-user objects, and every authenticated
        extension client reads them. Cloning (all()) matters because the
        class-level queryset would otherwise cache its first result set
        and serve stale hosts forever.
        """
        return self.queryset.all()

    @action(detail=False, methods=["get"])
    def async_hosts(self, request):
        """
        Trigger an asynchronous task to fetch hosts and return the task ID.

        Participant-open: the extension host sync triggers this with the
        participant token (me/ version check -> async_hosts -> poll
        task-result). The result is single-use (see get_async_task_result).
        """
        task = get_hosts_async.delay()
        register_reference_task(task.id, request.user.pk, "hosts")
        return Response({"task_id": task.id})

    def get_async_task_result(self, request, task_id=None):
        """
        Get the result of an asynchronous host task by its task ID.

        Successful results are forgotten only after JSON serialization.
        Failed tasks return a terminal JSON error and retain their failure state.
        Unfetched/expired IDs behave like unknown IDs (202 Processing).
        """
        return task_result_response(task_id, request.user.pk, "hosts")

    @action(detail=False, methods=["post"], url_path="bulk")
    def bulk_hosts(self, request):
        """
        Bulk-create hosts without firing per-row signals.

        Accepts a JSON array of host objects. Notifications are suppressed only
        for this operation; a single update_extension_versions_task is
        scheduled (15 min delay) at the end so extensions still get notified.

        Expected payload: list of HostSerializer-compatible dicts.
        Returns: { "created": <int>, "failed": <int>, "errors": [...] }
        """
        items = request.data
        if not isinstance(items, list):
            return Response(
                {"detail": "Expected a JSON array."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        created_count = 0
        errors = []
        last_host = None

        with transaction.atomic(), suppress_host_version_notifications():
            for idx, item in enumerate(items):
                serializer = serializers.HostSerializer(data=item)
                if serializer.is_valid():
                    last_host = serializer.save()
                    created_count += 1
                else:
                    errors.append({"index": idx, "errors": serializer.errors})

        # Schedule ONE task to propagate the new version to all extensions
        if last_host is not None:
            update_extension_versions_task.apply_async(
                args=(str(last_host.pk), True, None),
                countdown=HOST_VERSION_PROPAGATION_DELAY_SECONDS,
            )

        return Response(
            {
                "created": created_count,
                "failed": len(errors),
                "errors": errors[:50],  # cap error list to avoid huge responses
            },
            status=(
                status.HTTP_201_CREATED
                if created_count > 0
                else status.HTTP_400_BAD_REQUEST
            ),
        )
