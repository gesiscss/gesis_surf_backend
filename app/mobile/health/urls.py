"""
URLs for the mobile health API.
"""

from django.urls import path
from mobile.health import views

app_name = "health"  # pylint: disable=invalid-name

urlpatterns = [
    path("", views.MobileHealthView.as_view(), name="mobile-health"),
]
