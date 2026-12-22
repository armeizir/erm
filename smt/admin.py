from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, JsonResponse
from django.contrib.auth import get_user_model
from django.contrib.admin.widgets import AutocompleteSelect, AutocompleteSelectMultiple
from django.db.models import Q, TextField
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils.html import format_html
from riskproject.admin_site import risk_admin_site
from .models import Document, ProsedurIntegrasi, InstruksiKerja, Attachment
from .forms import DocumentForm
from .richtext import RICH_FIELDS, editor_html
from .approval_positions import holds_position
from .multi_approval import can_verify_actor, extra_preparers, extra_positions, approval_rows, build_team, build_unified_team


class AttachmentForm(forms.ModelForm):
    class Meta:
        model = Attachment
        fields = "__all__"
        widgets = {"berkas": forms.FileInput()}


class AttachmentInline(admin.TabularInline):
    model = Attachment
    form = AttachmentForm
    extra = 0
    fields = ("nama", "jenis", "berkas", "unduh")
    readonly_fields = ("unduh",)

    @admin.display(description="Berkas tersimpan")
    def unduh(self, obj):
        if not obj.pk:
            return "—"
        model = "prosedurintegrasi" if obj.document.jenis == "PI" else "instruksikerja"
        return format_html('<a href="{}">Unduh</a>', reverse(f"risk_admin:smt_{model}_download", args=[obj.document_id, obj.pk]))

    def get_fields(self, request, obj=None):
        # Never expose a private FileField in read-only admin rendering.
        if obj and not self.has_change_permission(request, obj):
            return ("nama", "jenis", "unduh")
        return self.fields

    # Lampiran memakai izin dokumen induk, bukan izin model lampiran terpisah.
    def has_view_permission(self, request, obj=None):
        return request.user.has_perm(f"smt.view_{obj._meta.model_name}") or request.user.has_perm(f"smt.change_{obj._meta.model_name}") if obj else True

    def has_change_permission(self, request, obj=None):
        from .electronic_approval import locked
        if obj and (
            obj.status in {"active", "retired"}
            or (obj.pk and locked(obj))
        ):
            return False
        return request.user.has_perm(f"smt.change_{obj._meta.model_name}") if obj else False

    def has_add_permission(self, request, obj=None):
        return self.has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self.has_change_permission(request, obj)


class RevisionEntryInline(AttachmentInline):
    from .models import DocumentRevisionEntry
    from .revision_history import RevisionEntryFormSet
    model = DocumentRevisionEntry
    form = forms.ModelForm
    formset = RevisionEntryFormSet
    extra = 0
    fields = ("urutan", "revisi", "tanggal_berlaku", "uraian")
    readonly_fields = ()
    verbose_name_plural = "Daftar Perubahan Dokumen (satu baris per revisi)"
    formfield_overrides = {
        TextField:
            {"widget": forms.Textarea(attrs={"rows": 6, "cols": 75})}
    }

    def get_fields(self, request, obj=None):
        return self.fields


class ApprovalUserSelect(AutocompleteSelect):
    def __init__(self, field, admin_site, view_name, **kwargs):
        self.approval_view_name = view_name
        super().__init__(field, admin_site, **kwargs)

    def get_url(self):
        return reverse(self.approval_view_name)


class ApprovalUserSelectMultiple(AutocompleteSelectMultiple):
    def __init__(self, field, admin_site, view_name, **kwargs):
        self.approval_view_name = view_name
        super().__init__(field, admin_site, **kwargs)

    def get_url(self):
        return reverse(self.approval_view_name)


class PositionSelect(forms.Select):
    """Use Django admin Select2 without exposing a free-text position input."""
    class Media:
        css = {'screen': ('admin/css/vendor/select2/select2.css', 'admin/css/autocomplete.css')}
        js = ('admin/js/vendor/jquery/jquery.js', 'admin/js/vendor/select2/select2.full.js',
              'admin/js/jquery.init.js', 'smt/position_select.js')


class PositionSelectMultiple(forms.SelectMultiple):
    class Media(PositionSelect.Media):
        pass


from .ai_admin import AIReviewAdminMixin
from .flow_admin import AIFlowAdminMixin


