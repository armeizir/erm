"""Read-only visual datasets. Coordinates must be explicitly valid 1–5."""
from collections import Counter
from decimal import Decimal, InvalidOperation
from django.apps import apps

VISUAL_SOURCES = {
    'inherent_map': ('Peta risiko inheren 5×5', ('2.3.2','2.3.3')),
    'residual_map': ('Peta risiko residual 5×5', ('2.3.3','2.4.2')),
    'risk_shift': ('Perbandingan koordinat inheren dan residual', ('2.4.2',)),
    'distribution': ('Distribusi level risiko tercatat', ('2.3.1',)),
    'kri_detail': ('Matriks lengkap draft KRI per risiko', ('2.4.4',)),
}

def value(x):
    return str(x) if x is not None and str(x).strip() else 'Belum diisi'

def coordinate(x):
    if isinstance(x, bool):
        return None
    try:
        n = Decimal(str(x).strip())
        return int(n) if n.is_finite() and n in (1,2,3,4,5) else None
    except (InvalidOperation, ValueError, TypeError):
        return None

def pair(r, residual=False):
    names = ('residual_kemungkinan','residual_dampak') if residual else ('kemungkinan','dampak')
    a,b = (coordinate(getattr(r,k)) for k in names)
    return (a,b) if a is not None and b is not None else None

def ref(r):
    return 'R'+str(r.no_risiko)

def map_rows(risks, residual=False):
    cells = {}
    unmapped = []
    for r in risks:
        p = pair(r,residual)
        if p is None:
            unmapped.append(ref(r))
        else:
            cells.setdefault(p,[]).append(ref(r))
    rows = [['Kemungkinan ↓ / Dampak →','1','2','3','4','5']]
    for a in range(5,0,-1):
        rows.append([str(a)] + [', '.join(cells.get((a,b),[])) or '—' for b in range(1,6)])
    rows.append(['Tidak terpetakan', ', '.join(unmapped) or '—','','','',''])
    rows.append(['Jumlah terpetakan',str(len(risks)-len(unmapped)),'','','',''])
    rows.append(['Jumlah risiko sumber',str(len(risks)),'','','',''])
    return rows

def shift_rows(risks):
    rows = [['No.','Peristiwa risiko','Inheren (K, D)','Residual (K, D)','Perubahan koordinat']]
    for r in risks:
        a,b=pair(r),pair(r,True)
        fmt=lambda p: f'({p[0]}, {p[1]})' if p else 'Belum terpetakan'
        change=f'ΔK {b[0]-a[0]:+d}; ΔD {b[1]-a[1]:+d}' if a and b else 'Tidak dapat dibandingkan'
        rows.append([ref(r),value(r.peristiwa_risiko),fmt(a),fmt(b),change])
    return rows

def distribution_rows(risks):
    def level(x):
        return 'Belum dikonfirmasi' if x is None or not str(x).strip() or str(x).strip()=='0' else str(x)
    a=Counter(level(r.level_risiko) for r in risks)
    b=Counter(level(r.residual_level_risiko) for r in risks)
    return [['Level tercatat','Inheren','Residual','Total risiko sumber']] + [
        [k,str(a[k]),str(b[k]),str(len(risks))] for k in sorted(set(a)|set(b))
    ]

def kri_rows(profile):
    from corporate_risk import kri_takeout_state as take
    KRI=apps.get_model('corporate_risk','CorporateKRIDraft')
    qs=KRI.objects.filter(risk__summary=profile).select_related('risk').order_by('risk__no_risiko','risk_id','proposer','code','pk')
    rows=[['Risiko','Kode KRI','BPO','Domain','Kategori','Indikator','Hijau','Kuning','Merah','Satuan','Metode','Klasifikasi','Frekuensi','PIC','Sumber data','Target','Bobot sumber (%)','Catatan','Status draft','Status Take Out']]
    for r in qs:
        n=r.source_notes or {}
        rows.append([ref(r.risk),value(r.code),value(r.proposer),value(r.domain),
            value(r.category),value(r.indicator),value(r.green),value(r.yellow),value(r.red),
            value(n.get('target_unit')),value(n.get('measurement_method')),value(n.get('classification_note')),
            value(r.frequency),value(r.pic),value(r.evidence),value(n.get('target')),value(n.get('weight_pct')),
            value(n.get('notes')),value(r.status),value(take.state(r))])
    if len(rows)==1:
        raise ValueError('Belum ada draft KRI pada profil ini.')
    return rows

def build_visual_rows(profile,key,risks):
    if key=='inherent_map': rows=map_rows(risks)
    elif key=='residual_map': rows=map_rows(risks,True)
    elif key=='risk_shift': rows=shift_rows(risks)
    elif key=='distribution': rows=distribution_rows(risks)
    elif key=='kri_detail': rows=kri_rows(profile)
    else: raise ValueError('Sumber visualisasi tidak dikenal.')
    if len(rows)>1001 or any(len(c)>10000 for row in rows for c in row):
        raise ValueError('Batas dataset visualisasi terlampaui. Data tidak dipotong.')
    return rows

def definition(key):
    if key in ('inherent_map','residual_map'):
        return 'Peta posisi berdasarkan koordinat sumber 1–5; warna hanya menandai sel berisi risiko, bukan kategori tingkat risiko resmi. Koordinat kosong, 0, pecahan atau di luar skala dilaporkan tidak terpetakan.'
    if key=='risk_shift':
        return 'Perbandingan koordinat inheren dan residual pada profil yang sama, bukan perbandingan antarperiode. Delta tidak menyatakan penurunan kategori risiko.'
    if key=='distribution':
        return 'Distribusi level sebagaimana tercatat, tanpa penentuan level atau pengurutan prioritas baru.'
    if key=='kri_detail':
        return 'Seluruh draft KRI sumber termasuk usulan Take Out; bobot sumber, bukan bobot efektif atau indikator yang telah disahkan.'
    if key=='kri_summary':
        return '*Jumlah seluruh draft KRI tercatat, termasuk usulan Take Out; bukan jumlah KRI disahkan.'
    return 'Nilai sumber tercatat; bukan hasil perhitungan atau pengesahan buku.'
