"""Scoped, read-only quality prompts for the corporate profile admin."""
from collections import Counter
from html import unescape
from decimal import Decimal
import re
from django.db import DatabaseError, transaction
from django.urls import reverse, NoReverseMatch
from django.utils.html import strip_tags
from .services import blank, numeric_findings


def missing(value):
    if blank(value):
        return True
    if isinstance(value, str):
        s = unescape(strip_tags(value)).strip().casefold()
        return s.startswith('[draft]') or s in {'cek data', 'tbd', 'belum ditetapkan', 'belum tersedia', '-'}
    return False


def interval(value):
    """Only simple explicit single-sided bounds or exact equality; no guessed syntax."""
    s = str(value).strip().replace('≤','<=').replace('≥','>=').replace('−','-')
    m = re.fullmatch(r'(<=|>=|<|>|=)?\s*(-?\d+(?:\.\d+)?)\s*(%)?', s)
    if not m:
        return None
    op, number, unit = m.groups()
    n = Decimal(number)
    return {'<': (None, False, n, False, unit), '<=': (None, False, n, True, unit),
            '>': (n, False, None, False, unit), '>=': (n, True, None, False, unit),
            '=': (n, True, n, True, unit), None: (n, True, n, True, unit)}[op]


def overlaps(a, b):
    for left, right in ((a,b),(b,a)):
        hi, lo = left[2], right[0]
        if hi is not None and lo is not None:
            if hi < lo or (hi == lo and not (left[3] and right[1])):
                return False
    return True


def threshold_review(values):
    if any(missing(v) for v in values):
        return None
    parsed = [interval(v) for v in values]
    if any(v is None for v in parsed) or len({v[4] for v in parsed}) != 1:
        return 'Periksa arah, satuan, celah dan tumpang tindih batas teks secara manual.'
    if any(overlaps(parsed[i], parsed[j]) for i in range(3) for j in range(i+1,3)):
        return 'Batas KRI berpotensi tumpang tindih. Telaah rentang dan arah indikator.'
    return 'Periksa cakupan rentang dan arah indikator; domain pengukuran belum ditetapkan.'


def assess_item(item, causes=None, treatments=None, leaders=None, measurement=None, measurement_checked=False):
    findings = []
    def add(field, message, kind='missing', cause=None):
        findings.append(dict(field=field, message=message, kind=kind, cause=cause))
    for key, label in [('peristiwa_risiko','Peristiwa risiko'), ('sasaran_korporat','Sasaran korporat'),
                       ('sasaran_kbumn_id','Sasaran KBUMN'), ('kategori_risiko_id','Kategori risiko'),
                       ('taksonomi_t3_id','Taksonomi T2/T3')]:
        if missing(getattr(item,key)):
            add(label, 'Lengkapi '+label.lower()+' sesuai dokumen yang berlaku.')
    if missing(item.deskripsi_peristiwa_risiko):
        add('Deskripsi risiko','Lengkapi uraian peristiwa risiko.', 'review')
    if item.rkap_item_id is None:
        add('Sumber target RKAP','Telaah relevansi dan hubungkan ke sasaran RKAP bila sesuai.', 'review')
    for label, impact, prob, score, cell in [
        ('Inheren', item.dampak,item.kemungkinan,item.level_risiko,item.matrix_cell_inheren),
        ('Residual',item.residual_dampak,item.residual_kemungkinan,item.residual_level_risiko,item.matrix_cell_residual)]:
        if any(v is None for v in (impact,prob,score)):
            add(label,'Lengkapi skala dampak, kemungkinan dan skor risiko.')
        elif cell is None:
            add(label,'Sel matriks belum terhubung; telaah skala dan matriks yang berlaku.', 'review')
        elif (cell.skor != score or cell.skala_dampak.urutan != impact or cell.skala_probabilitas.urutan != prob):
            add(label,'Skor atau skala berbeda dari sel matriks tersimpan.', 'review')
    if causes is not None:
        if not causes:
            add('Penyebab risiko','Tambahkan penyebab risiko.')
        codes=Counter(str(c.kode_penyebab_risiko or '').strip().casefold() for c in causes if not missing(c.kode_penyebab_risiko))
        for c in causes:
            ident = c.urutan
            for key,label in [('penyebab_risiko','Penyebab risiko'),('pemilik_risiko_id','Risk Owner'),('kode_penyebab_risiko','Kode penyebab'),('existing_control','Existing control'),('key_risk_indicators','KRI')]:
                if missing(getattr(c,key)):
                    add(label,'Lengkapi '+label.lower()+'.',cause=ident)
            for key,label in [('jenis_existing_control_id','Jenis kontrol'),('penilaian_efektivitas_kontrol_id','Efektivitas kontrol'),('kategori_dampak_id','Kategori dampak'),('deskripsi_dampak','Deskripsi dampak'),('perkiraan_waktu_terpapar','Waktu terpapar')]:
                if missing(getattr(c,key)):
                    add(label,'Telaah dan lengkapi bila relevan.', 'review',ident)
            code=str(c.kode_penyebab_risiko or '').strip().casefold()
            if codes[code]>1:
                add('Kode penyebab','Kode duplikat dalam peristiwa risiko; koordinasikan koreksi dengan admin.', 'review',ident)
            if not missing(c.key_risk_indicators):
                for key,label in [('unit_satuan_kri','Satuan KRI'),('threshold_aman','Aman'),('threshold_hati_hati','Hati-hati'),('threshold_bahaya','Bahaya')]:
                    if missing(getattr(c,key)):
                        add(label,'Lengkapi definisi/satuan/batas KRI.',cause=ident)
                msg=threshold_review([c.threshold_aman,c.threshold_hati_hati,c.threshold_bahaya])
                if msg:
                    add('Threshold KRI',msg,'review',ident)
    if treatments is not None and not any(not missing(t.rencana_perlakuan_risiko) for t in treatments):
        add('Rencana perlakuan','Telaah kebutuhan program mitigasi; belum ada rencana terisi.', 'review')
    if leaders is not None and not any(r.role=='leader' for r in leaders):
        add('Relasi unit','Telaah penetapan Risk Leader.', 'review')
    if measurement_checked and measurement is not None:
        row={k:getattr(measurement,k) for k in ('nilai_dampak','probabilitas','eksposur')}
        if all(v is None for v in row.values()):
            add('Inheren kuantitatif','Data numerik belum tersedia.', 'review')
        for code,field,msg in numeric_findings(row,'nilai_dampak','probabilitas','eksposur'):
            add(field,msg,'review')
    return findings


