import json

from django.contrib.auth.decorators import permission_required
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.utils.cache import add_never_cache_headers

from corporate_risk.models import RiskMetric
from risk.models import ProfilRisikoKorporatItem, ProfilRisikoKorporatSumber
from riskproject.admin_site import risk_admin_site
from .forms import BindingForm, BoundaryForms, MappingForms, StatementForm, VersionForm
from .mapping_services import mapping_inventory, month_window
from .binding_services import binding_rows, check_version_bindings, validate_binding
from .evaluation_services import evaluation_period, evaluation_inventory
from .models import (RiskAppetiteApproval, RiskAppetiteBinding, RiskAppetiteBoundary,
                     RiskAppetiteMapping, RiskAppetiteStatement, RiskAppetiteVersion)

MENU = {"dashboard": "Risk Appetite Dashboard", "statements": "Risk Appetite Statement",
        "boundaries": "Risk Capacity & Boundaries", "mapping": "RAS & KRI Mapping",
        "evaluation": "RAF Evaluation Workspace", "breaches": "Breach Monitoring", "audit": "Approval & Audit Trail"}
STEPS = {"Draft": ("Review", "change_riskappetiteversion"), "Review": ("Approval", "review_policy"),
         "Approval": ("Effective", "approve_policy")}


def owner_groups(user):
    groups = Group.objects.filter(organization_unit_mappings__aktif=True).distinct()
    if user.is_superuser:
        return groups
    return groups.filter(pk__in=user.groups.values("pk"))


def versions(user):
    if not user.is_active or not user.is_staff:
        raise PermissionDenied
    query = RiskAppetiteVersion.objects.select_related("statement", "statement__owner")
    return query if user.is_superuser else query.filter(statement__owner__in=owner_groups(user))


def permit(user, permission):
    if not (user.is_active and user.is_staff and user.has_perm("risk_appetite." + permission)):
        raise PermissionDenied


def page(request, template, **context):
    return render(request, "risk_appetite/" + template, {
        **risk_admin_site.each_context(request), "menu": MENU, **context})


def record(version, actor, action):
    from .authorization_services import document_fingerprint
    snapshot = {"document_fingerprint": document_fingerprint(version.document), "policy": RiskAppetiteVersion.objects.filter(pk=version.pk).values().get(),
                "boundaries": list(version.boundaries.values()), "mappings": list(version.mappings.values()),
                "bindings": list(binding_rows(version).values())}
    version.events.create(actor=actor, action=action, snapshot=json.loads(json.dumps(snapshot, cls=DjangoJSONEncoder)))


@permission_required("risk_appetite.view_riskappetiteversion", raise_exception=True)
def section(request, slug="dashboard"):
    if slug not in MENU:
        raise Http404
    items = versions(request.user)
    today = timezone.localdate()
    if slug == "evaluation":
        if not request.user.is_active or not request.user.is_staff:
            raise PermissionDenied
        if request.method not in ("GET", "HEAD"):
            return HttpResponseNotAllowed(["GET", "HEAD"])
        try:
            start, cutoff = evaluation_period(request.GET.get("period"), today)
        except (ValueError, OverflowError):
            return HttpResponseBadRequest("Periode tidak valid. Gunakan YYYY-MM, tidak di masa depan.")
        response = page(request, "evaluation.html", title=MENU[slug], period=start.strftime("%Y-%m"),
                        cutoff=cutoff, **evaluation_inventory(request.user, items, owner_groups(request.user), start, cutoff))
        add_never_cache_headers(response)
        return response
    if slug == "mapping":
        if not request.user.is_active or not request.user.is_staff:
            raise PermissionDenied
        if request.method not in ("GET", "HEAD"):
            return HttpResponseNotAllowed(["GET", "HEAD"])
        try:
            start, cutoff = month_window(request.GET.get("period"), today)
        except (ValueError, OverflowError):
            return HttpResponseBadRequest("Periode tidak valid. Gunakan YYYY-MM, tidak di masa depan.")
        response = page(request, "mapping.html", title=MENU[slug], period=start.strftime("%Y-%m"),
                        cutoff=cutoff, **mapping_inventory(request.user, items, owner_groups(request.user), start, cutoff))
        add_never_cache_headers(response)
        return response
    metrics = RiskMetric.objects.filter(is_active=True)
    if not request.user.is_superuser:
        metrics = metrics.filter(corporate_risk_item__relasi_unit__unit_bisnis__in=owner_groups(request.user)).distinct()
    return page(request, "section.html", title=MENU[slug], slug=slug, items=items.order_by("statement__code", "-number"),
                effective=items.filter(status="Effective", start__lte=today, end__gte=today).count(),
                metrics=metrics, bounds=RiskAppetiteBoundary.objects.filter(version__in=items),
                maps=RiskAppetiteMapping.objects.filter(version__in=items),
                events=RiskAppetiteApproval.objects.filter(version__in=items).order_by("-pk"))


