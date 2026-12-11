from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, JsonResponse
from django.template.response import TemplateResponse
from django.urls import NoReverseMatch, reverse
from .services import run_audit
from .triage import category, enrich, LABELS, summary, worklist_csv


def audit_view(request, site):
    if not (request.user.is_active and request.user.is_staff and request.user.is_superuser):
        raise PermissionDenied
    if request.method != 'GET':
        from django.http import HttpResponseNotAllowed
        return HttpResponseNotAllowed(['GET'])
    selected = request.GET.get('category', 'all')
    if selected not in {'all', *LABELS}:
        return HttpResponse('Kategori tidak dikenal.', status=400)
    report = run_audit(sample_limit=500)
    report['categories'] = summary(report)
    report['selected_category'] = selected
    if request.GET.get('format') == 'json':
        # JSON retains all samples, independent of display filter; no additional source values.
        response = JsonResponse(report, json_dumps_params={'ensure_ascii': False})
        response['Content-Disposition'] = 'attachment; filename="prisma-risk-quality.json"'
    elif request.GET.get('format') == 'csv':
        response = HttpResponse(worklist_csv(report, selected), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="prisma-risk-followup-{selected}.csv"'
    else:
        from django.apps import apps
        rows = [dict(r) for r in report['samples'] if selected == 'all' or category(r['code']) == selected]
        rank = {'data': 0, 'action': 1, 'mapping': 2}
        rows.sort(key=lambda r: rank[category(r['code'])])
        enrich(rows)
        for item in rows:
            model = apps.get_model(item['model'])
            registered = site._registry.get(model)
            item['url'] = ''
            if registered and registered.has_view_or_change_permission(request):
                try:
                    item['url'] = reverse(f'{site.name}:{model._meta.app_label}_{model._meta.model_name}_change', args=[item['pk']])
                except NoReverseMatch:
                    pass
        report['display_rows'] = rows
        context = dict(site.each_context(request), title='Kualitas Manajemen Risiko', report=report)
        response = TemplateResponse(request, 'admin/risk_quality/dashboard.html', context)
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response
