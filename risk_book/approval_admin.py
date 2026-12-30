import hashlib
from django import forms
from django.db.models import Count
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse,HttpResponseNotAllowed,Http404
from django.shortcuts import get_object_or_404,redirect
from django.template.response import TemplateResponse
from django.urls import path,reverse
from .models import RiskProfileBook
from .approval_models import BookApprovalRound
from . import approval_service as s

class RosterForm(forms.Form):
    preparer=forms.ModelMultipleChoiceField(label='Penyusun',queryset=get_user_model().objects.none())
    verifier=forms.ModelMultipleChoiceField(label='Verifikator',queryset=get_user_model().objects.none())
    approver=forms.ModelMultipleChoiceField(label='Pengesah',queryset=get_user_model().objects.none())
    confirm=forms.BooleanField(label='Saya telah memeriksa isi dan menetapkan tim pengesahan.')
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw)
        for role in s.ROLES:self.fields[role].queryset=get_user_model().objects.filter(is_active=True,is_staff=True).order_by('username')

def private(response):
    response['Cache-Control']='private, no-store'
    response['X-Content-Type-Options']='nosniff'
    return response

class BookApprovalMixin:
    def get_urls(self):
        wrap=self.admin_site.admin_view
        return [
            path('approval-inbox/',wrap(self.approval_inbox),name='risk_book_approval_inbox'),
            path('<int:pk>/approval/',wrap(self.approval_view),name='risk_book_approval'),
            path('approval/<uuid:uid>/verify/',wrap(self.approval_verify),name='risk_book_approval_verify'),
            path('approval/<uuid:uid>/final/',wrap(self.approval_final),name='risk_book_approval_final'),
        ]+super().get_urls()
    def approval_url(self,pk):
        return reverse(self.admin_site.name+':risk_book_approval',args=[pk])
    def approval_inbox(self,request):
        if request.method!='GET':return HttpResponseNotAllowed(['GET'])
        if not request.user.is_active or not request.user.is_staff:raise PermissionDenied
        rows=[]
        for r in BookApprovalRound.objects.filter(state__in=s.ACTIVE_STATES).select_related('book').defer('final_pdf'):
            if s.is_admin(request.user) or s.assigned(request.user,r):
                rows.append({'round':r,'url':self.approval_url(r.book_id)})
        return private(TemplateResponse(request,'admin/risk_book/approval_inbox.html',
            dict(self.admin_site.each_context(request),title='Persetujuan Buku Profil Risiko',rows=rows)))
    def approval_view(self,request,pk):
        if request.method not in ('GET','POST'):return HttpResponseNotAllowed(['GET','POST'])
        book=get_object_or_404(RiskProfileBook,pk=pk);r=s.current(book)
        administrator=s.is_admin(request.user)
        if not administrator and not s.assigned(request.user,r):raise PermissionDenied
        form=RosterForm()
        if request.method=='POST':
            action=request.POST.get('action')
            try:
                if action=='start':
                    if not administrator:raise PermissionDenied
                    form=RosterForm(request.POST)
                    if not form.is_valid():raise s.ApprovalError('Roster atau konfirmasi belum lengkap.')
                    roster={k:list(form.cleaned_data[k].values_list('pk',flat=True)) for k in s.ROLES}
                    s.start(pk,request.user,roster,request.POST.get('hash',''),form.cleaned_data['confirm'])
                elif action=='cancel':
                    s.cancel(pk,request.user,request.POST.get('uid'),request.POST.get('note'),request.POST.get('confirm')=='yes')
                elif action in ('approve','return'):
                    url=''
                    if r:
                        url=request.build_absolute_uri(reverse(self.admin_site.name+':risk_book_approval_verify',args=[r.uid]))
                    if action=='approve' and r and r.state=='approving' and not settings.DEBUG and not request.is_secure():
                        raise s.ApprovalError('Pengesahan production harus menggunakan HTTPS.')
                    s.act(pk,request.user,request.POST.get('uid'),request.POST.get('hash',''),action,
                          request.POST.get('note'),request.POST.get('confirm')=='yes',url)
                else:raise s.ApprovalError('Aksi tidak valid.')
                messages.success(request,'Tindakan workflow tercatat.')
                return redirect(self.approval_url(pk))
            except s.ApprovalError as exc:messages.error(request,str(exc))
        r=s.current(book);missing=[];digest='';error=''
        if administrator and (not r or r.state=='returned'):
            try:
                data=s.data_for(book);missing=s.readiness(data);digest=s.content_hash(book,data)
            except s.ApprovalError as exc:error=str(exc)
        roster=[]
        if r:
            users=get_user_model().objects.in_bulk([i for role in s.ROLES for i in r.roster.get(role,[])])
            approvals=set(r.events.filter(action='approve').values_list('actor_id',flat=True))
            for role in s.ROLES:
                for uid in r.roster.get(role,[]):
                    u=users.get(uid)
                    roster.append({'role':s.LABELS[role],'name':(u.get_full_name() or u.get_username()) if u else 'Akun tidak tersedia','done':uid in approvals})
        context=dict(self.admin_site.each_context(request),title='Pengesahan Buku Profil Risiko',book=book,
            round=r,form=form,administrator=administrator,missing=missing,error=error,digest=digest,roster=roster,
            mail_summary=list(r.mails.values("stage","state").annotate(total=Count("pk")).order_by("stage","state")) if r else [],
            history=list(book.approval_rounds.defer('final_pdf').exclude(pk=r.pk if r else 0).prefetch_related('events')) if administrator else [],
            can_act=s.can_act(request.user,r),can_cancel=bool(administrator and r and r.state in s.STAGES),
            can_start=bool(administrator and (not r or r.state=='returned') and not missing and not error and digest),
            may_preview=s.can_read(request.user,book),preview_url=self.preview_url(pk),
            editor_url=self.builder_url(pk) if administrator else '',
            inbox_url=reverse(self.admin_site.name+':risk_book_approval_inbox'),
            verify_url=reverse(self.admin_site.name+':risk_book_approval_verify',args=[r.uid]) if r and r.state=='approved' else '',
            final_url=reverse(self.admin_site.name+':risk_book_approval_final',args=[r.uid]) if r and r.state=='approved' else '')
        return private(TemplateResponse(request,'admin/risk_book/approval.html',context))
    def _approved_round(self,request,uid):
        r=get_object_or_404(BookApprovalRound.objects.select_related('book'),uid=uid,state='approved')
        if not (s.is_admin(request.user) or s.assigned(request.user,r)):raise PermissionDenied
        if not r.final_pdf or hashlib.sha256(bytes(r.final_pdf)).hexdigest()!=r.pdf_hash:
            raise Http404('Integritas PDF tidak cocok.')
        return r
    def approval_verify(self,request,uid):
        if request.method!='GET':return HttpResponseNotAllowed(['GET'])
        r=self._approved_round(request,uid)
        return private(TemplateResponse(request,'admin/risk_book/approval_verify.html',
            dict(self.admin_site.each_context(request),title='Verifikasi Buku Profil Risiko',round=r,book=r.book,
                 final_url=reverse(self.admin_site.name+':risk_book_approval_final',args=[uid]))))
    def approval_final(self,request,uid):
        if request.method!='GET':return HttpResponseNotAllowed(['GET'])
        r=self._approved_round(request,uid)
        response=HttpResponse(bytes(r.final_pdf),content_type='application/pdf')
        response['Content-Disposition']=f'attachment; filename="Risk_Profile_{r.book.year}_Approved_{r.book_id}.pdf"'
        return private(response)
