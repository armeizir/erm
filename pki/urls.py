from django.urls import path

from . import views
from .auth_views import PKILoginView, PKILogoutView

app_name = "pki"

urlpatterns = [
    path("login/", PKILoginView.as_view(), name="login"),
    path("logout/", PKILogoutView.as_view(), name="logout"),
    path(
        "",
        views.dashboard,
        name="dashboard",
    ),
]
