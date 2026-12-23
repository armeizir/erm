from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView, LogoutView
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache

from .access_control import (
    ROLES,
    REGISTRY_ROLES,
    require_roles,
    require_separation_of_duties,
)


PKI_SESSION_AGE = 1800


class PKIAuthenticationForm(AuthenticationForm):

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)

        try:
            roles = require_roles(user, *ROLES)
            require_separation_of_duties(roles)

            if roles.intersection(REGISTRY_ROLES):
                if not user.is_staff:
                    raise PermissionDenied

        except PermissionDenied:
            raise ValidationError(
                "Akun tidak memiliki akses PKI.",
                code="pki_access_denied",
            )


@method_decorator(never_cache, name="dispatch")
class PKILoginView(LoginView):

    template_name = "pki/login.html"
    authentication_form = PKIAuthenticationForm
    redirect_authenticated_user = False

    def dispatch(self, request, *args, **kwargs):
        if not getattr(settings, "PKI_LAB_ONLY", False):
            raise PermissionDenied

        return super().dispatch(
            request, *args, **kwargs
        )

    def get_success_url(self):
        # Redirect only to the PKI dashboard.
        return reverse("pki:dashboard")

    def form_valid(self, form):
        response = super().form_valid(form)

        self.request.session.cycle_key()
        self.request.session.set_expiry(PKI_SESSION_AGE)
        self.request.session["pki_dedicated_login"] = True

        return response


@method_decorator(never_cache, name="dispatch")
class PKILogoutView(LogoutView):

    http_method_names = ["post", "options"]

    def dispatch(self, request, *args, **kwargs):
        if not getattr(settings, "PKI_LAB_ONLY", False):
            raise PermissionDenied

        return super().dispatch(
            request, *args, **kwargs
        )

    def get_success_url(self):
        return reverse("pki:login")
