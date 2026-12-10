from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from riskproject.admin_site import risk_admin_site
from .executive_monthly_models import ExecutiveMonthlyBrief, ExecutiveMonthlyMitigation
from .services.permissions import get_accessible_corporate_risk_items


def accessible(user):
    return get_accessible_corporate_risk_items(user)


class MitigationInline(admin.StackedInline):
    model = ExecutiveMonthlyMitigation
    extra = 1
    fields = ('order','source','name','pic','deadline','progress','obstacle')

    def get_formset(self, request, obj=None, **kwargs):
        formset = super().get_formset(request,obj,**kwargs)
        source = formset.form.base_fields.get('source')
        if source is not None:
            source.queryset = source.queryset.filter(risiko_korporat_id=obj.risk_id) if obj else source.queryset.none()
        return formset


@admin.register(ExecutiveMonthlyBrief, site=risk_admin_site)
class BriefAdmin(admin.ModelAdmin):
    change_form_template = 'admin/risk/executivemonthlybrief/change_form.html'
    list_display = ('risk','year','month','status','reviewer','published_at')
    list_filter = ('year','month','status')
    search_fields = ('risk__peristiwa_risiko','drivers','concerns')
    fields = ('risk','year','month','reviewer','drivers','concerns','status','published_at','published_by','updated_by','updated_at','preview_link')
    readonly_fields = ('status','published_at','published_by','updated_by','updated_at','preview_link')
    inlines = [MitigationInline]

    def get_queryset(self,request):
        qs = super().get_queryset(request)
        return qs if request.user.is_superuser else qs.filter(risk__in=accessible(request.user))

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == 'risk':
            kwargs['queryset'] = accessible(request.user)
        return super().formfield_for_foreignkey(db_field,request,**kwargs)

    def has_view_permission(self,request,obj=None):
        return bool(request.user.is_active and request.user.is_staff and (obj is None or request.user.is_superuser or accessible(request.user).filter(pk=obj.risk_id).exists()))

    def has_change_permission(self,request,obj=None):
        return self.has_view_permission(request,obj) and (obj is None or obj.status in {'draft','revision'}) and super().has_change_permission(request,obj)

    def has_delete_permission(self,request,obj=None):
        return False

    def save_model(self,request,obj,form,change):
        if not request.user.is_superuser and not accessible(request.user).filter(pk=obj.risk_id).exists():
            raise PermissionDenied
        if change:
            previous = ExecutiveMonthlyBrief.objects.select_for_update().get(pk=obj.pk)
            if previous.status not in {'draft','revision'}:
                raise PermissionDenied('Buka revisi sebelum mengubah ringkasan.')
        obj.updated_by=request.user
        super().save_model(request,obj,form,change)

    @admin.display(description='Pratinjau ringkasan')
    def preview_link(self,obj):
        if not obj.pk: return 'Simpan Draft dahulu.'
        return format_html('<a href="{}">Pratinjau draft ringkasan bulan ini</a>',reverse(f'{self.admin_site.name}:executive_brief_preview',args=[obj.pk]))

    def get_urls(self):
        urls = [path('<int:object_id>/preview/',self.admin_site.admin_view(self.preview),name='executive_brief_preview'),
                path('<int:object_id>/<str:action>/monthly-action/',self.admin_site.admin_view(self.action_view),name='executive_brief_action')]
        return urls + super().get_urls()

    def render_change_form(self,request,context,*args,**kwargs):
        obj = context.get('original')
        context['monthly_action_urls'] = {key:reverse(f'{self.admin_site.name}:executive_brief_action',args=[obj.pk,key]) for key in ('profile','copy','submit','publish','revise')} if obj else {}
        return super().render_change_form(request,context,*args,**kwargs)

    def preview(self,request,object_id):
        from django.template.response import TemplateResponse
        obj=get_object_or_404(self.get_queryset(request),pk=object_id)
        if not self.has_view_permission(request,obj): raise PermissionDenied
        context = {
            **self.admin_site.each_context(request),
            'brief': obj,
            'data': snapshot(obj),
            'title': 'Pratinjau Ringkasan Eksekutif — Draft',
            'opts': self.model._meta,
        }
        request.current_app = self.admin_site.name
        return TemplateResponse(
            request,
            'admin/risk/executivemonthlybrief/preview.html',
            context,
        )

    def action_view(self,request,object_id,action):
        if request.method != 'POST': return HttpResponseNotAllowed(['POST'])
        with transaction.atomic():
            obj=get_object_or_404(self.get_queryset(request).select_for_update(),pk=object_id)
            if not self.has_view_permission(request,obj): raise PermissionDenied
            editor=request.user.is_superuser or request.user.has_perm('risk.change_executivemonthlybrief')
            reviewer=request.user.is_superuser or request.user.pk == obj.reviewer_id
            try:
                if action in {'profile','copy','submit'}:
                    if not editor or obj.status not in {'draft','revision'}: raise PermissionDenied
                if action=='profile':
                    if obj.drivers.strip() or obj.concerns.strip() or obj.mitigations.exists():
                        raise ValidationError('Ambil profil hanya untuk draft kosong agar isian Anda tidak tertimpa.')
                    causes=obj.risk.daftar_penyebab.order_by('urutan','pk')
                    obj.drivers='\n'.join(str(row.penyebab_risiko).strip() for row in causes if row.penyebab_risiko)[:20000]
                    obj.drivers='\n'.join(obj.drivers.splitlines()[:4])
                    for i,row in enumerate(obj.risk.rencana_perlakuan_items.order_by('urutan','pk')[:4],1):
                        if row.rencana_perlakuan_risiko:
                            obj.mitigations.create(order=i,source=row,name=row.rencana_perlakuan_risiko,pic=row.pic or '')
                elif action=='copy':
                    if obj.drivers.strip() or obj.concerns.strip() or obj.mitigations.exists(): raise ValidationError('Salin hanya ke draft kosong.')
                    previous=ExecutiveMonthlyBrief.objects.filter(risk=obj.risk,year=obj.year,month=obj.month-1).first()
                    if not previous or not previous.published_data: raise ValidationError('Bulan sebelumnya belum memiliki ringkasan yang dipublikasikan.')
                    data=previous.published_data
                    obj.drivers='\n'.join(data.get('drivers',[]));obj.concerns='\n'.join(data.get('concerns',[]))
                    for i,row in enumerate(data.get('programs',[]),1):
                        obj.mitigations.create(order=i,name=row['name'],pic=row['pic'],progress=None,deadline=None,obstacle='Disalin dari bulan sebelumnya; perbarui progres dan tenggat.')
                elif action=='submit':
                    validate_ready(obj);obj.status='submitted'
                elif action=='publish':
                    if not reviewer or obj.status!='submitted': raise PermissionDenied
                    if not request.user.is_superuser and obj.updated_by_id == request.user.pk:
                        raise ValidationError('Publikasi harus diperiksa oleh reviewer berbeda dari pengaju terakhir.')
                    validate_ready(obj);obj.published_data=snapshot(obj);obj.status='published';obj.published_at=timezone.now();obj.published_by=request.user
                elif action=='revise':
                    if not reviewer or obj.status not in {'published','submitted'}: raise PermissionDenied
                    obj.status='revision'
                else: raise ValidationError('Aksi tidak dikenal.')
                obj.updated_by=request.user;obj.full_clean();obj.save()
                self.log_change(request,obj,f'Ringkasan bulanan: {action}')
                self.message_user(request,'Berhasil. Dashboard tetap memakai versi publikasi terakhir sampai revisi dipublikasikan.',messages.SUCCESS)
            except ValidationError as exc:
                transaction.set_rollback(True)
                self.message_user(request,'; '.join(exc.messages),messages.ERROR)
        return redirect(reverse(f'{self.admin_site.name}:risk_executivemonthlybrief_change',args=[obj.pk]))


def snapshot(obj):
    return {'drivers':[x.strip() for x in obj.drivers.splitlines() if x.strip()],
            'concerns':[x.strip() for x in obj.concerns.splitlines() if x.strip()],
            'programs':[{'name':row.name,'pic':row.pic,'progress':row.progress,
                         'deadline':row.deadline.isoformat() if row.deadline else '', 'description':row.obstacle,
                         'status':f'{row.progress}%' if row.progress is not None else 'Belum diisi',
                         'class':'on-track' if row.progress==100 else 'in-progress'} for row in obj.mitigations.order_by('order','pk')]}


def validate_ready(obj):
    obj.full_clean()
    if not obj.drivers.strip() or not obj.concerns.strip(): raise ValidationError('Isi penyebab utama dan perhatian/keputusan manajemen.')
    rows=list(obj.mitigations.all())
    if not 1 <= len(rows) <= 4: raise ValidationError('Pilih 1 sampai 4 mitigasi prioritas.')
    for row in rows:
        row.full_clean()
        if not row.name.strip() or not row.pic.strip() or row.progress is None or not row.deadline:
            raise ValidationError('Setiap mitigasi wajib memiliki uraian, PIC, tenggat, dan progres (0% valid).')
