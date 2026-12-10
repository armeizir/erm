"""Local RAF authorization, simulation, initialization and snapshot workspaces."""
from django import forms
from django.contrib.auth.decorators import permission_required
from django.db.models import Q
from django.db import DatabaseError
from django.core.exceptions import ValidationError
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.views.decorators.csrf import csrf_protect
from smt.models import Document
from .authorization_services import check_actor, request_authorization, decide_authorization, authorization_valid, digest
from .evaluation_services import evaluation_period
from .mapping_services import period_end
from .models import RiskAppetiteAuthorization, RiskAppetiteMapping, RiskAppetiteSnapshot
from .views import page, owner_groups, versions
from .workspace_services import version_preview, what_if, create_snapshot
from .history_services import scoped_snapshots, require_snapshot_access, readable_snapshots, snapshot_trend


def scoped_authorizations(user):
    query = RiskAppetiteAuthorization.objects.select_related('owner', 'provider', 'document', 'requester').prefetch_related('events__actor')
    if not user.is_superuser:
        groups = owner_groups(user)
        query = query.filter(Q(owner__in=groups) | Q(provider__in=groups) | Q(kind='corporate_policy',
            document__unit_pemilik__access_group_mappings__group__in=groups,
            document__unit_pemilik__access_group_mappings__aktif=True)).distinct()
    return query


class AuthorizationForm(forms.ModelForm):
    class Meta:
        model = RiskAppetiteAuthorization
        fields = ['kind', 'owner', 'provider', 'source', 'document', 'start', 'end', 'evidence', 'rationale']
        widgets = {name: forms.DateInput(attrs={'type': 'date'}) for name in ('start', 'end')}

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from django.contrib.auth.models import Group
        from risk.models import ProfilRisikoKorporatSumber
        self.fields['owner'].queryset = owner_groups(user)
        self.fields['provider'].queryset = Group.objects.filter(organization_unit_mappings__aktif=True).distinct()
        self.fields['document'].queryset = Document.objects.filter(status='active').order_by('nomor')
        if not user.has_perm('smt.view_document'):
            self.fields['document'].queryset = self.fields['document'].queryset.filter(
                unit_pemilik__access_group_mappings__group__in=owner_groups(user),
                unit_pemilik__access_group_mappings__aktif=True).distinct()
        self.fields['source'].queryset = ProfilRisikoKorporatSumber.objects.filter(
            risiko_korporat__relasi_unit__unit_bisnis__in=owner_groups(user),
            reassessment_item__is_active=True).distinct()


@permission_required('risk_appetite.view_riskappetiteauthorization', raise_exception=True)
@csrf_protect
def authorization_register(request):
    check_actor(request.user, 'view_riskappetiteauthorization')
    if request.method not in ('GET', 'HEAD', 'POST'):
        return HttpResponseNotAllowed(['GET', 'HEAD', 'POST'])
    form = AuthorizationForm(request.user, request.POST if request.method == 'POST' else None)
    if request.method == 'POST':
        check_actor(request.user, 'add_riskappetiteauthorization')
        if form.is_valid():
            try:
                request_authorization(request.user, **form.cleaned_data)
                return redirect('raf-authorizations')
            except ValidationError as exc:
                form.add_error(None, exc)
            except DatabaseError:
                return HttpResponse('Data berubah atau database sedang sibuk. Muat ulang sebelum mencoba kembali.', status=409)
    today = timezone.localdate()
    entries = [{'authorization': a, 'valid': authorization_valid(a, today, today)}
               for a in scoped_authorizations(request.user).order_by('-pk')]
    response = page(request, 'authorizations.html', title='Authorization Register', entries=entries, form=form)
    add_never_cache_headers(response)
    return response


@permission_required('risk_appetite.view_riskappetiteauthorization', raise_exception=True)
@csrf_protect
def authorization_action(request, pk):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    check_actor(request.user, 'view_riskappetiteauthorization')
    auth = get_object_or_404(scoped_authorizations(request.user), pk=pk)
    try:
        decide_authorization(request.user, auth.pk, request.POST.get('action'), request.POST.get('evidence', ''))
    except ValidationError as exc:
        return HttpResponseBadRequest('; '.join(exc.messages))
    except DatabaseError:
        return HttpResponse('Keputusan belum tersimpan. Muat ulang sebelum mencoba kembali.', status=409)
    return redirect('raf-authorizations')


