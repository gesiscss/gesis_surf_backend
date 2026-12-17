"""Responses for asynchronous reference-data requests."""

import logging

from celery import current_app
from celery.result import AsyncResult
from django.http import JsonResponse

logger = logging.getLogger(__name__)


def _registration_key(task_id, user_id, scope):
    return f"surf-reference-task:{scope}:{user_id}:{task_id}"


def register_reference_task(task_id, user_id, scope):
    """Share issued IDs across processes using the result backend's expiry."""
    current_app.backend.set(_registration_key(task_id, user_id, scope), "1")


def task_result_response(task_id, user_id, scope):
    """Check ownership and endpoint scope before looking up Celery task state."""
    key = _registration_key(task_id, user_id, scope)
    if current_app.backend.get(key) not in ("1", b"1"):
        return JsonResponse({"status": "Processing"}, status=202)
    task_result = AsyncResult(task_id)
    if not task_result.ready():
        return JsonResponse({"status": "Processing"}, status=202)
    if not task_result.successful():
        logger.error(
            "Reference-data task %s ended with state %s",
            task_result.id,
            task_result.state,
        )
        return JsonResponse(
            {"status": "Failed", "detail": "Task failed. Please request a new task."},
            status=500,
        )
    response = JsonResponse(task_result.result, safe=False, status=200)
    task_result.forget()
    current_app.backend.delete(key)
    return response
