from django.urls import path

from . import views

app_name = "departments"

urlpatterns = [
    path("", views.DepartmentListView.as_view(), name="list"),
    path("new/", views.DepartmentCreateView.as_view(), name="create"),
    path("<int:pk>/", views.DepartmentDetailView.as_view(), name="detail"),
    path("<int:pk>/edit/", views.DepartmentUpdateView.as_view(), name="update"),
    path(
        "<int:pk>/toggle-active/",
        views.department_toggle_active,
        name="toggle_active",
    ),
    path(
        "<int:pk>/memberships/add/",
        views.membership_create,
        name="membership_add",
    ),
    path(
        "memberships/<int:pk>/primary/",
        views.membership_set_primary,
        name="membership_primary",
    ),
    path(
        "memberships/<int:pk>/deactivate/",
        views.membership_deactivate,
        name="membership_deactivate",
    ),
    path(
        "memberships/<int:pk>/reactivate/",
        views.membership_reactivate,
        name="membership_reactivate",
    ),
]
