from django import forms
from django.contrib import messages
from django.contrib.auth import logout
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import reverse

from .electronic_auth import begin_login, confirmed_intent
from .electronic_approval import (latest, OPEN, LABEL, pending, actor_row, eligible,
                                  allowed_url, start, act, roster_for)


class ApprovalForm(forms.Form):
    stamp = forms.CharField(widget=forms.HiddenInput)
    round_uid = forms.UUIDField(required=False, widget=forms.HiddenInput)
    decision = forms.ChoiceField(label='Keputusan', choices=[('sign','Setujui dan tanda tangani internal'),
                                          ('return','Kembalikan ke Draft')])
    note = forms.CharField(label='Catatan pengembalian', required=False, max_length=2000,
                           widget=forms.Textarea(attrs={'rows':3}))
    effective_date = forms.DateField(label='Tanggal berlaku (Pengesah)', required=False,
                                     widget=forms.DateInput(attrs={'type':'date'}))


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
    token = request.POST.get('confirm_token','') if request.method == 'POST' else request.GET.get('reauth','')
    confirmation = None
    confirmation_error = ''
    if token:
        try:
            confirmation = confirmed_intent(request, url, token)
        except ValidationError as exc:
            confirmation_error = '; '.join(exc.messages)
    form_data = confirmation if confirmation else (request.POST if request.method == 'POST' and not token else None)
    form = ApprovalForm(form_data, initial=initial)
    choices = []
    if can_start or can_sign:
        choices.append(('sign','Tanda tangani internal dan lanjutkan'))
    if can_return:
        choices.append(('return','Kembalikan ke Draft'))
    form.fields['decision'].choices = choices
    form.fields['decision'].widget = forms.HiddenInput()
    role = 'penyusun' if can_start else person['role'] if person else ''
    if role:
        form.fields['decision'].label = 'Keputusan ' + role.capitalize()
    submit_label = {'penyusun': 'Tanda Tangani Internal', 'verifikator': 'Verifikasi',
                    'pengesah': 'Pengesahan'}.get(role, 'Ajukan') + ' — Login Ulang'
    if not (can_sign and person and person['role']=='pengesah'):
        form.fields['effective_date'].widget = forms.HiddenInput()
    if not can_return:
        form.fields['note'].widget = forms.HiddenInput()
    if request.method == 'POST':
        if not choices:
            raise PermissionDenied
        if (not token or confirmation) and form.is_valid():
            try:
                values = form.cleaned_data
                if not token:
                    login_path = reverse(f'{self.admin_site.name}:login')
                    destination = begin_login(request, url, login_path, values)
                    logout(request)
                    response = redirect(destination)
                    response['Cache-Control'] = 'private, no-store'
                    response['Referrer-Policy'] = 'same-origin'
                    return response
                confirmed_intent(request, url, token, consume=True)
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
                confirmation = None
            except (IntegrityError, OperationalError):
                confirmation = None
                form.add_error(None, 'Terjadi perubahan bersamaan atau database sibuk. Muat ulang; jangan kirim ulang otomatis.')
    events = list(round.events.all()) if round else []
    signed = {str(e.actor_id):e for e in events if e.action=='sign'}
    rows = [dict(row, signed=signed.get(row['user_id'])) for row in round.roster] if round else []
    roster_error = ''
    if not active and obj.status in ('draft', 'review'):
        try:
            rows = [dict(row, signed=None) for row in roster_for(obj)]
        except ValidationError as exc:
            roster_error = '; '.join(exc.messages)
            rows = []
    state = round.state if active or (round and round.state == 'approved') else (
        'preparing' if obj.status in ('draft','review') else 'legacy')
    states = ['preparing','verifying','approving']
    stages = [dict(label=label, status=('Selesai' if state == 'approved' or
                     (state in states and states.index(state) > i) else
                     'Tahap aktif' if state == key else 'Menunggu'))
              for i,(key,label) in enumerate(zip(states,['Penyusun','Verifikator','Pengesah']))]
    rounds = obj.electronic_rounds.defer('final_pdf').prefetch_related('events').order_by('-pk')
    response = TemplateResponse(request, 'admin/smt/electronic_approval.html', {
        **self.admin_site.each_context(request), 'opts':self.model._meta, 'original':obj,
        'title':'Persetujuan Elektronik Internal SMT', 'form':form, 'workflow_url':url,
        'waiting': pending(round) if active else [],
        'can_approve': bool(can_start or can_sign), 'can_return': can_return,
        'round':round, 'phase':LABEL.get(round.state, round.state) if round else ('Dokumen historis (workflow lama)' if obj.status in ('active','retired') else 'Belum diajukan'),
        'rows': rows, 'events':events, 'stages':stages, 'roster_error':roster_error, 'submit_label':submit_label, 'rounds':rounds, 'can_action':bool(choices),
        'mail': round.mail.order_by('id') if round else [],
        'confirm_token':token if confirmation else '', 'confirmation':confirmation,
        'confirmation_error':confirmation_error,
    }, status=403 if request.method == 'POST' and confirmation_error else 200)
    response['Cache-Control'] = 'private, no-store'
    response['Referrer-Policy'] = 'same-origin'
    return response
