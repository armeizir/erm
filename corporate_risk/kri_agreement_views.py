"""Superuser-only BA workspace; creates new records, never updates KRI/RAS/EWS."""
from . import kri_takeout_state as take
import hashlib
import json
from io import BytesIO
from django import forms
from django.contrib.admin.views.main import IncorrectLookupParameters
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from .kri_agreement_models import KRIAgreement, KRIAgreementItem, KRIAgreementEvidence
from .kri_agreement_doc import generate
from .kri_agreement_preview import printable_word
from .kri_agreement_signers import signer_field, configure_signers, resolve_signers

PREFIX="corporate_risk_corporatekridraft_kri_ba_"
BASE="admin/corporate_risk/kri_agreement/"
PDF_LIMIT=10*1024*1024

def digest(data):
    return hashlib.sha256(data).hexdigest()

def url(admin, name, *args):
    return reverse(admin.admin_site.name+":"+PREFIX+name,args=args)

def authorize(admin, request):
    if not admin.has_view_permission(request) or not request.user.is_superuser:
        raise PermissionDenied

def context(admin,request,**kw):
    return dict(admin.admin_site.each_context(request),opts=admin.model._meta,
                ba_list=url(admin,"list"),ba_create=url(admin,"create"),**kw)

class AgreementForm(forms.Form):
    number=forms.CharField(label="Nomor BA",max_length=160)
    meeting_date=forms.DateField(label="Tanggal pembahasan",widget=forms.DateInput(attrs={"type":"date"},format="%Y-%m-%d"))
    location=forms.CharField(label="Tempat",max_length=100,initial="Batam")
    bpo_position=signer_field("BPO")
    mrk_position=signer_field("MRK")
    dir_bpo_position=signer_field("Direktur Pembina BPO")
    dir_mrk_position=signer_field("Direktur Pembina MRK")

    def __init__(self,*args,proposers=(),**kwargs):
        super().__init__(*args,**kwargs)
        configure_signers(self,set(proposers))
    confirm=forms.BooleanField(label="Saya telah memeriksa indikator, satuan, ambang, bobot, pemetaan risiko, identitas pejabat dan kewenangan kedua Direktur Pembina; dokumen dibuat untuk penandatanganan.")

    def clean_number(self):
        n=self.cleaned_data["number"].strip()
        if KRIAgreement.objects.filter(number=n).exists():
            raise forms.ValidationError("Nomor BA sudah digunakan. Gunakan nomor revisi yang sah untuk BA baru.")
        return n

class EvidenceForm(forms.Form):
    pdf=forms.FileField(label="PDF BA yang telah ditandatangani")
    confirm=forms.BooleanField(label="Saya telah memeriksa bahwa berkas ini adalah BA yang sesuai dan telah ditandatangani oleh pihak-pihak yang tercantum.")

    def clean_pdf(self):
        f=self.cleaned_data["pdf"]
        if f.size>PDF_LIMIT:
            raise forms.ValidationError("Ukuran maksimum 10 MB.")
        if not f.name.lower().endswith(".pdf"):
            raise forms.ValidationError("Gunakan berkas PDF.")
        data=f.read()
        if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-2048:]:
            raise forms.ValidationError("Header atau penutup PDF tidak ditemukan.")
        from pypdf import PdfReader
        try:
            reader=PdfReader(BytesIO(data))
            if reader.is_encrypted or len(reader.pages)<1:
                raise ValueError("PDF terenkripsi/kosong")
        except Exception:
            raise forms.ValidationError("PDF tidak dapat dibaca atau terenkripsi.")
        return data

def listing(admin,request):
    authorize(admin,request)
    agreements=KRIAgreement.objects.defer("document").select_related("risk__summary").annotate(
        item_count=Count("items"),signed=Exists(KRIAgreementEvidence.objects.filter(agreement_id=OuterRef("pk"))))
    from django.core.paginator import Paginator
    page=Paginator(agreements,30).get_page(request.GET.get("page"))
    results=[{"obj":a,"detail":url(admin,"detail",a.pk),"signed":a.signed} for a in page]
    return render(request,BASE+"list.html",context(admin,request,title="BA Kesepakatan KRI",results=results,page=page))