class ScenarioForm(forms.Form):
    mapping = forms.ModelChoiceField(queryset=RiskAppetiteMapping.objects.none())
    source_kind = forms.ChoiceField(choices=[('metric_actual', 'Risk Metric'), ('mrr_kri', 'KRI MRR')])
    observed = forms.DecimalField(label='Nilai hipotetis (bukan aktual)', max_digits=28, decimal_places=6)
    evidence = forms.CharField(label='Sumber / alasan skenario', max_length=2000, widget=forms.Textarea(attrs={'rows': 2}))
    appetite = forms.DecimalField(required=False, max_digits=28, decimal_places=6, label='Appetite hipotetis')
    tolerance = forms.DecimalField(required=False, max_digits=28, decimal_places=6, label='Tolerance hipotetis')
    limit = forms.DecimalField(required=False, max_digits=28, decimal_places=6, label='Limit hipotetis')
    capacity = forms.DecimalField(required=False, max_digits=28, decimal_places=6, label='Capacity hipotetis')

    def __init__(self, version, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['mapping'].queryset = version.mappings.all()


@permission_required('risk_appetite.view_riskappetiteversion', raise_exception=True)
@csrf_protect
def simulation(request, pk=None):
    check_actor(request.user, 'view_riskappetiteversion')
    if request.method not in ('GET', 'HEAD', 'POST'):
        return HttpResponseNotAllowed(['GET', 'HEAD', 'POST'])
    items = versions(request.user).order_by('statement__code', '-number')
    version = get_object_or_404(items, pk=pk) if pk else None
    try:
        start, _ = evaluation_period(request.GET.get('period', '2026-08'), timezone.localdate())
    except (ValueError, OverflowError):
        return HttpResponseBadRequest('Periode tidak valid.')
    cutoff = period_end(start)
    form, preview, scenario = None, None, None
    if version:
        preview = version_preview(request.user, version, start, cutoff)
        form = ScenarioForm(version, request.POST if request.method == 'POST' else None)
        if request.method == 'POST' and form.is_valid():
            data = form.cleaned_data
            try:
                scenario = what_if(request.user, version, data['mapping'].pk, data['source_kind'], data['observed'],
                    {k.title(): data[k] for k in ('appetite', 'tolerance', 'limit', 'capacity') if data[k] is not None}, start, cutoff)
            except (ValidationError, ValueError) as exc:
                form.add_error(None, exc)
    elif request.method == 'POST':
        return HttpResponseBadRequest('Pilih versi RAS untuk simulasi.')
    response = page(request, 'simulation.html', title='RAS Initialization & Simulation', items=items,
                    item=version, period=start.strftime('%Y-%m'), preview=preview, form=form, scenario=scenario)
    add_never_cache_headers(response)
    return response


@permission_required('risk_appetite.view_riskappetitesnapshot', raise_exception=True)
@csrf_protect
def snapshots(request):
    check_actor(request.user, 'view_riskappetitesnapshot')
    if request.method not in ('GET', 'HEAD', 'POST'):
        return HttpResponseNotAllowed(['GET', 'HEAD', 'POST'])
    items = versions(request.user)
    if request.method == 'POST':
        try:
            start, _ = evaluation_period(request.POST.get('period', ''), timezone.localdate())
            raw_id = request.POST.get('version', '')
            if not raw_id.isascii() or not raw_id.isdecimal() or len(raw_id) > 18:
                raise ValueError('Versi tidak valid.')
            version = get_object_or_404(items, pk=int(raw_id))
            snapshot = create_snapshot(request.user, version.pk, start)
        except (ValidationError, ValueError, OverflowError) as exc:
            return HttpResponseBadRequest('; '.join(exc.messages) if isinstance(exc, ValidationError) else str(exc))
        except DatabaseError:
            return HttpResponse('Snapshot belum tersimpan. Muat ulang sebelum mencoba kembali.', status=409)
        return redirect('raf-snapshot', pk=snapshot.pk)
    response = page(request, 'snapshots.html', title='Evaluation Snapshot & History', items=items.filter(status='Effective'),
        snapshots=list(readable_snapshots(request.user, scoped_snapshots(request.user).order_by('-period', '-pk'))))
    add_never_cache_headers(response)
    return response


@permission_required('risk_appetite.view_riskappetitesnapshot', raise_exception=True)
def snapshot_detail(request, pk):
    check_actor(request.user, 'view_riskappetitesnapshot')
    if request.method not in ('GET', 'HEAD'):
        return HttpResponseNotAllowed(['GET', 'HEAD'])
    snapshot = get_object_or_404(scoped_snapshots(request.user), pk=pk)
    require_snapshot_access(request.user, snapshot)
    integrity = digest(snapshot.payload) == snapshot.digest
    if request.GET.get('export') == 'json':
        if not integrity:
            return HttpResponse('Integritas snapshot gagal.', status=409)
        from django.http import JsonResponse
        response = JsonResponse({'id': snapshot.pk, 'digest': snapshot.digest, 'payload': snapshot.payload})
        response['Content-Disposition'] = f'attachment; filename="raf-snapshot-{snapshot.pk}.json"'
        response['X-Content-Type-Options'] = 'nosniff'
    else:
        response = page(request, 'snapshot.html', title='Immutable Evaluation Snapshot', snapshot=snapshot,
                        integrity=integrity, trend=snapshot_trend(request.user, snapshot) if integrity else None)
    add_never_cache_headers(response)
    return response
