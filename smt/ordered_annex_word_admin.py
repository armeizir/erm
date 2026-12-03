"""Preview then apply a signed Word import through the existing annex transaction."""
import copy
import json

from django import forms
from django.contrib import messages
from django.core import signing
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponseNotAllowed
from django.shortcuts import redirect
from django.template.response import TemplateResponse

from .ordered_annex import validate_data, get_item, kind, display_number
from .ordered_annex_word import MAX_UPLOAD, differences, import_word

SALT = 'smt.ordered-annex.word-upload.v1'


class WordUploadForm(forms.Form):
    word_file = forms.FileField(label='Word hasil edit (.docx)', widget=forms.ClearableFileInput(attrs={'accept': '.docx'}))
    state_sha = forms.CharField(min_length=64, max_length=64, widget=forms.HiddenInput)
    document_stamp = forms.CharField(max_length=100, widget=forms.HiddenInput)

    def clean_word_file(self):
        f = self.cleaned_data['word_file']
        if not f.name.lower().endswith('.docx') or not 0 < f.size <= MAX_UPLOAD:
            raise ValidationError('Pilih file .docx maksimal 5 MB.')
        return f


def upload_view(self, request, object_id, number):
    from .ordered_annex_admin import _document, _state, _url, _persist, digest
    if request.method not in {'GET', 'POST'}: return HttpResponseNotAllowed(['GET', 'POST'])
    obj = _document(self, request, object_id, True)
    # Stable keys stay unchanged when visible numbers move.
    try:
        _, raw, state = _state(obj)
        shown = display_number(state.data, number)
        if kind(state.data, number) != 'content': raise Http404
    except ValidationError as exc: raise Http404 from exc
    item = get_item(state.data, number)
    initial = {'state_sha': digest(raw), 'document_stamp': obj.diperbarui_pada.isoformat()}
    applying = request.method == 'POST' and request.POST.get('action') == 'apply'
    form = WordUploadForm(request.POST if request.method == 'POST' and not applying else None,
                          request.FILES if request.method == 'POST' and not applying else None, initial=initial)
    candidate = ''; changes = None; legacy = False; error = ''
    try:
        if applying:
            token = request.POST.get('candidate', '')
            if not token or len(token) > 650_000: raise ValidationError('Pratinjau tidak valid. Unggah dan periksa Word kembali.')
            try: value = signing.loads(token, salt=SALT, max_age=1800)
            except signing.BadSignature as exc: raise ValidationError('Pratinjau tidak valid atau sudah kedaluwarsa. Unggah dan periksa Word kembali.') from exc
            if value.get('document') != obj.pk or value.get('number') != number or value.get('user') != request.user.pk:
                raise ValidationError('Pratinjau bukan milik pengguna atau lampiran ini.')
            if value['state_sha'] != initial['state_sha'] or value['document_stamp'] != initial['document_stamp']:
                raise ValidationError('Dokumen atau lampiran telah berubah. Unggah dan periksa Word kembali.')
            data = copy.deepcopy(state.data); target = get_item(data, number); target.clear(); target.update(value['item']); validate_data(data)
            changed = _persist(self, request, obj.pk, value['state_sha'], value['document_stamp'], data, f'Lampiran {shown} / Unggah Word')
            self.message_user(request, 'Word diterapkan. Isi lampiran, PDF, Word dan Excel memakai data terbaru; status Draft.' if changed else 'Tidak ada perubahan isi.', messages.SUCCESS)
            return redirect(_url(self, 'change', obj.pk))
        if request.method == 'POST' and form.is_valid():
            if form.cleaned_data['state_sha'] != initial['state_sha'] or form.cleaned_data['document_stamp'] != initial['document_stamp']:
                raise ValidationError('Dokumen atau lampiran telah berubah. Muat ulang halaman, lalu unggah kembali.')
            data, legacy = import_word(form.cleaned_data['word_file'].read(MAX_UPLOAD+1), state.data, number)
            changes = differences(item, get_item(data, number))
            if changes:
                value = {**initial, 'document': obj.pk, 'number': number, 'user': request.user.pk, 'item': get_item(data, number)}
                candidate = signing.dumps(value, salt=SALT, compress=True)
    except ValidationError as exc: error = ' '.join(exc.messages)
    except OSError: error = 'Berkas gagal dibaca/disimpan; isi sebelumnya tetap digunakan. Unggah dan periksa Word kembali.'
    context = {**self.admin_site.each_context(request), 'opts': self.model._meta, 'original': obj,
               'title': f'Unggah Word Lampiran {shown} - {item["title"]}', 'form': form,
               'changes': changes, 'candidate': candidate, 'legacy': legacy, 'upload_error': error,
               'back_url': _url(self, 'change', obj.pk), 'word_url': _url(self, 'ordered_download', obj.pk, number)+'?format=docx',
               'number': shown}
    response = TemplateResponse(request, 'admin/smt/ordered_annex_word_upload.html', context)
    response['Cache-Control'] = 'private, no-store'; response['X-Content-Type-Options'] = 'nosniff'
    return response
