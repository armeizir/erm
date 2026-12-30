from django import forms
from django.apps import apps
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponseNotAllowed
from django.shortcuts import redirect
from django.template.response import TemplateResponse

from .inherent_models import InherentRiskJustification
from .inherent_assessment import (
    assessment_hash,
    edit_token,
    level_label,
)


class JustificationForm(forms.Form):
    risk_id = forms.IntegerField(widget=forms.HiddenInput)
    revision = forms.CharField(widget=forms.HiddenInput)

    likelihood = forms.CharField(
        label="Justifikasi Kemungkinan",
        required=False,
        max_length=1600,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    impact = forms.CharField(
        label="Justifikasi Dampak",
        required=False,
        max_length=1600,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    reference = forms.CharField(
        label="Referensi Analisis",
        required=False,
        max_length=250,
    )

    confirm = forms.BooleanField(
        label="Saya telah meninjau penilaian risiko ini.",
        required=True,
    )


def justification_editor(admin, request, pk, sid):
    if not request.user.is_superuser:
        raise PermissionDenied

    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])

    Risk = apps.get_model("risk", "ProfilRisikoKorporatItem")

    with transaction.atomic():
        book, section = admin.block_scope(
            request, pk, sid, request.method == "POST"
        )

        if section.code != "2.2.2":
            raise Http404

        if str(book.profile.status).lower() != "draft":
            raise PermissionDenied(
                "Justifikasi hanya dapat diubah pada profil draft."
            )

        risks = Risk.objects.filter(
            summary_id=book.profile_id
        ).order_by("no_risiko", "pk")

        if request.method == "POST":
            form = JustificationForm(request.POST)

            if form.is_valid():
                data = form.cleaned_data

                risk = risks.select_for_update().filter(
                    pk=data["risk_id"]
                ).first()

                if risk is None:
                    raise Http404

                note = (
                    InherentRiskJustification.objects
                    .select_for_update()
                    .filter(risk=risk)
                    .first()
                )

                if data["revision"] != edit_token(risk, note):
                    messages.error(
                        request,
                        "Data berubah. Periksa kembali sebelum menyimpan."
                    )
                else:
                    InherentRiskJustification.objects.update_or_create(
                        risk=risk,
                        defaults={
                            "likelihood": data["likelihood"].strip(),
                            "impact": data["impact"].strip(),
                            "reference": data["reference"].strip(),
                            "assessment_hash": assessment_hash(risk),
                            "updated_by": request.user,
                        },
                    )
                    messages.success(
                        request,
                        "Justifikasi tersimpan pada risiko sumber. "
                        "Snapshot buku lama tidak diubah."
                    )
            else:
                messages.error(
                    request,
                    "Input atau konfirmasi belum valid."
                )

            return redirect(request.path)

        notes = {
            n.risk_id: n
            for n in InherentRiskJustification.objects.filter(
                risk__in=risks
            )
        }

        entries = []

        for risk in risks:
            note = notes.get(risk.pk)

            entries.append({
                "risk": risk,
                "level": level_label(risk),
                "stale": bool(
                    note
                    and note.assessment_hash != assessment_hash(risk)
                ),
                "form": JustificationForm(auto_id=f"id_{risk.pk}_%s", initial={
                    "risk_id": risk.pk,
                    "revision": edit_token(risk, note),
                    "likelihood": note.likelihood if note else "",
                    "impact": note.impact if note else "",
                    "reference": note.reference if note else "",
                }),
            })

    response = TemplateResponse(
        request,
        "admin/risk_book/inherent_editor.html",
        {
            **admin.admin_site.each_context(request),
            "title": "Justifikasi Penilaian Risiko Inheren",
            "book": book,
            "entries": entries,
            "back_url": admin.builder_url(pk, sid),
        },
    )
    response["Cache-Control"] = "private, no-store"
    return response
