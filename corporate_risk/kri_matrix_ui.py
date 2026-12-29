from django.contrib.admin import SimpleListFilter
from django.contrib.admin.views.main import ChangeList
from .kri_profile_scope import KRIProfileFilter, filter_profile

BPO_LABELS = {
    "AGA": "BID AGA",
    "BES": "UB BES",
    "INFRA": "UB INFRA",
    "K3L": "BID K3L",
    "KEU": "BID KEU",
    "KITRAN": "UB KITRAN",
    "OPS": "BID OPS",
    "RENKIN": "BID RENKIN",
}


def scoped_rows(request, model_admin):
    return filter_profile(
        model_admin.get_queryset(request),
        request.GET.get("profile"),
    )


class MatrixProfileFilter(KRIProfileFilter):
    def choices(self, changelist):
        remove = [
            "profile", "risk__", "proposer__",
            "domain__", "frequency__", "p", "all"
        ]

        for i, choice in enumerate(super().choices(changelist)):
            params = {}
            if i:
                params["profile"] = self.lookup_choices[i-1][0]

            choice["query_string"] = changelist.get_query_string(
                params, remove=remove
            )
            yield choice


class MatrixRiskFilter(SimpleListFilter):
    title = "Risiko Korporat"
    parameter_name = "risk__id__exact"

    def lookups(self, request, model_admin):
        rows = scoped_rows(request, model_admin)
        risks = rows.order_by(
            "risk__no_risiko", "risk_id"
        ).values_list(
            "risk_id",
            "risk__no_risiko",
            "risk__peristiwa_risiko"
        ).distinct()

        return [
            (str(pk), f"#{no} — {event}")
            for pk, no, event in risks
        ]

    def queryset(self, request, queryset):
        if self.value():
            if not self.value().isdigit():
                return queryset.none()

            return queryset.filter(risk_id=int(self.value()))

        return queryset


class MatrixBPOFilter(SimpleListFilter):
    title = "Unit BPO"
    parameter_name = "proposer__exact"

    def lookups(self, request, model_admin):
        values = scoped_rows(
            request, model_admin
        ).order_by("proposer").values_list(
            "proposer", flat=True
        ).distinct()

        return [
            (value, BPO_LABELS.get(value, value))
            for value in values if value
        ]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(proposer=self.value())

        return queryset


class MatrixFrequencyFilter(SimpleListFilter):
    title = "Frekuensi"
    parameter_name = "frequency__exact"

    def lookups(self, request, model_admin):
        values = scoped_rows(
            request, model_admin
        ).order_by("frequency").values_list(
            "frequency", flat=True
        ).distinct()

        return [(v, v) for v in values if v]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(frequency=self.value())

        return queryset


class MatrixPageSizeFilter(SimpleListFilter):
    title = "Indikator per halaman"
    parameter_name = "page_size"

    def lookups(self, request, model_admin):
        return [("25", "25"), ("50", "50"), ("100", "100")]

    def queryset(self, request, queryset):
        return queryset


class MatrixChangeList(ChangeList):
    def get_results(self, request):
        size = request.GET.get("page_size", "50")
        self.list_per_page = (
            int(size) if size in ("25", "50", "100") else 50
        )

        return super().get_results(request)