def _inline_rows(model_admin, request, item, name):
    for inline in model_admin.get_inline_instances(request,item):
        if inline.model.__name__ == name and inline.has_view_or_change_permission(request,item):
            return list(inline.get_queryset(request).filter(risiko_korporat=item).order_by('pk'))
    return None


def _panel(model_admin, request, obj, is_summary):
    from risk.models import ProfilRisikoKorporatItem, RisikoInherenKuantitatif
    site=model_admin.admin_site
    ia=site._registry.get(ProfilRisikoKorporatItem)
    if ia is None or not model_admin.has_view_or_change_permission(request,obj):
        return None
    if not ia.has_view_or_change_permission(request):
        return None
    if is_summary:
        if not any(i.model is ProfilRisikoKorporatItem and i.has_view_or_change_permission(request,obj) for i in model_admin.get_inline_instances(request,obj)):
            return None
        qs=ia.get_queryset(request).filter(summary=obj)
    else:
        qs=ia.get_queryset(request).filter(pk=obj.pk)
    qs=qs.select_related('matrix_cell_inheren__skala_dampak','matrix_cell_inheren__skala_probabilitas','matrix_cell_residual__skala_dampak','matrix_cell_residual__skala_probabilitas').order_by('no_item','pk')
    rows=[]
    limited=False
    for item in qs:
        if not ia.has_view_or_change_permission(request,item):
            limited=True
            continue
        causes=_inline_rows(ia,request,item,'ProfilRisikoKorporatPenyebab')
        treatments=_inline_rows(ia,request,item,'RencanaPerlakuanRisikoKorporat')
        leaders=_inline_rows(ia,request,item,'ProfilRisikoKorporatRelasiUnit')
        if any(x is None for x in (causes,treatments,leaders)):
            limited=True
        # Monetary records are not exposed by the current item form; only check for authorized model viewers.
        measurement_checked=request.user.has_perm('risk.view_risikoinherenkuantitatif') or request.user.has_perm('risk.change_risikoinherenkuantitatif')
        measurement=None
        if measurement_checked:
            measurement=RisikoInherenKuantitatif.objects.filter(risiko_korporat=item).first()
        else:
            limited=True
        findings=assess_item(item,causes,treatments,leaders,measurement,measurement_checked)
        url=''
        try:
            url=reverse(f'{site.name}:risk_profilrisikokorporatitem_change',args=[item.pk])
        except NoReverseMatch:
            pass
        rows.append(dict(number=item.no_risiko or item.no_item, title=item.peristiwa_risiko,url=url,
                         action='Perbaiki data' if ia.has_change_permission(request,item) else 'Lihat detail',
                         findings=findings, missing=sum(f['kind']=='missing' for f in findings), review=sum(f['kind']=='review' for f in findings)))
    return dict(rows=rows,count=len(rows),missing=sum(r['missing'] for r in rows),review=sum(r['review'] for r in rows),limited=limited)


def profile_panel(model_admin, request, obj, is_summary=False):
    if not obj or not obj.pk or request.method != 'GET':
        return None
    try:
        with transaction.atomic():
            return _panel(model_admin,request,obj,is_summary)
    except DatabaseError:
        return {'error':True}