from .diagram_admin import ProcessDesignerMixin


from .pi_alignment_admin import PiAlignmentMixin

class DocumentAdmin(PiAlignmentMixin, ProcessDesignerMixin, AIFlowAdminMixin, AIReviewAdminMixin, admin.ModelAdmin):
    form = DocumentForm
    change_form_template = "admin/smt/change_form.html"
    kind = None
    list_display = ("nomor", "judul", "unit_pemilik", "revisi", "status", "tanggal_berlaku", "lihat_pdf", "pi_alignment_link")
    list_filter = ("status", "unit_pemilik")
    search_fields = ("nomor", "judul")
    readonly_fields = ("dibuat_pada", "diperbarui_pada", "riwayat_revisi", "revisi_sebelumnya")
    inlines = (RevisionEntryInline, AttachmentInline,)
    save_as = False
    actions = None

    class Media:
        css = {"all": ("smt/editor.css",)}

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name in ('penyusun_user', 'verifikator_user', 'pengesah_user'):
            kwargs['widget'] = ApprovalUserSelect(db_field.remote_field, self.admin_site,
                f'{self.admin_site.name}:smt_{self.model._meta.model_name}_approval_users')
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def approval_users_view(self, request):
        if not self.has_change_permission(request):
            raise PermissionDenied
        query = request.GET.get('term', '').strip()[:150]
        try:
            page = max(1, min(int(request.GET.get('page', '1')), 10000))
        except ValueError:
            page = 1
        users = get_user_model().objects.filter(is_active=True)
        # User model in this project exposes username, first_name, last_name, email.
        for token in query.split():
            users = users.filter(Q(username__icontains=token) | Q(first_name__icontains=token)
                | Q(last_name__icontains=token) | Q(email__icontains=token))
        users = list(users.order_by('username', 'pk')[(page-1)*20:page*20+1])
        return JsonResponse({'results': [
            {'id': str(user.pk), 'text': f'{user.get_full_name().strip() or user.get_username()} ({user.get_username()})'}
            for user in users[:20]], 'pagination': {'more': len(users) > 20}})

    def get_queryset(self, request):
        return super().get_queryset(request).filter(jenis=self.kind).select_related("unit_pemilik", "prosedur_induk")

    def get_fields(self, request, obj=None):
        fields = ["nomor", "judul", "unit_pemilik", "revisi", "tanggal_berlaku", "status"]
        if self.kind == "IK":
            fields.append("prosedur_induk")
        content = [name for name in RICH_FIELDS if name != "catatan_revisi"]
        if obj and not self.has_change_permission(request, obj):
            content = [f"formatted_{name}" for name in content]
        return fields + content + ["revisi_sebelumnya", "riwayat_revisi", "dibuat_pada", "diperbarui_pada"]

    def get_fieldsets(self, request, obj=None):
        fields = self.get_fields(request, obj)
        approval = ['penyusun_user', 'identitas_penyusun', 'penyusun_tanggal', 'verifikator_jabatan', 'identitas_verifikator', 'verifikator_tanggal', 'pengesah_jabatan', 'identitas_pengesah', 'pengesah_tanggal']
        if not obj or self.has_change_permission(request, obj):
            approval.insert(0, 'extra_preparers')
            approval.insert(4, 'extra_verifier_positions')
        if obj and not self.has_change_permission(request, obj):
            approval += ["penyusun_nama", "verifikator_nama", "pengesah_nama"]
        return (
            (None, {"fields": fields}),
            ("Lembar Pengesahan", {
                "fields": approval,
                "description": "Penyusun dipilih dari pengguna. Verifikator dan Pengesah dipilih dari jabatan yang berlaku; tanggal otomatis saat proses berhasil. "
                    "Gunakan workflow Persetujuan Elektronik Internal untuk mencatat keputusan. "
                    "Persetujuan internal bukan TTE bersertifikat. "
                    "Dokumen Berlaku/Tidak Berlaku hanya dapat dilihat; gunakan Buat Revisi Baru.",
            }),
        )

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        fields.append("status")
        fields.extend(("identitas_penyusun", "identitas_verifikator", "identitas_pengesah"))
        fields.extend(role + "_tanggal" for role in ("penyusun", "verifikator", "pengesah"))
        if obj and not self.has_change_permission(request, obj):
            fields.extend(f"formatted_{name}" for name in RICH_FIELDS)
            fields.extend(['penyusun_user', 'verifikator_user', 'pengesah_user'])
            fields.extend(['penyusun_nama', 'penyusun_jabatan', 'penyusun_tanggal', 'verifikator_nama', 'verifikator_jabatan', 'verifikator_tanggal', 'pengesah_nama', 'pengesah_jabatan', 'pengesah_tanggal'])
        return list(dict.fromkeys(fields))

    def _approval_identity(self, obj, role):
        if not obj:
            return 'Pilih data lalu simpan untuk menampilkan nama dan jabatan.'
        from .approval_positions import approval_identity
        if ((role == 'penyusun' and extra_preparers(obj)) or
                (role == 'verifikator' and extra_positions(obj))):
            from django.utils.html import format_html_join
            return format_html_join(
                '', '<div>{} — {} ({})</div>',
                ((name, title, when.strftime('%d/%m/%Y') if when else 'belum diproses')
                 for name, title, when in approval_rows(obj, role)))
        name, position = approval_identity(obj, role)
        text = name + ' — ' + position
        if role != 'penyusun' and not getattr(obj, role + '_tanggal') and obj.status in {'draft', 'review'}:
            text += ' (pemegang jabatan saat ini; belum diproses)'
        return text

    @admin.display(description='Nama dan Jabatan Penyusun')
    def identitas_penyusun(self, obj):
        return self._approval_identity(obj, 'penyusun')

    @admin.display(description='Nama dan Jabatan Verifikator')
    def identitas_verifikator(self, obj):
        return self._approval_identity(obj, 'verifikator')

    @admin.display(description='Nama dan Jabatan Pengesah')
    def identitas_pengesah(self, obj):
        return self._approval_identity(obj, 'pengesah')

    def get_form(self, request, obj=None, **kwargs):
        parent = super().get_form(request, obj, **kwargs)
        kind = self.kind
        owner = self
        class KindForm(parent):
            def __init__(self, *args, **kw):
                super().__init__(*args, **kw)
                self.instance.jenis = kind
                if 'catatan_revisi' in self.fields:
                    self.fields['catatan_revisi'].help_text = (
                        'Catatan lama tetap disimpan. Jika Daftar Perubahan Dokumen diisi, '
                        'PDF memakai baris pada daftar tersebut. Isi satu baris untuk setiap revisi.')
                for role in ('penyusun', 'verifikator', 'pengesah'):
                    name = role + '_user'
                    if name in self.fields:
                        field = self.fields[name]
                        current = getattr(self.instance, name + '_id', None)
                        field.queryset = get_user_model().objects.filter(Q(is_active=True) | Q(pk=current))
                        field.label_from_instance = lambda user: f'{user.get_full_name().strip() or user.get_username()} ({user.get_username()})'
                        if getattr(self.instance, role + '_nama', ''):
                            field.help_text = 'Nama tersimpan: ' + getattr(self.instance, role + '_nama')
                        for attr in ('can_add_related', 'can_change_related', 'can_delete_related', 'can_view_related'):
                            if hasattr(field.widget, attr): setattr(field.widget, attr, False)
                from .approval_positions import current_positions
                positions = list(current_positions().order_by('jabatan').values_list('jabatan', flat=True).distinct())
                for role, label in (('verifikator', 'Jabatan Verifikator'), ('pengesah', 'Jabatan Pengesah')):
                    key = role + '_jabatan'
                    if key in self.fields:
                        self.fields[key] = forms.ChoiceField(label=label, required=False,
                            choices=[('', '---------')] + [(v, v) for v in positions],
                            widget=PositionSelect(attrs={'class': 'smt-position-select', 'style': 'width: 38em'}),
                            help_text='Cari jabatan yang masih berlaku pada Riwayat Jabatan User.')
                if {'extra_preparers', 'penyusun_user'} <= self.fields.keys():
                    existing = [r['user_id'] for r in extra_preparers(self.instance)]
                    if self.instance.penyusun_user_id:
                        existing.insert(0, str(self.instance.penyusun_user_id))
                    self.fields['penyusun_user'].label = 'Penyusun utama'
                    field = self.fields['extra_preparers']
                    field.queryset = get_user_model().objects.filter(Q(is_active=True) | Q(pk__in=existing))
                    field.label_from_instance = lambda u: f'{u.get_full_name().strip() or u.get_username()} ({u.get_username()})'
                    field.widget = ApprovalUserSelectMultiple(
                        Document._meta.get_field('penyusun_user').remote_field, owner.admin_site,
                        f'{owner.admin_site.name}:smt_{owner.model._meta.model_name}_approval_users',
                        choices=field.choices)
                    self.initial['extra_preparers'] = existing
                if {'extra_verifier_positions', 'verifikator_jabatan'} <= self.fields.keys():
                    field = self.fields['extra_verifier_positions']
                    field.choices = [(v, v) for v in positions]
                    field.widget = PositionSelectMultiple(attrs={'class': 'smt-position-select', 'style': 'width: 38em'}, choices=field.choices)
                    self.fields['verifikator_jabatan'].label = 'Jabatan verifikator utama'
                    self.initial['extra_verifier_positions'] = [v for v in [self.instance.verifikator_jabatan, *extra_positions(self.instance)] if v]
                if "status" in self.fields:
                    self.fields["status"].choices = [("draft", "Draft")]
                if self.instance.revisi_sebelumnya_id:
                    for name in ("nomor", "revisi", "unit_pemilik", "prosedur_induk"):
                        if name in self.fields:
                            self.fields[name].disabled = True
            def clean(self):
                cleaned = super().clean()
                needed = {'extra_preparers', 'extra_verifier_positions', 'penyusun_user', 'verifikator_jabatan'}
                if needed <= cleaned.keys():
                    self.instance.approval_team = build_unified_team(
                        self.instance, cleaned['penyusun_user'], cleaned['verifikator_jabatan'],
                        cleaned['extra_preparers'], cleaned['extra_verifier_positions'])
                return cleaned
        return KindForm

    def approval_change_permission(self, request, obj=None):
        # Workflow decisions need the underlying permission even when editing is locked.
        return super().has_change_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        from .electronic_approval import locked
        if obj and (obj.status in {"active", "retired"} or (obj.pk and locked(obj))):
            return False
        return super().has_change_permission(request, obj)

    def electronic_view(self, request, object_id):
        from .electronic_admin import workflow_view
        return workflow_view(self, request, object_id)

    def has_delete_permission(self, request, obj=None):
        if obj and (obj.status in {"active", "retired"} or (obj.pk and obj.electronic_rounds.exists())):
            return False
        return super().has_delete_permission(request, obj)

    def save_model(self, request, obj, form, change):
        if change:
            current = Document.objects.select_for_update().get(pk=obj.pk)
            from .electronic_approval import locked
            if locked(current):
                raise PermissionDenied("Dokumen terkunci selama persetujuan elektronik.")
            if current.status in {"active", "retired"}:
                raise PermissionDenied("Versi sudah disahkan/diarsipkan; muat ulang halaman.")
        if obj.status not in {"draft", "review"}:
            raise PermissionDenied("Gunakan Sahkan Revisi untuk memberlakukan dokumen.")
        super().save_model(request, obj, form, change)

    def save_formset(self, request, form, formset, change):
        from .models import DocumentRevisionEntry
        if formset.model is DocumentRevisionEntry:
            from .revision_history import save_revision_formset
            save_revision_formset(formset)
        else:
            super().save_formset(request, form, formset, change)

    def save_related(self, request, form, formsets, change):
        from django.utils import timezone
        changed = any(f.has_changed() for fs in formsets for f in fs.forms)
        super().save_related(request, form, formsets, change)
        if changed and form.instance.status == 'review':
            Document.objects.filter(pk=form.instance.pk, status='review').update(
                status='draft', verifikator_tanggal=None, pengesah_tanggal=None,
                diperbarui_pada=timezone.now())
            self.log_change(request, form.instance, "Lampiran berubah; verifikasi dibatalkan, kembali Draft.")

    def can_revise(self, request, obj):
        return (obj.status == "active" and self.has_add_permission(request)
                and super().has_change_permission(request, obj))

    def change_view(self, request, object_id, form_url="", extra_context=None):
        obj = self.get_object(request, object_id)
        context = dict(extra_context or {})
        if obj:
            context["can_create_revision"] = self.can_revise(request, obj)
            context["can_verify_revision"] = False
            context["can_activate_revision"] = False
            from .electronic_approval import latest, LABEL
            approval = latest(obj)
            context["electronic_phase"] = LABEL.get(approval.state, approval.state) if approval else ("Dokumen historis (workflow lama)" if obj.status in {"active", "retired"} else "Belum diajukan")
        return super().change_view(request, object_id, form_url, context)

    def revision_view(self, request, object_id):
        from django.core.exceptions import ValidationError
        from django.db import transaction, IntegrityError
        from django.template.response import TemplateResponse
        from django.shortcuts import redirect
        from django.contrib import messages
        from .revision import create_revision
        obj = get_object_or_404(self.get_queryset(request), pk=object_id)
        if not self.can_revise(request, obj):
            raise PermissionDenied
        if request.method == "POST":
            try:
                with transaction.atomic():
                    target, created = create_revision(obj.pk)
                    if created:
                        self.log_addition(request, target,
                            f"Draft revisi {target.revisi} disalin dari ID {obj.pk}, revisi {obj.revisi}.")
                self.message_user(request, "Draft revisi siap diperbarui." if created
                                  else "Draft revisi sudah ada; dibuka kembali.", messages.SUCCESS)
                return redirect(f"{self.admin_site.name}:smt_{self.model._meta.model_name}_change", target.pk)
            except (ValidationError, IntegrityError) as exc:
                error = "; ".join(exc.messages) if isinstance(exc, ValidationError) else "Revisi berubah bersamaan; muat ulang halaman."
                self.message_user(request, error, messages.ERROR)
        context = {**self.admin_site.each_context(request), "opts": self.model._meta,
                   "original": obj, "title": "Buat Revisi Baru", "mode": "revision"}
        return TemplateResponse(request, "admin/smt/revision_confirm.html", context)

    def verify_view(self, request, object_id):
        from django.shortcuts import redirect
        obj = get_object_or_404(self.get_queryset(request), pk=object_id)
        if request.method == 'POST' or not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied("Gunakan workflow persetujuan elektronik.")
        return redirect(f"{self.admin_site.name}:smt_{self.model._meta.model_name}_electronic", obj.pk)

    def activate_view(self, request, object_id):
        return self.verify_view(request, object_id)

    @admin.display(description="Riwayat revisi")
    def riwayat_revisi(self, obj):
        if not obj or not obj.pk:
            return "Simpan dokumen terlebih dahulu."
        ids = {obj.pk}
        frontier = {obj.pk}
        while frontier:
            from django.db.models import Q, TextField
            rows = list(Document.objects.filter(
                Q(pk__in=frontier) | Q(revisi_sebelumnya_id__in=frontier)
            ).values_list("pk", "revisi_sebelumnya_id"))
            found = {value for row in rows for value in row if value is not None}
            frontier = found - ids
            ids |= found
        from django.db.models import Q, TextField
        return "; ".join(
            f"{d.nomor} — Rev. {d.revisi}: {d.get_status_display()}"
            for d in Document.objects.filter(
                Q(pk__in=ids) | Q(jenis=obj.jenis, nomor=obj.nomor)
            ).order_by("dibuat_pada", "pk")
        )

    @admin.display(description="PDF")
    def lihat_pdf(self, obj):
        url = reverse(
            f"{self.admin_site.name}:smt_{self.model._meta.model_name}_pdf",
            args=[obj.pk],
        )
        return format_html(
            '<a href="{}" target="_blank" rel="noopener" '
            'title="Lihat output PDF" aria-label="Lihat output PDF" '
            'style="white-space:nowrap">📄 PDF</a>',
            url,
        )

    def document_pdf(self, request, object_id):
        obj = get_object_or_404(self.get_queryset(request), pk=object_id)
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        from django.http import HttpResponse
        from django.utils.text import slugify
        from .pdf import build_document_pdf
        from .models import ApprovalRound
        import hashlib
        issued = ApprovalRound.objects.filter(document=obj, state='approved').order_by('-pk').first()
        if issued:
            data = bytes(issued.final_pdf or b'')
            if not data or hashlib.sha256(data).hexdigest() != issued.pdf_hash:
                from django.core.exceptions import SuspiciousOperation
                raise SuspiciousOperation("PDF final tidak lolos validasi integritas.")
        else:
            data = build_document_pdf(obj)
        response = HttpResponse(data, content_type="application/pdf")
        filename = f"{slugify(obj.nomor)}-rev-{slugify(obj.revisi)}.pdf"
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    def get_urls(self):
        return [
            path("<int:object_id>/electronic-approval/", self.admin_site.admin_view(self.electronic_view),
                 name=f"smt_{self.model._meta.model_name}_electronic"),
            path("<int:object_id>/process-designer/", self.admin_site.admin_view(self.process_designer),
                 name=f"smt_{self.model._meta.model_name}_process_designer"),
            path("<int:object_id>/ai-flow/", self.admin_site.admin_view(self.ai_flow_view),
                 name=f"smt_{self.model._meta.model_name}_ai_flow"),
            path("<int:object_id>/ai-review/", self.admin_site.admin_view(self.ai_review_view),
                 name=f"smt_{self.model._meta.model_name}_ai_review"),
            path("approval-users/", self.admin_site.admin_view(self.approval_users_view),
                 name=f"smt_{self.model._meta.model_name}_approval_users"),
            path("<int:object_id>/revision/", self.admin_site.admin_view(self.revision_view),
                 name=f"smt_{self.model._meta.model_name}_revision"),
            path("<int:object_id>/verify/", self.admin_site.admin_view(self.verify_view), name=f"smt_{self.model._meta.model_name}_verify"),
            path("<int:object_id>/activate/", self.admin_site.admin_view(self.activate_view),
                 name=f"smt_{self.model._meta.model_name}_activate"),
        ] + [path("<int:object_id>/pdf/", self.admin_site.admin_view(self.document_pdf), name=f"smt_{self.model._meta.model_name}_pdf"), path("<int:object_id>/lampiran/<int:attachment_id>/", self.admin_site.admin_view(self.download), name=f"smt_{self.model._meta.model_name}_download")] + super().get_urls()

    def download(self, request, object_id, attachment_id):
        obj = get_object_or_404(self.get_queryset(request), pk=object_id)
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        attachment = get_object_or_404(Attachment, pk=attachment_id, document_id=obj.pk)
        try:
            file = attachment.berkas.open("rb")
        except FileNotFoundError:
            raise Http404("Berkas tidak ditemukan.")
        response = FileResponse(file, as_attachment=True, filename=f"{attachment.nama}{__import__('pathlib').Path(attachment.berkas.name).suffix}")
        response["Cache-Control"] = "private, no-store"
        return response


def _formatted_field(name):
    def display(self, obj):
        from django.utils.safestring import mark_safe
        # Only our sanitized HTML vocabulary reaches mark_safe.
        return format_html('<div class="smt-rich-readonly">{}</div>',
                           mark_safe(editor_html(getattr(obj, name))))
    display.short_description = Document._meta.get_field(name).verbose_name
    return display


for _field in RICH_FIELDS:
    setattr(DocumentAdmin, f"formatted_{_field}", _formatted_field(_field))


@admin.register(ProsedurIntegrasi, site=risk_admin_site)
class ProsedurIntegrasiAdmin(DocumentAdmin):
    kind = "PI"


@admin.register(InstruksiKerja, site=risk_admin_site)
class InstruksiKerjaAdmin(DocumentAdmin):
    kind = "IK"

# PRISMA_ORDERED_ANNEX_V2
from .ordered_annex_admin import install as _install_ordered_annexes
_install_ordered_annexes(globals())
