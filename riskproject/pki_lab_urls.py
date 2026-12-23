from pki.secure_admin import pki_admin_site
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    path(
        "",
        RedirectView.as_view(
            pattern_name="pki:dashboard",
            permanent=False,
        ),
    ),
    path("admin/", pki_admin_site.urls),
    path("pki/", include("pki.urls")),
]
