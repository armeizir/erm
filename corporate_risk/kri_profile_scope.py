from django.contrib.admin import SimpleListFilter
from . import kri_manual as manual


def profiles():
    risks = manual.risks()
    summary_model = risks.model._meta.get_field(
        "summary"
    ).remote_field.model

    ids = risks.order_by().values_list(
        "summary_id", flat=True
    ).distinct()

    return summary_model.objects.filter(
        pk__in=ids
    ).order_by("-pk")


def selected_profile(value=None):
    qs = profiles()

    if value in (None, ""):
        return qs.first()

    try:
        return qs.filter(pk=int(value)).first()
    except (TypeError, ValueError):
        return None


def filter_profile(queryset, value=None):
    profile = selected_profile(value)

    if profile is None:
        return queryset.none()

    return queryset.filter(risk__summary_id=profile.pk)


class KRIProfileFilter(SimpleListFilter):
    title = "Versi Profil Risiko"
    parameter_name = "profile"

    def lookups(self, request, model_admin):
        return [
            (str(p.pk), p.judul)
            for p in profiles()
        ]

    def queryset(self, request, queryset):
        return filter_profile(queryset, self.value())

    def choices(self, changelist):
        for i, choice in enumerate(super().choices(changelist)):
            if i == 0:
                profile = selected_profile()
                choice["display"] = (
                    f"Default: {profile.judul}"
                    if profile else "Versi terbaru"
                )
            yield choice


from django.http import Http404
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode


def request_profile(request):
    value = request.GET.get("profile")
    profile = selected_profile(value)
    if value and profile is None:
        raise Http404("Versi profil risiko tidak tersedia.")
    return profile


def filter_request(queryset, request):
    profile = request_profile(request)
    return queryset.filter(
        risk__summary_id=profile.pk
    ) if profile else queryset.none()


def profile_context(request):
    profile = request_profile(request)
    return {
        "profile_choices": list(profiles()),
        "selected_profile_id": profile.pk if profile else None,
    }


def profile_url(url, request):
    profile = request_profile(request)
    if not url or not profile:
        return url
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["profile"] = str(profile.pk)
    return urlunsplit(parts._replace(query=urlencode(query)))