def rows_for(admin,request):
    original=request.GET
    try:
        q=original.copy()
        for key in ("p","all","kri_export"):
            q.pop(key,None)
        request.GET=q
        return list(admin.get_changelist_instance(request).queryset.select_related("risk__summary")[:201])
    finally:
        request.GET=original

def snapshot_row(r, unit, method):
    n=r.source_notes or {}
    approval,valid=take.approval(r)
    provenance = {}
    if valid:
        provenance = {
            "weight_approval_id": approval.pk,
            "weight_source": take.source(r),
            "weight_approval_signature": approval.signature,
            "weight_approval_mode": approval.mode,
            "weight_approval_actor": approval.actor_name,
        }
    return dict(**provenance,kri_id=r.pk,code=r.code,indicator=r.indicator,category=r.category,domain=r.domain,
                revision=r.revision,unit=unit,method=method,green=r.green,yellow=r.yellow,red=r.red,
                frequency=r.frequency,pic=r.pic,evidence=r.evidence,weight_pct=take.effective(r),
                weight_exact=take.exact(r),proposed_takeout=take.blocked(r),
                source_file=r.source_file,source_sheet=n.get("source_sheet"),source_row=n.get("source_row"),
                source_sha256=r.source_sha256,review_notes=r.review_notes,
                agreement_notes=n.get("notes"),classification_note=n.get("classification_note"))