@permission_required("risk_appetite.view_riskappetiteversion", raise_exception=True)
@transaction.atomic
def editor(request, pk=None):
    item = get_object_or_404(versions(request.user).select_for_update(), pk=pk) if pk else RiskAppetiteVersion()
    can_edit = item.status == "Draft" and request.user.has_perm("risk_appetite.change_riskappetiteversion")
    if not pk or request.method == "POST":
        permit(request.user, "change_riskappetiteversion")
        if not pk:
            permit(request.user, "add_riskappetitestatement")
        if not can_edit:
            raise PermissionDenied
    data = request.POST if request.method == "POST" else None
    master = None if pk else StatementForm(data)
    groups = owner_groups(request.user)
    if master:
        master.fields["owner"].queryset = groups
    owner_id = item.statement.owner_id if pk else (data.get("owner") if data else None)
    if owner_id is not None:
        groups = groups.filter(pk=owner_id) if str(owner_id).isdecimal() else groups.none()
    form = VersionForm(data, instance=item)
    from .authorization_services import authorization_valid
    from .models import RiskAppetiteAuthorization
    from django.db.models import Q
    grants = [a for a in RiskAppetiteAuthorization.objects.filter(owner__in=groups)
              if authorization_valid(a, a.start, a.end)]
    form.fields["document"].queryset = form.fields["document"].queryset.filter(
        Q(unit_pemilik__access_group_mappings__group__in=groups,
          unit_pemilik__access_group_mappings__aktif=True) |
        Q(pk__in=[a.document_id for a in grants if a.kind == 'corporate_policy'])).distinct()
    bounds = BoundaryForms(data, instance=item)
    maps = MappingForms(data, instance=item)
    risks = ProfilRisikoKorporatItem.objects.all()
    risks = risks.filter(relasi_unit__unit_bisnis__in=groups).distinct()
    year = data.get("year") if data is not None else item.year
    if year is not None and str(year).isascii() and str(year).isdecimal() and len(str(year)) <= 4:
        risks = risks.filter(summary__tahun=int(year))
    sources = ProfilRisikoKorporatSumber.objects.filter(risiko_korporat__in=risks)
    sources = sources.filter(Q(reassessment_item__unit_bisnis__in=groups,
                               reassessment_item__summary__unit_bisnis__in=groups) |
                             Q(pk__in=[a.source_id for a in grants if a.kind == 'cross_unit']))
    if year is not None and str(year).isascii() and str(year).isdecimal() and len(str(year)) <= 4:
        sources = sources.filter(reassessment_item__summary__tahun=int(year))
    for row in maps:
        row.fields["risk"].queryset = risks
        row.fields["metric"].queryset = RiskMetric.objects.filter(is_active=True, corporate_risk_item__in=risks)
        row.fields["kri"].queryset = sources
    revision = item.events.order_by("-pk").values_list("pk", flat=True).first() if pk else None
    if data is not None and pk and data.get("revision") != str(revision):
        return HttpResponseBadRequest("Draf telah berubah. Muat ulang sebelum menyimpan.")
    if data is not None and all([master is None or master.is_valid(), form.is_valid(), bounds.is_valid(), maps.is_valid()]):
        from .authorization_services import policy_authorization, cross_unit_authorization
        if master:
            item.statement = master.instance
        try:
            policy_authorization(item, item.start, item.end)
            for row in maps:
                data_row = row.cleaned_data
                if data_row and not data_row.get('DELETE') and data_row.get('kri'):
                    cross_unit_authorization(item, data_row['kri'], item.start, item.end)
        except ValidationError as exc:
            return HttpResponseBadRequest('; '.join(exc.messages))
        if master:
            item.statement = master.save()
            item.number = 1
        item.author = request.user
        form.save()
        bounds.save()
        maps.save()
        record(item, request.user, "Edit" if pk else "Draft")
        return redirect("raf-detail", pk=item.pk)
    step = STEPS.get(item.status)
    return page(request, "editor.html", title=str(item) if pk else "Tambah RAS", master=master, form=form,
                collections=[("Batas risiko", bounds), ("Mapping risiko", maps)], item=item, editable=can_edit, revision=revision,
                step=step[0] if pk and step and request.user.has_perm("risk_appetite."+step[1]) else None)


