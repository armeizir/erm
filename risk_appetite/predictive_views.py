from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.cache import add_never_cache_headers
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from .authorization_services import check_actor, digest
from .history_services import scoped_snapshots, require_snapshot_access
from .models import RiskAppetitePrediction
from .predictive_services import prediction, save_prediction, require_prediction_access, shift_month
from .views import page


class PredictionForm(forms.Form):
    mapping_id = forms.TypedChoiceField(coerce=int, label='Mapping snapshot')
    source_kind = forms.ChoiceField(choices=[('metric_actual', 'Risk Metric'), ('mrr_kri', 'KRI')])
    mode = forms.ChoiceField(label='Metode', choices=[('stress', 'Stress test — nilai hipotetis'),
        ('forecast', 'Forecast tersimpan'), ('saved_mc', 'Monte Carlo tersimpan — P50 bulanan'),
        ('monte_carlo', 'Simulasi Normal SMA-3 dari histori verified')])
    horizon = forms.DateField(label='Horizon akhir', input_formats=['%Y-%m'], widget=forms.DateInput(format='%Y-%m', attrs={'type': 'month'}))
    observed = forms.DecimalField(label='Nilai hipotetis (stress test)', required=False, max_digits=28, decimal_places=6)
    forecast_id = forms.TypedChoiceField(label='Forecast existing', required=False, coerce=int, empty_value=None)
    result_id = forms.TypedChoiceField(label='Monte Carlo existing', required=False, coerce=int, empty_value=None)
    trials = forms.IntegerField(label='Trials Monte Carlo', min_value=1000, max_value=10000, initial=1000)
    seed = forms.IntegerField(label='Seed reproduksibilitas', min_value=0, max_value=2147483647, initial=42)
    rationale = forms.CharField(label='Tujuan, asumsi dan referensi analisis', max_length=2000, widget=forms.Textarea)

    def __init__(self, user, snapshot, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['mapping_id'].choices = [(m['id'], f"Mapping #{m['id']} / Risiko #{m['risk_id']}") for m in snapshot.payload['mappings']]
        self.fields['forecast_id'].choices = [('', 'Pilih bila menggunakan forecast')]
        self.fields['result_id'].choices = [('', 'Pilih bila menggunakan Monte Carlo tersimpan')]
        if user.has_perm('risk.view_riskforecastresult'):
            from risk.models import RiskForecastResult
            metric_ids = [m['metric_id'] for m in snapshot.payload['mappings'] if m['metric_id']]
            self.fields['forecast_id'].choices += [(r.pk, f'#{r.pk} · {r.period_start}—{r.period_end} · {r.scenario_type or ""} · {r.confidence_level or ""}')
                for r in RiskForecastResult.objects.filter(risk_metric_id__in=metric_ids).order_by('-forecast_date')]
        if user.has_perm('corporate_risk.view_multimetricmontecarloresult'):
            from corporate_risk.models import MultiMetricMonteCarloResult
            self.fields['result_id'].choices += [(r.pk, f'#{r.pk} · {r.forecast_periode}') for r in
                MultiMetricMonteCarloResult.objects.filter(corporate_risk_item_id__in=[m['risk_id'] for m in snapshot.payload['mappings']]).select_related('forecast_periode')]


@require_http_methods(['GET', 'HEAD', 'POST'])
@csrf_protect
def predictive(request, pk):
    check_actor(request.user, 'view_riskappetiteprediction')
    snapshot = get_object_or_404(scoped_snapshots(request.user), pk=pk)
    require_snapshot_access(request.user, snapshot)
    form = PredictionForm(request.user, snapshot, request.POST if request.method == 'POST' else None,
        initial={'horizon': shift_month(snapshot.period, 1), 'trials': 1000, 'seed': 42, 'mode': 'stress'})
    result = None
    if request.method == 'POST' and form.is_valid():
        try:
            if request.POST.get('save') == '1':
                saved = save_prediction(request.user, snapshot, **form.cleaned_data)
                return redirect('raf-prediction', pk=saved.pk)
            result = prediction(request.user, snapshot, **form.cleaned_data)
        except (ValidationError, ValueError, OverflowError) as exc:
            form.add_error(None, exc if isinstance(exc, ValidationError) else str(exc))
        except DatabaseError:
            return HttpResponse('Analisis belum tersimpan. Muat ulang.', status=409)
    saved_rows = []
    for saved in snapshot.predictions.order_by('-pk'):
        try:
            require_prediction_access(request.user, saved)
        except PermissionDenied:
            continue
        saved_rows.append(saved)
    response = page(request, 'predictive.html', title='Predictive Risk Management', snapshot=snapshot,
        form=form, result=result, saved_rows=saved_rows)
    add_never_cache_headers(response)
    return response


@require_http_methods(['GET', 'HEAD'])
def prediction_detail(request, pk):
    check_actor(request.user, 'view_riskappetiteprediction')
    saved = get_object_or_404(RiskAppetitePrediction.objects.filter(snapshot__in=scoped_snapshots(request.user)).select_related('snapshot'), pk=pk)
    require_prediction_access(request.user, saved)
    if digest(saved.payload) != saved.digest or saved.payload.get('snapshot_digest') != saved.snapshot.digest:
        return HttpResponse('Integritas evidence prediksi gagal.', status=409)
    if request.GET.get('export') == 'json':
        response = JsonResponse({'id': saved.pk, 'digest': saved.digest, 'payload': saved.payload})
        response['Content-Disposition'] = f'attachment; filename="raf-prediction-{saved.pk}.json"'
        response['X-Content-Type-Options'] = 'nosniff'
    else:
        response = page(request, 'prediction.html', title='Evidence Predictive', saved=saved, result=saved.payload)
    add_never_cache_headers(response)
    return response
