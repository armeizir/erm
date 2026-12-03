"""Permission-checked admin editor for MRK-02 annex captions; no model migration."""
import json
from uuid import uuid4
from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from .annex_notes import (ANNEX_NAME, DEFAULT_NOTES, TITLES, digest, is_target,
                          normalise_notes, read_file, read_state, render_notes)

class AnnexNotesForm(forms.Form):
    file_sha256 = forms.CharField(widget=forms.HiddenInput(), min_length=64, max_length=64)
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for index, title in enumerate(TITLES):
            self.fields[f'note_{index}'] = forms.CharField(
                label=f'Halaman {index+1} - {title}', required=False, max_length=240,
                widget=forms.Textarea(attrs={'rows': 2, 'cols': 90, 'style': 'width:95%;max-width:80em'}),
                help_text='Kosongkan untuk menghapus keterangan. Gunakan kalimat ringkas agar muat pada ruang semula.')
        self.fields['clear_all'] = forms.BooleanField(label='Hapus semua keterangan sumber pada delapan halaman', required=False)


def _guard(admin_obj, request, object_id):
    obj = get_object_or_404(admin_obj.get_queryset(request), pk=object_id)
    if not is_target(obj):
        raise Http404('Editor ini khusus lampiran PI MRK-02 Rev.06.')
    if obj.status not in {'draft', 'review'} or not admin_obj.has_change_permission(request, obj):
        raise PermissionDenied('Dokumen tidak dapat diedit dengan hak akses atau status saat ini.')
    return obj


def _save(admin_obj, request, object_id, attachment_id, token, values):
    from .models import Attachment, Document
    created_files = []
    try:
        with transaction.atomic():
            obj = get_object_or_404(admin_obj.get_queryset(request).select_for_update(), pk=object_id)
            if not is_target(obj) or obj.status not in {'draft', 'review'} or not admin_obj.has_change_permission(request, obj):
                raise PermissionDenied('Status atau hak akses dokumen sudah berubah; muat ulang halaman.')
            attachment = get_object_or_404(Attachment.objects.select_for_update(),
                pk=attachment_id, document_id=obj.pk, nama=ANNEX_NAME, jenis='form')
            current = read_file(attachment.berkas)
            if digest(current) != token:
                raise ValidationError('Lampiran telah diperbarui oleh proses lain. Muat ulang editor sebelum menyimpan.')
            state = read_state(current)
            notes = normalise_notes(values)
            if notes == state.notes:
                return False
            history_id = uuid4().hex
            result = render_notes(current, notes, history_id)
            storage, old_name = attachment.berkas.storage, attachment.berkas.name
            prefix = f'annex_note_history/{obj.pk}/{history_id}'
            before_path = storage.save(prefix+'/before.pdf', ContentFile(current))
            created_files.append((storage, before_path))
            if before_path != prefix+'/before.pdf':
                raise ValidationError('Lokasi backup tidak sesuai; penyimpanan dibatalkan.')
            attachment.berkas.save('Lampiran_Evaluasi_MR_Rev06.pdf', ContentFile(result), save=False)
            created_files.append((storage, attachment.berkas.name))
            receipt = {'document_id': obj.pk, 'attachment_id': attachment.pk,
                       'user_id': request.user.pk, 'saved_at': timezone.now().isoformat(),
                       'before_name': old_name, 'before_sha256': digest(current),
                       'new_name': attachment.berkas.name, 'new_sha256': digest(result),
                       'status_before': obj.status, 'status_after': 'draft'}
            receipt_name = storage.save(prefix+'/receipt.json', ContentFile(json.dumps(receipt, indent=2).encode()))
            created_files.append((storage, receipt_name))
            if receipt_name != prefix+'/receipt.json':
                raise ValidationError('Lokasi catatan backup tidak sesuai.')
            attachment.save(update_fields=['berkas'])
            Document.objects.filter(pk=obj.pk).update(status='draft', verifikator_tanggal=None,
                pengesah_tanggal=None, diperbarui_pada=timezone.now())
            admin_obj.log_change(request, obj, 'Keterangan PDF lampiran evaluasi Rev.06 diperbarui; salinan sebelum perubahan disimpan. Status Draft; tanggal verifikasi/pengesahan dikosongkan.')
    except Exception:
        for storage, name in reversed(created_files):
            try:
                storage.delete(name)
            except OSError:
                pass
        raise
    return True