@require_POST
@permission_required("risk_appetite.view_riskappetiteversion", raise_exception=True)
@transaction.atomic
def transition(request, pk, action):
    item = get_object_or_404(versions(request.user).select_for_update(), pk=pk)
    statement = RiskAppetiteStatement.objects.select_for_update().get(pk=item.statement_id)
    if action == "revise":
        permit(request.user, "change_riskappetiteversion")
        if item.status != "Effective" or statement.versions.filter(status__in=STEPS).exists():
            return HttpResponseBadRequest("Revisi belum tersedia.")
        previous = item
        item = RiskAppetiteVersion.objects.get(pk=pk)
        item.pk = None
        item.status = "Draft"
        item.author = request.user
        item.number = statement.versions.latest("number").number + 1
        item.save()
        old_bindings = list(binding_rows(previous).values('boundary_id', 'mapping_id', 'source_kind', 'rationale'))
        remap = {}
        for name, rows in [('boundary', previous.boundaries.all()), ('mapping', previous.mappings.all())]:
            for row in rows:
                old_pk = row.pk
                row.pk = None
                row.version = item
                row.save()
                remap[name, old_pk] = row.pk
        for binding in old_bindings:
            RiskAppetiteBinding.objects.create(boundary_id=remap['boundary', binding['boundary_id']],
                mapping_id=remap['mapping', binding['mapping_id']], source_kind=binding['source_kind'], rationale=binding['rationale'])
    elif action == "withdraw" and item.status == "Draft":
        permit(request.user, "delete_riskappetiteversion")
        item.status = "Withdrawn"
        item.save(update_fields=["status"])
    else:
        step = STEPS.get(item.status)
        if not step or action != step[0]:
            return HttpResponseBadRequest("Transisi tidak sesuai status.")
        permit(request.user, step[1])
        if action in ("Approval", "Effective") and item.events.filter(actor=request.user, action__in=["Draft", "Edit", "revise", "BindingAdd", "BindingRemove"]).exists():
            raise PermissionDenied
        try:
            from .authorization_services import policy_authorization
            from .workspace_services import consistency_errors
            policy_authorization(item, item.start, item.end, strict=True)
            check_version_bindings(item)
            from collections import defaultdict
            bound_groups = defaultdict(list)
            for binding in binding_rows(item):
                bound_groups[binding.mapping_id, binding.source_kind].append(binding.boundary)
            for bound_group in bound_groups.values():
                if len(bound_group) == 4 and len({b.kind for b in bound_group}) == 4:
                    errors = consistency_errors(bound_group)
                    if errors:
                        raise ValidationError(errors)
        except ValidationError as exc:
            return HttpResponseBadRequest('Binding tidak valid: ' + '; '.join(exc.messages))
        if action == "Effective":
            if item.events.filter(action="Approval", actor=request.user).exists():
                raise PermissionDenied
            if not item.start <= timezone.localdate() <= item.end:
                return HttpResponseBadRequest("Di luar periode berlaku.")
            for prior in statement.versions.filter(status="Effective"):
                prior.status = "Superseded"
                prior.save(update_fields=["status"])
                record(prior, request.user, "Superseded")
        if action == "Review":
            required = {kind for kind, label in RiskAppetiteBoundary._meta.get_field("kind").choices}
            if required.difference(item.boundaries.values_list("kind", flat=True)) or not item.mappings.exists():
                return HttpResponseBadRequest("Lengkapi keempat jenis batas dan mapping risiko dahulu.")
        item.status = action
        item.save(update_fields=["status"])
    record(item, request.user, action)
    return redirect("raf-detail", pk=item.pk)


@permission_required("risk_appetite.view_riskappetiteversion", raise_exception=True)
@transaction.atomic
def bindings(request, pk):
    if not request.user.is_active or not request.user.is_staff:
        raise PermissionDenied
    if request.method not in ('GET', 'HEAD', 'POST'):
        return HttpResponseNotAllowed(['GET', 'HEAD', 'POST'])
    item = get_object_or_404(versions(request.user).select_for_update(), pk=pk)
    editable = item.status == 'Draft' and request.user.has_perm('risk_appetite.change_riskappetiteversion')
    revision = item.events.order_by('-pk').values_list('pk', flat=True).first()
    form = BindingForm(version=item)
    if request.method == 'POST':
        if not editable:
            raise PermissionDenied
        if request.POST.get('revision') != str(revision):
            return HttpResponseBadRequest('Draf telah berubah. Muat ulang sebelum menyimpan binding.')
        if request.POST.get('action') == 'remove':
            raw = request.POST.get('binding', '')
            if not raw.isascii() or not raw.isdecimal() or len(raw) > 18:
                return HttpResponseBadRequest('ID binding tidak valid.')
            row = get_object_or_404(binding_rows(item), pk=int(raw))
            row.delete()
            record(item, request.user, 'BindingRemove')
            return redirect('raf-bindings', pk=item.pk)
        if request.POST.get('action') != 'add':
            return HttpResponseBadRequest('Aksi binding tidak valid.')
        form = BindingForm(request.POST, version=item)
        if form.is_valid():
            form.save()
            record(item, request.user, 'BindingAdd')
            return redirect('raf-bindings', pk=item.pk)
    rows = []
    for row in binding_rows(item):
        try:
            validate_binding(row)
            issue = ''
        except ValidationError as exc:
            issue = '; '.join(exc.messages)
        rows.append({'binding': row, 'issue': issue})
    bound_ids = {r['binding'].boundary_id for r in rows if not r['issue']}
    unbound = [b for b in item.boundaries.order_by('pk') if b.pk not in bound_ids]
    response = page(request, 'bindings.html', title='Explicit Boundary Binding', item=item,
                    rows=rows, unbound=unbound, form=form, editable=editable, revision=revision)
    add_never_cache_headers(response)
    return response
