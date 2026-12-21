from django import forms
from django.contrib import admin,messages
from django.core.exceptions import PermissionDenied,ValidationError
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404,redirect,render
from django.urls import path,reverse
from django.utils.html import format_html
from . import pi_control_service as svc
from .pi_control_models import PIControlAssessment,PIControlReview
from .models import ReAssessmentItem,ProfilRisikoKorporatPenyebab

class AssessmentForm(forms.ModelForm):
    class Meta:
        model=PIControlAssessment
        fields=("unit_risk","corporate_cause","period","q1","q2","q3","evidence","note")
    def clean(self):
        d=super().clean()
        a=d.get("unit_risk");b=d.get("corporate_cause")
        try:svc.subject(a.pk if a else None,b.pk if b else None)
        except ValidationError as exc:self.add_error(None,exc)
        for name in ("evidence","note"):
            if not str(d.get(name) or "").strip():self.add_error(name,"Wajib diisi.")
        if len(str(d.get("note") or ""))>5000:self.add_error("note","Maksimum 5000 karakter.")
        return d

class ReviewForm(forms.Form):
    decision=forms.ChoiceField(label="Keputusan review",choices=[("verified","Diverifikasi"),("returned","Dikembalikan")])
    note=forms.CharField(label="Catatan review",max_length=3000,widget=forms.Textarea)

class PIControlAdmin(admin.ModelAdmin):
    form=AssessmentForm
    list_display=("id","unit","period","score","rating","factor","submitted_by","review_status","review_link")
    list_filter=("period","rating")
    list_select_related=("unit","submitted_by","review","review__reviewed_by")
    actions=None
    fields=("unit_risk","corporate_cause","period","q1","q2","q3","evidence","note","unit","score","rating","factor","method_version","control_snapshot","submitted_by","submitted_at","review_status","review_details")
    readonly_fields=("unit","score","rating","factor","method_version","control_snapshot","submitted_by","submitted_at","review_status","review_details")
    def get_fields(self,request,obj=None):
        return self.fields if obj else AssessmentForm.Meta.fields
    def get_readonly_fields(self,request,obj=None):
        return self.fields if obj else self.readonly_fields
    def get_queryset(self,request):
        return svc.scope(request.user,super().get_queryset(request))
    def has_view_permission(self,request,obj=None):
        u=request.user
        if not svc.staff(u) or not u.has_perm("risk.view_picontrolassessment"):return False
        if obj is not None:return self.get_queryset(request).filter(pk=obj.pk).exists()
        return bool(u.is_superuser or svc.mrk(u) or svc.author_units(u) or svc.reviewer_units(u) or svc.roles(u,"RISK_CHAMPION"))
    def has_add_permission(self,request):
        return self.has_view_permission(request) and bool(svc.author_units(request.user))
    def has_change_permission(self,request,obj=None):return False
    def has_delete_permission(self,request,obj=None):return False
    def formfield_for_foreignkey(self,db_field,request,**kwargs):
        units=svc.author_units(request.user)
        if db_field.name=="unit_risk":
            kwargs["queryset"]=ReAssessmentItem.objects.filter(unit_bisnis_id__in=units,summary__unit_bisnis_id__in=units,is_active=True).exclude(existing_control__isnull=True).exclude(existing_control="")
        elif db_field.name=="corporate_cause":
            kwargs["queryset"]=ProfilRisikoKorporatPenyebab.objects.filter(pemilik_risiko_id__in=units).exclude(existing_control__isnull=True).exclude(existing_control="")
        return super().formfield_for_foreignkey(db_field,request,**kwargs)
    def save_model(self,request,obj,form,change):
        if change or not self.has_add_permission(request):raise PermissionDenied
        svc.fill(request.user,obj)
        super().save_model(request,obj,form,change)
    @admin.display(description="Status review")
    def review_status(self,obj):
        r=getattr(obj,"review",None)
        return r.get_decision_display() if r else "Menunggu review"
    @admin.display(description="Riwayat review")
    def review_details(self,obj):
        r=getattr(obj,"review",None)
        return f"{r.reviewed_by} | {r.reviewed_at} | {r.note}" if r else "Belum direview."
    @admin.display(description="Aksi")
    def review_link(self,obj):
        if getattr(obj,"review",None):return "Selesai"
        return format_html('<a href="{}">Review</a>',reverse(self.admin_site.name+":risk_picontrolassessment_review",args=[obj.pk]))
    def get_urls(self):
        return [path("<int:pk>/review/",self.admin_site.admin_view(self.review_view),name="risk_picontrolassessment_review")]+super().get_urls()
    def review_view(self,request,pk):
        if request.method not in ("GET","POST"):return HttpResponseNotAllowed(["GET","POST"])
        obj=get_object_or_404(self.get_queryset(request),pk=pk)
        if not svc.can_review(request.user,obj):raise PermissionDenied
        if getattr(obj,"review",None):raise PermissionDenied
        form=ReviewForm(request.POST or None)
        if request.method=="POST" and form.is_valid():
            try:svc.review(request.user,pk,**form.cleaned_data)
            except ValidationError as e:form.add_error(None,e)
            else:
                messages.success(request,"Review disimpan. Tidak mengubah profil atau nilai risiko.")
                return redirect(reverse(self.admin_site.name+":risk_picontrolassessment_changelist"))
        request.current_app=self.admin_site.name
        return render(request,"admin/risk/pi_control/review.html",dict(self.admin_site.each_context(request),title="Review Efektivitas Kontrol",opts=self.model._meta,assessment=obj,form=form))

def register(site):
    site.register(PIControlAssessment,PIControlAdmin)