def create(admin,request):
    from .kri_workflow import ba_error
    authorize(admin,request)
    if request.method not in ("GET","POST"):
        return HttpResponseBadRequest("Metode tidak valid.")
    try:
        candidates=rows_for(admin,request)
    except IncorrectLookupParameters:
        return HttpResponseBadRequest("Filter KRI tidak valid.")
    if len(candidates)>200:
        return HttpResponseBadRequest("Persempit filter KRI hingga maksimum 200 indikator sebelum membuat BA.")
    form=AgreementForm(request.POST or None,proposers={r.proposer for r in candidates})
    selected=set(request.POST.getlist("ids"))
    errors=[]
    if request.method=="POST" and form.is_valid():
        by_id={str(r.pk):r for r in candidates}
        chosen=[r for r in candidates if str(r.pk) in selected]
        if not selected or not selected.issubset(by_id):
            errors.append("Pilih minimal satu KRI yang termasuk dalam hasil filter.")
        if len({(r.risk_id,r.proposer) for r in chosen})!=1:
            errors.append("Satu BA hanya untuk satu risiko korporat dan satu unit BPO.")
        for r in chosen:
            workflow_error=ba_error(r,request.POST.get("unit_"+str(r.pk),""),request.POST.get("method_"+str(r.pk),""))
            if workflow_error:errors.append(f"{r.code}: {workflow_error}")
            if not request.POST.get("unit_"+str(r.pk),"").strip():
                errors.append(f"{r.code}: satuan wajib diisi (gunakan 'Tidak berlaku' bila relevan).")
            if len(request.POST.get("unit_"+str(r.pk),""))>100 or len(request.POST.get("method_"+str(r.pk),""))>1500:
                errors.append(f"{r.code}: satuan/metode terlalu panjang.")
            if take.blocked(r):
                errors.append(f"{r.code}: masih berstatus usul takeout; selesaikan review sebelum dimasukkan ke BA.")
        if not errors:
            # Verify the user-reviewed source is still current; stale page cannot silently create a different BA.
            expected={str(r.pk):row_token(r) for r in chosen}
            if any(request.POST.get("token_"+k)!=v for k,v in expected.items()):
                errors.append("Data KRI berubah. Periksa ulang halaman dan buat kembali BA.")
        if not errors:
            try:
                signers=resolve_signers(form.cleaned_data,chosen[0].proposer)
            except forms.ValidationError as exc:
                errors.extend(exc.messages)
        if not errors:
            d=form.cleaned_data
            risk=chosen[0].risk
            snap=dict(number=d["number"],meeting_date=d["meeting_date"].isoformat(),location=d["location"],
                      risk_id=risk.pk,risk_no=risk.no_risiko,risk_title=risk.peristiwa_risiko,year=risk.summary.tahun,
                      proposer=chosen[0].proposer,
                      signatories=signers,
                      rows=[snapshot_row(r,request.POST["unit_"+str(r.pk)].strip(),
                                         request.POST.get("method_"+str(r.pk),"").strip()) for r in chosen])
            try:
                with transaction.atomic():
                    from django.db.models import Q

                    group_filter = Q(pk__in=[])
                    for r in chosen:
                        group_filter |= Q(
                            risk_id=r.risk_id,
                            proposer=r.proposer,
                            domain=r.domain,
                        )

                    group_rows = list(
                        admin.model.objects.select_for_update()
                        .filter(group_filter)
                        .select_related("risk__summary")
                        .order_by("pk")
                    )

                    locked_by_id = {r.pk: r for r in group_rows}
                    locked = [
                        locked_by_id[r.pk] for r in chosen
                        if r.pk in locked_by_id
                    ]
                    if len(locked)!=len(chosen) or any(row_token(r)!=expected[str(r.pk)] for r in locked):
                        raise StaleKRI
                    if any(ba_error(r,request.POST.get("unit_"+str(r.pk),""),request.POST.get("method_"+str(r.pk),"")) for r in locked):
                        raise StaleKRI
                    # Revalidate current master identities before archiving.
                    if resolve_signers(d,chosen[0].proposer)!=signers:
                        raise StaleKRI
                    # Freeze the final reviewed data while group rows are locked.
                    snap["rows"] = [
                        snapshot_row(
                            r,
                            request.POST["unit_"+str(r.pk)].strip(),
                            request.POST.get("method_"+str(r.pk),"").strip(),
                        )
                        for r in locked
                    ]

                    doc = generate(snap)
                    raw = json.dumps(
                        snap,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                        default=str,
                    ).encode()

                    agreement=KRIAgreement.objects.create(number=d["number"],meeting_date=d["meeting_date"],risk=risk,
                        **{k+"_user_id":s["user_id"] for k,s in signers.items()},
                        proposer=chosen[0].proposer,snapshot=snap,snapshot_sha256=digest(raw),
                        document=doc,document_sha256=digest(doc),created_by=request.user.get_username())
                    KRIAgreementItem.objects.bulk_create([KRIAgreementItem(agreement=agreement,kri=r) for r in chosen])
                return redirect(url(admin,"detail",agreement.pk))
            except StaleKRI:
                errors.append("KRI atau identitas user berubah saat penyimpanan. Periksa ulang.")
            except forms.ValidationError as exc:
                errors.extend(exc.messages)
            except IntegrityError:
                errors.append("Penyimpanan gagal (nomor BA mungkin sudah digunakan).")
    records=[]
    for r in candidates:
        n=r.source_notes or {}
        records.append(dict(r=r,token=row_token(r),selected=str(r.pk) in selected,
            unit=request.POST.get("unit_"+str(r.pk),n.get("target_unit") or ""),
            method=request.POST.get("method_"+str(r.pk),n.get("measurement_method") or ""),
            weight=take.effective(r),takeout=take.blocked(r),workflow_error=ba_error(r)))
    return render(request,BASE+"create.html",context(admin,request,title="Buat BA Kesepakatan KRI",form=form,records=records,errors=errors))

class StaleKRI(Exception):
    pass

def row_token(r):
    n=r.source_notes or {}
    value=dict(row=snapshot_row(r,n.get("target_unit") or "",n.get("measurement_method") or ""),draft_revision=n.get("draft_revision",0),risk_id=r.risk_id,proposer=r.proposer,
               risk_no=r.risk.no_risiko,year=r.risk.summary.tahun,title=r.risk.peristiwa_risiko)
    return digest(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode())

