"""Additive admin integration; existing ERM/CSA access rules remain in force."""
from types import MethodType
from django.apps import apps
from django.contrib import admin
from django.contrib.admin.sites import all_sites
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from .models import SPINRiskLink, CSAAssessment


def visible_assessments(request, site, entry_id):
    handler = site._registry.get(CSAAssessment)
    if handler is None or not handler.has_view_or_change_permission(request):
        return []
    # Queryset restriction AND per-object permission are both required.
    qs = handler.get_queryset(request).filter(work_item__entry_id=entry_id).select_related(
        'work_item__schedule__period', 'work_item__organization_unit').order_by(
        '-work_item__schedule__period__year', '-work_item__schedule__period_id', '-pk')
    return [item for item in qs if handler.has_view_or_change_permission(request, item)]


def result_text(item):
    if item.status != CSAAssessment.Status.APPROVED:
        return 'Belum final — ' + (item.get_result_display() if item.result else 'belum dinilai')
    if not item.result or item.result == 'TAT':
        return 'Belum dapat disimpulkan — ' + (item.get_result_display() if item.result else 'belum dinilai')
    return item.get_result_display()


class SPINRiskLinkAdmin(admin.ModelAdmin):
    list_display = ('risk_identity', 'rcm_identity', 'active', 'updated_at', 'updated_by')
    list_filter = ('active', 'entry__rcm_set__rcm_type')
    raw_id_fields = ('risk_item', 'corporate_risk', 'entry')
    fields = ('risk_item', 'corporate_risk', 'entry', 'rationale', 'active',
              'created_by', 'updated_by', 'created_at', 'updated_at')
    readonly_fields = ('created_by', 'updated_by', 'created_at', 'updated_at')

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser
    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)
    def has_add_permission(self, request):
        return self.has_module_permission(request)
    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)
    def has_delete_permission(self, request, obj=None):
        return False
    def save_model(self, request, obj, form, change):
        if not self.has_change_permission(request, obj):
            raise PermissionDenied
        obj.full_clean()
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)
    @admin.display(description='Risiko ERM')
    def risk_identity(self, obj):
        return str(obj.risk_item if obj.risk_item_id else obj.corporate_risk)
    @admin.display(description='RCM / Kontrol')
    def rcm_identity(self, obj):
        return f'{obj.entry.rcm_set} | {obj.entry.control.reference}'
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('risk_item', 'corporate_risk',
            'entry__rcm_set', 'entry__control', 'updated_by')


def install_risk_admin(handler, field):
    if getattr(handler, '_spin_link_installed', False):
        return
    original_urls = handler.get_urls
    original_inlines = handler.get_inline_instances
    model = handler.model
    opts = model._meta
    url_name = f'{opts.app_label}_{opts.model_name}_spin_controls'

    def detail(request, object_id):
        if request.method != 'GET':
            from django.http import HttpResponseNotAllowed
            return HttpResponseNotAllowed(['GET'])
        risk = get_object_or_404(handler.get_queryset(request), pk=object_id)
        if not handler.has_view_or_change_permission(request, risk):
            raise PermissionDenied
        links = SPINRiskLink.objects.filter(**{field: risk}).select_related(
            'entry__rcm_set', 'entry__risk', 'entry__control')
        rows = []
        for link in links:
            assessments = visible_assessments(request, handler.admin_site, link.entry_id) if link.active else []
            rows.append({'link': link, 'assessments': [
                {'item': item, 'conclusion': result_text(item)} for item in assessments]})
        context = dict(handler.admin_site.each_context(request), title='Kontrol SPIN terkait risiko',
            opts=opts, risk=risk, rows=rows,
            back_url=reverse(f'{handler.admin_site.name}:{opts.app_label}_{opts.model_name}_change', args=[risk.pk]))
        return TemplateResponse(request, 'admin/icofr/risk_links/detail.html', context)

    def urls(self):
        return [path('<int:object_id>/spin-controls/', self.admin_site.admin_view(detail),
                     name=url_name)] + original_urls()

    def inlines(self, request, obj=None):
        existing = original_inlines(request, obj)
        if obj is None or not self.has_view_or_change_permission(request, obj):
            return existing
        # A new inline class per request: no request state on shared admin instances.
        class ReadOnlyLinks(admin.TabularInline):
            model = SPINRiskLink
            fk_name = field
            extra = 0
            can_delete = False
            fields = ('control_identity', 'rationale', 'active', 'open_results')
            readonly_fields = fields
            verbose_name_plural = 'Kontrol SPIN terkait risiko'
            def has_add_permission(self, req, parent=None): return False
            def has_change_permission(self, req, parent=None): return False
            def has_delete_permission(self, req, parent=None): return False
            def has_view_permission(self, req, parent=None): return True
            @admin.display(description='RCM / Risiko / Kontrol')
            def control_identity(self, link):
                return f'{link.entry.rcm_set} | {link.entry.risk.reference} | {link.entry.control.reference}'
            @admin.display(description='Hasil CSA per periode')
            def open_results(self, link):
                url = reverse(f'{handler.admin_site.name}:{url_name}', args=[obj.pk])
                return format_html('<a href="{}">Lihat kontrol dan hasil CSA sesuai akses</a>', url)
            def get_queryset(self, req):
                return super().get_queryset(req).select_related('entry__rcm_set','entry__risk','entry__control')
        return [*existing, ReadOnlyLinks(model, self.admin_site)]

    handler.get_urls = MethodType(urls, handler)
    handler.get_inline_instances = MethodType(inlines, handler)
    handler._spin_link_installed = True


def install():
    """Called after admin autodiscovery by AppConfig.ready; idempotent."""
    models = ((apps.get_model('risk', 'ReAssessmentItem'), 'risk_item'),
              (apps.get_model('risk', 'ProfilRisikoKorporatItem'), 'corporate_risk'))
    for site in list(all_sites):
        install_sidebar(site)
        if not site.is_registered(SPINRiskLink):
            site.register(SPINRiskLink, SPINRiskLinkAdmin)
        for model, field in models:
            handler = site._registry.get(model)
            if handler:
                install_risk_admin(handler, field)


def install_sidebar(site):
    if not hasattr(site, '_sidebar_sections') or getattr(site, '_spin_sidebar_installed', False):
        return
    original = site._sidebar_sections
    def sections(self, request):
        import copy
        result = copy.deepcopy(original(request))
        if request.user.is_active and request.user.is_superuser:
            result.append({'level': 'Assurance & Control', 'groups': [
                {'title': 'Integrasi Risiko–SPIN', 'items': [
                    {'label': 'Keterkaitan Risiko–SPIN', 'url': reverse(
                        f'{self.name}:icofr_spinrisklink_changelist')}]}]})
        return result
    site._sidebar_sections = MethodType(sections, site)
    site._spin_sidebar_installed = True
