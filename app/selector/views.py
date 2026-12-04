"""Selector Views"""

from core.models import SelectorConfig
from core.task_results import register_reference_task, task_result_response
from rest_framework import viewsets
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from selector import serializers
from selector.tasks import get_selectors_async


class SelectorViewSet(viewsets.GenericViewSet):
    """
    Manage selectors in the database.
    """

    serializer_class = serializers.SelectorConfigSerializer
    queryset = SelectorConfig.objects.all()  # pylint: disable=no-member
    authentication_classes = [
        TokenAuthentication,
    ]
    permission_classes = [
        IsAuthenticated,
    ]

    def get_queryset(self):
        """
        Return objects for the current authenticated user only.
        """
        return self.queryset.filter()

    @action(detail=False, methods=["get"])
    def async_selectors(self, request):
        """
        Trigger an asynchronous task to fetch selectors and return the task ID.
        """
        task = get_selectors_async.delay()
        register_reference_task(task.id, request.user.pk, "selectors")
        return Response({"task_id": task.id})

    def get_async_task_result(self, request, task_id=None):
        """
        Get the result of an asynchronous selector task by its task ID.

        Successful results are forgotten only after JSON serialization.
        Failed tasks return a terminal JSON error and retain their failure state.
        This is the extension's only selector fetch path, so it stays
        participant-open (audit P0 #5, A-lite decision).
        """
        return task_result_response(task_id, request.user.pk, "selectors")
