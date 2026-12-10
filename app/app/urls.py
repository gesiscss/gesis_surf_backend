"""
URL configuration for app project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/4.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.permissions import IsAdminUser

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "api/schema/",
        SpectacularAPIView.as_view(permission_classes=[IsAdminUser]),
        name="api-schema",
    ),
    path(
        "api/docs/",
        SpectacularSwaggerView.as_view(
            url_name="api-schema", permission_classes=[IsAdminUser]
        ),
        name="api-docs",
    ),
    path("api/user/", include("user.urls")),
    path("api/window/", include("window.urls")),
    path("api/tab/", include("tab.urls")),
    path("api/domain/", include("domain.urls")),
    path("api/host/", include("host.urls")),
    path("api/globalsession/", include("globalsession.urls")),
    path("api/clicks/", include("clicks.urls")),
    path("api/scrolls/", include("scrolls.urls")),
    path("api/selectors/", include("selector.urls")),
    path("api/llm/", include("wavelets.llm.urls")),
    path("api/social/", include("wavelets.social.urls")),
    path("api/mobile/policy/", include("mobile.policy.urls")),
    path("api/mobile/events/", include("mobile.capture.urls")),
    path("api/mobile/health/", include("mobile.health.urls")),
]
