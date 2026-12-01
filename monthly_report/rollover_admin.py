"""PRISMA monthly draft rollover. Reuses the application's approved copy service."""
from datetime import datetime, timedelta
from types import MethodType
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.shortcuts import redirect
from django.urls import path, reverse
from django.views.decorators.http import require_POST

from .models import MonthlyRiskReport
from .services import duplicate_approved_report_to_next_month


def target_month():
    # Reports cover the last completed calendar month (WIB).
    current = datetime.now(ZoneInfo('Asia/Jakarta')).date().replace(day=1)
    return (current - timedelta(days=1)).replace(day=1)


def rollover(model_admin, request, target):
    """One atomic batch; the profile lock serializes concurrent batches."""
    if not model_admin.has_add_permission(request):
        raise PermissionDenied('Anda tidak memiliki izin membuat laporan bulanan.')
    previous = target - timedelta(days=1)
    if previous.year != target.year:
        raise ValidationError('Pergantian tahun memerlukan Profil Risiko tahun baru. Gunakan proses penyusunan tahun baru terlebih dahulu.')
    scoped = model_admin.get_queryset(request)
    candidates = scoped.filter(
        periode__tanggal_mulai__year=previous.year,
        periode__tanggal_mulai__month=previous.month,
        periode__jenis_periode='bulanan',
    ).order_by('reassessment_id', '-versi', '-pk')
    selected = []
    seen = set()
    unapproved = 0
    for source in candidates:
        if source.reassessment_id in seen:
            continue
        seen.add(source.reassessment_id)
        if source.status != 'approved':
            unapproved += 1
            continue
        # Approved source is read-only by design; require view on source and
        # model-level change permission, rather than editing the approved object.
        if model_admin.has_view_permission(request, source) and model_admin.has_change_permission(request):
            selected.append(source)
    created, existing = [], 0
    with transaction.atomic():
        # Lock in a consistent order; every source version shares its profile lock.
        profile_model = MonthlyRiskReport._meta.get_field('reassessment').remote_field.model
        for source in selected:
            profile_model.objects.select_for_update().get(pk=source.reassessment_id)
            if MonthlyRiskReport.objects.filter(
                reassessment_id=source.reassessment_id,
                periode__tanggal_mulai__year=target.year,
                periode__tanggal_mulai__month=target.month,
                periode__jenis_periode='bulanan',
            ).exists():
                existing += 1
                continue
            copied = duplicate_approved_report_to_next_month(source, request.user)
            if copied.periode.tanggal_mulai.replace(day=1) != target:
                raise ValidationError('Periode hasil salinan tidak sesuai; seluruh batch dibatalkan.')
            note = ('BASELINE SALINAN BULAN SEBELUMNYA: seluruh realisasi, KRI, '
                    'kejadian kerugian, dan progres mitigasi perlu ditelaah serta '
                    'diperbarui untuk periode ini sebelum diajukan.\n')
            copied.catatan_manajemen = note + (copied.catatan_manajemen or '')
            copied.save(update_fields=['catatan_manajemen'])
            model_admin.log_addition(request, copied, 'Draf bulanan dibuat dari laporan Approved bulan sebelumnya melalui tombol satu klik.')
            created.append(copied.pk)
    return created, existing, unapproved


def install(namespace):
    """Attach to existing registered admin instances without replacing their code."""
    sites = [namespace.get('risk_admin_site')]
    admin_module = namespace.get('admin')
    if admin_module:
        sites.append(admin_module.site)
    for site in sites:
        if site is None:
            continue
        obj = site._registry.get(MonthlyRiskReport)
        if obj is None or getattr(obj, '_prisma_rollover_v1', False):
            continue
        original_urls = obj.get_urls
        original_changelist = obj.changelist_view
        original_template = obj.change_list_template or 'admin/change_list.html'

        def bind(obj, site, original_urls, original_changelist, original_template):
            name = 'monthly_report_monthlyriskreport_rollover_current'

            @require_POST
            def run(request):
                if not obj.has_add_permission(request):
                    raise PermissionDenied
                target = target_month()
                posted = request.POST.get('target_month')
                if posted != target.strftime('%Y-%m'):
                    obj.message_user(request, 'Bulan telah berubah atau formulir tidak valid. Muat ulang halaman.', level=messages.ERROR)
                    return redirect(reverse(f'{site.name}:monthly_report_monthlyriskreport_changelist'))
                try:
                    created, existing, unapproved = rollover(obj, request, target)
                except DatabaseError:
                    obj.message_user(request, 'Batch dibatalkan karena konflik atau kendala database. Tidak ada salinan parsial. Muat ulang lalu coba kembali.', level=messages.ERROR)
                except ValidationError as exc:
                    obj.message_user(request, '; '.join(exc.messages), level=messages.ERROR)
                else:
                    obj.message_user(request, f'{len(created)} draf periode {target:%m/%Y} dibuat; {existing} sudah tersedia; {unapproved} sumber terbaru belum Approved. Salinan adalah baseline yang perlu diperbarui.', level=messages.SUCCESS if created else messages.WARNING)
                return redirect(reverse(f'{site.name}:monthly_report_monthlyriskreport_changelist'))

            def urls(self):
                return [path('rollover-current/', site.admin_view(run), name=name)] + original_urls()

            def changelist(self, request, extra_context=None):
                target = target_month()
                context = dict(extra_context or {})
                context.update(prisma_rollover_base=original_template,
                               prisma_rollover_allowed=self.has_add_permission(request),
                               prisma_rollover_target=target.strftime('%Y-%m'),
                               prisma_rollover_source=(target - timedelta(days=1)).strftime('%Y-%m'),
                               prisma_rollover_url=reverse(f'{site.name}:{name}'))
                return original_changelist(request, extra_context=context)

            obj.get_urls = MethodType(urls, obj)
            obj.changelist_view = MethodType(changelist, obj)
            obj.change_list_template = 'admin/monthly_report/monthlyriskreport/rollover_change_list.html'
            obj._prisma_rollover_v1 = True
        bind(obj, site, original_urls, original_changelist, original_template)
