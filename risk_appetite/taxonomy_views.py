"""Superuser review of 2026 classifications. No edits to final profiles or RAS-linked risks."""
import json
from uuid import uuid4
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.http import HttpResponseBadRequest
from django.utils.cache import add_never_cache_headers
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from risk.models import KategoriRisiko, TaksonomiT3, ProfilRisikoKorporatItem, ProfilRisikoKorporatSummary
from .models import RiskAppetiteMapping
from .taxonomy_proposals import suggestion, master_warnings
from .views import page

SALT = 'risk_appetite.taxonomy.3a2.v1'
YEAR = 2026


def active_masters():
    return ({x.pk: x for x in KategoriRisiko.objects.filter(aktif=True)},
            {x.pk: x for x in TaksonomiT3.objects.filter(aktif=True)})


def current_risks():
    return ProfilRisikoKorporatItem.objects.filter(summary__tahun=YEAR).select_related('summary','kategori_risiko','taksonomi_t3').order_by('summary_id','no_item','pk')


def blockers(risk, linked):
    if risk.summary.status != 'draft':
        return 'Profil bukan Draft; gunakan mekanisme perubahan profil resmi.'
    if risk.pk in linked:
        return 'Sudah terkait RAS; perlu review kebijakan dan mapping.'
    if risk.kategori_risiko_id and risk.taksonomi_t3_id:
        return 'Klasifikasi sudah terisi; tidak ditimpa.'
    return ''


def identity(risk):
    return [risk.summary_id, risk.summary.tahun, risk.summary.status, risk.no_item,
            risk.peristiwa_risiko, risk.sasaran_korporat, risk.kategori_risiko_id, risk.taksonomi_t3_id]


def master_identity(obj):
    return [obj.pk, obj.kode, obj.nama, obj.aktif]


def make_plan(selection, reason):
    if not isinstance(selection, list) or not 1 <= len(selection) <= 100:
        raise ValidationError('Pilih minimal satu dan maksimal 100 risiko.')
    if not isinstance(reason, str) or not 5 <= len(reason.strip()) <= 1000:
        raise ValidationError('Isi alasan/referensi review (5–1000 karakter).')
    if any(not isinstance(row,list) or len(row)!=3 or any(type(x) is not int or x<=0 for x in row) for row in selection):
        raise ValidationError('Pilihan tidak valid.')
    ids = [row[0] for row in selection]
    if len(ids) != len(set(ids)):
        raise ValidationError('Pilihan risiko ganda.')
    risks = {r.pk:r for r in current_risks().filter(pk__in=ids)}
    linked = set(RiskAppetiteMapping.objects.filter(risk_id__in=ids).values_list('risk_id',flat=True))
    cats, tax = active_masters()
    plan = []
    for rid, cid, tid in sorted(selection):
        r = risks.get(rid)
        if not r:
            raise ValidationError(f'Risiko #{rid} bukan profil tahun {YEAR}.')
        stop = blockers(r,linked)
        if stop:
            raise ValidationError(f'Risiko #{rid}: {stop}')
        if cid not in cats or tid not in tax:
            raise ValidationError(f'Risiko #{rid}: master tidak aktif atau tidak tersedia.')
        if (r.kategori_risiko_id not in (None,cid) or r.taksonomi_t3_id not in (None,tid)):
            raise ValidationError(f'Risiko #{rid}: nilai yang sudah ada tidak boleh ditimpa.')
        plan.append(dict(rid=rid, identity=identity(r), label=r.display_label,
            category=master_identity(cats[cid]), taxonomy=master_identity(tax[tid])))
    return dict(year=YEAR, selection=sorted(selection), reason=reason.strip(), rows=plan)