def detail(admin,request,pk):
    authorize(admin,request)
    a=get_object_or_404(KRIAgreement.objects.defer("document"),pk=pk)
    ev=KRIAgreementEvidence.objects.defer("pdf").filter(agreement=a).first()
    form=EvidenceForm(request.POST or None,request.FILES or None)
    if request.method=="POST":
        if ev:
            return HttpResponseBadRequest("Bukti BA sudah tercatat; tidak dapat ditimpa.")
        if form.is_valid():
            data=form.cleaned_data["pdf"]
            try:
                with transaction.atomic():
                    KRIAgreementEvidence.objects.create(agreement=a,pdf=data,sha256=digest(data),recorded_by=request.user.get_username())
            except IntegrityError:
                return HttpResponseBadRequest("Bukti BA sudah tercatat.")
            return redirect(url(admin,"detail",pk))
    elif request.method!="GET":
        return HttpResponseBadRequest("Metode tidak valid.")
    return render(request,BASE+"detail.html",context(admin,request,title="BA "+a.number,a=a,ev=ev,form=form,
        doc_url=url(admin,"document",pk),draft_pdf_url=url(admin,"unsigned_pdf",pk),pdf_url=url(admin,"evidence",pk)))

def download(admin,request,pk,kind):
    authorize(admin,request)
    if request.method!="GET":
        return HttpResponseBadRequest("Metode tidak valid.")
    if kind=="document":
        a=get_object_or_404(KRIAgreement,pk=pk)
        data=bytes(a.document);sha=a.document_sha256
        if request.GET.get("layout")=="matrix":
            try:
                data=printable_word(a,KRIAgreementEvidence.objects.filter(agreement_id=pk).exists())
                sha=digest(data)
            except Exception:
                import logging
                logging.getLogger(__name__).exception("Gagal preview Word BA %s",pk)
                return HttpResponseBadRequest("Naskah Word tidak dapat ditampilkan. Periksa integritas arsip.")
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document";ext="docx"
    else:
        a=get_object_or_404(KRIAgreementEvidence,agreement_id=pk)
        data=bytes(a.pdf);sha=a.sha256
        mime="application/pdf";ext="pdf"
    if digest(data)!=sha:
        return HttpResponseBadRequest("Checksum dokumen tidak cocok. Hubungi administrator.")
    response=HttpResponse(data,content_type=mime)
    disposition="inline" if kind=="evidence" else "attachment"
    response["Content-Disposition"]=f'{disposition}; filename="BA-KRI-{pk}-{kind}.{ext}"'
    response["Cache-Control"]="private, no-store"
    response["X-Content-Type-Options"]="nosniff"
    return response

def unsigned_pdf(admin,request,pk):
    """Preview printable PDF; preserve evidence and archived Word."""
    authorize(admin,request)
    if request.method!="GET":
        return HttpResponseBadRequest("Metode tidak valid.")
    a=get_object_or_404(KRIAgreement,pk=pk)
    word=bytes(a.document)
    if digest(word)!=a.document_sha256:
        return HttpResponseBadRequest("Checksum dokumen tidak cocok. Hubungi administrator.")
    from .kri_agreement_pdf import pdf_from_word
    try:
        word=printable_word(a,KRIAgreementEvidence.objects.filter(agreement_id=pk).exists())
        data=pdf_from_word(word)
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Gagal generate PDF BA %s",pk)
        return HttpResponse("PDF tidak dapat dibuat. Hubungi administrator.",status=500)
    response=HttpResponse(data,content_type="application/pdf")
    response["Content-Disposition"]=f'inline; filename="BA-KRI-{pk}-naskah.pdf"'
    response["Cache-Control"]="private, no-store"
    response["X-Content-Type-Options"]="nosniff"
    return response