def notes_view(self, request, object_id, attachment_id):
    from .models import Attachment
    if request.method not in {'GET', 'POST'}:
        return HttpResponseNotAllowed(['GET', 'POST'])
    obj = _guard(self, request, object_id)
    attachment = get_object_or_404(Attachment, pk=attachment_id, document_id=obj.pk,
                                 nama=ANNEX_NAME, jenis='form')
    error, state, raw = '', None, b''
    try:
        raw = read_file(attachment.berkas)
        state = read_state(raw)
    except (OSError, ValidationError) as exc:
        error = ' '.join(exc.messages) if isinstance(exc, ValidationError) else 'Berkas lampiran tidak dapat dibaca.'
    url = reverse(f'{self.admin_site.name}:smt_{self.model._meta.model_name}_annex_notes', args=[obj.pk, attachment.pk])
    if request.method == 'GET' and request.GET.get('backup') == '1':
        if not state or not state.history_id:
            raise Http404('Salinan sebelumnya belum tersedia.')
        name = f'annex_note_history/{obj.pk}/{state.history_id}/before.pdf'
        try:
            stream = attachment.berkas.storage.open(name, 'rb')
        except OSError as exc:
            raise Http404('Salinan sebelumnya tidak ditemukan.') from exc
        response = FileResponse(stream, as_attachment=True, filename='Lampiran_Rev06_sebelum_edit.pdf')
        response['Cache-Control'] = 'private, no-store'
        response['X-Content-Type-Options'] = 'nosniff'
        return response
    initial = {'file_sha256': digest(raw)}
    if state:
        initial.update({f'note_{i}': value for i, value in enumerate(state.notes)})
    form = AnnexNotesForm(request.POST if request.method == 'POST' else None, initial=initial)
    if request.method == 'POST' and form.is_valid() and not error:
        values = DEFAULT_NOTES if request.POST.get('action') == 'reset' else (
            ['']*8 if form.cleaned_data['clear_all'] else [form.cleaned_data[f'note_{i}'] for i in range(8)])
        try:
            changed = _save(self, request, obj.pk, attachment.pk, form.cleaned_data['file_sha256'], values)
        except ValidationError as exc:
            form.add_error(None, exc)
        except OSError:
            form.add_error(None, 'Penyimpanan berkas gagal. Tidak ada perubahan database; coba kembali setelah lokasi penyimpanan dapat diakses.')
        else:
            self.message_user(request, 'Keterangan disimpan. Unduh ulang PDF prosedur untuk melihat hasilnya.' if changed else 'Keterangan belum berubah; tidak ada berkas ditulis.', messages.SUCCESS if changed else messages.INFO)
            return redirect(url)
    context = {**self.admin_site.each_context(request), 'opts': self.model._meta,
               'title': 'Edit keterangan lampiran Rev.06', 'original': obj,
               'form': form, 'error': error,
               'change_url': reverse(f'{self.admin_site.name}:smt_{self.model._meta.model_name}_change', args=[obj.pk]),
               'pdf_url': reverse(f'{self.admin_site.name}:smt_{self.model._meta.model_name}_pdf', args=[obj.pk]),
               'previous_url': url+'?backup=1' if state and state.history_id else ''}
    response = TemplateResponse(request, 'admin/smt/annex_notes.html', context)
    response['Cache-Control'] = 'private, no-store'
    return response


def install(namespace):
    document_admin = namespace['DocumentAdmin']
    attachment_inline = namespace['AttachmentInline']
    if getattr(document_admin, '_annex_notes_installed', False):
        return
    original_urls = document_admin.get_urls
    def get_urls(self):
        return [path('<int:object_id>/annex-notes/<int:attachment_id>/',
                self.admin_site.admin_view(self.annex_notes_view),
                name=f'smt_{self.model._meta.model_name}_annex_notes')] + original_urls(self)
    document_admin.get_urls = get_urls
    document_admin.annex_notes_view = notes_view
    original_fields = attachment_inline.get_fields
    def get_fields(self, request, obj=None):
        fields = tuple(original_fields(self, request, obj))
        if obj and is_target(obj) and obj.status in {'draft','review'} and self.has_change_permission(request, obj):
            return fields + ('edit_notes',)
        return fields
    @admin.display(description='Edit isi keterangan')
    def edit_notes(self, attachment):
        if not attachment or not attachment.pk or attachment.nama != ANNEX_NAME or attachment.jenis != 'form' or not is_target(attachment.document):
            return '-'
        url = reverse(f'{self.admin_site.name}:smt_prosedurintegrasi_annex_notes', args=[attachment.document_id, attachment.pk])
        return format_html('<a href="{}" target="_blank" rel="noopener">Edit keterangan</a>', url)
    attachment_inline.get_fields = get_fields
    attachment_inline.readonly_fields = (*attachment_inline.readonly_fields, 'edit_notes')
    attachment_inline.edit_notes = edit_notes
    document_admin._annex_notes_installed = True
