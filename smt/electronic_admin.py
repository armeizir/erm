from django import forms
from django.contrib import messages
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from .electronic_approval import (latest, OPEN, LABEL, pending, actor_row, eligible,
                                  allowed_url, start, act)


class ApprovalForm(forms.Form):
    stamp = forms.CharField(widget=forms.HiddenInput)
    round_uid = forms.UUIDField(required=False, widget=forms.HiddenInput)
    decision = forms.ChoiceField(choices=[('sign','Setujui dan tanda tangani internal'),
                                          ('return','Kembalikan ke Draft')])
    password = forms.CharField(label='Konfirmasi password akun', widget=forms.PasswordInput,
                               max_length=256)
    note = forms.CharField(label='Catatan pengembalian', required=False, max_length=2000,
                           widget=forms.Textarea(attrs={'rows':3}))
    effective_date = forms.DateField(label='Tanggal berlaku (Pengesah)', required=False,
                                     widget=forms.DateInput(attrs={'type':'date'}))


def reauthenticate(request, password):
    key = f'smt:approval:reauth:{request.user.pk}'
    try:
        cache.add(key, 0, timeout=300)
        count = cache.incr(key)
    except Exception as exc:
        raise ValidationError('Layanan validasi sementara tidak tersedia.') from exc
    if count > 5:
        raise ValidationError('Terlalu banyak percobaan. Tunggu sedikitnya lima menit.')
    if not request.user.check_password(password):
        raise ValidationError('Konfirmasi password tidak sesuai.')
    cache.delete(key)


def workflow_view(self, request, object_id):
    from django.http import HttpResponseNotAllowed
    if request.method not in ('GET','POST'):
        return HttpResponseNotAllowed(['GET','POST'])
    obj = get_object_or_404(self.get_queryset(request), pk=object_id)
    if not self.has_view_or_change_permission(request, obj):
        raise PermissionDenied
    round = latest(obj)
    active = round and round.state in OPEN
    person = actor_row(round, request.user) if active else None
    can_change = self.approval_change_permission(request, obj)
    can_start = bool(not active and obj.status in ('draft','review') and can_change
                     and str(obj.penyusun_user_id) == str(request.user.pk))
    can_sign = bool(active and person and can_change and eligible(obj, person, request.user)
                    and person['user_id'] in [p['user_id'] for p in pending(round)])
    can_return = bool(active and person and can_change and eligible(obj, person, request.user)
                      and (can_sign or str(obj.penyusun_user_id) == str(request.user.pk)))
    url = reverse(f'{self.admin_site.name}:smt_{self.model._meta.model_name}_electronic', args=[obj.pk])
    initial = {'stamp': round.stamp if active else obj.diperbarui_pada.isoformat(),
               'round_uid': round.uid if active else None,
               'decision': 'sign' if can_sign or can_start else 'return',
               'effective_date': obj.tanggal_berlaku}
    form = ApprovalForm(request.POST if request.method == 'POST' else None, initial=initial)
    choices = []
    if can_start or can_sign:
        choices.append(('sign','Tanda tangani internal dan lanjutkan'))
    if can_return:
        choices.append(('return','Kembalikan ke Draft'))
    form.fields['decision'].choices = choices
    if not (can_sign and person and person['role']=='pengesah'):
        form.fields['effective_date'].widget = forms.HiddenInput()
    if not can_return:
        form.fields['note'].widget = forms.HiddenInput()
    if request.method == 'POST':
        if not choices:
            raise PermissionDenied
        if form.is_valid():
            try:
                values = form.cleaned_data
                reauthenticate(request, values['password'])
                with transaction.atomic():
                    if can_start:
                        if values['round_uid'] or values['decision'] != 'sign':
                            raise ValidationError('Formulir tidak sesuai. Muat ulang halaman.')
                        result = start(obj.pk, request.user, values['stamp'], allowed_url(url))
                    else:
                        result = act(obj.pk, request.user, values['round_uid'], values['stamp'],
                            values['decision'], values['note'], values['effective_date'],
                            allow_previous=lambda previous: self.approval_change_permission(request, previous))
                    self.log_change(request, obj, f'Persetujuan elektronik internal {result.uid}: {values["decision"]}; tahap {result.state}.')
                    if result.state == 'approved' and obj.revisi_sebelumnya_id:
                        self.log_change(request, obj.revisi_sebelumnya, f'Tidak Berlaku; digantikan ID {obj.pk} melalui workflow {result.uid}.')
                self.message_user(request, 'Tindakan persetujuan internal tercatat. Email masuk antrean.', messages.SUCCESS)
                return redirect(url)
            except ValidationError as exc:
                form.add_error(None, '; '.join(exc.messages))
            except (IntegrityError, OperationalError):
                form.add_error(None, 'Terjadi perubahan bersamaan atau database sibuk. Muat ulang; jangan kirim ulang otomatis.')
    events = list(round.events.all()) if round else []
    signed = {str(e.actor_id):e for e in events if e.action=='sign'}
    rows = [dict(row, signed=signed.get(row['user_id'])) for row in round.roster] if round else []
    rounds = obj.electronic_rounds.defer('final_pdf').prefetch_related('events').order_by('-pk')
    response = TemplateResponse(request, 'admin/smt/electronic_approval.html', {
        **self.admin_site.each_context(request), 'opts':self.model._meta, 'original':obj,
        'title':'Persetujuan Elektronik Internal SMT', 'form':form,
        'round':round, 'phase':LABEL.get(round.state, round.state) if round else ('Dokumen historis (workflow lama)' if obj.status in ('active','retired') else 'Belum diajukan'),
        'rows': rows, 'events':events, 'rounds':rounds, 'can_action':bool(choices),
        'mail': round.mail.order_by('id') if round else [],
    })
    response['Cache-Control'] = 'private, no-store'
    return response