@transaction.atomic
def apply_plan(user, expected):
    ids = [r[0] for r in expected['selection']]
    # Lock parent and source records where supported. SQLite also rejects a stale
    # read-to-write transaction if another writer changes the database.
    summary_ids = list(ProfilRisikoKorporatItem.objects.filter(pk__in=ids).values_list('summary_id',flat=True))
    list(ProfilRisikoKorporatSummary.objects.select_for_update().filter(pk__in=summary_ids).order_by('pk'))
    list(ProfilRisikoKorporatItem.objects.select_for_update().filter(pk__in=ids).order_by('pk'))
    list(KategoriRisiko.objects.select_for_update().filter(pk__in=[r[1] for r in expected['selection']]).order_by('pk'))
    list(TaksonomiT3.objects.select_for_update().filter(pk__in=[r[2] for r in expected['selection']]).order_by('pk'))
    actual = make_plan(expected['selection'],expected['reason'])
    if actual != expected:
        raise ValidationError('Data berubah setelah preview. Ulangi review.')
    batch = str(uuid4())
    ct = ContentType.objects.get_for_model(ProfilRisikoKorporatItem)
    for row in actual['rows']:
        ident = row['identity']
        old_c, old_t = ident[-2:]
        cid, tid = row['category'][0], row['taxonomy'][0]
        # Deliberately update only the two FK fields: model.save recalculates matrix scores.
        changed = ProfilRisikoKorporatItem.objects.filter(pk=row['rid'],summary_id=ident[0],
            summary__tahun=YEAR,summary__status='draft',no_item=ident[3],
            peristiwa_risiko=ident[4],sasaran_korporat=ident[5],
            kategori_risiko_id=old_c,taksonomi_t3_id=old_t).exclude(
                pk__in=RiskAppetiteMapping.objects.values('risk_id')).update(kategori_risiko_id=cid,taksonomi_t3_id=tid)
        if changed != 1:
            raise ValidationError('Data berubah saat penyimpanan. Seluruh batch dibatalkan.')
        message = dict(operation='raf3a2_classification',batch=batch,year=YEAR,
            previous={'category':old_c,'taxonomy':old_t},new={'category':row['category'],'taxonomy':row['taxonomy']},reason=actual['reason'])
        LogEntry.objects.create(user_id=user.pk,content_type=ct,object_id=str(row['rid']),
            object_repr=row['label'][:200],action_flag=CHANGE,change_message='RAF 3A2 '+json.dumps(message,ensure_ascii=False))
    return len(actual['rows'])


def show(request, **context):
    response=page(request,'taxonomy.html',title='RAF Category & Taxonomy Review',**context)
    add_never_cache_headers(response)
    return response


@require_http_methods(['GET','HEAD','POST'])
@csrf_protect
def taxonomy_review(request):
    user=request.user
    if not (user.is_active and user.is_staff and user.is_superuser and user.has_perm('risk.change_profilrisikokorporatitem')):
        raise PermissionDenied
    if request.method == 'POST':
        try:
            if request.POST.get('action')=='preview':
                ids=request.POST.getlist('selected')
                if len(ids)>100 or any(not x.isascii() or not x.isdecimal() or len(x)>12 for x in ids):
                    raise ValidationError('ID risiko tidak valid.')
                selection=[[int(rid),int(request.POST.get('category_'+rid,'')),int(request.POST.get('taxonomy_'+rid,''))] for rid in ids]
                plan=make_plan(selection,request.POST.get('reason',''))
                token=signing.dumps(dict(actor=str(user.pk),plan=plan),salt=SALT,compress=True)
                return show(request,preview=plan,token=token)
            if request.POST.get('action')=='apply':
                if request.POST.get('confirm')!='yes':
                    raise ValidationError('Konfirmasi review diperlukan.')
                data=signing.loads(request.POST.get('token',''),salt=SALT,max_age=1800)
                if data['actor']!=str(user.pk):
                    raise ValidationError('Preview hanya untuk pengguna yang membuatnya.')
                count=apply_plan(user,data['plan'])
                return show(request,applied=count)
            raise ValidationError('Aksi tidak valid.')
        except (ValidationError,ValueError,KeyError,TypeError,signing.BadSignature) as exc:
            response=HttpResponseBadRequest('Review dibatalkan. Ulangi preview. '+(' '.join(exc.messages) if isinstance(exc,ValidationError) else 'Input/token tidak valid.'))
            add_never_cache_headers(response)
            return response
        except DatabaseError:
            response=HttpResponseBadRequest('Transaksi gagal; tidak ada perubahan batch. Ulangi setelah pemeriksaan database.')
            add_never_cache_headers(response)
            return response
    cats,tax=active_masters()
    linked=set(RiskAppetiteMapping.objects.filter(risk__summary__tahun=YEAR).values_list('risk_id',flat=True))
    rows=[]
    for r in current_risks():
        cid,tid=suggestion(r,cats,tax)
        rows.append(dict(risk=r,blocked=blockers(r,linked),cid=r.kategori_risiko_id or cid,tid=r.taksonomi_t3_id or tid))
    return show(request,rows=rows,categories=list(cats.values()),taxonomies=list(tax.values()),warnings=master_warnings(list(cats.values()),list(tax.values())))
