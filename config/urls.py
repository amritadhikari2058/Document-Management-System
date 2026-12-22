from __future__ import annotations

from django.contrib import admin
from django.http import HttpResponse
from django.urls import path, include

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("apps.accounts.urls")),
    path("documents/", include("apps.documents.urls")),
    path("dashboard/", include("apps.dashboard.urls")),
    path("departments/", include("apps.departments.urls")),
    path("health", lambda request: HttpResponse("ok"), name="health"),
]
