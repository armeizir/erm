"""Scoped BPO editing and atomic submission of the latest KRI profile."""

import re
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render

from . import kri_kqr_views as kqr
from . import kri_workflow as wf
from . import kri_takeout as takeout
from . import kri_takeout_state as take
from . import kri_profile_scope as ps
from .kri_quality import severity_checks


def current_profile(row):
    latest = ps.selected_profile()
    return bool(latest and row.risk.summary_id == latest.pk)


def may_edit(user, row):
    return bool(
        wf.bpo(user, row)
        and current_profile(row)
        and wf.can_edit(row)
    )


def parse_selection(values):
    if not values or len(values) > 50:
        raise ValidationError("Pilih 1 sampai 50 indikator.")

    selected = {}

    for value in values:
        match = re.fullmatch(
            r"([1-9][0-9]*):([0-9a-f]{64})",
            str(value)
        )

        if not match:
            raise ValidationError("Pilihan indikator tidak valid.")

        pk = int(match.group(1))

        if pk in selected:
            raise ValidationError("Indikator dipilih lebih dari sekali.")

        selected[pk] = match.group(2)

    return selected


@transaction.atomic
def submit_batch(user, queryset, values, reason, confirmed):

    if not wf.staff(user) or not user.has_perm(wf.SUBMIT):
        raise PermissionDenied

    if not confirmed:
        raise ValidationError("Konfirmasi pengajuan BPO wajib.")

    reason = str(reason or "").strip()

    if not reason or len(reason) > 1500:
        raise ValidationError(
            "Catatan pengajuan wajib, maksimum 1500 karakter."
        )

    selected = parse_selection(values)

    rows = list(
        queryset.filter(pk__in=selected)
        .order_by("pk")
        .select_for_update()
    )

    if {r.pk for r in rows} != set(selected):
        raise PermissionDenied

    for row in rows:
        if not current_profile(row) or not wf.bpo(user, row):
            raise PermissionDenied

    for row in rows:
        wf.transition(
            user,
            row.pk,
            "submit",
            reason,
            selected[row.pk]
        )

    return len(rows)


def edit_form(row, group, data=None):
    form = kqr.EditForm(row, data)

    approval, _ = take.approval(row, group)

    locked = bool(approval)

    try:
        takeout.guard(group)
    except ValidationError:
        locked = True

    if locked:
        field = form.fields["weight"]
        field.disabled = True
        field.required = False
        form.initial["weight"] = None
        field.help_text = (
            "Bobot sumber dikunci karena persetujuan "
            "atau status kelompok. Hubungi MRK."
        )

    return form


def edit(admin, request, pk):
    from . import kri_workflow_views as wv

    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])

    allowed = wv.scope(request.user)

    row = get_object_or_404(allowed, pk=pk)

    if not may_edit(request.user, row):
        raise PermissionDenied

    group = take.group_rows(row)

    data = request.POST if request.method == "POST" else None

    form = edit_form(row, group, data)

    quality = None

    def examine(obj):
        return severity_checks(
            obj,
            allowed.filter(risk_id=obj.risk_id)
        )

    if request.method == "POST" and form.is_valid():

        action = request.POST.get("action")

        if action == "review":
            quality = examine(
                kqr.candidate(row, form.cleaned_data)
            )

        elif action == "save":
            try:
                with transaction.atomic():

                    locked_group = take.group_rows(row, lock=True)

                    current = next(
                        (r for r in locked_group if r.pk == pk),
                        None
                    )

                    if current is None or not may_edit(
                        request.user, current
                    ):
                        raise PermissionDenied

                    if kqr.token(current) != form.cleaned_data["token"]:
                        raise ValidationError(
                            "Data berubah. Muat ulang halaman."
                        )

                    fresh = edit_form(
                        current, locked_group, request.POST
                    )

                    if not fresh.is_valid():
                        raise ValidationError(
                            "Data berubah atau isian tidak valid."
                        )

                    if (
                        fresh.fields["weight"].disabled
                        != form.fields["weight"].disabled
                    ):
                        raise ValidationError(
                            "Status pembobotan berubah. Muat ulang."
                        )

                    cleaned = fresh.cleaned_data

                    if fresh.fields["weight"].disabled:
                        cleaned["weight"] = None

                    obj = kqr.revised(
                        current, cleaned, request.user
                    )

                    if obj is not None:
                        obj.full_clean()
                        obj.save(
                            update_fields=[
                                *kqr.MUTABLE,
                                "source_notes"
                            ]
                        )

            except (ValidationError, DatabaseError) as exc:
                form.add_error(
                    None,
                    "; ".join(exc.messages)
                    if isinstance(exc, ValidationError)
                    else "Database sibuk. Perubahan tidak disimpan."
                )

            else:
                messages.success(
                    request, "Revisi draft BPO tersimpan."
                )

                return redirect(
                    kqr.route(admin, "workflow_detail", pk)
                )

        else:
            raise ValidationError("Aksi tidak valid.")

    request.current_app = admin.admin_site.name

    return render(
        request,
        kqr.BASE + "bpo_edit.html",
        dict(
            admin.admin_site.each_context(request),
            opts=kqr.D._meta,
            title="Lengkapi KRI — " + row.code,
            row=row,
            form=form,
            quality=quality,
            back=kqr.route(
                admin, "workflow_detail", row.pk
            ),
            history=reversed(
                (row.source_notes or {}).get("draft_history", [])
            ),
        )
    )
