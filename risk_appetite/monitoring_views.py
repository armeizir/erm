from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.utils.cache import add_never_cache_headers
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_protect
from .alert_services import scoped_alerts, alert_state, detect_alerts, follow_up
from .history_services import scoped_snapshots, readable_snapshots, require_snapshot_access
from .models import RiskAppetiteAlertEvent
from .views import page


class FollowUpForm(forms.Form):
    action = forms.ChoiceField(choices=RiskAppetiteAlertEvent._meta.get_field('action').choices)
    expected_sequence = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    note = forms.CharField(max_length=2000, label='Catatan', widget=forms.Textarea)
    evidence = forms.CharField(max_length=2000, required=False, label='Evidence', widget=forms.Textarea)
    due_date = forms.DateField(required=False, label='Tenggat', widget=forms.DateInput(attrs={'type': 'date'}))


@require_http_methods(['GET', 'HEAD', 'POST'])
@csrf_protect
def alerts(request):
    query = scoped_alerts(request.user)
    if request.method == 'POST':
        try:
            pk = int(request.POST.get('snapshot', ''))
            snapshot = get_object_or_404(scoped_snapshots(request.user), pk=pk)
            detect_alerts(request.user, snapshot.pk)
        except (ValueError, OverflowError, ValidationError) as exc:
            return HttpResponseBadRequest(str(exc))
        except DatabaseError:
            return HttpResponse('Deteksi belum tersimpan; muat ulang.', status=409)
        return redirect('raf-alerts')
    rows = []
    for alert in query.order_by('-created', '-pk'):
        try:
            require_snapshot_access(request.user, alert.snapshot)
        except PermissionDenied:
            continue
        rows.append({'alert': alert, **alert_state(alert)})
    response = page(request, 'alerts.html', title='RAF Early Warning System', rows=rows,
        snapshots=list(readable_snapshots(request.user, scoped_snapshots(request.user).order_by('-period', '-pk'))))
    add_never_cache_headers(response)
    return response


@require_http_methods(['GET', 'HEAD', 'POST'])
@csrf_protect
def alert_detail(request, pk):
    alert = get_object_or_404(scoped_alerts(request.user), pk=pk)
    require_snapshot_access(request.user, alert.snapshot)
    state = alert_state(alert)
    form = FollowUpForm(request.POST if request.method == 'POST' else None,
                        initial={'expected_sequence': state['sequence']})
    if request.method == 'POST' and form.is_valid():
        try:
            follow_up(request.user, pk, **form.cleaned_data)
        except ValidationError as exc:
            form.add_error(None, exc)
        except DatabaseError:
            return HttpResponse('Tindak lanjut belum tersimpan; muat ulang.', status=409)
        else:
            return redirect('raf-alert', pk=pk)
    response = page(request, 'alert.html', title='Tindak Lanjut RAF', alert=alert, form=form, **state)
    add_never_cache_headers(response)
    return response


@require_http_methods(['GET', 'HEAD'])
def dashboard(request):
    from .authorization_services import check_actor
    from .dashboard_services import dashboard_period, risk_summary
    from risk.services.permissions import get_accessible_corporate_risk_items
    check_actor(request.user, 'view_riskappetitesnapshot')
    try:
        period = dashboard_period(request.GET.get('period'))
    except (ValueError, OverflowError):
        return HttpResponseBadRequest('Periode RAF tidak valid.')
    risks = get_accessible_corporate_risk_items(request.user).filter(summary__tahun=period.year)
    rows = [{'risk': risk, 'raf': risk_summary(request.user, risk, period)} for risk in risks]
    response = page(request, 'dashboard.html', title='Risk Appetite Dashboard', rows=rows, period=period)
    add_never_cache_headers(response)
    return response
